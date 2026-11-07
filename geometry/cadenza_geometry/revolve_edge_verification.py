"""Bounded turned-profile facts and independent surviving-segment checks."""
import math
from typing import Literal, TypedDict

from build123d import GeomType
from cadenza_contracts.revolve import revolve_edges_reason
from cadenza_geometry.frames import feature_location


def revolve_chain(plan):
    if (not plan.features or plan.features[0].kind != "revolve"
            or any(f.kind not in ("fillet", "chamfer") or f.p["edge"]["version"] != 4 for f in plan.features[1:])):
        raise ValueError("Revolve finishing requires one turned source followed only by revolve edge finishes.")
    f = plan.features[0]
    reason = revolve_edges_reason(dict(kind=f.kind, operation=f.operation, parameters=f.p,
        placement=dict(relative_to=f.relative_to)))
    if reason or not f.p.get("corner_ids"):
        raise ValueError(reason or "Enable edge finishing to identify this revolve's corners.")
    return f


def segments(feature):
    points = feature.p["vertices"]
    ids = feature.p.get("corner_ids") or [f"unprepared_{i}" for i in range(len(points))]
    winding = 1 if sum(a[0]*b[1]-b[0]*a[1] for a, b in zip(points, points[1:]+points[:1])) > 0 else -1
    result = []
    for i, a in enumerate(points):
        j = (i+1) % len(points)
        b = points[j]
        dr, dy = b[0]-a[0], b[1]-a[1]
        plane = dy == 0
        normal = (0, -winding*(1 if dr > 0 else -1)) if plane else (winding*(1 if dy > 0 else -1), 0)
        result.append(dict(segment=tuple(sorted((ids[i], ids[j]))), ids=(ids[i], ids[j]), a=a, b=b,
            plane=plane, normal=normal, role="annular_face" if plane else "lateral_face" if normal[0] > 0 else "bore"))
    return result


class CornerFacts(TypedDict):
    radius: float
    axial: float
    corner_class: Literal["convex", "concave"]
    dr: int
    dy: int
    radial_length: float
    axial_length: float


def corner_facts(feature, corner_id) -> CornerFacts:
    ids, points = feature.p["corner_ids"], feature.p["vertices"]
    i = ids.index(corner_id)
    a, p, b = points[i-1], points[i], points[(i+1) % len(ids)]
    winding = sum(x[0]*y[1]-y[0]*x[1] for x, y in zip(points, points[1:]+points[:1]))
    cross = (p[0]-a[0])*(b[1]-p[1])-(p[1]-a[1])*(b[0]-p[0])
    radial, axial = (a, b) if a[1] == p[1] else (b, a)
    return CornerFacts(radius=p[0], axial=p[1], corner_class="convex" if winding*cross > 0 else "concave",
        dr=1 if radial[0] > p[0] else -1, dy=1 if axial[1] > p[1] else -1,
        radial_length=abs(radial[0]-p[0]), axial_length=abs(axial[1]-p[1]))


def finished_corners(plan):
    result = {}
    for f in plan.features[1:]:
        cid = f.p["edge"]["corner_id"]
        if cid in result:
            raise ValueError("A revolve corner can be finished only once.")
        result[cid] = f.p["radius" if f.kind == "fillet" else "width"]
    return result


def verify_revolve_segments(plan, solid):
    source = revolve_chain(plan)
    finished = finished_corners(plan)
    local = feature_location(source, plan).inverse() * solid
    if not local.is_valid or len(local.solids()) != 1:
        raise ValueError("Turned edge finishing must retain one valid connected solid.")
    from cadenza_geometry.provenance import probe_face
    faces = list(local.faces())
    used = set()
    for segment in segments(source):
        a, b = segment["a"], segment["b"]
        if not segment["plane"] and a[0] == 0:
            continue
        axis = 0 if segment["plane"] else 1
        direction = 1 if b[axis] > a[axis] else -1
        start = a[axis]+direction*finished.get(segment["ids"][0], 0)
        end = b[axis]-direction*finished.get(segment["ids"][1], 0)
        low, high = sorted((start, end))
        if direction*(end-start) <= 1e-6:
            raise ValueError("Edge finishes must leave a positive shoulder and cylindrical throat.")
        matches = []
        for i, face in enumerate(faces):
            fp = probe_face(face, i)
            circles = [e for e in face.edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
            if segment["plane"]:
                expected_area = math.pi*(high**2-low**2)
                radii = sorted(e.radius for e in circles)
                expected_radii = [low, high] if low > 1e-6 else [high]
                match = (fp.geom == "plane" and math.isclose(fp.sample[1], a[1], abs_tol=1e-6)
                    and math.isclose(fp.normal[1], segment["normal"][1], abs_tol=1e-6)
                    and len(radii) == len(expected_radii) and all(math.isclose(x, y, abs_tol=1e-5) for x, y in zip(radii, expected_radii)))
            else:
                expected_area = 2*math.pi*a[0]*(high-low)
                box = face.bounding_box()
                radial_normal = fp.normal[0]*fp.sample[0]+fp.normal[2]*fp.sample[2]
                match = (fp.geom == "cylinder" and fp.radius is not None and math.isclose(fp.radius, a[0], abs_tol=1e-6)
                    and len(circles) == 2 and all(math.isclose(e.radius, a[0], abs_tol=1e-6) for e in circles)
                    and math.isclose(box.min.Y, low, abs_tol=1e-5) and math.isclose(box.max.Y, high, abs_tol=1e-5)
                    and radial_normal*segment["normal"][0] > 0)
            if match and math.isclose(face.area, expected_area, rel_tol=1e-6, abs_tol=1e-6):
                matches.append(i)
        if len(matches) != 1 or matches[0] in used:
            raise ValueError("A turned shoulder or bore lost its expected nominal surface, span or opening.")
        used.add(matches[0])
    # Every remaining face must be one of the retained, separately verified finishes.
    if len(faces)-len(used) != len(finished):
        raise ValueError("The finished revolve contains unexpected or missing surfaces.")
    return dict(verified_segments=len(used), finished_corners=len(finished))
