"""Opt-in discovery and bounded edge/perimeter commands."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator
from cadenza_contracts.edge_reference import AnyEdgeReference, FeatureId, Radius, Width


class AddFillet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["add_fillet"] = "add_fillet"
    name: str = Field(min_length=1, max_length=100)
    radius: Radius
    edge: AnyEdgeReference

    @model_validator(mode="after")
    def single_edge(self):
        if self.edge.version == 6:
            raise ValueError("Rectangular opening perimeters support chamfer only")
        return self


class UpdateFillet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["update_fillet"] = "update_fillet"
    feature_id: FeatureId
    radius: Radius


class AddChamfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["add_chamfer"] = "add_chamfer"
    name: str = Field(min_length=1, max_length=100)
    width: Width
    edge: AnyEdgeReference


class UpdateChamfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["update_chamfer"] = "update_chamfer"
    feature_id: FeatureId
    width: Width


class ChamferCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.chamfer.capabilities"] = "design.chamfer.capabilities"
    message_id: str = Field(min_length=1, max_length=200)


class ChamferCapabilitiesResponse(ChamferCapabilitiesRequest):
    session_id: str
    version: Literal[1] = 1
    operations: tuple[Literal["chamfer"]] = ("chamfer",)
    mode: Literal["equal_distance"] = "equal_distance"


class EdgeCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.edge.capabilities"] = "design.edge.capabilities"
    message_id: str = Field(min_length=1, max_length=200)
    version: Literal[1, 2, 3, 4, 5, 6, 7] = 1

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Edge capability version must be an integer")
        return value

    @model_serializer(mode="wrap")
    def serialize_version(self, handler):
        result = handler(self)
        if self.version == 1 and "session_id" not in result:
            result.pop("version", None)
        if self.version == 1:
            result.pop("reference_versions", None)
            result.pop("pattern_classes", None)
        elif "session_id" in result:
            result["reference_versions"] = list(range(1, self.version + 1))
        if self.version < 4:
            result.pop("revolve_classes", None)
        if self.version < 5:
            result.pop("hollow_classes", None)
            result.pop("max_hollow_finishes", None)
        if self.version < 6:
            result.pop("rectangular_rims", None)
        if self.version < 3:
            result.pop("profile_classes", None)
        return result


class RectangularRimCapability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operations: tuple[Literal["chamfer"]] | tuple[Literal["fillet"], Literal["chamfer"]] = ("chamfer",)
    selection: Literal["complete_perimeter"] = "complete_perimeter"


class EdgeCapabilitiesResponse(EdgeCapabilitiesRequest):
    session_id: str
    curves: tuple[Literal["line"], Literal["circle"]] = ("line", "circle")
    operations: tuple[Literal["fillet"]] = ("fillet",)
    reference_versions: tuple[Literal[1], Literal[2]] | tuple[Literal[1], Literal[2], Literal[3]] | tuple[Literal[1], Literal[2], Literal[3], Literal[4]] | tuple[Literal[1], Literal[2], Literal[3], Literal[4], Literal[5]] | tuple[Literal[1], Literal[2], Literal[3], Literal[4], Literal[5], Literal[6]] | tuple[Literal[1], Literal[2], Literal[3], Literal[4], Literal[5], Literal[6], Literal[7]] = (1, 2)
    pattern_classes: tuple[Literal["linear_row"], Literal["circular_full"]] = ("linear_row", "circular_full")
    revolve_classes: tuple[Literal["rectilinear_full"]] = ("rectilinear_full",)
    profile_classes: tuple[Literal["rectangle"], Literal["circle"]] = ("rectangle", "circle")
    hollow_classes: tuple[Literal["cup_rims"], Literal["floor_hole_openings"], Literal["post_tops"], Literal["post_bore_entrances"]] = ("cup_rims", "floor_hole_openings", "post_tops", "post_bore_entrances")
    max_hollow_finishes: Literal[8] = 8
    rectangular_rims: RectangularRimCapability = Field(default_factory=RectangularRimCapability)

    @model_validator(mode="after")
    def reference_ceiling(self):
        expected = (1, 2, 3, 4, 5, 6, 7) if self.version == 7 else (1, 2, 3, 4, 5, 6) if self.version == 6 else (1, 2, 3, 4, 5) if self.version == 5 else (1, 2, 3, 4) if self.version == 4 else (1, 2, 3) if self.version == 3 else (1, 2)
        if "reference_versions" in self.model_fields_set and self.reference_versions != expected:
            raise ValueError("Edge reference versions must match the capability version")
        self.reference_versions = expected
        operations = ("fillet", "chamfer") if self.version == 7 else ("chamfer",)
        if "rectangular_rims" in self.model_fields_set and self.rectangular_rims.operations != operations:
            raise ValueError("Rectangular rim operations must match the capability version")
        self.rectangular_rims = RectangularRimCapability(operations=operations)
        return self


class EdgeCandidatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.edge.candidates"] = "design.edge.candidates"
    message_id: str = Field(min_length=1, max_length=200)
    ledger_id: str = Field(min_length=1, max_length=200)
    base_revision: int = Field(strict=True, ge=0)
    reference_version: Literal[1, 2, 3, 4, 5, 6, 7] = 1

    @field_validator("reference_version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_serializer(mode="wrap")
    def serialize_version(self, handler):
        result = handler(self)
        if self.reference_version == 1:
            result.pop("reference_version", None)
        return result


class EdgeCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str
    label: str
    reference: AnyEdgeReference
    points: list[tuple[float, float, float]] = Field(min_length=2, max_length=256)


class EdgeCandidatesResponse(EdgeCandidatesRequest):
    session_id: str
    candidates: list[EdgeCandidate] = Field(max_length=512)
