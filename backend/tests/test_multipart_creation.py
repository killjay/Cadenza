import asyncio
from copy import deepcopy
from math import pi
from typing import Any

import pytest

from cadenza_backend.contracts_bridge import CadenzaError
from cadenza_backend.state.session import Session
from cadenza_backend.assembly.multipart_commands import compile_multipart, create_multipart, validate_delta
from cadenza_contracts.multipart_commands import MultipartCreate


def fixture_request(session, *, group=False):
    def stock(key, name, kind, parameters) -> dict[str, Any]:
        return dict(key=key, name=name, steps=[dict(op="create_step", local_id="local_stock",
            feature=dict(op="add_feature", kind=kind, name="Stock", operation="add", parameters=parameters,
                placement=dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0])))])
    sources = [stock("source_base", "BasePlate", "box", dict(length=100, width=60, height=8)),
        stock("source_spacer", "Spacer", "cylinder", dict(diameter=12, height=30)),
        stock("source_cap", "TopPlate", "box", dict(length=100, width=60, height=8))]
    sources[1]["steps"].append(dict(op="create_step", local_id="local_bore", feature=dict(op="add_feature",
        kind="hole", name="Bore", operation="subtract", parameters=dict(diameter=6, through=True),
        placement=dict(origin=[0, 0, 30], rotation_deg=[0, 0, 0]))))
    instances = [dict(key="instance_"+key, name=name, source=dict(kind="new", key=source),
        placement=dict(origin=origin, rotation_deg=[0, 0, 0])) for key, name, source, origin in (
            ("base", "Base", "source_base", [0, 0, 0]),
            ("left", "LeftSpacer", "source_spacer", [-30, 0, 8]),
            ("right", "RightSpacer", "source_spacer", [30, 0, 8]),
            ("cap", "Cap", "source_cap", [0, 0, 38]))]
    target = dict(mode="add_group", name="SecondFixture", instance_name="Second", placement=dict(
        origin=[200, 0, 0], rotation_deg=[0, 0, 30])) if group else dict(mode="initialize", name="TestFixture")
    return MultipartCreate.model_validate(dict(message_id="batch", base_revision=session.revision,
        primary_ledger_id=session.primary_ledger_id, target=target, sources=sources, instances=instances))


async def discard(_): pass


def sensor_bracket_plan(session):
    plan = fixture_request(session).model_dump(mode="json", include={"sources", "instances", "target"})
    plan["target"]["name"] = "Sensor Bracket"
    base, plate, cover = plan["sources"]
    for source, name, dimensions in (
        (base, "Mounting Base", (80, 50, 8)), (plate, "Adjustment Plate", (50, 35, 6)),
        (cover, "Cover", (54, 30, 3)),
    ):
        source["name"] = name
        length, width, height = dimensions
        source["steps"][0]["feature"].update(kind="box", parameters=dict(length=length, width=width, height=height))
    hole = plate["steps"][1]["feature"]
    hole.update(name="Adjustment hole", parameters=dict(diameter=5, through=True),
                placement=dict(origin=[-15, 0, 6], rotation_deg=[0, 0, 0]))
    plate["steps"].append(dict(op="create_step", local_id="local_row", feature=dict(op="add_linear_pattern",
        name="Adjustment row", target_local_id="local_bore", count=3, spacing=15, direction="+x")))
    del plan["instances"][2]
    for instance, source, origin, rotation in zip(plan["instances"], plan["sources"],
            ([0, 0, 0], [0, 12, 25.5], [0, 9, 43]), ([0, 0, 0], [90, 0, 0], [0, 0, 0])):
        instance.update(name=source["name"], placement=dict(origin=origin, rotation_deg=rotation))
    return plan


