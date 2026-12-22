"""Profile edge admission through existing transactions, history and assembly scope."""
import asyncio
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock
import pytest
from build123d import import_step
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.edge_modifiers import EdgeCandidatesRequest
from cadenza_contracts.errors import CadenzaError
from cadenza_backend.design.design_prompts import handle_design_prompt
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.builder import build_solid
from . import test_edge_modifiers as edges


@pytest.fixture
def profiled(monkeypatch):
    def source():
        return Ledger.model_validate_json((Path(__file__).parents[2]/"shared/contract_fixtures/profile_edge_plate.json").read_text())
    def selected(ledger):
        plan=edges.resolve(ledger)
        return next(row["reference"] for row in edge_candidates(plan,build_solid(plan),3)
            if any(a.get("entity_id")=="ent_bore" for a in row["reference"]["faces"])
            and any(a["role"]=="top_face" for a in row["reference"]["faces"]))
    monkeypatch.setattr(edges,"source",source);monkeypatch.setattr(edges,"selected",selected)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_profile_preview_history_and_v6(profiled,tmp_path,modifier):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,modifier)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_profile_shared_consent_independence(profiled,modifier):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges(modifier)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
@pytest.mark.parametrize("failure",["radius","missing","stale","cancelled"])
def test_profile_atomic_failures(profiled,monkeypatch,failure,modifier):
    if failure=="missing":
        session,ledger,ref=edges.setup();before=session.snapshot()
        for anchor in ref["faces"]:anchor["feature_id"]="feat_absent"
        request=edges.command(session,[dict(op="add_"+modifier,name="Missing",edge=ref,
            **{("radius" if modifier=="fillet" else "width"):1})])
        with pytest.raises(CadenzaError):asyncio.run(handle_design_command(session,request,edges.discard))
        assert session.snapshot()==before and not session.preview and not session.history
        return
    edges.test_failures_leave_accepted_state(monkeypatch,failure,modifier)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_profile_ai_admission_discovery_and_real_step(profiled,tmp_path,modifier):
    session,ledger,ref=edges.setup();emitted=[]
    async def emit(frame):emitted.append(frame)
    for version in [1,2,3]:
        asyncio.run(edges.candidates(session,EdgeCandidatesRequest.model_validate(dict(message_id="pick",ledger_id=ledger.project_id,base_revision=0,reference_version=version)),emit))
        assert bool(emitted[-1].candidates)==(version==3)
    client=AsyncMock();parameter="radius" if modifier=="fillet" else "width"
    client.complete_json.return_value=dict(kind="proposal",description="Finish selected opening",**{parameter:1})
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Finish this opening 1 mm",edge=ref,edge_operation=modifier))
    asyncio.run(handle_design_prompt(session,req,emit,client=client))
    assert client.complete_json.await_count==1 and session.preview
    assert any("2 verified; 1 full-length and 1" in check for check in session.preview.message.checks)
    path=tmp_path/"profile.step";path.write_bytes(session.preview.outcome.step)
    restored=import_step(path)
    assert restored.is_valid and len(restored.solids())==1
    assert restored.volume==pytest.approx(session.preview.outcome.volume_mm3,rel=1e-6)
    edges.decide(session,"cancel")
    changed=deepcopy(ref);next(a for a in changed["faces"] if a["role"]=="bore")["entity_id"]="ent_missing"
    req=DesignPrompt.model_validate(req.model_dump(mode="json")|dict(edge=changed))
    client.reset_mock()
    with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(session,req,emit,client=client))
    client.complete_json.assert_not_called()


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_profile_suppress_restore_remove(profiled,modifier):
    session,ledger,ref=edges.setup()
    add=dict(op="add_"+modifier,name="Opening finish",edge=ref,**{("radius" if modifier=="fillet" else "width"):1})
    asyncio.run(handle_design_command(session,edges.command(session,[add]),edges.discard));edges.decide(session,"apply")
    fid=session.stores[ledger.project_id].ledger.features[-1].id
    for value in [True,False]:
        asyncio.run(handle_design_command(session,edges.command(session,[dict(op="set_suppressed",feature_id=fid,suppressed=value)]),edges.discard));edges.decide(session,"apply")
        assert session.stores[ledger.project_id].ledger.features[-1].suppressed==value
    asyncio.run(handle_design_command(session,edges.command(session,[dict(op="remove_feature",feature_id=fid)]),edges.discard));edges.decide(session,"apply")
    assert len(session.stores[ledger.project_id].ledger.features)==2


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_profile_edit_rechecks_existing_assembly_contacts(profiled,modifier):
    from pydantic import ValidationError
    from cadenza_backend.state.ledger_store import LedgerStore
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    from cadenza_contracts.ledger import Component
    from .test_planar_attachment_commands import fixture,operation,request
    session=fixture()
    source=edges.source()
    session.stores[source.project_id]=LedgerStore(source)
    root=session.store.ledger
    assert root.assembly
    root.assembly.components.append(Component.model_validate(dict(id="comp_profile",sub_assembly_id=source.project_id,
        placement=dict(origin=[100,0,0]))))
    asyncio.run(handle_assembly_command(session,request(session),edges.discard));edges.decide(session,"apply")
    ledger=session.stores[source.project_id].ledger;ref=edges.selected(ledger)
    edit=DesignCommand.model_validate(dict(message_id="finish",base_revision=session.revision,ledger_id=source.project_id,operations=[
        dict(op="add_"+modifier,name="Opening finish",edge=ref,**{("radius" if modifier=="fillet" else "width"):1})]))
    before=session.snapshot()
    asyncio.run(handle_design_command(session,edit,edges.discard))
    assert session.preview and len(session.preview.message.attachment_contacts)==1
    assert session.snapshot()==before
    edges.decide(session,"apply")
    # Profile endpoints remain explicitly unsupported; adding edge references
    # must not silently widen the existing planar-attachment contract.
    attachment=operation();attachment["component_b"]="comp_profile"
    target=attachment["target_b"]
    target["reference"].update(ledger_id=source.project_id,source_ledger_id=source.project_id,
        feature_id="feat_extrusion",feature_kind="extrude",profile_id="feat_profile")
    target["point"]=[11,-7,23]
    with pytest.raises(ValidationError,match="box face or cylinder end"):
        request(session,attachment)
