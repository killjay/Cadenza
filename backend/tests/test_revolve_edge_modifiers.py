import asyncio
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock
import pytest
from build123d import import_step
from cadenza_backend.design.design_commands import compile_command, handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_backend.design.edge_modifiers import verify_general_modifier_preservation
from cadenza_backend.state.session import Session
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.errors import CadenzaError
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.builder import build_solid
from . import test_edge_modifiers as edges


def source(prepared=True):
    params: dict[str, Any]=dict(vertices=[[0,5],[30,5],[30,20],[15,20],[15,50],[0,50]],angle=360,axis=[0,1,0])
    if prepared: params["corner_ids"]=[f"corner_{i}" for i in range(6)]
    return Ledger.model_validate(dict(features=[dict(id="feat_turn",kind="revolve",parameters=params)]))


@pytest.fixture
def turned(monkeypatch):
    monkeypatch.setattr(edges,"source",source)
    def selected(ledger):
        plan=edges.resolve(ledger)
        return next(r["reference"] for r in edge_candidates(plan,build_solid(plan),4) if r["reference"]["corner_id"]=="corner_1")
    monkeypatch.setattr(edges,"selected",selected)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_history_persistence_export(turned,tmp_path,kind):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,kind)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_shared_and_independent(turned,kind):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges(kind)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
@pytest.mark.parametrize("failure",["radius","stale","cancelled"])
def test_atomic_failures(turned,monkeypatch,kind,failure):
    edges.test_failures_leave_accepted_state(monkeypatch,failure,kind)


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_existing_assembly_contacts_still_verified(turned,kind):
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    from cadenza_contracts.ledger import Component
    from .test_planar_attachment_commands import fixture,request
    session=fixture();part=source();session.stores[part.project_id]=LedgerStore(part)
    assert session.store.ledger.assembly
    session.store.ledger.assembly.components.append(Component.model_validate(dict(id="comp_turn",sub_assembly_id=part.project_id,
        placement=dict(origin=[150,0,0]))))
    asyncio.run(handle_assembly_command(session,request(session),edges.discard));edges.decide(session,"apply")
    part=session.stores[part.project_id].ledger
    req=DesignCommand.model_validate(dict(message_id="finish",base_revision=session.revision,ledger_id=part.project_id,operations=[
        dict(op="add_"+kind,name="Rim",edge=edges.selected(part),**{("radius" if kind=="fillet" else "width"):1})]))
    before=session.snapshot();asyncio.run(handle_design_command(session,req,edges.discard))
    assert session.preview and len(session.preview.message.attachment_contacts)==1 and session.snapshot()==before
    edges.decide(session,"apply")


def test_preparation_is_atomic_and_identified_updates_reject_bad_ids():
    ledger=source(False)
    session=Session(primary_ledger_id=ledger.project_id,stores={ledger.project_id:LedgerStore(ledger)})
    before=session.snapshot()
    req=edges.command(session,[dict(op="prepare_revolve_edges",feature_id="feat_turn")])
    asyncio.run(handle_design_command(session,req,edges.discard))
    assert session.preview and session.snapshot()==before
    assert any("geometry is unchanged" in c for c in session.preview.message.checks)
    edges.decide(session,"cancel");assert session.snapshot()==before
    asyncio.run(handle_design_command(session,req,edges.discard));edges.decide(session,"apply")
    feature=session.store.ledger.features[0]
    assert feature.kind=="revolve" and feature.parameters.corner_ids is not None
    assert len(set(feature.parameters.corner_ids))==6
    for bad in [dict(op="update_revolve",feature_id=feature.id,vertices=feature.parameters.vertices,angle=360),
                dict(op="prepare_revolve_edges",feature_id=feature.id),
                dict(op="update_revolve_corners",feature_id=feature.id,angle=360,corners=[
                    dict(id="corner_foreign" if i==0 else cid,position=p) for i,(cid,p) in enumerate(zip(feature.parameters.corner_ids,feature.parameters.vertices))])]:
        with pytest.raises(CadenzaError):compile_command(session,edges.command(session,[bad]))


