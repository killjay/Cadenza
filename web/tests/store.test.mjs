import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { create } from "zustand";
import { loadModule, deferred } from "./load-module.mjs";

async function setup(occtOverrides = {}, globals = {}) {
  const events = [], prompts = [], calls = [];
  const window = new EventTarget();
  for (const name of ["cadenza:glb", "cadenza:pickmesh", "cadenza:clear", "cadenza:invalidate", "cadenza:revise"])
    window.addEventListener(name, e => events.push({ name, detail: e.detail }));
  const occt = { clearModel: async () => { calls.push("clear"); },
    loadStep: async () => ({ volume: 10 }), getPickMesh: async () => ({ marker: "mesh" }),
    getWireframe: async () => ({ points: [], edgeGroups: [] }), ...occtOverrides };
  let handlers;
  const socket = { connect: h => { handlers = h; }, sendLog() {}, setShownRevision() {}, sendPrompt: p => prompts.push(p), reset() {}, undo() {}, send: frame => calls.push(frame),
    sendWhenOpen: frame => { calls.push(frame); return true; } };
  const assembly = await loadModule("../src/lib/assembly.ts");
  const gear = await loadModule("../src/lib/gear.ts");
  const revolve = await loadModule("../src/lib/revolve.ts");
  const multipart = await loadModule("../src/lib/multipart.ts");
  const featureCommands = await loadModule("../src/lib/featureCommands.ts", { "./revolve": revolve, "./gear": gear });
  const { useStore: store } = await loadModule("../src/lib/store.ts", {
    zustand: { create }, "../workers/occtClient": { occt }, "./image": { prepareImage() {} }, "./socket": { socket }, "./featureCommands": featureCommands, "./assembly": assembly, "./revolve": revolve, "./gear": gear, "./multipart": multipart,
  }, { window, ...globals });
  const ready = (revision = 0) => store.getState().onFrame({ type: "session.ready", session_id: "ses_test", revision,
    can_undo: revision > 0, store: { part: { revision, features: [] } }, agents_available: true });
  return { store, ready, events, prompts, calls, window, socket, connection: state => handlers.onState(state) };
}

const emptyDraft = { id: "draft_test", base_revision: 0, revision: 0, ledger_id: "part", profile_id: "feat_draft",
  is_new: true, definition: { entities: [], constraints: [] }, relationships: { parameters: {}, bindings: [], constraints: [] },
  solution: null, diagnostics: [], extrusion_id: "feat_extrusion", extrusion_amount: null };

const boxCapability = { kind: "box", dimensions: ["length", "width", "height"], origin_axes: ["x", "y", "z"],
  create_operations: ["add", "subtract"], suppress: true, remove: true };

async function multipartSetup() {
  const s = await setup(); s.store.getState().connect(); s.connection("open"); s.ready();
  s.store.setState({ primaryLedgerId: "part" });
  s.store.getState().openMultipart();
  s.store.getState().onFrame({ type: "design.multipart.prompt.capabilities", message_id: s.store.getState().multipart.discovery,
    primary_ledger_id: "part", base_revision: 0, available: true, can_revise: true, vision_available: false,
    limits: { can_initialize: true, can_add_group: false } });
  return s;
}
function multipartResponse(s, result, changes = {}) {
  s.store.getState().onFrame({ type: "design.multipart.plan", message_id: s.store.getState().multipart.request?.id,
    primary_ledger_id: "part", base_revision: 0, plan_id: "reviewed", result, ...changes });
}
const reviewed = { kind: "ready", plan: { target: { mode: "initialize", name: "Fixture" }, sources: [], instances: [] }, summary: "Fixture", description: "Fixture", assumptions: [], limitations: [] };

test("Assistant retries the owned question and opens Plan with its original brief", async () => {
  const s = await setup(), state = s.store.getState; s.ready();
  s.store.setState({ unifiedChat: true, capabilities: {}, partCapabilities: { version: 1 }, connection: "open",
    chatContext: { enabled: true, topicId: "topic", started: false, scope: null, requestId: null, response: null, prompt: "" } });
  const frame = { type: "user.prompt", message_id: "start", base_revision: 0, prompt: "Build a fixture" };
  state().prepareConversation(frame);
  const q = { type: "conversation.state", message_id: "start", session_id: "ses_test", topic_id: "topic",
    revision: 0, reply_to: "start", question: "Height?", choices: [] };
  state().onFrame(q);
  state().prepareConversation({ ...frame, message_id: "bad", prompt: "wrong" });
  state().onFrame({ ...q, message_id: "bad" });
  assert.equal(state().conversation.filter(row => row.clarification).length, 1);
  const answer = state().prepareConversation({ ...frame, message_id: "retry", prompt: "30 mm" });
  assert.equal(answer.conversation.reply_to, "start");
  state().onFrame({ type: "design.multipart.planning.status", phase: "thinking", assistant_mode: "initialize", message_id: "retry" });
  assert.equal(state().multipart.brief, frame.prompt);
});

test("Assistant opens the reviewed plan without sending a duplicate prompt", async () => {
  const s = await setup();
  const state = s.store.getState;
  state().connect(); s.connection("open"); s.ready();
  const brief = "Build a static single-cylinder engine demonstrator";
  s.store.setState({ primaryLedgerId: "part", chatContext: { ...state().chatContext, requestId: "assistant", prompt: brief } });
  const status = { type: "design.multipart.planning.status", phase: "thinking", assistant_mode: "initialize" };
  state().onFrame({ ...status, message_id: "old" });
  assert.equal(state().multipart.active, false);
  state().onFrame({ ...status, message_id: "assistant" });
  assert.equal(state().multipart.brief, brief);
  assert.equal(state().multipart.request.id, "assistant");
  assert.equal(s.calls.some(frame => frame?.type === "design.multipart.prompt"), false);
  multipartResponse(s, { ...reviewed, fixed_geometry: true, can_refine: true });
  assert.equal(state().multipart.phase, "ready");
  assert.equal(state().promptMultipart("Make the stroke 30 mm"), true);
  assert.equal(s.calls.at(-1).reply_to, "reviewed");
  assert.equal(s.calls.at(-1).prompt, "Make the stroke 30 mm");
});

test("multipart discovery, clarification and ready plans correlate without generic prompt fallback", async () => {
  const s = await multipartSetup(); const state = () => s.store.getState();
  assert.equal(state().promptMultipart("Create fixture"), true);
  const id = state().multipart.request.id;
  multipartResponse(s, reviewed, { message_id: "mp_old" });
  assert.equal(state().busy, true); assert.equal(state().multipart.response, null);
  multipartResponse(s, { kind: "clarification", question: "Height?" });
  assert.equal(state().busy, false);
  state().discoverMultipart();
  state().onFrame({ type: "design.multipart.prompt.capabilities", message_id: state().multipart.discovery, primary_ledger_id: "part",
    base_revision: 0, available: false, can_revise: true, vision_available: false, limits: {} });
  assert.equal(state().promptMultipart("30 mm"), true, "availability for new work does not prevent answering owned question");
  assert.equal(s.calls.at(-1).reply_to, "reviewed"); assert.equal(s.calls.at(-1).images, undefined);
  multipartResponse(s, reviewed, { plan_id: "ready" });
  state().submitComposer("Never generic"); state().startPartPrompt("Other");
  assert.equal(s.prompts.length, 0); assert.equal(state().newPartName, null);
  state().onFrame({ type: "error", message_id: id, code: "BAD_MESSAGE", message: "late" });
  assert.equal(state().multipart.phase, "ready"); assert.equal(state().multipart.error, null);
});

test("only the generating plan can return a collision and authorize one movement", async () => {
  const s = await multipartSetup(); const state = () => s.store.getState();
  state().promptMultipart("Fixture"); multipartResponse(s, reviewed);
  state().decideMultipart("generate");
  assert.equal(s.calls.at(-1).fit, undefined);
  const conflict = { question: "Which placement can move?", instances: ["a", "b"], volume_mm3: 2 };
  multipartResponse(s, { ...reviewed, conflict }, { revised_from: "foreign" });
  assert.equal(state().busy, true);
  multipartResponse(s, { ...reviewed, conflict }, { revised_from: "reviewed", plan_id: "retry" });
  assert.equal(state().busy, false);
  assert.equal(state().multipart.response.result.conflict.question, conflict.question);
  const fit = { lower: "a", upper: "b", axis: "Z", movable: "b" };
  state().decideMultipart("generate", fit);
  assert.equal(s.calls.at(-1).plan_id, "retry");
  assert.equal(s.calls.at(-1).fit.movable, "b");
});

test("multipart revision failure retains reviewed token; only matching new token can replace it", async () => {
  const s = await multipartSetup(); const state = () => s.store.getState();
  state().promptMultipart("Fixture"); multipartResponse(s, reviewed);
  state().reviseMultipart(reviewed.plan); const id = state().multipart.request.id;
  multipartResponse(s, reviewed, { plan_id: "wrong", revised_from: "foreign" });
  assert.equal(state().multipart.response.plan_id, "reviewed"); assert.equal(state().busy, true);
  state().onFrame({ type: "error", message_id: id, code: "BAD_MESSAGE", message: "Invalid dimension" });
  assert.equal(state().multipart.phase, "ready"); assert.equal(state().multipart.response.plan_id, "reviewed");
  state().reviseMultipart(reviewed.plan); multipartResponse(s, reviewed, { plan_id: "replacement", revised_from: "reviewed" });
  state().decideMultipart("generate");
  assert.equal(s.calls.at(-1).plan_id, "replacement"); assert.equal(s.calls.at(-1).plan, undefined);
  const build = state().multipart.request.id;
  state().cancelMultipart(); assert.equal(state().multipart.phase, "cancelling");
  state().onFrame({ type: "design.multipart.status", message_id: build, phase: "cancelled" });
  assert.equal(state().busy, false); assert.equal(state().multipart.response, null);
  const before = s.calls.length; state().decideMultipart("generate"); assert.equal(s.calls.length, before);
});

test("long multipart clarification is retained and answered through its owned plan", async () => {
  const s = await multipartSetup(), state = () => s.store.getState();
  const brief = "Create a geared mechanism", question = "Which dimensions and placements? ".repeat(25);
  assert.ok(question.length > 500 && question.length <= 1000);
  state().promptMultipart(brief);
  multipartResponse(s, { kind: "clarification", question });
  assert.equal(state().multipart.response.result.question, question);
  assert.equal(state().multipart.brief, brief);
  assert.equal(state().multipart.phase, "clarification");
  assert.equal(state().promptMultipart("Use the supplied gear and shaft dimensions."), true);
  assert.equal(s.calls.at(-1).reply_to, "reviewed");
  assert.equal(s.calls.at(-1).prompt, "Use the supplied gear and shaft dimensions.");
  assert.equal(state().multipart.response.result.question, question);
  assert.equal(s.calls.some(c => c.type === "design.multipart.plan.decision"), false);
  assert.equal(s.prompts.length, 0);
});

test("disconnect and accepted edits invalidate multipart tokens; old errors cannot clear unrelated busy state", async () => {
  const s = await multipartSetup(); const state = () => s.store.getState();
  state().promptMultipart("Fixture"); multipartResponse(s, reviewed);
  state().onFrame({ type: "ledger.updated", revision: 1, store: state().ledgers, can_undo: true });
  assert.equal(state().multipart.phase, "stale");
  const before = s.calls.length; state().decideMultipart("generate"); assert.equal(s.calls.length, before);
  state().decideMultipart("discard"); const id = state().multipart.request.id;
  assert.equal(s.calls.at(-1).base_revision, 0, "discard uses exact stored base even after edits");
  s.connection("closed"); assert.equal(state().multipart.response, null); assert.equal(state().busy, false);
  s.connection("open"); s.store.setState({ busy: true });
  state().onFrame({ type: "error", message_id: id, code: "BAD_MESSAGE", message: "late" });
  assert.equal(state().busy, true);
});

test("multipart build admission refusal retains plan; publication racing cancel leaves normal preview controls", async () => {
  const s = await multipartSetup(); const state = () => s.store.getState();
  state().promptMultipart("Fixture"); multipartResponse(s, reviewed);
  state().decideMultipart("generate");
  state().onFrame({ type: "error", message_id: state().multipart.request.id, code: "BUSY", message: "Another action is finishing" });
  assert.equal(state().multipart.response.plan_id, "reviewed"); assert.equal(state().multipart.phase, "ready");
  state().decideMultipart("generate"); const build = state().multipart.request.id;
  state().onFrame({ type: "design.multipart.status", message_id: build, phase: "admitted" });
  state().cancelMultipart(); const cancel = state().multipart.cancelId;
  s.store.setState({ loadPreview: p => { s.store.setState({ preview: p, busy: false }); } });
  state().onFrame({ type: "design.preview", message_id: build, preview_id: "candidate", base_revision: 0 });
  state().onFrame({ type: "error", message_id: cancel, code: "BAD_MESSAGE", message: "Use Cancel on the preview" });
  assert.equal(state().multipart.phase, "preview"); assert.equal(state().multipart.request, null);
  assert.equal(state().preview.preview_id, "candidate"); assert.equal(state().busy, false);
});

test("edge candidates correlate with source, revision and generation; discovery never releases other work", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const id=s.store.getState().edgeDiscovery;
  const cap={type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:1,curves:["line","circle"],operations:["fillet"]};
  s.store.getState().onFrame({...cap,session_id:"old"});assert.equal(s.store.getState().edgeAvailable,false);
  s.store.getState().onFrame(cap);assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",model:{source:"server",revision:0,pickMs:1},busy:false});
  s.store.getState().setEdgeMode("part");const view=s.store.getState().edgeView;assert.ok(view);
  const response={type:"design.edge.candidates",message_id:view.id,session_id:"ses_test",ledger_id:"part",base_revision:0,
    candidates:[{id:"edge_0",label:"Rim",reference:{version:1,curve:"circle"},points:[[1,0,0],[0,1,0],[1,0,0]]}]};
  s.store.getState().onFrame({...response,base_revision:1});assert.equal(s.store.getState().edgeView.loading,true);
  s.store.getState().onFrame(response);s.store.getState().selectEdge("edge_0");assert.equal(s.store.getState().edgeView.selected,"edge_0");
  s.store.setState({geometryGeneration:s.store.getState().geometryGeneration+1});assert.equal(s.store.getState().edgeView,null);
  s.store.getState().onFrame(response);assert.equal(s.store.getState().edgeView,null);
  s.store.setState({busy:true});s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"late"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().edgeAvailable,true);
  s.connection("closed");assert.equal(s.store.getState().edgeAvailable,false);
});

test("revolve edge discovery falls back through v3, v2 and v1 without releasing unrelated work", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const id=s.store.getState().edgeDiscovery;
  assert.equal(s.calls.find(c=>c.message_id===id).version,7);
  s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const v6=s.calls.at(-1);assert.equal(v6.version,6);
  s.store.getState().onFrame({type:"error",message_id:v6.message_id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const v5=s.calls.at(-1);assert.equal(v5.version,5);
  s.store.getState().onFrame({type:"error",message_id:v5.message_id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const v4=s.calls.at(-1);assert.equal(v4.version,4);
  s.store.getState().onFrame({type:"error",message_id:v4.message_id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const v3=s.calls.at(-1);assert.equal(v3.version,3);
  s.store.getState().onFrame({type:"error",message_id:v3.message_id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const v2=s.calls.at(-1);assert.equal(v2.version,2);
  s.store.getState().onFrame({type:"error",message_id:v2.message_id,code:"BAD_MESSAGE",message:"Unsupported version"});
  const fallback=s.calls.at(-1);assert.equal(fallback.type,"design.edge.capabilities");assert.equal(fallback.version,undefined);
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().edgeVersion,1);
  const cap={type:"design.edge.capabilities",session_id:"ses_test",version:1,curves:["line","circle"],operations:["fillet"]};
  s.store.getState().onFrame({...cap,message_id:id,version:2,reference_versions:[1,2],pattern_classes:["linear_row","circular_full"]});
  assert.equal(s.store.getState().edgeAvailable,false);
  s.store.getState().onFrame({...cap,message_id:fallback.message_id});assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",model:{source:"server",revision:0,pickMs:1},busy:false});
  s.store.getState().setEdgeMode("part");assert.equal(s.calls.at(-1).reference_version,undefined);
  s.connection("closed");assert.equal(s.store.getState().edgeVersion,1);assert.equal(s.store.getState().edgeView,null);
});

test("v5 hollow edges require exact metadata and retain owners through numeric and AI requests", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  const id=s.store.getState().edgeDiscovery;
  const cap={type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:5,curves:["line","circle"],operations:["fillet"],reference_versions:[1,2,3,4,5],pattern_classes:["linear_row","circular_full"],profile_classes:["rectangle","circle"],revolve_classes:["rectilinear_full"],hollow_classes:["cup_rims","floor_hole_openings","post_tops","post_bore_entrances"],max_hollow_finishes:8};
  s.store.getState().onFrame({...cap,max_hollow_finishes:99});assert.equal(s.store.getState().edgeAvailable,false);
  s.store.setState({edgeDiscovery:id});s.store.getState().onFrame(cap);assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",features:[]}},busy:false,
    model:{source:"server",revision:0,pickMs:1},capabilities:{features:[boxCapability]},featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true});
  s.store.getState().setEdgeMode("part");const request=s.calls.at(-1);assert.equal(request.reference_version,5);
  const edge={version:5,curve:"circle",input_after_feature_id:"feat_bore",hollow_feature_id:"feat_hollow",faces:[
    {feature_id:"feat_bore",feature_kind:"hollow_post_bore",operation:"subtract",role:"bore_side"},
    {feature_id:"feat_post",feature_kind:"hollow_floor_boss",operation:"add",role:"post_top"}]};
  const response={...request,session_id:"ses_test",candidates:[{id:"edge_1",label:"Post bore entrance",reference:edge,points:[[1,0,0],[0,1,0],[1,0,0]]}]};
  s.store.getState().onFrame(response);s.store.getState().selectEdge("edge_1");
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:.2,edge}]);assert.deepEqual(s.calls.at(-1).operations[0].edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge);
  assert.equal(s.store.getState().submitFeaturePrompt("Round this opening 0.2 mm"),true);assert.deepEqual(s.calls.at(-1).edge,edge);
  s.store.setState({busy:false,edgeVersion:4});const count=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:.2,edge}]);assert.equal(s.calls.length,count);
});

test("v6 rectangular rims are chamfer-only and retain the complete perimeter through numeric and AI requests", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  const id=s.store.getState().edgeDiscovery;
  const cap={type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:6,curves:["line","circle"],operations:["fillet"],reference_versions:[1,2,3,4,5,6],pattern_classes:["linear_row","circular_full"],profile_classes:["rectangle","circle"],revolve_classes:["rectilinear_full"],hollow_classes:["cup_rims","floor_hole_openings","post_tops","post_bore_entrances"],max_hollow_finishes:8,rectangular_rims:{operations:["chamfer"],selection:"complete_perimeter"}};
  s.store.getState().onFrame({...cap,rectangular_rims:{operations:["fillet"],selection:"complete_perimeter"}});assert.equal(s.store.getState().edgeAvailable,false);
  s.store.setState({edgeDiscovery:id});s.store.getState().onFrame(cap);assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",features:[]}},busy:false,
    model:{source:"server",revision:0,pickMs:1},capabilities:{features:[boxCapability]},featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true,chamferAvailable:true});
  s.store.getState().setEdgeMode("part");const request=s.calls.at(-1);assert.equal(request.reference_version,6);
  const edge={version:6,curve:"rectangular_loop",input_after_feature_id:"feat_bore",stock_feature_id:"feat_stock",hollow_feature_id:"feat_hollow",opening_role:"top_face",perimeter:"outer"};
  const response={...request,session_id:"ses_test",candidates:[{id:"edge_1",label:"Post bore entrance",reference:edge,points:[[1,0,0],[0,1,0],[1,0,0]]}]};
  s.store.getState().onFrame(response);s.store.getState().selectEdge("edge_1");
  const before=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Wrong",radius:.2,edge}]);
  s.store.getState().startEdgePrompt("part",edge,"fillet");
  assert.equal(s.calls.length,before);assert.equal(s.store.getState().featurePromptTarget,null);
  s.store.getState().previewFeatureCommand("part",[{op:"add_chamfer",name:"Finish",width:.2,edge}]);assert.deepEqual(s.calls.at(-1).operations[0].edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge,"chamfer");
  assert.equal(s.store.getState().submitFeaturePrompt("Chamfer this whole rim 0.2 mm"),true);assert.deepEqual(s.calls.at(-1).edge,edge);
  s.store.setState({busy:false,edgeVersion:5});const count=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_chamfer",name:"Finish",width:.2,edge}]);assert.equal(s.calls.length,count);
});

