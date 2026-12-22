import asyncio
import json
from unittest.mock import AsyncMock
import pytest
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.messages import DesignPrompt
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.builder import build_solid
from geometry_engine.tests.test_hollow_post_bores import document
from . import test_edge_modifiers as edges


@pytest.fixture
def hollow(monkeypatch):
    monkeypatch.setattr(edges,"source",lambda:document("cylinder",thickness=4,rotation=(0,0,0)))
    def select(ledger):
        p=edges.resolve(ledger)
        return next(c["reference"] for c in edge_candidates(p,build_solid(p),5) if "bore entrance" in c["label"])
    monkeypatch.setattr(edges,"selected",select)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_history_export_and_v12(hollow,tmp_path,kind):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,kind)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_shared_scope_private_copy(hollow,kind):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges(kind)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
@pytest.mark.parametrize("failure",["radius","stale","cancelled"])
def test_atomic_refusals(hollow,monkeypatch,kind,failure):
    edges.test_failures_leave_accepted_state(monkeypatch,failure,kind)


def test_pinned_ai_current_value_and_finished_parent_edits(hollow):
    s,ledger,edge=edges.setup();client=AsyncMock()
    client.complete_json.return_value=dict(kind="proposal",description="Round the bore entrance",radius=.5)
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Round this bore entrance 0.5 mm",edge=edge,edge_operation="fillet"))
    before=s.snapshot();asyncio.run(handle_design_prompt(s,req,edges.discard,client=client))
    assert s.preview and s.snapshot()==before
    assert any("radial clearance/land" in c for c in s.preview.message.checks)
    edges.decide(s,"apply");fid=s.store.ledger.features[-1].id
    client.complete_json.return_value=dict(kind="proposal",description="Increase to 0.75 mm",radius=.75)
    req=DesignPrompt.model_validate(dict(message_id="edit",base_revision=s.revision,ledger_id=ledger.project_id,scope="source",prompt="Increase its radius by 0.25 mm",feature_id=fid))
    asyncio.run(handle_design_prompt(s,req,edges.discard,client=client));assert s.preview
    context=json.loads(client.complete_json.call_args.kwargs["user"])
    assert "0.5" in json.dumps(context)
    edges.decide(s,"cancel")
    for op in [dict(op="update_hollow",feature_id="feat_hollow",thickness=3),
        dict(op="update_hollow_floor_boss",feature_id="feat_post_0",height=15,diameter=8,center_uv=[6,5]),
        dict(op="update_hollow_post_bore",feature_id="feat_bore",diameter=3,mode="to_floor",depth=None)]:
        asyncio.run(handle_design_command(s,edges.command(s,[op]),edges.discard));assert s.preview;edges.decide(s,"apply")
    before=s.snapshot()
    for op in [dict(op="add_hollow_floor_hole",name="Late hole",hollow_feature_id="feat_hollow",diameter=2,center_uv=[-5,0]),
        dict(op="update_hollow_post_bore",feature_id="feat_bore",diameter=3,mode="blind",depth=.2)]:
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,edges.command(s,[op]),edges.discard))
        assert s.snapshot()==before and not s.preview


def test_removed_and_retained_finite_attachment_contact():
    from . import test_planar_attachment_commands as planar
    from .test_hollowing import add as add_hollow
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    s=planar.fixture();attachment=planar.operation()
    attachment["target_b"]["point"]=[9.5,0,0];attachment["target_a"]["point"]=[-20.5,0,15]
    asyncio.run(handle_assembly_command(s,planar.request(s,attachment),edges.discard));edges.decide(s,"apply")
    def request(op):return DesignCommand.model_validate(dict(message_id="contact",base_revision=s.revision,ledger_id="spacer",operations=[op]))
    opening=dict(version=1,input_after_feature_id="feat_stock",face=dict(feature_id="feat_stock",feature_kind="cylinder",operation="add",role="bottom_face"))
    asyncio.run(handle_design_command(s,request(add_hollow(opening)),edges.discard));edges.decide(s,"apply")
    p=edges.resolve(s.stores["spacer"].ledger);rows=edge_candidates(p,build_solid(p),5)
    outer=next(c["reference"] for c in rows if "Cup outer" in c["label"])
    inner=next(c["reference"] for c in rows if "Cup inner" in c["label"])
    before=s.snapshot()
    with pytest.raises(CadenzaError):asyncio.run(handle_design_command(s,request(dict(op="add_chamfer",name="Outer rim",width=1,edge=outer)),edges.discard))
    assert not s.preview and s.snapshot()==before
    asyncio.run(handle_design_command(s,request(dict(op="add_chamfer",name="Inner rim",width=.5,edge=inner)),edges.discard))
    assert s.preview and s.preview.message.attachment_contacts
    edges.decide(s,"apply");fid=s.stores["spacer"].ledger.features[-1].id
    for suppressed in (True,False):
        asyncio.run(handle_design_command(s,request(dict(op="set_suppressed",feature_id=fid,suppressed=suppressed)),edges.discard))
        assert s.preview and s.preview.message.attachment_contacts;edges.decide(s,"apply")
    asyncio.run(handle_design_command(s,request(dict(op="remove_feature",feature_id=fid)),edges.discard));edges.decide(s,"apply")
