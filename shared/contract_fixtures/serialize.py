"""Emit actual Python wire output for TypeScript compiler conformance tests."""
import json
from pathlib import Path

from cadenza_contracts.messages import parse_client_message, parse_server_message
from cadenza_contracts.fixtures import plate_with_hole
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.surface_reference import SurfaceReference

fixtures = json.loads(Path(__file__).with_name("transport.json").read_text(encoding="utf-8"))
fixtures["client"].append({"type": "session.redo", "message_id": "msg_redo", "base_revision": 4})
plate = plate_with_hole()
plate.surface_references["ref_plate_top"] = SurfaceReference.model_validate_json(
    Path(__file__).with_name("surface_reference.json").read_text(encoding="utf-8"))
fixtures["client"].append({"type": "user.prompt", "message_id": "msg_surface", "base_revision": 0,
    "prompt": "Edit the saved top", "targets": [{"point": [0, 0, 20], "saved_reference": {
        "ledger_id": plate.project_id, "reference_id": "ref_plate_top"}}]})
assembly = Ledger.model_validate({"assembly": {"components": [
    {"id": "comp_plate", "sub_assembly_id": plate.project_id}]}})
fixtures["client"].extend([
    {"type": "user.prompt", "message_id": "msg_profile_identity", "base_revision": 1,
     "prompt": "Enlarge this opening", "targets": [{"point": [10, 0, 4], "surface_reference": {
         "version": 1, "ledger_id": "prj_sketch", "source_ledger_id": "prj_sketch", "source_part_id": None,
         "component_path": [], "feature_id": "feat_extrusion", "feature_kind": "extrude", "operation": "add",
         "profile_id": "feat_profile", "entity_id": "ent_bore", "role": "bore"}}]},
    {"type": "design.sketch_dimension", "message_id": "msg_sketch", "base_revision": 1,
     "ledger_id": "prj_sketch", "feature_id": "feat_profile", "constraint_id": "con_width", "value": 140},
    {"type": "design.named_parameter", "message_id": "msg_named", "base_revision": 1,
     "ledger_id": "prj_parameters", "parameter": "plate_width", "value": 140},
    {"type": "design.parameter", "message_id": "msg_numeric", "base_revision": 1,
     "ledger_id": plate.project_id, "feature_id": plate.features[0].id, "parameter": "height", "value": 40},
    {"type": "design.preview_decision", "message_id": "msg_apply", "base_revision": 1,
     "preview_id": "preview_fixture", "action": "apply"},
    {"type": "design.command", "message_id": "msg_cmd", "base_revision": 1,
     "ledger_id": plate.project_id, "scope": "source", "operations": [
         {"op": "add_feature", "kind": "hole", "name": "New Hole", "operation": "subtract",
          "placement": {"origin": [0, 0, 0]},
          "parameters": {"diameter": 10, "depth": 20, "through": False}},
         {"op": "set_dimension", "feature_id": plate.features[0].id, "parameter": "length", "value": 80},
         {"op": "set_origin", "feature_id": plate.features[0].id, "axis": "x", "value": 10},
         {"op": "set_suppressed", "feature_id": plate.features[0].id, "suppressed": True},
         {"op": "remove_feature", "feature_id": plate.features[0].id}
     ]},
])
fixtures["server"].extend([
    {"type": "design.preview", "message_id": "msg_numeric", "preview_id": "preview_fixture", "base_revision": 1,
     "summary": "Change height", "changes": [{"ledger_id": plate.project_id,
        "path": "/features/feat_main_body_0001/parameters/height", "before": 20, "after": 40}], "checks": ["Built successfully"]},
    {"type": "design.preview_closed", "message_id": "msg_apply", "preview_id": "preview_fixture"},
])
fixtures["server"][0]["store"] = {
    plate.project_id: plate.model_dump(mode="json"),
    assembly.project_id: assembly.model_dump(mode="json"),
    "prj_parameters": Ledger.model_validate_json(Path(__file__).with_name("parameter_plate.json").read_text(encoding="utf-8")).model_dump(mode="json"),
    "prj_sketch": Ledger.model_validate_json(Path(__file__).with_name("profile_plate.json").read_text(encoding="utf-8")).model_dump(mode="json"),
}
draft_request = {"message_id": "msg_draft", "base_revision": 0, "draft_id": "draft_fixture", "draft_revision": 0}
fixtures["client"].extend([
    {"type": "sketch.draft_start", "message_id": "msg_start", "base_revision": 0},
    {"type": "sketch.draft_update", **draft_request, "operations": [
        {"op": "add_entity", "entity": {"kind": "rectangle", "width": 100, "height": 60}},
        {"op": "add_entity", "entity": {"kind": "circle", "operation": "subtract", "diameter": 20}},
        {"op": "remove_entity", "entity_id": "ent_hole"},
        {"op": "set_seed", "entity_id": "ent_plate", "parameter": "x", "value": 0},
        {"op": "add_dimension", "entity_id": "ent_plate", "parameter": "width", "value": 100},
        {"op": "add_centre", "entity_a": "ent_plate", "entity_b": "ent_hole"},
        {"op": "remove_constraint", "constraint_id": "con_width"},
        {"op": "set_dimension", "constraint_id": "con_width", "value": 120},
        {"op": "set_driver", "parameter": "plate_width", "value": 120},
        {"op": "set_extrusion", "amount": 8},
        {"op": "add_entity", "alias": "opening", "entity": {"kind": "circle", "operation": "subtract", "diameter": 6}},
        {"op": "add_dimension", "alias": "diameter", "entity_id": {"entity_alias": "opening"}, "parameter": "diameter", "value": 6},
        {"op": "add_driver", "parameter": "opening_diameter", "value": 6},
        {"op": "bind_dimension", "constraint_id": {"constraint_alias": "diameter"}, "expression": "opening_diameter"},
    ]},
    *[{"type": "sketch.draft_action", **draft_request, "action": action} for action in ("finish", "discard")],
])
fixtures["server"].extend([
    {"type": "sketch.draft_state", "message_id": "msg_start", "session_id": "session_fixture", "draft": {
        "id": "draft_fixture", "base_revision": 0, "revision": 0, "ledger_id": "prj_sketch",
        "profile_id": "feat_draft", "extrusion_id": "feat_extrusion", "is_new": True, "definition": {}, "relationships": {}}},
    {"type": "sketch.draft_closed", "message_id": "msg_draft", "session_id": "session_fixture", "draft_id": "draft_fixture"},
    {"type": "design.preview", "message_id": "msg_draft", "preview_id": "preview_draft", "base_revision": 0,
        "draft_id": "draft_fixture", "draft_revision": 3, "summary": "Draft review", "changes": [], "checks": []},
])
fixtures["client"].extend([
    {"type": "sketch.prompt", **draft_request, "prompt": "Make the selected opening 8 mm", "selected_entity_id": "ent_bore"},
    {"type": "sketch.prompt", **draft_request, "prompt": "8 mm", "reply_to": "proposal_fixture"},
    {"type": "sketch.proposal_decision", **draft_request, "proposal_id": "proposal_fixture", "action": "update"},
])
fixtures["server"].append({"type": "sketch.proposal", **draft_request, "session_id": "session_fixture",
    "proposal_id": "proposal_fixture", "summary": "Resize selected opening", "selected_entity_id": "ent_bore",
    "interpretation": ["Set Opening 1 diameter to 8 mm"], "changes": [{"label": "Opening 1 diameter (mm)", "before": "6", "after": "8"}],
    "checks": ["Dimensions checked"], "assumptions": []})
