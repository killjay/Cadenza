import asyncio
import json
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cadenza_backend import app as transport
from cadenza_backend.agents.runtime.model_client import ModelClient
from cadenza_backend.assembly import multipart_commands as commands
from cadenza_backend.assembly import multipart_plans as plans
from cadenza_backend.state.projects import ProjectRepository
from cadenza_backend.state.session import Session
from .test_multipart_creation import fixture_request, sensor_bracket_plan, verify_example_step


def planning_provider(monkeypatch, *, blocked=False):
    from types import SimpleNamespace
    from cadenza_backend.assembly import multipart_plans as plans
    from cadenza_backend.agents.multipart_planner.multipart_planner_client import INTENT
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


@pytest.mark.parametrize("example", ["bracket", "engine"])
def test_assistant_hands_assembly_to_planner_and_builds_preview(monkeypatch, tmp_path, example):
    calls = []
    brief = "Build a sensor bracket with a separate cover." if example == "bracket" else "Build a static single-cylinder engine demonstrator."
    detail = "Use three 5 mm through-holes spaced 15 mm apart." if example == "bracket" else "Make the stroke 30 mm."
    question = "How many holes and what spacing?" if example == "bracket" else "What stroke?"
    recipe = sensor_bracket_plan(Session())

    async def complete(self, **kwargs):
        agent = kwargs["agent_card"].agent_id
        context = json.loads(kwargs["user"])
        calls.append(agent)
        if agent == "architect":
            if route == "architect" and json.loads(context["current_request"])["instruction"] == brief:
                return dict(response=dict(kind="clarification", question=question),
                    task=dict(goal=brief, pending=[], thread_mode="none", new_source_name="",
                        adds_components=True, edits_source=False))
            return dict(response=dict(is_assembly=True, is_edit=False, creates_assembly_parts=True, summary=brief),
                task=dict(goal=brief, pending=[], thread_mode="none", new_source_name="",
                    adds_components=True, edits_source=False))
        assert agent == "multipart_planner"
        turns = [row["content"] for row in context["conversation"]]
        if turns == [f"{brief} {detail}"]:
            return (dict(kind="proposal", description=brief, plan=recipe)
                    if example == "bracket" else dict(kind="engine_demonstrator", stroke=30))
        if route == "architect":
            assert turns == [brief, question, detail]
            return (dict(kind="proposal", description=brief, plan=recipe)
                    if example == "bracket" else dict(kind="engine_demonstrator", stroke=30))
        if len(turns) == 1:
            assert turns == [brief]
            return dict(kind="clarification", question=question) if example == "bracket" else dict(kind="engine_demonstrator")
        assert turns == ([brief, question, detail] if example == "bracket" else [brief, detail])
        if example == "engine":
            assert context["engine_demonstrator"] == {"piston_diameter": 40, "stroke": 24}
            return dict(kind="engine_demonstrator", stroke=30)
        return dict(kind="proposal", description=brief, plan=recipe)

    monkeypatch.setattr(ModelClient, "complete_json", complete)
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=True, vision_available=True))
    reviewed = []
    with TestClient(transport.app) as client:
        for route in ("single", "plan", "architect"):
            multiple_turns = route != "single"
            with client.websocket_connect("/ws") as ws:
                ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
                ready = receive(ws, "session.ready")
                ws.send_json(dict(type="user.prompt", message_id="assistant", base_revision=0, preview=True,
                    prompt=brief if multiple_turns else f"{brief} {detail}",
                    conversation=dict(version=2, new_topic=True, topic_id="assembly-test", part_creation_version=3)))
                if route == "architect":
                    assert receive(ws, "conversation.state", fail_on_error=True)["reply_to"] == "assistant"
                    ws.send_json(dict(type="user.prompt", message_id="answer", base_revision=0, preview=True,
                        prompt=detail, conversation=dict(version=2, new_topic=False, topic_id="assembly-test",
                            reply_to="assistant", part_creation_version=3)))
                status = receive(ws, "design.multipart.planning.status", fail_on_error=True)
                assert status["message_id"] == ("answer" if route == "architect" else "assistant")
                assert status["assistant_mode"] == "initialize"
                response = receive(ws, "design.multipart.plan")
                if route == "plan":
                    initial = response["result"]
                    if example == "engine":
                        assert initial["can_refine"] and "24 mm stroke" in initial["description"]
                    else:
                        assert initial["kind"] == "clarification"
                    ws.send_json(prompt_frame(ready) | dict(prompt=detail, reply_to=response["plan_id"]))
                    response = receive(ws, "design.multipart.plan")
                assert response["result"]["kind"] == "ready"
                reviewed.append(response["result"]["plan"])
                session = transport.registry.get(ready["session_id"])
                before = session.snapshot()
                assert session.preview is None and session.revision == 0 and not session.history
                ws.send_json(dict(type="design.multipart.plan.decision", message_id="generate", base_revision=0,
                    primary_ledger_id=ready["primary_ledger_id"], plan_id=response["plan_id"], action="generate"))
                preview = receive(ws, "design.preview", fail_on_error=True)
                assert receive(ws, "design.multipart.status")["phase"] == "preview_ready"
                assert any("no solid interference" in check for check in preview["checks"])
                assert session.snapshot() == before and not session.history
                assert brief in preview["prompt"] and detail in preview["prompt"]
                path = tmp_path / f"{example}-{route}.step"
                artifact = client.get(f"/api/sessions/{session.id}/previews/{preview['preview_id']}/model.step")
                assert artifact.status_code == 200
                path.write_bytes(artifact.content)
                verify_example_step(path, example)
                action = "apply" if multiple_turns else "cancel"
                ws.send_json(dict(type="design.preview_decision", message_id=action, base_revision=0,
                    preview_id=preview["preview_id"], action=action))
                if action == "apply":
                    assert receive(ws, "ledger.updated")["revision"] == 1
                    assert len(session.history) == 1 and len(session.stores) == len(reviewed[-1]["sources"]) + 1
                else:
                    assert receive(ws, "design.preview_closed")["preview_id"] == preview["preview_id"]
                    assert session.snapshot() == before and session.preview is None
    assert reviewed[0] == reviewed[1] == reviewed[2]
    assert calls == ["architect", "multipart_planner", "architect", "multipart_planner", "multipart_planner",
                     "architect", "architect", "multipart_planner"]


