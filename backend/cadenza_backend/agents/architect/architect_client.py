"""Architect request preparation and dispatch."""
import json
from pydantic import ValidationError

from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_backend.agents.runtime.protocol import dispatch_agent
from cadenza_backend.contracts_bridge import Ledger
from cadenza_backend.agents.architect.architect_card import ArchitectOutput, ArchitectReply, get_card
from cadenza_backend.agents.runtime.design_schemas import Clarification


def _validate_reply(raw: dict) -> ArchitectReply:
    try:
        if raw.get("kind") == "clarification":
            result = Clarification.model_validate(raw)
            if not result.question.strip():
                raise AIError("The Architect returned an empty question.")
            return result
        return ArchitectOutput.model_validate(raw)
    except ValidationError as exc:
        raise AIError("The Architect returned an invalid routing decision or question.") from exc


async def run_architect(prompt: str, ledger: Ledger, client: ModelClient, has_target: bool = False,
                        *, images: list[tuple[str, bytes]] | None = None,
                        all_ledgers: dict[str, Ledger] | None = None,
                        active_ledger_ids: list[str] | None = None) -> ArchitectReply:
    
    documents = all_ledgers if all_ledgers is not None else {ledger.project_id: ledger}
    selected = {lid: documents[lid] for lid in (active_ledger_ids or []) if lid in documents}
    selected = selected or {ledger.project_id: ledger}
    user_context = {
        "instruction": prompt, "has_target": has_target, "primary_ledger_id": ledger.project_id,
        "active_ledger_ids": active_ledger_ids or [],
        "current_ledgers": {lid: doc.model_dump(mode="json") for lid, doc in selected.items()},
        "available_ledgers": {lid: {"name": doc.metadata.name, "is_assembly": doc.assembly is not None,
                                    "feature_count": len(doc.features)} for lid, doc in documents.items()},
    }
    if ledger.engine_recipe is not None and ledger.assembly is not None:
        user_context["saved_engine"] = ledger.engine_recipe.dimensions.model_dump()
    
    card = get_card()
    
    result = await dispatch_agent(client, validate=_validate_reply,
        stage="architect",
        agent_card=card,
        user=json.dumps(user_context),
        images=images,
    )
    
    return result.payload
