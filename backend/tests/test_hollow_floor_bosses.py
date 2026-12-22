import asyncio
import json
from unittest.mock import AsyncMock
import pytest
from cadenza_backend.state.session import Session
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.project import ProjectDocument, document_version
from .test_edge_modifiers import command,decide,discard


def setup():
    ledger=Ledger.model_validate(dict(features=[dict(id="feat_stock",kind="box",parameters=dict(length=80,width=50,height=30)),
        dict(id="feat_hollow",kind="hollow",parameters=dict(thickness=2,opening=dict(version=1,input_after_feature_id="feat_stock",
            face=dict(feature_id="feat_stock",feature_kind="box",operation="add",role="top_face"))))]))
    return Session(primary_ledger_id=ledger.project_id,stores={ledger.project_id:LedgerStore(ledger)})


def add(d=4,uv=(0,0)):
    return dict(op="add_hollow_floor_boss",name="Mounting hole",hollow_feature_id="feat_hollow",diameter=d,height=10,center_uv=list(uv))


def apply(session,operations):
    asyncio.run(handle_design_command(session,command(session,operations),discard));assert session.preview
    decide(session,"apply")


def test_numeric_lifecycle_upstream_and_export(tmp_path):
    from build123d import import_step
    from cadenza_backend.state.projects import ProjectRepository
    s=setup();before=s.snapshot();req=command(s,[add()])
    asyncio.run(handle_design_command(s,req,discard));assert s.preview and s.snapshot()==before
    assert any("mounting posts" in line for line in s.preview.message.checks)
    decide(s,"cancel");assert s.snapshot()==before
    apply(s,[add()]);fid=s.store.ledger.features[-1].id
    apply(s,[dict(op="update_hollow_floor_boss",feature_id=fid,diameter=6,height=10,center_uv=[5,-4])])
    apply(s,[dict(op="update_hollow",feature_id="feat_hollow",thickness=4)])
    apply(s,[dict(op="set_dimension",feature_id="feat_stock",parameter="height",value=40)])
    for op in [dict(op="set_suppressed",feature_id=fid,suppressed=True),dict(op="set_suppressed",feature_id=fid,suppressed=False)]:apply(s,[op])
    before=s.snapshot()
    for op in [dict(op="remove_feature",feature_id="feat_hollow"),dict(op="set_suppressed",feature_id="feat_hollow",suppressed=True),
        dict(op="update_hollow_floor_boss",feature_id=fid,diameter=100,height=10,center_uv=[0,0])]:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,command(s,[op]),discard))
        assert s.snapshot()==before and not s.preview
    asyncio.run(handle_design_command(s,command(s,[dict(op="update_hollow_floor_boss",feature_id=fid,diameter=8,height=10,center_uv=[5,-4])]),discard));assert s.preview and s.preview.outcome.step
    path=tmp_path/"floor.step";path.write_bytes(s.preview.outcome.step);shape=import_step(path)
    import math
    assert shape.is_valid and len(shape.solids())==1 and shape.volume==pytest.approx(80*50*40-72*42*36+math.pi*4**2*10)
    decide(s,"apply")
    undo=s.stage_undo();assert undo;s.commit(undo[0],undo_index=undo[1]);redo=s.stage_redo();assert redo;s.commit(redo,redo=True)
    doc=ProjectDocument(document_version=document_version([s.snapshot(),*s.history,*s.redo]),name="Mounting posts",primary_ledger_id=s.primary_ledger_id,ledgers=s.snapshot(),history=s.history,redo=s.redo)
    repo=ProjectRepository(tmp_path/"floor.sqlite3");pid,_=repo.save(doc,None,0);assert repo.load(pid)[0]==doc and doc.document_version==10
    apply(s,[dict(op="remove_feature",feature_id=fid)]);assert len(s.store.ledger.features)==2


