"""Librarian card and its reply contract."""
from cadenza_backend.agents.runtime.core import AgentCard
from pydantic import BaseModel, Field
from typing import Any



class CatalogQuery(BaseModel):
    category: str | None = Field(default=None, description="e.g., 'Fastener'")
    type: str | None = Field(default=None, description="e.g., 'Hexagon Head Bolt'")
    parameters: dict[str, Any] = Field(default_factory=dict, description="e.g., {'thread': 'M10'}")


class LibrarianOutput(BaseModel):
    queries: list[CatalogQuery] = Field(description="Queries to run against the catalog")
    summary: str = Field(description="Summary of the catalog search strategy")


def get_card() -> AgentCard:
    sys_prompt = (
        "You are the CADenza Librarian. The user wants to add standard parts (like bolts, nuts, washers) "
        "to their assembly. Extract their requirements into a set of precise queries. \n"
        "Available categories: 'Fastener'. Available types: 'Hexagon Head Bolt', 'Plain Washer', 'Hexagon Nut'. \n"
        "Key parameters for fasteners include 'thread' (e.g., 'M10') and 'length' (e.g., 50)."
    )
    card = AgentCard(
        name="librarian", id="librarian",
        system_prompt=sys_prompt,
        output_schema=LibrarianOutput.model_json_schema()
    )
    return card