test("v7 round requests retain the whole perimeter and refuse stale or downgraded support", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  const id=s.store.getState().edgeDiscovery;
  const cap={type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:7,curves:["line","circle"],operations:["fillet"],reference_versions:[1,2,3,4,5,6,7],pattern_classes:["linear_row","circular_full"],profile_classes:["rectangle","circle"],revolve_classes:["rectilinear_full"],hollow_classes:["cup_rims","floor_hole_openings","post_tops","post_bore_entrances"],max_hollow_finishes:8,rectangular_rims:{operations:["fillet","chamfer"],selection:"complete_perimeter"}};
  s.store.getState().onFrame({...cap,rectangular_rims:{operations:["chamfer"],selection:"complete_perimeter"}});
  assert.equal(s.store.getState().edgeAvailable,false);
  s.store.setState({edgeDiscovery:id});s.store.getState().onFrame(cap);
  assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",features:[]}},busy:false,
    model:{source:"server",revision:0,pickMs:1},capabilities:{features:[boxCapability]},featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true,chamferAvailable:true});
  s.store.getState().setEdgeMode("part");const request=s.calls.at(-1);
  assert.equal(request.reference_version,7);
  const edge={version:7,curve:"rectangular_loop",input_after_feature_id:"feat_bore",stock_feature_id:"feat_stock",hollow_feature_id:"feat_hollow",opening_role:"top_face",perimeter:"inner"};
  const response={...request,session_id:"ses_test",candidates:[{id:"rim_inner",label:"Inner rim",reference:edge,points:[[0,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,0]]}]};
  s.store.getState().onFrame({...response,base_revision:99});assert.equal(s.store.getState().edgeView.loading,true);
  s.store.getState().onFrame(response);s.store.getState().selectEdge("rim_inner");
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Round rim",radius:.5,edge}]);
  assert.deepEqual(s.calls.at(-1).operations[0].edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge,"fillet");
  assert.equal(s.store.getState().submitFeaturePrompt("Round the selected rim to .5 mm"),true);
  assert.deepEqual(s.calls.at(-1).edge,edge);assert.equal(s.calls.at(-1).edge_operation ?? "fillet","fillet");
  s.store.setState({busy:false,edgeVersion:6});const before=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Round rim",radius:.5,edge}]);
  s.store.getState().startEdgePrompt("part",edge,"fillet");assert.equal(s.calls.length,before);
});

test("v2 pattern edges require negotiated support and retain exact occurrence on numeric and AI requests", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const id=s.store.getState().edgeDiscovery;
  s.store.getState().onFrame({type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:2,curves:["line","circle"],operations:["fillet"],reference_versions:[1,2],pattern_classes:["linear_row","circular_full"]});
  assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",features:[]}},busy:false,
    model:{source:"server",revision:0,pickMs:1},capabilities:{features:[boxCapability]},featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true});
  s.store.getState().setEdgeMode("part");const request=s.calls.at(-1);assert.equal(request.reference_version,2);
  const edge={version:2,curve:"circle",input_after_feature_id:"feat_pattern",faces:[
    {feature_id:"feat_seed",feature_kind:"hole",operation:"subtract",role:"bore",pattern_feature_id:"feat_pattern",pattern_kind:"circular_pattern",occurrence_index:2},
    {feature_id:"feat_stock",feature_kind:"box",operation:"add",role:"top_face"}]};
  const response={...request,session_id:"ses_test",candidates:[{id:"edge_3",label:"Hole 3",reference:edge,points:[[1,0,0],[0,1,0],[1,0,0]]}]};
  s.store.getState().onFrame(response);s.store.getState().selectEdge("edge_3");assert.equal(s.store.getState().edgeView.selected,"edge_3");
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:1,edge}]);assert.deepEqual(s.calls.at(-1).operations[0].edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge);
  assert.equal(s.store.getState().submitFeaturePrompt("Round this opening 1 mm"),true);assert.deepEqual(s.calls.at(-1).edge,edge);
  s.store.setState({busy:false,edgeVersion:1});const count=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:1,edge}]);assert.equal(s.calls.length,count);
  s.store.getState().setEdgeMode("part");const view=s.store.getState().edgeView;
  s.store.getState().onFrame({...response,message_id:view.id});assert.equal(s.store.getState().edgeView.candidates.length,0);
  assert.match(s.store.getState().edgeView.error,/version/);
});

test("profile edge numeric and AI requests preserve entity identity and obey the negotiated ceiling", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const id=s.store.getState().edgeDiscovery;
  s.store.getState().onFrame({type:"design.edge.capabilities",message_id:id,session_id:"ses_test",version:3,
    curves:["line","circle"],operations:["fillet"],reference_versions:[1,2,3],pattern_classes:["linear_row","circular_full"],profile_classes:["rectangle","circle"]});
  assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",features:[]}},busy:false,
    model:{source:"server",revision:0,pickMs:1},capabilities:{features:[boxCapability]},featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true});
  s.store.getState().setEdgeMode("part");const request=s.calls.at(-1);assert.equal(request.reference_version,3);
  const anchor={feature_id:"feat_extrusion",feature_kind:"extrude",operation:"add",profile_id:"feat_profile"};
  const edge={version:3,curve:"circle",input_after_feature_id:"feat_extrusion",faces:[
    {...anchor,role:"bore",entity_id:"ent_bore"},{...anchor,role:"top_face",entity_id:null}]};
  const response={...request,session_id:"ses_test",candidates:[{id:"edge_profile",label:"Opening 1",reference:edge,points:[[1,0,0],[0,1,0],[1,0,0]]}]};
  s.store.getState().onFrame(response);s.store.getState().selectEdge("edge_profile");
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:1,edge}]);assert.deepEqual(s.calls.at(-1).operations[0].edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge);
  assert.equal(s.store.getState().submitFeaturePrompt("Round this opening 1 mm"),true);assert.deepEqual(s.calls.at(-1).edge,edge);
  s.store.setState({busy:false,edgeVersion:2});const count=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Finish",radius:1,edge}]);assert.equal(s.calls.length,count);
  s.store.getState().setEdgeMode("part");const view=s.store.getState().edgeView;
  s.store.getState().onFrame({...response,message_id:view.id});assert.equal(s.store.getState().edgeView.candidates.length,0);
  assert.match(s.store.getState().edgeView.error,/version/);
});

test("edge fallback cannot be upgraded by an inconsistent higher-version response", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unsupported version"});
  assert.equal(s.store.getState().edgeVersion,6);
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unsupported version"});
  assert.equal(s.store.getState().edgeVersion,5);
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unsupported version"});
  assert.equal(s.store.getState().edgeVersion,4);
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unsupported version"});
  assert.equal(s.store.getState().edgeVersion,3);
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unsupported version"});
  assert.equal(s.store.getState().edgeVersion,2);
  s.store.getState().onFrame({type:"design.edge.capabilities",message_id:s.store.getState().edgeDiscovery,session_id:"ses_test",version:3,
    curves:["line","circle"],operations:["fillet"],reference_versions:[1,2,3],pattern_classes:["linear_row","circular_full"],profile_classes:["rectangle","circle"]});
  assert.equal(s.store.getState().edgeAvailable,false);
});

test("old-server uncorrelated version rejection falls back only for edge discovery", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const other=s.store.getState().partDiscovery;
  s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).version,6);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).version,5);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).version,4);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).version,3);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).version,2);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Invalid frame",
    detail:"1 validation error\ndesign.edge.capabilities.version\nExtra inputs are not permitted"});
  assert.equal(s.calls.at(-1).type,"design.edge.capabilities");assert.equal(s.calls.at(-1).version,undefined);
  assert.equal(s.store.getState().partDiscovery,other);assert.equal(s.store.getState().busy,true);
  const calls=s.calls.length;
  s.store.getState().onFrame({type:"error",message_id:s.store.getState().edgeDiscovery,code:"BAD_MESSAGE",message:"Unavailable"});
  assert.equal(s.calls.length,calls);assert.equal(s.store.getState().edgeAvailable,false);assert.equal(s.store.getState().busy,true);
});

test("chamfer capability is optional and never unlocks unrelated work or disables fillets", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const id=s.store.getState().chamferDiscovery;
  s.store.setState({edgeAvailable:true,busy:true});
  const cap={type:"design.chamfer.capabilities",message_id:id,session_id:"ses_test",version:1,operations:["chamfer"],mode:"equal_distance"};
  s.store.getState().onFrame({...cap,session_id:"old"});assert.equal(s.store.getState().chamferAvailable,false);
  s.store.getState().onFrame(cap);assert.equal(s.store.getState().chamferAvailable,true);
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().edgeAvailable,true);
  s.store.setState({chamferDiscovery:"unknown",chamferAvailable:false});
  s.store.getState().onFrame({type:"error",message_id:"unknown",code:"BAD_MESSAGE",message:"Unsupported capability"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().edgeAvailable,true);
  s.store.getState().onFrame({...cap,message_id:"unknown"});assert.equal(s.store.getState().chamferAvailable,false);
  s.connection("closed");assert.equal(s.store.getState().chamferDiscovery,null);
});

test("chamfer numeric and AI actions pin operation and require independent capability", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  const edge={version:1,curve:"circle",input_after_feature_id:"feat_stock",faces:[]};
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",metadata:{name:"Body"},features:[]}},
    edgeAvailable:true,featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true,
    capabilities:{features:[boxCapability]},busy:false,model:{source:"server",revision:0,pickMs:1}});
  const count=s.calls.length;
  s.store.getState().previewFeatureCommand("part",[{op:"add_chamfer",name:"Bevel",width:1,edge}]);
  s.store.getState().startEdgePrompt("part",edge,"chamfer");
  assert.equal(s.calls.length,count);assert.equal(s.store.getState().featurePromptTarget,null);
  s.store.setState({chamferAvailable:true});
  s.store.getState().previewFeatureCommand("part",[{op:"add_chamfer",name:"Bevel",width:1,edge}]);
  assert.equal(s.calls.at(-1).operations[0].width,1);assert.equal(s.prompts.length,0);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge,"chamfer");
  assert.equal(s.store.getState().featurePromptTarget.edgeOperation,"chamfer");
  assert.equal(s.store.getState().submitFeaturePrompt("Chamfer 2 mm on each face"),true);
  assert.equal(s.calls.at(-1).edge_operation,"chamfer");assert.deepEqual(s.calls.at(-1).edge,edge);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge,"chamfer");
  s.store.setState({chamferAvailable:false});
  assert.equal(s.store.getState().submitFeaturePrompt("Chamfer 3 mm"),false);
});

test("fillet numeric preview has no prompt call; selected edge AI is pinned and shared consent is retained", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  const edge={version:1,curve:"circle",input_after_feature_id:"feat_stock",faces:[]};
  s.store.setState({primaryLedgerId:"part",ledgers:{part:{project_id:"part",metadata:{name:"Body"},features:[]}},
    edgeAvailable:true,featurePromptAvailable:true,agentsAvailable:true,explicitSourceScope:true,
    capabilities:{features:[boxCapability]},busy:false,model:{source:"server",revision:0,pickMs:1}});
  s.store.getState().previewFeatureCommand("part",[{op:"add_fillet",name:"Rim",radius:1,edge}]);
  assert.equal(s.calls.at(-1).type,"design.command");assert.equal(s.prompts.length,0);
  s.store.setState({busy:false});s.store.getState().startEdgePrompt("part",edge);
  assert.deepEqual(s.store.getState().featurePromptTarget.edge,edge);
  assert.equal(s.store.getState().submitFeaturePrompt("Round this edge to 2 mm"),true);
  assert.deepEqual(s.calls.at(-1).edge,edge);assert.equal(s.calls.at(-1).feature_id,null);
  s.store.setState({busy:false,sessionRevision:1});
  assert.equal(s.store.getState().submitFeaturePrompt("3 mm"),false);
});

test("part-v3 rejects incomplete discovery and only prompts with all required capabilities", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const discovery=s.store.getState().partDiscovery;
  const cap={type:"design.part.capabilities",message_id:discovery,session_id:"ses_test",version:3,
    starter_kinds:["box","cylinder","revolve","gear"],max_sources:32,max_operations:32,source_view:true,
    local_references:true,pattern_operations:["add_linear_pattern","add_circular_pattern"],max_pattern_copies:128};
  s.store.getState().onFrame({...cap,session_id:"old"});assert.equal(s.store.getState().partCapabilities,null);
  s.store.getState().onFrame({...cap,local_references:false});assert.equal(s.store.getState().partCapabilities,null);
  s.store.setState({partDiscovery:discovery});s.store.getState().onFrame(cap);
  assert.equal(s.store.getState().partCapabilities.version,3);
  s.store.setState({newPartName:"Flange",gearCapabilities:{version:1},capabilities:{features:[boxCapability],revolve:{}},patternCapabilities:null});
  assert.equal(s.store.getState().submitPartPrompt("Create flange"),true);
  assert.equal(s.calls.at(-1).creation_version,2);
  s.store.setState({busy:false,partRequest:null,patternCapabilities:{version:1}});
  assert.equal(s.store.getState().submitPartPrompt("Create patterned flange"),true);
  assert.equal(s.calls.at(-1).creation_version,3);
  assert.equal(s.store.getState().previewInput.newPartName,"Flange");
  s.store.getState().onFrame({type:"error",message_id:discovery,code:"BAD_MESSAGE",message:"Late discovery"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().partCapabilities.version,3);
  s.store.setState({busy:false,partRequest:null});
  s.store.getState().createPart("Box",[{op:"add_feature",kind:"box",name:"Stock",operation:"add",placement:{},parameters:{length:10,width:10,height:5}}]);
  assert.equal(s.calls.at(-1).creation_version,2);assert.equal(s.calls.at(-1).operations[0].op,"add_feature");
  s.connection("closed");assert.equal(s.store.getState().partCapabilities,null);
});

test("part-v3 falls back through v2 once and gear discovery cannot release another operation", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  const first=s.store.getState().partDiscovery, gearId=s.store.getState().gearDiscovery;
  assert.equal(s.calls.find(c=>c.message_id===first).version,3);
  s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Version rejected",detail:"design.part.capabilities.version\nExtra inputs are not permitted"});
  const second=s.store.getState().partDiscovery;
  assert.equal(s.calls.find(c=>c.message_id===second).version,2);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:first,message:"Late rejection"});
  assert.equal(s.store.getState().partDiscovery,second);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:second,message:"Version rejected"});
  const retry=s.store.getState().partDiscovery;
  assert.notEqual(first,retry);assert.equal(s.store.getState().busy,true);
  assert.equal(s.calls.find(c=>c.message_id===retry).version,undefined);
  const response={type:"design.part.capabilities",session_id:"ses_test",version:1,starter_kinds:["box","cylinder"],max_sources:32,max_operations:32,source_view:true};
  s.store.getState().onFrame({...response,message_id:first});assert.equal(s.store.getState().partCapabilities,null);
  s.store.getState().onFrame({...response,message_id:retry});assert.equal(s.store.getState().partCapabilities.version,1);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:gearId,message:"Unknown gear discovery"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().capabilities.version,1);
  assert.equal(s.store.getState().gearCapabilities,null);
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:gearId,message:"Late rejection"});
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:first,message:"Late version rejection"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().partCapabilities.version,1);
});

test("gear discovery is exact and new parts require both creation and operation capability", async () => {
  const s=await setup();s.store.getState().connect();s.connection("open");s.ready();
  s.store.getState().onFrame({type:"design.capabilities",message_id:s.store.getState().capabilityRequest,
    session_id:"ses_test",version:1,scope:"source",length_unit:"mm",features:[boxCapability]});
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message_id:s.store.getState().partDiscovery,message:"Version rejected"});
  s.store.getState().onFrame({type:"design.part.capabilities",session_id:"ses_test",message_id:s.store.getState().partDiscovery,
    version:2,starter_kinds:["box","cylinder","revolve","gear"],max_sources:32,max_operations:32,source_view:true});
  const op={op:"add_gear",name:"Drive",operation:"add",module:1,teeth:24,height:5,pressure_angle_deg:20,shift:0,placement:{origin:[0,0,0],rotation_deg:[0,0,0]}};
  const before=s.calls.length;s.store.getState().createPart("Drive",[op]);assert.equal(s.calls.length,before);
  const response={type:"design.gear.capabilities",message_id:s.store.getState().gearDiscovery,session_id:"ses_test",version:1,
    scope:"source",length_unit:"mm",operations:["add_gear","update_gear"],axis:"+Z",additive_only:true,teeth_min:3,teeth_max:128,max_active_gears:1};
  s.store.getState().onFrame({...response,session_id:"old"});assert.equal(s.store.getState().gearCapabilities,null);
  s.store.getState().onFrame(response);s.store.getState().createPart("Drive",[op]);
  assert.equal(s.calls.at(-1).type,"design.part.create");assert.equal(s.calls.at(-1).creation_version,2);
  s.connection("closed");assert.equal(s.store.getState().gearCapabilities,null);
});
const commandLedger = { project_id: "part", features: [{ id: "feat_box", kind: "box", suppressed: false,
  parameters: { length: 20, width: 20, height: 10, through: false, draft_angle: 0 },
  placement: { origin: [0, 0, 0], rotation_deg: [0, 0, 0], relative_to: null } }], relationships: { parameters: {}, bindings: [] } };
const widthCommand = [{ op: "set_dimension", feature_id: "feat_box", parameter: "width", value: 30 }];

test("revolve discovery falls back through v2/v1 on correlated rejection and ignores stale replies", async () => {
  const s = await setup(); s.store.getState().connect(); s.connection("open"); s.ready();
  const first = s.store.getState().capabilityRequest;
  assert.equal(s.calls.find(c => c.message_id === first).version, 3);
  s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error", code:"BAD_MESSAGE", message_id:first, message:"Unsupported version"});
  const second = s.store.getState().capabilityRequest;
  assert.equal(s.calls.find(c => c.message_id === second).version, 2);
  s.store.getState().onFrame({type:"error", code:"BAD_MESSAGE", message_id:second, message:"Unsupported version"});
  const retry = s.store.getState().capabilityRequest;
  assert.notEqual(first, retry);
  assert.equal(s.store.getState().busy, true);
  assert.equal(s.calls.find(c => c.message_id === retry).version, undefined);
  const response = {type:"design.capabilities", session_id:"ses_test", version:1, scope:"source", length_unit:"mm", features:[boxCapability]};
  s.store.getState().onFrame({...response, message_id:first});
  assert.equal(s.store.getState().capabilities, null);
  s.store.getState().onFrame({...response, message_id:retry});
  assert.equal(s.store.getState().capabilities.version, 1);
  assert.equal(s.store.getState().capabilities.revolve, undefined);
  s.connection("closed"); assert.equal(s.store.getState().capabilities, null);
  s.connection("open"); s.ready();
  assert.equal(s.store.getState().capabilityVersion, 3);
});

test("v2 discovery requires complete revolve metadata before enabling commands", async () => {
  const s = await setup(); s.store.getState().connect(); s.connection("open"); s.ready();
  const response = {type:"design.capabilities", session_id:"ses_test", version:2, scope:"source", length_unit:"mm", features:[boxCapability],
    revolve:{operations:["add_revolve","update_revolve"], profile_plane:"XY", axis:"+Y", angle_unit:"deg", max_vertices:64}};
  s.store.getState().onFrame({...response, message_id:s.store.getState().capabilityRequest, revolve:{...response.revolve, axis:"+Z"}});
  assert.equal(s.store.getState().capabilities, null);
  s.ready();
  s.store.getState().onFrame({...response, message_id:s.store.getState().capabilityRequest});
  assert.equal(s.store.getState().capabilities.revolve.axis, "+Y");
});

test("post-bore discovery and AI pin owner, generation and source without changing hollow capability", async () => {
  const s=await promptSetup(), id=s.store.getState().postBoreDiscovery;
  const response={type:"design.post_bore.capabilities",message_id:id,session_id:"ses_test",version:1,
    operations:["add_hollow_post_bore","update_hollow_post_bore"],modes:["blind","to_floor"],owner_kinds:["hollow_floor_boss"],max_bores:16,one_per_post:true,preserves_floor:true};
  s.store.getState().onFrame({...response,message_id:"stale"});assert.equal(s.store.getState().postBoreAvailable,false);
  s.store.getState().onFrame(response);assert.equal(s.store.getState().postBoreAvailable,true);
  assert.equal(s.store.getState().hollowAvailable,false);
  const ledger=structuredClone(commandLedger);ledger.features.push({id:"feat_hollow",kind:"hollow",suppressed:false},{id:"feat_post",kind:"hollow_floor_boss",suppressed:false,parameters:{hollow_feature_id:"feat_hollow",diameter:8,height:14,center_uv:[0,0]}});
  s.store.setState({selectedSourceId:"part",selectedSourcePath:null,geometryGeneration:3,ledgers:{part:ledger}});
  const refuse=e=>e.preventDefault();s.window.addEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startPostBorePrompt("part","feat_post");assert.equal(s.store.getState().featurePromptTarget,null);
  s.window.removeEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startPostBorePrompt("part","feat_post");
  assert.equal(s.store.getState().featurePromptTarget.postBoreTarget.post_feature_id,"feat_post");
  assert.equal(s.store.getState().submitFeaturePrompt("Centred 4 mm mounting post"),true);
  assert.equal(s.calls.at(-1).post_bore_target.post_feature_id,"feat_post");
  s.store.getState().onFrame({type:"error",message_id:s.calls.at(-1).message_id,code:"BAD_MESSAGE",message:"Retry"});
  s.store.setState({geometryGeneration:4});assert.equal(s.store.getState().submitFeaturePrompt("6 mm"),false);
  s.connection("closed");assert.equal(s.store.getState().postBoreAvailable,false);
});

test("old server post-bore refusal keeps other capabilities and busy state", async () => {
  const s=await promptSetup(),id=s.store.getState().postBoreDiscovery;
  s.store.setState({busy:true,hollowAvailable:true});
  s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"Unknown"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().hollowAvailable,true);
  assert.equal(s.store.getState().postBoreAvailable,false);assert.equal(s.store.getState().postBoreDiscovery,null);
});

