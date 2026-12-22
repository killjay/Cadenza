"""Complete rectangular rim finishes with independent corner removal."""
import math
from build123d import Face, GeomType, Plane, Shell, Solid, Wire
from cadenza_geometry.frames import to_world
from cadenza_contracts.edge_reference import RectangularRimReference, RoundedRectangularRimReference
from cadenza_geometry.hollow_details import TOL, admitted, cavity_depth
from cadenza_geometry.hollowing import volume


def facts(prefix):
    source,hollow,ref,_,frame,_=admitted(prefix)
    if source.kind != "box":
        return []
    dimensions=[source.p[k] for k in ("length","width","height")]
    a,b=[sum(abs(c)*d for c,d in zip(v,dimensions)) for v in (frame.x_dir,frame.y_dir)]
    return [dict(perimeter=perimeter,label=f"{perimeter.title()} opening rim (4 sides)",
        a=a,b=b,h=cavity_depth(source,hollow),t=hollow.p["thickness"],
        stock_feature_id=source.id,hollow_feature_id=hollow.id,opening_role=ref.face.role)
        for perimeter in ("outer","inner")]


def corners(fact):
    a,b,h=fact["a"],fact["b"],fact["h"]
    if fact["perimeter"]=="inner":a,b=a-2*fact["t"],b-2*fact["t"]
    return [(-a/2,-b/2,h),(a/2,-b/2,h),(a/2,b/2,h),(-a/2,b/2,h)]


def reference(fact, predecessor, version=6):
    cls = RoundedRectangularRimReference if version == 7 else RectangularRimReference
    return cls(input_after_feature_id=predecessor,**{
        k:fact[k] for k in ("stock_feature_id","hollow_feature_id","opening_role","perimeter")})


def selected(all_facts, raw):
    cls = RoundedRectangularRimReference if raw.get('version') == 7 else RectangularRimReference
    ref=cls.model_validate(raw)
    matches=[f for f in all_facts if "perimeter" in f and reference(f,ref.input_after_feature_id,ref.version)==ref]
    if len(matches)!=1:
        raise ValueError("The rectangular rim lost its original box or opening. No perimeter was substituted.")
    return matches[0]


def admit(finishes):
    rims=[(f,s,k) for f,s,k in finishes if "perimeter" in f]
    for f,s,kind in rims:
        land=f["t"]-sum(size for _,size,_ in rims)
        if (kind not in ("chamfer", "fillet") or not math.isfinite(s) or s<=TOL
                or min(land,f["h"]-s,f["a"]-2*s,f["b"]-2*s)<=TOL):
            raise ValueError("Rim finishes must leave positive top land, wall span and cavity; choose a smaller size.")


def removal(fact,size,kind="chamfer"):
    if kind == "fillet":
        from cadenza_geometry.rectangular_rim_fillet import removal as rounded_removal
        return rounded_removal(fact,size)
    a,b,h,t=(fact[k] for k in ("a","b","h","t"))
    inner=fact["perimeter"]=="inner"
    if inner:a,b=a-2*t,b-2*t
    top=(a+2*size,b+2*size) if inner else (a-2*size,b-2*size)
    def points(dim,z):
        x,y=dim
        return [(-x/2,-y/2,z),(x/2,-y/2,z),(x/2,y/2,z),(-x/2,y/2,z)]
    lo,hi=points((a,b),h-size),points(top,h)
    polygons=[list(reversed(lo)),hi,*[[lo[i],lo[(i+1)%4],hi[(i+1)%4],hi[i]] for i in range(4)]]
    tapered=Solid(Shell([Face(Wire.make_polygon(p,close=True)) for p in polygons]))
    if not tapered.is_valid or len(tapered.faces())!=6 or any(f.geom_type!=GeomType.PLANE for f in tapered.faces()):
        raise ValueError("The independent rectangular corner construction is invalid.")
    prism=Solid.make_box(a,b,size,Plane(origin=(-a/2,-b/2,h-size)))
    tool=tapered-prism if inner else prism-tapered
    if not math.isclose(volume(tool),expected_volume(fact,size),rel_tol=1e-7,abs_tol=TOL):
        raise ValueError("The rectangular rim removal lost its analytic corner volume.")
    return tool


