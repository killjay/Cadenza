"""Offline admission, strict oracles and failure evidence; no provider/network."""
import asyncio
import copy
import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from cadenza_backend.evaluation import three_d_acceptance as acceptance
from cadenza_backend.evaluation.evaluation_observer import Observer


@pytest.fixture
def corpus():
    return acceptance.load()


def test_frozen_manifest_is_bounded_and_has_each_family(corpus):
    assert len(corpus.cases) == 15
    assert len([c for c in corpus.cases if c.split == "holdout"]) == 5
    for family in ("plate", "revolve", "enclosure", "fixture", "drivetrain"):
        cases = [c for c in corpus.cases if c.family == family]
        assert len(cases) == 3
        for case in cases:
            assert 1 <= len(case.actions) <= 24
            kinds = {a.kind for a in case.actions}
            assert {"command", "prompt", "undo", "redo", "save_reopen"} <= kinds


@pytest.mark.parametrize("change", ["unknown_kind", "extra", "no_oracle", "nan", "too_many"])
def test_manifest_rejects_unbounded_or_incomplete_inputs(corpus, change):
    raw = corpus.model_dump(mode="json")
    first = raw["cases"][0]
    if change == "unknown_kind": first["actions"][0]["kind"] = "python"
    if change == "extra": first["actions"][0]["provider"] = "anthropic"
    if change == "no_oracle": next(a for a in first["actions"] if a.get("outcome") == "proposal")["oracle"] = None
    if change == "nan": first["oracles"]["created"]["geometry"]["volume"] = [float("nan"), 1]
    if change == "too_many": first["actions"] *= 4
    with pytest.raises(ValidationError):
        acceptance.Corpus.model_validate(raw)


def measured(oracle) -> dict[str, Any]:
    return dict(valid=True, solids=oracle.solids, minimum=oracle.minimum, maximum=oracle.maximum,
        volume=sum(oracle.volume)/2, material=[p.inside for p in oracle.material],
        per_solid=[dict(minimum=s.minimum, maximum=s.maximum, volume=sum(s.volume)/2) for s in oracle.per_solid],
        cylinders=[dict(radius=c.radius, axis=c.axis, origin=c.center, minimum=c.minimum,
            maximum=c.maximum, inward=c.inward) for c in oracle.cylinders])


@pytest.mark.parametrize("corruption", ["count", "hole_centre", "wall", "extra_bore", "invalid"])
def test_independent_measurements_detect_wrong_geometry(corpus, corruption):
    oracle = corpus.cases[0].oracles["created"].geometry
    data = copy.deepcopy(measured(oracle))
    acceptance.check_measurement(data, oracle)
    if corruption == "count": data["solids"] += 1
    if corruption == "hole_centre": data["cylinders"][0]["origin"][0] += 2
    if corruption == "wall": data["material"][-1] = not data["material"][-1]
    if corruption == "extra_bore": data["cylinders"].append(copy.deepcopy(data["cylinders"][0]))
    if corruption == "invalid": data["valid"] = False
    with pytest.raises(AssertionError):
        acceptance.check_measurement(data, oracle)


@pytest.mark.parametrize("corruption", ["identity", "extra_source", "unrelated_dimension"])
def test_complete_state_oracle_detects_unrelated_changes(corpus, tmp_path, corruption):
    case = next(c for c in corpus.cases if c.id == "FX01")
    runtime = acceptance.Lifecycle(case, tmp_path / "case", acceptance.FIXTURES, Observer(tmp_path / "run"))
    oracle = case.oracles["final"]
    ledgers = {k: acceptance.Ledger.model_validate(v) for k, v in oracle.ledgers.items()}
    runtime.check_state(ledgers, oracle)
    if corruption == "identity":
        assembly=ledgers["root"].assembly
        assert assembly is not None
        assembly.components[1].sub_assembly_id = "spacer"
    if corruption == "extra_source": ledgers["unexpected"] = ledgers["base"].model_copy(update=dict(project_id="unexpected"))
    if corruption == "unrelated_dimension":
        feature=ledgers["base"].features[0]
        assert feature.kind == "box"
        feature.parameters.width += 1
    with pytest.raises(AssertionError):
        runtime.check_state(ledgers, oracle)