test("mounting-post discovery and AI pin owner, generation and source without changing hollow capability", async () => {
  const s=await promptSetup(), id=s.store.getState().hollowBossDiscovery;
  const response={type:"design.hollow_boss.capabilities",message_id:id,session_id:"ses_test",version:1,
    operations:["add_hollow_floor_boss","update_hollow_floor_boss"],mode:"solid_floor_post",source_kinds:["box","cylinder"],max_posts:16};
  s.store.getState().onFrame({...response,message_id:"stale"});assert.equal(s.store.getState().hollowBossAvailable,false);
  s.store.getState().onFrame(response);assert.equal(s.store.getState().hollowBossAvailable,true);
  assert.equal(s.store.getState().hollowAvailable,false);
  const ledger=structuredClone(commandLedger);ledger.features.push({id:"feat_hollow",kind:"hollow",suppressed:false});
  s.store.setState({selectedSourceId:"part",selectedSourcePath:null,geometryGeneration:3,ledgers:{part:ledger}});
  const refuse=e=>e.preventDefault();s.window.addEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startFloorBossPrompt("part","feat_hollow");assert.equal(s.store.getState().featurePromptTarget,null);
  s.window.removeEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startFloorBossPrompt("part","feat_hollow");
  assert.equal(s.store.getState().featurePromptTarget.hollowBossTarget.hollow_feature_id,"feat_hollow");
  assert.equal(s.store.getState().submitFeaturePrompt("Centred 4 mm mounting post"),true);
  assert.equal(s.calls.at(-1).hollow_boss_target.hollow_feature_id,"feat_hollow");
  s.store.getState().onFrame({type:"error",message_id:s.calls.at(-1).message_id,code:"BAD_MESSAGE",message:"Retry"});
  s.store.setState({geometryGeneration:4});assert.equal(s.store.getState().submitFeaturePrompt("6 mm"),false);
  s.connection("closed");assert.equal(s.store.getState().hollowBossAvailable,false);
});

test("old server mounting-post refusal keeps other capabilities and busy state", async () => {
  const s=await promptSetup(),id=s.store.getState().hollowBossDiscovery;
  s.store.setState({busy:true,hollowAvailable:true});
  s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"Unknown"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().hollowAvailable,true);
  assert.equal(s.store.getState().hollowBossAvailable,false);assert.equal(s.store.getState().hollowBossDiscovery,null);
});

test("floor-hole discovery and AI pin owner, generation and source without changing hollow capability", async () => {
  const s=await promptSetup(), id=s.store.getState().hollowHoleDiscovery;
  const response={type:"design.hollow_hole.capabilities",message_id:id,session_id:"ses_test",version:1,
    operations:["add_hollow_floor_hole","update_hollow_floor_hole"],mode:"through_floor",source_kinds:["box","cylinder"],max_holes:16};
  s.store.getState().onFrame({...response,message_id:"stale"});assert.equal(s.store.getState().hollowHoleAvailable,false);
  s.store.getState().onFrame(response);assert.equal(s.store.getState().hollowHoleAvailable,true);
  assert.equal(s.store.getState().hollowAvailable,false);
  const ledger=structuredClone(commandLedger);ledger.features.push({id:"feat_hollow",kind:"hollow",suppressed:false});
  s.store.setState({selectedSourceId:"part",selectedSourcePath:null,geometryGeneration:3,ledgers:{part:ledger}});
  const refuse=e=>e.preventDefault();s.window.addEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startFloorHolePrompt("part","feat_hollow");assert.equal(s.store.getState().featurePromptTarget,null);
  s.window.removeEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startFloorHolePrompt("part","feat_hollow");
  assert.equal(s.store.getState().featurePromptTarget.hollowFloorTarget.hollow_feature_id,"feat_hollow");
  assert.equal(s.store.getState().submitFeaturePrompt("Centred 4 mm floor hole"),true);
  assert.equal(s.calls.at(-1).hollow_floor_target.hollow_feature_id,"feat_hollow");
  s.store.getState().onFrame({type:"error",message_id:s.calls.at(-1).message_id,code:"BAD_MESSAGE",message:"Retry"});
  s.store.setState({geometryGeneration:4});assert.equal(s.store.getState().submitFeaturePrompt("6 mm"),false);
  s.connection("closed");assert.equal(s.store.getState().hollowHoleAvailable,false);
});

test("old server floor-hole refusal keeps other capabilities and busy state", async () => {
  const s=await promptSetup(),id=s.store.getState().hollowHoleDiscovery;
  s.store.setState({busy:true,hollowAvailable:true});
  s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"Unknown"});
  assert.equal(s.store.getState().busy,true);assert.equal(s.store.getState().hollowAvailable,true);
  assert.equal(s.store.getState().hollowHoleAvailable,false);assert.equal(s.store.getState().hollowHoleDiscovery,null);
});

test("hollow discovery is correlated and independent; prompts preserve opening and reject stale generation", async () => {
  const s = await promptSetup();
  const id = s.store.getState().hollowDiscovery;
  const response = {type:"design.hollow.capabilities",message_id:id,session_id:"ses_test",version:1,
    operations:["add_hollow","update_hollow"],direction:"inward",source_kinds:["box","cylinder"],max_openings:1};
  s.store.getState().onFrame({...response,message_id:"stale"});assert.equal(s.store.getState().hollowAvailable,false);
  s.store.getState().onFrame(response);assert.equal(s.store.getState().hollowAvailable,true);
  const ledger = structuredClone(commandLedger);ledger.features[0].operation="add";ledger.features[0].targets=[];
  s.store.setState({selectedSourceId:"part",selectedSourcePath:null,geometryGeneration:3,ledgers:{part:ledger}});
  const opening={version:1,input_after_feature_id:"feat_box",face:{feature_id:"feat_box",feature_kind:"box",operation:"add",role:"top_face"}};
  s.store.getState().startHollowPrompt("part",opening);
  assert.deepEqual(s.store.getState().featurePromptTarget.hollowOpening,opening);
  assert.equal(s.store.getState().submitFeaturePrompt("Use 2 mm walls"),true);
  assert.deepEqual(s.calls.at(-1).hollow_opening,opening);
  s.store.getState().onFrame({type:"error",message_id:s.calls.at(-1).message_id,code:"BAD_MESSAGE",message:"Retry"});
  s.store.setState({geometryGeneration:4});
  assert.equal(s.store.getState().submitFeaturePrompt("Use 4 mm walls"),false);
  s.connection("closed");assert.equal(s.store.getState().hollowAvailable,false);
});

test("source face changes and deselection preserve unsent hollow drafts until discard", async () => {
  const s=await setup();
  const source={ledgerId:"part",revision:0,generation:5,componentPath:null};
  const first={mode:"face",faceHash:10,source},second={mode:"face",faceHash:11,source};
  s.store.setState({sessionRevision:0,geometryGeneration:5,selectedSourceId:"part",selectedSourcePath:null,
    sourceView:{ledger_id:"part"},model:{source:"source",colorMode:true,pickMs:1},selections:[first]});
  const refuse=event=>event.preventDefault();s.window.addEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().select(second);assert.equal(s.store.getState().selections[0].faceHash,10);
  s.store.getState().select(null);assert.equal(s.store.getState().selections.length,1);
  s.window.removeEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().select(second);assert.equal(s.store.getState().selections[0].faceHash,11);
  s.store.getState().select(null);assert.equal(s.store.getState().selections.length,0);
});

test("hollow capability rejection cannot unlock a concurrent mutation", async () => {
  const s=await promptSetup(),id=s.store.getState().hollowDiscovery;
  s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",message_id:id,code:"BAD_MESSAGE",message:"Unknown discovery"});
  assert.equal(s.store.getState().hollowAvailable,false);assert.equal(s.store.getState().hollowDiscovery,null);
  assert.equal(s.store.getState().busy,true);assert.ok(s.store.getState().capabilities);
});

test("identified revolve AI edits require v3 both when targeting and submitting", async () => {
  const s = await promptSetup();
  const feature = { id:"feat_turn", kind:"revolve", operation:"add", suppressed:false,
    parameters:{ vertices:[[0,0],[20,0],[20,40],[0,40]], angle:360, axis:[0,1,0],
      corner_ids:["corner_a","corner_b","corner_c","corner_d"] },
    placement:{origin:[0,0,0],rotation_deg:[0,0,0],relative_to:null} };
  const capabilities = {...s.store.getState().capabilities, version:2,
    revolve:{operations:["add_revolve","update_revolve"],profile_plane:"XY",axis:"+Y",angle_unit:"deg",max_vertices:64}};
  s.store.setState({ledgers:{part:{...commandLedger,features:[feature]}},capabilities});
  s.store.getState().startFeaturePrompt("part","feat_turn");
  assert.equal(s.store.getState().featurePromptTarget,null);
  s.store.setState({capabilities:{...capabilities,version:3,revolve_edges:["prepare_revolve_edges","update_revolve_corners"]}});
  s.store.getState().startFeaturePrompt("part","feat_turn");
  assert.equal(s.store.getState().featurePromptTarget.featureId,"feat_turn");
  s.store.setState({capabilities});
  assert.equal(s.store.getState().submitFeaturePrompt("Extend this shaft to 50 mm"),false);
  assert.equal(s.calls.filter(f=>f?.type==="design.prompt").length,0);
  s.store.setState({capabilities:{...capabilities,version:3,revolve_edges:["prepare_revolve_edges","update_revolve_corners"]}});
  assert.equal(s.store.getState().submitFeaturePrompt("Extend this shaft to 50 mm"),true);
  assert.equal(s.calls.at(-1).feature_id,"feat_turn");
});

test("legacy uncorrelated version-field rejection enables one v1 retry", async () => {
  const s = await setup(); s.store.getState().connect(); s.connection("open"); s.ready();
  s.store.getState().onFrame({type:"error", code:"BAD_MESSAGE", message:"Could not parse that frame.",
    detail:"1 validation error for tagged-union\ndesign.capabilities.version\n  Extra inputs are not permitted"});
  assert.equal(s.store.getState().capabilityVersion, 2);
  s.store.getState().onFrame({type:"error", code:"BAD_MESSAGE", message:"Could not parse that frame.",
    detail:"1 validation error for tagged-union\ndesign.capabilities.version\n  Extra inputs are not permitted"});
  assert.equal(s.store.getState().capabilityVersion, 1);
  const retry = s.store.getState().capabilityRequest;
  assert.ok(retry);
  assert.equal(s.calls.find(c=>c.message_id===retry).version, undefined);
  s.store.getState().onFrame({type:"error", code:"BAD_MESSAGE", message_id:retry, message:"Unsupported"});
  assert.equal(s.store.getState().capabilityRequest, null);
});

test("source face actions pin semantic source context and reject stale generations/revisions", async () => {
  const s = await promptSetup();
  const reference = { ledger_id:"part", source_ledger_id:"part", component_path:[], source_part_id:null,
    feature_id:"feat_box", feature_kind:"box", operation:"add", role:"top_face", version:1 };
  const selection = { source:{ledgerId:"part",revision:0,generation:4,componentPath:["comp_a"]},
    surface_reference:reference, mode:"face", point:[0,0,10],normal:[0,0,1],faceHash:42 };
  s.store.setState({ selectedSourceId:"part", selectedSourcePath:["comp_a"], sourceFaceAvailable:true,
    primaryLedgerId:"root", ledgers:{...s.store.getState().ledgers,root:{project_id:"root",assembly:{components:[{id:"comp_a",sub_assembly_id:"part"}]}}},
    geometryGeneration:4, model:{source:"source",revision:0}, selections:[selection] });
  s.store.getState().startFacePrompt("edit_feature");
  assert.equal(s.store.getState().featurePromptTarget.face.mode,"edit_feature");
  assert.equal(s.store.getState().featurePromptTarget.featureId,"feat_box");
  assert.equal(s.store.getState().submitFeaturePrompt("Set height to 12 mm"),true);
  const request=s.calls.at(-1);
  assert.equal(request.type,"design.prompt");assert.equal(request.ledger_id,"part");
  assert.equal(request.face.reference,reference);assert.equal(request.face.faceHash,undefined);
  s.store.getState().onFrame({type:"error",message_id:request.message_id,code:"BAD_MESSAGE",message:"Try again"});
  assert.equal(s.store.getState().featurePromptTarget.face.mode,"edit_feature");
  s.store.setState({sessionRevision:1});
  assert.equal(s.store.getState().submitFeaturePrompt("Retry"),false);
  s.store.setState({sessionRevision:0,featurePromptTarget:null,selections:[{...selection,source:{...selection.source,generation:3}}]});
  s.store.getState().startFacePrompt("add_on_face");assert.equal(s.store.getState().featurePromptTarget,null);
  s.store.setState({selections:[selection]});s.store.getState().startFacePrompt("add_on_face");
  assert.equal(s.store.getState().featurePromptTarget.featureId,undefined);
  assert.equal(s.store.getState().featurePromptTarget.face.mode,"add_on_face");
});

test("interference paths are mapped from checked definitions including repeated nested uses", async () => {
  const s=await promptSetup();
  s.store.setState({primaryLedgerId:"root",ledgers:{
    root:{features:[],assembly:{components:[{id:"comp_left",sub_assembly_id:"inner"},{id:"comp_right",sub_assembly_id:"inner"}]}},
    inner:{project_id:"inner",metadata:{name:"Pair"},features:[],assembly:{components:[{id:"comp_a",name:"Plate"},{id:"comp_b",name:"Spacer"}]}}
  }});
  s.store.getState().onFrame({type:"error",message_id:"change",code:"GEOMETRY_KERNEL_FAILURE",message:"Overlap",
    interference:{definition_id:"inner",component_a:["comp_a"],component_b:["comp_b"],volume_mm3:12.5}});
  assert.deepEqual(Array.from(s.store.getState().interference.paths),["comp_left/comp_a","comp_left/comp_b","comp_right/comp_a","comp_right/comp_b"]);
  assert.match(s.store.getState().interference.text,/Plate overlaps Spacer/);
  assert.match(s.store.getState().interference.text,/12.50/);
  s.store.getState().onFrame({type:"ledger.updated",revision:1,store:s.store.getState().ledgers});
  assert.equal(s.store.getState().interference,null);
});

async function commandSetup() {
  const s = await setup(); s.store.getState().connect(); s.connection("open"); s.ready();
  s.store.setState({ ledgers: { part: structuredClone(commandLedger) } });
  const response = { type: "design.capabilities", message_id: s.store.getState().capabilityRequest,
    session_id: "ses_test", version: 1, scope: "source", length_unit: "mm", features: [boxCapability] };
  return { ...s, response };
}

async function promptSetup() {
  const s = await commandSetup();
  s.store.getState().onFrame(s.response);
  s.store.getState().onFrame({ type: "design.prompt.capabilities", message_id: s.store.getState().featurePromptDiscovery,
    session_id: "ses_test", version: 1, scope: "source", max_operations: 32, explicit_source_scope: true });
  return s;
}

test("active source accepts chat without Properties and recovers after rejection", async () => {
  const s = await promptSetup();
  s.store.setState({ selectedSourceId: "part", sourceChatAvailable: true, unifiedChat: true, partCapabilities: { version: 1 } });
  s.store.getState().submitComposer("Make the plate 12 mm thick");
  const frame = s.calls.find(f => f.type === "design.prompt");
  assert.equal(frame.source_chat, true); assert.equal(frame.ledger_id, "part");
  assert.equal(frame.feature_id, null); assert.equal(s.store.getState().featurePromptTarget, null);
  s.store.getState().onFrame({ type: "error", message_id: frame.message_id, code: "AGENT_INVALID_OUTPUT",
    message: "The response could not be validated. Retry your request.", detail: "unsupported.reason: string_too_long" });
  s.store.getState().onFrame({ type: "agent.status", message_id: frame.message_id, phase: "done" });
  assert.equal(s.store.getState().busy, false);
  const error = s.store.getState().conversation.find(c => c.kind === "error");
  assert.equal(error.error.requestId, frame.message_id);
  assert.equal(error.error.detail, "unsupported.reason: string_too_long");
  s.store.getState().submitComposer("Set thickness to 12 mm");
  assert.equal(s.calls.filter(f => f.type === "design.prompt").length, 2);
});

test("source chat keeps explicit feature selection and waits for creation discovery", async () => {
  const s = await promptSetup();
  s.store.setState({ selectedSourceId: "part", sourceChatAvailable: true, unifiedChat: true, partCapabilities: null });
  s.store.getState().submitComposer("Create a separate Cap");
  assert.equal(s.calls.filter(f => f.type === "design.prompt").length, 0);
  s.store.setState({ partCapabilities: { version: 1 } });
  s.store.getState().startFeaturePrompt("part", commandLedger.features[0].id);
  s.store.getState().submitComposer("Set height to 12 mm");
  const frame = s.calls.find(f => f.type === "design.prompt");
  assert.equal(frame.source_chat, undefined); assert.equal(frame.feature_id, commandLedger.features[0].id);
});

async function partSetup(globals = {}) {
  const s = await setup({}, globals); s.store.getState().connect(); s.connection("open"); s.ready();
  s.store.setState({ partCapabilities: { version: 1, source_view: true }, primaryLedgerId: "root",
    ledgers: { root: { project_id: "root", features: [] },
      part: { ...structuredClone(commandLedger), metadata: { name: "Plate" } },
      second: { ...structuredClone(commandLedger), project_id: "second", metadata: { name: "Spacer" } } } });
  return s;
}

function viewResponse(s, ledger = "part", overrides = {}) {
  return { type: "design.part.view_ready", message_id: s.store.getState().sourceRequest.id,
    session_id: "ses_test", revision: 0, ledger_id: ledger, view_id: "view", empty: false,
    glb_url: "/source.glb", step_url: null, ...overrides };
}

async function contextSetup(globals = {}) {
  const s = await partSetup(globals), state = s.store.getState();
  s.store.setState({ partCapabilities: { ...state.partCapabilities, source_context: true },
    ledgers: { ...state.ledgers, root: { ...state.ledgers.root, assembly: { components: [
      { id: "comp_left", sub_assembly_id: "part" }, { id: "comp_right", sub_assembly_id: "part" }] } } } });
  return s;
}

async function scopeSetup(nested = false) {
  const s = await promptSetup();
  const inner = { project_id: "inner", assembly: { components: [{ id: "comp_left", sub_assembly_id: "part" },
    { id: "comp_right", sub_assembly_id: "part" }] } };
  const root = nested ? { project_id: "root", assembly: { components: [{ id: "comp_first", sub_assembly_id: "inner" },
    { id: "comp_second", sub_assembly_id: "inner" }] } } : { ...inner, project_id: "root" };
  const path = nested ? ["comp_first", "comp_left"] : ["comp_left"];
  s.store.setState({ primaryLedgerId: "root", ledgers: { ...s.store.getState().ledgers, root, ...(nested ? { inner } : {}) },
    selectedSourceId: "part", selectedSourcePath: path, model: { source: "source" }, partCapabilities: { version: 1, source_context: true } });
  s.store.getState().startFeaturePrompt("part", "feat_box");
  return { ...s, path };
}

for (const nested of [false, true]) test(`source scope requires confirmation for ${nested ? "nested" : "direct"} repeated geometry`, async () => {
  const s = await scopeSetup(nested), state = s.store.getState();
  assert.equal(state.featurePromptTarget.sharedConfirmed, false);
  assert.deepEqual(Array.from(state.featurePromptTarget.componentPath), s.path);
  assert.equal(state.submitFeaturePrompt("Set height to 12 mm"), false);
  assert.equal(s.calls.filter(c => c.type === "design.prompt").length, 0);
  state.confirmSharedSource(true);
  assert.equal(s.store.getState().submitFeaturePrompt("Set height to 12 mm"), true);
  const frame = s.calls.at(-1);
  assert.equal(frame.edit_context.shared_source_confirmed, true);
  assert.deepEqual(Array.from(frame.edit_context.component_path), s.path);
  assert.equal(frame.scope, "source"); assert.equal(frame.feature_id, "feat_box");
  s.store.getState().onFrame({ type: "error", message_id: frame.message_id, code: "AGENT_INVALID_OUTPUT", message: "Try again" });
  assert.equal(s.store.getState().featurePromptTarget.sharedConfirmed, true);
});

test("old servers receive no unknown scope fields and cannot accept contextual/shared AI edits", async () => {
  const shared = await scopeSetup(); shared.store.setState({ explicitSourceScope: false });
  shared.store.getState().confirmSharedSource(true);
  assert.equal(shared.store.getState().featurePromptTarget.sharedConfirmed, false);
  assert.equal(shared.store.getState().submitFeaturePrompt("Edit height"), false);
  const unique = await promptSetup(); unique.store.setState({ explicitSourceScope: false });
  unique.store.getState().startFeaturePrompt("part", "feat_box");
  assert.equal(unique.store.getState().submitFeaturePrompt("Edit height"), true);
  assert.equal("edit_context" in unique.calls.at(-1), false);
});

for (const cause of ["revision", "path", "session", "disconnect", "source", "local"]) test(`source acknowledgment cannot survive ${cause} or fall through to general modelling`, async () => {
  const s = await scopeSetup(); s.store.getState().confirmSharedSource(true);
  if (cause === "revision") s.store.setState({ sessionRevision: 5 });
  if (cause === "path") s.store.setState({ selectedSourcePath: ["comp_right"] });
  if (cause === "session") s.store.setState({ sessionId: "other" });
  if (cause === "disconnect") s.connection("closed");
  if (cause === "source") s.store.getState().selectSource(null);
  if (cause === "local") await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(1), source: "local" });
  assert.equal(s.store.getState().submitFeaturePrompt("Edit height"), false);
  s.store.getState().submitComposer("Edit height");
  assert.equal(s.prompts.length, 0); assert.equal(s.calls.filter(c => c.type === "design.prompt").length, 0);
  assert.equal(s.store.getState().featurePromptBlocked, true);
});

