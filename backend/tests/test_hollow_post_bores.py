import asyncio
import json
import math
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
from .test_edge_modifiers import command, decide, discard
from .test_hollow_floor_bosses import setup as hollow_setup, apply


def setup():
    raw=hollow_setup().store.ledger.model_dump(mode="json")
    raw["features"][1]["parameters"]["thickness"]=4
    raw["features"].append(dict(id="feat_post",kind="hollow_floor_boss",parameters=dict(hollow_feature_id="feat_hollow",diameter=8,height=14,center_uv=[-8,0])))
    ledger=Ledger.model_validate(raw)
    return Session(primary_ledger_id=ledger.project_id,stores={ledger.project_id:LedgerStore(ledger)})


def add(d=3, mode="blind", depth: float | None=8):
    return dict(op="add_hollow_post_bore",name="Post bore",post_feature_id="feat_post",diameter=d,mode=mode,depth=depth)


def update(fid,d=4,mode="blind",depth: float | None=10):
    return dict(op="update_hollow_post_bore",feature_id=fid,diameter=d,mode=mode,depth=depth)


def test_numeric_lifecycle_dependencies_and_v11_export(tmp_path):
    from build123d import import_step, GeomType
    from cadenza_backend.state.projects import ProjectRepository
    s=setup();before=s.snapshot()
    asyncio.run(handle_design_command(s,command(s,[add()]),discard));assert s.preview and s.snapshot()==before
    assert any("bore" in line for line in s.preview.message.checks)
    decide(s,"cancel");assert s.snapshot()==before
    apply(s,[add()]);fid=s.store.ledger.features[-1].id
    apply(s,[update(fid)])
    apply(s,[update(fid,mode="to_floor",depth=None)])
    apply(s,[dict(op="update_hollow_floor_boss",feature_id="feat_post",diameter=8,height=18,center_uv=[-6,0])])
    apply(s,[dict(op="update_hollow",feature_id="feat_hollow",thickness=5)])
    apply(s,[update(fid)])
    for suppressed in [True,False]:apply(s,[dict(op="set_suppressed",feature_id=fid,suppressed=suppressed)])
    undo=s.stage_undo();assert undo;s.commit(undo[0],undo_index=undo[1]);redo=s.stage_redo();assert redo;s.commit(redo,redo=True)
    doc=ProjectDocument(document_version=document_version([s.snapshot(),*s.history,*s.redo]),name="Post bores",primary_ledger_id=s.primary_ledger_id,ledgers=s.snapshot(),history=s.history,redo=s.redo)
    repo=ProjectRepository(tmp_path/"bores.sqlite3");pid,_=repo.save(doc,None,0)
    assert repo.load(pid)[0]==doc and doc.document_version==11
    asyncio.run(handle_design_command(s,command(s,[update(fid,mode="to_floor",depth=None)]),discard));assert s.preview
    path=tmp_path/"bores.step";path.write_bytes(s.preview.outcome.step);shape=import_step(path)
    assert shape.is_valid and len(shape.solids())==1
    assert shape.volume==pytest.approx(80*50*30-70*40*25+math.pi*(16-4)*18)
    bores=[f for f in shape.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-2)<1e-5]
    assert len(bores)==1 and bores[0].area==pytest.approx(4*math.pi*18)
    assert bores[0].bounding_box().min.Z==pytest.approx(5)
    decide(s,"cancel");apply(s,[dict(op="remove_feature",feature_id=fid)]);assert len(s.store.ledger.features)==3


