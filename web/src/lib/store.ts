import type { ClientFrame, ConversationState } from "./types";
/**
 * App state. One zustand store, actions that own their own async, and a
 * conversation array the panes render straight through.
 *
 * The three.js viewport is NOT in here. Scene objects are mutable, per-frame,
 * and enormous; putting them in React state means re-rendering the tree on
 * camera moves. The viewport is a ref (see components/Viewport.tsx); the store
 * holds only what the UI has to draw.
 *
 * The ledger is NOT patched locally either. It is server-authoritative â€” the
 * store adopts whatever `ledger.updated` carries and never edits it in place.
 */
import { create } from "zustand";
import { occt } from "../workers/occtClient";
import type { FaceFacts, ModelSummary } from "../workers/occtClient";
import { prepareImage } from "./image";
import type { PreparedImage } from "./image";
import { socket } from "./socket";
import type { ConnectionState, GeometryPayload } from "./socket";
import type { FaceSelection, Ledger, Limits, ServerFrame, SurfaceCheck, Vec3, PreviewReady, ParameterEdit, SourceGeometryContext, FeaturePromptTarget, FaceAttachmentDraft, SourceFaceContext, Interference } from "./types";
import type { SketchDraft, DraftOperation, DraftProposal } from "./types";
import type { CapabilitiesResponse, CommandOperation, PatternCapabilitiesResponse, PartCapabilitiesResponse, PartViewReady, PartOperation } from "./types";
import type { AssemblyCapabilitiesResponse, AssemblyOperation, AssemblyPromptTarget, AssemblyPromptCapabilitiesResponse } from "./types";
import { assemblyOwner, assemblyRows, validAssemblyPrompt } from "./assembly";
import type { AssemblyPromptContext } from "./assembly";
import { commandAvailable, simpleFeature, isPattern, patternReason, requestNumericDraftDiscard } from "./featureCommands";
import type { GearCapabilitiesResponse } from "./types";
import { gearReason } from "./gear";
import { revolveReason } from "./revolve";
import type { EdgeCandidate, EdgeReference } from "./types";
import type { MultipartPlan } from "./types";
import { emptyMultipart } from "./multipart";
import type { MultipartState } from "./multipart";
import type { PlacementFit } from "./types";

export interface ConvItem {
  requestId?: string;
  clarification?: ConversationState;
  id: string;
  kind: "user" | "assistant" | "status" | "error";
  text: string;
  error?: { code: string; detail?: unknown; requestId?: string | null; featureId?: string | null };
  /** Where the user was pointing when they said it. */
  point?: Vec3;
  /** Thumbnails of any sketches sent with the message. */
  images?: string[];
  /** Numbers the agent inferred rather than was told. */
  assumptions?: { field: string; value: unknown; basis: string; confidence: number }[];
}

export interface KernelStatus {
  state: "cold" | "booting" | "ready" | "failed";
  bootMs?: number;
  error?: string;
}

export interface ModelStatus {
  colorMode?: "part" | "instances" | "imported";
  revision: number;
  source?: "server" | "local" | "preview" | "source";
  glbBytes: number;
  stepBytes: number;
  parseMs?: number;
  triangleCount?: number;
  summary?: ModelSummary;
  pickMs?: number;
}

interface PreviewInput {
  assemblyPromptTarget?: AssemblyPromptContext;
  selections: FaceSelection[];
  attachments: PreparedImage[];
  activeLedgerIds: string[];
  featurePromptTarget?: FeaturePromptTarget;
  newPartName?: string;
}

const DEFAULT_LIMITS: Limits = {
  max_prompt_chars: 4000,
  max_patch_ops: 32,
  max_features: 64,
  build_timeout_s: 20,
  max_images: 4,
  max_image_bytes: 5_000_000,
};

let seq = 0;
let surfaceRequest = 0;
let previewRequest = 0;
const nextId = (): string => `i${++seq}`;
const samePath = (a?: string[] | null, b?: string[] | null) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
// A worker holds one shape: serialize complete import/query sequences.
let workerQueue: Promise<void> = Promise.resolve();

interface State {
  multipart: MultipartState;
  openMultipart: (brief?: string, mountingHandoff?: string) => void;
  discoverMultipart: () => void;
  setMultipartBrief: (brief: string) => void;
  promptMultipart: (text: string) => boolean;
  reviseMultipart: (plan: MultipartPlan) => void;
  decideMultipart: (action: "generate" | "discard", fit?: PlacementFit) => void;
  cancelMultipart: () => void;
  postBoreAvailable: boolean;
  postBoreDiscovery: string | null;
  startPostBorePrompt: (ledgerId: string, postId: string) => void;
  hollowBossAvailable: boolean;
  hollowBossDiscovery: string | null;
  startFloorBossPrompt: (ledgerId: string, hollowId: string) => void;
  hollowHoleAvailable: boolean;
  hollowHoleDiscovery: string | null;
  startFloorHolePrompt: (ledgerId: string, hollowId: string) => void;
  hollowAvailable: boolean;
  hollowDiscovery: string | null;
  startHollowPrompt: (ledgerId: string, opening: import("./types").HollowOpeningReference) => void;
  chamferAvailable: boolean;
  chamferDiscovery: string | null;
  edgeAvailable: boolean;
  edgeVersion: 1 | 2 | 3 | 4 | 5 | 6 | 7;
  edgeDiscovery: string | null;
  edgeView: { id: string; ledgerId: string; key: string; candidates: EdgeCandidate[]; selected: string | null; loading: boolean; error: string | null } | null;
  setEdgeMode: (ledgerId: string | null) => void;
  selectEdge: (id: string | null) => void;
  startEdgePrompt: (ledgerId: string, edge: EdgeReference, operation?: "fillet" | "chamfer") => void;
  assemblyPromptCapabilities: AssemblyPromptCapabilitiesResponse | null;
  assemblyPromptDiscovery: string | null;
  assemblyPromptTarget: AssemblyPromptContext | null;
  assemblyPromptBlocked: boolean;
  assemblyPromptRequest: { id: string; session: string; revision: number; context: AssemblyPromptContext } | null;
  invalidateAssemblyPrompt: () => void;
  startAssemblyPrompt: (target: AssemblyPromptTarget | null) => void;
  submitAssemblyPrompt: (text: string) => boolean;
  assemblyCapabilities: AssemblyCapabilitiesResponse | null;
  assemblyDiscovery: string | null;
  assemblyRequest: string | null;
  assemblySelection: string | null;
  assemblyOwnerId: string | null;
  assemblyOwnerPath: string[];
  assemblyVersion: 1 | 2 | 3 | 4;
  independenceDraft: { path: string; session: string; revision: number } | null;
  independenceApply: { id: string; result: NonNullable<PreviewReady["independence"]> } | null;
  independentResult: NonNullable<PreviewReady["independence"]> | null;
  startIndependence: (path: string) => void;
  cancelIndependence: () => void;
  previewIndependent: (name: string) => void;
  faceAttachment: FaceAttachmentDraft | null;
  startFaceAttachment: (a: string, b: string, jointId?: string) => void;
  attachmentSide: (side: "a" | "b") => void;
  useAttachmentFace: () => void;
  previewFaceAttachment: () => void;
  cancelFaceAttachment: () => void;
  editAssemblyOwner: (ledgerId: string, path: string[]) => void;
  discoverAssembly: () => void;
  selectAssembly: (path: string | null) => void;
  previewAssembly: (operations: AssemblyOperation[]) => void;
  primaryLedgerId: string | null;
  partCapabilities: PartCapabilitiesResponse | null;
  partDiscovery: string | null;
  partVersion: 1 | 2 | 3;
  gearCapabilities: GearCapabilitiesResponse | null;
  gearDiscovery: string | null;
  partRequest: string | null;
  partPromptContext: { requestId: string; sessionId: string | null; revision: number; name: string;
    version: number; prompt: string; question: string | null; turns: number } | null;
  newPartName: string | null;
  selectedSourceId: string | null;
  selectedSourcePath: string[] | null;
  sourceRequest: { id: string; ledgerId: string; componentPath: string[] | null } | null;
  sourceView: PartViewReady | null;
  sourceLoading: boolean;
  sourceError: string | null;
  sourceContextWarning: string | null;
  showContext: boolean;
  toggleContext: () => void;
  selectSource: (id: string | null, preserveInput?: boolean, componentPath?: string[] | null) => void;
  discoverViewedAssembly: () => void;
  loadSourceView: (frame: PartViewReady) => Promise<void>;
  createPart: (name: string, operations: PartOperation[]) => void;
  startPartPrompt: (name: string | null) => void;
  renamePart: (ledgerId: string, name: string) => void;
  submitPartPrompt: (text: string) => boolean;

  patternCapabilities: PatternCapabilitiesResponse | null;
  patternDiscovery: string | null;
  featurePromptAvailable: boolean;
  sourceChatAvailable: boolean;
  sourceFaceAvailable: boolean;
  explicitSourceScope: boolean;
  featurePromptBlocked: boolean;
  invalidateFeaturePrompt: () => void;
  confirmSharedSource: (confirmed: boolean) => void;
  startFacePrompt: (mode: SourceFaceContext["mode"]) => void;
  interference: { paths: string[]; text: string } | null;
  featurePromptDiscovery: string | null;
  featurePromptRequest: string | null;
  featurePromptTarget: FeaturePromptTarget | null;
  startFeaturePrompt: (ledgerId: string | null, featureId?: string) => void;
  submitFeaturePrompt: (text: string) => boolean;
  capabilities: CapabilitiesResponse | null;
  capabilityRequest: string | null;
  capabilityVersion: 1 | 2 | 3;
  previewFeatureCommand: (ledgerId: string, operations: CommandOperation[]) => string | undefined;
  draft: SketchDraft | null;
  draftProposal: DraftProposal | null;
  promptSketch: (text: string, reply?: boolean) => void;
  decideSketchProposal: (action: "update" | "cancel") => void;
  draftEntityId: string | null;
  draftFocus: { field: string; request: number } | null;
  selectDraftEntity: (id: string, field?: string) => void;
  draftRequest: string | null;
  draftStarting: boolean;
  draftError: string | null;
  startDraft: (profileId?: string) => void;
  updateDraft: (operations: DraftOperation[]) => void;
  actOnDraft: (action: "finish" | "discard") => void;
  kernel: KernelStatus;
  connection: ConnectionState;
  connectionDetail: string;
  sessionId: string | null;
  sessionRevision: number;
  canUndo: boolean;
  canRedo: boolean;
  projectName: string;
  savedRevision: number | null;
  geometryGeneration: number;
  limits: Limits;
  agentsAvailable: boolean;
  ledgers: Record<string, Ledger>;
  model: ModelStatus | null;
  preview: PreviewReady | null;
  previewLoading: boolean;
  previewError: string | null;
  previewInput: PreviewInput | null;
  reviseInput: PreviewInput | null;
  previewWhole: boolean;
  previewRendering: boolean;
  loadPreview: (preview: PreviewReady, whole?: boolean) => Promise<void>;
  decidePreview: (action: "apply" | "cancel", revise?: boolean) => void;
  editParameter: (ledgerId: string, featureId: string, parameter: ParameterEdit["parameter"], value: number) => void;
  editNamedParameter: (ledgerId: string, parameter: string, value: number) => void;
  editSketchDimension: (ledgerId: string, featureId: string, constraintId: string, value: number) => void;
  /** Rises while a turn is in flight. */
  busy: boolean;
  phase: string | null;
  chatSimplifiedThreads: boolean;
  unifiedChat: boolean;
  chatChoiceId: string | null;
  answerClarification: (requestId: string, choiceId: string | null, text: string) => boolean;
  setChatSimplifiedThreads: (value: boolean) => void;
  chatContext: { enabled: boolean; topicId: string; started: boolean; scope: string | null; targetKey?: string; requestId: string | null; response: ConversationState | null; prompt: string; originalPrompt?: string };
  prepareConversation: (frame: ClientFrame) => ClientFrame;
  newChatTopic: () => void;
  usePartHandoff: () => void;
  conversation: ConvItem[];
  selections: FaceSelection[];
  surfaceChecks: Record<string, SurfaceCheck>;
  surfaceChecking: string | null;
  checkSurface: (ledgerId: string, referenceId: string, select?: boolean) => Promise<void>;
  promptOpen: boolean;
  showGrid: boolean;
  showEdges: boolean;
  verify: { faceHash: number; queryMs: number; agrees: boolean } | null;

  /** Sketches staged for the next prompt. */
  attachments: PreparedImage[];
  attaching: boolean;

  bootKernel: () => Promise<void>;
  connect: () => void;
  onFrame: (frame: ServerFrame) => void;
  onGeometry: (payload: GeometryPayload & { context?: SourceGeometryContext }) => Promise<void>;
  clearGeometry: (preserveCamera?: boolean) => void;
  loadStep: (step: ArrayBuffer, generation?: number) => Promise<void>;
  select: (sel: FaceSelection | FaceSelection[] | null) => void;
  setFaceFacts: (facts: FaceFacts) => void;
  openPrompt: (open: boolean) => void;
  submitPrompt: (text: string) => void;
  submitComposer: (text: string) => void;
  addFiles: (files: File[]) => Promise<void>;
  removeAttachment: (index: number) => void;
  clearAttachments: () => void;
  resetSession: () => void;
  undoSession: (revision?: number) => void;
  redoSession: () => void;
  setVerify: (v: State["verify"]) => void;
  toggleGrid: () => void;
  toggleEdges: () => void;
  say: (item: Omit<ConvItem, "id">) => void;
  activeLedgerIds: string[];
  setActiveLedgerIds: (ids: string[]) => void;
}


export function conversationTarget(state: State): string {
  return JSON.stringify([state.selectedSourceId, state.selectedSourcePath, state.featurePromptTarget,
    state.assemblyPromptTarget, state.newPartName, state.activeLedgerIds, state.selections]);
}

export function canHandOffMounting(state: State): boolean {
  const source = state.ledgers[state.selectedSourceId ?? ""];
  const root = state.ledgers[state.primaryLedgerId ?? ""];
  if (!source || !root || root.features.length || !source.features.some(f =>
    f.kind === "circular_pattern" && !f.suppressed && source.features.some(seed =>
      seed.id === f.parameters.target_feature && seed.kind === "hole" && !seed.suppressed && seed.parameters.through))) return false;
  if (!root.assembly) return true;
  const uses = assemblyRows(state.ledgers, root.project_id).filter(row => row.source?.project_id === source.project_id);
  return uses.length === 1 && !uses[0].path.includes("/");
}

export function composerSourceTarget(state: State): FeaturePromptTarget | null {
  if (state.featurePromptTarget) return state.featurePromptTarget;
  if (!state.sourceChatAvailable || !state.unifiedChat || !state.selectedSourceId || state.newPartName || state.assemblyPromptTarget) return null;
  return { ledgerId: state.selectedSourceId, sessionId: state.sessionId, revision: state.sessionRevision,
    componentPath: state.selectedSourcePath, sharedConfirmed: false, sourceChat: true };
}

export function unifiedPartVersion(state: State): 1 | 2 | 3 | null {
  const version = state.partCapabilities?.version;
  if (!version || !state.capabilities) return null;
  if (version >= 2 && (!state.gearCapabilities || !state.capabilities.revolve)) return null;
  if (version === 3 && !state.patternCapabilities) return null;
  return version;
}

function validFeatureTarget(state: State, target: FeaturePromptTarget): boolean {
  const ledger = state.ledgers[target.ledgerId];
  return target.sessionId === state.sessionId && target.revision === state.sessionRevision && !!ledger && !ledger.assembly
    && (!target.postBoreTarget || state.postBoreAvailable && target.postBoreGeneration === state.geometryGeneration
      && target.ledgerId === (state.selectedSourceId ?? state.primaryLedgerId) && samePath(target.componentPath,state.selectedSourcePath)
      && ledger.features.some(f => f.id === target.postBoreTarget!.post_feature_id && f.kind === "hollow_floor_boss" && !f.suppressed))
    && (!target.hollowBossTarget || state.hollowBossAvailable && target.hollowBossGeneration === state.geometryGeneration
      && target.ledgerId === (state.selectedSourceId ?? state.primaryLedgerId) && samePath(target.componentPath, state.selectedSourcePath)
      && ledger.features.some(f => f.id === target.hollowBossTarget!.hollow_feature_id && f.kind === "hollow" && !f.suppressed))
    && (!target.hollowFloorTarget || state.hollowHoleAvailable && target.hollowFloorGeneration === state.geometryGeneration
      && target.ledgerId === (state.selectedSourceId ?? state.primaryLedgerId) && samePath(target.componentPath, state.selectedSourcePath)
      && ledger.features.some(f => f.id === target.hollowFloorTarget!.hollow_feature_id && f.kind === "hollow" && !f.suppressed))
    && (!target.hollowOpening || state.hollowAvailable && target.hollowGeneration === state.geometryGeneration && target.ledgerId === state.selectedSourceId && samePath(target.componentPath, state.selectedSourcePath))
    && (!target.edge || state.edgeAvailable && target.edge.version <= state.edgeVersion && (target.edge.version !== 6 || target.edgeOperation === "chamfer") && (target.edgeOperation !== "chamfer" || state.chamferAvailable) && target.edgeGeneration === state.geometryGeneration && target.ledgerId === (state.selectedSourceId ?? state.primaryLedgerId))
    && (!target.featureId || ledger.features.some(feature => feature.id === target.featureId))
    && (!target.componentPath || (target.ledgerId === state.selectedSourceId && samePath(target.componentPath, state.selectedSourcePath)
      && assemblyRows(state.ledgers, state.primaryLedgerId ?? "").some(row => row.path === target.componentPath!.join("/")
        && row.source?.project_id === target.ledgerId)));
}

function edgeViewKey(state: State): string {
  return JSON.stringify([state.sessionId, state.sessionRevision, state.geometryGeneration, state.selectedSourceId, state.selectedSourcePath]);
}

function multipartBlocksPrompt(state: State): boolean {
  if (!state.multipart.active) return false;
  state.say({ kind: "status", text: "Finish or discard the multipart plan before using another AI action." });
  window.dispatchEvent(new Event("cadenza:multipart"));
  return true;
}

