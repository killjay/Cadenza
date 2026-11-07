"""Hollow finishes: owner facts and independent circular/rectangular removals."""
import math
from dataclasses import replace

from build123d import Axis, Edge, Face, GeomType, Solid, Wire
from cadenza_contracts.edge_reference import HollowEdgeReference, HollowFaceAnchor, anchor_key
from cadenza_geometry.frames import feature_location
from cadenza_geometry.hollow_details import (
    TOL, admitted, bore_depth, bore_tool, cavity_depth, floor_tool, post_tool, nominal_details,
)
from cadenza_geometry.hollowing import analytic_shapes, verify_hollow, verify_surfaces, volume


def split(plan):
    start = next((i for i, f in enumerate(plan.features) if f.kind in ("fillet", "chamfer")), len(plan.features))
    prefix, finishes = replace(plan, features=plan.features[:start]), plan.features[start:]
    admitted(prefix)
    if len(finishes) > 8 or any(f.kind not in ("fillet", "chamfer") or f.p["edge"].get("version") not in (5,6,7)
            or f.p["edge"].get("version")==6 and f.kind!="chamfer" for f in finishes):
        raise ValueError("Hollow parts require a final suffix of up to 8 supported edge finishes.")
    for f in finishes:
        if f.origin != (0, 0, 0) or f.rotation_deg != (0, 0, 0) or f.relative_to:
            raise ValueError("Edge finishes use their source frame.")
    return prefix, finishes


def facts(plan):
    prefix, _ = split(plan)
    source, hollow, _, details, frame, clearances = admitted(prefix)
    location = feature_location(source, prefix)*frame.location
    result = []

    def anchor(owner, role):
        return HollowFaceAnchor(feature_id=owner.id, feature_kind=owner.kind, operation=owner.operation, role=role)

    def add(label, a, b, r, z, dr, dz, radial, axial, center=(0, 0)):
        pair = tuple(sorted((a, b), key=anchor_key))
        result.append(dict(label=label, faces=pair, radius=r, z=z, dr=dr, dz=dz,
            radial=radial, axial=axial, x=center[0], y=center[1]))

    t = hollow.p["thickness"]
    if source.kind == "cylinder":
        r, h = source.p["diameter"]/2, cavity_depth(source, hollow)
        add("Cup outer opening rim", anchor(hollow,"outer_wall"),anchor(hollow,"opening_rim"),r,h,-1,-1,t,h+t)
        add("Cup inner opening rim", anchor(hollow,"inner_wall"),anchor(hollow,"opening_rim"),r-t,h,1,-1,t,h)
    posts = {f.id:f for f in details if f.kind == "hollow_floor_boss"}
    bores = {f.p["post_feature_id"]:f for f in details if f.kind == "hollow_post_bore"}
    footprints = [f for f in details if f.kind != "hollow_post_bore"]
    for detail, clearance in zip(footprints, clearances):
        r, center = detail.p["diameter"]/2, detail.p["center_uv"]
        if detail.kind == "hollow_floor_hole":
            for role, z, dz, label in [("inner_floor",0,-1,"inner opening"),("outer_floor",-t,1,"outside opening")]:
                add(f"{detail.name or 'Floor hole'}: {label}",anchor(detail,"bore_side"),anchor(hollow,role),r,z,1,dz,clearance,t,center)
        else:
            bore = bores.get(detail.id)
            land = r-(bore.p["diameter"]/2 if bore else 0)
            add(f"{detail.name or 'Post'}: outer top rim",anchor(detail,"post_side"),anchor(detail,"post_top"),r,detail.p["height"],-1,-1,land,detail.p["height"],center)
    for detail in bores.values():
        post = posts[detail.p["post_feature_id"]]
        r = detail.p["diameter"]/2
        add(f"{post.name or 'Post'}: bore entrance",anchor(detail,"bore_side"),anchor(post,"post_top"),r,post.p["height"],1,-1,post.p["diameter"]/2-r,bore_depth(post,detail),post.p["center_uv"])
    from cadenza_geometry.rectangular_rim_verification import facts as rim_facts
    return prefix, hollow, location, [*result,*rim_facts(prefix)]


