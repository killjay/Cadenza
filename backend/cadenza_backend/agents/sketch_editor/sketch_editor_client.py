"""Sketch editor dispatch for an existing draft."""
import asyncio
import json

from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.sketch_editor.sketch_editor_card import CARD


async def interpret(client, context, validate, *, timeout):
    result = await asyncio.wait_for(dispatch_agent(client, validate=validate,
        stage="machinist", agent_card=CARD, user=json.dumps(context), max_tokens=8000,
        effort="high"), timeout=timeout)
    return result.payload
