"""Production edge resolution and final nominal bores for profile extrusions."""
import json
import math
from copy import deepcopy
from pathlib import Path
import pytest
from build123d import Edge
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.service import Build123dGeometryService
from cadenza_geometry.edge_references import native_candidates, resolve_edge
from cadenza_geometry.profile_edge_verification import verify_profile_openings
from cadenza_geometry.contracts import GeometryError


def fixture(circular=False, rotation=(0, 0, 0)):
    raw = json.loads((Path(__file__).parents[2]/"shared/contract_fixtures/profile_edge_plate.json").read_text())
    raw["features"][0]["placement"]["rotation_deg"] = list(rotation)
    if circular:
        p = raw["features"][0]["parameters"]
        p["entities"] = [dict(id="ent_outer",kind="circle",operation="add",diameter=60,x=0,y=0),
            dict(id="ent_bore",kind="circle",operation="subtract",diameter=20,x=0,y=0)]
        p["constraints"] = [dict(id=f"con_{i}_{k}",kind="dimension",entity_id=e["id"],parameter=k,value=v)
            for i,e in enumerate(p["entities"]) for k,v in e.items() if k in ("diameter","x","y")]
    return raw


def compile(raw):
    return Build123dGeometryService()._compile(Ledger.model_validate(raw))


def pick(built, role="bore", end="top_face", entity="ent_bore"):
    pair = {role, end}
    return next((r,e) for r,e,_ in native_candidates(built.plan,built.solid,3)
        if {a.role for a in r.faces} == pair and any(a.entity_id == entity for a in r.faces))


def finish(raw, operation="fillet", role="bore", end="top_face", entity="ent_bore", size=1, fid="feat_finish"):
    ref,_ = pick(compile(raw),role,end,entity)
    raw["features"].append(dict(id=fid,kind=operation,parameters=dict(edge=ref.model_dump(mode="json"),
        **{("radius" if operation=="fillet" else "width"):size})))
    return raw


@pytest.mark.parametrize("circular,role,end,entity", [(False,"side_x_pos","top_face","ent_outer"),
    (False,"side_x_pos","side_y_pos","ent_outer"),(True,"lateral_face","top_face","ent_outer"),
    (True,"lateral_face","bottom_face","ent_outer"),(False,"bore","top_face","ent_bore"),
    (False,"bore","bottom_face","ent_bore"),(True,"bore","top_face","ent_bore"),(True,"bore","bottom_face","ent_bore")])
@pytest.mark.parametrize("operation", ["fillet","chamfer"])
@pytest.mark.parametrize("rotation", [(0,0,0),(90,0,0),(20,30,40)])
def test_native_profile_edges(circular,role,end,entity,operation,rotation):
    raw=fixture(circular,rotation);original=compile(raw)
    assert not native_candidates(original.plan,original.solid,1)
    assert not native_candidates(original.plan,original.solid,2)
    ref,edge=pick(original,role,end,entity)
    finish(raw,operation,role,end,entity)
    built=compile(raw)
    area=1-math.pi/4
    expected=(edge.length*area if ref.curve=="line" else 2*math.pi*(edge.radius*area+5/6-math.pi/4)
        if role=="bore" else 2*math.pi*((edge.radius-1)*area+1/6)) if operation=="fillet" else (
        edge.length/2 if ref.curve=="line" else math.pi*edge.radius+(1 if role=="bore" else -1)*math.pi/3)
    assert sum(s.volume for s in original.solid.solids())-sum(s.volume for s in built.solid.solids())==pytest.approx(expected,rel=1e-6)
    effects=verify_profile_openings(built.plan,built.solid)
    assert effects==dict(verified_openings=1 if circular else 2,finished_openings=int(role=="bore"),
        untouched_openings=(1 if circular else 2)-int(role=="bore"))
    assert built.solid.is_valid and len(built.solid.solids())==1
    if role=="bore":
        assert not any(any(a.entity_id==entity and a.role=="bore" for a in r.faces) for r,_,_ in native_candidates(built.plan,built.solid,3))


def test_two_equal_bores_keep_entity_identity_and_upstream_edits():
    raw=finish(fixture()); reference=deepcopy(raw["features"][-1]["parameters"]["edge"])
    p=raw["features"][0]["parameters"]
    p["entities"][1:]=reversed(p["entities"][1:])
    for c in p["constraints"]:
        if c["entity_id"]=="ent_bore" and c["parameter"]=="diameter":c["value"]=10
        if c["entity_id"]=="ent_bore" and c["parameter"]=="x":c["value"]=-15
    raw["features"][1]["parameters"]["amount"]=15
    built=compile(raw)
    assert raw["features"][-1]["parameters"]["edge"]==reference
    assert verify_profile_openings(built.plan,built.solid)["finished_openings"]==1
    finish(raw,"chamfer",entity="ent_second",fid="feat_second_finish")
    built=compile(raw)
    assert verify_profile_openings(built.plan,built.solid)["finished_openings"]==2


@pytest.mark.parametrize("mutation",["oversize","taper","negative","duplicate","cut","retarget"])
def test_unsupported_changes_reject(mutation):
    raw=finish(fixture())
    if mutation=="oversize":raw["features"][-1]["parameters"]["radius"]=20
    if mutation=="taper":raw["features"][1]["parameters"]["taper"]=2
    if mutation=="negative":raw["features"][1]["parameters"]["amount"]=-12
    if mutation=="duplicate":raw["features"].insert(2,dict(raw["features"][1],id="feat_duplicate"))
    if mutation=="retarget":raw["features"][0]["id"]="feat_replaced"
    if mutation=="cut":raw["features"].append(dict(id="feat_cut",kind="hole",parameters=dict(diameter=2,through=True),placement=dict(origin=[11,-7,35])))
    with pytest.raises((ValueError,GeometryError)):compile(raw)


def test_native_edge_enumeration_and_orientation_do_not_define_identity(monkeypatch):
    built=compile(fixture(True));ref,edge=pick(built)
    cls=type(built.solid);original=cls.edges
    monkeypatch.setattr(cls,"edges",lambda self,*a,**kw:list(reversed([Edge(e.wrapped.Reversed()) for e in original(self,*a,**kw)])))
    resolved,_=resolve_edge(built.plan,built.solid,ref)
    assert resolved.is_same(edge)


def test_both_ends_and_suppressed_restore_cannot_bypass_native_scope():
    raw=fixture();bottom,_=pick(compile(raw),end="bottom_face")
    finish(raw)
    raw["features"].append(dict(id="feat_second_end",kind="chamfer",parameters=dict(width=1,
        edge=bottom.model_dump(mode="json")|dict(input_after_feature_id="feat_finish"))))
    with pytest.raises(GeometryError):compile(raw)
    raw["features"].pop()
    raw["features"][-1]["suppressed"]=True
    raw["features"][1]["parameters"]["taper"]=1
    assert compile(raw).solid.is_valid
    raw["features"][-1]["suppressed"]=False
    with pytest.raises(GeometryError):compile(raw)
