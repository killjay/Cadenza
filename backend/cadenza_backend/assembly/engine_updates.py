"""Stage an identity-preserving update to a saved engine recipe."""
from pydantic import ValidationError

from cadenza_backend.assembly.engine_demonstrator import engine_plan
from cadenza_backend.parts.part_recipes import compile_part_recipe
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.ledger import EngineDimensions, Ledger, Placement
from cadenza_contracts.parameters import Relationships
from cadenza_contracts.part_commands import PartCreate


def _recipe_features(source, planned, revision):
    identities = {}
    command = PartCreate(message_id="engine_recipe", base_revision=revision, name=planned.name,
                         creation_version=3, operations=planned.steps)
    compiled = compile_part_recipe(Ledger(project_id=source.project_id, revision=revision), command,
                                   feature_ids=identities)
    by_id = {feature.id: feature for feature in compiled.features}
    return {key: by_id[identity] for key, identity in identities.items()}


def _geometry(feature):
    data = feature.model_dump(exclude={"id", "name", "ai_context"})
    if feature.kind == "revolve":
        data["parameters"].pop("corner_ids", None)
    return data


def stage_engine_update(session, *, piston_diameter=None, stroke=None):
    before = session.snapshot()
    root = before[session.primary_ledger_id]
    recipe, assembly = root.engine_recipe, root.assembly
    if recipe is None or assembly is None:
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "This project has no editable saved engine recipe.")
    old = recipe.dimensions
    supplied = {key: value for key, value in (("piston_diameter", piston_diameter), ("stroke", stroke))
                if value is not None}
    origins = {"piston_origin": "user"} if piston_diameter is not None else {}
    if stroke is not None:
        origins["stroke_origin"] = "user"
    try:
        dimensions = EngineDimensions.model_validate(old.model_dump() | supplied | origins)
    except ValidationError as exc:
        raise CadenzaError(ErrorCode.GEOMETRY_INVALID_PARAMETER,
                            "Use a piston diameter of 28–65 mm and a stroke of 12–42 mm.") from exc

    components = {component.id: component for component in assembly.components}
    managed_components = {binding.component_id for binding in recipe.bindings.values()}
    uses = {}
    for lid, ledger in before.items():
        if ledger.assembly:
            for component in ledger.assembly.components:
                uses.setdefault(component.sub_assembly_id, []).append((lid, component.id))
    if uses.get(root.project_id):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "The saved engine is used by another assembly. Remove that use before updating its recipe.")
    if any({joint.component_a, joint.component_b} & managed_components for joint in assembly.joints):
        raise CadenzaError(ErrorCode.BAD_MESSAGE, "An assembly joint uses an engine part. Restore the original engine placements before changing its recipe.")

    old_plan = engine_plan(old.piston_diameter, old.stroke)
    new_plan = engine_plan(dimensions.piston_diameter, dimensions.stroke)
    old_placements = {instance.source.key: Placement.model_validate(instance.placement.model_dump())
                      for instance in old_plan.instances}
    new_placements = {instance.source.key: Placement.model_validate(instance.placement.model_dump())
                      for instance in new_plan.instances}
    new_sources = {source.key: source for source in new_plan.sources}
    updates, resized, moved = {}, [], []

    for planned in old_plan.sources:
        key = planned.key
        binding = recipe.bindings[key]
        source = before.get(binding.source_id)
        component = components.get(binding.component_id)
        if (source is None or source.assembly is not None or component is None
                or component.sub_assembly_id != binding.source_id or component.placement != old_placements[key]
                or uses.get(binding.source_id) != [(root.project_id, binding.component_id)]):
            raise CadenzaError(ErrorCode.BAD_MESSAGE,
                                f"The saved engine binding for {planned.name} changed. Restore its original source and placement before updating the recipe.")

        expected = _recipe_features(source, planned, session.revision)
        if (binding.features.keys() != expected.keys()
                or [feature.id for feature in source.features] != [binding.features[key] for key in expected]
                or source.relationships != Relationships()
                or any(_geometry(feature) != _geometry(generated)
                       for feature, generated in zip(source.features, expected.values()))):
            raise CadenzaError(ErrorCode.BAD_MESSAGE,
                                f"The geometry of {source.metadata.name} has been edited. Restore the saved engine geometry before updating the recipe.")

        replacement = _recipe_features(source, new_sources[key], session.revision)
        features = []
        for accepted, local_id in zip(source.features, expected):
            generated = replacement[local_id]
            parameters = generated.parameters.model_copy(deep=True)
            if accepted.kind == "revolve":
                parameters.corner_ids = accepted.parameters.corner_ids
            features.append(accepted.model_copy(update={"parameters": parameters, "placement": generated.placement}))
        if features != source.features:
            updates[source.project_id] = source.model_copy(update={"features": features})
            resized.append(source.metadata.name)
        if component.placement != new_placements[key]:
            component.placement = new_placements[key]
            moved.append(component.name or source.metadata.name)

    if not resized and not moved:
        return None, f"The engine already has a {old.piston_diameter:g} mm piston and a {old.stroke:g} mm stroke.", []

    root.engine_recipe = recipe.model_copy(update={"dimensions": dimensions})
    updates[root.project_id] = root
    changes = []
    if dimensions.stroke != old.stroke:
        changes.append(f"stroke from {old.stroke:g} to {dimensions.stroke:g} mm")
    if dimensions.piston_diameter != old.piston_diameter:
        changes.append(f"piston diameter from {old.piston_diameter:g} to {dimensions.piston_diameter:g} mm")
    summary = "Change engine " + " and ".join(changes) + "."
    if dimensions.piston_diameter == old.piston_diameter:
        summary += f" Retain the {old.piston_diameter:g} mm piston diameter."
    if dimensions.stroke == old.stroke:
        summary += f" Retain the {old.stroke:g} mm stroke."
    checks = []
    if resized:
        checks.append("Geometry updated for " + ", ".join(resized) + ".")
    if moved:
        checks.append("Placement updated for " + ", ".join(moved) + ".")
    return session.stage(updates), summary, checks
