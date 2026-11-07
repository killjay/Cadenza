import asyncio
from threading import Event

from fastapi.testclient import TestClient

from cadenza_backend import app as transport, multipart_commands as commands
from cadenza_backend.session import Session
from .test_multipart_creation import fixture_request


def planning_provider(monkeypatch, *, blocked=False):
    from types import SimpleNamespace
    from cadenza_backend import multipart_plans as plans
    from cadenza_backend.agents.multipart_intents import INTENT
    from .test_multipart_plans import proposal
    started, cleaned = Event(), Event()
    async def interpret(*args):
        started.set()
        try:
            if blocked: await asyncio.Event().wait()
            return INTENT.validate_python(proposal(Session()))
        finally: cleaned.set()
    monkeypatch.setattr(plans.intents, "interpret", interpret)
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=True, vision_available=True, agent_max_tokens=16000))
    return started, cleaned


def prompt_frame(ready):
    return dict(type="design.multipart.prompt", message_id="plan_request", base_revision=ready["revision"],
        primary_ledger_id=ready["primary_ledger_id"], mode="initialize", prompt="Build the specified fixture")


def test_numerical_revision_transport_rotates_token_without_build(monkeypatch):
    planning_provider(monkeypatch)
    with TestClient(transport.app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(dict(type="client.hello", contract_version="1.0.0")); ready = receive(ws, "session.ready")
        ws.send_json(prompt_frame(ready)); response = receive(ws, "design.multipart.plan")
        receive(ws, "design.multipart.planning.status")
        session = transport.registry.get(ready["session_id"]); assert session
        before = session.snapshot()
        response["result"]["plan"]["target"]["name"] = "Reviewed fixture"
        ws.send_json(dict(type="design.multipart.plan.revise", message_id="revision", base_revision=ready["revision"],
            primary_ledger_id=ready["primary_ledger_id"], plan_id=response["plan_id"], plan=response["result"]["plan"]))
        revised = receive(ws, "design.multipart.plan")
        assert revised["revised_from"] == response["plan_id"] and revised["plan_id"] != response["plan_id"]
        assert revised["result"]["plan"]["target"]["name"] == "Reviewed fixture"
        assert session.preview is None and session.multipart_run is None and session.snapshot() == before
        ws.send_json(dict(type="design.multipart.plan.decision", message_id="old", base_revision=ready["revision"],
            primary_ledger_id=ready["primary_ledger_id"], plan_id=response["plan_id"], action="generate"))
        assert receive(ws, "error")["code"] == "BAD_MESSAGE"


def test_planning_cancel_ping_busy_disconnect_and_recovery(monkeypatch):
    started, cleaned = planning_provider(monkeypatch, blocked=True)
    with TestClient(transport.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0")); ready = receive(ws, "session.ready")
            session = transport.registry.get(ready["session_id"]); assert session
            before = session.snapshot(); ws.send_json(prompt_frame(ready)); assert started.wait(5)
            ws.send_json(dict(type="ping",t=42)); assert receive(ws,"pong")["t"]==42
            ws.send_json(prompt_frame(ready)); assert receive(ws,"error")["code"]=="BUSY"
            ws.send_json(dict(type="design.multipart.cancel", message_id="wrong", request_id="other"))
            assert receive(ws,"error")["code"]=="BAD_MESSAGE" and not cleaned.is_set()
            ws.send_json(dict(type="design.multipart.cancel", message_id="cancel", request_id="plan_request"))
            while receive(ws,"design.multipart.planning.status")["phase"] != "cancelled": pass
            assert cleaned.wait(5) and session.multipart_run is None and not session.lock.locked()
            assert session.snapshot()==before and session.multipart_plan is None
            started.clear(); cleaned.clear(); ws.send_json(prompt_frame(ready)); assert started.wait(5)
        assert cleaned.wait(5)
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0", session_id=session.id))
            assert receive(ws,"session.ready")["revision"]==0
            assert session.snapshot()==before and session.multipart_plan is None and session.multipart_run is None


def test_ready_plan_invalidated_by_reconnect_and_reset(monkeypatch):
    planning_provider(monkeypatch)
    with TestClient(transport.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello",contract_version="1.0.0")); ready=receive(ws,"session.ready")
            session=transport.registry.get(ready["session_id"]); assert session
            ws.send_json(prompt_frame(ready)); response=receive(ws,"design.multipart.plan")
            receive(ws,"design.multipart.planning.status")
            assert session.multipart_plan and session.preview is None
        assert session.multipart_plan is None
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello",contract_version="1.0.0",session_id=session.id)); ready=receive(ws,"session.ready")
            ws.send_json(dict(type="design.multipart.plan.decision",message_id="old",primary_ledger_id=session.primary_ledger_id,
                base_revision=0,plan_id=response["plan_id"],action="generate"))
            assert receive(ws,"error")["code"]=="BAD_MESSAGE"
            ws.send_json(prompt_frame(ready)); receive(ws,"design.multipart.plan"); receive(ws,"design.multipart.planning.status")
            assert session.multipart_plan
            ws.send_json(dict(type="session.reset",message_id="reset",name="New")); receive(ws,"session.ready")
            assert session.multipart_plan is None and session.revision==0


def test_ready_plan_generate_uses_existing_cancellable_run(monkeypatch):
    planning_provider(monkeypatch); entered, cleaned=blocked_build(monkeypatch)
    with TestClient(transport.app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(dict(type="client.hello",contract_version="1.0.0")); ready=receive(ws,"session.ready")
        session=transport.registry.get(ready["session_id"]); assert session
        ws.send_json(prompt_frame(ready)); response=receive(ws,"design.multipart.plan"); receive(ws,"design.multipart.planning.status")
        assert not entered.is_set() and session.multipart_plan
        confirm=dict(type="design.multipart.plan.decision",message_id="generate",base_revision=0,
            primary_ledger_id=session.primary_ledger_id,plan_id=response["plan_id"],action="generate")
        ws.send_json(confirm); assert entered.wait(5)
        assert session.multipart_plan is None
        ws.send_json(confirm); assert receive(ws,"error")["code"]=="BUSY"
        ws.send_json(dict(type="design.multipart.cancel",message_id="stop",request_id="generate"))
        while receive(ws,"design.multipart.status")["phase"]!="cancelled": pass
        assert cleaned.wait(5) and session.revision==0 and session.preview is None


def receive(ws, kind):
    for _ in range(20):
        frame = ws.receive_json()
        if frame["type"] == kind: return frame
    raise AssertionError(f"No {kind} frame")


def blocked_build(monkeypatch):
    started, cleaned = Event(), Event()
    async def build(*args, **kwargs):
        started.set()
        try: await asyncio.Event().wait()
        finally: cleaned.set()
    monkeypatch.setattr(commands, "build_design", build)
    return started, cleaned


def test_cancel_same_socket_ping_busy_and_recovery(monkeypatch):
    started, cleaned = blocked_build(monkeypatch)
    with TestClient(transport.app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
        ready = receive(ws, "session.ready"); session = transport.registry.get(ready["session_id"])
        assert session is not None
        before = session.snapshot(); request = fixture_request(session).model_dump(mode="json")
        ws.send_json(request); assert started.wait(10)
        ws.send_json(dict(type="ping", t=123)); assert receive(ws, "pong")["t"] == 123
        ws.send_json(request); assert receive(ws, "error")["code"] == "BUSY"
        ws.send_json(dict(type="session.reset", message_id="reset")); assert receive(ws, "error")["code"] == "BUSY"
        ws.send_json(dict(type="design.multipart.cancel", message_id="wrong", request_id="other"))
        assert receive(ws, "error")["code"] == "BAD_MESSAGE" and not cleaned.is_set()
        ws.send_json(dict(type="design.multipart.cancel", message_id="cancel", request_id=request["message_id"]))
        while receive(ws, "design.multipart.status")["phase"] != "cancelled": pass
        assert cleaned.wait(5)
        ws.send_json(dict(type="design.multipart.capabilities", message_id="cap"))
        assert receive(ws, "design.multipart.capabilities")["can_initialize"]
        assert session.snapshot() == before and session.preview is None and not session.history
        assert session.multipart_run is None and not session.lock.locked()


def test_disconnect_joins_worker_and_reconnect_preserves_state(monkeypatch):
    started, cleaned = blocked_build(monkeypatch)
    with TestClient(transport.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
            ready = receive(ws, "session.ready"); session = transport.registry.get(ready["session_id"])
            assert session is not None
            before = session.snapshot()
            ws.send_json(fixture_request(session).model_dump(mode="json")); assert started.wait(10)
        assert cleaned.wait(5)
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0", session_id=session.id))
            assert receive(ws, "session.ready")["revision"] == 0
            assert session.snapshot() == before and session.multipart_run is None and session.preview is None


def test_reconnect_cancels_previous_owner_and_old_cleanup_cannot_cancel_new(monkeypatch):
    async def scenario():
        session = Session(); request = fixture_request(session)
        entered = asyncio.Event()
        async def build(*args): entered.set(); await asyncio.Event().wait()
        async def emit(_): pass
        monkeypatch.setattr(commands, "build_design", build)
        owner_a, owner_b = object(), object()
        first = commands.start_run(session, request, emit, owner_a)
        await entered.wait(); await commands.stop_run(session)
        assert first.task is not None and first.task.done()
        second = commands.start_run(session, request, emit, owner_b)
        assert not await commands.stop_run(session, owner=owner_a)
        assert session.multipart_run is second
        await commands.stop_run(session, owner=owner_b)
        assert session.multipart_run is None and not session.lock.locked()
    asyncio.run(scenario())


def test_batch_timeout_releases_session(monkeypatch):
    async def scenario():
        session = Session(); before = session.snapshot(); frames = []
        async def build(*args): await asyncio.Event().wait()
        async def emit(frame): frames.append(frame)
        monkeypatch.setattr(commands, "build_design", build)
        monkeypatch.setattr(commands, "BATCH_TIMEOUT_S", .05)
        run = commands.start_run(session, fixture_request(session), emit, object())
        assert run.task is not None
        await run.task
        assert any(getattr(f, "code", None) == "GEOMETRY_TIMEOUT" for f in frames)
        assert session.snapshot() == before and session.preview is None and session.multipart_run is None
    asyncio.run(scenario())


def test_cancel_real_native_worker_reaps_process_and_releases_slot(monkeypatch):
    from pathlib import Path
    from cadenza_backend import geometry_jobs
    runner = geometry_jobs.GeometryJobRunner(capacity=1)
    monkeypatch.setattr(geometry_jobs, "runner", runner)
    async def scenario():
        session = Session(); before = session.snapshot()
        async def emit(_): pass
        run = commands.start_run(session, fixture_request(session), emit, object())
        deadline = asyncio.get_running_loop().time()+15
        while not runner._workers:
            assert asyncio.get_running_loop().time()<deadline
            await asyncio.sleep(.01)
        worker = next(iter(runner._workers)); args = worker.process.args
        assert isinstance(args, list) and isinstance(args[-1], str)
        directory = Path(args[-1]).parent
        await commands.stop_run(session, request_id=run.request_id)
        assert worker.process.poll() is not None and not directory.exists()
        assert not runner._workers and runner.slots.acquire(blocking=False)
        runner.slots.release()
        assert session.snapshot()==before and session.preview is None and session.multipart_run is None
    try: asyncio.run(scenario())
    finally: runner.close()


def test_unsupported_unused_assembly_is_refused_without_closing_socket():
    from cadenza_backend.ledger_store import LedgerStore
    from cadenza_contracts.ledger import Ledger
    with TestClient(transport.app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
        ready = receive(ws, "session.ready"); session = transport.registry.get(ready["session_id"])
        assert session is not None
        source = Ledger.model_validate(dict(project_id="legacy_source", metadata=dict(name="Legacy source"),
            features=[dict(id="feat_box",kind="box",parameters=dict(length=10,width=10,height=10))]))
        legacy = Ledger.model_validate(dict(project_id="legacy_assembly", metadata=dict(name="Legacy group"),
            assembly=dict(components=[dict(id="comp_a",sub_assembly_id=source.project_id),
                dict(id="comp_b",sub_assembly_id=source.project_id,placement=dict(origin=[20,0,0]))],
                joints=[dict(id="joint_motion",kind="revolute",component_a="comp_a",component_b="comp_b",
                    target_a=dict(point=[0,0,0]),target_b=dict(point=[20,0,0]))])))
        session.stores[source.project_id]=LedgerStore(source)
        session.stores[legacy.project_id]=LedgerStore(legacy)
        before=session.snapshot()
        ws.send_json(fixture_request(session).model_dump(mode="json"))
        assert receive(ws,"error")["code"]=="BAD_MESSAGE"
        ws.send_json(dict(type="ping",t=456)); assert receive(ws,"pong")["t"]==456
        assert session.snapshot()==before and session.multipart_run is None
