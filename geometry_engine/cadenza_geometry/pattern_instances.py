"""Construction identities for the admitted, single-row/full-circle hole patterns."""
import math
from build123d import GeomType, Location
from OCP.BRepAdaptor import BRepAdaptor_Surface  # pyright: ignore[reportAttributeAccessIssue] -- installed native binding lacks this stub
from cadenza_contracts.patterns import MAX_PATTERN_COUNT, MAX_PATTERN_COPIES
from cadenza_geometry.frames import pattern_locations, to_world


def hole_instances(plan, pattern):
    seed = plan.by_id(pattern.p["target_feature"])
    patterns = [f for f in plan.features if f.kind in ("linear_pattern", "circular_pattern")]
    if (seed is None or seed.kind != "hole" or seed.operation != "subtract"
        or seed.is_rotated or seed.relative_to or pattern.is_rotated or pattern.relative_to
        or pattern.operation != "subtract" or seed.index >= pattern.index
        or not 2 <= pattern.p["count"] <= MAX_PATTERN_COUNT
        or sum(f.p["count"] - 1 for f in patterns) > MAX_PATTERN_COPIES
        or sum(f.p["target_feature"] == seed.id for f in patterns) != 1):
        raise ValueError("Choose one supported pattern of unrotated holes with a unique seed.")
    if pattern.kind == "linear_pattern":
        if (pattern.origin != (0, 0, 0) or tuple(pattern.p["axis"]) not in ((1,0,0),(-1,0,0),(0,1,0),(0,-1,0))
            or not 0 < pattern.p["spacing"] <= 1e9 or pattern.p.get("count_2", 1) != 1):
            raise ValueError("Hole finishing supports single-row X/Y patterns only.")
    elif pattern.kind != "circular_pattern" or (tuple(pattern.p.get("axis", (0,0,1))) != (0,0,1)
        or pattern.p["sweep_angle"] != 360 or pattern.origin[2] != 0
        or math.hypot(seed.origin[0]-pattern.origin[0], seed.origin[1]-pattern.origin[1]) <= 1e-7):
        raise ValueError("Hole finishing supports full-circle source Z patterns only.")
    transforms = [Location(), *pattern_locations(pattern, plan)]
    return seed, [(i, transform, to_world(transform, seed.origin)) for i, transform in enumerate(transforms)]


def full_bore(face, position, radius):
    """Match a full inward cylinder, not a seam, split arc or equal-radius neighbour."""
    if face.geom_type != GeomType.CYLINDER:
        return False
    axis = face.axis_of_rotation
    if axis is None or abs(abs(axis.direction.Z)-1) > 1e-7:
        return False
    if math.hypot(axis.position.X-position[0], axis.position.Y-position[1]) > 1e-5 or abs(BRepAdaptor_Surface(face.wrapped).Cylinder().Radius()-radius) > 1e-5:
        return False
    box = face.bounding_box()
    normal, center = face.normal_at(), face.center()
    return (box.size.Z > 1e-5 and normal.X*(center.X-position[0]) + normal.Y*(center.Y-position[1]) < 0
        and math.isclose(face.area, 2*math.pi*radius*box.size.Z, rel_tol=1e-6, abs_tol=1e-7))


def finished_occurrences(plan, pattern):
    """Active modifiers only; native build verifies and retains their actual surfaces."""
    result = {}
    for feature in plan.features:
        if feature.kind not in ("fillet", "chamfer") or feature.p["edge"]["version"] != 2:
            continue
        anchor = next(a for a in feature.p["edge"]["faces"] if "pattern_feature_id" in a)
        if anchor["pattern_feature_id"] != pattern.id:
            continue
        index = anchor["occurrence_index"]
        if index in result:
            raise ValueError("Only one rim of each patterned hole can be finished.")
        plane = next(a for a in feature.p["edge"]["faces"] if "pattern_feature_id" not in a)
        # Admitted holes are source-Z and support top/bottom primitive planes only.
        if plane["role"] not in ("top_face", "bottom_face"):
            raise ValueError("The patterned hole opening is unsupported.")
        result[index] = (plane["role"], feature.p["radius" if feature.kind == "fillet" else "width"])
    return result
