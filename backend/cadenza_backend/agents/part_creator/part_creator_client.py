"""Versioned part creation input construction and dispatch."""
import json
from dataclasses import replace

from cadenza_backend.agents.runtime.design_intents import request_intent
from cadenza_backend.agents.feature_editor.feature_editor_card import CARD, INTENT
from cadenza_backend.agents.part_creator.part_creator_card import RECIPE_CARD, RECIPE_INTENT


async def interpret(request, ledger, client=None, *, creation_version=1):
    if creation_version == 3:
        context = json.dumps(dict(request=request.prompt, mode="new_part", name=ledger.metadata.name,
            creation_version=3, allowed_kinds=["box", "cylinder", "hole", "revolve", "gear", "linear_pattern", "circular_pattern"],
            max_operations=32, max_pattern_copies=128), allow_nan=False)
        card = RECIPE_CARD
    else:
        context = json.dumps(dict(request=request.prompt, mode="new_part", name=ledger.metadata.name,
            creation_version=creation_version, allowed_kinds=["box", "cylinder", "hole"] + (["revolve", "gear"] if creation_version == 2 else []), max_operations=32), allow_nan=False)
        card = replace(CARD, system_prompt=CARD.system_prompt + "\nNEW PART MODE: create exactly one independent source. " +
            ("Version 2 permits add_feature box/cylinder/hole, add_revolve and add_gear; first add additive stock. "
             if creation_version == 2 else "Only add_feature box/cylinder/hole operations are allowed; first add an additive box/cylinder. ") +
            "No existing IDs, references, patterns, extrusion, assemblies, or existing-feature mutations. "
            "Clarify missing critical dimensions. Dependent features can be added after Apply.")
    card = replace(card, system_prompt=card.system_prompt + "\nFulfill the complete source request with the advertised creation operations. "
        "If a requested feature cannot be included, return clarification or unsupported; do not propose a partial part and defer required features until after Apply. "
        "Keep description at most 500 characters; preserve requested dimensions and all features in operations.")
    return await request_intent(request, context, card, RECIPE_INTENT if creation_version == 3 else INTENT, client)
