"""Feature editor input construction and dispatch."""
import json
from dataclasses import replace

from cadenza_backend.agents.runtime.design_intents import request_intent
from cadenza_contracts.feature_capabilities import feature_capabilities, RevolveCapability
from cadenza_contracts.revolve import revolve_reason
from cadenza_contracts.gear_authoring import gear_reason
from cadenza_contracts.patterns import PATTERN_KINDS, actual_radius, pattern_reason, DIRECTIONS
from cadenza_backend.agents.feature_editor.feature_editor_card import CARD, INTENT


async def interpret(request, ledger, client=None, *, face_context=None, scope_context=None):
    features = []
    for feature in ledger.features:
        data = feature.model_dump(mode="json")
        if feature.kind == "gear":
            data["gear_limitation"] = gear_reason(data, ledger.model_dump(mode="json"))
        if feature.kind == "revolve":
            data["revolve_limitation"] = revolve_reason(data)
        if feature.kind == "profile":
            data["parameters"].pop("solution", None)
        if feature.kind in PATTERN_KINDS:
            data["pattern_limitation"] = pattern_reason(data, ledger.model_dump(mode="json"))
            if feature.kind == "circular_pattern":
                data["parameters"].pop("radius", None)
                seed = next((f for f in ledger.features if f.id == feature.parameters.target_feature), None)
                if seed:
                    data["actual_radius_read_only"] = actual_radius(data, seed.model_dump(mode="json"))
        features.append(data)
    context = json.dumps(dict(request=request.prompt, feature_id=request.feature_id,
        ledger_id=ledger.project_id, scope="source", features=features, selected_face=face_context, edit_scope=scope_context,
        relationships=ledger.relationships.model_dump(mode="json"),
        capabilities=[c.model_dump(mode="json") for c in feature_capabilities()],
        revolve_capability=RevolveCapability().model_dump(mode="json"),
        pattern_capabilities=dict(count_includes_seed=True, count_min=2, count_max=32,
            copy_budget=128, directions=list(DIRECTIONS), radius_mode="seed_position")), allow_nan=False)
    card = CARD
    if request.source_chat:
        card = replace(CARD, system_prompt=CARD.system_prompt + "\nSOURCE CHAT MODE overrides the pinned-feature requirement: "
            "resolve the user's intended feature from the current source and conversation, not from list order. "
            "Propose either additions OR changes to exactly one existing eligible feature. Never mix them. "
            "Ask which feature when ambiguous; the user need not visit Properties. Preserve unrelated features. "
            "Respect edit_scope.chosen_feature_id from an explicit answer. For an unambiguous follow-up such as "
            "'that hole', use edit_scope.applied_feature_id only when compatible. Explicit references take precedence. "
            "edit_scope.pattern_counts maps seed IDs to total instances. Never treat one copy as the entire pattern. "
            "Changing a pattern seed changes every copy: establish one versus all mounting holes before a seed edit; "
            "keep the centre bore separate. Individual pattern copies cannot be edited independently. "
            "Specialized face/edge/hollow edits still need their explicit selection workflow. "
            "A request for a separate part must set task.new_source_name, never fuse hardware into this source. "
            "Clarification questions and unsupported reasons may be at most 1000 characters; descriptions stay at 500.")
    if face_context:
        card = replace(CARD, system_prompt=CARD.system_prompt + "\nSELECTED FACE: server-validated source-local context. "
            "edit_feature mode permits only changes to the pinned feature, never additions. "
            "add_on_face mode permits only add_feature box/cylinder/hole on this planar face, never patterns or existing-feature edits. "
            "Place the origin on the selected trimmed face and align the construction direction with its normal. "
            "Ask for missing placement, dimensions, cut depth/through and asymmetric feature orientation. "
            "A click identifies a face, not a requested feature center. Do not assume the click is the new origin. "
            "Do not invent a tangent frame or infer rectangle rotation from the normal alone. "
            "Unsupported constructions need clarification or an unsupported response, not a fallback.")
    return await request_intent(request, context, card, INTENT, client)
