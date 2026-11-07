import math
from typing import Any
import pytest
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.plan import resolve as resolve_any, BuildPlan
from cadenza_geometry.builder import build_solid
from cadenza_geometry.edge_references import native_candidates, edge_candidates
from cadenza_geometry.edge_modifiers import apply_fillet


def resolve(raw):
    plan = resolve_any(raw)
    assert isinstance(plan, BuildPlan)
    return plan


def fixture(kind):
    stock = dict(id="feat_stock", kind="cylinder" if kind == "cylinder" else "box", parameters=
        dict(diameter=40, height=20) if kind == "cylinder" else dict(length=80, width=60, height=12))
    features: list[dict[str, Any]] = [stock]
    if kind in ("through", "blind"):
        features.append(dict(id="feat_hole", name="Bore", kind="hole", parameters=dict(diameter=12, through=kind=="through", depth=8 if kind=="blind" else None), placement=dict(origin=[0,0,12])))
    return Ledger.model_validate(dict(features=features))


@pytest.mark.parametrize("kind", ["box", "cylinder", "through", "blind"])
@pytest.mark.parametrize("radius", [0.5, 1, 2])
def test_native_line_and_circle_lifecycle(kind, radius):
    ledger = fixture(kind)
    plan = resolve(ledger); original = build_solid(plan)
    candidates = native_candidates(plan, original)
    if kind == "box":
        ref, edge, _ = next(x for x in candidates if abs(x[1].length-80)<1e-6)
    else:
        ref, edge, _ = next(x for x in candidates if x[0].curve=="circle"
            and abs(x[1].center().Z-(20 if kind=="cylinder" else 12))<1e-6)
    assert bool(edge.is_closed) == (kind != "box")
    raw = ledger.model_dump(mode="json")
    raw["features"].append(dict(id="feat_finish", kind="fillet", operation="modify", parameters=dict(radius=radius,edge=ref.model_dump(mode="json"))))
    result = build_solid(resolve(Ledger.model_validate(raw)))
    assert result.is_valid and len(result.solids()) == 1
    area = radius**2*(1-math.pi/4)
    expected = edge.length*area if kind=="box" else (
        2*math.pi*((20-radius)*area+radius**3/6) if kind=="cylinder" else
        2*math.pi*(6*area+radius**3*(5/6-math.pi/4)))
    assert sum(s.volume for s in original.solids())-sum(s.volume for s in result.solids()) == pytest.approx(expected, rel=1e-6)
    assert all(len(c["points"])<=256 for c in edge_candidates(plan, original))


def test_circle_identity_follows_dimensions_and_not_seam():
    plan = resolve(fixture("cylinder")); shape=build_solid(plan)
    candidates = native_candidates(plan, shape)
    assert len(candidates)==2 and all(r.curve=="circle" for r,_,_ in candidates)
    ref = next(r for r,e,_ in candidates if e.center().Z>10)
    updated=fixture("cylinder").model_dump(mode="json")
    updated["features"][0]["parameters"].update(diameter=50,height=25)
    plan=resolve(Ledger.model_validate(updated)); shape=build_solid(plan)
    result=apply_fillet(plan,shape,dict(radius=1,edge=ref.model_dump(mode="json")))
    assert result.is_valid and result.bounding_box().max.Z==pytest.approx(25)
    with pytest.raises(ValueError,match="radius"):
        apply_fillet(plan,shape,dict(radius=100,edge=ref.model_dump(mode="json")))


@pytest.mark.parametrize("kind", ["box", "cylinder", "through", "blind"])
@pytest.mark.parametrize("width", [0.5, 1, 2])
def test_chamfer_native_effect_and_distances(kind, width):
    ledger = fixture(kind)
    plan = resolve(ledger); original = build_solid(plan)
    ref, edge, _ = next(row for row in native_candidates(plan, original) if
        (abs(row[1].length-80) < 1e-6 if kind == "box" else
         row[0].curve == "circle" and abs(row[1].center().Z-(20 if kind == "cylinder" else 12)) < 1e-6))
    raw = ledger.model_dump(mode="json")
    raw["features"].append(dict(id="feat_bevel", kind="chamfer", parameters=dict(width=width, edge=ref.model_dump(mode="json"))))
    result = build_solid(resolve(Ledger.model_validate(raw)))
    expected = edge.length*width**2/2 if kind == "box" else math.pi*edge.radius*width**2 + (1 if kind in ("through", "blind") else -1)*math.pi*width**3/3
    assert result.is_valid and len(result.solids()) == 1
    assert sum(s.volume for s in original.solids())-sum(s.volume for s in result.solids()) == pytest.approx(expected, rel=1e-6)
    if kind in ("through", "blind"):
        from build123d import GeomType
        throat = next(f for f in result.faces() if f.geom_type == GeomType.CYLINDER)
        assert throat.radius == pytest.approx(6)
        assert throat.bounding_box().max.Z == pytest.approx(12-width)
        assert throat.bounding_box().min.Z == pytest.approx(4 if kind == "blind" else 0)


