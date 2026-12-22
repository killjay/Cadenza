"""Owner-relative floor cuts/posts and independently verified final material."""
import math
from dataclasses import replace
from build123d import Solid, Plane, GeomType
from cadenza_contracts.hollowing import HollowFloorHoleParameters, HollowFloorBossParameters, HollowPostBoreParameters
from cadenza_geometry.frames import feature_location
from cadenza_geometry.hollowing import source_for, analytic_shapes, ROLES, volume, verify_surfaces

TOL = 1e-5


def chain(plan):
    if len(plan.features) < 2 or plan.features[1].kind != "hollow":
        raise ValueError("Floor holes require one stock followed by its Hollow feature.")
    hollow = plan.features[1]
    source, ref = source_for(replace(plan, features=plan.features[:1]), hollow.p["opening"])
    details = plan.features[2:]
    kinds = ("hollow_floor_hole", "hollow_floor_boss", "hollow_post_bore")
    if any(f.kind not in kinds for f in details) or any(sum(f.kind == k for f in details) > 16 for k in kinds):
        raise ValueError("Only up to 16 floor holes and 16 mounting posts with one bore each may follow hollowing; other features before or after are unsupported.")
    for f in [hollow, *details]:
        if f.origin != (0, 0, 0) or f.rotation_deg != (0, 0, 0) or f.relative_to:
            raise ValueError("Hollow details use their owner frame, not their own placement.")
    posts, bored = {}, set()
    for f in details:
        if f.kind == "hollow_post_bore":
            bore = HollowPostBoreParameters.model_validate(f.p)
            if bore.post_feature_id not in posts or bore.post_feature_id in bored:
                raise ValueError("A post bore requires one preceding mounting post without another bore")
            bored.add(bore.post_feature_id)
            bore_depth(posts[bore.post_feature_id], f)
            continue
        if f.kind == "hollow_floor_boss":
            posts[f.id] = f
        hole = (HollowFloorBossParameters if f.kind == "hollow_floor_boss" else HollowFloorHoleParameters).model_validate(f.p)
        if hole.hollow_feature_id != hollow.id:
            raise ValueError("The floor detail's Hollow owner changed.")
    return source, hollow, ref, details


def floor_frame(source, hollow):
    axis, sign = ROLES[hollow.p["opening"]["face"]["role"]]
    p, t = source.p, hollow.p["thickness"]
    dimensions = [p["length"], p["width"], p["height"]] if source.kind == "box" else [p["diameter"], p["diameter"], p["height"]]
    normal = [0, 0, 0]; normal[axis] = sign
    u = [0, 0, 0]; u[(axis+1) % 3 if axis != 2 else 0] = 1
    origin = [0, 0, dimensions[2]/2]
    origin[axis] += sign*(-dimensions[axis]/2+t)
    return Plane(origin=origin, x_dir=u, z_dir=normal)


def admitted(plan):
    source, hollow, ref, details = chain(plan)
    t = hollow.p["thickness"]
    analytic_shapes(source, t, ref.face.role)
    frame = floor_frame(source, hollow)
    dimensions = [source.p["length"], source.p["width"], source.p["height"]] if source.kind == "box" else None
    clearances = []
    footprints = [f for f in details if f.kind != "hollow_post_bore"]
    for i, f in enumerate(footprints):
        x, y = f.p["center_uv"]; r = f.p["diameter"]/2
        if f.kind == "hollow_floor_boss" and cavity_depth(source, hollow)-f.p["height"] <= TOL:
            raise ValueError("The mounting post needs positive headroom below the opening.")
        if dimensions:
            widths = [sum(abs(component)*length for component, length in zip(direction, dimensions)) for direction in (frame.x_dir, frame.y_dir)]
            clearance = min(widths[0]/2-t-abs(x)-r, widths[1]/2-t-abs(y)-r)
        else:
            clearance = source.p["diameter"]/2-t-math.hypot(x, y)-r
        if clearance <= TOL:
            raise ValueError("Floor details must stay inside the cavity footprint with positive clearance from the walls.")
        clearances.append(clearance)
        for previous in footprints[:i]:
            gap = math.dist(f.p["center_uv"], previous.p["center_uv"])-r-previous.p["diameter"]/2
            if gap <= TOL:
                raise ValueError("Floor holes and mounting posts must not overlap or touch.")
    return source, hollow, ref, details, frame, clearances


def cavity_depth(source, hollow):
    axis, _ = ROLES[hollow.p["opening"]["face"]["role"]]
    return source.p[("length", "width", "height")[axis]]-hollow.p["thickness"]


def bore_depth(post, bore):
    if (post.p["diameter"]-bore.p["diameter"])/2 <= TOL:
        raise ValueError("The bore must leave positive radial material inside the post")
    depth = post.p["height"] if bore.p["mode"] == "to_floor" else bore.p["depth"]
    if bore.p["mode"] == "blind" and post.p["height"]-depth <= TOL:
        raise ValueError("Blind depth must stay above the inner floor. Choose To inner floor for that termination.")
    return depth


