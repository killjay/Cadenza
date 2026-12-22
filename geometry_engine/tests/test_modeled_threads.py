from math import cos, pi, sin

import pytest
from build123d import Compound, Rot, export_step, import_step
from pydantic import ValidationError

from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.contracts import GeometryError
from cadenza_geometry.plan import resolve


def documents(*, modeled, height=10):
    opt_in = {"modeled_thread": "6x1"} if modeled else {}
    stock = dict(id="feat_stock", kind="box", placement={"origin": [0, 0, 0]},
        parameters={"length": 12, "width": 12, "height": height})
    hole = dict(id="feat_hole", kind="threaded_hole", placement={"origin": [0, 0, height]},
        parameters={"designation": "6x1", "diameter": 5.06, "pitch": 1, **opt_in})
    bolt = dict(id="feat_bolt", kind="fastener", placement={"origin": [0, 0, 12]},
        parameters={"designation": "6x1", "diameter": 6, "length": 14, **opt_in})
    return {"features": [stock, hole]}, {"features": [bolt]}


def build(raw):
    ledger = Ledger.model_validate(raw)
    return build_solid(resolve(ledger))


def intersection_volume(first, second):
    return sum(shape.volume for shape in first.intersect(second) or [])


def test_modeled_pair_and_step_round_trip(tmp_path):
    bore_raw, bolt_raw = documents(modeled=True)
    tapped, bolt = build(bore_raw), build(bolt_raw)
    assert len(tapped.solids()) == len(bolt.solids()) == 1
    assert tapped.volume < 1440 - pi * 2.53**2 * 10

    path = tmp_path / "threads.step"
    assert export_step(Compound(children=[bolt, tapped]), path)
    restored_bolt, restored_tapped = sorted(import_step(path).solids(), key=lambda solid: solid.volume)
    for actual, expected in ((restored_bolt, bolt), (restored_tapped, tapped)):
        assert actual.is_valid and actual.volume == pytest.approx(expected.volume, abs=1e-3)

    for turn in (1, 4, 8):
        for quarter in range(4):
            angle = quarter * pi / 2
            x, y = 2.8 * cos(angle), 2.8 * sin(angle)
            crest = turn + 0.5 + quarter / 4
            assert restored_bolt.is_inside((x, y, crest))
            assert not restored_tapped.is_inside((x, y, crest))
            assert not restored_bolt.is_inside((x, y, crest + 0.5))
            assert restored_tapped.is_inside((x, y, crest + 0.5))

    assert intersection_volume(restored_bolt, restored_tapped) < 1e-5
    assert intersection_volume(Rot(0, 0, 180) * restored_bolt, restored_tapped) > 1


def test_legacy_thread_metadata_still_builds_smooth_geometry():
    bore_raw, bolt_raw = documents(modeled=False)
    for raw in (bore_raw, bolt_raw):
        dumped = Ledger.model_validate(raw).model_dump(mode="json")
        assert "modeled_thread" not in dumped["features"][-1]["parameters"]
    tapped, bolt = build(bore_raw), build(bolt_raw)
    assert tapped.volume == pytest.approx(1440 - pi * 2.53**2 * 10)
    assert [bolt.is_inside((2.8, 0, z)) for z in (1.5, 2.0)] == [True, True]


@pytest.mark.parametrize("kind, changes", [
    ("bore", {"diameter": 6.5}),
    ("bore", {"pitch": 0.75}),
    ("bore", {"through": False, "depth": 4}),
    ("bolt", {"length": 29}),
    ("bolt", {"modeled_thread": "8x1"}),
])
def test_invalid_opt_in_rejected_by_ledger_and_raw_resolver(kind, changes):
    bore, bolt = documents(modeled=True)
    raw = bore if kind == "bore" else bolt
    raw["features"][-1]["parameters"].update(changes)
    with pytest.raises(ValidationError):
        Ledger.model_validate(raw)
    with pytest.raises(GeometryError):
        resolve(raw)


def test_thick_stock_rejected_before_sweeping():
    bore, _ = documents(modeled=True, height=30)
    with pytest.raises(GeometryError, match="20-turn sweep limit"):
        build(bore)