@pytest.mark.parametrize("kind", ["cylinder", "through", "blind"])
def test_chamfer_upstream_change_and_failure(kind):
    from cadenza_geometry.edge_modifiers import apply_chamfer
    from cadenza_geometry.contracts import GeometryError
    raw = fixture(kind).model_dump(mode="json")
    plan = resolve(raw); original = build_solid(plan)
    reference = next(r for r, e, _ in native_candidates(plan, original) if r.curve == "circle" and e.center().Z > 10)
    raw["features"][0]["parameters"]["height"] += 2
    if kind != "cylinder": raw["features"][1]["placement"]["origin"][2] += 2
    plan = resolve(raw); original = build_solid(plan)
    assert apply_chamfer(plan, original, dict(width=1, edge=reference.model_dump(mode="json"))).is_valid
    with pytest.raises((ValueError, GeometryError)):
        apply_chamfer(plan, original, dict(width=100, edge=reference.model_dump(mode="json")))
    # A downstream cut may not erase the accepted bevel or its protected bore.
    raw["features"].append(dict(id="feat_bevel", kind="chamfer", operation="modify", parameters=dict(width=1, edge=reference.model_dump(mode="json"))))
    raw["features"].append(dict(id="feat_cut", kind="box", operation="subtract",
        parameters=dict(length=100, width=100, height=3), placement=dict(origin=[0,0,raw["features"][0]["parameters"]["height"]-2])))
    with pytest.raises(GeometryError): build_solid(resolve(raw))


@pytest.mark.parametrize("kind", ["cylinder", "through"])
def test_chamfer_bottom_rim_and_rotated_source(kind):
    from cadenza_geometry.edge_modifiers import apply_chamfer
    raw = fixture(kind).model_dump(mode="json")
    plan = resolve(raw); original = build_solid(plan)
    ref = next(r for r, e, _ in native_candidates(plan, original) if r.curve == "circle" and abs(e.center().Z) < 1e-6)
    assert apply_chamfer(plan,original,dict(width=1,edge=ref.model_dump(mode="json"))).is_valid
    if kind == "cylinder":
        raw["features"][0]["placement"] = dict(origin=[12,-20,30],rotation_deg=[90,0,35])
        plan = resolve(raw); original = build_solid(plan)
        assert apply_chamfer(plan,original,dict(width=1,edge=ref.model_dump(mode="json"))).is_valid


@pytest.mark.parametrize("first", ["fillet", "chamfer"])
def test_separate_fillet_and_chamfer_rims_preserve_each_other(first):
    raw = fixture("cylinder").model_dump(mode="json")
    for index, modifier in enumerate((first, "chamfer" if first == "fillet" else "fillet")):
        plan = resolve(raw); solid = build_solid(plan)
        ref = next(r for r,e,_ in native_candidates(plan,solid) if abs(e.center().Z-(20 if index == 0 else 0)) < 1e-6)
        raw["features"].append(dict(id=f"feat_finish_{index}", kind=modifier, operation="modify",
            parameters={"edge":ref.model_dump(mode="json"), "radius" if modifier == "fillet" else "width":1}))
    assert build_solid(resolve(Ledger.model_validate(raw))).is_valid


def rounded(kind="through"):
    raw = fixture(kind).model_dump(mode="json")
    plan = resolve(raw); solid = build_solid(plan)
    ref = next(r for r,e,_ in native_candidates(plan, solid) if r.curve == "circle" and e.center().Z > 10)
    raw["features"].append(dict(id="feat_round", kind="fillet", operation="modify", parameters=dict(radius=1, edge=ref.model_dump(mode="json"))))
    return raw


