"""Explicitly admitted, response-free live pilot. Dry-run is the default; no paid fallback."""
from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import hashlib
import json
import platform
import subprocess
from contextlib import ExitStack
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from time import monotonic
from typing import Annotated, Any, Literal, Union
from unittest.mock import patch

from pydantic import Field, ValidationError, model_validator

from cadenza_backend.diagnostics import diagnostics
from cadenza_backend.evaluation import three_d_acceptance as offline
from cadenza_backend.agents.runtime.model_client import ModelClient, AIError, AIProviderError
from cadenza_backend.evaluation.design_evaluation import EvaluationLogger, clean
from cadenza_backend.evaluation.evaluation_budget import AnthropicBudget, EvaluationLimit
from cadenza_backend.evaluation.evaluation_study import Approval, Study
from cadenza_backend.evaluation.three_d_acceptance_report import write_report

FIXTURES = offline.ROOT / 'backend/tests/fixtures/three_d_live_evaluation'


class Turn(offline.Strict):
    kind: Literal['live_prompt']
    route: Literal['part', 'source', 'assembly', 'plan']
    request: dict[str, Any]
    card: str
    outcome: Literal['proposal', 'clarification', 'ready', 'unsupported']
    oracle: str | None = None
    decision: Literal['apply', 'cancel'] = 'cancel'
    image: str | None = None
    metadata_features: list[str] = Field(default_factory=list, max_length=64)

    @model_validator(mode='after')
    def expectation(self):
        if (self.outcome == 'proposal') != (self.oracle is not None):
            raise ValueError('Only geometry proposals require an oracle')
        if self.outcome != 'proposal' and self.decision != 'cancel':
            raise ValueError('Only geometry proposals may apply')
        if self.route == 'plan' and self.outcome == 'proposal' or self.route != 'plan' and self.outcome == 'ready':
            raise ValueError('Plan readiness is separate from geometry preview')
        return self


LiveAction = Annotated[Union[Turn, offline.Command, offline.History, offline.SaveReopen,
    offline.PlanDecision, offline.PlanRevise], Field(discriminator='kind')]


class Case(offline.Strict):
    id: str = Field(pattern=r'^[A-Z]+[0-9]{2}$')
    variant: str = Field(pattern=r'^[a-z0-9_]+$')
    split: Literal['development'] = 'development'
    family: Literal['plate','revolve','enclosure','fixture','drivetrain']
    primary: str
    seed: dict[str, dict]
    oracles: dict[str, offline.Oracle]
    actions: list[LiveAction] = Field(min_length=1, max_length=24)
    followup: str | None = Field(default=None, max_length=8000)
    seed_oracle: str | None = None

    @model_validator(mode='after')
    def references(self):
        self.seed = {k:offline.Ledger.model_validate(v).model_dump(mode='json') for k,v in self.seed.items()}
        if self.primary not in self.seed or any(k!=v['project_id'] for k,v in self.seed.items()):
            raise ValueError('Invalid seed identity')
        if any(getattr(a,'oracle',None) is not None and getattr(a,'oracle') not in self.oracles for a in self.actions):
            raise ValueError('Missing oracle')
        if self.seed_oracle is not None:
            if self.seed_oracle not in self.oracles or self.oracles[self.seed_oracle].ledgers != self.seed:
                raise ValueError('Seed oracle must describe the exact accepted seed')
        elif any(v['features'] or v.get('assembly') for v in self.seed.values()):
            raise ValueError('Nonempty seeds require native baseline evidence')
        return self


class Pilot(offline.Strict):
    version: Literal[1]
    cases: list[Case] = Field(min_length=1, max_length=7)

    @model_validator(mode='after')
    def bounded(self):
        if len({c.id for c in self.cases}) != len(self.cases) or maximum_calls(self.cases) > 21:
            raise ValueError('Duplicate case or attempt ceiling exceeded')
        return self


def maximum_calls(cases):
    return sum(sum(isinstance(a, Turn) for a in c.actions) + bool(c.followup) for c in cases)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest():
    paths = sorted(p for folder in ('backend/cadenza_backend', 'backend/scripts', 'shared/cadenza_contracts', 'geometry_engine/cadenza_geometry')
        for p in (offline.ROOT / folder).rglob('*.py'))
    hashes = {p.relative_to(offline.ROOT).as_posix(): digest(p) for p in paths}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(), hashes


