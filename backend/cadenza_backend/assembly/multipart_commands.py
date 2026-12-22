"""Private multipart compilation; the existing preview remains the acceptance owner."""
import asyncio
from collections import Counter
from dataclasses import dataclass
from math import ceil, cos, floor, hypot, isfinite, sin, tau
from typing import Literal, NoReturn
from uuid import uuid4

from cadenza_backend.assembly.assembly_commands import assembly_instances, capabilities as assembly_capabilities, prepare_command, validate_joints, validate_source
from cadenza_backend.assembly import multipart_recovery as recovery
from cadenza_backend.contracts_bridge import CadenzaError, ErrorCode, Ledger
from cadenza_backend.diagnostics.diagnostics import event
from cadenza_backend.design.edit_preview import pending, publish_preview
from cadenza_backend.geometry_gateway.geometry_jobs import build_design
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.parts.part_recipes import compile_part_recipe
from cadenza_backend.state.session import Session
from cadenza_contracts.assembly_commands import AssemblyCommand, AssemblyCapabilitiesRequest
from cadenza_contracts.ledger import EngineDimensions, EnginePartBinding, EngineRecipe
from cadenza_contracts.multipart_commands import (MultipartCreate, MultipartCapabilitiesRequest, MultipartCapabilitiesResponse, NewSource, ThreadedBoltRecipe,
    MultipartPlan, MultipartStatus, NewSourceRef, InitializeTarget, MAX_BATCH_DEPTH, MAX_BATCH_LEAVES, MAX_WORK, BATCH_TIMEOUT_S)
from cadenza_contracts.part_commands import PartCreate, MAX_SOURCE_PARTS, LocalLinearPattern, LocalCircularPattern
from cadenza_contracts.references import validate_references
from cadenza_contracts.patterns import pattern_reason


@dataclass
class PreparedMultipart:
    ledgers: dict[str, Ledger]
    sources: dict[str, Ledger]  # request-local key -> compiled independent source


@dataclass
class MultipartRun:
    request_id: str
    owner: object
    task: asyncio.Task | None = None
    cancel_requested: bool = False
    completed_sources: int = 0
    total_sources: int = 1
    source_name: str | None = None
    kind: Literal["generation", "planning"] = "generation"


def reject(detail: str) -> NoReturn:
    raise CadenzaError(ErrorCode.BAD_MESSAGE, detail)


def _mounting_target(before, request):
    source = before.get(request.ledger_id)
    features = [f for f in source.features if not f.suppressed] if source else []
    if not features or features[0].kind not in {"box", "cylinder"} or any(
        f.kind not in {"hole", "circular_pattern"} for f in features[1:]
    ) or source.relationships.bindings:
        reject("Choose a flat box or cylinder source with unbound through holes and a circular hole pattern.")
    stock = features[0]
    if stock.operation != "add" or stock.placement.relative_to or any(stock.placement.rotation_deg) or (
        stock.parameters.draft_angle or stock.parameters.through
    ):
        reject("Mounting hardware requires flat stock aligned with source Z.")
    pattern = next((f for f in features if f.id == request.pattern_id and f.kind == "circular_pattern"), None)
    if pattern is None or pattern_reason(pattern.model_dump(mode="json"), source.model_dump(mode="json")):
        reject("Choose an active full-circle mounting hole pattern.")
    hole = next((f for f in features if f.id == pattern.parameters.target_feature and f.kind == "hole"), None)
    top = stock.placement.origin[2] + stock.parameters.height
    if hole is None or not hole.parameters.through or abs(hole.placement.origin[2] - top) > 1e-7:
        reject("The pattern seed must be a through hole opening on the top face.")
    return source, stock, pattern, hole, top


def complete_mounting_dimensions(session, request):
    source, stock, pattern, hole, _ = _mounting_target(session.snapshot(), request)
    stock_height = stock.parameters.height
    hole_diameter = hole.parameters.diameter
    threaded = request.representation == "modeled_6x1"
    diameter = request.shank_diameter
    if diameter is None:
        diameter = 6 if threaded else min(hole_diameter * 0.95, max(hole_diameter * 0.9, floor(hole_diameter - 0.5)))
    stack = request.stack_thickness
    if request.mounting_plate_thickness is not None:
        from_plate = stock_height + request.mounting_plate_thickness
        if not isfinite(from_plate):
            reject("Enter a finite mounting plate thickness.")
        if stack is not None and abs(stack - from_plate) > 1e-7:
            reject("The total thickness must equal the flange plus the mounting plate.")
        stack = from_plate
    flange_only = stack is None
    if flange_only:
        stack = stock_height
    length = request.shank_length
    if length is None:
        nut_height = 4.8 if threaded else diameter * 0.8
        if not isfinite(stack + nut_height + 2):
            reject("The suggested bolt length is outside the supported range.")
        length = 2 * ceil((stack + nut_height + 2) / 2)
    completed = request.model_copy(update=dict(shank_diameter=diameter, shank_length=length, stack_thickness=stack))
    return completed, (source.metadata.name, pattern.parameters.count, hole_diameter, stock_height, flange_only)


