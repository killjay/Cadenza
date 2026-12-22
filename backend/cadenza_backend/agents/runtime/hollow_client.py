"""Shared dispatch for the hollow feature agents."""
import asyncio
import json
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.config import get_settings


async def interpret_hollow(request, scope_context, client, card, adapter):
    calls = 0
    def admit(provider, model):
        nonlocal calls
        if calls:
            raise AIError("The hollow interpretation request limit was reached.")
        calls += 1
    client = client or ModelClient(before_request=admit)
    result = await asyncio.wait_for(dispatch_agent(client, validate=adapter.validate_python,
        stage="machinist", agent_card=card,
        user=json.dumps(dict(request=request.prompt, editing_existing=bool(request.feature_id), scope=scope_context)),
        images=[(image.media_type, image.decoded) for image in request.images],
        max_tokens=min(get_settings().agent_max_tokens, 1500)), timeout=60)
    return result.payload
