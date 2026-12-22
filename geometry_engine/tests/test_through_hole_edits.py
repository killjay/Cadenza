"""Through holes track stock extents without moving saved feature coordinates."""
import math
from copy import deepcopy

import pytest
from build123d import GeomType
from cadenza_geometry.builder import build_solid, EPS
from cadenza_geometry.plan import resolve


@pytest.mark.parametrize("height", [6, 12, 30])
@pytest.mark.parametrize("rotation", [[0,0,0], [35,20,10]])
def test_stock_resize_preserves_through_hole_and_feature_frame(height, rotation):
    raw = dict(features=[
        dict(id="feat_stock",kind="box",parameters=dict(length=40,width=40,height=height),
             placement=dict(origin=[15,10,8],rotation_deg=rotation)),
        dict(id="feat_hole",kind="hole",parameters=dict(diameter=6,through=True),
             placement=dict(origin=[0,0,10],relative_to="feat_stock")),
    ])
    original=deepcopy(raw); solid=build_solid(resolve(raw))
    assert solid.is_valid and len(solid.solids())==1
    assert solid.volume==pytest.approx((1600-math.pi*9)*height)
    assert len([f for f in solid.faces() if f.geom_type==GeomType.CYLINDER])==1
    assert raw==original


def test_patterned_holes_remain_through_after_height_change():
    raw=dict(features=[
        dict(id="feat_stock",kind="cylinder",parameters=dict(diameter=100,height=12)),
        dict(id="feat_bore",kind="hole",parameters=dict(diameter=24,through=True),placement=dict(origin=[0,0,10])),
        dict(id="feat_seed",kind="hole",parameters=dict(diameter=6.5,through=True),placement=dict(origin=[35,0,10])),
        dict(id="feat_pattern",kind="circular_pattern",operation="subtract",parameters=dict(target_feature="feat_seed",count=4,radius=35)),
    ])
    solid=build_solid(resolve(raw))
    assert solid.volume==pytest.approx(math.pi*(2500-144-4*3.25**2)*12)
    bores=[f for f in solid.faces() if f.geom_type==GeomType.CYLINDER and f.radius<50]
    assert len(bores)==5
    for bore in bores:
        assert bore.bounding_box().min.Z==pytest.approx(0)
        assert bore.bounding_box().max.Z==pytest.approx(12)


def test_blind_hole_still_starts_at_saved_opening():
    raw=dict(features=[dict(id="feat_stock",kind="box",parameters=dict(length=40,width=40,height=12)),
        dict(id="feat_hole",kind="hole",parameters=dict(diameter=6,through=False,depth=4),placement=dict(origin=[0,0,10]))])
    solid=build_solid(resolve(raw))
    bore=next(f for f in solid.faces() if f.geom_type==GeomType.CYLINDER)
    assert bore.bounding_box().min.Z==pytest.approx(6)
    assert bore.bounding_box().max.Z==pytest.approx(10 + EPS)
