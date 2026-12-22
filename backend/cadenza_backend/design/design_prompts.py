"""Targeted prompt admission; accepted-state ownership stays in design/preview."""
import asyncio
import re
from typing import Any
from httpx import HTTPError
from pydantic import ValidationError

from cadenza_backend.agents.feature_editor.feature_editor_client import interpret
from cadenza_backend.agents.runtime.design_schemas import Clarification, Unsupported
from cadenza_backend.agents.runtime.model_client import AIError, AINotConfigured, AIRefused, AIProviderError
from cadenza_backend.config import get_settings
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.design.edit_preview import pending
from cadenza_backend.geometry_gateway.geometry_jobs import inspect
from cadenza_backend.assembly.assembly_commands import assembly_instances
from cadenza_backend.diagnostics.diagnostics import event
from cadenza_contracts.design_commands import DesignCommand
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.feature_capabilities import DIMENSION_FIELDS
from cadenza_contracts.messages import AgentMessage, AgentStatus, AgentPhase, ClarificationChoice, DesignPrompt
from cadenza_contracts.patterns import PATTERN_KINDS, pattern_reason
from cadenza_contracts.revolve import revolve_reason
from cadenza_contracts.gear_authoring import gear_reason
from cadenza_contracts.edge_modifiers import AddFillet, UpdateFillet, AddChamfer, UpdateChamfer
from cadenza_backend.agents.runtime import edge_intents
from cadenza_backend.agents.runtime import hollow_intents
from cadenza_contracts.hollowing import AddHollowPostBore, UpdateHollowPostBore, post_bore_reason, AddHollow, UpdateHollow, AddHollowFloorHole, UpdateHollowFloorHole, AddHollowFloorBoss, UpdateHollowFloorBoss


def _target_text(text):
    text = re.sub(r"\bcenter\b", "centre", text.casefold())
    return " ".join(re.findall(r"\w+", re.sub(r"\b(holes|bores|cylinders|boxes)\b",
        lambda match: "box" if match[0] == "boxes" else match[0][:-1], text)))


def _target_question(request, memory, features, proposed, scope):
    """Check the user's reference independently of the model-selected feature ID."""
    candidates = [f for f in features if not f.suppressed and
                  f.kind in (DIMENSION_FIELDS.keys() | PATTERN_KINDS | {"gear", "revolve"})]
    patterns = scope["pattern_counts"]
    chosen = scope.get("chosen_feature_id")
    last = scope.get("applied_feature_id")
    text = _target_text(request.prompt)
    if memory and request.conversation.reply_to:
        text = _target_text(memory.scope_prompt) + " " + text
    words = set(text.split())
    named = [f for f in candidates if f.name and _target_text(f.name)
             and f" {_target_text(f.name)} " in f" {text} "]
    holes = [f for f in candidates if f.kind == "hole"]
    if chosen:
        matches = [f for f in candidates if f.id == chosen]
    elif named:
        matches = named
    elif "pattern" in words:
        matches = [f for f in candidates if f.kind in PATTERN_KINDS]
    elif words & {"hole", "bore"}:
        matches = holes
    elif words & {"plate", "stock", "thickness", "thick", "thicker"}:
        matches = [f for f in candidates if f.kind in ("box", "cylinder", "extrude") and f.operation == "add"]
    else:
        matches = [f for f in candidates if f.kind in words] or candidates
    if not chosen and not named and words & {"it", "that", "this", "same"} and any(f.id == last for f in matches):
        matches = [f for f in matches if f.id == last]
    count = patterns.get(proposed.id)
    all_copies = re.search(r"\ball (?:(\d+) )?(?:mounting )?(?:hole|bore|copies)\b", text)
    whole = chosen or (all_copies and all_copies[1] in (None, str(count))
                       and not words & {"only", "except", "single", "not"})
    if len(matches) == 1 and matches[0].id == proposed.id and (not count or whole):
        return None
    options = matches or (holes if proposed.kind == "hole" else candidates)
    if not options or len(options) > 4:
        return "Which feature should change? Select it in the part or give its exact name and location."
    labels = []
    for f in options:
        label = f.name[:40] or f.kind
        if f.kind == "hole":
            label += f" ({f.parameters.diameter:g} mm)"
        if f.id in patterns:
            label += f" - all {patterns[f.id]} copies including the original"
        labels.append(label)
    if len(set(label.casefold() for label in labels)) != len(labels):
        return "Several features match. Select the exact feature in the part before editing."
    if memory and request.conversation.version == 2:
        memory.choices = [ClarificationChoice(id=f"target_{i}", label=label, answer=f"Edit {label}.")
                          for i, label in enumerate(labels)]
        memory.feature_choices = {choice.id: f.id for choice, f in zip(memory.choices, options)}
    note = (" Individual pattern copies cannot be edited separately."
            if any(f.id in patterns for f in options) else "")
    if len(labels) == 1:
        return f"Should I edit {labels[0]}?{note}"
    return "Which feature should change? " + " or ".join(labels) + "." + note


