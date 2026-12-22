"""Conversation and capability regressions; all model responses are synthetic."""
import asyncio
import json
from pathlib import Path
from copy import deepcopy

import pytest
from pydantic import ValidationError

from cadenza_backend.orchestration.conversation import (
    Conversation, ConversationClient, TaskIntent, check_representation,
    representation_warnings, run_conversation,
)
from cadenza_backend.agents.runtime.core import AgentCard
from cadenza_backend.orchestration.orchestrator import handle_prompt
from cadenza_backend.state.session import Session, LedgerStore
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.messages import (
    UserPrompt, ConversationControl, AgentMessage, parse_client_message, parse_server_message,
)


def test_saved_engine_build_failure_preserves_accepted_design(monkeypatch):
    from unittest.mock import AsyncMock

    from cadenza_backend.agents.architect.architect_card import SavedEngineUpdate
    from cadenza_backend.geometry_gateway.geometry_bridge import BuildOutcome
    from cadenza_backend.orchestration import graph as design_graph
    from cadenza_contracts.errors import ErrorCode
    from .test_multipart_creation import stage_saved_engine

    session = Session()
    session.commit(stage_saved_engine(session).ledgers)
    accepted = session.snapshot()
    emit = AsyncMock()
    builder = AsyncMock(return_value=BuildOutcome(ok=False, stub=False, detail="Interference fixture",
                                                   code=ErrorCode.GEOMETRY_KERNEL_FAILURE))
    monkeypatch.setattr(design_graph, "build_design", builder)
    state = dict(session=session, emit=emit, message_id="edit", started=0, engine_update=SavedEngineUpdate(stroke=30))
    asyncio.run(design_graph.engine_update_node(state))
    builder.assert_awaited_once()
    assert session.snapshot() == accepted and session.preview is None
    assert all(call.args[0].type != "design.preview" for call in emit.await_args_list)
    assert any(getattr(call.args[0], "code", None) == ErrorCode.GEOMETRY_KERNEL_FAILURE for call in emit.await_args_list)


def request(prompt="Add screws longer than the plate", *, id="msg_1", new=True, reply=None, revision=0):
    return UserPrompt(message_id=id, prompt=prompt, base_revision=revision, preview=True,
        conversation=ConversationControl(topic_id="topic_test", new_topic=new, reply_to=reply))


def task(**updates):
    return dict(goal="Add screws and matching holes", pending=["Create matching screws"],
        thread_mode="none", new_source_name="", adds_components=False, edits_source=False, **updates)


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def complete_json(self, **kwargs):
        self.calls.append(kwargs)
        return self.replies.pop(0)


def run(session, req, invoke, client=None):
    frames = []
    async def emit(frame):
        frames.append(frame)
    asyncio.run(run_conversation(session, req, emit, invoke, client=client))
    return frames


def graph(session):
    return lambda req, emit, client: handle_prompt(session, req.message_id, req.prompt,
        req.targets, emit, images=req.decoded_images(), active_ledger_ids=req.active_ledger_ids,
        preview=True, client=client)


def test_invalid_bound_answer_restores_question_and_allows_retry():
    from cadenza_contracts.messages import ErrorMessage
    from cadenza_contracts.errors import ErrorCode
    session = Session()
    async def ask(req, emit, client):
        await emit(AgentMessage(message_id=req.message_id, text="Spacer height?", needs_clarification=True))
    async def reject(req, emit, client):
        await emit(ErrorMessage(message_id=req.message_id, code=ErrorCode.AGENT_INVALID_OUTPUT, message="Invalid reply"))
    run(session, request("Build a fixture"), ask)
    frames = run(session, request("bad", id="failed", new=False, reply="msg_1"), reject)
    assert frames[-2].question == "Spacer height?" and frames[-2].reply_to == "msg_1"
    assert session.conversation.replies == 1 and session.preview is None
    assert run(session, request("bad", id="failed", new=False, reply="msg_1"), reject)[0].code == "BAD_MESSAGE"
    run(session, request("30 mm", id="retry", new=False, reply="msg_1"), ask)
    assert session.conversation.reply_to == "retry" and session.conversation.replies == 2


