"""Live admission and semantic checks without real credentials or provider requests."""
import asyncio
import copy
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from cadenza_backend.evaluation import three_d_live_evaluation as live


@pytest.mark.parametrize('oversized',[False,True])
def test_planner_exact_card_accepts_recorded_question_and_bounds_without_retry(oversized):
    cases=json.loads((Path(__file__).parent/'fixtures/multipart_intents.json').read_text())['cases']
    response=next(c['output'] for c in cases if c['id']=='drivetrain_long_clarification')
    if oversized:response=dict(kind='clarification',question='q'*1001)
    delegate=SimpleNamespace(complete_json=AsyncMock(return_value=response))
    client=live.LiveClient(delegate,SimpleNamespace(refresh=AsyncMock()),'Multipart planner',[])
    card=live.offline.CARDS['Multipart planner'][0]
    async def run():
        if oversized:
            with pytest.raises(ValidationError):await client.complete_json(agent_card=card,user='synthetic request',images=[])
            assert not client.schema_valid and client.failure is not None
        else:
            assert await client.complete_json(agent_card=card,user='synthetic request',images=[])==response
            assert client.schema_valid
    asyncio.run(run())
    delegate.complete_json.assert_awaited_once()


def test_planner_question_schema_and_instruction_share_contract_limit():
    from cadenza_contracts.multipart_commands import MultipartClarification, MultipartPlanResponse
    card=live.offline.CARDS['Multipart planner'][0]
    field=MultipartClarification.model_json_schema()['properties']['question']
    assert field['minLength']==1 and field['maxLength']==1000
    assert card.output_schema['$defs']['MultipartClarification']['properties']['question']==field
    assert MultipartPlanResponse.model_json_schema()['$defs']['MultipartClarification']['properties']['question']==field
    assert '1000 characters' in card.system_prompt


def test_pilot_has_seven_response_free_journeys():
    pilot=live.load()
    assert len(pilot.cases)==7 and live.maximum_calls(pilot.cases)==21
    for case in pilot.cases:
        for action in case.actions:
            assert not hasattr(action,'response')
    data=pilot.model_dump(mode='json');data['cases'][0]['actions'][0]['response']={'kind':'proposal'}
    with pytest.raises(ValidationError):live.Pilot.model_validate_json(json.dumps(data))


@pytest.mark.parametrize('change',['alias','unknown_card','image','oracle'])
def test_live_preflight_fails_before_network(tmp_path,change,monkeypatch):
    data=json.loads((live.FIXTURES/'pilot.json').read_text())
    action=data['cases'][0]['actions'][0]
    if change=='alias':action['request']['name']='Plate';action['request']['prompt']='@not_an_alias';action['request']['ledger_id']='@missing'
    if change=='unknown_card':action['card']='Unknown'
    if change=='image':action['image']='dimensioned.png'
    if change=='oracle':action['oracle']='missing'
    raw=json.dumps(data).encode();(tmp_path/'pilot.json').write_bytes(raw)
    (tmp_path/'freeze.json').write_text(json.dumps(dict(sha256=live.hashlib.sha256(raw).hexdigest(),images={})))
    monkeypatch.setattr(live.ModelClient,'__init__',lambda *_a,**_kw:pytest.fail('SDK initialization'))
    with pytest.raises((ValueError,AssertionError)):live.load(tmp_path)


@pytest.mark.parametrize('card',['Feature editor','Part creator','Multipart planner','Post bore editor','Chamfer editor'])
def test_exact_live_card_and_single_interpretation(card):
    expected=live.offline.CARDS[card][0]
    delegate=SimpleNamespace(complete_json=AsyncMock(return_value=dict(kind='clarification',question='Which dimension?')))
    budget=SimpleNamespace(refresh=AsyncMock())
    client=live.LiveClient(delegate,budget,card,[])
    async def run():
        await client.complete_json(stage='machinist',agent_card=expected,user='normal context',images=[])
        assert client.schema_valid
        with pytest.raises(live.EvaluationLimit):await client.complete_json(agent_card=expected)
    asyncio.run(run())
    assert delegate.complete_json.call_count==1
    assert delegate.complete_json.call_args.kwargs['effort']=='medium'
    assert 'oracle' not in delegate.complete_json.call_args.kwargs


