"""Recorded envelopes and scripted provider switches at the runtime boundary."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cadenza_backend.design import design_prompts
from cadenza_backend.assembly import multipart_plans
from cadenza_backend.agents.runtime.model_client import ModelClient
from cadenza_backend.agents.runtime.protocol import AgentHandoff, dispatch_agent
from cadenza_backend.agents.multipart_planner.multipart_planner_client import CARD, INTENT
from cadenza_backend.orchestration.conversation import run_conversation
from cadenza_backend.state.session import LedgerStore
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import ConversationControl, MultipartPrompt
from .test_source_chat import MOUNTING_CASES, request, session_for_flange


def test_handoff_requires_allowed_recipient_and_current_revision():
    handoff = AgentHandoff("librarian", "assembler", "request", 3, ("part",))
    assert handoff.receive("assembler", 3) == ("part",)
    with pytest.raises(CadenzaError) as error:
        handoff.receive("assembler", 4)
    assert error.value.code == ErrorCode.REVISION_CONFLICT
    with pytest.raises(CadenzaError):
        handoff.receive("machinist", 3)
    with pytest.raises(CadenzaError):
        AgentHandoff("librarian", "multipart_planner", "request", 3, ()).receive("multipart_planner", 3)


def test_direct_planner_uses_same_clarification_boundary():
    raw = {"arguments": {"kind": "clarification", "question": "How thick is the mounting plate?"}}
    provider = SimpleNamespace(complete_json=AsyncMock(return_value=raw))
    result = asyncio.run(dispatch_agent(provider, validate=INTENT.validate_python, agent_card=CARD,
        stage="machinist", user="Add mounting hardware"))
    assert result.version == 1 and result.agent == "multipart_planner" and result.kind == "clarification"
    assert result.payload.question == raw["arguments"]["question"]


@pytest.mark.parametrize("raw", [
    {"unexpected": {"kind": "clarification", "question": "Which plate?", "operations": []}},
    {"first": {"kind": "clarification", "question": "Which plate?"},
     "second": {"kind": "clarification", "question": "Which hole?"}},
])
def test_unrecognized_wrapper_does_not_hide_edits_or_competing_questions(raw):
    from pydantic import ValidationError

    provider = SimpleNamespace(complete_json=AsyncMock(return_value=raw))
    with pytest.raises(ValidationError):
        asyncio.run(dispatch_agent(provider, validate=INTENT.validate_python, agent_card=CARD,
            stage="machinist", user="Add hardware"))


def test_anthropic_multipart_emit_survives_one_unexpected_question_wrapper(monkeypatch):
    import anthropic

    question = {"kind": "clarification", "question": "How thick is the mounting plate?"}

    async def create(**kwargs):
        assert "result" in kwargs["tools"][0]["input_schema"]["properties"]
        return SimpleNamespace(stop_reason="tool_use", usage=None, content=[
            SimpleNamespace(type="tool_use", name="emit", input={"unexpected_wrapper": question})])

    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kwargs: SimpleNamespace(
        messages=SimpleNamespace(create=create), close=AsyncMock()))
    provider = ModelClient()
    provider.s = provider.s.model_copy(update={"anthropic_api_key": "fixture",
        "agent_models": {"multipart_planner": "anthropic:fixture"}})
    result = asyncio.run(dispatch_agent(provider, validate=INTENT.validate_python, agent_card=CARD,
        stage="machinist", user="Add hardware"))
    assert result.payload.question == question["question"]


def test_anthropic_source_handoff_reaches_deepseek_planner(monkeypatch):
    import anthropic
    import httpx

    frames, models, planner_contexts = [], [], []
    case = next(case for case in MOUNTING_CASES if case["request_id"] == "b3_i19_arguments")

    async def create(**kwargs):
        models.append(kwargs["model"])
        return SimpleNamespace(stop_reason="tool_use", usage=None, content=[
            SimpleNamespace(type="tool_use", name="emit", input=case["emit"])])

    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kwargs: SimpleNamespace(
        messages=SimpleNamespace(create=create), close=AsyncMock()))
    http_client = httpx.AsyncClient

    def respond(request):
        body = json.loads(request.content)
        models.append(body["model"])
        text = body["messages"][1]["content"][-1]["text"].split("\n\nRespond with ONLY", 1)[0]
        planner_contexts.append(json.loads(text))
        result = dict(kind="mounting_hardware", ledger_id="prj_flange", pattern_id="feat_pattern",
            representation="modeled_6x1")
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(result)}}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: http_client(
        transport=httpx.MockTransport(respond), **kwargs))

    async def scenario():
        session = session_for_flange()
        session.primary_ledger_id = "prj_root"
        session.stores["prj_root"] = LedgerStore(Ledger.model_validate({"project_id": "prj_root"}))
        before = session.snapshot()
        owner = object()
        client = ModelClient()
        client.s = client.s.model_copy(update=dict(anthropic_api_key="fixture", deepseek_api_key="fixture",
            agent_models={"feature_editor": "anthropic:editor-fixture", "multipart_planner": "deepseek:planner-fixture"}))

        async def emit(frame):
            frames.append(frame)

        req = request(session, conversation=ConversationControl(version=2, topic_id="mount", new_topic=True))
        req.prompt = case["prompt"]
        await run_conversation(session, req, emit, lambda r, e, c: design_prompts.handle_design_prompt(session, r, e, client=c),
            client=client, owner=owner)
        assert not any(frame.type == "error" for frame in frames), frames
        token = frames[-2].mounting_handoff
        assert token and session.mounting_handoff.message.payload.source_id == "prj_flange"
        plan_request = MultipartPrompt(message_id="mount", primary_ledger_id=session.primary_ledger_id,
            base_revision=session.revision, mode="initialize", prompt="Choose sizes for me.", mounting_handoff=token)
        with pytest.raises(CadenzaError):
            multipart_plans.start_planning(session, plan_request, emit, object(), client=client)
        with pytest.raises(CadenzaError):
            multipart_plans.start_planning(session, plan_request.model_copy(update={"mounting_handoff": "f" * 32}),
                emit, owner, client=client)
        session.store.ledger.revision += 1
        with pytest.raises(CadenzaError) as error:
            multipart_plans.start_planning(session, plan_request.model_copy(update={"base_revision": 1}),
                emit, owner, client=client)
        assert error.value.code == ErrorCode.REVISION_CONFLICT
        session.store.ledger.revision -= 1
        run = multipart_plans.start_planning(session, plan_request, emit, owner, client=client)
        await run.task
        assert models == ["editor-fixture", "planner-fixture"]
        payload = planner_contexts[0]["confirmed_mounting_handoff"]
        assert payload["source_id"] == "prj_flange" and payload["original_prompt"] == case["prompt"]
        assert payload["confirmed_choice"] == "through_bolts_with_nuts"
        assert frames[-2].result.hardware_suggestion
        assert session.snapshot() == before and session.preview is None
        assert session.mounting_handoff is None

    asyncio.run(scenario())
