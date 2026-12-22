"""Independent geometry and transaction acceptance for connected new parts."""
import asyncio
import json
import math
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from cadenza_backend.design.edit_preview import decide_preview, verify_edit
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.parts.part_commands import create_part, prompt_part
from cadenza_backend.parts.part_recipes import compile_part_recipe
from cadenza_backend.state.session import Session
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.messages import PartPrompt, PreviewDecision
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.part_commands import PartCreate


def step(label, feature) -> dict[str, Any]:
    return dict(op="create_step", local_id="local_" + label, feature=feature)


def primitive(kind, name, parameters, origin=(0, 0, 0)) -> dict[str, Any]:
    return dict(op="add_feature", kind=kind, name=name, operation="subtract" if kind == "hole" else "add",
        placement=dict(origin=list(origin), rotation_deg=[0, 0, 0]), parameters=parameters)


def flange(count=6) -> list[dict[str, Any]]:
    return [step("stock", primitive("cylinder", "Flange", dict(diameter=80, height=8))),
        step("centre", primitive("hole", "Centre bore", dict(diameter=12, through=True), (0, 0, 8))),
        step("mount", primitive("hole", "Mounting hole", dict(diameter=6, through=True), (30, 0, 8))),
        step("circle", dict(op="add_circular_pattern", name="Mounting holes", target_local_id="local_mount", count=count, center_xy=[0, 0]))]


def request(operations=None, **overrides):
    return PartCreate.model_validate(dict(message_id="recipe", base_revision=0, name="Flange",
        creation_version=3, operations=operations if operations is not None else flange()) | overrides)


async def discard(_):
    pass


def decide(session, action):
    assert session.preview is not None
    decision = PreviewDecision(message_id=action, base_revision=session.revision, preview_id=session.preview.id, action=action)
    asyncio.run(decide_preview(session, decision, discard))
    return decision


def test_compiler_uses_server_ids_and_preserves_private_owner():
    source = LedgerStore.new("Flange").ledger
    before = source.model_dump()
    candidate = compile_part_recipe(source, request())
    assert source.model_dump() == before
    assert len({f.id for f in candidate.features}) == 4
    assert all(f.id.startswith("feat_") for f in candidate.features)
    assert candidate.features[-1].parameters.model_dump()["target_feature"] == candidate.features[2].id
    assert candidate.features[-1].operation == "subtract"
    assert "local_" not in candidate.model_dump_json()


@pytest.mark.parametrize("invalid", ["duplicate", "forward", "missing", "self", "external", "pattern_seed", "gear_seed", "mixed", "update", "injected_id", "rotated", "relative", "count_bool", "version_bool"])
def test_invalid_recipe_references_and_types(invalid):
    ops = flange()
    overrides = {}
    if invalid == "duplicate": ops[1]["local_id"] = ops[0]["local_id"]
    elif invalid == "forward": ops[2], ops[3] = ops[3], ops[2]
    elif invalid in ("missing", "self", "external"):
        ops[3]["feature"]["target_local_id"] = {"missing": "local_absent", "self": "local_circle", "external": "feat_existing"}[invalid]
    elif invalid == "pattern_seed": ops.append(step("other", ops[-1]["feature"] | dict(target_local_id="local_circle")))
    elif invalid == "gear_seed": ops[2]["feature"] = dict(op="add_gear", name="Gear", module=1, teeth=24, height=8, placement={})
    elif invalid == "mixed": ops[0] = ops[0]["feature"]
    elif invalid == "update": ops[1]["feature"] = dict(op="set_dimension", feature_id="feat_fake", parameter="height", value=9)
    elif invalid == "injected_id": ops[3]["feature"]["target_feature"] = "feat_fake"
    elif invalid == "rotated": ops[2]["feature"]["placement"]["rotation_deg"] = [0, 0, 45]
    elif invalid == "relative": ops[2]["feature"]["placement"]["relative_to"] = "local_stock"
    elif invalid == "count_bool": ops[3]["feature"]["count"] = True
    elif invalid == "version_bool": overrides["creation_version"] = True
    with pytest.raises(ValidationError): request(ops, **overrides)


