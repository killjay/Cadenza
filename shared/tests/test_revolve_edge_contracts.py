from copy import deepcopy
from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.design_commands import UpdateRevolveCorners
from cadenza_contracts.edge_reference import parse_edge_reference
from cadenza_contracts.edge_modifiers import EdgeCapabilitiesResponse
from cadenza_contracts.feature_capabilities import CapabilitiesResponse, RevolveCapability
from cadenza_contracts.project import ProjectDocument, document_version


def source():
    return Ledger.model_validate(dict(features=[dict(id="feat_turn", kind="revolve", parameters=dict(
        vertices=[[0,0],[10,0],[10,20],[0,20]], corner_ids=[f"corner_{i}" for i in range(4)]))]))


def reference() -> dict[str, Any]:
    return dict(version=4, input_after_feature_id="feat_turn", corner_id="corner_1", corner_class="convex", curve="circle", faces=[
        dict(feature_id="feat_turn", role="annular_face", segment=["corner_0","corner_1"]),
        dict(feature_id="feat_turn", role="lateral_face", segment=["corner_1","corner_2"])])


@pytest.mark.parametrize("mutation", ["version", "owner", "corner", "order", "role", "duplicate", "class"])
def test_reference_integrity(mutation):
    raw = reference()
    assert parse_edge_reference(raw).version == 4
    if mutation == "version": raw["version"] = True
    elif mutation == "owner": raw["faces"][1]["feature_id"] = "feat_other"
    elif mutation == "corner": raw["corner_id"] = "corner_3"
    elif mutation == "order": raw["faces"][0]["segment"].reverse()
    elif mutation == "role": raw["faces"][0]["role"] = "bore"
    elif mutation == "duplicate": raw["faces"][1] = deepcopy(raw["faces"][0])
    else: raw["corner_class"] = "guessed"
    with pytest.raises(ValidationError): parse_edge_reference(raw)


@pytest.mark.parametrize("where", ["current", "history", "redo", "inline"])
def test_prepared_unfinished_parts_require_v7_in_every_snapshot(where):
    ledger = source()
    if where == "inline":
        ledger = Ledger.model_validate(dict(assembly=dict(parts=[dict(id="part_turn",features=ledger.model_dump(mode="json")["features"])],components=[dict(id="comp_turn",part_id="part_turn")])))
    snapshot = {ledger.project_id:ledger}
    empty = {ledger.project_id:Ledger.model_validate(dict(project_id=ledger.project_id))}
    args: dict[str, Any] = dict(name="Turn",primary_ledger_id=ledger.project_id,ledgers=empty if where in ("history","redo") else snapshot)
    if where in ("history","redo"): args[where] = [snapshot]
    assert document_version([snapshot]) == 7
    assert ProjectDocument.model_validate(dict(document_version=7,**args))
    with pytest.raises(ValidationError): ProjectDocument.model_validate(dict(document_version=6,**args))


def test_corner_validation_and_legacy_serialization():
    raw = source().model_dump(mode="json")
    raw["features"][0]["parameters"]["corner_ids"] = ["corner_0"]*4
    with pytest.raises(ValidationError): Ledger.model_validate(raw)
    raw["features"][0]["parameters"].pop("corner_ids")
    assert "corner_ids" not in Ledger.model_validate(raw).model_dump(mode="json")["features"][0]["parameters"]
    corners=[dict(id="corner_0",position=[0,0]),dict(id="corner_0",position=[10,0]),dict(id=None,position=[10,10])]
    with pytest.raises(ValidationError): UpdateRevolveCorners(feature_id="feat_turn",corners=corners,angle=360)


@pytest.mark.parametrize("version", [1,2,3,4])
def test_edge_versions(version):
    raw=EdgeCapabilitiesResponse(message_id="test",session_id="test",version=version).model_dump(mode="json")
    assert ("revolve_classes" in raw) == (version == 4)
    if version > 1: assert raw["reference_versions"] == list(range(1,version+1))
    assert EdgeCapabilitiesResponse.model_validate(raw)


@pytest.mark.parametrize("version", [1,2,3])
def test_design_versions(version):
    raw=CapabilitiesResponse(message_id="test",session_id="test",version=version,features=[],revolve=RevolveCapability() if version>1 else None).model_dump(mode="json")
    assert ("revolve_edges" in raw) == (version == 3)
    assert ("revolve" in raw) == (version > 1)
