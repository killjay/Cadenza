"""Multipart Planner request preparation and dispatch."""
import asyncio
import json

from pydantic import ValidationError

from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.config import get_settings
from cadenza_backend.diagnostics.diagnostics import event
from cadenza_backend.agents.multipart_planner.multipart_planner_card import CARD, INTENT, Proposal, MountingHardware, EngineDemonstrator, MAX_PLAN_CONTEXT_BYTES, MAX_PLAN_TOKENS, PLAN_TIMEOUT_S


def context_text(context: dict) -> str:
    text = json.dumps(context, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_PLAN_CONTEXT_BYTES:
        raise AIError("Multipart context exceeds the bounded interpreter allowance")
    return text


def _validate_reply(raw: dict):
    try:
        return INTENT.validate_python(raw, strict=True)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        if len(errors) != 1 or errors[0]["loc"] != ("proposal", "description") or errors[0]["type"] != "string_too_long":
            raise
        proposal = Proposal.model_validate({**raw, "description": "Multipart plan."}, strict=True)
        plan = proposal.plan
        description = f"Plan with {len(plan.sources)} new source parts and {len(plan.instances)} placed instances."
        event("multipart.description_replaced", reason="string_too_long")
        return proposal.model_copy(update={"description": description})


async def interpret(text: str, images, client: ModelClient | None = None):
    calls = 0
    def admit(provider, model):
        nonlocal calls
        if calls >= 1:
            raise AIError("Only one multipart interpretation request is allowed")
        calls += 1
    client = client or ModelClient(before_request=admit)
    result = await asyncio.wait_for(dispatch_agent(client, validate=_validate_reply,
        stage="machinist", agent_card=CARD,
        user=text, images=[(image.media_type, image.decoded) for image in images],
        max_tokens=min(get_settings().agent_max_tokens, MAX_PLAN_TOKENS)), timeout=PLAN_TIMEOUT_S)
    return result.payload