def mounting_hardware_plan(session, mode, request):
    before = session.snapshot()
    source, stock, pattern, hole, top = _mounting_target(before, request)
    diameter = request.shank_diameter
    threaded = request.representation == "modeled_6x1"
    if threaded and (diameter != 6 or request.shank_length > 28):
        reject("Modeled bolt and nut threads require a 6 mm shank and an under-head length of at most 28 mm.")
    head_height, nut_height = diameter * 0.6, 4.8 if threaded else diameter * 0.8
    head_diameter, nut_diameter = (11.4, 10.8) if threaded else (diameter * 1.7, diameter * 1.8)
    if diameter >= hole.parameters.diameter or head_diameter <= hole.parameters.diameter:
        reject("The shank must clear the holes and the head must be wider than the holes.")
    if request.stack_thickness < stock.parameters.height or request.shank_length <= request.stack_thickness + nut_height:
        reject("The stack must include the flange thickness and the shank must protrude beyond the nut.")
    if threaded and int(request.shank_length) - 0.5 < request.stack_thickness + nut_height:
        reject("The modeled thread must extend to the far side of the nut. Increase the under-head length.")
    if threaded and floor(min(0, 12 - request.shank_length)) - 0.5 < -request.stack_thickness:
        reject("The bolt's 12 mm threaded tip must reach the near side of the nut. Use a shorter bolt or a thicker stack.")

    name = source.metadata.name
    frame = dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0])
    instances = []
    if mode == "initialize":
        target = dict(mode=mode, name=f"{name[:80]} Mounting")
        instances.append(dict(key="instance_flange", name=name,
            source=dict(kind="existing", ledger_id=source.project_id), placement=frame))
    else:
        rows = [row for row in assembly_instances(before, session.primary_ledger_id) if row.source_id == source.project_id]
        if len(rows) != 1 or len(rows[0].path) != 1:
            reject("Choose a source with one direct occurrence in the assembly.")
        frame = rows[0].component.placement.model_dump(mode="json", include={"origin", "rotation_deg"})
        target = dict(mode=mode, name=f"{name[:80]} Hardware", instance_name=f"{name[:80]} Hardware", placement=frame)

    def step(key, kind, z, **parameters):
        return dict(local_id=f"local_{key}", feature=dict(op="add_feature", kind=kind, name=key,
            operation="subtract" if kind == "hole" else "add", parameters=parameters,
            placement=dict(origin=[0, 0, z], rotation_deg=[0, 0, 0])))

    sources = [
        dict(key="source_bolt", name=f"{name[:80]} Smooth Bolt", steps=[
            step("shank", "cylinder", -request.shank_length, diameter=diameter, height=request.shank_length),
            step("head", "cylinder", 0, diameter=head_diameter, height=head_height)]),
        dict(key="source_nut", name=f"{name[:80]} Smooth Nut", steps=[
            step("body", "cylinder", 0, diameter=nut_diameter, height=nut_height),
            step("bore", "hole", nut_height, diameter=diameter + 0.1, through=True)]),
    ]
    if threaded:
        sources = [
            dict(key="source_bolt", name=f"{name[:80]} Threaded Bolt", steps=[],
                threaded_hardware=dict(kind="bolt", length=request.shank_length)),
            dict(key="source_nut", name=f"{name[:80]} Threaded Nut", steps=[],
                threaded_hardware=dict(kind="nut")),
        ]
    cx, cy, _ = pattern.placement.origin
    sx, sy, _ = hole.placement.origin
    dx, dy = sx - cx, sy - cy
    count = pattern.parameters.count
    if threaded and count > 4:
        reject("Modeled hardware currently supports at most four mounting positions per plan.")
    if count * 2 + len(instances) > 16 or 2 * hypot(dx, dy) * sin(tau / (2 * count)) <= max(head_diameter, nut_diameter):
        reject("The pattern exceeds the placement limit or the hardware overlaps adjacent positions.")
    # Match the phase at the nut opening to the bolt's reference plane.
    nut_rotation = (-request.stack_thickness % 1) * 360 if threaded else 0
    for index in range(count):
        angle = tau * index / count
        x = cx + dx * cos(angle) - dy * sin(angle)
        y = cy + dx * sin(angle) + dy * cos(angle)
        for kind, z, rotation in (("bolt", top, 0), ("nut", top - request.stack_thickness - nut_height, nut_rotation)):
            instances.append(dict(key=f"instance_{kind}_{index}", name=f"{kind.title()} {index + 1}",
                source=dict(kind="new", key=f"source_{kind}"),
                placement=dict(origin=[x, y, z], rotation_deg=[0, 0, rotation])))
    return MultipartPlan.model_validate(dict(target=target, sources=sources, instances=instances))


