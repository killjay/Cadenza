"""Connected rim resolution and mixed finishing retain independent geometry proof."""
from copy import deepcopy
from typing import Any, cast
import pytest
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.hollowing import verify_hollow, volume
from geometry_engine.tests.test_hollow_post_bores import document,plan,ROLES
from geometry_engine.tests.test_hollow_edge_finishing import finished as circle


def finished(ledger,perimeter="outer",size=.2):
    p=plan(ledger);s=build_solid(p)
    candidate=next(c for c in edge_candidates(p,s,6) if c['reference'].get('perimeter')==perimeter)
    assert len(candidate['points'])==5 and candidate['points'][0]==candidate['points'][-1]
    raw=ledger.model_dump(mode='json')
    raw['features'].append(dict(id=f"feat_finish_{len(raw['features'])}",kind='chamfer',
        parameters=dict(width=size,edge=candidate['reference'])))
    return Ledger.model_validate(raw)


@pytest.mark.parametrize('role',ROLES)
@pytest.mark.parametrize('order',[('outer','inner'),('inner','outer')])
def test_all_frames_and_both_orders(role,order):
    ledger=document('box',role)
    for perimeter in order:ledger=finished(ledger,perimeter)
    p=plan(ledger);shape=build_solid(p);e=cast(dict[str,Any],verify_hollow(p,shape))
    assert e['edge_finishes']==2 and e['outside_unchanged']
    assert all(f['verified_sides']==4 and f['top_land_mm']==pytest.approx(1.6) for f in e['finish_evidence'])
    assert not any(c['reference']['version']==6 for c in edge_candidates(p,shape,6))


def test_mixed_finishes_and_upstream_changes():
    ledger=circle(document(),"bore entrance",size=.2)
    ledger=finished(ledger,'outer');ledger=circle(ledger,"Floor hole: inner opening",size=.2)
    ledger=finished(ledger,'inner')
    p=plan(ledger);assert verify_hollow(p,build_solid(p))['edge_finishes']==4
    raw=ledger.model_dump(mode='json');raw['features'][0]['parameters']['length']=90
    raw['features'][1]['parameters']['thickness']=3
    raw['features'][3]['parameters']['height']=15
    p=plan(Ledger.model_validate(raw));assert verify_hollow(p,build_solid(p))['edge_finishes']==4


@pytest.mark.parametrize('size',[1.9,2,4,1e-8])
def test_consumed_land_and_noops_reject(size):
    ledger=finished(document(),'outer',.2)
    with pytest.raises(Exception,match='positive|land|span|must be > 0'):
        build_solid(plan(finished(ledger,'inner',size)))


def test_missing_split_and_equal_volume_wrong_location_reject():
    from cadenza_geometry.rectangular_rim_verification import resolve
    from cadenza_geometry.hollow_edge_verification import facts
    ledger=document();p=plan(ledger);s=build_solid(p)
    _,_,location,available=facts(p);fact=next(f for f in available if f.get('perimeter')=='outer')
    with pytest.raises(ValueError,match='missing|split'):resolve(s.translate((.1,0,0)),location,fact)
    ledger=finished(ledger);p=plan(ledger);s=build_solid(p)
    moved=s.translate((.1,.2,0));assert volume(moved)==pytest.approx(volume(s))
    with pytest.raises(ValueError):verify_hollow(p,moved)


def test_old_discovery_and_cylinders_do_not_expose_loops():
    for ledger in [document(),document('cylinder')]:
        p=plan(ledger);s=build_solid(p)
        for version in (1,2,3,4,5):assert all(c['reference']['version']<=version for c in edge_candidates(p,s,version))
        if ledger.features[0].kind=='cylinder':assert all(c['reference']['version']==5 for c in edge_candidates(p,s,6))


def test_forged_opening_and_missing_predecessor_do_not_retarget():
    ledger=finished(document());raw=ledger.model_dump(mode='json')
    for field,value in [('opening_role','bottom_face'),('input_after_feature_id','feat_post_0')]:
        wrong=deepcopy(raw);wrong['features'][-1]['parameters']['edge'][field]=value
        with pytest.raises(Exception):build_solid(plan(Ledger.model_validate(wrong)))