@pytest.mark.parametrize("kind", ["through", "blind"])
def test_hole_throat_floor_and_opposite_opening(kind):
    from build123d import GeomType
    raw = rounded(kind); solid = build_solid(resolve(raw))
    bore = next(f for f in solid.faces() if f.geom_type == GeomType.CYLINDER and f.radius is not None and abs(f.radius-6)<1e-6)
    assert bore.bounding_box().max.Z == pytest.approx(11)
    assert bore.bounding_box().min.Z == pytest.approx(4 if kind == "blind" else 0)
    # Opposite through rim / blind floor remains at its original height.
    assert any(e.is_closed and e.geom_type == GeomType.CIRCLE and abs(e.radius-6)<1e-6
        and abs(e.center().Z-(4 if kind == "blind" else 0))<1e-6 for e in solid.edges())


def test_downstream_erasure_and_bore_damage_rejected():
    from cadenza_geometry.contracts import GeometryError
    raw = rounded()
    raw["features"].append(dict(id="feat_erase", kind="box", operation="subtract", placement=dict(origin=[0,0,10]),
        parameters=dict(length=80,width=60,height=3)))
    with pytest.raises(GeometryError, match="fillet|blend|bore"):
        build_solid(resolve(raw))


def test_unrelated_downstream_hole_and_dimension_edit_survive():
    raw = rounded("cylinder")
    raw["features"][0]["parameters"].update(diameter=50,height=25)
    raw["features"].append(dict(id="feat_bore", kind="hole", parameters=dict(diameter=6,through=True), placement=dict(origin=[0,0,25])))
    result = build_solid(resolve(raw))
    assert result.is_valid and len(result.solids()) == 1


def test_ambiguous_faces_and_pattern_rims_unavailable():
    raw = fixture("cylinder").model_dump(mode="json")
    raw["features"].append(raw["features"][0] | dict(id="feat_duplicate"))
    plan = resolve(raw)
    assert native_candidates(plan, build_solid(plan)) == []
    raw = fixture("through").model_dump(mode="json")
    raw["features"][1]["placement"]["origin"][0] = 15
    raw["features"].append(dict(id="feat_pattern",kind="circular_pattern",operation="subtract",
        parameters=dict(target_feature="feat_hole",count=3,radius=15,axis=[0,0,1],sweep_angle=360)))
    plan = resolve(raw)
    assert not any(r.curve=="circle" for r,_,_ in native_candidates(plan,build_solid(plan)))


def test_split_circle_cannot_retarget_to_an_arc():
    from cadenza_geometry.contracts import GeometryError
    raw = rounded("cylinder")
    raw["features"].insert(1, dict(id="feat_split",kind="box",operation="subtract",placement=dict(origin=[20,0,0]),parameters=dict(length=20,width=10,height=20)))
    raw["features"][-1]["parameters"]["edge"]["input_after_feature_id"] = "feat_split"
    with pytest.raises(GeometryError, match="missing|split|ambiguous"):
        build_solid(resolve(raw))


def test_rotated_cylinder_and_exit_rim():
    raw = fixture("cylinder").model_dump(mode="json")
    raw["features"][0]["placement"].update(origin=[5,6,7],rotation_deg=[90,0,0])
    plan = resolve(raw); solid = build_solid(plan)
    found = native_candidates(plan,solid)
    assert len(found)==2
    assert all(apply_fillet(plan,solid,dict(radius=1,edge=r.model_dump(mode="json"))).is_valid for r,_,_ in found)
    raw=fixture("through").model_dump(mode="json"); plan=resolve(raw); solid=build_solid(plan)
    ref=next(r for r,e,_ in native_candidates(plan,solid) if r.curve=="circle" and abs(e.center().Z)<1e-6)
    assert apply_fillet(plan,solid,dict(radius=1,edge=ref.model_dump(mode="json"))).is_valid


def test_reference_ignores_native_enumeration_and_circle_orientation():
    plan=resolve(fixture("cylinder"));solid=build_solid(plan)
    original={r.model_dump_json() for r,_,_ in native_candidates(plan,solid)}
    class Reordered:
        is_valid=solid.is_valid
        def solids(self):return solid.solids()
        def faces(self):return list(reversed(solid.faces()))
        def edges(self):return [e.reversed() for e in reversed(solid.edges())]
    assert {r.model_dump_json() for r,_,_ in native_candidates(plan,Reordered())}==original


def test_input_dependency_changes_require_explicit_repair():
    from cadenza_contracts.references import validate_references
    raw=rounded("cylinder")
    raw["features"][0]["suppressed"]=True
    with pytest.raises(ValueError,match="Suppress|boundary"):validate_references(raw)
    raw["features"][-1]["suppressed"]=True
    validate_references(raw)
    raw["features"].reverse()
    with pytest.raises(ValueError,match="follow"):validate_references(raw)