@pytest.mark.parametrize("failure",["overlap","clearance","stale","timeout","cancel","conflict"])
def test_atomic_failure(monkeypatch,failure):
    from cadenza_backend.design import design_commands
    s=setup();apply(s,[add()]);before=s.snapshot();fid=s.store.ledger.features[-1].id
    req=command(s,[add(4,[37,0]) if failure=="clearance" else add()])
    if failure=="stale":req.base_revision=99
    if failure=="timeout":monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=TimeoutError))
    if failure=="cancel":monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=asyncio.CancelledError))
    if failure=="conflict":req=command(s,[dict(op="update_hollow_floor_boss",feature_id=fid,diameter=d,height=10,center_uv=[0,0]) for d in [5,6]])
    with pytest.raises((CadenzaError,TimeoutError,asyncio.CancelledError)):asyncio.run(handle_design_command(s,req,discard))
    assert s.snapshot()==before and not s.preview


def test_pinned_ai_create_edit_and_invalid_output():
    s=setup();client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="4 mm diameter, 10 mm high centred post",diameter=4,height=10,center_uv=[0,0])
    req=DesignPrompt.model_validate(dict(message_id="floorai",base_revision=0,ledger_id=s.primary_ledger_id,scope="source",prompt="4 mm diameter, 10 mm high centred post",hollow_boss_target=dict(hollow_feature_id="feat_hollow")))
    asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.preview;decide(s,"apply")
    assert "hollow_feature_id" not in str(client.complete_json.call_args.kwargs["agent_card"].output_schema)
    req=DesignPrompt(message_id="edit",base_revision=s.revision,ledger_id=s.primary_ledger_id,scope="source",prompt="Increase diameter by 2 mm",feature_id=s.store.ledger.features[-1].id)
    client.complete_json.return_value=dict(kind="proposal",description="6 mm diameter post",diameter=6,height=10,center_uv=[0,0])
    asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.preview
    context=json.loads(client.complete_json.call_args.kwargs["user"])["scope"]["floor_boss"]
    assert context["current"]["diameter"]==4 and context["frame"]["u"]==[1,0,0]
    decide(s,"cancel");before=s.snapshot()
    client.complete_json.return_value=dict(kind="proposal",description="bad",diameter=4,height=10,center_uv=[0,0],hollow_feature_id="feat_other")
    with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(s,req,discard,client=client))
    assert s.snapshot()==before and not s.preview