def verify_example_step(path, example, *, stroke=30):
    from build123d import import_step
    if example == "engine":
        expected_count = 6
        expected_volume = 60 * 60 * 40 - pi * 20.2**2 * 40
        expected_min, expected_max = (-30, -30, stroke + 30), (30, 30, stroke + 70)
    else:
        expected_count = 3
        expected_volume = 50 * 35 * 6 - 3 * pi * 2.5**2 * 6
        expected_min, expected_max = (-25, 6, 8), (25, 12, 43)
    exported = import_step(path)
    assert exported.is_valid and len(exported.solids()) == expected_count
    matches = [solid for solid in exported.solids() if solid.volume == pytest.approx(expected_volume)]
    assert len(matches) == 1
    box = matches[0].bounding_box()
    assert tuple(box.min) == pytest.approx(expected_min)
    assert tuple(box.max) == pytest.approx(expected_max)
    if example == "engine":
        radius = stroke / 2 + 12
        flywheel = [solid for solid in exported.solids()
                    if solid.volume == pytest.approx(pi * (radius**2 - 5.2**2) * 6)]
        assert len(flywheel) == 1
        wheel_box = flywheel[0].bounding_box()
        assert wheel_box.max.X - wheel_box.min.X == pytest.approx(2 * radius)


def stage_saved_engine(session):
    from cadenza_backend.assembly.engine_demonstrator import engine_plan
    from cadenza_contracts.ledger import EngineDimensions

    request = MultipartCreate(message_id="engine", primary_ledger_id=session.primary_ledger_id,
                              base_revision=session.revision, **engine_plan(40, 24).model_dump())
    dimensions = EngineDimensions(piston_diameter=40, stroke=24, piston_origin="default", stroke_origin="default")
    return compile_multipart(session, request, engine_dimensions=dimensions)


def test_saved_engine_delta_preserves_identities_and_rejects_drift():
    from cadenza_backend.assembly.engine_updates import stage_engine_update
    from cadenza_backend.state.ledger_store import LedgerStore

    session = Session()
    session.commit(stage_saved_engine(session).ledgers)
    unrelated = LedgerStore.new("Spare").ledger
    session.commit(session.stage({unrelated.project_id: unrelated}))
    before = session.snapshot()
    root = before[session.primary_ledger_id]
    candidate, summary, checks = stage_engine_update(session, stroke=30)
    edited = candidate[session.primary_ledger_id]
    assert edited.engine_recipe.bindings == root.engine_recipe.bindings
    assert edited.engine_recipe.dimensions.stroke == 30 and edited.engine_recipe.dimensions.stroke_origin == "user"
    assert edited.engine_recipe.dimensions.piston_origin == "default"
    assert candidate[unrelated.project_id].model_dump(exclude={"revision"}) == unrelated.model_dump(exclude={"revision"})
    assert "24 to 30 mm" in summary and any("Flywheel" in check for check in checks)
    assert session.snapshot() == before

    housing = root.engine_recipe.bindings["source_housing"]
    for binding in root.engine_recipe.bindings.values():
        original, updated = before[binding.source_id], candidate[binding.source_id]
        assert [feature.id for feature in original.features] == [feature.id for feature in updated.features]
        if original.features[0].kind == "revolve":
            assert original.features[0].parameters.corner_ids == updated.features[0].parameters.corner_ids
    assert stage_engine_update(session, stroke=24)[0] is None
    diameter_candidate, _, _ = stage_engine_update(session, piston_diameter=44)
    diameter = diameter_candidate[session.primary_ledger_id].engine_recipe.dimensions
    assert (diameter.piston_diameter, diameter.stroke, diameter.piston_origin) == (44, 24, "user")
    with pytest.raises(CadenzaError, match="12–42 mm"):
        stage_engine_update(session, stroke=80)
    changed = before[housing.source_id].model_copy(deep=True)
    changed.features[0].parameters.length = 62
    session.commit(session.stage({housing.source_id: changed}))
    with pytest.raises(CadenzaError, match="Geometry|geometry"):
        stage_engine_update(session, stroke=30)


