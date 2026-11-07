"""A whole rectangular perimeter is chamfer-only and snapshot-versioned."""
from copy import deepcopy
from typing import Any
import pytest
from cadenza_contracts.edge_reference import parse_edge_reference, FilletParameters
from cadenza_contracts.edge_modifiers import AddFillet, EdgeCapabilitiesResponse
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.project import ProjectDocument, document_version
from cadenza_contracts.references import validate_references
from shared.tests.test_hollow_post_bores import data as bore_data


def reference() -> dict[str, Any]:
    return dict(version=6,input_after_feature_id="feat_bore",stock_feature_id="feat_stock",
        hollow_feature_id="feat_hollow",opening_role="top_face",perimeter="outer",curve="rectangular_loop")


def data() -> dict[str, Any]:
    raw=bore_data()
    raw["features"].append(dict(id="feat_finish",kind="chamfer",parameters=dict(width=.2,edge=reference())))
    return raw


@pytest.mark.parametrize("field,value",[("version",True),("version","6"),("version",6.0),
    ("perimeter","side_x_pos"),("opening_role","lateral_face"),("curve","line"),("faces",[]),("width",1)])
def test_strict_reference(field,value):
    raw=reference();assert parse_edge_reference(raw).version==6
    raw[field]=value
    with pytest.raises(ValueError):parse_edge_reference(raw)


def test_fillet_cannot_accept_loop_in_commands_or_saved_features():
    for cls,raw in [(AddFillet,dict(op="add_fillet",name="Wrong",radius=1,edge=reference())),
                    (FilletParameters,dict(radius=1,edge=reference()))]:
        with pytest.raises(ValueError,match="chamfer"):cls.model_validate(raw)
    raw=data();raw["features"][-1].update(kind="fillet",parameters=dict(radius=1,edge=reference()))
    with pytest.raises(ValueError):Ledger.model_validate(raw)


@pytest.mark.parametrize("mutation",["missing","wrong_stock","wrong_hollow","opening","forward","suppressed",
    "duplicate","inactive_duplicate","predecessor","detail_after","inactive_detail_after"])
def test_dependency_integrity(mutation):
    raw=data();validate_references(Ledger.model_validate(raw).model_dump(mode="json"))
    edge=raw["features"][-1]["parameters"]["edge"]
    if mutation=="missing":edge["stock_feature_id"]="feat_missing"
    elif mutation=="wrong_stock":edge["stock_feature_id"]="feat_floor"
    elif mutation=="wrong_hollow":edge["hollow_feature_id"]="feat_floor"
    elif mutation=="opening":edge["opening_role"]="bottom_face"
    elif mutation=="forward":raw["features"][-2:]=raw["features"][-2:][::-1]
    elif mutation=="suppressed":raw["features"][1]["suppressed"]=True
    elif mutation in ("duplicate","inactive_duplicate"):
        other=deepcopy(raw["features"][-1]);other.update(id="feat_duplicate",suppressed=mutation=="inactive_duplicate")
        raw["features"].append(other)
    elif mutation=="predecessor":edge["input_after_feature_id"]="feat_floor"
    else:raw["features"].append(dict(id="feat_later",kind="hollow_floor_hole",suppressed=mutation=="inactive_detail_after",
        parameters=dict(hollow_feature_id="feat_hollow",diameter=2,center_uv=[10,0])))
    with pytest.raises(ValueError):validate_references(Ledger.model_validate(raw).model_dump(mode="json"))


@pytest.mark.parametrize("where",["current","history","redo","inline","suppressed"])
def test_v13_all_snapshots(where):
    ledger=Ledger.model_validate(data());plain=Ledger.model_validate(bore_data())
    raw: dict[str,Any]=dict(name="Rectangular rims",primary_ledger_id=ledger.project_id,
        ledgers={ledger.project_id:ledger.model_dump(mode="json")})
    if where=="suppressed":raw["ledgers"][ledger.project_id]["features"][-1]["suppressed"]=True
    elif where=="inline":raw["ledgers"][ledger.project_id].update(features=[],assembly=dict(parts=[
        dict(id="part_finished",features=ledger.model_dump(mode="json")["features"])],components=[]))
    elif where in ("history","redo"):
        raw[where]=[deepcopy(raw["ledgers"])];raw["ledgers"]={ledger.project_id:dict(plain.model_dump(mode="json"),project_id=ledger.project_id)}
    doc=ProjectDocument.model_validate(dict(raw,document_version=13))
    assert document_version([doc.ledgers,*doc.history,*doc.redo])==13
    with pytest.raises(ValueError):ProjectDocument.model_validate(dict(raw,document_version=12))
    assert document_version([{plain.project_id:plain}])==11


@pytest.mark.parametrize("version",[1,2,3,4,5,6])
def test_capability_compatibility(version):
    raw=EdgeCapabilitiesResponse.model_validate(dict(message_id="test",session_id="test",version=version)).model_dump(mode="json")
    assert ("rectangular_rims" in raw)==(version==6)
    if version==6:assert raw["rectangular_rims"]==dict(operations=["chamfer"],selection="complete_perimeter")
    assert EdgeCapabilitiesResponse.model_validate(raw)
    if version>1:assert raw["reference_versions"]==list(range(1,version+1))
