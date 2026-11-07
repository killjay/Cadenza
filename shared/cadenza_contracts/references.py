"""Reference integrity checks for raw documents before recursive geometry resolution."""
from typing import Any


def validate_references(document: dict[str, Any], all_documents: dict[str, Any] | None = None) -> None:
    def features(items):
        by_id = {item["id"]: item for item in items}
        if len(by_id) != len(items):
            raise ValueError("Duplicate feature identity")
        dependencies = {}
        bored_posts = set()
        finished_hollow_edges = set()
        for index, item in enumerate(items):
            refs = []
            placement = item.get("placement") or {}
            targets = item.get("targets", [])
            parameters = item.get("parameters") or {}
            if item.get("kind") == "hollow":
                from cadenza_contracts.hollowing import HollowOpeningReference, hollow_source_reason, floor_hole_reason
                if targets or placement.get("relative_to") or any(placement.get("origin", [0, 0, 0])) or any(placement.get("rotation_deg", [0, 0, 0])):
                    raise ValueError("Hollow uses its source placement and cannot have targets")
                opening = HollowOpeningReference.model_validate(parameters["opening"])
                anchor = opening.face
                source = by_id.get(anchor.feature_id)
                if source is None or source["kind"] != anchor.feature_kind or source.get("operation", "add") != "add":
                    raise ValueError("Hollow opening source is missing or changed")
                if anchor.feature_id not in {f["id"] for f in items[:index]}:
                    raise ValueError("Hollow must follow its opening source")
                refs.append(anchor.feature_id)
                if not item.get("suppressed"):
                    reason = hollow_source_reason(items[:index], opening.model_dump(mode="json"))
                    if not reason:
                        reason = floor_hole_reason(items, item["id"])
                    if reason:
                        raise ValueError(reason or "Features after hollowing are not supported yet")
            if item.get("kind") == "hollow_post_bore":
                from cadenza_contracts.hollowing import HollowPostBoreParameters, post_bore_reason
                bore = HollowPostBoreParameters.model_validate(parameters)
                post = by_id.get(bore.post_feature_id)
                if post is None or post["kind"] != "hollow_floor_boss" or bore.post_feature_id not in {f["id"] for f in items[:index]}:
                    raise ValueError("A post bore must follow its existing mounting post")
                if bore.post_feature_id in bored_posts:
                    raise ValueError("Only one bore definition is supported per post, including suppressed bores")
                bored_posts.add(bore.post_feature_id)
                if targets or placement.get("relative_to") or any(placement.get("origin", [0,0,0])) or any(placement.get("rotation_deg", [0,0,0])):
                    raise ValueError("Post bores use their post frame")
                refs.append(bore.post_feature_id)
                if not item.get("suppressed"):
                    reason = post_bore_reason(items, bore.post_feature_id)
                    if reason:
                        raise ValueError(reason)
            if item.get("kind") in ("hollow_floor_hole", "hollow_floor_boss"):
                from cadenza_contracts.hollowing import HollowFloorHoleParameters, HollowFloorBossParameters, floor_hole_reason
                hole = (HollowFloorBossParameters if item["kind"] == "hollow_floor_boss" else HollowFloorHoleParameters).model_validate(parameters)
                owner = by_id.get(hole.hollow_feature_id)
                if owner is None or owner["kind"] != "hollow" or hole.hollow_feature_id not in {f["id"] for f in items[:index]}:
                    raise ValueError("A floor detail must follow its existing Hollow owner")
                if targets or placement.get("relative_to") or any(placement.get("origin", [0, 0, 0])) or any(placement.get("rotation_deg", [0, 0, 0])):
                    raise ValueError("Floor details use their Hollow owner frame")
                refs.append(hole.hollow_feature_id)
                if not item.get("suppressed"):
                    reason = floor_hole_reason(items, hole.hollow_feature_id)
                    if reason:
                        raise ValueError(reason)
            if item.get("kind") in ("fillet", "chamfer"):
                edge = parameters["edge"]
                edge_refs = {edge["input_after_feature_id"], *(a["feature_id"] for a in edge.get("faces", []))}
                if edge.get("version") in (6, 7):
                    from cadenza_contracts.edge_reference import RectangularRimReference, RoundedRectangularRimReference
                    rim = (RectangularRimReference if edge["version"] == 6 else RoundedRectangularRimReference).model_validate(edge)
                    stock, hollow = by_id.get(rim.stock_feature_id), by_id.get(rim.hollow_feature_id)
                    opening = (hollow or {}).get("parameters", {}).get("opening", {}).get("face", {})
                    if (rim.version == 6 and item["kind"] != "chamfer" or not stock or stock["kind"] != "box"
                            or stock.get("operation", "add") != "add" or not hollow or hollow["kind"] != "hollow"
                            or opening.get("feature_id") != rim.stock_feature_id or opening.get("feature_kind") != "box"
                            or opening.get("role") != rim.opening_role):
                        raise ValueError("The rectangular rim requires its original box, Hollow and opening; v6 supports chamfer only")
                    if any(f["kind"] in ("hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore") for f in items[index+1:]):
                        raise ValueError("Floor details must precede all hollow edge finish definitions")
                    key = (rim.hollow_feature_id, rim.opening_role, rim.perimeter)
                    if key in finished_hollow_edges:
                        raise ValueError("One finish definition per rectangular rim, including suppressed finishes")
                    finished_hollow_edges.add(key)
                    edge_refs.update((rim.stock_feature_id, rim.hollow_feature_id))
                if edge.get("version") == 5:
                    from cadenza_contracts.edge_reference import HollowEdgeReference, anchor_key
                    if any(f["kind"] in ("hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore") for f in items[index+1:]):
                        raise ValueError("Floor details must precede all hollow edge finish definitions")
                    reference = HollowEdgeReference.model_validate(edge)
                    hid = reference.hollow_feature_id
                    edge_refs.add(hid)
                    if hid not in by_id or by_id[hid]["kind"] != "hollow":
                        raise ValueError("The finished edge requires its original Hollow owner")
                    key = (hid, *(anchor_key(a) for a in reference.faces))
                    if key in finished_hollow_edges:
                        raise ValueError("One finish definition per hollow edge, including suppressed finishes")
                    finished_hollow_edges.add(key)
                    for a in reference.faces:
                        owner = by_id.get(a.feature_id)
                        if not owner or owner["kind"] != a.feature_kind or owner.get("operation", a.operation) != a.operation:
                            raise ValueError("The hollow edge's contributing owner changed")
                        if a.feature_kind == "hollow_post_bore":
                            post_id = owner["parameters"]["post_feature_id"]
                            edge_refs.add(post_id)
                            if not any(b.feature_id == post_id and b.feature_kind == "hollow_floor_boss" for b in reference.faces):
                                raise ValueError("The bore entrance must reference its own post top")
                            owner = by_id.get(post_id)
                        if a.feature_kind != "hollow" and (not owner or owner["parameters"].get("hollow_feature_id") != hid):
                            raise ValueError("The finished detail belongs to another Hollow")
                for anchor in edge.get("faces", []):
                    if "segment" in anchor:
                        source = by_id.get(anchor["feature_id"])
                        if source is None or source["kind"] != "revolve" or source.get("operation", "add") != "add":
                            raise ValueError("The finished revolve's source changed")
                        ids = source["parameters"].get("corner_ids") or []
                        segments = {tuple(sorted((ids[i-1], cid))) for i, cid in enumerate(ids)}
                        if tuple(anchor["segment"]) not in segments:
                            raise ValueError("A finished corner lost its adjacent segment. Remove the finish before changing this topology.")
                    if "profile_id" in anchor:
                        pid = anchor["profile_id"]
                        edge_refs.add(pid)
                        profile, extrusion = by_id.get(pid), by_id.get(anchor["feature_id"])
                        if (profile is None or profile["kind"] != "profile" or extrusion is None
                            or extrusion["kind"] != "extrude" or extrusion["operation"] != "add"
                            or extrusion["parameters"]["target_feature"] != pid):
                            raise ValueError("The finished edge's profile or extrusion changed")
                        eid = anchor.get("entity_id")
                        if eid is not None:
                            entity = next((e for e in profile["parameters"]["entities"] if e["id"] == eid), None)
                            kind = "rectangle" if anchor["role"].startswith("side_") else "circle"
                            operation = "subtract" if anchor["role"] == "bore" else "add"
                            if entity is None or (entity["kind"], entity["operation"]) != (kind, operation):
                                raise ValueError("A finished profile edge lost its original entity. Remove its finish before replacing the entity.")
                    if "pattern_feature_id" not in anchor:
                        continue
                    pid = anchor["pattern_feature_id"]
                    edge_refs.add(pid)
                    pattern = by_id.get(pid)
                    if pattern is None or pattern["kind"] != anchor["pattern_kind"] or pattern["parameters"]["target_feature"] != anchor["feature_id"]:
                        raise ValueError("The finished hole's pattern or seed changed")
                    if not item.get("suppressed") and anchor["occurrence_index"] >= pattern["parameters"]["count"]:
                        raise ValueError(f"Finished hole {anchor['occurrence_index'] + 1} would disappear. Suppress or remove its finish before reducing the count.")
                earlier = {f["id"] for f in items[:index]}
                if not edge_refs <= earlier:
                    raise ValueError("An edge modifier must follow all of its referenced input features")
                if not item.get("suppressed"):
                    if any(by_id[r].get("suppressed") for r in edge_refs):
                        raise ValueError("Suppress or remove dependent edge modifiers before suppressing their inputs")
                    live_prefix = [f for f in items[:index] if not f.get("suppressed")]
                    if not live_prefix or live_prefix[-1]["id"] != edge["input_after_feature_id"]:
                        raise ValueError("The edge modifier input boundary changed")
                refs.extend(edge_refs)
            for ref in (placement.get("relative_to"), parameters.get("target_feature"), *(target.get("reference_feature") for target in targets)):
                if not ref:
                    continue
                if ref not in by_id:
                    raise ValueError(f"Feature {item['id']} references missing feature {ref}")
                if not item.get("suppressed") and by_id[ref].get("suppressed"):
                    raise ValueError(f"Live feature {item['id']} references suppressed feature {ref}")
                refs.append(ref)
            source = parameters.get("target_feature")
            if source and source not in {f["id"] for f in items[:index]}:
                raise ValueError(f"Feature {item['id']} must follow its source {source}")
            dependencies[item["id"]] = refs
        acyclic(dependencies)

    def acyclic(graph):
        active, visited = set(), set()
        def visit(node):
            if node in active:
                raise ValueError(f"Dependency cycle at {node}")
            if node in visited:
                return
            active.add(node)
            for ref in graph.get(node, []):
                visit(ref)
            active.remove(node)
            visited.add(node)
        for node in graph:
            visit(node)

    documents = dict(all_documents or {})
    documents[document.get("project_id", "primary")] = document
    graph = {}
    for lid, raw in documents.items():
        doc = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else raw
        features(doc.get("features", []))
        assembly = doc.get("assembly") or {}
        parts = assembly.get("parts", [])
        components = assembly.get("components", [])
        joints = assembly.get("joints", [])
        for items in (parts, components, joints):
            if len({item["id"] for item in items}) != len(items):
                raise ValueError("Duplicate assembly entity identity")
        for part in parts:
            features(part.get("features", []))
        part_ids = {part["id"] for part in parts}
        component_ids = {component["id"] for component in components}
        graph[lid] = []
        for component in components:
            if component.get("part_id") and component["part_id"] not in part_ids:
                raise ValueError(f"Component {component['id']} references missing part {component['part_id']}")
            ref = component.get("sub_assembly_id")
            if ref:
                if all_documents is not None and ref not in documents:
                    raise ValueError(f"Component {component['id']} references missing ledger {ref}")
                graph[lid].append(ref)
        for joint in joints:
            if joint.get("component_a") not in component_ids or joint.get("component_b") not in component_ids:
                raise ValueError(f"Joint {joint['id']} references a missing component")
            if any(joint.get(side, {}).get("mode") == "planar_face" for side in ("target_a", "target_b")):
                from cadenza_contracts.ledger import Joint, PlanarTarget
                typed = Joint.model_validate(joint)
                for side in ("a", "b"):
                    target = getattr(typed, f"target_{side}")
                    assert isinstance(target, PlanarTarget)
                    component = next(c for c in components if c["id"] == getattr(typed, f"component_{side}"))
                    source_id = component.get("sub_assembly_id")
                    if source_id != target.reference.source_ledger_id:
                        raise ValueError(f"Attachment {typed.id} references a different source")
                    if source_id in documents:
                        source = documents[source_id]
                        source = source.model_dump(mode="json") if hasattr(source, "model_dump") else source
                        if source.get("assembly") is not None:
                            raise ValueError("Planar attachment endpoints must be source parts")

    acyclic(graph)