def test_wrong_card_or_changed_image_cannot_reach_delegate():
    delegate=SimpleNamespace(complete_json=AsyncMock())
    budget=SimpleNamespace(refresh=AsyncMock())
    async def run():
        for card,images in [('Chamfer editor',[]),('Feature editor',[('image/png',b'changed')])]:
            client=live.LiveClient(delegate,budget,'Feature editor',[])
            with pytest.raises(live.EvaluationLimit):await client.complete_json(agent_card=live.offline.CARDS[card][0],images=images)
    asyncio.run(run());delegate.complete_json.assert_not_called();budget.refresh.assert_not_called()


def test_metadata_tolerance_does_not_leak_to_shared_sibling(tmp_path):
    case=next(c for c in live.load().cases if c.id=='LFX01')
    runtime=live.LiveLifecycle(case,tmp_path/'case',live.offline.Observer(tmp_path/'observer'))
    turn=next(a for a in case.actions if isinstance(a,live.Turn))
    runtime.current_turn=turn
    oracle=case.oracles['final'];prior=case.oracles['numeric']
    ledgers={k:live.offline.Ledger.model_validate(v) for k,v in oracle.ledgers.items()}
    # Both sources retain feat_spacer; authorization must include the owning source.
    ledgers['custom'].features[0].ai_context.original_intent='Different explanatory wording'
    runtime.check_state(ledgers,oracle,prior.ledgers)
    ledgers['spacer'].features[0].ai_context.original_intent='Unexpected sibling change'
    with pytest.raises(AssertionError):runtime.check_state(ledgers,oracle)


def test_metadata_tolerance_does_not_hide_wrong_dimensions(tmp_path):
    case=next(c for c in live.load().cases if c.id=='LEN01')
    runtime=live.LiveLifecycle(case,tmp_path/'case',live.offline.Observer(tmp_path/'observer'))
    runtime.current_turn=next(a for a in case.actions if isinstance(a,live.Turn))
    oracle=case.oracles['wide'];raw=copy.deepcopy(oracle.ledgers)
    raw['housing']['features'][3]['parameters']['diameter']=6
    with pytest.raises(AssertionError):runtime.check_state({k:live.offline.Ledger.model_validate(v) for k,v in raw.items()},oracle,case.seed)


def test_approval_mismatch_has_no_output_or_study_side_effect(tmp_path):
    approval=live.Approval(study_id='test',cap_usd=Decimal('3'),max_attempts=21,manifest_sha256='a'*64,source_sha256='b'*64)
    path=tmp_path/'study.sqlite3';output=tmp_path/'run'
    with pytest.raises(AssertionError):asyncio.run(live.evaluate(output,live.Study(path),approval,batch_attempts=21,batch_usd=Decimal('3')))
    assert not output.exists() and not path.exists()


def test_live_report_never_claims_free_scripted_inference(tmp_path):
    live.write_report(tmp_path,dict(mode='live',status='interrupted',budget=dict(reserved_usd='.1'),cases=[]))
    page=(tmp_path/'report.html').read_text(encoding='utf-8')
    assert 'Live provider evaluation' in page and 'no provider calls or inference charges' not in page
    assert 'Human review' in page and 'pending' in page


