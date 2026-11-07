"""Bounded native hollowing and independent analytic cavity verification."""
import math
from build123d import Solid, Plane, Kind, GeomType
from cadenza_contracts.hollowing import HollowOpeningReference
from cadenza_geometry.frames import feature_location
from cadenza_geometry.provenance import attribute

ROLES = {"top_face": (2, 1), "bottom_face": (2, -1), "side_x_pos": (0, 1),
         "side_x_neg": (0, -1), "side_y_pos": (1, 1), "side_y_neg": (1, -1)}


def volume(shape):
    return sum(s.volume for s in shape.solids()) if shape is not None else 0.0


def source_for(plan, opening):
    ref = HollowOpeningReference.model_validate(opening)
    if len(plan.features) != 1:
        raise ValueError("Hollowing requires one box or cylinder without other active features.")
    source = plan.features[0]
    if (source.id != ref.face.feature_id or source.kind != ref.face.feature_kind
            or source.operation != "add" or source.p.get("draft_angle", 0)
            or source.through or source.relative_to):
        raise ValueError("Choose an undrafted additive box or cylinder with explicit placement.")
    return source, ref


def opening_face(plan, solid, opening):
    source, ref = source_for(plan, opening)
    faces = list(solid.faces())
    attributed, ambiguous = attribute(plan, faces)
    matches = [i for i, (f, spec) in attributed.items() if f.id == source.id and spec.label == ref.face.role]
    if len(matches) != 1 or ambiguous.get(matches[0]) or faces[matches[0]].geom_type != GeomType.PLANE:
        raise ValueError("The opening is missing or ambiguous. Select a clear planar face again.")
    return faces[matches[0]]


def analytic_shapes(source, thickness, role):
    axis, sign = ROLES[role]
    t = thickness
    if not math.isfinite(t) or t <= 0:
        raise ValueError("Wall thickness must be finite and positive.")
    p = source.p
    if source.kind == "box":
        dimensions = [p["length"], p["width"], p["height"]]
        base = [-dimensions[0]/2, -dimensions[1]/2, 0]
        inside = [x-(t if i == axis else 2*t) for i, x in enumerate(dimensions)]
        if min(inside) <= 1e-5:
            raise ValueError("Thickness must leave a positive cavity and closed opposite wall.")
        origin = [v+t for v in base]
        origin[axis] = base[axis]+(t if sign > 0 else 0)
        stock = Solid.make_box(*dimensions, plane=Plane(origin=base))
        cavity = Solid.make_box(*inside, plane=Plane(origin=origin))
        expected = math.prod(dimensions)-math.prod(inside)
    else:
        r, h = p["diameter"]/2, p["height"]
        if r-t <= 1e-5 or h-t <= 1e-5:
            raise ValueError("Thickness must leave a positive cup opening and depth.")
        stock = Solid.make_cylinder(r, h)
        cavity = Solid.make_cylinder(r-t, h-t, plane=Plane(origin=(0, 0, t if sign > 0 else 0)))
        expected = math.pi*r*r*h-math.pi*(r-t)**2*(h-t)
    return stock, cavity, expected


def verify_hollow(plan, result):
    from dataclasses import replace
    if any(f.kind in ("fillet", "chamfer") for f in plan.features):
        from cadenza_geometry.hollow_edge_verification import verify_finished
        return verify_finished(plan, result)
    if len(plan.features) > 2:
        from cadenza_geometry.hollow_details import verify_details
        return verify_details(plan, result)
    if len(plan.features) != 2 or plan.features[-1].kind != "hollow":
        raise ValueError("Features before or after hollowing are not supported yet.")
    feature = plan.features[-1]
    if feature.origin != (0, 0, 0) or feature.rotation_deg != (0, 0, 0) or feature.relative_to:
        raise ValueError("Hollowing uses its source placement; it cannot have its own placement.")
    source, ref = source_for(replace(plan, features=plan.features[:1]), feature.p["opening"])
    stock, cavity, expected = analytic_shapes(source, feature.p["thickness"], ref.face.role)
    local = feature_location(source, plan).inverse() * result
    ideal = stock-cavity
    if not local.is_valid or len(local.solids()) != 1 or not math.isclose(volume(local), expected, rel_tol=1e-7, abs_tol=1e-5):
        raise ValueError("Hollowing did not produce the expected single-solid material removal.")
    if any(abs(a-b) > 1e-5 for a, b in zip([*local.bounding_box().min, *local.bounding_box().max],
                                         [*stock.bounding_box().min, *stock.bounding_box().max])):
        raise ValueError("Hollowing changed the outside dimensions.")
    removed = stock-local
    if volume(local-stock) > 1e-5 or volume(removed-cavity)+volume(cavity-removed) > 1e-5:
        raise ValueError("The cavity does not match the selected opening and inward thickness.")
    count = verify_surfaces(local, ideal)
    return dict(thickness_mm=feature.p["thickness"], direction="inward", opening=ref.face.role,
                verified_surfaces=count, expected_volume_mm3=expected, measured_volume_mm3=volume(local), outside_unchanged=True)


def verify_surfaces(local, ideal):
    # Independent cavity construction gives exact expected floor, walls and rim.
    # Compare entire finite surfaces, not just a bounding box or total volume.
    faces = list(local.faces())
    expected_faces = list(ideal.faces())
    if len(faces) != len(expected_faces):
        raise ValueError("The hollow part has unexpected or missing walls, floor or opening.")
    used = set()
    for expected_face in expected_faces:
        matches = []
        for i, face in enumerate(faces):
            if i in used or face.geom_type != expected_face.geom_type or not math.isclose(face.area, expected_face.area, rel_tol=1e-7, abs_tol=1e-5):
                continue
            common = face.intersect(expected_face)
            area = sum(f.area for f in common.faces()) if common is not None else 0
            if math.isclose(area, expected_face.area, rel_tol=1e-7, abs_tol=1e-5):
                matches.append(i)
        if len(matches) != 1:
            raise ValueError("A wall, floor or opening lost its expected thickness or finite surface.")
        used.add(matches[0])
    return len(used)


def apply_hollow(plan, solid, parameters):
    source, ref = source_for(plan, parameters["opening"])
    analytic_shapes(source, parameters["thickness"], ref.face.role)
    face = opening_face(plan, solid, parameters["opening"])
    if not solid.is_valid or len(solid.solids()) != 1:
        raise ValueError("Hollowing requires one valid source solid.")
    return solid.solids()[0].hollow([face], -parameters["thickness"], kind=Kind.INTERSECTION)
