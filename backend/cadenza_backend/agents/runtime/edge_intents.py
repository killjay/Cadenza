"""Edge Intents route selection and response types."""
from cadenza_backend.agents.edge_editor.edge_editor_card import Proposal, INTENT, CARD
from cadenza_backend.agents.edge_editor.edge_editor_client import interpret as _edge_editor
from cadenza_backend.agents.chamfer_editor.chamfer_editor_card import ChamferProposal, CHAMFER_INTENT, CHAMFER_CARD
from cadenza_backend.agents.chamfer_editor.chamfer_editor_client import interpret as _chamfer_editor


async def interpret(request, scope_context, client=None, *, operation="fillet"):
    run = _chamfer_editor if operation == "chamfer" else _edge_editor
    return await run(request, scope_context, client)
