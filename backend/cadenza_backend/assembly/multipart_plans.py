"""Transient AI plans; explicit confirmation delegates to the multipart executor."""
import asyncio
import json
import re
from dataclasses import dataclass, replace
from math import isfinite
from uuid import uuid4

from httpx import HTTPError
from pydantic import ValidationError

from cadenza_backend.assembly import multipart_commands as commands, multipart_recovery
from cadenza_backend.assembly.engine_demonstrator import DEFAULT_PISTON_DIAMETER, DEFAULT_STROKE, DIAMETRAL_CLEARANCE, engine_plan
from cadenza_backend.agents.multipart_planner import multipart_planner_client as intents
from cadenza_backend.agents.runtime.protocol import MountingSelection
from cadenza_backend.agents.runtime.model_client import AIError, AINotConfigured, AIProviderError, AIRefused
from cadenza_backend.config import get_settings
from cadenza_backend.diagnostics.diagnostics import event, request_trace
from cadenza_backend.state.session import Session
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.ledger import Ledger, Assumption, EngineDimensions
from cadenza_contracts.messages import MultipartPrompt, InlineImage, ErrorMessage
from cadenza_contracts.multipart_commands import (MultipartCreate, MultipartPlanDecision, MultipartPlanRevise, MultipartPlanResponse,
    MultipartPlanReady, MultipartClarification, MultipartUnsupported, MultipartPlanningStatus, MultipartPromptCapabilitiesResponse,
    MultipartCapabilitiesRequest, MultipartAssumption, MAX_PLAN_TURNS, MAX_PLAN_TOKENS, PLAN_TIMEOUT_S)

LIMITATIONS = ["New instances use explicit placements only; no mating contact or motion constraint is established.",
    "Plan validation checks supported structure; review dimensions and placements before generating geometry."]


@dataclass(frozen=True)
class PendingMultipartPlan:
    plan_id: str
    owner: object
    base: dict[str, Ledger]
    mode: str
    response_json: str
    turns: tuple[tuple[str, str, str], ...]  # role, content, originating message/plan ID
    images: tuple[InlineImage, ...]
    attempts: int
    hardware_request: intents.MountingHardware | None = None
    mounting_selection: MountingSelection | None = None
    engine_request: intents.EngineDemonstrator | None = None

    @property
    def engine_dimensions(self) -> EngineDimensions | None:
        engine = self.engine_request
        if engine is None:
            return None
        return EngineDimensions(piston_diameter=engine.piston_diameter or DEFAULT_PISTON_DIAMETER,
            stroke=engine.stroke or DEFAULT_STROKE, piston_origin="user" if engine.piston_diameter is not None else "default",
            stroke_origin="user" if engine.stroke is not None else "default")


def clear_pending(session: Session, *, owner=None):
    if session.multipart_plan and (owner is None or session.multipart_plan.owner is owner):
        session.multipart_plan = None


def discovery(session, request):
    settings = get_settings()
    limits = commands.capabilities(session, MultipartCapabilitiesRequest(message_id=request.message_id))
    reason = ("The project changed. Refresh before planning." if request.base_revision != session.revision
        or request.primary_ledger_id != session.primary_ledger_id else limits.reason)
    if not settings.ai_available:
        reason = reason or "No AI provider is configured."
    if not (limits.can_initialize or limits.can_add_group):
        reason = reason or "Choose an empty project or a supported assembly."
    return MultipartPromptCapabilitiesResponse(message_id=request.message_id, primary_ledger_id=session.primary_ledger_id,
        base_revision=session.revision, available=reason is None, can_revise=True, vision_available=settings.vision_available,
        reason=reason, limits=limits, max_output_tokens=min(settings.agent_max_tokens, MAX_PLAN_TOKENS))


def checked_pending(session, owner):
    pending = session.multipart_plan
    if pending and pending.owner is not owner:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This plan belongs to another connection. Refresh before planning.")
    if pending and (pending.base != session.snapshot() or
            MultipartPlanResponse.model_validate_json(pending.response_json).primary_ledger_id != session.primary_ledger_id):
        session.multipart_plan = None
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed. Review a new multipart plan.")
    return pending