def test_limits_and_legacy_contracts():
    for version in (1, 2):
        with pytest.raises(ValidationError): request(creation_version=version)
        assert request([flange()[0]["feature"]], creation_version=version)
    ops = [step(f"item_{i}", flange()[0]["feature"]) for i in range(32)]
    assert len(request(ops).operations) == 32
    with pytest.raises(ValidationError): request(ops + [step("extra", flange()[0]["feature"])])
    ops = flange()[:3] + [step(f"pattern_{i}", flange()[-1]["feature"] | dict(count=count)) for i, count in enumerate([32, 32, 32, 32, 5])]
    assert request(ops)  # 4*31 + 4 = 128; geometry overlaps deliberately, admission only.
    ops[-1]["feature"]["count"] = 6
    with pytest.raises(ValidationError, match="128"): request(ops)


@pytest.mark.parametrize("count", [4, 6, 8])
def test_native_flange_dimensions_bores_and_step_roundtrip(count, tmp_path):
    from build123d import GeomType, export_step, import_step
    from cadenza_geometry.plan import resolve, BuildPlan
    from cadenza_geometry.builder import build_solid
    source = compile_part_recipe(LedgerStore.new("Flange").ledger, request(flange(count)))
    plan = resolve(source.model_dump(mode="json"))
    assert isinstance(plan, BuildPlan)
    solid = build_solid(plan)
    path = tmp_path / "flange.step"
    export_step(solid, path)
    for shape in (solid, import_step(path)):
        assert shape.is_valid and len(shape.solids()) == 1
        assert sum(s.volume for s in shape.solids()) == pytest.approx(math.pi * 8 * (40**2 - 6**2 - count * 3**2))
        assert tuple(shape.bounding_box().size) == pytest.approx((80, 80, 8))
        bores = []
        for face in shape.faces():
            if face.geom_type != GeomType.CYLINDER:
                continue
            radius, axis = face.radius, face.axis_of_rotation
            assert radius is not None and axis is not None
            if radius < 10:
                bores.append((axis.position.X, axis.position.Y, radius))
        expected = [(0, 0, 6)] + [(30 * math.cos(i*2*math.pi/count), 30 * math.sin(i*2*math.pi/count), 3) for i in range(count)]
        assert len(bores) == len(expected)
        for x, y, radius in expected:
            assert sum(math.isclose(bx, x, abs_tol=1e-5) and math.isclose(by, y, abs_tol=1e-5)
                and math.isclose(br, radius, abs_tol=1e-5) for bx, by, br in bores) == 1


def test_recipe_hole_total_counts_native_copies():
    source = compile_part_recipe(LedgerStore.new("Flange").ledger, request())
    # Reproduces the old feature-record count and proves legacy routes retain their policy.
    with pytest.raises(CadenzaError, match="candidate has 2"):
        asyncio.run(verify_edit({}, {source.project_id: source}, "Add seven holes.", verification_scope=(source.project_id, None)))
    checks = asyncio.run(verify_edit({}, {source.project_id: source}, "Add seven holes.",
        verification_scope=(source.project_id, None), recipe_source_id=source.project_id))
    assert any("7" in check and "total" in check for check in checks)
    with pytest.raises(CadenzaError, match="Requested 6"):
        asyncio.run(verify_edit({}, {source.project_id: source}, "Add six holes.",
            verification_scope=(source.project_id, None), recipe_source_id=source.project_id))
    # A qualified group is not the complete source total; native per-pattern checks still run.
    checks = asyncio.run(verify_edit({}, {source.project_id: source}, "Add six mounting holes and a centre bore.",
        verification_scope=(source.project_id, None), recipe_source_id=source.project_id))
    assert any("6 total instances" in check for check in checks)


