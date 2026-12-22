"""Shared dispatch for versioned creation and source feature intents."""
import asyncio
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.config import get_settings
from cadenza_backend.agents.feature_editor.feature_editor_card import CARD
from cadenza_backend.agents.part_creator.part_creator_card import RECIPE_CARD
from cadenza_backend.agents.runtime.design_schemas import INTENT, RECIPE_INTENT, Proposal, RecipeProposal, Clarification, Unsupported, validate_explicit_creation


PROMPT_TIMEOUT_S = 60


MAX_CONTEXT_BYTES = 200_000


async def request_intent(request, context, card, adapter, client):
    if len(context.encode("utf-8")) > MAX_CONTEXT_BYTES:
        raise AIError("This source is too large for a targeted prompt. Use direct controls or a smaller source.")
    calls = 0
    def admit(provider, model):
        nonlocal calls
        if calls >= 1:
            raise AIError("The interpretation request limit was reached. Revise the request and try again.")
        calls += 1
    # A fresh client owns this turn's budget; injected clients are offline test doubles.
    client = client or ModelClient(before_request=admit)
    result = await asyncio.wait_for(dispatch_agent(client, validate=adapter.validate_python,
        stage="machinist", agent_card=card,
        user=context, images=[(image.media_type, image.decoded) for image in request.images],
        max_tokens=min(get_settings().agent_max_tokens, 8000)), timeout=PROMPT_TIMEOUT_S)
    return result.payload


async def interpret(request, ledger, client=None, *, new_part=False, creation_version=1,
                    face_context=None, scope_context=None):
    if new_part:
        from cadenza_backend.agents.part_creator.part_creator_client import interpret as create_part
        return await create_part(request, ledger, client, creation_version=creation_version)
    from cadenza_backend.agents.feature_editor.feature_editor_client import interpret as edit_features
    return await edit_features(request, ledger, client, face_context=face_context, scope_context=scope_context)