def test_fixture_client_does_not_construct_sdk_and_checks_card_images(monkeypatch):
    monkeypatch.setattr(acceptance.ModelClient, "__init__", lambda *_a, **_k: pytest.fail("SDK initialization"))
    response = dict(kind="clarification", question="Which diameter?")
    async def run():
        client = acceptance.FixtureClient("Feature editor", response, [("image/png", b"fixture")])
        kwargs = dict(agent_card=acceptance.design_intents.CARD, images=[("image/png", b"fixture")], user="prompt only")
        assert await client.complete_json(**kwargs) == response
        assert client.context == "prompt only"
        with pytest.raises(AssertionError, match="extra"):
            await client.complete_json(**kwargs)
        wrong = acceptance.FixtureClient("Feature editor", response, [])
        with pytest.raises(AssertionError, match="image"):
            await wrong.complete_json(**kwargs)
        wrong = acceptance.FixtureClient("Hollow editor", response, [])
        with pytest.raises(AssertionError, match="card"):
            await wrong.complete_json(agent_card=acceptance.design_intents.CARD, user="prompt")
    asyncio.run(run())


def test_alias_resolution_cannot_rewrite_prompt_or_unknown_alias():
    raw = dict(prompt="@plate", ledger_id="@plate", edge=dict(stock_feature_id="@stock"))
    result = acceptance.identities(raw, {"plate": "actual", "stock": "feat_actual"}, aliases=True)
    assert result == dict(prompt="@plate", ledger_id="actual", edge=dict(stock_feature_id="feat_actual"))
    with pytest.raises(AssertionError, match="Unknown identity"):
        acceptance.identities(dict(ledger_id="@missing"), {}, aliases=True)


def test_owned_task_is_awaited_without_external_lock(corpus, tmp_path):
    async def run():
        runtime = acceptance.Lifecycle(corpus.cases[0], tmp_path / "case", acceptance.FIXTURES, Observer(tmp_path / "run"))
        async def task():
            async with runtime.session.lock:
                return True
        owned = asyncio.create_task(task())
        runtime.session.multipart_run = cast(Any, SimpleNamespace(task=owned))
        await asyncio.wait_for(runtime.wait_owned(), .5)
        assert owned.result()
    asyncio.run(run())


def test_first_failure_and_repeats_are_retained(corpus, tmp_path, monkeypatch):
    monkeypatch.setattr(acceptance, "load", lambda _: corpus)
    calls = []
    async def action(self, action, index, row):
        calls.append(index)
        if len(calls) == 1: raise AssertionError("original failure")
    monkeypatch.setattr(acceptance.Lifecycle, "action", action)
    result = asyncio.run(acceptance.evaluate(tmp_path / "run", case_ids=["PL01"], repeats=2))
    assert result["status"] == "failed"
    assert [r["status"] for r in result["cases"]] == ["failed", "passed"]
    assert "original failure" in result["cases"][0]["actions"][0]["error"]
    with pytest.raises(FileExistsError):
        asyncio.run(acceptance.evaluate(tmp_path / "run", case_ids=["PL01"]))


def test_interruption_writes_partial_report(corpus, tmp_path, monkeypatch):
    monkeypatch.setattr(acceptance, "load", lambda _: corpus)
    async def action(*_): raise asyncio.CancelledError()
    monkeypatch.setattr(acceptance.Lifecycle, "action", action)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(acceptance.evaluate(tmp_path / "run", case_ids=["PL01"]))
    result = json.loads((tmp_path / "run/results.json").read_text())
    assert result["status"] == "interrupted" and (tmp_path / "run/report.html").is_file()


def test_revised_plan_rejects_old_token_and_wrong_revision_without_geometry(corpus, tmp_path):
    case = next(c for c in corpus.cases if c.id == "DT01")
    directory = tmp_path / "run" / "case"
    directory.mkdir(parents=True)
    runtime = acceptance.Lifecycle(case, directory, acceptance.FIXTURES, Observer(tmp_path / "run"))
    async def run():
        before = acceptance.state(runtime.session)
        await runtime.action(case.actions[0], 1, {})
        await runtime.action(case.actions[1], 2, {})
        assert runtime.session.multipart_plan is not None
        old = runtime.session.multipart_plan.plan_id
        await runtime.action(case.actions[2], 3, {})
        assert runtime.session.multipart_plan is not None
        current = runtime.session.multipart_plan.plan_id
        assert old != current
        for token, revision, code in [(old, 0, "BAD_MESSAGE"), (current, 1, "REVISION_CONFLICT")]:
            request = acceptance.MultipartPlanDecision(message_id="stale", primary_ledger_id="root",
                base_revision=revision, plan_id=token, action="generate")
            with pytest.raises(acceptance.CadenzaError) as error:
                await acceptance.multipart_plans.decide(runtime.session, request, runtime.emit, runtime.owner)
            assert error.value.code.value == code
            assert runtime.session.preview is None and runtime.session.multipart_run is None
            assert acceptance.state(runtime.session) == before
    asyncio.run(run())