from cadenza_contracts.feature_capabilities import CapabilitiesResponse, feature_capabilities
fixtures["client"].append({"type": "design.capabilities", "message_id": "msg_capabilities"})
fixtures["server"].append(CapabilitiesResponse(message_id="msg_capabilities", session_id="session_fixture",
    features=feature_capabilities()).model_dump(mode="json"))
fixtures["client"].extend([
    {"type": "design.prompt.capabilities", "message_id": "msg_prompt_cap"},
    {"type": "design.prompt", "message_id": "msg_target_prompt", "base_revision": 1,
     "ledger_id": plate.project_id, "feature_id": plate.features[0].id, "scope": "source", "prompt": "Set height to 15 mm"},
])
fixtures["server"].append({"type": "design.prompt.capabilities", "message_id": "msg_prompt_cap",
    "session_id": "session_fixture", "version": 1, "scope": "source", "max_operations": 32})
from cadenza_contracts.feature_capabilities import PatternCapabilitiesResponse
fixtures["client"].append({"type": "design.pattern.capabilities", "message_id": "msg_pattern_cap"})
fixtures["server"].append(PatternCapabilitiesResponse(message_id="msg_pattern_cap", session_id="session_fixture").model_dump(mode="json"))
fixtures["client"].append({"type": "design.command", "message_id": "msg_patterns", "base_revision": 1,
    "ledger_id": plate.project_id, "operations": [
        dict(op="add_linear_pattern", name="Row", target_feature="feat_seed", count=4, spacing=10, direction="+x"),
        dict(op="add_circular_pattern", name="Circle", target_feature="feat_seed", count=4, center_xy=[0, 0]),
        dict(op="update_linear_pattern", feature_id="feat_pattern", count=3, spacing=15, direction="-y"),
        dict(op="update_circular_pattern", feature_id="feat_pattern", count=8, center_xy=[5, -5]),
    ]})
