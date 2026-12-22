"""Contracts, native admission and transactional ownership for selected-edge edits."""
import asyncio
import time
from copy import deepcopy
from typing import Any, cast
from unittest.mock import AsyncMock
import pytest
from pydantic import ValidationError
from cadenza_backend.state.session import Session
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.design.design_commands import compile_command, handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_backend.design.edit_preview import decide_preview, pending
from cadenza_backend.design.edge_modifiers import candidates
from cadenza_contracts.design_commands import DesignCommand
from cadenza_contracts.edge_modifiers import EdgeCandidatesRequest
from cadenza_contracts.ledger import Ledger, FilletFeature, ChamferFeature
from cadenza_contracts.messages import DesignPrompt, PreviewDecision, parse_client_message, parse_server_message
from cadenza_contracts.project import ProjectDocument, document_version, load_document
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.patch import PatchOp
from cadenza_geometry.builder import build_solid
from cadenza_geometry.plan import resolve as resolve_any, BuildPlan
from cadenza_geometry.edge_references import edge_candidates


def resolve(raw):
    plan = resolve_any(raw)
    assert isinstance(plan, BuildPlan)
    return plan


def source():
    return Ledger.model_validate(dict(features=[dict(id="feat_stock", kind="cylinder", name="Body",
        parameters=dict(diameter=40, height=20))]))


def selected(ledger):
    plan = resolve(ledger)
    return next(row["reference"] for row in edge_candidates(plan, build_solid(plan)) if row["points"][0][2] > 10)


def setup():
    ledger = source()
    session = Session(primary_ledger_id=ledger.project_id, stores={ledger.project_id: LedgerStore(ledger)})
    return session, ledger, selected(ledger)


def command(session, operations):
    return DesignCommand.model_validate(dict(message_id="fillet", base_revision=session.revision,
        ledger_id=session.primary_ledger_id, operations=operations))


def add(edge, radius=1) -> dict[str, Any]:
    return dict(op="add_fillet", name="Top rim", radius=radius, edge=edge)


async def discard(_):
    pass


def decide(session, action):
    assert session.preview
    asyncio.run(decide_preview(session, PreviewDecision(message_id=action, base_revision=session.revision,
        preview_id=session.preview.id, action=action), discard))


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
@pytest.mark.parametrize("change", ["add", "radius", "remove", "replace_features", "upstream"])
def test_general_graph_cannot_author_fillets(monkeypatch, inline, change, modifier):
    from cadenza_backend.orchestration import graph
    ledger = source()
    edge = selected(ledger)
    raw: dict[str, Any] = ledger.model_dump(mode="json")
    parameter = "radius" if modifier == "fillet" else "width"
    fillet = dict(id="feat_round", kind=modifier, parameters={parameter: 1, "edge": edge})
    if change != "add":
        raw["features"].append(fillet)
    path = "/features"
    if inline:
        raw["assembly"] = dict(parts=[dict(id="part_body", features=raw["features"])],
            components=[dict(id="comp_body", part_id="part_body")])
        raw["features"] = []
        path = "/assembly/parts/0/features"
    ledger = Ledger.model_validate(raw)
    session = Session(primary_ledger_id=ledger.project_id, stores={ledger.project_id: LedgerStore(ledger)})
    if change == "add":
        op = dict(op="add", path=path+"/-", value=fillet)
    elif change == "radius":
        op = dict(op="replace", path=path+"/1/parameters/"+parameter, value=2)
    elif change == "remove":
        op = dict(op="remove", path=path+"/1")
    elif change == "replace_features":
        features = [feature.model_dump(mode="json") for feature in
            (ledger.assembly.parts[0].features if ledger.assembly else ledger.features)]
        features[1]["parameters"][parameter] = 2
        op = dict(op="replace", path=path, value=features)
    else:
        op = dict(op="replace", path=path+"/0/parameters/height", value=24)
    build = AsyncMock()
    monkeypatch.setattr(graph, "build_design", build)
    state = cast(graph.AgentState, dict(session=session, message_id="guard", prompt="Change part",
        emit=discard, started=time.perf_counter(), needs_clarification=False, targets=[],
        ops=[PatchOp.model_validate(op | dict(ledger_id=ledger.project_id))]))
    before = session.snapshot()
    if change == "upstream":
        asyncio.run(graph.build_node(state))
        build.assert_awaited_once()
    else:
        with pytest.raises(CadenzaError, match="Properties") as exc:
            asyncio.run(graph.build_node(state))
        assert exc.value.code == "AGENT_INVALID_OUTPUT"
        build.assert_not_awaited()
    assert session.snapshot() == before and session.revision == 0
    assert not session.history and pending(session) is None and len(session.artifacts) == 0