def test_preview_cancel_apply_duplicate_history_and_reopen(tmp_path):
    from cadenza_backend.state.projects import ProjectRepository
    from cadenza_contracts.project import ProjectDocument
    session = Session()
    before = session.snapshot()
    asyncio.run(create_part(session, request(), discard))
    assert session.preview is not None and session.snapshot() == before and not session.history
    decide(session, "cancel")
    assert session.preview is None and session.snapshot() == before
    asyncio.run(create_part(session, request(), discard))
    decision = decide(session, "apply")
    assert len(session.stores) == 2 and len(session.history) == 1 and session.revision == 1
    accepted = session.snapshot()
    with pytest.raises(CadenzaError): asyncio.run(decide_preview(session, decision, discard))
    assert session.snapshot() == accepted
    undo = session.stage_undo(); assert undo
    session.commit(undo[0], undo_index=undo[1]); assert len(session.stores) == 1
    redo = session.stage_redo(); assert redo
    session.commit(redo, redo=True)
    document = ProjectDocument(name="Recipe", primary_ledger_id=session.primary_ledger_id,
        ledgers=session.snapshot(), history=session.history, redo=session.redo)
    repository = ProjectRepository(tmp_path / "recipe.sqlite3")
    pid, version = repository.save(document, None, 0)
    reopened, actual_version = ProjectRepository(repository.path).load(pid)
    assert reopened == document and actual_version == version
    assert "local_" not in reopened.model_dump_json()


@pytest.mark.parametrize("mode", ["linear", "blind", "revolve", "gear", "additive"])
def test_supported_recipe_chains(mode):
    ops = flange()
    if mode in ("linear", "blind"):
        ops = [step("stock", primitive("box", "Plate", dict(length=100, width=40, height=8))),
            step("mount", primitive("hole", "Mounting hole", dict(diameter=6, through=mode != "blind", depth=4 if mode == "blind" else None), (-30, 0, 8))),
            step("row", dict(op="add_linear_pattern", name="Row", target_local_id="local_mount", count=4, spacing=20, direction="+x"))]
    elif mode == "revolve":
        ops[0]["feature"] = dict(op="add_revolve", name="Flange", operation="add", angle=360,
            vertices=[[0, 0], [40, 0], [40, 8], [15, 8], [15, 12], [0, 12]],
            placement=dict(origin=[0, 0, 0], rotation_deg=[90, 0, 0]))
        ops[1]["feature"]["placement"]["origin"][2] = 12
    elif mode == "gear":
        ops[0]["feature"] = dict(op="add_gear", name="Gear", operation="add", module=2, teeth=40, height=8,
            pressure_angle_deg=20, shift=0, placement=dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0]))
        ops.insert(1, step("hub", primitive("cylinder", "Hub", dict(diameter=24, height=12))))
        ops[2]["feature"]["placement"]["origin"][2] = 12
        ops[3]["feature"]["placement"]["origin"][0] = 25
    elif mode == "additive":
        ops = [step("stock", primitive("box", "Plate", dict(length=100, width=40, height=8))),
            step("boss", primitive("cylinder", "Boss", dict(diameter=8, height=4), (-30, 0, 8))),
            step("row", dict(op="add_linear_pattern", name="Boss row", target_local_id="local_boss", count=4, spacing=20, direction="+x"))]
    session = Session(); before = session.snapshot()
    asyncio.run(create_part(session, request(ops), discard))
    assert session.preview is not None and session.preview.display_outcome and session.snapshot() == before
    assert any("every added copy has material effect" in c for c in session.preview.message.checks)