from cadenza_contracts.part_commands import PartCapabilitiesResponse
fixtures["client"].extend([
    dict(type="design.part.capabilities", message_id="msg_part_cap"),
    dict(type="design.part.create", message_id="msg_part_create", base_revision=1, name="Spacer", operations=[
        dict(op="add_feature", kind="cylinder", name="Stock", operation="add", placement={}, parameters=dict(diameter=12, height=8))]),
    dict(type="design.part.prompt", message_id="msg_part_prompt", base_revision=1, name="Spacer", prompt="Create a spacer"),
    dict(type="design.part.rename", message_id="msg_rename", base_revision=1, ledger_id=plate.project_id, name="Renamed Plate"),
    dict(type="design.part.view", message_id="msg_part_view", base_revision=1, ledger_id=plate.project_id),
    dict(type="design.part.view", message_id="msg_context_view", base_revision=1, ledger_id=plate.project_id, component_path=["comp_plate"]),
])
fixtures["server"].extend([
    PartCapabilitiesResponse(message_id="msg_part_cap", session_id="session_fixture").model_dump(mode="json"),
    dict(type="design.part.view_ready", message_id="msg_part_view", session_id="session_fixture", revision=1,
        ledger_id=plate.project_id, view_id="view_fixture", glb_url="/model.glb", step_url="/model.step", empty=False),
    dict(type="design.part.view_ready", message_id="msg_context_view", session_id="session_fixture", revision=1,
        ledger_id=plate.project_id, view_id="context_fixture", glb_url="/model.glb", step_url="/model.step", empty=False,
        component_path=["comp_plate"], context_glb_url="/context.glb", source_to_project=[1,0,0,20,0,1,0,0,0,0,1,0,0,0,0,1]),
])
from cadenza_contracts.assembly_commands import AssemblyCapabilitiesResponse, E2_OPERATIONS
fixtures["client"].extend([
    dict(type="design.assembly.capabilities", message_id="msg_assembly_cap"),
    dict(type="design.assembly.command", message_id="msg_assembly", base_revision=1, ledger_id=plate.project_id,
        scope="assembly_definition", operations=[dict(op="initialize_assembly", name="Fixture"),
        dict(op="add_instance", source_ledger_id="source", name="Plate", placement=dict(origin=[0,0,0], rotation_deg=[0,0,0])),
        dict(op="duplicate_instance", component_id="comp_plate", name="Plate 2", placement=dict(origin=[50,0,0], rotation_deg=[0,0,0])),
        dict(op="set_instance_placement", component_id="comp_plate", placement=dict(origin=[100,0,0], rotation_deg=[10,20,30])),
        dict(op="rename_instance", component_id="comp_plate", name="Renamed"),
        dict(op="remove_instance", component_id="comp_plate")]),
])
fixtures["server"].append(AssemblyCapabilitiesResponse(message_id="msg_assembly_cap", session_id="session_fixture",
    revision=1, ledger_id=plate.project_id, can_initialize=True, can_edit=False, reason=None).model_dump(mode="json"))
fixtures["client"].extend([
    dict(type="design.assembly.capabilities", message_id="msg_e2_cap", version=2, ledger_id=plate.project_id, owner_path=["comp_outer"]),
    dict(type="design.assembly.command", message_id="msg_e2", base_revision=1, ledger_id=plate.project_id,
        scope="assembly_definition", owner_path=["comp_outer"], operations=[
            dict(op="add_rigid_joint", component_a="comp_a", component_b="comp_b", target_a=dict(point=[0,0,4],normal=[0,0,1]), target_b=dict(point=[30,0,0],normal=[0,0,-1])),
            dict(op="remove_joint",joint_id="joint_old"),
            dict(op="create_subassembly",name="Module",instance_name="Module A",placement=dict(origin=[0,0,0],rotation_deg=[0,0,0]),
                children=[dict(source_ledger_id="source",name="Child",placement=dict(origin=[0,0,0],rotation_deg=[0,0,0]))])]),
])
fixtures["server"].append(AssemblyCapabilitiesResponse(message_id="msg_e2_cap",session_id="session_fixture",revision=1,
    ledger_id=plate.project_id,version=2,owner_path=["comp_outer"],can_initialize=False,can_edit=True,reason=None,
    operations=list(E2_OPERATIONS)).model_dump(mode="json"))
from cadenza_contracts.assembly_commands import AssemblyPromptCapabilitiesResponse
fixtures["client"].append(dict(type="design.assembly.prompt.capabilities", message_id="e3cap_fixture",
    base_revision=1, ledger_id=plate.project_id, owner_path=[]))
for target in [dict(kind="definition"), dict(kind="instance", component_id="comp_a", detach_joint_ids=["joint_old"]),
               dict(kind="attachment", component_a="comp_a", component_b="comp_b", joint_id="joint_old")]:
    fixtures["client"].append(dict(type="design.assembly.prompt", message_id="e3_fixture", base_revision=1,
        ledger_id=plate.project_id, owner_path=[], scope="assembly_definition", target=target, prompt="Edit this assembly"))
fixtures["server"].append(AssemblyPromptCapabilitiesResponse(message_id="e3cap_fixture", session_id="session_fixture",
    revision=1, ledger_id=plate.project_id, owner_path=[], available=True, vision_available=False).model_dump(mode="json"))
from cadenza_contracts.assembly_commands import PLANAR_OPERATIONS
face_ref = dict(ledger_id="prj_face", source_ledger_id="prj_face", feature_id="feat_box", feature_kind="box", operation="add", role="top_face")
pick = dict(reference=face_ref, point=[0, 0, 10], normal=[0, 0, 1])
fixtures["client"].extend([
    dict(type="design.assembly.capabilities", message_id="face_cap", version=3, ledger_id="prj_owner", owner_path=[]),
    dict(type="design.assembly.command", message_id="face_command", base_revision=0, ledger_id="prj_owner",
        owner_path=[], scope="assembly_definition", operations=[dict(op="add_planar_attachment",
            component_a="comp_a", component_b="comp_b", target_a=pick, target_b=pick)])])
fixtures["server"].append(AssemblyCapabilitiesResponse(message_id="face_cap", session_id="session_fixture", revision=0,
    ledger_id="prj_owner", version=3, owner_path=[], can_initialize=False, can_edit=True, reason=None,
    operations=list(PLANAR_OPERATIONS)).model_dump(mode="json"))
fixtures["server"].append(dict(type="design.preview", message_id="face_command", preview_id="preview_faces", base_revision=0,
    summary="Selected face contact verified", changes=[], checks=[], attachment_contacts=[dict(definition_id="prj_owner",
        joint_id="joint_faces", separation_mm=0, normal_residual=0, area_mm2=20, references_resolved=True, contact_verified=True)]))