@pytest.mark.parametrize('failure',[None,'interrupted','evidence'])
def test_run_finalizes_observer_and_releases_study_owner(tmp_path,monkeypatch,failure):
    case=next(c for c in live.load().cases if c.id=='LIM02')
    monkeypatch.setattr(live,'load',lambda _:live.Pilot(version=1,cases=[case]))
    monkeypatch.setattr(live.Admission,'delegate',lambda _:None)
    async def turn(*_):
        if failure=='interrupted':raise asyncio.CancelledError()
        if failure=='evidence':raise OSError('Synthetic evidence failure')
        return False
    monkeypatch.setattr(live.LiveLifecycle,'live_turn',turn)
    approval=live.Approval(study_id='test',cap_usd=Decimal('3'),max_attempts=21,
        manifest_sha256=live.digest(live.FIXTURES/'freeze.json'),source_sha256=live.source_digest()[0])
    study=live.Study(tmp_path/'study.sqlite3');output=tmp_path/'run'
    async def run():
        return await live.evaluate(output,study,approval,batch_attempts=2,batch_usd=Decimal('.5'),mode='mocked-live')
    if failure=='interrupted':
        with pytest.raises(asyncio.CancelledError):asyncio.run(run())
    else:asyncio.run(run())
    result=json.loads((output/'results.json').read_text())
    assert result['status']==('passed' if failure is None else 'interrupted' if failure=='interrupted' else 'failed')
    assert study.summary()['owner'] is None
    assert bool(study.summary()['stop_reason'])==bool(failure)
    observer=json.loads((output/'observer/manifest.json').read_text())
    assert observer['status']==('completed' if failure is None else 'interrupted' if failure=='interrupted' else 'failed')


@pytest.mark.parametrize('failure',['oversized','wrong_route','unknown_usage','count_failure'])
def test_admission_stops_before_dispatch_or_retains_uncertain_cost(tmp_path,failure):
    approval=live.Approval(study_id='test',cap_usd=Decimal('3'),max_attempts=21,
        manifest_sha256='a'*64,source_sha256='b'*64)
    study=live.Study(tmp_path/'study.sqlite3');study.create(approval)
    owner=study.start(approval,attempts=1,allowance=Decimal('.5'))
    admission=live.Admission(study,owner,approval)
    client=SimpleNamespace(s=SimpleNamespace(anthropic_api_key='synthetic'))
    count=AsyncMock(return_value=SimpleNamespace(input_tokens=20001 if failure=='oversized' else 1000))
    if failure=='count_failure':count.side_effect=TimeoutError('synthetic')
    sdk=SimpleNamespace(base_url='https://api.anthropic.com',messages=SimpleNamespace(count_tokens=count))
    payload=dict(model=approval.model,max_tokens=8000,system=[],messages=[],output_config={'effort':'medium'},
        tool_choice={'type':'auto'},tools=[dict(name='emit',description='',input_schema={'type':'object'})])
    async def run():
        await admission.budget.refresh(cast(live.ModelClient,client))
        await admission.prepare(sdk,payload)
        admission.admit('deepseek' if failure=='wrong_route' else 'anthropic',approval.model)
        admission.observe(dict(outcome='response',usage=None))
    with pytest.raises(live.EvaluationLimit):asyncio.run(run())
    study.finish(owner,stop_reason='review required')
    attempts=study.summary()['attempts']
    if failure in ('oversized','count_failure'):assert not attempts
    else:assert len(attempts)==1 and attempts[0]['status']=='uncertain' and Decimal(attempts[0]['reservation'])>0


def test_unexpected_clarification_has_only_one_authored_followup(tmp_path,monkeypatch):
    case=next(c for c in live.load().cases if c.id=='LIM01')
    directory=tmp_path/'case';directory.mkdir()
    runtime=live.LiveLifecycle(case,directory,live.offline.Observer(tmp_path))
    turn=next(a for a in case.actions if isinstance(a,live.Turn))
    admission=SimpleNamespace(logger=live.EvaluationLogger(),budget=None)
    requests=[]
    async def prompt(route,raw,client):
        requests.append(raw)
        client.calls=1
        runtime.events=[dict(type='agent.message',needs_clarification=True,text='Should the seed hole go through?')]
    monkeypatch.setattr(runtime,'prompt',prompt)
    before=live.offline.state(runtime.session);row={}
    with pytest.raises(AssertionError,match='Expected proposal, observed clarification'):
        asyncio.run(runtime.live_turn(turn,1,row,admission,None,case.followup))
    assert len(requests)==2 and requests[0]['prompt']==turn.request['prompt']
    assert turn.request['prompt'] in requests[1]['prompt'] and case.followup in requests[1]['prompt']
    assert 'Should the seed hole go through?' in requests[1]['prompt']
    assert requests[0]['images']==requests[1]['images']
    assert live.offline.state(runtime.session)==before and runtime.session.preview is None
    assert len(row['attempts'])==2
    assert row['attempts'][0]['question']=='Should the seed hole go through?'
    manifest=json.loads((tmp_path/'observer/manifest.json').read_text())
    assert any(c['phase']=='clarification' and c['detail']=='Should the seed hole go through?' for c in manifest['checkpoints'])