test("source chat after Apply gets fresh shared consent without a stale pinned edit", async () => {
  const s = await scopeSetup(), get = s.store.getState;
  s.store.setState({ featurePromptTarget: null, sourceChatAvailable: true, unifiedChat: true });
  get().confirmSharedSource(true);
  assert.equal(get().featurePromptTarget.sharedConfirmed, true);
  get().onFrame({ type: "ledger.updated", revision: get().sessionRevision + 1, store: get().ledgers, can_undo: true });
  assert.equal(get().featurePromptTarget, null);
  assert.equal(get().featurePromptBlocked, false);
});

test("source chat keeps a current question but drops it on occurrence change", async () => {
  const s = await scopeSetup(), get = s.store.getState;
  get().confirmSharedSource(true);
  s.store.setState({ chatContext: { ...get().chatContext, started: true, enabled: true, topicId: "left",
    response: { question: "Which hole?", reply_to: "q", revision: get().sessionRevision } } });
  get().confirmSharedSource(true);
  assert.equal(get().chatContext.response.reply_to, "q");
  get().selectSource("part", false, ["comp_right"]);
  assert.equal(get().chatContext.response, null);
  assert.notEqual(get().chatContext.topicId, "left");
  assert.equal(get().featurePromptTarget, null);
  assert.equal(get().answerClarification("q", null, "Mounting hole"), false);
});

test("Revise keeps the source target but requires shared scope confirmation again", async () => {
  const s = await scopeSetup(); s.store.getState().confirmSharedSource(true);
  s.store.getState().submitFeaturePrompt("Set height to 12 mm");
  s.store.setState({ busy: false, preview: { preview_id: "p", base_revision: 0, prompt: "Set height to 12 mm" } });
  s.store.getState().decidePreview("cancel", true);
  s.store.setState({ preview: null, busy: false });
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(1), source: "source" });
  assert.equal(s.store.getState().featurePromptTarget.sharedConfirmed, false);
  assert.equal(s.store.getState().submitFeaturePrompt("Set height to 14 mm"), false);
});

test("source occurrence requests queue and correlate two uses of the same part, including A-B-A", async () => {
  const s = await contextSetup({ fetch: async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(1) }) });
  const choose = path => s.store.getState().selectSource("part", false, [path]);
  choose("comp_left");const first = viewResponse(s, "part", { component_path: ["comp_left"] });
  choose("comp_right");await s.store.getState().loadSourceView(first);
  assert.deepEqual(s.calls.filter(c => c.type === "design.part.view").at(-1).component_path, ["comp_right"]);
  assert.equal(s.events.filter(e => e.name === "cadenza:glb").length, 0);
  const second = viewResponse(s, "part", { component_path: ["comp_right"] });
  await s.store.getState().loadSourceView(second);
  assert.deepEqual(s.store.getState().selectedSourcePath, ["comp_right"]);
  choose("comp_left"); const third = viewResponse(s, "part", { component_path: ["comp_left"] });
  choose("comp_right");choose("comp_left");await s.store.getState().loadSourceView(third);
  assert.equal(s.store.getState().sourceLoading, false);assert.deepEqual(s.store.getState().sourceView.component_path, ["comp_left"]);
  const count = s.calls.length;choose("comp_missing");assert.equal(s.calls.length, count);
});

test("stale context downloads cannot replace newer occurrence; context failure leaves an explicit standalone view", async () => {
  const pending = deferred();
  const s = await contextSetup({ fetch: async url => ({ ok: true, arrayBuffer: () => url === "/context.glb" ? pending.promise : Promise.resolve(new ArrayBuffer(1)) }) });
  s.store.getState().selectSource("part", false, ["comp_left"]);
  const frame = viewResponse(s, "part", { component_path: ["comp_left"], context_glb_url: "/context.glb",
    source_to_project: [1,0,0,20,0,1,0,0,0,0,1,0,0,0,0,1] });
  const loading = s.store.getState().loadSourceView(frame);
  s.store.getState().selectSource("part", false, ["comp_right"]);
  pending.resolve(new ArrayBuffer(1));await loading;
  assert.equal(s.events.filter(e => e.name === "cadenza:glb").length, 0);
  assert.deepEqual(s.store.getState().sourceRequest.componentPath, ["comp_right"]);
  const failed = await contextSetup({ fetch: async url => ({ ok: url !== "/context.glb", arrayBuffer: async () => new ArrayBuffer(1) }) });
  failed.store.getState().selectSource("part", false, ["comp_left"]);
  await failed.store.getState().loadSourceView({ ...frame, message_id: failed.store.getState().sourceRequest.id });
  assert.match(failed.store.getState().sourceContextWarning, /unavailable/);
  assert.equal(failed.events.filter(e => e.name === "cadenza:glb").at(-1).detail.context, undefined);
  assert.equal(failed.store.getState().sourceLoading, false);
});

test("source face inspection requires current loaded STEP identity and never enables primary-coordinate edits", async () => {
  const s = await contextSetup();
  s.store.setState({ selectedSourceId: "part", selectedSourcePath: ["comp_left"], geometryGeneration: 5,
    sourceView: { ledger_id: "part" }, model: { source: "source", pickMs: 1, colorMode: "part" } });
  const selection = { mode: "face", faceHash: 12, point: [1,2,3], normal: [0,0,1], screen: { x: 0, y: 0 },
    source: { ledgerId: "part", revision: 0, generation: 5, componentPath: ["comp_left"] } };
  for (const source of [undefined, { ...selection.source, revision: 1 }, { ...selection.source, generation: 4 },
    { ...selection.source, ledgerId: "second" }, { ...selection.source, componentPath: ["comp_right"] }]) {
    s.store.getState().select({ ...selection, source });assert.equal(s.store.getState().selections.length, 0);
  }
  s.store.setState({ sourceLoading: true });s.store.getState().select(selection);assert.equal(s.store.getState().selections.length, 0);
  s.store.setState({ sourceLoading: false });
  for (const model of [{ source: "source", pickMs: 1 }, { source: "source", colorMode: "part" }]) {
    s.store.setState({ model });s.store.getState().select(selection);assert.equal(s.store.getState().selections.length, 0);
  }
  s.store.setState({ model: { source: "source", pickMs: 1, colorMode: "part" } });s.store.getState().select(selection);
  assert.equal(s.store.getState().selections.length, 1);assert.equal(s.store.getState().promptOpen, false);
  assert.equal(s.store.getState().assemblySelection, null);
  s.store.getState().submitPrompt("Edit this face");s.store.getState().startDraft();assert.equal(s.prompts.length, 0);
  s.store.getState().select(null);assert.equal(s.store.getState().selections.length, 0);
  s.store.setState({ selectedSourceId: null });s.store.getState().select(selection);assert.equal(s.store.getState().selections.length, 0);
});

test("source rename requires explicit capability and stages a correlated revision-bound request", async () => {
  const s = await partSetup();
  const before = s.calls.length;
  s.store.getState().renamePart("part", "BasePlate");
  assert.equal(s.calls.length, before); // Old servers still permit creation/view, but not rename.
  s.store.setState({ partCapabilities: { ...s.store.getState().partCapabilities, rename_source: true } });
  for (const [id, name] of [["missing", "Base"], ["root", "Base"], ["part", " "], ["part", "Plate"]])
    s.store.getState().renamePart(id, name);
  assert.equal(s.calls.length, before);
  s.store.getState().renamePart("part", " BasePlate ");
  assert.equal(s.calls.length, before + 1);
  const frame = s.calls.at(-1), state = s.store.getState();
  assert.equal(frame.type, "design.part.rename");
  assert.equal(frame.name, "BasePlate");
  assert.equal(frame.ledger_id, "part");
  assert.equal(frame.base_revision, state.sessionRevision);
  assert.equal(frame.message_id, state.partRequest);
  assert.equal(state.ledgers.part.metadata.name, "Plate");
  s.store.getState().renamePart("part", "Other");
  assert.equal(s.calls.length, before + 1);
  state.onFrame({ type: "error", message_id: frame.message_id, code: "BAD_MESSAGE", message: "Duplicate name" });
  assert.equal(s.store.getState().busy, false);
  assert.equal(s.store.getState().partRequest, null);
  assert.equal(s.store.getState().ledgers.part.metadata.name, "Plate");
});

test("clearing explicit AI targets respects the unsent-edit guard", async () => {
  const s = await partSetup();
  s.store.setState({ newPartName: "New", featurePromptTarget: { ledgerId: "part" },
    assemblyPromptTarget: { ledgerId: "root", ownerPath: [], target: { kind: "definition" } } });
  s.window.addEventListener("cadenza:discard-numeric-edits", event => event.preventDefault());
  s.store.getState().startPartPrompt(null);
  s.store.getState().startFeaturePrompt(null);
  s.store.getState().startAssemblyPrompt(null);
  assert.equal(s.store.getState().newPartName, "New");
  assert.ok(s.store.getState().featurePromptTarget);
  assert.ok(s.store.getState().assemblyPromptTarget);
});

test("unsent numeric edits can block source and AI target changes without sending frames", async () => {
  const s = await partSetup();
  const refuse = event => event.preventDefault();
  s.window.addEventListener("cadenza:discard-numeric-edits", refuse);
  const before = s.calls.length;
  s.store.getState().selectSource("part");
  s.store.getState().startPartPrompt("New part");
  assert.equal(s.store.getState().selectedSourceId, null);
  assert.equal(s.store.getState().newPartName, null);
  assert.equal(s.calls.length, before);
  s.store.getState().selectSource("part", true); // Accepted-state refresh never asks to keep a stale draft.
  assert.equal(s.store.getState().selectedSourceId, "part");
  s.window.removeEventListener("cadenza:discard-numeric-edits", refuse);
});

test("source views do not change revision and reject primary replay or stale requests", async () => {
  const s = await partSetup({ fetch: async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(7) }) });
  s.store.getState().selectSource("part");
  const response = viewResponse(s);
  await s.store.getState().loadSourceView({ ...response, message_id: "old" });
  assert.equal(s.store.getState().model, null);
  await s.store.getState().loadSourceView(response);
  assert.equal(s.store.getState().model.source, "source");
  assert.equal(s.store.getState().sessionRevision, 0);
  const model = s.store.getState().model;
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(3), source: "server" });
  assert.equal(s.store.getState().model, model);
  s.store.setState({ busy: true });
  s.store.getState().onFrame({ type: "geometry.ready", revision: 0, empty: true });
  assert.equal(s.store.getState().busy, true);
  assert.equal(s.store.getState().model, model);
});

test("rapid source selection queues only the latest and clears stale geometry", async () => {
  const pending = deferred();
  const s = await partSetup({ fetch: async () => { await pending.promise; return { ok: true, arrayBuffer: async () => new ArrayBuffer(4) }; } });
  s.store.getState().selectSource("part");
  const loading = s.store.getState().loadSourceView(viewResponse(s));
  s.store.getState().selectSource("second");
  assert.equal(s.calls.filter(c => c.type === "design.part.view").length, 1);
  pending.resolve(); await loading;
  assert.equal(s.store.getState().model, null);
  assert.equal(s.store.getState().sourceRequest.ledgerId, "second");
  await s.store.getState().loadSourceView(viewResponse(s, "second"));
  assert.equal(s.store.getState().sourceView.ledger_id, "second");
});

test("A to B to A during artifact loading cannot mark a cleared viewport as loaded", async () => {
  const pending = deferred();
  const s = await partSetup({ fetch: async () => { await pending.promise; return { ok: true, arrayBuffer: async () => new ArrayBuffer(4) }; } });
  s.store.getState().selectSource("part");
  const loading = s.store.getState().loadSourceView(viewResponse(s));
  s.store.getState().selectSource("second");
  s.store.getState().selectSource("part");
  pending.resolve(); await loading;
  assert.equal(s.store.getState().model, null);
  assert.equal(s.store.getState().sourceView, null);
  assert.equal(s.store.getState().sourceLoading, true);
  assert.equal(s.calls.filter(c => c.type === "design.part.view").length, 2);
  await s.store.getState().loadSourceView(viewResponse(s));
  assert.equal(s.store.getState().model.source, "source");
});

test("source preview uses source bytes even when primary is empty", async () => {
  const urls = [];
  const s = await partSetup({ fetch: async url => { urls.push(url); return { ok: true, arrayBuffer: async () => new ArrayBuffer(7) }; } });
  await s.store.getState().loadPreview({ type: "design.preview", message_id: "part_new", preview_id: "p",
    base_revision: 0, summary: "New part", changes: [], checks: [], assumptions: [], prompt: "", empty: true,
    glb_url: null, step_url: null, display_ledger_id: "new", source_empty: false, source_glb_url: "/new.glb" });
  assert.deepEqual(urls, ["/new.glb"]);
  assert.equal(s.store.getState().model.source, "preview");
  s.store.getState().decidePreview("apply");
  assert.equal(s.store.getState().selectedSourceId, "new");
});

test("candidate context uses candidate artifacts and whole-assembly toggle preserves the proposal", async () => {
  const urls=[];
  const s=await partSetup({fetch:async url=>{urls.push(url);return {ok:true,arrayBuffer:async()=>new ArrayBuffer(7)};}});
  const preview={type:"design.preview",message_id:"edit",preview_id:"candidate",base_revision:0,display_ledger_id:"part",
    source_glb_url:"/candidate/source.glb",source_step_url:"/candidate/source.step",glb_url:"/candidate/model.glb",step_url:"/candidate/model.step",
    context_component_path:["comp_a"],source_to_project:[1,0,0,20,0,1,0,0,0,0,1,0,0,0,0,1],empty:false};
  await s.store.getState().loadPreview(preview);
  assert.deepEqual(urls,["/candidate/source.glb","/candidate/source.step","/candidate/model.glb"]);
  const event=s.events.filter(e=>e.name==="cadenza:glb").at(-1);
  assert.equal(event.detail.context.componentPath,preview.context_component_path);
  assert.equal(s.store.getState().previewWhole,false);
  urls.length=0;await s.store.getState().loadPreview(preview,true);
  assert.deepEqual(urls,["/candidate/model.glb","/candidate/model.step"]);
  assert.equal(s.events.filter(e=>e.name==="cadenza:glb").at(-1).detail.context,undefined);
  assert.equal(s.store.getState().preview,preview);assert.equal(s.store.getState().previewWhole,true);
});

test("candidate context failure blocks Apply and whole-view reload recovers", async () => {
  let fail=true;
  const s=await partSetup({fetch:async url=>({ok:!(fail&&url==="/model"),arrayBuffer:async()=>new ArrayBuffer(7)})});
  const preview={type:"design.preview",message_id:"edit",preview_id:"candidate",base_revision:0,display_ledger_id:"part",
    source_glb_url:"/source",glb_url:"/model",context_component_path:["comp_a"],source_to_project:[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]};
  await s.store.getState().loadPreview(preview);
  assert.ok(s.store.getState().previewError);const count=s.calls.length;
  s.store.getState().decidePreview("apply");assert.equal(s.calls.length,count);
  fail=false;await s.store.getState().loadPreview(preview,true);assert.equal(s.store.getState().previewError,null);
  const recoveredCount=s.calls.length;
  s.store.setState({previewRendering:true});s.store.getState().decidePreview("apply");assert.equal(s.calls.length,recoveredCount);
});

test("source-view actions cannot reach primary probes, sketch draft or legacy prompts", async () => {
  const s = await partSetup(); s.store.setState({ selectedSourceId: "part" });
  s.store.getState().startDraft();
  s.store.getState().submitComposer("Change it");
  s.store.getState().submitPrompt("Change it");
  s.store.getState().select({ faceHash: 1, point: [0,0,0] });
  assert.equal(s.calls.some(c => c.type === "sketch.draft_start"), false);
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().selections.length, 0);
});

test("accepted revisions keep source actions blocked until refreshed source artifacts arrive", async () => {
  const s = await partSetup();
  s.store.setState({ selectedSourceId: "part", busy: true, canRedo: true });
  s.store.getState().onFrame({ type: "ledger.updated", revision: 1, store: s.store.getState().ledgers,
    can_undo: true, can_redo: true });
  assert.equal(s.store.getState().sourceLoading, true);
  s.store.getState().redoSession();
  assert.equal(s.calls.some(c => c.type === "session.redo"), false);
  s.store.getState().onFrame({ type: "geometry.ready", revision: 1, empty: true });
  assert.equal(s.store.getState().sourceRequest.ledgerId, "part");
});

test("new-part answer retains specification and question without exposing composed context in chat", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  state().startPartPrompt("Support");
  state().submitPartPrompt("Create a plate 80 by 40 mm with a 6 mm hole");
  const id = state().partRequest;
  state().onFrame({ type: "agent.message", message_id: id, text: "What thickness, and is the hole through?", needs_clarification: true });
  state().onFrame({ type: "agent.status", message_id: id, phase: "done" });
  assert.equal(state().submitPartPrompt("8 mm thick; through hole"), true);
  const request = s.calls.filter(c => c.type === "design.part.prompt").at(-1);
  assert.match(request.prompt, /Create a plate 80 by 40 mm/);
  assert.match(request.prompt, /What thickness, and is the hole through/);
  assert.match(request.prompt, /8 mm thick; through hole/);
  assert.equal(state().conversation.at(-1).text, "New part Support: 8 mm thick; through hole");
  const latest = state().partRequest;
  state().onFrame({ type: "agent.message", message_id: id, text: "stale question", needs_clarification: true });
  assert.equal(state().partPromptContext.requestId, latest);
  assert.equal(state().partPromptContext.question, null);
});

test("new-part clarification cannot cross cancellation, targets, revisions or disconnects", async () => {
  for (const reset of [s => s.store.getState().startPartPrompt(null), s => s.store.getState().startPartPrompt("Other"),
    s => s.connection("closed"), s => s.ready(1),
    s => s.store.getState().onFrame({ type: "ledger.updated", revision: 1, store: s.store.getState().ledgers, can_undo: true })]) {
    const s = await partSetup(), state = () => s.store.getState();
    state().startPartPrompt("Support"); state().submitPartPrompt("Create support");
    const id = state().partRequest;
    state().onFrame({ type: "agent.message", message_id: id, text: "What thickness?", needs_clarification: true });
    state().onFrame({ type: "agent.status", message_id: id, phase: "done" });
    reset(s);
    assert.equal(state().partPromptContext, null);
  }
});

test("new-part clarification enforces total prompt length before sending", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  state().startPartPrompt("Support"); state().submitPartPrompt("Create support");
  const id = state().partRequest;
  state().onFrame({ type: "agent.message", message_id: id, text: "What thickness?", needs_clarification: true });
  state().onFrame({ type: "agent.status", message_id: id, phase: "done" });
  const sent = s.calls.filter(c => c.type === "design.part.prompt").length;
  s.store.setState({ limits: { ...state().limits, max_prompt_chars: 70 } });
  assert.equal(state().submitPartPrompt("8 mm"), false);
  assert.equal(s.calls.filter(c => c.type === "design.part.prompt").length, sent);
  assert.equal(state().busy, false);
  assert.match(state().conversation.at(-1).text, /shorter|shorten/i);
});

test("new-part clarification preserves input and Revise preserves creation mode in source view", async () => {
  const s = await partSetup();
  s.store.getState().startPartPrompt("Support");
  assert.equal(s.store.getState().submitPartPrompt("Create support"), true);
  const id = s.store.getState().partRequest;
  s.store.getState().onFrame({ type: "agent.message", message_id: id, text: "What thickness?", needs_clarification: true });
  s.store.getState().onFrame({ type: "agent.status", message_id: id, phase: "done" });
  assert.equal(s.store.getState().newPartName, "Support");
  s.store.setState({ selectedSourceId: "part", preview: { preview_id: "p", base_revision: 0, prompt: "Create support" } });
  s.store.getState().decidePreview("cancel", true);
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "p", message_id: "closed" });
  assert.equal(s.store.getState().newPartName, "Support");
  assert.equal(s.calls.filter(c => c.type === "design.part.prompt").length, 1);
});

test("new-part replies retain current images and stop after four turns", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  const image = { media_type: "image/png", data: "synthetic", previewUrl: "blob:example", name: "drawing.png" };
  state().startPartPrompt("Support"); s.store.setState({ attachments: [image] });
  for (let i=0; i<4; i++) {
    assert.equal(state().submitPartPrompt(i ? "8 mm" : "Create support from the drawing"), true);
    const request = s.calls.filter(c => c.type === "design.part.prompt").at(-1);
    assert.equal(request.images.length, i<2 ? 1 : 0);
    const id = state().partRequest;
    state().onFrame({ type: "agent.message", message_id: id, text: "Which dimension?", needs_clarification: true });
    state().onFrame({ type: "agent.status", message_id: id, phase: "done" });
    if (i===1) s.store.setState({ attachments: [] }); // Explicit removal must not resurrect the original image.
  }
  assert.equal(state().submitPartPrompt("8 mm"), false);
  assert.equal(s.calls.filter(c => c.type === "design.part.prompt").length, 4);
});

test("stale clarification version is rejected and request errors clear context", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  state().startPartPrompt("Support"); state().submitPartPrompt("Create support");
  let id = state().partRequest;
  state().onFrame({ type: "agent.message", message_id: id, text: "Which dimension?", needs_clarification: true });
  state().onFrame({ type: "agent.status", message_id: id, phase: "done" });
  s.store.setState({ sessionRevision: 2 });
  assert.equal(state().submitPartPrompt("8 mm"), false);
  assert.equal(state().partPromptContext, null);
  state().startPartPrompt("Other"); state().submitPartPrompt("Create a different part"); id=state().partRequest;
  state().onFrame({ type: "error", message_id: id, code: "AGENT_TIMEOUT", message: "Timed out" });
  assert.equal(state().partPromptContext, null);
});