# Exercise the persisted joint union in a real serialized server ledger.
face_owner = Ledger.model_validate(dict(project_id="prj_owner", assembly=dict(components=[
    dict(id="comp_a", sub_assembly_id="prj_face"), dict(id="comp_b", sub_assembly_id="prj_face")], joints=[
    dict(id="joint_faces", kind="rigid", component_a="comp_a", component_b="comp_b", twist_deg=0,
        target_a=dict(mode="planar_face", reference=face_ref, uv=[0, 0]),
        target_b=dict(mode="planar_face", reference=face_ref, uv=[0, 0]))])))
fixtures["server"].append(dict(type="ledger.updated", message_id="face_ledger", revision=0, can_undo=False, store={face_owner.project_id:face_owner.model_dump(mode="json")}))
from cadenza_contracts.assembly_commands import INDEPENDENCE_OPERATIONS
fixtures["client"].extend([
    dict(type="design.assembly.capabilities", message_id="independent_cap", version=4, ledger_id="prj_owner", owner_path=[]),
    dict(type="design.assembly.command", message_id="independent", base_revision=0, ledger_id="prj_owner", owner_path=[],
        scope="occurrence", operations=[dict(op="make_independent", component_id="comp_a", name="Custom part")])])
fixtures["server"].append(AssemblyCapabilitiesResponse(message_id="independent_cap", session_id="session_fixture", revision=0,
    ledger_id="prj_owner", version=4, owner_path=[], can_initialize=False, can_edit=True, reason=None,
    operations=list(INDEPENDENCE_OPERATIONS)).model_dump(mode="json"))
fixtures["server"].append(dict(type="design.preview", message_id="independent", preview_id="preview_independent", base_revision=0,
    summary="One independent part", changes=[], checks=[], independence=dict(component_path=["comp_a"], old_source_id="prj_face",
        new_source_id="prj_copy", name="Custom part", copied_assemblies=0)))
fixtures["client"].append(dict(type="design.prompt", message_id="scope_prompt", base_revision=0,
    ledger_id="prj_face", feature_id="feat_face", scope="source", prompt="Set height to 12 mm",
    edit_context=dict(component_path=["comp_a"], shared_source_confirmed=True)))
from cadenza_contracts.feature_capabilities import CapabilitiesResponse, RevolveCapability, feature_capabilities
fixtures["client"].extend([
    dict(type="design.capabilities", message_id="revolve_cap", version=2),
    dict(type="design.command", message_id="revolve", base_revision=0, ledger_id="prj_face", operations=[
        dict(op="add_revolve", name="Turned part", operation="add", placement=dict(origin=[0, 0, 0], rotation_deg=[90, 0, 0]),
            vertices=[[0, 0], [10, 0], [10, 20], [0, 20]], angle=360),
        dict(op="update_revolve", feature_id="feat_turn", vertices=[[2, 0], [10, 0], [10, 20], [2, 20]], angle=180)])])
fixtures["server"].append(CapabilitiesResponse(message_id="revolve_cap", session_id="session_fixture", version=2,
    features=feature_capabilities(), revolve=RevolveCapability()).model_dump(mode="json"))
from cadenza_contracts.gear_authoring import GearCapabilitiesResponse
from cadenza_contracts.part_commands import PartCapabilitiesV2Response
gear_settings = dict(module=1, teeth=24, height=5, pressure_angle_deg=20, shift=0)
gear_creation = dict(op="add_gear", name="Drive", operation="add", **gear_settings,
    placement=dict(origin=[0, 0, 0], rotation_deg=[0, 0, 0]))
fixtures["client"].extend([
    dict(type="design.gear.capabilities", message_id="gear_cap"),
    dict(type="design.part.capabilities", message_id="part_v2", version=2),
    dict(type="design.part.create", message_id="gear_part", base_revision=0, name="Drive", creation_version=2, operations=[gear_creation]),
    dict(type="design.part.prompt", message_id="gear_prompt", base_revision=0, name="Drive", creation_version=2, prompt="Create the specified gear", images=[]),
    dict(type="design.command", message_id="gear_edit", base_revision=0, ledger_id="prj_face",
        operations=[dict(op="update_gear", feature_id="feat_drive", **gear_settings)])])
fixtures["server"].extend([
    GearCapabilitiesResponse(message_id="gear_cap", session_id="session_fixture").model_dump(mode="json"),
    PartCapabilitiesV2Response(message_id="part_v2", session_id="session_fixture").model_dump(mode="json")])
from cadenza_contracts.part_commands import PartCapabilitiesV3Response
recipe_steps = [dict(op="create_step", local_id="local_stock", feature=dict(op="add_feature", kind="cylinder", name="Stock", operation="add", placement={}, parameters=dict(diameter=80, height=8))),
    dict(op="create_step", local_id="local_hole", feature=dict(op="add_feature", kind="hole", name="Hole", operation="subtract", placement=dict(origin=[30,0,8]), parameters=dict(diameter=6, through=True))),
    dict(op="create_step", local_id="local_circle", feature=dict(op="add_circular_pattern", name="Mounting holes", target_local_id="local_hole", count=6, center_xy=[0,0]))]
fixtures["client"].extend([
    dict(type="design.part.capabilities", message_id="part_v3", version=3),
    dict(type="design.part.create", message_id="recipe_create", base_revision=0, name="Flange", creation_version=3, operations=recipe_steps),
    dict(type="design.part.prompt", message_id="recipe_prompt", base_revision=0, name="Flange", creation_version=3, prompt="Create the specified flange", images=[])])