@pytest.mark.parametrize("invalid", ["bool", "nan", "zero", "negative", "string", "version_bool", "ordinal", "same_faces", "reverse_faces", "wrong_role", "wrong_operation"])
def test_strict_commands_and_semantic_identity(invalid):
    session, ledger, edge = setup()
    op = add(edge)
    if invalid in ("bool", "nan", "zero", "negative", "string"):
        op["radius"] = dict(bool=True, nan=float("nan"), zero=0, negative=-1, string="1")[invalid]
    elif invalid == "version_bool": edge["version"] = True
    elif invalid == "ordinal": edge["index"] = 1
    elif invalid == "same_faces": edge["faces"][1] = edge["faces"][0]
    elif invalid == "reverse_faces": edge["faces"].reverse()
    elif invalid == "wrong_role": edge["faces"][0]["role"] = "seam"
    elif invalid == "wrong_operation": edge["faces"][0]["operation"] = "subtract"
    with pytest.raises(ValidationError): command(session, [op])


def test_contract_roundtrip_v3_and_history_gate():
    session, ledger, edge = setup()
    req = command(session, [add(edge)])
    assert parse_client_message(req.model_dump_json()) == req
    raw = ledger.model_dump(mode="json")
    raw["features"].append(dict(id="feat_round", kind="fillet", parameters=dict(radius=1, edge=edge)))
    finished = Ledger.model_validate(raw)
    for snapshots in ([{ledger.project_id: finished}], [{ledger.project_id: ledger}, {ledger.project_id: finished}]):
        assert document_version(snapshots) == 3
    data = dict(name="Rounded", primary_ledger_id=ledger.project_id, ledgers={ledger.project_id: ledger}, redo=[{ledger.project_id: finished}])
    for version in (1, 2):
        with pytest.raises(ValidationError): ProjectDocument.model_validate(data | dict(document_version=version))
    doc = ProjectDocument.model_validate(data | dict(document_version=3))
    assert load_document(doc.model_dump(mode="json")) == doc
    assert document_version([{ledger.project_id: ledger}]) == 1
    # The new native semantics cannot reinterpret the positioned legacy cutter.
    with pytest.raises(ValidationError):
        Ledger.model_validate(raw | dict(features=raw["features"][:-1]+[raw["features"][-1] | dict(kind="edge_fillet")]))
    with pytest.raises(ValidationError):
        Ledger.model_validate(raw | dict(features=raw["features"][:-1]+[raw["features"][-1] | dict(placement=dict(origin=[1,0,0]))]))


