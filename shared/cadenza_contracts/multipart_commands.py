"""Bounded private part recipes and placement-only assembly creation."""
from typing import Annotated, Literal, Union

from pydantic import Field, model_serializer, model_validator

from cadenza_contracts.assembly_commands import AbsolutePlacement, Name, StrictModel
from cadenza_contracts.part_commands import PartCreationStep, LocalLinearPattern, LocalCircularPattern, validate_recipe

MAX_NEW_SOURCES = 8
MAX_STEPS = 24
MAX_TOTAL_STEPS = 96
MAX_INSTANCES = 16
MAX_COPIES = 128
MAX_BATCH_LEAVES = 64
MAX_BATCH_DEPTH = 3
MAX_WORK = 512
BATCH_TIMEOUT_S = 180
SourceKey = Annotated[str, Field(pattern=r"^source_[a-z][a-z0-9_]{0,47}$")]
InstanceKey = Annotated[str, Field(pattern=r"^instance_[a-z][a-z0-9_]{0,47}$")]
Identity = Annotated[str, Field(min_length=1, max_length=200)]


class InitializeTarget(StrictModel):
    mode: Literal["initialize"]
    name: Name


class AddGroupTarget(StrictModel):
    mode: Literal["add_group"]
    name: Name
    instance_name: Name
    placement: AbsolutePlacement


class ThreadedBoltRecipe(StrictModel):
    kind: Literal["bolt"]
    length: Annotated[float, Field(strict=True, ge=3, le=28)]


class ThreadedNutRecipe(StrictModel):
    kind: Literal["nut"]


class NewSource(StrictModel):
    key: SourceKey
    name: Name
    steps: list[PartCreationStep] = Field(max_length=MAX_STEPS)
    threaded_hardware: Annotated[Union[ThreadedBoltRecipe, ThreadedNutRecipe], Field(discriminator="kind")] | None = None

    @model_validator(mode="after")
    def recipe(self):
        if self.threaded_hardware is None:
            validate_recipe(self.steps)
        elif self.steps:
            raise ValueError("A threaded hardware source cannot contain other recipe steps")
        return self

    @model_serializer(mode="wrap")
    def legacy_shape(self, handler):
        result = handler(self)
        if self.threaded_hardware is None:
            result.pop("threaded_hardware", None)
        return result


class NewSourceRef(StrictModel):
    kind: Literal["new"]
    key: SourceKey


class ExistingSourceRef(StrictModel):
    kind: Literal["existing"]
    ledger_id: Identity


class PlannedInstance(StrictModel):
    key: InstanceKey
    name: Name
    source: Annotated[Union[NewSourceRef, ExistingSourceRef], Field(discriminator="kind")]
    placement: AbsolutePlacement


class MultipartMessage(StrictModel):
    version: Literal[1] = 1
    message_id: Identity


class MultipartPlan(StrictModel):
    target: Annotated[Union[InitializeTarget, AddGroupTarget], Field(discriminator="mode")]
    sources: list[NewSource] = Field(min_length=1, max_length=MAX_NEW_SOURCES)
    instances: list[PlannedInstance] = Field(min_length=1, max_length=MAX_INSTANCES)

    @model_validator(mode="after")
    def local_graph(self):
        for rows in (self.sources, self.instances):
            if len({r.key for r in rows}) != len(rows) or len({r.name.casefold() for r in rows}) != len(rows):
                raise ValueError("Use unique local keys and distinct names within each group")
        used = {i.source.key for i in self.instances if isinstance(i.source, NewSourceRef)}
        if used != {s.key for s in self.sources}:
            raise ValueError("Every new source must be placed; source references must exist")
        if sum(len(s.steps) for s in self.sources) > MAX_TOTAL_STEPS:
            raise ValueError("Multipart creation supports at most 96 recipe steps in total")
        copies = sum(step.feature.count - 1 for source in self.sources for step in source.steps
            if isinstance(step.feature, (LocalLinearPattern, LocalCircularPattern)))
        if copies > MAX_COPIES:
            raise ValueError("Multipart creation supports at most 128 generated pattern copies")
        return self


class MultipartCreate(MultipartPlan, MultipartMessage):
    type: Literal["design.multipart.create"] = "design.multipart.create"
    base_revision: int = Field(ge=0)
    primary_ledger_id: Identity


class MultipartCancel(MultipartMessage):
    type: Literal["design.multipart.cancel"] = "design.multipart.cancel"
    request_id: Identity


class MultipartCapabilitiesRequest(MultipartMessage):
    type: Literal["design.multipart.capabilities"] = "design.multipart.capabilities"