def context(session, request, turns, mounting_selection=None, engine_request=None):
    sources, assemblies = [], []
    for lid, store in session.stores.items():
        ledger = store.ledger
        if ledger.assembly is not None:
            assemblies.append(dict(name=ledger.metadata.name, assembly=ledger.assembly.model_dump(mode="json")))
        elif ledger.features:
            reason = None
            try: commands.validate_source(ledger)
            except CadenzaError as exc: reason = exc.message
            sources.append(dict(ledger_id=lid, name=ledger.metadata.name, unavailable_reason=reason,
                features=[f.model_dump(mode="json", exclude={"ai_context"}) for f in ledger.features]))
    limits = commands.capabilities(session, MultipartCapabilitiesRequest(message_id=request.message_id)).model_dump(mode="json",
        exclude={"type", "version", "message_id", "session_id", "revision", "can_initialize", "can_add_group", "reason"})
    body = dict(mode=request.mode, units="mm and degrees", measurement_basis="Accepted declarations, not new kernel measurements",
        sources=sources, assemblies=assemblies, limits=limits,
        conversation=[dict(role=role, content=text, id=identity) for role, text, identity in turns])
    if mounting_selection:
        body["confirmed_mounting_handoff"] = dict(source_id=mounting_selection.source_id,
            occurrence=mounting_selection.occurrence, original_prompt=mounting_selection.original_prompt,
            confirmed_choice=mounting_selection.confirmed_choice)
    if engine_request:
        body["engine_demonstrator"] = dict(piston_diameter=engine_request.piston_diameter or DEFAULT_PISTON_DIAMETER,
            stroke=engine_request.stroke or DEFAULT_STROKE)
    return body


def creation(session, message_id, plan):
    return MultipartCreate.model_validate(dict(message_id=message_id, base_revision=session.revision,
        primary_ledger_id=session.primary_ledger_id, **plan.model_dump(mode="json")))


