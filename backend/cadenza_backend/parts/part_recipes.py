"""Compile a bounded recipe privately; persistent IDs belong to the feature compiler."""
from cadenza_backend.design.design_commands import compile_source_command
from cadenza_backend.state.ledger_store import apply_patch
from cadenza_contracts.design_commands import DesignCommand
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.part_commands import PartCreate, PartCreationStep, LocalLinearPattern, LocalCircularPattern, validate_recipe


def compile_part_recipe(source: Ledger, request: PartCreate, *, feature_ids: dict[str, str] | None = None) -> Ledger:
    if source.features or source.assembly is not None or request.creation_version != 3:
        raise ValueError("Recipes require an empty independent source and version 3")
    steps = [op for op in request.operations if isinstance(op, PartCreationStep)]
    if len(steps) != len(request.operations):
        raise ValueError("Every recipe operation must be a creation step")
    validate_recipe(steps)
    identities: dict[str, str] = {}
    for step in steps:
        operation = step.feature.model_dump(mode="json")
        if isinstance(step.feature, (LocalLinearPattern, LocalCircularPattern)):
            operation["target_feature"] = identities[operation.pop("target_local_id")]
        command = DesignCommand.model_validate(dict(message_id=request.message_id,
            base_revision=request.base_revision, ledger_id=source.project_id, operations=[operation]))
        patches = compile_source_command(source, command)
        candidate = apply_patch(source, patches).ledger
        added = {f.id for f in candidate.features} - {f.id for f in source.features}
        if len(added) != 1:
            raise ValueError("Each recipe step must create exactly one feature")
        identities[step.local_id] = added.pop()
        source = candidate
    if feature_ids is not None:
        feature_ids.update(identities)
    return source
