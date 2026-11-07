import test from "node:test";
import assert from "node:assert/strict";
import { loadModule } from "./load-module.mjs";

const gear = await loadModule("../src/lib/gear.ts");
  const revolve = await loadModule("../src/lib/revolve.ts");
const helper = await loadModule("../src/lib/featureCommands.ts", { "./revolve": revolve, "./gear": gear });

test("hollow finishes block detail creation even when suppressed, while existing details stay editable", () => {
  const stock={id:"feat_stock",kind:"box"},hollow={id:"feat_hollow",kind:"hollow"};
  const post={id:"feat_post",kind:"hollow_floor_boss",parameters:{hollow_feature_id:hollow.id}};
  const finish={id:"feat_finish",kind:"fillet",suppressed:true,parameters:{radius:.2,edge:{version:5}}};
  const ledger={features:[stock,hollow,post,finish]},caps={features:[]};
  const allowed=op=>helper.commandAvailable(ledger,caps,op,null,null,true,true,true,true,true,true);
  assert.match(helper.hollowDetailCreationMessage(ledger),/existing details can still be edited/);
  assert.equal(allowed({op:"add_hollow_floor_hole",name:"Hole",hollow_feature_id:hollow.id,diameter:2,center_uv:[0,0]}),false);
  assert.equal(allowed({op:"add_hollow_post_bore",name:"Bore",post_feature_id:post.id,diameter:2,mode:"blind",depth:4}),false);
  assert.equal(allowed({op:"update_hollow_floor_boss",feature_id:post.id,diameter:8,height:12,center_uv:[0,0]}),true);
});

test("post bores require discovery, active owners and explicit termination", () => {
  const stock={id:"feat_stock",kind:"box"},hollow={id:"feat_hollow",kind:"hollow"};
  const post={id:"feat_post",kind:"hollow_floor_boss",parameters:{hollow_feature_id:hollow.id}};
  const ledger={features:[stock,hollow,post]},caps={features:[]};
  const op={op:"add_hollow_post_bore",name:"Bore",post_feature_id:post.id,diameter:3,mode:"blind",depth:8};
  const allowed=(data,operation=op,enabled=true)=>helper.commandAvailable(data,caps,operation,null,null,false,false,false,false,false,enabled);
  assert.equal(allowed(ledger),true);assert.equal(allowed(ledger,op,false),false);
  for (const extra of [{diameter:0},{diameter:NaN},{depth:null},{depth:Infinity},{mode:"to_floor"},{post_feature_id:"missing"}])
    assert.equal(allowed(ledger,{...op,...extra}),false);
  assert.equal(allowed(ledger,{...op,mode:"to_floor",depth:null}),true);
  assert.equal(allowed({features:[stock,{...hollow,suppressed:true},post]}),false);
  assert.equal(allowed({features:[stock,hollow,{...post,suppressed:true}]}),false);
  const bore={id:"feat_bore",kind:"hollow_post_bore",parameters:{post_feature_id:post.id}};
  assert.equal(allowed({features:[...ledger.features,bore]}),false);
  assert.equal(allowed({features:[...ledger.features,{...bore,suppressed:true}]}),false);
  assert.equal(allowed({features:[...ledger.features,bore]},{op:"update_hollow_post_bore",feature_id:bore.id,diameter:4,mode:"blind",depth:9}),true);
  assert.equal(allowed({features:[...ledger.features,bore]},{op:"set_suppressed",feature_id:bore.id,suppressed:true}),true);
  assert.equal(allowed({features:[...ledger.features,{kind:"hole"}]}),false);
});

