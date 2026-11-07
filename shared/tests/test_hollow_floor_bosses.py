from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.hollowing import HollowFloorBossParameters
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.project import ProjectDocument, document_version
from cadenza_contracts.references import validate_references


def data() -> dict[str,Any]:
    return dict(features=[dict(id="feat_stock",kind="box",parameters=dict(length=80,width=50,height=30)),
        dict(id="feat_hollow",kind="hollow",parameters=dict(thickness=2,opening=dict(version=1,input_after_feature_id="feat_stock",
            face=dict(feature_id="feat_stock",feature_kind="box",operation="add",role="top_face")))),
        dict(id="feat_floor",kind="hollow_floor_boss",parameters=dict(hollow_feature_id="feat_hollow",diameter=4,height=10,center_uv=[0,0]))])


@pytest.mark.parametrize("field,value",[("height",True),("height","4"),("height",0),("height",float("nan")),("height",float("inf")),("height",1e10),("diameter",True),("diameter","4"),("diameter",0),("diameter",float("nan")),("diameter",float("inf")),
    ("center_uv",[True,0]),("center_uv",["1",0]),("center_uv",[float("inf"),0]),("center_uv",[0]),("center_uv",[1e10,0]),("depth",2)])
def test_strict_post_settings(field,value):
    raw=data()["features"][-1]["parameters"];raw[field]=value
    with pytest.raises(ValidationError):HollowFloorBossParameters.model_validate(raw)


@pytest.mark.parametrize("mutation",["missing","forward","suppressed_owner","wrong_kind","placement","targets"])
def test_dependency_and_placement_rejection(mutation):
    raw=data()
    if mutation=="missing":raw["features"].pop(1);raw["features"][-1]["suppressed"]=True
    elif mutation=="forward":raw["features"][1:]=raw["features"][1:][::-1]
    elif mutation=="suppressed_owner":raw["features"][1]["suppressed"]=True
    elif mutation=="wrong_kind":raw["features"][-1]["parameters"]["hollow_feature_id"]="feat_stock"
    elif mutation=="placement":raw["features"][-1]["placement"]=dict(origin=[0,0,1])
    else:raw["features"][-1]["targets"]=["feat_stock"]
    with pytest.raises(ValueError):
        ledger=Ledger.model_validate(raw);validate_references(ledger.model_dump(mode="json"))


@pytest.mark.parametrize("where",["current","history","redo","inline","suppressed"])
def test_v10_every_snapshot(where):
    ledger=Ledger.model_validate(data());plain=ledger.model_copy(deep=True);plain.features.pop()
    raw: dict[str,Any]=dict(name="Floor",primary_ledger_id=ledger.project_id,ledgers={ledger.project_id:plain.model_dump(mode="json")})
    if where=="suppressed":ledger.features[-1].suppressed=True
    if where in ("current","suppressed"):raw["ledgers"][ledger.project_id]=ledger.model_dump(mode="json")
    elif where=="inline":raw["ledgers"][ledger.project_id].update(features=[],assembly=dict(parts=[dict(id="part_floor",features=ledger.model_dump(mode="json")["features"])],components=[]))
    else:raw[where]=[{ledger.project_id:ledger.model_dump(mode="json")}]
    doc=ProjectDocument.model_validate(dict(raw,document_version=10))
    assert document_version([doc.ledgers,*doc.history,*doc.redo])==10
    with pytest.raises(ValidationError):ProjectDocument.model_validate(dict(raw,document_version=9))


def test_floor_target_excludes_other_targets():
    raw=dict(message_id="floor",base_revision=0,ledger_id="part",scope="source",prompt="4 mm centred",hollow_boss_target=dict(hollow_feature_id="feat_hollow"))
    assert DesignPrompt.model_validate(raw).hollow_boss_target
    for extra in [dict(hollow_floor_target=dict(hollow_feature_id="feat_hollow")),dict(feature_id="feat_floor"),dict(hollow_opening=data()["features"][1]["parameters"]["opening"]),dict(edge_operation="fillet")]:
        with pytest.raises(ValidationError):DesignPrompt.model_validate(dict(raw,**extra))


def test_suppressed_post_does_not_consume_capacity_but_restore_rechecks():
    from copy import deepcopy
    raw=data();post=raw["features"].pop()
    for i in range(17):
        extra=deepcopy(post);extra.update(id=f"feat_post_{i}",suppressed=i==16)
        raw["features"].append(extra)
    ledger=Ledger.model_validate(raw);validate_references(ledger.model_dump(mode="json"))
    raw["features"][-1]["suppressed"]=False
    with pytest.raises(ValueError,match="16"):
        ledger=Ledger.model_validate(raw);validate_references(ledger.model_dump(mode="json"))