@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_preview_cancel_apply_history_reopen_and_export(tmp_path, modifier):
    from cadenza_backend.state.projects import ProjectRepository
    session, ledger, edge = setup(); before = session.snapshot()
    parameter = "radius" if modifier == "fillet" else "width"
    request = command(session, [dict(op="add_"+modifier, name="Finish", edge=edge, **{parameter: 1})])
    asyncio.run(handle_design_command(session, request, discard))
    assert session.preview and session.snapshot() == before and not session.history
    assert session.preview.outcome.step and session.preview.outcome.volume_mm3 is not None
    assert session.preview.outcome.volume_mm3 < sum(s.volume for s in build_solid(resolve(ledger)).solids())
    decide(session, "cancel"); assert session.snapshot() == before
    asyncio.run(handle_design_command(session, request, discard)); decide(session, "apply")
    assert len(session.history) == 1
    fid = session.stores[ledger.project_id].ledger.features[-1].id
    asyncio.run(handle_design_command(session, command(session, [dict(op="update_"+modifier, feature_id=fid, **{parameter: 2})]), discard))
    decide(session, "apply")
    assert session.stores[ledger.project_id].ledger.features[-1].parameters.model_dump()[parameter] == 2
    undo = session.stage_undo(); assert undo; session.commit(undo[0], undo_index=undo[1])
    assert session.stores[ledger.project_id].ledger.features[-1].parameters.model_dump()[parameter] == 1
    redo = session.stage_redo(); assert redo; session.commit(redo, redo=True)
    doc = ProjectDocument(document_version=document_version([session.snapshot(), *session.history, *session.redo]),
        name="Rounded", primary_ledger_id=ledger.project_id, ledgers=session.snapshot(), history=session.history, redo=session.redo)
    repository = ProjectRepository(tmp_path / "edges.sqlite3")
    pid, version = repository.save(doc, None, 0)
    loaded, actual = repository.load(pid)
    assert actual == version and loaded == doc and loaded.document_version == (14 if edge["version"] == 7 else 13 if edge["version"] == 6 else 12 if edge["version"] == 5 else 7 if edge["version"] == 4 else 6 if edge["version"] == 3 else 5 if edge["version"] == 2 else 3 if modifier == "fillet" else 4)
    assert build_solid(resolve(loaded.ledgers[ledger.project_id])).is_valid