test("mounting-post commands require capability, owner and bounded settings", () => {
  const stock={id:"feat_stock",kind:"box"},owner={id:"feat_hollow",kind:"hollow"};
  const ledger={features:[stock,owner]},caps={features:[]};
  const op={op:"add_hollow_floor_boss",name:"Floor hole",hollow_feature_id:owner.id,height:10,diameter:4,center_uv:[0,0]};
  const allowed=(data,operation=op,enabled=true)=>helper.commandAvailable(data,caps,operation,null,null,false,false,false,false,enabled);
  const holes=Array.from({length:16},(_,i)=>({id:`feat_hole_${i}`,kind:"hollow_floor_hole",parameters:{hollow_feature_id:owner.id}}));
  assert.equal(allowed({features:[stock,owner,...holes]}),true);
  assert.equal(allowed(ledger,{...op,height:Infinity}),false);
  assert.equal(allowed(ledger),true);assert.equal(allowed(ledger,op,false),false);
  assert.equal(allowed(ledger,{...op,hollow_feature_id:"missing"}),false);
  assert.equal(allowed(ledger,{...op,diameter:NaN}),false);assert.equal(allowed(ledger,{...op,center_uv:[0,Infinity]}),false);
  const posts=Array.from({length:16},(_,i)=>({id:`feat_floor_${i}`,kind:"hollow_floor_boss",parameters:{hollow_feature_id:owner.id}}));
  assert.equal(allowed({features:[stock,owner,...posts]}),false);
  assert.equal(allowed({features:[stock,owner,...posts.slice(1)]}),true);
  assert.equal(allowed({features:[stock,{...owner,suppressed:true}]}),false);
  assert.equal(allowed({features:[stock,owner,{kind:"hole"}]}),false);
  assert.equal(allowed({features:[stock,owner,...posts]},{op:"set_suppressed",feature_id:posts[0].id,suppressed:true}),true);
});

test("floor-hole commands require capability, owner and bounded settings", () => {
  const stock={id:"feat_stock",kind:"box"},owner={id:"feat_hollow",kind:"hollow"};
  const ledger={features:[stock,owner]},caps={features:[]};
  const op={op:"add_hollow_floor_hole",name:"Floor hole",hollow_feature_id:owner.id,diameter:4,center_uv:[0,0]};
  const allowed=(data,operation=op,enabled=true)=>helper.commandAvailable(data,caps,operation,null,null,false,false,false,enabled);
  assert.equal(allowed(ledger),true);assert.equal(allowed(ledger,op,false),false);
  assert.equal(allowed(ledger,{...op,hollow_feature_id:"missing"}),false);
  assert.equal(allowed(ledger,{...op,diameter:NaN}),false);assert.equal(allowed(ledger,{...op,center_uv:[0,Infinity]}),false);
  const holes=Array.from({length:16},(_,i)=>({id:`feat_floor_${i}`,kind:"hollow_floor_hole",parameters:{hollow_feature_id:owner.id}}));
  assert.equal(allowed({features:[stock,owner,...holes]}),false);
  assert.equal(allowed({features:[stock,owner,...holes.slice(1)]}),true);
  assert.equal(allowed({features:[stock,{...owner,suppressed:true}]}),false);
  assert.equal(allowed({features:[stock,owner,{kind:"hole"}]}),false);
  assert.equal(allowed({features:[stock,owner,...holes]},{op:"set_suppressed",feature_id:holes[0].id,suppressed:true}),true);
});

test("prepared revolve edits preserve explicit IDs and require v3 support", () => {
  const feature={id:"feat_turn",kind:"revolve",operation:"add",suppressed:false,placement:{relative_to:null},
    parameters:{vertices:[[0,0],[10,0],[10,20],[0,20]],angle:360,axis:[0,1,0],corner_ids:["corner_a","corner_b","corner_c","corner_d"]}};
  const ledger={features:[feature],relationships:{bindings:[]}};
  const capabilities={version:3,features:[],revolve:{},revolve_edges:["prepare_revolve_edges","update_revolve_corners"]};
  const op={op:"update_revolve_corners",feature_id:feature.id,angle:360,
    corners:feature.parameters.vertices.map((position,i)=>({id:feature.parameters.corner_ids[i],position}))};
  assert.equal(helper.commandAvailable(ledger,capabilities,op),true);
  assert.equal(helper.commandAvailable(ledger,{...capabilities,version:2},op),false);
  assert.equal(helper.commandAvailable(ledger,capabilities,{op:"update_revolve",feature_id:feature.id,vertices:feature.parameters.vertices,angle:360}),false);
  const changed=structuredClone(op);changed.corners[0].id="corner_foreign";
  assert.equal(helper.commandAvailable(ledger,capabilities,changed),false);
  changed.corners[0].id="corner_b";assert.equal(helper.commandAvailable(ledger,capabilities,changed),false);
  const prepare={op:"prepare_revolve_edges",feature_id:feature.id};
  assert.equal(helper.commandAvailable(ledger,capabilities,prepare,null,null,true),false);
  delete feature.parameters.corner_ids;
  assert.equal(helper.commandAvailable(ledger,capabilities,prepare,null,null,true),true);
  assert.equal(helper.commandAvailable(ledger,capabilities,prepare,null,null,false),false);
});

