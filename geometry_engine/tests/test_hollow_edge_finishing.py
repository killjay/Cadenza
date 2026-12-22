"""Full circular hollow finishes retain independently verified finite material."""
from copy import deepcopy
from typing import Any, cast
import pytest
from cadenza_contracts.ledger import Ledger
from cadenza_geometry.builder import build_solid
from cadenza_geometry.edge_references import edge_candidates
from cadenza_geometry.hollowing import verify_hollow, volume
from geometry_engine.tests.test_hollow_post_bores import document, plan
from geometry_engine.tests.test_hollow_floor_bosses import ROLES


def finished(ledger, label, kind="chamfer", size=.2):
    p=plan(ledger)
    candidates=edge_candidates(p,build_solid(p),5)
    match=next(c for c in candidates if label in c["label"])
    raw=ledger.model_dump(mode="json")
    raw["features"].append(dict(id=f"feat_finish_{len(raw['features'])}",kind=kind,
        parameters=dict(edge=match["reference"],**{"radius" if kind=="fillet" else "width":size})))
    return Ledger.model_validate(raw)


@pytest.mark.parametrize("stock,opening",[("box",r) for r in ROLES]+[("cylinder",r) for r in ROLES[:2]])
@pytest.mark.parametrize("operation",["fillet","chamfer"])
def test_every_supported_circle_and_frame(stock,opening,operation):
    base=document(stock,opening)
    candidates=edge_candidates(plan(base),build_solid(plan(base)),5)
    assert len(candidates)==(6 if stock=="cylinder" else 4)
    for c in candidates:
        ledger=finished(base,c["label"],operation)
        p=plan(ledger);s=build_solid(p)
        assert verify_hollow(p,s)["edge_finishes"]==1
        assert volume(s)<volume(build_solid(plan(base)))


@pytest.mark.parametrize("operation",["fillet","chamfer"])
def test_combined_opposing_rims_and_parent_changes(operation):
    ledger=document("cylinder")
    for label in ["Cup inner", "Cup outer", "inner opening", "outside opening", "outer top", "bore entrance"]:
        ledger=finished(ledger,label,operation)
    p=plan(ledger);s=build_solid(p)
    assert verify_hollow(p,s)["edge_finishes"]==6
    raw=ledger.model_dump(mode="json")
    raw["features"][1]["parameters"]["thickness"]=3
    raw["features"][3]["parameters"]["height"]=15
    raw["features"][4]["parameters"].update(mode="to_floor",depth=None)
    p=plan(Ledger.model_validate(raw));assert verify_hollow(p,build_solid(p))["edge_finishes"]==6


@pytest.mark.parametrize("label,size",[("Cup inner",2),("bore entrance",8),("outer top",2.5),("inner opening",2)])
def test_consumed_material_rejected(label,size):
    ledger=finished(document("cylinder"),label,size=size)
    with pytest.raises(Exception,match="positive|clear|material"):
        build_solid(plan(ledger))


def test_equal_volume_shift_wrong_blend_and_floor_breakthrough_reject():
    ledger=finished(document("cylinder"),"bore entrance")
    p=plan(ledger)
    wrong=finished(document("cylinder"),"bore entrance",size=.3)
    with pytest.raises(ValueError):verify_hollow(p,build_solid(plan(wrong)))
    wrong=deepcopy(ledger.model_dump(mode="json"));wrong["features"][3]["parameters"]["center_uv"]=[8,5]
    with pytest.raises(ValueError):verify_hollow(p,build_solid(plan(Ledger.model_validate(wrong))))


def test_legacy_candidates_cannot_bypass_hollow_checks():
    ledger=document();p=plan(ledger);s=build_solid(p)
    assert all(not edge_candidates(p,s,v) for v in (1,2,3,4))


def test_cumulative_throat_and_neighbor_clearance():
    first=finished(document("cylinder"),"Floor hole: inner opening",size=1.2)
    second=finished(first,"outside opening",size=1)
    with pytest.raises(Exception,match="positive"):
        build_solid(plan(second))
    raw=document(thickness=4).model_dump(mode="json")
    raw["features"][2]["parameters"]["center_uv"]=[0,5]
    crowded=finished(Ledger.model_validate(raw),"inner opening",size=1.1)
    with pytest.raises(Exception,match="neighbor"):
        build_solid(plan(crowded))


def test_finished_evidence_reports_actual_volume_and_local_spans():
    ledger=finished(document("cylinder"),"bore entrance",size=.5)
    p=plan(ledger);s=build_solid(p);evidence=cast(dict[str,Any],verify_hollow(p,s))
    assert evidence["measured_volume_mm3"]==pytest.approx(volume(s))
    assert evidence["expected_volume_mm3"]==pytest.approx(volume(s))
    assert evidence["finish_evidence"][0]["cylindrical_span_mm"]==7.5
    assert evidence["bore_evidence"][0]["depth_mm"]==8
    assert evidence["nominal_before_finishing"] is True
