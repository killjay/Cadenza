"""Whole-rim fillets share the verified hollow chain without changing v6."""
import pytest
from typing import Any, cast
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.contracts import GeometryError
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.hollowing import verify_hollow
from geometry_engine.tests.test_hollow_post_bores import document, plan, ROLES
from geometry_engine.tests.test_hollow_edge_finishing import finished as circle


def finish(ledger, perimeter='outer', kind='fillet', size=.2, version=7):
    p = plan(ledger)
    candidate = next(c for c in edge_candidates(p, build_solid(p), version)
                     if c['reference'].get('perimeter') == perimeter)
    assert candidate['reference']['version'] == version
    raw = ledger.model_dump(mode='json')
    raw['features'].append(dict(id=f"feat_round_{len(raw['features'])}", kind=kind,
        parameters={('radius' if kind == 'fillet' else 'width'):size, 'edge':candidate['reference']}))
    return Ledger.model_validate(raw)


@pytest.mark.parametrize('role', ROLES)
@pytest.mark.parametrize('order', [('outer','inner'), ('inner','outer')])
def test_rounds_follow_source_frames_and_both_orders(role, order):
    ledger = document('box', role)
    for perimeter in order:
        ledger = finish(ledger, perimeter)
    p = plan(ledger)
    evidence = cast(dict[str, Any], verify_hollow(p, build_solid(p)))
    assert evidence['edge_finishes'] == 2
    assert all(f['verified_sides'] == 4 and f['operation'] == 'fillet' for f in evidence['finish_evidence'])


@pytest.mark.parametrize('reverse', [False, True])
def test_v6_chamfer_v7_round_and_circular_finishes_survive_parent_edits(reverse):
    ledger = circle(document(), 'bore entrance', size=.2)
    operations = [('outer','chamfer',6), ('inner','fillet',7)]
    for perimeter, kind, version in operations[::-1] if reverse else operations:
        ledger = finish(ledger, perimeter, kind, version=version)
    raw = ledger.model_dump(mode='json')
    raw['features'][0]['parameters']['length'] = 90
    raw['features'][1]['parameters']['thickness'] = 3
    p = plan(Ledger.model_validate(raw))
    assert verify_hollow(p, build_solid(p))['edge_finishes'] == 3


@pytest.mark.parametrize('size', [1.9, 2, 4])
def test_consumed_land_is_rejected(size):
    ledger = finish(document(), 'outer')
    with pytest.raises(GeometryError, match='positive|land'):
        build_solid(plan(finish(ledger, 'inner', size=size)))


def test_discovery_has_one_candidate_per_logical_rim_and_preserves_v6():
    p = plan(document())
    solid = build_solid(p)
    for version in (6,7):
        rims = [c for c in edge_candidates(p, solid, version) if c['reference'].get('perimeter')]
        assert len(rims) == 2 and {c['reference']['version'] for c in rims} == {version}
    assert all(c['reference']['version'] <= 5 for c in edge_candidates(p, solid, 5))


def test_forged_native_v6_fillet_stays_rejected():
    from cadenza_geometry.edge_modifiers import apply_fillet
    p = plan(document())
    solid = build_solid(p)
    edge = next(c['reference'] for c in edge_candidates(p,solid,6) if c['reference'].get('perimeter'))
    with pytest.raises(ValueError, match='chamfer only'):
        apply_fillet(p,solid,dict(radius=.2,edge=edge))
