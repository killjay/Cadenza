"""Architect card and its reply contract."""
from typing import Literal

from cadenza_backend.agents.runtime.core import AgentCard
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from cadenza_backend.agents.runtime.design_schemas import Clarification



class BOMItem(BaseModel):
    name: str = Field(description="Name of the part")
    is_standard: bool = Field(description="True if this is a standard catalog part (e.g. fastener), False if custom geometry")
    description: str = Field(description="Description or requirements for the part")


class SavedEngineUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    piston_diameter: float | None = Field(default=None, strict=True, allow_inf_nan=False)
    stroke: float | None = Field(default=None, strict=True, allow_inf_nan=False)
    clarify: Literal["piston_diameter", "stroke", "dimension"] | None = None


class ArchitectOutput(BaseModel):
    is_assembly: bool = Field(description="True if the prompt describes an assembly with multiple parts, False for a single continuous part")
    is_edit: bool = Field(description="True if this is modifying existing geometry, False if creating new")
    creates_assembly_parts: bool = Field(default=False, description="True if creating an assembly or group with at least one new source part")
    engine_update: SavedEngineUpdate | None = Field(default=None, description="Edit only piston diameter or stroke on the saved engine")
    bom: list[BOMItem] = Field(default_factory=list, description="Bill of Materials for the assembly. Empty if not an assembly.")
    summary: str = Field(description="Brief explanation of the architectural decision")


ArchitectReply = ArchitectOutput | Clarification


def get_card() -> AgentCard:
    sys_prompt = (
        "You are the CADenza Architect. Decide how to fulfill the user's request. "
        "If they are asking for an assembly with multiple discrete parts (e.g., 'a box with a lid and 4 screws', 'a robotic arm joint'), "
        "set is_assembly=true and generate a BOM. "
        "If they are just asking for a single continuous shape (e.g., 'a plate with a hole', 'a bracket'), set is_assembly=false. "
        "If they are changing an existing feature or placement (or have clicked a specific target), set is_edit=true. "
        "Use the supplied current_ledgers and available_ledgers to distinguish existing geometry from requested additions. "
        "An attached drawing can specify an edit, a new part or an assembly; its presence alone does not mean creation. "
        "Use images as drawing evidence, including part identities and dimensions in the BOM; do not invent unreadable dimensions. "
        "For a new assembly or a new group of parts in an existing assembly, set is_assembly=true and is_edit=false. "
        "For edits to existing dimensions or placements, set is_edit=true. "
        "Set creates_assembly_parts=true for a new assembly or group that requires creating new source parts, "
        "including a short brief with missing dimensions. Set it false for single parts and reuse-only placement. "
        "When saved_engine is present and the entire request edits its piston diameter or stroke, "
        "set is_edit=true and return engine_update with only the requested values converted to mm. "
        "When a required value, unit or target dimension is missing or ambiguous, return a clarification "
        "with kind=clarification and one focused question. Never substitute a default for a missing edit. "
        "Set engine_update=null for other requests, including creation and mixed edits."
    )
    card = AgentCard(
        name="architect", id="architect",
        system_prompt=sys_prompt,
        output_schema={"type": "object", **TypeAdapter(ArchitectReply).json_schema()}
    )
    return card