class MultipartCapabilitiesResponse(MultipartCapabilitiesRequest):
    session_id: str
    revision: int
    can_initialize: bool
    can_add_group: bool
    reason: str | None = None
    max_new_sources: Literal[8] = 8
    max_steps_per_source: Literal[24] = 24
    max_total_steps: Literal[96] = 96
    max_pattern_copies: Literal[128] = 128
    max_instances: Literal[16] = 16
    max_sources: Literal[32] = 32
    max_subassemblies: Literal[8] = 8
    max_components: Literal[32] = 32
    max_leaves: Literal[64] = 64
    max_depth: Literal[3] = 3
    max_expanded_work: Literal[512] = 512
    batch_timeout_s: Literal[180] = 180
    creation_version: Literal[3] = 3
    placement_only: Literal[True] = True


class MultipartStatus(MultipartMessage):
    type: Literal["design.multipart.status"] = "design.multipart.status"
    phase: Literal["admitted", "compiling", "building_source", "building_assembly", "verifying", "preview_ready", "cancelled", "failed"]
    completed_sources: int = Field(ge=0, le=MAX_NEW_SOURCES)
    total_sources: int = Field(ge=1, le=MAX_NEW_SOURCES)
    source_name: str | None = None


PLAN_TIMEOUT_S = 60
MAX_PLAN_CONTEXT_BYTES = 200_000
MAX_PLAN_TURNS = 4
MAX_PLAN_TOKENS = 16_000
MAX_PLAN_QUESTION_CHARS = 1000
PlanText = Annotated[str, Field(min_length=1, max_length=500)]


class MultipartPlanRequest(MultipartMessage):
    primary_ledger_id: Identity
    base_revision: int = Field(ge=0)


class PlacementFit(StrictModel):
    """Reviewed order along a positive assembly axis. Tolerances apply to the two facing limits."""
    lower: InstanceKey
    upper: InstanceKey
    axis: Literal["X", "Y", "Z"]
    movable: InstanceKey | None = None
    lower_tolerance: float | None = Field(default=None, ge=0, le=100000)
    upper_tolerance: float | None = Field(default=None, ge=0, le=100000)


class PlacementConflict(StrictModel):
    instances: list[InstanceKey] = Field(min_length=2, max_length=2)
    question: str = Field(min_length=1, max_length=1000)
    volume_mm3: float = Field(gt=0)


class MultipartPlanDecision(MultipartPlanRequest):
    type: Literal["design.multipart.plan.decision"] = "design.multipart.plan.decision"
    plan_id: Identity
    action: Literal["generate", "discard"]
    fit: PlacementFit | None = None


class MultipartPlanRevise(MultipartPlanRequest):
    type: Literal["design.multipart.plan.revise"] = "design.multipart.plan.revise"
    plan_id: Identity
    plan: MultipartPlan


class MultipartPromptCapabilitiesRequest(MultipartPlanRequest):
    type: Literal["design.multipart.prompt.capabilities"] = "design.multipart.prompt.capabilities"


class MultipartPromptCapabilitiesResponse(MultipartPromptCapabilitiesRequest):
    available: bool
    can_revise: bool = False
    vision_available: bool
    reason: str | None = None
    limits: MultipartCapabilitiesResponse
    max_turns: Literal[4] = MAX_PLAN_TURNS
    planning_timeout_s: Literal[60] = PLAN_TIMEOUT_S
    max_context_bytes: Literal[200000] = MAX_PLAN_CONTEXT_BYTES
    max_output_tokens: int = Field(gt=0, le=MAX_PLAN_TOKENS)


class MultipartAssumption(StrictModel):
    field: Annotated[str, Field(max_length=500)]
    value: Annotated[str, Field(max_length=500)] | int | float | bool | None
    basis: Annotated[str, Field(max_length=500)]
    confidence: float = Field(ge=0, le=1)


class MultipartPlanReady(StrictModel):
    kind: Literal["ready"] = "ready"
    plan: MultipartPlan
    description: PlanText
    summary: str = Field(min_length=1, max_length=4000)
    assumptions: list[MultipartAssumption] = Field(default_factory=list, max_length=8)
    limitations: list[PlanText] = Field(min_length=1, max_length=8)
    fixed_geometry: bool = False
    can_refine: bool = False
    conflict: PlacementConflict | None = None


class MultipartClarification(StrictModel):
    kind: Literal["clarification"] = "clarification"
    question: str = Field(min_length=1, max_length=MAX_PLAN_QUESTION_CHARS)
    hardware_suggestion: bool = False


class MultipartUnsupported(StrictModel):
    kind: Literal["unsupported"] = "unsupported"
    reason: PlanText


class MultipartPlanResponse(MultipartPlanRequest):
    type: Literal["design.multipart.plan"] = "design.multipart.plan"
    plan_id: Identity
    revised_from: Identity | None = None
    result: Annotated[Union[MultipartPlanReady, MultipartClarification, MultipartUnsupported], Field(discriminator="kind")]


class MultipartPlanningStatus(MultipartMessage):
    type: Literal["design.multipart.planning.status"] = "design.multipart.planning.status"
    phase: Literal["thinking", "ready", "clarification", "unsupported", "discarded", "cancelled", "failed"]
    plan_id: Identity | None = None
    assistant_mode: Literal["initialize", "add_group"] | None = None