@pytest.mark.parametrize('failure',[AssertionError('Geometry startup exceeded the 60 second deadline.'),asyncio.CancelledError()])
def test_seed_failure_is_terminal_and_never_calls_provider(tmp_path,monkeypatch,failure):
    cases=[next(c for c in live.load().cases if c.id==name) for name in ('LEN01','LIM02')]
    monkeypatch.setattr(live,'load',lambda _:live.Pilot(version=1,cases=cases))
    delegate=SimpleNamespace(complete_json=AsyncMock())
    monkeypatch.setattr(live.Admission,'delegate',lambda _:delegate)
    monkeypatch.setattr(live.LiveLifecycle,'export',AsyncMock(side_effect=failure))
    approval=live.Approval(study_id='seed-test',cap_usd=Decimal('3'),max_attempts=21,
        manifest_sha256=live.digest(live.FIXTURES/'freeze.json'),source_sha256=live.source_digest()[0])
    study=live.Study(tmp_path/'study.sqlite3');output=tmp_path/'run'
    with pytest.raises(type(failure)):
        asyncio.run(live.evaluate(output,study,approval,batch_attempts=live.maximum_calls(cases),batch_usd=Decimal('3'),mode='mocked-live'))
    result=json.loads((output/'results.json').read_text())
    case=result['cases'][0]
    assert result['status']=='interrupted' and case['status']=='interrupted'
    assert case['stage']=='seed' and case['error'].startswith(type(failure).__name__)
    assert case['elapsed_ms']>=0 and case['seed_assets']=={}
    assert case['actions']==[] and case['unattempted']==list(range(1,len(cases[0].actions)+1))
    assert result['unattempted_cases']==['LIM02']
    assert study.summary()['owner'] is None and study.summary()['stop_reason']
    assert study.summary()['attempts']==[] and study.summary()['reserved_usd']=='0'
    delegate.complete_json.assert_not_called()
    assert type(failure).__name__ in (output/'report.html').read_text()


def test_observer_write_failure_blocks_interpretation_and_releases_owner(tmp_path,monkeypatch):
    case=next(c for c in live.load().cases if c.id=='LIM02')
    monkeypatch.setattr(live,'load',lambda _:live.Pilot(version=1,cases=[case]))
    delegate=SimpleNamespace(complete_json=AsyncMock())
    monkeypatch.setattr(live.Admission,'delegate',lambda _:delegate)
    def unavailable(*_):raise OSError('Synthetic full disk')
    monkeypatch.setattr(live.EvidenceObserver,'_write',unavailable)
    approval=live.Approval(study_id='test',cap_usd=Decimal('3'),max_attempts=21,
        manifest_sha256=live.digest(live.FIXTURES/'freeze.json'),source_sha256=live.source_digest()[0])
    study=live.Study(tmp_path/'study.sqlite3')
    result=asyncio.run(live.evaluate(tmp_path/'run',study,approval,batch_attempts=2,batch_usd=Decimal('.5'),mode='mocked-live'))
    assert result['status']=='evidence_incomplete' and result['cases'][0]['actions'][0]['classification']=='evidence_incomplete'
    delegate.complete_json.assert_not_called()
    assert study.summary()['owner'] is None and study.summary()['stop_reason']=='observer_failure'
    assert not study.summary()['attempts']


