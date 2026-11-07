import math
from copy import deepcopy
from typing import Any
import pytest
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.service import Build123dGeometryService
from cadenza_geometry.edge_references import native_candidates
from cadenza_geometry.revolve_edge_verification import verify_revolve_segments


def fixture(bore=False, rotation=(0, 0, 0)) -> dict[str, Any]:
    points = ([[10, 5], [40, 5], [40, 50], [20, 50], [20, 25], [10, 25]] if bore
        else [[0, 5], [30, 5], [30, 20], [15, 20], [15, 50], [0, 50]])
    return dict(features=[dict(id="feat_turn", kind="revolve", parameters=dict(vertices=points,
        angle=360, axis=[0, 1, 0], corner_ids=[f"corner_{i}" for i in range(len(points))]),
        placement=dict(origin=[11, -7, 23], rotation_deg=list(rotation)))])


def compile(raw):
    return Build123dGeometryService()._compile(Ledger.model_validate(raw))


def finish(raw, cid, kind="fillet", size=1):
    built = compile(raw)
    ref = next(r for r, _, _ in native_candidates(built.plan, built.solid, 4) if r.version == 4 and r.corner_id == cid)
    raw["features"].append(dict(id=f"feat_finish_{len(raw['features'])}", kind=kind,
        parameters=dict(edge=ref.model_dump(mode="json"), **{("radius" if kind == "fillet" else "width"):size})))
    return raw


@pytest.mark.parametrize("bore", [False, True])
@pytest.mark.parametrize("rotation", [(0, 0, 0), (90, 0, 0), (20, 30, 40)])
@pytest.mark.parametrize("kind", ["fillet", "chamfer"])
def test_every_actual_native_corner(bore, rotation, kind):
    raw = fixture(bore, rotation)
    original = compile(raw)
    assert not native_candidates(original.plan, original.solid, 3)
    refs = native_candidates(original.plan, original.solid, 4)
    assert len(refs) == (6 if bore else 4)
    for ref, edge, _ in refs:
        assert ref.version == 4
        data = finish(deepcopy(raw), ref.corner_id, kind)
        built = compile(data)
        # Independent polygon-neighbor calculation, rather than production corner helper.
        p = raw["features"][0]["parameters"]
        i = p["corner_ids"].index(ref.corner_id)
        v, a, b = p["vertices"][i], p["vertices"][i-1], p["vertices"][(i+1)%len(p["vertices"])]
        dr = 1 if (a if a[1] == v[1] else b)[0] > v[0] else -1
        area, moment = (1-math.pi/4, 5/6-math.pi/4) if kind == "fillet" else (.5, 1/6)
        expected = (1 if ref.corner_class == "convex" else -1)*2*math.pi*(edge.radius*area+dr*moment)
        assert sum(s.volume for s in original.solid.solids())-sum(s.volume for s in built.solid.solids()) == pytest.approx(expected, rel=1e-5)
        assert verify_revolve_segments(built.plan, built.solid)["finished_corners"] == 1


def test_identity_survives_winding_and_dimensions_but_not_topology():
    raw = finish(fixture(), "corner_3")
    p = raw["features"][0]["parameters"]
    p["vertices"] = [[r, y+8] for r, y in p["vertices"]][::-1]
    p["corner_ids"].reverse()
    assert compile(raw).solid.is_valid
    p["corner_ids"][p["corner_ids"].index("corner_3")] = "corner_replaced"
    with pytest.raises(Exception):
        compile(raw)


def test_independent_finishes_and_oversize_rejection():
    raw = finish(fixture(), "corner_1")
    finish(raw, "corner_4", "chamfer")
    assert verify_revolve_segments(compile(raw).plan, compile(raw).solid)["finished_corners"] == 2
    raw["features"][-1]["parameters"]["width"] = 50
    with pytest.raises(Exception):
        compile(raw)


@pytest.mark.parametrize("change", ["partial", "sloped", "anonymous", "axis"])
def test_unsupported_geometry_does_not_advertise_edges(change):
    raw=fixture();p=raw["features"][0]["parameters"]
    if change=="partial":p["angle"]=180
    elif change=="sloped":p["vertices"][2][0]=25
    elif change=="anonymous":p.pop("corner_ids")
    else:p["axis"]=[0,-1,0]
    built=compile(raw)
    assert not native_candidates(built.plan,built.solid,4)


def test_two_finishes_on_shared_segment_and_suppression_restore():
    raw=finish(fixture(True),"corner_0")
    finish(raw,"corner_5","chamfer")
    assert verify_revolve_segments(compile(raw).plan,compile(raw).solid)["finished_corners"]==2
    raw["features"][0]["parameters"]["angle"]=180
    with pytest.raises(Exception):compile(raw)
    for f in raw["features"][1:]:f["suppressed"]=True
    assert compile(raw).solid.is_valid
    for f in raw["features"][1:]:f["suppressed"]=False
    raw["features"][0]["parameters"]["angle"]=360
    assert compile(raw).solid.is_valid


def test_same_radius_separated_segments_have_distinct_native_identity():
    raw=fixture(True);p=raw["features"][0]["parameters"]
    p["vertices"]=[[10,0],[30,0],[30,10],[20,10],[20,20],[30,20],[30,30],[10,30]]
    p["corner_ids"]=[f"corner_{i}" for i in range(8)]
    built=compile(raw)
    refs=native_candidates(built.plan,built.solid,4)
    assert len(refs)==8
    finish(raw,"corner_1");finish(raw,"corner_6","chamfer")
    assert compile(raw).solid.is_valid
