import math
from typing import Any,cast
import pytest
from build123d import GeomType,Location,Solid,Plane
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.contracts import GeometryError
from cadenza_geometry.hollowing import verify_hollow,volume
from geometry_engine.tests.test_hollow_floor_bosses import document as post_document,plan,ROLES


def document(kind="box",role="top_face",thickness=2,rotation=(20,30,40),mode="blind",diameter: float=3,depth=8):
    raw=post_document(kind,role,thickness,rotation,posts=[(8,12,[6,5])]).model_dump(mode="json")
    raw["features"].append(dict(id="feat_bore",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_post_0",diameter=diameter,mode=mode,depth=depth if mode=="blind" else None)))
    return Ledger.model_validate(raw)


@pytest.mark.parametrize("kind,role",[("box",r) for r in ROLES]+[("cylinder",r) for r in ROLES[:2]])
@pytest.mark.parametrize("thickness",[1,2,4])
@pytest.mark.parametrize("rotation",[(0,0,0),(90,0,0),(20,30,40)])
@pytest.mark.parametrize("mode",["blind","to_floor"])
def test_bore_frames_retained_floor_and_closed_bottom(kind,role,thickness,rotation,mode):
    p=plan(document(kind,role,thickness,rotation,mode));shape=build_solid(p);evidence=verify_hollow(p,shape)
    d=8 if mode=="blind" else 12
    assert evidence["post_bores"]==evidence["floor_bosses"]==evidence["floor_holes"]==1
    assert evidence["bore_evidence"]==[dict(mode=mode,depth_mm=d,radial_wall_mm=2.5,post_web_mm=12-d,floor_mm=thickness,bottom_to_outside_mm=thickness+12-d)]
    base=build_solid(plan(post_document(kind,role,thickness,rotation,posts=[(8,12,[6,5])])))
    assert volume(base)-volume(shape)==pytest.approx(math.pi*1.5**2*d)
    axes={"top_face":(2,1,0,1,1),"bottom_face":(2,-1,0,1,-1),"side_x_pos":(0,1,1,2,1),"side_x_neg":(0,-1,1,2,-1),"side_y_pos":(1,1,2,0,1),"side_y_neg":(1,-1,2,0,-1)}
    axis,sign,ui,vi,vs=axes[role];dims=[80,50,30] if kind=="box" else [40,40,30]
    local=Location((7,-13,11),rotation).inverse()*shape
    expected=[0,0,15];expected[axis]+=sign*(-dims[axis]/2+thickness+12-d/2);expected[ui]+=6;expected[vi]+=5*vs
    bores=[f for f in local.faces() if f.geom_type==GeomType.CYLINDER and f.radius is not None and abs(f.radius-1.5)<1e-5]
    assert len(bores)==1 and math.dist(tuple((bores[0].bounding_box().min+bores[0].bounding_box().max)*.5),expected)<1e-5
    assert bores[0].area==pytest.approx(3*math.pi*d)


@pytest.mark.parametrize("diameter,depth",[(8,8),(9,8),(3,12),(3,13),(1e-8,8),(3,1e-8)])
def test_invalid_material_or_noop_rejected(diameter,depth):
    with pytest.raises(Exception):build_solid(plan(document(diameter=diameter,depth=depth)))


def test_equal_volume_wrong_depth_and_shift_are_not_accepted():
    p=plan(document());wrong=build_solid(plan(document(diameter=3*math.sqrt(2),depth=4)))
    with pytest.raises(ValueError):verify_hollow(p,wrong)
    raw=document().model_dump(mode="json");raw["features"][-2]["parameters"]["center_uv"]=[8,5]
    with pytest.raises(ValueError):verify_hollow(p,build_solid(plan(Ledger.model_validate(raw))))


def test_detail_order_and_upstream_dependencies():
    raw=document().model_dump(mode="json");raw["features"].append(raw["features"].pop(2))
    a=build_solid(plan(document()));b=build_solid(plan(Ledger.model_validate(raw)))
    assert volume(a-b)+volume(b-a)<1e-5
    raw["features"][2]["parameters"]["height"]=7
    with pytest.raises(Exception,match="Blind depth"):build_solid(plan(Ledger.model_validate(raw)))
    raw["features"][3]["parameters"].update(mode="to_floor",depth=None)
    evidence=cast(dict[str,Any],verify_hollow(plan(Ledger.model_validate(raw)),build_solid(plan(Ledger.model_validate(raw)))))
    assert evidence["bore_evidence"][0]["depth_mm"]==7


def test_floor_breakthrough_and_wrong_bottom_rejected():
    p=plan(document(rotation=(0,0,0),mode="to_floor"));shape=build_solid(p)
    # Independent world-space cutter: floor is Z=13, post centre X=13,Y=-8.
    broken=shape-Solid.make_cylinder(1.5,20,Plane(origin=(13,-8,10)))
    with pytest.raises(ValueError):verify_hollow(p,broken)
    blind=plan(document(rotation=(0,0,0)))
    wrong=build_solid(blind)-Solid.make_cylinder(1.5,2,Plane(origin=(13,-8,16)))
    with pytest.raises(ValueError):verify_hollow(blind,wrong)


def test_suppression_restores_solid_post_and_cannot_orphan_bore():
    raw=document().model_dump(mode="json");raw["features"][-1]["suppressed"]=True
    p=plan(Ledger.model_validate(raw));shape=build_solid(p)
    evidence=verify_hollow(p,shape);assert evidence["post_bores"]==0 and evidence["floor_bosses"]==1
    raw["features"][-2]["suppressed"]=True;raw["features"][-1]["suppressed"]=False
    with pytest.raises((ValueError,GeometryError)):build_solid(plan(Ledger.model_validate(raw)))


@pytest.mark.parametrize("diameter,depth",[(8-1e-6,8),(3,12-1e-6)])
def test_near_tolerance_residuals_rejected(diameter,depth):
    with pytest.raises((ValueError,GeometryError)):build_solid(plan(document(diameter=diameter,depth=depth)))


def test_mixed_bores_inline_build_and_unsupported_saved_surfaces():
    from cadenza_geometry.service import Build123dGeometryService
    raw=post_document(rotation=(0,0,0),posts=[(8,12,[-15,-5]),(8,12,[15,5])]).model_dump(mode="json")
    raw["features"][0]["placement"]["origin"]=[0,0,0]
    raw["features"].extend([
        dict(id="feat_blind",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_post_0",diameter=3,mode="blind",depth=8)),
        dict(id="feat_floor",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_post_1",diameter=4,mode="to_floor",depth=None))])
    ledger=Ledger.model_validate(raw);p=plan(ledger);shape=build_solid(p)
    evidence=cast(dict[str,Any],verify_hollow(p,shape))
    assert evidence["post_bores"]==2 and [b["depth_mm"] for b in evidence["bore_evidence"]]==[8,12]
    inline=Ledger.model_validate(dict(assembly=dict(parts=[dict(id="part_cup",features=raw["features"])],components=[dict(id="comp_cup",part_id="part_cup")])))
    service=Build123dGeometryService();assert service.build(inline).step
    for point,normal in [([-13.5,-5,10],[-1,0,0]),([-15,-5,6],[0,0,1]),([-12,-5,14],[0,0,1])]:
        result=service.run_probe_query(ledger,dict(query_type="capture_surface_reference",point=point,normal=normal))
        assert result["status"]=="unsupported" and "reference" not in result


def test_tilted_bore_corruption_rejected():
    raw=document(rotation=(0,0,0)).model_dump(mode="json")
    p=plan(Ledger.model_validate(raw));raw["features"].pop()
    base=build_solid(plan(Ledger.model_validate(raw)))
    cutter=Solid.make_cylinder(1.5,8.1,Plane(origin=(13,-8,17),z_dir=(.05,0,1)))
    with pytest.raises(ValueError):verify_hollow(p,base-cutter)