def test_private_compile_and_repeated_source():
    session = Session(); before = session.snapshot(); request = fixture_request(session)
    prepared = compile_multipart(session, request)
    assert session.snapshot() == before and not session.history and session.preview is None
    assert len(prepared.ledgers) == 4
    assembly = prepared.ledgers[session.primary_ledger_id].assembly
    assert assembly and len(assembly.components) == 4 and not assembly.joints
    assert assembly.components[1].sub_assembly_id == assembly.components[2].sub_assembly_id
    assert all(l.revision == 1 for l in prepared.ledgers.values())
    assert "local_stock" not in str([l.model_dump() for l in prepared.ledgers.values()])


def test_final_delta_rejects_modified_placement():
    session = Session(); request = fixture_request(session); prepared = compile_multipart(session, request)
    changed = deepcopy(prepared.ledgers)
    assembly = changed[session.primary_ledger_id].assembly
    assert assembly is not None
    assembly.components[0].placement.origin[0] = 99
    with pytest.raises(CadenzaError):
        validate_delta(session, request, changed, prepared.sources)


def test_existing_group_preserves_sources_and_instances():
    session = Session(); first = compile_multipart(session, fixture_request(session)); session.commit(first.ledgers)
    before = session.snapshot(); request = fixture_request(session, group=True)
    for source in request.sources: source.name += " 2"
    result = compile_multipart(session, request)
    root = result.ledgers[session.primary_ledger_id]
    old_assembly = before[session.primary_ledger_id].assembly
    assert root.assembly is not None and old_assembly is not None
    assert root.assembly.components[:-1] == old_assembly.components
    assert len(result.ledgers) == 8 and root.assembly.components[-1].name == "Second"
    assert session.snapshot() == before


@pytest.mark.parametrize("defect", ["stale", "name", "primary", "work"])
def test_admission_rejects_without_mutating(defect):
    session = Session(); request = fixture_request(session); before = session.snapshot()
    if defect == "stale": request.base_revision = 9
    elif defect == "primary": request.primary_ledger_id = "other"
    elif defect == "name":
        session.commit(compile_multipart(session, request).ledgers)
        request = fixture_request(session, group=True); before = session.snapshot()
    else:
        # A legal per-source recipe becomes excessive after expanded occurrences.
        from cadenza_contracts.part_commands import PartCreationStep
        for label in ("local_pattern", "local_other"):
            request.sources[1].steps.append(PartCreationStep.model_validate(dict(op="create_step", local_id=label,
                feature=dict(op="add_linear_pattern", name="Row", target_local_id="local_stock", count=32,
                    spacing=20, direction="+x"))))
        for index in range(8):
            instance = request.instances[1].model_copy(deep=True)
            instance.key = f"instance_extra{index}"; instance.name = f"Extra {index}"
            request.instances.append(instance)
    with pytest.raises(CadenzaError): compile_multipart(session, request)
    assert session.snapshot() == before and session.preview is None


def test_native_preview_cancel_apply_history(tmp_path):
    from cadenza_backend.design.edit_preview import decide_preview
    from cadenza_contracts.messages import PreviewDecision
    from cadenza_backend.state.projects import ProjectRepository
    from cadenza_contracts.project import ProjectDocument
    session = Session(); request = fixture_request(session); before = session.snapshot()
    asyncio.run(create_multipart(session, request, discard))
    assert session.preview and session.snapshot() == before and not session.history
    assert session.preview.outcome.step
    def decide(action):
        assert session.preview is not None
        return asyncio.run(decide_preview(session, PreviewDecision(message_id=action,
            base_revision=session.revision, preview_id=session.preview.id, action=action), discard))
    decide("cancel"); assert session.snapshot() == before and session.preview is None
    asyncio.run(create_multipart(session, request, discard)); decide("apply")
    assert len(session.history) == 1 and session.revision == 1 and len(session.stores) == 4
    undo = session.stage_undo(); assert undo is not None
    session.commit(undo[0], undo_index=undo[1])
    assert len(session.stores) == 1
    redo = session.stage_redo(); assert redo is not None
    session.commit(redo, redo=True); assert len(session.stores) == 4
    document = ProjectDocument(name="Fixture", primary_ledger_id=session.primary_ledger_id,
        ledgers=session.snapshot(), history=session.history, redo=session.redo)
    repository = ProjectRepository(tmp_path / "batch.sqlite3")
    pid, _ = repository.save(document, None, 0)
    assert repository.load(pid)[0] == document


