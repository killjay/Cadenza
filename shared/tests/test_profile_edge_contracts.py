"""Profile entity identity and versioned edge/project compatibility."""
import json
from copy import deepcopy
from pathlib import Path
from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.edge_reference import parse_edge_reference
from cadenza_contracts.edge_modifiers import EdgeCapabilitiesResponse
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.references import validate_references
from cadenza_contracts.project import ProjectDocument, document_version, load_document


def reference() -> dict[str, Any]:
    base = dict(feature_id="feat_extrusion", feature_kind="extrude", operation="add", profile_id="feat_profile")
    return dict(version=3, input_after_feature_id="feat_extrusion", curve="circle", faces=[
        dict(base, role="bore", entity_id="ent_bore"), dict(base, role="top_face", entity_id=None)])


def source():
    raw = json.loads((Path(__file__).parents[1]/"contract_fixtures/profile_edge_plate.json").read_text())
    raw["features"].append(dict(id="feat_finish", kind="fillet", parameters=dict(radius=1, edge=reference())))
    return Ledger.model_validate(raw)


@pytest.mark.parametrize("change", ["float_version", "duplicate", "owner", "profile", "cap_entity", "wall_entity", "curve", "mixed", "extra", "opposite"])
def test_bad_profile_references(change):
    ref = reference()
    if change == "float_version": ref["version"] = 3.0
    if change == "duplicate": ref["faces"][1] = deepcopy(ref["faces"][0])
    if change == "owner": ref["faces"][1]["feature_id"] = "feat_other"
    if change == "profile": ref["faces"][1]["profile_id"] = "feat_other"
    if change == "cap_entity": ref["faces"][1]["entity_id"] = "ent_outer"
    if change == "wall_entity": ref["faces"][0]["entity_id"] = None
    if change == "curve": ref["curve"] = "line"
    if change == "mixed": ref["faces"][1]["feature_kind"] = "box"
    if change == "extra": ref["point"] = [0, 0, 0]
    if change == "opposite":
        ref["curve"] = "line"
        ref["faces"][0].update(role="side_x_neg", entity_id="ent_outer")
        ref["faces"][1].update(role="side_x_pos", entity_id="ent_outer")
    with pytest.raises(ValidationError): parse_edge_reference(ref)


@pytest.mark.parametrize("change", ["profile", "entity", "kind", "operation", "target", "suppressed", "boundary"])
def test_profile_dependencies(change):
    raw = source().model_dump(mode="json")
    profile, extrusion, finish = raw["features"]
    if change == "profile": profile["id"] = "feat_other"
    if change == "entity": profile["parameters"]["entities"][1]["id"] = "ent_other"
    if change == "kind": profile["parameters"]["entities"][1]["kind"] = "rectangle"
    if change == "operation": profile["parameters"]["entities"][1]["operation"] = "add"
    if change == "target": extrusion["parameters"]["target_feature"] = "feat_other"
    if change == "suppressed": profile["suppressed"] = True
    if change == "boundary": finish["parameters"]["edge"]["input_after_feature_id"] = profile["id"]
    with pytest.raises(ValueError): validate_references(raw)


@pytest.mark.parametrize("where", ["current", "history", "redo", "inline", "suppressed"])
def test_v6_covers_every_snapshot(where):
    ledger = source()
    if where == "suppressed": ledger.features[-1].suppressed = True
    if where == "inline":
        ledger = Ledger.model_validate(dict(assembly=dict(parts=[dict(id="part_plate", features=ledger.model_dump(mode="json")["features"])],
            components=[dict(id="comp_plate", part_id="part_plate")])))
    snapshot = {ledger.project_id: ledger}
    empty = {ledger.project_id: Ledger.model_validate(dict(project_id=ledger.project_id))}
    args: dict[str, Any] = dict(name="Profile edge", primary_ledger_id=ledger.project_id, ledgers=empty if where in ("history", "redo") else snapshot)
    if where in ("history", "redo"): args[where] = [snapshot]
    assert document_version([empty, snapshot]) == 6
    doc = ProjectDocument.model_validate(dict(document_version=6, **args))
    assert load_document(doc.model_dump(mode="json")) == doc
    for old in range(1, 6):
        with pytest.raises(ValidationError): ProjectDocument.model_validate(dict(document_version=old, **args))


@pytest.mark.parametrize("version", [1, 2, 3])
def test_capability_roundtrip_and_legacy_shape(version):
    response = EdgeCapabilitiesResponse(message_id="edge", session_id="session", version=version)
    raw = response.model_dump(mode="json")
    assert EdgeCapabilitiesResponse.model_validate(raw) == response
    assert ("profile_classes" in raw) == (version == 3)
    assert ("reference_versions" in raw) == (version > 1)
    if version > 1: assert raw["reference_versions"] == list(range(1, version+1))
