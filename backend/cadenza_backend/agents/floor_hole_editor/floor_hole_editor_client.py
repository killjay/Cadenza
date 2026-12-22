"""Floor Hole Editor dispatch."""
from cadenza_backend.agents.floor_hole_editor.floor_hole_editor_card import FLOOR_CARD, FLOOR_INTENT
from cadenza_backend.agents.runtime.hollow_client import interpret_hollow


async def interpret(request, scope_context, client=None):
    return await interpret_hollow(request, scope_context, client, FLOOR_CARD, FLOOR_INTENT)
