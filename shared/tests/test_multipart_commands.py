from copy import deepcopy
from typing import Any

import pytest
from pydantic import ValidationError

from cadenza_contracts.messages import parse_client_message, parse_server_message
from cadenza_contracts.multipart_commands import MultipartCreate, MultipartCapabilitiesResponse


def creation() -> dict[str, Any]:
    return dict(type="design.multipart.create", version=1, message_id="batch", base_revision=0,
        primary_ledger_id="primary", target=dict(mode="initialize", name="Fixture"),
        sources=[dict(key="source_plate", name="Plate", steps=[dict(op="create_step", local_id="local_stock",
            feature=dict(op="add_feature", kind="box", name="Stock", operation="add",
                parameters=dict(length=40, width=20, height=8),
                placement=dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0])))])],
        instances=[dict(key="instance_base", name="Base", source=dict(kind="new", key="source_plate"),
            placement=dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0]))])


@pytest.mark.parametrize("length", [1, 500, 501, 570, 1000])
def test_clarification_question_roundtrip_preserves_full_text(length):
    from cadenza_contracts.multipart_commands import MultipartPlanResponse, MultipartClarification
    question = "q" * length
    response = MultipartPlanResponse(message_id="ask", primary_ledger_id="primary", base_revision=0,
        plan_id="question", result=MultipartClarification(kind="clarification", question=question))
    parsed = parse_server_message(response.model_dump(mode="json"))
    assert isinstance(parsed, MultipartPlanResponse) and isinstance(parsed.result, MultipartClarification)
    assert parsed.result.question == question


@pytest.mark.parametrize("length", [0, 1001])
def test_clarification_question_bound_is_enforced(length):
    from cadenza_contracts.multipart_commands import MultipartClarification
    with pytest.raises(ValidationError):
        MultipartClarification(kind="clarification", question="q" * length)


@pytest.mark.parametrize("field", ["description", "limitations", "reason"])
def test_other_planning_text_keeps_500_character_limit(field):
    from cadenza_contracts.multipart_commands import MultipartPlanReady, MultipartUnsupported
    raw = creation()
    plan = {key: raw[key] for key in ("target", "sources", "instances")}
    if field == "reason":
        MultipartUnsupported(kind="unsupported", reason="r" * 500)
        with pytest.raises(ValidationError): MultipartUnsupported(kind="unsupported", reason="r" * 501)
    else:
        data = dict(kind="ready", plan=plan, description="d" * 500, summary="Review before generating", limitations=["l" * 500])
        MultipartPlanReady.model_validate(data)
        data[field] = ["l" * 501] if field == "limitations" else "d" * 501
        with pytest.raises(ValidationError): MultipartPlanReady.model_validate(data)


@pytest.mark.parametrize("changes", [dict(version=True), dict(base_revision=True), dict(plan_id=""), dict(action="generate"), dict(plan={})])
def test_revision_envelope_is_strict(changes):
    body = creation()
    plan = {key: body[key] for key in ("target", "sources", "instances")}
    request = dict(type="design.multipart.plan.revise", message_id="revise", base_revision=0,
        primary_ledger_id="primary", plan_id="reviewed", plan=plan)
    assert parse_client_message(request).type == "design.multipart.plan.revise"
    with pytest.raises(ValidationError): parse_client_message(request | changes)


def test_roundtrip_and_trimmed_names():
    raw = creation(); raw["sources"][0]["name"] = " Plate "
    parsed = parse_client_message(raw)
    assert isinstance(parsed, MultipartCreate) and parsed.sources[0].name == "Plate"
    cap = MultipartCapabilitiesResponse(message_id="cap", session_id="s", revision=0,
        can_initialize=True, can_add_group=False)
    assert parse_server_message(cap.model_dump(mode="json")) == cap


def test_planning_contracts_and_unchanged_create_body():
    from cadenza_contracts.multipart_commands import MultipartPlan
    raw = creation()
    plan = MultipartPlan.model_validate({k: raw[k] for k in ("target", "sources", "instances")})
    request = dict(type="design.multipart.prompt", message_id="ask", primary_ledger_id="primary",
        base_revision=0, mode="initialize", prompt="Create a fixture")
    assert parse_client_message(request).type == "design.multipart.prompt"
    response = dict(type="design.multipart.plan", message_id="ask", plan_id="plan_1",
        primary_ledger_id="primary", base_revision=0, result=dict(kind="ready", plan=plan.model_dump(mode="json"),
            description="Fixture", summary="1 part, 1 instance", assumptions=[], limitations=["Placement only"]))
    assert parse_server_message(response).type == "design.multipart.plan"
    assert MultipartCreate.model_validate(raw).model_dump(include={"target", "sources", "instances"}) == plan.model_dump()


@pytest.mark.parametrize("updates", [dict(base_revision=True), dict(version=True), dict(prompt=" "),
    dict(mode="replace"), dict(plan={}), dict(reply_to=""), dict(reply_to="question", images=[
        dict(media_type="image/png", data="aGVsbG8=")])])
def test_planning_prompt_rejects_invalid_fields(updates):
    raw = dict(type="design.multipart.prompt", message_id="ask", primary_ledger_id="primary",
        base_revision=0, mode="initialize", prompt="Create a fixture")
    with pytest.raises(ValidationError):
        parse_client_message({**raw, **updates})


@pytest.mark.parametrize("updates", [dict(action="apply"), dict(plan={}), dict(base_revision=True)])
def test_plan_decision_cannot_supply_geometry(updates):
    raw = dict(type="design.multipart.plan.decision", message_id="decide", primary_ledger_id="primary",
        base_revision=0, plan_id="plan_1", action="generate")
    with pytest.raises(ValidationError): parse_client_message({**raw, **updates})


@pytest.mark.parametrize("value", [True, "1", 1.0, 0, 2])
def test_strict_version(value):
    raw = creation(); raw["version"] = value
    with pytest.raises(ValidationError): parse_client_message(raw)


@pytest.mark.parametrize("defect", ["duplicate_source", "duplicate_instance", "duplicate_name", "unknown", "unused",
    "nonfinite", "bool_revision", "extra", "too_many", "forward", "unsupported"])
def test_bad_plan(defect):
    raw = creation()
    if defect == "duplicate_source": raw["sources"].append(deepcopy(raw["sources"][0]))
    elif defect == "duplicate_instance": raw["instances"].append(deepcopy(raw["instances"][0]))
    elif defect == "duplicate_name":
        raw["instances"].append({**deepcopy(raw["instances"][0]), "key": "instance_other", "name": " base "})
    elif defect == "unknown": raw["instances"][0]["source"]["key"] = "source_missing"
    elif defect == "unused": raw["instances"][0]["source"] = dict(kind="existing", ledger_id="accepted")
    elif defect == "nonfinite": raw["instances"][0]["placement"]["origin"][0] = float("nan")
    elif defect == "bool_revision": raw["base_revision"] = True
    elif defect == "extra": raw["patch"] = []
    elif defect == "too_many": raw["sources"] *= 9
    elif defect == "forward": raw["sources"][0]["steps"][0]["feature"] = dict(op="add_circular_pattern",
        name="Pattern", target_local_id="local_later", count=4, axis="z", radius=20, sweep_angle=360)
    else: raw["sources"][0]["steps"][0]["feature"]["kind"] = "hollow"
    with pytest.raises(ValidationError): parse_client_message(raw)