function patternResponse(s) {
  return { type: "design.pattern.capabilities", message_id: s.store.getState().patternDiscovery, session_id: "ses_test",
    version: 1, scope: "source", operations: ["add_linear_pattern", "add_circular_pattern", "update_linear_pattern", "update_circular_pattern"],
    seed_kinds: ["box", "cylinder", "hole"], directions: ["+x", "-x", "+y", "-y", "+z", "-z"], count_min: 2, count_max: 32,
    copy_budget: 128, radius_mode: "seed_position" };
}

test("pattern discovery is independent, correlated and cannot consume operation errors", async () => {
  const s = await commandSetup(); s.store.getState().onFrame(s.response);
  const response = patternResponse(s);
  for (const stale of [{ ...response, message_id: "old" }, { ...response, session_id: "old" }]) {
    s.store.getState().onFrame(stale); assert.equal(s.store.getState().patternCapabilities, null);
  }
  const promptId = s.store.getState().featurePromptDiscovery;
  s.store.setState({ busy: true, featurePromptRequest: "b3_running" });
  s.store.getState().onFrame({ type: "error", message_id: response.message_id, code: "BAD_MESSAGE", message: "Unsupported" });
  assert.equal(s.store.getState().busy, true); assert.equal(s.store.getState().featurePromptDiscovery, promptId);
  s.store.getState().onFrame({ type: "error", message_id: "b3_running", code: "BAD_MESSAGE", message: "Invalid operation" });
  assert.equal(s.store.getState().busy, false); assert.match(s.store.getState().conversation.at(-1).text, /Invalid operation/);
  s.store.setState({ patternDiscovery: response.message_id }); s.store.getState().onFrame(response);
  assert.ok(s.store.getState().patternCapabilities);
  s.connection("closed"); assert.equal(s.store.getState().patternCapabilities, null);
});

test("uncorrelated optional discoveries fail closed without unlocking a mutation", async () => {
  for (const detail of ["Unknown design.pattern.capabilities", "Unsupported capabilities request"]) {
    const s = await commandSetup(); s.store.getState().onFrame(s.response);
    const promptId = s.store.getState().featurePromptDiscovery;
    s.store.getState().previewFeatureCommand("part", widthCommand);
    s.store.getState().onFrame({ type: "error", message_id: null, code: "BAD_MESSAGE", detail, message: "Unsupported" });
    assert.equal(s.store.getState().patternDiscovery, null); assert.ok(s.store.getState().capabilities);
    assert.equal(s.store.getState().busy, true);
    assert.equal(s.store.getState().featurePromptDiscovery, detail.startsWith("Unknown") ? promptId : null);
  }
});

test("legacy parser expected-tag lists do not misidentify rejected discovery or mutation", async () => {
  const s = await commandSetup(); s.store.getState().onFrame(s.response);
  const promptId = s.store.getState().featurePromptDiscovery;
  s.store.getState().previewFeatureCommand("part", widthCommand);
  s.store.getState().onFrame({ type: "error", message_id: null, code: "BAD_MESSAGE", message: "Could not parse",
    detail: "Input tag 'design.pattern.capabilities' found using 'type' does not match expected tags: 'design.prompt.capabilities', 'design.capabilities'" });
  assert.equal(s.store.getState().patternDiscovery, null);
  assert.equal(s.store.getState().featurePromptDiscovery, promptId); assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "error", message_id: null, code: "BAD_MESSAGE", message: "Invalid command",
    detail: "Input tag 'design.command' does not match expected tags: 'design.prompt.capabilities'" });
  assert.equal(s.store.getState().featurePromptDiscovery, promptId); assert.equal(s.store.getState().busy, false);
  assert.match(s.store.getState().conversation.at(-1).text, /Invalid command/);
});

test("pattern commands and AI targets retain every store mutation guard", async () => {
  const s = await promptSetup(); s.store.getState().onFrame(patternResponse(s));
  const op = { op: "add_linear_pattern", name: "Row", target_feature: "feat_box", count: 3, spacing: 30, direction: "+x" };
  const baseline = s.store.getState();
  for (const block of [{ busy: true }, { preview: {} }, { draft: {} }, { draftStarting: true }, { patternCapabilities: null },
    { connection: "closed" }, { model: { source: "local" } }]) {
    s.store.setState({ ...baseline, ...block }); s.store.getState().previewFeatureCommand("part", [op]);
  }
  assert.equal(s.calls.filter(f => f?.type === "design.command").length, 0);
  s.store.setState(baseline); s.store.getState().previewFeatureCommand("part", [op]);
  assert.equal(s.calls.at(-1).type, "design.command"); assert.equal(s.prompts.length, 0);
  const source = structuredClone(commandLedger);
  source.features[0].operation = "add";
  source.features.push({ id: "feat_pattern", kind: "linear_pattern", suppressed: false, operation: "add",
    placement: { origin: [0, 0, 0], rotation_deg: [0, 0, 0], relative_to: null },
    parameters: { target_feature: "feat_box", count: 3, spacing: 30, axis: [1, 0, 0] } });
  s.store.setState({ ...baseline, ledgers: { part: source } });
  s.store.getState().startFeaturePrompt("part", "feat_pattern");
  assert.equal(s.store.getState().featurePromptTarget.featureId, "feat_pattern");
  assert.equal(s.store.getState().submitFeaturePrompt("Use 4 total"), true);
  assert.equal(s.calls.at(-1).feature_id, "feat_pattern");
});

test("targeted prompts pin IDs, preserve input and do not use checkbox targets or legacy prompts", async () => {
  const s = await promptSetup();
  s.store.setState({ activeLedgerIds: ["wrong"], attachments: [{ media_type: "image/png", data: "fixture", previewUrl: "blob:fixture" }] });
  s.store.getState().startFeaturePrompt("part", "feat_box");
  const before = JSON.stringify(s.store.getState().ledgers);
  assert.equal(s.store.getState().submitFeaturePrompt("Set height to 12 mm"), true);
  assert.equal(s.store.getState().submitFeaturePrompt("duplicate"), false);
  const request = s.calls.at(-1);
  assert.equal(request.type, "design.prompt"); assert.equal(request.ledger_id, "part");
  assert.equal(request.feature_id, "feat_box"); assert.equal(request.base_revision, 0);
  assert.equal(request.scope, "source"); assert.equal(request.images.length, 1);
  assert.equal(s.prompts.length, 0); assert.equal(JSON.stringify(s.store.getState().ledgers), before);
  s.store.getState().onFrame({ type: "agent.status", message_id: "b3_old", phase: "done" });
  assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "error", message_id: request.message_id, code: "AGENT_INVALID_OUTPUT", message: "Try again" });
  assert.equal(s.store.getState().busy, false); assert.equal(s.store.getState().attachments.length, 1);
  assert.equal(s.store.getState().featurePromptTarget.featureId, "feat_box");
  assert.equal(s.store.getState().submitFeaturePrompt("Corrected request"), true);
  s.connection("closed");
  s.store.getState().onFrame({ type: "design.preview", message_id: request.message_id, base_revision: 0, preview_id: "late" });
  assert.equal(s.store.getState().preview, null); assert.equal(s.store.getState().featurePromptTarget, null);
});

test("B3 discovery rejection keeps B2 controls and cannot unlock a concurrent edit", async () => {
  for (const identified of [true, false]) {
    const s = await commandSetup(); s.store.getState().onFrame(s.response);
    const id = s.store.getState().featurePromptDiscovery;
    s.store.getState().previewFeatureCommand("part", widthCommand);
    s.store.getState().onFrame({ type: "error", message_id: identified ? id : null, code: "BAD_MESSAGE",
      detail: "Unknown input tag design.prompt.capabilities", message: "Unsupported" });
    assert.equal(s.store.getState().featurePromptAvailable, false);
    assert.ok(s.store.getState().capabilities); assert.equal(s.store.getState().busy, true);
  }
});

test("targeted prompt submission checks every guard and does not mint local state", async () => {
  const s = await promptSetup(); s.store.getState().startFeaturePrompt("part", "feat_box");
  const baseline = s.store.getState();
  for (const block of [{ busy: true }, { preview: {} }, { draft: {} }, { draftStarting: true },
    { connection: "closed" }, { agentsAvailable: false }, { featurePromptAvailable: false },
    { capabilities: null }, { model: { source: "local" } }, { ledgers: {} }]) {
    s.store.setState({ ...baseline, ...block });
    assert.equal(s.store.getState().submitFeaturePrompt("Set height to 15 mm"), false);
  }
  s.store.setState(baseline);
  assert.equal(s.store.getState().submitFeaturePrompt(" "), false);
  assert.equal(s.store.getState().submitFeaturePrompt("x".repeat(4001)), false);
  assert.equal(s.calls.filter(f => f?.type === "design.prompt").length, 0);
});

test("B3 revise retains route and attachments; accepted replacement clears target", async () => {
  const s = await promptSetup(); s.store.getState().startFeaturePrompt("part", "feat_box");
  s.store.getState().submitFeaturePrompt("Change height");
  s.store.setState({ busy: false, featurePromptRequest: null,
    preview: { preview_id: "preview", base_revision: 0, prompt: "Change height" } });
  s.store.getState().decidePreview("cancel", true);
  assert.equal(s.store.getState().reviseInput.featurePromptTarget.featureId, "feat_box");
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "preview" });
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(2), source: "server" });
  assert.equal(s.store.getState().featurePromptTarget.featureId, "feat_box");
  s.store.getState().onFrame({ type: "ledger.updated", revision: 1, store: { part: commandLedger }, can_undo: true });
  assert.equal(s.store.getState().featurePromptTarget, null);
});

test("B3 revise cannot restore a feature removed from the accepted snapshot", async () => {
  const s = await promptSetup();
  s.store.setState({ reviseInput: { activeLedgerIds: ["part"], selections: [], attachments: [],
    featurePromptTarget: { ledgerId: "part", featureId: "feat_missing" } } });
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(2), source: "server" });
  assert.equal(s.store.getState().featurePromptTarget, null);
});

test("capabilities are correlated, reset on disconnect and never enable controls for obsolete sessions", async () => {
  const s = await commandSetup();
  const before = JSON.stringify(s.store.getState().ledgers);
  s.store.getState().previewFeatureCommand("part", widthCommand);
  assert.equal(s.calls.filter(f => f?.type === "design.command").length, 0);
  for (const invalid of [{ ...s.response, message_id: "old" }, { ...s.response, session_id: "old" }]) {
    s.store.getState().onFrame(invalid); assert.equal(s.store.getState().capabilities, null);
  }
  s.store.getState().onFrame(s.response);
  assert.ok(s.store.getState().capabilities);
  assert.equal(s.store.getState().busy, false);
  assert.equal(JSON.stringify(s.store.getState().ledgers), before);
  s.connection("closed"); s.connection("open"); s.ready();
  s.store.getState().onFrame(s.response);
  assert.equal(s.store.getState().capabilities, null);
  s.store.getState().onFrame({ ...s.response, message_id: s.store.getState().capabilityRequest, version: 2 });
  assert.equal(s.store.getState().capabilities, null);
});

test("legacy discovery rejection does not unlock a concurrent edit or hide a correlated mutation error", async () => {
  for (const correlated of [true, false]) {
    const s = await commandSetup();
    s.store.getState().editParameter("part", "feat_box", "width", 24);
    const request = s.calls.at(-1);
    assert.equal(request.type, "design.parameter");
    s.store.getState().onFrame({ type: "error", code: "BAD_MESSAGE", message: "Unknown discovery",
      detail: "Input tag design.capabilities does not match any expected tags",
      message_id: correlated ? s.response.message_id : null });
    assert.equal(s.store.getState().capabilities, null);
    assert.equal(s.store.getState().busy, true);
    s.store.getState().onFrame({ type: "error", code: "PATCH_INVALID", message: "Invalid dimension", message_id: request.message_id });
    assert.equal(s.store.getState().busy, false);
    assert.match(s.store.getState().conversation.at(-1).text, /Invalid dimension/);
  }
});

test("feature commands use explicit source and current revision, send once and preserve accepted state", async () => {
  const s = await commandSetup(); s.store.getState().onFrame(s.response);
  const before = JSON.stringify(s.store.getState().ledgers);
  s.store.setState({ sessionRevision: 7, activeLedgerIds: [] });
  s.store.getState().previewFeatureCommand("part", widthCommand);
  s.store.getState().previewFeatureCommand("part", widthCommand);
  const commands = s.calls.filter(f => f?.type === "design.command");
  assert.equal(commands.length, 1); assert.equal(commands[0].ledger_id, "part");
  assert.equal(commands[0].base_revision, 7); assert.equal(commands[0].scope, "source");
  assert.equal(JSON.stringify(s.store.getState().ledgers), before); assert.equal(s.prompts.length, 0);
});

test("feature actions check every mutation guard at invocation", async () => {
  const s = await commandSetup(); s.store.getState().onFrame(s.response);
  for (const guard of [{ busy: true }, { draft: emptyDraft }, { draftStarting: true }, { preview: {} },
    { connection: "closed" }, { model: { source: "local" } }, { capabilities: null }]) {
    const before = s.store.getState(); s.store.setState(guard);
    s.store.getState().previewFeatureCommand("part", widthCommand);
    s.store.setState(before);
  }
  s.store.getState().previewFeatureCommand("missing", widthCommand);
  s.store.getState().previewFeatureCommand("part", [{ ...widthCommand[0], parameter: "radius" }]);
  s.store.getState().previewFeatureCommand("part", []);
  assert.equal(s.calls.filter(f => f?.type === "design.command").length, 0);
});

function draftState(s, draft = emptyDraft, messageId = s.store.getState().draftRequest) {
  s.store.getState().onFrame({ type: "sketch.draft_state", session_id: "ses_test", message_id: messageId, draft });
}

async function drafting(globals = {}) {
  const s = await setup({}, globals);
  s.ready(); s.store.getState().connect(); s.connection("open");
  s.store.getState().startDraft(); draftState(s);
  return s;
}

test("sketch proposals are private, correlated and invalidated by manual edits", async () => {
  const s = await drafting();
  s.store.getState().promptSketch("Create a 100 x 60 plate");
  const request = s.calls.at(-1);
  assert.equal(request.type, "sketch.prompt");
  const frame = { type: "sketch.proposal", message_id: request.message_id, session_id: "ses_test",
    draft_id: "draft_test", draft_revision: 0, base_revision: 0, selected_entity_id: null,
    proposal_id: "proposal_one", summary: "Create plate", question: null, assumptions: [], interpretation: [], changes: [], checks: [] };
  s.store.getState().onFrame({ ...frame, message_id: "obsolete" });
  assert.equal(s.store.getState().draftProposal, null);
  s.store.getState().onFrame(frame);
  assert.equal(s.store.getState().draftProposal.proposal_id, "proposal_one");
  assert.equal(s.store.getState().draft.revision, 0);
  s.store.getState().decideSketchProposal("update");
  assert.equal(s.calls.at(-1).type, "sketch.proposal_decision");
  assert.equal(s.store.getState().draft.revision, 0);
  draftState(s, { ...emptyDraft, revision: 1 });
  assert.equal(s.store.getState().draftProposal, null);
  s.store.getState().promptSketch("Add an opening");
  const next = { ...frame, message_id: s.calls.at(-1).message_id, draft_revision: 1 };
  s.store.getState().onFrame(next);
  s.store.getState().updateDraft([{ op: "set_extrusion", amount: 8 }]);
  assert.equal(s.store.getState().draftProposal, null);
  s.store.getState().onFrame(next);
  assert.equal(s.store.getState().draftProposal, null);
});

test("clarifications carry identity and cannot survive selection or reconnect", async () => {
  const s = await drafting();
  const entities = [{ id: "ent_outer" }, { id: "ent_hole" }];
  draftState(s, { ...emptyDraft, revision: 1, definition: { entities, constraints: [] } });
  s.store.getState().promptSketch("Make it bigger");
  const frame = { type: "sketch.proposal", message_id: s.calls.at(-1).message_id, session_id: "ses_test",
    draft_id: "draft_test", draft_revision: 1, base_revision: 0, selected_entity_id: "ent_outer",
    proposal_id: "question_one", summary: "Need dimensions", question: "What width?", assumptions: [], interpretation: [], changes: [], checks: [] };
  s.store.getState().onFrame(frame);
  const count = s.calls.length;
  s.store.getState().decideSketchProposal("update");
  assert.equal(s.calls.length, count);
  s.store.getState().promptSketch("140 mm", true);
  assert.equal(s.calls.at(-1).reply_to, "question_one");
  s.store.getState().onFrame({ ...frame, message_id: s.calls.at(-1).message_id });
  s.store.getState().selectDraftEntity("ent_hole");
  assert.equal(s.store.getState().draftProposal, null);
  s.store.getState().promptSketch("Set diameter to 8 mm");
  const late = { ...frame, message_id: s.calls.at(-1).message_id, selected_entity_id: "ent_hole" };
  s.connection("closed"); s.connection("open"); s.ready();
  s.store.getState().onFrame(late);
  assert.equal(s.store.getState().draftProposal, null);
  assert.equal(s.store.getState().draft, null);
});

test("relationship batches stay revision-bound and wait for server-owned identities", async () => {
  const s = await drafting();
  const operations = [
    { op: "add_entity", alias: "outer", entity: { kind: "circle", diameter: 40 } },
    { op: "add_dimension", alias: "size", entity_id: { entity_alias: "outer" }, parameter: "diameter", value: 40 },
    { op: "add_driver", parameter: "diameter", value: 40 },
    { op: "bind_dimension", constraint_id: { constraint_alias: "size" }, expression: "diameter" },
  ];
  s.store.getState().updateDraft(operations);
  const request = s.calls.at(-1);
  assert.deepEqual(request.operations, operations);
  assert.equal(request.draft_revision, 0);
  assert.deepEqual(s.store.getState().draft.definition.entities, []);
  assert.equal(s.prompts.length, 0);
  const entity = { id: "ent_server", kind: "circle", operation: "add", x: 0, y: 0, diameter: 40 };
  draftState(s, { ...emptyDraft, revision: 1, definition: { entities: [entity], constraints: [] } });
  assert.equal(s.store.getState().draftEntityId, "ent_server");
  assert.equal(s.store.getState().busy, false);
});

test("draft responses require matching session, request, accepted and draft revisions", async () => {
  const s = await drafting();
  s.store.getState().updateDraft([{ op: "set_extrusion", amount: 8 }]);
  const request = s.calls.at(-1);
  assert.equal(request.draft_id, "draft_test");
  assert.equal(request.draft_revision, 0);
  draftState(s, { ...emptyDraft, revision: 1 }, "old_request");
  s.store.getState().onFrame({ type: "error", message_id: "old_request", code: "PATCH_INVALID", message: "Old error" });
  assert.equal(s.store.getState().busy, true);
  assert.equal(s.store.getState().draft.revision, 0);
  draftState(s, { ...emptyDraft, revision: 1, base_revision: 9 });
  assert.equal(s.store.getState().draft.revision, 0);
  draftState(s, { ...emptyDraft, revision: 1 });
  assert.equal(s.store.getState().draft.revision, 1);
  draftState(s, emptyDraft, request.message_id);
  assert.equal(s.store.getState().draft.revision, 1);
  assert.equal(s.store.getState().busy, false);
});

test("draft blocks competing edits, imports and late preview resurrection", async () => {
  const s = await drafting();
  const count = s.calls.filter(call => typeof call === "object").length;
  s.store.getState().submitPrompt("change part");
  s.store.getState().editParameter("part", "feat_draft", "width", 150);
  s.store.getState().undoSession();
  await s.store.getState().onGeometry({ revision: 0, source: "local", glb: new ArrayBuffer(2) });
  assert.equal(s.calls.filter(call => typeof call === "object").length, count);
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().model, null);
  s.store.getState().actOnDraft("discard");
  const request = s.calls.at(-1);
  s.store.getState().onFrame({ type: "sketch.draft_closed", session_id: "ses_test", draft_id: "draft_test", message_id: "obsolete" });
  assert.ok(s.store.getState().draft);
  s.store.getState().onFrame({ type: "sketch.draft_closed", session_id: "ses_test", draft_id: "draft_test", message_id: request.message_id });
  await s.store.getState().loadPreview({ preview_id: "late", base_revision: 0, draft_id: "draft_test", draft_revision: 0, message_id: request.message_id, empty: true });
  draftState(s, emptyDraft, request.message_id);
  assert.equal(s.store.getState().draft, null);
  assert.equal(s.store.getState().preview, null);
});

test("draft preview cancel retains draft and disconnect invalidates pending downloads", async () => {
  const s = await drafting();
  s.store.getState().actOnDraft("finish");
  await s.store.getState().loadPreview({ preview_id: "review", base_revision: 0, draft_id: "draft_test", draft_revision: 0,
    message_id: s.store.getState().draftRequest, empty: true });
  s.store.getState().decidePreview("cancel");
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "review", message_id: s.store.getState().draftRequest });
  draftState(s);
  assert.equal(s.store.getState().preview, null);
  assert.equal(s.store.getState().draft.id, "draft_test");
  const gate = deferred();
  const t = await drafting({ fetch: () => gate.promise });
  t.store.getState().actOnDraft("finish");
  const loading = t.store.getState().loadPreview({ preview_id: "pending", base_revision: 0, draft_id: "draft_test", draft_revision: 0,
    message_id: t.store.getState().draftRequest, glb_url: "/preview" });
  t.connection("closed"); t.connection("open");
  gate.resolve({ ok: true, arrayBuffer: async () => new ArrayBuffer(2) });
  await loading;
  assert.equal(t.store.getState().draft, null);
  assert.equal(t.store.getState().preview, null);
  assert.equal(t.store.getState().model, null);
});

