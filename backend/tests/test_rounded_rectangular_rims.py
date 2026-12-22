import asyncio
import json
from unittest.mock import AsyncMock
import pytest
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.design.design_prompts import handle_design_prompt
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
        return next(c['reference'] for c in edge_candidates(p,build_solid(p),7) if c['reference'].get('perimeter')=='outer')
    monkeypatch.setattr(edges,'selected',select)


def test_history_export_and_v14(rim,tmp_path):
    edges.test_preview_cancel_apply_history_reopen_and_export(tmp_path,'fillet')


def test_shared_source_and_independent_copy(rim):
    edges.test_shared_scope_and_make_independent_preserve_relative_edges('fillet')


@pytest.mark.parametrize('failure',['radius','stale','cancelled'])
def test_atomic_refusals(rim,monkeypatch,failure):
    edges.test_failures_leave_accepted_state(monkeypatch,failure,'fillet')


def test_pinned_whole_perimeter_radius_and_existing_feature_update(rim):
    s,ledger,edge=edges.setup();client=AsyncMock()
    client.complete_json.return_value=dict(kind='proposal',description='Round the whole outer rim',radius=.5)
    before=s.snapshot()
    request=DesignPrompt.model_validate(dict(message_id='round',base_revision=0,ledger_id=ledger.project_id,
        scope='source',prompt='Round this rim to .5 mm',edge=edge,edge_operation='fillet'))
    asyncio.run(handle_design_prompt(s,request,edges.discard,client=client))
    assert s.preview and s.snapshot()==before
    assert any('round radius' in c and 'four sides and corners' in c for c in s.preview.message.checks)
    assert not any('Single-edge' in c for c in s.preview.message.checks)
    context=json.loads(client.complete_json.call_args.kwargs['user'])['scope']['edge_finish']
    assert context['selection']=='complete_rectangular_perimeter' and context['size_meaning']=='radius'
    edges.decide(s,'apply');fid=s.store.ledger.features[-1].id
    client.complete_json.return_value=dict(kind='proposal',description='Increase the rim radius',radius=.75)
    request=DesignPrompt.model_validate(dict(message_id='increase',base_revision=s.revision,ledger_id=ledger.project_id,
        scope='source',prompt='Increase the radius by .25 mm',feature_id=fid))
    asyncio.run(handle_design_prompt(s,request,edges.discard,client=client));assert s.preview
    context=json.loads(client.complete_json.call_args.kwargs['user'])['scope']['edge_finish']
    assert context['current_size_mm']==.5 and context['perimeter']=='outer'
    edges.decide(s,'apply')
    for op in [dict(op='update_hollow',feature_id='feat_hollow',thickness=3),
        dict(op='update_hollow_floor_boss',feature_id='feat_post_0',height=15,diameter=8,center_uv=[6,5]),
        dict(op='update_hollow_post_bore',feature_id='feat_bore',diameter=3,mode='to_floor',depth=None),
        dict(op='set_suppressed',feature_id=fid,suppressed=True),
        dict(op='set_suppressed',feature_id=fid,suppressed=False),dict(op='remove_feature',feature_id=fid)]:
        asyncio.run(handle_design_command(s,edges.command(s,[op]),edges.discard))
        assert s.preview;edges.decide(s,'apply')
