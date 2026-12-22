"""Unique native line/rim references in an explicit source input prefix."""
import math
from collections import Counter
from build123d import GeomType
from OCP.BRep import BRep_Tool  # pyright: ignore[reportAttributeAccessIssue] -- installed native binding lacks this stub
from cadenza_contracts.edge_reference import EdgeFaceAnchor, EdgeReference, PatternBoreAnchor, PatternEdgeReference, ExtrusionFaceAnchor, ProfileEdgeReference, RevolveFaceAnchor, RevolveEdgeReference, anchor_key, parse_edge_reference
from cadenza_geometry.provenance import attribute, PlaneSpec, CylinderSpec
from cadenza_geometry.spatial import _normal_at
from cadenza_geometry.pattern_instances import hole_instances, full_bore, finished_occurrences
from cadenza_geometry.profile_edge_verification import profile_chain, finished_openings

from cadenza_geometry.revolve_edge_verification import revolve_chain, corner_facts, finished_corners

CHORD_TOL = 0.01


def native_candidates(plan, solid, reference_version=1):
    if not solid.is_valid or len(solid.solids()) != 1:
        raise ValueError("Edge finishing requires one valid connected solid.")
    if not plan.features or any(f.kind == "gear" for f in plan.features):
        return []
    faces = list(solid.faces())
    edges = list(solid.edges())
    if len(faces) > 2048 or len(edges) > 4096:
        raise ValueError("This part exceeds the native edge inspection budget.")
    if any(f.kind == "hollow" for f in plan.features):
        if reference_version < 5:
            return []
        from cadenza_geometry.hollow_edge_verification import native_candidates as hollow_candidates
        return hollow_candidates(plan, solid)
    attribution, ambiguity = attribute(plan, faces)
    anchors = {}
    profile_owner, finished_profile = None, {}
    if reference_version >= 3:
        try:
            _, profile_owner = profile_chain(plan)
            finished_profile = finished_openings(plan)
        except ValueError:
            profile_owner = None
    revolve_owner, finished_revolve = None, {}
    if reference_version >= 4:
        try:
            revolve_owner = revolve_chain(plan)
            finished_revolve = finished_corners(plan)
        except ValueError:
            revolve_owner = None
    patterned = {f.p["target_feature"] for f in plan.features if f.kind in ("linear_pattern", "circular_pattern")}
    for i, (feature, spec) in attribution.items():
        if ambiguity.get(i) or feature.id in patterned or feature.p.get("draft_angle", 0):
            continue
        try:
            if revolve_owner is not None and feature.id == revolve_owner.id and isinstance(spec, (PlaneSpec, CylinderSpec)) and spec.segment:
                anchors[i] = RevolveFaceAnchor.model_validate(dict(feature_id=feature.id, role=spec.label, segment=spec.segment))
            elif profile_owner is not None and feature.id == profile_owner.id and isinstance(spec, (PlaneSpec, CylinderSpec)):
                if spec.entity_id in finished_profile:
                    continue
                anchors[i] = ExtrusionFaceAnchor.model_validate(dict(feature_id=feature.id, role=spec.label,
                    profile_id=spec.profile_id, entity_id=spec.entity_id))
            else:
                anchors[i] = EdgeFaceAnchor.model_validate(dict(feature_id=feature.id, feature_kind=feature.kind, operation=feature.operation, role=spec.label))
        except ValueError:
            continue
    if reference_version >= 2:
        matches = {}
        for pattern in plan.features:
            if pattern.kind not in ("linear_pattern", "circular_pattern"):
                continue
            try:
                seed, instances = hole_instances(plan, pattern)
                finished = finished_occurrences(plan, pattern)
            except ValueError:
                continue
            for index, _, position in instances:
                if index in finished:
                    continue
                for i, face in enumerate(faces):
                    if ambiguity.get(i) or i not in attribution or attribution[i][0].id != (seed.id if index == 0 else pattern.id):
                        continue
                    if full_bore(face, position, seed.p["diameter"]/2):
                        matches.setdefault(i, []).append(PatternBoreAnchor(feature_id=seed.id, pattern_feature_id=pattern.id,
                            pattern_kind=pattern.kind, occurrence_index=index))
        anchors.update({i: match[0] for i, match in matches.items() if len(match) == 1})
    counts = Counter(anchor_key(a) for a in anchors.values())
    edge_lists = [list(f.edges()) for f in faces]
    found = []
    for edge in edges:
        if edge.geom_type not in (GeomType.LINE, GeomType.CIRCLE) or edge.length <= 1e-7:
            continue
        if (edge.geom_type == GeomType.CIRCLE) != edge.is_closed:
            continue
        adjacent = [i for i, edges in enumerate(edge_lists) if any(e.is_same(edge) for e in edges)]
        if len(adjacent) != 2 or any(i not in anchors for i in adjacent):
            continue
        if any(BRep_Tool.IsClosed_s(edge.wrapped, faces[i].wrapped) for i in adjacent):
            continue
        pair = sorted((anchors[i] for i in adjacent), key=anchor_key)
        if any(counts[anchor_key(a)] != 1 for a in pair):
            continue
        # First scope is box corners and plane/cylinder rims, not concave boss roots.
        if edge.geom_type == GeomType.LINE:
            if not (all(a.feature_kind == "box" for a in pair) or all(isinstance(a, ExtrusionFaceAnchor) for a in pair)) or pair[0].feature_id != pair[1].feature_id:
                continue
        else:
            cylindrical = [a for a in pair if a.role in ("bore", "lateral_face")]
            if len(cylindrical) != 1:
                continue
            curved = cylindrical[0]
            other = next(a for a in pair if a != curved)
            if curved.feature_kind == "cylinder" and (curved.feature_id != other.feature_id or other.role not in ("top_face", "bottom_face")):
                continue
        point = tuple(edge.position_at(0.37))
        normals = [_normal_at(faces[i], point) for i in adjacent]
        if abs(sum(x*y for x, y in zip(*normals))) > 1e-5:
            continue
        if any(isinstance(a, RevolveFaceAnchor) for a in pair):
            if not all(isinstance(a, RevolveFaceAnchor) for a in pair):
                continue
            common = set(pair[0].segment) & set(pair[1].segment)
            if len(common) != 1:
                continue
            cid = next(iter(common))
            if cid in finished_revolve:
                continue
            facts = corner_facts(revolve_owner, cid)
            if facts["radius"] <= 0:
                continue
            try:
                ref = RevolveEdgeReference(input_after_feature_id=plan.features[-1].id, faces=tuple(pair),
                    corner_id=cid, corner_class=facts["corner_class"])
            except ValueError:
                continue
        elif any(isinstance(a, ExtrusionFaceAnchor) for a in pair):
            try:
                ref = ProfileEdgeReference(input_after_feature_id=plan.features[-1].id, faces=tuple(pair), curve="circle" if edge.is_closed else "line")
            except ValueError:
                continue
        elif any(isinstance(a, PatternBoreAnchor) for a in pair):
            plane = next(a for a in pair if not isinstance(a, PatternBoreAnchor))
            if plane.role not in ("top_face", "bottom_face"):
                continue
            plane_index = next(i for i in adjacent if anchors[i] == plane)
            if abs(_normal_at(faces[plane_index], point)[2] - (1 if plane.role == "top_face" else -1)) > 1e-6:
                continue
            ref = PatternEdgeReference(input_after_feature_id=plan.features[-1].id, faces=tuple(pair))
        else:
            ref = EdgeReference(input_after_feature_id=plan.features[-1].id, faces=tuple(pair), curve="circle" if edge.is_closed else "line")
        found.append((ref, edge, [faces[i] for i in adjacent]))
    # Several common edges between the same faces are not a unique reference.
    identities = Counter(r.model_dump_json() for r, _, _ in found)
    return [(r, e, f) for r, e, f in found if identities[r.model_dump_json()] == 1]


