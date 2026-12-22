"""Numerical review is deterministic and cannot broaden a model's proposal."""
import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock
from types import SimpleNamespace
from time import monotonic

import pytest
from pydantic import ValidationError

from cadenza_backend.assembly import multipart_plans as plans
from cadenza_backend.assembly import multipart_commands as commands
from cadenza_backend.state.session import Session
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.messages import parse_client_message
from cadenza_contracts.multipart_commands import MultipartPlanResponse, MultipartPlanRevise
from cadenza_contracts.design_commands import AddBox
from .test_multipart_plans import interpret, proposal, decision
from .test_multipart_creation import discard


def revision(session, body=None, **changes):
    pending = session.multipart_plan
    assert pending
    previous = MultipartPlanResponse.model_validate_json(pending.response_json)
    assert previous.result.kind == "ready"
    return MultipartPlanRevise.model_validate(dict(message_id="revise", base_revision=session.revision,
        primary_ledger_id=session.primary_ledger_id, plan_id=pending.plan_id,
        plan=body or previous.result.plan.model_dump(mode="json")) | changes)


def test_revision_replaces_token_without_ai_geometry_or_accepted_mutation(monkeypatch):
    async def scenario():
        session = Session(); owner = object(); frames = []
        await interpret(session, proposal(session), owner)
        original = session.multipart_plan; before = session.snapshot()
        assert original is not None
        old = decision(session)
        model, build = AsyncMock(), AsyncMock()
        monkeypatch.setattr(plans.intents, "interpret", model)
        monkeypatch.setattr(commands, "build_design", build)
        req = revision(session)
        req.plan.sources[0].name = "Edited plate"
        req.plan.instances[0].name = "Edited base"
        req.plan.instances[0].placement.origin[0] = 7
        stock = req.plan.sources[0].steps[0].feature
        assert isinstance(stock, AddBox)
        stock.parameters.height = 9
        async def emit(frame): frames.append(frame)
        await plans.revise(session, req, emit, owner)
        response = frames[0]
        assert response.revised_from == old.plan_id and response.plan_id != old.plan_id
        assert response.result.plan.sources[0].steps[0].feature.parameters.height == 9
        assert session.multipart_plan is not None and session.multipart_plan.turns == original.turns
        with pytest.raises(CadenzaError): await plans.decide(session, old, discard, owner)
        assert session.snapshot() == before and not session.history and session.preview is None
        model.assert_not_called(); build.assert_not_called()
        assert parse_client_message(req.model_dump(mode="json")) == req
    asyncio.run(scenario())


@pytest.mark.parametrize("defect", ["source_order", "instance_ref", "operation", "hole_mode", "step_name", "key", "owner", "token", "base", "primary", "preview", "draft"])
def test_revision_rejects_structure_or_wrong_context_and_retains_plan(monkeypatch, defect):
    async def scenario():
        session = Session(); owner = object()
        await interpret(session, proposal(session), owner)
        original = session.multipart_plan; before = session.snapshot(); req = revision(session)
        body = req.plan.model_dump(mode="json")
        if defect == "source_order": body["sources"].reverse()
        elif defect == "instance_ref": body["instances"][0]["source"] = deepcopy(body["instances"][1]["source"])
        elif defect == "operation": body["sources"][0]["steps"][0]["feature"]["operation"] = "subtract"
        elif defect == "hole_mode": body["sources"][1]["steps"][1]["feature"]["parameters"].update(through=False, depth=2)
        elif defect == "step_name": body["sources"][0]["steps"][0]["feature"]["name"] = "Other"
        elif defect == "key": body["instances"][0]["key"] = "instance_other"
        elif defect == "owner": owner = object()
        elif defect == "token": req.plan_id = "old"
        elif defect == "base": req.base_revision += 1
        elif defect == "primary": req.primary_ledger_id = "wrong"
        elif defect == "preview": monkeypatch.setattr(session, "preview", SimpleNamespace(created=monotonic(), message=SimpleNamespace(base_revision=session.revision)))
        else: monkeypatch.setattr(session, "draft", object())
        with pytest.raises((CadenzaError, ValidationError)):
            req = MultipartPlanRevise.model_validate(req.model_dump(mode="json") | {"plan": body})
            await plans.revise(session, req, discard, owner)
        assert session.multipart_plan is original and session.snapshot() == before
    asyncio.run(scenario())


def test_stale_owned_discard_does_not_clear_other_tokens():
    async def scenario():
        session = Session(); owner = object()
        await interpret(session, proposal(session), owner)
        req = decision(session, "discard"); original = session.multipart_plan
        session.stores[session.primary_ledger_id].ledger.metadata.name = "Changed"
        with pytest.raises(CadenzaError): await plans.decide(session, req, discard, object())
        assert session.multipart_plan is original
        with pytest.raises(CadenzaError):
            await plans.decide(session, req.model_copy(update={"plan_id": "wrong"}), discard, owner)
        assert session.multipart_plan is original
        await plans.decide(session, req, discard, owner)
        assert session.multipart_plan is None
    asyncio.run(scenario())