def bore_tool(frame, post, bore, overrun=0.0):
    x,y = post.p["center_uv"]; depth = bore_depth(post, bore)
    return frame.location*Solid.make_cylinder(bore.p["diameter"]/2,depth+overrun,
        plane=Plane(origin=(x,y,post.p["height"]-depth)))


def apply_post_bore(plan, solid):
    source, _, _, details, frame, _ = admitted(plan)
    bore = details[-1]
    post = next(f for f in details if f.id == bore.p["post_feature_id"])
    result = solid-feature_location(source,plan)*bore_tool(frame,post,bore,.001)
    expected = math.pi*(bore.p["diameter"]/2)**2*bore_depth(post,bore)
    if not result.is_valid or len(result.solids()) != 1 or not math.isclose(volume(solid)-volume(result),expected,rel_tol=1e-7,abs_tol=TOL):
        raise ValueError("The post bore did not remove its expected material from one solid")
    return result


def post_tool(frame, detail):
    x, y = detail.p["center_uv"]
    return frame.location * Solid.make_cylinder(detail.p["diameter"]/2, detail.p["height"], plane=Plane(origin=(x, y, 0)))


def apply_floor_boss(plan, solid):
    source, _, _, details, frame, _ = admitted(plan)
    if not details or details[-1].kind != "hollow_floor_boss":
        raise ValueError("Choose a mounting post to build.")
    detail = details[-1]
    result = solid+feature_location(source, plan)*post_tool(frame, detail)
    expected = math.pi*(detail.p["diameter"]/2)**2*detail.p["height"]
    if not result.is_valid or len(result.solids()) != 1 or not math.isclose(volume(result)-volume(solid), expected, rel_tol=1e-7, abs_tol=TOL):
        raise ValueError("The mounting post did not join the floor with its expected volume.")
    return result


def floor_tool(frame, detail, thickness, overrun=0.0):
    x, y = detail.p["center_uv"]
    return frame.location * Solid.make_cylinder(detail.p["diameter"]/2, thickness+2*overrun,
        plane=Plane(origin=(x, y, -thickness-overrun)))


def apply_floor_hole(plan, solid):
    source, hollow, _, details, frame, _ = admitted(plan)
    if not details:
        raise ValueError("Choose a floor hole to build.")
    result = solid-feature_location(source, plan)*floor_tool(frame, details[-1], hollow.p["thickness"], .001)
    expected = math.pi*(details[-1].p["diameter"]/2)**2*hollow.p["thickness"]
    if not result.is_valid or len(result.solids()) != 1 or not math.isclose(volume(solid)-volume(result), expected, rel_tol=1e-7, abs_tol=TOL):
        raise ValueError("The floor hole did not remove the expected material from one connected solid.")
    return result


