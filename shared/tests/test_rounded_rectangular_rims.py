"""Rounded perimeter support must not reinterpret the v6 chamfer contract."""
from copy import deepcopy
from typing import Any
import pytest
from cadenza_contracts.edge_reference import parse_edge_reference, FilletParameters
from cadenza_contracts.edge_modifiers import AddFillet, EdgeCapabilitiesResponse
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.project import ProjectDocument, document_version
from cadenza_contracts.references import validate_references
from shared.tests.test_rectangular_rim_finishing import data, reference


def rounded():
    raw = data()
    raw['features'][-1].update(kind='fillet', parameters=dict(radius=.2, edge=dict(reference(), version=7)))
    return raw


def test_v7_round_and_v6_chamfer_have_distinct_admission():
    edge = dict(reference(), version=7)
    assert parse_edge_reference(edge).version == 7
    assert AddFillet.model_validate(dict(name='Round rim', radius=.2, edge=edge))
    assert FilletParameters.model_validate(dict(radius=.2, edge=edge))
    validate_references(Ledger.model_validate(rounded()).model_dump(mode='json'))
    with pytest.raises(ValueError, match='chamfer'):
        FilletParameters.model_validate(dict(radius=.2, edge=reference()))


@pytest.mark.parametrize('value', [True, '7', 7.0, 8])
def test_strict_new_version(value):
    with pytest.raises(ValueError):
        parse_edge_reference(dict(reference(), version=value))


@pytest.mark.parametrize('suppressed', [False, True])
def test_cross_version_duplicate_reserves_same_perimeter(suppressed):
    raw = data()
    new = deepcopy(rounded()['features'][-1])
    new.update(id='feat_second', suppressed=suppressed)
    new['parameters']['edge']['input_after_feature_id'] = raw['features'][-1]['id']
    raw['features'].append(new)
    with pytest.raises(ValueError, match='One finish'):
        validate_references(Ledger.model_validate(raw).model_dump(mode='json'))


@pytest.mark.parametrize('where', ['current', 'history', 'redo', 'inline', 'suppressed'])
def test_v14_every_snapshot_and_v13_preservation(where):
    ledger = Ledger.model_validate(rounded())
    old = Ledger.model_validate(data())
    old.project_id = ledger.project_id
    snapshot = {ledger.project_id: ledger.model_dump(mode='json')}
    if where == 'suppressed':
        snapshot[ledger.project_id]['features'][-1]['suppressed'] = True
    if where == 'inline':
        snapshot[ledger.project_id].update(features=[], assembly=dict(parts=[dict(id='part_rim', features=rounded()['features'])], components=[]))
    raw: dict[str, Any] = dict(name='Rounded rim', primary_ledger_id=ledger.project_id, ledgers=snapshot)
    if where in ('history', 'redo'):
        raw[where] = [snapshot]
        raw['ledgers'] = {old.project_id: old.model_dump(mode='json')}
    doc = ProjectDocument.model_validate(dict(raw, document_version=14))
    assert document_version([doc.ledgers, *doc.history, *doc.redo]) == 14
    assert document_version([{old.project_id: old}]) == 13
    with pytest.raises(ValueError):
        ProjectDocument.model_validate(dict(raw, document_version=13))


@pytest.mark.parametrize('version', range(1, 8))
def test_exact_perimeter_operations_by_negotiated_version(version):
    raw = EdgeCapabilitiesResponse.model_validate(dict(message_id='test', session_id='test', version=version)).model_dump(mode='json')
    if version < 6:
        assert 'rectangular_rims' not in raw
    else:
        assert raw['rectangular_rims'] == dict(selection='complete_perimeter', operations=['chamfer'] if version == 6 else ['fillet', 'chamfer'])
    assert EdgeCapabilitiesResponse.model_validate(raw)


def test_inconsistent_v6_operation_metadata_rejects():
    with pytest.raises(ValueError):
        EdgeCapabilitiesResponse.model_validate(dict(message_id='x', session_id='x', version=6,
            rectangular_rims=dict(selection='complete_perimeter', operations=['fillet', 'chamfer'])))
