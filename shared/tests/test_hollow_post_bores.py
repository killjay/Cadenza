from copy import deepcopy
from typing import Any
import pytest
from pydantic import ValidationError
from cadenza_contracts.hollowing import PostBoreSettings
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import DesignPrompt
from cadenza_contracts.project import ProjectDocument,document_version
from cadenza_contracts.references import validate_references
from shared.tests.test_hollow_floor_bosses import data as post_data


def data():
    raw=post_data();raw["features"].append(dict(id="feat_bore",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_floor",diameter=2,mode="blind",depth=6)))
    return raw


@pytest.mark.parametrize("field,value",[("diameter",True),("diameter","2"),("diameter",0),("diameter",-1),("diameter",float("nan")),("diameter",float("inf")),("diameter",1e10),
    ("depth",True),("depth","2"),("depth",0),("depth",-1),("depth",float("inf")),("depth",float("nan")),("depth",None),("depth",1e10),("mode","through"),("mode","to_floor"),("center_uv",[0,0])])
def test_invalid_settings(field,value):
    settings=dict(diameter=2,mode="blind",depth=6);settings[field]=value
    with pytest.raises(ValidationError):PostBoreSettings.model_validate(settings)


@pytest.mark.parametrize("mutation",["missing","forward","wrong_kind","suppressed_parent","duplicate","inactive_duplicate","placement","targets","operation"])
def test_invalid_ownership(mutation):
    raw=data();bore=raw["features"][-1]
    if mutation=="missing":raw["features"].pop(2);bore["suppressed"]=True
    elif mutation=="forward":raw["features"][2:]=raw["features"][2:][::-1]
    elif mutation=="wrong_kind":bore["parameters"]["post_feature_id"]="feat_hollow"
    elif mutation=="suppressed_parent":raw["features"][2]["suppressed"]=True
    elif mutation in ("duplicate","inactive_duplicate"):
        other=deepcopy(bore);other.update(id="feat_other",suppressed=mutation=="inactive_duplicate");raw["features"].append(other)
    elif mutation=="placement":bore["placement"]=dict(origin=[0,0,1])
    elif mutation=="targets":bore["targets"]=["feat_floor"]
    else:bore["operation"]="add"
    with pytest.raises(ValueError):
        ledger=Ledger.model_validate(raw);validate_references(ledger.model_dump(mode="json"))


@pytest.mark.parametrize("where",["current","history","redo","inline","suppressed"])
def test_v11_every_snapshot(where):
    ledger=Ledger.model_validate(data());plain=ledger.model_copy(deep=True);plain.features.pop()
    raw: dict[str,Any]=dict(name="Bores",primary_ledger_id=ledger.project_id,ledgers={ledger.project_id:plain.model_dump(mode="json")})
    if where=="suppressed":ledger.features[-1].suppressed=True
    if where in ("current","suppressed"):raw["ledgers"][ledger.project_id]=ledger.model_dump(mode="json")
    elif where=="inline":raw["ledgers"][ledger.project_id].update(features=[],assembly=dict(parts=[dict(id="part_bore",features=ledger.model_dump(mode="json")["features"])],components=[]))
    else:raw[where]=[{ledger.project_id:ledger.model_dump(mode="json")}]
    doc=ProjectDocument.model_validate(dict(raw,document_version=11));assert document_version([doc.ledgers,*doc.history,*doc.redo])==11
    with pytest.raises(ValidationError):ProjectDocument.model_validate(dict(raw,document_version=10))
    assert document_version([{plain.project_id:plain}])==10


def test_target_and_mode_rules():
    assert PostBoreSettings(diameter=2,mode="to_floor").depth is None
    raw=dict(message_id="bore",base_revision=0,ledger_id="part",scope="source",prompt="2 mm blind depth 6",post_bore_target=dict(post_feature_id="feat_floor"))
    assert DesignPrompt.model_validate(raw).post_bore_target
    for extra in [dict(feature_id="feat_bore"),dict(hollow_boss_target=dict(hollow_feature_id="feat_hollow")),dict(hollow_floor_target=dict(hollow_feature_id="feat_hollow")),dict(hollow_opening=data()["features"][1]["parameters"]["opening"]),dict(edge_operation="fillet")]:
        with pytest.raises(ValidationError):DesignPrompt.model_validate(dict(raw,**extra))
