"""Run the existing transactional lifecycle against an actual patterned rim."""
import asyncio
from copy import deepcopy
import pytest
from cadenza_backend.state.ledger_store import LedgerStore
from cadenza_backend.parts.part_recipes import compile_part_recipe
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_contracts.errors import CadenzaError
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.builder import build_solid
from . import test_edge_modifiers as edges
from .test_part_recipes import flange, request


@pytest.fixture
def patterned(monkeypatch):
    def source():
        return compile_part_recipe(LedgerStore.new("Flange").ledger, request(flange()))
    def selected(ledger):
        plan=edges.resolve(ledger)
        return next(row["reference"] for row in edge_candidates(plan,build_solid(plan),2)
            if row["reference"]["version"]==2 and row["points"][0][2]>7
            and any(a.get("occurrence_index")==2 for a in row["reference"]["faces"]))
    monkeypatch.setattr(edges,"source",source)
    monkeypatch.setattr(edges,"selected",selected)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_pattern_preview_history_persistence_and_export(patterned,tmp_path,modifier):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,modifier)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_pattern_shared_consent_and_independence(patterned,modifier):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges(modifier)


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_pattern_count_failure_is_atomic_and_suppression_recovers(patterned,modifier):
    session,ledger,ref=edges.setup()
    operation=dict(op="add_"+modifier,name="Hole 3 finish",edge=ref,**{("radius" if modifier=="fillet" else "width"):1})
    asyncio.run(handle_design_command(session,edges.command(session,[operation]),edges.discard));edges.decide(session,"apply")
    fid=session.stores[ledger.project_id].ledger.features[-1].id
    pid=ledger.features[-1].id
    update=dict(op="update_circular_pattern",feature_id=pid,count=2,center_xy=[0,0])
    before=session.snapshot();history=deepcopy(session.history)
    artifact_count=len(session.artifacts)
    artifacts={(rev,kind):session.artifacts.get(rev,kind) for rev in range(session.revision+1) for kind in ("glb","step")}
    with pytest.raises(CadenzaError,match="would disappear"):
        asyncio.run(handle_design_command(session,edges.command(session,[update]),edges.discard))
    assert session.snapshot()==before and session.history==history and not session.preview
    assert len(session.artifacts)==artifact_count and all(session.artifacts.get(*key)==value for key,value in artifacts.items())
    asyncio.run(handle_design_command(session,edges.command(session,[dict(op="set_suppressed",feature_id=fid,suppressed=True)]),edges.discard));edges.decide(session,"apply")
    asyncio.run(handle_design_command(session,edges.command(session,[update]),edges.discard));edges.decide(session,"apply")
    before=session.snapshot()
    with pytest.raises(CadenzaError,match="would disappear"):
        asyncio.run(handle_design_command(session,edges.command(session,[dict(op="set_suppressed",feature_id=fid,suppressed=False)]),edges.discard))
    assert session.snapshot()==before and not session.preview


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_pattern_ai_target_admission_and_discovery(patterned,modifier):
    from unittest.mock import AsyncMock
    from cadenza_contracts.edge_modifiers import EdgeCandidatesRequest
    from cadenza_contracts.messages import DesignPrompt, parse_server_message
    from cadenza_backend.design.design_prompts import handle_design_prompt
    session,ledger,ref=edges.setup(); emitted=[]
    async def emit(frame):emitted.append(frame)
    for version in [1,2]:
        asyncio.run(edges.candidates(session,EdgeCandidatesRequest.model_validate(dict(message_id="pick",ledger_id=ledger.project_id,base_revision=0,reference_version=version)),emit))
        response=emitted[-1]
        assert parse_server_message(response.model_dump_json())==response
        assert any(c.reference.version==2 for c in response.candidates)==(version==2)
    client=AsyncMock();client.complete_json.return_value=dict(kind="proposal",description="Finish this opening",**{("radius" if modifier=="fillet" else "width"):1})
    req=DesignPrompt.model_validate(dict(message_id="ai",base_revision=0,ledger_id=ledger.project_id,scope="source",prompt="Finish this opening 1 mm",edge=ref,edge_operation=modifier))
    asyncio.run(handle_design_prompt(session,req,emit,client=client))
    assert client.complete_json.await_count==1 and session.preview and session.snapshot()[ledger.project_id]==ledger
    assert "pattern_feature_id" not in str(client.complete_json.call_args.kwargs["agent_card"].output_schema)
    edges.decide(session,"cancel")
    bad=deepcopy(ref)
    next(a for a in bad["faces"] if "occurrence_index" in a)["occurrence_index"]=31
    req=DesignPrompt.model_validate(req.model_dump(mode="json")|dict(edge=bad))
    client.reset_mock()
    with pytest.raises(CadenzaError):asyncio.run(handle_design_prompt(session,req,emit,client=client))
    client.complete_json.assert_not_called()


@pytest.mark.parametrize("modifier",["fillet","chamfer"])
def test_pattern_finish_cannot_remove_a_required_planar_contact(modifier):
    import math
    from cadenza_contracts.ledger import Ledger
    from cadenza_contracts.design_commands import DesignCommand
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from .test_planar_attachment_commands import fixture,operation,request
    session=fixture()
    raw=session.stores["spacer"].ledger.model_dump(mode="json")
    raw["features"].extend([
        dict(id="feat_seed",kind="hole",parameters=dict(diameter=2,through=True),placement=dict(origin=[5,0,30])),
        dict(id="feat_pattern",kind="circular_pattern",operation="subtract",parameters=dict(target_feature="feat_seed",count=3,radius=5))])
    session.stores["spacer"]=LedgerStore(Ledger.model_validate(raw))
    x,y=-1,2.5*math.sqrt(3)
    attachment=operation();attachment["target_b"]["point"]=[x,y,0];attachment["target_a"]["point"]=[x-30,y,15]
    asyncio.run(handle_assembly_command(session,request(session,attachment),edges.discard));edges.decide(session,"apply")
    ledger=session.stores["spacer"].ledger;plan=edges.resolve(ledger)
    rows=edge_candidates(plan,build_solid(plan),2)
    for upper in [False,True]:
        ref=next(row["reference"] for row in rows if row["reference"]["version"]==2
            and any(a.get("occurrence_index")==1 for a in row["reference"]["faces"])
            and abs(row["points"][0][2]-(30 if upper else 0))<1e-5)
        edit=DesignCommand.model_validate(dict(message_id="finish",base_revision=session.revision,ledger_id="spacer",operations=[
            dict(op="add_"+modifier,name="Hole opening",edge=ref,**{("radius" if modifier=="fillet" else "width"):1})]))
        before=session.snapshot();history=deepcopy(session.history)
        if not upper:
            with pytest.raises(CadenzaError):asyncio.run(handle_design_command(session,edit,edges.discard))
            assert session.snapshot()==before and session.history==history and session.preview is None
        else:
            asyncio.run(handle_design_command(session,edit,edges.discard))
            assert session.preview and session.preview.message.attachment_contacts
            edges.decide(session,"apply")
