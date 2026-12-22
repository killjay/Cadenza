"""Chamfer Editor dispatch."""
import asyncio
import json
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.config import get_settings
from cadenza_backend.agents.chamfer_editor.chamfer_editor_card import CHAMFER_CARD, CHAMFER_INTENT


async def interpret(request, scope_context, client=None):
    calls = 0
    def admit(provider, model):
        nonlocal calls
        if calls:
            raise AIError("The edge interpretation request limit was reached.")
        calls += 1
    client = client or ModelClient(before_request=admit)
    result = await asyncio.wait_for(dispatch_agent(client, validate=CHAMFER_INTENT.validate_python,
        stage="machinist", agent_card=CHAMFER_CARD,
        user=json.dumps(dict(request=request.prompt, editing_existing=bool(request.feature_id), scope=scope_context)),
        images=[(image.media_type, image.decoded) for image in request.images],
        max_tokens=min(get_settings().agent_max_tokens, 1500)), timeout=60)
    return result.payload