def capabilities(session, request: MultipartCapabilitiesRequest):
    cap = assembly_capabilities(session, AssemblyCapabilitiesRequest(message_id=request.message_id,
        version=4, ledger_id=session.primary_ledger_id))
    reason = cap.reason
    if session.draft or pending(session) or session.multipart_run or session.multipart_plan or session.lock.locked():
        reason = "Finish the current action, draft or preview first."
    return MultipartCapabilitiesResponse(message_id=request.message_id, session_id=session.id,
        revision=session.revision, can_initialize=reason is None and cap.can_initialize,
        can_add_group=reason is None and cap.can_edit, reason=reason)


def _source_work(source):
    return sum(1 + (f.parameters.count - 1 if f.kind in ("linear_pattern", "circular_pattern") else 0)
        for f in source.features if not f.suppressed)


def admit_target(session, request, mode, *, run=None):
    if request.base_revision != session.revision or request.primary_ledger_id != session.primary_ledger_id:
        raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed. Refresh before creating parts.")
    if session.draft or pending(session) or (session.multipart_run is not None and session.multipart_run is not run):
        raise CadenzaError(ErrorCode.BUSY, "Finish the current action, draft or preview first.")
    cap = assembly_capabilities(session, AssemblyCapabilitiesRequest(message_id=request.message_id,
        version=4, ledger_id=session.primary_ledger_id))
    if cap.reason or not (cap.can_initialize if mode == "initialize" else cap.can_edit):
        reject(cap.reason or "Choose an empty project to initialize, or an existing assembly to add a group.")
    before = session.snapshot()
    sources = [l for l in before.values() if l.assembly is None and (l.features or l.project_id != session.primary_ledger_id)]
    if len(sources) >= MAX_SOURCE_PARTS:
        reject("The project has no capacity for another source part.")
    assemblies = [l for l in before.values() if l.assembly is not None]
    for ledger in assemblies:
        try:
            validate_joints(ledger.assembly)
            rows = assembly_instances(before, ledger.project_id)
        except ValueError as exc:
            reject(str(exc))
        if any(row.source_id is None for row in rows):
            reject("Multipart creation requires ledger-backed source parts.")
        if any(len(r.path) > MAX_BATCH_DEPTH or r.component.placement.relative_to for r in rows):
            reject("Multipart creation requires absolute placements and depth at most three.")
    root = before[session.primary_ledger_id].assembly
    if mode == "add_group" and (len(assemblies) - 1 >= 8 or root is None or len(root.components) >= 32):
        reject("The assembly has no capacity for another group.")
    uses = Counter(row.source_id for row in assembly_instances(before, session.primary_ledger_id)
        if row.source_id in before and before[row.source_id].assembly is None)
    if sum(uses.values()) >= MAX_BATCH_LEAVES or sum(_source_work(s) * max(1, uses[s.project_id]) for s in sources) >= MAX_WORK:
        reject("The project has no remaining multipart work or instance capacity.")


