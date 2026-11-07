"""Source-relative input-edge identity; no kernel ordinals or frozen dimensions."""
from typing import Annotated, Literal
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, model_validator
from cadenza_contracts.surface_reference import SURFACE_ROLES
from cadenza_contracts.profiles import EntityId
from cadenza_contracts.revolve import CornerId

FeatureId = Annotated[str, Field(pattern=r"^feat_[a-z0-9_]{1,60}$")]
Radius = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Width = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]


class EdgeFaceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature_id: FeatureId
    feature_kind: Literal["box", "cylinder", "hole"]
    operation: Literal["add", "subtract"]
    role: str

    @model_validator(mode="after")
    def supported(self):
        if self.role not in SURFACE_ROLES[self.feature_kind] or self.operation != ("subtract" if self.feature_kind == "hole" else "add"):
            raise ValueError("Unsupported edge face anchor")
        return self


class EdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    input_after_feature_id: FeatureId
    faces: tuple[EdgeFaceAnchor, EdgeFaceAnchor]
    curve: Literal["line", "circle"]

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 1)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_validator(mode="after")
    def distinct(self):
        keys = [(f.feature_id, f.role) for f in self.faces]
        if keys[0] >= keys[1]:
            raise ValueError("Edge anchors must be distinct and canonically ordered")
        return self


class PatternBoreAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature_id: FeatureId
    feature_kind: Literal["hole"] = "hole"
    operation: Literal["subtract"] = "subtract"
    role: Literal["bore"] = "bore"
    pattern_feature_id: FeatureId
    pattern_kind: Literal["linear_pattern", "circular_pattern"]
    occurrence_index: int = Field(strict=True, ge=0, le=31)


def anchor_key(anchor):
    return (anchor.feature_id, anchor.role, getattr(anchor, "pattern_feature_id", ""),
            getattr(anchor, "pattern_kind", ""), getattr(anchor, "occurrence_index", -1),
            getattr(anchor, "profile_id", ""), getattr(anchor, "entity_id", None) or "",
            getattr(anchor, "segment", ()), anchor.feature_kind, anchor.operation)


class PatternEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[2] = 2
    input_after_feature_id: FeatureId
    faces: tuple[PatternBoreAnchor | EdgeFaceAnchor, PatternBoreAnchor | EdgeFaceAnchor]
    curve: Literal["circle"] = "circle"

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 2)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_validator(mode="after")
    def supported(self):
        bores = [a for a in self.faces if isinstance(a, PatternBoreAnchor)]
        if len(bores) != 1 or any(a.role in ("bore", "lateral_face") for a in self.faces if not isinstance(a, PatternBoreAnchor)):
            raise ValueError("A pattern rim requires one patterned bore and one supporting plane")
        if anchor_key(self.faces[0]) >= anchor_key(self.faces[1]):
            raise ValueError("Edge anchors must be distinct and canonically ordered")
        return self


class ExtrusionFaceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature_id: FeatureId
    feature_kind: Literal["extrude"] = "extrude"
    operation: Literal["add"] = "add"
    role: Literal["top_face", "bottom_face", "side_x_pos", "side_x_neg", "side_y_pos", "side_y_neg", "lateral_face", "bore"]
    profile_id: FeatureId
    entity_id: EntityId | None = None

    @model_validator(mode="after")
    def supported(self):
        if (self.entity_id is None) != (self.role in ("top_face", "bottom_face")):
            raise ValueError("Extrusion caps have no entity; walls require their profile entity")
        return self


class ProfileEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[3] = 3
    input_after_feature_id: FeatureId
    faces: tuple[ExtrusionFaceAnchor, ExtrusionFaceAnchor]
    curve: Literal["line", "circle"]

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 3)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_validator(mode="after")
    def supported(self):
        a, b = self.faces
        if (a.feature_id, a.profile_id) != (b.feature_id, b.profile_id) or anchor_key(a) >= anchor_key(b):
            raise ValueError("Profile edge anchors must be distinct, ordered and owned by one extrusion/profile")
        caps = [f for f in self.faces if f.entity_id is None]
        walls = [f for f in self.faces if f.entity_id is not None]
        if self.curve == "circle":
            valid = len(caps) == 1 and len(walls) == 1 and walls[0].role in ("bore", "lateral_face")
        else:
            valid = (len(caps) == 1 and len(walls) == 1 and walls[0].role.startswith("side_") or
                len(walls) == 2 and a.entity_id == b.entity_id and
                {a.role[:6], b.role[:6]} == {"side_x", "side_y"})
        if not valid:
            raise ValueError("Choose a rectangular edge or a full circular profile rim")
        return self


class RevolveFaceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature_id: FeatureId
    feature_kind: Literal["revolve"] = "revolve"
    operation: Literal["add"] = "add"
    role: Literal["annular_face", "lateral_face", "bore"]
    segment: tuple[CornerId, CornerId]

    @model_validator(mode="after")
    def ordered(self):
        if self.segment[0] >= self.segment[1]:
            raise ValueError("Segment endpoints must be distinct and canonically ordered")
        return self


class RevolveEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[4] = 4
    input_after_feature_id: FeatureId
    faces: tuple[RevolveFaceAnchor, RevolveFaceAnchor]
    curve: Literal["circle"] = "circle"
    corner_id: CornerId
    corner_class: Literal["convex", "concave"]

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 4)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_validator(mode="after")
    def supported(self):
        a, b = self.faces
        if (a.feature_id != b.feature_id or anchor_key(a) >= anchor_key(b)
                or set(a.segment) & set(b.segment) != {self.corner_id}
                or {a.role, b.role} not in ({"annular_face", "bore"}, {"annular_face", "lateral_face"})):
            raise ValueError("A revolve edge requires adjacent radial/axial segments at one corner")
        return self


class HollowFaceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature_id: FeatureId
    feature_kind: Literal["hollow", "hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore"]
    operation: Literal["add", "subtract", "modify"]
    role: Literal["outer_wall", "inner_wall", "opening_rim", "inner_floor", "outer_floor", "post_side", "post_top", "bore_side"]

    @model_validator(mode="after")
    def owner_role(self):
        operation, roles = {
            "hollow": ("modify", {"outer_wall", "inner_wall", "opening_rim", "inner_floor", "outer_floor"}),
            "hollow_floor_hole": ("subtract", {"bore_side"}),
            "hollow_floor_boss": ("add", {"post_side", "post_top"}),
            "hollow_post_bore": ("subtract", {"bore_side"}),
        }[self.feature_kind]
        if self.operation != operation or self.role not in roles:
            raise ValueError("Hollow edge anchor kind, operation and role must agree")
        return self


class HollowEdgeReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[5] = 5
    input_after_feature_id: FeatureId
    hollow_feature_id: FeatureId
    faces: tuple[HollowFaceAnchor, HollowFaceAnchor]
    curve: Literal["circle"] = "circle"

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 5)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value

    @model_validator(mode="after")
    def supported(self):
        a, b = self.faces
        if anchor_key(a) >= anchor_key(b):
            raise ValueError("Edge anchors must be distinct and canonically ordered")
        pair = {(x.feature_kind, x.role) for x in self.faces}
        valid = pair in (
            {("hollow", "outer_wall"), ("hollow", "opening_rim")},
            {("hollow", "inner_wall"), ("hollow", "opening_rim")},
            {("hollow_floor_hole", "bore_side"), ("hollow", "inner_floor")},
            {("hollow_floor_hole", "bore_side"), ("hollow", "outer_floor")},
            {("hollow_floor_boss", "post_side"), ("hollow_floor_boss", "post_top")},
            {("hollow_post_bore", "bore_side"), ("hollow_floor_boss", "post_top")},
        )
        if (not valid or any(x.feature_kind == "hollow" and x.feature_id != self.hollow_feature_id for x in self.faces)
                or a.feature_kind == b.feature_kind and a.feature_id != b.feature_id):
            raise ValueError("Choose a supported circular hollow rim, hole opening or post top")
        return self


class _RectangularRimFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_after_feature_id: FeatureId
    stock_feature_id: FeatureId
    hollow_feature_id: FeatureId
    opening_role: Literal["top_face", "bottom_face", "side_x_pos", "side_x_neg", "side_y_pos", "side_y_neg"]
    perimeter: Literal["outer", "inner"]
    curve: Literal["rectangular_loop"] = "rectangular_loop"

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("version", 6)) is not int:
            raise ValueError("Edge reference version must be an integer")
        return value


class RectangularRimReference(_RectangularRimFields):
    version: Literal[6] = 6


class RoundedRectangularRimReference(_RectangularRimFields):
    version: Literal[7] = 7


def _default_version(value):
    return {"version": 1, **value} if isinstance(value, dict) else value


AnyEdgeReference = Annotated[EdgeReference | PatternEdgeReference | ProfileEdgeReference | RevolveEdgeReference | HollowEdgeReference | RectangularRimReference | RoundedRectangularRimReference, Field(discriminator="version"), BeforeValidator(_default_version)]
_edge_reference = TypeAdapter(AnyEdgeReference)


def parse_edge_reference(value) -> EdgeReference | PatternEdgeReference | ProfileEdgeReference | RevolveEdgeReference | HollowEdgeReference | RectangularRimReference | RoundedRectangularRimReference:
    return _edge_reference.validate_python(value)


class FilletParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    radius: Radius
    edge: AnyEdgeReference

    @model_validator(mode="after")
    def single_edge(self):
        if self.edge.version == 6:
            raise ValueError("Rectangular opening perimeters support chamfer only")
        return self


class ChamferParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    width: Width
    edge: AnyEdgeReference
