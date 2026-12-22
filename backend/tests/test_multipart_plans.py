"""Offline reviewed planning: model outputs are fixtures, never live accuracy evidence."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from cadenza_backend.assembly import multipart_plans as plans
from cadenza_backend.assembly import multipart_commands as commands
from cadenza_backend.agents.multipart_planner import multipart_planner_client as intents
from cadenza_backend.agents.runtime.model_client import AIError, AIProviderError, AIRefused, AINotConfigured
from cadenza_backend.state.session import Session
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.messages import MultipartPrompt, PreviewDecision
from cadenza_contracts.multipart_commands import MultipartPlanDecision, MultipartPlanResponse, MultipartPlanReady
from .test_multipart_creation import fixture_request, discard


def request(session, **changes):
    return MultipartPrompt.model_validate(dict(message_id="ask", primary_ledger_id=session.primary_ledger_id,
        base_revision=session.revision, mode="initialize", prompt="Create the specified TestFixture") | changes)


def proposal(session) -> dict[str, Any]:
    return dict(kind="proposal", description="Three parts, four placed instances; the spacers share one source.",
        plan=fixture_request(session).model_dump(mode="json", include={"target", "sources", "instances"}), assumptions=[])


def client(result):
    return SimpleNamespace(complete_json=AsyncMock(return_value=result))


async def interpret(session, output, owner, *, req=None, emit=discard):
    provider = client(output)
    run = plans.start_planning(session, req or request(session), emit, owner, client=provider)
    assert run.task
    await run.task
    return provider


def decision(session, action="generate", **changes):
    assert session.multipart_plan
    return MultipartPlanDecision.model_validate(dict(message_id="decide", primary_ledger_id=session.primary_ledger_id,
        base_revision=session.revision, plan_id=session.multipart_plan.plan_id, action=action) | changes)


def test_collision_keeps_review_and_requires_permission_for_native_retry():
    from cadenza_backend.design.edit_preview import decide_preview

    async def scenario():
        session, owner, frames = Session(), object(), []
        before = session.snapshot()
        raw = proposal(session)
        raw["plan"]["instances"][-1]["placement"]["origin"][2] = 20
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, raw, owner)
        original = session.multipart_plan
        await plans.decide(session, decision(session), emit, owner)
        await session.multipart_run.task
        assert session.multipart_plan and not session.preview, frames[-2:]
        question = frames[-1]
        assert question.revised_from == original.plan_id and question.result.conflict
        assert "Cap" in question.result.conflict.question and "Spacer" in question.result.conflict.question
        assert session.multipart_plan.turns == original.turns and session.snapshot() == before
        with pytest.raises(CadenzaError):
            await plans.decide(session, decision(session, plan_id=original.plan_id), emit, owner)
        with pytest.raises(CadenzaError):
            await plans.decide(session, decision(session), emit, object())
        fit = dict(lower="instance_left", upper="instance_cap", axis="Z", movable="instance_cap",
                   lower_tolerance=0.1, upper_tolerance=0.2)
        # Both spacers have the same height. Use the actual pair returned by the kernel.
        fit["lower"] = next(k for k in question.result.conflict.instances if k != "instance_cap")
        await plans.decide(session, decision(session, fit=fit), emit, owner)
        await session.multipart_run.task
        preview = session.preview
        assert preview and preview.outcome.step and session.snapshot() == before, frames[-2:]
        assert preview.message.prompt == original.turns[0][1]
        checks = " ".join(preview.message.checks)
        assert "20 mm to 38 mm" in preview.message.summary and "minimum -0.3 mm" in checks
        assert preview.ledgers[session.primary_ledger_id].assembly.components[-1].placement.origin[2] == pytest.approx(38)
        provider.complete_json.assert_awaited_once()
        await decide_preview(session, PreviewDecision(message_id="cancel", base_revision=0,
            preview_id=preview.id, action="cancel"), discard)
        assert not session.preview and session.snapshot() == before and not session.history
    asyncio.run(scenario())


def test_generation_keeps_question_and_answer_in_review_prompt(monkeypatch):
    async def scenario():
        session, owner = Session(), object()
        await interpret(session, dict(kind="clarification", question="Spacer height?"), owner)
        await interpret(session, proposal(session), owner, req=request(session, message_id="answer",
            prompt="30 mm", reply_to=session.multipart_plan.plan_id))
        captured = {}
        monkeypatch.setattr(commands, "start_run", lambda *args, **kwargs: captured.update(kwargs))
        await plans.decide(session, decision(session), discard, owner)
        assert captured["prompt"].splitlines() == [request(session).prompt, "Question: Spacer height?", "Answer: 30 mm"]
    asyncio.run(scenario())


def test_fit_limits_and_permission():
    from cadenza_backend.assembly import multipart_recovery as recovery
    from cadenza_contracts.multipart_commands import PlacementFit
    request = fixture_request(Session())
    boxes = {key: {"min": [-50, -30, 0], "max": [50, 30, 8]} for key in ("source_base", "source_cap")}
    fit = PlacementFit(lower="instance_base", upper="instance_cap", axis="Z")
    ready = SimpleNamespace(plan=request, fixed_geometry=False, conflict=None)
    report = " ".join(recovery.fit_report(request, boxes, fit))
    assert "gap 30 mm" in report and "unchecked" in report
    request.instances[-1].placement.origin[2] = 8
    assert "Flat box faces touch." in recovery.fit_report(request, boxes, fit)
    request.instances[-1].placement.origin[0] = 110
    assert "No shared face area between these boxes." in recovery.fit_report(request, boxes, fit)
    for invalid in (dict(movable="instance_left"), dict(lower="instance_cap"), dict(upper="instance_missing")):
        with pytest.raises(CadenzaError):
            recovery.validate_fit(ready, fit.model_copy(update=invalid))
    ready.fixed_geometry = True
    with pytest.raises(CadenzaError):
        recovery.validate_fit(ready, fit)
    ready.fixed_geometry = False
    request.instances[-1].placement.rotation_deg[1] = 90
    with pytest.raises(CadenzaError):
        recovery.validate_fit(ready, fit)


@pytest.mark.parametrize("failure", ["source", "retry"])
def test_build_failure_explains_operation_and_stops(monkeypatch, failure):
    from cadenza_backend.geometry_gateway.geometry_bridge import BuildOutcome
    async def scenario():
        session, owner, frames = Session(), object(), []
        before = session.snapshot()
        raw = proposal(session)
        raw["plan"]["instances"][-1]["placement"]["origin"][2] = 5
        async def emit(frame): frames.append(frame)
        async def build(ledgers, root):
            ledger = ledgers[root]
            if failure == "source":
                return BuildOutcome(False, "Invalid solid", False, feature_id=ledger.features[0].id)
            if not ledger.assembly:
                return BuildOutcome(True, "ok", False, bbox={"min": [0, 0, 0], "max": [10, 10, 8]})
            a, b = ledger.assembly.components[0], ledger.assembly.components[-1]
            return BuildOutcome(False, "Collision", False, interference=dict(definition_id=root,
                component_a=[a.id], component_b=[b.id], volume_mm3=1.0))
        mock = AsyncMock(side_effect=build)
        monkeypatch.setattr(commands, "build_design", mock)
        await interpret(session, raw, owner)
        fit = dict(lower="instance_base", upper="instance_cap", axis="Z", movable="instance_cap")
        await plans.decide(session, decision(session, fit=fit), emit, owner)
        await session.multipart_run.task
        assert mock.await_count == (1 if failure == "source" else 5)
        error = next(frame for frame in frames if frame.type == "error")
        if failure == "source":
            assert all(s in error.message for s in ("BasePlate", "Stock", "Invalid solid"))
        else:
            assert "one placement adjustment" in error.message and "Base and Cap" in error.message
        assert not session.preview and not session.history and not session.redo and session.snapshot() == before
    asyncio.run(scenario())


def test_mounting_dimensions_suggestion_confirm_and_custom_plate(monkeypatch):
    from cadenza_backend.state.ledger_store import LedgerStore
    from cadenza_contracts.ledger import Ledger

    async def scenario():
        session, owner = Session(), object()
        source = LedgerStore.new("MotorFlange").ledger
        raw = source.model_dump(mode="json")
        raw["features"] = [
            dict(id="feat_stock", kind="cylinder", parameters=dict(diameter=100, height=10)),
            dict(id="feat_mount", kind="hole", placement=dict(origin=[35, 0, 10]),
                parameters=dict(diameter=6.5, through=True)),
            dict(id="feat_circle", kind="circular_pattern", operation="subtract",
                parameters=dict(target_feature="feat_mount", count=4, radius=35)),
        ]
        session.stores[source.project_id] = LedgerStore(Ledger.model_validate(raw))
        original = session.snapshot()
        build = AsyncMock()
        monkeypatch.setattr(commands, "build_design", build)
        mounting = dict(kind="mounting_hardware", ledger_id=source.project_id, pattern_id="feat_circle",
            representation="modeled_6x1")

        def result():
            return MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json).result

        def reply(text):
            return request(session, message_id=f"reply_{session.multipart_plan.attempts}",
                prompt=text, reply_to=session.multipart_plan.plan_id)

        await interpret(session, mounting, owner)
        suggested = result()
        assert suggested.hardware_suggestion
        assert "4 mounting holes" in suggested.question and "6.5 mm" in suggested.question
        assert "10 mm thick flange" in suggested.question and "18 mm long" in suggested.question
        assert "directly behind the flange" in suggested.question
        with pytest.raises(CadenzaError):
            await plans.decide(session, decision(session), discard, owner)
        with pytest.raises(CadenzaError):
            plans.start_planning(session, reply("Use suggested size"), discard, object())

        provider = await interpret(session, None, owner, req=reply("Mounting plate thickness: 8.25 mm"))
        provider.complete_json.assert_not_awaited()
        assert result().hardware_suggestion
        assert "26 mm long" in result().question and "18.25 mm" in result().question
        assert "directly behind" not in result().question

        run = plans.start_planning(session, reply("Use suggested size"), discard, owner)
        await run.task
        ready = result()
        assert isinstance(ready, MultipartPlanReady)
        assert ready.plan.sources[0].threaded_hardware.length == 26
        assert ready.plan.instances[2].placement.origin[2] == pytest.approx(10 - 18.25 - 4.8)
        await plans.decide(session, decision(session, "discard"), discard, owner)

        await interpret(session, mounting | dict(shank_diameter=6, shank_length=28, stack_thickness=18), owner)
        assert isinstance(result(), MultipartPlanReady)
        await plans.decide(session, decision(session, "discard"), discard, owner)
        await interpret(session, mounting, owner)
        await interpret(session, mounting | dict(shank_diameter=6, shank_length=20, stack_thickness=12), owner,
            req=reply("Use a 6 mm bolt, 20 mm long, for a 12 mm total stack"))
        assert isinstance(result(), MultipartPlanReady)
        assert result().plan.sources[0].threaded_hardware.length == 20
        assert session.snapshot() == original
        build.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("threaded", [False, True])
def test_motor_flange_mounting_hardware_native_preview(threaded):
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_backend.state.ledger_store import LedgerStore
    from cadenza_backend.parts.part_recipes import compile_part_recipe
    from cadenza_contracts.part_commands import PartCreate

    async def scenario():
        session = Session()
        owner = object()
        source = LedgerStore.new("MotorFlange").ledger

        def primitive(key, kind, origin, **parameters):
            return dict(local_id=f"local_{key}", feature=dict(op="add_feature", kind=kind, name=key,
                operation="subtract" if kind == "hole" else "add", parameters=parameters,
                placement=dict(origin=origin, rotation_deg=[0, 0, 0])))

        source = compile_part_recipe(source, PartCreate.model_validate(dict(message_id="flange",
            base_revision=0, name="MotorFlange", creation_version=3, operations=[
                dict(op="create_step", **step) for step in [
                    primitive("plate", "cylinder", [0, 0, 0], diameter=100, height=10),
                    primitive("bore", "hole", [0, 0, 10], diameter=24, through=True),
                    primitive("mount", "hole", [35, 0, 10], diameter=6.5, through=True),
                    dict(local_id="local_pattern", feature=dict(op="add_circular_pattern",
                        name="Mounting holes", target_local_id="local_mount", count=4, center_xy=[0, 0])),
                ]
            ])))
        session.stores[source.project_id] = LedgerStore(source)
        before = session.snapshot()
        stack = 18.25 if threaded else 18
        raw = dict(kind="mounting_hardware", ledger_id=source.project_id, pattern_id=source.features[-1].id,
            shank_diameter=6, shank_length=28, stack_thickness=stack,
            representation="modeled_6x1" if threaded else "smooth")
        frames = []

        async def emit(frame):
            frames.append(frame)

        await interpret(session, raw | {"shank_length": 20}, owner, emit=emit)
        assert frames[1].result.kind == "unsupported"
        assert "protrude" in frames[1].result.reason
        assert session.multipart_plan is None and session.snapshot() == before

        for action in ("cancel", "apply"):
            await interpret(session, raw, owner)
            response = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json)
            ready = response.result
            assert isinstance(ready, MultipartPlanReady) and ready.fixed_geometry
            assert len(ready.plan.sources) == 2 and len(ready.plan.instances) == 9
            for index, (x, y) in enumerate([(35, 0), (0, 35), (-35, 0), (0, -35)]):
                bolt, nut = ready.plan.instances[1 + index * 2:3 + index * 2]
                assert bolt.placement.origin == pytest.approx([x, y, 10])
                assert nut.placement.origin == pytest.approx([x, y, 10 - stack - 4.8])
                assert nut.placement.rotation_deg[2] == (270 if threaded else 0)
            assert all(bool(s.threaded_hardware) == threaded for s in ready.plan.sources)
            await plans.decide(session, decision(session), emit, owner)
            await session.multipart_run.task
            assert session.preview and session.preview.outcome.step and session.snapshot() == before, frames[-2:]
            await decide_preview(session, PreviewDecision(message_id=action, base_revision=0,
                preview_id=session.preview.id, action=action), discard)
            if action == "cancel":
                assert session.snapshot() == before
        after = session.snapshot()
        flange = after[source.project_id]
        assert flange.features == source.features
        assert len(after[session.primary_ledger_id].assembly.components) == 9
        if threaded:
            hardware = [feature for ledger_id, ledger in after.items() if ledger_id not in before
                        for feature in ledger.features if getattr(feature.parameters, "modeled_thread", None)]
            assert {feature.kind for feature in hardware} == {"fastener", "threaded_hole"}
            assert next(f.parameters.thread_length for f in hardware if f.kind == "fastener") == 12

    asyncio.run(scenario())


def test_review_has_no_build_and_stores_exact_immutable_plan(monkeypatch):
    async def scenario():
        session = Session(); before = session.snapshot(); owner = object(); frames = []
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        raw = proposal(session)
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, raw, owner, emit=emit)
        assert session.multipart_plan and session.multipart_run is None
        response = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json)
        assert isinstance(response.result, MultipartPlanReady)
        assert response.result.plan.model_dump(mode="json") == raw["plan"]
        raw["plan"]["instances"].clear()
        frames[1].result.plan.instances.clear()
        stored = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json).result
        assert isinstance(stored, MultipartPlanReady) and len(stored.plan.instances) == 4
        build.assert_not_called(); provider.complete_json.assert_awaited_once()
        assert session.snapshot() == before and not session.history and not session.redo and session.preview is None
        with pytest.raises(CadenzaError): commands.start_run(session, fixture_request(session), discard, owner)
        await plans.decide(session, decision(session, "discard"), discard, owner)
        assert session.multipart_plan is None and session.snapshot() == before
    asyncio.run(scenario())


def test_clarification_binding_budget_and_no_hidden_approval(monkeypatch):
    async def scenario():
        session = Session(); owner = object(); before = session.snapshot()
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        question = dict(kind="clarification", question="What is the spacer height in millimetres?")
        for turn in range(4):
            reply = session.multipart_plan.plan_id if session.multipart_plan else None
            await interpret(session, question, owner, req=request(session, message_id=f"q{turn}", reply_to=reply))
            assert session.multipart_plan and session.multipart_plan.attempts == turn + 1
            with pytest.raises(CadenzaError): await plans.decide(session, decision(session), discard, owner)
        provider = client(proposal(session))
        assert session.multipart_plan
        with pytest.raises(CadenzaError):
            plans.start_planning(session, request(session, reply_to=session.multipart_plan.plan_id), discard, owner, client=provider)
        provider.complete_json.assert_not_called(); build.assert_not_called()
        assert session.snapshot() == before
        await plans.decide(session, decision(session, "discard"), discard, owner)
        await interpret(session, {"unexpected_wrapper": question}, owner)
        assert session.multipart_plan
        provider = await interpret(session, proposal(session), owner,
            req=request(session, message_id="answer", prompt="30 mm", reply_to=session.multipart_plan.plan_id))
        conversation = json.loads(provider.complete_json.call_args.kwargs["user"])["conversation"]
        assert [x["content"] for x in conversation] == [request(session).prompt, question["question"], "30 mm"]
        assert session.multipart_plan and session.preview is None
        with pytest.raises(CadenzaError):
            plans.start_planning(session, request(session, prompt="yes", reply_to=session.multipart_plan.plan_id), discard, owner, client=provider)
    asyncio.run(scenario())


@pytest.mark.parametrize("length", [500, 964])
def test_proposal_description_length_does_not_block_review(monkeypatch, length):
    async def scenario():
        session = Session()
        before = session.snapshot()
        raw = proposal(session)
        description = "D" * length
        raw["description"] = description
        build = AsyncMock()
        monkeypatch.setattr(commands, "build_design", build)

        provider = await interpret(session, raw, object())

        assert session.multipart_plan
        response = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json)
        assert isinstance(response.result, MultipartPlanReady)
        expected = description if length == 500 else "Plan with 3 new source parts and 4 placed instances."
        assert response.result.description == expected
        assert response.result.plan.model_dump(mode="json") == raw["plan"]
        assert raw["description"] == description
        assert session.snapshot() == before and session.preview is None
        build.assert_not_called()
        provider.complete_json.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("defect", ["mode", "unknown_source", "no_placement", "hole_mode", "extra", "radius", "empty", "too_many", "wrong_target", "overlong_with_invalid_geometry"])
def test_invalid_model_plan_cannot_publish_or_build(monkeypatch, defect):
    async def scenario():
        session = Session(); before = session.snapshot(); raw = proposal(session); frames = []
        if defect == "mode": raw["plan"]["target"] = dict(mode="add_group", name="Group", instance_name="Group", placement=dict(origin=[0,0,0], rotation_deg=[0,0,0]))
        elif defect == "unknown_source": raw["plan"]["instances"].append(dict(key="instance_missing", name="Missing", source=dict(kind="existing", ledger_id="fake"), placement=dict(origin=[300,0,0], rotation_deg=[0,0,0])))
        elif defect == "no_placement": del raw["plan"]["sources"][0]["steps"][0]["feature"]["placement"]
        elif defect == "hole_mode": del raw["plan"]["sources"][1]["steps"][1]["feature"]["parameters"]["through"]
        elif defect == "extra": raw["base_revision"] = 99
        elif defect == "radius": raw["plan"]["sources"][0]["steps"][0]["feature"]["parameters"]["radius"] = 1
        elif defect == "empty": raw["plan"]["sources"] = []
        elif defect == "overlong_with_invalid_geometry":
            raw["description"] = "D" * 964
            raw["plan"]["sources"][0]["steps"][0]["feature"]["parameters"]["length"] = -1
        elif defect == "too_many": raw["plan"]["sources"] *= 3
        else: raw["plan"]["sources"][0]["steps"].append(dict(op="create_step", local_id="local_row", feature=dict(op="add_linear_pattern", name="Row", target_local_id="local_missing", count=3, spacing=10, direction="+x")))
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, raw, object(), emit=emit)
        assert any(getattr(f, "code", None) == ErrorCode.AGENT_INVALID_OUTPUT for f in frames)
        if defect == "unknown_source":
            assert any("accepted source part" in getattr(f, "message", "") for f in frames)
        assert session.multipart_plan is None and session.snapshot() == before and session.preview is None
        build.assert_not_called(); provider.complete_json.assert_awaited_once()
    asyncio.run(scenario())


@pytest.mark.parametrize("failure,code", [(AIError("private"), ErrorCode.AGENT_INVALID_OUTPUT),
    (AIProviderError("Safe failure"), ErrorCode.AGENT_UNAVAILABLE), (AIRefused("private"), ErrorCode.AGENT_REFUSED),
    (AINotConfigured("secret"), ErrorCode.AGENT_UNAVAILABLE), (asyncio.TimeoutError(), ErrorCode.AGENT_TIMEOUT)])
def test_provider_failures_retain_question_without_accepting_answer(failure, code):
    async def scenario():
        session = Session(); owner = object(); frames = []
        await interpret(session, dict(kind="clarification", question="What height?"), owner)
        assert session.multipart_plan
        previous = session.multipart_plan
        provider = SimpleNamespace(complete_json=AsyncMock(side_effect=failure))
        async def emit(frame): frames.append(frame)
        run = plans.start_planning(session, request(session, reply_to=previous.plan_id, prompt="30 mm"), emit, owner, client=provider)
        assert run.task; await run.task
        assert session.multipart_plan and session.multipart_plan.plan_id == previous.plan_id
        assert session.multipart_plan.turns == previous.turns and session.multipart_plan.attempts == 2
        assert any(getattr(f,"code",None) == code for f in frames)
        assert "private" not in str(frames) and "secret" not in str(frames)
        provider.complete_json.assert_awaited_once()
    asyncio.run(scenario())


@pytest.mark.parametrize("defect", ["stale", "primary", "draft", "reply", "mode", "context", "provider", "vision"])
def test_admission_makes_no_provider_or_geometry_call(monkeypatch, defect):
    session = Session(); req = request(session); provider = client({})
    if defect == "stale": req.base_revision = 99
    elif defect == "primary": req.primary_ledger_id = "wrong"
    elif defect == "draft": monkeypatch.setattr(session, "draft", object())
    elif defect == "reply": req.reply_to = "old"
    elif defect == "mode": req.mode = "add_group"
    elif defect == "context": monkeypatch.setattr(intents, "MAX_PLAN_CONTEXT_BYTES", 1)
    else:
        monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=defect=="vision", vision_available=False))
        if defect == "vision": req = request(session, images=[dict(media_type="image/png", data="aGVsbG8=")])
    with pytest.raises(CadenzaError): plans.start_planning(session, req, discard, object(), client=None if defect in ("provider", "vision") else provider)
    provider.complete_json.assert_not_called()
    assert session.multipart_plan is None and session.multipart_run is None


@pytest.mark.parametrize("defect", ["owner", "id", "snapshot", "revision", "preview", "primary"])
def test_confirmation_rechecks_entire_base(monkeypatch, defect):
    async def scenario():
        session = Session(); owner = object(); await interpret(session, proposal(session), owner)
        req = decision(session)
        if defect == "owner": owner = object()
        elif defect == "id": req.plan_id = "fake"
        elif defect == "snapshot": session.store.ledger.metadata.name = "Changed without revision"
        elif defect == "revision": req.base_revision = 99
        elif defect == "primary": session.primary_ledger_id = "different_primary"
        else: monkeypatch.setattr(commands, "pending", lambda _: object())
        with pytest.raises(CadenzaError): await plans.decide(session, req, discard, owner)
        assert session.multipart_run is None
        if defect != "primary": assert session.revision == 0
        if defect in ("snapshot", "primary"): assert session.multipart_plan is None
    asyncio.run(scenario())


def test_generation_is_reserved_once_and_has_no_second_inference(monkeypatch):
    async def scenario():
        session = Session(); owner = object(); entered = asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands, "build_design", build)
        provider = await interpret(session, proposal(session), owner)
        req = decision(session); await plans.decide(session, req, discard, owner)
        assert session.multipart_plan is None and session.multipart_run
        with pytest.raises(CadenzaError): await plans.decide(session, req, discard, owner)
        await asyncio.wait_for(entered.wait(), 3)
        await commands.stop_run(session, owner=owner)
        provider.complete_json.assert_awaited_once()
        assert session.preview is None and not session.history and session.multipart_run is None
    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["cancel", "deadline", "send", "stale"])
def test_planning_lifecycle_releases_ownership(monkeypatch, failure):
    async def scenario():
        session=Session(); owner=object(); entered=asyncio.Event(); frames=[]
        original=session.snapshot()
        async def complete(**kwargs):
            entered.set()
            if failure in ("cancel", "deadline"): await asyncio.Event().wait()
            if failure=="stale": session.store.ledger.metadata.name="Other accepted change"
            return proposal(session)
        provider=SimpleNamespace(complete_json=complete)
        async def emit(frame):
            frames.append(frame)
            if failure=="send" and frame.type=="design.multipart.plan": raise ConnectionError("closed")
        if failure=="deadline": monkeypatch.setattr(plans,"PLAN_TIMEOUT_S",.05)
        run=plans.start_planning(session,request(session),emit,owner,client=provider)
        await entered.wait()
        if failure=="cancel": await commands.stop_run(session,owner=owner)
        else:
            assert run.task; await run.task
        assert session.multipart_plan is None and session.multipart_run is None and not session.lock.locked()
        assert session.preview is None and not session.history
        if failure!="stale": assert session.snapshot()==original
        if failure=="deadline": assert any(getattr(f,"code",None)==ErrorCode.AGENT_TIMEOUT for f in frames)
        if failure=="stale": assert any(getattr(f,"code",None)==ErrorCode.REVISION_CONFLICT for f in frames)
    asyncio.run(scenario())


def test_old_owner_cleanup_preserves_new_plan_and_run(monkeypatch):
    async def scenario():
        session=Session(); old,new=object(),object()
        await interpret(session,proposal(session),new)
        saved=session.multipart_plan
        plans.clear_pending(session,owner=old)
        assert session.multipart_plan is saved
        entered=asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands,"build_design",build)
        await plans.decide(session,decision(session),discard,new)
        await entered.wait()
        assert not await commands.stop_run(session,owner=old,request_id="decide")
        assert session.multipart_run
        await commands.stop_run(session,owner=new)
    asyncio.run(scenario())


def test_cancel_at_ready_delivery_clears_only_published_plan():
    async def scenario():
        session=Session(); owner=object(); ready=asyncio.Event()
        async def emit(frame):
            if frame.type=="design.multipart.plan":
                ready.set(); await asyncio.Event().wait()
        run=plans.start_planning(session,request(session),emit,owner,client=client(proposal(session)))
        await ready.wait(); assert session.multipart_plan
        await commands.stop_run(session,owner=owner)
        assert session.multipart_plan is None and session.multipart_run is None and session.preview is None
    asyncio.run(scenario())


def test_plan_trace_spans_work_and_links_confirmation(tmp_path,monkeypatch):
    from cadenza_backend.diagnostics import diagnostics
    store=diagnostics.DiagnosticStore(tmp_path/"diagnostics")
    monkeypatch.setattr(diagnostics,"store",lambda:store)
    async def scenario():
        session=Session(); owner=object(); entered=asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands,"build_design",build)
        await interpret(session,proposal(session),owner)
        assert session.multipart_plan
        plan_id=session.multipart_plan.plan_id
        req=decision(session)
        with diagnostics.request_trace(session,req.model_dump(mode="json")):
            await plans.decide(session,req,discard,owner)
        await entered.wait(); await commands.stop_run(session,owner=owner)
        rows,_=store.read(session.id)
        assert not store.active
        assert {"multipart.plan_result","multipart.plan_confirmed","multipart.approved_plan","request.end"} <= {r["event"] for r in rows}
        assert [r["data"]["plan_id"] for r in rows if r["event"]=="multipart.approved_plan"]==[plan_id]
        assert all(not r["data"]["committed"] for r in rows if r["event"]=="request.end")
        planning=[r for r in rows if r["message_id"]=="ask"]
        assert planning[0]["event"]=="request.begin" and planning[-1]["event"]=="request.end"
    asyncio.run(scenario())


def test_accepted_source_inventory_and_group_mode_preflight():
    async def scenario():
        session=Session(); session.commit(commands.compile_multipart(session,fixture_request(session)).ledgers)
        before=session.snapshot(); raw=proposal(session)
        group=fixture_request(session,group=True)
        for source in group.sources: source.name+=" new"
        raw["plan"]=group.model_dump(mode="json",include={"target","sources","instances"})
        existing=next(lid for lid,l in before.items() if l.metadata.name=="Spacer")
        raw["plan"]["instances"].append(dict(key="instance_reused",name="Reused spacer",
            source=dict(kind="existing",ledger_id=existing),placement=dict(origin=[0,100,0],rotation_deg=[0,0,0])))
        provider=await interpret(session,raw,object(),req=request(session,mode="add_group"))
        assert session.multipart_plan and session.snapshot()==before
        sent=json.loads(provider.complete_json.call_args.kwargs["user"])
        assert {s["ledger_id"] for s in sent["sources"]}==set(before)-{session.primary_ledger_id}
        assert sent["mode"]=="add_group"
    asyncio.run(scenario())


def test_reference_images_survive_clarification_without_replacement():
    async def scenario():
        session=Session(); owner=object()
        first=await interpret(session,dict(kind="clarification",question="What scale?"),owner,
            req=request(session,images=[dict(media_type="image/png",data="aGVsbG8=")]))
        assert session.multipart_plan
        second=await interpret(session,proposal(session),owner,
            req=request(session,prompt="Use the explicit dimensions in millimetres",reply_to=session.multipart_plan.plan_id))
        assert first.complete_json.call_args.kwargs["images"]==second.complete_json.call_args.kwargs["images"]==[("image/png",b"hello")]
    asyncio.run(scenario())


def test_full_source_capacity_is_rejected_before_inference():
    from cadenza_backend.state.ledger_store import LedgerStore
    session=Session(); provider=client({})
    for i in range(32):
        source=LedgerStore.new(f"Source {i}")
        session.stores[source.ledger.project_id]=source
    with pytest.raises(CadenzaError): plans.start_planning(session,request(session),discard,object(),client=provider)
    provider.complete_json.assert_not_called()


@pytest.mark.parametrize("failure", ["truncated", "http429", "http500", "invalid", "unexpected_tool"])
def test_real_compatible_transport_attempt_is_bounded(monkeypatch,failure):
    import httpx
    from .test_model_client_usage import client as model_client, install_http
    attempts=[]
    def respond(request):
        attempts.append(request)
        if failure.startswith("http"): return httpx.Response(int(failure[4:]),text="failure")
        if failure=="unexpected_tool":
            return httpx.Response(200,json={"choices":[{"message":{"content":None,"tool_calls":[
                {"id":"call","type":"function","function":{"name":"invented_tool","arguments":"{}"}}]}}]})
        output={"kind":"unsupported","reason":"Motion is unsupported"}
        return httpx.Response(200,json={"choices":[{"finish_reason":"length" if failure=="truncated" else "stop",
            "message":{"content":"bad json" if failure=="invalid" else json.dumps(output)}}]})
    install_http(monkeypatch,respond)
    monkeypatch.setattr(intents,"ModelClient",lambda **kwargs:model_client("deepseek",**kwargs))
    with pytest.raises(AIError): asyncio.run(intents.interpret("{}",[]))
    assert len(attempts)==1


def test_native_approved_plan_matches_direct_generation_and_history(tmp_path):
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_contracts.project import ProjectDocument
    from cadenza_backend.state.projects import ProjectRepository
    async def scenario():
        session = Session(); owner = object(); before = session.snapshot()
        await interpret(session, proposal(session), owner)
        await plans.decide(session, decision(session), discard, owner)
        run = session.multipart_run; assert run and run.task; await run.task
        assert session.preview and session.snapshot() == before
        direct = Session(); await commands.create_multipart(direct, fixture_request(direct), discard)
        assert direct.preview
        assert session.preview.outcome.volume_mm3 == pytest.approx(direct.preview.outcome.volume_mm3)
        assert session.preview.outcome.bbox == direct.preview.outcome.bbox
        def normalized(rows):
            names={lid:ledger.metadata.name for lid,ledger in rows.items()}
            return {ledger.metadata.name:dict(
                features=[f.model_dump(mode="json",exclude={"id"}) for f in ledger.features],
                instances=[dict(name=c.name,source=names[c.sub_assembly_id],placement=c.placement.model_dump())
                    for c in ledger.assembly.components] if ledger.assembly else []) for ledger in rows.values()}
        assert normalized(session.preview.ledgers)==normalized(direct.preview.ledgers)
        assert session.preview.message.prompt == request(session).prompt
        assert session.preview.outcome.step
        (tmp_path / "fixture.step").write_bytes(session.preview.outcome.step)
        await decide_preview(session, PreviewDecision(message_id="apply", base_revision=0,
            preview_id=session.preview.id, action="apply"), discard)
        assert len(session.history)==1 and session.revision==1 and len(session.stores)==4
        undo=session.stage_undo(); assert undo
        session.commit(undo[0], undo_index=undo[1]); assert len(session.stores)==1
        redo=session.stage_redo(); assert redo; session.commit(redo, redo=True)
        doc=ProjectDocument(name="Planned fixture", primary_ledger_id=session.primary_ledger_id, ledgers=session.snapshot(), history=session.history, redo=session.redo)
        repo=ProjectRepository(tmp_path/"plans.sqlite3"); pid,_=repo.save(doc,None,0)
        assert repo.load(pid)[0]==doc and "multipart_plan" not in doc.model_dump_json()
    asyncio.run(scenario())


CASES = json.loads((Path(__file__).parent / "fixtures/multipart_intents.json").read_text())["cases"]


def test_recorded_long_question_survives_owned_reply_without_build(monkeypatch):
    case = next(c for c in CASES if c["id"] == "drivetrain_long_clarification")
    assert len(case["output"]["question"]) == 570
    async def scenario():
        session = Session(); before = session.snapshot(); owner = object()
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        first = await interpret(session, case["output"], owner, req=request(session, prompt=case["prompt"],
            images=[dict(media_type="image/png", data="aGVsbG8=")]))
        assert session.multipart_plan and session.multipart_run is None and session.preview is None
        stored = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json)
        assert stored.result.kind == "clarification" and stored.result.question == case["output"]["question"]
        with pytest.raises(CadenzaError):
            await plans.decide(session, decision(session), discard, owner)
        token = session.multipart_plan.plan_id
        answer = "Use the specified fixture instead."
        provider = await interpret(session, proposal(session), owner,
            req=request(session, message_id="reply", reply_to=token, prompt=answer))
        context = json.loads(provider.complete_json.call_args.kwargs["user"])
        assert [turn["content"] for turn in context["conversation"]] == [case["prompt"], case["output"]["question"], answer]
        assert context["conversation"][1]["id"] == token
        assert first.complete_json.call_args.kwargs["images"] == provider.complete_json.call_args.kwargs["images"] == [("image/png", b"hello")]
        assert session.multipart_plan and session.multipart_plan.attempts == 2
        assert MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json).result.kind == "ready"
        assert session.snapshot() == before and not session.history and not session.redo and session.preview is None
        first.complete_json.assert_awaited_once(); provider.complete_json.assert_awaited_once(); build.assert_not_called()
    asyncio.run(scenario())


def test_overlong_question_fails_safely_without_retry_or_geometry(monkeypatch):
    async def scenario():
        session = Session(); before = session.snapshot(); frames = []
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, dict(kind="clarification", question="q" * 1001), object(), emit=emit)
        assert any(f.type == "error" and f.code == ErrorCode.AGENT_INVALID_OUTPUT for f in frames)
        assert session.multipart_plan is None and session.preview is None and session.snapshot() == before
        provider.complete_json.assert_awaited_once(); build.assert_not_called()
    asyncio.run(scenario())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_offline_clarification_and_unsupported_corpus(case, monkeypatch):
    async def scenario():
        session=Session(); before=session.snapshot(); build=AsyncMock()
        monkeypatch.setattr(commands,"build_design",build)
        await interpret(session,case["output"],object(),req=request(session,prompt=case["prompt"]))
        assert session.snapshot()==before and session.preview is None
        if case["output"]["kind"]=="unsupported": assert session.multipart_plan is None
        else: assert session.multipart_plan
        build.assert_not_called()
    asyncio.run(scenario())