@pytest.mark.parametrize("change", ["occurrence", "source", "revision", "topic", "unchanged"])
def test_applied_feature_scope(change):
    from cadenza_backend.orchestration.conversation import AppliedFeature
    from cadenza_contracts.messages import DesignPrompt
    memory = Conversation(topic_id="topic", applied_feature=AppliedFeature("prj_part", ("comp_left",), "feat_bore", "topic", 1))
    revision = 2 if change == "revision" else 1
    req = DesignPrompt.model_validate(dict(message_id="followup", base_revision=revision, prompt="Move that hole",
        ledger_id="prj_other" if change == "source" else "prj_part", source_chat=True, scope="source",
        edit_context=dict(component_path=["comp_right" if change == "occurrence" else "comp_left"]),
        conversation=dict(version=2, topic_id="other" if change == "topic" else "topic", new_topic=change == "topic")))
    memory.begin(req, revision)
    assert (memory.applied_feature is not None) == (change == "unchanged")


def test_active_chain_survives_topic_compaction_and_resets_for_new_request():
    memory = Conversation(topic_id="topic_test")
    for index in range(4):
        mid = f"q{index}"
        memory.begin(request("a" * 2100, id=mid, new=False, reply=memory.reply_to), 0)
        memory.question, memory.reply_to, memory.question_revision = "b" * 900, mid, 0
        memory.record(mid, "clarification", memory.question)
    memory.begin(request("30 mm", id="answer", new=False, reply="q3"), 0)
    assert memory.turns[0]["request_id"] != "q0"
    assert [item[2] for item in memory.scope_turns] == ["q0", "q0", "q1", "q1", "q2", "q2", "q3", "q3", "answer"]
    memory.begin(request("Another design", id="next", new=False), 0)
    assert memory.scope_turns == (("user", "Another design", "next"),)


def test_reply_retains_question_original_goal_and_latest_answer():
    session = Session()
    async def ask(req, emit, client):
        await emit(AgentMessage(message_id=req.message_id, text="A: four mounting holes, or B: centre bore?", needs_clarification=True))
    run(session, request(), ask)
    fake = FakeClient([dict(response={"answer": "A"}, task=task())])
    async def reply(req, emit, client):
        await client.complete_json(stage="test", agent_card=AgentCard("test", "Test", {"type": "object"}), user=req.prompt)
    run(session, request("do the a", id="msg_2", new=False, reply="msg_1"), reply, fake)
    sent = json.loads(fake.calls[0]["user"])
    assert sent["current_request"] == "do the a"
    assert sent["conversation"]["recent"][0]["prompt"] == "Add screws longer than the plate"
    assert "mounting holes" in sent["conversation"]["recent"][0]["response"]
    assert session.conversation.task["pending"] == ["Create matching screws"]
    assert len(fake.calls) == 1


@pytest.mark.parametrize("change", ["revision", "target", "topic", "duplicate"])
def test_stale_context_rejected_without_inference_or_state_change(change):
    session = Session()
    async def ask(req, emit, client):
        await emit(AgentMessage(message_id=req.message_id, text="Which hole?", needs_clarification=True))
    run(session, request(), ask)
    req = request("A", id="msg_2", new=False, reply="msg_1")
    if change == "revision":
        session.conversation.question_revision = 99
    elif change == "target":
        req.active_ledger_ids = [session.primary_ledger_id]
    elif change == "topic":
        req.conversation.topic_id = "other"
    else:
        req.message_id = "msg_1"
    before = deepcopy(session.conversation)
    async def forbidden(*args):
        pytest.fail("Rejected reply must not reach interpretation")
    frames = run(session, req, forbidden)
    assert frames[-1].type == "error"
    assert session.conversation == before


def test_context_rollover_keeps_task_and_latest_question():
    memory = Conversation(topic_id="topic_test", task=task())
    for i in range(20):
        memory.begin(request("x" * 2000, id=f"msg_{i}", new=False), 0)
        memory.record(f"msg_{i}", "responded", "y" * 1500)
    assert len(memory.turns) <= 8
    assert len(json.dumps(dict(task=memory.task, turns=memory.turns, question=None))) <= 12000
    assert memory.task["pending"] == ["Create matching screws"]
    memory.question = "Which diameter?"
    memory.reply_to = "msg_19"
    memory.question_revision = 0
    memory.record("msg_19", "clarification", memory.question)
    memory.begin(request("6 mm", id="msg_20", new=False, reply="msg_19"), 0)
    assert "Which diameter?" in json.dumps(memory.turns)


