from copy import deepcopy
from typing import Any
import math
import pytest
from build123d import Edge, GeomType
from cadenza_contracts.ledger import Ledger
from cadenza_geometry import Build123dGeometryService
from cadenza_geometry.edge_references import native_candidates, resolve_edge


def fixture(circular=True, blind=False) -> dict[str, Any]:
    return dict(features=[
        dict(id="feat_stock", name="Stock", kind="cylinder" if circular else "box", parameters=
             dict(diameter=100, height=12) if circular else dict(length=100, width=50, height=12)),
        dict(id="feat_centre", name="Centre bore", kind="hole", parameters=dict(diameter=12, through=True), placement=dict(origin=[0, 15 if not circular else 0, 12])),
        dict(id="feat_seed", name="Mounting hole", kind="hole", parameters=dict(diameter=6, through=not blind, depth=8 if blind else None), placement=dict(origin=[30 if circular else -30, 0, 12])),
        dict(id="feat_pattern", name="Mounting holes", kind="circular_pattern" if circular else "linear_pattern", operation="subtract", parameters=
             dict(target_feature="feat_seed", count=6, radius=30, sweep_angle=360, axis=[0,0,1]) if circular else
             dict(target_feature="feat_seed", count=4, spacing=20, axis=[1,0,0]))])


def compile(raw):
    return Build123dGeometryService()._compile(Ledger.model_validate(raw))


def pick(built, index=2, upper=True):
    matches = [(r,e) for r,e,_ in native_candidates(built.plan,built.solid,2) if r.version==2
        and any(getattr(a,"occurrence_index",None)==index for a in r.faces)
        and abs(e.arc_center.Z-(12 if upper else 0))<1e-5]
    assert len(matches)==1, matches
    return matches[0]


def finish(raw, operation="chamfer", index=2, upper=True, size=1, fid="feat_finish"):
    reference,_=pick(compile(raw),index,upper)
    raw["features"].append(dict(id=fid,kind=operation,operation="modify",parameters={
        "edge":reference.model_dump(mode="json"),"radius" if operation=="fillet" else "width":size}))
    return raw


@pytest.mark.parametrize("circular",[True,False])
@pytest.mark.parametrize("blind,upper",[(False,True),(False,False),(True,True)])
@pytest.mark.parametrize("operation",["fillet","chamfer"])
@pytest.mark.parametrize("index",[0,2])
def test_pattern_rim_build_and_effects(circular,blind,upper,operation,index):
    raw=fixture(circular,blind); original=compile(raw)
    assert all(r.version==1 for r,_,_ in native_candidates(original.plan,original.solid))
    assert len([r for r,_,_ in native_candidates(original.plan,original.solid,2) if r.version==2]) == (6 if circular else 4)*(1 if blind else 2)
    finish(raw,operation,index,upper)
    built=compile(raw)
    assert built.solid.is_valid and len(built.solid.solids())==1
    expected=math.pi*3+math.pi/3 if operation=="chamfer" else 2*math.pi*(3*(1-math.pi/4)+(5/6-math.pi/4))
    assert sum(s.volume for s in original.solid.solids())-sum(s.volume for s in built.solid.solids()) == pytest.approx(expected,rel=1e-6)
    effects=Build123dGeometryService().run_probe_query(Ledger.model_validate(raw),dict(query_type="pattern_effects",feature_ids=["feat_pattern"]))
    assert "error" not in effects,effects
    result=effects["patterns"][0]
    assert result["measured_verified_bores"]==(6 if circular else 4)
    assert result["measured_finished_bores"]==1
    assert result["measured_complete_bores"]==result["requested_total"]-1
    assert not any(r.version==2 and any(getattr(a,"occurrence_index",None)==index for a in r.faces) for r,_,_ in native_candidates(built.plan,built.solid,2))


def test_count_identity_and_suppressed_recovery():
    raw=finish(fixture())
    for count in [8,4,6]:
        raw["features"][3]["parameters"]["count"]=count
        built=compile(raw)
        cones=[f for f in built.faces if f.geom_type==GeomType.CONE]
        assert len(cones)==1
        axis=cones[0].axis_of_rotation
        assert axis is not None
        assert axis.position.X==pytest.approx(30*math.cos(4*math.pi/count),abs=1e-6)
        assert axis.position.Y==pytest.approx(30*math.sin(4*math.pi/count),abs=1e-6)
    raw["features"][3]["parameters"]["count"]=2
    with pytest.raises(Exception,match="would disappear"): compile(raw)
    raw["features"][-1]["suppressed"]=True
    assert compile(raw).solid.is_valid
    raw["features"][-1]["suppressed"]=False
    with pytest.raises(Exception,match="would disappear"): compile(raw)


