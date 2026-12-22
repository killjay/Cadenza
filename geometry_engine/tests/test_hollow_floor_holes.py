import math
import pytest
from build123d import GeomType, Location
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.plan import resolve, BuildPlan
from cadenza_geometry.builder import build_solid
from cadenza_geometry.hollowing import verify_hollow, volume

ROLES=["top_face","bottom_face","side_x_pos","side_x_neg","side_y_pos","side_y_neg"]


def document(kind="box",role="top_face",thickness=2,rotation=(20,30,40),holes=None):
    return Ledger.model_validate(dict(features=[dict(id="feat_stock",kind=kind,
        parameters=dict(length=80,width=50,height=30) if kind=="box" else dict(diameter=40,height=30),
        placement=dict(origin=[7,-13,11],rotation_deg=rotation)),
        dict(id="feat_hollow",kind="hollow",parameters=dict(thickness=thickness,opening=dict(version=1,input_after_feature_id="feat_stock",
            face=dict(feature_id="feat_stock",feature_kind=kind,operation="add",role=role)))),
        *[dict(id=f"feat_floor_{i}",kind="hollow_floor_hole",parameters=dict(hollow_feature_id="feat_hollow",diameter=d,center_uv=uv))
          for i,(d,uv) in enumerate(holes if holes is not None else [(3,[0,0]),(3,[-6,-5]),(3,[6,5])])]]))


def plan(ledger):
    p=resolve(ledger.model_dump(mode="json"));assert isinstance(p,BuildPlan);return p


@pytest.mark.parametrize("kind,role",[("box",r) for r in ROLES]+[("cylinder",r) for r in ROLES[:2]])
@pytest.mark.parametrize("thickness",[1,2,4])
@pytest.mark.parametrize("rotation",[(0,0,0),(90,0,0),(20,30,40)])
def test_all_floor_frames_and_bores(kind,role,thickness,rotation):
    ledger=document(kind,role,thickness,rotation);p=plan(ledger);shape=build_solid(p)
    measured=verify_hollow(p,shape);assert measured["floor_holes"]==3
    # Independent axis table and measured bore centres catch shared builder/verifier frame mistakes.
    axes={"top_face":(2,1,0,1,1),"bottom_face":(2,-1,0,1,-1),"side_x_pos":(0,1,1,2,1),
        "side_x_neg":(0,-1,1,2,-1),"side_y_pos":(1,1,2,0,1),"side_y_neg":(1,-1,2,0,-1)}
    axis,sign,ui,vi,vs=axes[role];dims=[80,50,30] if kind=="box" else [40,40,30]
    local=Location((7,-13,11),rotation).inverse()*shape
    bores=[f for f in local.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-1.5)<1e-5]
    assert len(bores)==3
    for uv in [(0,0),(-6,-5),(6,5)]:
        center=[0,0,15];center[axis]+=sign*(-dims[axis]/2+thickness/2);center[ui]+=uv[0];center[vi]+=uv[1]*vs
        assert any(math.dist(tuple((f.bounding_box().min+f.bounding_box().max)*.5),center)<1e-5 for f in bores)
    if kind=="box":
        inner=[d-(thickness if i==axis else 2*thickness) for i,d in enumerate(dims)]
        expected=math.prod(dims)-math.prod(inner)-3*math.pi*1.5**2*thickness
    else:expected=math.pi*20**2*30-math.pi*(20-thickness)**2*(30-thickness)-3*math.pi*1.5**2*thickness
    assert volume(shape)==pytest.approx(expected)


@pytest.mark.parametrize("holes",[[(4,[36,0])],[(4,[36.01,0])],[(4,[0,0]),(4,[4,0])],[(4,[0,0]),(4,[0,0])]])
def test_wall_tangency_and_overlap_reject(holes):
    with pytest.raises(Exception,match="clearance|overlap"):build_solid(plan(document(holes=holes)))


def test_hole_count_boundary_and_same_volume_wrong_position():
    holes=[(2,[x,y]) for x in [-15,-5,5,15] for y in [-15,-5,5,15]]
    p=plan(document(holes=holes));assert verify_hollow(p,build_solid(p))["floor_holes"]==16
    with pytest.raises(Exception,match="16"):build_solid(plan(document(holes=holes+[(2,[0,0])])))
    p=plan(document(holes=[(4,[0,0])]))
    wrong=build_solid(plan(document(holes=[(4,[5,0])])))
    with pytest.raises(ValueError,match="location"):verify_hollow(p,wrong)


def test_upstream_bound_dimension_and_thickness_collapse():
    raw=document(holes=[(4,[0,10])]).model_dump(mode="json")
    raw["relationships"]=dict(parameters=dict(width=dict(unit="mm",value=20)),bindings=[dict(feature_id="feat_stock",target="width",expression="width")])
    with pytest.raises(Exception,match="clearance"):build_solid(plan(Ledger.model_validate(raw)))
    raw=document(thickness=4,holes=[(4,[0,20])]).model_dump(mode="json")
    with pytest.raises(Exception,match="clearance"):build_solid(plan(Ledger.model_validate(raw)))


@pytest.mark.parametrize("kind",["box","cylinder"])
def test_new_inner_surfaces_do_not_claim_stock_references(kind):
    from cadenza_geometry.service import Build123dGeometryService
    raw=document(kind,rotation=(0,0,0),holes=[(4,[0,0])]).model_dump(mode="json")
    raw["features"][0]["placement"]["origin"]=[0,0,0]
    ledger=Ledger.model_validate(raw);service=Build123dGeometryService()
    def capture(point,normal):
        return service.run_probe_query(ledger,dict(query_type="capture_surface_reference",point=point,normal=normal))
    for point,normal in [([2,0,1],[-1,0,0]),([8,0,2],[0,0,1])]:
        result=capture(point,normal)
        assert result["status"]=="unsupported" and "reference" not in result
    assert capture([0,0,0],[0,0,-1])["status"]=="missing"
    outside=capture([8,0,0],[0,0,-1])
    assert outside["status"]=="resolved" and outside["reference"]["role"]=="bottom_face"