@pytest.mark.parametrize("failure", ["radius", "missing", "stale", "cancelled"])
@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_failures_leave_accepted_state(monkeypatch, failure, modifier):
    from cadenza_backend.design import design_commands
    session, ledger, edge = setup(); before = session.snapshot()
    if failure == "missing": edge["faces"][0]["feature_id"] = "feat_absent"
    req = command(session, [dict(op="add_"+modifier, name="Finish", edge=edge,
        **{("radius" if modifier == "fillet" else "width"): 100 if failure == "radius" else 1})])
    if failure == "stale": req.base_revision = 99
    if failure == "cancelled": monkeypatch.setattr(design_commands, "build_design", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises((CadenzaError, asyncio.CancelledError)): asyncio.run(handle_design_command(session, req, discard))
    assert session.snapshot() == before and not session.preview and not session.history


def test_discovery_roundtrip_and_prompt_target_admission(monkeypatch):
    from cadenza_backend.design import design_prompts
    session, ledger, edge = setup(); emitted = []
    async def emit(frame): emitted.append(frame)
    asyncio.run(candidates(session, EdgeCandidatesRequest(message_id="edges", ledger_id=ledger.project_id, base_revision=0), emit))
    response = emitted[-1]
    assert len(response.candidates) == 2 and parse_server_message(response.model_dump_json()) == response
    req = DesignPrompt.model_validate(dict(message_id="ai", base_revision=0, ledger_id=ledger.project_id, scope="source", prompt="Round this rim to 1 mm", edge=edge))
    client = AsyncMock(); client.complete_json.return_value = dict(kind="proposal", description="Round the selected rim", radius=1)
    asyncio.run(handle_design_prompt(session, req, emit, client=client))
    assert client.complete_json.await_count == 1 and session.preview and not session.history
    schema = client.complete_json.call_args.kwargs["agent_card"].output_schema
    assert "EdgeReference" not in str(schema) and "feature_id" not in str(schema)
    decide(session, "cancel")
    changed = deepcopy(edge); changed["faces"][0]["role"] = "bottom_face"
    req.edge = type(req.edge).model_validate(changed) if req.edge else None
    client.reset_mock()
    # Force no candidates to prove selection is checked before any inference.
    monkeypatch.setattr(design_prompts, "inspect", AsyncMock(return_value={"candidates": []}))
    with pytest.raises(CadenzaError): asyncio.run(handle_design_prompt(session, req, emit, client=client))
    client.complete_json.assert_not_called()


def test_general_interpreter_does_not_gain_fillet_generation():
    from cadenza_backend.agents.runtime.design_intents import INTENT
    _, _, edge = setup()
    with pytest.raises(ValidationError): INTENT.validate_python(dict(kind="proposal", description="Injected", operations=[add(edge)]))


@pytest.mark.parametrize("target", ["outer", "centre"])
@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_unmodified_mounting_pattern_checks_remain_active(target, modifier):
    from .test_part_recipes import flange, request
    from cadenza_backend.parts.part_recipes import compile_part_recipe
    ledger=compile_part_recipe(LedgerStore.new("Flange").ledger,request(flange()))
    plan=resolve(ledger)
    rows=edge_candidates(plan,build_solid(plan))
    ref=next(row["reference"] for row in rows if row["reference"]["curve"]=="circle" and row["points"][0][2]>7
        and (any(a["feature_kind"]=="hole" for a in row["reference"]["faces"]) if target=="centre" else
             all(a["feature_kind"]=="cylinder" for a in row["reference"]["faces"])))
    session=Session(primary_ledger_id=ledger.project_id,stores={ledger.project_id:LedgerStore(ledger)})
    asyncio.run(handle_design_command(session,command(session,[dict(op="add_"+modifier,name="Finish",edge=ref,
        **{("radius" if modifier == "fillet" else "width"):1})]),discard))
    assert session.preview and any("6 total instances" in check for check in session.preview.message.checks)


@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_conflicting_updates_are_rejected_in_either_order(modifier):
    session, ledger, edge = setup()
    raw = ledger.model_dump(mode="json")
    parameter = "radius" if modifier == "fillet" else "width"
    raw["features"].append(dict(id="feat_round", kind=modifier, parameters=dict(edge=edge,**{parameter:1})))
    session.stores[ledger.project_id] = LedgerStore(Ledger.model_validate(raw))
    ops = [dict(op="update_"+modifier, feature_id="feat_round", **{parameter:2}), dict(op="set_suppressed", feature_id="feat_round", suppressed=True)]
    for operations in (ops, ops[::-1]):
        with pytest.raises(CadenzaError): compile_command(session, command(session, operations))


@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_shared_scope_and_make_independent_preserve_relative_edges(modifier):
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.assembly_commands import AssemblyCommand
    session, ledger, edge = setup()
    root = Ledger.model_validate(dict(assembly=dict(components=[
        dict(id="comp_first",name="First",sub_assembly_id=ledger.project_id,placement=dict(rotation_deg=[0,0,30])),
        dict(id="comp_second",name="Second",sub_assembly_id=ledger.project_id,placement=dict(origin=[100,0,0]))])))
    session.primary_ledger_id = root.project_id; session.stores[root.project_id] = LedgerStore(root)
    req = DesignPrompt.model_validate(dict(message_id="shared",base_revision=0,ledger_id=ledger.project_id,scope="source",
        prompt="Finish to 1 mm",edge=edge,edge_operation=modifier,edit_context=dict(component_path=["comp_first"],shared_source_confirmed=False)))
    client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="Finish shared rim",**{("radius" if modifier == "fillet" else "width"):1})
    emitted=[]
    async def emit(frame):emitted.append(frame)
    asyncio.run(handle_design_prompt(session,req,emit,client=client))
    client.complete_json.assert_not_called();assert not session.preview
    assert any(getattr(frame,"needs_clarification",False) for frame in emitted)
    assert req.edit_context is not None
    req.edit_context.shared_source_confirmed=True
    asyncio.run(handle_design_prompt(session,req,emit,client=client))
    shared_preview=pending(session);assert shared_preview
    assert any("2 instance" in check for check in shared_preview.message.checks)
    decide(session,"apply")
    independent=AssemblyCommand.model_validate(dict(message_id="copy",base_revision=session.revision,ledger_id=root.project_id,
        owner_path=[],scope="occurrence",operations=[dict(op="make_independent",component_id="comp_first",name="Private body")]))
    asyncio.run(handle_assembly_command(session,independent,emit));assert session.preview
    decide(session,"apply")
    assembly=session.stores[root.project_id].ledger.assembly;assert assembly
    private=assembly.components[0].sub_assembly_id;assert private and private!=ledger.project_id
    assert assembly.components[1].sub_assembly_id==ledger.project_id
    copied=session.stores[private].ledger.features[-1]
    assert isinstance(copied, (FilletFeature, ChamferFeature))
    assert copied.kind==modifier and copied.parameters.edge.model_dump(mode="json")==edge
    assert build_solid(resolve(session.stores[private].ledger)).is_valid