def test_architect_answers_reach_planner_once_in_active_scope(monkeypatch, tmp_path):
    monkeypatch.setattr(transport, "projects", ProjectRepository(tmp_path / "handoff.sqlite3"))
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=True, vision_available=True))
    brief = "Build a fixture with a base, four spacers and a cover."
    questions = ["How tall are the spacers?", "What is the cover thickness?"]
    calls, seen = [], []

    async def complete(self, **kwargs):
        agent = kwargs["agent_card"].agent_id
        calls.append(agent)
        if agent == "multipart_planner":
            seen.extend(json.loads(kwargs["user"])["conversation"])
            return dict(kind="clarification", question="Which material?")
        if len(calls) == 1:
            return dict(response=dict(kind="unsupported", reason="Outside scope"), task={})
        if len(calls) == 3:
            return {"malformed": True}
        response = (dict(kind="clarification", question=questions[0 if len(calls) == 2 else 1])
                    if len(calls) in (2, 4) else dict(is_assembly=True, is_edit=False,
                    creates_assembly_parts=True, summary="Fixture"))
        return dict(response=response, task=dict(goal=brief, pending=[], thread_mode="none",
                    new_source_name="", adds_components=True, edits_source=False))

    monkeypatch.setattr(ModelClient, "complete_json", complete)
    with TestClient(transport.app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
        ready = receive(ws, "session.ready")
        session = transport.registry.get(ready["session_id"])
        before = session.snapshot()
        for mid, text, reply in [("old", "Unrelated old request", None), ("start", brief, None),
                                 ("bad", "wrong", "start"), ("height", "30 mm", "start"), ("cover", "5 mm", "height")]:
            ws.send_json(dict(type="user.prompt", message_id=mid, base_revision=0, preview=True, prompt=text,
                conversation=dict(version=2, topic_id="fixture", new_topic=mid == "old", reply_to=reply, part_creation_version=3)))
            if mid in ("old", "bad"):
                assert receive(ws, "error")["code"] == "AGENT_INVALID_OUTPUT"
            state = receive(ws, "conversation.state", fail_on_error=True)
            if mid == "bad":
                assert state["reply_to"] == "start"
        response = receive(ws, "design.multipart.plan", fail_on_error=True)
        assert response["result"]["kind"] == "clarification"
        assert [(r["role"], r["content"], r["id"]) for r in seen] == [
            ("user", brief, "start"), ("assistant", questions[0], "start"), ("user", "30 mm", "height"),
            ("assistant", questions[1], "height"), ("user", "5 mm", "cover")]
        assert session.multipart_plan.attempts == 1 and session.snapshot() == before and not session.preview
        assert calls == ["architect"] * 5 + ["multipart_planner"]


def test_reopened_engine_updates_through_assistant(tmp_path, monkeypatch):
    repo = ProjectRepository(tmp_path / "engine.sqlite3")
    monkeypatch.setattr(transport, "projects", repo)
    monkeypatch.setattr(plans, "get_settings", lambda: SimpleNamespace(ai_available=True, vision_available=True))
    question_text = ("What should the new stroke be? The saved engine currently uses a 24 mm stroke "
                     "— please give the target value and its unit (e.g. mm or in).")

    async def complete(self, **kwargs):
        agent = kwargs["agent_card"].agent_id
        payload = json.loads(kwargs["user"])
        if agent == "multipart_planner":
            return {"kind": "engine_demonstrator"}
        assert agent == "architect", agent
        context = json.loads(payload["current_request"])
        prompt = context["instruction"]
        editing = "saved_engine" in context
        response = dict(is_assembly=True, is_edit=editing, creates_assembly_parts=not editing, summary=prompt)
        if editing:
            assert context["saved_engine"]["stroke"] == 24
            if prompt == "Change the stroke.":
                response = {"kind": "clarification", "question": question_text}
            else:
                if prompt == "30 mm":
                    assert payload["conversation"]["original_goal"] == "Change the stroke."
                response["engine_update"] = {"stroke": 30}
        return dict(response=response, task=dict(goal=prompt, pending=[], thread_mode="none", new_source_name="",
                    adds_components=not editing, edits_source=editing))

    monkeypatch.setattr(ModelClient, "complete_json", complete)

    def prompt(ws, revision, text, identity, *, reply_to=None):
        ws.send_json(dict(type="user.prompt", message_id=identity, base_revision=revision, preview=True, prompt=text,
            conversation=dict(version=2, new_topic=reply_to is None, topic_id=reply_to or identity, reply_to=reply_to, part_creation_version=3)))

    def measure(client, session, preview, stroke):
        artifact = client.get(f"/api/sessions/{session.id}/previews/{preview['preview_id']}/model.step")
        assert artifact.status_code == 200
        path = tmp_path / f"engine-{stroke}.step"
        path.write_bytes(artifact.content)
        verify_example_step(path, "engine", stroke=stroke)

    def decision(ws, session, preview, action):
        ws.send_json(dict(type="design.preview_decision", message_id=action, action=action,
            base_revision=session.revision, preview_id=preview["preview_id"]))
        receive(ws, "design.preview_closed", fail_on_error=True)

    with TestClient(transport.app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0"))
            ready = receive(ws, "session.ready")
            session = transport.registry.get(ready["session_id"])
            prompt(ws, session.revision, "Build a static single-cylinder engine.", "create")
            plan = receive(ws, "design.multipart.plan", fail_on_error=True)
            receive(ws, "design.multipart.planning.status")
            ws.send_json(dict(type="design.multipart.plan.decision", message_id="generate", action="generate",
                base_revision=session.revision, primary_ledger_id=session.primary_ledger_id, plan_id=plan["plan_id"]))
            preview = receive(ws, "design.preview", fail_on_error=True)
            assert receive(ws, "design.multipart.status")["phase"] == "preview_ready"
            assert session.store.ledger.engine_recipe is None
            measure(client, session, preview, 24)
            decision(ws, session, preview, "apply")
            recipe = session.store.ledger.engine_recipe
            assert recipe.dimensions.stroke == 24 and recipe.dimensions.stroke_origin == "default"
        saved = client.post(f"/api/sessions/{session.id}/save", json={"name": "Engine", "base_revision": session.revision})
        assert saved.status_code == 200
        pid = saved.json()["id"]
        assert repo.load(pid)[0].document_version == 15

        def reopen():
            opened = client.post(f"/api/projects/{pid}/open")
            assert opened.status_code == 200, opened.text
            return transport.registry.get(opened.json()["session_id"])

        reopened = reopen()
        assert reopened.id != session.id and reopened.store.ledger.engine_recipe == recipe
        accepted = reopened.snapshot()
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0", session_id=reopened.id))
            receive(ws, "session.ready")
            prompt(ws, reopened.revision, "Change the stroke.", "question")
            question = receive(ws, "agent.message", fail_on_error=True)
            assert question["needs_clarification"] and question["text"] == question_text
            assert reopened.preview is None and reopened.snapshot() == accepted
            assert receive(ws, "conversation.state")["reply_to"] == "question"
            prompt(ws, reopened.revision - 1, "30 mm", "stale", reply_to="question")
            assert receive(ws, "error")["code"] == "REVISION_CONFLICT"
            prompt(ws, reopened.revision, "30 mm", "answer", reply_to="question")
            preview = receive(ws, "design.preview", fail_on_error=True)
            assert "24 to 30 mm" in preview["summary"] and "40 mm piston" in preview["summary"]
            assert any("no solid interference" in check for check in preview["checks"])
            assert reopened.snapshot() == accepted
            measure(client, reopened, preview, 30)
            decision(ws, reopened, preview, "cancel")
            assert reopened.snapshot() == accepted

            prompt(ws, reopened.revision, "Make the stroke 30 mm.", "edit")
            preview = receive(ws, "design.preview", fail_on_error=True)
            prior_history = len(reopened.history)
            decision(ws, reopened, preview, "apply")
            updated = reopened.store.ledger.engine_recipe
            assert updated.dimensions.stroke == 30 and updated.dimensions.stroke_origin == "user"
            assert updated.bindings == recipe.bindings and len(reopened.history) == prior_history + 1
            ws.send_json(dict(type="design.preview_decision", message_id="replayed", action="apply",
                base_revision=reopened.revision, preview_id=preview["preview_id"]))
            assert receive(ws, "error")["code"] == "REVISION_CONFLICT"
            ws.send_json(dict(type="session.undo", message_id="undo"))
            receive(ws, "ledger.updated", message_id="undo", fail_on_error=True)
            assert reopened.store.ledger.engine_recipe == recipe

        assert client.post(f"/api/sessions/{reopened.id}/save",
                           json={"name": "Engine", "base_revision": reopened.revision}).status_code == 200
        again = reopen()
        assert again.store.ledger.engine_recipe == recipe
        assert again.redo[-1][again.primary_ledger_id].engine_recipe == updated
        with client.websocket_connect("/ws") as ws:
            ws.send_json(dict(type="client.hello", contract_version="1.0.0", session_id=again.id))
            receive(ws, "session.ready")
            ws.send_json(dict(type="session.redo", message_id="redo"))
            receive(ws, "ledger.updated", fail_on_error=True)
            assert again.store.ledger.engine_recipe == updated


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


def receive(ws, kind, *, fail_on_error=False, message_id=None):
    for _ in range(20):
        raw = ws.receive()
        if raw["type"] == "websocket.close":
            raise AssertionError(f"Socket closed before {kind}")
        if "text" not in raw:
            continue
        frame = json.loads(raw["text"])
        if frame["type"] == kind and (message_id is None or frame.get("message_id") == message_id): return frame
        if fail_on_error and frame["type"] in ("error", "geometry.failed"):
            raise AssertionError(frame)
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
    from cadenza_backend.geometry_gateway import geometry_jobs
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
    from cadenza_backend.state.ledger_store import LedgerStore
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