test("gear settings reject coercion and controls require dedicated discovery and an eligible source", () => {
  const settings = {module:"1",teeth:"24",height:"5",pressure_angle_deg:"20",shift:"0"};
  assert.equal(gear.readGear(settings).teeth,24);
  for (const [key,value] of [["teeth","24.5"],["teeth","129"],["module","0x10"],["module",""],["height","Infinity"],["shift","2"],["pressure_angle_deg","46"]])
    assert.throws(()=>gear.readGear({...settings,[key]:value}));
  const feature={id:"feat_drive",kind:"gear",operation:"add",suppressed:false,parameters:gear.readGear(settings),placement:{origin:[0,0,0],rotation_deg:[0,0,0],relative_to:null}};
  const ledger={features:[feature],relationships:{bindings:[]}};
  const op={op:"update_gear",feature_id:feature.id,...feature.parameters};
  assert.equal(helper.commandAvailable(ledger,{features:[]},op),false);
  assert.equal(helper.commandAvailable(ledger,{features:[]},op,null,{}),true);
  assert.equal(helper.commandAvailable({...ledger,features:[feature,{...feature,id:"feat_second"}]},{features:[]},op,null,{}),false);
  assert.match(gear.gearReason({...feature,placement:{...feature.placement,rotation_deg:[20,0,0]}},ledger),/source Z/);
});

test("revolve uses explicit capability, bounded numeric profile and preserves legacy editing limits", () => {
  const rows = [["0", "0"], ["10", "0"], ["10", "20"], ["0", "20"]];
  const settings = revolve.readRevolve(rows, "360");
  assert.equal(settings.angle, 360);
  for (const value of ["", "0x20", "NaN", "Infinity", "1e999", "-1"])
    assert.throws(() => revolve.readRevolve([[value, "0"], ...rows.slice(1)], "360"));
  for (const value of ["0", "361", "Infinity"]) assert.throws(() => revolve.readRevolve(rows, value));
  assert.throws(() => revolve.readRevolve([...rows, rows[0]], "360"));
  const feature = { id:"feat_turn", kind:"revolve", suppressed:false, placement:{relative_to:null}, parameters:{...settings, axis:[0,1,0]} };
  const ledger = { features:[feature], relationships:{bindings:[]} };
  const op = { op:"update_revolve", feature_id:feature.id, ...settings };
  assert.equal(helper.commandAvailable(ledger, {features:[]}, op), false);
  assert.equal(helper.commandAvailable(ledger, {features:[], revolve:{}}, op), true);
  feature.parameters.axis = [0,0,1];
  assert.match(revolve.revolveReason(feature), /Legacy/);
  assert.equal(helper.commandAvailable(ledger, {features:[], revolve:{}}, op), false);
  feature.parameters.axis = [0,1,0]; feature.suppressed = true;
  assert.equal(helper.commandAvailable(ledger, {features:[], revolve:{}}, op), false);
  feature.suppressed = false; ledger.relationships.bindings = [{feature_id:feature.id}];
  assert.equal(helper.commandAvailable(ledger, {features:[], revolve:{}}, op), false);
});

test("decimal text inputs retain numeric bounds and integer counts", () => {
  for (const value of ["-2.5", ".5", "1e2", "+4", "0", "10."])
    assert.equal(helper.numericInputError(value, -100, 100, "any"), "");
  for (const value of [" ", "NaN", "Infinity", "1e999", "0x20", "2mm", "-", "1,5"])
    assert.notEqual(helper.numericInputError(value), "", value);
  assert.equal(helper.numericInputError(""), ""); // Native required validation owns an empty input.
  assert.notEqual(helper.numericInputError("-1", 0), "");
  assert.notEqual(helper.numericInputError("33", 2, 32, 1), "");
  assert.notEqual(helper.numericInputError("2.5", 2, 32, 1), "");
  assert.equal(helper.numericInputError("6", 2, 32, 1), "");
});