fixtures["server"].append(PartCapabilitiesV3Response(message_id="part_v3", session_id="session_fixture").model_dump(mode="json"))
from cadenza_contracts.edge_modifiers import EdgeCapabilitiesResponse, EdgeCandidatesResponse
edge_reference = dict(version=1, input_after_feature_id="feat_body", curve="circle", faces=[
    dict(feature_id="feat_body", feature_kind="cylinder", operation="add", role="lateral_face"),
    dict(feature_id="feat_body", feature_kind="cylinder", operation="add", role="top_face")])
fixtures["client"].extend([
    dict(type="design.edge.capabilities", message_id="edge_cap"),
    dict(type="design.edge.candidates", message_id="edge_pick", ledger_id="prj_face", base_revision=0),
    dict(type="design.command", message_id="edge_add", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="add_fillet",name="Top rim",radius=1,edge=edge_reference)]),
    dict(type="design.command", message_id="edge_update", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="update_fillet",feature_id="feat_round",radius=2)]),
    dict(type="design.prompt", message_id="edge_prompt", ledger_id="prj_face", base_revision=0, scope="source", prompt="Round to 1 mm", edge=edge_reference)])
fixtures["server"].extend([
    EdgeCapabilitiesResponse(message_id="edge_cap",session_id="session_fixture").model_dump(mode="json"),
    EdgeCandidatesResponse.model_validate(dict(message_id="edge_pick",session_id="session_fixture",ledger_id="prj_face",base_revision=0,
        candidates=[dict(id="edge_0",label="Top rim",reference=edge_reference,points=[[1,0,20],[0,1,20],[1,0,20]])])).model_dump(mode="json")])
from cadenza_contracts.edge_modifiers import ChamferCapabilitiesResponse
fixtures["client"].extend([
    dict(type="design.chamfer.capabilities", message_id="chamfer_cap"),
    dict(type="design.command", message_id="chamfer_add", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="add_chamfer", name="Bevel", width=1, edge=edge_reference)]),
    dict(type="design.command", message_id="chamfer_update", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="update_chamfer", feature_id="feat_bevel", width=2)]),
    dict(type="design.prompt", message_id="chamfer_prompt", ledger_id="prj_face", base_revision=0,
        scope="source", prompt="Chamfer 1 mm on each face", edge=edge_reference, edge_operation="chamfer")])
fixtures["server"].append(ChamferCapabilitiesResponse(message_id="chamfer_cap", session_id="session_fixture").model_dump(mode="json"))
pattern_edge = dict(version=2, input_after_feature_id="feat_pattern", curve="circle", faces=[
    dict(feature_id="feat_seed", feature_kind="hole", operation="subtract", role="bore",
        pattern_feature_id="feat_pattern", pattern_kind="circular_pattern", occurrence_index=2),
    dict(feature_id="feat_stock", feature_kind="cylinder", operation="add", role="top_face")])
fixtures["client"].extend([
    dict(type="design.edge.capabilities", message_id="edge_v2", version=2),
    dict(type="design.edge.candidates", message_id="pattern_pick", ledger_id="prj_face", base_revision=0, reference_version=2),
    dict(type="design.command", message_id="pattern_finish", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="add_chamfer", name="Hole 3 opening", width=1, edge=pattern_edge)]),
    dict(type="design.prompt", message_id="pattern_prompt", ledger_id="prj_face", base_revision=0,
        scope="source", prompt="Round this opening 1 mm", edge=pattern_edge)])
fixtures["server"].extend([
    EdgeCapabilitiesResponse(message_id="edge_v2", session_id="session_fixture", version=2).model_dump(mode="json"),
    EdgeCandidatesResponse.model_validate(dict(message_id="pattern_pick", session_id="session_fixture", ledger_id="prj_face", base_revision=0,
        reference_version=2, candidates=[dict(id="edge_3", label="Mounting holes / Hole 3 of 6 / Upper opening", reference=pattern_edge,
            points=[[1,0,12],[0,1,12],[1,0,12]])])).model_dump(mode="json")])
profile_edge = dict(version=3, input_after_feature_id="feat_extrusion", curve="circle", faces=[
    dict(feature_id="feat_extrusion", feature_kind="extrude", operation="add", profile_id="feat_profile", entity_id="ent_bore", role="bore"),
    dict(feature_id="feat_extrusion", feature_kind="extrude", operation="add", profile_id="feat_profile", entity_id=None, role="top_face")])
fixtures["client"].extend([
    dict(type="design.edge.capabilities", message_id="edge_v3", version=3),
    dict(type="design.edge.candidates", message_id="profile_pick", ledger_id="prj_face", base_revision=0, reference_version=3),
    dict(type="design.command", message_id="profile_finish", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="add_chamfer", name="Opening edge", width=1, edge=profile_edge)]),
    dict(type="design.prompt", message_id="profile_prompt", ledger_id="prj_face", base_revision=0,
        scope="source", prompt="Round this opening 1 mm", edge=profile_edge)])