def test_real_part_handler_receives_complete_clarification_and_original_images(tmp_path):
    case=next(c for c in live.load().cases if c.id=='LIM01')
    directory=tmp_path/'case';directory.mkdir()
    runtime=live.LiveLifecycle(case,directory,live.EvidenceObserver(tmp_path))
    turn=next(a for a in case.actions if isinstance(a,live.Turn))
    delegate=SimpleNamespace(complete_json=AsyncMock(return_value=dict(kind='clarification',question='What is the hole depth?')))
    admission=SimpleNamespace(logger=live.EvaluationLogger(),budget=SimpleNamespace(refresh=AsyncMock()))
    before=live.offline.state(runtime.session)
    with pytest.raises(AssertionError,match='Expected proposal, observed clarification'):
        asyncio.run(runtime.live_turn(turn,1,{},admission,delegate,'Use a through hole.'))
    first,second=delegate.complete_json.call_args_list
    payload=json.loads(second.kwargs['user'])
    assert turn.request['prompt'] in payload['request'] and 'What is the hole depth?' in payload['request']
    assert 'Use a through hole.' in payload['request']
    assert first.kwargs['images']==second.kwargs['images'] and first.kwargs['images']
    assert 'oracle' not in payload and live.offline.state(runtime.session)==before


@pytest.mark.parametrize('route,identity',[('source','LEN01'),('assembly','LFX01'),('plan','LDT01')])
def test_followup_composes_stateless_routes_but_keeps_plan_answer_only(tmp_path,monkeypatch,route,identity):
    case=next(c for c in live.load().cases if c.id==identity)
    directory=tmp_path/'case';directory.mkdir()
    runtime=live.LiveLifecycle(case,directory,live.EvidenceObserver(tmp_path))
    turn=next(a for a in case.actions if isinstance(a,live.Turn) and a.route==route)
    turn=turn.model_copy(update=dict(outcome='proposal',oracle=None))
    requests=[]
    async def prompt(_route,raw,client):
        requests.append(raw);client.calls=1
        runtime.events=[dict(type='agent.message',needs_clarification=True,text='Which dimension?')]
        if route=='plan':
            monkeypatch.setattr(runtime.session,'multipart_plan',SimpleNamespace(response_json=json.dumps(dict(result=dict(kind='clarification',question='Which dimension?')))))
    monkeypatch.setattr(runtime,'prompt',prompt)
    admission=SimpleNamespace(logger=live.EvaluationLogger(),budget=None)
    with pytest.raises(AssertionError,match='Expected proposal, observed clarification'):
        asyncio.run(runtime.live_turn(turn,1,{},admission,None,'Use 8 mm.'))
    assert len(requests)==2
    if route=='plan':assert requests[1]['prompt']=='Use 8 mm.'
    else:
        assert turn.request['prompt'] in requests[1]['prompt'] and 'Which dimension?' in requests[1]['prompt']
        assert 'Use 8 mm.' in requests[1]['prompt']


def test_oversized_followup_stops_before_second_dispatch(tmp_path,monkeypatch):
    case=next(c for c in live.load().cases if c.id=='LPL01')
    directory=tmp_path/'case';directory.mkdir()
    runtime=live.LiveLifecycle(case,directory,live.EvidenceObserver(tmp_path))
    requests=[]
    async def prompt(route,raw,client):
        requests.append(raw);client.calls=1
        runtime.events=[dict(type='agent.message',needs_clarification=True,text='Through or blind?')]
    monkeypatch.setattr(runtime,'prompt',prompt)
    admission=SimpleNamespace(logger=live.EvaluationLogger(),budget=None)
    with pytest.raises(ValidationError):
        asyncio.run(runtime.live_turn(case.actions[0],1,{},admission,None,'x'*4000))
    assert len(requests)==1 and runtime.session.preview is None


def test_unresolved_clarification_is_not_reported_as_wrong_intent():
    assert live.classify(AssertionError('Expected proposal, observed clarification'))=='clarification_unresolved'
    assert live.classify(AssertionError('Expected clarification, observed proposal'))=='wrong_intent'