@pytest.mark.parametrize("failure",["radial_wall","blind_web","parent_height","parent_diameter","parent_suppress","parent_remove","duplicate","stale","timeout","cancel","conflict"])
def test_failures_preserve_accepted_state(monkeypatch,failure):
    from cadenza_backend.design import design_commands
    s=setup();apply(s,[add()]);before=s.snapshot();fid=s.store.ledger.features[-1].id
    operations=[update(fid)]
    if failure=="radial_wall":operations=[update(fid,d=8)]
    if failure=="blind_web":operations=[update(fid,depth=14)]
    if failure.startswith("parent_"):
        if failure=="parent_suppress":operations=[dict(op="set_suppressed",feature_id="feat_post",suppressed=True)]
        elif failure=="parent_remove":operations=[dict(op="remove_feature",feature_id="feat_post")]
        else:operations=[dict(op="update_hollow_floor_boss",feature_id="feat_post",diameter=2 if failure=="parent_diameter" else 8,height=7 if failure=="parent_height" else 14,center_uv=[-8,0])]
    if failure=="duplicate":operations=[add()]
    if failure=="conflict":operations=[update(fid),update(fid,d=5)]
    req=command(s,operations)
    if failure=="stale":req.base_revision=99
    if failure=="timeout":monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=TimeoutError))
    if failure=="cancel":monkeypatch.setattr(design_commands,"build_design",AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises((CadenzaError,TimeoutError,asyncio.CancelledError)):asyncio.run(handle_design_command(s,req,discard))
    assert s.snapshot()==before and not s.preview


def test_pinned_ai_create_edit_and_strict_output():
    s=setup();client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="Blind post bore",diameter=3,mode="blind",depth=8)
    req=DesignPrompt.model_validate(dict(message_id="boreai",base_revision=0,ledger_id=s.primary_ledger_id,scope="source",prompt="3 mm bore, 8 mm deep",post_bore_target=dict(post_feature_id="feat_post")))
    asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.preview;decide(s,"apply")
    assert "post_feature_id" not in str(client.complete_json.call_args.kwargs["agent_card"].output_schema)
    req=DesignPrompt(message_id="edit",base_revision=s.revision,ledger_id=s.primary_ledger_id,scope="source",prompt="Increase depth by 2 mm",feature_id=s.store.ledger.features[-1].id)
    client.complete_json.return_value=dict(kind="proposal",description="10 mm deep post bore",diameter=3,mode="blind",depth=10)
    asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.preview
    context=json.loads(client.complete_json.call_args.kwargs["user"])["scope"]["post_bore"]
    assert context["current_bore"]["depth"]==8 and context["frame"]["u"]==[1,0,0]
    decide(s,"cancel");before=s.snapshot()
    for extra in [dict(post_feature_id="feat_other"),dict(mode="to_floor"),dict(diameter=8)]:
        client.complete_json.return_value=dict(dict(kind="proposal",description="Invalid",diameter=3,mode="blind",depth=8),**extra)
        with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(s,req,discard,client=client))
        assert s.snapshot()==before and not s.preview
    for result in [dict(kind="unsupported",reason="Floor breakthrough is unsupported."),dict(kind="clarification",question="Blind or to the inner floor?")]:
        client.complete_json.return_value=result
        asyncio.run(handle_design_prompt(s,req,discard,client=client));assert s.snapshot()==before and not s.preview


@pytest.mark.parametrize("failure",["missing_owner","timeout","cancel","stale_inference"])
def test_ai_admission_and_staleness(failure):
    s=setup();before=s.snapshot();client=AsyncMock()
    result=dict(kind="proposal",description="Bore",diameter=3,mode="blind",depth=8);client.complete_json.return_value=result
    req=DesignPrompt.model_validate(dict(message_id="invalid",base_revision=0,ledger_id=s.primary_ledger_id,scope="source",prompt="3 mm bore 8 mm deep",post_bore_target=dict(post_feature_id="feat_missing" if failure=="missing_owner" else "feat_post")))
    if failure=="timeout":client.complete_json.side_effect=asyncio.TimeoutError
    if failure=="cancel":client.complete_json.side_effect=asyncio.CancelledError
    if failure=="stale_inference":
        async def stale(**kwargs):
            s.store.ledger.revision+=1;before[s.primary_ledger_id].revision+=1;return result
        client.complete_json.side_effect=stale
    with pytest.raises((CadenzaError,asyncio.CancelledError)):asyncio.run(handle_design_prompt(s,req,discard,client=client))
    if failure=="missing_owner":client.complete_json.assert_not_called()
    assert s.snapshot()==before and not s.preview and not s.history and not s.artifacts


@pytest.mark.parametrize("operation",["shrink","shallow","suppress","move","valid"])
def test_pin_inside_bore_whole_assembly_interference(operation):
    from cadenza_contracts.design_commands import DesignCommand
    s=setup();apply(s,[add(4,"to_floor",None)]);lid=s.primary_ledger_id;fid=s.store.ledger.features[-1].id
    pin=Ledger.model_validate(dict(features=[dict(id="feat_pin",kind="cylinder",parameters=dict(diameter=3,height=6))]))
    root=Ledger.model_validate(dict(revision=s.revision,assembly=dict(components=[dict(id="comp_housing",sub_assembly_id=lid),dict(id="comp_pin",sub_assembly_id=pin.project_id,placement=dict(origin=[-8,0,5]))])))
    pin.revision=s.revision;s.primary_ledger_id=root.project_id;s.stores.update({root.project_id:LedgerStore(root),pin.project_id:LedgerStore(pin)})
    ops={"shrink":update(fid,d=2,mode="to_floor",depth=None),"shallow":update(fid,depth=5),"suppress":dict(op="set_suppressed",feature_id=fid,suppressed=True),"move":dict(op="update_hollow_floor_boss",feature_id="feat_post",diameter=8,height=14,center_uv=[-6,0]),"valid":update(fid,d=5,mode="to_floor",depth=None)}
    before=s.snapshot();req=DesignCommand.model_validate(dict(message_id="interference",base_revision=s.revision,ledger_id=lid,operations=[ops[operation]]))
    if operation=="valid":asyncio.run(handle_design_command(s,req,discard));assert s.preview
    else:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,req,discard))
        assert s.snapshot()==before and not s.preview