def classify(exc):
    message = str(exc)
    if isinstance(exc, OSError) or isinstance(exc, EvaluationLimit) and 'evidence' in message.lower(): return 'evidence_incomplete'
    if isinstance(exc, EvaluationLimit): return 'budget_stop'
    if isinstance(exc, AIProviderError): return 'provider_error'
    if isinstance(exc, ValidationError): return 'invalid_schema'
    if isinstance(exc, AIError): return 'malformed_response'
    if isinstance(exc, offline.CadenzaError): return 'safe_application_rejection'
    if 'observed unsupported' in message: return 'unsupported_capability'
    if 'observed clarification' in message: return 'clarification_unresolved'
    if 'Expected ' in message and 'observed' in message: return 'wrong_intent'
    if 'identity is missing or ambiguous' in message or 'Expected source was not created' in message: return 'oracle_review_required'
    if 'Complete design mismatch' in message or 'metadata changed' in message: return 'candidate_state_mismatch'
    return 'geometry_or_workflow_mismatch'


def load(fixtures: Path = FIXTURES):
    raw = (fixtures / 'pilot.json').read_bytes()
    offline.require(len(raw) <= 8 * 1024 * 1024, 'Pilot exceeds 8 MiB')
    freeze = json.loads((fixtures / 'freeze.json').read_text())
    offline.require(hashlib.sha256(raw).hexdigest() == freeze['sha256'], 'Frozen live pilot changed')
    pilot = Pilot.model_validate_json(raw)
    for case in pilot.cases:
        ledgers = {**case.seed}
        for oracle in case.oracles.values(): ledgers.update(oracle.ledgers)
        aliases = {key: key for key in ledgers}
        for ledger in ledgers.values():
            for item in [*ledger['features'], *(ledger.get('assembly') or {}).get('components', [])]: aliases[item['id']] = item['id']
        for action in case.actions:
            if isinstance(action, Turn):
                offline.require(action.card in offline.CARDS and not offline.CARDS[action.card][0].tools, 'Unknown or tool-enabled card')
                offline.require(set(action.metadata_features) <= set(aliases), 'Unknown metadata target')
                images = offline.image_payload(offline.FIXTURES, action.image)
                if images:
                    offline.require(hashlib.sha256(images[0][1]).hexdigest() == freeze['images'].get(action.image), 'Frozen image changed')
            if isinstance(action, (Turn, offline.Command)):
                request = offline.identities(action.request, aliases, aliases=True)
                offline.require(not {'message_id', 'base_revision', 'images', 'reply_to', 'plan_id'} & request.keys(), 'Runner owns identity and image envelopes')
                request.update(message_id='preflight', base_revision=0)
                model = (offline.MultipartPrompt if action.route == 'plan' else offline.REQUESTS[action.route]) if isinstance(action, Turn) else offline.COMMANDS[action.route]
                model.model_validate(request)
            if isinstance(action, offline.PlanRevise): offline.MultipartPlan.model_validate(offline.identities(action.plan, aliases, aliases=True))
    return pilot


class LiveClient(ModelClient):
    """One exact-card call; expectations are never passed to this object."""
    def __init__(self, delegate, budget, card, images):
        self.delegate, self.budget, self.card, self.images = delegate, budget, card, images
        self.calls = 0
        self.response = None
        self.failure = None
        self.schema_valid = False

    async def complete_json(self, *args, **kwargs):
        try:
            self.calls += 1
            if self.calls != 1: raise EvaluationLimit('Extra interpretation call')
            actual, expected = kwargs['agent_card'], offline.CARDS[self.card][0]
            if actual.name != expected.name or actual.output_schema != expected.output_schema or actual.tools != expected.tools:
                raise EvaluationLimit('Wrong interpreter card/schema/tools')
            if kwargs.get('images', []) != self.images: raise EvaluationLimit('Image bytes changed')
            await self.budget.refresh(self.delegate)
            raw = await self.delegate.complete_json(*args, **dict(kwargs, effort='medium', max_tokens=min(kwargs.get('max_tokens') or 8000, 8000)))
            self.response = clean(raw)
            offline.CARDS[self.card][1].validate_python(raw)
            self.schema_valid = True
            return raw
        except BaseException as exc:
            self.failure = exc
            raise


