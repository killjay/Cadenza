"""Hollow Intents route selection and response types."""
from cadenza_backend.agents.hollow_editor.hollow_editor_card import Proposal, INTENT, CARD
from cadenza_backend.agents.hollow_editor.hollow_editor_client import interpret as _hollow_editor
from cadenza_backend.agents.floor_hole_editor.floor_hole_editor_card import FloorHoleProposal, FLOOR_INTENT, FLOOR_CARD
from cadenza_backend.agents.floor_hole_editor.floor_hole_editor_client import interpret as _floor_hole_editor
from cadenza_backend.agents.mounting_post_editor.mounting_post_editor_card import FloorBossProposal, BOSS_INTENT, BOSS_CARD
from cadenza_backend.agents.mounting_post_editor.mounting_post_editor_client import interpret as _mounting_post_editor
from cadenza_backend.agents.post_bore_editor.post_bore_editor_card import PostBoreProposal, BORE_INTENT, BORE_CARD
from cadenza_backend.agents.post_bore_editor.post_bore_editor_client import interpret as _post_bore_editor


async def interpret(request, scope_context, client=None, *, floor_hole=False):
    run = _floor_hole_editor if floor_hole else _hollow_editor
    return await run(request, scope_context, client)


interpret_boss = _mounting_post_editor
interpret_post_bore = _post_bore_editor