def admit(session, request, *, run=None):
    admit_target(session, request, request.target.mode, run=run)
    initialize = isinstance(request.target, InitializeTarget)
    before = session.snapshot()
    sources = [l for l in before.values() if l.assembly is None and (l.features or l.project_id != session.primary_ledger_id)]
    if len(sources) + len(request.sources) > MAX_SOURCE_PARTS:
        reject("The complete project supports at most 32 source parts.")
    names = {l.metadata.name.strip().casefold() for l in sources}
    if any(s.name.casefold() in names for s in request.sources):
        reject("A source part already has this name. Choose distinct source names.")
    assemblies = [l for l in before.values() if l.assembly is not None]
    if initialize and request.target.name.casefold() in {l.metadata.name.casefold() for l in assemblies}:
        reject("Use a distinct assembly definition name.")
    if not initialize:
        if len(assemblies) - 1 >= 8 or request.target.name.casefold() in {l.metadata.name.casefold() for l in assemblies}:
            reject("Use a distinct group definition name; at most eight secondary assemblies are supported.")
        root = before[session.primary_ledger_id].assembly
        if root is None or len(root.components) >= 32 or request.target.instance_name.casefold() in {c.name.casefold() for c in root.components if c.name}:
            reject("Use a distinct group instance name and keep at most 32 direct instances.")
    uses = Counter()
    leaves = 0
    for row in assembly_instances(before, session.primary_ledger_id):
        if row.source_id is None:
            reject("Multipart creation requires ledger-backed source parts.")
        if before[row.source_id].assembly is None:
            uses[row.source_id] += 1; leaves += 1
    new_work = {s.key: (28 if s.threaded_hardware else sum(1 + (step.feature.count - 1 if isinstance(step.feature,
        (LocalLinearPattern, LocalCircularPattern)) else 0) for step in s.steps)) for s in request.sources}
    work = 0
    for instance in request.instances:
        if isinstance(instance.source, NewSourceRef):
            work += new_work[instance.source.key]
        else:
            source = before.get(instance.source.ledger_id)
            if source is None or source.assembly is not None:
                reject("Choose an accepted source part, not an assembly or unknown ID.")
            validate_source(source)
            uses[source.project_id] += 1
    if leaves + len(request.instances) > MAX_BATCH_LEAVES:
        reject("Multipart creation supports at most 64 expanded leaf instances.")
    work += sum(_source_work(s) * max(1, uses[s.project_id]) for s in sources)
    if work > MAX_WORK:
        reject("The complete multipart candidate exceeds the 512 expanded feature-work limit.")


def _content(ledger):
    return ledger.model_dump(mode="json", exclude={"revision"})


def validate_delta(session, request, ledgers, sources):
    """Check requested content and placement independently of assembly patches."""
    before = session.snapshot(); primary = session.primary_ledger_id
    new_ids = {s.project_id for s in sources.values()}
    if set(sources) != {s.key for s in request.sources} or len(new_ids) != len(sources) or new_ids & before.keys():
        reject("Invalid new source identity mapping.")
    if before.keys() - ledgers.keys() or any(l.project_id != lid or l.revision != session.revision + 1 for lid, l in ledgers.items()):
        reject("The multipart candidate changed project identity or revision.")
    for lid, original in before.items():
        if lid != primary and _content(ledgers[lid]) != _content(original):
            reject("Multipart creation cannot modify existing source definitions.")
    for key, source in sources.items():
        planned = next(s for s in request.sources if s.key == key)
        if source.assembly is not None or source.metadata.name != planned.name or source.project_id not in ledgers or _content(ledgers[source.project_id]) != _content(source):
            reject("The compiled source changed outside its private recipe.")
    root = ledgers[primary]; old = before[primary]
    if root.assembly is None:
        reject("The candidate needs an assembly.")
    root_data, old_data = _content(root), _content(old)
    if isinstance(request.target, InitializeTarget):
        if old.assembly is not None or root.metadata.name != request.target.name:
            reject("Invalid assembly initialization.")
        old_data["metadata"]["name"] = request.target.name
        old_data["assembly"] = root_data["assembly"]
        owner = root
        expected_new = new_ids
    else:
        if old.assembly is None or len(root.assembly.components) != len(old.assembly.components) + 1:
            reject("Add group must add exactly one instance.")
        group = root.assembly.components[-1]
        if root.assembly.components[:-1] != old.assembly.components or root.assembly.joints != old.assembly.joints or root.assembly.parts != old.assembly.parts:
            reject("Existing assembly content must remain unchanged.")
        owner = ledgers.get(group.sub_assembly_id or "")
        if owner is None or owner.project_id in before or owner.project_id in new_ids or owner.metadata.name != request.target.name:
            reject("Invalid private group definition.")
        if group.name != request.target.instance_name or group.placement.relative_to is not None or group.placement.origin != request.target.placement.origin or group.placement.rotation_deg != request.target.placement.rotation_deg:
            reject("The group placement differs from the requested placement.")
        old_data["assembly"] = root_data["assembly"]
        expected_new = new_ids | {owner.project_id}
        blank = LedgerStore.new(request.target.name).ledger
        blank = blank.model_copy(update={"project_id": owner.project_id, "assembly": owner.assembly})
        if _content(blank) != _content(owner):
            reject("The group contains unrequested data.")
    if root_data != old_data or set(ledgers) - set(before) != expected_new:
        reject("The candidate contains unrelated project changes.")
    assembly = owner.assembly
    if assembly is None or assembly.joints or assembly.parts or len(assembly.components) != len(request.instances):
        reject("New groups contain only the requested placement-only instances.")
    for component, planned in zip(assembly.components, request.instances):
        source_id = sources[planned.source.key].project_id if isinstance(planned.source, NewSourceRef) else planned.source.ledger_id
        if component.name != planned.name or component.sub_assembly_id != source_id or component.part_id or component.catalog_sku or component.placement.relative_to is not None or component.placement.origin != planned.placement.origin or component.placement.rotation_deg != planned.placement.rotation_deg:
            reject("A component differs from the requested source or placement.")
    for ledger in ledgers.values():
        validate_references(ledger.model_dump(mode="json"), ledgers)
        if ledger.assembly is not None:
            validate_joints(ledger.assembly)
            rows = assembly_instances(ledgers, ledger.project_id)
            if any(len(r.path) > MAX_BATCH_DEPTH for r in rows): reject("Assembly exceeds multipart depth.")