def identity(fact):
    if "perimeter" in fact:
        return (fact["hollow_feature_id"],fact["opening_role"],fact["perimeter"])
    return tuple(anchor_key(a) for a in fact["faces"])


def selected(all_facts, reference):
    if reference.get("version") in (6,7):
        from cadenza_geometry.rectangular_rim_verification import selected as selected_rim
        return selected_rim(all_facts,reference)
    ref = HollowEdgeReference.model_validate(reference)
    matches = [f for f in all_facts if f.get("faces") == ref.faces]
    if len(matches) != 1:
        raise ValueError("The selected hollow edge lost its original owners. No edge was substituted.")
    return matches[0]


def finishes_for(plan, all_facts):
    _, finishes = split(plan)
    return [(selected(all_facts,f.p["edge"]),f.p["radius" if f.kind == "fillet" else "width"],f.kind) for f in finishes]


def removal(fact, size, kind):
    """Construct an independent revolved or planar removal, without blending."""
    if "perimeter" in fact:
        from cadenza_geometry.rectangular_rim_verification import removal as rim_removal
        return rim_removal(fact,size,kind)
    x, y, r, z, dr, dz = (fact[k] for k in ("x","y","radius","z","dr","dz"))
    def point(u, v):
        return (x+r+dr*u,y,z+dz*v)
    a,b,c = point(0,0),point(size,0),point(0,size)
    middle = (Edge.make_line(b,c) if kind == "chamfer" else
        Edge.make_three_point_arc(b,point(size*(1-1/math.sqrt(2)),size*(1-1/math.sqrt(2))),c))
    return Solid.revolve(Face(Wire([Edge.make_line(a,b),middle,Edge.make_line(c,a)])),360,Axis((x,y,0),(0,0,1)))


def admit_finishes(prefix, finishes):
    if len(finishes) > 8 or len({identity(f) for f,_,_ in finishes}) != len(finishes):
        raise ValueError("Use up to 8 finishes, with one finish per edge or complete perimeter.")
    from cadenza_geometry.rectangular_rim_verification import admit as admit_rims
    admit_rims(finishes)
    finishes=[(f,s,k) for f,s,k in finishes if "perimeter" not in f]
    _,_,_,details,_,_ = admitted(prefix)
    for f,size,_ in finishes:
        if not math.isfinite(size) or size <= TOL:
            raise ValueError("Choose a positive edge finish larger than the geometry tolerance.")
        radial, axial = f["radial"], f["axial"]
        for other,s,_ in finishes:
            if identity(f) == identity(other):
                continue
            if (f["x"],f["y"]) == (other["x"],other["y"]):
                if f["z"] == other["z"] and f["dr"] != other["dr"]:
                    radial -= s
                if f["radius"] == other["radius"] and f["dz"] != other["dz"]:
                    axial -= s
        if min(radial-size,axial-size) <= TOL:
            raise ValueError("The finishes must leave positive wall, top land and cylindrical throat.")
        hole = next((a for a in f["faces"] if a.feature_kind == "hollow_floor_hole"),None)
        if hole:
            for d in details:
                if d.kind == "hollow_post_bore" or d.id == hole.feature_id:
                    continue
                other_size = max((s for fact,s,_ in finishes if any(a.feature_id == d.id and a.feature_kind == "hollow_floor_hole" for a in fact["faces"])),default=0)
                gap = math.dist((f["x"],f["y"]),d.p["center_uv"])-f["radius"]-d.p["diameter"]/2-size-other_size
                if gap <= TOL:
                    raise ValueError("The enlarged floor opening must clear neighboring holes and posts.")