test("grouped feature drafts send only changed editable fields and reject invalid values", () => {
  const fields = [
    { key: "height", label: "Height", value: 10, derived: false, operation: { op: "set_dimension", parameter: "height" } },
    { key: "x", label: "X", value: 0, derived: false, operation: { op: "set_origin", axis: "x" } },
    { key: "width", label: "Width", value: 20, derived: true, operation: { op: "set_dimension", parameter: "width" } },
  ];
  const draft = { height: "15", x: "-2.5", width: "99", other: "42" };
  assert.deepEqual(JSON.parse(JSON.stringify(helper.featureEditCommands("feat_box", fields, draft))), [
    { op: "set_dimension", parameter: "height", feature_id: "feat_box", value: 15 },
    { op: "set_origin", axis: "x", feature_id: "feat_box", value: -2.5 },
  ]);
  assert.equal(helper.featureEditCommands("feat_box", fields, { height: "10.0", x: "0" }).length, 0);
  for (const height of ["", " ", "-1", "0", "Infinity", "0x20", "1mm"])
    assert.throws(() => helper.featureEditCommands("feat_box", fields, { height }));
  assert.throws(() => helper.featureEditCommands("feat_box", fields, { x: "1e10" }));
  assert.equal(draft.height, "15");
});

test("numeric draft target-change guard can cancel without a mutation", () => {
  const target = new EventTarget();
  assert.equal(helper.requestNumericDraftDiscard(target), true);
  target.addEventListener("cadenza:discard-numeric-edits", e => e.preventDefault());
  assert.equal(helper.requestNumericDraftDiscard(target), false);
});
const capability = { kind: "hole", dimensions: ["diameter", "depth"], origin_axes: ["x", "y", "z"], create_operations: ["subtract"], suppress: true, remove: true };
const hole = { id: "feat_hole", kind: "hole", suppressed: false, placement: { origin: [0, 0, 0], relative_to: null }, parameters: { diameter: 4, through: true, depth: null } };
const ledger = { features: [hole], relationships: { parameters: {}, bindings: [] } };
function data(values) { const form = new FormData(); for (const [key, value] of Object.entries(values)) form.set(key, value); return form; }

test("patterns require explicit seed, strict total count and supported settings", () => {
  const seed = { ...structuredClone(hole), operation: "subtract", placement: { origin: [20, 0, 8], rotation_deg: [0, 0, 0], relative_to: null } };
  const source = { features: [seed] };
  const values = { kind: "linear_pattern", name: "Row", target_feature: seed.id, count: "4", spacing: "10", direction: "+x" };
  const op = helper.patternCommand(data(values), source);
  assert.equal(op.op, "add_linear_pattern"); assert.equal(op.count, 4);
  for (const override of [{ count: "4.5" }, { count: "1" }, { count: "33" }, { count: "true" }, { count: "" },
    { spacing: "0" }, { spacing: "Infinity" }, { direction: "+z" }, { target_feature: "" }])
    assert.throws(() => helper.patternCommand(data({ ...values, ...override }), source));
  assert.equal(helper.commandAvailable(source, { features: [] }, op), false);
  assert.equal(helper.commandAvailable(source, { features: [] }, op, {}), true);
  const circle = { ...values, kind: "circular_pattern", center_x: "0", center_y: "0" };
  assert.equal(helper.patternCommand(data(circle), source).op, "add_circular_pattern");
  assert.throws(() => helper.patternCommand(data({ ...circle, center_x: "20" }), source));
  const pattern = { id: "feat_pattern", kind: "circular_pattern", operation: "subtract", suppressed: false,
    parameters: { target_feature: seed.id, count: 4, radius: 777, axis: [0, 0, 1], sweep_angle: 360 },
    placement: { origin: [0, 0, 0], rotation_deg: [0, 0, 0], relative_to: null } };
  source.features.push(pattern);
  assert.equal(helper.patternRadius(pattern, seed), 20);
  assert.equal(helper.patternReason(pattern, source), null);
  const update = helper.patternCommand(data({ count: "8", center_x: "5", center_y: "0" }), source, pattern);
  assert.equal(update.op, "update_circular_pattern"); assert.equal("radius" in update, false);
  const finish = { id: "feat_finish", kind: "chamfer", suppressed: false, parameters: { width: 1, edge: {
    version: 2, faces: [{ pattern_feature_id: pattern.id, occurrence_index: 2 }] } } };
  source.features.push(finish);
  assert.throws(() => helper.patternCommand(data({count:"2",center_x:"0",center_y:"0"}),source,pattern), /Finished hole 3 would disappear/);
  assert.equal(helper.patternCommand(data({count:"4",center_x:"0",center_y:"0"}),source,pattern).count,4);
  finish.suppressed=true;
  assert.equal(helper.patternCommand(data({count:"2",center_x:"0",center_y:"0"}),source,pattern).count,2);
  assert.equal(helper.commandAvailable(source, { features: [] }, update, {}), true);
  pattern.parameters.axis = [1, 0, 0];
  assert.ok(helper.patternReason(pattern, source));
  assert.equal(helper.commandAvailable(source, { features: [] }, update, {}), false);
});