def compile_multipart(session, request: MultipartCreate, *, run=None, engine_dimensions: EngineDimensions | None = None) -> PreparedMultipart:
    # Revalidate even direct in-process calls whose mutable models may have changed.
    request = MultipartCreate.model_validate(request.model_dump(mode="json"))
    admit(session, request, run=run)
    sources = {}
    feature_ids = {}
    for planned in request.sources:
        if planned.threaded_hardware is not None:
            sources[planned.key] = _compile_threaded_hardware(planned)
            continue
        creation = PartCreate.model_validate(dict(message_id=request.message_id, base_revision=request.base_revision,
            name=planned.name, creation_version=3, operations=[s.model_dump(mode="json") for s in planned.steps]))
        identities = feature_ids.setdefault(planned.key, {}) if engine_dimensions is not None else None
        sources[planned.key] = compile_part_recipe(LedgerStore.new(planned.name).ledger, creation, feature_ids=identities)
    private = Session(primary_ledger_id=session.primary_ledger_id,
        stores={lid: LedgerStore(l) for lid, l in session.snapshot().items()})
    private.stores.update({s.project_id: LedgerStore(s.model_copy(deep=True)) for s in sources.values()})
    additions = [dict(op="add_instance", source_ledger_id=sources[i.source.key].project_id if isinstance(i.source, NewSourceRef) else i.source.ledger_id,
        name=i.name, placement=i.placement.model_dump(mode="json")) for i in request.instances]
    if isinstance(request.target, InitializeTarget):
        operations = [dict(op="initialize_assembly", name=request.target.name), *additions]
    else:
        operations = [dict(op="create_subassembly", name=request.target.name, instance_name=request.target.instance_name,
            placement=request.target.placement.model_dump(mode="json"), children=[{k: v for k, v in op.items() if k != "op"} for op in additions])]
    for start in range(0, len(operations), 16):
        command = AssemblyCommand.model_validate(dict(message_id=request.message_id, base_revision=private.revision,
            ledger_id=private.primary_ledger_id, scope="assembly_definition", operations=operations[start:start+16]))
        candidate, _ = prepare_command(private, command)
        private.stores = {lid: LedgerStore(l) for lid, l in candidate.items()}
    ledgers = session.stage(private.snapshot())
    validate_delta(session, request, ledgers, sources)
    if engine_dimensions is not None:
        root = ledgers[session.primary_ledger_id]
        assert isinstance(request.target, InitializeTarget) and root.assembly is not None
        by_source = {component.sub_assembly_id: component.id for component in root.assembly.components}
        root.engine_recipe = EngineRecipe(dimensions=engine_dimensions, bindings={
            key: EnginePartBinding(source_id=source.project_id, component_id=by_source[source.project_id],
                                   features=feature_ids[key])
            for key, source in sources.items()
        })
    return PreparedMultipart(ledgers, sources)


