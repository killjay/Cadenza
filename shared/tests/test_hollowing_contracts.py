from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.hollowing import HollowOpeningReference, HollowParameters
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.project import ProjectDocument, document_version


def opening(kind="box", role="top_face") -> dict[str, Any]:
    return dict(version=1, input_after_feature_id="feat_stock", face=dict(feature_id="feat_stock", feature_kind=kind, operation="add", role=role))


def source():
    return Ledger.model_validate(dict(features=[dict(id="feat_stock", kind="box", parameters=dict(length=80, width=50, height=30)),
        dict(id="feat_hollow", kind="hollow", parameters=dict(thickness=2, opening=opening()))]))


@pytest.mark.parametrize("value", [True, False, 0, -1, float("nan"), float("inf"), "2"])
def test_strict_thickness(value):
    with pytest.raises(ValidationError):
        HollowParameters.model_validate(dict(thickness=value, opening=opening()))


@pytest.mark.parametrize("mutation", ["bool", "role", "kind", "owner", "extra"])
def test_opening_rejects_bad_identity(mutation):
    raw = opening()
    if mutation == "bool": raw["version"] = True
    elif mutation == "role": raw["face"].update(feature_kind="cylinder", role="lateral_face")
    elif mutation == "kind": raw["face"].update(feature_kind="hole", role="bore", operation="subtract")
    elif mutation == "owner": raw["input_after_feature_id"] = "feat_other"
    else: raw["point"] = [0, 0, 30]
    with pytest.raises(ValidationError): HollowOpeningReference.model_validate(raw)


@pytest.mark.parametrize("where", ["current", "history", "redo", "inline"])
def test_document_version_checks_all_snapshots(where):
    ledger = source(); plain = ledger.model_copy(deep=True); plain.features.pop()
    raw: dict[str, Any] = dict(name="Test", primary_ledger_id=ledger.project_id, ledgers={ledger.project_id:plain.model_dump(mode="json")})
    if where == "current": raw["ledgers"][ledger.project_id] = ledger.model_dump(mode="json")
    elif where == "inline":
        raw["ledgers"][ledger.project_id].update(features=[], assembly=dict(parts=[dict(id="part_shell", features=ledger.model_dump(mode="json")["features"])], components=[]))
    else: raw[where] = [{ledger.project_id:ledger.model_dump(mode="json")}]
    doc = ProjectDocument.model_validate(dict(raw, document_version=8))
    assert document_version([doc.ledgers, *doc.history, *doc.redo]) == 8
    with pytest.raises(ValidationError): ProjectDocument.model_validate(dict(raw, document_version=7))


def test_missing_source_rejected_even_suppressed():
    from cadenza_contracts.references import validate_references
    raw = source().model_dump(mode="json")
    raw["features"][1]["suppressed"] = True
    raw["features"].pop(0)
    with pytest.raises(ValueError): validate_references(raw)


def test_prompt_target_exclusivity():
    raw = dict(message_id="test", ledger_id="part", base_revision=0, scope="source", prompt="2 mm", hollow_opening=opening())
    assert DesignPrompt.model_validate(raw).hollow_opening is not None
    for extra in [dict(feature_id="feat_stock"), dict(edge_operation="fillet")]:
        with pytest.raises(ValidationError): DesignPrompt.model_validate(dict(raw, **extra))


@pytest.mark.parametrize("change", [dict(placement=dict(origin=[1,0,0])), dict(placement=dict(rotation_deg=[0,0,10])), dict(targets=["feat_stock"])])
def test_hollow_cannot_override_source_placement_or_targets(change):
    raw=source().model_dump(mode="json");raw["features"][1].update(change)
    with pytest.raises(ValidationError): Ledger.model_validate(raw)


def test_suppressed_version_and_dependency_order():
    from cadenza_contracts.references import validate_references
    ledger=source();ledger.features[-1].suppressed=True
    assert document_version([{ledger.project_id:ledger}])==8
    raw=ledger.model_dump(mode="json");validate_references(raw)
    raw["features"].reverse()
    with pytest.raises(ValueError,match="follow"): validate_references(raw)