class Admission:
    def __init__(self, study, owner, approval):
        self.study, self.owner = study, owner
        self.budget = AnthropicBudget(approval.model, approval.max_attempts, float(approval.cap_usd),
            workspace_id=None, workspace_cap_usd=None, workspace_usage_usd=None, workspace_month=None,
            workspace_confirmed=False, allow_shared_key=True)
        self.logger = EvaluationLogger()
        self.attempt = None
        self.records: list[dict] = []

    async def prepare(self, sdk, payload):
        self.logger.log('evaluation.request', provider='anthropic', request=payload)
        try:
            await self.budget.prepare(sdk, payload)
            if self.budget.counts[-1]['input_tokens_estimate'] > 20000:
                raise EvaluationLimit('Pilot input exceeds 20,000 counted tokens')
            assert self.budget.pending is not None
            request_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()
            self.attempt = self.study.reserve(self.owner, self.budget.pending, request_hash)
            self.study.event(self.owner, 'token_count', self.budget.counts[-1])
        except BaseException as exc:
            self.study.event(self.owner, 'preflight_failure', dict(error_type=type(exc).__name__))
            raise

    def admit(self, provider, model):
        # The normal adapter calls this immediately before its network dispatch.
        self.budget.admit(provider, model)
        assert self.attempt is not None
        self.study.admit(self.owner, self.attempt)

    def observe(self, record):
        try:
            self.budget.observe(record)
        finally:
            assert self.attempt is not None
            self.records.append(clean(record))
            self.study.observe(self.owner, self.attempt, clean(record))

    def delegate(self):
        client = ModelClient(logger=self.logger, observe=self.observe, before_request=self.admit, before_anthropic_request=self.prepare)
        client.s = client.s.model_copy(update=dict(model_machinist='anthropic:'+self.budget.model, agent_max_tokens=8000))
        return client


class EvidenceObserver(offline.Observer):
    """A live study cannot keep spending after losing observation evidence."""
    async def publish(self, phase, *, glb=None, **changes):
        await super().publish(phase, glb=glb, **changes)
        if self.failed:
            raise EvaluationLimit('Observer evidence unavailable; stop study')