def test_apply_and_undo_do_not_replay_a_question_or_complete_pending_work():
    session = Session()
    session.conversation.begin(request(), 0)
    session.conversation.task = task()
    session.conversation.record("msg_1", "proposed", "Hole edit only")
    session.conversation.question = "Old question"
    session.conversation.reply_to = "msg_1"
    session.commit(session.stage({}))
    session.conversation.record("msg_1", "applied", "Hole edit only", session.revision)
    assert session.conversation.reply_to is None
    assert session.conversation.task["pending"] == ["Create matching screws"]
    undo, index = session.stage_undo()
    session.commit(undo, undo_index=index)
    assert session.conversation.task["history_action"] == "undo"
    assert session.conversation.turns[-1]["revision"] != session.revision


def test_thread_request_stops_before_patch_or_native_build(plate_ledger):
    session = Session(primary_ledger_id=plate_ledger.project_id,
        stores={plate_ledger.project_id: LedgerStore(ledger=plate_ledger)})
    intent = task(); intent.update(thread_mode="physical", edits_source=True, adds_components=True)
    fake = FakeClient([dict(task=intent, response=dict(is_edit=True, is_assembly=False, bom=[], summary="Tap holes"))])
    before = session.snapshot()
    frames = run(session, request("Tap the holes and add matching threaded screws"), graph(session), fake)
    assert len(fake.calls) == 1
    assert not session.preview and session.snapshot() == before
    assert any(f.type == "agent.message" and "not supported" in f.text for f in frames)
    assert frames[-2].type == "conversation.state" and frames[-2].reply_to == "msg_1"
    assert sum(f.type == "agent.status" and f.phase == "done" for f in frames) == 1


def test_separate_source_handoff_prevents_unnamed_primary_creation():
    session = Session(); intent = task(); intent.update(new_source_name="MotorFlange")
    fake = FakeClient([dict(task=intent, response=dict(is_edit=False, is_assembly=False, bom=[], summary="Create flange"))])
    frames = run(session, request("Create a separate part named MotorFlange. No threads."), graph(session), fake)
    assert session.store.ledger.features == [] and session.preview is None
    assert frames[-2].handoff_name == "MotorFlange"
    assert "not supported" not in str(frames)


def test_mixed_work_stops_instead_of_offering_a_hole_only_preview():
    session = Session(); intent = task(); intent.update(adds_components=True, edits_source=True)
    fake = FakeClient([dict(task=intent, response=dict(is_edit=True, is_assembly=True, bom=[], summary="Resize hole"))])
    frames = run(session, request("Resize the holes and add smooth bolts"), graph(session), fake)
    assert session.preview is None
    assert "separate reviewed steps" in next(f.text for f in frames if f.type == "agent.message")


def test_renaming_plain_hole_as_tapped_cannot_bypass_capability_guard(plate_ledger):
    session = Session(primary_ledger_id=plate_ledger.project_id,
        stores={plate_ledger.project_id: LedgerStore(ledger=plate_ledger)})
    session.conversation.begin(request(), 0)
    session.conversation.task = task()
    candidate = session.snapshot()
    candidate[plate_ledger.project_id].features[1].name = "M6 Tapped Mounting Hole"
    with pytest.raises(CadenzaError, match="substitutes plain"):
        check_representation(session, candidate)
    session.conversation.task["thread_mode"] = "simplified"
    with pytest.raises(CadenzaError):
        check_representation(session, candidate)
    session.conversation.simplified_threads = True
    check_representation(session, candidate)
    assert session.snapshot()[plate_ledger.project_id].features[1].name == "Centre Hole"


def test_schema_envelope_preserves_refs_and_current_images():
    session = Session(); req = request("No threads; a plain hole only")
    session.conversation.begin(req, 0)
    fake = FakeClient([dict(response={"kind": "ok"}, task=task())])
    client = ConversationClient(fake, session.conversation, req, session)
    schema = {"type": "object", "$defs": {"X": {"type": "string"}}, "properties": {"x": {"$ref": "#/$defs/X"}}}
    result = asyncio.run(client.complete_json(stage="test", agent_card=AgentCard("test", "", schema), user=req.prompt, images=[]))
    assert result == {"kind": "ok"}
    envelope = fake.calls[0]["agent_card"].output_schema
    assert envelope["$defs"]["X"] == schema["$defs"]["X"]
    assert "ClarificationChoice" in envelope["$defs"]
    assert fake.calls[0]["images"] == []
    assert "$defs" in schema  # shared card not mutated