fixtures["server"].extend([
    EdgeCapabilitiesResponse(message_id="edge_v3", session_id="session_fixture", version=3).model_dump(mode="json"),
    EdgeCandidatesResponse.model_validate(dict(message_id="profile_pick", session_id="session_fixture", ledger_id="prj_face", base_revision=0,
        reference_version=3, candidates=[dict(id="edge_profile", label="Plate / Opening 1 / Upper opening", reference=profile_edge,
            points=[[1,0,12],[0,1,12],[1,0,12]])])).model_dump(mode="json")])
revolve_edge = dict(version=4, input_after_feature_id="feat_turn", curve="circle", corner_id="corner_b", corner_class="convex", faces=[
    dict(feature_id="feat_turn", feature_kind="revolve", operation="add", role="annular_face", segment=["corner_a", "corner_b"]),
    dict(feature_id="feat_turn", feature_kind="revolve", operation="add", role="lateral_face", segment=["corner_b", "corner_c"])])
fixtures["client"].extend([
    dict(type="design.capabilities", message_id="revolve_v3", version=3),
    dict(type="design.edge.capabilities", message_id="edge_v4", version=4),
    dict(type="design.command", message_id="prepare_revolve", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="prepare_revolve_edges",feature_id="feat_turn")]),
    dict(type="design.command", message_id="update_corners", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="update_revolve_corners",feature_id="feat_turn",angle=360,corners=[
            dict(id="corner_a",position=[0,0]),dict(id="corner_b",position=[10,0]),
            dict(id="corner_c",position=[10,20]),dict(id=None,position=[0,20])])]),
    dict(type="design.command", message_id="revolve_finish", ledger_id="prj_face", base_revision=0,
        operations=[dict(op="add_fillet",name="Rim",radius=1,edge=revolve_edge)]),
    dict(type="design.prompt",message_id="revolve_edge_prompt",ledger_id="prj_face",base_revision=0,scope="source",
        prompt="Round this rim 1 mm",edge=revolve_edge)])
fixtures["server"].extend([
    CapabilitiesResponse(message_id="revolve_v3",session_id="session_fixture",version=3,features=feature_capabilities(),revolve=RevolveCapability()).model_dump(mode="json"),
    EdgeCapabilitiesResponse(message_id="edge_v4",session_id="session_fixture",version=4).model_dump(mode="json"),
    EdgeCandidatesResponse.model_validate(dict(message_id="turn_pick",session_id="session_fixture",ledger_id="prj_face",base_revision=0,
        reference_version=4,candidates=[dict(id="edge_turn",label="Turned part / Outer rim",reference=revolve_edge,
            points=[[10,0,0],[0,0,10],[10,0,0]])])).model_dump(mode="json")])
from cadenza_contracts.hollowing import HollowCapabilitiesResponse
hollow_opening = dict(version=1, input_after_feature_id="feat_stock",
    face=dict(feature_id="feat_stock", feature_kind="box", operation="add", role="top_face"))
fixtures["client"].extend([
    dict(type="design.hollow.capabilities", message_id="hollow_cap"),
    dict(type="design.command",message_id="hollow_add",base_revision=0,ledger_id=plate.project_id,
         operations=[dict(op="add_hollow",name="Hollow part",thickness=2,opening=hollow_opening)]),
    dict(type="design.command",message_id="hollow_update",base_revision=1,ledger_id=plate.project_id,
         operations=[dict(op="update_hollow",feature_id="feat_hollow",thickness=4)]),
    dict(type="design.prompt",message_id="hollow_prompt",base_revision=0,ledger_id=plate.project_id,
         scope="source",prompt="Use 2 mm walls",hollow_opening=hollow_opening)])
fixtures["server"].append(HollowCapabilitiesResponse(message_id="hollow_cap",session_id="test").model_dump(mode="json"))
hollow_fixture=Ledger.model_validate(dict(features=[
    dict(id="feat_stock",kind="box",parameters=dict(length=80,width=50,height=30)),
    dict(id="feat_hollow",kind="hollow",parameters=dict(thickness=2,opening=hollow_opening))]))
fixtures["server"].append(dict(type="ledger.updated",message_id="hollow_ledger",revision=0,store={hollow_fixture.project_id:hollow_fixture.model_dump(mode="json")}))
from cadenza_contracts.hollowing import HollowHoleCapabilitiesResponse
fixtures["client"].extend([
    dict(type="design.hollow_hole.capabilities",message_id="floor_cap"),
    dict(type="design.command",message_id="floor_add",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="add_hollow_floor_hole",name="Floor hole",hollow_feature_id="feat_hollow",diameter=4,center_uv=[0,0])]),
    dict(type="design.command",message_id="floor_update",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="update_hollow_floor_hole",feature_id="feat_floor",diameter=6,center_uv=[5,-4])]),
    dict(type="design.prompt",message_id="floor_prompt",base_revision=0,ledger_id=plate.project_id,scope="source",
        prompt="Add a centred 4 mm floor hole",hollow_floor_target=dict(hollow_feature_id="feat_hollow"))])