def _compile_threaded_hardware(planned: NewSource) -> Ledger:
    raw = LedgerStore.new(planned.name).ledger.model_dump(mode="json")
    dimensions = dict(designation="6x1", modeled_thread="6x1")
    recipe = planned.threaded_hardware
    if isinstance(recipe, ThreadedBoltRecipe):
        features = [dict(kind="fastener", name="Threaded bolt", operation="add",
            parameters=dict(diameter=6, length=recipe.length, thread_length=min(12, recipe.length),
                head_type="button", **dimensions))]
    else:
        features = [
            dict(kind="cylinder", name="Round nut body", operation="add",
                parameters=dict(diameter=10.8, height=4.8)),
            dict(kind="threaded_hole", name="Nut thread", operation="subtract",
                placement=dict(origin=[0, 0, 4.8]), parameters=dict(diameter=5.06, pitch=1, through=True, **dimensions)),
        ]
    raw["features"] = [dict(id=f"feat_{uuid4().hex}", **feature) for feature in features]
    return Ledger.model_validate(raw)


async def create_multipart(session, request, emit, *, run=None, prompt="", assumptions=None, plan_id=None, engine_dimensions=None, approved_plan=None, fit=None):
    base = session.snapshot()
    previous_preview = session.preview
    async def status(phase, completed=0, name=None):
        if run is not None:
            run.completed_sources, run.source_name = completed, name
        event("multipart.step", phase=phase, completed_sources=completed, total_sources=len(request.sources), source_name=name)
        await emit(MultipartStatus(message_id=request.message_id, phase=phase, completed_sources=completed,
            total_sources=len(request.sources), source_name=name))
    try:
        if plan_id:
            event("multipart.approved_plan", plan_id=plan_id)
        await status("compiling")
        prepared = compile_multipart(session, request, run=run, engine_dimensions=engine_dimensions)
        event("multipart.identities", sources={key: source.project_id for key, source in prepared.sources.items()})
        boxes = {}
        checks = []
        adjustment = ""
        for index, (key, source) in enumerate(prepared.sources.items()):
            await status("building_source", index, source.metadata.name)
            outcome = await build_design({source.project_id: source}, source.project_id)
            if not outcome.ok or outcome.stub:
                feature = next((f for f in source.features if f.id == outcome.feature_id), None)
                operation = f" during {feature.name or feature.kind}" if feature else ""
                raise CadenzaError(outcome.code or ErrorCode.GEOMETRY_KERNEL_FAILURE,
                    f"Building {source.metadata.name} failed{operation}. {outcome.detail}")
            if fit:
                boxes[key] = outcome.bbox
            del outcome
        await status("building_assembly", len(prepared.sources))
        outcome = await build_design(prepared.ledgers, session.primary_ledger_id)
        conflict = recovery.collision(request, prepared.ledgers, outcome.interference)
        if conflict and approved_plan:
            if session.snapshot() != base or session.multipart_run is not run:
                raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed during multipart generation.")
            correction = (recovery.corrected_request(request, boxes, fit)
                if fit and fit.movable and set(conflict.instances) == {fit.lower, fit.upper} else None)
            if correction:
                request, adjustment = correction
                checks.append(f"Original overlap: {conflict.volume_mm3:.6g} cubic mm. {adjustment}")
                event("multipart.placement_retry", instances=conflict.instances, axis=fit.axis, movable=fit.movable)
                # Only placement changed. Recompile with normal admission and delta checks, then rebuild all solids.
                prepared = compile_multipart(session, request, run=run)
                outcome = await build_design(prepared.ledgers, session.primary_ledger_id)
                conflict = recovery.collision(request, prepared.ledgers, outcome.interference)
            elif await recovery.ask_placement(session, approved_plan, request, conflict, emit):
                return
        if not outcome.ok or outcome.stub:
            detail = outcome.detail
            if conflict:
                names = [i.name for i in request.instances if i.key in conflict.instances]
                detail = f"{' and '.join(names)} overlap by {conflict.volume_mm3:.6g} cubic mm."
            stage = "Assembly recheck after one placement adjustment" if adjustment else "Assembly build"
            raise CadenzaError(outcome.code or ErrorCode.GEOMETRY_KERNEL_FAILURE,
                f"{stage} failed. {detail} The accepted design is unchanged.", interference=outcome.interference)
        if fit:
            checks.extend(recovery.fit_report(request, boxes, fit))
        else:
            checks.append("Pair gaps and worst-case tolerances were not checked.")
        checks.append("Motion and manufacturing suitability were not checked.")
        await status("verifying", len(prepared.sources))
        if session.snapshot() != base or (run is not None and session.multipart_run is not run):
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The project changed during multipart generation.")
        await publish_preview(session, prepared.ledgers, outcome, request.message_id, emit,
            summary=(f"Create {len(prepared.sources)} source parts and place {len(request.instances)} instances: "
                     + ", ".join(s.name for s in request.sources) + "." + (f" {adjustment}" if adjustment else "")),
            prompt_scope="assembly", prompt=prompt, assumptions=assumptions,
            recipe_source_ids=[s.project_id for s in prepared.sources.values()],
            extra_checks=[*checks, "The native build found no solid interference at the shown placements.",
                          "New instances use explicit placements only; no mating contact or motion constraint is established."])
        await status("preview_ready", len(prepared.sources))
    except BaseException:
        if session.preview is not previous_preview and session.preview and session.preview.message.message_id == request.message_id:
            session.preview = None
        raise