def test_protocol_roundtrip_and_strict_context_bounds():
    req = request()
    assert parse_client_message(req.model_dump_json()) == req
    session = Session();session.conversation.begin(req, 0)
    state = session.conversation.state(session, req.message_id)
    assert parse_server_message(state.model_dump_json()) == state
    with pytest.raises(ValidationError):
        ConversationControl(topic_id="x" * 81)
    with pytest.raises(ValidationError):
        TaskIntent.model_validate({**task(), "pending": ["x" * 121]})


@pytest.mark.parametrize("unified", [False, True])
def test_native_flange_conversation_cancel_apply_preserves_primary(unified, tmp_path, plate_ledger):
    from math import pi
    from cadenza_backend.parts.part_commands import prompt_part
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_contracts.messages import PartPrompt, PreviewDecision

    def feature(kind, name, parameters, origin):
        return dict(op="add_feature", kind=kind, name=name,
                    operation="subtract" if kind == "hole" else "add",
                    parameters=parameters, placement=dict(origin=origin, rotation_deg=[0, 0, 0]))
    specs = [
        ("local_stock", feature("cylinder", "Flange", dict(diameter=100, height=10), [0, 0, 0])),
        ("local_bore", feature("hole", "Centre bore", dict(diameter=24, through=True), [0, 0, 10])),
        ("local_mount", feature("hole", "Mounting hole", dict(diameter=6.5, through=True), [35, 0, 10])),
        ("local_pattern", dict(op="add_circular_pattern", name="Mounting pattern", target_local_id="local_mount", count=4, center_xy=[0, 0])),
    ]
    operations = [dict(op="create_step", local_id=label, feature=f) for label, f in specs]
    session = (Session(primary_ledger_id=plate_ledger.project_id, stores={plate_ledger.project_id: LedgerStore(ledger=plate_ledger)})
               if unified else Session())
    original = session.snapshot()
    req = PartPrompt(message_id="part_1", base_revision=0, name="MotorFlange",
        prompt="100 mm diameter flange, 10 mm thick, 24 mm central bore and four 6.5 mm mounting holes at radius 35. No threads.",
        creation_version=3, conversation=ConversationControl(topic_id="flange", new_topic=True))
    intent = task();intent.update(goal="Motor flange", new_source_name="MotorFlange", pending=["Review flange"])
    fake = FakeClient([dict(task=intent, response=dict(kind="proposal", description="MotorFlange", operations=operations, assumptions=[]))] * 2)
    invoke = lambda r, e, c: prompt_part(session, r, e, client=c)
    if unified:
        req = request("Create a separate part named MotorFlange. Make a circular plate 100 mm outside diameter and 10 mm thick, centred at X=0,Y=0 with bottom Z=0. Add a centred 24 mm diameter through bore. Add a 6.5 mm diameter through mounting hole at X=35,Y=0 and circular-pattern that hole around the Z axis through X=0,Y=0: four holes total including the original, 90 degrees apart over 360 degrees, radius 35 mm. Keep the centre bore separate. No fillets, chamfers, threads, joints or extra features.")
        req.conversation.version = 2
        req.conversation.part_creation_version = 3
        routing = dict(task=intent, response=dict(is_edit=False, is_assembly=False, bom=[], summary="Create flange"))
        proposal = {"input": fake.replies[0]}
        fake = FakeClient([routing, proposal, routing, proposal])
        invoke = graph(session)
    async def discard(_): pass
    frames = run(session, req, invoke, fake)
    candidate = session.preview
    assert candidate is not None and candidate.display_outcome is not None
    assert candidate.display_outcome.volume_mm3 == pytest.approx(pi * (50**2 - 12**2 - 4 * 3.25**2) * 10)
    assert sum(f.type == "agent.status" and f.phase == "done" for f in frames) == 1
    assert not any(f.type == "agent.message" and "creation button" in f.text for f in frames)
    from build123d import GeomType, import_step
    path = tmp_path / "MotorFlange.step"
    assert candidate.display_outcome.step is not None
    path.write_bytes(candidate.display_outcome.step)
    shape = import_step(path)
    assert shape.is_valid and len(shape.solids()) == 1
    assert tuple(shape.bounding_box().min) == pytest.approx((-50, -50, 0))
    assert tuple(shape.bounding_box().max) == pytest.approx((50, 50, 10))
    bores = [(f.axis_of_rotation.position.X, f.axis_of_rotation.position.Y, f.radius)
             for f in shape.faces() if f.geom_type == GeomType.CYLINDER and f.radius < 50]
    assert len(bores) == 5
    for expected in [(0, 0, 12), (35, 0, 3.25), (0, 35, 3.25), (-35, 0, 3.25), (0, -35, 3.25)]:
        assert sum(b == pytest.approx(expected) for b in bores) == 1
    assert session.snapshot() == original
    calls_before_duplicate = len(fake.calls)
    assert run(session, req, invoke, fake)[-1].type == "error"
    assert len(fake.calls) == calls_before_duplicate and session.preview is candidate
    asyncio.run(decide_preview(session, PreviewDecision(message_id="cancel", base_revision=0, preview_id=candidate.id, action="cancel"), discard))
    assert session.snapshot() == original
    assert session.conversation.turns[-1]["status"] == "cancelled"
    req = req.model_copy(update={"message_id": "part_2", "conversation": req.conversation.model_copy(update={"new_topic": False})})
    run(session, req, invoke, fake)
    asyncio.run(decide_preview(session, PreviewDecision(message_id="apply", base_revision=0, preview_id=session.preview.id, action="apply"), discard))
    assert session.conversation.turns[-1]["status"] == "applied"
    assert session.store.ledger.features == original[session.primary_ledger_id].features
    sources = [s.ledger for lid, s in session.stores.items() if lid not in original]
    assert len(sources) == 1 and sources[0].metadata.name == "MotorFlange"
    assert len(sources[0].features) == 4
    assert len(fake.calls) == (4 if unified else 2)
    accepted = session.snapshot()
    undo = session.stage_undo()
    assert undo is not None
    session.commit(undo[0], undo_index=undo[1])
    assert set(session.stores) == set(original)
    redo = session.stage_redo()
    assert redo is not None
    session.commit(redo, redo=True)
    assert set(session.stores) == set(accepted)
    assert session.stores[sources[0].project_id].ledger.features == sources[0].features
    from cadenza_backend.state.projects import ProjectRepository
    from cadenza_contracts.project import ProjectDocument
    document = ProjectDocument(name="Flange review", primary_ledger_id=session.primary_ledger_id,
        ledgers=session.snapshot(), history=session.history, redo=session.redo)
    repository = ProjectRepository(tmp_path / "flange.sqlite3")
    project_id, _ = repository.save(document, None, 0)
    restored, _ = ProjectRepository(repository.path).load(project_id)
    assert restored.ledgers == session.snapshot()


