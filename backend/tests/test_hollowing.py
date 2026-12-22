import asyncio
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock
import pytest
from cadenza_backend.state.session import Session
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_backend.design.edge_modifiers import verify_general_modifier_preservation
from cadenza_contracts.ledger import Ledger, HollowFeature, ShellFeature
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.project import ProjectDocument, document_version
from .test_edge_modifiers import command, decide, discard, resolve
from cadenza_geometry.builder import build_solid


def setup():
    ledger = Ledger.model_validate(dict(features=[dict(id="feat_stock",kind="box",name="Enclosure",parameters=dict(length=80,width=50,height=30))]))
    session = Session(primary_ledger_id=ledger.project_id,stores={ledger.project_id:LedgerStore(ledger)})
    opening: dict[str, Any] = dict(version=1,input_after_feature_id="feat_stock",face=dict(feature_id="feat_stock",feature_kind="box",operation="add",role="top_face"))
    return session,ledger,opening


def add(opening,thickness=2):
    return dict(op="add_hollow",name="Hollow part",thickness=thickness,opening=opening)


def test_preview_history_persistence_export_and_upstream(tmp_path):
    from cadenza_backend.state.projects import ProjectRepository
    from build123d import import_step
    session,ledger,opening=setup(); before=session.snapshot()
    req=command(session,[add(opening)])
    asyncio.run(handle_design_command(session,req,discard))
    assert session.preview and session.snapshot()==before
    assert any("Hollow part" in text for text in session.preview.message.checks)
    decide(session,"cancel");assert session.snapshot()==before
    asyncio.run(handle_design_command(session,req,discard));decide(session,"apply")
    fid=session.store.ledger.features[-1].id
    asyncio.run(handle_design_command(session,command(session,[dict(op="update_hollow",feature_id=fid,thickness=4)]),discard));decide(session,"apply")
    undo=session.stage_undo();assert undo;session.commit(undo[0],undo_index=undo[1])
    assert session.store.ledger.features[-1].model_dump()["parameters"]["thickness"]==2
    redo=session.stage_redo();assert redo;session.commit(redo,redo=True)
    asyncio.run(handle_design_command(session,command(session,[dict(op="set_dimension",feature_id="feat_stock",parameter="height",value=40)]),discard))
    assert session.preview and session.preview.outcome.step
    step=tmp_path/"hollow.step";step.write_bytes(session.preview.outcome.step)
    imported=import_step(step);assert imported.is_valid and len(imported.solids())==1
    assert imported.volume==pytest.approx(80*50*40-72*42*36)
    decide(session,"apply")
    doc=ProjectDocument(document_version=document_version([session.snapshot(),*session.history,*session.redo]),name="Hollow",primary_ledger_id=ledger.project_id,ledgers=session.snapshot(),history=session.history,redo=session.redo)
    repo=ProjectRepository(tmp_path/"hollow.sqlite3");pid,version=repo.save(doc,None,0);loaded,v=repo.load(pid)
    assert loaded==doc and v==version and loaded.document_version==8
    assert build_solid(resolve(loaded.ledgers[ledger.project_id])).is_valid


@pytest.mark.parametrize("failure",["oversize","missing","stale","cancelled","timeout"])
def test_atomic_rejection(monkeypatch,failure):
    from cadenza_backend.design import design_commands
    session,_,opening=setup();before=session.snapshot()
    if failure=="missing": opening["face"]["feature_id"]=opening["input_after_feature_id"]="feat_missing"
    req=command(session,[add(opening,100 if failure=="oversize" else 2)])
    if failure=="stale": req.base_revision=99
    if failure=="cancelled": monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=asyncio.CancelledError))
    if failure=="timeout": monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=TimeoutError("Worker timed out")))
    with pytest.raises((CadenzaError,asyncio.CancelledError,TimeoutError)):
        asyncio.run(handle_design_command(session,req,discard))
    assert session.snapshot()==before and not session.history and not session.preview and not session.artifacts


def test_suppression_restore_and_removal_dependencies():
    session,_,opening=setup()
    asyncio.run(handle_design_command(session,command(session,[add(opening)]),discard));decide(session,"apply")
    fid=session.store.ledger.features[-1].id
    for operation in [dict(op="remove_feature",feature_id="feat_stock"), dict(op="set_suppressed",feature_id="feat_stock",suppressed=True)]:
        before=session.snapshot()
        with pytest.raises(CadenzaError): asyncio.run(handle_design_command(session,command(session,[operation]),discard))
        assert session.snapshot()==before and not session.preview
    for suppressed in [True,False]:
        asyncio.run(handle_design_command(session,command(session,[dict(op="set_suppressed",feature_id=fid,suppressed=suppressed)]),discard))
        decide(session,"apply");assert session.store.ledger.features[-1].suppressed==suppressed
    asyncio.run(handle_design_command(session,command(session,[dict(op="remove_feature",feature_id=fid)]),discard));decide(session,"apply")
    assert len(session.store.ledger.features)==1


