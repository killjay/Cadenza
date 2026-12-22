"""Reviewed multipart placements. Only an explicit per-Generate permission can move a limit."""
from dataclasses import replace
from uuid import uuid4

from cadenza_contracts.errors import CadenzaError, ErrorCode, Interference
from cadenza_contracts.multipart_commands import MultipartPlanResponse, PlacementConflict


def validate_fit(ready, fit):
    eligible = {i.key for i in ready.plan.instances if i.source.kind == "new" and not any(i.placement.rotation_deg)}
    pair = {fit.lower, fit.upper}
    if (ready.fixed_geometry or len(pair) != 2 or not pair <= eligible
            or (fit.movable is not None and fit.movable not in pair)
            or (ready.conflict and pair != set(ready.conflict.instances))):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "Choose two different unrotated new instances from this plan.")


def collision(request, ledgers, interference):
    if not interference:
        return None
    hit = Interference.model_validate(interference)
    root = ledgers[request.primary_ledger_id]
    owner = root if request.target.mode == "initialize" else ledgers[root.assembly.components[-1].sub_assembly_id]
    if hit.definition_id != owner.project_id or len(hit.component_a) != 1 or len(hit.component_b) != 1:
        return None
    rows = {c.id: i for c, i in zip(owner.assembly.components, request.instances)}
    a, b = rows.get(hit.component_a[0]), rows.get(hit.component_b[0])
    if not a or not b or a is b:
        return None
    return PlacementConflict(instances=[a.key, b.key], volume_mm3=hit.volume_mm3,
        question=f"{a.name} and {b.name} overlap by {hit.volume_mm3:.6g} cubic mm. Which placement can move?")


async def ask_placement(session, pending, request, conflict, emit):
    response = MultipartPlanResponse.model_validate_json(pending.response_json)
    if response.result.fixed_geometry:
        return False
    response.message_id = request.message_id
    response.revised_from = pending.plan_id
    response.plan_id = uuid4().hex
    response.result.conflict = conflict
    updated = replace(pending, plan_id=response.plan_id, response_json=response.model_dump_json())
    session.multipart_plan = updated
    try:
        await emit(response)
    except BaseException:
        if session.multipart_plan is updated:
            session.multipart_plan = None
        raise
    return True


def limits(request, boxes, fit):
    rows = {i.key: i for i in request.instances}
    lower, upper = rows[fit.lower], rows[fit.upper]
    axis = "XYZ".index(fit.axis)
    def bound(row, side):
        box = boxes.get(row.source.key)
        if not box:
            raise CadenzaError(ErrorCode.GEOMETRY_KERNEL_FAILURE, f"Could not measure {row.name} for the placement check.")
        return box[side][axis] + row.placement.origin[axis]
    gap = bound(upper, "min") - bound(lower, "max")
    return lower, upper, axis, gap


def corrected_request(request, boxes, fit):
    candidate = request.model_copy(deep=True)
    lower, upper, axis, gap = limits(candidate, boxes, fit)
    if gap >= 0:
        return None
    moving = lower if lower.key == fit.movable else upper
    old = moving.placement.origin[axis]
    new = old + (gap if moving is lower else -gap)
    moving.placement.origin[axis] = new
    return candidate, f"Moved {moving.name} along {fit.axis} from {old:.9g} mm to {new:.9g} mm to clear the overlap."


def fit_report(request, boxes, fit):
    lower, upper, axis, gap = limits(request, boxes, fit)
    gap = 0.0 if abs(gap) < 1e-9 else gap
    label = f"{lower.name} to {upper.name} along {fit.axis}"
    report = [f"{label}: nominal bounding-box gap {gap:.9g} mm."]
    if gap < 0:
        report.append("The bounding boxes overlap along this axis. The static solid check passed.")
    elif gap == 0:
        sources = {s.key: s for s in request.sources}
        def plain_box(row):
            steps = sources[row.source.key].steps
            return (len(steps) == 1 and getattr(steps[0].feature, "kind", None) == "box"
                    and not any(steps[0].feature.placement.rotation_deg))
        if plain_box(lower) and plain_box(upper):
            def extent(row, side, k):
                return boxes[row.source.key][side][k] + row.placement.origin[k]
            touching = all(min(extent(row, "max", k) for row in (lower, upper)) >
                           max(extent(row, "min", k) for row in (lower, upper))
                           for k in range(3) if k != axis)
            report.append("Flat box faces touch." if touching else "No shared face area between these boxes.")
        else:
            report.append("The envelope limits coincide. Actual surface contact is unchecked.")
    if fit.lower_tolerance is None or fit.upper_tolerance is None:
        report.append("Worst-case gap unchecked. Both facing-limit tolerances are required.")
    else:
        variation = fit.lower_tolerance + fit.upper_tolerance
        report.append(f"Worst-case envelope gap: minimum {gap - variation:.9g} mm, maximum {gap + variation:.9g} mm."
                      + (" Possible overlap at tolerance limits." if gap < variation else ""))
    return report
