"""Shared part creation and feature edit response schemas."""
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from cadenza_contracts.design_commands import AddHole, GeneralCommandOperation
from cadenza_contracts.part_commands import PartCreationStep, validate_recipe
from cadenza_backend.agents.runtime.intent_assumptions import IntentAssumption


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid")


def validate_explicit_creation(raw):
    if isinstance(raw, dict):
        for op in raw.get("operations", []) if isinstance(raw.get("operations", []), list) else []:
            if not isinstance(op, dict) or op.get("op") not in ("add_feature", "add_revolve", "add_gear"):
                continue
            placement = op.get("placement")
            if not isinstance(placement, dict) or not {"origin", "rotation_deg"} <= placement.keys():
                raise ValueError("Creation must specify source-local origin and rotation explicitly")
            if op.get("kind") == "hole":
                params = op.get("parameters")
                if not isinstance(params, dict) or "through" not in params:
                    raise ValueError("Specify blind or through hole explicitly")


class Proposal(_Result):
    kind: Literal["proposal"]
    description: str = Field(min_length=1, max_length=500)
    operations: list[GeneralCommandOperation] = Field(min_length=1, max_length=32)
    assumptions: list[IntentAssumption] = Field(default_factory=list, max_length=8)

    @model_validator(mode="before")
    @classmethod
    def explicit_creation(cls, raw):
        validate_explicit_creation(raw)
        return raw

    @model_validator(mode="after")
    def normalize_through_holes(self):
        for operation in self.operations:
            if isinstance(operation, AddHole) and operation.parameters.through:
                operation.parameters.depth = None
        return self


class Clarification(_Result):
    kind: Literal["clarification"]
    question: str = Field(min_length=1, max_length=1000)


class Unsupported(_Result):
    kind: Literal["unsupported"]
    reason: str = Field(min_length=1, max_length=1000)


class RecipeProposal(_Result):
    kind: Literal["proposal"]
    description: str = Field(min_length=1, max_length=500)
    operations: list[PartCreationStep] = Field(min_length=1, max_length=32)
    assumptions: list[IntentAssumption] = Field(default_factory=list, max_length=8)

    @model_validator(mode="before")
    @classmethod
    def explicit_creation(cls, raw):
        if isinstance(raw, dict) and isinstance(raw.get("operations"), list):
            validate_explicit_creation({"operations": [step.get("feature") for step in raw["operations"] if isinstance(step, dict)]})
        return raw

    @model_validator(mode="after")
    def valid_recipe(self):
        validate_recipe(self.operations)
        for step in self.operations:
            if isinstance(step.feature, AddHole) and step.feature.parameters.through:
                step.feature.parameters.depth = None
        return self


Intent = Annotated[Union[Proposal, Clarification, Unsupported], Field(discriminator="kind")]


INTENT = TypeAdapter(Intent)


RECIPE_INTENT = TypeAdapter(Annotated[Union[RecipeProposal, Clarification, Unsupported], Field(discriminator="kind")])
