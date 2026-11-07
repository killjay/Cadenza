"""Offline reviewed planning: model outputs are fixtures, never live accuracy evidence."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from cadenza_backend import multipart_plans as plans, multipart_commands as commands
from cadenza_backend.agents import multipart_intents as intents
from cadenza_backend.agents.model_client import AIError, AIProviderError, AIRefused, AINotConfigured
from cadenza_backend.session import Session
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.messages import MultipartPrompt, PreviewDecision
from cadenza_contracts.multipart_commands import MultipartPlanDecision, MultipartPlanResponse, MultipartPlanReady
from .test_multipart_creation import fixture_request, discard


def request(session, **changes):
    return MultipartPrompt.model_validate(dict(message_id="ask", primary_ledger_id=session.primary_ledger_id,
        base_revision=session.revision, mode="initialize", prompt="Create the specified TestFixture") | changes)


def proposal(session) -> dict[str, Any]:
    return dict(kind="proposal", description="Three parts, four placed instances; the spacers share one source.",
        plan=fixture_request(session).model_dump(mode="json", include={"target", "sources", "instances"}), assumptions=[])


def client(result):
    return SimpleNamespace(complete_json=AsyncMock(return_value=result))


async def interpret(session, output, owner, *, req=None, emit=discard):
    provider = client(output)
    run = plans.start_planning(session, req or request(session), emit, owner, client=provider)
    assert run.task
    await run.task
    return provider


def decision(session, action="generate", **changes):
    assert session.multipart_plan
    return MultipartPlanDecision.model_validate(dict(message_id="decide", primary_ledger_id=session.primary_ledger_id,
        base_revision=session.revision, plan_id=session.multipart_plan.plan_id, action=action) | changes)


def test_review_has_no_build_and_stores_exact_immutable_plan(monkeypatch):
    async def scenario():
        session = Session(); before = session.snapshot(); owner = object(); frames = []
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        raw = proposal(session)
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, raw, owner, emit=emit)
        assert session.multipart_plan and session.multipart_run is None
        response = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json)
        assert isinstance(response.result, MultipartPlanReady)
        assert response.result.plan.model_dump(mode="json") == raw["plan"]
        raw["plan"]["instances"].clear()
        frames[1].result.plan.instances.clear()
        stored = MultipartPlanResponse.model_validate_json(session.multipart_plan.response_json).result
        assert isinstance(stored, MultipartPlanReady) and len(stored.plan.instances) == 4
        build.assert_not_called(); provider.complete_json.assert_awaited_once()
        assert session.snapshot() == before and not session.history and not session.redo and session.preview is None
        with pytest.raises(CadenzaError): commands.start_run(session, fixture_request(session), discard, owner)
        await plans.decide(session, decision(session, "discard"), discard, owner)
        assert session.multipart_plan is None and session.snapshot() == before
    asyncio.run(scenario())


def test_clarification_binding_budget_and_no_hidden_approval(monkeypatch):
    async def scenario():
        session = Session(); owner = object(); before = session.snapshot()
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        question = dict(kind="clarification", question="What is the spacer height in millimetres?")
        for turn in range(4):
            reply = session.multipart_plan.plan_id if session.multipart_plan else None
            await interpret(session, question, owner, req=request(session, message_id=f"q{turn}", reply_to=reply))
            assert session.multipart_plan and session.multipart_plan.attempts == turn + 1
            with pytest.raises(CadenzaError): await plans.decide(session, decision(session), discard, owner)
        provider = client(proposal(session))
        assert session.multipart_plan
        with pytest.raises(CadenzaError):
            plans.start_planning(session, request(session, reply_to=session.multipart_plan.plan_id), discard, owner, client=provider)
        provider.complete_json.assert_not_called(); build.assert_not_called()
        assert session.snapshot() == before
        await plans.decide(session, decision(session, "discard"), discard, owner)
        await interpret(session, question, owner)
        assert session.multipart_plan
        provider = await interpret(session, proposal(session), owner,
            req=request(session, message_id="answer", prompt="30 mm", reply_to=session.multipart_plan.plan_id))
        conversation = json.loads(provider.complete_json.call_args.kwargs["user"])["conversation"]
        assert [x["content"] for x in conversation] == [request(session).prompt, question["question"], "30 mm"]
        assert session.multipart_plan and session.preview is None
        with pytest.raises(CadenzaError):
            plans.start_planning(session, request(session, prompt="yes", reply_to=session.multipart_plan.plan_id), discard, owner, client=provider)
    asyncio.run(scenario())


@pytest.mark.parametrize("defect", ["mode", "unknown_source", "no_placement", "hole_mode", "extra", "radius", "empty", "too_many", "wrong_target"])
def test_invalid_model_plan_cannot_publish_or_build(monkeypatch, defect):
    async def scenario():
        session = Session(); before = session.snapshot(); raw = proposal(session); frames = []
        if defect == "mode": raw["plan"]["target"] = dict(mode="add_group", name="Group", instance_name="Group", placement=dict(origin=[0,0,0], rotation_deg=[0,0,0]))
        elif defect == "unknown_source": raw["plan"]["instances"].append(dict(key="instance_missing", name="Missing", source=dict(kind="existing", ledger_id="fake"), placement=dict(origin=[300,0,0], rotation_deg=[0,0,0])))
        elif defect == "no_placement": del raw["plan"]["sources"][0]["steps"][0]["feature"]["placement"]
        elif defect == "hole_mode": del raw["plan"]["sources"][1]["steps"][1]["feature"]["parameters"]["through"]
        elif defect == "extra": raw["base_revision"] = 99
        elif defect == "radius": raw["plan"]["sources"][0]["steps"][0]["feature"]["parameters"]["radius"] = 1
        elif defect == "empty": raw["plan"]["sources"] = []
        elif defect == "too_many": raw["plan"]["sources"] *= 3
        else: raw["plan"]["sources"][0]["steps"].append(dict(op="create_step", local_id="local_row", feature=dict(op="add_linear_pattern", name="Row", target_local_id="local_missing", count=3, spacing=10, direction="+x")))
        build = AsyncMock(); monkeypatch.setattr(commands, "build_design", build)
        async def emit(frame): frames.append(frame)
        provider = await interpret(session, raw, object(), emit=emit)
        assert any(getattr(f, "code", None) == ErrorCode.AGENT_INVALID_OUTPUT for f in frames)
        assert session.multipart_plan is None and session.snapshot() == before and session.preview is None
        build.assert_not_called(); provider.complete_json.assert_awaited_once()
    asyncio.run(scenario())


@pytest.mark.parametrize("failure,code", [(AIError("private"), ErrorCode.AGENT_INVALID_OUTPUT),
    (AIProviderError("Safe failure"), ErrorCode.AGENT_UNAVAILABLE), (AIRefused("private"), ErrorCode.AGENT_REFUSED),
    (AINotConfigured("secret"), ErrorCode.AGENT_UNAVAILABLE), (asyncio.TimeoutError(), ErrorCode.AGENT_TIMEOUT)])
def test_provider_failures_retain_question_without_accepting_answer(failure, code):
    async def scenario():
        session = Session(); owner = object(); frames = []
        await interpret(session, dict(kind="clarification", question="What height?"), owner)
        assert session.multipart_plan
        previous = session.multipart_plan
        provider = SimpleNamespace(complete_json=AsyncMock(side_effect=failure))
        async def emit(frame): frames.append(frame)
        run = plans.start_planning(session, request(session, reply_to=previous.plan_id, prompt="30 mm"), emit, owner, client=provider)
        assert run.task; await run.task
        assert session.multipart_plan and session.multipart_plan.plan_id == previous.plan_id
        assert session.multipart_plan.turns == previous.turns and session.multipart_plan.attempts == 2
        assert any(getattr(f,"code",None) == code for f in frames)
        assert "private" not in str(frames) and "secret" not in str(frames)
        provider.complete_json.assert_awaited_once()
    asyncio.run(scenario())


@pytest.mark.parametrize("defect", ["stale", "primary", "draft", "reply", "mode", "context", "provider", "vision"])
def test_admission_makes_no_provider_or_geometry_call(monkeypatch, defect):
    session = Session(); req = request(session); provider = client({})
    if defect == "stale": req.base_revision = 99
    elif defect == "primary": req.primary_ledger_id = "wrong"
    elif defect == "draft": monkeypatch.setattr(session, "draft", object())
    elif defect == "reply": req.reply_to = "old"
    elif defect == "mode": req.mode = "add_group"
    elif defect == "context": monkeypatch.setattr(intents, "MAX_PLAN_CONTEXT_BYTES", 1)
    else:
        monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=defect=="vision", vision_available=False))
        if defect == "vision": req = request(session, images=[dict(media_type="image/png", data="aGVsbG8=")])
    with pytest.raises(CadenzaError): plans.start_planning(session, req, discard, object(), client=None if defect in ("provider", "vision") else provider)
    provider.complete_json.assert_not_called()
    assert session.multipart_plan is None and session.multipart_run is None


@pytest.mark.parametrize("defect", ["owner", "id", "snapshot", "revision", "preview", "primary"])
def test_confirmation_rechecks_entire_base(monkeypatch, defect):
    async def scenario():
        session = Session(); owner = object(); await interpret(session, proposal(session), owner)
        req = decision(session)
        if defect == "owner": owner = object()
        elif defect == "id": req.plan_id = "fake"
        elif defect == "snapshot": session.store.ledger.metadata.name = "Changed without revision"
        elif defect == "revision": req.base_revision = 99
        elif defect == "primary": session.primary_ledger_id = "different_primary"
        else: monkeypatch.setattr(commands, "pending", lambda _: object())
        with pytest.raises(CadenzaError): await plans.decide(session, req, discard, owner)
        assert session.multipart_run is None
        if defect != "primary": assert session.revision == 0
        if defect in ("snapshot", "primary"): assert session.multipart_plan is None
    asyncio.run(scenario())


def test_generation_is_reserved_once_and_has_no_second_inference(monkeypatch):
    async def scenario():
        session = Session(); owner = object(); entered = asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands, "build_design", build)
        provider = await interpret(session, proposal(session), owner)
        req = decision(session); await plans.decide(session, req, discard, owner)
        assert session.multipart_plan is None and session.multipart_run
        with pytest.raises(CadenzaError): await plans.decide(session, req, discard, owner)
        await asyncio.wait_for(entered.wait(), 3)
        await commands.stop_run(session, owner=owner)
        provider.complete_json.assert_awaited_once()
        assert session.preview is None and not session.history and session.multipart_run is None
    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["cancel", "deadline", "send", "stale"])
def test_planning_lifecycle_releases_ownership(monkeypatch, failure):
    async def scenario():
        session=Session(); owner=object(); entered=asyncio.Event(); frames=[]
        original=session.snapshot()
        async def complete(**kwargs):
            entered.set()
            if failure in ("cancel", "deadline"): await asyncio.Event().wait()
            if failure=="stale": session.store.ledger.metadata.name="Other accepted change"
            return proposal(session)
        provider=SimpleNamespace(complete_json=complete)
        async def emit(frame):
            frames.append(frame)
            if failure=="send" and frame.type=="design.multipart.plan": raise ConnectionError("closed")
        if failure=="deadline": monkeypatch.setattr(plans,"PLAN_TIMEOUT_S",.05)
        run=plans.start_planning(session,request(session),emit,owner,client=provider)
        await entered.wait()
        if failure=="cancel": await commands.stop_run(session,owner=owner)
        else:
            assert run.task; await run.task
        assert session.multipart_plan is None and session.multipart_run is None and not session.lock.locked()
        assert session.preview is None and not session.history
        if failure!="stale": assert session.snapshot()==original
        if failure=="deadline": assert any(getattr(f,"code",None)==ErrorCode.AGENT_TIMEOUT for f in frames)
        if failure=="stale": assert any(getattr(f,"code",None)==ErrorCode.REVISION_CONFLICT for f in frames)
    asyncio.run(scenario())


def test_old_owner_cleanup_preserves_new_plan_and_run(monkeypatch):
    async def scenario():
        session=Session(); old,new=object(),object()
        await interpret(session,proposal(session),new)
        saved=session.multipart_plan
        plans.clear_pending(session,owner=old)
        assert session.multipart_plan is saved
        entered=asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands,"build_design",build)
        await plans.decide(session,decision(session),discard,new)
        await entered.wait()
        assert not await commands.stop_run(session,owner=old,request_id="decide")
        assert session.multipart_run
        await commands.stop_run(session,owner=new)
    asyncio.run(scenario())


def test_cancel_at_ready_delivery_clears_only_published_plan():
    async def scenario():
        session=Session(); owner=object(); ready=asyncio.Event()
        async def emit(frame):
            if frame.type=="design.multipart.plan":
                ready.set(); await asyncio.Event().wait()
        run=plans.start_planning(session,request(session),emit,owner,client=client(proposal(session)))
        await ready.wait(); assert session.multipart_plan
        await commands.stop_run(session,owner=owner)
        assert session.multipart_plan is None and session.multipart_run is None and session.preview is None
    asyncio.run(scenario())


def test_plan_trace_spans_work_and_links_confirmation(tmp_path,monkeypatch):
    from cadenza_backend import diagnostics
    store=diagnostics.DiagnosticStore(tmp_path/"diagnostics")
    monkeypatch.setattr(diagnostics,"store",lambda:store)
    async def scenario():
        session=Session(); owner=object(); entered=asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        monkeypatch.setattr(commands,"build_design",build)
        await interpret(session,proposal(session),owner)
        assert session.multipart_plan
        plan_id=session.multipart_plan.plan_id
        req=decision(session)
        with diagnostics.request_trace(session,req.model_dump(mode="json")):
            await plans.decide(session,req,discard,owner)
        await entered.wait(); await commands.stop_run(session,owner=owner)
        rows,_=store.read(session.id)
        assert not store.active
        assert {"multipart.plan_result","multipart.plan_confirmed","multipart.approved_plan","request.end"} <= {r["event"] for r in rows}
        assert [r["data"]["plan_id"] for r in rows if r["event"]=="multipart.approved_plan"]==[plan_id]
        assert all(not r["data"]["committed"] for r in rows if r["event"]=="request.end")
        planning=[r for r in rows if r["message_id"]=="ask"]
        assert planning[0]["event"]=="request.begin" and planning[-1]["event"]=="request.end"
    asyncio.run(scenario())


def test_accepted_source_inventory_and_group_mode_preflight():
    async def scenario():
        session=Session(); session.commit(commands.compile_multipart(session,fixture_request(session)).ledgers)
        before=session.snapshot(); raw=proposal(session)
        group=fixture_request(session,group=True)
        for source in group.sources: source.name+=" new"
        raw["plan"]=group.model_dump(mode="json",include={"target","sources","instances"})
        existing=next(lid for lid,l in before.items() if l.metadata.name=="Spacer")
        raw["plan"]["instances"].append(dict(key="instance_reused",name="Reused spacer",
            source=dict(kind="existing",ledger_id=existing),placement=dict(origin=[0,100,0],rotation_deg=[0,0,0])))
        provider=await interpret(session,raw,object(),req=request(session,mode="add_group"))
        assert session.multipart_plan and session.snapshot()==before
        sent=json.loads(provider.complete_json.call_args.kwargs["user"])
        assert {s["ledger_id"] for s in sent["sources"]}==set(before)-{session.primary_ledger_id}
        assert sent["mode"]=="add_group"
    asyncio.run(scenario())


def test_reference_images_survive_clarification_without_replacement():
    async def scenario():
        session=Session(); owner=object()
        first=await interpret(session,dict(kind="clarification",question="What scale?"),owner,
            req=request(session,images=[dict(media_type="image/png",data="aGVsbG8=")]))
        assert session.multipart_plan
        second=await interpret(session,proposal(session),owner,
            req=request(session,prompt="Use the explicit dimensions in millimetres",reply_to=session.multipart_plan.plan_id))
        assert first.complete_json.call_args.kwargs["images"]==second.complete_json.call_args.kwargs["images"]==[("image/png",b"hello")]
    asyncio.run(scenario())


def test_full_source_capacity_is_rejected_before_inference():
    from cadenza_backend.ledger_store import LedgerStore
    session=Session(); provider=client({})
    for i in range(32):
        source=LedgerStore.new(f"Source {i}")
        session.stores[source.ledger.project_id]=source
    with pytest.raises(CadenzaError): plans.start_planning(session,request(session),discard,object(),client=provider)
    provider.complete_json.assert_not_called()


@pytest.mark.parametrize("failure", ["truncated", "http429", "http500", "invalid", "unexpected_tool"])
def test_real_compatible_transport_attempt_is_bounded(monkeypatch,failure):
    import httpx
    from .test_model_client_usage import client as model_client, install_http
    attempts=[]
    def respond(request):
        attempts.append(request)
        if failure.startswith("http"): return httpx.Response(int(failure[4:]),text="failure")
        if failure=="unexpected_tool":
            return httpx.Response(200,json={"choices":[{"message":{"content":None,"tool_calls":[
                {"id":"call","type":"function","function":{"name":"invented_tool","arguments":"{}"}}]}}]})
        output={"kind":"unsupported","reason":"Motion is unsupported"}
        return httpx.Response(200,json={"choices":[{"finish_reason":"length" if failure=="truncated" else "stop",
            "message":{"content":"bad json" if failure=="invalid" else json.dumps(output)}}]})
    install_http(monkeypatch,respond)
    monkeypatch.setattr(intents,"ModelClient",lambda **kwargs:model_client("deepseek",**kwargs))
    with pytest.raises(AIError): asyncio.run(intents.interpret("{}",[]))
    assert len(attempts)==1


def test_native_approved_plan_matches_direct_generation_and_history(tmp_path):
    from cadenza_backend.edit_preview import decide_preview
    from cadenza_contracts.project import ProjectDocument
    from cadenza_backend.projects import ProjectRepository
    async def scenario():
        session = Session(); owner = object(); before = session.snapshot()
        await interpret(session, proposal(session), owner)
        await plans.decide(session, decision(session), discard, owner)
        run = session.multipart_run; assert run and run.task; await run.task
        assert session.preview and session.snapshot() == before
        direct = Session(); await commands.create_multipart(direct, fixture_request(direct), discard)
        assert direct.preview
        assert session.preview.outcome.volume_mm3 == pytest.approx(direct.preview.outcome.volume_mm3)
        assert session.preview.outcome.bbox == direct.preview.outcome.bbox
        def normalized(rows):
            names={lid:ledger.metadata.name for lid,ledger in rows.items()}
            return {ledger.metadata.name:dict(
                features=[f.model_dump(mode="json",exclude={"id"}) for f in ledger.features],
                instances=[dict(name=c.name,source=names[c.sub_assembly_id],placement=c.placement.model_dump())
                    for c in ledger.assembly.components] if ledger.assembly else []) for ledger in rows.values()}
        assert normalized(session.preview.ledgers)==normalized(direct.preview.ledgers)
        assert session.preview.message.prompt == request(session).prompt
        assert session.preview.outcome.step
        (tmp_path / "fixture.step").write_bytes(session.preview.outcome.step)
        await decide_preview(session, PreviewDecision(message_id="apply", base_revision=0,
            preview_id=session.preview.id, action="apply"), discard)
        assert len(session.history)==1 and session.revision==1 and len(session.stores)==4
        undo=session.stage_undo(); assert undo
        session.commit(undo[0], undo_index=undo[1]); assert len(session.stores)==1
        redo=session.stage_redo(); assert redo; session.commit(redo, redo=True)
        doc=ProjectDocument(name="Planned fixture", primary_ledger_id=session.primary_ledger_id, ledgers=session.snapshot(), history=session.history, redo=session.redo)
        repo=ProjectRepository(tmp_path/"plans.sqlite3"); pid,_=repo.save(doc,None,0)
        assert repo.load(pid)[0]==doc and "multipart_plan" not in doc.model_dump_json()
    asyncio.run(scenario())


CASES = json.loads((Path(__file__).parent / "fixtures/multipart_intents.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_offline_clarification_and_unsupported_corpus(case, monkeypatch):
    async def scenario():
        session=Session(); before=session.snapshot(); build=AsyncMock()
        monkeypatch.setattr(commands,"build_design",build)
        await interpret(session,case["output"],object(),req=request(session,prompt=case["prompt"]))
        assert session.snapshot()==before and session.preview is None
        if case["output"]["kind"]=="unsupported": assert session.multipart_plan is None
        else: assert session.multipart_plan
        build.assert_not_called()
    asyncio.run(scenario())
