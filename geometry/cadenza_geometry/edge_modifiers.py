"""Bounded single-contour fillet with independent material-removal checks."""
import math
from build123d import Solid, Face, GeomType
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet  # pyright: ignore[reportAttributeAccessIssue] -- installed native binding lacks this stub
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer  # pyright: ignore[reportAttributeAccessIssue] -- installed native binding lacks this stub
from cadenza_geometry.edge_references import resolve_edge


def apply_fillet(plan, solid, parameters, *, evidence=None):
    if parameters["edge"].get("version") in (5,6,7):
        from cadenza_geometry.hollow_edge_verification import apply_finish
        return apply_finish(plan, solid, parameters, "fillet")
    if parameters["edge"].get("version") == 4:
        return _apply_revolve_finish(plan, solid, parameters, "fillet", evidence)
    edge, faces = resolve_edge(plan, solid, parameters["edge"])
    radius = parameters["radius"]
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("Fillet radius must be finite and positive.")
    area = radius**2 * (1-math.pi/4)
    hole = any(a["role"] == "bore" for a in parameters["edge"]["faces"])
    if edge.geom_type == GeomType.LINE:
        expected = edge.length * area
    else:
        r = edge.radius
        if not hole and radius >= r:
            raise ValueError("Fillet radius must leave a positive end face.")
        expected = 2*math.pi*(r*area + radius**3*(5/6-math.pi/4)) if hole else 2*math.pi*((r-radius)*area+radius**3/6)
    op = BRepFilletAPI_MakeFillet(solid.wrapped)
    op.Add(radius, edge.wrapped)
    if op.NbContours() != 1 or op.NbEdges(1) != 1:
        raise ValueError("This edge requires a tangent chain. Only one edge can be rounded in this action.")
    op.Build()
    if not op.IsDone():
        raise ValueError("The requested radius could not be built. Try a smaller radius.")
    result = Solid(op.Shape())
    volume = lambda s: sum(x.volume for x in s.solids())
    if not result.is_valid or len(result.solids()) != 1 or not math.isclose(volume(solid)-volume(result), expected, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("The fillet did not produce the expected single-solid local material effect.")
    blend_type = GeomType.CYLINDER if edge.geom_type == GeomType.LINE else GeomType.TORUS
    blends = [f for f in result.faces() if f.geom_type == blend_type
        and not any(f.is_same(old) for old in solid.faces())]
    if len(blends) != 1:
        raise ValueError("The fillet must produce exactly one supported blend surface.")
    protected = list(blends)
    if hole:
        old = next(f for f in faces if f.geom_type == GeomType.CYLINDER)
        axis = old.axis_of_rotation
        if axis is None:
            raise ValueError("The selected bore has no cylindrical axis.")
        # The unchanged cylindrical throat is required; a rim cannot swallow the bore.
        throat = [f for f in result.faces() if f.geom_type == GeomType.CYLINDER
            and abs(f.radius-old.radius) < 1e-6 and f.axis_of_rotation is not None and f.axis_of_rotation.is_coaxial(axis, 1e-6, 1e-6)]
        if len(throat) != 1 or not math.isclose(old.area-throat[0].area, 2*math.pi*old.radius*radius, rel_tol=1e-5, abs_tol=1e-6):
            raise ValueError("The rounded opening must preserve a positive cylindrical bore throat.")
        # Protect the remaining throat, opposite opening and blind floor. A later
        # feature that modifies them needs explicit broader modifier verification.
        protected.append(throat[0])
        untouched = [f for f in solid.faces() if not any(f.is_same(a) for a in faces)]
        verify_preserved_faces(untouched, result)
        protected.extend(f for f in untouched if f.geom_type == GeomType.PLANE
            and math.isclose(f.area, math.pi*old.radius**2, rel_tol=1e-6, abs_tol=1e-6)
            and any(e.is_same(b) for e in f.edges() for b in old.edges()))
    if evidence is not None:
        evidence.extend(protected)
    return result


def apply_chamfer(plan, solid, parameters, *, evidence=None):
    if parameters["edge"].get("version") in (5,6,7):
        from cadenza_geometry.hollow_edge_verification import apply_finish
        return apply_finish(plan, solid, parameters, "chamfer")
    if parameters["edge"].get("version") == 4:
        return _apply_revolve_finish(plan, solid, parameters, "chamfer", evidence)
    edge, faces = resolve_edge(plan, solid, parameters["edge"])
    width = parameters["width"]
    if not math.isfinite(width) or width <= 0:
        raise ValueError("Chamfer distance must be finite and positive.")
    hole = any(a["role"] == "bore" for a in parameters["edge"]["faces"])
    straight = edge.geom_type == GeomType.LINE
    if not straight and not hole and width >= edge.radius:
        raise ValueError("Chamfer distance must leave a positive end face.")
    expected = edge.length*width**2/2 if straight else math.pi*edge.radius*width**2 + (1 if hole else -1)*math.pi*width**3/3
    area = edge.length*width*math.sqrt(2) if straight else math.pi*(2*edge.radius+(width if hole else -width))*width*math.sqrt(2)
    op = BRepFilletAPI_MakeChamfer(solid.wrapped)
    op.Add(width, width, edge.wrapped, faces[0].wrapped)
    if op.NbContours() != 1 or op.NbEdges(1) != 1:
        raise ValueError("This edge requires a tangent chain. Only one edge can be chamfered in this action.")
    op.Build()
    if not op.IsDone():
        raise ValueError("The requested chamfer could not be built. Try a smaller distance.")
    result = Solid(op.Shape())
    removed = sum(s.volume for s in solid.solids()) - sum(s.volume for s in result.solids())
    if not result.is_valid or len(result.solids()) != 1 or not math.isfinite(removed) or removed <= 0 or not math.isclose(removed, expected, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("The chamfer did not produce the expected single-solid local material effect.")
    bevels = [Face(shape) for shape in op.Generated(edge.wrapped)]
    if len(bevels) != 1 or not any(bevels[0].is_same(f) for f in result.faces()):
        raise ValueError("The chamfer must produce exactly one supported bevel surface.")
    bevel = bevels[0]
    if bevel.geom_type != (GeomType.PLANE if straight else GeomType.CONE) or not math.isclose(bevel.area, area, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("The chamfer bevel does not have the expected geometry.")
    boundaries = [e for e in bevel.edges() if (e.geom_type == GeomType.CIRCLE if not straight else
        e.geom_type == GeomType.LINE and math.isclose(e.length, edge.length, rel_tol=1e-6)
        and abs(e.tangent_at().dot(edge.tangent_at())) > 1-1e-6)]
    if len(boundaries) != 2 or any(not math.isclose(e.distance_to(edge), width, rel_tol=1e-5, abs_tol=1e-6) for e in boundaries):
        raise ValueError("The chamfer must have the requested distance on both incident faces.")
    protected = [bevel]
    if hole:
        old = next(f for f in faces if f.geom_type == GeomType.CYLINDER)
        axis = old.axis_of_rotation
        if axis is None:
            raise ValueError("The selected bore has no cylindrical axis.")
        throat = [f for f in result.faces() if f.geom_type == GeomType.CYLINDER
            and abs(f.radius-old.radius) < 1e-6 and f.axis_of_rotation is not None and f.axis_of_rotation.is_coaxial(axis, 1e-6, 1e-6)]
        if len(throat) != 1 or not math.isclose(old.area-throat[0].area, 2*math.pi*old.radius*width, rel_tol=1e-5, abs_tol=1e-6):
            raise ValueError("The chamfered opening must preserve a positive cylindrical bore throat.")
        protected.append(throat[0])
        untouched = [f for f in solid.faces() if not any(f.is_same(a) for a in faces)]
        verify_preserved_faces(untouched, result)
        protected.extend(f for f in untouched if f.geom_type == GeomType.PLANE
            and math.isclose(f.area, math.pi*old.radius**2, rel_tol=1e-6, abs_tol=1e-6)
            and any(e.is_same(b) for e in f.edges() for b in old.edges()))
    if evidence is not None:
        evidence.extend(protected)
    return result


def _apply_revolve_finish(plan, solid, parameters, kind, evidence):
    from cadenza_geometry.revolve_edge_verification import revolve_chain, corner_facts, finished_corners
    from cadenza_geometry.frames import feature_location
    from cadenza_geometry.provenance import probe_face
    source = revolve_chain(plan)
    edge, faces = resolve_edge(plan, solid, parameters["edge"])
    facts = corner_facts(source, parameters["edge"]["corner_id"])
    size = parameters["radius" if kind == "fillet" else "width"]
    if not math.isfinite(size) or size <= 0 or size >= min(facts["radial_length"], facts["axial_length"]):
        raise ValueError("Choose a finish smaller than both adjacent profile segments.")
    # An earlier finish at the other endpoint must leave positive shared extent.
    previous = finished_corners(plan)
    for anchor in parameters["edge"]["faces"]:
        other = next(cid for cid in anchor["segment"] if cid != parameters["edge"]["corner_id"])
        length = facts["radial_length"] if anchor["role"] == "annular_face" else facts["axial_length"]
        if size + previous.get(other, 0) >= length:
            raise ValueError("The edge finishes would consume their shared shoulder or throat.")
    r, dr = facts["radius"], facts["dr"]
    if kind == "fillet":
        area, moment = size**2*(1-math.pi/4), size**3*(5/6-math.pi/4)
        native = BRepFilletAPI_MakeFillet(solid.wrapped)
        native.Add(size, edge.wrapped)
        expected_area = 2*math.pi*size*(r*math.pi/2+dr*size*(math.pi/2-1))
    else:
        area, moment = size**2/2, size**3/6
        native = BRepFilletAPI_MakeChamfer(solid.wrapped)
        native.Add(size, size, edge.wrapped, faces[0].wrapped)
        expected_area = math.pi*(2*r+dr*size)*size*math.sqrt(2)
    expected = (1 if facts["corner_class"] == "convex" else -1)*2*math.pi*(r*area+dr*moment)
    if native.NbContours() != 1 or native.NbEdges(1) != 1:
        raise ValueError("Only one complete turned edge can be finished in this action.")
    native.Build()
    if not native.IsDone():
        raise ValueError("This edge finish could not be built. Try a smaller size.")
    result = Solid(native.Shape())
    delta = sum(s.volume for s in solid.solids())-sum(s.volume for s in result.solids())
    if not result.is_valid or len(result.solids()) != 1 or not math.isclose(delta, expected, rel_tol=1e-5, abs_tol=1e-6):
        raise ValueError("The turned edge did not produce the expected signed material effect.")
    generated = [Face(s) for s in native.Generated(edge.wrapped)]
    if len(generated) != 1 or not any(generated[0].is_same(f) for f in result.faces()):
        raise ValueError("A turned finish must generate exactly one retained surface.")
    blend = generated[0]
    local = feature_location(source, plan).inverse() * blend
    circles = [e for e in local.edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
    expected_boundaries = [(r+dr*size, facts["axial"]), (r, facts["axial"]+facts["dy"]*size)]
    if (local.geom_type != (GeomType.TORUS if kind == "fillet" else GeomType.CONE)
            or not math.isclose(local.area, expected_area, rel_tol=1e-5, abs_tol=1e-6)
            or len(circles) != 2
            or any(sum(math.isclose(e.radius, radius, abs_tol=1e-5)
                and math.dist(tuple(e.arc_center), (0, axial, 0)) < 1e-5 for e in circles) != 1
                for radius, axial in expected_boundaries)):
        raise ValueError("The turned blend or bevel lost its requested size or boundaries.")
    if kind == "fillet":
        fp = probe_face(local, 0)
        if fp.radii is None or not all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(fp.radii, (r+dr*size, size))):
            raise ValueError("The turned fillet has an unexpected native radius.")
    if evidence is not None:
        evidence.append(blend)
    return result


def verify_preserved_faces(faces, result):
    if not result.is_valid or len(result.solids()) != 1:
        raise ValueError("Edge finishing must retain one valid connected solid.")
    final_faces = list(result.faces())
    for original in faces:
        if any(original.is_same(face) for face in final_faces):
            continue
        matches = [face for face in final_faces if face.geom_type == original.geom_type
            and math.isclose(face.area, original.area, rel_tol=1e-6, abs_tol=1e-6)
            and (face.center()-original.center()).length < 1e-6]
        if len(matches) != 1:
            raise ValueError("A later feature changed the edge modifier or its protected bore. Suppress/remove the modifier before this edit.")
        common = original.intersect(matches[0])
        if common is None or not math.isclose(sum(f.area for f in common.faces()), original.area, rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError("The intended blend or protected bore no longer survives in the final part.")