export const useStore = create<State>((set, get) => ({
  multipart: emptyMultipart(),
  openMultipart(brief = "", mountingHandoff) {
    const s = get();
    if (s.multipart.active) { window.dispatchEvent(new Event("cadenza:multipart")); return; }
    if (s.busy || s.preview || s.draft || s.draftStarting || s.sourceLoading || s.faceAttachment || s.model?.source === "local"
      || s.connection !== "open" || !s.primaryLedgerId || !requestNumericDraftDiscard(window, !!brief)) return;
    const mode = s.ledgers[s.primaryLedgerId]?.assembly ? "add_group" : "initialize";
    set({ multipart: { ...emptyMultipart(), active: true, mode, brief, mountingHandoff }, featurePromptTarget: null, featurePromptBlocked: false,
      assemblyPromptTarget: null, assemblyPromptBlocked: false, newPartName: null, partPromptContext: null, selections: [], promptOpen: false });
    get().discoverMultipart();
    window.dispatchEvent(new Event("cadenza:multipart"));
  },
  discoverMultipart() {
    const s = get();
    if (!s.multipart.active || s.connection !== "open" || !s.primaryLedgerId) return;
    const id = `mp_cap_${nextId()}`;
    set({ multipart: { ...s.multipart, discovery: id, capabilities: null } });
    if (!socket.sendWhenOpen({ type: "design.multipart.prompt.capabilities", message_id: id,
      primary_ledger_id: s.primaryLedgerId, base_revision: s.sessionRevision }))
      set({ multipart: { ...get().multipart, discovery: null, error: "Connection unavailable. Reconnect before planning." } });
  },
  setMultipartBrief(brief) { set({ multipart: { ...get().multipart, brief } }); },
  promptMultipart(text) {
    const s = get(), m = s.multipart, prompt = text.trim();
    const question = m.phase !== "stale" && (m.response?.result.kind === "clarification"
      || (m.response?.result.kind === "ready" && m.response.result.can_refine)) ? m.response : null;
    if (!m.active || m.request || m.phase === "stale" || s.busy || s.preview || s.draft || s.draftStarting || s.sourceLoading
      || s.attaching || s.connection !== "open" || !s.primaryLedgerId || !prompt || prompt.length > s.limits.max_prompt_chars
      || (m.response && !question) || (!question && !m.capabilities?.available)
      || (!question && s.attachments.length > 0 && !m.capabilities?.vision_available)) return false;
    const id = `mp_${nextId()}`;
    set({ multipart: { ...m, request: { id, kind: "prompt" }, phase: "planning", error: null, brief: question ? m.brief : prompt },
      busy: true, phase: "Planning parts and assembly" });
    if (!socket.sendWhenOpen({ type: "design.multipart.prompt", message_id: id, primary_ledger_id: s.primaryLedgerId,
      base_revision: s.sessionRevision, mode: m.mode, prompt,
      ...(question ? { reply_to: question.plan_id } : m.mountingHandoff ? { mounting_handoff: m.mountingHandoff }
        : { images: s.attachments.map(({ media_type, data, name }) => ({ media_type, data, name })) }) })) {
      set({ multipart: { ...m, error: "Connection unavailable. Your request was not sent." }, busy: false, phase: null }); return false;
    }
    get().say({ kind: "user", text: prompt, images: question ? undefined : s.attachments.map(a => a.previewUrl) });
    return true;
  },
  reviseMultipart(plan) {
    const s = get(), m = s.multipart, response = m.response;
    if (!response || response.result.kind !== "ready" || !m.capabilities?.can_revise || m.phase !== "ready" || m.request
      || s.busy || s.preview || s.draft || s.draftStarting || s.connection !== "open" || response.base_revision !== s.sessionRevision) return;
    const id = `mp_${nextId()}`;
    set({ multipart: { ...m, request: { id, kind: "revise" }, phase: "validating", error: null }, busy: true, phase: "Validating plan changes" });
    if (!socket.sendWhenOpen({ type: "design.multipart.plan.revise", message_id: id, primary_ledger_id: response.primary_ledger_id,
      base_revision: response.base_revision, plan_id: response.plan_id, plan }))
      set({ multipart: { ...m, error: "Connection unavailable. Your changes were not sent." }, busy: false, phase: null });
  },
  decideMultipart(action, fit) {
    const s = get(), m = s.multipart, response = m.response;
    if (m.request || s.busy || s.preview || s.connection !== "open") return;
    if (!response) {
      if (action === "discard") { get().clearAttachments(); set({ multipart: emptyMultipart() }); }
      return;
    }
    if (action === "generate" && (response.result.kind !== "ready" || m.phase !== "ready" || s.draft || s.draftStarting
      || response.base_revision !== s.sessionRevision || response.primary_ledger_id !== s.primaryLedgerId)) return;
    const id = `mp_${nextId()}`;
    set({ multipart: { ...m, request: { id, kind: action }, phase: action === "generate" ? "generating" : m.phase, error: null },
      busy: true, phase: action === "generate" ? "Generating multipart preview" : "Discarding multipart plan" });
    if (!socket.sendWhenOpen({ type: "design.multipart.plan.decision", message_id: id, primary_ledger_id: response.primary_ledger_id,
      base_revision: response.base_revision, plan_id: response.plan_id, action, ...(fit && action === "generate" ? { fit } : {}) }))
      set({ multipart: { ...m, error: "Connection unavailable. Your decision was not sent." }, busy: false, phase: null });
  },
  cancelMultipart() {
    const s = get(), m = s.multipart;
    if (!m.request || !["prompt", "generate"].includes(m.request.kind) || m.cancelId || s.connection !== "open") return;
    const id = `mp_cancel_${nextId()}`;
    set({ multipart: { ...m, cancelId: id, phase: "cancelling" } });
    if (!socket.sendWhenOpen({ type: "design.multipart.cancel", message_id: id, request_id: m.request.id }))
      set({ multipart: { ...m, error: "Connection unavailable. Waiting for the operation to finish or disconnect." } });
  },
  postBoreAvailable: false, postBoreDiscovery: null,
  hollowBossAvailable: false, hollowBossDiscovery: null,
  hollowHoleAvailable: false, hollowHoleDiscovery: null,
  hollowAvailable: false, hollowDiscovery: null,
  chamferAvailable: false, chamferDiscovery: null,
  edgeAvailable: false, edgeVersion: 1, edgeDiscovery: null, edgeView: null,
  setEdgeMode(ledgerId) {
    const state = get();
    if (!requestNumericDraftDiscard(window)) return;
    if (ledgerId === null) { set({ edgeView: null }); return; }
    if (!state.edgeAvailable || state.busy || state.preview || state.draft || state.draftStarting || state.faceAttachment
      || state.sourceLoading || state.connection !== "open" || state.model?.source === "local"
      || state.model?.revision !== state.sessionRevision || state.model.pickMs === undefined
      || ledgerId !== (state.selectedSourceId ?? state.primaryLedgerId) || state.ledgers[ledgerId]?.assembly) return;
    const id = `edge_${nextId()}`;
    set({ selections: [], edgeView: { id, ledgerId, key: edgeViewKey(state), candidates: [], selected: null, loading: true, error: null } });
    socket.send({ type: "design.edge.candidates", message_id: id, ledger_id: ledgerId, base_revision: state.sessionRevision,
      ...(state.edgeVersion > 1 ? { reference_version: state.edgeVersion } : {}) });
  },
  selectEdge(id) {
    const view = get().edgeView;
    if (!view || view.loading || !view.candidates.some(c => c.id === id) && id !== null) return;
    if (!requestNumericDraftDiscard(window)) return;
    set({ edgeView: { ...view, selected: view.selected === id ? null : id } });
  },
  startEdgePrompt(ledgerId, edge, operation = "fillet") {
    if (multipartBlocksPrompt(get())) return;
    if (edge.version === 6 && operation !== "chamfer") return;
    if (!get().edgeAvailable || edge.version > get().edgeVersion || (operation === "chamfer" && !get().chamferAvailable)) return;
    const previous = get().featurePromptTarget;
    get().startFeaturePrompt(ledgerId);
    const target = get().featurePromptTarget;
    if (target !== previous && target?.ledgerId === ledgerId && !target.featureId)
      set({ featurePromptTarget: { ...target, edge, edgeOperation: operation, edgeGeneration: get().geometryGeneration } });
  },
  explicitSourceScope: false, featurePromptBlocked: false,
  invalidateFeaturePrompt() {
    set(s => ({ featurePromptTarget: null, featurePromptBlocked: s.featurePromptBlocked || !!s.featurePromptTarget }));
  },
  confirmSharedSource(confirmed) {
    const state = get(), target = composerSourceTarget(state);
    if (!target || !validFeatureTarget(state, target) || !state.explicitSourceScope || state.busy || state.preview
      || state.draft || state.draftStarting || state.sourceLoading || state.connection !== "open") return;
    if (target.sharedConfirmed === confirmed) return;
    set({ featurePromptTarget: { ...target, sharedConfirmed: confirmed },
      chatContext: { ...state.chatContext, response: null }, chatSimplifiedThreads: false });
  },
  assemblyPromptCapabilities: null, assemblyPromptDiscovery: null, assemblyPromptTarget: null,
  assemblyPromptBlocked: false, assemblyPromptRequest: null,
  invalidateAssemblyPrompt() {
    set(s => ({ assemblyPromptCapabilities: null, assemblyPromptDiscovery: null, assemblyPromptRequest: null,
      assemblyPromptTarget: null, assemblyPromptBlocked: s.assemblyPromptBlocked || !!s.assemblyPromptTarget }));
  },
  startAssemblyPrompt(target) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), cap = state.assemblyPromptCapabilities;
    if (state.busy || state.preview || state.draft || state.draftStarting || state.sourceLoading) return;
    if (!target) {
      if (!requestNumericDraftDiscard(window)) return;
      get().clearAttachments();
      set({ assemblyPromptTarget: null, assemblyPromptBlocked: false });
      window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
      return;
    }
    const context = { ledgerId: state.assemblyOwnerId!, ownerPath: [...state.assemblyOwnerPath], target };
    if (!cap?.available || (state.assemblyCapabilities?.version ?? 1) < 2 || state.connection !== "open"
      || state.selectedSourceId || state.model?.source === "local" || !state.primaryLedgerId
      || !validAssemblyPrompt(state.ledgers, state.primaryLedgerId, context)) return;
    if (!requestNumericDraftDiscard(window)) return;
    set({ assemblyPromptTarget: context, assemblyPromptBlocked: false, featurePromptTarget: null, featurePromptBlocked: false,
      newPartName: null, partPromptContext: null, selections: [], promptOpen: false });
    window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
  },
  submitAssemblyPrompt(text) {
    if (multipartBlocksPrompt(get())) return false;
    const state = get(), cap = state.assemblyPromptCapabilities, context = state.assemblyPromptTarget, prompt = text.trim();
    if (!context || !cap?.available || (state.assemblyCapabilities?.version ?? 1) < 2 || !state.primaryLedgerId || !state.sessionId
      || state.connection !== "open" || state.busy || state.preview || state.draft || state.draftStarting
      || state.selectedSourceId || state.sourceLoading || state.sourceRequest || state.model?.source === "local"
      || (state.assemblyCapabilities?.can_edit && state.model?.source !== "server")
      || cap.session_id !== state.sessionId || cap.revision !== state.sessionRevision || cap.ledger_id !== context.ledgerId
      || context.ledgerId !== state.assemblyOwnerId || JSON.stringify(context.ownerPath) !== JSON.stringify(state.assemblyOwnerPath)
      || JSON.stringify(cap.owner_path) !== JSON.stringify(context.ownerPath)
      || !validAssemblyPrompt(state.ledgers, state.primaryLedgerId, context)
      || !prompt || prompt.length > state.limits.max_prompt_chars || (state.attachments.length > 0 && !cap.vision_available)) return false;
    const id = `e3_${nextId()}`;
    set({ assemblyPromptRequest: { id, session: state.sessionId, revision: state.sessionRevision, context },
      interference: null, busy: true, phase: "Interpreting assembly change", previewInput: { selections: [], attachments: state.attachments,
        activeLedgerIds: state.activeLedgerIds, assemblyPromptTarget: context } });
    socket.send({ type: "design.assembly.prompt", message_id: id, base_revision: state.sessionRevision,
      ledger_id: context.ledgerId, owner_path: context.ownerPath, scope: "assembly_definition", target: context.target,
      prompt, images: state.attachments.map(({ media_type, data, name }) => ({ media_type, data, name })) });
    get().say({ kind: "user", text: `Assembly: ${prompt}`, images: state.attachments.map(a => a.previewUrl) });
    return true;
  },
  assemblyCapabilities: null, assemblyDiscovery: null, assemblyRequest: null, assemblySelection: null,
  assemblyOwnerId: null, assemblyOwnerPath: [], assemblyVersion: 4, faceAttachment: null,
  independenceDraft: null, independenceApply: null, independentResult: null,
  primaryLedgerId: null, partCapabilities: null, partDiscovery: null, partVersion: 3, partRequest: null, newPartName: null, partPromptContext: null,
  selectedSourceId: null, selectedSourcePath: null, sourceRequest: null, sourceView: null, sourceLoading: false, sourceError: null,
  sourceContextWarning: null, showContext: true, toggleContext: () => set(s => ({ showContext: !s.showContext })),
  capabilities: null, capabilityRequest: null, capabilityVersion: 3,
  patternCapabilities: null, patternDiscovery: null, gearCapabilities: null, gearDiscovery: null,
  sourceFaceAvailable: false, sourceChatAvailable: false, interference: null,
  featurePromptAvailable: false, featurePromptDiscovery: null, featurePromptRequest: null, featurePromptTarget: null,
  draft: null, draftProposal: null, draftEntityId: null, draftFocus: null, draftRequest: null, draftStarting: false, draftError: null,
  kernel: { state: "cold" },
  connection: "idle",
  connectionDetail: "",
  sessionId: null,
  sessionRevision: 0,
  canUndo: false,
  canRedo: false,
  projectName: "Untitled Part",
  savedRevision: null,
  geometryGeneration: 0,
  limits: DEFAULT_LIMITS,
  agentsAvailable: true,
  ledgers: {},
  model: null,
  preview: null,
  previewLoading: false,
  previewError: null,
  previewWhole: false,
  previewRendering: false,
  previewInput: null,
  reviseInput: null,
  busy: false,
  phase: null,
  chatSimplifiedThreads: false,
  unifiedChat: false,
  chatChoiceId: null,
  answerClarification(requestId, choiceId, text) {
    const s = get(), q = s.chatContext.response;
    if (!q?.question || q.reply_to !== requestId || q.revision !== s.sessionRevision || s.busy
      || s.connection !== "open" || s.preview || s.draft || s.draftStarting || s.sourceLoading || s.multipart.active) return false;
    if (s.chatContext.targetKey && s.chatContext.targetKey !== conversationTarget(s)) return false;
    const choice = q.choices?.find(c => c.id === choiceId);
    const answer = choiceId ? choice?.answer : text.trim();
    if (!answer || answer.length > s.limits.max_prompt_chars) return false;
    if (choiceId === "bolt_nut" && canHandOffMounting(s)) {
      const original = s.chatContext.originalPrompt ?? s.chatContext.prompt;
      const sourceName = s.ledgers[s.selectedSourceId!].metadata.name;
      const brief = q.mounting_handoff ? original
        : `${original}\n\nSelected source: ${JSON.stringify(sourceName)}. Confirmed mounting arrangement: ${answer} Keep the flange holes as clearance holes, and use separate through-bolts and nuts.`;
      if (brief.length > s.limits.max_prompt_chars) return false;
      s.openMultipart(brief, q.mounting_handoff ?? undefined);
      if (!get().multipart.active) return false;
      set({ chatSimplifiedThreads: false, chatContext: { ...s.chatContext, topicId: `topic_${nextId()}`,
        started: false, scope: null, targetKey: undefined, requestId: null, response: null, prompt: "", originalPrompt: undefined } });
      return true;
    }
    set({ chatChoiceId: choiceId });
    get().submitComposer(answer);
    set({ chatChoiceId: null });
    if (!get().busy && get().connection === "open") set({ chatContext: s.chatContext, chatSimplifiedThreads: s.chatSimplifiedThreads });
    return get().busy;
  },
  setChatSimplifiedThreads(value) {
    if (!get().busy && get().chatContext.response?.simplification_available) set({ chatSimplifiedThreads: value });
  },
  chatContext: { enabled: false, topicId: "", started: false, scope: null, requestId: null, response: null, prompt: "" },
  prepareConversation(frame) {
    if (!["user.prompt", "design.prompt", "design.assembly.prompt", "design.part.prompt"].includes(frame.type) || !("prompt" in frame)) return frame;
    const c = get().chatContext;
    if (!c.enabled) return frame;
    const creationVersion = unifiedPartVersion(get());
    if (get().unifiedChat && (frame.type === "user.prompt" || (frame.type === "design.prompt" && frame.source_chat)) && creationVersion === null) throw new Error("Part capabilities are not ready.");
    const { prompt: _prompt, images: _images, message_id: _id, base_revision: _revision, ...target } = frame as Extract<ClientFrame, { type: "user.prompt" | "design.prompt" | "design.assembly.prompt" | "design.part.prompt" }>;
    const scope = JSON.stringify(target);
    const reply = c.response?.reply_to ?? null; // Keep stale ownership so the server rejects it instead of treating an answer as a new instruction.
    const control = { topic_id: c.topicId, new_topic: !c.started, reply_to: reply,
      ...(get().unifiedChat ? { version: 2 as const, choice_id: get().chatChoiceId,
        ...(creationVersion === null ? {} : { part_creation_version: creationVersion }) } : {}),
      simplified_threads: !!reply && c.scope === scope && c.response?.revision === get().sessionRevision && !!c.response?.simplification_available && get().chatSimplifiedThreads };
    set({ chatSimplifiedThreads: false, chatContext: { ...c, started: true, scope, targetKey: conversationTarget(get()), requestId: frame.message_id,
      response: null, prompt: frame.prompt, originalPrompt: reply && c.scope === scope ? c.originalPrompt ?? c.prompt : frame.prompt } });
    return { ...frame, conversation: control } as ClientFrame;
  },
  newChatTopic() {
    const s = get();
    if (s.busy || s.preview || s.draft || s.draftStarting || s.multipart.active || s.sourceLoading || s.connection !== "open") return;
    set({ chatSimplifiedThreads: false, chatContext: { enabled: s.chatContext.enabled, topicId: `topic_${nextId()}`, started: false, scope: null, requestId: null, response: null, prompt: "" }, partPromptContext: null });
    get().say({ kind: "status", text: "New conversation topic. Your design and visible chat history are unchanged." });
  },
  usePartHandoff() {
    const s = get(), name = s.chatContext.response?.handoff_name;
    if (!name || !s.partCapabilities || s.busy || s.preview || s.draft || s.draftStarting || s.multipart.active) return;
    const prompt = s.chatContext.prompt;
    get().startPartPrompt(name);
    if (get().newPartName === name) {
      const c = get().chatContext;
      set({ chatSimplifiedThreads: false, chatContext: { ...c, requestId: null, response: c.response ? { ...c.response, reply_to: null, question: null, handoff_name: null, simplification_available: false } : null } });
      window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: prompt }));
    }
  },
  conversation: [],
  selections: [],
  surfaceChecks: {},
  surfaceChecking: null,
  promptOpen: false,
  showGrid: true,
  showEdges: true,
  verify: null,
  attachments: [],
  attaching: false,
  activeLedgerIds: [],
  setActiveLedgerIds: (ids) => set({ activeLedgerIds: ids }),

  startFaceAttachment(a, b, jointId) {
    const state = get(), cap = state.assemblyCapabilities;
    const owner = state.ledgers[state.assemblyOwnerId ?? ""];
    if (!cap || cap.version < 3 || !cap.can_edit || cap.revision !== state.sessionRevision || cap.session_id !== state.sessionId
      || state.busy || state.preview || state.draft || state.draftStarting || state.connection !== "open"
      || !state.sessionId || !owner?.assembly || a === b || !state.partCapabilities?.source_context) return;
    if (![a, b].every(id => { const component = owner.assembly!.components.find(c => c.id === id);
      const source = state.ledgers[component?.sub_assembly_id ?? ""]; return source && !source.assembly; })) return;
    if (jointId && !owner.assembly.joints.some(j => j.id === jointId && j.component_a === a && j.component_b === b)) return;
    if (!requestNumericDraftDiscard(window)) return;
    set({ faceAttachment: { sessionId: state.sessionId, revision: state.sessionRevision, ownerId: cap.ledger_id,
      ownerPath: [...state.assemblyOwnerPath], capability: cap, componentA: a, componentB: b, jointId,
      step: "a", returnSource: state.selectedSourceId, returnPath: state.selectedSourcePath } });
    get().attachmentSide("a");
  },
  attachmentSide(side) {
    const state = get(), draft = state.faceAttachment;
    if (!draft || state.busy || state.preview || draft.revision !== state.sessionRevision || draft.sessionId !== state.sessionId) return;
    const cid = side === "a" ? draft.componentA : draft.componentB;
    const source = state.ledgers[draft.ownerId]?.assembly?.components.find(c => c.id === cid)?.sub_assembly_id;
    if (!source) return;
    get().selectSource(source, true, [...draft.ownerPath, cid]);
    if (get().selectedSourceId !== source) return;
    set({ faceAttachment: { ...draft, step: side }, selections: [], promptOpen: false,
      featurePromptTarget: null });
  },
  useAttachmentFace() {
    const state = get(), draft = state.faceAttachment, selection = state.selections[0];
    if (!draft || state.selections.length !== 1 || !selection?.source || !selection.surface_reference || selection.selection_error
      || selection.mode !== "face" || state.sourceLoading || state.busy || state.preview || state.connection !== "open"
      || draft.revision !== state.sessionRevision || draft.sessionId !== state.sessionId
      || selection.source.revision !== state.sessionRevision || selection.source.generation !== state.geometryGeneration) return;
    const cid = draft.step === "a" ? draft.componentA : draft.componentB;
    const source = state.ledgers[draft.ownerId]?.assembly?.components.find(c => c.id === cid)?.sub_assembly_id;
    const ref = selection.surface_reference;
    if (selection.source.ledgerId !== source || ref.source_ledger_id !== source || ref.ledger_id !== source
      || ref.component_path.length || ref.source_part_id || !["box", "cylinder"].includes(ref.feature_kind) || ref.role === "lateral_face"
      || !samePath(selection.source.componentPath, [...draft.ownerPath, cid])) return;
    set({ faceAttachment: { ...draft, [draft.step]: { reference: ref, point: [...selection.point], normal: [...selection.normal] } }, selections: [] });
    if (draft.step === "a") get().attachmentSide("b");
  },
  previewFaceAttachment() {
    const state = get(), draft = state.faceAttachment;
    if (!draft?.a || !draft.b || state.busy || state.preview || state.draft || state.draftStarting
      || state.connection !== "open" || state.sourceLoading || state.sourceRequest
      || draft.revision !== state.sessionRevision || draft.sessionId !== state.sessionId
      || assemblyOwner(state.ledgers, state.primaryLedgerId ?? "", draft.ownerPath) !== draft.ownerId) return;
    const id = `asm_${nextId()}`;
    set({ assemblyRequest: id, busy: true, phase: "Checking face attachment", interference: null,
      selections: [], promptOpen: false, featurePromptTarget: null, previewInput: null, reviseInput: null });
    socket.send({ type: "design.assembly.command", message_id: id, base_revision: state.sessionRevision,
      ledger_id: draft.ownerId, owner_path: draft.ownerPath, scope: "assembly_definition",
      operations: [...(draft.jointId ? [{ op: "remove_joint" as const, joint_id: draft.jointId }] : []),
        { op: "add_planar_attachment", component_a: draft.componentA, component_b: draft.componentB, target_a: draft.a, target_b: draft.b }] });
  },
  cancelFaceAttachment() {
    const state = get(), draft = state.faceAttachment;
    if (!draft || state.busy || state.preview) return;
    set({ faceAttachment: null, selections: [] });
    get().selectSource(state.ledgers[draft.returnSource ?? ""] ? draft.returnSource : null, true, draft.returnPath);
  },

  startIndependence(path) {
    const state = get();
    const row = assemblyRows(state.ledgers, state.primaryLedgerId ?? "").find(r => r.path === path);
    if (!row?.source || row.source.assembly || !state.sessionId || state.connection !== "open"
      || state.busy || state.preview || state.draft || state.draftStarting || state.sourceLoading || state.sourceRequest
      || state.faceAttachment || !["server", "source"].includes(state.model?.source ?? "")
      || (state.selectedSourceId ? state.selectedSourcePath?.join("/") !== path || state.selectedSourceId !== row.source.project_id : state.assemblySelection !== path)
      || !requestNumericDraftDiscard(window)) return;
    get().invalidateAssemblyPrompt();
    set({ independenceDraft: { path, session: state.sessionId, revision: state.sessionRevision },
      assemblyOwnerId: row.ownerId, assemblyOwnerPath: row.ownerPath });
    get().invalidateFeaturePrompt();
    get().discoverAssembly();
  },
  cancelIndependence() {
    if (!get().busy && !get().preview) set({ independenceDraft: null });
  },
  previewIndependent(name) {
    const state = get(), draft = state.independenceDraft, cap = state.assemblyCapabilities;
    const row = assemblyRows(state.ledgers, state.primaryLedgerId ?? "").find(r => r.path === draft?.path);
    name = name.trim();
    if (!draft || !row?.source || row.source.assembly || draft.session !== state.sessionId || draft.revision !== state.sessionRevision
      || cap?.version !== 4 || !cap.can_edit || cap.session_id !== state.sessionId || cap.revision !== state.sessionRevision
      || cap.ledger_id !== row.ownerId || !samePath(cap.owner_path, row.ownerPath)
      || state.busy || state.preview || state.draft || state.draftStarting || state.sourceLoading || state.sourceRequest
      || state.connection !== "open" || state.faceAttachment || !["server", "source"].includes(state.model?.source ?? "")
      || (state.selectedSourceId ? state.selectedSourcePath?.join("/") !== draft.path || state.selectedSourceId !== row.source.project_id : state.assemblySelection !== draft.path)
      || !name || name.length > 100 || Object.values(state.ledgers).some(l => !l.assembly && l.metadata.name.trim().toLowerCase() === name.toLowerCase())
      || !requestNumericDraftDiscard(window)) return;
    const id = `asm_${nextId()}`;
    set({ assemblyRequest: id, busy: true, phase: "Checking independent part", interference: null,
      selections: [], promptOpen: false, featurePromptTarget: null, previewInput: null, reviseInput: null });
    socket.send({ type: "design.assembly.command", message_id: id, base_revision: state.sessionRevision,
      ledger_id: row.ownerId, owner_path: row.ownerPath, scope: "occurrence",
      operations: [{ op: "make_independent", component_id: row.component.id, name }] });
  },
  discoverAssembly() {
    const state = get();
    if (!state.primaryLedgerId || state.connection !== "open") return;
    const valid = state.assemblyOwnerId && assemblyOwner(state.ledgers, state.primaryLedgerId, state.assemblyOwnerPath) === state.assemblyOwnerId;
    const ledgerId = valid ? state.assemblyOwnerId! : state.primaryLedgerId, path = valid ? state.assemblyOwnerPath : [];
    const id = nextId();
    set({ assemblyPromptCapabilities: null, assemblyPromptDiscovery: null });
    set({ assemblyCapabilities: null, assemblyDiscovery: id, assemblyOwnerId: ledgerId, assemblyOwnerPath: path });
    socket.send(state.assemblyVersion === 1 ? { type: "design.assembly.capabilities", message_id: id }
      : { type: "design.assembly.capabilities", message_id: id, version: state.assemblyVersion, ledger_id: ledgerId, owner_path: path });
  },
  editAssemblyOwner(ledgerId, path) {
    const state = get();
    if (!state.primaryLedgerId || state.assemblyVersion === 1 || state.busy || state.preview || state.draft
      || state.draftStarting || state.sourceLoading || state.sourceRequest || state.selectedSourceId
      || state.connection !== "open" || state.model?.source !== "server"
      || assemblyOwner(state.ledgers, state.primaryLedgerId, path) !== ledgerId) return;
    if (!requestNumericDraftDiscard(window)) return;
    get().invalidateAssemblyPrompt();
    set({ assemblyOwnerId: ledgerId, assemblyOwnerPath: [...path], assemblySelection: null, selections: [], promptOpen: false });
    get().discoverAssembly();
  },
  selectAssembly(path) {
    const state = get();
    if (state.busy || state.preview || state.draft || state.draftStarting || state.sourceLoading
      || state.selectedSourceId || state.connection !== "open" || state.model?.source === "local") return;
    if (path !== state.assemblySelection && !requestNumericDraftDiscard(window, true)) return;
    set({ assemblySelection: path, selections: [], promptOpen: false, independenceDraft: null });
  },
  discoverViewedAssembly() {
    const state = get();
    const row = assemblyRows(state.ledgers, state.primaryLedgerId ?? "").find(r => r.path === state.selectedSourcePath?.join("/"));
    if (!row || row.source?.project_id !== state.selectedSourceId || state.connection !== "open"
      || state.busy || state.preview || state.draft || state.draftStarting || state.sourceLoading || state.sourceRequest
      || state.faceAttachment || state.independenceDraft || state.model?.source !== "source"
      || (state.assemblyVersion === 1 && row.ownerPath.length > 0)) return;
    const sameOwner = row.ownerId === state.assemblyOwnerId && samePath(row.ownerPath, state.assemblyOwnerPath);
    if (sameOwner && (state.assemblyDiscovery || (state.assemblyCapabilities?.revision === state.sessionRevision
      && state.assemblyCapabilities.session_id === state.sessionId))) return;
    set({ assemblyOwnerId: row.ownerId, assemblyOwnerPath: row.ownerPath });
    get().discoverAssembly();
  },
  previewAssembly(operations) {
    const state = get(), cap = state.assemblyCapabilities;
    const row = state.selectedSourceId ? assemblyRows(state.ledgers, state.primaryLedgerId ?? "")
      .find(r => r.path === state.selectedSourcePath?.join("/")) : undefined;
    const viewedRename = !!row && row.source?.project_id === state.selectedSourceId && row.ownerId === cap?.ledger_id
      && samePath(row.ownerPath, state.assemblyOwnerPath) && state.model?.source === "source"
      && state.sourceView?.ledger_id === state.selectedSourceId && !state.faceAttachment && !state.independenceDraft
      && operations.length === 1 && operations[0].op === "rename_instance" && operations[0].component_id === row.component.id;
    if (!cap || (!cap.can_edit && !cap.can_initialize) || cap.session_id !== state.sessionId
      || cap.revision !== state.sessionRevision || cap.ledger_id !== state.assemblyOwnerId
      || (cap.version !== 1 && JSON.stringify(cap.owner_path) !== JSON.stringify(state.assemblyOwnerPath))
      || state.busy || state.preview || state.draft || state.draftStarting || (state.selectedSourceId && !viewedRename)
      || state.sourceLoading || state.sourceRequest || state.connection !== "open" || state.model?.source === "local"
      || (cap.can_edit && state.model?.source !== "server" && !viewedRename)
      || !operations.length || operations.length > cap.max_operations || operations.some(op => !cap.operations.includes(op.op))) return;
    if (viewedRename && !requestNumericDraftDiscard(window)) return;
    const id = `asm_${nextId()}`;
    set({ assemblyPromptTarget: null, assemblyPromptBlocked: false });
    set({ interference: null, assemblyRequest: id, busy: true, phase: "Building assembly preview", featurePromptTarget: null,
      newPartName: null, partPromptContext: null, previewInput: null, reviseInput: null });
    socket.send({ type: "design.assembly.command", message_id: id, base_revision: state.sessionRevision,
      ledger_id: cap.ledger_id, ...(cap.version !== 1 ? { owner_path: state.assemblyOwnerPath } : {}), scope: "assembly_definition", operations });
  },

  selectSource(id, preserveInput = false, componentPath) {
    const state = get();
    if (!state.partCapabilities || state.busy || state.preview || state.draft || state.draftStarting
      || state.connection !== "open" || (id && (!state.ledgers[id] || state.ledgers[id].assembly))) return;
    const path = id && state.partCapabilities.source_context
      ? componentPath ?? (preserveInput && id === state.selectedSourceId ? state.selectedSourcePath : null) : null;
    if (path && !assemblyRows(state.ledgers, state.primaryLedgerId ?? "")
      .some(row => row.path === path.join("/") && row.source?.project_id === id)) return;
    const changed = id !== state.selectedSourceId || !samePath(path, state.selectedSourcePath);
    if (state.sourceRequest && !changed) return;
    if (!preserveInput && changed && !requestNumericDraftDiscard(window)) return;
    if (changed) {
      if (!preserveInput && state.selectedSourceId && state.chatContext.started) get().newChatTopic();
      get().invalidateFeaturePrompt();
    }
    get().invalidateAssemblyPrompt();
    get().clearGeometry(true);
    const keepIndependence = preserveInput && !changed && !!state.independenceDraft;
    set({ independenceDraft: keepIndependence ? state.independenceDraft : null, faceAttachment: null, interference: null, selectedSourceId: id, selectedSourcePath: path, sourceView: null, sourceError: null, sourceContextWarning: null, assemblySelection: null,
      ...(keepIndependence ? {} : { assemblyOwnerId: state.primaryLedgerId, assemblyOwnerPath: [], assemblyCapabilities: null, assemblyDiscovery: null }),
      ...(preserveInput ? {} : { featurePromptTarget: null, newPartName: null, partPromptContext: null }) });
    if (state.sourceRequest) { set({ sourceLoading: true, sourceRequest: { ...state.sourceRequest } }); return; }
    if (!id) {
      set({ sourceLoading: false });
      socket.send({ type: "ledger.request", message_id: nextId() });
      return;
    }
    const messageId = `view_${nextId()}`;
    set({ sourceLoading: true, sourceRequest: { id: messageId, ledgerId: id, componentPath: path } });
    socket.send({ type: "design.part.view", message_id: messageId, base_revision: state.sessionRevision, ledger_id: id,
      ...(path ? { component_path: path } : {}) });
  },

  async loadSourceView(frame) {
    const state = get(), request = state.sourceRequest;
    if (!request || frame.message_id !== request.id || frame.ledger_id !== request.ledgerId
      || frame.session_id !== state.sessionId || frame.revision !== state.sessionRevision || state.connection !== "open") return;
    if (!samePath(frame.component_path, request.componentPath)) return;
    if (state.selectedSourceId !== frame.ledger_id || !samePath(state.selectedSourcePath, request.componentPath)) {
      set({ sourceRequest: null, sourceLoading: false });
      get().selectSource(state.selectedSourceId, true);
      return;
    }
    const current = () => get().sourceRequest === request && get().sessionId === frame.session_id
      && get().sessionRevision === frame.revision && get().selectedSourceId === frame.ledger_id
      && samePath(get().selectedSourcePath, request.componentPath)
      && get().connection === "open" && !get().preview;
    try {
      const read = async (url: string) => {
        const response = await fetch(url);
        if (!response.ok) throw new Error("Source view expired. Select the part again.");
        return response.arrayBuffer();
      };
      if (!frame.empty) {
        if (!frame.glb_url) throw new Error("Source geometry is unavailable.");
        let warning = frame.context_warning ?? null;
        const contextRead = frame.context_glb_url && frame.source_to_project && frame.component_path
          ? read(frame.context_glb_url).then(glb => ({ glb, sourceToProject: frame.source_to_project!, componentPath: frame.component_path! }))
            .catch(() => { warning = "Assembly context is unavailable. Showing the part alone; select it again to retry."; return undefined; })
          : undefined;
        const [glb, step, context] = await Promise.all([read(frame.glb_url), frame.step_url ? read(frame.step_url) : undefined, contextRead]);
        if (!current()) return;
        set({ sourceContextWarning: warning });
        await get().onGeometry({ revision: frame.revision, glb, step, source: "source", context });
      } else if (current()) get().clearGeometry();
      if (current()) set({ sourceView: frame, sourceError: null });
    } catch (error) {
      if (current()) set({ sourceError: error instanceof Error ? error.message : "Could not load source." });
    } finally {
      if (get().sourceRequest?.id === request.id) {
        const desired = get().selectedSourceId, replaced = get().sourceRequest !== request;
        set({ sourceRequest: null, sourceLoading: false });
        if (desired !== frame.ledger_id || !samePath(get().selectedSourcePath, request.componentPath) || replaced) get().selectSource(desired, true);
      }
    }
  },

  createPart(name, operations) {
    const state = get();
    if (!state.partCapabilities || state.sourceLoading || state.busy || state.preview || state.draft
      || state.draftStarting || state.connection !== "open" || !name.trim() || !operations.length) return;
    if (operations.some(op => op.op === "add_gear" && ((state.partCapabilities?.version !== 2 && state.partCapabilities?.version !== 3) || !state.gearCapabilities)
      || op.op === "add_revolve" && ((state.partCapabilities?.version !== 2 && state.partCapabilities?.version !== 3) || !state.capabilities?.revolve))) return;
    const messageId = `part_${nextId()}`;
    set({ interference: null, partRequest: messageId, busy: true, phase: "Building new part preview", previewInput: null });
    socket.send({ type: "design.part.create", message_id: messageId, base_revision: state.sessionRevision,
      name: name.trim(), operations, ...(state.partCapabilities.version >= 2 ? { creation_version: 2 } : {}) });
  },

  renamePart(ledgerId, name) {
    const state = get(), source = state.ledgers[ledgerId], trimmed = name.trim();
    if (state.partCapabilities?.rename_source !== true || state.sourceLoading || state.sourceRequest
      || state.busy || state.preview || state.draft || state.draftStarting || state.connection !== "open"
      || state.model?.source === "local" || !source || source.assembly || !source.features.length
      || !trimmed || trimmed.length > 100 || trimmed === source.metadata.name) return;
    const messageId = `part_${nextId()}`;
    set({ interference: null, partRequest: messageId, busy: true, phase: "Previewing part name", previewInput: null });
    socket.send({ type: "design.part.rename", message_id: messageId, base_revision: state.sessionRevision,
      ledger_id: ledgerId, name: trimmed });
  },

  startPartPrompt(name) {
    if (multipartBlocksPrompt(get())) return;
    const state = get();
    if (state.faceAttachment || state.sourceLoading || state.busy || state.preview || state.draft || state.draftStarting) return;
    if (!requestNumericDraftDiscard(window)) return;
    set({ newPartName: name?.trim() || null, partPromptContext: null, featurePromptTarget: null, featurePromptBlocked: false, selections: [], assemblyPromptTarget: null, assemblyPromptBlocked: false });
    window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
  },

  submitPartPrompt(text) {
    if (multipartBlocksPrompt(get())) return false;
    const state = get(), answer = text.trim();
    if (!state.partCapabilities || !state.newPartName || !state.agentsAvailable || state.sourceLoading
      || state.busy || state.preview || state.draft || state.draftStarting || state.connection !== "open"
      || !answer || answer.length > state.limits.max_prompt_chars) return false;
    const version = state.partCapabilities.version >= 2 && state.gearCapabilities && state.capabilities?.revolve
      ? state.partCapabilities.version === 3 && state.patternCapabilities ? 3 : 2 : 1;
    const previous = state.chatContext.enabled ? null : state.partPromptContext;
    if (previous?.question && (previous.sessionId !== state.sessionId || previous.revision !== state.sessionRevision
      || previous.name !== state.newPartName || previous.version !== version)) {
      set({ partPromptContext: null });
      get().say({ kind: "error", text: "The part request changed. Please send the complete part description again." });
      return false;
    }
    const replying = !!previous?.question;
    const prompt = replying ? `Original request:\n${previous.prompt}\n\nQuestion:\n${previous.question}\n\nAnswer:\n${answer}` : answer;
    if (prompt.length > state.limits.max_prompt_chars || (replying && previous.turns >= 4)) {
      get().say({ kind: "error", text: "This clarification has reached its limit. Shorten your answer, or cancel creation mode and start with a shorter complete description." });
      return false;
    }
    const messageId = `part_${nextId()}`;
    if (!socket.sendWhenOpen({ type: "design.part.prompt", message_id: messageId, base_revision: state.sessionRevision,
      name: state.newPartName, prompt, ...(version >= 2 ? { creation_version: version } : {}),
      images: state.attachments.map(({ media_type, data, name }) => ({ media_type, data, name })) })) return false;
    set({ interference: null, partRequest: messageId, busy: true, phase: "Interpreting new part",
      partPromptContext: state.chatContext.enabled ? null : { requestId: messageId, sessionId: state.sessionId, revision: state.sessionRevision,
        name: state.newPartName, version, prompt, question: null, turns: replying ? previous.turns + 1 : 1 },
      previewInput: { selections: [], attachments: state.attachments, activeLedgerIds: state.activeLedgerIds,
        newPartName: state.newPartName } });
    get().say({ kind: "user", text: `New part ${state.newPartName}: ${answer}`, images: state.attachments.map(a => a.previewUrl) });
    return true;
  },

  say: (item) => {
    if (item.kind === "error") {
      socket.sendLog("error", `UI Message: ${item.text}`);
    }
    set((s) => ({ conversation: [...s.conversation, { ...item, id: nextId() }] }));
  },

  async bootKernel() {
    if (get().kernel.state !== "cold") return;
    set({ kernel: { state: "booting" } });
    socket.sendLog("info", "Booting OCCT kernel");
    try {
      const info = await occt.boot();
      set({ kernel: { state: "ready", bootMs: Math.round(info.bootMs) } });
      socket.sendLog("info", "OCCT kernel booted successfully", { bootMs: info.bootMs });
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      set({ kernel: { state: "failed", error: message } });
      socket.sendLog("error", "OCCT kernel boot failed", { error: message });
      // Not fatal: the server's spatial probe is authoritative anyway, and the
      // kernel is only a latency cache in front of it (ARCHITECTURE.md Â§4).
      get().say({
        kind: "status",
        text: `occt-wasm unavailable (${message}). Face picking falls back to the server.`,
      });
    }
  },

  connect() {
    socket.connect(
      {
        preparePrompt: frame => get().prepareConversation(frame),
        onState: (state, detail) => {
          if (state !== "open" && (get().draft || get().draftStarting)) {
            if (get().preview?.draft_id) {
              get().clearGeometry();
              set({ preview: null, previewLoading: false, previewError: null });
            }
            get().say({ kind: "status", text: "Connection changed. The unfinished sketch was discarded; your accepted design is preserved." });
            set({ draft: null, draftProposal: null, draftEntityId: null, draftFocus: null, draftRequest: null, draftStarting: false, draftError: null, busy: false, phase: null });
          }
          if (state !== "open") {
            if (get().chatContext.started) get().say({ kind: "status", text: "Connection changed. Conversation context was cleared; your accepted design is preserved." });
            set({ chatSimplifiedThreads: false, chatContext: { enabled: false, topicId: "", started: false, scope: null, requestId: null, response: null, prompt: "" } });
            const m = get().multipart;
            if (m.active) set({ multipart: { ...emptyMultipart(), active: true, brief: m.brief, mode: m.mode,
              error: "Connection changed. Review a fresh plan before generating." }, ...(m.request ? { busy: false, phase: null } : {}) });
            get().invalidateFeaturePrompt();
            set({ explicitSourceScope: false });
            set({ interference: null, sourceFaceAvailable: false, sourceChatAvailable: false });
            if (get().assemblyPromptRequest) set({ busy: false, phase: null });
            get().invalidateAssemblyPrompt();
            surfaceRequest++;
            if (get().selectedSourceId) get().clearGeometry();
            set({ assemblyCapabilities: null, assemblyDiscovery: null, assemblyRequest: null, assemblySelection: null,
              assemblyOwnerId: null, assemblyOwnerPath: [], assemblyVersion: 4, faceAttachment: null,
              independenceDraft: null, independenceApply: null, independentResult: null,
              partCapabilities: null, partDiscovery: null, partVersion: 3, partRequest: null, newPartName: null, partPromptContext: null,
              selectedSourceId: null, selectedSourcePath: null, sourceContextWarning: null, sourceRequest: null, sourceView: null, sourceLoading: false, sourceError: null });
          }
          if (state !== "open") previewRequest++;
          set({ connection: state, connectionDetail: detail ?? "",
            ...(state !== "open" ? { surfaceChecks: {}, surfaceChecking: null, capabilities: null, capabilityRequest: null, patternCapabilities: null, patternDiscovery: null, gearCapabilities: null, gearDiscovery: null,
              featurePromptAvailable: false, featurePromptDiscovery: null, featurePromptRequest: null, featurePromptTarget: null } : {}) });
        },
        onFrame: (frame) => get().onFrame(frame),
        onGeometry: (payload) => void get().onGeometry(payload),
      },
      { sessionId: get().sessionId },
    );
  },

  onFrame(frame) {
    if (frame.type === "design.multipart.planning.status" && frame.phase === "thinking" && frame.assistant_mode) {
      const s = get();
      if (s.connection !== "open" || s.multipart.active || frame.message_id !== s.chatContext.requestId) return;
      set({ multipart: { ...emptyMultipart(), active: true, mode: frame.assistant_mode, brief: s.chatContext.originalPrompt ?? s.chatContext.prompt,
        request: { id: frame.message_id, kind: "prompt" }, phase: "planning" },
        busy: true, phase: "Planning parts and assembly" });
      window.dispatchEvent(new Event("cadenza:multipart"));
      return;
    }
    const mp = get().multipart;
    const mpId = "message_id" in frame ? frame.message_id : null;
    if (frame.type.startsWith("design.multipart.") || mpId?.startsWith("mp_") || (mp.request && mpId === mp.request.id)) {
      const s = get();
      if (!mp.active || s.connection !== "open") return;
      if (mpId === mp.discovery) {
        if (frame.type === "design.multipart.prompt.capabilities" && frame.primary_ledger_id === s.primaryLedgerId
          && frame.base_revision === s.sessionRevision)
          set({ multipart: { ...mp, discovery: null, capabilities: frame, error: null } });
        else if (frame.type === "error") set({ multipart: { ...mp, discovery: null, error: "Multipart planning is unavailable on this server." } });
        return;
      }
      if (mpId === mp.cancelId && frame.type === "error") {
        // Publication can win the cancellation race. Keep the resulting preview cancellable.
        set({ multipart: { ...mp, cancelId: null, phase: s.preview ? "preview" : mp.request?.kind === "generate" ? "generating" : mp.phase,
          error: frame.message } });
        return;
      }
      if (!mp.request || mpId !== mp.request.id) return;
      if (frame.type === "design.multipart.plan") {
        if (frame.primary_ledger_id !== s.primaryLedgerId || frame.base_revision !== s.sessionRevision
          || !["prompt", "revise", "generate"].includes(mp.request.kind)
          || (mp.request.kind !== "prompt" && frame.revised_from !== mp.response?.plan_id)
          || (mp.request.kind === "generate" && (frame.result.kind !== "ready" || !frame.result.conflict))) return;
        set({ multipart: { ...mp, mountingHandoff: undefined, response: frame.result.kind === "unsupported" ? null : frame, request: null, cancelId: null,
          phase: frame.result.kind === "unsupported" ? "failed" : frame.result.kind, error: frame.result.kind === "unsupported" ? frame.result.reason : null },
          busy: false, phase: null });
        get().say({ kind: "assistant", text: frame.result.kind === "clarification" ? frame.result.question
          : frame.result.kind === "unsupported" ? frame.result.reason : frame.result.conflict?.question ?? "Your parts and assembly plan is ready. Open Plan to review it before generating." });
        if (!mp.capabilities && frame.result.kind === "ready" && !frame.result.fixed_geometry) get().discoverMultipart();
        return;
      }
      if (frame.type === "design.multipart.planning.status" || frame.type === "design.multipart.status") {
        if (frame.phase === "discarded") {
          get().clearAttachments(); set({ multipart: emptyMultipart(), busy: false, phase: null });
        } else if (frame.phase === "cancelled" || frame.phase === "failed") {
          set({ multipart: { ...mp, request: null, cancelId: null, phase: mp.response?.result.kind === "clarification" ? "clarification" : "failed",
            response: mp.request.kind === "generate" ? null : mp.response,
            error: frame.phase === "cancelled" ? "Work cancelled. The accepted project is unchanged." : mp.error ?? "The operation failed. Review a new request." }, busy: false, phase: null });
        } else if (frame.type === "design.multipart.status") {
          set({ multipart: { ...mp, request: { ...mp.request, started: true } },
            phase: frame.phase === "building_source" ? `Building ${frame.source_name || "part"} (${frame.completed_sources}/${frame.total_sources})`
            : frame.phase === "building_assembly" ? "Building assembly" : frame.phase === "verifying" ? "Checking geometry" : "Preparing multipart preview" });
        }
        return;
      }
      if (frame.type === "design.preview" && mp.request.kind === "generate") {
        set({ multipart: { ...mp, phase: "preview", request: null, response: null }, previewInput: null, reviseInput: null,
          selectedSourceId: null, selectedSourcePath: null, sourceRequest: null, sourceView: null, sourceLoading: false });
        void get().loadPreview(frame); return;
      }
      if (frame.type === "error" || frame.type === "geometry.failed") {
        const retain = mp.request.kind === "revise" || (mp.request.kind === "prompt" &&
          (mp.response?.result.kind === "clarification" || (mp.response?.result.kind === "ready" && mp.response.result.can_refine)))
          || (mp.request.kind === "generate" && !mp.request.started && frame.code === "BUSY");
        const missing = frame.code === "REVISION_CONFLICT" || (frame.code === "BAD_MESSAGE" && mp.request.kind === "discard");
        set({ multipart: { ...mp, request: null, cancelId: null, response: missing || !retain ? null : mp.response,
          phase: missing ? "stale" : retain && mp.response?.result.kind === "ready" ? "ready" : retain ? "clarification" : "failed", error: frame.message },
          busy: false, phase: null });
        get().say({ kind: "error", text: frame.message, error: { code: frame.code, requestId: frame.message_id } });
        return;
      }
      return;
    }
    if (mp.request && ["agent.status", "agent.message", "design.preview", "geometry.failed"].includes(frame.type)) return;
    // Optional edge discovery must never release another operation's busy state.
    if (frame.type === "error" && frame.message_id?.startsWith("edge")) {
      const state = get();
      if (frame.message_id === state.postBoreDiscovery) set({postBoreDiscovery:null,postBoreAvailable:false});
      if (frame.message_id === state.hollowBossDiscovery) set({ hollowBossDiscovery: null, hollowBossAvailable: false });
      if (frame.message_id === state.hollowHoleDiscovery) set({ hollowHoleDiscovery: null, hollowHoleAvailable: false });
      if (frame.message_id === state.hollowDiscovery) set({ hollowDiscovery: null, hollowAvailable: false });
      if (frame.message_id === state.chamferDiscovery) set({ chamferDiscovery: null, chamferAvailable: false });
      if (frame.message_id === state.edgeDiscovery) {
        if (state.connection === "open" && state.edgeVersion > 1 && frame.code === "BAD_MESSAGE") {
          const messageId = `edgecap_${nextId()}`;
          const version = state.edgeVersion === 7 ? 6 : state.edgeVersion === 6 ? 5 : state.edgeVersion === 5 ? 4 : state.edgeVersion === 4 ? 3 : state.edgeVersion === 3 ? 2 : 1;
          set({ edgeVersion: version, edgeDiscovery: messageId, edgeAvailable: false });
          socket.send({ type: "design.edge.capabilities", message_id: messageId, ...(version > 1 ? { version } : {}) });
        } else set({ edgeDiscovery: null, edgeAvailable: false });
      }
      if (frame.message_id === state.edgeView?.id) set({ edgeView: { ...state.edgeView, loading: false, error: frame.message } });
      return;
    }
    if (["agent.status", "agent.message", "design.preview", "error", "geometry.failed"].includes(frame.type)) {
      const id = "message_id" in frame ? frame.message_id : null;
      const state = get();
      const assemblyPrompt = state.assemblyPromptRequest;
      if (id?.startsWith("gearcap_") && (id !== state.gearDiscovery || state.connection !== "open")) return;
      if (id?.startsWith("partcap_") && (id !== state.partDiscovery || state.connection !== "open")) return;
      if (assemblyPrompt && frame.type !== "error" && id !== assemblyPrompt.id) return;
      if (id?.startsWith("e3cap_") && (id !== state.assemblyPromptDiscovery || state.connection !== "open")) return;
      if (id?.startsWith("e3_") && (!assemblyPrompt || id !== assemblyPrompt.id || state.connection !== "open"
        || assemblyPrompt.session !== state.sessionId || assemblyPrompt.revision !== state.sessionRevision
        || assemblyPrompt.context !== state.assemblyPromptTarget)) return;
      if (assemblyPrompt && id && id !== assemblyPrompt.id && ![state.assemblyPromptDiscovery, state.assemblyDiscovery,
        state.partDiscovery, state.featurePromptDiscovery, state.gearDiscovery, state.patternDiscovery, state.capabilityRequest].includes(id)) return;
      if (id?.startsWith("asm_") && (id !== state.assemblyRequest || state.connection !== "open")) return;
      if (id?.startsWith("part_") && (id !== state.partRequest || state.connection !== "open")) return;
      if (id?.startsWith("view_") && (id !== state.sourceRequest?.id || state.connection !== "open")) return;
      if (id?.startsWith("b3_") && (id !== state.featurePromptRequest || state.connection !== "open")) return;
      if (state.assemblyRequest && id && id !== state.assemblyRequest && id !== state.assemblyDiscovery
        && id !== state.partDiscovery && id !== state.featurePromptDiscovery && id !== state.gearDiscovery && id !== state.patternDiscovery
        && id !== state.capabilityRequest && id !== state.assemblyPromptDiscovery) return;
      if (state.partRequest && id && id !== state.partRequest && id !== state.partDiscovery
        && id !== state.featurePromptDiscovery && id !== state.gearDiscovery && id !== state.patternDiscovery && id !== state.capabilityRequest && id !== state.assemblyDiscovery && id !== state.assemblyPromptDiscovery) return;
      if (state.featurePromptRequest && id && id !== state.featurePromptRequest
        && id !== state.featurePromptDiscovery && id !== state.capabilityRequest && id !== state.gearDiscovery && id !== state.patternDiscovery && id !== state.partDiscovery && id !== state.assemblyDiscovery && id !== state.assemblyPromptDiscovery) return;
    }
    switch (frame.type) {
      case "conversation.state": {
        const c = get().chatContext;
        if (frame.session_id !== get().sessionId || frame.topic_id !== c.topicId || frame.message_id !== c.requestId || frame.revision !== get().sessionRevision || get().connection !== "open") break;
        set({ chatContext: { ...c, response: frame } });
        if (get().unifiedChat && frame.question) {
          // A failed answer can restore the original question under the retry response's message ID.
          const requestId = frame.reply_to ?? frame.message_id;
          const clarification = { ...frame, message_id: requestId };
          const existing = get().conversation.some(item => item.kind === "assistant" && item.requestId === requestId);
          if (!existing) get().say({ kind: "assistant", requestId, text: frame.question, clarification });
          else set({ conversation: get().conversation.map(item => item.kind === "assistant" && item.requestId === requestId
            ? { ...item, text: frame.question!, clarification } : item) });
        }
        if (frame.question) window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
        break;
      }
      case "session.ready":
        set({ unifiedChat: !!frame.unified_chat, chatChoiceId: null });
        set({ chatSimplifiedThreads: false, chatContext: { enabled: frame.conversation_version === 1, topicId: `topic_${nextId()}`, started: false, scope: null, requestId: null, response: null, prompt: "" } });
        set({ multipart: emptyMultipart() });
        get().invalidateFeaturePrompt();
        set({ explicitSourceScope: false });
        set({ interference: null, sourceFaceAvailable: false, sourceChatAvailable: false });
        get().invalidateAssemblyPrompt();
        set({ assemblyCapabilities: null, assemblyDiscovery: null, assemblyRequest: null, assemblySelection: null,
          assemblyOwnerId: null, assemblyOwnerPath: [], assemblyVersion: 4, faceAttachment: null,
          independenceDraft: null, independenceApply: null, independentResult: null });
        set({ primaryLedgerId: frame.primary_ledger_id ?? null, partCapabilities: null, partDiscovery: null, partVersion: 3,
          partRequest: null, newPartName: null, partPromptContext: null, selectedSourceId: null, selectedSourcePath: null, sourceContextWarning: null, sourceRequest: null,
          sourceView: null, sourceLoading: false, sourceError: null });
        set({ capabilities: null, capabilityRequest: null, featurePromptAvailable: false, patternCapabilities: null, patternDiscovery: null, gearCapabilities: null, gearDiscovery: null,
          featurePromptDiscovery: null, featurePromptRequest: null, featurePromptTarget: null });
        if (get().draft) get().say({ kind: "status", text: "Session restored. The unfinished sketch was discarded; accepted geometry is preserved." });
        set({ draft: null, draftProposal: null, draftEntityId: null, draftFocus: null, draftRequest: null, draftStarting: false, draftError: null });
        previewRequest++;
        set({ preview: null, previewLoading: false, previewError: null, previewInput: null, reviseInput: null });
        get().clearGeometry();
        set({
          sessionId: frame.session_id,
          sessionRevision: frame.revision ?? 0,
          canUndo: frame.can_undo ?? false,
          canRedo: frame.can_redo ?? false,
          projectName: frame.project_name ?? "Untitled Part",
          savedRevision: frame.saved_revision ?? null,
          activeLedgerIds: Object.keys(frame.store),
          busy: false,
          ledgers: frame.store,
          // MERGED over the defaults, not substituted for them. A server one
          // deploy behind sends a `limits` object missing the newer keys, and
          // substituting wholesale left `max_images` undefined â€” which then
          // became `slice(0, NaN)` and silently discarded every upload.
          limits: { ...DEFAULT_LIMITS, ...(frame.limits ?? {}) },
          agentsAvailable: frame.agents_available !== false,
          phase: null,
        });
        {
          const messageId = nextId();
          set({ capabilityRequest: messageId, capabilityVersion: 3 });
          socket.send({ type: "design.capabilities", message_id: messageId, version: 3 });
        }
        get().discoverAssembly();
        if (frame.agents_available === false) {
          get().say({
            kind: "error",
            text: "No AI provider is configured on the server, so prompts will be refused. Set ANTHROPIC_API_KEY in cadenza/.env and restart it.",
          });
        }
        break;

      case "design.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId
          || frame.message_id !== get().capabilityRequest) break;
        set({ capabilityRequest: null, capabilities: frame.version <= get().capabilityVersion && ((frame.version === 1 && frame.revolve === undefined) || ((frame.version === 2
            || frame.version === 3 && JSON.stringify(frame.revolve_edges) === '["prepare_revolve_edges","update_revolve_corners"]')
          && frame.revolve?.axis === "+Y" && frame.revolve.profile_plane === "XY"
          && frame.revolve.angle_unit === "deg" && frame.revolve.max_vertices === 64
          && JSON.stringify(frame.revolve.operations) === '["add_revolve","update_revolve"]')) && frame.scope === "source"
          && frame.length_unit === "mm" && Array.isArray(frame.features)
          && frame.features.every(c => Array.isArray(c.dimensions) && Array.isArray(c.origin_axes)
            && Array.isArray(c.create_operations) && typeof c.suppress === "boolean" && typeof c.remove === "boolean") ? frame : null });
        if (get().capabilities) {
          const messageId = nextId();
          set({ featurePromptDiscovery: messageId });
          socket.send({ type: "design.prompt.capabilities", message_id: messageId });
          const partId = `partcap_${nextId()}`;
          set({ partDiscovery: partId, partVersion: 3 });
          socket.send({ type: "design.part.capabilities", message_id: partId, version: 3 });
          const gearId = `gearcap_${nextId()}`;
          set({ gearDiscovery: gearId });
          socket.send({ type: "design.gear.capabilities", message_id: gearId });
          const edgeId = `edgecap_${nextId()}`;
          set({ edgeDiscovery: edgeId, edgeVersion: 7 });
          socket.send({ type: "design.edge.capabilities", message_id: edgeId, version: 7 });
          const chamferId = `chamfercap_${nextId()}`;
          set({ chamferDiscovery: chamferId });
          socket.send({ type: "design.chamfer.capabilities", message_id: chamferId });
          const boreId = nextId(); set({postBoreDiscovery:boreId});
          socket.send({type:"design.post_bore.capabilities",message_id:boreId});
          const bossId = nextId(); set({hollowBossDiscovery:bossId});
          socket.send({type:"design.hollow_boss.capabilities",message_id:bossId});
          const floorId = nextId(); set({hollowHoleDiscovery:floorId});
          socket.send({type:"design.hollow_hole.capabilities",message_id:floorId});
          const hollowId = nextId(); set({hollowDiscovery:hollowId});
          socket.send({type:"design.hollow.capabilities",message_id:hollowId});
          const patternId = nextId();
          set({ patternDiscovery: patternId });
          socket.send({ type: "design.pattern.capabilities", message_id: patternId });
        }
        break;

      case "design.post_bore.capabilities": {
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().postBoreDiscovery)
          set({postBoreDiscovery:null,postBoreAvailable:frame.version===1 && frame.max_bores===16 && frame.one_per_post===true && frame.preserves_floor===true
            && JSON.stringify(frame.operations)==='["add_hollow_post_bore","update_hollow_post_bore"]' && JSON.stringify(frame.modes)==='["blind","to_floor"]' && JSON.stringify(frame.owner_kinds)==='["hollow_floor_boss"]'});
        break;
      }
      case "design.hollow_boss.capabilities": {
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().hollowBossDiscovery)
          set({hollowBossDiscovery:null,hollowBossAvailable:frame.version===1 && frame.mode==="solid_floor_post" && frame.max_posts===16
            && JSON.stringify(frame.operations)==='["add_hollow_floor_boss","update_hollow_floor_boss"]' && JSON.stringify(frame.source_kinds)==='["box","cylinder"]'});
        break;
      }
      case "design.hollow_hole.capabilities": {
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().hollowHoleDiscovery)
          set({hollowHoleDiscovery:null,hollowHoleAvailable:frame.version===1 && frame.mode==="through_floor" && frame.max_holes===16
            && JSON.stringify(frame.operations)==='["add_hollow_floor_hole","update_hollow_floor_hole"]' && JSON.stringify(frame.source_kinds)==='["box","cylinder"]'});
        break;
      }
      case "design.hollow.capabilities": {
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().hollowDiscovery)
          set({hollowDiscovery:null,hollowAvailable:frame.version===1 && frame.direction==="inward" && frame.max_openings===1
            && JSON.stringify(frame.operations)==='["add_hollow","update_hollow"]' && JSON.stringify(frame.source_kinds)==='["box","cylinder"]'});
        break;
      }
      case "design.chamfer.capabilities": {
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().chamferDiscovery)
          set({ chamferDiscovery: null, chamferAvailable: frame.version === 1 && frame.mode === "equal_distance" && JSON.stringify(frame.operations) === '["chamfer"]' });
        break;
      }
      case "design.edge.capabilities":
        if (get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === get().edgeDiscovery)
          set({ edgeDiscovery: null, edgeVersion: frame.version === 7 ? 7 : frame.version === 6 ? 6 : frame.version === 5 ? 5 : frame.version === 4 ? 4 : frame.version === 3 ? 3 : frame.version === 2 ? 2 : 1,
            edgeAvailable: frame.version <= get().edgeVersion && (frame.version === 1 || frame.version === 2 && JSON.stringify(frame.reference_versions) === '[1,2]'
              && JSON.stringify(frame.pattern_classes) === '["linear_row","circular_full"]'
              || (frame.version === 3 && JSON.stringify(frame.reference_versions) === '[1,2,3]'
                || (frame.version === 5 && JSON.stringify(frame.reference_versions) === '[1,2,3,4,5]'
                  || frame.version === 6 && JSON.stringify(frame.reference_versions) === '[1,2,3,4,5,6]'
                    && frame.rectangular_rims?.selection === 'complete_perimeter'
                    && JSON.stringify(frame.rectangular_rims.operations) === '["chamfer"]'
                  || frame.version === 7 && JSON.stringify(frame.reference_versions) === '[1,2,3,4,5,6,7]'
                    && frame.rectangular_rims?.selection === 'complete_perimeter'
                    && JSON.stringify(frame.rectangular_rims.operations) === '["fillet","chamfer"]')
                  && JSON.stringify(frame.hollow_classes) === '["cup_rims","floor_hole_openings","post_tops","post_bore_entrances"]'
                  && frame.max_hollow_finishes === 8 && JSON.stringify(frame.revolve_classes) === '["rectilinear_full"]'
                || frame.version === 4 && JSON.stringify(frame.reference_versions) === '[1,2,3,4]'
                  && JSON.stringify(frame.revolve_classes) === '["rectilinear_full"]')
              && JSON.stringify(frame.pattern_classes) === '["linear_row","circular_full"]'
              && JSON.stringify(frame.profile_classes) === '["rectangle","circle"]')
              && JSON.stringify(frame.curves) === '["line","circle"]' && JSON.stringify(frame.operations) === '["fillet"]' });
        break;
      case "design.edge.candidates": {
        const view = get().edgeView;
        if (view && get().connection === "open" && frame.session_id === get().sessionId && frame.message_id === view.id
          && frame.base_revision === get().sessionRevision && frame.ledger_id === view.ledgerId && view.key === edgeViewKey(get()))
            set({ edgeView: { ...view, loading: false,
              candidates: frame.candidates.every(c => [1, 2, 3, 4, 5, 6, 7].includes(c.reference.version) && c.reference.version <= get().edgeVersion) ? frame.candidates : [],
              error: frame.candidates.some(c => ![1, 2, 3, 4, 5, 6, 7].includes(c.reference.version) || c.reference.version > get().edgeVersion) ? "Unsupported edge reference version. Reconnect and select again." : null } });
        break;
      }
      case "design.prompt.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId
          || frame.message_id !== get().featurePromptDiscovery) break;
        set({ sourceChatAvailable: frame.version === 1 && frame.scope === "source" && frame.max_operations === 32 && frame.source_chat === true,
          explicitSourceScope: frame.version === 1 && frame.scope === "source" && frame.max_operations === 32 && frame.explicit_source_scope === true,
          sourceFaceAvailable: frame.source_faces === true, featurePromptDiscovery: null, featurePromptAvailable: frame.version === 1
          && frame.scope === "source" && frame.max_operations === 32 });
        break;

      case "design.gear.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId || frame.message_id !== get().gearDiscovery) break;
        set({ gearDiscovery: null, gearCapabilities: frame.version === 1 && frame.scope === "source"
          && frame.length_unit === "mm" && frame.axis === "+Z" && frame.additive_only === true
          && frame.teeth_min === 3 && frame.teeth_max === 128 && frame.max_active_gears === 1
          && JSON.stringify(frame.operations) === '["add_gear","update_gear"]' ? frame : null });
        break;
      case "design.pattern.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId || frame.message_id !== get().patternDiscovery) break;
        set({ patternDiscovery: null, patternCapabilities: frame.version === 1 && frame.scope === "source"
          && frame.radius_mode === "seed_position" && frame.count_min === 2 && frame.count_max === 32 && frame.copy_budget === 128
          && JSON.stringify(frame.operations) === JSON.stringify(["add_linear_pattern", "add_circular_pattern", "update_linear_pattern", "update_circular_pattern"])
          && JSON.stringify(frame.seed_kinds) === JSON.stringify(["box", "cylinder", "hole"])
          && JSON.stringify(frame.directions) === JSON.stringify(["+x", "-x", "+y", "-y", "+z", "-z"]) ? frame : null });
        break;

      case "design.assembly.prompt.capabilities":
        if (get().connection !== "open" || frame.message_id !== get().assemblyPromptDiscovery
          || frame.session_id !== get().sessionId || frame.revision !== get().sessionRevision
          || frame.ledger_id !== get().assemblyOwnerId || (get().assemblyCapabilities?.version ?? 1) < 2
          || JSON.stringify(frame.owner_path) !== JSON.stringify(get().assemblyOwnerPath)) break;
        set({ assemblyPromptDiscovery: null, assemblyPromptCapabilities: frame.version === 1 && frame.max_operations === 16
          && typeof frame.available === "boolean" && typeof frame.vision_available === "boolean"
          && JSON.stringify(frame.target_modes) === JSON.stringify(["definition", "instance", "attachment"]) ? frame : null });
        break;
      case "design.assembly.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId || frame.revision !== get().sessionRevision
          || frame.ledger_id !== get().assemblyOwnerId || frame.message_id !== get().assemblyDiscovery
          || frame.version !== get().assemblyVersion
          || (frame.version !== 1 && JSON.stringify(frame.owner_path) !== JSON.stringify(get().assemblyOwnerPath))) break;
        set({ assemblyDiscovery: null, assemblyCapabilities: frame.max_operations === 16
          && frame.max_components === 32 && frame.max_leaves === 128 && frame.max_depth === 8
          && typeof frame.can_initialize === "boolean" && typeof frame.can_edit === "boolean"
          && JSON.stringify(frame.operations) === JSON.stringify(["initialize_assembly", "add_instance", "duplicate_instance",
            "set_instance_placement", "rename_instance", "remove_instance", ...(frame.version !== 1 ? ["add_rigid_joint", "remove_joint", "create_subassembly"] : []), ...(frame.version >= 3 ? ["add_planar_attachment"] : []), ...(frame.version === 4 ? ["make_independent"] : [])])
          && (frame.version === 1 || (frame.max_subassemblies === 8 && frame.max_initial_children === 16)) ? frame : null });
        if ((get().assemblyCapabilities?.version ?? 1) >= 2) {
          const id = `e3cap_${nextId()}`; set({ assemblyPromptDiscovery: id, assemblyPromptCapabilities: null });
          socket.send({ type: "design.assembly.prompt.capabilities", message_id: id,
            base_revision: get().sessionRevision, ledger_id: frame.ledger_id, owner_path: get().assemblyOwnerPath });
        }
        break;
      case "design.part.capabilities":
        if (get().connection !== "open" || frame.session_id !== get().sessionId || frame.message_id !== get().partDiscovery) break;
        set({ partDiscovery: null, partCapabilities: frame.version === get().partVersion && frame.source_view === true
          && (frame.version !== 3 || (frame.local_references === true && frame.max_pattern_copies === 128
            && JSON.stringify(frame.pattern_operations) === JSON.stringify(["add_linear_pattern", "add_circular_pattern"])))
          && frame.max_sources === 32 && frame.max_operations === 32
          && JSON.stringify(frame.starter_kinds) === JSON.stringify(frame.version >= 2 ? ["box", "cylinder", "revolve", "gear"] : ["box", "cylinder"]) ? frame : null });
        break;
      case "design.part.view_ready":
        void get().loadSourceView(frame);
        break;
      case "agent.status":
        set({ interference: null, busy: true, phase: frame.detail ? `${frame.phase}: ${frame.detail}` : frame.phase });
        if (frame.phase === "done") set({ busy: false, phase: null,
          ...(frame.message_id === get().assemblyPromptRequest?.id ? { assemblyPromptRequest: null } : {}),
          ...(frame.message_id === get().partRequest ? { partRequest: null,
            ...(!get().partPromptContext?.question ? { partPromptContext: null } : {}) } : {}),
          ...(frame.message_id === get().featurePromptRequest ? { featurePromptRequest: null } : {}) });
        break;

      case "agent.message":
        if (get().unifiedChat && get().conversation.some(item => item.kind === "assistant" && item.requestId === frame.message_id && item.clarification)) break;
        if (frame.message_id === get().partRequest && get().partPromptContext?.requestId === frame.message_id) {
          const context = get().partPromptContext!;
          set({ partPromptContext: frame.needs_clarification ? { ...context, question: frame.text } : null });
          if (frame.needs_clarification) window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
        }
        get().say({
          kind: "assistant",
          requestId: frame.message_id,
          text: frame.text,
          assumptions: frame.assumptions?.length ? frame.assumptions : undefined,
        });
        break;

      case "ledger.updated":
        set({ interference: null });
        if (frame.revision < get().sessionRevision) break;
        if (frame.revision > get().sessionRevision && get().chatContext.response) {
          const c = get().chatContext;
          set({ chatSimplifiedThreads: false, chatContext: { ...c, response: { ...c.response!, simplification_available: false, revision: frame.revision, question: null, reply_to: null, handoff_name: null } } });
        }
        if (get().multipart.active && frame.revision > get().sessionRevision) {
          const m = get().multipart;
          if (m.phase === "preview") get().clearAttachments();
          set({ multipart: m.phase === "preview" ? emptyMultipart() : { ...m, request: null, cancelId: null,
            phase: "stale", error: "The project changed. Discard this plan and review a new request." } });
        }
        // Source chat can resume on the same occurrence after Apply, with fresh shared consent.
        if (get().featurePromptTarget?.sourceChat && frame.revision > get().sessionRevision)
          set({ featurePromptTarget: null, featurePromptBlocked: false });
        else get().invalidateFeaturePrompt();
        {
          const state = get(), applied = state.independenceApply;
          const rows = assemblyRows(frame.store, state.primaryLedgerId ?? "");
          const result = applied && applied.id === frame.message_id ? applied.result : state.independentResult;
          set({ independenceDraft: null, independenceApply: null, independentResult: result && rows.some(row =>
            row.path === result.component_path.join("/") && row.source?.project_id === result.new_source_id) ? result : null });
          // Undo/Redo follows the accepted source at the explicitly selected occurrence.
          const selected = rows.find(row => row.path === state.selectedSourcePath?.join("/"));
          if (state.selectedSourceId && selected?.source && !selected.source.assembly)
            set({ selectedSourceId: selected.source.project_id });
        }
        get().invalidateAssemblyPrompt();
        if (frame.revision > get().sessionRevision) set({ busy: false, phase: null });
        set({ assemblyRequest: null, assemblySelection: null });
        if (!assemblyRows(frame.store, get().primaryLedgerId ?? "").some(row => row.path === get().selectedSourcePath?.join("/")
          && row.source?.project_id === get().selectedSourceId)) set({ selectedSourcePath: null });
        set({ featurePromptTarget: null, featurePromptRequest: null, partRequest: null, newPartName: null, partPromptContext: null,
          faceAttachment: null, sourceRequest: null, sourceView: null, sourceLoading: !!(get().selectedSourceId && frame.store[get().selectedSourceId!]), sourceError: null,
          selectedSourceId: get().selectedSourceId && frame.store[get().selectedSourceId!] ? get().selectedSourceId : null });
        previewRequest++;
        set((s) => ({
          draft: null, draftProposal: null, draftEntityId: null, draftFocus: null, draftRequest: null, draftStarting: false, draftError: null,
          preview: null, previewLoading: false, previewError: null, previewInput: null, reviseInput: null,
          ledgers: frame.store,
          sessionRevision: frame.revision,
          canUndo: frame.can_undo,
          canRedo: frame.can_redo ?? false,
          geometryGeneration: s.geometryGeneration + 1,
          selections: [],
          surfaceChecks: {}, surfaceChecking: null,
          verify: null,
          activeLedgerIds: s.activeLedgerIds.filter(id => id in frame.store),
        }));
        get().discoverAssembly();
        window.dispatchEvent(new Event("cadenza:invalidate"));
        if (get().activeLedgerIds.length === 0) {
          set({ activeLedgerIds: Object.keys(frame.store) });
        }
        break;

      case "design.preview":
        void get().loadPreview(frame);
        break;

      case "sketch.proposal": {
        const state = get(), draft = state.draft;
        if (!draft || state.connection !== "open" || state.preview || frame.session_id !== state.sessionId
          || frame.message_id !== state.draftRequest || frame.base_revision !== state.sessionRevision
          || frame.draft_id !== draft.id || frame.draft_revision !== draft.revision
          || frame.selected_entity_id !== state.draftEntityId) break;
        set({ draftProposal: frame, draftRequest: null, busy: false, phase: null, draftError: null });
        break;
      }
      case "sketch.draft_state": {
        const state = get();
        if (state.connection !== "open" || frame.session_id !== state.sessionId || frame.draft.base_revision !== state.sessionRevision) break;
        const starting = state.draftStarting && frame.message_id === state.draftRequest;
        const updating = state.draft?.id === frame.draft.id && frame.draft.revision >= state.draft.revision
          && (!state.draftRequest || frame.message_id === state.draftRequest);
        if (!starting && !updating) break;

        const entities = frame.draft.definition.entities;
        const added = state.draft && frame.draft.revision > state.draft.revision
          ? entities.find(e => !state.draft!.definition.entities.some(old => old.id === e.id)) : undefined;
        const selected = added?.id ?? entities.find(e => e.id === state.draftEntityId)?.id ?? entities[0]?.id ?? null;
        set({ draft: frame.draft, draftProposal: null, draftEntityId: selected, draftFocus: null,
          draftRequest: null, draftStarting: false, busy: false, phase: null });
        break;
      }
      case "sketch.draft_closed":
        if (frame.session_id !== get().sessionId || frame.draft_id !== get().draft?.id
          || frame.message_id !== get().draftRequest) break;
        previewRequest++;
        get().clearGeometry();
        set({ draft: null, draftProposal: null, draftEntityId: null, draftFocus: null, draftRequest: null, draftStarting: false, draftError: null,
          preview: null, previewLoading: false, previewError: null, busy: false, phase: null });
        break;

      case "design.preview_closed":
        if (get().multipart.request) break;
        if (get().multipart.phase === "preview") {
          set({ multipart: { ...get().multipart, phase: "idle", request: null, cancelId: null, response: null } });
          get().discoverMultipart();
        }
        if (get().assemblyPromptRequest) break;
        if (get().preview?.preview_id === frame.preview_id) {
          previewRequest++;
          get().clearGeometry();
          set({ preview: null, previewLoading: false, previewError: null });
        }
        set({ busy: false, phase: null, partRequest: null, assemblyRequest: null, independenceApply: null });
        if (get().selectedSourceId) get().selectSource(get().selectedSourceId, true);
        break;

      case "geometry.ready":
        if (get().assemblyPromptRequest) break;
        if (frame.revision !== get().sessionRevision) break;
        if (get().selectedSourceId && !get().preview) {
          if (!get().busy && !get().sourceRequest && !get().sourceView) get().selectSource(get().selectedSourceId, true);
          break;
        }
        if (frame.empty || frame.stub) get().clearGeometry();
        if (frame.empty) set({ busy: false, phase: null });
        if (frame.warnings?.length) {
          for (const warning of frame.warnings) get().say({ kind: "status", text: warning });
        }
        if (frame.stub) {
          get().say({
            kind: "status",
            text: "The server built this without a geometry kernel, so there is no mesh to show.",
          });
          set({ busy: false, phase: null });
        }
        break;

      case "geometry.failed":
        // The ledger was rolled back; the viewport keeps showing what it has.
        set({ busy: false, phase: null });
        get().say({ kind: "error", text: `${frame.code}: ${frame.message}`,
          error: { code: frame.code, detail: frame.detail, requestId: frame.message_id, featureId: frame.feature_id } });
        break;

      case "error":
        {
          const state = get();
          if (state.sourceRequest && frame.message_id === state.sourceRequest.id) {
            const desired = state.selectedSourceId;
            set({ sourceRequest: null, sourceLoading: false, sourceError: frame.message });
            if (desired !== state.sourceRequest.ledgerId || !samePath(state.selectedSourcePath, state.sourceRequest.componentPath)) get().selectSource(desired, true);
            break;
          }
          const discoveries = [
            { id: state.assemblyPromptDiscovery, type: "design.assembly.prompt.capabilities", reset: { assemblyPromptDiscovery: null, assemblyPromptCapabilities: null } },
            { id: state.assemblyDiscovery, type: "design.assembly.capabilities", reset: { assemblyDiscovery: null, assemblyCapabilities: null } },
            { id: state.partDiscovery, type: "design.part.capabilities", reset: { partDiscovery: null, partCapabilities: null } },
            { id: state.featurePromptDiscovery, type: "design.prompt.capabilities", reset: { featurePromptDiscovery: null, featurePromptAvailable: false } },
            { id: state.gearDiscovery, type: "design.gear.capabilities", reset: { gearDiscovery: null, gearCapabilities: null } },
            { id: state.postBoreDiscovery, type:"design.post_bore.capabilities", reset:{postBoreDiscovery:null,postBoreAvailable:false} },
            { id: state.hollowBossDiscovery, type: "design.hollow_boss.capabilities", reset: { hollowBossDiscovery: null, hollowBossAvailable: false } },
            { id: state.hollowHoleDiscovery, type: "design.hollow_hole.capabilities", reset: { hollowHoleDiscovery: null, hollowHoleAvailable: false } },
            { id: state.hollowDiscovery, type: "design.hollow.capabilities", reset: { hollowDiscovery: null, hollowAvailable: false } },
            { id: state.chamferDiscovery, type: "design.chamfer.capabilities", reset: { chamferDiscovery: null, chamferAvailable: false } },
            { id: state.edgeDiscovery, type: "design.edge.capabilities", reset: { edgeDiscovery: null, edgeAvailable: false } },
            { id: state.patternDiscovery, type: "design.pattern.capabilities", reset: { patternDiscovery: null, patternCapabilities: null } },
            { id: state.capabilityRequest, type: "design.capabilities", reset: { capabilityRequest: null, capabilities: null } },
          ].filter(d => d.id);
          const identified = discoveries.filter(d => frame.message_id === d.id);
          // Pydantic lists all EXPECTED tags after the rejected input tag.
          // Matching those names would disable unrelated optional capabilities.
          const rejectedType = frame.detail?.match(/(?:Input tag|Unknown(?: input tag)?)\s+['"]?([a-z][a-z0-9_.]+)/i)?.[1]
            ?? (/^design\.assembly\.capabilities\.(?:version|ledger_id|owner_path)\s*$/m.test(frame.detail ?? "") ? "design.assembly.capabilities"
              : /^design\.edge\.capabilities\.version\s*$/m.test(frame.detail ?? "") ? "design.edge.capabilities"
              : /^design\.part\.capabilities\.version\s*$/m.test(frame.detail ?? "") ? "design.part.capabilities"
              : /^design\.capabilities\.version\s*$/m.test(frame.detail ?? "") ? "design.capabilities" : undefined);
          const exact = !frame.message_id && frame.code === "BAD_MESSAGE"
            ? discoveries.filter(d => d.type === rejectedType) : [];
          if (rejectedType === "design.assembly.prompt.capabilities" && !state.assemblyPromptDiscovery) break;
          if (rejectedType === "design.edge.capabilities" && !state.edgeDiscovery) break;
          if (rejectedType === "design.post_bore.capabilities" && !state.postBoreDiscovery) break;
          if (rejectedType === "design.hollow_boss.capabilities" && !state.hollowBossDiscovery) break;
          if (rejectedType === "design.hollow_hole.capabilities" && !state.hollowHoleDiscovery) break;
          if (rejectedType === "design.hollow.capabilities" && !state.hollowDiscovery) break;
          if (rejectedType === "design.chamfer.capabilities" && !state.chamferDiscovery) break;
          // An uncorrelated discovery rejection never owns a mutation's busy flag.
          const rejected = identified.length ? identified : exact.length ? exact
            : !frame.message_id && !rejectedType && frame.code === "BAD_MESSAGE" && (!state.busy || /capabilit/i.test(frame.detail ?? "")) ? discoveries : [];
          if (rejected.length) {
            rejected.forEach(d => set(d.reset));
            if ((identified.length || exact.length) && rejected.some(d => d.type === "design.edge.capabilities")
              && state.edgeVersion > 1 && frame.code === "BAD_MESSAGE") {
              const messageId = `edgecap_${nextId()}`;
              const version = state.edgeVersion === 7 ? 6 : state.edgeVersion === 6 ? 5 : state.edgeVersion === 5 ? 4 : state.edgeVersion === 4 ? 3 : state.edgeVersion === 3 ? 2 : 1;
              set({ edgeVersion: version, edgeDiscovery: messageId });
              socket.send({ type: "design.edge.capabilities", message_id: messageId, ...(version > 1 ? { version } : {}) });
            }
            if ((identified.length || exact.length) && rejected.some(d => d.type === "design.part.capabilities")
              && state.partVersion > 1 && frame.code === "BAD_MESSAGE") {
              const messageId = `partcap_${nextId()}`;
              const version = state.partVersion === 3 ? 2 : 1;
              set({ partVersion: version, partDiscovery: messageId });
              socket.send({ type: "design.part.capabilities", message_id: messageId, ...(version === 2 ? { version: 2 } : {}) });
            }
            if ((identified.length || exact.length) && rejected.some(d => d.type === "design.capabilities")
              && state.capabilityVersion > 1 && frame.code === "BAD_MESSAGE") {
              const messageId = nextId();
              const version = state.capabilityVersion === 3 ? 2 : 1;
              set({ capabilityVersion: version, capabilityRequest: messageId });
              socket.send({ type: "design.capabilities", message_id: messageId, ...(version === 2 ? { version: 2 } : {}) });
            }
            if ((identified.length || exact.length) && rejected.some(d => d.type === "design.assembly.capabilities")
              && state.assemblyVersion !== 1 && (state.assemblyVersion >= 3 || state.assemblyOwnerPath.length === 0) && frame.code === "BAD_MESSAGE") {
              set({ assemblyVersion: state.assemblyVersion === 4 ? 3 : state.assemblyVersion === 3 ? 2 : 1 }); get().discoverAssembly();
            }
            break;
          }
        }
        if (frame.interference) {
          const report: Interference = frame.interference, state = get();
          const relative = assemblyRows(state.ledgers, report.definition_id);
          const names = [report.component_a, report.component_b].map(path =>
            relative.find(row => row.path === path.join("/"))?.labels.join(" / ") ?? "Component unavailable");
          const owners = report.definition_id === state.primaryLedgerId ? [""]
            : assemblyRows(state.ledgers, state.primaryLedgerId ?? "").filter(row => row.source?.project_id === report.definition_id).map(row => row.path);
          const paths = owners.flatMap(owner => [report.component_a, report.component_b].map(path => [owner, ...path].filter(Boolean).join("/")));
          set({ interference: { paths, text: `${names.join(" overlaps ")} in ${state.ledgers[report.definition_id]?.metadata.name || "assembly"}: ${report.volume_mm3.toFixed(2)} mmÂ³ intersection. Showing affected parts in the current model; the rejected change was not applied.` } });
        }
        if (frame.message_id === get().independenceApply?.id) set({ independenceApply: null });
        if (frame.message_id === get().assemblyRequest) set({ assemblyRequest: null });
        if (frame.message_id === get().assemblyPromptRequest?.id) set({ assemblyPromptRequest: null });
        if (frame.message_id === get().partRequest) set({ partRequest: null, partPromptContext: null });
        if (frame.message_id === get().featurePromptRequest) set({ featurePromptRequest: null });
        // Older servers reject discovery before parsing a request ID. This query
        // never owns the busy flag, including when a legacy edit is in flight.
        if (get().draftRequest && frame.message_id && frame.message_id !== get().draftRequest) break;
        set({ busy: false, phase: null });
        if (frame.message_id === get().draftRequest || (!frame.message_id && get().draftRequest && frame.code === "BAD_MESSAGE")) {
          set({ draftError: frame.message, draftProposal: null, draftStarting: false });
          if (!get().draft) {
            set({ draftRequest: null });
            if (frame.code === "REVISION_CONFLICT") socket.send({ type: "ledger.request", message_id: nextId() });
          }
        } else if (frame.code === "REVISION_CONFLICT") {
          socket.send({ type: "ledger.request", message_id: nextId() });
        }
        get().say({
          kind: "error",
          text: frame.detail ? `${frame.code}: ${frame.message} (${frame.detail})` : `${frame.code}: ${frame.message}`,
          error: { code: frame.code, detail: frame.detail, requestId: frame.message_id },
        });
        socket.sendLog("error", "Server request failed", { code: frame.code, revision: get().sessionRevision }, frame.message_id ?? undefined);
        break;

      default:
        break;
    }
  },

  clearGeometry(preserveCamera = false) {
    set(s => ({ model: null, interference: null, previewRendering: false, geometryGeneration: s.geometryGeneration + 1,
      selections: [], promptOpen: false, verify: null, surfaceChecks: {}, surfaceChecking: null }));
    window.dispatchEvent(new CustomEvent("cadenza:clear", { detail: { preserveCamera } }));
    workerQueue = workerQueue.catch(() => {}).then(() => occt.clearModel());
  },

  async onGeometry({ revision, glb, step, source = "server", context }) {
    if (source === "server" && get().assemblyPromptRequest) return;
    if (source === "server" && get().selectedSourceId) return;
    if (source === "local" && (get().preview || get().draft || get().draftStarting)) return;
    if (source === "local") get().invalidateFeaturePrompt();
    if (source === "local") { set({ interference: null }); get().invalidateAssemblyPrompt(); }
    if (source === "local") set({ independenceDraft: null, independenceApply: null, independentResult: null, faceAttachment: null, assemblySelection: null, assemblyOwnerId: null, assemblyOwnerPath: [], assemblyCapabilities: null, assemblyDiscovery: null, featurePromptTarget: null, featurePromptRequest: null, selectedSourceId: null, selectedSourcePath: null, sourceContextWarning: null, sourceRequest: null, sourceView: null, sourceLoading: false, newPartName: null, partPromptContext: null });
    if (source === "server" && revision !== get().sessionRevision) return;
    const generation = get().geometryGeneration + 1;
    // The viewport subscribes to this event rather than the store reading into
    // the scene â€” see components/Viewport.tsx.
    if (source === "server") socket.setShownRevision(revision);
    const revised = source === "server" || source === "source" ? get().reviseInput : null;

    set({
      geometryGeneration: generation,
      busy: false,
      phase: null,
      model: {
        revision,
        source,
        glbBytes: glb.byteLength,
        stepBytes: step?.byteLength ?? 0,
      },
      // The old selections point at faces of a model that no longer exists.
      selections: revised ? revised.selections.filter(selection => !selection.source).map(selection => ({ ...selection, faceHash: -1 })) : [],
      ...(revised ? { activeLedgerIds: revised.activeLedgerIds, reviseInput: null, newPartName: revised.newPartName ?? null,
        assemblyPromptTarget: revised.assemblyPromptTarget && get().primaryLedgerId
          && validAssemblyPrompt(get().ledgers, get().primaryLedgerId!, revised.assemblyPromptTarget)
          ? revised.assemblyPromptTarget : null,
        featurePromptTarget: revised.featurePromptTarget && validFeatureTarget(get(), revised.featurePromptTarget)
          ? { ...revised.featurePromptTarget, sharedConfirmed: false } : null,
        featurePromptBlocked: !!revised.featurePromptTarget && !validFeatureTarget(get(), revised.featurePromptTarget) } : {}),
      surfaceChecks: {}, surfaceChecking: null,
      promptOpen: false,
      verify: null,
    });
    window.dispatchEvent(new CustomEvent("cadenza:glb", { detail: { glb, revision, generation, context } }));

    if (step && get().kernel.state === "ready") {
      await get().loadStep(step, generation);
    } else {
      workerQueue = workerQueue.catch(() => {}).then(() => occt.clearModel());
    }
  },

  async loadStep(step, generation = get().geometryGeneration) {
    const current = () => get().geometryGeneration === generation;
    workerQueue = workerQueue.catch(() => {}).then(async () => {
      if (!current()) return;
      try {
        const summary = await occt.loadStep(step);
        if (!current()) return;
        const t0 = performance.now();
        const mesh = await occt.getPickMesh();
        const wireframe = await occt.getWireframe(0.05);
        if (!current()) return;
        const pickMs = performance.now() - t0;
        set((s) => ({ model: s.model ? { ...s.model, summary, pickMs } : s.model }));
        window.dispatchEvent(new CustomEvent("cadenza:pickmesh", { detail: { mesh, wireframe, generation } }));
      } catch (err) {
        if (!current()) return;
        get().say({
          kind: "error",
          text: `STEP load failed: ${err instanceof Error ? err.message : String(err)}`,
          error: { code: "STEP_LOAD" },
        });
      }
    });
    await workerQueue;
  },

  select: (sel) => {
    const state = get();
    if (state.preview || state.draft || state.draftStarting) return;
    const arr = sel === null ? [] : Array.isArray(sel) ? sel : [sel];
    if (arr.some(selection => state.selectedSourceId
      ? state.sourceLoading || !state.sourceView || state.model?.source !== "source" || !state.model.colorMode || state.model.pickMs === undefined
        || selection.source?.ledgerId !== state.selectedSourceId || selection.source.revision !== state.sessionRevision
        || selection.source.generation !== state.geometryGeneration || !samePath(selection.source.componentPath, state.selectedSourcePath)
      : !!selection.source)) return;
    if (state.selectedSourceId && state.selections.length === 1
      && (arr.length !== 1 || arr[0].faceHash !== state.selections[0].faceHash)
      && !requestNumericDraftDiscard(window)) return;
    socket.sendLog("info", "User selection changed", { count: arr.length, modes: arr.map(a => a.mode) });
    set({ selections: arr, assemblySelection: !state.selectedSourceId && arr.length === 1 ? arr[0].component_id ?? null : null,
      promptOpen: !state.selectedSourceId && arr.length > 0, verify: null });
  },

  setFaceFacts: (facts) =>
    set((s) => {
      const idx = s.selections.findIndex((sel) => sel.faceHash === facts.faceHash);
      if (idx === -1) return {};
      const next = [...s.selections];
      next[idx] = { ...next[idx], info: facts };
      return { selections: next };
    }),

  openPrompt: (open) => set({ promptOpen: open }),

  async loadPreview(preview, whole = !!preview.context_warning || !!preview.independence) {
    const start = get();
    if (preview.base_revision !== start.sessionRevision || start.connection !== "open") return;
    if (preview.independence && preview.message_id !== start.assemblyRequest) return;
    if (preview.draft_id && (start.draft?.id !== preview.draft_id || start.draft.revision !== preview.draft_revision
      || start.draftRequest !== preview.message_id)) return;
    const request = ++previewRequest;
    const current = () => request === previewRequest && get().sessionId === start.sessionId
      && get().sessionRevision === preview.base_revision && get().preview?.preview_id === preview.preview_id
      && get().connection === "open";
    set({ preview, previewWhole: whole, interference: null, previewLoading: true, previewError: null, selections: [], surfaceChecks: {}, surfaceChecking: null });
    try {
      const sourceDisplay = !whole && !!preview.display_ledger_id && !!get().partCapabilities;
      const glbUrl = sourceDisplay ? preview.source_glb_url : preview.glb_url;
      const stepUrl = sourceDisplay ? preview.source_step_url : preview.step_url;
      if (sourceDisplay ? preview.source_empty : preview.empty) {
        get().clearGeometry();
      } else {
        if (!glbUrl) throw new Error("Preview geometry is unavailable.");
        const read = async (url: string) => {
          const response = await fetch(url);
          if (!response.ok) throw new Error("Preview expired or could not be loaded. Cancel and try again.");
          return response.arrayBuffer();
        };
        const hasContext = sourceDisplay && preview.context_component_path && preview.source_to_project && preview.glb_url;
        const [glb, step, contextGlb] = await Promise.all([read(glbUrl), stepUrl ? read(stepUrl) : undefined,
          hasContext ? read(preview.glb_url!) : undefined]);
        if (!current()) return;
        const context = contextGlb ? { glb: contextGlb, componentPath: preview.context_component_path!,
          sourceToProject: preview.source_to_project! } : undefined;
        await get().onGeometry({ revision: preview.base_revision, glb, step, source: "preview", context });
      }
      if (current()) set({ previewLoading: false, busy: false, phase: null });
    } catch (cause) {
      if (current()) set({ previewLoading: false, busy: false,
        previewError: cause instanceof Error ? cause.message : "Could not load preview." });
    }
  },

  decidePreview(action, revise = false) {
    const state = get();
    const preview = state.preview;
    if (!preview || state.busy || state.connection !== "open") return;
    if (action === "apply" && (state.previewLoading || state.previewRendering || state.previewError)) return;
    const messageId = nextId();
    const decision = { type: "design.preview_decision" as const, message_id: messageId, base_revision: state.sessionRevision,
      preview_id: preview.preview_id, action };
    if (state.multipart.phase === "preview" && !socket.sendWhenOpen(decision)) {
      set({ multipart: { ...state.multipart, error: "Connection unavailable. The preview decision was not sent." } }); return;
    }
    previewRequest++;
    set({ partRequest: null, partPromptContext: null, assemblyRequest: null, assemblyPromptRequest: null });
    if (action === "apply" && preview.display_ledger_id && state.partCapabilities) {
      set({ selectedSourceId: preview.display_ledger_id,
        selectedSourcePath: state.selectedSourceId === preview.display_ledger_id ? state.selectedSourcePath : null, sourceView: null });
    }
    if (preview.draft_id) set({ draftRequest: messageId });
    set({ independenceApply: action === "apply" && preview.independence ? { id: messageId, result: preview.independence } : null });
    if (state.multipart.phase !== "preview") socket.send(decision);
    set({ interference: null, busy: true, phase: action === "apply" ? "Applying preview" : "Discarding preview" });
    if (revise) {
      if (state.multipart.phase === "preview") {
        window.dispatchEvent(new Event("cadenza:multipart"));
        return;
      }
      set({ newPartName: state.previewInput?.newPartName ?? null, reviseInput: state.previewInput, attachments: state.previewInput?.attachments ?? state.attachments });
      window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: preview.prompt }));
    }
  },


  selectDraftEntity(id, field) {
    if (!get().draft?.definition.entities.some(e => e.id === id) || get().preview || get().busy) return;
    set({ ...(id !== get().draftEntityId ? { draftProposal: null } : {}), draftEntityId: id, draftFocus: field ? { field, request: ++seq } : null });
  },

  promptSketch(text, reply = false) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), draft = state.draft, proposal = state.draftProposal;
    const prompt = text.trim();
    if (!draft || state.busy || state.preview || !state.agentsAvailable || state.connection !== "open"
      || !prompt || prompt.length > state.limits.max_prompt_chars || (reply && !proposal?.question)) return;
    const messageId = nextId();
    set({ interference: null, busy: true, phase: "Interpreting sketch request", draftRequest: messageId, draftError: null, draftProposal: null });
    socket.send({ type: "sketch.prompt", message_id: messageId, base_revision: draft.base_revision,
      draft_id: draft.id, draft_revision: draft.revision, selected_entity_id: state.draftEntityId,
      prompt, reply_to: reply ? proposal!.proposal_id : null });
  },

  decideSketchProposal(action) {
    const state = get(), draft = state.draft, proposal = state.draftProposal;
    if (!draft || !proposal || state.busy || state.preview || state.connection !== "open"
      || proposal.draft_id !== draft.id || proposal.draft_revision !== draft.revision
      || proposal.selected_entity_id !== state.draftEntityId || (action === "update" && proposal.question)) return;
    const messageId = nextId();
    set({ interference: null, busy: true, phase: action === "update" ? "Updating sketch" : "Canceling sketch proposal", draftRequest: messageId, draftError: null });
    socket.send({ type: "sketch.proposal_decision", message_id: messageId, base_revision: draft.base_revision,
      draft_id: draft.id, draft_revision: draft.revision, selected_entity_id: state.draftEntityId,
      proposal_id: proposal.proposal_id, action });
  },

  startDraft(profileId) {
    const state = get();
    if (state.selectedSourceId || state.sourceLoading) return;
    if (state.sourceLoading || state.busy || state.draft || state.preview || state.connection !== "open" || state.model?.source === "local") return;
    const messageId = nextId();
    set({ interference: null, busy: true, phase: "Starting sketch draft", draftRequest: messageId, draftStarting: true, draftError: null });
    socket.send({ type: "sketch.draft_start", message_id: messageId, base_revision: state.sessionRevision, profile_id: profileId ?? null });
  },

  updateDraft(operations) {
    const state = get(), draft = state.draft;
    if (!draft || state.busy || state.preview || state.connection !== "open") return;
    const messageId = nextId();
    set({ draftProposal: null, busy: true, phase: "Solving sketch draft", draftRequest: messageId, draftError: null });
    socket.send({ type: "sketch.draft_update", message_id: messageId, base_revision: draft.base_revision,
      draft_id: draft.id, draft_revision: draft.revision, operations });
  },

  actOnDraft(action) {
    const state = get(), draft = state.draft;
    if (!draft || state.busy || state.connection !== "open" || (action === "finish" && state.preview)) return;
    const messageId = nextId();
    set({ draftProposal: null, busy: true, phase: action === "finish" ? "Building sketch review" : "Discarding sketch draft",
      draftRequest: messageId, draftError: null });
    socket.send({ type: "sketch.draft_action", message_id: messageId, base_revision: draft.base_revision,
      draft_id: draft.id, draft_revision: draft.revision, action });
  },

  previewFeatureCommand(ledgerId, operations) {
    const state = get(), ledger = state.ledgers[ledgerId];
    if (!ledger || !state.capabilities || state.busy || state.draft || state.draftStarting || state.preview
      || state.connection !== "open" || state.model?.source === "local" || !operations.length || operations.length > 32) return;
    if (!operations.every(op => commandAvailable(ledger, state.capabilities!, op, state.patternCapabilities, state.gearCapabilities, state.edgeAvailable, state.chamferAvailable, state.hollowAvailable, state.hollowHoleAvailable, state.hollowBossAvailable, state.postBoreAvailable))) return;
    if (operations.some(op => op.op === "prepare_revolve_edges") && state.edgeVersion < 4) return;
    if (operations.some(op => op.op === "add_fillet" && op.edge.version === 6)) return;
    if (operations.some(op => (op.op === "add_fillet" || op.op === "add_chamfer") && op.edge.version > state.edgeVersion)) return;
    if (operations.some(op => {
      if (op.op !== "update_fillet" && op.op !== "update_chamfer") return false;
      const feature = ledger.features.find(f => f.id === op.feature_id);
      return feature && (feature.kind === "fillet" || feature.kind === "chamfer") && feature.parameters.edge.version > state.edgeVersion;
    })) return;
    set({ interference: null, busy: true, phase: "Building feature preview", previewInput: null, reviseInput: null });
    const messageId = nextId();
    socket.send({ type: "design.command", message_id: messageId, base_revision: state.sessionRevision,
      ledger_id: ledgerId, scope: "source", operations });
    return messageId;
  },

  editParameter(ledgerId, featureId, parameter, value) {
    const state = get();
    if (state.sourceLoading || state.busy || state.draft || state.preview || state.connection !== "open" || state.model?.source === "local") return;
    if (!Number.isFinite(value) || value <= 0) return;
    socket.send({ type: "design.parameter", message_id: nextId(), base_revision: state.sessionRevision,
      ledger_id: ledgerId, feature_id: featureId, parameter, value });
    set({ interference: null, busy: true, phase: "Building dimension preview", previewInput: null, reviseInput: null });
  },

  editNamedParameter(ledgerId, parameter, value) {
    const state = get();
    if (state.sourceLoading || state.busy || state.draft || state.preview || state.connection !== "open" || state.model?.source === "local") return;
    const driver = state.ledgers[ledgerId]?.relationships?.parameters[parameter];
    if (!driver || driver.expression !== null || !Number.isFinite(value) || Math.abs(value) > 1e9) return;
    socket.send({ type: "design.named_parameter", message_id: nextId(), base_revision: state.sessionRevision,
      ledger_id: ledgerId, parameter, value });
    set({ interference: null, busy: true, phase: "Building parameter preview", previewInput: null, reviseInput: null });
  },

  editSketchDimension(ledgerId, featureId, constraintId, value) {
    const state = get();
    if (state.sourceLoading || state.busy || state.draft || state.preview || state.connection !== "open" || state.model?.source === "local") return;
    if (!Number.isFinite(value) || Math.abs(value) > 1e6) return;
    socket.send({ type: "design.sketch_dimension", message_id: nextId(), base_revision: state.sessionRevision,
      ledger_id: ledgerId, feature_id: featureId, constraint_id: constraintId, value });
    set({ interference: null, busy: true, phase: "Solving sketch and building preview", previewInput: null, reviseInput: null });
  },

  async checkSurface(ledgerId, referenceId, select = false) {
    const start = get();
    if (start.preview || start.selectedSourceId) return;
    if (!start.sessionId || start.connection !== "open" || start.busy || start.surfaceChecking || start.model?.source === "local") return;
    if (select && start.model?.revision !== start.sessionRevision) return;
    const reference = start.ledgers[ledgerId]?.surface_references?.[referenceId];
    if (!reference) return;
    const key = `${ledgerId}:${referenceId}`;
    const request = ++surfaceRequest;
    const current = () => request === surfaceRequest && get().sessionId === start.sessionId && get().sessionRevision === start.sessionRevision
      && get().geometryGeneration === start.geometryGeneration && get().connection === "open"
      && !get().preview && get().model?.source !== "local" && get().ledgers[ledgerId]?.surface_references?.[referenceId] === reference;
    set({ surfaceChecking: key });
    try {
      const response = await fetch(`/api/sessions/${encodeURIComponent(start.sessionId)}/surface-references/resolve`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ledger_id: ledgerId, reference_id: referenceId, base_revision: start.sessionRevision }),
      });
      const data = await response.json();
      if (!current()) return;
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not check this surface.");
      if (data.session_id !== start.sessionId || data.revision !== start.sessionRevision) return;
      const result = data.result as SurfaceCheck;
      set(s => ({ surfaceChecks: { ...s.surfaceChecks, [key]: result } }));
      if (select && result.status === "resolved" && result.face && !get().busy && get().selections === start.selections) {
        get().select({ mode: "face", faceHash: -1, point: result.face.point, normal: result.face.normal,
          screen: { x: 0, y: 0 }, label: referenceId.replace(/^ref_/, "").replaceAll("_", " "),
          feature_id: reference.feature_id, component_id: reference.component_path.join("/") || undefined,
          saved_reference: { ledger_id: ledgerId, reference_id: referenceId } });
        set({ activeLedgerIds: [...new Set([ledgerId, reference.source_ledger_id])] });
      }
    } catch (cause) {
      if (current()) set(s => ({ surfaceChecks: { ...s.surfaceChecks,
        [key]: { status: "error", message: cause instanceof Error ? cause.message : "Could not check this surface." } } }));
    } finally {
      if (request === surfaceRequest) set({ surfaceChecking: null });
    }
  },

  startPostBorePrompt(ledgerId, postId) {
    if (multipartBlocksPrompt(get())) return;
    const state=get(), ledger=state.ledgers[ledgerId];
    if (!state.postBoreAvailable || !state.capabilities || !ledger || ledgerId !== (state.selectedSourceId ?? state.primaryLedgerId)
      || !commandAvailable(ledger,state.capabilities,{op:"add_hollow_post_bore",name:"Post bore",post_feature_id:postId,diameter:1,mode:"blind",depth:1},null,null,false,false,false,false,false,true)) return;
    const previous=state.featurePromptTarget;
    get().startFeaturePrompt(ledgerId);
    const target=get().featurePromptTarget;
    if (target!==previous && target?.ledgerId===ledgerId && !target.featureId)
      set({featurePromptTarget:{...target,postBoreTarget:{post_feature_id:postId},postBoreGeneration:state.geometryGeneration}});
  },
  startFloorBossPrompt(ledgerId, hollowId) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), ledger = state.ledgers[ledgerId];
    if (!state.hollowBossAvailable || !state.capabilities || !ledger
      || ledgerId !== (state.selectedSourceId ?? state.primaryLedgerId)
      || !commandAvailable(ledger,state.capabilities,{op:"add_hollow_floor_boss",name:"Mounting post",hollow_feature_id:hollowId,height:1,diameter:1,center_uv:[0,0]},null,null,false,false,false,false,true)) return;
    const previous = state.featurePromptTarget;
    get().startFeaturePrompt(ledgerId);
    const target = get().featurePromptTarget;
    if (target !== previous && target?.ledgerId === ledgerId && !target.featureId)
      set({featurePromptTarget:{...target,hollowBossTarget:{hollow_feature_id:hollowId},hollowBossGeneration:state.geometryGeneration}});
  },
  startFloorHolePrompt(ledgerId, hollowId) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), ledger = state.ledgers[ledgerId];
    if (!state.hollowHoleAvailable || !state.capabilities || !ledger
      || ledgerId !== (state.selectedSourceId ?? state.primaryLedgerId)
      || !commandAvailable(ledger,state.capabilities,{op:"add_hollow_floor_hole",name:"Floor hole",hollow_feature_id:hollowId,diameter:1,center_uv:[0,0]},null,null,false,false,false,true)) return;
    const previous = state.featurePromptTarget;
    get().startFeaturePrompt(ledgerId);
    const target = get().featurePromptTarget;
    if (target !== previous && target?.ledgerId === ledgerId && !target.featureId)
      set({featurePromptTarget:{...target,hollowFloorTarget:{hollow_feature_id:hollowId},hollowFloorGeneration:state.geometryGeneration}});
  },
  startHollowPrompt(ledgerId, opening) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), ledger = state.ledgers[ledgerId];
    if (!state.hollowAvailable || state.selectedSourceId !== ledgerId || !state.capabilities || !ledger
      || !commandAvailable(ledger, state.capabilities, {op:"add_hollow",name:"Hollow part",thickness:1,opening},
        state.patternCapabilities, state.gearCapabilities, state.edgeAvailable, state.chamferAvailable, true)) return;
    get().startFeaturePrompt(ledgerId);
    const target = get().featurePromptTarget;
    if (target?.ledgerId === ledgerId && !target.featureId && get().selections.length === 0)
      set({featurePromptTarget:{...target,hollowOpening:opening,hollowGeneration:state.geometryGeneration}});
  },

  startFacePrompt(mode) {
    if (multipartBlocksPrompt(get())) return;
    const state = get(), selection = state.selections.length === 1 ? state.selections[0] : null;
    if (!state.sourceFaceAvailable || !selection?.source || !selection.surface_reference || selection.selection_error
      || selection.mode !== "face" || selection.source.ledgerId !== state.selectedSourceId
      || selection.source.revision !== state.sessionRevision || selection.source.generation !== state.geometryGeneration
      || !samePath(selection.source.componentPath, state.selectedSourcePath)) return;
    const ledgerId = selection.source.ledgerId, featureId = mode === "edit_feature" ? selection.surface_reference.feature_id : undefined;
    get().startFeaturePrompt(ledgerId, featureId);
    const target = get().featurePromptTarget;
    if (!target || target.ledgerId !== ledgerId || target.featureId !== featureId || get().selections.length) return;
    set({ featurePromptTarget: { ...target, revision: state.sessionRevision, face: { mode,
      reference: selection.surface_reference, point: selection.point, normal: selection.normal,
      component_path: selection.source.componentPath } } });
    window.dispatchEvent(new Event("cadenza:assistant"));
  },

  startFeaturePrompt(ledgerId, featureId) {
    if (multipartBlocksPrompt(get())) return;
    const state = get();
    if (state.faceAttachment || state.sourceLoading || state.busy || state.preview || state.draft || state.draftStarting) return;
    if (ledgerId === null) {
      if (!requestNumericDraftDiscard(window)) return;
      set({ featurePromptTarget: null, featurePromptBlocked: false }); return;
    }
    const ledger = state.ledgers[ledgerId], feature = ledger?.features.find(f => f.id === featureId);
    if (!state.featurePromptAvailable || !state.capabilities || !state.agentsAvailable || state.connection !== "open"
      || state.model?.source === "local" || !ledger || ledger.assembly
      || (featureId && (!feature || (isPattern(feature) ? !state.patternCapabilities || !!patternReason(feature, ledger)
        : feature.kind === "chamfer" ? !state.edgeAvailable || !state.chamferAvailable || feature.parameters.edge.version > state.edgeVersion || feature.suppressed
        : feature.kind === "hollow_post_bore" ? !state.postBoreAvailable || feature.suppressed
        : feature.kind === "hollow_floor_boss" ? !state.hollowBossAvailable || feature.suppressed
        : feature.kind === "hollow_floor_hole" ? !state.hollowHoleAvailable || feature.suppressed
        : feature.kind === "hollow" ? !state.hollowAvailable || feature.suppressed
        : feature.kind === "fillet" ? !state.edgeAvailable || feature.parameters.edge.version > state.edgeVersion || feature.suppressed
        : feature.kind === "gear" ? !state.gearCapabilities || !!gearReason(feature, ledger)
        : feature.kind === "revolve" ? !state.capabilities.revolve || (!!feature.parameters.corner_ids && state.capabilities.version !== 3) || !!revolveReason(feature)
        : !simpleFeature(feature) || !state.capabilities.features.some(c => c.kind === feature.kind))))) return;
    if (!requestNumericDraftDiscard(window)) return;
    set({ interference: null, newPartName: null, partPromptContext: null, featurePromptBlocked: false,
      featurePromptTarget: { ledgerId, ...(featureId ? { featureId } : {}), sessionId: state.sessionId, revision: state.sessionRevision,
        componentPath: state.selectedSourceId === ledgerId && state.selectedSourcePath ? [...state.selectedSourcePath] : null, sharedConfirmed: false }, selections: [],
      assemblyPromptTarget: null, assemblyPromptBlocked: false });
    window.dispatchEvent(new CustomEvent("cadenza:revise", { detail: "" }));
    window.dispatchEvent(new Event("cadenza:assistant"));
  },

  submitFeaturePrompt(text) {
    if (multipartBlocksPrompt(get())) return false;
    const state = get(), target = composerSourceTarget(state), prompt = text.trim();
    if (state.sourceLoading || !target || !state.featurePromptAvailable || !state.capabilities || !state.agentsAvailable
      || state.connection !== "open" || state.busy || state.preview || state.draft || state.draftStarting
      || state.model?.source === "local" || !prompt || prompt.length > state.limits.max_prompt_chars) return false;
    const ledger = state.ledgers[target.ledgerId], feature = ledger?.features.find(f => f.id === target.featureId);
    if (!validFeatureTarget(state, target)) {
      get().invalidateFeaturePrompt();
      get().say({ kind: "status", text: "The part target changed. Choose the AI edit action again." }); return false;
    }
    const uses = assemblyRows(state.ledgers, state.primaryLedgerId ?? "").filter(row => row.source?.project_id === target.ledgerId);
    if ((uses.length > 1 || target.componentPath) && !state.explicitSourceScope) {
      get().say({ kind: "status", text: "This server needs an update for contextual or shared AI edits. Numeric controls remain available." }); return false;
    }
    if (uses.length > 1 && !target.sharedConfirmed && !target.sourceChat) {
      get().say({ kind: "status", text: "Confirm shared geometry editing, or make the selected part independent first." }); return false;
    }
    if (!ledger || ledger.assembly || (target.featureId && (!feature || (isPattern(feature) ? !state.patternCapabilities || !!patternReason(feature, ledger)
      : feature.kind === "chamfer" ? !state.edgeAvailable || !state.chamferAvailable || feature.parameters.edge.version > state.edgeVersion || feature.suppressed
        : feature.kind === "hollow_post_bore" ? !state.postBoreAvailable || feature.suppressed
        : feature.kind === "hollow_floor_boss" ? !state.hollowBossAvailable || feature.suppressed
        : feature.kind === "hollow_floor_hole" ? !state.hollowHoleAvailable || feature.suppressed
        : feature.kind === "hollow" ? !state.hollowAvailable || feature.suppressed
        : feature.kind === "fillet" ? !state.edgeAvailable || feature.parameters.edge.version > state.edgeVersion || feature.suppressed
      : feature.kind === "gear" ? !state.gearCapabilities || !!gearReason(feature, ledger)
        : feature.kind === "revolve" ? !state.capabilities.revolve || (!!feature.parameters.corner_ids && state.capabilities.version !== 3) || !!revolveReason(feature)
      : !simpleFeature(feature) || !state.capabilities.features.some(c => c.kind === feature.kind))))) return false;
    if (target.face && (!state.sourceFaceAvailable || target.revision !== state.sessionRevision
      || target.ledgerId !== state.selectedSourceId || !samePath(target.face.component_path ?? null, state.selectedSourcePath))) {
      get().say({ kind: "error", text: "The face target changed. Select the face again before editing." }); return false;
    }
    const messageId = `b3_${nextId()}`;
    set({ interference: null, busy: true, phase: "sent", featurePromptRequest: messageId,
      previewInput: { selections: [], attachments: state.attachments, activeLedgerIds: state.activeLedgerIds,
        featurePromptTarget: target } });
    socket.send({ type: "design.prompt", message_id: messageId, base_revision: state.sessionRevision,
      ...(target.sourceChat ? { source_chat: true } : {}),
      ledger_id: target.ledgerId, feature_id: target.featureId ?? null, scope: "source", prompt,
      ...(state.explicitSourceScope ? { edit_context: { component_path: target.componentPath, shared_source_confirmed: target.sharedConfirmed } } : {}),
      ...(target.postBoreTarget ? {post_bore_target:target.postBoreTarget} : {}),
      ...(target.hollowBossTarget ? { hollow_boss_target: target.hollowBossTarget } : {}),
      ...(target.hollowFloorTarget ? { hollow_floor_target: target.hollowFloorTarget } : {}),
      ...(target.hollowOpening ? { hollow_opening: target.hollowOpening } : {}),
      ...(target.face ? { face: target.face } : {}),
      ...(target.edge ? { edge: target.edge, ...(target.edgeOperation === "chamfer" ? { edge_operation: "chamfer" as const } : {}) } : {}),
      images: state.attachments.map(({ media_type, data, name }) => ({ media_type, data, name })) });
    get().say({ kind: "user", text: prompt, images: state.attachments.map(a => a.previewUrl) });
    return true;
  },

  /** Point & Speak: an edit anchored to the faces the user clicked. */
  submitPrompt(text) {
    if (multipartBlocksPrompt(get())) return;
    if (get().faceAttachment) return;
    if (get().selectedSourceId || get().sourceLoading) return;
    if (get().preview || get().draft || get().draftStarting) return;
    if (get().busy || get().model?.source === "local" || get().model?.revision !== get().sessionRevision) return;
    const sel = get().selections;
    if (sel.length === 0 || text.trim() === "") return;
    const invalid = sel.find(s => s.selection_error);
    if (invalid) { get().say({ kind: "error", text: invalid.selection_error! }); return; }

    socket.sendLog("info", "User submitted point-and-speak prompt", { text: text.trim(), targets: sel.length });

    socket.sendPrompt({
      prompt: text.trim(),
      targets: sel.map(s => ({ point: s.point, normal: s.normal, ...(s.saved_reference ? { saved_reference: s.saved_reference } : {}),
        ...(s.surface_reference ? { surface_reference: s.surface_reference } : {}) })),
      baseRevision: get().sessionRevision,
      activeLedgerIds: get().activeLedgerIds,
    });

    get().say({ kind: "user", text: text.trim(), point: sel[0].point });
    set({ interference: null, promptOpen: false, busy: true, phase: "sent",
      previewInput: { selections: sel, attachments: [], activeLedgerIds: get().activeLedgerIds } });
  },

  /** The composer: a prompt with no click, optionally carrying sketches. */
  submitComposer(text) {
    if (multipartBlocksPrompt(get())) return;
    if (get().faceAttachment) return;
    if (get().assemblyPromptTarget) { get().submitAssemblyPrompt(text); return; }
    if (get().assemblyPromptBlocked) {
      get().say({ kind: "status", text: "The assembly target changed. Select an AI target again or clear assembly mode." }); return;
    }
    if (get().newPartName) { get().submitPartPrompt(text); return; }
    if (get().featurePromptBlocked) {
      get().say({ kind: "status", text: "The part target changed. Choose an AI edit action again or clear part mode." }); return;
    }
    if (get().sourceLoading) return;
    if (get().selectedSourceId && !composerSourceTarget(get())) {
      get().say({ kind: "status", text: "Choose Add with AI or select a feature to edit in this part." }); return;
    }
    if (composerSourceTarget(get())) {
      if (get().unifiedChat && unifiedPartVersion(get()) === null) return;
      get().submitFeaturePrompt(text); return;
    }
    if (get().unifiedChat && unifiedPartVersion(get()) === null) return;
    if (get().preview || get().draft || get().draftStarting) return;
    if (get().busy || (get().chatContext.enabled && get().connection !== "open")) return;
    if (get().model?.source === "local") {
      get().say({ kind: "status", text: "This is a local preview. Reconnect to restore your editable server design, or start a new design." });
      return;
    }
    const { attachments, selections } = get();
    const invalid = selections.find(s => s.selection_error);
    if (invalid) { get().say({ kind: "error", text: invalid.selection_error! }); return; }
    const prompt = text.trim();
    // An image on its own is a complete instruction; text alone is too. Only
    // the empty case is refused.
    if (prompt === "" && attachments.length === 0) return;

    socket.sendLog("info", "User submitted composer prompt", { text: prompt, images: attachments.length, targets: selections.length });

    const sent = socket.sendPrompt({
      prompt: prompt || "Build the part shown in the attached drawing.",
      images: attachments.map(({ media_type, data, name }) => ({ media_type, data, name })),
      baseRevision: get().sessionRevision,
      ...(selections.length > 0 ? { targets: selections.map(s => ({ point: s.point, normal: s.normal,
        ...(s.saved_reference ? { saved_reference: s.saved_reference } : {}),
        ...(s.surface_reference ? { surface_reference: s.surface_reference } : {}) })) } : {}),
      activeLedgerIds: get().activeLedgerIds,
    });

    if (get().unifiedChat && !sent) return;
    get().say({
      kind: "user",
      text: prompt || `(${attachments.length} sketch${attachments.length > 1 ? "es" : ""})`,
      images: attachments.map((a) => a.previewUrl),
      ...(selections.length > 0 ? { point: selections[0].point } : {}),
    });
    set({ interference: null, busy: true, phase: "sent", attachments: get().chatContext.enabled ? attachments : [], selections: get().chatContext.enabled ? selections : [], promptOpen: false,
      previewInput: { selections, attachments, activeLedgerIds: get().activeLedgerIds } });
  },

  async addFiles(files) {
    if (files.length === 0) return;
    const { limits, attachments } = get();

    // Never trust these to be numbers. They arrive from the server, and a
    // non-number here used to poison `slice` into returning nothing at all â€”
    // an upload that vanished with no thumbnail and no error.
    const maxImages =
      Number.isFinite(limits.max_images) && limits.max_images > 0
        ? limits.max_images
        : DEFAULT_LIMITS.max_images;
    const maxBytes =
      Number.isFinite(limits.max_image_bytes) && limits.max_image_bytes > 0
        ? limits.max_image_bytes
        : DEFAULT_LIMITS.max_image_bytes;

    const room = maxImages - attachments.length;
    if (room <= 0) {
      get().say({ kind: "error", text: `At most ${maxImages} images per prompt.` });
      return;
    }
    if (files.length > room) {
      get().say({
        kind: "status",
        text: `Taking the first ${room} of ${files.length} images (limit ${maxImages}).`,
      });
    }

    set({ attaching: true });
    const prepared: PreparedImage[] = [];
    for (const file of files.slice(0, room)) {
      try {
        prepared.push(await prepareImage(file, maxBytes));
      } catch (err) {
        get().say({
          kind: "error",
          text: err instanceof Error ? err.message : String(err),
        });
      }
    }
    // Silence is the one outcome that must not happen: if every file fell out,
    // say so rather than leaving the user staring at an unchanged composer.
    if (prepared.length === 0) {
      get().say({
        kind: "error",
        text: `Could not read ${files.length === 1 ? "that image" : "any of those images"}.`,
      });
    }
    set((s) => ({ attachments: [...s.attachments, ...prepared], attaching: false }));
  },

  removeAttachment: (index) =>
    set((s) => {
      const next = [...s.attachments];
      const [gone] = next.splice(index, 1);
      if (gone) URL.revokeObjectURL(gone.previewUrl);
      return { attachments: next };
    }),

  clearAttachments: () =>
    set((s) => {
      for (const a of s.attachments) URL.revokeObjectURL(a.previewUrl);
      return { attachments: [] };
    }),

  resetSession() {
    if (get().sourceLoading || get().busy || get().draft) return;
    get().clearAttachments();
    set({ interference: null, conversation: [], busy: true, phase: "resetting" });
    socket.reset();
  },

  undoSession(revision) {
    if (get().sourceLoading || get().busy || get().draft || get().preview || !get().canUndo) return;
    socket.undo(revision, get().sessionRevision);
    set({ interference: null, busy: true, phase: "undoing" });
  },

  redoSession() {
    if (get().sourceLoading || get().busy || get().draft || get().preview || !get().canRedo) return;
    socket.send({ type: "session.redo", message_id: crypto.randomUUID(), base_revision: get().sessionRevision });
    set({ interference: null, busy: true, phase: "redoing" });
  },

  setVerify: (v) => set({ verify: v }),

  toggleGrid: () => set((s) => ({ showGrid: !s.showGrid })),
  toggleEdges: () => set((s) => ({ showEdges: !s.showEdges })),
}));

useStore.subscribe((state, previous) => {
  if (state.connection !== "open" || state.sessionId !== previous.sessionId) {
    if (state.postBoreAvailable || state.postBoreDiscovery || state.hollowBossAvailable || state.hollowBossDiscovery || state.hollowHoleAvailable || state.hollowHoleDiscovery || state.edgeAvailable || state.edgeDiscovery || state.edgeView || state.chamferAvailable || state.chamferDiscovery || state.hollowAvailable || state.hollowDiscovery)
      useStore.setState({ edgeAvailable: false, edgeVersion: 1, edgeDiscovery: null, edgeView: null, chamferAvailable: false, chamferDiscovery: null, hollowAvailable:false, hollowDiscovery:null, hollowHoleAvailable:false, hollowHoleDiscovery:null, hollowBossAvailable:false, hollowBossDiscovery:null, postBoreAvailable:false, postBoreDiscovery:null });
  } else if (state.edgeView && (state.edgeView.key !== edgeViewKey(state) || state.busy || state.preview || state.draft
    || state.draftStarting || state.sourceLoading || state.faceAttachment || state.model?.source === "local")) {
    useStore.setState({ edgeView: null });
  }
});