@pytest.mark.parametrize("result", [dict(kind="clarification",question="What radius?"),dict(kind="unsupported",reason="Chamfer is unavailable"),
    dict(kind="proposal",description="Injected",radius=1,edge={}),dict(kind="proposal",description="Invalid",radius=-1)])
def test_bounded_ai_results_cannot_mutate_without_valid_radius(result):
    session,ledger,edge=setup();before=session.snapshot()
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Finish this edge",edge=edge))
    client=AsyncMock();client.complete_json.return_value=result
    if result["kind"]=="proposal":
        with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(session,req,discard,client=client))
    else:asyncio.run(handle_design_prompt(session,req,discard,client=client))
    assert session.snapshot()==before and not session.history and not session.preview
    assert client.complete_json.await_count==1


@pytest.mark.parametrize("provider", ["anthropic","deepseek"])
@pytest.mark.parametrize("modifier", ["fillet", "chamfer"])
def test_edge_schema_with_actual_provider_adapter_offline(monkeypatch,provider,modifier):
    import json
    import httpx
    from types import SimpleNamespace
    from .test_model_client_usage import client,install_http
    from cadenza_backend.agents.runtime.edge_intents import CARD as FILLET_CARD,INTENT as FILLET_INTENT,CHAMFER_CARD,CHAMFER_INTENT
    CARD,INTENT = (FILLET_CARD,FILLET_INTENT) if modifier == "fillet" else (CHAMFER_CARD,CHAMFER_INTENT)
    parameter = "radius" if modifier == "fillet" else "width"
    result=dict(kind="proposal",description="Finish selected rim",**{parameter:2});calls=[]
    original=deepcopy(CARD.output_schema)
    if provider=="anthropic":
        import anthropic
        async def create(**kwargs):
            schema=kwargs["tools"][0]["input_schema"]
            assert schema["type"]=="object" and not any(k in schema for k in ("oneOf","anyOf","allOf"))
            assert "EdgeReference" not in str(schema);calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(type="tool_use",name="emit",input={"result":result})],stop_reason="tool_use",usage=None)
        monkeypatch.setattr(anthropic,"AsyncAnthropic",lambda **kw:SimpleNamespace(messages=SimpleNamespace(create=create),close=AsyncMock()))
    else:
        def respond(request):
            data=json.loads(request.content);assert data["response_format"]=={"type":"json_object"};calls.append(data)
            return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(result)}}]})
        install_http(monkeypatch,respond)
    parsed=INTENT.validate_python(asyncio.run(client(provider).complete_json(stage="machinist",agent_card=CARD,user="Offline radius")))
    assert parsed.kind=="proposal" and getattr(parsed,parameter)==2 and len(calls)==1 and CARD.output_schema==original


@pytest.mark.parametrize("width", [True, "1", 0, -1, float("nan"), float("inf")])
def test_chamfer_rejects_invalid_distances(width):
    session, _, edge = setup()
    with pytest.raises(ValidationError):
        command(session, [dict(op="add_chamfer", name="Bevel", width=width, edge=edge)])


@pytest.mark.parametrize("location", ["current", "history", "redo", "inline"])
def test_chamfer_requires_v4_in_every_snapshot(location):
    session, ledger, edge = setup()
    raw = ledger.model_dump(mode="json")
    raw["features"].append(dict(id="feat_bevel", kind="chamfer", parameters=dict(width=1, edge=edge)))
    if location == "inline":
        raw["assembly"] = dict(parts=[dict(id="part_body", features=raw["features"])], components=[dict(id="comp_body", part_id="part_body")])
        raw["features"] = []
    finished = Ledger.model_validate(raw)
    data: dict[str, Any] = dict(name="Bevel", primary_ledger_id=ledger.project_id, ledgers={ledger.project_id: finished if location in ("current", "inline") else ledger})
    if location in ("history", "redo"): data[location] = [{ledger.project_id: finished}]
    for version in (1,2,3):
        with pytest.raises(ValidationError): ProjectDocument.model_validate(data | dict(document_version=version))
    doc = ProjectDocument.model_validate(data | dict(document_version=4))
    assert load_document(doc.model_dump(mode="json")) == doc
    assert document_version([doc.ledgers,*doc.history,*doc.redo]) == 4


