"""The Draftsman — blueprint §3. Initial generation.

Turns a description (and, later, an uploaded sketch) into the first set of
ledger features. Where the Machinist edits an existing part, the Draftsman
creates one from nothing.

One deliberate design decision: **the model does not invent feature ids.** The
ledger's ids must match `^feat_[a-z0-9_]{1,60}$` and must be unique, and asking a
model to satisfy a regex across a list it is generating in one pass is a
needless source of validation failures. The model supplies a human name; the
server mints the id with the contract's own `new_feature_id()`. Uniqueness then
comes from the minting function rather than from the model's diligence.

Vision (sketch upload, blueprint §3) IS implemented. An image reaches the model
as an ordinary content block via `ModelClient`, which routes the call to a
vision-capable provider. The agent boundary is unchanged by its presence, which
is the property ARCHITECTURE.md §4 predicted: "a different input, the same
output schema". Nothing downstream of `run_draftsman` knows or cares whether the
features came from a sentence or a photograph.

What vision does NOT change is the ceiling. The feature vocabulary is still
box/cylinder/hole/gear, so anything outside it must be declined via
`needs_clarification` rather than approximated — ARCHITECTURE.md §1, "there is
no path where the user gets a silently wrong part".

The test is the FORM, not the medium. A photograph whose subject is already in
the vocabulary — a disc, a plate, a shaft, a spur gear — builds at an assumed
scale with every dimension marked low-confidence; a photograph of an arbitrary
object is declined. Scoping that rule to *drawings* was a bug: a photo of a gear
was refused for being a photo, while the identical part in a drawing built. What
remains out of scope is reconstruction — nothing here turns pixels into a mesh.

That ceiling rule lives in `DRAFTSMAN_SYSTEM`, not in the vision block, because
it is a property of the vocabulary and not of the input. "Make me a gear" typed
into the composer hits it exactly as hard as a gear drawing does, and for a
while only the drawing was caught — the sentence quietly got a plain disc back.
"""

from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter, ValidationError

from cadenza_backend.contracts_bridge import (
    AIContext,
    Assumption,
    Feature,
    Ledger,
    Placement,
    new_feature_id,
)
from cadenza_backend.agents.runtime.model_client import AIError, ModelClient
from cadenza_contracts.parameters import Relationships
from cadenza_backend.agents.draftsman.draftsman_card import DraftedFeature, DraftsmanOutput, DRAFTSMAN_OUTPUT_SCHEMA, draftsman_system, get_card

_feature_adapter: TypeAdapter[Feature] = TypeAdapter(Feature)


def build_draftsman_user_message(prompt: str, has_images: bool = False) -> str:
    if has_images:
        return (
            "The attached image(s) are the specification for the part.\n\n"
            f"WHAT THE USER TYPED ALONGSIDE THEM:\n{prompt or '(nothing)'}\n\n"
            "Read the drawing, reconcile it with any text above, and emit the ordered "
            "feature list that builds this part. Put every number you were not "
            "explicitly given into `assumptions`."
        )
    return (
        f"PART DESCRIPTION:\n{prompt}\n\n"
        "Emit the ordered feature list that builds this part."
    )


def _to_contract_features(drafted: list[DraftedFeature]) -> list[Feature]:
    """Mint ids and validate each drafted feature against the contract's union."""
    features: list[Feature] = []
    name_to_id: dict[str, str] = {}
    for item in drafted:
        fid = new_feature_id(item.name or item.kind)
        
        # Build map for target_feature resolution
        if item.name:
            name_to_id[item.name.lower()] = fid
        
        # Resolve target_feature if present
        if "target_feature" in item.parameters:
            target = item.parameters["target_feature"]
            if target and not target.startswith("feat_"):
                # try to resolve by name
                if target.lower() in name_to_id:
                    item.parameters["target_feature"] = name_to_id[target.lower()]
        
        payload: dict[str, Any] = {
            "id": fid,
            "kind": item.kind,
            "name": item.name,
            "parameters": item.parameters,
            "placement": Placement(**item.placement).model_dump()
            if item.placement
            else Placement().model_dump(),
            "ai_context": AIContext(original_intent=item.original_intent or None).model_dump(),
        }
        # `hole` pins operation to "subtract" in the contract, so passing it
        # explicitly would be rejected as a mismatch if the model said "add".
        if item.kind != "hole":
            payload["operation"] = item.operation

        try:
            features.append(_feature_adapter.validate_python(payload))
        except ValidationError as exc:
            raise AIError(
                f"Draftsman emitted a feature that is not buildable "
                f"({item.kind} '{item.name}'): {exc}"
            ) from exc
    return features


async def run_draftsman(
    prompt: str,
    *,
    ledger: Ledger | None = None,
    images: list[tuple[str, bytes]] | None = None,
    client: ModelClient | None = None,
) -> tuple[list[Feature], DraftsmanOutput]:
    """Generate the initial feature list. Returns (contract features, raw output)."""
    from cadenza_backend.agents.runtime.protocol import dispatch_agent
    
    client = client or ModelClient()
    has_images = bool(images)

    card = get_card(has_images)

    try:
        result = await dispatch_agent(client, validate=DraftsmanOutput.model_validate,
            stage="draftsman", agent_card=card,
            user=build_draftsman_user_message(prompt, has_images), images=images)
        output = result.payload
    except ValidationError as exc:
        raise AIError(f"Draftsman returned an unusable payload: {exc}") from exc

    if output.needs_clarification and not output.features:
        return [], output

    features = _to_contract_features(output.features)
    if output.relationships is not None:
        names: dict[str, list[str]] = {}
        for feature in features:
            names.setdefault(feature.name, []).append(feature.id)
        try:
            for binding in output.relationships.get("bindings", []):
                matches = names.get(binding["feature_id"], [])
                if len(matches) != 1:
                    raise ValueError("Each relationship binding must name exactly one drafted feature")
                binding["feature_id"] = matches[0]
            output.relationships = Relationships.model_validate(output.relationships).model_dump(mode="json")
            # Evaluate now so callers outside the graph receive resolved features too.
            features = Ledger.model_validate({"features": features, "relationships": output.relationships}).features
        except (ValueError, KeyError, TypeError) as exc:
            raise AIError(f"Draftsman emitted invalid relationships: {exc}") from exc
    return features, output


def parse_assumptions(items: list[dict[str, Any]]) -> list[Assumption]:
    """Best-effort coercion — a malformed assumption is dropped, never fatal.

    Assumptions are advisory UI badges. Failing a build because the model wrote
    confidence as "high" instead of 0.8 would trade a real result for a cosmetic one.
    """
    out: list[Assumption] = []
    for item in items:
        try:
            out.append(Assumption.model_validate(item))
        except ValidationError:
            continue
    return out
