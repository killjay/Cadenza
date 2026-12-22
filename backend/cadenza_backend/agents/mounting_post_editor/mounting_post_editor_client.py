"""Mounting Post Editor dispatch."""
from cadenza_backend.agents.mounting_post_editor.mounting_post_editor_card import BOSS_CARD, BOSS_INTENT
from cadenza_backend.agents.runtime.hollow_client import interpret_hollow


async def interpret(request, scope_context, client=None):
    return await interpret_hollow(request, scope_context, client, BOSS_CARD, BOSS_INTENT)