def test_shared_consent_and_private_nested_copy(tmp_path):
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.assembly_commands import AssemblyCommand
    from cadenza_contracts.design_commands import DesignCommand
    s=setup();source=s.store.ledger;lid=source.project_id
    inner=Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_first",sub_assembly_id=lid),dict(id="comp_second",sub_assembly_id=lid,placement=dict(origin=[120,0,0]))])))
    root=Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_pair",sub_assembly_id=inner.project_id,placement=dict(rotation_deg=[0,0,30]))])))
    s.primary_ledger_id=root.project_id;s.stores.update({root.project_id:LedgerStore(root),inner.project_id:LedgerStore(inner)})
    client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="Centred post",diameter=4,height=10,center_uv=[0,0])
    req=DesignPrompt.model_validate(dict(message_id="shared",base_revision=0,ledger_id=lid,scope="source",prompt="4 mm diameter, 10 mm high centred post",
        hollow_boss_target=dict(hollow_feature_id="feat_hollow"),edit_context=dict(component_path=["comp_pair","comp_first"],shared_source_confirmed=False)))
    asyncio.run(handle_design_prompt(s,req,discard,client=client));client.complete_json.assert_not_called();assert not s.preview
    assert req.edit_context;req.edit_context.shared_source_confirmed=True
    asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.preview;decide(s,"apply")
    copy=AssemblyCommand.model_validate(dict(message_id="copy",base_revision=s.revision,ledger_id=inner.project_id,owner_path=["comp_pair"],scope="occurrence",
        operations=[dict(op="make_independent",component_id="comp_first",name="Private enclosure")]))
    asyncio.run(handle_assembly_command(s,copy,discard));decide(s,"apply")
    root_assembly=s.stores[root.project_id].ledger.assembly;assert root_assembly
    copied_owner=root_assembly.components[0].sub_assembly_id;assert copied_owner
    assembly=s.stores[copied_owner].ledger.assembly;assert assembly
    private=assembly.components[0].sub_assembly_id;assert private and private!=lid
    hole=s.stores[private].ledger.features[-1];assert hole.kind=="hollow_floor_boss" and hole.parameters.hollow_feature_id=="feat_hollow"
    req2=DesignCommand.model_validate(dict(message_id="edit_private",base_revision=s.revision,ledger_id=private,
        operations=[dict(op="update_hollow_floor_boss",feature_id=hole.id,diameter=6,height=10,center_uv=[5,0])]))
    asyncio.run(handle_design_command(s,req2,discard));decide(s,"apply")
    assert s.stores[lid].ledger.features[-1].model_dump()["parameters"]["diameter"]==4
    assert s.stores[private].ledger.features[-1].model_dump()["parameters"]["diameter"]==6
    from cadenza_backend.state.projects import ProjectRepository
    doc=ProjectDocument(document_version=document_version([s.snapshot(),*s.history,*s.redo]),name="Nested mounting posts",
        primary_ledger_id=s.primary_ledger_id,ledgers=s.snapshot(),history=s.history,redo=s.redo)
    repo=ProjectRepository(tmp_path/"nested.sqlite3");pid,_=repo.save(doc,None,0)
    assert repo.load(pid)[0]==doc and doc.document_version==10
    from build123d import import_step,Location,GeomType
    from cadenza_geometry.service import Build123dGeometryService
    loaded=repo.load(pid)[0]
    exported=Build123dGeometryService().build(loaded.ledgers[root.project_id],loaded.ledgers)
    step=tmp_path/"nested.step";step.write_bytes(exported.step)
    shape=Location((0,0,0),(0,0,30)).inverse()*import_step(step)
    assert shape.is_valid and len(shape.solids())==2
    import math
    assert shape.volume==pytest.approx(2*(80*50*30-76*46*28)+math.pi*(3**2+2**2)*10)
    for radius,center in [(3,(5,0,7)),(2,(120,0,7))]:
        bores=[f for f in shape.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-radius)<1e-5]
        assert len(bores)==1
        assert math.dist(tuple((bores[0].bounding_box().min+bores[0].bounding_box().max)*.5),center)<1e-5


@pytest.mark.parametrize("provider",["anthropic","deepseek"])
def test_floor_provider_schema_offline(monkeypatch,provider):
    import httpx
    from types import SimpleNamespace
    from .test_model_client_usage import client,install_http
    from cadenza_backend.agents.runtime.hollow_intents import BOSS_CARD,BOSS_INTENT
    result=dict(kind="proposal",description="4 mm diameter post",diameter=4,height=10,center_uv=[0,0])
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
    parsed=BOSS_INTENT.validate_python(asyncio.run(client(provider).complete_json(stage="machinist",agent_card=BOSS_CARD,user="Offline mounting post")))
    assert parsed.kind=="proposal" and parsed.diameter==4


@pytest.mark.parametrize("failure",["missing_owner","timeout","stale_inference"])
def test_ai_admission_and_stale_result_are_atomic(failure):
    s=setup();before=s.snapshot();client=AsyncMock()
    result=dict(kind="proposal",description="Post",diameter=4,height=10,center_uv=[0,0])
    client.complete_json.return_value=result
    req=DesignPrompt.model_validate(dict(message_id="invalid",base_revision=0,ledger_id=s.primary_ledger_id,scope="source",prompt="4 mm centred",
        hollow_boss_target=dict(hollow_feature_id="feat_missing" if failure=="missing_owner" else "feat_hollow")))
    if failure=="timeout":client.complete_json.side_effect=asyncio.TimeoutError
    if failure=="stale_inference":
        async def stale(**kwargs):
            s.store.ledger.revision+=1;before[s.primary_ledger_id].revision+=1;return result
        client.complete_json.side_effect=stale
    with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(s,req,discard,client=client))
    if failure=="missing_owner":client.complete_json.assert_not_called()
    assert s.snapshot()==before and not s.preview and not s.history and not s.artifacts


