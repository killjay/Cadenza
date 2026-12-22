"""Versioned editable projects; compiled artifacts are rebuilt on open."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

from cadenza_contracts.ledger import Ledger, FilletFeature, ChamferFeature
from cadenza_contracts.references import validate_references


class ProjectDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_version: Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15] = 1
    name: str = Field(min_length=1, max_length=200)
    primary_ledger_id: str
    ledgers: dict[str, Ledger]
    history: list[dict[str, Ledger]] = Field(default_factory=list)
    redo: list[dict[str, Ledger]] = Field(default_factory=list)

    @field_validator("document_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Project document version must be an integer.")
        return value

    @model_validator(mode="after")
    def validate_snapshots(self) -> ProjectDocument:
        for snapshot in [self.ledgers, *self.history, *self.redo]:
            if self.primary_ledger_id not in snapshot:
                raise ValueError("Missing primary ledger")
            revision = snapshot[self.primary_ledger_id].revision
            for lid, ledger in snapshot.items():
                if ledger.project_id != lid or ledger.revision != revision:
                    raise ValueError("Inconsistent ledger identity or snapshot revision")
                if ledger.engine_recipe is not None and (self.document_version < 15 or lid != self.primary_ledger_id):
                    raise ValueError("Saved engine intent requires the primary ledger and project document version 15")
                if self.document_version < 14 and has_edge_version(ledger, 7):
                    raise ValueError("Rounded rectangular rim references require project document version 14")
                if self.document_version < 13 and has_edge_version(ledger, 6):
                    raise ValueError("Rectangular rim references require project document version 13")
                if self.document_version < 12 and has_edge_version(ledger, 5):
                    raise ValueError("Hollow edge references require project document version 12")
                if self.document_version < 11 and has_modifier(ledger, "hollow_post_bore"):
                    raise ValueError("Post bores require project document version 11")
                if self.document_version < 10 and has_modifier(ledger, "hollow_floor_boss"):
                    raise ValueError("Mounting posts require project document version 10")
                if self.document_version < 9 and has_modifier(ledger, "hollow_floor_hole"):
                    raise ValueError("Floor holes require project document version 9")
                if self.document_version < 8 and has_modifier(ledger, "hollow"):
                    raise ValueError("Hollow features require project document version 8")
                if self.document_version < 7 and has_revolve_identity(ledger):
                    raise ValueError("Revolve corner identities require project document version 7")
                if self.document_version < 6 and has_edge_version(ledger, 3):
                    raise ValueError("Profile edge references require project document version 6")
                if self.document_version < 5 and has_pattern_edge(ledger):
                    raise ValueError("Pattern edge references require project document version 5")
                if self.document_version < 4 and has_modifier(ledger, "chamfer"):
                    raise ValueError("Chamfers require project document version 4")
                if self.document_version < 3 and has_modifier(ledger, "fillet"):
                    raise ValueError("Edge modifiers require project document version 3")
                if self.document_version == 1 and ledger.assembly and any(j.target_a.mode == "planar_face" for j in ledger.assembly.joints):
                    raise ValueError("Planar attachments require project document version 2.")
                validate_references(ledger.model_dump(mode="json"), snapshot)
        return self


def load_document(raw: dict[str, Any]) -> ProjectDocument:
    """Accept versions 1-15 or an explicit legacy single-ledger JSON document."""
    data = deepcopy(raw)
    if "document_version" not in data and data.get("schema_version") == 1:
        ledger = Ledger.model_validate(data)
        data = {"document_version": 1, "name": ledger.metadata.name,
                "primary_ledger_id": ledger.project_id, "ledgers": {ledger.project_id: data}}
    return ProjectDocument.model_validate(data)


def has_modifier(ledger: Ledger, kind: Literal["hollow_post_bore", "fillet", "chamfer", "hollow", "hollow_floor_hole", "hollow_floor_boss"]) -> bool:
    return any(f.kind == kind for f in ledger.features) or bool(ledger.assembly and
        any(f.kind == kind for p in ledger.assembly.parts for f in p.features))


def has_pattern_edge(ledger: Ledger) -> bool:
    return has_edge_version(ledger, 2)


def has_edge_version(ledger: Ledger, version: int) -> bool:
    groups = [ledger.features, *(p.features for p in ledger.assembly.parts)] if ledger.assembly else [ledger.features]
    return any(isinstance(f, (FilletFeature, ChamferFeature)) and f.parameters.edge.version == version for group in groups for f in group)


def has_revolve_identity(ledger: Ledger) -> bool:
    groups = [ledger.features, *(p.features for p in ledger.assembly.parts)] if ledger.assembly else [ledger.features]
    return has_edge_version(ledger, 4) or any(f.kind == "revolve" and f.parameters.corner_ids is not None
        for group in groups for f in group)


def document_version(snapshots: list[dict[str, Ledger]]) -> Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]:
    if any(l.engine_recipe is not None for snapshot in snapshots for l in snapshot.values()):
        return 15
    if any(has_edge_version(l, 7) for snapshot in snapshots for l in snapshot.values()):
        return 14
    if any(has_edge_version(l, 6) for snapshot in snapshots for l in snapshot.values()):
        return 13
    if any(has_edge_version(l, 5) for snapshot in snapshots for l in snapshot.values()):
        return 12
    if any(has_modifier(l, "hollow_post_bore") for snapshot in snapshots for l in snapshot.values()):
        return 11
    if any(has_modifier(l, "hollow_floor_boss") for snapshot in snapshots for l in snapshot.values()):
        return 10
    if any(has_modifier(l, "hollow_floor_hole") for snapshot in snapshots for l in snapshot.values()):
        return 9
    if any(has_modifier(l, "hollow") for snapshot in snapshots for l in snapshot.values()):
        return 8
    if any(has_revolve_identity(l) for snapshot in snapshots for l in snapshot.values()):
        return 7
    if any(has_edge_version(l, 3) for snapshot in snapshots for l in snapshot.values()):
        return 6
    if any(has_pattern_edge(l) for snapshot in snapshots for l in snapshot.values()):
        return 5
    if any(has_modifier(l, "chamfer") for snapshot in snapshots for l in snapshot.values()):
        return 4
    if any(has_modifier(l, "fillet") for snapshot in snapshots for l in snapshot.values()):
        return 3
    return 2 if any(l.assembly and any(j.target_a.mode == "planar_face" for j in l.assembly.joints)
                    for snapshot in snapshots for l in snapshot.values()) else 1
