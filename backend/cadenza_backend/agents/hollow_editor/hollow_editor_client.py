"""Hollow Editor dispatch."""
from cadenza_backend.agents.hollow_editor.hollow_editor_card import CARD, INTENT
from cadenza_backend.agents.runtime.hollow_client import interpret_hollow


async def interpret(request, scope_context, client=None):
    return await interpret_hollow(request, scope_context, client, CARD, INTENT)
