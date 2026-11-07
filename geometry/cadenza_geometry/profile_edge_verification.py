"""Admission and nominal opening evidence for finished straight profile extrusions."""
import math
from cadenza_geometry.frames import feature_location
from cadenza_geometry.pattern_instances import full_bore


def profile_chain(plan):
    features = plan.features
    if (len(features) < 2 or features[0].kind != "profile" or features[1].kind != "extrude"
        or any(f.kind not in ("fillet", "chamfer") or f.p["edge"]["version"] != 3 for f in features[2:])):
        raise ValueError("Profile edge finishing requires one profile/extrusion followed only by profile edge finishes.")
    profile, extrusion = features[:2]
    if (profile.operation != "add" or extrusion.operation != "add" or extrusion.p["target_feature"] != profile.id
        or extrusion.p["amount"] <= 0 or extrusion.p.get("taper") or extrusion.p.get("twist")
        or extrusion.relative_to or extrusion.origin != (0, 0, 0) or extrusion.is_rotated):
        raise ValueError("Profile edge finishing requires a positive straight additive extrusion. Move the profile plane instead.")
    return profile, extrusion


def finished_openings(plan):
    result = {}
    for feature in plan.features:
        if feature.kind not in ("fillet", "chamfer") or feature.p["edge"]["version"] != 3:
            continue
        bore = next((a for a in feature.p["edge"]["faces"] if a["role"] == "bore"), None)
        if bore is None:
            continue
        eid = bore["entity_id"]
        if eid in result:
            raise ValueError("Only one opening of each profile bore can be finished.")
        cap = next(a for a in feature.p["edge"]["faces"] if a["entity_id"] is None)
        result[eid] = (cap["role"], feature.p["radius" if feature.kind == "fillet" else "width"])
    return result


def verify_profile_openings(plan, solid):
    profile, extrusion = profile_chain(plan)
    finished = finished_openings(plan)
    if not solid.is_valid or len(solid.solids()) != 1:
        raise ValueError("Profile finishing must preserve one valid connected solid.")
    # Measure in the profile frame, including arbitrary translated/rotated planes.
    faces = list((feature_location(profile, plan).inverse() * solid).faces())
    openings = [e for e in profile.p["entities"] if e["operation"] == "subtract"]
    for entity in openings:
        low, high = 0, extrusion.p["amount"]
        if entity["id"] in finished:
            end, size = finished[entity["id"]]
            if end == "top_face":
                high -= size
            else:
                low += size
        matches = [f for f in faces if full_bore(f, (entity["x"], entity["y"], 0), entity["diameter"] / 2)]
        if high <= low or len(matches) != 1:
            raise ValueError("Every profile opening must retain its own full nominal cylindrical throat.")
        box = matches[0].bounding_box()
        if not (math.isclose(box.min.Z, low, abs_tol=1e-5) and math.isclose(box.max.Z, high, abs_tol=1e-5)):
            raise ValueError("A profile opening lost its required span or opposite opening.")
    return dict(verified_openings=len(openings), untouched_openings=len(openings)-len(finished), finished_openings=len(finished))