@pytest.mark.parametrize("kind",["fillet","chamfer"])
def test_concave_ai_and_identified_numeric_edit(turned,tmp_path,kind):
    session,ledger,_=edges.setup()
    plan=edges.resolve(ledger)
    ref=next(r["reference"] for r in edge_candidates(plan,build_solid(plan),4) if r["reference"]["corner_id"]=="corner_3")
    client=AsyncMock();parameter="radius" if kind=="fillet" else "width"
    client.complete_json.return_value=dict(kind="proposal",description="Finish inside shoulder",**{parameter:1})
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Finish this inside shoulder 1 mm",edge=ref,edge_operation=kind))
    asyncio.run(handle_design_prompt(session,req,edges.discard,client=client))
    assert session.preview and session.preview.outcome.volume_mm3 is not None and session.preview.outcome.volume_mm3>sum(s.volume for s in build_solid(plan).solids())
    path=tmp_path/"inside.step";path.write_bytes(session.preview.outcome.step)
    assert import_step(path).volume==pytest.approx(session.preview.outcome.volume_mm3,rel=1e-6)
    edges.decide(session,"apply")
    feature=session.store.ledger.features[0]
    assert feature.kind=="revolve"
    p=feature.parameters
    assert p.corner_ids is not None
    op: dict[str, Any]=dict(op="update_revolve_corners",feature_id="feat_turn",angle=360,corners=[
        dict(id=cid,position=[r,y+7]) for cid,(r,y) in zip(p.corner_ids,p.vertices)])
    asyncio.run(handle_design_command(session,edges.command(session,[op]),edges.discard));edges.decide(session,"apply")
    assert session.store.ledger.features[-1].model_dump(mode="json")["parameters"]["edge"]["corner_id"]=="corner_3"
    before=session.snapshot()
    op["corners"][3]["id"]=None
    with pytest.raises(CadenzaError):asyncio.run(handle_design_command(session,edges.command(session,[op]),edges.discard))
    assert session.snapshot()==before and not session.preview


def test_identified_targeted_ai_uses_typed_corner_updates(turned):
    session,ledger,_=edges.setup()
    feature=ledger.features[0]
    assert feature.kind=="revolve"
    p=feature.parameters
    assert p.corner_ids is not None
    op: dict[str, Any]=dict(op="update_revolve_corners",feature_id="feat_turn",angle=360,corners=[
        dict(id=cid,position=[r,y+3]) for cid,(r,y) in zip(p.corner_ids,p.vertices)])
    client=AsyncMock()
    client.complete_json.return_value=dict(kind="proposal",description="Move axial profile",operations=[op],assumptions=[])
    req=DesignPrompt(message_id="ai",base_revision=0,ledger_id=ledger.project_id,feature_id="feat_turn",scope="source",prompt="Move the profile 3 mm along its local axis")
    asyncio.run(handle_design_prompt(session,req,edges.discard,client=client))
    assert session.preview
    edges.decide(session,"apply")
    updated=session.store.ledger.features[0]
    assert updated.kind=="revolve"
    assert updated.parameters.corner_ids==p.corner_ids
    assert updated.parameters.vertices[0][1]==8


@pytest.mark.parametrize("inline",[False,True])
def test_general_ai_cannot_replace_prepared_geometry(inline):
    ledger=source()
    if inline:
        ledger=Ledger.model_validate(dict(assembly=dict(parts=[dict(id="part_turn",features=ledger.model_dump(mode="json")["features"])],components=[])))
    before={ledger.project_id:ledger};after=deepcopy(before)
    assembly=after[ledger.project_id].assembly
    target=assembly.parts[0].features[0] if assembly else after[ledger.project_id].features[0]
    assert target.kind=="revolve"
    target.parameters.vertices[1]=(35, 5)
    with pytest.raises(CadenzaError):verify_general_modifier_preservation(before,after)