def verify_details(plan, result):
    source, hollow, ref, details, frame, _ = admitted(plan)
    t = hollow.p["thickness"]
    stock, cavity, expected = analytic_shapes(source, t, ref.face.role)
    ideal = stock-cavity
    posts = {f.id:f for f in details if f.kind == "hollow_floor_boss"}
    bores_by_post = {f.p["post_feature_id"]:f for f in details if f.kind == "hollow_post_bore"}
    for detail in details:
        if detail.kind == "hollow_floor_boss":
            ideal = ideal+post_tool(frame, detail)
            expected += math.pi*(detail.p["diameter"]/2)**2*detail.p["height"]
        elif detail.kind == "hollow_post_bore":
            post = posts[detail.p["post_feature_id"]]
            ideal = ideal-bore_tool(frame,post,detail)
            expected -= math.pi*(detail.p["diameter"]/2)**2*bore_depth(post,detail)
        else:
            ideal = ideal-floor_tool(frame, detail, t)
            expected -= math.pi*(detail.p["diameter"]/2)**2*t
    local = feature_location(source, plan).inverse()*result
    if not local.is_valid or len(local.solids()) != 1 or not math.isclose(volume(local), expected, rel_tol=1e-7, abs_tol=TOL):
        raise ValueError("The detailed hollow has unexpected volume or disconnected material.")
    if volume(local-ideal)+volume(ideal-local) > TOL:
        raise ValueError("A floor detail or cavity differs from its intended location and depth.")
    if any(abs(a-b) > TOL for a, b in zip([*local.bounding_box().min, *local.bounding_box().max], [*stock.bounding_box().min, *stock.bounding_box().max])):
        raise ValueError("Floor details changed outside dimensions.")
    count = verify_surfaces(local, ideal)
    in_floor = frame.location.inverse()*local
    for detail in details:
        if detail.kind == "hollow_post_bore":
            post = posts[detail.p["post_feature_id"]]
            x,y = post.p["center_uv"]; r = detail.p["diameter"]/2
            h = post.p["height"]; d = bore_depth(post,detail); z = h-d
            sides, bottoms = [], []
            for face in in_floor.faces():
                bb = face.bounding_box()
                bounds = [*bb.min,*bb.max]
                if face.geom_type == GeomType.CYLINDER and abs(face.radius-r) < TOL and all(abs(a-b)<TOL for a,b in zip(bounds,[x-r,y-r,z,x+r,y+r,h])):
                    sides.append(face)
                if face.geom_type == GeomType.PLANE and all(abs(a-b)<TOL for a,b in zip(bounds,[x-r,y-r,z,x+r,y+r,z])):
                    bottoms.append(face)
            if len(sides)!=1 or len(bottoms)!=1 or not math.isclose(sides[0].area,2*math.pi*r*d,rel_tol=1e-7,abs_tol=TOL) or not math.isclose(bottoms[0].area,math.pi*r*r,rel_tol=1e-7,abs_tol=TOL):
                raise ValueError("A post bore lost its intended cylinder or closed flat bottom")
            loops = [e for e in sides[0].edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
            if len(loops)!=2 or any(abs(e.radius-r)>TOL for e in loops):
                raise ValueError("A post bore lost its complete circular boundaries")
            continue
        x, y = detail.p["center_uv"]; r = detail.p["diameter"]/2
        if detail.kind == "hollow_floor_boss":
            h = detail.p["height"]
            bore = bores_by_post.get(detail.id)
            inner_radius = bore.p["diameter"]/2 if bore else 0
            sides, tops = [], []
            for face in in_floor.faces():
                bb = face.bounding_box()
                if face.geom_type == GeomType.CYLINDER and abs(face.radius-r) < TOL and all(abs(a-b) < TOL for a,b in zip([*bb.min,*bb.max], [x-r,y-r,0,x+r,y+r,h])):
                    sides.append(face)
                if face.geom_type == GeomType.PLANE and all(abs(a-b) < TOL for a,b in zip([*bb.min,*bb.max], [x-r,y-r,h,x+r,y+r,h])):
                    tops.append(face)
            if len(sides) != 1 or len(tops) != 1 or not math.isclose(sides[0].area,2*math.pi*r*h,rel_tol=1e-7,abs_tol=TOL) or not math.isclose(tops[0].area,math.pi*(r*r-inner_radius*inner_radius),rel_tol=1e-7,abs_tol=TOL):
                raise ValueError("A mounting post lost its expected side span or top material.")
            if bore:
                circles = [e for e in tops[0].edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
                if len(circles)!=2 or any(abs(a-b)>TOL for a,b in zip(sorted(e.radius for e in circles),[inner_radius,r])):
                    raise ValueError("A bored post lost its concentric annular top")
            continue
        bores = []
        for face in in_floor.faces():
            if face.geom_type != GeomType.CYLINDER or abs(face.radius-r) > TOL:
                continue
            bb = face.bounding_box()
            if all(abs(a-b) < TOL for a, b in zip([*bb.min, *bb.max], [x-r, y-r, -t, x+r, y+r, 0])):
                bores.append(face)
        if len(bores) != 1 or not math.isclose(bores[0].area, 2*math.pi*r*t, rel_tol=1e-7, abs_tol=TOL):
            raise ValueError("A floor bore lost its expected radius, position or wall span.")
        loops = [e for e in bores[0].edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
        if len(loops) != 2 or any(abs(e.radius-r) > TOL for e in loops):
            raise ValueError("Each floor hole needs two complete circular openings.")
    return dict(nominal_details(plan), outside_unchanged=True, verified_surfaces=count,
        expected_volume_mm3=expected, measured_volume_mm3=volume(local))


def nominal_details(plan):
    """Declared dimensions for a verified sharp prefix; no claim about finished spans."""
    source,hollow,ref,details,_,clearances = admitted(plan)
    t = hollow.p["thickness"]
    posts = {f.id:f for f in details if f.kind == "hollow_floor_boss"}
    bore_evidence = []
    for detail in details:
        if detail.kind != "hollow_post_bore":
            continue
        post = posts[detail.p["post_feature_id"]]
        depth = bore_depth(post,detail); web = post.p["height"]-depth
        bore_evidence.append(dict(mode=detail.p["mode"],depth_mm=depth,radial_wall_mm=(post.p["diameter"]-detail.p["diameter"])/2,
            post_web_mm=web,floor_mm=t,bottom_to_outside_mm=t+web))
    return dict(thickness_mm=t, direction="inward", opening=ref.face.role,
        floor_holes=sum(d.kind == "hollow_floor_hole" for d in details), floor_bosses=sum(d.kind == "hollow_floor_boss" for d in details),
        post_bores=len(bore_evidence), bore_evidence=bore_evidence,
        post_heights_mm=[d.p["height"] for d in details if d.kind == "hollow_floor_boss"],
        minimum_headroom_mm=min((cavity_depth(source,hollow)-d.p["height"] for d in details if d.kind == "hollow_floor_boss"),default=None),
        minimum_wall_clearance_mm=min(clearances) if clearances else None)