def test_component_requirement_cannot_be_satisfied_by_hole_only_edit(plate_ledger):
    session = Session(primary_ledger_id=plate_ledger.project_id,
        stores={plate_ledger.project_id: LedgerStore(ledger=plate_ledger)})
    session.conversation.begin(request(), 0)
    session.conversation.task = {**task(), "adds_components": True}
    with pytest.raises(CadenzaError, match="no placed components"):
        check_representation(session, session.snapshot())


def test_plain_hole_with_thread_label_has_deterministic_warning(plate_ledger):
    plate_ledger.features[1].name = "M6 tapped mounting hole"
    assert "no helical" in representation_warnings({plate_ledger.project_id: plate_ledger})[0]


def test_websocket_context_roundtrip_and_reconnect_invalidation(monkeypatch):
    from fastapi.testclient import TestClient
    from cadenza_backend import app as transport
    from cadenza_backend.agents.runtime.model_client import ModelClient
    from cadenza_contracts.messages import AgentStatus
    seen = []

    async def complete(self, **kwargs):
        seen.append(json.loads(kwargs["user"]))
        return dict(task=task(), response={"ok": True})

    async def handle(session, message_id, prompt, targets, emit, *, client, **kwargs):
        await client.complete_json(stage="test", agent_card=AgentCard("test", "", {"type": "object"}), user=prompt)
        await emit(AgentMessage(message_id=message_id, text="A: mounting holes; B: centre bore?", needs_clarification=True))
        await emit(AgentStatus(message_id=message_id, phase="done"))

    monkeypatch.setattr(ModelClient, "complete_json", complete)
    monkeypatch.setattr(transport.orchestrator, "handle_prompt", handle)
    with TestClient(transport.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "client.hello", "contract_version": "1.0.0"})
            ready = ws.receive_json()
            assert ready["conversation_version"] == 1
            for req in (request(), request("do the a", id="msg_2", new=False, reply="msg_1")):
                ws.send_json(req.model_dump(mode="json"))
                frames = []
                while not any(f["type"] == "conversation.state" for f in frames):
                    frames.append(ws.receive_json())
                assert frames[-1]["reply_to"] == req.message_id
                ws.receive_json()  # wrapper's final done
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "client.hello", "contract_version": "1.0.0", "session_id": ready["session_id"]})
            ws.receive_json()
            ws.send_json(request("A", id="msg_3", new=False, reply="msg_2").model_dump(mode="json"))
            assert ws.receive_json()["type"] == "error"
    assert len(seen) == 2
    assert seen[1]["current_request"] == "do the a"
    assert "mounting holes" in json.dumps(seen[1]["conversation"])