@pytest.mark.parametrize("defect", ["collision", "disconnected", "no_effect"])
def test_native_failure_preserves_entire_project(defect):
    from cadenza_contracts.design_commands import AddBox, AddHole
    session = Session(); request = fixture_request(session); before = session.snapshot()
    if defect == "collision": request.instances[-1].placement.origin[2] = 20
    elif defect == "disconnected":
        extra = request.sources[-1].steps[0].model_copy(deep=True)
        extra.local_id = "local_island"
        assert isinstance(extra.feature, AddBox)
        extra.feature.placement.origin[0] = 300
        request.sources[-1].steps.append(extra)
    else:
        hole = request.sources[1].steps[-1].feature
        assert isinstance(hole, AddHole)
        hole.placement.origin[0] = 100
    with pytest.raises(CadenzaError): asyncio.run(create_multipart(session, request, discard))
    assert session.snapshot() == before and session.preview is None and not session.history and not session.redo


@pytest.mark.parametrize("failed_step", [1, 3, 4])
def test_worker_failure_never_leaves_orphans(monkeypatch, failed_step):
    from cadenza_backend.assembly import multipart_commands as commands
    from cadenza_backend.geometry_gateway.geometry_bridge import BuildOutcome
    calls = []
    async def build(*args):
        calls.append(args)
        return BuildOutcome(ok=len(calls) != failed_step, stub=False, detail="Injected worker failure")
    monkeypatch.setattr(commands, "build_design", build)
    session = Session(); before = session.snapshot()
    with pytest.raises(CadenzaError): asyncio.run(create_multipart(session, fixture_request(session), discard))
    assert len(calls) == failed_step and session.snapshot() == before and session.preview is None


@pytest.mark.parametrize("defect", ["omitted", "duplicate", "existing", "mixed"])
def test_recipe_verification_requires_all_new_sources(defect):
    from cadenza_backend.design.edit_preview import verify_edit
    session = Session(); prepared = compile_multipart(session, fixture_request(session))
    ids = [s.project_id for s in prepared.sources.values()]
    options: dict[str, Any] = {}
    if defect == "omitted": ids.pop()
    elif defect == "duplicate": ids.append(ids[0])
    elif defect == "existing": ids.append(session.primary_ledger_id)
    else: options = dict(recipe_source_id=ids[0], verification_scope=(ids[0], None))
    with pytest.raises(CadenzaError):
        asyncio.run(verify_edit(session.snapshot(), prepared.ledgers, "", recipe_source_ids=ids, **options))


def test_sixteen_instances_and_reused_source_do_not_change_definitions():
    from cadenza_backend.state.ledger_store import LedgerStore
    session = Session(); request = fixture_request(session)
    accepted = compile_multipart(session, request).sources["source_spacer"]
    session.stores[accepted.project_id] = LedgerStore(accepted)
    request.sources.pop(1)
    for instance in request.instances[1:3]:
        from cadenza_contracts.multipart_commands import ExistingSourceRef
        instance.source = ExistingSourceRef(kind="existing", ledger_id=accepted.project_id)
    for index in range(12):
        item = request.instances[1].model_copy(deep=True)
        item.key = f"instance_extra{index}"; item.name = f"Extra {index}"
        item.placement.origin[0] = 200 + index * 30
        request.instances.append(item)
    prepared = compile_multipart(session, request)
    assembly = prepared.ledgers[session.primary_ledger_id].assembly
    assert assembly is not None and len(assembly.components) == 16
    assert prepared.ledgers[accepted.project_id].features == accepted.features