def test_two_finished_holes_preserve_independent_surfaces():
    raw=finish(fixture(),"fillet",0)
    finish(raw,"chamfer",2,fid="feat_second")
    effects=Build123dGeometryService().run_probe_query(Ledger.model_validate(raw),dict(query_type="pattern_effects",feature_ids=["feat_pattern"]))
    assert "error" not in effects,effects
    assert effects["patterns"][0]["measured_finished_bores"]==2


@pytest.mark.parametrize("circular",[True,False])
def test_upstream_dimensions_and_positions_preserve_construction_identity(circular):
    raw=finish(fixture(circular))
    raw["features"][0]["parameters"]["height"]=14
    raw["features"][1]["placement"]["origin"][2]=14
    raw["features"][2]["placement"]["origin"][2]=14
    raw["features"][2]["parameters"]["diameter"]=8
    if circular:
        raw["features"][3]["placement"]=dict(origin=[2,3,0])
        raw["features"][2]["placement"]["origin"]=[32,3,14]
        expected=(-13,3+15*math.sqrt(3))
    else:
        raw["features"][3]["parameters"]["spacing"]=15
        expected=(0,0)
    built=compile(raw)
    cone=next(f for f in built.faces if f.geom_type==GeomType.CONE)
    axis=cone.axis_of_rotation
    assert axis is not None
    assert (axis.position.X,axis.position.Y)==pytest.approx(expected)
    effects=Build123dGeometryService().run_probe_query(Ledger.model_validate(raw),dict(query_type="pattern_effects",feature_ids=["feat_pattern"]))
    assert "error" not in effects,effects


def test_enumeration_order_cannot_change_the_saved_edge():
    built=compile(fixture()); ref,original=pick(built)
    class Reordered:
        is_valid=built.solid.is_valid
        def solids(self):return built.solid.solids()
        def faces(self):return list(reversed(built.solid.faces()))
        def edges(self):return [Edge(e.wrapped.Reversed()) for e in reversed(built.solid.edges())]
    edge,_=resolve_edge(built.plan,Reordered(),ref)
    assert edge.is_same(original)


@pytest.mark.parametrize("damage",["erase_finish","cap","floor","oversize","second_rim"])
def test_finished_patterns_reject_damage(damage):
    raw=finish(fixture(blind=damage=="floor"))
    if damage=="oversize":raw["features"][-1]["parameters"]["width"]=20
    elif damage=="second_rim":
        second=deepcopy(raw["features"][-1]);second["id"]="feat_second"
        second["parameters"]["edge"]["input_after_feature_id"]="feat_finish"
        next(a for a in second["parameters"]["edge"]["faces"] if a["role"]=="top_face")["role"]="bottom_face"
        raw["features"].append(second)
    else:
        x,y=-15,15*math.sqrt(3)
        if damage=="erase_finish":extra=dict(kind="box",parameters=dict(length=100,width=100,height=3),placement=dict(origin=[0,0,10]),operation="subtract")
        elif damage=="cap":extra=dict(kind="box",parameters=dict(length=100,width=100,height=1),placement=dict(origin=[0,0,-1]))
        else:extra=dict(kind="hole",parameters=dict(diameter=2,through=True),placement=dict(origin=[x,y,4]))
        raw["features"].append(dict(id="feat_damage",**extra))
    try:
        result=Build123dGeometryService().run_probe_query(Ledger.model_validate(raw),dict(query_type="pattern_effects",feature_ids=["feat_pattern"]))
    except Exception as error:
        assert any(word in str(error).lower() for word in ["modifier","edge","chamfer","bore","throat","finish","floor","contour"]),str(error)
    else:
        assert "error" in result,result


@pytest.mark.parametrize("change",["partial","multiple","overlap"])
def test_unsupported_pattern_does_not_get_rim_candidates(change):
    raw=fixture()
    if change=="partial": raw["features"][3]["parameters"]["sweep_angle"]=180
    if change=="multiple":
        other=deepcopy(raw["features"][3]); other["id"]="feat_other"; raw["features"].append(other)
    if change=="overlap":
        raw=fixture(False); raw["features"][3]["parameters"]["spacing"]=5
    built=compile(raw)
    assert not any(r.version==2 for r,_,_ in native_candidates(built.plan,built.solid,2))