def test_targeted_production_wrapper_keeps_single_provider_attempt_limit(monkeypatch):
    from cadenza_backend.agents.runtime import model_client
    from cadenza_contracts.messages import PartPrompt
    callbacks = []
    def factory(**kwargs):
        callbacks.append(kwargs["before_request"])
        return object()
    monkeypatch.setattr(model_client, "ModelClient", factory)
    req = PartPrompt(message_id="part_1", base_revision=0, name="Flange", prompt="Plate",
        conversation=ConversationControl(topic_id="topic_test", new_topic=True))
    async def invoke(req, emit, client):
        callbacks[0]("test", "test")
        with pytest.raises(model_client.AIError, match="limit"):
            callbacks[0]("test", "test")
    run(Session(), req, invoke)
    assert len(callbacks) == 1


def test_model_cannot_authorize_simplified_threads_and_consent_is_scoped():
    session = Session(); intent = {**task(), "thread_mode": "simplified"}
    fake = FakeClient([dict(task=intent, response={"ok": True})] * 2)
    async def invoke(req, emit, client):
        await client.complete_json(stage="test", agent_card=AgentCard("test", "", {"type": "object"}), user=req.prompt)
        await emit(AgentMessage(message_id=req.message_id, text="Which simplified fastener length?", needs_clarification=True))
    first = run(session, request(), invoke, fake)
    assert first[-2].simplification_available is True
    assert session.conversation.simplified_threads is False
    reply = request("Use smooth shanks", id="msg_2", new=False, reply="msg_1")
    reply.conversation.simplified_threads = True
    run(session, reply, invoke, fake)
    assert session.conversation.simplified_threads is True
    assert "explicitly selected" in fake.calls[-1]["agent_card"].system_prompt
    session.conversation.begin(request("25 mm", id="msg_3", new=False, reply="msg_2"), 0)
    assert session.conversation.simplified_threads is True  # continuation of the same owned step
    session.conversation.accepted(1)
    assert session.conversation.simplified_threads is False
    forged = request(id="msg_forged", revision=1)
    forged.conversation.topic_id = "new_topic"
    forged.conversation.simplified_threads = True
    async def forbidden(*args): pytest.fail("Forged permission reached inference")
    frames = run(session, forged, forbidden)
    assert frames[-1].type == "error"


def test_unthreaded_and_clearance_labels_are_not_thread_substitutions(plate_ledger):
    session = Session(primary_ledger_id=plate_ledger.project_id,
        stores={plate_ledger.project_id: LedgerStore(ledger=plate_ledger)})
    session.conversation.begin(request("No threads; plain clearance holes"), 0)
    session.conversation.task = task()
    for name in ("Unthreaded mounting hole", "Thread clearance hole", "Untapped bore"):
        candidate = session.snapshot()
        candidate[plate_ledger.project_id].features[1].name = name
        check_representation(session, candidate)
        assert representation_warnings(candidate) == []


@pytest.mark.parametrize("answer_mode", ["choice", "custom", "typed"])
def test_unified_part_question_resumes_same_handler_without_handoff(answer_mode):
    session = Session()
    intent = {**task(), "new_source_name": "MotorFlange", "pending": ["Specify flange thickness"]}
    choices = [dict(id="thin", label="10 mm", answer="Make the flange 10 mm thick."),
               dict(id="thick", label="20 mm", answer="Make the flange 20 mm thick.")]
    fake = FakeClient([
        dict(task=intent, response=dict(is_edit=False, is_assembly=False, bom=[], summary="Flange")),
        dict(task={**intent, "clarification_choices": choices}, response=dict(kind="clarification", question="Which thickness: 10 mm or 20 mm?")),
        dict(task=intent, response=dict(kind="unsupported", reason="No geometry in this mocked continuation.")),
    ])
    req = request("Create a separate MotorFlange, diameter 100 mm; thickness either 10 or 20 mm.")
    req.conversation.version = 2
    first = run(session, req, graph(session), fake)
    assert len(fake.calls) == 2
    assert first[-2].handoff_name is None and first[-2].choices[0].id == "thin"
    assert session.conversation.part_name == "MotorFlange"
    prompt = choices[0]["answer"] if answer_mode == "choice" else "Actually 12 mm thick" if answer_mode == "custom" else "the first option"
    reply = request(prompt, id="msg_2", new=False, reply="msg_1")
    reply.conversation.version = 2
    if answer_mode == "choice":
        reply.conversation.choice_id = "thin"
    async def forbidden(*args):
        pytest.fail("Owned creation reply must not return to the general graph")
    frames = run(session, reply, forbidden, fake)
    assert len(fake.calls) == 3
    context = json.loads(fake.calls[-1]["user"])["conversation"]
    assert "diameter 100" in context["original_goal"]
    assert context["recent"][0]["choices"] == choices
    assert context["recent"][-1]["prompt"] == prompt
    assert not session.preview and not session.store.ledger.features
    assert sum(f.type == "agent.status" and f.phase == "done" for f in frames) == 1