def test_progress_delivery_failure_discards_candidate(monkeypatch):
    from cadenza_backend.assembly import multipart_commands as commands
    from cadenza_backend.geometry_gateway.geometry_bridge import BuildOutcome
    from cadenza_backend.design.edit_preview import PendingPreview
    async def build(*args): return BuildOutcome(ok=True, stub=False, detail="fixture")
    async def publish(session, ledgers, outcome, message_id, emit, **kwargs):
        from cadenza_contracts.messages import PreviewReady
        message = PreviewReady(message_id=message_id, preview_id="injected", base_revision=0, summary="fixture", changes=[], checks=[])
        session.preview = PendingPreview("injected", session.snapshot(), ledgers, outcome, message, [])
    async def emit(frame):
        if frame.phase == "preview_ready": raise ConnectionError("Socket closed")
    monkeypatch.setattr(commands, "build_design", build)
    monkeypatch.setattr(commands, "publish_preview", publish)
    session = Session(); before = session.snapshot()
    with pytest.raises(ConnectionError): asyncio.run(create_multipart(session, fixture_request(session), emit))
    assert session.preview is None and session.snapshot() == before


def test_rejected_duplicate_does_not_discard_existing_preview():
    from cadenza_backend.design.edit_preview import PendingPreview
    from cadenza_backend.geometry_gateway.geometry_bridge import BuildOutcome
    from cadenza_contracts.messages import PreviewReady
    session = Session(); request = fixture_request(session)
    message = PreviewReady(message_id=request.message_id, preview_id="existing", base_revision=0,
        summary="Existing proposal", changes=[], checks=[])
    preview = PendingPreview("existing", session.snapshot(), session.snapshot(),
        BuildOutcome(ok=True, stub=False, detail="fixture"), message, [])
    session.preview = preview
    with pytest.raises(CadenzaError): asyncio.run(create_multipart(session, request, discard))
    assert session.preview is preview


def test_add_group_retains_existing_planar_contact():
    from . import test_planar_attachment_commands as planar
    async def run():
        session = planar.fixture()
        await planar.commands.handle_assembly_command(session, planar.request(session), discard)
        await planar.decide(session)
        before = session.snapshot(); request = fixture_request(session, group=True)
        for source in request.sources: source.name += " new"
        await create_multipart(session, request, discard)
        assert session.preview and session.snapshot() == before
        assert len(session.preview.message.attachment_contacts) == 1
        candidate_assembly, old_assembly = session.preview.ledgers["root"].assembly, before["root"].assembly
        assert candidate_assembly is not None and old_assembly is not None
        assert candidate_assembly.joints == old_assembly.joints
    asyncio.run(run())


def test_reuse_rounded_source_preserves_v14():
    from geometry_engine.tests.test_hollow_post_bores import document
    from cadenza_geometry.edge_references import edge_candidates
    from cadenza_geometry.builder import build_solid
    from cadenza_backend.state.ledger_store import LedgerStore
    from cadenza_contracts.project import document_version
    from cadenza_contracts.ledger import Ledger
    from .test_edge_modifiers import resolve
    source = document('box', thickness=4, rotation=(0,0,0))
    resolved = resolve(source)
    edge = next(c['reference'] for c in edge_candidates(resolved,build_solid(resolved),7)
        if c['reference'].get('perimeter')=='outer')
    raw = source.model_dump(mode='json')
    raw['features'].append(dict(id='feat_round',kind='fillet',parameters=dict(radius=.5,edge=edge)))
    source = Ledger.model_validate(raw)
    session = Session(); session.stores[source.project_id] = LedgerStore(source)
    request = fixture_request(session).model_dump(mode='json')
    request['sources'] = [request['sources'][-1]]
    request['instances'] = [dict(key='instance_body',name='Body',source=dict(kind='existing',ledger_id=source.project_id),
        placement=dict(origin=[0,0,0],rotation_deg=[0,0,0])), request['instances'][-1]]
    request['instances'][-1]['placement']['origin'] = [200,0,0]
    before = session.snapshot()
    asyncio.run(create_multipart(session, MultipartCreate.model_validate(request), discard))
    assert session.preview and session.snapshot()==before
    assert session.preview.ledgers[source.project_id].features==source.features
    assert document_version([session.preview.ledgers])==14