def sharp_shape(prefix):
    source,hollow,ref,details,frame,_ = admitted(prefix)
    stock,cavity,_ = analytic_shapes(source,hollow.p["thickness"],ref.face.role)
    ideal = stock-cavity
    posts = {f.id:f for f in details if f.kind == "hollow_floor_boss"}
    for d in details:
        if d.kind == "hollow_floor_boss":ideal = ideal+post_tool(frame,d)
        elif d.kind == "hollow_post_bore":ideal = ideal-bore_tool(frame,posts[d.p["post_feature_id"]],d)
        else:ideal = ideal-floor_tool(frame,d,hollow.p["thickness"])
    return frame.location.inverse()*ideal


def verify_result(prefix, local, finishes):
    admit_finishes(prefix,finishes)
    ideal = sharp_shape(prefix)
    outside = ideal.bounding_box()
    tools = []
    for f,size,kind in finishes:
        tool = removal(f,size,kind)
        if any(tool.distance_to(previous) <= TOL for previous in tools):
            raise ValueError("Edge finishes must not touch or overlap each other.")
        tools.append(tool)
        ideal = ideal-tool
    verify_material(local,ideal)
    actual_bounds = local.bounding_box()
    if any(abs(a-b)>TOL for a,b in zip([*outside.min,*outside.max],[*actual_bounds.min,*actual_bounds.max])):
        raise ValueError("The edge finish changed the source's outside dimensions.")
    count = verify_surfaces(local,ideal)
    return dict(verified_surfaces=count,expected_volume_mm3=volume(ideal),measured_volume_mm3=volume(local),
        edge_finishes=len(finishes),finish_evidence=[dict(edge=f["label"],operation=kind,size_mm=size,
        radial_land_mm=f["radial"]-size-sum(s for other,s,_ in finishes if "perimeter" not in other and identity(other)!=identity(f)
            and (other["x"],other["y"],other["z"])==(f["x"],f["y"],f["z"]) and other["dr"]!=f["dr"]),
        cylindrical_span_mm=f["axial"]-size-sum(s for other,s,_ in finishes if "perimeter" not in other and identity(other)!=identity(f)
            and (other["x"],other["y"],other["radius"])==(f["x"],f["y"],f["radius"]) and other["dz"]!=f["dz"])) if "perimeter" not in f else
        dict(edge=f["label"],operation=kind,size_mm=size,top_land_mm=f["t"]-sum(s for other,s,_ in finishes if "perimeter" in other),
            axial_wall_span_mm=f["h"]-size,verified_sides=4) for f,size,kind in finishes])


def verify_material(local, ideal):
    if (not local.is_valid or len(local.solids()) != 1
            or not math.isclose(volume(local),volume(ideal),rel_tol=1e-7,abs_tol=TOL)
            or volume(local-ideal)+volume(ideal-local) > TOL):
        raise ValueError("The finish changed material outside its independently verified local removal.")


def verify_finished(plan, result):
    prefix,_,location,all_facts = facts(plan)
    evidence = verify_result(prefix,location.inverse()*result,finishes_for(plan,all_facts))
    return dict(nominal_details(prefix),**evidence,nominal_before_finishing=True,outside_unchanged=True)