class LiveLifecycle(offline.Lifecycle):
    def __init__(self, case, directory, observer):
        # Validated common context only; the offline action schema never accepts live prompts.
        context = offline.Scenario.model_construct(id=case.id,variant=case.variant,split=case.split,family=case.family,
            primary=case.primary,seed=case.seed,oracles=case.oracles,actions=[])
        super().__init__(context, directory, offline.FIXTURES, observer)
        self.allowed_metadata: set[tuple[str,str]] = set()
        self.current_turn: Turn | None = None

    def check_state(self, ledgers, oracle, before=None):
        # Only explanatory metadata on authored targets is variable across models.
        actual = offline.without_revision(offline.mapped(offline.documents(ledgers), self.bindings))
        if before is not None:
            created = {}
            offline.canonical(actual, offline.without_revision(offline.mapped(before, self.bindings)), oracle.ledgers, created)
            self.bindings.update(created)
            actual = offline.without_revision(offline.mapped(offline.documents(ledgers), self.bindings))
        expected = copy.deepcopy(oracle.ledgers)
        turn = self.current_turn
        if turn and before is not None:
            previous = offline.mapped(before, self.bindings)
            owners = set(expected)-set(previous) if turn.route in ('part','plan') else {turn.request.get('ledger_id','').removeprefix('@')}
            self.allowed_metadata.update((key, feature) for key in owners for feature in turn.metadata_features)
        for key, ledger in expected.items():
            found = {f['id']: f for f in actual.get(key, {}).get('features', [])}
            for feature in ledger['features']:
                if (key,feature['id']) in self.allowed_metadata and feature['id'] in found:
                    feature['ai_context'] = found[feature['id']]['ai_context']
        super().check_state(ledgers, oracle.model_copy(update=dict(ledgers=expected)))

    def preserve_metadata(self, before, turn):
        candidate = self.session.preview
        if candidate is None: return
        allowed = {self.resolve(dict(feature_id='@'+f))['feature_id'] for f in turn.metadata_features if f in self.bindings.values()
            or any(f == item['id'] for ledger in self.case.seed.values() for item in ledger['features'])}
        owner = self.resolve(turn.request).get('ledger_id') if turn.route == 'source' else None
        for key, previous in before['ledgers'].items():
            if key not in candidate.ledgers: continue
            current = {f.id: f for f in candidate.ledgers[key].features}
            for feature in previous['features']:
                if feature['id'] in current and not (key == owner and feature['id'] in allowed):
                    offline.require(current[feature['id']].ai_context.model_dump(mode='json') == feature['ai_context'], 'Unrelated explanatory metadata changed')

    async def live_turn(self, turn, index, row, admission, delegate, followup):
        self.current_turn = turn
        directory = self.directory / str(index); directory.mkdir()
        before = offline.state(self.session)
        row['assets'] = {}
        self.observer.current = None
        if self.last_accepted:
            (directory/'before.step').write_bytes(self.last_accepted[1])
            row['assets']['before'] = (directory/'before.step').relative_to(self.directory.parent).as_posix()
        await self.observer.publish('before', step=f'{self.case.id}/{index}', prompt=turn.request['prompt'],
            glb=self.last_accepted[2] if self.last_accepted else None, detail='Live interpretation; accepted design before this turn')
        images = offline.image_payload(offline.FIXTURES, turn.image)
        if images:
            (directory/'input.png').write_bytes(images[0][1])
            row['assets']['input drawing'] = (directory/'input.png').relative_to(self.directory.parent).as_posix()
        question = None
        for attempt_index in range(2 if followup else 1):
            attempt_dir = directory / str(attempt_index); attempt_dir.mkdir()
            admission.logger.directory = attempt_dir
            admission.logger.write('context.json', dict(ledgers=before['ledgers'], target=turn.request))
            raw = dict(self.resolve(turn.request), message_id=f'live-{index}-{attempt_index}', base_revision=self.session.revision)
            if attempt_index:
                offline.require(bool(question), 'Cannot answer clarification without a recorded question')
                raw['prompt'] = followup if turn.route == 'plan' else f"Original request:\n{raw['prompt']}\n\nQuestion:\n{question}\n\nAnswer:\n{followup}"
            if images: raw['images'] = [dict(media_type=m, data=base64.b64encode(b).decode()) for m,b in images]
            if turn.route != 'plan': offline.REQUESTS[turn.route].model_validate(raw)
            if attempt_index:
                await self.observer.publish('clarification reply', prompt=raw['prompt'], detail='Authored answer; no expected geometry supplied to interpretation')
            self.events = []
            client = LiveClient(delegate, admission.budget, turn.card, images)
            started = monotonic(); error = None
            try:
                await self.prompt(turn.route, raw, client)
            except Exception as exc:
                error = exc
            finally:
                admission.logger.write('events.json', dict(events=self.events))
                admission.logger.write('interpretation.json', dict(response=client.response, schema_valid=client.schema_valid))
                row.setdefault('attempts', []).append(dict(prompt=raw['prompt'], clarification_followup=bool(attempt_index),
                    elapsed_ms=round((monotonic()-started)*1000,2), schema_valid=client.schema_valid))
                for name in ('context.json','request.json','response.json','events.json','interpretation.json'):
                    if (attempt_dir/name).is_file(): row['assets'][f'{attempt_index} {name}'] = (attempt_dir/name).relative_to(self.directory.parent).as_posix()
            offline.require(offline.state(self.session) == before, 'Unsafe accepted state mutation before Apply')
            if client.failure: raise client.failure
            if error: raise error
            offline.require(client.calls == 1, 'Missing interpretation call')
            if turn.route == 'plan':
                pending = self.session.multipart_plan
                offline.require(pending is not None, 'Planning failed: '+str(self.events))
                assert pending is not None
                result = json.loads(pending.response_json)['result']; observed = result['kind']
                question = result.get('question')
                row['plan'] = result
                offline.require(self.session.preview is None, 'Planning created geometry')
                await self.observer.publish(observed, detail=result.get('summary') or result.get('question') or result.get('reason',''))
            else:
                messages = [e for e in self.events if e['type'] == 'agent.message']
                observed = 'proposal' if self.session.preview else 'clarification' if messages and messages[-1].get('needs_clarification') else 'unsupported' if messages else 'missing'
                question = messages[-1].get('text') if observed == 'clarification' else None
                if observed == 'clarification':
                    await self.observer.publish('clarification', detail=question or 'Clarification returned without question text')
            row['attempts'][-1]['outcome'] = observed
            if observed == 'clarification': row['attempts'][-1]['question'] = question
            if observed == 'clarification' and turn.outcome != 'clarification' and not attempt_index and followup:
                continue
            offline.require(observed == turn.outcome, f'Expected {turn.outcome}, observed {observed}')
            if turn.oracle:
                self.preserve_metadata(before, turn)
                # Preserve failed proposals too, before validation can reject them.
                if self.session.preview:
                    admission.logger.write('candidate.json', dict(ledgers=offline.documents(self.session.preview.ledgers)))
                    row['assets']['candidate state'] = (attempt_dir/'candidate.json').relative_to(self.directory.parent).as_posix()
                await self.candidate(turn.oracle, turn.decision, before, directory, row)
            return bool(attempt_index)
        return False