def mounting_source_available(root, source, uses):
    through_holes = {f.id for f in source.features if f.kind == "hole"
                     and not f.suppressed and f.parameters.through}
    return (not root.features and len(uses) <= 1
        and (root.assembly is None or (len(uses) == 1 and len(uses[0].path) == 1))
        and any(f.kind == "circular_pattern" and not f.suppressed and f.parameters.target_feature in through_holes
                for f in source.features))


async def handle_design_prompt(session, request: DesignPrompt, emit, *, client=None):
    if request.base_revision != session.revision:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The design changed. Refresh before editing.")
    if session.draft or pending(session):
        raise CadenzaError(ErrorCode.BUSY, "Finish the draft or apply/cancel the preview first.")
    source = session.stores.get(request.ledger_id)
    if source is None or source.ledger.assembly is not None:
        raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "Choose an existing source part, not an assembly root.")
    feature = None
    if request.feature_id is not None:
        feature = next((f for f in source.ledger.features if f.id == request.feature_id), None)
        if feature is None or feature.kind not in (DIMENSION_FIELDS.keys() | PATTERN_KINDS | {"revolve", "gear", "fillet", "chamfer", "hollow", "hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore"}):
            raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "Choose a supported source feature.")
        if feature.kind in PATTERN_KINDS:
            reason = pattern_reason(feature.model_dump(mode="json"), source.ledger.model_dump(mode="json"))
            if reason:
                raise CadenzaError(ErrorCode.BAD_MESSAGE, reason)
        if feature.kind == "gear":
            reason = gear_reason(feature.model_dump(mode="json"), source.ledger.model_dump(mode="json"))
            if reason:
                raise CadenzaError(ErrorCode.BAD_MESSAGE, reason)
        if feature.kind == "revolve":
            reason = revolve_reason(feature.model_dump(mode="json"))
            if reason:
                raise CadenzaError(ErrorCode.BAD_MESSAGE, reason)
    if request.images and not get_settings().vision_available and client is None:
        raise CadenzaError(ErrorCode.AGENT_UNAVAILABLE, "No image-capable provider is configured.")
    base = session.snapshot()
    context_path = (request.edit_context.component_path if request.edit_context else None) or (request.face.component_path if request.face else None)
    try:
        uses = [row for row in assembly_instances(base, session.primary_ledger_id) if row.source_id == request.ledger_id]
    except ValueError as exc:
        raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "The assembly context cannot be resolved. Repair it before editing.") from exc
    selected = next((row for row in uses if row.path == tuple(context_path)), None) if context_path else None
    if context_path is not None and selected is None:
        raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "This occurrence no longer uses the selected part. Select it again.")
    confirmed = bool(request.edit_context and request.edit_context.shared_source_confirmed)
    action = "source_chat" if request.source_chat else request.face.mode if request.face else "edit_feature" if request.feature_id else "add_to_part"
    event("source_scope.admitted", ledger_id=request.ledger_id, component_path=context_path,
        revision=request.base_revision, action=action, affected_count=len(uses), shared_source_confirmed=confirmed,
        allowed=len(uses) <= 1 or confirmed)
    if len(uses) > 1 and not confirmed and not request.source_chat:
        await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
            text=f"{source.ledger.metadata.name} is used by {len(uses)} placed parts. Confirm shared geometry editing in the Assistant, or use Make independent for one selected part."))
        await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Choose the edit scope before continuing."))
        return
    scope_context: dict[str, Any] = dict(source_name=source.ledger.metadata.name, action=action,
        selected_occurrence=dict(path=list(selected.path), names=list(selected.names)) if selected else None,
        affected_occurrences=[dict(path=list(row.path), names=list(row.names)) for row in uses],
        shared_source_confirmed=confirmed, units="mm", coordinate_frame="source_local")
    if request.source_chat:
        memory = session.conversation if request.conversation and session.conversation.active == request.message_id else None
        scope_context["pattern_counts"] = {f.parameters.target_feature: f.parameters.count
            for f in source.ledger.features if f.kind in PATTERN_KINDS and not f.suppressed}
        if memory and memory.applied_feature:
            scope_context["applied_feature_id"] = memory.applied_feature.feature_id
        if memory and memory.chosen_feature:
            scope_context["chosen_feature_id"] = memory.chosen_feature
        scope_context["mounting_hardware_planner"] = mounting_source_available(
            base[session.primary_ledger_id], source.ledger, uses)
    bore_edit = request.post_bore_target is not None or (feature is not None and feature.kind == "hollow_post_bore")
    bore_owner = None
    if bore_edit:
        if feature is not None and feature.suppressed:
            raise CadenzaError(ErrorCode.BAD_MESSAGE,"Restore the post bore before editing it.")
        if request.post_bore_target:
            bore_owner = request.post_bore_target.post_feature_id
        else:
            assert feature is not None and feature.kind == "hollow_post_bore"
            bore_owner = feature.parameters.post_feature_id
        reason = post_bore_reason([f.model_dump(mode="json") for f in source.ledger.features],bore_owner,adding=request.post_bore_target is not None)
        if reason:
            raise CadenzaError(ErrorCode.BAD_MESSAGE,reason)
        resolved = await inspect(source.ledger,dict(query_type="hollow_post",post_feature_id=bore_owner),base)
        if resolved.get("resolved") is not True:
            raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET,resolved.get("error","Choose a supported mounting post."))
        if session.snapshot()!=base or session.revision!=request.base_revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT,"The post changed while checking its bore.")
        scope_context["post_bore"] = resolved
    hollow_edit = request.hollow_opening is not None or (feature is not None and feature.kind == "hollow")
    boss_edit = request.hollow_boss_target is not None or (feature is not None and feature.kind == "hollow_floor_boss")
    floor_edit = boss_edit or request.hollow_floor_target is not None or (feature is not None and feature.kind == "hollow_floor_hole")
    floor_owner = None
    if floor_edit:
        if feature is not None and feature.suppressed:
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "Restore the floor detail before editing it.")
        target = request.hollow_boss_target or request.hollow_floor_target
        if target:
            floor_owner = target.hollow_feature_id
            from cadenza_contracts.hollowing import floor_detail_reason
            reason = floor_detail_reason([f.model_dump(mode="json") for f in source.ledger.features],floor_owner,
                adding_kind="hollow_floor_boss" if boss_edit else "hollow_floor_hole")
            if reason:
                raise CadenzaError(ErrorCode.BAD_MESSAGE,reason)
        else:
            assert feature is not None and feature.kind in ("hollow_floor_hole", "hollow_floor_boss")
            floor_owner = feature.parameters.hollow_feature_id
        resolved = await inspect(source.ledger, dict(query_type="hollow_floor", hollow_feature_id=floor_owner), base)
        if resolved.get("resolved") is not True or (target and resolved.get("floor_bosses" if boss_edit else "floor_holes", 16) >= 16):
            raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, resolved.get("error", "Choose a supported Hollow with room for another floor detail."))
        if session.snapshot() != base or session.revision != request.base_revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The part changed while checking its floor.")
        scope_context["floor_boss" if boss_edit else "floor_hole"] = dict(frame=resolved["frame"], thickness_mm=resolved["thickness_mm"],
            cavity_depth_mm=resolved["cavity_depth_mm"], details=resolved["details"], post_bores=resolved["post_bores"],
            finish_dependencies=resolved.get("finish_dependencies", []),
            current=feature.parameters.model_dump(include={"diameter", "height", "center_uv"}) if feature else None)
    if hollow_edit:
        if feature is not None and feature.suppressed:
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "Restore Hollow before editing its thickness.")
        scope_context["hollow"] = dict(
            current_thickness_mm=feature.parameters.thickness if feature is not None and feature.kind == "hollow" else None,
            direction="inward", outside_size_unchanged=True)
        if request.hollow_opening:
            resolved = await inspect(source.ledger, dict(query_type="hollow_opening",
                opening=request.hollow_opening.model_dump(mode="json")), base)
            if resolved.get("resolved") is not True:
                raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, resolved.get("error", "Select a supported opening again."))
        if session.snapshot() != base or session.revision != request.base_revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The part changed while checking its opening.")
    face_context = None
    edge_edit = request.edge is not None or (feature is not None and feature.kind in ("fillet", "chamfer"))
    edge_operation = feature.kind if feature is not None and edge_edit else request.edge_operation or "fillet"
    if edge_edit:
        edge_reference = request.edge or (feature.parameters.edge if feature is not None and feature.kind in ("fillet", "chamfer") else None)
        if edge_reference is not None and edge_reference.version == 6 and edge_operation != "chamfer":
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "Complete rectangular rims support chamfer only.")
        if feature is not None and feature.suppressed:
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "Restore the edge modifier before editing its size.")
        scope_context["edge_finish"] = dict(operation=edge_operation,
            current_size_mm=(feature.parameters.radius if feature.kind == "fillet" else feature.parameters.width)
                if feature is not None and feature.kind in ("fillet", "chamfer") else None,
            size_meaning="distance on each original face" if edge_operation == "chamfer" else "radius")
        if edge_reference is not None and (edge_reference.version == 6 or edge_reference.version == 7):
            scope_context["edge_finish"].update(selection="complete_rectangular_perimeter",
                perimeter=edge_reference.perimeter,side_count=4)
        if request.edge:
            available = await inspect(source.ledger, dict(query_type="edge_candidates", reference_version=request.edge.version), base)
            candidate = next((row for row in available.get("candidates", []) if row["reference"] == request.edge.model_dump(mode="json")),None)
            if available.get("error") or candidate is None:
                raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "The selected edge changed. Select it again.")
            scope_context["edge_finish"]["selected_edge"] = candidate["label"]
        if session.snapshot() != base or session.revision != request.base_revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The part changed while checking its edge.")
    if request.face:
        face = request.face
        resolved = await inspect(source.ledger, dict(query_type="capture_surface_reference",
            point=face.point, normal=face.normal), base)
        event("source_face.resolved", ledger_id=request.ledger_id, component_path=face.component_path,
            face_mode=face.mode, status=resolved.get("status"))
        if resolved.get("status") != "resolved" or resolved.get("reference") != face.reference.model_dump(mode="json"):
            raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET, "The selected surface is missing, ambiguous or changed. Select a clear face again.")
        if face.mode == "add_on_face" and not resolved["face"].get("planar"):
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "Add on face requires a planar surface. Use feature controls for other additions.")
        face_context = dict(mode=face.mode, **resolved)
        if session.snapshot() != base or session.revision != request.base_revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The design changed while checking the surface. Select it again.")
    await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.THINKING, detail="Interpreting the selected source edit."))
    try:
        result = (await hollow_intents.interpret_post_bore(request,scope_context,client) if bore_edit else
            await hollow_intents.interpret_boss(request, scope_context, client) if boss_edit else
            await hollow_intents.interpret(request, scope_context, client, floor_hole=True) if floor_edit else
            await hollow_intents.interpret(request, scope_context, client) if hollow_edit else
            await edge_intents.interpret(request, scope_context, client, operation=edge_operation) if edge_edit else
            await interpret(request, source.ledger.model_copy(deep=True), client,
                face_context=face_context, scope_context=scope_context))
    except AINotConfigured as exc:
        raise CadenzaError(ErrorCode.AGENT_UNAVAILABLE, "No AI provider is configured.") from exc
    except AIProviderError as exc:
        raise CadenzaError(exc.code, str(exc)) from exc
    except AIRefused as exc:
        raise CadenzaError(ErrorCode.AGENT_REFUSED, "The provider declined this request.") from exc
    except asyncio.TimeoutError as exc:
        raise CadenzaError(ErrorCode.AGENT_TIMEOUT, "Interpretation timed out. Revise the request and try again.") from exc
    except (AIError, ValidationError, ValueError, HTTPError, KeyError, IndexError, TypeError) as exc:
        detail = ("; ".join(".".join(map(str, e["loc"])) + ": " + e["type"] for e in exc.errors(include_input=False))
                  if isinstance(exc, ValidationError) else str(exc) if isinstance(exc, AIError) else type(exc).__name__)[:600]
        session.logger.log("design.interpretation_rejected", message_id=request.message_id, detail=detail)
        raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT,
            "The AI response could not be validated. Your design is unchanged. Retry your request or ask for one change at a time.",
            detail=detail) from exc
    if session.snapshot() != base or session.revision != request.base_revision:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The design changed during interpretation. Request a new preview.")
    if isinstance(result,hollow_intents.PostBoreProposal):
        if not bore_edit or bore_owner is None:
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT,"The proposal does not match the selected post bore.")
        operation = (UpdateHollowPostBore(feature_id=request.feature_id,diameter=result.diameter,mode=result.mode,depth=result.depth)
            if request.feature_id else AddHollowPostBore(name="Post bore",post_feature_id=bore_owner,diameter=result.diameter,mode=result.mode,depth=result.depth))
        await handle_design_command(session,DesignCommand(message_id=request.message_id,base_revision=request.base_revision,ledger_id=request.ledger_id,operations=[operation]),emit,
            prompt=request.prompt,verification_scope=(request.ledger_id,request.feature_id),context_path=context_path,
            scope_summary=f"Post bore on {source.ledger.metadata.name}: diameter {result.diameter:g} mm; enclosure floor stays closed. All uses share this geometry. Review before Apply.")
        await emit(AgentStatus(message_id=request.message_id,phase=AgentPhase.DONE,detail="Review the post-bore preview before Apply."))
        return
    if isinstance(result, hollow_intents.FloorBossProposal):
        if not boss_edit or floor_owner is None:
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, "The proposal does not match the selected mounting post.")
        boss_operation = (UpdateHollowFloorBoss(feature_id=request.feature_id, diameter=result.diameter, height=result.height, center_uv=result.center_uv)
            if request.feature_id else AddHollowFloorBoss(name="Mounting post", hollow_feature_id=floor_owner, diameter=result.diameter, height=result.height, center_uv=result.center_uv))
        await handle_design_command(session, DesignCommand(message_id=request.message_id, base_revision=request.base_revision,
            ledger_id=request.ledger_id, operations=[boss_operation]), emit, prompt=request.prompt,
            verification_scope=(request.ledger_id, request.feature_id), context_path=context_path,
            scope_summary=f"Mounting post on {source.ledger.metadata.name}: diameter {result.diameter:g} mm, exposed height {result.height:g} mm. All uses share this geometry. Review before Apply.")
        await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Review the mounting-post preview before Apply."))
        return
    if isinstance(result, hollow_intents.FloorHoleProposal):
        if not floor_edit or boss_edit or floor_owner is None:
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, "The proposal does not match the selected floor hole.")
        floor_operation = (UpdateHollowFloorHole(feature_id=request.feature_id, diameter=result.diameter, center_uv=result.center_uv)
            if request.feature_id else AddHollowFloorHole(name="Floor hole", hollow_feature_id=floor_owner, diameter=result.diameter, center_uv=result.center_uv))
        await handle_design_command(session, DesignCommand(message_id=request.message_id, base_revision=request.base_revision,
            ledger_id=request.ledger_id, operations=[floor_operation]), emit, prompt=request.prompt,
            verification_scope=(request.ledger_id, request.feature_id), context_path=context_path,
            scope_summary=f"Through-floor hole on {source.ledger.metadata.name}: diameter {result.diameter:g} mm. All uses share this geometry. Review before Apply.")
        await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Review the floor-hole preview before Apply."))
        return
    if isinstance(result, hollow_intents.Proposal):
        if not hollow_edit:
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, "The proposal does not match the selected operation.")
        if request.feature_id:
            hollow_operation = UpdateHollow(feature_id=request.feature_id, thickness=result.thickness)
        else:
            assert request.hollow_opening is not None
            hollow_operation = AddHollow(name="Hollow part", thickness=result.thickness, opening=request.hollow_opening)
        await handle_design_command(session, DesignCommand(message_id=request.message_id,
            base_revision=request.base_revision, ledger_id=request.ledger_id, operations=[hollow_operation]), emit,
            prompt=request.prompt, verification_scope=(request.ledger_id, request.feature_id), context_path=context_path,
            scope_summary=f"Inward walls on {source.ledger.metadata.name}: {result.thickness:g} mm; outside size stays unchanged. All uses share this geometry. Review before Apply.")
        await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Review the hollow preview before Apply."))
        return
    if isinstance(result, (edge_intents.Proposal, edge_intents.ChamferProposal)):
        chamfer = isinstance(result, edge_intents.ChamferProposal)
        if not edge_edit or chamfer != (edge_operation == "chamfer"):
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, "The proposed operation does not match the selected edge action.")
        if isinstance(result, edge_intents.ChamferProposal):
            size, label = result.width, "Chamfer distance on each face"
            if request.feature_id:
                operation = UpdateChamfer(feature_id=request.feature_id, width=result.width)
            else:
                assert request.edge is not None
                operation = AddChamfer(name="Edge chamfer", width=result.width, edge=request.edge)
        else:
            size, label = result.radius, "Fillet radius"
            if request.feature_id:
                operation = UpdateFillet(feature_id=request.feature_id, radius=result.radius)
            else:
                assert request.edge is not None  # Admitted edge target, never supplied by the interpreter.
                operation = AddFillet(name="Edge fillet", radius=result.radius, edge=request.edge)
        await handle_design_command(session, DesignCommand(message_id=request.message_id,
            base_revision=request.base_revision, ledger_id=request.ledger_id, operations=[operation]), emit,
            prompt=request.prompt, verification_scope=(request.ledger_id, request.feature_id), context_path=context_path,
            scope_summary=f"{label} on {source.ledger.metadata.name}: {size:g} mm. All {len(uses)} placed uses share this geometry. Review before Apply.")
        await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Review the edge preview before Apply."))
        return
    if request.source_chat and not isinstance(result, (Clarification, Unsupported)):
        intent = memory.scope_prompt if memory and request.conversation.reply_to else request.prompt
        if len(uses) > 1 and re.search(r"\b(?:only|just) (?:this|that|one|the (?:left|right))\b", intent, re.I):
            await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
                text="This edit would affect every use. Choose Make independent for the intended occurrence first."))
            await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE))
            return
        if len(uses) > 1 and not confirmed:
            await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
                text=f"{source.ledger.metadata.name} is used by {len(uses)} placed parts. Confirm shared geometry editing in the Assistant, or use Make independent for one selected part."))
            await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE))
            return
        edits = {op.feature_id for op in result.operations if not op.op.startswith("add_")}
        additions = any(op.op.startswith("add_") for op in result.operations)
        if len(edits) > 1 or (edits and additions):
            await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
                text="This request changes multiple features or mixes additions with edits. Which single feature or addition should we prepare first?"))
            await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE))
            return
        if additions and re.search(r"\b(?:opposite side|mirror)\b", intent, re.I) and not re.search(
                r"\b(?:xy|xz|yz|[xyz] axis)\b", request.prompt, re.I):
            await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
                text="Which reference plane and side should I use for the new feature?"))
            await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE))
            return
        if additions and memory and memory.chosen_feature:
            raise CadenzaError(ErrorCode.AGENT_INVALID_OUTPUT, "The selected feature requires an edit, not an addition.")
        if edits:
            feature_id = next(iter(edits))
            feature = next((f for f in source.ledger.features if f.id == feature_id), None)
            if feature is None or feature.kind not in (DIMENSION_FIELDS.keys() | PATTERN_KINDS | {"revolve", "gear"}):
                raise CadenzaError(ErrorCode.PATCH_UNKNOWN_TARGET,
                    "The proposed feature is not an editable feature of this part. Describe the feature to change, or select its edit action.")
            reason = (pattern_reason(feature.model_dump(mode="json"), source.ledger.model_dump(mode="json")) if feature.kind in PATTERN_KINDS else
                      gear_reason(feature.model_dump(mode="json"), source.ledger.model_dump(mode="json")) if feature.kind == "gear" else
                      revolve_reason(feature.model_dump(mode="json")) if feature.kind == "revolve" else None)
            if reason:
                raise CadenzaError(ErrorCode.BAD_MESSAGE, reason)
            question = _target_question(request, memory, source.ledger.features, feature, scope_context)
            if question:
                await emit(AgentMessage(message_id=request.message_id, needs_clarification=True, text=question))
                await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE))
                return
            request = request.model_copy(update=dict(feature_id=feature_id, source_chat=False))
            event("source_chat.target_resolved", ledger_id=request.ledger_id, feature_id=feature_id, revision=request.base_revision)
    if (request.face and request.face.mode == "edit_feature" and not isinstance(result, (Clarification, Unsupported))
            and any(op.op.startswith("add_") for op in result.operations)):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This action edits the selected feature. Choose Add on this face for additions.")
    if isinstance(result, (Clarification, Unsupported)):
        await emit(AgentMessage(message_id=request.message_id,
            text=result.question if isinstance(result, Clarification) else result.reason,
            needs_clarification=isinstance(result, Clarification)))
    elif any((request.feature_id is not None if op.op in ("add_feature", "add_linear_pattern", "add_circular_pattern", "add_revolve", "add_gear")
              else request.feature_id is None or op.feature_id != request.feature_id) for op in result.operations):
        await emit(AgentMessage(message_id=request.message_id, needs_clarification=True,
            text="Edit with AI changes only the selected feature. Use Add with AI for additions; other existing features cannot change in this request."))
    else:
        if request.face:
            if request.face.mode == "add_on_face":
                check = await inspect(source.ledger, dict(query_type="validate_face_additions",
                    reference=request.face.reference.model_dump(mode="json"),
                    operations=[op.model_dump(mode="json") for op in result.operations]), base)
                event("source_face.addition_checked", ledger_id=request.ledger_id, status=check.get("status"))
                if check.get("status") != "resolved":
                    raise CadenzaError(ErrorCode.BAD_MESSAGE, check.get("message", "This addition cannot be verified on the selected face."))
            if session.snapshot() != base or session.revision != request.base_revision:
                raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The design changed during validation. Request a new preview.")
        command = DesignCommand(message_id=request.message_id, base_revision=request.base_revision,
            ledger_id=request.ledger_id, scope="source", operations=result.operations)
        await handle_design_command(session, command, emit, prompt=request.prompt,
            assumptions=result.assumptions, verification_scope=(request.ledger_id, request.feature_id),
            context_path=context_path, scope_summary=(
                f"{'Edit selected feature' if request.feature_id else 'Add on selected face' if request.face else 'Add to part'}: {source.ledger.metadata.name}. "
                + (f"Selected part: {' / '.join(selected.names)}. " if selected else "")
                + (f"Shared geometry: all {len(uses)} placed uses change on Apply. " if len(uses) > 1 else
                   "Geometry used by one placed part. " if uses else "Standalone or unplaced source geometry. ")
                + "Attachments may reposition connected parts. Review before Apply."))
    await emit(AgentStatus(message_id=request.message_id, phase=AgentPhase.DONE, detail="Review the response before continuing."))