def test_targeted_ai_create_and_update_and_forged_selection(monkeypatch):
    import json
    from cadenza_backend.design import design_prompts
    session,ledger,opening=setup();client=AsyncMock()
    client.complete_json.return_value=dict(kind="proposal",description="Make 2 mm walls",thickness=2)
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Hollow this opening with 2 mm walls",hollow_opening=opening))
    asyncio.run(handle_design_prompt(session,req,discard,client=client));assert session.preview
    assert "feature_id" not in str(client.complete_json.call_args.kwargs["agent_card"].output_schema)
    decide(session,"apply")
    fid=session.store.ledger.features[-1].id
    client.complete_json.return_value=dict(kind="proposal",description="Make 4 mm walls",thickness=4)
    req=DesignPrompt(message_id="ai2",base_revision=session.revision,ledger_id=ledger.project_id,scope="source",prompt="Use 4 mm walls",feature_id=fid)
    asyncio.run(handle_design_prompt(session,req,discard,client=client));decide(session,"apply")
    assert json.loads(client.complete_json.call_args.kwargs["user"])["scope"]["hollow"]["current_thickness_mm"]==2
    assert session.store.ledger.features[-1].model_dump()["parameters"]["opening"]==opening
    session,ledger,opening=setup();client.reset_mock()
    req=DesignPrompt.model_validate(dict(message_id="bad",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="2 mm",hollow_opening=opening))
    monkeypatch.setattr(design_prompts,"inspect",AsyncMock(return_value={"error":"Opening changed"}))
    with pytest.raises(CadenzaError): asyncio.run(handle_design_prompt(session,req,discard,client=client))
    client.complete_json.assert_not_called()


@pytest.mark.parametrize("inline",[False,True])
@pytest.mark.parametrize("legacy",[False,True])
def test_general_guard_blocks_new_or_changed_hollow_definitions(inline,legacy):
    _,ledger,opening=setup(); raw=ledger.model_dump(mode="json")
    modifier=dict(id="feat_hollow",kind="shell" if legacy else "hollow",parameters=dict(thickness=-2,open_faces=[]) if legacy else dict(thickness=2,opening=opening))
    if inline: raw.update(features=[],assembly=dict(parts=[dict(id="part_body",features=[ledger.features[0].model_dump(mode="json")])],components=[]))
    before=Ledger.model_validate(raw);after=deepcopy(before)
    features=raw["assembly"]["parts"][0]["features"] if inline else raw["features"]
    features.append(modifier);after=Ledger.model_validate(raw)
    with pytest.raises(CadenzaError):verify_general_modifier_preservation({before.project_id:before},{after.project_id:after})
    changed=deepcopy(after);target=changed.assembly.parts[0].features[-1] if changed.assembly else changed.features[-1]
    assert isinstance(target,(HollowFeature,ShellFeature));target.parameters.thickness=3
    with pytest.raises(CadenzaError):verify_general_modifier_preservation({after.project_id:after},{changed.project_id:changed})


def test_shared_consent_and_independent_copy(tmp_path):
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.assembly_commands import AssemblyCommand
    from cadenza_contracts.design_commands import DesignCommand
    session,ledger,opening=setup()
    root=Ledger.model_validate(dict(assembly=dict(components=[
        dict(id="comp_first",name="First",sub_assembly_id=ledger.project_id,placement=dict(rotation_deg=[0,0,30])),
        dict(id="comp_second",name="Second",sub_assembly_id=ledger.project_id,placement=dict(origin=[200,0,0]))])))
    session.primary_ledger_id=root.project_id;session.stores[root.project_id]=LedgerStore(root)
    req=DesignPrompt.model_validate(dict(message_id="shared",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Hollow with 2 mm walls",hollow_opening=opening,
        edit_context=dict(component_path=["comp_first"],shared_source_confirmed=False)))
    client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="2 mm walls",thickness=2)
    asyncio.run(handle_design_prompt(session,req,discard,client=client));client.complete_json.assert_not_called();assert not session.preview
    assert req.edit_context is not None;req.edit_context.shared_source_confirmed=True
    asyncio.run(handle_design_prompt(session,req,discard,client=client));assert session.preview;decide(session,"apply")
    op=AssemblyCommand.model_validate(dict(message_id="copy",base_revision=session.revision,ledger_id=root.project_id,owner_path=[],scope="occurrence",
        operations=[dict(op="make_independent",component_id="comp_first",name="Private enclosure")]))
    asyncio.run(handle_assembly_command(session,op,discard));decide(session,"apply")
    assembly=session.stores[root.project_id].ledger.assembly;assert assembly
    private=assembly.components[0].sub_assembly_id;assert private and private!=ledger.project_id
    copied=session.stores[private].ledger.features[-1];assert copied.kind=="hollow"
    assert copied.parameters.opening.model_dump(mode="json")==opening
    req2=DesignCommand.model_validate(dict(message_id="private",base_revision=session.revision,ledger_id=private,
        operations=[dict(op="update_hollow",feature_id=copied.id,thickness=4)]))
    asyncio.run(handle_design_command(session,req2,discard));decide(session,"apply")
    assert session.stores[ledger.project_id].ledger.features[-1].model_dump()["parameters"]["thickness"]==2
    assert session.stores[private].ledger.features[-1].model_dump()["parameters"]["thickness"]==4
    from cadenza_backend.state.projects import ProjectRepository
    snapshot=session.snapshot()
    doc=ProjectDocument(document_version=document_version([snapshot]),name="Shared hollow assembly",primary_ledger_id=root.project_id,ledgers=snapshot)
    repo=ProjectRepository(tmp_path/"assembly.sqlite3");pid,_=repo.save(doc,None,0)
    loaded,_=repo.load(pid);assert loaded==doc and loaded.document_version==8