def start_run(session, request, emit, owner, *, approved_plan=None, prompt="", assumptions=None, fit=None):
    """Reserve before yielding so concurrent sockets cannot admit two batches."""
    if session.lock.locked():
        raise CadenzaError(ErrorCode.BUSY, "Please wait for the current action to finish.")
    if session.multipart_plan is not None and session.multipart_plan is not approved_plan:
        raise CadenzaError(ErrorCode.BUSY, "Generate or discard the reviewed multipart plan first.")
    admit(session, request)
    run = MultipartRun(request.message_id, owner, total_sources=len(request.sources))
    session.multipart_run = run

    async def execute():
        from cadenza_backend.diagnostics.diagnostics import request_trace
        from cadenza_contracts.messages import ErrorMessage
        async def terminal(phase):
            await emit(MultipartStatus(message_id=request.message_id, phase=phase,
                completed_sources=run.completed_sources, total_sources=run.total_sources, source_name=run.source_name))
        async def build():
            async with session.lock:
                await terminal("admitted")
                await create_multipart(session, request, emit, run=run, prompt=prompt, assumptions=assumptions,
                    plan_id=approved_plan.plan_id if approved_plan else None, approved_plan=approved_plan, fit=fit,
                    **({"engine_dimensions": approved_plan.engine_dimensions} if approved_plan and approved_plan.engine_dimensions else {}))
        try:
            with request_trace(session, request.model_dump(mode="json")):
                try:
                    await asyncio.wait_for(build(), timeout=BATCH_TIMEOUT_S)
                except asyncio.CancelledError:
                    event("multipart.cancelled", request_id=request.message_id)
                    raise
                except (CadenzaError, asyncio.TimeoutError) as exc:
                    if isinstance(exc, asyncio.TimeoutError):
                        exc = CadenzaError(ErrorCode.GEOMETRY_TIMEOUT,
                            f"Multipart generation exceeded its {BATCH_TIMEOUT_S:g} second batch deadline.")
                        event("multipart.batch_timeout", request_id=request.message_id)
                    await emit(ErrorMessage(message_id=request.message_id, code=exc.code,
                        message=exc.message, detail=exc.detail, interference=exc.interference))
                    await terminal("failed")
                except Exception as exc:
                    event("multipart.failed", error_type=type(exc).__name__)
                    await emit(ErrorMessage(message_id=request.message_id, code=ErrorCode.INTERNAL,
                        message="Multipart generation failed; the accepted project is unchanged."))
                    await terminal("failed")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Transport may have closed while a status/error was being delivered.
            session.logger.log("multipart.delivery_failed", message_id=request.message_id, error_type=type(exc).__name__)
        finally:
            if session.multipart_run is run:
                session.multipart_run = None

    run.task = asyncio.create_task(execute())
    return run


async def stop_run(session, *, owner=None, request_id=None):
    run = session.multipart_run
    if run is None or (owner is not None and run.owner is not owner) or (request_id is not None and run.request_id != request_id):
        return False
    if run.task is not None:
        if not run.cancel_requested:
            run.cancel_requested = True
            run.task.cancel()
        try:
            await asyncio.shield(run.task)
        except asyncio.CancelledError:
            if not run.task.done():
                raise
    if session.multipart_run is run:
        session.multipart_run = None
    return True