@pytest.mark.parametrize("inline",[False,True])
def test_general_ai_cannot_author_or_remove_floor_bosses(inline):
    from cadenza_backend.design.edge_modifiers import verify_general_modifier_preservation
    from copy import deepcopy
    ledger=setup().store.ledger;before=ledger.model_dump(mode="json")
    if inline:before.update(features=[],assembly=dict(parts=[dict(id="part_hollow",features=ledger.model_dump(mode="json")["features"])],components=[]))
    after=deepcopy(before);features=after["assembly"]["parts"][0]["features"] if inline else after["features"]
    features.append(dict(id="feat_floor",kind="hollow_floor_boss",parameters=dict(hollow_feature_id="feat_hollow",diameter=4,height=10,center_uv=[0,0])))
    left,right=Ledger.model_validate(before),Ledger.model_validate(after)
    for a,b in [(left,right),(right,left)]:
        with pytest.raises(CadenzaError):verify_general_modifier_preservation({a.project_id:a},{b.project_id:b})


@pytest.mark.parametrize("offset,reject",[(0,True),(15,False)])
def test_post_checks_whole_assembly_interference(offset,reject):
    from cadenza_contracts.design_commands import DesignCommand
    s=setup();source=s.store.ledger;lid=source.project_id
    insert=Ledger.model_validate(dict(features=[dict(id="feat_insert",kind="box",parameters=dict(length=4,width=4,height=4))]))
    root=Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_housing",sub_assembly_id=lid),
        dict(id="comp_insert",sub_assembly_id=insert.project_id,placement=dict(origin=[offset,0,5]))])))
    s.primary_ledger_id=root.project_id;s.stores.update({root.project_id:LedgerStore(root),insert.project_id:LedgerStore(insert)})
    before=s.snapshot();req=DesignCommand.model_validate(dict(message_id="interference",base_revision=0,ledger_id=lid,operations=[add()]))
    if reject:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,req,discard))
        assert s.snapshot()==before and not s.preview and not s.history and not s.artifacts
    else:
        asyncio.run(handle_design_command(s,req,discard));assert s.preview;decide(s,"apply")


def test_holes_can_follow_posts_and_ai_clarification_does_not_mutate():
    from .test_hollow_floor_holes import add as hole
    s=setup();apply(s,[add(6,[-10,0])]);apply(s,[hole(4,[10,0])])
    before=s.snapshot();client=AsyncMock();client.complete_json.return_value=dict(kind="clarification",question="What post height do you want?")
    req=DesignPrompt.model_validate(dict(message_id="clarify",base_revision=s.revision,ledger_id=s.primary_ledger_id,scope="source",prompt="Add another post",
        hollow_boss_target=dict(hollow_feature_id="feat_hollow")))
    asyncio.run(handle_design_prompt(s,req,discard,client=client))
    assert s.snapshot()==before and not s.preview


def test_post_preserves_existing_exterior_attachment_contact():
    from . import test_planar_attachment_commands as planar
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    from .test_hollowing import add as add_hollow
    s=planar.fixture()
    asyncio.run(handle_assembly_command(s,planar.request(s),discard));decide(s,"apply")
    opening=dict(version=1,input_after_feature_id="feat_stock",face=dict(feature_id="feat_stock",feature_kind="cylinder",operation="add",role="top_face"))
    def req(op):return DesignCommand.model_validate(dict(message_id="detail",base_revision=s.revision,ledger_id="spacer",operations=[op]))
    asyncio.run(handle_design_command(s,req(add_hollow(opening)),discard));decide(s,"apply")
    op=add();op["hollow_feature_id"]=s.stores["spacer"].ledger.features[-1].id
    asyncio.run(handle_design_command(s,req(op),discard))
    assert s.preview and s.preview.message.attachment_contacts
    decide(s,"apply")