def test_shared_consent_and_private_nested_copy(tmp_path):
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.assembly_commands import AssemblyCommand
    from cadenza_contracts.design_commands import DesignCommand
    s=setup();source=s.store.ledger;lid=source.project_id
    inner=Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_first",sub_assembly_id=lid),dict(id="comp_second",sub_assembly_id=lid,placement=dict(origin=[120,0,0]))])))
    root=Ledger.model_validate(dict(assembly=dict(components=[dict(id="comp_pair",sub_assembly_id=inner.project_id,placement=dict(rotation_deg=[0,0,30]))])))
    s.primary_ledger_id=root.project_id;s.stores.update({root.project_id:LedgerStore(root),inner.project_id:LedgerStore(inner)})
    client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="Centred post",diameter=3,mode="blind",depth=8)
    req=DesignPrompt.model_validate(dict(message_id="shared",base_revision=0,ledger_id=lid,scope="source",prompt="4 mm diameter, 10 mm high centred post",
        post_bore_target=dict(post_feature_id="feat_post"),edit_context=dict(component_path=["comp_pair","comp_first"],shared_source_confirmed=False)))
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
    hole=s.stores[private].ledger.features[-1];assert hole.kind=="hollow_post_bore" and hole.parameters.post_feature_id=="feat_post"
    req2=DesignCommand.model_validate(dict(message_id="edit_private",base_revision=s.revision,ledger_id=private,
        operations=[dict(op="update_hollow_post_bore",feature_id=hole.id,diameter=4,mode="blind",depth=10)]))
    asyncio.run(handle_design_command(s,req2,discard));decide(s,"apply")
    assert s.stores[lid].ledger.features[-1].model_dump()["parameters"]["diameter"]==3
    assert s.stores[private].ledger.features[-1].model_dump()["parameters"]["diameter"]==4
    from cadenza_backend.state.projects import ProjectRepository
    doc=ProjectDocument(document_version=document_version([s.snapshot(),*s.history,*s.redo]),name="Nested mounting posts",
        primary_ledger_id=s.primary_ledger_id,ledgers=s.snapshot(),history=s.history,redo=s.redo)
    repo=ProjectRepository(tmp_path/"nested.sqlite3");pid,_=repo.save(doc,None,0)
    assert repo.load(pid)[0]==doc and doc.document_version==11
    from build123d import import_step,Location,GeomType
    from cadenza_geometry.service import Build123dGeometryService
    loaded=repo.load(pid)[0]
    exported=Build123dGeometryService().build(loaded.ledgers[root.project_id],loaded.ledgers)
    step=tmp_path/"nested.step";step.write_bytes(exported.step)
    shape=Location((0,0,0),(0,0,30)).inverse()*import_step(step)
    assert shape.is_valid and len(shape.solids())==2
    import math
    assert shape.volume==pytest.approx(2*(80*50*30-72*42*26+math.pi*16*14)-math.pi*(4*10+2.25*8))
    for radius,center in [(2,(-8,0,13)),(1.5,(112,0,14))]:
        bores=[f for f in shape.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-radius)<1e-5]
        assert len(bores)==1
        assert math.dist(tuple((bores[0].bounding_box().min+bores[0].bounding_box().max)*.5),center)<1e-5


@pytest.mark.parametrize("provider",["anthropic","deepseek"])
def test_floor_provider_schema_offline(monkeypatch,provider):
    import httpx
    from types import SimpleNamespace
    from .test_model_client_usage import client,install_http
    from cadenza_backend.agents.runtime.hollow_intents import BORE_CARD,BORE_INTENT
    result=dict(kind="proposal",description="4 mm diameter post",diameter=3,mode="blind",depth=8)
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
    parsed=BORE_INTENT.validate_python(asyncio.run(client(provider).complete_json(stage="machinist",agent_card=BORE_CARD,user="Offline mounting post")))
    assert parsed.kind=="proposal" and parsed.diameter==3