@pytest.mark.parametrize("bad", ["unknown", "mismatch", "unowned", "revision", "target", "duplicate"])
def test_invalid_choice_is_rejected_before_inference(bad):
    from cadenza_contracts.messages import ClarificationChoice
    session = Session()
    req = request("Which thickness?"); req.conversation.version = 2
    async def ask(req, emit, client):
        client.choices = [ClarificationChoice(id="thin", label="10 mm", answer="10 mm")]
        await emit(AgentMessage(message_id=req.message_id, text="10 or 20 mm?", needs_clarification=True))
    run(session, req, ask, FakeClient([]))
    reply = request("10 mm", id="msg_2", new=False, reply="msg_1")
    reply.conversation.version = 2; reply.conversation.choice_id = "thin"
    if bad == "unknown": reply.conversation.choice_id = "foreign"
    if bad == "mismatch": reply.prompt = "20 mm"
    if bad == "unowned": reply.conversation.reply_to = None
    if bad == "revision": session.conversation.question_revision = 99
    if bad == "target": reply.active_ledger_ids = [session.primary_ledger_id]
    if bad == "duplicate": reply.message_id = "msg_1"
    before = deepcopy(session.conversation)
    async def forbidden(*args): pytest.fail("Invalid answer reached inference")
    frames = run(session, reply, forbidden, FakeClient([]))
    assert frames[-1].type == "error" and session.conversation == before


def test_choice_schema_bounds_and_duplicate_ids():
    from cadenza_contracts.messages import ClarificationChoice
    choice = dict(id="a", label="A", answer="First option")
    for updates in (dict(id=""), dict(label="x" * 121), dict(answer="x" * 501)):
        with pytest.raises(ValidationError): ClarificationChoice.model_validate({**choice, **updates})
    with pytest.raises(ValidationError):
        TaskIntent.model_validate({**task(), "clarification_choices": [choice, choice]})


def test_model_choice_cannot_grant_simplification_permission():
    session = Session()
    intent = {**task(), "thread_mode": "physical", "clarification_choices": [dict(id="permit", label="Allow", answer="Yes")]}
    fake = FakeClient([dict(task=intent, response=dict(is_edit=False, is_assembly=False, bom=[], summary="Threads"))])
    req = request("Create threaded hardware"); req.conversation.version = 2
    frames = run(session, req, graph(session), fake)
    assert frames[-2].choices == [] and frames[-2].simplification_available
    assert not session.conversation.simplified_threads and session.preview is None


def live_flange_fixture():
    return json.loads((Path(__file__).parent / "fixtures/provider_replays/conversation_flange_live.json").read_text(encoding="utf-8"))


def test_recorded_flange_reply_rejects_with_actionable_details_and_no_preview():
    fixture = live_flange_fixture()
    session = Session(); before = session.snapshot()
    req = request(fixture["prompt"])
    req.conversation.version = 2; req.conversation.part_creation_version = 3
    fake = FakeClient([fixture["architect_emit"], fixture["part_emit"]])
    frames = run(session, req, graph(session), fake)
    error = next(f for f in frames if f.type == "error")
    assert error.code == "AGENT_INVALID_OUTPUT"
    assert "pending.2: string_too_long" in error.detail
    assert session.snapshot() == before and session.preview is None
    part_request = json.loads(json.loads(fake.calls[-1]["user"])["current_request"])
    assert part_request["creation_version"] == 3
    assert "circular_pattern" in part_request["allowed_kinds"]
    assert len(fake.calls) == 2