def expected_volume(fact,size):
    a,b=fact["a"],fact["b"]
    inner=fact["perimeter"]=="inner"
    if inner:a,b=a-2*fact["t"],b-2*fact["t"]
    return (a+b)*size**2+(1 if inner else -1)*4*size**3/3


def resolve(solid,location,fact):
    edges=[(location.inverse()*e,e) for e in solid.edges()]
    face_edges=[(f,list(f.edges())) for f in solid.faces()]
    if len(edges)>4096 or len(face_edges)>2048:
        raise ValueError("This part exceeds the native edge inspection budget.")
    points=corners(fact);result=[]
    for start,end in zip(points,points[1:]+points[:1]):
        matches=[original for e,original in edges if e.geom_type==GeomType.LINE
            and math.isclose(e.length,math.dist(start,end),abs_tol=TOL,rel_tol=1e-7)
            and ((math.dist(tuple(e.position_at(0)),start)<TOL and math.dist(tuple(e.position_at(1)),end)<TOL)
                or (math.dist(tuple(e.position_at(1)),start)<TOL and math.dist(tuple(e.position_at(0)),end)<TOL))]
        if len(matches)!=1:
            raise ValueError("The rectangular rim is missing, split or ambiguous. Select a complete perimeter.")
        edge=matches[0]
        adjacent=[f for f,es in face_edges if any(e.is_same(edge) for e in es)]
        if len(adjacent)!=2 or any(f.geom_type!=GeomType.PLANE for f in adjacent):
            raise ValueError("The rectangular rim must join its opening plane and original straight walls.")
        local_faces=[location.inverse()*f for f in adjacent]
        opening=[f for f in local_faces if abs(abs(f.normal_at().Z)-1)<TOL and abs(f.center().Z-fact["h"])<TOL]
        if len(opening)!=1 or abs(local_faces[0].normal_at().dot(local_faces[1].normal_at()))>TOL:
            raise ValueError("The rim's finite incident planes changed.")
        result.append((edge,adjacent))
    return result


def apply(solid,location,fact,size,kind="chamfer"):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet  # pyright: ignore[reportAttributeAccessIssue]
    edges=resolve(solid,location,fact)
    op=BRepFilletAPI_MakeChamfer(solid.wrapped) if kind == "chamfer" else BRepFilletAPI_MakeFillet(solid.wrapped)
    for edge,faces in edges:
        if kind == "chamfer":op.Add(size,size,edge.wrapped,faces[0].wrapped)
        else:op.Add(size,edge.wrapped)
    selected=[op.Edge(i,j) for i in range(1,op.NbContours()+1) for j in range(1,op.NbEdges(i)+1)]
    if len(selected)!=4 or any(sum(e.wrapped.IsSame(x) for x in selected)!=1 for e,_ in edges):
        raise ValueError("The rim finish must affect exactly its four selected edges.")
    op.Build()
    if not op.IsDone():
        raise ValueError("This rim finish could not be built. Choose a smaller size.")
    result=Solid(op.Shape());removed=volume(solid)-volume(result)
    expected = expected_volume(fact,size)
    if kind == "fillet":
        from cadenza_geometry.rectangular_rim_fillet import expected_volume as rounded_volume
        expected = rounded_volume(fact,size)
    if removed<=0 or not math.isclose(removed,expected,rel_tol=1e-5,abs_tol=TOL):
        raise ValueError("The rim finish did not remove its expected positive corner material.")
    return result


def candidates(plan,solid,reference_version=6):
    from cadenza_geometry.hollow_edge_verification import facts as all_facts, finishes_for, identity
    _,_,location,available=all_facts(plan)
    finished={identity(f) for f,_,_ in finishes_for(plan,available)}
    if len(finished)>=8:return []
    result=[]
    for fact in available:
        if "perimeter" not in fact or identity(fact) in finished:continue
        try:resolve(solid,location,fact)
        except ValueError:continue
        points=corners(fact)
        world=[list(to_world(location,p)) for p in [*points,points[0]]]
        result.append(dict(id="rim_"+fact["perimeter"],label=fact["label"],
            reference=reference(fact,plan.features[-1].id,7 if reference_version >= 7 else 6).model_dump(mode="json"),points=world))
    return result
