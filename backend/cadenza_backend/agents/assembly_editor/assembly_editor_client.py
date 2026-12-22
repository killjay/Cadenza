"""Assembly Editor request preparation and dispatch."""
import asyncio
import json
from cadenza_contracts.messages import AssemblyPrompt
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.config import get_settings
from cadenza_backend.agents.assembly_editor.assembly_editor_card import CARD, INTENT, Proposal, Clarification, Unsupported, PROMPT_TIMEOUT_S, MAX_CONTEXT_BYTES


async def interpret(request: AssemblyPrompt, context: dict, client: ModelClient | None = None):
    text = json.dumps({**context, "request": request.prompt, "target": request.target.model_dump(mode="json")}, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_CONTEXT_BYTES:
        raise AIError("Assembly context exceeds the bounded interpreter allowance")
    calls = 0
    def admit(provider, model):
        nonlocal calls
        if calls >= 1:
            raise AIError("Only one interpretation request is allowed")
        calls += 1
    client = client or ModelClient(before_request=admit)
    result = await asyncio.wait_for(dispatch_agent(client, validate=lambda raw: INTENT.validate_python(raw, strict=True),
        stage="machinist", agent_card=CARD,
        user=text, images=[(image.media_type, image.decoded) for image in request.images],
        max_tokens=min(get_settings().agent_max_tokens, 8000)), timeout=PROMPT_TIMEOUT_S)
    return result.payload