fixtures["server"].append(HollowHoleCapabilitiesResponse(message_id="floor_cap",session_id="test").model_dump(mode="json"))
floor_raw=hollow_fixture.model_dump(mode="json")
floor_raw["features"].append(dict(id="feat_floor",kind="hollow_floor_hole",parameters=dict(hollow_feature_id="feat_hollow",diameter=4,center_uv=[0,0])))
floor_fixture=Ledger.model_validate(floor_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="floor_ledger",revision=0,store={floor_fixture.project_id:floor_fixture.model_dump(mode="json")}))
from cadenza_contracts.hollowing import HollowBossCapabilitiesResponse
fixtures["client"].extend([
    dict(type="design.hollow_boss.capabilities",message_id="boss_cap"),
    dict(type="design.command",message_id="boss_add",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="add_hollow_floor_boss",name="Mounting post",hollow_feature_id="feat_hollow",height=10,diameter=4,center_uv=[0,0])]),
    dict(type="design.command",message_id="boss_update",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="update_hollow_floor_boss",feature_id="feat_floor",height=12,diameter=6,center_uv=[5,-4])]),
    dict(type="design.prompt",message_id="boss_prompt",base_revision=0,ledger_id=plate.project_id,scope="source",
        prompt="Add a centred 4 mm diameter, 10 mm high mounting post",hollow_boss_target=dict(hollow_feature_id="feat_hollow"))])
fixtures["server"].append(HollowBossCapabilitiesResponse(message_id="boss_cap",session_id="test").model_dump(mode="json"))
boss_raw=hollow_fixture.model_dump(mode="json")
boss_raw["features"].append(dict(id="feat_floor",kind="hollow_floor_boss",parameters=dict(hollow_feature_id="feat_hollow",height=10,diameter=4,center_uv=[0,0])))
boss_fixture=Ledger.model_validate(boss_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="boss_ledger",revision=0,store={boss_fixture.project_id:boss_fixture.model_dump(mode="json")}))
from cadenza_contracts.hollowing import PostBoreCapabilitiesResponse
fixtures["client"].extend([
    dict(type="design.post_bore.capabilities",message_id="bore_cap"),
    dict(type="design.command",message_id="bore_add",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="add_hollow_post_bore",name="Post bore",post_feature_id="feat_floor",diameter=2,mode="blind",depth=6)]),
    dict(type="design.command",message_id="bore_edit",base_revision=0,ledger_id=plate.project_id,
        operations=[dict(op="update_hollow_post_bore",feature_id="feat_bore",diameter=2,mode="to_floor",depth=None)]),
    dict(type="design.prompt",message_id="bore_prompt",base_revision=0,ledger_id=plate.project_id,scope="source",
        prompt="Add a centred 2 mm bore, blind depth 6 mm",post_bore_target=dict(post_feature_id="feat_floor"))])
fixtures["server"].append(PostBoreCapabilitiesResponse(message_id="bore_cap",session_id="test").model_dump(mode="json"))
bore_raw=boss_fixture.model_dump(mode="json")
bore_raw["features"].append(dict(id="feat_bore",kind="hollow_post_bore",parameters=dict(post_feature_id="feat_floor",diameter=2,mode="blind",depth=6)))
bore_fixture=Ledger.model_validate(bore_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="bore_ledger",revision=0,store={bore_fixture.project_id:bore_fixture.model_dump(mode="json")}))
from cadenza_contracts.edge_reference import HollowEdgeReference
hollow_edge=HollowEdgeReference.model_validate(dict(version=5,input_after_feature_id="feat_bore",hollow_feature_id="feat_hollow",faces=[
    dict(feature_id="feat_bore",feature_kind="hollow_post_bore",operation="subtract",role="bore_side"),
    dict(feature_id="feat_floor",feature_kind="hollow_floor_boss",operation="add",role="post_top")])).model_dump(mode="json")
fixtures["client"].extend([
    dict(type="design.edge.capabilities",message_id="hollow_edges",version=5),
    dict(type="design.edge.candidates",message_id="hollow_candidates",ledger_id=plate.project_id,base_revision=0,reference_version=5),
    dict(type="design.command",message_id="hollow_finish",ledger_id=plate.project_id,base_revision=0,
        operations=[dict(op="add_chamfer",name="Bore entrance",width=.2,edge=hollow_edge)])])
fixtures["server"].append(EdgeCapabilitiesResponse(message_id="hollow_edges",session_id="test",version=5).model_dump(mode="json"))
finished_raw=bore_fixture.model_dump(mode="json")
finished_raw["features"].append(dict(id="feat_finish",kind="chamfer",parameters=dict(width=.2,edge=hollow_edge)))
finished_fixture=Ledger.model_validate(finished_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="finished_ledger",revision=0,store={finished_fixture.project_id:finished_fixture.model_dump(mode="json")}))
rim_edge=dict(version=6,input_after_feature_id="feat_bore",stock_feature_id="feat_stock",hollow_feature_id="feat_hollow",
    opening_role="top_face",perimeter="outer",curve="rectangular_loop")
fixtures["client"].extend([
    dict(type="design.edge.capabilities",message_id="rim_edges",version=6),
    dict(type="design.command",message_id="rim_finish",ledger_id=plate.project_id,base_revision=0,
        operations=[dict(op="add_chamfer",name="Outer rim",width=.2,edge=rim_edge)])])
fixtures["server"].append(EdgeCapabilitiesResponse(message_id="rim_edges",session_id="test",version=6).model_dump(mode="json"))
fixtures["server"].append(EdgeCandidatesResponse.model_validate(dict(message_id="rim_pick",session_id="test",ledger_id=plate.project_id,base_revision=0,
    reference_version=6,candidates=[dict(id="rim_outer",label="Outer opening rim (4 sides)",reference=rim_edge,
        points=[[-40,-25,30],[40,-25,30],[40,25,30],[-40,25,30],[-40,-25,30]])])).model_dump(mode="json"))
