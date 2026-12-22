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
def rim(monkeypatch):
    monkeypatch.setattr(edges,'source',lambda:document('box',thickness=4,rotation=(0,0,0)))
    def select(ledger):
        p=edges.resolve(ledger)
        return next(c['reference'] for c in edge_candidates(p,build_solid(p),6) if c['reference'].get('perimeter')=='outer')
    monkeypatch.setattr(edges,'selected',select)


def test_history_export_and_v13(rim,tmp_path):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,'chamfer')


def test_shared_source_and_independent_copy(rim):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges('chamfer')


@pytest.mark.parametrize('failure',['radius','stale','cancelled'])
def test_atomic_refusals(rim,monkeypatch,failure):
    edges.test_failures_leave_accepted_state(monkeypatch,failure,'chamfer')


def test_pinned_loop_ai_and_upstream_edits(rim):
    s,ledger,edge=edges.setup();client=AsyncMock()
    request=dict(message_id='ai',base_revision=0,ledger_id=ledger.project_id,scope='source',prompt='Chamfer this rim .5 mm',edge=edge)
    with pytest.raises(CadenzaError,match='chamfer only'):
        asyncio.run(handle_design_prompt(s,DesignPrompt.model_validate(dict(request,edge_operation='fillet')),edges.discard,client=client))
    client.complete_json.assert_not_called()
    client.complete_json.return_value=dict(kind='proposal',description='Chamfer the complete outer rim',width=.5)
    before=s.snapshot()
    asyncio.run(handle_design_prompt(s,DesignPrompt.model_validate(dict(request,edge_operation='chamfer')),edges.discard,client=client))
    assert s.preview and s.snapshot()==before
    assert any('all four sides and corners' in c for c in s.preview.message.checks)
    assert not any('Single-edge' in c for c in s.preview.message.checks)
    context=json.loads(client.complete_json.call_args.kwargs['user'])['scope']['edge_finish']
    assert context['selection']=='complete_rectangular_perimeter' and context['side_count']==4
    edges.decide(s,'apply');fid=s.store.ledger.features[-1].id
    client.complete_json.return_value=dict(kind='proposal',description='Increase the rim chamfer',width=.75)
    req=DesignPrompt.model_validate(dict(message_id='edit',base_revision=s.revision,ledger_id=ledger.project_id,scope='source',
        prompt='Increase it by .25 mm',feature_id=fid))
    asyncio.run(handle_design_prompt(s,req,edges.discard,client=client));assert s.preview
    context=json.loads(client.complete_json.call_args.kwargs['user'])['scope']['edge_finish']
    assert context['current_size_mm']==.5 and context['perimeter']=='outer'
    edges.decide(s,'cancel')
    for op in [dict(op='update_hollow',feature_id='feat_hollow',thickness=3),
        dict(op='update_hollow_floor_boss',feature_id='feat_post_0',height=15,diameter=8,center_uv=[6,5]),
        dict(op='update_hollow_post_bore',feature_id='feat_bore',diameter=3,mode='to_floor',depth=None)]:
        asyncio.run(handle_design_command(s,edges.command(s,[op]),edges.discard));assert s.preview;edges.decide(s,'apply')
    for suppressed in (True,False):
        asyncio.run(handle_design_command(s,edges.command(s,[dict(op='set_suppressed',feature_id=fid,suppressed=suppressed)]),edges.discard))
        assert s.preview;edges.decide(s,'apply')
    asyncio.run(handle_design_command(s,edges.command(s,[dict(op='remove_feature',feature_id=fid)]),edges.discard))
    assert s.preview;edges.decide(s,'apply')


@pytest.mark.parametrize('version,kind', [(6,'chamfer'), (7,'fillet')])
def test_actual_rim_contact_survives_or_rejects(version,kind):
    from . import test_planar_attachment_commands as planar
    from .test_hollowing import add
    from cadenza_backend.assembly.assembly_commands import handle_assembly_command
    from cadenza_contracts.design_commands import DesignCommand
    s=planar.fixture();attachment=planar.operation();attachment['target_a']['point']=[-49,0,15]
    asyncio.run(handle_assembly_command(s,planar.request(s,attachment),edges.discard));edges.decide(s,'apply')
    def request(op):return DesignCommand.model_validate(dict(message_id='rim_contact',base_revision=s.revision,ledger_id='plate',operations=[op]))
    opening=dict(version=1,input_after_feature_id='feat_stock',face=dict(feature_id='feat_stock',feature_kind='box',operation='add',role='top_face'))
    asyncio.run(handle_design_command(s,request(add(opening)),edges.discard));edges.decide(s,'apply')
    p=edges.resolve(s.stores['plate'].ledger);rows=edge_candidates(p,build_solid(p),version)
    before=s.snapshot()
    outer=next(c['reference'] for c in rows if c['reference'].get('perimeter')=='outer')
    inner=next(c['reference'] for c in rows if c['reference'].get('perimeter')=='inner')
    with pytest.raises(CadenzaError):
        asyncio.run(handle_design_command(s,request(dict(op='add_'+kind,name='Outer rim',edge=outer,**{'radius' if kind=='fillet' else 'width':1.5})),edges.discard))
    assert not s.preview and s.snapshot()==before
    asyncio.run(handle_design_command(s,request(dict(op='add_'+kind,name='Inner rim',edge=inner,**{'radius' if kind=='fillet' else 'width':.5})),edges.discard))
    assert s.preview and s.preview.message.attachment_contacts
    edges.decide(s,'apply')