def native_candidates(plan, solid, reference=None):
    # Discovery validates its solid; the builder verifies the sharp prefix and
    # each preceding result. Avoid repeating full-solid validation per lookup.
    _,hollow,location,all_facts = facts(plan)
    finished = {identity(f) for f,_,_ in finishes_for(plan,all_facts)}
    if len(finished) >= 8:
        return []
    faces = list(solid.faces())
    local_edges = [(location.inverse()*e,e) for e in solid.edges()]
    if len(faces)>2048 or len(local_edges)>4096:
        raise ValueError("This part exceeds the native edge inspection budget.")
    face_edges = [(f,list(f.edges())) for f in faces]
    if reference is not None:
        all_facts = [selected(all_facts,reference.model_dump(mode="json"))]
    result = []
    for fact in all_facts:
        if "perimeter" in fact:
            continue
        if identity(fact) in finished:
            continue
        edges = [original for e,original in local_edges if e.geom_type == GeomType.CIRCLE and e.is_closed
            and math.isclose(e.radius,fact["radius"],abs_tol=TOL)
            and math.isclose(e.length,2*math.pi*fact["radius"],rel_tol=1e-7)
            and math.dist(tuple(e.arc_center),(fact["x"],fact["y"],fact["z"])) < TOL
            and abs(abs(e.normal().Z)-1) < TOL]
        if len(edges) != 1:
            continue
        edge = edges[0]
        adjacent = [f for f,edges in face_edges if any(e.is_same(edge) for e in edges)]
        if len(adjacent)!=2 or {f.geom_type for f in adjacent}!={GeomType.PLANE,GeomType.CYLINDER}:
            continue
        from cadenza_geometry.spatial import _normal_at
        normals = [_normal_at(f,tuple(edge.position_at(.37))) for f in adjacent]
        if abs(sum(a*b for a,b in zip(*normals)))>TOL:
            continue
        ref = HollowEdgeReference(input_after_feature_id=plan.features[-1].id,hollow_feature_id=hollow.id,faces=fact["faces"])
        result.append((ref,edge,adjacent))
    return result


def apply_finish(plan, solid, parameters, kind):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet, BRepFilletAPI_MakeChamfer  # pyright: ignore[reportAttributeAccessIssue]
    from cadenza_geometry.edge_references import resolve_edge
    if parameters["edge"].get("version") == 6 and kind != "chamfer":
        raise ValueError("Version 6 rectangular rims support chamfer only.")
    prefix,_,location,all_facts = facts(plan)
    previous = finishes_for(plan,all_facts)
    if not previous:
        verify_hollow(prefix,solid)
    current = (selected(all_facts,parameters["edge"]),parameters["radius" if kind=="fillet" else "width"],kind)
    finishes = [*previous,current]
    admit_finishes(prefix,finishes)
    if "perimeter" in current[0]:
        from cadenza_geometry.rectangular_rim_verification import apply
        if plan.features[-1].id != parameters["edge"]["input_after_feature_id"]:
            raise ValueError("The rim input history changed. Select its perimeter again.")
        result=apply(solid,location,current[0],current[1],kind)
        verify_material(location.inverse()*result,location.inverse()*solid-removal(*current))
        return result
    edge,faces = resolve_edge(plan,solid,parameters["edge"])
    op = BRepFilletAPI_MakeChamfer(solid.wrapped) if kind=="chamfer" else BRepFilletAPI_MakeFillet(solid.wrapped)
    size = current[1]
    if kind=="chamfer":op.Add(size,size,edge.wrapped,faces[0].wrapped)
    else:op.Add(size,edge.wrapped)
    if op.NbContours()!=1 or op.NbEdges(1)!=1:
        raise ValueError("Only a single complete circular edge is supported.")
    op.Build()
    if not op.IsDone():
        raise ValueError("This edge finish could not be built. Choose a smaller size.")
    result = Solid(op.Shape())
    area = size**2*(1-math.pi/4) if kind=="fillet" else size**2/2
    moment = size**3*(5/6-math.pi/4) if kind=="fillet" else size**3/6
    expected = 2*math.pi*(current[0]["radius"]*area+current[0]["dr"]*moment)
    removed = volume(solid)-volume(result)
    if expected <= 0 or removed <= 0 or not math.isclose(removed,expected,rel_tol=1e-5,abs_tol=TOL):
        raise ValueError("The finish did not remove its expected positive local material.")
    # Check this local change against an independent cutter. The builder's final
    # verify_finished verifies the entire chain and every expected finite surface.
    local_input = location.inverse()*solid
    verify_material(location.inverse()*result,local_input-removal(current[0],size,kind))
    return result