def test_recorded_long_description_is_rejected_without_truncating_or_dropping_features():
    from cadenza_backend.agents.runtime.design_intents import INTENT
    raw = live_flange_fixture()["part_emit"]["input"]["response"]
    assert len(raw["description"]) == 540
    with pytest.raises(ValidationError) as error:
        INTENT.validate_python(raw)
    assert any(e["loc"] == ("proposal", "description") and e["type"] == "string_too_long" for e in error.value.errors())
    assert len(raw["operations"]) == 3  # The invalid recorded reply omitted the requested pattern.


def test_shortening_recorded_prose_cannot_turn_legacy_operations_into_a_complete_recipe():
    fixture = live_flange_fixture()
    reply = deepcopy(fixture["part_emit"])
    reply["input"]["task"]["pending"] = ["Review flange"]
    reply["input"]["response"]["description"] = "Incomplete legacy flange proposal"
    session = Session(); before = session.snapshot()
    req = request(fixture["prompt"])
    req.conversation.version = 2; req.conversation.part_creation_version = 3
    frames = run(session, req, graph(session), FakeClient([fixture["architect_emit"], reply]))
    error = next(f for f in frames if f.type == "error")
    assert error.code == "AGENT_INVALID_OUTPUT" and "operations" in error.detail
    assert session.snapshot() == before and session.preview is None


def test_pending_item_limit_is_visible_to_the_model():
    schema = TaskIntent.model_json_schema()
    assert schema["properties"]["pending"]["items"]["maxLength"] == 120


@pytest.mark.parametrize("wrapper", ["extra", "recursive", "result", "malformed"])
def test_envelope_normalization_is_single_exact_and_validated(wrapper):
    from cadenza_backend.agents.runtime.model_client import AIError
    session = Session(); req = request("Plain flange")
    session.conversation.begin(req, 0)
    valid = dict(response={"kind": "ok"}, task=task())
    raw = {"input": valid}
    if wrapper == "extra": raw["extra"] = True
    if wrapper == "recursive": raw = {"input": raw}
    if wrapper == "result": raw = {"result": valid}
    if wrapper == "malformed": raw = {"input": {"response": [], "task": task()}}
    client = ConversationClient(FakeClient([raw]), session.conversation, req, session)
    with pytest.raises(AIError):
        asyncio.run(client.complete_json(stage="test", agent_card=AgentCard("test", "", {"type": "object"}), user=req.prompt))
    assert session.preview is None


@pytest.mark.parametrize("owner", ["feature", "recipe", "assembly", "edge", "chamfer", "hollow", "floor", "boss", "bore"])
def test_empty_clarification_metadata_preserves_each_owners_schema(owner):
    from cadenza_backend.agents.runtime import design_intents
    from cadenza_backend.agents.assembly_editor import assembly_editor_client as assembly_intents
    from cadenza_backend.agents.runtime import edge_intents
    from cadenza_backend.agents.runtime import hollow_intents
    cards = {
        "feature": (design_intents.CARD,design_intents.INTENT),
        "recipe": (design_intents.RECIPE_CARD,design_intents.RECIPE_INTENT),
        "assembly": (assembly_intents.CARD,assembly_intents.INTENT),
        "edge": (edge_intents.CARD,edge_intents.INTENT),
        "chamfer": (edge_intents.CHAMFER_CARD,edge_intents.CHAMFER_INTENT),
        "hollow": (hollow_intents.CARD,hollow_intents.INTENT),
        "floor": (hollow_intents.FLOOR_CARD,hollow_intents.FLOOR_INTENT),
        "boss": (hollow_intents.BOSS_CARD,hollow_intents.BOSS_INTENT),
        "bore": (hollow_intents.BORE_CARD,hollow_intents.BORE_INTENT),
    }
    card, validator = cards[owner]
    s=Session();req=request();s.conversation.begin(req,0)
    raw=dict(task=task(),response=dict(kind="clarification",question="Which feature?",choices=[],choices_hint=None))
    client=ConversationClient(FakeClient([raw]),s.conversation,req,s)
    result=asyncio.run(client.complete_json(stage="machinist",agent_card=card,user=req.prompt))
    assert validator.validate_python(result).question=="Which feature?"
    assert result==dict(kind="clarification",question="Which feature?")
    # Normalization is not a substitute for the owning route's text bounds.
    maximum=card.output_schema["$defs"]["Clarification"]["properties"]["question"]["maxLength"]
    with pytest.raises(ValidationError): validator.validate_python({**result,"question":"x"*(maximum+1)})