def resolve_edge(plan, solid, reference):
    reference = parse_edge_reference(reference)
    if reference.version in (6,7):
        raise ValueError("A rectangular perimeter must use a complete-rim finishing operation.")
    if not plan.features or plan.features[-1].id != reference.input_after_feature_id:
        raise ValueError("The edge modifier input history changed. Remove or suppress it before changing its input boundary.")
    if reference.version == 5:
        from cadenza_geometry.hollow_edge_verification import native_candidates as hollow_candidates
        candidates = hollow_candidates(plan, solid, reference)
    else:
        candidates = native_candidates(plan, solid, reference.version)
    matches = [(e, f) for r, e, f in candidates if r == reference]
    if len(matches) != 1:
        raise ValueError("The selected edge is missing, split, ambiguous or unsupported. No other edge was substituted.")
    return matches[0]


def edge_candidates(plan, solid, reference_version=1):
    found = native_candidates(plan, solid, reference_version)
    rims=[]
    if reference_version>=6 and any(f.kind=="hollow" for f in plan.features):
        from cadenza_geometry.rectangular_rim_verification import candidates
        rims=candidates(plan,solid,reference_version)
    if len(found)+len(rims) > 512:
        raise ValueError("This part exceeds the 512-edge selection limit.")
    result, total = rims, sum(len(c["points"]) for c in rims)
    for index, (ref, edge, _) in enumerate(found):
        count = 1
        if ref.curve == "circle":
            radius = edge.radius
            count = max(8, math.ceil(math.pi / math.acos(max(-1, 1-CHORD_TOL/radius))))
        if count + 1 > 256:
            raise ValueError("A circular edge exceeds the sampling limit at the required accuracy.")
        points = [list(edge.position_at(i/count)) for i in range(count+1)]
        total += len(points)
        if total > 32768:
            raise ValueError("This part exceeds the edge sampling budget.")
        labels = [f"{plan.by_id(a.feature_id).name or a.feature_kind}: {a.role.replace('_', ' ')}" for a in ref.faces]
        label = " / ".join(labels)
        if ref.curve == "circle" and ref.version != 5:
            curved = next(a for a in ref.faces if a.role in ("bore", "lateral_face"))
            plane = next(a for a in ref.faces if a != curved)
            label = f"{plan.by_id(curved.feature_id).name or curved.feature_kind} — {plane.role.replace('_face', '').replace('_', ' ')} circular {'opening' if curved.role == 'bore' else 'rim'}"
        if isinstance(ref, RevolveEdgeReference):
            facts = corner_facts(plan.by_id(ref.faces[0].feature_id), ref.corner_id)
            subject = "Inside shoulder" if ref.corner_class == "concave" else "Bore opening" if any(a.role == "bore" for a in ref.faces) else "Outer rim"
            label = f"{plan.by_id(ref.faces[0].feature_id).name or 'Turned part'} / {subject} / axial Y {facts['axial']:g} mm (part frame)"
        if ref.version == 5:
            from cadenza_geometry.hollow_edge_verification import facts as hollow_facts, selected
            label = selected(hollow_facts(plan)[3], ref.model_dump(mode="json"))["label"]
        if isinstance(ref, PatternEdgeReference):
            anchor = next(a for a in ref.faces if isinstance(a, PatternBoreAnchor))
            plane = next(a for a in ref.faces if not isinstance(a, PatternBoreAnchor))
            pattern = plan.by_id(anchor.pattern_feature_id)
            opening = "Upper" if plane.role == "top_face" else "Lower"
            label = f"{pattern.name or 'Hole pattern'} / Hole {anchor.occurrence_index + 1} of {pattern.p['count']} / {opening} opening"
        if isinstance(ref, ProfileEdgeReference):
            wall = next(a for a in ref.faces if a.entity_id is not None)
            profile = plan.by_id(wall.profile_id)
            openings = sorted(e["id"] for e in profile.p["entities"] if e["operation"] == "subtract")
            subject = f"Opening {openings.index(wall.entity_id) + 1}" if wall.role == "bore" else "Outer edge"
            roles = " / ".join(a.role.replace("_face", "").replace("_", " ") for a in ref.faces)
            label = f"{plan.by_id(wall.feature_id).name or 'Extrusion'} / {subject} / {roles} (profile frame)"
        result.append(dict(id=f"edge_{index}", reference=ref.model_dump(mode="json"), label=label, points=points))
    return result