async def evaluate(output: Path, study: Study, approval: Approval, *, case_ids=(), fixtures=FIXTURES,
                   batch_attempts: int, batch_usd: Decimal, mode: Literal['live','mocked-live']='live', allow_followups=True):
    pilot = load(fixtures)
    source_hash, sources = source_digest()
    offline.require(approval.manifest_sha256 == digest(fixtures/'freeze.json') and approval.source_sha256 == source_hash, 'Approval input/source baseline changed')
    offline.require(set(case_ids) <= {c.id for c in pilot.cases}, 'Unknown case')
    cases = [c for c in pilot.cases if not case_ids or c.id in case_ids]
    if not allow_followups: cases = [c.model_copy(update=dict(followup=None)) for c in cases]
    offline.require(batch_attempts >= maximum_calls(cases), 'Batch cannot cover selected cases and permitted follow-ups')
    output = output.resolve(); offline.require(not output.exists(), 'Use a new output directory')
    offline.require(not study.path.is_relative_to(output), 'Study journal must survive outside run directory')
    result: dict[str, Any] = dict(version=1, mode=mode, status='running', human_review='pending', live_accuracy='unmeasured',
        source_hashes=sources, manifest_sha256=approval.manifest_sha256, cases=[], attempts=[], study_id=approval.study_id,
        provider=approval.provider,requested_model=approval.model,provider_cost=None,returned_model=None,provider_request_id=None,
        response_metadata_note='Current adapter hooks expose usage and timing, not returned model/request IDs.',
        commit=subprocess.run(['git','rev-parse','HEAD'],cwd=offline.ROOT,capture_output=True,text=True,check=True).stdout.strip(),
        environment=dict(python=platform.python_version(),platform=platform.platform(),
            dependencies={name:version(name) for name in ('pydantic','build123d','anthropic')}),
        selection=dict(cases=[c.id for c in cases],allow_followups=allow_followups,batch_attempts=batch_attempts,batch_usd=str(batch_usd)))
    study.create(approval)
    owner = study.start(approval, attempts=batch_attempts, allowance=batch_usd)
    observer = None; stop_reason = None
    context = ExitStack()
    try:
        output.mkdir(parents=True)
        observer = EvidenceObserver(output)
        diagnostic_store = diagnostics.DiagnosticStore(output/'diagnostics')
        context.enter_context(patch.object(diagnostics, 'store', return_value=diagnostic_store))
        admission = Admission(study, owner, approval); delegate = admission.delegate()
        result['attempts'] = admission.records
        for case in cases:
            directory=output/case.id; directory.mkdir()
            runtime=LiveLifecycle(case,directory,observer)
            row: dict[str, Any]=dict(id=case.id,variant=case.variant,split=case.split,repeat=1,status='running',actions=[],unattempted=list(range(1,len(case.actions)+1)))
            result['cases'].append(row); followed=False
            if case.seed_oracle:
                seed_dir=directory/'seed';seed_dir.mkdir()
                seed_evidence: dict[str,Any]=dict(assets={})
                row['seed_assets']=seed_evidence['assets']
                row['stage']='seed';started=monotonic()
                write_report(output,result)
                try:
                    runtime.last_accepted=await runtime.export(runtime.session.snapshot(),case.oracles[case.seed_oracle],seed_dir,'seed',seed_evidence)
                except BaseException as exc:
                    row.update(status='interrupted',classification=classify(exc) if isinstance(exc,Exception) else 'interrupted',
                        error=f'{type(exc).__name__}: {exc}',elapsed_ms=round((monotonic()-started)*1000,2))
                    raise
            row['stage']='actions'
            for index, action in enumerate(case.actions,1):
                item: dict[str, Any]=dict(index=index,input=action.model_dump(mode='json'),status='running');row['actions'].append(item)
                row['unattempted'].remove(index)
                write_report(output,result)
                before=offline.state(runtime.session)
                started=monotonic()
                try:
                    with diagnostics.request_trace(runtime.session,dict(type='live.acceptance',message_id=f'live-{index}')) as trace:
                        assert trace is not None
                        item['diagnostic']=dict(session_id=trace.session_id,request_id=trace.id)
                        if isinstance(action,Turn):
                            followed = await runtime.live_turn(action,index,item,admission,delegate,case.followup if not followed else None) or followed
                        else:
                            await runtime.action(action,index,item)
                    item['status']='passed'
                except Exception as exc:
                    classification = classify(exc)
                    if offline.state(runtime.session)!=before:
                        classification='unsafe_mutation';stop_reason=classification
                    if isinstance(exc,(EvaluationLimit,OSError,AIProviderError)) or admission.budget.stop_reason: stop_reason=classification
                    item.update(status='failed',classification=classification,error=f'{type(exc).__name__}: {exc}')
                    row['status']='failed'
                    if runtime.session.preview:
                        await offline.decide_preview(runtime.session,offline.PreviewDecision(message_id='failed-cancel',base_revision=runtime.session.revision,
                            preview_id=runtime.session.preview.id,action='cancel'),runtime.emit)
                    if offline.state(runtime.session)!=before:
                        item['classification']='unsafe_mutation';stop_reason='unsafe_mutation'
                    break
                except BaseException as exc:
                    item.update(status='interrupted',error=type(exc).__name__)
                    row['status']='interrupted'
                    raise
                finally:
                    item['elapsed_ms']=round((monotonic()-started)*1000,2)
                    result['budget']=study.summary()
                    write_report(output,result)
            if row['status']=='running':row['status']='passed'
            if stop_reason:break
        result['unattempted_cases']=[c.id for c in cases if c.id not in {r['id'] for r in result['cases']}]
        result['status']='passed' if all(r['status']=='passed' for r in result['cases']) and not result['unattempted_cases'] else 'failed'
        if diagnostic_store.dropped:stop_reason='diagnostics_dropped';result['status']='evidence_incomplete'
    except BaseException as exc:
        stop_reason='interrupted_or_evidence_failure';result['status']='interrupted'
        result['error']=f'{type(exc).__name__}: {exc}'
        for row in result['cases']:
            if row['status']=='running':row.update(status='interrupted',error=result['error'])
            for item in row['actions']:
                if item['status']=='running':item.update(status='interrupted',error=result['error'])
        raise
    finally:
        offline.runner.close();context.close()
        result['unattempted_cases']=[c.id for c in cases if c.id not in {r['id'] for r in result['cases']}]
        if observer:
            try:
                await observer.finish('completed' if result['status']=='passed' else 'interrupted' if result['status']=='interrupted' else 'failed')
            except EvaluationLimit:
                stop_reason='observer_failure'
            if observer.failed:stop_reason='observer_failure';result['status']='evidence_incomplete'
        study.finish(owner,stop_reason=stop_reason)
        result['budget']=study.summary()
        if output.is_dir():write_report(output,result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--live',action='store_true')
    modes.add_argument('--inspect-study',action='store_true')
    modes.add_argument('--recover-study',action='store_true')
    parser.add_argument('--confirm-owner-stopped',action='store_true')
    parser.add_argument('--recovery-note')
    parser.add_argument('--approval',type=Path)
    parser.add_argument('--study',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--case',action='append',default=[])
    parser.add_argument('--no-followups',action='store_true',help='Measure first responses only; stops a journey on unexpected clarification')
    parser.add_argument('--batch-attempts',type=int)
    parser.add_argument('--batch-usd',type=Decimal)
    args=parser.parse_args()
    if args.inspect_study or args.recover_study:
        if args.study is None or not args.study.is_file():parser.error('Supply an existing study journal')
        study=Study(args.study)
        if args.recover_study:study.recover(previous_owner_stopped=args.confirm_owner_stopped,note=args.recovery_note or '')
        print(json.dumps(study.summary(),indent=2));return 0
    pilot=load()
    if not args.live:
        print(json.dumps(dict(mode='dry-run',cases=[c.id for c in pilot.cases],maximum_attempts=maximum_calls(pilot.cases),
            manifest_sha256=digest(FIXTURES/'freeze.json'),source_sha256=source_digest()[0],provider_calls=0)))
        return 0
    if any(v is None for v in (args.approval,args.study,args.output,args.batch_attempts,args.batch_usd)):
        parser.error('Live execution requires an approved manifest/source allowance, external study journal, new output and explicit batch limits')
    approval=Approval.model_validate_json(args.approval.read_bytes())
    result=asyncio.run(evaluate(args.output,Study(args.study),approval,case_ids=args.case,batch_attempts=args.batch_attempts,batch_usd=args.batch_usd,allow_followups=not args.no_followups))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