test("malformed draft input reports an error and allows correction without losing draft", async () => {
  const s = await drafting();
  s.store.getState().updateDraft([{ op: "set_extrusion", amount: 1e9 }]);
  s.store.getState().onFrame({ type: "error", code: "BAD_MESSAGE", message: "Outside supported limits" });
  assert.equal(s.store.getState().busy, false);
  assert.equal(s.store.getState().draftError, "Outside supported limits");
  assert.equal(s.store.getState().draft.id, "draft_test");
  s.store.getState().updateDraft([{ op: "set_extrusion", amount: 8 }]);
  draftState(s, { ...emptyDraft, revision: 1, extrusion_amount: 8 });
  assert.equal(s.store.getState().draft.extrusion_amount, 8);
  assert.equal(s.store.getState().draftError, null);
});

const surfaceResult = { status: "resolved", face: { point: [20, 20, 40], normal: [0, 0, 1], center: [0, 0, 40], area_mm2: 100 } };

test("sketch selection follows server IDs, survives review and clears on deletion or reconnect", async () => {
  const s = await drafting();
  const outer = { id: "ent_outer", kind: "circle", x: 0, y: 0, diameter: 100 };
  const hole = { id: "ent_server_hole", kind: "circle", x: 0, y: 0, diameter: 20, operation: "subtract" };
  s.store.getState().updateDraft([{ op: "add_entity", entity: { kind: "circle", diameter: 100 } }]);
  draftState(s, { ...emptyDraft, revision: 1, definition: { entities: [outer], constraints: [] } });
  assert.equal(s.store.getState().draftEntityId, outer.id);
  s.store.getState().updateDraft([{ op: "add_entity", entity: { kind: "circle", operation: "subtract", diameter: 20 } }]);
  const second = { ...emptyDraft, revision: 2, definition: { entities: [outer, hole], constraints: [] } };
  draftState(s, second);
  assert.equal(s.store.getState().draftEntityId, hole.id);
  s.store.getState().selectDraftEntity("ent_missing");
  assert.equal(s.store.getState().draftEntityId, hole.id);
  s.store.getState().selectDraftEntity(outer.id, "seed-x");
  assert.equal(s.store.getState().draftFocus.field, "seed-x");
  const focus = s.store.getState().draftFocus;
  s.store.getState().selectDraftEntity(outer.id, "seed-x");
  assert.notEqual(s.store.getState().draftFocus.request, focus.request);
  s.store.getState().actOnDraft("finish");
  await s.store.getState().loadPreview({ preview_id: "draft_review", base_revision: 0, draft_id: "draft_test", draft_revision: 2,
    message_id: s.store.getState().draftRequest, empty: true });
  s.store.getState().selectDraftEntity(hole.id);
  assert.equal(s.store.getState().draftEntityId, outer.id);
  s.store.getState().decidePreview("cancel");
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "draft_review" });
  draftState(s, second);
  assert.equal(s.store.getState().draftEntityId, outer.id);
  s.store.getState().selectDraftEntity(hole.id);
  s.store.getState().updateDraft([{ op: "remove_entity", entity_id: hole.id }]);
  draftState(s, { ...emptyDraft, revision: 3, definition: { entities: [outer], constraints: [] } });
  assert.equal(s.store.getState().draftEntityId, outer.id);
  assert.equal(s.store.getState().draftFocus, null);
  s.connection("closed");
  assert.equal(s.store.getState().draftEntityId, null);
});
const surfaceResponse = result => ({ ok: true, json: async () => ({ session_id: "ses_test", revision: 4, result }) });
function surfaceReady(s) {
  s.ready(4);
  s.store.getState().connect();
  s.connection("open");
  s.store.setState({ model: { revision: 4, source: "server" }, ledgers: { part: { surface_references: {
    ref_top: { feature_id: "feat_plate", component_path: [], source_ledger_id: "part" },
  } } } });
}

test("saved surface uses a fresh check and forwards identity in both prompt paths", async () => {
  const requests = [];
  const s = await setup({}, { fetch: async (url, init) => { requests.push(JSON.parse(init.body)); return surfaceResponse(surfaceResult); } });
  surfaceReady(s);
  await s.store.getState().checkSurface("part", "ref_top");
  assert.equal(s.store.getState().selections.length, 0);
  await s.store.getState().checkSurface("part", "ref_top", true);
  assert.equal(requests.length, 2);
  assert.equal(requests[1].base_revision, 4);
  for (const action of ["submitPrompt", "submitComposer"]) {
    s.store.setState({ busy: false });
    s.store.getState()[action]("make it thicker");
    const target = s.prompts.at(-1).targets[0];
    assert.equal(target.saved_reference.reference_id, "ref_top");
    assert.equal(target.saved_reference.ledger_id, "part");
    assert.equal(target.point[2], 40);
  }
});

test("late surface checks cannot cross revisions, sessions, local previews or reconnects", async () => {
  for (const invalidate of [
    s => s.store.getState().onFrame({ type: "ledger.updated", revision: 5, store: {}, can_undo: true }),
    s => s.ready(4),
    s => s.store.getState().onGeometry({ revision: 4, glb: new ArrayBuffer(3), source: "local" }),
    s => { s.connection("closed"); s.connection("open"); },
  ]) {
    const gate = deferred();
    const s = await setup({}, { fetch: () => gate.promise });
    surfaceReady(s);
    const pending = s.store.getState().checkSurface("part", "ref_top", true);
    await invalidate(s);
    gate.resolve(surfaceResponse(surfaceResult));
    await pending;
    assert.equal(s.store.getState().selections.length, 0);
    assert.equal(Object.keys(s.store.getState().surfaceChecks).length, 0);
    assert.equal(s.store.getState().surfaceChecking, null);
  }
});

test("surface checks cannot replace a newer user selection and unavailable surfaces cannot be selected", async () => {
  const gate = deferred();
  const s = await setup({}, { fetch: () => gate.promise });
  surfaceReady(s);
  const pending = s.store.getState().checkSurface("part", "ref_top", true);
  s.store.getState().select({ mode: "face", faceHash: 8 });
  gate.resolve(surfaceResponse(surfaceResult));
  await pending;
  assert.equal(s.store.getState().selections[0].faceHash, 8);
  for (const status of ["missing", "ambiguous", "unsupported"]) {
    const t = await setup({}, { fetch: async () => surfaceResponse({ status, message: status }) });
    surfaceReady(t);
    await t.store.getState().checkSurface("part", "ref_top", true);
    assert.equal(t.store.getState().selections.length, 0);
    assert.equal(t.store.getState().surfaceChecks["part:ref_top"].status, status);
  }
});

test("HTTP check failures are visible and stale models cannot become edit targets", async () => {
  let requests = 0;
  const s = await setup({}, { fetch: async () => { requests++; return { ok: false, json: async () => ({ detail: "Design changed" }) }; } });
  surfaceReady(s);
  s.store.setState({ model: { revision: 3 } });
  await s.store.getState().checkSurface("part", "ref_top", true);
  assert.equal(requests, 0);
  await s.store.getState().checkSurface("part", "ref_top");
  assert.equal(s.store.getState().surfaceChecks["part:ref_top"].message, "Design changed");
  assert.equal(s.store.getState().surfaceChecking, null);
});

const previewFrame = { type: "design.preview", message_id: "msg_preview", preview_id: "candidate_a", base_revision: 4,
  summary: "Height 40 mm", prompt: "Make this plate 40 mm thick", changes: [], checks: [], assumptions: [],
  glb_url: "/preview.glb", step_url: null, empty: false };

test("saved engine intent updates only with the accepted preview revision", async () => {
  const s = await setup({}, { fetch: async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(4) }) });
  surfaceReady(s);
  const state = s.store.getState;
  const original = state().ledgers.part;
  const engine_recipe = { version: 1, dimensions: { piston_diameter: 40, stroke: 24,
    piston_origin: "default", stroke_origin: "default" }, bindings: {} };
  s.store.setState({ ledgers: { part: { ...original, engine_recipe } } });
  const update = { ...engine_recipe, dimensions: { ...engine_recipe.dimensions, stroke: 30, stroke_origin: "user" } };
  await state().loadPreview({ ...previewFrame, summary: "Change engine stroke from 24 to 30 mm.",
    changes: [{ ledger_id: "part", path: "/engine_recipe/dimensions/stroke", before: 24, after: 30 }] });
  assert.equal(state().ledgers.part.engine_recipe.dimensions.stroke, 24);
  state().decidePreview("apply");
  assert.equal(s.calls.at(-1).preview_id, "candidate_a");
  state().onFrame({ type: "ledger.updated", revision: 5, can_undo: true,
    store: { part: { ...original, revision: 5, engine_recipe: update } } });
  assert.equal(state().ledgers.part.engine_recipe.dimensions.stroke, 30);
});

test("preview is separate from accepted state, blocks edits and applies exact identity", async () => {
  const s = await setup({}, { fetch: async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(4) }) });
  surfaceReady(s);
  const accepted = s.store.getState().ledgers;
  await s.store.getState().loadPreview(previewFrame);
  assert.equal(s.store.getState().sessionRevision, 4);
  assert.equal(s.store.getState().ledgers, accepted);
  assert.equal(s.store.getState().model.source, "preview");
  s.store.getState().submitComposer("another edit");
  s.store.getState().editParameter("part", "feat_plate", "height", 50);
  s.store.getState().select({ mode: "face", faceHash: 1 });
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().selections.length, 0);
  assert.equal(s.calls.some(call => call.type === "design.parameter"), false);
  s.store.getState().decidePreview("apply");
  const frame = s.calls.find(call => call.type === "design.preview_decision");
  assert.equal(frame.preview_id, "candidate_a");
  assert.equal(frame.base_revision, 4);
  s.store.getState().onFrame({ type: "ledger.updated", revision: 5, store: accepted, can_undo: true });
  await s.store.getState().onGeometry({ revision: 5, glb: new ArrayBuffer(4) });
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "candidate_a" });
  assert.equal(s.store.getState().preview, null);
  assert.equal(s.store.getState().model.source, "server");
});

test("late preview downloads cannot survive cancellation, revision changes or reconnection", async () => {
  for (const invalidate of [
    s => s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "candidate_a" }),
    s => s.store.getState().onFrame({ type: "ledger.updated", revision: 5, store: {}, can_undo: true }),
    s => { s.connection("closed"); s.connection("open"); s.ready(4); },
  ]) {
    const gate = deferred();
    const s = await setup({}, { fetch: () => gate.promise });
    surfaceReady(s);
    const task = s.store.getState().loadPreview(previewFrame);
    invalidate(s);
    gate.resolve({ ok: true, arrayBuffer: async () => new ArrayBuffer(4) });
    await task;
    assert.notEqual(s.store.getState().model?.source, "preview");
    assert.equal(s.events.filter(event => event.name === "cadenza:glb").length, 0);
  }
});

test("failed preview loads block Apply but allow Cancel and revision of the original request", async () => {
  const s = await setup({}, { fetch: async () => ({ ok: false }) });
  surfaceReady(s);
  await s.store.getState().loadPreview(previewFrame);
  assert.ok(s.store.getState().previewError);
  s.store.getState().decidePreview("apply");
  assert.equal(s.calls.some(call => call.type === "design.preview_decision"), false);
  s.store.getState().decidePreview("cancel", true);
  assert.equal(s.calls.find(call => call.type === "design.preview_decision").action, "cancel");
  assert.equal(s.events.find(event => event.name === "cadenza:revise").detail, previewFrame.prompt);
});

test("numeric changes send typed commands without a prompt and reject invalid values", async () => {
  const s = await setup();
  surfaceReady(s);
  for (const value of [-1, 0, NaN, Infinity]) s.store.getState().editParameter("part", "feat_plate", "height", value);
  assert.equal(s.calls.some(call => call.type === "design.parameter"), false);
  s.store.getState().editParameter("part", "feat_plate", "height", 40);
  const frame = s.calls.find(call => call.type === "design.parameter");
  assert.equal(frame.value, 40);
  assert.equal(frame.base_revision, 4);
  assert.equal(s.prompts.length, 0);
});

test("named parameter commands send accepted revision without AI and guard derived or busy edits", async () => {
  const s = await setup();
  surfaceReady(s);
  const initialCalls = s.calls.length; // Read-only capability discovery is not an edit.
  s.store.setState({ ledgers: { part: { relationships: { parameters: {
    margin: { value: 15, expression: null, unit: "mm" },
    derived: { value: null, expression: "margin / 2", unit: "mm" },
  } } } } });
  const edit = (name = "margin", value = 20) => s.store.getState().editNamedParameter("part", name, value);
  edit("derived"); edit("missing"); edit("margin", Infinity); edit("margin", 1e10);
  assert.equal(s.calls.length, initialCalls);
  for (const blocked of [{ busy: true }, { preview: previewFrame }, { connection: "closed" }, { model: { source: "local" } }]) {
    const original = s.store.getState();
    s.store.setState(blocked); edit(); s.store.setState(original);
  }
  assert.equal(s.calls.length, initialCalls);
  edit();
  const frame = s.calls.at(-1);
  assert.equal(frame.type, "design.named_parameter");
  assert.equal(frame.parameter, "margin");
  assert.equal(frame.value, 20);
  assert.equal(frame.base_revision, 4);
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().busy, true);
});

test("sketch dimensions send a typed revision-bound command without AI", async () => {
  const s = await setup();
  surfaceReady(s);
  const initialCalls = s.calls.length;
  const edit = value => s.store.getState().editSketchDimension("part", "feat_profile", "con_x", value);
  edit(NaN); edit(1e7);
  assert.equal(s.calls.length, initialCalls);
  for (const blocked of [{ busy: true }, { preview: previewFrame }, { connection: "closed" }, { model: { source: "local" } }]) {
    const original = s.store.getState();
    s.store.setState(blocked); edit(20); s.store.setState(original);
  }
  assert.equal(s.calls.length, initialCalls);
  edit(-10);
  assert.equal(s.calls.at(-1).type, "design.sketch_dimension");
  assert.equal(s.calls.at(-1).constraint_id, "con_x");
  assert.equal(s.calls.at(-1).value, -10);
  assert.equal(s.calls.at(-1).base_revision, 4);
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().busy, true);
});

test("Revise restores drawing attachments and selection scope on accepted geometry replay", async () => {
  const s = await setup({}, { fetch: async () => ({ ok: true, arrayBuffer: async () => new ArrayBuffer(4) }) });
  surfaceReady(s);
  s.store.setState({ attachments: [{ media_type: "image/png", data: "drawing", previewUrl: "blob:drawing" }],
    selections: [{ mode: "face", faceHash: 123, point: [20, 20, 20], normal: [0, 0, 1] }], activeLedgerIds: ["part"] });
  s.store.getState().submitComposer("Change this using the drawing");
  await s.store.getState().loadPreview(previewFrame);
  s.store.getState().decidePreview("cancel", true);
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "candidate_a" });
  await s.store.getState().onGeometry({ revision: 4, glb: new ArrayBuffer(4) });
  s.store.getState().submitComposer("Use the other dimension in the drawing");
  const revised = s.prompts.at(-1);
  assert.equal(revised.images[0].data, "drawing");
  assert.equal(revised.targets[0].point[2], 20);
  assert.equal(revised.activeLedgerIds[0], "part");
  assert.equal(revised.baseRevision, 4);
});

test("redo uses accepted revision and saved status survives incoming edits", async () => {
  const s = await setup();
  s.ready(4);
  s.store.setState({ canRedo: true, savedRevision: 4 });
  s.store.getState().redoSession();
  const frame = s.calls.find(call => call.type === "session.redo");
  assert.equal(frame.base_revision, 4);
  assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "ledger.updated", revision: 5, store: {}, can_undo: true, can_redo: false });
  assert.equal(s.store.getState().canRedo, false);
  assert.equal(s.store.getState().savedRevision, 4);
  assert.equal(s.store.getState().sessionRevision, 5);
});

test("server revision is independent of a displayed local preview", async () => {
  const s = await setup();
  s.ready(4);
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(3), source: "local" });
  s.store.getState().submitComposer("edit preview");
  assert.equal(s.prompts.length, 0);
  assert.equal(s.store.getState().sessionRevision, 4);
  s.ready(4);
  s.store.getState().submitComposer("add a hole");
  assert.equal(s.prompts[0].baseRevision, 4);
});

test("reset during STEP import suppresses stale selection meshes and clears worker", async () => {
  const gate = deferred(), started = deferred();
  const s = await setup({ loadStep: async () => { started.resolve(); return gate.promise; } });
  s.ready(1);
  s.store.setState({ kernel: { state: "ready" } });
  const loading = s.store.getState().onGeometry({ revision: 1, glb: new ArrayBuffer(3), step: new ArrayBuffer(3) });
  await started.promise;
  s.ready(0);
  gate.resolve({ volume: 99 });
  await loading;
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(s.store.getState().model, null);
  assert.equal(s.events.some(e => e.name === "cadenza:pickmesh"), false);
  assert.ok(s.calls.filter(c => c === "clear").length >= 2);
});

test("overlapping builds publish only the latest worker result", async () => {
  const gate = deferred(), started = deferred();
  let loads = 0;
  const s = await setup({ loadStep: async () => { if (++loads === 1) { started.resolve(); await gate.promise; } return { volume: loads }; } });
  s.ready(1); s.store.setState({ kernel: { state: "ready" } });
  const first = s.store.getState().onGeometry({ revision: 1, glb: new ArrayBuffer(3), step: new ArrayBuffer(3) });
  await started.promise;
  s.store.getState().onFrame({ type: "ledger.updated", revision: 2, store: { part: { revision: 2 } }, can_undo: true });
  const second = s.store.getState().onGeometry({ revision: 2, glb: new ArrayBuffer(3), step: new ArrayBuffer(3) });
  gate.resolve();
  await Promise.all([first, second]);
  assert.equal(s.store.getState().model.revision, 2);
  const meshes = s.events.filter(e => e.name === "cadenza:pickmesh");
  assert.equal(meshes.length, 1);
  assert.equal(meshes[0].detail.generation, s.store.getState().geometryGeneration);
});

test("selected sketch identity reaches prompts and ambiguous surfaces cannot submit", async () => {
  const s = await setup(); s.ready(2);
  await s.store.getState().onGeometry({ revision: 2, glb: new ArrayBuffer(3) });
  const identity = { version: 1, ledger_id: "part", source_ledger_id: "part", source_part_id: null,
    component_path: [], feature_id: "feat_extrusion", feature_kind: "extrude", operation: "add",
    profile_id: "feat_profile", entity_id: "ent_bore", role: "bore" };
  const selection = { mode: "face", faceHash: 1, point: [10, 0, 4], normal: [-1, 0, 0], screen: { x: 0, y: 0 }, surface_reference: identity };
  s.store.getState().select(selection);
  s.store.getState().submitComposer("Enlarge this opening");
  assert.deepEqual(s.prompts[0].targets[0].surface_reference, identity);
  s.store.setState({ busy: false });
  s.store.getState().select(selection);
  s.store.getState().submitPrompt("Enlarge this opening");
  assert.deepEqual(s.prompts[1].targets[0].surface_reference, identity);
  s.store.setState({ busy: false });
  s.store.getState().select({ ...selection, surface_reference: undefined, selection_error: "Ambiguous surface" });
  s.store.getState().submitComposer("Change it");
  s.store.getState().submitPrompt("Change it");
  assert.equal(s.prompts.length, 2);
});

test("empty undo clears visual state while retaining its accepted revision", async () => {
  const s = await setup(); s.ready(2);
  await s.store.getState().onGeometry({ revision: 2, glb: new ArrayBuffer(3) });
  s.store.getState().onFrame({ type: "ledger.updated", revision: 3, store: { part: { revision: 3 } }, can_undo: false });
  s.store.getState().onFrame({ type: "geometry.ready", revision: 3, empty: true, blobs: [] });
  assert.equal(s.store.getState().model, null);
  assert.equal(s.store.getState().sessionRevision, 3);
  assert.equal(s.store.getState().busy, false);
});


async function assemblySetup(version = 2) {
  const s = await partSetup();
  s.store.setState({ assemblyVersion: version });
  s.store.getState().discoverAssembly();
  const cap = { type: "design.assembly.capabilities", message_id: s.store.getState().assemblyDiscovery,
    session_id: "ses_test", revision: 0, ledger_id: "root", version, owner_path: [], max_subassemblies: 8, max_initial_children: 16, can_initialize: true, can_edit: false,
    reason: null, max_operations: 16, max_components: 32, max_leaves: 128, max_depth: 8,
    operations: ["initialize_assembly", "add_instance", "duplicate_instance", "set_instance_placement", "rename_instance", "remove_instance", "add_rigid_joint", "remove_joint", "create_subassembly", ...(version >= 3 ? ["add_planar_attachment"] : []), ...(version === 4 ? ["make_independent"] : [])] };
  return { ...s, cap };
}
const assemblyOps = [{ op: "initialize_assembly", name: "Fixture" }, { op: "add_instance", name: "Plate", source_ledger_id: "part",
  placement: { origin: [0,0,0], rotation_deg: [0,0,0] } }];

async function assemblyPromptSetup() {
  const s = await assemblySetup(); s.store.getState().onFrame(s.cap);
  const response = { type: "design.assembly.prompt.capabilities", message_id: s.store.getState().assemblyPromptDiscovery,
    session_id: "ses_test", revision: 0, ledger_id: "root", owner_path: [], version: 1,
    max_operations: 16, target_modes: ["definition", "instance", "attachment"], available: true, vision_available: true, reason: null };
  return { ...s, response };
}

