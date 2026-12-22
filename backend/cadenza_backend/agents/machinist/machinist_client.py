"""The Machinist — blueprint §3 and §5. The "point & speak" editor.

Receives the current ledger, the user's instruction, and the semantic context
produced by the reverse spatial lookup; returns a strict RFC 6902 patch.

This is the one agent that mutates the single source of truth, so the whole
design is about making a wrong answer *impossible to apply silently* rather than
merely unlikely:

  * The API enforces the payload shape (forced tool use) — the model cannot
    reply with prose that some regex has to rescue.
  * The payload is re-validated against the architect's `AgentPatchOutput`.
  * The patch is then applied by `ledger_store.apply_patch`, which re-validates
    the resulting ledger and refuses to keep a partial application.

Three independent checks, because the model is the least trustworthy component
in the loop and the ledger is the most important.
"""

from __future__ import annotations

from cadenza_backend.config import get_settings
from cadenza_backend.contracts_bridge import AgentPatchOutput, Ledger
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient

# --------------------------------------------------------------------------- #
# output schema
# --------------------------------------------------------------------------- #
#
# Hand-written rather than generated from `AgentPatchOutput.model_json_schema()`
# on purpose: pydantic emits `$defs`/`anyOf` chains and a bare `{}` for the
# `Any`-typed `value` field, which is exactly the part of a patch op that most
# needs a human-readable description for the model. The pydantic model remains
# the validator; this is the instruction.

from cadenza_backend.agents.machinist.machinist_card import MACHINIST_OUTPUT_SCHEMA, MACHINIST_SYSTEM, get_card


def build_machinist_user_message(
    ledgers: dict[str, Ledger],
    prompt: str,
    semantic_context: str,
) -> str:
    ledgers_json = "\n\n".join(f"LEDGER {lid}:\n{l.model_dump_json(indent=2)}" for lid, l in ledgers.items())
    return (
        f"CURRENT LEDGERS:\n{ledgers_json}\n\n"
        f"WHAT THE USER SELECTED:\n{semantic_context}\n\n"
        f"USER INSTRUCTION:\n{prompt}\n\n"
        "Emit the JSON Patch that carries out this instruction. You MUST specify the `ledger_id` in each patch operation if there are multiple ledgers."
    )


async def run_machinist(
    ledgers: dict[str, Ledger],
    prompt: str,
    semantic_context: str,
    *,
    client: ModelClient | None = None,
    all_ledgers: dict[str, Ledger] | None = None,
    images: list[tuple[str, bytes]] | None = None,
) -> AgentPatchOutput:
    """Call the model and return a validated patch payload.

    Raises `AIError` if the model fails, refuses, or returns a payload that does
    not satisfy `AgentPatchOutput`.
    """
    from cadenza_backend.agents.runtime.protocol import dispatch_agent
    
    settings = get_settings()
    client = client or ModelClient()

    card = get_card(images)

    def validate(raw):
        try:
            return AgentPatchOutput.model_validate(raw)
        except ValueError as exc:
            raise AIError(f"Machinist returned a payload that failed contract validation: {exc}") from exc

    result = await dispatch_agent(client, validate=validate,
        stage="machinist",
        agent_card=card,
        user=build_machinist_user_message(ledgers, prompt, semantic_context),
        effort=settings.machinist_effort,
        images=images,
        context={"ledgers": ledgers, "all_ledgers": all_ledgers if all_ledgers is not None else ledgers}
    )

    return result.payload
