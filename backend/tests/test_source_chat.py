"""Source-chat admission and recorded response regression; no provider calls."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from cadenza_backend.design import design_prompts
from cadenza_backend.agents.runtime.design_intents import INTENT
from cadenza_backend.orchestration.conversation import run_conversation
from cadenza_backend.state.session import Session, LedgerStore
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt, ConversationControl


def flange():
    return Ledger.model_validate(dict(project_id="prj_flange", metadata=dict(name="MotorFlange"), features=[
        dict(id="feat_stock", kind="cylinder", name="Flange", parameters=dict(diameter=100, height=10)),
        dict(id="feat_bore", kind="hole", name="Centre bore", operation="subtract",
             parameters=dict(diameter=24, through=True), placement=dict(origin=[0, 0, 10])),
        dict(id="feat_mount", kind="hole", name="Mounting hole", operation="subtract",
             parameters=dict(diameter=6.5, through=True), placement=dict(origin=[35, 0, 10])),
        dict(id="feat_pattern", kind="circular_pattern", name="Mounting Hole Pattern", operation="subtract",
             parameters=dict(target_feature="feat_mount", count=4, radius=35, sweep_angle=360)),
    ]))


def session_for_flange():
    return Session(primary_ledger_id="prj_flange", stores={"prj_flange": LedgerStore(flange())})


def request(session, **updates):
    return DesignPrompt.model_validate(dict(message_id="chat_1", ledger_id="prj_flange", base_revision=session.revision,
        scope="source", source_chat=True, prompt="Make the plate 12 mm thick", **updates))


def proposal(operations=None):
    return dict(kind="proposal", description="Increase plate thickness to 12 mm", operations=operations or [
        dict(op="set_dimension", feature_id="feat_stock", parameter="height", value=12)])


def task(**updates):
    return dict(goal="Edit MotorFlange", pending=[], thread_mode="none", new_source_name="",
                adds_components=False, edits_source=True, **updates)


async def turn(session, req, reply):
    frames = []
    async def emit(frame): frames.append(frame)
    client = SimpleNamespace(complete_json=AsyncMock(return_value=reply))
    await run_conversation(session, req, emit,
        lambda r, e, c: design_prompts.handle_design_prompt(session, r, e, client=c), client=client)
    return frames, client


def hole_turn(session, mid, text, target, *, reply=None, choice=None, value=8):
    req = request(session, conversation=ConversationControl(version=2, topic_id="holes",
        new_topic=mid == "first", reply_to=reply, choice_id=choice))
    req.message_id, req.prompt = mid, text
    response = proposal([dict(op="set_dimension", feature_id=target, parameter="diameter", value=value)])
    response["description"] = "Change hole diameter"
    return turn(session, req, dict(task=task(), response=response))


@pytest.mark.parametrize("prompt,target", [
    ("Change that hole to 8 mm", "feat_mount"), ("Change that hole to 8 mm", "feat_bore"),
    ("Change the mounting hole to 8 mm", "feat_bore"), ("Change the mounting hole to 8 mm", "feat_mount"),
    ("Change the center bore to 8 mm", "feat_mount"), ("Change only one mounting hole to 8 mm", "feat_mount"),
])
def test_ambiguous_or_conflicting_target_never_builds(monkeypatch, prompt, target):
    s = session_for_flange()
    build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    frames, _ = asyncio.run(hole_turn(s, "first", prompt, target))
    build.assert_not_called()
    assert frames[-2].question and frames[-2].reply_to == "first"
    assert not s.preview and not s.history


def test_pattern_confirmation_is_bound_to_the_offered_target(monkeypatch):
    s = session_for_flange()
    build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    frames, _ = asyncio.run(hole_turn(s, "first", "Change all 3 mounting holes to 8 mm", "feat_mount"))
    build.assert_not_called()
    assert len(frames[-2].choices) == 1 and "all 4" in frames[-2].question
    asyncio.run(hole_turn(s, "ok", "yes", "feat_mount", reply="first"))
    assert build.await_args.kwargs["verification_scope"] == ("prj_flange", "feat_mount")


def test_opposite_side_requires_a_reference(monkeypatch):
    s = session_for_flange()
    build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    req = request(s, conversation=ConversationControl(version=2, topic_id="holes", new_topic=True))
    req.prompt = "Add another hole on the opposite side"
    result = proposal([dict(op="add_feature", kind="hole", operation="subtract", name="Copy",
        placement=dict(origin=[-20, 0, 10], rotation_deg=[0, 0, 0]), parameters=dict(diameter=5, through=True))])
    frames, _ = asyncio.run(turn(s, req, dict(task=task(), response=result)))
    build.assert_not_called()
    assert "reference plane" in frames[-2].question


def test_duplicate_hole_names_require_selection_and_free_text_resolves_unique_name(monkeypatch):
    s = session_for_flange()
    build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    s.store.ledger.features[2].name = "Centre bore"
    frames, _ = asyncio.run(hole_turn(s, "first", "Change centre bore to 8 mm", "feat_bore"))
    assert frames[-2].question and len(frames[-2].choices) == 2
    build.assert_not_called()
    s = session_for_flange()
    asyncio.run(hole_turn(s, "first", "Change that hole to 8 mm", "feat_mount"))
    asyncio.run(hole_turn(s, "answer", "The centre bore", "feat_bore", reply="first"))
    assert build.await_args.kwargs["verification_scope"] == ("prj_flange", "feat_bore")


def test_server_choices_pin_reply_and_block_substitution(monkeypatch):
    s = session_for_flange()
    build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    frames, _ = asyncio.run(hole_turn(s, "first", "Change that hole to 8 mm", "feat_bore"))
    choices = frames[-2].choices
    assert len(choices) == 2
    assert "24 mm" in choices[0].label and "6.5 mm" in choices[1].label and "4" in choices[1].label
    chosen = choices[1]
    frames, _ = asyncio.run(hole_turn(s, "second", chosen.answer, "feat_bore", reply="first", choice=chosen.id))
    build.assert_not_called()
    assert frames[-2].question
    choice = next(c for c in frames[-2].choices if "6.5 mm" in c.label)
    asyncio.run(hole_turn(s, "third", choice.answer, "feat_mount", reply="second", choice=choice.id))
    assert build.await_args.kwargs["verification_scope"] == ("prj_flange", "feat_mount")


def test_native_applied_target_and_pattern_scope(tmp_path):
    from build123d import GeomType, import_step
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_contracts.messages import PreviewDecision

    async def scenario():
        s = session_for_flange()
        before = s.snapshot()
        async def decide(action):
            await decide_preview(s, PreviewDecision(message_id=action, base_revision=s.revision,
                preview_id=s.preview.id, action=action), AsyncMock())
        frames, _ = await hole_turn(s, "first", "Change that hole to 8 mm", "feat_mount")
        choice = next(c for c in frames[-2].choices if "6.5 mm" in c.label)
        await hole_turn(s, "answer", choice.answer, "feat_mount", reply="first", choice=choice.id)
        assert s.preview and s.snapshot() == before
        path = tmp_path / "mount.step"
        path.write_bytes(s.preview.outcome.step)
        solid = import_step(path)
        diameters = sorted(f.radius * 2 for f in solid.faces() if f.geom_type == GeomType.CYLINDER)
        assert diameters == pytest.approx([8, 8, 8, 8, 24, 100])
        await decide("cancel")
        assert s.snapshot() == before and not s.conversation.applied_feature
        await hole_turn(s, "bore", "Set the centre bore to 26 mm", "feat_bore", value=26)
        await decide("apply")
        accepted = s.snapshot()
        assert s.store.ledger.features[1].parameters.diameter == 26
        frames, client = await hole_turn(s, "again", "Make that hole 28 mm", "feat_bore", value=28)
        assert s.preview and s.snapshot() == accepted, frames
        context = json.loads(json.loads(client.complete_json.call_args.kwargs["user"])["current_request"])
        assert context["edit_scope"]["applied_feature_id"] == "feat_bore"
        await decide("cancel")
        frames, _ = await hole_turn(s, "wrong", "Make that hole 28 mm", "feat_mount", value=28)
        assert not s.preview and frames[-2].question
        undo, index = s.stage_undo()
        s.commit(undo, undo_index=index)
        assert not s.conversation.applied_feature
        s.commit(s.stage_redo(), redo=True)
        assert not s.conversation.applied_feature
    asyncio.run(scenario())


def test_source_chat_resolves_one_feature_and_passes_verification_scope(monkeypatch):
    s = session_for_flange(); before = s.snapshot(); build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    client = SimpleNamespace(complete_json=AsyncMock(return_value=proposal()))
    asyncio.run(design_prompts.handle_design_prompt(s, request(s), AsyncMock(), client=client))
    assert build.call_args.kwargs["verification_scope"] == ("prj_flange", "feat_stock")
    assert build.call_args.args[1].operations[0].value == 12
    assert s.snapshot() == before


@pytest.mark.parametrize("operations", [
    [dict(op="set_dimension", feature_id="feat_stock", parameter="height", value=12),
     dict(op="set_dimension", feature_id="feat_bore", parameter="diameter", value=30)],
    [dict(op="set_dimension", feature_id="feat_stock", parameter="height", value=12),
     dict(op="add_feature", kind="box", name="Extra", operation="add", parameters=dict(length=2,width=2,height=2),
          placement=dict(origin=[0,0,0],rotation_deg=[0,0,0]))],
])
def test_multiple_targets_and_mixed_additions_clarify_without_build(monkeypatch, operations):
    s = session_for_flange(); build = AsyncMock(); emit = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    asyncio.run(design_prompts.handle_design_prompt(s, request(s), emit,
        client=SimpleNamespace(complete_json=AsyncMock(return_value=proposal(operations)))))
    build.assert_not_called()
    assert any(getattr(c.args[0], "needs_clarification", False) for c in emit.call_args_list)


def test_foreign_target_is_not_admitted(monkeypatch):
    s = session_for_flange(); build = AsyncMock()
    monkeypatch.setattr(design_prompts, "handle_design_command", build)
    with pytest.raises(CadenzaError, match="not an editable feature"):
        asyncio.run(design_prompts.handle_design_prompt(s, request(s), AsyncMock(),
            client=SimpleNamespace(complete_json=AsyncMock(return_value=proposal([
                dict(op="set_dimension",feature_id="feat_foreign",parameter="height",value=12)])))))
    build.assert_not_called()


def test_recorded_b3_i19_becomes_specific_capability_reply_without_geometry():
    fixture = json.loads((Path(__file__).parent / "fixtures/provider_replays/conversation_fastener_rejected.json").read_text())
    raw = fixture["emit"]; inner = raw["$PARAMETER_NAME"]
    assert len(inner["response"]["reason"]) == 576
    assert INTENT.validate_python(inner["response"]).kind == "unsupported"
    s = session_for_flange(); before = s.snapshot()
    req = request(s, conversation=ConversationControl(version=2, topic_id="topic", new_topic=True))
    req.source_chat=False; req.feature_id="feat_pattern"; req.message_id="b3_i19"; req.prompt=fixture["prompt"]
    frames, _ = asyncio.run(turn(s, req, raw))
    assert not any(f.type == "error" for f in frames)
    assert any(f.type == "agent.message" and "threads are not supported" in f.text for f in frames)
    assert frames[-2].simplification_available
    assert sum(f.type == "agent.status" and f.phase == "done" for f in frames) == 1
    assert s.snapshot() == before and s.preview is None


def test_fastener_design_questions_keep_context_before_representation_consent():
    s = session_for_flange(); before = s.snapshot()
    req = request(s, conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    req.prompt="Inside the mounding hole add a screw and a bolt below, with threads in the screw and hole"
    choices=[dict(id="clearance",label="Bolt and nut",answer="Use a bolt through the clearance hole with a nut underneath."),
             dict(id="tapped",label="Screw into flange",answer="Use a screw threaded directly into the flange.")]
    intent={**task(), "thread_mode":"physical", "adds_components":True, "clarification_choices":choices}
    frames,_=asyncio.run(turn(s,req,dict(task=intent,response=dict(kind="clarification",question="Bolt through the clearance hole with a nut, or screw threaded directly into the flange?"))))
    assert frames[-2].choices[1].id == "tapped" and not frames[-2].simplification_available
    req=req.model_copy(update=dict(message_id="chat_2",prompt=choices[1]["answer"],conversation=ConversationControl(
        version=2,topic_id="topic",reply_to="chat_1",choice_id="tapped")))
    frames,client=asyncio.run(turn(s,req,dict(task={**intent,"clarification_choices":[]},response=dict(kind="clarification",
        question="One mounting hole or all four? The centre bore will remain separate."))))
    context=json.loads(client.complete_json.call_args.kwargs["user"])["conversation"]
    assert "mounding" in context["original_goal"]
    assert frames[-2].question.startswith("One mounting hole")
    assert s.snapshot()==before and s.preview is None


@pytest.mark.parametrize("bad,detail", [
    ({"wrong":{}},"envelope"),
    (dict(task=task(),response=dict(kind="unsupported",reason="x"*1001)),"unsupported.reason: string_too_long"),
    (dict(task=task(),response=proposal([dict(op="unknown")])),"union_tag_invalid"),
    (dict(task={**task(),"pending":["x"*121]},response=proposal()),"pending.0: string_too_long"),
])
def test_rejection_keeps_reason_and_next_turn_usable(bad,detail):
    s=session_for_flange();before=s.snapshot()
    req=request(s,conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    frames,_=asyncio.run(turn(s,req,bad))
    error=next(f for f in frames if f.type=="error")
    assert error.code=="AGENT_INVALID_OUTPUT" and detail in error.detail and error.message_id=="chat_1"
    assert "Retry" in error.message and frames[-1].phase=="done"
    req=req.model_copy(update=dict(message_id="chat_2",conversation=ConversationControl(version=2,topic_id="topic")))
    frames,_=asyncio.run(turn(s,req,dict(task=task(),response=dict(kind="clarification",question="Which mounting hole?"))))
    assert frames[-2].reply_to=="chat_2"
    assert s.snapshot()==before and s.preview is None


def test_native_thickness_preview_preserves_bores_and_only_changes_stock(tmp_path):
    import math
    from build123d import GeomType, import_step
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_contracts.messages import PreviewDecision
    s=session_for_flange(); before=s.snapshot()
    req=request(s,conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    frames,_=asyncio.run(turn(s,req,dict(task=task(),response=proposal())))
    assert not any(f.type=="error" for f in frames), frames
    candidate=s.preview
    assert candidate is not None
    changed=candidate.ledgers["prj_flange"]
    assert changed.features[1:]==before["prj_flange"].features[1:]
    expected=before["prj_flange"].features[0].model_copy(deep=True)
    expected.parameters.height=12
    assert changed.features[0]==expected
    path=tmp_path/"thicker.step"; path.write_bytes(candidate.outcome.step)
    solid=import_step(path)
    assert solid.is_valid and len(solid.solids())==1
    assert solid.volume==pytest.approx(math.pi*(2500-144-4*3.25**2)*12)
    assert tuple(solid.bounding_box().min)==pytest.approx((-50,-50,0))
    assert tuple(solid.bounding_box().max)==pytest.approx((50,50,12))
    bores=[f for f in solid.faces() if f.geom_type==GeomType.CYLINDER and f.radius<50]
    assert len(bores)==5
    for f in bores:
        assert f.bounding_box().min.Z==pytest.approx(0)
        assert f.bounding_box().max.Z==pytest.approx(12)
    async def emit(_): pass
    asyncio.run(decide_preview(s,PreviewDecision(message_id="apply",base_revision=0,preview_id=candidate.id,action="apply"),emit))
    assert s.store.ledger.features==changed.features and s.revision==1
    undo,index=s.stage_undo();s.commit(undo,undo_index=index)
    assert s.store.ledger.features==before["prj_flange"].features
    s.commit(s.stage_redo(),redo=True)
    assert s.store.ledger.features==changed.features


def test_source_chat_new_part_routes_without_modifying_selected_source(monkeypatch):
    from cadenza_backend.parts import part_commands
    s=session_for_flange();before=s.snapshot(); calls=[]
    async def capture(session,req,emit,client): calls.append(req)
    monkeypatch.setattr(part_commands,"prompt_part",capture)
    req=request(s,conversation=ConversationControl(version=2,topic_id="topic",new_topic=True,part_creation_version=3))
    req.prompt="Create a separate part named Cap"
    frames,_=asyncio.run(turn(s,req,dict(task={**task(),"new_source_name":"Cap","edits_source":False},
        response=dict(kind="unsupported",reason="Route separate source"))))
    assert len(calls)==1 and calls[0].name=="Cap" and calls[0].creation_version==3
    assert not any(f.type=="error" for f in frames)
    assert s.snapshot()==before


@pytest.mark.parametrize("single_only", [False, True])
def test_shared_source_chat_cannot_apply_without_explicit_consent(monkeypatch, single_only):
    s=session_for_flange()
    root=Ledger.model_validate(dict(project_id="prj_root",assembly=dict(components=[
        dict(id="comp_left",sub_assembly_id="prj_flange"),dict(id="comp_right",sub_assembly_id="prj_flange")])))
    s.stores["prj_root"]=LedgerStore(root);s.primary_ledger_id="prj_root"
    build=AsyncMock();monkeypatch.setattr(design_prompts,"handle_design_command",build)
    req=request(s,conversation=ConversationControl(version=2,topic_id="topic",new_topic=True),
                edit_context=dict(shared_source_confirmed=single_only, component_path=["comp_left"]))
    if single_only:
        req.prompt = "Make only this part 12 mm thick"
    frames,_=asyncio.run(turn(s,req,dict(task=task(),response=proposal())))
    build.assert_not_called()
    expected = "Make independent" if single_only else "Confirm shared geometry"
    assert any(f.type=="agent.message" and expected in f.text for f in frames)


CLARIFICATION_CASES = json.loads((Path(__file__).parent / "fixtures/provider_replays/conversation_clarification_extras.json").read_text())["cases"]
MOUNTING_CASES = json.loads((Path(__file__).parent / "fixtures/provider_replays/conversation_mounting_envelopes.json").read_text(encoding="utf-8"))["cases"]
HOLE_CASES = json.loads((Path(__file__).parent / "fixtures/provider_replays/conversation_hole_clarifications.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", HOLE_CASES, ids=lambda c: c["request_id"])
def test_recorded_hole_clarification_can_be_answered_and_previewed(case):
    async def scenario():
        session = session_for_flange()
        before = session.snapshot()
        req = request(session, conversation=ConversationControl(version=2, topic_id="hole", new_topic=True))
        req.prompt, req.message_id = case["prompt"], case["request_id"]
        frames, _ = await turn(session, req, case["emit"])
        state = frames[-2]
        assert state.reply_to == req.message_id
        assert state.question and not any(frame.type == "error" for frame in frames)
        assert session.snapshot() == before and session.preview is None
        choice = next(c for c in state.choices if c.id == "through_top")
        answer = request(session, conversation=ConversationControl(version=2, topic_id="hole",
            reply_to=state.reply_to, choice_id=choice.id))
        answer.message_id, answer.prompt = "hole_answer", choice.answer
        reply = dict(task=task(), response=dict(kind="proposal", description="Add top through hole", operations=[
            dict(op="add_feature", kind="hole", name="New through hole", operation="subtract",
                placement=dict(origin=[10, 20, 10], rotation_deg=[0, 0, 0]),
                parameters=dict(diameter=10, through=True))]))
        frames, _ = await turn(session, answer, reply)
        assert not any(frame.type == "error" for frame in frames), frames
        assert session.preview and session.preview.outcome.step
        features = session.preview.ledgers["prj_flange"].features
        assert features[:-1] == before["prj_flange"].features
        assert features[-1].kind == "hole" and features[-1].parameters.through
        assert features[-1].parameters.diameter == 10 and features[-1].placement.origin == [10, 20, 10]
        assert session.snapshot() == before

    asyncio.run(scenario())


@pytest.mark.parametrize("case", MOUNTING_CASES, ids=lambda c: c["request_id"])
def test_recorded_mounting_envelopes_reach_the_through_bolt_choice(case):
    session = session_for_flange()
    session.primary_ledger_id = "prj_root"
    session.stores["prj_root"] = LedgerStore(Ledger.model_validate({"project_id": "prj_root"}))
    before = session.snapshot()
    req = request(session, conversation=ConversationControl(version=2, topic_id="mounting", new_topic=True))
    req.prompt = case["prompt"]
    frames, client = asyncio.run(turn(session, req, case["emit"]))
    assert not any(frame.type == "error" for frame in frames), frames
    assert frames[-2].question and "bolt_nut" in [choice.id for choice in frames[-2].choices]
    user_context = json.loads(client.complete_json.call_args.kwargs["user"])
    source_context = user_context["current_request"]
    assert '"mounting_hardware_planner": true' in source_context
    assert session.snapshot() == before and session.preview is None


@pytest.mark.parametrize("wrap", [
    lambda output: {"query": output},
    lambda output: {"arguments": output},
    lambda output: {"unrecognized_wrapper": output},
    lambda output: {**output, "jsonSchema": {"response": {"kind": "clarification", "question": "..."}}},
    lambda output: {"args": json.dumps(output)},
    lambda output: {"response": output["response"], **output["task"]},
])
def test_recorded_mounting_wrappers_never_enable_geometry_proposals(wrap):
    session = session_for_flange()
    req = request(session, conversation=ConversationControl(version=2, topic_id="mounting", new_topic=True))
    frames, _ = asyncio.run(turn(session, req, wrap({"response": proposal(), "task": task()})))
    assert any(frame.type == "error" and frame.code == "AGENT_INVALID_OUTPUT" for frame in frames)
    assert session.preview is None


@pytest.mark.parametrize("case", CLARIFICATION_CASES, ids=lambda c: c["request_id"])
def test_recorded_clarification_extras_reach_question_and_keep_canonical_choices(case):
    s = session_for_flange(); before = s.snapshot(); original = json.dumps(case, sort_keys=True)
    req = request(s, conversation=ConversationControl(version=2, topic_id="topic", new_topic=True))
    req.prompt = case["prompt"]; req.message_id = case["request_id"]
    frames, _ = asyncio.run(turn(s, req, case["emit"]))
    assert not any(f.type == "error" for f in frames), frames
    inner = case["emit"]["$PARAMETER_NAME"]
    question = frames[-2]
    assert question.question == inner["response"]["question"]
    assert [c.model_dump() for c in question.choices] == inner["task"]["clarification_choices"]
    assert question.reply_to == req.message_id and not question.simplification_available
    assert not s.conversation.simplified_threads
    assert sum(f.type == "agent.status" and f.phase == "done" for f in frames) == 1
    assert s.snapshot() == before and s.preview is None
    assert json.dumps(case, sort_keys=True) == original


def test_invalid_result_does_not_replace_previous_task_before_valid_retry():
    s = session_for_flange(); s.conversation.topic_id = "topic"
    prior = {**task(), "goal": "Previously validated task"}; s.conversation.task = prior.copy()
    req = request(s, conversation=ConversationControl(version=2, topic_id="topic"))
    bad = dict(task={**task(), "goal": "Unvalidated replacement"},
               response=dict(kind="clarification", question="Which hole?", operations=[{"op":"remove_feature"}]))
    frames, _ = asyncio.run(turn(s, req, bad))
    assert next(f for f in frames if f.type == "error").code == "AGENT_INVALID_OUTPUT"
    assert s.conversation.task == prior and frames[-2].goal == prior["goal"]
    assert s.conversation.turns[-1]["status"] == "failed"
    req = req.model_copy(update=dict(message_id="chat_2"))
    frames, _ = asyncio.run(turn(s, req, dict(task=task(), response=dict(kind="clarification", question="Which hole?"))))
    assert frames[-2].reply_to == "chat_2" and frames[-2].goal == "Edit MotorFlange"


def test_rejected_metadata_cannot_evict_previous_conversation():
    s = session_for_flange(); s.conversation.topic_id = "topic"; s.conversation.task = task()
    s.conversation.turns = [dict(request_id=f"old_{i}", prompt="p"*1300, response="r"*400,
                                 status="responded", revision=0) for i in range(6)]
    old_ids = [t["request_id"] for t in s.conversation.turns]
    req = request(s, conversation=ConversationControl(version=2,topic_id="topic"))
    invalid_task = {**task(), "goal":"g"*600,"pending":["p"*120]*8}
    response = dict(kind="clarification",question="Which hole?",choices=["Not a valid choice"])
    frames, _ = asyncio.run(turn(s,req,dict(task=invalid_task,response=response)))
    assert any(f.type=="error" for f in frames)
    assert [t["request_id"] for t in s.conversation.turns] == old_ids + [req.message_id]
    assert s.conversation.task==task()


@pytest.mark.parametrize("extra", [
    {"choices_hint": "Use M6"}, {"choices_hint": []}, {"choices": None},
    {"choices": [{"id":"different","label":"Different","answer":"Different"}]},
    {"options": []}, {"operations": []}, {"patch": []},
])
def test_clarification_normalization_does_not_drop_unknown_or_substantive_fields(extra):
    s = session_for_flange(); before = s.snapshot()
    req = request(s, conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    response = dict(kind="clarification", question="Which mounting hole?", **extra)
    frames, _ = asyncio.run(turn(s,req,dict(task=task(),response=response)))
    error = next(f for f in frames if f.type == "error")
    assert error.code == "AGENT_INVALID_OUTPUT" and "extra_forbidden" in error.detail
    assert s.snapshot() == before and not s.preview and frames[-2].choices == []


def test_proposal_extras_are_never_normalized():
    s = session_for_flange(); req = request(s, conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    frames, _ = asyncio.run(turn(s,req,dict(task=task(),response={**proposal(),"choices":[]})))
    assert "proposal.choices: extra_forbidden" in next(f.detail for f in frames if f.type=="error")
    assert not s.preview


@pytest.mark.parametrize("mode", ["choice", "custom"])
def test_recorded_choice_answer_cannot_authorize_simplification(mode):
    case = CLARIFICATION_CASES[0]; s = session_for_flange(); before = s.snapshot()
    req = request(s, conversation=ConversationControl(version=2,topic_id="topic",new_topic=True))
    frames, _ = asyncio.run(turn(s,req,case["emit"]))
    choice = frames[-2].choices[0]
    # The real model's answer includes permission not stated by its label.
    assert "acceptable" in choice.answer
    answer = choice.answer if mode == "choice" else "A bolt with a nut underneath"
    req = req.model_copy(update=dict(message_id="chat_2",prompt=answer,conversation=ConversationControl(
        version=2,topic_id="topic",reply_to="chat_1",choice_id=choice.id if mode=="choice" else None)))
    frames, client = asyncio.run(turn(s,req,dict(task={**task(),"thread_mode":"simplified"},response=proposal())))
    assert frames[-2].simplification_available and frames[-2].question
    assert not s.conversation.simplified_threads
    assert s.snapshot() == before and not s.preview
    context = json.loads(client.complete_json.call_args.kwargs["user"])["conversation"]
    assert context["recent"][0]["response"] == case["emit"]["$PARAMETER_NAME"]["response"]["question"]


@pytest.mark.parametrize("case", CLARIFICATION_CASES, ids=lambda c: c["request_id"])
@pytest.mark.parametrize("provider", ["anthropic", "deepseek", "openrouter"])
def test_recorded_payload_through_real_provider_adapter_and_handler(monkeypatch, case, provider):
    import anthropic
    import httpx
    from cadenza_backend.agents.runtime.model_client import ModelClient
    s = session_for_flange(); before = s.snapshot(); sent = []
    raw = case["emit"]
    async def create(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(stop_reason="tool_use",usage=None,content=[
            SimpleNamespace(type="tool_use",name="emit",input=raw)])
    monkeypatch.setattr(anthropic,"AsyncAnthropic",lambda **kwargs: SimpleNamespace(
        messages=SimpleNamespace(create=create),close=AsyncMock()))
    original_http = httpx.AsyncClient
    def respond(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200,json=dict(choices=[dict(finish_reason="stop",message=dict(content=json.dumps(raw)))]))
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kwargs: original_http(transport=httpx.MockTransport(respond),**kwargs))
    client = ModelClient()
    client.s = client.s.model_copy(update=dict(anthropic_api_key="fixture",deepseek_api_key="fixture",openrouter_api_key="fixture",
        model_machinist=f"{provider}:fixture"))
    req = request(s,conversation=ConversationControl(version=2,topic_id="topic",new_topic=True));req.prompt=case["prompt"]
    frames=[]
    async def emit(f): frames.append(f)
    asyncio.run(run_conversation(s,req,emit,lambda r,e,c: design_prompts.handle_design_prompt(s,r,e,client=c),client=client))
    assert len(sent)==1 and not any(f.type=="error" for f in frames),frames
    if provider=="anthropic":
        tool=sent[0]["tools"][0]; schema=tool["input_schema"]
        assert "clarification" in tool["description"]
        instruction=sent[0]["system"][0]["text"]
    else:
        instruction=sent[0]["messages"][0]["content"]
        prompt=sent[0]["messages"][1]["content"][-1]["text"]
        schema=json.loads(prompt.split("JSON Schema:\n",1)[1])
    assert set(schema["properties"])=={"response","task"} and schema["additionalProperties"] is False
    clarification=schema["$defs"]["Clarification"]
    assert set(clarification["properties"])=={"kind","question"} and clarification["additionalProperties"] is False
    assert clarification["properties"]["question"]["maxLength"]==1000
    assert "clarification_choices" in schema["properties"]["task"]["properties"]
    assert "task.clarification_choices" in instruction and "separate simplification checkbox" in instruction
    assert len(frames[-2].choices)==3 and s.snapshot()==before and not s.preview