test("assembly AI requires both discoveries and correlates every context field", async () => {
  const s = await assemblyPromptSetup();
  s.store.getState().startAssemblyPrompt({ kind: "definition" });
  assert.equal(s.store.getState().assemblyPromptTarget, null);
  for (const change of [{ session_id: "old" }, { revision: 2 }, { ledger_id: "part" }, { owner_path: ["comp_old"] }, { message_id: "old" }]) {
    s.store.getState().onFrame({ ...s.response, ...change }); assert.equal(s.store.getState().assemblyPromptCapabilities, null);
  }
  s.store.getState().onFrame(s.response); s.store.getState().startAssemblyPrompt({ kind: "definition" });
  const before = structuredClone(s.store.getState().ledgers);
  s.store.setState({ selections: [{ point: [1,2,3] }], attachments: [{ media_type: "image/png", data: "AAAA", name: "drawing", previewUrl: "thumb" }] });
  s.store.getState().submitComposer("Add the accepted plate at X=20 mm");
  const sent = s.calls.findLast(f => f.type === "design.assembly.prompt");
  assert.equal(sent.ledger_id, "root"); assert.deepEqual(structuredClone(sent.owner_path), []); assert.equal(sent.base_revision, 0);
  assert.deepEqual(sent.target, { kind: "definition" }); assert.equal(sent.images.length, 1); assert.equal(sent.targets, undefined);
  assert.equal(s.prompts.length, 0); assert.deepEqual(s.store.getState().ledgers, before);
  assert.deepEqual(s.store.getState().previewInput.assemblyPromptTarget.target, { kind: "definition" });
});

test("assembly target invalidation never falls through to legacy composer", async () => {
  for (const cause of ["revision", "disconnect", "local", "source"]) {
    const s = await assemblyPromptSetup(); s.store.getState().onFrame(s.response);
    s.store.getState().startAssemblyPrompt({ kind: "definition" });
    if (cause === "revision") s.store.getState().onFrame({ type: "ledger.updated", revision: 1, store: s.store.getState().ledgers, can_undo: true });
    if (cause === "disconnect") s.connection("closed");
    if (cause === "local") await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(3), source: "local" });
    if (cause === "source") s.store.getState().selectSource("part");
    assert.equal(s.store.getState().assemblyPromptTarget, null);
    assert.equal(s.store.getState().assemblyPromptBlocked, true);
    s.store.getState().submitComposer("Retained assembly text");
    assert.equal(s.prompts.length, 0); assert.equal(s.calls.filter(f => f.type === "design.assembly.prompt").length, 0);
  }
});

test("assembly discovery errors and late mutation frames cannot release another busy request", async () => {
  const s = await assemblyPromptSetup(); s.store.setState({ busy: true });
  s.store.getState().onFrame({ type: "error", message_id: s.response.message_id, code: "BAD_MESSAGE", message: "unsupported" });
  assert.equal(s.store.getState().busy, true); assert.equal(s.store.getState().assemblyPromptCapabilities, null);
  s.store.getState().onFrame({ type: "error", message_id: s.response.message_id, code: "BAD_MESSAGE", message: "late" });
  assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "agent.status", message_id: "e3_old", phase: "done" });
  assert.equal(s.store.getState().busy, true);
});

test("assembly instance selection remains pinned and unauthorized detach targets cannot be selected", async () => {
  const s = await assemblyPromptSetup(); s.store.getState().onFrame(s.response);
  s.store.setState({ ledgers: { ...s.store.getState().ledgers, root: { project_id: "root", features: [], assembly: {
    components: [{ id: "comp_a", sub_assembly_id: "part" }, { id: "comp_b", sub_assembly_id: "part" }], joints: [], parts: [] } } } });
  s.store.getState().startAssemblyPrompt({ kind: "instance", component_id: "comp_a", detach_joint_ids: ["joint_other"] });
  assert.equal(s.store.getState().assemblyPromptTarget, null);
  s.store.getState().startAssemblyPrompt({ kind: "instance", component_id: "comp_a", detach_joint_ids: [] });
  s.store.getState().selectAssembly("comp_b");
  s.store.getState().submitComposer("Rename this instance");
  assert.equal(s.calls.findLast(f => f.type === "design.assembly.prompt").target.component_id, "comp_a");
});

test("assembly image-only requests and unavailable vision do not send", async () => {
  const s = await assemblyPromptSetup(); s.store.getState().onFrame({ ...s.response, vision_available: false });
  s.store.getState().startAssemblyPrompt({ kind: "definition" });
  s.store.setState({ attachments: [{ media_type: "image/png", data: "AAAA" }] });
  assert.equal(s.store.getState().submitAssemblyPrompt(" "), false);
  assert.equal(s.store.getState().submitAssemblyPrompt("Add this part"), false);
  assert.equal(s.calls.filter(f => f.type === "design.assembly.prompt").length, 0);
});

test("assembly Revise restores pinned context and images and blocks competing geometry", async () => {
  const s = await assemblyPromptSetup(); s.store.getState().onFrame(s.response);
  s.store.getState().startAssemblyPrompt({ kind: "definition" });
  const images = [{ media_type: "image/png", data: "AAAA", previewUrl: "thumbnail" }];
  s.store.setState({ attachments: images });
  s.store.getState().submitAssemblyPrompt("Add support");
  const context = s.store.getState().assemblyPromptTarget;
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(2), source: "server" });
  assert.equal(s.store.getState().busy, true); assert.equal(s.store.getState().model, null);
  s.store.setState({ busy: false, preview: { preview_id: "e3preview", base_revision: 0, prompt: "Add support" } });
  s.store.getState().decidePreview("cancel", true);
  assert.equal(s.store.getState().reviseInput.assemblyPromptTarget, context);
  s.store.getState().onFrame({ type: "design.preview_closed", preview_id: "e3preview" });
  await s.store.getState().onGeometry({ revision: 0, glb: new ArrayBuffer(2), source: "server" });
  assert.equal(s.store.getState().assemblyPromptTarget, context); assert.equal(s.store.getState().attachments, images);
  assert.equal(s.events.findLast(e => e.name === "cadenza:revise").detail, "Add support");
  s.store.getState().submitComposer("Add support farther away");
  assert.equal(s.calls.findLast(f => f.type === "design.assembly.prompt").images.length, 1);
  assert.equal(s.prompts.length, 0);
});

test("assembly submission rechecks lifecycle guards and provider context", async () => {
  const s = await assemblyPromptSetup(); s.store.getState().onFrame(s.response);
  s.store.getState().startAssemblyPrompt({ kind: "definition" });
  const baseline = s.store.getState();
  for (const guard of [{ busy: true }, { draft: emptyDraft }, { draftStarting: true }, { preview: {} },
    { connection: "closed" }, { sourceLoading: true }, { sourceRequest: {} }, { selectedSourceId: "part" },
    { model: { source: "local" } }, { assemblyPromptCapabilities: null }, { assemblyCapabilities: null },
    { sessionId: "other" }, { sessionRevision: 2 }, { assemblyOwnerPath: ["comp_other"] }, { assemblyOwnerId: "other" }]) {
    s.store.setState(guard); assert.equal(s.store.getState().submitAssemblyPrompt("Add support"), false);
    s.store.setState(baseline);
  }
  assert.equal(s.store.getState().submitAssemblyPrompt("x".repeat(4001)), false);
  assert.equal(s.calls.filter(f => f.type === "design.assembly.prompt").length, 0);
});

test("late accepted-geometry or preview-close frames cannot release an assembly prompt", async () => {
  for (const frame of [{ type: "geometry.ready", revision: 0, empty: true, blobs: [] },
    { type: "design.preview_closed", preview_id: "old" }, { type: "geometry.failed", code: "GEOMETRY_KERNEL_FAILURE", message: "old" },
    { type: "agent.status", phase: "done" }]) {
    const s = await assemblyPromptSetup(); s.store.getState().onFrame(s.response);
    s.store.getState().startAssemblyPrompt({ kind: "definition" }); s.store.getState().submitAssemblyPrompt("Add support");
    s.store.getState().onFrame(frame); assert.equal(s.store.getState().busy, true, frame.type);
    assert.ok(s.store.getState().assemblyPromptRequest, frame.type);
  }
});

test("assembly discovery is session/revision/owner correlated and old-server safe", async () => {
  const s = await assemblySetup();
  for (const change of [{ session_id: "old" }, { revision: 9 }, { ledger_id: "part" }, { message_id: "old" }]) {
    s.store.getState().onFrame({ ...s.cap, ...change }); assert.equal(s.store.getState().assemblyCapabilities, null);
  }
  s.store.getState().onFrame(s.cap); assert.ok(s.store.getState().assemblyCapabilities);
  s.store.getState().discoverAssembly(); s.store.setState({ busy: true });
  s.store.getState().onFrame({ type: "error", code: "BAD_MESSAGE", message: "unsupported",
    detail: "Input tag 'design.assembly.capabilities' not recognized" });
  assert.equal(s.store.getState().assemblyCapabilities, null); assert.equal(s.store.getState().busy, true);
});

test("assembly commands send explicit primary and revision without changing ledgers", async () => {
  const s = await assemblySetup(); s.store.getState().onFrame(s.cap);
  const before = s.store.getState().ledgers;
  s.store.getState().previewAssembly(assemblyOps);
  const frame = s.calls.find(c => c.type === "design.assembly.command");
  assert.deepEqual(frame.operations, assemblyOps); assert.equal(frame.ledger_id, "root");
  assert.equal(frame.scope, "assembly_definition"); assert.equal(frame.base_revision, 0);
  assert.equal(s.store.getState().ledgers, before); assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "error", message_id: "asm_old", code: "BAD_MESSAGE", message: "old" });
  assert.equal(s.store.getState().busy, true);
  s.store.getState().onFrame({ type: "error", message_id: frame.message_id, code: "BAD_MESSAGE", message: "Rejected overlap" });
  assert.equal(s.store.getState().busy, false); assert.equal(s.store.getState().assemblyRequest, null);
  assert.equal(s.store.getState().ledgers, before);
});

test("assembly mutations and selection respect every unavailable state", async () => {
  for (const guard of [{ busy: true }, { preview: {} }, { draft: {} }, { draftStarting: true }, { sourceLoading: true },
    { selectedSourceId: "part" }, { sourceRequest: {id:"view",ledgerId:"part"} }, { connection: "closed" },
    { model: { source: "local" } }, { assemblyCapabilities: null }]) {
    const s = await assemblySetup(); s.store.getState().onFrame(s.cap); s.store.setState(guard);
    s.store.getState().previewAssembly(assemblyOps);
    assert.equal(s.calls.filter(c => c.type === "design.assembly.command").length, 0, JSON.stringify(guard));
  }
});

test("existing assembly edits wait for the accepted project display", async () => {
  const s = await assemblySetup();
  s.store.getState().onFrame({ ...s.cap, can_initialize: false, can_edit: true });
  const operations = [{ op: "rename_instance", component_id: "comp_a", name: "Renamed" }];
  for (const model of [null, { source: "source" }, { source: "preview" }]) {
    s.store.setState({ model }); s.store.getState().previewAssembly(operations);
    assert.equal(s.calls.filter(c => c.type === "design.assembly.command").length, 0);
  }
  s.store.setState({ model: { source: "server" } }); s.store.getState().previewAssembly(operations);
  assert.equal(s.calls.filter(c => c.type === "design.assembly.command").length, 1);
});

test("assembly selections retain full occurrence paths and clear on source/revision/session/disconnect", async () => {
  const s = await assemblySetup(); s.store.getState().onFrame(s.cap);
  s.store.getState().selectAssembly("comp_outer/comp_inner");
  assert.equal(s.store.getState().assemblySelection, "comp_outer/comp_inner");
  s.store.getState().selectSource("part"); assert.equal(s.store.getState().assemblySelection, null);
  s.store.setState({ assemblySelection: "comp_a", selectedSourceId: null });
  s.store.getState().onFrame({ type:"ledger.updated", revision:1, can_undo:true, store:s.store.getState().ledgers });
  assert.equal(s.store.getState().assemblySelection,null); assert.equal(s.store.getState().assemblyCapabilities,null);
  s.store.setState({assemblySelection:"comp_b"}); s.connection("closed");
  assert.equal(s.store.getState().assemblySelection,null); assert.equal(s.store.getState().assemblyRequest,null);
  s.connection("open"); s.store.setState({assemblySelection:"comp_c"}); s.ready();
  assert.equal(s.store.getState().assemblySelection,null);
});


test("E2 owner context requires an exact accepted path and survives only matching revisions", async () => {
  const s = await assemblySetup(); s.store.getState().onFrame(s.cap);
  const component = (id, source) => ({ id, sub_assembly_id: source });
  const ledgers = { root: { project_id: "root", features: [], assembly: { components: [component("comp_a","inner"),component("comp_b","inner")] } },
    inner: { project_id: "inner", features: [], assembly: { components: [component("comp_child","part")] } }, part: commandLedger };
  s.store.setState({ ledgers, model: { source: "server" } });
  s.store.getState().editAssemblyOwner("inner", []); assert.equal(s.store.getState().assemblyOwnerId,"root");
  s.store.getState().editAssemblyOwner("inner", ["comp_a"]);
  assert.equal(s.store.getState().assemblyOwnerId,"inner");
  const request=s.calls.at(-1); assert.equal(request.version,2); assert.deepEqual(Array.from(request.owner_path),["comp_a"]);
  const cap={...s.cap,message_id:request.message_id,ledger_id:"inner",owner_path:["comp_a"],can_initialize:false,can_edit:true};
  s.store.getState().onFrame({...cap,owner_path:["comp_b"]}); assert.equal(s.store.getState().assemblyCapabilities,null);
  s.store.getState().onFrame(cap); assert.ok(s.store.getState().assemblyCapabilities);
  s.store.getState().previewAssembly([{op:"rename_instance",component_id:"comp_child",name:"New"}]);
  const mutation=s.calls.at(-1); assert.equal(mutation.ledger_id,"inner"); assert.deepEqual(Array.from(mutation.owner_path),["comp_a"]);
  s.store.getState().onFrame({type:"ledger.updated",message_id:mutation.message_id,revision:1,store:ledgers,can_undo:true});
  assert.equal(s.store.getState().assemblyOwnerId,"inner"); assert.equal(s.store.getState().assemblySelection,null);
  const changed={...ledgers,root:{...ledgers.root,assembly:{components:[component("comp_b","inner")]}}};
  s.store.getState().onFrame({type:"ledger.updated",message_id:"refresh",revision:2,store:changed,can_undo:true});
  assert.equal(s.store.getState().assemblyOwnerId,"root"); assert.deepEqual(Array.from(s.store.getState().assemblyOwnerPath),[]);
});

test("E2 discovery falls back once to v1 primary without unlocking a mutation", async () => {
  const s=await assemblySetup(); s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",message_id:s.cap.message_id,code:"BAD_MESSAGE",message:"v2 unsupported"});
  const fallback=s.calls.at(-1); assert.equal(fallback.type,"design.assembly.capabilities"); assert.equal(fallback.version,undefined);
  assert.equal(s.store.getState().busy,true); assert.equal(s.store.getState().assemblyVersion,1);
  const {owner_path,max_subassemblies,max_initial_children,...cap}=s.cap;
  s.store.getState().onFrame({...cap,message_id:fallback.message_id,version:1,operations:cap.operations.slice(0,6)});
  assert.equal(s.store.getState().assemblyCapabilities.version,1);
  s.store.getState().discoverAssembly(); const last=s.calls.at(-1); const count=s.calls.length;
  s.store.getState().onFrame({type:"error",message_id:last.message_id,code:"BAD_MESSAGE",message:"unsupported"});
  assert.equal(s.calls.length,count); assert.equal(s.store.getState().assemblyCapabilities,null); assert.equal(s.store.getState().busy,true);
});

test("E2 nested discovery rejection cannot fall back or change busy", async () => {
  const s=await assemblySetup(); s.store.setState({assemblyOwnerPath:["comp_outer"],assemblyOwnerId:"nested",busy:true});
  const count=s.calls.length;
  s.store.getState().onFrame({type:"error",message_id:s.cap.message_id,code:"BAD_MESSAGE",message:"unsupported"});
  assert.equal(s.calls.length,count); assert.equal(s.store.getState().busy,true); assert.equal(s.store.getState().assemblyCapabilities,null);
});


test("E1 server field rejection identifies v2 discovery without confusing unrelated capabilities", async () => {
  const s=await assemblySetup(); s.store.setState({busy:true});
  const part=s.store.getState().partCapabilities;
  s.store.getState().onFrame({type:"error",code:"BAD_MESSAGE",message:"Could not parse that frame.",
    detail:"3 validation errors for tagged-union[...]\ndesign.assembly.capabilities.version\n  Extra inputs are not permitted\ndesign.assembly.capabilities.ledger_id\n  Extra inputs are not permitted"});
  assert.equal(s.store.getState().assemblyVersion,1);assert.equal(s.store.getState().busy,true);
  assert.equal(s.store.getState().partCapabilities,part);
  assert.equal(s.calls.at(-1).version,undefined);
});


test("presentation errors retain raw evidence and request identity without changing accepted state", async () => {
  const { store, ready } = await setup(); ready(3);
  const accepted = store.getState().ledgers;
  store.getState().onFrame({ type: "error", code: "LEDGER_INVALID", message: "Invalid proposal", detail: "features.3.radius missing", message_id: "review_error", recoverable: true });
  const error = store.getState().conversation.at(-1);
  assert.equal(error.text, "LEDGER_INVALID: Invalid proposal (features.3.radius missing)");
  assert.equal(error.error.code, "LEDGER_INVALID");
  assert.equal(error.error.requestId, "review_error");
  assert.equal(error.error.detail, "features.3.radius missing");
  store.getState().onFrame({ type: "geometry.failed", code: "GEOMETRY_KERNEL_FAILURE", message: "Kernel rejected cut", message_id: "review_geometry", current_revision: 3, feature_id: "feat_hole", detail: { native: "cut" } });
  const geometry = store.getState().conversation.at(-1);
  assert.equal(geometry.error.featureId, "feat_hole");
  assert.equal(geometry.error.detail.native, "cut");
  assert.equal(store.getState().sessionRevision, 3);
  assert.equal(store.getState().ledgers, accepted);
});


test("v3 face controls fall back to v2 without unlocking a mutation", async () => {
  const s = await assemblySetup(3); s.store.setState({ busy: true });
  s.store.getState().onFrame({ type: "error", message_id: s.cap.message_id, code: "BAD_MESSAGE", message: "Unsupported v3" });
  assert.equal(s.store.getState().assemblyVersion, 2);
  assert.equal(s.store.getState().busy, true);
  const request = s.calls.at(-1); assert.equal(request.version, 2);
  s.store.getState().onFrame({ ...s.cap, version: 2, message_id: request.message_id, operations: s.cap.operations.slice(0,-1) });
  assert.equal(s.store.getState().assemblyCapabilities.version, 2);
});

for (const version of [3, 4]) test(`v${version} face picker pins endpoints, rejects stale picks and submits through assembly preview`, async () => {
  const s = await assemblySetup(version);
  const source = id => ({ ...commandLedger, project_id: id });
  const components = [{id:"comp_a",sub_assembly_id:"part"},{id:"comp_b",sub_assembly_id:"other"}];
  s.store.setState({ ledgers: { root: {project_id:"root",features:[],assembly:{components,joints:[]}}, part:source("part"), other:source("other") },
    model: {source:"server"}, partCapabilities: {...s.store.getState().partCapabilities,source_context:true} });
  s.store.getState().onFrame({...s.cap,can_initialize:false,can_edit:true});
  s.store.getState().startFaceAttachment("comp_a","comp_b");
  assert.equal(s.store.getState().selectedSourceId,"part"); assert.equal(s.store.getState().faceAttachment.step,"a");
  const pick = (id,path,role,normal) => ({mode:"face",faceHash:1,point:[0,0,0],normal,
    source:{ledgerId:id,revision:0,generation:s.store.getState().geometryGeneration,componentPath:[path]},
    surface_reference:{version:1,ledger_id:id,source_ledger_id:id,source_part_id:null,component_path:[],feature_id:"feat_box",feature_kind:"box",operation:"add",role}});
  s.store.setState({ sourceLoading:false,sourceRequest:null,selections:[pick("part","comp_a","top_face",[0,0,1])] });
  const saved=s.store.getState().selections;
  s.store.setState({selections:[{...saved[0],source:{...saved[0].source,generation:-1}}]});
  s.store.getState().useAttachmentFace(); assert.equal(s.store.getState().faceAttachment.a,undefined);
  s.store.setState({selections:saved}); s.store.getState().useAttachmentFace();
  assert.ok(s.store.getState().faceAttachment.a); assert.equal(s.store.getState().selectedSourceId,"other");
  s.store.setState({sourceLoading:false,sourceRequest:null,selections:[pick("other","comp_b","bottom_face",[0,0,-1])]});
  s.store.getState().useAttachmentFace(); s.store.getState().previewFaceAttachment();
  const sent=s.calls.find(c=>c.type==="design.assembly.command");
  assert.equal(sent.operations[0].op,"add_planar_attachment"); assert.equal(sent.ledger_id,"root");
  assert.equal(sent.operations[0].target_a.reference.source_ledger_id,"part");
  assert.equal(sent.operations[0].target_b.reference.source_ledger_id,"other");
  assert.equal(s.store.getState().busy,true);
});

