from copy import deepcopy
from typing import Any
import pytest
from cadenza_contracts.edge_reference import parse_edge_reference
from cadenza_contracts.edge_modifiers import EdgeCapabilitiesResponse, EdgeCandidatesRequest
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.project import ProjectDocument, document_version
from cadenza_contracts.references import validate_references
from shared.tests.test_hollow_post_bores import data as bore_data


def reference() -> dict[str, Any]:
    return dict(version=5,input_after_feature_id="feat_bore",hollow_feature_id="feat_hollow",curve="circle",faces=[
        dict(feature_id="feat_bore",feature_kind="hollow_post_bore",operation="subtract",role="bore_side"),
        dict(feature_id="feat_floor",feature_kind="hollow_floor_boss",operation="add",role="post_top")])


def data() -> dict[str, Any]:
    raw=bore_data();raw["features"].append(dict(id="feat_finish",kind="chamfer",parameters=dict(width=.2,edge=reference())))
    return raw


@pytest.mark.parametrize("mutation",["version","kind","role","operation","order","duplicate","extra","curve"])
def test_strict_reference(mutation):
    raw=reference();assert parse_edge_reference(raw).version==5
    if mutation=="version":raw["version"]=True
    elif mutation=="kind":raw["faces"][0]["feature_kind"]="hole"
    elif mutation=="role":raw["faces"][0]["role"]="bore"
    elif mutation=="operation":raw["faces"][0]["operation"]="add"
    elif mutation=="order":raw["faces"].reverse()
    elif mutation=="duplicate":raw["faces"][0]=deepcopy(raw["faces"][1])
    elif mutation=="extra":raw["radius"]=1
    else:raw["curve"]="line"
    with pytest.raises(ValueError):parse_edge_reference(raw)


@pytest.mark.parametrize("mutation",["missing","forward","suppressed","duplicate","inactive_duplicate","ancestry","predecessor","detail_after","inactive_detail_after"])
def test_dependency_integrity(mutation):
    raw=data();validate_references(Ledger.model_validate(raw).model_dump(mode="json"))
    if mutation=="missing":raw["features"].pop(3);raw["features"][-1]["suppressed"]=True
    elif mutation=="forward":raw["features"][-2:]=raw["features"][-2:][::-1]
    elif mutation=="suppressed":raw["features"][-2]["suppressed"]=True
    elif mutation in ("duplicate","inactive_duplicate"):
        other=deepcopy(raw["features"][-1]);other.update(id="feat_duplicate",suppressed=mutation=="inactive_duplicate");raw["features"].append(other)
    elif mutation=="ancestry":raw["features"][-1]["parameters"]["edge"]["hollow_feature_id"]="feat_floor"
    elif mutation=="predecessor":raw["features"][-1]["parameters"]["edge"]["input_after_feature_id"]="feat_floor"
    else:raw["features"].append(dict(id="feat_later",kind="hollow_floor_hole",suppressed=mutation=="inactive_detail_after",parameters=dict(hollow_feature_id="feat_hollow",diameter=2,center_uv=[10,0])))
    with pytest.raises(ValueError):validate_references(Ledger.model_validate(raw).model_dump(mode="json"))


@pytest.mark.parametrize("where",["current","history","redo","inline","suppressed"])
def test_v12_all_snapshots(where):
    ledger=Ledger.model_validate(data());plain=Ledger.model_validate(bore_data())
    raw: dict[str, Any]=dict(name="Finishes",primary_ledger_id=ledger.project_id,ledgers={ledger.project_id:ledger.model_dump(mode="json")})
    if where=="suppressed":raw["ledgers"][ledger.project_id]["features"][-1]["suppressed"]=True
    elif where=="inline":raw["ledgers"][ledger.project_id].update(features=[],assembly=dict(parts=[dict(id="part_finished",features=ledger.model_dump(mode="json")["features"])],components=[]))
    elif where in ("history","redo"):
        raw[where]=[deepcopy(raw["ledgers"])];raw["ledgers"]={ledger.project_id:dict(plain.model_dump(mode="json"),project_id=ledger.project_id)}
    doc=ProjectDocument.model_validate(dict(raw,document_version=12))
    assert document_version([doc.ledgers,*doc.history,*doc.redo])==12
    with pytest.raises(ValueError):ProjectDocument.model_validate(dict(raw,document_version=11))
    assert document_version([{plain.project_id:plain}])==11


@pytest.mark.parametrize("version",[1,2,3,4,5])
def test_capability_compatibility(version):
    raw=EdgeCapabilitiesResponse.model_validate(dict(message_id="test",session_id="test",version=version)).model_dump(mode="json")
    assert ("hollow_classes" in raw)==(version==5)
    assert ("max_hollow_finishes" in raw)==(version==5)
    assert EdgeCapabilitiesResponse.model_validate(raw)
    if version>1:assert raw["reference_versions"]==list(range(1,version+1))
    with pytest.raises(ValueError):EdgeCandidatesRequest.model_validate(dict(message_id="test",ledger_id="part",base_revision=0,reference_version=str(version)))