@pytest.mark.parametrize("response", ["valid", "radius", "extra", "clarify", "unsupported", "stale"])
def test_chamfer_prompt_is_bound_to_width_and_target(response):
    session, ledger, edge = setup(); before = session.snapshot()
    request = DesignPrompt.model_validate(dict(message_id="ai", base_revision=0, ledger_id=ledger.project_id,
        scope="source", prompt="Chamfer this edge 1 mm on each face", edge=edge, edge_operation="chamfer"))
    client = AsyncMock()
    result = dict(kind="proposal", description="Chamfer the selected edge", width=1)
    if response == "radius": result = dict(kind="proposal", description="Change operation", radius=1)
    if response == "extra": result["edge"] = edge
    if response == "clarify": result = dict(kind="clarification", question="What distance on each face?")
    if response == "unsupported": result = dict(kind="unsupported", reason="Unequal distances are unsupported")
    async def reply(**kwargs):
        if response == "stale": session.stores[ledger.project_id].ledger.metadata.name = "Changed during inference"
        return result
    client.complete_json.side_effect = reply
    if response in ("radius", "extra", "stale"):
        with pytest.raises(CadenzaError): asyncio.run(handle_design_prompt(session,request,discard,client=client))
    else: asyncio.run(handle_design_prompt(session,request,discard,client=client))
    assert client.complete_json.await_count == 1 and not session.history
    if response == "valid":
        assert session.preview
        decide(session,"apply")
        assert session.stores[ledger.project_id].ledger.features[-1].kind == "chamfer"
    else:
        assert pending(session) is None
        if response != "stale": assert session.snapshot() == before


def test_chamfer_suppress_restore_remove_and_required_contact():
    from .test_planar_attachment_commands import fixture, operation, request
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    session = fixture()
    # Pin a point near the spacer bottom rim; a 1 mm bevel removes that point.
    attachment = operation()
    attachment["target_b"]["point"] = [9.5, 0, 0]
    attachment["target_a"]["point"] = [-20.5, 0, 15]
    asyncio.run(handle_assembly_command(session, request(session, attachment), discard)); decide(session,"apply")
    ledger = session.stores["spacer"].ledger
    rows = edge_candidates(resolve(ledger), build_solid(resolve(ledger)))
    bottom = next(r["reference"] for r in rows if abs(r["points"][0][2]) < 1e-6)
    def edit(operations):
        return DesignCommand.model_validate(dict(message_id="bevel", base_revision=session.revision, ledger_id="spacer", operations=operations))
    before = session.snapshot(); history = list(session.history)
    with pytest.raises(CadenzaError):
        asyncio.run(handle_design_command(session, edit([dict(op="add_chamfer",name="Bottom bevel",width=1,edge=bottom)]),discard))
    assert session.snapshot() == before and session.history == history and pending(session) is None
    # The opposite rim does not remove the required contact point.
    top = next(r["reference"] for r in rows if r["points"][0][2] > 20)
    asyncio.run(handle_design_command(session, edit([dict(op="add_chamfer",name="Top bevel",width=1,edge=top)]),discard))
    preview = pending(session); assert preview and preview.message.attachment_contacts
    decide(session,"apply")
    fid = session.stores["spacer"].ledger.features[-1].id
    for suppressed in (True,False):
        asyncio.run(handle_design_command(session,edit([dict(op="set_suppressed",feature_id=fid,suppressed=suppressed)]),discard))
        decide(session,"apply")
        assert session.stores["spacer"].ledger.features[-1].suppressed == suppressed
    asyncio.run(handle_design_command(session,edit([dict(op="remove_feature",feature_id=fid)]),discard))
    decide(session,"apply")
    assert all(f.id != fid for f in session.stores["spacer"].ledger.features)