test("form numbers reject missing, nonfinite and nonpositive dimensions but accept signed positions", () => {
  for (const value of [null, "", " ", "NaN", "Infinity", "-Infinity", "0", "-2"])
    assert.throws(() => helper.readNumber(value));
  assert.equal(helper.readNumber("-3", true), -3);
  assert.equal(helper.readNumber("0", true), 0);
  assert.equal(helper.readNumber("1e-8"), 1e-8);
  assert.throws(() => helper.readNumber("1000000001", true));
});

test("creation never sends inactive blind depth or accepts arbitrary operation/profile targets", () => {
  const form = data({ name: "  Bore  ", operation: "subtract", diameter: 4, through: "through", depth: "stale", x: -3, y: 0, z: 5 });
  const op = helper.creationCommand(form, capability, ledger);
  assert.equal(op.name, "Bore"); assert.equal(op.parameters.depth, null); assert.equal(op.parameters.through, true);
  assert.equal(JSON.stringify(op.placement), JSON.stringify({ origin: [-3, 0, 5], rotation_deg: [0, 0, 0], relative_to: null }));
  form.set("through", "blind"); assert.throws(() => helper.creationCommand(form, capability, ledger));
  form.set("depth", "2"); assert.equal(helper.creationCommand(form, capability, ledger).parameters.depth, 2);
  form.set("operation", "add"); assert.throws(() => helper.creationCommand(form, capability, ledger));
  const extrusion = { ...capability, kind: "extrude", create_operations: ["add", "subtract"] };
  form.set("amount", "8"); form.set("target_feature", "feat_hole");
  assert.throws(() => helper.creationCommand(form, extrusion, ledger));
  const profiles = { ...ledger, features: [{ id: "feat_profile", kind: "profile", suppressed: false }] };
  form.set("target_feature", "feat_profile");
  const extrude = helper.creationCommand(form, extrusion, profiles);
  assert.equal(extrude.parameters.amount, 8); assert.equal(extrude.placement.origin.join(), "0,0,0");
  profiles.features[0].suppressed = true;
  assert.throws(() => helper.creationCommand(form, extrusion, profiles));
});

test("availability guards derived fields, suppressed features, through depth and relative positions", () => {
  const caps = { features: [capability] };
  const dimension = { op: "set_dimension", feature_id: hole.id, parameter: "diameter", value: 6 };
  assert.ok(helper.commandAvailable(ledger, caps, dimension));
  assert.equal(helper.commandAvailable(ledger, caps, { ...dimension, parameter: "depth" }), false);
  const bound = structuredClone(ledger);
  bound.relationships.bindings = [{ feature_id: hole.id, target: "x", expression: "offset + 3" }];
  const move = { op: "set_origin", feature_id: hole.id, axis: "x", value: -5 };
  assert.equal(helper.commandAvailable(bound, caps, move), false);
  bound.relationships.bindings[0].expression = "offset";
  bound.relationships.parameters.offset = { value: 2, expression: null };
  assert.ok(helper.commandAvailable(bound, caps, move));
  bound.features[0].placement.relative_to = "feat_parent";
  assert.equal(helper.commandAvailable(bound, caps, move), false);
  bound.features[0].suppressed = true;
  assert.equal(helper.commandAvailable(bound, caps, dimension), false);
  assert.ok(helper.commandAvailable(bound, caps, { op: "set_suppressed", feature_id: hole.id, suppressed: false }));
  assert.equal(helper.commandAvailable({ ...ledger, assembly: {} }, caps, dimension), false);
  assert.equal(helper.commandAvailable(ledger, caps, { ...dimension, feature_id: "missing" }), false);
});
