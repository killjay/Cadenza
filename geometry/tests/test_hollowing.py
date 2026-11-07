from dataclasses import replace
import pytest
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.plan import resolve, BuildPlan
from cadenza_geometry.builder import build_solid
from cadenza_geometry.hollowing import verify_hollow

ROLES = ["top_face", "bottom_face", "side_x_pos", "side_x_neg", "side_y_pos", "side_y_neg"]


def document(kind="box", role="top_face", thickness=2, rotation=(20, 30, 40)):
    return Ledger.model_validate(dict(features=[dict(id="feat_stock", kind=kind,
        parameters=dict(length=80, width=50, height=30) if kind == "box" else dict(diameter=40, height=30),
        placement=dict(origin=[7,-13,11],rotation_deg=rotation)),
        dict(id="feat_hollow", kind="hollow", parameters=dict(thickness=thickness, opening=dict(version=1,
            input_after_feature_id="feat_stock", face=dict(feature_id="feat_stock", feature_kind=kind, operation="add",role=role))))]))


def plan(ledger):
    p = resolve(ledger.model_dump(mode="json")); assert isinstance(p, BuildPlan); return p


@pytest.mark.parametrize("kind,role", [("box", r) for r in ROLES]+[("cylinder", r) for r in ROLES[:2]])
@pytest.mark.parametrize("thickness", [1, 2, 4])
def test_openings_and_independent_measurements(kind, role, thickness):
    p = plan(document(kind, role, thickness)); shape = build_solid(p)
    measured = verify_hollow(p, shape)
    assert measured["outside_unchanged"] and measured["verified_surfaces"] == (11 if kind == "box" else 5)
    assert shape.is_valid and len(shape.solids()) == 1


def test_wrong_opening_same_volume_is_rejected():
    bottom = plan(document(role="bottom_face")); top = plan(document())
    shape = build_solid(bottom)
    with pytest.raises(ValueError, match="cavity"):
        verify_hollow(top, shape)


def test_bound_source_dimension_rebuilds_and_rejects_collapsed_cavity():
    raw=document().model_dump(mode="json")
    width=dict(unit="mm",value=20)
    raw["relationships"]=dict(parameters=dict(stock_width=width),
        bindings=[dict(feature_id="feat_stock",target="width",expression="stock_width")])
    p=plan(Ledger.model_validate(raw));shape=build_solid(p)
    assert verify_hollow(p,shape)["measured_volume_mm3"]==pytest.approx(80*20*30-76*16*28)
    width["value"]=3
    with pytest.raises(Exception,match="positive"):build_solid(plan(Ledger.model_validate(raw)))


@pytest.mark.parametrize("kind,thickness", [("box",25),("box",30),("cylinder",20),("cylinder",31)])
def test_oversize_rejects(kind, thickness):
    with pytest.raises(Exception, match="positive"):
        build_solid(plan(document(kind,thickness=thickness)))


def test_final_build_rejects_later_features_and_upstream_draft():
    p = plan(document()); p.features.append(replace(p.features[0], id="feat_later",index=2))
    with pytest.raises(Exception, match="before or after"):
        build_solid(p)
    raw = document().model_dump(mode="json"); raw["features"][0]["parameters"]["draft_angle"] = 2
    with pytest.raises(Exception, match="undrafted"):
        build_solid(plan(Ledger.model_validate(raw)))


def test_legacy_closed_and_string_openings():
    raw = document(rotation=(0,0,0)).model_dump(mode="json")
    raw["features"][1] = dict(id="feat_legacy",kind="shell",operation="modify",parameters=dict(thickness=-2,open_faces=[]))
    shape = build_solid(plan(Ledger.model_validate(raw)))
    assert sum(s.volume for s in shape.solids()) == pytest.approx(80*50*30-76*46*26)
    raw["features"][1]["parameters"]["open_faces"] = ["old_hash"]
    with pytest.raises(Exception, match="Legacy shell opening strings"):
        build_solid(plan(Ledger.model_validate(raw)))
