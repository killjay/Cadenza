"""Strict pattern reference and project/wire compatibility contracts."""
from copy import deepcopy
from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.edge_reference import parse_edge_reference
from cadenza_contracts.edge_modifiers import EdgeCapabilitiesRequest, EdgeCapabilitiesResponse, EdgeCandidatesRequest
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.project import ProjectDocument, document_version


def reference() -> dict[str, Any]:
    return dict(version=2,input_after_feature_id="feat_pattern",curve="circle",faces=[
        dict(feature_id="feat_seed",feature_kind="hole",operation="subtract",role="bore",pattern_feature_id="feat_pattern",pattern_kind="circular_pattern",occurrence_index=2),
        dict(feature_id="feat_stock",feature_kind="cylinder",operation="add",role="top_face")])


@pytest.mark.parametrize("value",[True,1.5,-1,32,"2",None])
def test_strict_occurrence_index(value):
    raw=reference();raw["faces"][0]["occurrence_index"]=value
    with pytest.raises(ValidationError):parse_edge_reference(raw)


@pytest.mark.parametrize("change",["plane_data","two_bores","kind","role","version","extra","reverse","line"])
def test_invalid_pattern_reference(change):
    raw=reference()
    if change=="plane_data":raw["faces"][1]["occurrence_index"]=2
    if change=="two_bores":raw["faces"][1]=deepcopy(raw["faces"][0])
    if change=="kind":raw["faces"][0]["pattern_kind"]="box"
    if change=="role":raw["faces"][0]["role"]="floor"
    if change=="version":raw["version"]=2.0
    if change=="extra":raw["nearest_point"]=[0,0,0]
    if change=="reverse":raw["faces"].reverse()
    if change=="line":raw["curve"]="line"
    with pytest.raises(ValidationError):parse_edge_reference(raw)


def test_wire_compatibility_and_strict_versions():
    assert EdgeCapabilitiesRequest(message_id="q").model_dump()==dict(type="design.edge.capabilities",message_id="q")
    assert EdgeCapabilitiesResponse(message_id="q",session_id="s").model_dump(mode="json")==dict(type="design.edge.capabilities",message_id="q",session_id="s",version=1,curves=["line","circle"],operations=["fillet"])
    assert EdgeCapabilitiesResponse(message_id="q",session_id="s",version=2).model_dump(mode="json")["reference_versions"]==[1,2]
    assert "reference_version" not in EdgeCandidatesRequest(message_id="q",ledger_id="p",base_revision=0).model_dump()
    for value in [True,2.0,"2",8]:
        with pytest.raises(ValidationError):EdgeCapabilitiesRequest.model_validate(dict(message_id="q",version=value))
        with pytest.raises(ValidationError):EdgeCandidatesRequest.model_validate(dict(message_id="q",ledger_id="p",base_revision=0,reference_version=value))


def source():
    return Ledger.model_validate(dict(features=[
        dict(id="feat_stock",kind="cylinder",parameters=dict(diameter=100,height=12)),
        dict(id="feat_seed",kind="hole",parameters=dict(diameter=6,through=True),placement=dict(origin=[30,0,12])),
        dict(id="feat_pattern",kind="circular_pattern",operation="subtract",parameters=dict(target_feature="feat_seed",count=6,radius=30)),
        dict(id="feat_finish",kind="chamfer",operation="modify",parameters=dict(width=1,edge=reference()))]))


@pytest.mark.parametrize("where",["current","history","redo","inline","suppressed"])
def test_v5_required_in_all_snapshots(where):
    ledger=source(); lid=ledger.project_id
    if where=="suppressed":ledger.features[-1].suppressed=True
    if where=="inline":ledger=Ledger.model_validate(dict(project_id=lid,assembly=dict(parts=[dict(id="part_test",features=ledger.model_dump(mode="json")["features"])],components=[])))
    snapshot={lid:ledger}; current={lid:Ledger(project_id=lid)} if where in ("history","redo") else snapshot
    options={where:[snapshot]} if where in ("history","redo") else {}
    assert document_version([current,snapshot])==5
    assert ProjectDocument(document_version=5,name="test",primary_ledger_id=lid,ledgers=current,**options)
    for version in [1,2,3,4]:
        with pytest.raises(ValidationError,match="version 5"):ProjectDocument.model_validate(dict(document_version=version,name="test",primary_ledger_id=lid,ledgers=current,**options))
    with pytest.raises(ValidationError):ProjectDocument.model_validate(dict(document_version=15,name="test",primary_ledger_id=lid,ledgers=current,**options))


def test_v1_reference_without_explicit_version_remains_readable():
    raw=reference();raw.pop("version")
    for key in ["pattern_feature_id","pattern_kind","occurrence_index"]:raw["faces"][0].pop(key)
    assert parse_edge_reference(raw).version==1


@pytest.mark.parametrize("change",["missing_pattern","wrong_seed","wrong_kind","suppressed_pattern","suppressed_seed","forward","boundary"])
def test_pattern_dependencies_cannot_be_retargeted(change):
    from cadenza_contracts.references import validate_references
    raw=source().model_dump(mode="json")
    pattern=raw["features"][2]
    anchor=raw["features"][3]["parameters"]["edge"]["faces"][0]
    if change=="missing_pattern":anchor["pattern_feature_id"]="feat_absent"
    if change=="wrong_seed":pattern["parameters"]["target_feature"]="feat_stock"
    if change=="wrong_kind":anchor["pattern_kind"]="linear_pattern"
    if change=="suppressed_pattern":pattern["suppressed"]=True
    if change=="suppressed_seed":raw["features"][1]["suppressed"]=True
    if change=="forward":raw["features"][2],raw["features"][3]=raw["features"][3],raw["features"][2]
    if change=="boundary":raw["features"][3]["parameters"]["edge"]["input_after_feature_id"]="feat_seed"
    with pytest.raises(ValueError):validate_references(raw)