def test_frozen_inputs_reject_silent_changes(tmp_path):
    import shutil
    shutil.copytree(acceptance.FIXTURES, tmp_path / "inputs")
    path = tmp_path / "inputs/corpus.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(AssertionError, match="Frozen corpus"):
        acceptance.load(tmp_path / "inputs")


def test_invalid_revolve_profile_fails_contract_admission():
    # Crossed radial profile: a schema rejection must never become a generated model.
    with pytest.raises(ValidationError):
        acceptance.DesignCommand.model_validate(dict(message_id="invalid", base_revision=0, ledger_id="source", scope="source",
            operations=[dict(op="update_revolve", feature_id="feat_profile", angle=360,
                vertices=[[2,0],[8,10],[8,0],[2,10]])]))


@pytest.mark.parametrize("corruption", ["volume", "bounds", "axis"])
def test_invalid_measurement_expectations_fail_before_execution(corpus, corruption):
    raw=corpus.cases[0].oracles["created"].geometry.model_dump(mode="json")
    if corruption=="volume":raw["volume"]=[10.,1.]
    if corruption=="bounds":raw["minimum"][0]=raw["maximum"][0]+1
    if corruption=="axis":raw["cylinders"][0]["axis"]=[0.,0.,0.]
    with pytest.raises(ValidationError):acceptance.Measurement.model_validate(raw)


def test_oversized_enclosure_finish_preserves_accepted_state(corpus):
    case=next(c for c in corpus.cases if c.id=="EN01")
    final=case.oracles["final"]
    session=acceptance.Session(primary_ledger_id=case.primary,
        stores={k:acceptance.LedgerStore(acceptance.Ledger.model_validate(v)) for k,v in final.ledgers.items()})
    before=acceptance.state(session)
    request=acceptance.DesignCommand.model_validate(dict(message_id="oversized",base_revision=session.revision,
        ledger_id="housing",scope="source",operations=[dict(op="update_chamfer",feature_id="feat_rim",width=100)]))
    async def emit(_):pass
    try:
        with pytest.raises(acceptance.CadenzaError, match="positive top land"):
            asyncio.run(acceptance.handle_design_command(session,request,emit))
        assert acceptance.state(session)==before and session.preview is None
    finally:
        acceptance.runner.close()


def test_per_solid_oracle_detects_swapped_assembly_placement(corpus):
    expected = next(c for c in corpus.cases if c.id == "FX01").oracles["final"].geometry
    actual = measured(expected)
    acceptance.check_measurement(actual, expected)
    actual["per_solid"][-1]["minimum"] = [0.,0.,0.]
    with pytest.raises(AssertionError, match="Per-solid"):
        acceptance.check_measurement(actual, expected)


@pytest.mark.parametrize("decision", ["apply", "cancel"])
def test_observer_records_actual_preview_decision(corpus, tmp_path, monkeypatch, decision):
    directory=tmp_path / "run" / "case"
    step=directory / "1";step.mkdir(parents=True)
    observer=Observer(tmp_path / "run")
    runtime=acceptance.Lifecycle(corpus.cases[0],directory,acceptance.FIXTURES,observer)
    before=acceptance.state(runtime.session)
    candidate=SimpleNamespace(id="pending",ledgers=runtime.session.stage({}))
    runtime.session.preview=cast(Any,candidate)
    monkeypatch.setattr(runtime,"check_state",lambda *_:None)
    async def export(*_):
        await observer.publish("candidate",glb=b"candidate")
        return "root",b"step",b"candidate"
    async def decide(session,request,emit):
        if request.action=="apply":session.commit(candidate.ledgers)
        else:session.preview=None
    monkeypatch.setattr(runtime,"export",export)
    monkeypatch.setattr(acceptance,"decide_preview",decide)
    async def run():
        await observer.publish("before",glb=b"original")
        await runtime.candidate("created",decision,before,step,dict(assets={}))
    asyncio.run(run())
    checkpoint=observer.current
    assert checkpoint is not None and checkpoint.accepted is not None
    assert checkpoint.phase==decision
    assert (observer.directory/checkpoint.accepted).read_bytes()==(b"candidate" if decision=="apply" else b"original")