async function independentSetup(nested = false) {
  const s = await assemblySetup(4);
  const source = {...commandLedger, metadata:{name:"Plate"}};
  const inner = {project_id:"inner",features:[],metadata:{name:"Module"},assembly:{components:[
    {id:"comp_left",sub_assembly_id:"part"},{id:"comp_right",sub_assembly_id:"part"}],joints:[]}};
  const root = nested ? {project_id:"root",features:[],metadata:{name:"Root"},assembly:{components:[
    {id:"comp_one",sub_assembly_id:"inner"},{id:"comp_two",sub_assembly_id:"inner"}],joints:[]}} : {...inner,project_id:"root"};
  const path = nested ? "comp_one/comp_left" : "comp_left";
  s.store.setState({ledgers:{root,part:source,...(nested?{inner}:{})},assemblySelection:path, model:{source:"server"}});
  s.store.getState().onFrame({...s.cap,can_edit:true,can_initialize:false});
  const discover = () => s.store.getState().onFrame({...s.cap,message_id:s.store.getState().assemblyDiscovery,
    ledger_id:nested?"inner":"root",owner_path:nested?["comp_one"]:[],can_edit:true,can_initialize:false});
  return {...s,path,discover};
}

for (const nested of [false, true]) test(`viewed ${nested ? "nested" : "direct"} part rename is scoped and capability gated`, async () => {
  const s = await independentSetup(nested);
  s.store.setState({ selectedSourceId: "part", selectedSourcePath: s.path.split("/"), model: { source: "source" },
    sourceView: { ledger_id: "part" }, assemblyCapabilities: null });
  const operations = [{ op: "rename_instance", component_id: "comp_left", name: "Custom left" }];
  s.store.getState().previewAssembly(operations);
  assert.equal(s.calls.filter(c => c.type === "design.assembly.command").length, 0);
  s.store.getState().discoverViewedAssembly();
  const request = s.calls.at(-1);
  assert.equal(request.type, "design.assembly.capabilities");
  assert.equal(request.ledger_id, nested ? "inner" : "root");
  assert.deepEqual(Array.from(request.owner_path), nested ? ["comp_one"] : []);
  const count = s.calls.length; s.store.getState().discoverViewedAssembly(); assert.equal(s.calls.length, count);
  s.discover();
  const before = s.store.getState().ledgers;
  for (const changes of [{ sourceLoading: true }, { sourceRequest: {} }, { faceAttachment: {} }, { independenceDraft: {} },
    { selectedSourcePath: ["missing"] }, { selectedSourceId: "second" }, { model: { source: "local" } },
    { sourceView: null }, { assemblyCapabilities: { ...s.store.getState().assemblyCapabilities, revision: 99 } }]) {
    const saved = Object.fromEntries(Object.keys(changes).map(key => [key, s.store.getState()[key]]));
    s.store.setState(changes); s.store.getState().previewAssembly(operations); s.store.setState(saved);
  }
  for (const invalid of [[{ ...operations[0], component_id: "comp_right" }], [operations[0], operations[0]],
    [{ op: "set_instance_placement", component_id: "comp_left", placement: { origin: [1, 0, 0], rotation_deg: [0, 0, 0] } }]])
    s.store.getState().previewAssembly(invalid);
  assert.equal(s.calls.filter(c => c.type === "design.assembly.command").length, 0);
  s.store.getState().previewAssembly(operations);
  const command = s.calls.at(-1);
  assert.equal(command.type, "design.assembly.command"); assert.equal(command.ledger_id, nested ? "inner" : "root");
  assert.deepEqual(Array.from(command.owner_path), nested ? ["comp_one"] : []);
  assert.equal(command.scope, "assembly_definition"); assert.equal(command.operations[0].component_id, "comp_left");
  assert.equal(s.store.getState().ledgers, before); assert.equal(s.store.getState().selectedSourceId, "part");
  assert.equal(s.store.getState().busy, true);
});

test("v4 falls back through v3 without unlocking in-flight edits or accepting stale discovery", async () => {
  const s = await assemblySetup(4); s.store.setState({busy:true});
  s.store.getState().onFrame({type:"error",message_id:s.cap.message_id,code:"BAD_MESSAGE",message:"Unsupported"});
  assert.equal(s.store.getState().assemblyVersion,3); assert.equal(s.store.getState().busy,true);
  s.store.getState().onFrame(s.cap); assert.equal(s.store.getState().assemblyCapabilities,null);
  s.store.getState().onFrame({...s.cap,version:3,message_id:s.store.getState().assemblyDiscovery,operations:s.cap.operations.slice(0,-1)});
  assert.equal(s.store.getState().assemblyCapabilities.version,3);
});

for (const nested of [false,true]) test(`independence pins exact ${nested?"nested":"direct"} occurrence and waits for correlated capability`, async () => {
  const s = await independentSetup(nested), before=s.store.getState().ledgers;
  s.store.getState().startIndependence(s.path);
  assert.equal(s.store.getState().ledgers,before); assert.equal(s.store.getState().model.source,"server");
  let count=s.calls.length; s.store.getState().previewIndependent("Custom plate"); assert.equal(s.calls.length,count);
  s.discover(); s.store.getState().previewIndependent(" plate "); assert.equal(s.calls.filter(c=>c.type==="design.assembly.command").length,0);
  s.store.getState().previewIndependent("Custom plate"); const command=s.calls.at(-1);
  assert.equal(command.scope,"occurrence"); assert.equal(command.ledger_id,nested?"inner":"root");
  assert.deepEqual(Array.from(command.owner_path),nested?["comp_one"]:[]);
  assert.equal(command.operations[0].component_id,"comp_left"); assert.equal(s.store.getState().busy,true);
  s.store.getState().onFrame({type:"error",message_id:command.message_id,code:"BAD_MESSAGE",message:"Try again"});
  assert.equal(s.store.getState().independenceDraft.path,s.path);
  s.store.getState().selectAssembly(null); assert.equal(s.store.getState().independenceDraft,null);
});

test("source-only views cannot guess an occurrence; contextual action and dirty guards are respected", async () => {
  const s=await independentSetup();
  const refuse=event=>event.preventDefault();
  s.window.addEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.getState().startIndependence(s.path); assert.equal(s.store.getState().independenceDraft,null);
  s.window.removeEventListener("cadenza:discard-numeric-edits",refuse);
  s.store.setState({selectedSourceId:"part",selectedSourcePath:null,model:{source:"source"}});
  s.store.getState().startIndependence(s.path); assert.equal(s.store.getState().independenceDraft,null);
  s.store.setState({selectedSourcePath:["comp_left"]});
  s.store.getState().startIndependence(s.path); assert.equal(s.store.getState().independenceDraft.path,s.path);
  s.discover(); s.store.setState({sessionRevision:2});
  const count=s.calls.length; s.store.getState().previewIndependent("Custom"); assert.equal(s.calls.length,count);
});

test("source-view Cancel retains independence form and matching capability", async () => {
  const s=await independentSetup();
  s.store.setState({selectedSourceId:"part",selectedSourcePath:["comp_left"],model:{source:"source"},
    partCapabilities:{...s.store.getState().partCapabilities,source_context:true}});
  s.store.getState().startIndependence(s.path);s.discover();
  const cap=s.store.getState().assemblyCapabilities,draft=s.store.getState().independenceDraft;
  s.store.setState({preview:{preview_id:"candidate",base_revision:0}});
  s.store.getState().onFrame({type:"design.preview_closed",preview_id:"candidate",message_id:"cancel"});
  assert.equal(s.store.getState().independenceDraft,draft);
  assert.equal(s.store.getState().assemblyCapabilities,cap);
  assert.equal(s.store.getState().selectedSourceId,"part");
});

test("independence Apply navigation requires matching accepted request and path; undo follows source", async () => {
  for (const matching of [false,true]) {
    const s=await independentSetup();
    const result={component_path:["comp_left"],old_source_id:"part",new_source_id:"copy",name:"Custom",copied_assemblies:0};
    s.store.setState({preview:{preview_id:"candidate",base_revision:0,independence:result},previewRendering:false});
    s.store.getState().decidePreview("apply"); const decision=s.calls.at(-1);
    const store=structuredClone(s.store.getState().ledgers); store.copy={...store.part,project_id:"copy",metadata:{name:"Custom"}};
    store.root.assembly.components[0].sub_assembly_id="copy";
    s.store.getState().onFrame({type:"ledger.updated",message_id:matching?decision.message_id:"unrelated",revision:1,store,can_undo:true});
    assert.equal(!!s.store.getState().independentResult,matching);
    assert.equal(s.store.getState().independenceApply,null);
    s.store.setState({selectedSourceId:"copy",selectedSourcePath:["comp_left"]});
    const reverted=structuredClone(store);delete reverted.copy;reverted.root.assembly.components[0].sub_assembly_id="part";
    s.store.getState().onFrame({type:"ledger.updated",message_id:"undo",revision:2,store:reverted,can_undo:true});
    assert.equal(s.store.getState().selectedSourceId,"part"); assert.deepEqual(Array.from(s.store.getState().selectedSourcePath),["comp_left"]);
    assert.equal(s.store.getState().independentResult,null);
  }
});

test("cancel and disconnect cannot retain pending independent Apply navigation", async () => {
  const s=await independentSetup();
  s.store.setState({preview:{preview_id:"candidate",base_revision:0,independence:{new_source_id:"copy"}}});
  s.store.getState().decidePreview("cancel"); assert.equal(s.store.getState().independenceApply,null);
  s.store.getState().connect(); s.connection("closed");
  assert.equal(s.store.getState().independenceDraft,null);assert.equal(s.store.getState().independentResult,null);
});


test("owned conversation replies correlate by request, topic, scope and revision", async () => {
  const s = await setup(), state = () => s.store.getState();
  s.ready();
  s.store.setState({ connection: "open", chatContext: { enabled: true, topicId: "topic_test", started: false, scope: null, requestId: null, response: null, prompt: "" } });
  const original = { type: "user.prompt", message_id: "msg_first", base_revision: 0, prompt: "Add screws and matching holes", targets: [], active_ledger_ids: [] };
  const first = state().prepareConversation(original);
  assert.equal(first.conversation.new_topic, true);
  const response = { type: "conversation.state", message_id: "msg_first", session_id: "ses_test", topic_id: "topic_test", revision: 0, reply_to: "msg_first", question: "A or B?", goal: "Add screws", pending: ["Screws"], handoff_name: null };
  state().onFrame({ ...response, topic_id: "another" });
  assert.equal(state().chatContext.response, null);
  state().onFrame(response);
  const reply = state().prepareConversation({ ...original, message_id: "msg_second", prompt: "A" });
  assert.equal(reply.prompt, "A");
  assert.equal(reply.conversation.reply_to, "msg_first");
  assert.equal(reply.conversation.new_topic, false);
  state().onFrame(response); // stale first response must not replace the current turn
  assert.equal(state().chatContext.response, null);
  state().onFrame({ ...response, message_id: "msg_second", reply_to: "msg_second" });
  const other = state().prepareConversation({ ...original, message_id: "msg_third", targets: [{ point: [1,2,3] }] });
  assert.equal(other.conversation.reply_to, "msg_second"); // backend rejects the changed target; do not silently reinterpret A
  state().newChatTopic();
  assert.notEqual(state().chatContext.topicId, "topic_test");
  assert.equal(state().chatContext.started, false);
  assert.equal(state().sessionRevision, 0);
});

test("conversation new-part mode sends answer only and accepts state after done", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  s.store.setState({ chatContext: { enabled: true, topicId: "topic_test", started: false, scope: null, requestId: null, response: null, prompt: "" } });
  state().startPartPrompt("MotorFlange");
  state().submitPartPrompt("Create a circular plate");
  const frame = s.calls.filter(c => c.type === "design.part.prompt").at(-1);
  state().prepareConversation(frame); // fake transport: exercise the hook explicitly
  state().onFrame({ type: "agent.status", message_id: frame.message_id, phase: "done" });
  state().onFrame({ type: "conversation.state", message_id: frame.message_id, session_id: state().sessionId, topic_id: "topic_test", revision: state().sessionRevision, reply_to: frame.message_id, question: "Diameter?", goal: "Flange", pending: ["Create source"], handoff_name: null });
  assert.equal(state().chatContext.response.question, "Diameter?");
  assert.equal(state().partPromptContext, null);
  state().submitPartPrompt("100 mm");
  const answer = s.calls.filter(c => c.type === "design.part.prompt").at(-1);
  assert.equal(answer.prompt, "100 mm");
  assert.equal(state().prepareConversation(answer).conversation.reply_to, frame.message_id);
});

test("separate-source handoff prefills name and request without generating or applying", async () => {
  const s = await partSetup(), state = () => s.store.getState();
  const text = "Create a separate part named MotorFlange, diameter 100 mm";
  s.store.setState({ chatContext: { enabled: true, topicId: "topic_test", started: true, scope: "general", requestId: "msg_1", prompt: text, response: { handoff_name: "MotorFlange" } } });
  const before = s.calls.length;
  state().usePartHandoff();
  assert.equal(state().newPartName, "MotorFlange");
  assert.equal(s.events.at(-1).detail, text);
  assert.equal(s.calls.length, before);
  assert.equal(state().preview, null);
});


test("simplified geometry consent is explicit and only accompanies a matching reply", async () => {
  const s = await setup(), state = () => s.store.getState();
  s.ready();
  const frame = { type: "user.prompt", message_id: "msg_1", prompt: "Thread the hole", base_revision: 0, targets: [] };
  s.store.setState({ connection: "open", chatContext: { enabled: true, topicId: "topic_test", started: false, scope: null, requestId: null, response: null, prompt: "" } });
  assert.equal(state().prepareConversation(frame).conversation.simplified_threads, false);
  state().onFrame({ type: "conversation.state", message_id: "msg_1", session_id: "ses_test", topic_id: "topic_test", revision: 0, reply_to: "msg_1", question: "Use simplified geometry?", goal: "Threaded part", pending: [], simplification_available: true, handoff_name: null });
  assert.equal(state().chatSimplifiedThreads, false);
  state().setChatSimplifiedThreads(true);
  const next = state().prepareConversation({ ...frame, message_id: "msg_2", prompt: "Yes, smooth fasteners" });
  assert.equal(next.conversation.simplified_threads, true);
  assert.equal(state().chatSimplifiedThreads, false);
  state().newChatTopic();
  const fresh = state().prepareConversation({ ...frame, message_id: "msg_3" });
  assert.equal(fresh.conversation.simplified_threads, false);
});

for (const stateFirst of [false, true]) test(`inline question correlates once with state-first=${stateFirst}`, async () => {
  const s = await setup(), state = () => s.store.getState(); s.ready();
  s.store.setState({ unifiedChat: true, capabilities: {}, partCapabilities: { version: 1 }, connection: "open", chatContext: { enabled: true, topicId: "topic_test", started: false, scope: null, requestId: null, response: null, prompt: "" } });
  const initial = { type: "user.prompt", message_id: "msg_1", base_revision: 0, prompt: "Create a separate flange", targets: [], active_ledger_ids: [] };
  assert.equal(state().prepareConversation(initial).conversation.version, 2);
  const question = { type: "conversation.state", message_id: "msg_1", session_id: "ses_test", topic_id: "topic_test", revision: 0,
    reply_to: "msg_1", question: "10 or 20 mm thick?", goal: "Flange", pending: [], handoff_name: null,
    choices: [{ id: "thin", label: "10 mm", answer: "Make the flange 10 mm thick." }] };
  const message = { type: "agent.message", message_id: "msg_1", text: question.question, needs_clarification: true };
  for (const frame of stateFirst ? [question, message] : [message, question]) state().onFrame(frame);
  assert.equal(state().conversation.filter(i => i.kind === "assistant").length, 1);
  assert.equal(state().conversation.at(-1).clarification.choices[0].id, "thin");
  s.socket.sendPrompt = ({ prompt }) => {
    s.calls.push(state().prepareConversation({ ...initial, message_id: "msg_2", prompt }));
    return "msg_2";
  };
  assert.equal(state().answerClarification("foreign", "thin", ""), false);
  assert.equal(state().answerClarification("msg_1", "unknown", ""), false);
  assert.equal(state().answerClarification("msg_1", null, "  "), false);
  assert.equal(state().answerClarification("msg_1", "thin", "untrusted text"), true);
  assert.equal(s.calls.at(-1).conversation.choice_id, "thin");
  assert.equal(s.calls.at(-1).conversation.reply_to, "msg_1");
  assert.equal(s.calls.at(-1).prompt, question.choices[0].answer);
  assert.equal(state().answerClarification("msg_1", "thin", ""), false);
  assert.equal(state().conversation.filter(i => i.kind === "user").length, 1);
  assert.equal(state().preview, null);
});

test("custom clarification preserves pending question on send failure and never grants simplification", async () => {
  const s = await setup(), state = () => s.store.getState(); s.ready();
  const q = { message_id: "q", reply_to: "q", revision: 0, question: "Thickness?", choices: [], simplification_available: true };
  s.store.setState({ unifiedChat: true, capabilities: {}, partCapabilities: { version: 1 }, connection: "open", chatContext: { enabled: true, topicId: "topic_test", started: true, scope: null, requestId: "q", response: q, prompt: "Full flange dimensions" } });
  s.socket.sendPrompt = ({ prompt }) => {
    const frame = state().prepareConversation({ type: "user.prompt", message_id: "answer", prompt, targets: [], active_ledger_ids: [] });
    assert.equal(frame.conversation.choice_id, null);
    assert.equal(frame.conversation.simplified_threads, false);
    return undefined;
  };
  assert.equal(state().answerClarification("q", null, "Actually 12 mm"), false);
  assert.equal(state().chatContext.response, q);
  assert.equal(state().conversation.length, 0);
  s.store.setState({ sessionRevision: 1 });
  assert.equal(state().answerClarification("q", null, "12 mm"), false);
});

for (const token of [undefined, "ab".repeat(16)]) test(`through-bolt answer opens a prefilled mounting plan (typed=${!!token})`, async () => {
  const s = await setup(), state = () => s.store.getState(); s.ready();
  const prompt = "Add threaded bolts and nuts to all four MotorFlange mounting holes.";
  s.store.setState({
    connection: "open", primaryLedgerId: "part", selectedSourceId: "flange",
    unifiedChat: true, capabilities: {}, partCapabilities: { version: 1 },
    ledgers: {
      part: { project_id: "part", features: [] },
      flange: { project_id: "flange", metadata: { name: "MotorFlange" }, features: [
        { id: "feat_hole", kind: "hole", parameters: { through: true } },
        { id: "feat_circle", kind: "circular_pattern", parameters: { target_feature: "feat_hole" } },
      ] },
    },
    chatContext: { enabled: true, topicId: "topic_test", started: false, scope: null,
      requestId: null, response: null, prompt: "" },
  });
  state().prepareConversation({ type: "design.prompt", scope: "source", source_chat: true,
    ledger_id: "flange", feature_id: null, base_revision: 0, message_id: "preview_1", prompt, images: [] });
  state().onFrame({ type: "conversation.state", message_id: "preview_1", session_id: "ses_test",
    topic_id: "topic_test", revision: 0, reply_to: "preview_1", question: "Through-bolts or tapped flange?",
    goal: "Mount MotorFlange", pending: [], handoff_name: null, mounting_handoff: token,
    choices: [{ id: "bolt_nut", label: "Through-bolts and nuts", answer: "Use through-bolts and nuts." }] });
  assert.equal(state().answerClarification("other_request", "bolt_nut", ""), false);
  assert.equal(state().answerClarification("preview_1", "bolt_nut", ""), true);
  assert.equal(state().multipart.mode, "initialize");
  assert.ok(state().multipart.brief.startsWith(prompt));
  if (token) assert.equal(state().multipart.brief, prompt);
  else {
    assert.match(state().multipart.brief, /Selected source: "MotorFlange"/);
    assert.match(state().multipart.brief, /Keep the flange holes as clearance holes/);
  }
  assert.equal(s.calls.at(-1).type, "design.multipart.prompt.capabilities");
  assert.equal(state().chatContext.response, null);
  assert.equal(state().preview, null);
  state().onFrame({ type: "design.multipart.prompt.capabilities", message_id: state().multipart.discovery,
    primary_ledger_id: "part", base_revision: 0, available: true });
  assert.equal(state().promptMultipart(state().multipart.brief), true);
  assert.equal(s.calls.at(-1).type, "design.multipart.prompt");
  assert.ok(s.calls.at(-1).prompt.startsWith(prompt));
  assert.equal(s.calls.at(-1).mounting_handoff, token);
});

for (const late of ["part", "gear", "pattern"]) test(`unified creation waits for ${late} discovery without silently downgrading`, async () => {
  const fixture = JSON.parse(await readFile(new URL("../../backend/tests/fixtures/provider_replays/conversation_flange_live.json", import.meta.url), "utf8"));
  const s = await setup(), state = () => s.store.getState();
  state().connect(); s.connection("open");
  state().onFrame({ type: "session.ready", session_id: "ses_test", revision: 0, primary_ledger_id: "part",
    store: { part: { revision: 0, features: [], metadata: { name: "Untitled" } } }, agents_available: true, conversation_version: 1, unified_chat: true });
  const response = (kind, id) => state().onFrame({ ...fixture.capabilities[kind], message_id: id, session_id: "ses_test" });
  response("design.capabilities", state().capabilityRequest);
  for (const name of ["part", "gear", "pattern"].filter(name => name !== late)) response(`design.${name}.capabilities`, state()[`${name}Discovery`]);
  const frame = { type: "user.prompt", message_id: "flange", prompt: fixture.prompt, targets: [], active_ledger_ids: ["part"], base_revision: 0 };
  const context = state().chatContext;
  state().submitComposer(fixture.prompt);
  assert.equal(s.prompts.length, 0);
  assert.equal(state().busy, false);
  assert.equal(state().chatContext, context);
  assert.throws(() => state().prepareConversation(frame), /capabilities are not ready/);
  response(`design.${late}.capabilities`, state()[`${late}Discovery`]);
  const sent = state().prepareConversation(frame);
  assert.equal(sent.conversation.part_creation_version, 3);
  assert.equal(sent.prompt, fixture.prompt);
  assert.equal(state().newPartName, null);
});