@pytest.mark.parametrize("mode", ["no_effect", "overlap", "blind_floor", "disconnected", "stale", "kernel_failure", "cancelled"])
def test_failures_preserve_accepted_state(monkeypatch, mode):
    from cadenza_backend.parts import part_commands
    session = Session(); before = session.snapshot()
    ops = flange()
    if mode == "no_effect": ops[2]["feature"]["placement"]["origin"][0] = 60
    elif mode == "overlap": ops[2]["feature"]["placement"]["origin"][0] = 4
    elif mode == "blind_floor": ops[2]["feature"]["parameters"].update(through=False, depth=20)
    elif mode == "disconnected": ops.append(step("island", primitive("cylinder", "Island", dict(diameter=4, height=5), (100, 0, 0))))
    if mode in ("kernel_failure", "cancelled"):
        monkeypatch.setattr(part_commands, "build_design", AsyncMock(side_effect=asyncio.CancelledError() if mode == "cancelled" else CadenzaError(ErrorCode.GEOMETRY_KERNEL_FAILURE, "Fixture failure")))
    with pytest.raises((CadenzaError, asyncio.CancelledError)):
        asyncio.run(create_part(session, request(ops, base_revision=99 if mode == "stale" else 0), discard))
    assert session.snapshot() == before and session.preview is None and not session.history and not session.redo


@pytest.mark.parametrize("mode", ["valid", "clarify", "forward", "missing_placement", "existing_edit", "old_version", "provider_error"])
def test_ai_recipe_is_versioned_single_call_and_atomic(mode):
    ops = flange()
    if mode == "forward": ops[2], ops[3] = ops[3], ops[2]
    if mode == "missing_placement": del ops[0]["feature"]["placement"]["rotation_deg"]
    if mode == "existing_edit": ops[1]["feature"] = dict(op="set_dimension", feature_id="feat_fake", parameter="height", value=10)
    result = dict(kind="proposal", description="Flange with mounting holes", operations=ops, assumptions=[])
    if mode == "clarify": result = dict(kind="clarification", question="What bolt-circle diameter?")
    client = SimpleNamespace(complete_json=AsyncMock(return_value=result))
    if mode == "provider_error":
        from cadenza_backend.agents.runtime.model_client import AIError
        client.complete_json.side_effect = AIError("Fixture failure")
    session = Session(); before = session.snapshot(); emitted = []
    async def emit(message): emitted.append(message)
    prompt = PartPrompt(message_id="recipe-ai", base_revision=0, creation_version=2 if mode == "old_version" else 3,
        name="Flange", prompt="Create the dimensioned flange with six mounting holes and a centre bore.")
    if mode in ("valid", "clarify"):
        asyncio.run(prompt_part(session, prompt, emit, client=client))
        assert (session.preview is not None) == (mode == "valid")
    else:
        with pytest.raises(CadenzaError): asyncio.run(prompt_part(session, prompt, emit, client=client))
        assert session.preview is None
    assert session.snapshot() == before and client.complete_json.call_count == 1
    assert json.loads(client.complete_json.call_args.kwargs["user"])["creation_version"] == prompt.creation_version


@pytest.mark.parametrize("assembly", [False, True])
def test_new_recipe_preserves_existing_sources_and_primary(assembly):
    existing = Ledger.model_validate(dict(features=[dict(id="feat_existing", kind="box", parameters=dict(length=10, width=10, height=5))]))
    owner = Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_existing", sub_assembly_id=existing.project_id)]))) if assembly else existing
    session = Session(primary_ledger_id=owner.project_id, stores={l.project_id: LedgerStore(l) for l in (existing, owner)})
    before = session.snapshot()
    asyncio.run(create_part(session, request(), discard))
    assert session.preview is not None and session.snapshot() == before
    for lid, source in before.items():
        assert session.preview.ledgers[lid].model_dump(exclude={"revision"}) == source.model_dump(exclude={"revision"})
    assert session.primary_ledger_id == owner.project_id
    decide(session, "cancel")
    assert session.snapshot() == before


def test_failed_native_verification_never_publishes_candidate(monkeypatch):
    from cadenza_backend.design import edit_preview
    original = edit_preview.inspect
    async def inspect(ledger, query, all_ledgers):
        if query["query_type"] == "pattern_effects":
            return {"error": "Fixture native verification failure"}
        return await original(ledger, query, all_ledgers)
    monkeypatch.setattr(edit_preview, "inspect", inspect)
    session = Session(); before = session.snapshot()
    with pytest.raises(CadenzaError, match="Fixture native"):
        asyncio.run(create_part(session, request(), discard))
    assert session.snapshot() == before and session.preview is None and not session.history
