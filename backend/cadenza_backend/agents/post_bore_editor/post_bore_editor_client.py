"""Post Bore Editor dispatch."""
from cadenza_backend.agents.post_bore_editor.post_bore_editor_card import BORE_CARD, BORE_INTENT
from cadenza_backend.agents.runtime.hollow_client import interpret_hollow


async def interpret(request, scope_context, client=None):
    return await interpret_hollow(request, scope_context, client, BORE_CARD, BORE_INTENT)