rim_raw=bore_fixture.model_dump(mode="json")
rim_raw["features"].append(dict(id="feat_rim",kind="chamfer",parameters=dict(width=.2,edge=rim_edge)))
rim_fixture=Ledger.model_validate(rim_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="rim_ledger",revision=0,store={rim_fixture.project_id:rim_fixture.model_dump(mode="json")}))
rounded_edge = dict(rim_edge, version=7)
fixtures["client"].extend([
    dict(type="design.edge.capabilities",message_id="rounded_rims",version=7),
    dict(type="design.command",message_id="round_rim",ledger_id=plate.project_id,base_revision=0,
        operations=[dict(op="add_fillet",name="Outer rim",radius=.2,edge=rounded_edge)])])
fixtures["server"].append(EdgeCapabilitiesResponse(message_id="rounded_rims",session_id="test",version=7).model_dump(mode="json"))
fixtures["server"].append(EdgeCandidatesResponse.model_validate(dict(message_id="rounded_pick",session_id="test",ledger_id=plate.project_id,base_revision=0,
    reference_version=7,candidates=[dict(id="rim_outer",label="Outer opening rim (4 sides)",reference=rounded_edge,
        points=[[-40,-25,30],[40,-25,30],[40,25,30],[-40,25,30],[-40,-25,30]])])).model_dump(mode="json"))
rounded_raw=bore_fixture.model_dump(mode="json")
rounded_raw["features"].append(dict(id="feat_round_rim",kind="fillet",parameters=dict(radius=.2,edge=rounded_edge)))
rounded_fixture=Ledger.model_validate(rounded_raw)
fixtures["server"].append(dict(type="ledger.updated",message_id="rounded_ledger",revision=0,store={rounded_fixture.project_id:rounded_fixture.model_dump(mode="json")}))
from cadenza_contracts.multipart_commands import MultipartCreate, MultipartCapabilitiesResponse, MultipartStatus
batch = MultipartCreate.model_validate(dict(message_id="multipart_create", base_revision=0, primary_ledger_id=plate.project_id,
    target=dict(mode="initialize", name="Fixture"), sources=[dict(key="source_plate", name="Plate", steps=[
        dict(op="create_step", local_id="local_stock", feature=dict(op="add_feature", kind="box", name="Stock",
            operation="add", parameters=dict(length=40, width=20, height=8),
            placement=dict(origin=[0,0,0], rotation_deg=[0,0,0])))])],
    instances=[dict(key="instance_base", name="Base", source=dict(kind="new", key="source_plate"),
        placement=dict(origin=[0,0,0], rotation_deg=[0,0,0]))]))
fixtures["client"].extend([batch.model_dump(mode="json"),
    dict(type="design.multipart.capabilities", message_id="multipart_cap"),
    dict(type="design.multipart.cancel", message_id="multipart_cancel", request_id="multipart_create")])
fixtures["server"].extend([
    MultipartCapabilitiesResponse(message_id="multipart_cap", session_id="test", revision=0,
        can_initialize=True, can_add_group=False).model_dump(mode="json"),
    MultipartStatus(message_id="multipart_create", phase="building_source", completed_sources=0,
        total_sources=1, source_name="Plate").model_dump(mode="json")])
from cadenza_contracts.multipart_commands import MultipartPlan, MultipartPlanResponse, MultipartPromptCapabilitiesResponse
plan = MultipartPlan.model_validate(batch.model_dump(include={"target", "sources", "instances"}))
fixtures["client"].extend([
    dict(type="design.multipart.prompt", message_id="multipart_prompt", base_revision=0,
        primary_ledger_id=plate.project_id, mode="initialize", prompt="Create fixture"),
    dict(type="design.multipart.plan.revise", message_id="multipart_revise", base_revision=0,
        primary_ledger_id=plate.project_id, plan_id="reviewed", plan=plan.model_dump(mode="json")),
    dict(type="design.multipart.plan.decision", message_id="multipart_decision", base_revision=0,
        primary_ledger_id=plate.project_id, plan_id="reviewed", action="generate"),
    dict(type="design.multipart.prompt.capabilities", message_id="multipart_prompt_cap", base_revision=0,
        primary_ledger_id=plate.project_id)])
for result in (dict(kind="ready", plan=plan.model_dump(mode="json"), description="Fixture", summary="One plate",
                    assumptions=[], limitations=["Placement only"]),
               dict(kind="clarification", question="What thickness?"), dict(kind="unsupported", reason="Motion is unsupported.")):
    fixtures["server"].append(MultipartPlanResponse.model_validate(dict(message_id="multipart_prompt", plan_id="reviewed",
        primary_ledger_id=plate.project_id, base_revision=0, result=result)).model_dump(mode="json"))
fixtures["server"].extend([
    dict(type="design.multipart.planning.status", message_id="multipart_prompt", phase="thinking"),
    MultipartPromptCapabilitiesResponse(message_id="multipart_prompt_cap", primary_ledger_id=plate.project_id,
        base_revision=0, available=True, vision_available=False, max_output_tokens=16000,
        limits=MultipartCapabilitiesResponse(message_id="multipart_prompt_cap", session_id="test", revision=0,
            can_initialize=True, can_add_group=False)).model_dump(mode="json")])
print(json.dumps({
    "client": [parse_client_message(frame).model_dump(mode="json") for frame in fixtures["client"]],
    "server": [parse_server_message(frame).model_dump(mode="json") for frame in fixtures["server"]],
}))
