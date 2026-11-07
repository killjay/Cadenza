"""Inward hollowing of one primitive with a source-relative opening."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from cadenza_contracts.edge_reference import EdgeFaceAnchor, FeatureId

Thickness = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
HoleDiameter = Annotated[float, Field(strict=True, gt=0, le=1e9, allow_inf_nan=False)]
FloorOffset = Annotated[float, Field(strict=True, ge=-1e9, le=1e9, allow_inf_nan=False)]


class FloorHoleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diameter: HoleDiameter
    center_uv: tuple[FloorOffset, FloorOffset]


class HollowFloorHoleParameters(FloorHoleSettings):
    hollow_feature_id: FeatureId


class AddHollowFloorHole(HollowFloorHoleParameters):
    op: Literal["add_hollow_floor_hole"] = "add_hollow_floor_hole"
    name: str = Field(min_length=1, max_length=100)


class UpdateHollowFloorHole(FloorHoleSettings):
    op: Literal["update_hollow_floor_hole"] = "update_hollow_floor_hole"
    feature_id: FeatureId


class HollowFloorTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    hollow_feature_id: FeatureId


class FloorBossSettings(FloorHoleSettings):
    height: Annotated[float, Field(strict=True, gt=0, le=1e9, allow_inf_nan=False)]


class HollowFloorBossParameters(FloorBossSettings):
    hollow_feature_id: FeatureId


class AddHollowFloorBoss(HollowFloorBossParameters):
    op: Literal["add_hollow_floor_boss"] = "add_hollow_floor_boss"
    name: str = Field(min_length=1, max_length=100)


class UpdateHollowFloorBoss(FloorBossSettings):
    op: Literal["update_hollow_floor_boss"] = "update_hollow_floor_boss"
    feature_id: FeatureId


class HollowBossTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    hollow_feature_id: FeatureId


class PostBoreSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diameter: HoleDiameter
    mode: Literal["blind", "to_floor"]
    depth: HoleDiameter | None = None

    @model_validator(mode="after")
    def depth_matches_mode(self):
        if (self.mode == "blind") != (self.depth is not None):
            raise ValueError("Blind bores require depth; To inner floor derives depth and requires null")
        return self


class HollowPostBoreParameters(PostBoreSettings):
    post_feature_id: FeatureId


class AddHollowPostBore(HollowPostBoreParameters):
    op: Literal["add_hollow_post_bore"] = "add_hollow_post_bore"
    name: str = Field(min_length=1, max_length=100)


class UpdateHollowPostBore(PostBoreSettings):
    op: Literal["update_hollow_post_bore"] = "update_hollow_post_bore"
    feature_id: FeatureId


class PostBoreTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    post_feature_id: FeatureId


class PostBoreCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.post_bore.capabilities"] = "design.post_bore.capabilities"
    message_id: str = Field(min_length=1, max_length=200)


class PostBoreCapabilitiesResponse(PostBoreCapabilitiesRequest):
    session_id: str
    version: Literal[1] = 1
    operations: tuple[Literal["add_hollow_post_bore"], Literal["update_hollow_post_bore"]] = ("add_hollow_post_bore", "update_hollow_post_bore")
    modes: tuple[Literal["blind"], Literal["to_floor"]] = ("blind", "to_floor")
    owner_kinds: tuple[Literal["hollow_floor_boss"]] = ("hollow_floor_boss",)
    max_bores: Literal[16] = 16
    one_per_post: Literal[True] = True
    preserves_floor: Literal[True] = True


class HollowBossCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.hollow_boss.capabilities"] = "design.hollow_boss.capabilities"
    message_id: str = Field(min_length=1, max_length=200)


class HollowBossCapabilitiesResponse(HollowBossCapabilitiesRequest):
    session_id: str
    version: Literal[1] = 1
    operations: tuple[Literal["add_hollow_floor_boss"], Literal["update_hollow_floor_boss"]] = ("add_hollow_floor_boss", "update_hollow_floor_boss")
    mode: Literal["solid_floor_post"] = "solid_floor_post"
    source_kinds: tuple[Literal["box"], Literal["cylinder"]] = ("box", "cylinder")
    max_posts: Literal[16] = 16


class HollowHoleCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.hollow_hole.capabilities"] = "design.hollow_hole.capabilities"
    message_id: str = Field(min_length=1, max_length=200)


class HollowHoleCapabilitiesResponse(HollowHoleCapabilitiesRequest):
    session_id: str
    version: Literal[1] = 1
    operations: tuple[Literal["add_hollow_floor_hole"], Literal["update_hollow_floor_hole"]] = ("add_hollow_floor_hole", "update_hollow_floor_hole")
    mode: Literal["through_floor"] = "through_floor"
    source_kinds: tuple[Literal["box"], Literal["cylinder"]] = ("box", "cylinder")
    max_holes: Literal[16] = 16


class HollowOpeningReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    input_after_feature_id: FeatureId
    face: EdgeFaceAnchor

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Opening version must be an integer")
        return value

    @model_validator(mode="after")
    def supported(self):
        face = self.face
        if (face.operation != "add" or face.feature_kind not in ("box", "cylinder")
                or (face.feature_kind == "cylinder" and face.role not in ("top_face", "bottom_face"))
                or self.input_after_feature_id != face.feature_id):
            raise ValueError("Choose a planar opening on one additive box or cylinder")
        return self


class HollowParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thickness: Thickness
    direction: Literal["inward"] = "inward"
    opening: HollowOpeningReference


class AddHollow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["add_hollow"] = "add_hollow"
    name: str = Field(min_length=1, max_length=100)
    thickness: Thickness
    opening: HollowOpeningReference


class UpdateHollow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["update_hollow"] = "update_hollow"
    feature_id: FeatureId
    thickness: Thickness


class HollowCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["design.hollow.capabilities"] = "design.hollow.capabilities"
    message_id: str = Field(min_length=1, max_length=200)


class HollowCapabilitiesResponse(HollowCapabilitiesRequest):
    session_id: str
    version: Literal[1] = 1
    operations: tuple[Literal["add_hollow"], Literal["update_hollow"]] = ("add_hollow", "update_hollow")
    direction: Literal["inward"] = "inward"
    source_kinds: tuple[Literal["box"], Literal["cylinder"]] = ("box", "cylinder")
    max_openings: Literal[1] = 1


def hollow_source_reason(features, opening):
    """Authoring admission; resolved/native validation is still required."""
    live = [f for f in features if not f.get("suppressed")]
    if len(live) != 1:
        return "Hollowing requires one solid box or cylinder without other active features."
    source = live[0]
    face = opening["face"]
    p = source.get("parameters", {})
    if (source["id"] != face["feature_id"] or source["kind"] != face["feature_kind"]
            or source.get("operation", "add") != "add" or p.get("draft_angle", 0) or p.get("through", False)
            or source.get("placement", {}).get("relative_to") or source.get("targets")):
        return "Choose an undrafted additive box or cylinder with an explicit placement."
    return None


def floor_detail_reason(features, hollow_id, *, adding_kind=None):
    finishes = [f for f in features if f["kind"] in ("fillet", "chamfer") and f["parameters"]["edge"].get("version") in (5, 6, 7)]
    if finishes and adding_kind:
        return "Remove the edge finishes before adding another floor hole, post or bore; existing details can still be edited."
    if sum(not f.get("suppressed") for f in finishes) > 8:
        return "Up to 8 active hollow edge finishes are supported."
    if finishes:
        start = features.index(finishes[0])
        if any(f["kind"] in ("hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore") for f in features[start:]):
            return "Floor details must precede all hollow edge finish definitions."
    live = [f for f in features if not f.get("suppressed")]
    live = [f for f in live if f not in finishes]
    if len(live) < 2 or live[1]["kind"] != "hollow" or live[1]["id"] != hollow_id:
        return "Choose the active Hollow feature of one supported source part."
    reason = hollow_source_reason(live[:1], live[1]["parameters"]["opening"])
    if reason:
        return reason
    kinds = {"hollow_floor_hole": "floor holes", "hollow_floor_boss": "mounting posts", "hollow_post_bore": "post bores"}
    posts = {f["id"]: f for f in live[2:] if f["kind"] == "hollow_floor_boss"}
    for feature in live[2:]:
        owner = posts.get(feature["parameters"].get("post_feature_id")) if feature["kind"] == "hollow_post_bore" else feature
        if feature["kind"] not in kinds or not owner or owner["parameters"].get("hollow_feature_id") != hollow_id:
            return "Only floor holes, mounting posts and their bores may follow this Hollow feature."
    for kind, label in kinds.items():
        if sum(f["kind"] == kind for f in live[2:]) + int(adding_kind == kind) > 16:
            return f"Up to 16 active {label} are supported."
    return None


def floor_hole_reason(features, hollow_id, *, adding=False):
    return floor_detail_reason(features, hollow_id, adding_kind="hollow_floor_hole" if adding else None)


def post_bore_reason(features, post_id, *, adding=False):
    post = next((f for f in features if f["id"] == post_id), None)
    if not post or post["kind"] != "hollow_floor_boss" or post.get("suppressed"):
        return "Choose an active mounting post."
    if adding and any(f["kind"] == "hollow_post_bore" and f["parameters"]["post_feature_id"] == post_id for f in features):
        return "This post already has a bore. Edit or restore that bore."
    return floor_detail_reason(features, post["parameters"]["hollow_feature_id"], adding_kind="hollow_post_bore" if adding else None)
