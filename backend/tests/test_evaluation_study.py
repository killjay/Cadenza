"""Reservations must survive crashes, restart, unknown usage and competing owners."""
from decimal import Decimal
from concurrent.futures import ProcessPoolExecutor

import pytest

from cadenza_backend.evaluation.evaluation_study import Approval, Study, EvaluationLimit


def approval(**changes):
    return Approval.model_validate(dict(study_id='test', cap_usd=Decimal('1'), max_attempts=4,
        manifest_sha256='a'*64, source_sha256='b'*64, **changes))


def start(path):
    try:
        return Study(path).start(approval(), attempts=2, allowance=Decimal('.5'))
    except EvaluationLimit:
        return None


def test_two_processes_cannot_own_one_study(tmp_path):
    path=tmp_path/'study.sqlite3';study=Study(path);study.create(approval())
    with ProcessPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(start,[path,path]))
    assert sum(r is not None for r in results)==1


def test_crash_recovery_never_refunds_or_resends(tmp_path):
    path=tmp_path/'study.sqlite3';study=Study(path);study.create(approval())
    owner=start(path);assert owner is not None
    attempt=study.reserve(owner,Decimal('.4'),'c'*64)
    reopened=Study(path)
    with pytest.raises(EvaluationLimit):reopened.start(approval(),attempts=1,allowance=Decimal('.5'))
    with pytest.raises(EvaluationLimit):reopened.recover(previous_owner_stopped=False,note='review')
    reopened.recover(previous_owner_stopped=True,note='Test process confirmed stopped')
    assert Decimal(reopened.summary()['reserved_usd'])==Decimal('.4')
    assert reopened.summary()['attempts'][0]['status']=='uncertain'
    other=reopened.start(approval(),attempts=1,allowance=Decimal('.5'))
    with pytest.raises(EvaluationLimit):reopened.admit(other,attempt)
    with pytest.raises(EvaluationLimit):reopened.reserve(other,Decimal('.7'),'d'*64)
    reopened.finish(other)


@pytest.mark.parametrize('evidence',[
    dict(outcome='interrupted_or_failed',estimated_cost_usd=None),
    dict(outcome='response',estimated_cost_usd=None),
    dict(outcome='response',estimated_cost_usd='1'),
])
def test_uncertain_usage_stops_study_without_refund(tmp_path,evidence):
    study=Study(tmp_path/'study.sqlite3');study.create(approval())
    owner=study.start(approval(),attempts=1,allowance=Decimal('.5'))
    attempt=study.reserve(owner,Decimal('.1'),'c'*64);study.admit(owner,attempt)
    with pytest.raises(EvaluationLimit):study.admit(owner,attempt)
    with pytest.raises(EvaluationLimit):study.observe(owner,attempt,evidence)
    study.finish(owner)
    assert study.summary()['stop_reason'] and Decimal(study.summary()['reserved_usd'])==Decimal('.1')
    with pytest.raises(EvaluationLimit):study.start(approval(),attempts=1,allowance=Decimal('.5'))


def test_clean_batches_share_attempt_and_dollar_allowances(tmp_path):
    study=Study(tmp_path/'study.sqlite3');study.create(approval())
    for _ in range(2):
        owner=study.start(approval(),attempts=2,allowance=Decimal('.5'))
        for i in range(2):
            attempt=study.reserve(owner,Decimal('.25'),str(i)*64);study.admit(owner,attempt)
            study.observe(owner,attempt,dict(outcome='response',estimated_cost_usd='.01'))
        with pytest.raises(EvaluationLimit):study.reserve(owner,Decimal('.01'),'f'*64)
        study.finish(owner)
    assert len(study.summary()['attempts'])==4
    assert Decimal(study.summary()['reserved_usd'])==1
    with pytest.raises(EvaluationLimit):study.start(approval(),attempts=1,allowance=Decimal('.1'))
    altered=approval().model_copy(update=dict(cap_usd=Decimal('2')))
    with pytest.raises(EvaluationLimit):study.create(altered)


def test_count_failure_is_evidence_not_inference(tmp_path):
    study=Study(tmp_path/'study.sqlite3');study.create(approval())
    owner=study.start(approval(),attempts=1,allowance=Decimal('.5'))
    study.event(owner,'count_failure',dict(error_type='TimeoutError'))
    study.finish(owner,stop_reason='count_failure')
    assert not study.summary()['attempts'] and len(study.summary()['events'])==1
