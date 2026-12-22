import math
from time import perf_counter
import pytest
from build123d import GeomType,Location
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.hollowing import verify_hollow,volume
from geometry_engine.tests.test_hollow_floor_holes import document as hole_document,plan,ROLES


def document(kind="box",role="top_face",thickness=2,rotation=(20,30,40),posts=None,reverse=False):
    raw=hole_document(kind,role,thickness,rotation,holes=[(2,[0,0])]).model_dump(mode="json")
    for i,(d,h,uv) in enumerate(posts if posts is not None else [(4,5,[-6,-5]),(4,10,[6,5])]):
        raw["features"].append(dict(id=f"feat_post_{i}",kind="hollow_floor_boss",parameters=dict(hollow_feature_id="feat_hollow",diameter=d,height=h,center_uv=uv)))
    if reverse:raw["features"][2:]=raw["features"][2:][::-1]
    return Ledger.model_validate(raw)


@pytest.mark.parametrize("kind,role",[("box",r) for r in ROLES]+[("cylinder",r) for r in ROLES[:2]])
@pytest.mark.parametrize("thickness",[1,2,4])
@pytest.mark.parametrize("rotation",[(0,0,0),(90,0,0),(20,30,40)])
def test_post_frames_and_mixed_order(kind,role,thickness,rotation):
    ledger=document(kind,role,thickness,rotation);p=plan(ledger);shape=build_solid(p)
    evidence=verify_hollow(p,shape);assert evidence["floor_holes"]==1 and evidence["floor_bosses"]==2
    # Independent table and world-space measurement, not the production frame helper.
    axes={"top_face":(2,1,0,1,1),"bottom_face":(2,-1,0,1,-1),"side_x_pos":(0,1,1,2,1),
        "side_x_neg":(0,-1,1,2,-1),"side_y_pos":(1,1,2,0,1),"side_y_neg":(1,-1,2,0,-1)}
    axis,sign,ui,vi,vs=axes[role];dims=[80,50,30] if kind=="box" else [40,40,30]
    local=Location((7,-13,11),rotation).inverse()*shape
    sides=[f for f in local.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-2)<1e-5]
    assert len(sides)==2
    for x,y,h in [(-6,-5,5),(6,5,10)]:
        center=[0,0,15];center[axis]+=sign*(-dims[axis]/2+thickness+h/2);center[ui]+=x;center[vi]+=y*vs
        assert any(math.dist(tuple((f.bounding_box().min+f.bounding_box().max)*.5),center)<1e-5 and f.area==pytest.approx(4*math.pi*h) for f in sides)
    base=build_solid(plan(hole_document(kind,role,thickness,rotation,holes=[(2,[0,0])])))
    assert volume(shape)==pytest.approx(volume(base)+math.pi*4*15)
    other=build_solid(plan(document(kind,role,thickness,rotation,reverse=True)))
    assert volume(shape-other)+volume(other-shape)<1e-5


@pytest.mark.parametrize("posts",[[(4,28,[8,0])],[(4,40,[8,0])],[(4,10,[36,0])],[(4,10,[0,0])],
    [(4,10,[3,0])],[(4,10,[8,0]),(4,10,[12,0])],[(4,10,[8,0]),(4,10,[8,0])]])
@pytest.mark.parametrize("reverse",[False,True])
def test_invalid_posts_reject_in_either_order(posts,reverse):
    with pytest.raises(Exception,match="headroom|clearance|overlap"):build_solid(plan(document(posts=posts,reverse=reverse)))


def test_capacity_and_wrong_geometry():
    raw=document(posts=[]).model_dump(mode="json");raw["features"]=raw["features"][:2]
    counts={"hollow_floor_hole":0,"hollow_floor_boss":0}
    for i,x in enumerate(range(-28,29,8)):
        for j,y in enumerate([-15,-5,5,15]):
            kind="hollow_floor_boss" if (i+j)%2==0 else "hollow_floor_hole";counts[kind]+=1
            raw["features"].append(dict(id=f"feat_detail_{i}_{j}",kind=kind,parameters=dict(hollow_feature_id="feat_hollow",diameter=2,center_uv=[x,y],**(dict(height=10) if kind.endswith("boss") else {}))))
    start=perf_counter();p=plan(Ledger.model_validate(raw));shape=build_solid(p);evidence=verify_hollow(p,shape)
    print(f"32-detail protected build and repeated verification: {perf_counter()-start:.3f}s")
    assert evidence["floor_holes"]==evidence["floor_bosses"]==16
    for kind in counts:
        extra=dict(id="feat_extra",kind=kind,parameters=dict(hollow_feature_id="feat_hollow",diameter=1,center_uv=[0,0],**(dict(height=5) if kind.endswith("boss") else {})))
        with pytest.raises(Exception,match="16"):build_solid(plan(Ledger.model_validate(dict(raw,features=[*raw["features"],extra]))))
    target=plan(document(posts=[(4,10,[8,0])]))
    for posts in [[(4,10,[9,0])],[(4*math.sqrt(2),5,[8,0])]]:
        wrong=build_solid(plan(document(posts=posts)))
        with pytest.raises(ValueError,match="location"):verify_hollow(target,wrong)


def test_floor_changes_and_unsupported_post_references():
    from cadenza_geometry.service import Build123dGeometryService
    raw=document(posts=[(4,27,[8,0])],rotation=(0,0,0)).model_dump(mode="json")
    raw["features"][0]["placement"]["origin"]=[0,0,0]
    service=Build123dGeometryService();ledger=Ledger.model_validate(raw)
    result=service.run_probe_query(ledger,dict(query_type="capture_surface_reference",point=[8,0,29],normal=[0,0,1]))
    assert result["status"]=="unsupported" and "reference" not in result
    result=service.run_probe_query(ledger,dict(query_type="capture_surface_reference",point=[10,0,15],normal=[1,0,0]))
    assert result["status"]=="unsupported" and "reference" not in result
    raw["features"][1]["parameters"]["thickness"]=4
    with pytest.raises(Exception,match="headroom"):build_solid(plan(Ledger.model_validate(raw)))

    raw["features"][1]["parameters"]["thickness"]=2
    raw["relationships"]=dict(parameters=dict(height=dict(unit="mm",value=28)),bindings=[dict(feature_id="feat_stock",target="height",expression="height")])
    with pytest.raises(Exception,match="headroom"):build_solid(plan(Ledger.model_validate(raw)))


@pytest.mark.parametrize("z",[3,-8])
def test_floating_and_wrong_direction_posts_are_rejected(z):
    from build123d import Solid,Plane
    raw=document(posts=[(4,10,[8,0])],rotation=(0,0,0)).model_dump(mode="json")
    raw["features"][0]["placement"]["origin"]=[0,0,0]
    target=plan(Ledger.model_validate(raw))
    raw["features"]=raw["features"][:3]
    base=build_solid(plan(Ledger.model_validate(raw)))
    wrong=base+Solid.make_cylinder(2,10,plane=Plane(origin=(8,0,z)))
    with pytest.raises(ValueError):verify_hollow(target,wrong)


@pytest.mark.parametrize("diameter,height",[(1e-8,10),(4,1e-8)])
def test_unbuildable_post_cannot_be_accepted_as_noop(diameter,height):
    with pytest.raises(Exception):build_solid(plan(document(posts=[(diameter,height,[8,0])])))