@pytest.mark.parametrize("inline",[False,True])
def test_general_ai_cannot_author_or_remove_post_bores(inline):
    from cadenza_backend.design.edge_modifiers import verify_general_modifier_preservation
    from copy import deepcopy
    ledger=setup().store.ledger;before=ledger.model_dump(mode="json")
    if inline:before.update(features=[],assembly=dict(parts=[dict(id="part_hollow",features=ledger.model_dump(mode="json")["features"])],components=[]))
    after=deepcopy(before);features=after["assembly"]["parts"][0]["features"] if inline else after["features"]
    features.append(dict(id="feat_floor",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_post",diameter=3,mode="blind",depth=8)))
    left,right=Ledger.model_validate(before),Ledger.model_validate(after)
    for a,b in [(left,right),(right,left)]:
        with pytest.raises(CadenzaError):verify_general_modifier_preservation({a.project_id:a},{b.project_id:b})




def test_bore_preserves_existing_exterior_attachment_contact():
    from . import test_planar_attachment_commands as planar
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    from .test_hollowing import add as add_hollow
    s=planar.fixture()
    asyncio.run(handle_assembly_command(s,planar.request(s),discard));decide(s,"apply")
    opening=dict(version=1,input_after_feature_id="feat_stock",face=dict(feature_id="feat_stock",feature_kind="cylinder",operation="add",role="top_face"))
    def req(op):return DesignCommand.model_validate(dict(message_id="detail",base_revision=s.revision,ledger_id="spacer",operations=[op]))
    asyncio.run(handle_design_command(s,req(add_hollow(opening)),discard));decide(s,"apply")
    from .test_hollow_floor_bosses import add as add_post
    op=add_post(8);op["hollow_feature_id"]=s.stores["spacer"].ledger.features[-1].id
    asyncio.run(handle_design_command(s,req(op),discard))
    assert s.preview and s.preview.message.attachment_contacts
    decide(s,"apply")
    post_id=s.stores["spacer"].ledger.features[-1].id
    asyncio.run(handle_design_command(s,req(dict(op="add_hollow_post_bore",name="Bore",post_feature_id=post_id,diameter=3,mode="blind",depth=6)),discard))
    assert s.preview and s.preview.message.attachment_contacts
    decide(s,"apply")


@pytest.mark.parametrize("failure",["timeout","cancel","stale"])
def test_post_probe_failure_never_calls_ai(monkeypatch,failure):
    from cadenza_backend.design import design_prompts
    s=setup();before=s.snapshot();client=AsyncMock()
    async def inspect(*args):
        if failure=="timeout":raise TimeoutError
        if failure=="cancel":raise asyncio.CancelledError
        s.store.ledger.revision+=1;before[s.primary_ledger_id].revision+=1
        return dict(resolved=True)
    monkeypatch.setattr(design_prompts,"inspect",inspect)
    req=DesignPrompt.model_validate(dict(message_id="probe",base_revision=0,ledger_id=s.primary_ledger_id,scope="source",prompt="Bore",post_bore_target=dict(post_feature_id="feat_post")))
    with pytest.raises((CadenzaError,TimeoutError,asyncio.CancelledError)):asyncio.run(handle_design_prompt(s,req,discard,client=client))
    client.complete_json.assert_not_called();assert s.snapshot()==before and not s.preview


def test_inactive_bore_dependency_and_restore_validation():
    s=setup();apply(s,[add()]);fid=s.store.ledger.features[-1].id
    apply(s,[dict(op="set_suppressed",feature_id=fid,suppressed=True)])
    before=s.snapshot()
    for ops in [[add()],[dict(op="remove_feature",feature_id="feat_post")],
                [dict(op="remove_feature",feature_id=fid),update(fid)]]:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,command(s,ops),discard))
        assert s.snapshot()==before and not s.preview
    apply(s,[dict(op="update_hollow_floor_boss",feature_id="feat_post",diameter=8,height=7,center_uv=[-8,0])]);before=s.snapshot()
    with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,command(s,[dict(op="set_suppressed",feature_id=fid,suppressed=False)]),discard))
    assert s.snapshot()==before and not s.preview
    apply(s,[dict(op="set_suppressed",feature_id="feat_post",suppressed=True)])


def test_bore_capability_is_separate_and_read_only(monkeypatch):
    from fastapi.testclient import TestClient
    from cadenza_backend import app as transport
    from cadenza_backend.state.session import registry
    async def forbidden(*args,**kwargs):raise AssertionError("Discovery cannot build")
    monkeypatch.setattr(transport,"build_design",forbidden)
    s=registry.create("Bore capability");before=s.snapshot()
    try:
        with TestClient(transport.app) as client,client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello",contract_version="1.0.0",session_id=s.id));assert ws.receive_json()["type"]=="session.ready"
            ws.send_json(dict(type="design.post_bore.capabilities",message_id="bores"))
            assert ws.receive_json()==dict(type="design.post_bore.capabilities",message_id="bores",session_id=s.id,version=1,
                operations=["add_hollow_post_bore","update_hollow_post_bore"],modes=["blind","to_floor"],owner_kinds=["hollow_floor_boss"],max_bores=16,one_per_post=True,preserves_floor=True)
            assert s.snapshot()==before and not s.preview and not s.history
    finally:registry.drop(s.id)