@pytest.mark.parametrize("failure",["invalid_thickness","selector_in_output","timeout","stale_inference"])
def test_invalid_ai_is_atomic(failure):
    session,ledger,opening=setup();before=session.snapshot();client=AsyncMock()
    result: dict[str, Any]=dict(kind="proposal",description="Walls",thickness=2)
    if failure=="invalid_thickness": result["thickness"]=True
    if failure=="selector_in_output": result["opening"]=opening
    client.complete_json.return_value=result
    if failure=="timeout":client.complete_json.side_effect=asyncio.TimeoutError
    if failure=="stale_inference":
        async def stale(**kwargs):
            session.store.ledger.revision+=1
            before[ledger.project_id].revision+=1
            return result
        client.complete_json.side_effect=stale
    req=DesignPrompt.model_validate(dict(message_id="invalid",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="2 mm",hollow_opening=opening))
    with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(session,req,discard,client=client))
    assert session.snapshot()==before and not session.preview and not session.history and not session.artifacts


def test_upstream_resize_and_conflicts():
    session,_,opening=setup()
    asyncio.run(handle_design_command(session,command(session,[add(opening)]),discard));decide(session,"apply")
    fid=session.store.ledger.features[-1].id
    asyncio.run(handle_design_command(session,command(session,[dict(op="set_dimension",feature_id="feat_stock",parameter="width",value=20)]),discard));decide(session,"apply")
    assert session.store.ledger.features[-1].model_dump()["parameters"]["opening"]==opening
    before=session.snapshot()
    for operations in [[dict(op="set_dimension",feature_id="feat_stock",parameter="width",value=3)],
        [dict(op="update_hollow",feature_id=fid,thickness=3),dict(op="update_hollow",feature_id=fid,thickness=4)]]:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(session,command(session,operations),discard))
        assert session.snapshot()==before and not session.preview


@pytest.mark.parametrize("case",["untouched","opened_centre","surviving_rim"])
def test_existing_contacts_use_actual_remaining_material(case):
    from . import test_planar_attachment_commands as planar
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    session=planar.fixture();op=planar.operation()
    if case=="surviving_rim":op["target_a"]["point"]=[-49,0,15]
    asyncio.run(handle_assembly_command(session,planar.request(session,op),discard));decide(session,"apply")
    lid="spacer" if case=="untouched" else "plate"
    opening=dict(version=1,input_after_feature_id="feat_stock",face=dict(feature_id="feat_stock",feature_kind="cylinder" if lid=="spacer" else "box",operation="add",role="top_face"))
    req=DesignCommand.model_validate(dict(message_id="hollow",base_revision=session.revision,ledger_id=lid,operations=[add(opening)]))
    before=session.snapshot()
    if case=="opened_centre":
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(session,req,discard))
        assert session.snapshot()==before and not session.preview
    else:
        asyncio.run(handle_design_command(session,req,discard));assert session.preview
        assert session.preview.message.attachment_contacts
        decide(session,"apply")


@pytest.mark.parametrize("provider",["anthropic","deepseek"])
def test_hollow_schema_reaches_provider_without_network(monkeypatch,provider):
    import json
    import httpx
    from types import SimpleNamespace
    from .test_model_client_usage import client,install_http
    from cadenza_backend.agents.runtime.hollow_intents import CARD,INTENT
    result=dict(kind="proposal",description="2 mm inward walls",thickness=2)
    if provider=="anthropic":
        import anthropic
        async def create(**kwargs):
            schema=kwargs["tools"][0]["input_schema"]
            assert schema["type"]=="object" and not any(k in schema for k in ("oneOf","anyOf","allOf"))
            return SimpleNamespace(content=[SimpleNamespace(type="tool_use",name="emit",input={"result":result})],stop_reason="tool_use",usage=None)
        monkeypatch.setattr(anthropic,"AsyncAnthropic",lambda **kw:SimpleNamespace(messages=SimpleNamespace(create=create),close=AsyncMock()))
    else:
        def respond(request):
            assert json.loads(request.content)["response_format"]=={"type":"json_object"}
            return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(result)}}]})
        install_http(monkeypatch,respond)
    raw=asyncio.run(client(provider).complete_json(stage="machinist",agent_card=CARD,user="Offline hollow test"))
    parsed=INTENT.validate_python(raw)
    assert parsed.kind=="proposal" and parsed.thickness==2