def start_planning(session: Session, request: MultipartPrompt, emit, owner, *, client=None, from_assistant=False, prior_turns=()):
    request = MultipartPrompt.model_validate(request.model_dump(mode="json"))
    if session.lock.locked():
        raise CadenzaError(ErrorCode.BUSY, "Please wait for the current action to finish.")
    pending = checked_pending(session, owner)
    commands.admit_target(session, request, request.mode)
    mounting = pending.mounting_selection if pending else None
    handoff = None
    if request.mounting_handoff:
        handoff = session.mounting_handoff
        if pending or handoff is None or handoff.token != request.mounting_handoff or handoff.owner is not owner:
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "This mounting handoff is no longer available. Start a new plan.")
        mounting = handoff.message.receive("multipart_planner", session.revision)
    engine_request = pending.engine_request if pending else None
    local_hardware = None
    confirmed = False
    if pending:
        previous = MultipartPlanResponse.model_validate_json(pending.response_json)
        can_reply = isinstance(previous.result, MultipartClarification) or (
            isinstance(previous.result, MultipartPlanReady) and previous.result.can_refine)
        if request.reply_to != pending.plan_id or pending.mode != request.mode or not can_reply:
            raise CadenzaError(ErrorCode.BUSY, "Answer the outstanding question or discard the reviewed plan first.")
        if pending.hardware_request:
            answer = request.prompt.strip().casefold()
            if answer in {"use suggested size", "yes"}:
                local_hardware = pending.hardware_request
                confirmed = True
            elif match := re.fullmatch(r"mounting plate thickness: (\d+(?:\.\d+)?(?:e[+-]?\d+)?) mm", answer):
                thickness = float(match[1])
                if not isfinite(thickness) or thickness <= 0:
                    raise CadenzaError(ErrorCode.BAD_MESSAGE, "Enter a positive mounting plate thickness in millimetres.")
                local_hardware = pending.hardware_request.model_copy(update=dict(
                    stack_thickness=None, mounting_plate_thickness=thickness))
        if pending.attempts >= MAX_PLAN_TURNS and not confirmed:
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "The four-turn planning limit was reached. Discard and start with a complete brief.")
    elif request.reply_to:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This clarification is no longer available. Start a new plan.")
    images = pending.images if pending else mounting.images if mounting else tuple(
        image.model_copy(deep=True) for image in request.images)
    settings = get_settings()
    if local_hardware is None and client is None and (not settings.ai_available or (images and not settings.vision_available)):
        raise CadenzaError(ErrorCode.AGENT_UNAVAILABLE, "No image-capable AI provider is configured." if images else "No AI provider is configured.")
    turns = (*(pending.turns if pending else prior_turns), ("user", request.prompt, request.message_id))
    try: text = intents.context_text(context(session, request, turns, mounting, engine_request)) if local_hardware is None else None
    except (AIError, ValueError) as exc:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "The planning context is too large or invalid. Use a smaller project or brief.") from exc
    base = session.snapshot()
    attempts = pending.attempts + 1 if pending else 1
    if pending:
        pending = replace(pending, attempts=attempts)
        session.multipart_plan = pending
    run = commands.MultipartRun(request.message_id, owner, kind="planning")
    session.multipart_run = run
    published = None

    async def plan():
        nonlocal published
        async with session.lock:
            await emit(MultipartPlanningStatus(message_id=request.message_id, phase="thinking",
                assistant_mode=request.mode if from_assistant else None))
            suggestion = None
            if local_hardware is None:
                event("multipart.planning_context", context=json.loads(text), reply_to=request.reply_to, attempt=attempts)
                result = await intents.interpret(text, images, client)
                if isinstance(result, MultipartClarification):
                    result = result.model_copy(update={"hardware_suggestion": False})
            else:
                result = local_hardware
            if session.multipart_run is not run or session.snapshot() != base:
                raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed during planning.")
            plan_id = uuid4().hex
            hardware = isinstance(result, intents.MountingHardware)
            if mounting and (isinstance(result, (intents.Proposal, intents.EngineDemonstrator))
                    or (hardware and result.ledger_id != mounting.source_id)):
                raise AIError("The mounting proposal changed the source or arrangement confirmed by the user.")
            engine = engine_request
            if engine and not isinstance(result, (intents.EngineDemonstrator, MultipartClarification)):
                reason = result.reason if isinstance(result, MultipartUnsupported) else "Discard this plan to change the type of assembly."
                raise CadenzaError(ErrorCode.BAD_MESSAGE, reason)
            if isinstance(result, intents.EngineDemonstrator):
                if request.mode != "initialize":
                    result = MultipartUnsupported(kind="unsupported", reason="Start an empty project for the engine demonstrator.")
                else:
                    engine = (engine or intents.EngineDemonstrator(kind="engine_demonstrator")).model_copy(
                        update=result.model_dump(exclude_none=True))
                    piston = engine.piston_diameter or DEFAULT_PISTON_DIAMETER
                    stroke = engine.stroke or DEFAULT_STROKE
                    try:
                        recipe = engine_plan(piston, stroke)
                    except ValueError as exc:
                        engine = engine_request
                        result = MultipartClarification(kind="clarification", question=str(exc))
                    else:
                        assumptions = [
                            dict(field=label, value=f"{value:g} mm", confidence=1, basis="Default for the static demonstrator")
                            for label, specified, value in (
                                ("Piston diameter", engine.piston_diameter, piston), ("Stroke", engine.stroke, stroke))
                            if specified is None
                        ]
                        changes = []
                        if engine_request:
                            if piston != (engine_request.piston_diameter or DEFAULT_PISTON_DIAMETER):
                                changes.append(f"piston diameter to {piston:g} mm")
                            if stroke != (engine_request.stroke or DEFAULT_STROKE):
                                changes.append(f"stroke to {stroke:g} mm")
                        change_note = " Updated " + " and ".join(changes) + "." if changes else ""
                        result = intents.Proposal.model_validate(dict(kind="proposal", plan=recipe,
                            description=f"Static engine with a {piston:g} mm piston and {stroke:g} mm stroke. "
                            f"Designed diameter clearance is {DIAMETRAL_CLEARANCE:g} mm.{change_note}",
                            assumptions=assumptions))
            threaded = hardware and result.representation == "modeled_6x1"
            if hardware:
                try:
                    completed, (name, count, hole, thickness, flange_only) = commands.complete_mounting_dimensions(session, result)
                    plan = commands.mounting_hardware_plan(session, request.mode, completed)
                except CadenzaError as exc:
                    result = MultipartUnsupported(kind="unsupported", reason=exc.message)
                else:
                    form = " with 1 mm-pitch modeled threads" if threaded else " with smooth shanks"
                    dimensions = (f"{completed.shank_diameter:g} mm bolts{form}, {completed.shank_length:g} mm long "
                                  f"under the head, for {completed.stack_thickness:g} mm of total clamped thickness")
                    missing = (result.shank_diameter is None or result.shank_length is None or flange_only)
                    if not confirmed and (missing or local_hardware is not None):
                        suggestion = result
                        assumption = " This preview assumes the nuts sit directly behind the flange." if flange_only else ""
                        result = MultipartClarification(kind="clarification", hardware_suggestion=True,
                            question=f"{name} has {count} mounting holes, each {hole:g} mm in diameter, "
                            f"in a {thickness:g} mm thick flange. I suggest {dimensions}.{assumption} Use this size?")
                    else:
                        result = intents.Proposal(kind="proposal", plan=plan,
                            description=f"Place {dimensions}, with one round nut per mounting hole.")
            if isinstance(result, intents.Proposal):
                if result.plan.target.mode != request.mode:
                    raise AIError("The model changed the selected target mode")
                try:
                    commands.compile_multipart(session, creation(session, request.message_id, result.plan), run=run)
                except (CadenzaError, ValueError) as exc:
                    event("multipart.plan_rejected", reason=str(exc))
                    reason = exc.message if isinstance(exc, CadenzaError) else (
                        exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc))
                    raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, f"Plan check failed. {reason[:500]}") from exc
                quantities = []
                for source in result.plan.sources:
                    count = sum(getattr(i.source, "key", None) == source.key for i in result.plan.instances)
                    quantities.append(f"{source.name}: {count}")
                limitations = [*LIMITATIONS, "Generate preview to check for interference at this pose."] if engine else LIMITATIONS
                body = MultipartPlanReady(plan=result.plan, description=result.description,
                    summary=f"{len(result.plan.sources)} new source parts; {len(result.plan.instances)} instances. " + "; ".join(quantities),
                    assumptions=[MultipartAssumption.model_validate(a.model_dump()) for a in result.assumptions],
                    limitations=[*LIMITATIONS, ("Modeled 6x1 hardware uses a threaded tip and simplified round heads and nuts. "
                        "The flange holes remain clearance holes.") if threaded else "Smooth hardware with no modeled threads."]
                    if hardware else limitations,
                    fixed_geometry=hardware or engine is not None, can_refine=engine is not None)
            else:
                body = result
            response = MultipartPlanResponse(message_id=request.message_id, plan_id=plan_id,
                primary_ledger_id=session.primary_ledger_id, base_revision=session.revision, result=body)
            if body.kind != "unsupported":
                transcript = (*turns, ("assistant", body.question, plan_id)) if isinstance(body, MultipartClarification) else turns
                session.multipart_plan = PendingMultipartPlan(plan_id, owner, base, request.mode,
                    response.model_dump_json(), transcript, images, attempts, hardware_request=suggestion,
                    mounting_selection=mounting, engine_request=engine)
                published = session.multipart_plan
            else:
                session.multipart_plan = None
            event("multipart.plan_result", response=response.model_dump(mode="json"), reply_to=request.reply_to)
            try:
                await emit(response)
                await emit(MultipartPlanningStatus(message_id=request.message_id, phase=body.kind, plan_id=plan_id))
                if handoff and session.mounting_handoff is handoff:
                    session.mounting_handoff = None
            except BaseException:
                if session.multipart_plan and session.multipart_plan.plan_id == plan_id:
                    session.multipart_plan = None
                raise

    async def execute():
        try:
            with request_trace(session, request.model_dump(mode="json")):
                try:
                    await asyncio.wait_for(plan(), timeout=PLAN_TIMEOUT_S)
                except asyncio.CancelledError:
                    if published is not None and session.multipart_plan is published:
                        session.multipart_plan = None
                    event("multipart.planning_cancelled")
                    raise
                except Exception as exc:
                    if published is not None and session.multipart_plan is published:
                        session.multipart_plan = None
                    if isinstance(exc, CadenzaError): code, message = exc.code, exc.message
                    elif isinstance(exc, AINotConfigured): code, message = ErrorCode.AGENT_UNAVAILABLE, "No AI provider is configured."
                    elif isinstance(exc, AIProviderError): code, message = exc.code, str(exc)
                    elif isinstance(exc, AIRefused): code, message = ErrorCode.AGENT_REFUSED, "The provider declined this request."
                    elif isinstance(exc, asyncio.TimeoutError): code, message = ErrorCode.AGENT_TIMEOUT, "Multipart planning timed out. Try again later."
                    elif isinstance(exc, (AIError, ValidationError, ValueError, HTTPError, KeyError, IndexError, TypeError)):
                        code, message = ErrorCode.AGENT_INVALID_OUTPUT, "No valid supported multipart plan was returned. Revise the request."
                    else: code, message = ErrorCode.INTERNAL, "Multipart planning failed; the accepted project is unchanged."
                    event("multipart.planning_failed", error_type=type(exc).__name__, code=code)
                    await emit(ErrorMessage(message_id=request.message_id, code=code, message=message))
                    await emit(MultipartPlanningStatus(message_id=request.message_id, phase="failed"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            session.logger.log("multipart.plan_delivery_failed", message_id=request.message_id, error_type=type(exc).__name__)
        finally:
            if session.multipart_run is run:
                session.multipart_run = None

    run.task = asyncio.create_task(execute())
    return run


async def decide(session: Session, request: MultipartPlanDecision, emit, owner):
    request = MultipartPlanDecision.model_validate(request.model_dump(mode="json"))
    if session.multipart_run or session.lock.locked():
        raise CadenzaError(ErrorCode.BUSY, "Wait for the current action or cancel it first.")
    # Discard removes only this connection's exact token, even after a base edit.
    pending = session.multipart_plan if request.action == "discard" else checked_pending(session, owner)
    if not pending or pending.plan_id != request.plan_id:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This plan is no longer available. Review a new plan.")
    if pending.owner is not owner:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This plan belongs to another connection.")
    if request.action == "discard":
        session.multipart_plan = None
        event("multipart.plan_discarded", plan_id=pending.plan_id)
        await emit(MultipartPlanningStatus(message_id=request.message_id, phase="discarded", plan_id=pending.plan_id))
        return
    if request.base_revision != session.revision or request.primary_ledger_id != session.primary_ledger_id:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed. Review a new plan.")
    response = MultipartPlanResponse.model_validate_json(pending.response_json)
    if not isinstance(response.result, MultipartPlanReady):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Answer the outstanding question before generating a preview.")
    if request.fit:
        multipart_recovery.validate_fit(response.result, request.fit)
    event("multipart.plan_confirmed", plan_id=pending.plan_id, planning_message_id=response.message_id,
        conversation_ids=[identity for _, _, identity in pending.turns])
    assumptions = [Assumption.model_validate(a.model_dump()) for a in response.result.assumptions]
    if response.revised_from:
        for assumption in assumptions:
            assumption.basis = "Original planning assumption; not recomputed after numerical edits. " + assumption.basis
    # The turn counts and individual text sizes are bounded at admission.
    lines = [pending.turns[0][1]]
    for index, (role, text, _) in enumerate(pending.turns[1:], 1):
        label = "Question" if role == "assistant" else "Answer" if pending.turns[index - 1][0] == "assistant" else "Update"
        lines.append(f"{label}: {text}")
    commands.start_run(session, creation(session, request.message_id, response.result.plan), emit, owner,
        approved_plan=pending, prompt="\n".join(lines), fit=request.fit,
        assumptions=assumptions)
    session.multipart_plan = None


def revision_structure(plan):
    """Remove only editable values; everything remaining must match exactly."""
    body = plan.model_dump(mode="json")
    def placement(value):
        value.pop("origin", None)
        value.pop("rotation_deg", None)
    body["target"].pop("name")
    if body["target"]["mode"] == "add_group":
        body["target"].pop("instance_name")
        placement(body["target"]["placement"])
    for instance in body["instances"]:
        instance.pop("name")
        placement(instance["placement"])
    for source in body["sources"]:
        source.pop("name")
        for step in source["steps"]:
            feature = step["feature"]
            if feature["op"] == "add_feature":
                fields = {"box": ("length", "width", "height"), "cylinder": ("diameter", "height"),
                    "hole": ("diameter", "depth")}[feature["kind"]]
                for field in fields:
                    if field != "depth" or feature["parameters"].get("depth") is not None:
                        feature["parameters"].pop(field, None)
            else:
                fields = {"add_gear": ("module", "teeth", "height", "pressure_angle_deg", "shift"),
                    "add_revolve": ("angle",), "add_linear_pattern": ("count", "spacing"),
                    "add_circular_pattern": ("count", "center_xy")}[feature["op"]]
                for field in fields:
                    feature.pop(field, None)
            if "placement" in feature:
                placement(feature["placement"])
    return body


async def revise(session: Session, request: MultipartPlanRevise, emit, owner):
    request = MultipartPlanRevise.model_validate(request.model_dump(mode="json"))
    if session.multipart_run or session.lock.locked():
        raise CadenzaError(ErrorCode.BUSY, "Wait for the current action or cancel it first.")
    pending = checked_pending(session, owner)
    if not pending or pending.plan_id != request.plan_id:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This plan is no longer available. Review a new plan.")
    if request.base_revision != session.revision or request.primary_ledger_id != session.primary_ledger_id:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed. Review a new plan.")
    previous = MultipartPlanResponse.model_validate_json(pending.response_json)
    if not isinstance(previous.result, MultipartPlanReady):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Answer the outstanding question before editing the plan.")
    if previous.result.can_refine:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Send a follow-up with the piston diameter or stroke to recompute the assembly.")
    if previous.result.fixed_geometry or any(source.threaded_hardware for source in previous.result.plan.sources):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Start a new mounting plan to change the stack, hardware size, or pattern.")
    if revision_structure(request.plan) != revision_structure(previous.result.plan):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Only names, supported dimensions and placements can be edited. Start a new brief for structural changes.")
    # Reuse private deterministic preflight, including active preview/draft guards.
    commands.compile_multipart(session, creation(session, request.message_id, request.plan))
    response = MultipartPlanResponse(message_id=request.message_id, plan_id=uuid4().hex,
        primary_ledger_id=session.primary_ledger_id, base_revision=session.revision, revised_from=pending.plan_id,
        result=MultipartPlanReady(plan=request.plan, description="Your numerical and naming changes passed structural validation.",
            summary=f"{len(request.plan.sources)} new source parts; {len(request.plan.instances)} placed instances.",
            assumptions=previous.result.assumptions, limitations=[*LIMITATIONS,
                "Original AI assumptions were not recomputed after your edits. Other coordinates remain as shown."]))
    revised = replace(pending, plan_id=response.plan_id, response_json=response.model_dump_json())
    session.multipart_plan = revised
    event("multipart.plan_revised", previous=previous.model_dump(mode="json"), response=response.model_dump(mode="json"))
    try:
        await emit(response)
    except BaseException:
        if session.multipart_plan is revised:
            session.multipart_plan = None
        raise
