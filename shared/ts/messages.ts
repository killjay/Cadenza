export interface ConversationControl { version?: 1 | 2; part_creation_version?: 1 | 2 | 3; choice_id?: string | null; simplified_threads?: boolean; topic_id: string; reply_to?: string | null; new_topic?: boolean; }
export interface ClarificationChoice { id: string; label: string; answer: string; }
export interface ConversationState { choices?: ClarificationChoice[]; simplification_available: boolean; type: "conversation.state"; message_id: string; session_id: string; topic_id: string | null; revision: number; reply_to: string | null; question: string | null; goal: string; pending: string[]; handoff_name: string | null; mounting_handoff?: string | null; }

/** TypeScript mirror of cadenza_contracts/messages.py. */

import type { Assumption, Ledger, Vec3, SurfaceReference, ProfileEntity, ProfileSolution,
  DimensionConstraint, CentreConstraint, Relationships, Placement, PostBoreSettings } from "./ledger";
import type { Ray } from "./geometry";

export const PROTOCOL_VERSION = "1.0.0";
export const CONTRACT_VERSION = "1.0.0";
export const MAX_IMAGES = 4;
export const MAX_IMAGE_BYTES = 5_000_000;

export type ErrorCode =
  | "BAD_MESSAGE" | "PROTOCOL_MISMATCH" | "UNKNOWN_SESSION" | "BUSY"
  | "AGENT_UNAVAILABLE" | "AGENT_INVALID_OUTPUT" | "AGENT_REFUSED"
  | "AGENT_NEEDS_CLARIFICATION" | "AGENT_TIMEOUT" | "PATCH_INVALID"
  | "PATCH_FORBIDDEN_PATH" | "PATCH_UNKNOWN_TARGET" | "PATCH_APPLY_FAILED"
  | "LEDGER_INVALID" | "REVISION_CONFLICT" | "GEOMETRY_UNSUPPORTED_FEATURE"
  | "GEOMETRY_INVALID_PARAMETER" | "GEOMETRY_KERNEL_FAILURE"
  | "GEOMETRY_EMPTY_RESULT" | "GEOMETRY_EXPORT_FAILURE" | "GEOMETRY_TIMEOUT"
  | "NO_HIT" | "INTERNAL";

export interface Target {
  point: Vec3;
  normal?: Vec3 | null;
  ray?: Ray | null;
  saved_reference?: { ledger_id: string; reference_id: string } | null;
  surface_reference?: SurfaceReference | null;
}

export type ImageMediaType = "image/png" | "image/jpeg" | "image/webp" | "image/gif";

export interface InlineImage {
  media_type: ImageMediaType;
  data: string;
  name?: string | null;
}

export interface ClientHello {
  type: "client.hello";
  contract_version: string;
  session_id?: string | null;
}

export interface UserPrompt { conversation?: ConversationControl | null;
  type: "user.prompt";
  message_id: string;
  prompt: string;
  targets?: Target[];
  base_revision?: number | null;
  active_ledger_ids?: string[];
  images?: InlineImage[];
  preview?: boolean;
}

export interface SpatialProbe {
  type: "spatial.probe";
  message_id: string;
  point: Vec3;
  ray?: Ray | null;
  prefer?: "face" | "edge" | "vertex" | "any";
}

export interface LedgerRequest { type: "ledger.request"; message_id: string; }

export interface LedgerCreate {
  type: "ledger.create";
  message_id: string;
  name?: string;
  base_revision?: number | null;
}

export interface SessionReset { type: "session.reset"; message_id: string; name?: string; }

export interface SessionUndo {
  type: "session.undo";
  message_id: string;
  revision?: number | null;
  base_revision?: number | null;
}

export interface Ping { type: "ping"; t: number; }

export interface SessionRedo {
  type: "session.redo";
  message_id: string;
  base_revision?: number | null;
}

export interface ClientLog {
  type: "client.log";
  message_id?: string | null;
  level: string;
  message: string;
  data?: Record<string, unknown> | null;
}

export interface ParameterEdit {
  type: "design.parameter"; message_id: string; base_revision: number;
  ledger_id: string; feature_id: string;
  parameter: "length" | "width" | "height" | "diameter" | "depth" | "amount"; value: number;
}
export interface FeatureCapability {
  kind: "box" | "cylinder" | "hole" | "extrude";
  dimensions: ParameterEdit["parameter"][];
  origin_axes: ("x" | "y" | "z")[];
  create_operations: ("add" | "subtract")[];
  suppress: boolean;
  remove: boolean;
}
export interface CapabilitiesRequest { type: "design.capabilities"; message_id: string; version?: 1 | 2 | 3; }
export interface PatternCapabilitiesRequest { type: "design.pattern.capabilities"; message_id: string; }
export type PatternDirection = "+x" | "-x" | "+y" | "-y" | "+z" | "-z";
export interface PatternCapabilitiesResponse {
  type: "design.pattern.capabilities"; message_id: string; session_id: string;
  version: 1; scope: "source";
  operations: ["add_linear_pattern", "add_circular_pattern", "update_linear_pattern", "update_circular_pattern"];
  seed_kinds: ["box", "cylinder", "hole"]; directions: PatternDirection[];
  count_min: 2; count_max: 32; copy_budget: 128; radius_mode: "seed_position";
}
export interface SourceFaceContext {
  mode: "edit_feature" | "add_on_face"; reference: SurfaceReference;
  point: Vec3; normal: Vec3; component_path?: string[] | null;
}
export interface Interference {
  definition_id: string; component_a: string[]; component_b: string[]; volume_mm3: number;
}
export interface DesignPrompt { conversation?: ConversationControl | null;
  source_chat?: boolean;
  type: "design.prompt"; message_id: string; base_revision: number; ledger_id: string;
  feature_id?: string | null; scope: "source"; prompt: string; images?: InlineImage[];
  face?: SourceFaceContext | null;
  post_bore_target?: { post_feature_id: string } | null;
  hollow_boss_target?: { hollow_feature_id: string } | null;
  hollow_floor_target?: { hollow_feature_id: string } | null;
  hollow_opening?: import("./ledger").HollowOpeningReference | null;
  edge?: import("./ledger").EdgeReference | null;
  edge_operation?: "fillet" | "chamfer" | null;
  edit_context?: { component_path?: string[] | null; shared_source_confirmed: boolean } | null;
}
export interface PromptCapabilitiesRequest { type: "design.prompt.capabilities"; message_id: string; }
export type AssemblyPromptTarget = { kind: "definition" }
  | { kind: "instance"; component_id: string; detach_joint_ids?: string[] }
  | { kind: "attachment"; component_a: string; component_b: string; joint_id?: string | null };
export interface AssemblyPrompt { conversation?: ConversationControl | null;
  type: "design.assembly.prompt"; message_id: string; base_revision: number; ledger_id: string;
  owner_path: string[]; scope: "assembly_definition"; target: AssemblyPromptTarget; prompt: string; images?: InlineImage[];
}
export interface AssemblyPromptCapabilitiesRequest {
  type: "design.assembly.prompt.capabilities"; message_id: string; base_revision: number;
  ledger_id: string; owner_path: string[];
}
export interface AssemblyPromptCapabilitiesResponse {
  type: "design.assembly.prompt.capabilities"; message_id: string; session_id: string; revision: number;
  ledger_id: string; owner_path: string[]; version: 1; target_modes: ("definition" | "instance" | "attachment")[];
  max_operations: 16; available: boolean; vision_available: boolean; reason: string | null;
}
export interface PromptCapabilitiesResponse {
  source_chat?: true;
  type: "design.prompt.capabilities"; message_id: string; session_id: string;
  version: 1; scope: "source"; max_operations: 32;
  source_faces?: true;
  explicit_source_scope?: true;
}
export interface RevolveCapability {
  operations: ["add_revolve", "update_revolve"]; profile_plane: "XY"; axis: "+Y"; angle_unit: "deg"; max_vertices: 64;
}
export type CapabilitiesResponse = {
  type: "design.capabilities"; message_id: string; session_id: string;
  scope: "source"; length_unit: "mm"; features: FeatureCapability[];
} & ({ version: 1; revolve?: never; revolve_edges?: never } | { version: 2; revolve: RevolveCapability; revolve_edges?: never } | { version: 3; revolve: RevolveCapability; revolve_edges: ["prepare_revolve_edges", "update_revolve_corners"] });
export interface SketchDimensionEdit {
  type: "design.sketch_dimension"; message_id: string; base_revision: number;
  ledger_id: string; feature_id: string; constraint_id: string; value: number;
}
export interface NamedParameterEdit {
  type: "design.named_parameter"; message_id: string; base_revision: number;
  ledger_id: string; parameter: string; value: number;
}
export interface PreviewDecision {
  type: "design.preview_decision"; message_id: string; base_revision: number;
  preview_id: string; action: "apply" | "cancel";
}

export type DraftVariable = DimensionConstraint["parameter"];
export type EntitySeed = { operation?: "add" | "subtract"; x?: number; y?: number } & (
  { kind: "rectangle"; width: number; height: number; diameter?: null }
  | { kind: "circle"; diameter: number; width?: null; height?: null });
export type DraftEntityReference = string | { entity_alias: string };
export type DraftConstraintReference = string | { constraint_alias: string };
export type DraftOperation =
  | { op: "add_entity"; entity: EntitySeed; alias?: string | null }
  | { op: "remove_entity"; entity_id: DraftEntityReference }
  | { op: "set_seed"; entity_id: DraftEntityReference; parameter: DraftVariable; value: number }
  | { op: "add_dimension"; entity_id: DraftEntityReference; parameter: DraftVariable; value: number; alias?: string | null }
  | { op: "add_centre"; entity_a: DraftEntityReference; entity_b: DraftEntityReference }
  | { op: "remove_constraint"; constraint_id: DraftConstraintReference }
  | { op: "set_dimension"; constraint_id: DraftConstraintReference; value: number }
  | { op: "set_driver"; parameter: string; value: number }
  | { op: "add_driver"; parameter: string; value: number; unit?: "mm" | "scalar" }
  | { op: "bind_dimension"; constraint_id: DraftConstraintReference; expression: string }
  | { op: "set_extrusion"; amount: number };
export interface SketchDraft {
  id: string; base_revision: number; revision: number; ledger_id: string; profile_id: string; is_new: boolean;
  definition: { entities: ProfileEntity[]; constraints: (DimensionConstraint | CentreConstraint)[] };
  relationships: Relationships; solution: ProfileSolution | null; diagnostics: string[]; extrusion_amount: number | null;
  extrusion_id: string | null;
}
export interface DraftStart {
  type: "sketch.draft_start"; message_id: string; base_revision: number; profile_id?: string | null;
}
interface DraftRequest { message_id: string; base_revision: number; draft_id: string; draft_revision: number; }
export interface DraftUpdate extends DraftRequest { type: "sketch.draft_update"; operations: DraftOperation[]; }
export interface DraftAction extends DraftRequest { type: "sketch.draft_action"; action: "finish" | "discard"; }
export interface DraftState { type: "sketch.draft_state"; message_id: string; session_id: string; draft: SketchDraft; }
export interface DraftClosed { type: "sketch.draft_closed"; message_id: string; session_id: string; draft_id: string; }

export interface DraftPrompt extends DraftRequest {
  type: "sketch.prompt"; prompt: string; selected_entity_id?: string | null; reply_to?: string | null;
}
export interface DraftProposalDecision extends DraftRequest {
  type: "sketch.proposal_decision"; proposal_id: string; selected_entity_id?: string | null; action: "update" | "cancel";
}
export interface DraftProposal {
  type: "sketch.proposal"; message_id: string; session_id: string; draft_id: string; draft_revision: number;
  base_revision: number; selected_entity_id: string | null; proposal_id: string; summary: string; question: string | null;
  assumptions: string[]; interpretation: string[]; changes: { label: string; before: string; after: string }[]; checks: string[];
}

export interface BoxCreationParams { length: number; width: number; height: number; }
export interface CylinderCreationParams { diameter: number; height: number; }
export interface HoleCreationParams { diameter: number; depth?: number | null; through: boolean; }
export interface ExtrudeCreationParams { amount: number; target_feature: string; }
export type CommandPlacement = Omit<Placement, "relative_to"> & { relative_to: null };

export interface GearSettings { module: number; teeth: number; height: number; pressure_angle_deg: number; shift: number; }
export interface GearCapabilitiesRequest { type: "design.gear.capabilities"; message_id: string; }
export interface GearCapabilitiesResponse extends GearCapabilitiesRequest {
  session_id: string; version: 1; scope: "source"; length_unit: "mm";
  operations: ["add_gear", "update_gear"]; axis: "+Z"; additive_only: true;
  teeth_min: 3; teeth_max: 128; max_active_gears: 1;
}
export type CommandOperation =
  | ({ op: "add_hollow_post_bore"; name: string; post_feature_id: string } & PostBoreSettings)
  | ({ op: "update_hollow_post_bore"; feature_id: string } & PostBoreSettings)
  | { op: "add_hollow_floor_boss"; name: string; hollow_feature_id: string; diameter: number; height: number; center_uv: [number, number] }
  | { op: "add_hollow_floor_hole"; name: string; hollow_feature_id: string; diameter: number; center_uv: [number, number] }
  | { op: "update_hollow_floor_boss"; feature_id: string; diameter: number; height: number; center_uv: [number, number] }
  | { op: "update_hollow_floor_hole"; feature_id: string; diameter: number; center_uv: [number, number] }
  | { op: "add_hollow"; name: string; thickness: number; opening: import("./ledger").HollowOpeningReference }
  | { op: "update_hollow"; feature_id: string; thickness: number }
  | { op: "add_fillet"; name: string; radius: number; edge: import("./ledger").EdgeReference }
  | { op: "update_fillet"; feature_id: string; radius: number }
  | { op: "add_chamfer"; name: string; width: number; edge: import("./ledger").EdgeReference }
  | { op: "update_chamfer"; feature_id: string; width: number }
  | (GearSettings & { op: "add_gear"; name: string; operation: "add"; placement: CommandPlacement })
  | (GearSettings & { op: "update_gear"; feature_id: string })
  | { op: "add_revolve"; name: string; operation: "add" | "subtract"; placement: CommandPlacement; vertices: [number, number][]; angle: number }
  | { op: "prepare_revolve_edges"; feature_id: string }
  | { op: "update_revolve_corners"; feature_id: string; corners: {id: string | null; position: [number, number]}[]; angle: number }
  | { op: "update_revolve"; feature_id: string; vertices: [number, number][]; angle: number }
  | { op: "add_linear_pattern"; name: string; target_feature: string; count: number; spacing: number; direction: PatternDirection }
  | { op: "add_circular_pattern"; name: string; target_feature: string; count: number; center_xy: [number, number] }
  | { op: "update_linear_pattern"; feature_id: string; count: number; spacing: number; direction: PatternDirection }
  | { op: "update_circular_pattern"; feature_id: string; count: number; center_xy: [number, number] }
  | { op: "set_dimension"; feature_id: string; parameter: "length" | "width" | "height" | "diameter" | "depth" | "amount"; value: number }
  | { op: "set_origin"; feature_id: string; axis: "x" | "y" | "z"; value: number }
  | { op: "add_feature"; kind: "box"; name: string; operation: "add" | "subtract"; placement: CommandPlacement; parameters: BoxCreationParams }
  | { op: "add_feature"; kind: "cylinder"; name: string; operation: "add" | "subtract"; placement: CommandPlacement; parameters: CylinderCreationParams }
  | { op: "add_feature"; kind: "hole"; name: string; operation: "add" | "subtract"; placement: CommandPlacement; parameters: HoleCreationParams }
  | { op: "add_feature"; kind: "extrude"; name: string; operation: "add" | "subtract"; placement: CommandPlacement; parameters: ExtrudeCreationParams }
  | { op: "set_suppressed"; feature_id: string; suppressed: boolean }
  | { op: "remove_feature"; feature_id: string };

export interface DesignCommand {
  type: "design.command";
  message_id: string;
  base_revision: number;
  ledger_id: string;
  scope: "source";
  operations: CommandOperation[];
}

export type PartOperation = Extract<CommandOperation, { op: "add_feature"; kind: "box" | "cylinder" | "hole" } | { op: "add_gear" | "add_revolve" }>;
export interface MultipartPlan {
  target: { mode: "initialize"; name: string }
    | { mode: "add_group"; name: string; instance_name: string; placement: AbsoluteAssemblyPlacement };
  sources: { key: string; name: string; steps: PartCreationStep[];
    threaded_hardware?: { kind: "bolt"; length: number } | { kind: "nut" } | null }[];
  instances: { key: string; name: string; placement: AbsoluteAssemblyPlacement;
    source: { kind: "new"; key: string } | { kind: "existing"; ledger_id: string } }[];
}
export interface MultipartCreate extends MultipartPlan {
  type: "design.multipart.create"; version?: 1; message_id: string; base_revision: number; primary_ledger_id: string;
}
export interface MultipartPlanRequest { version?: 1; message_id: string; base_revision: number; primary_ledger_id: string; }
export interface MultipartPrompt extends MultipartPlanRequest {
  type: "design.multipart.prompt"; mode: "initialize" | "add_group"; prompt: string;
  images?: InlineImage[]; reply_to?: string | null; mounting_handoff?: string | null;
}
export interface PlacementFit {
  lower: string; upper: string; axis: "X" | "Y" | "Z"; movable?: string;
  lower_tolerance?: number; upper_tolerance?: number;
}
export interface MultipartPlanDecision extends MultipartPlanRequest {
  fit?: PlacementFit;
  type: "design.multipart.plan.decision"; plan_id: string; action: "generate" | "discard";
}
export interface MultipartPlanRevise extends MultipartPlanRequest {
  type: "design.multipart.plan.revise"; plan_id: string; plan: MultipartPlan;
}
export interface MultipartPromptCapabilitiesRequest extends MultipartPlanRequest { type: "design.multipart.prompt.capabilities"; }
export interface MultipartPromptCapabilitiesResponse extends MultipartPromptCapabilitiesRequest {
  available: boolean; can_revise?: boolean; vision_available: boolean; reason: string | null; limits: MultipartCapabilitiesResponse;
  max_turns: 4; planning_timeout_s: 60; max_context_bytes: 200000; max_output_tokens: number;
}
export interface MultipartPlanResponse extends MultipartPlanRequest {
  type: "design.multipart.plan"; plan_id: string; revised_from?: string | null;
  result: { kind: "ready"; plan: MultipartPlan; description: string; summary: string;
    assumptions: { field: string; value: string | number | boolean | null; basis: string; confidence: number }[]; limitations: string[]; fixed_geometry?: boolean; can_refine?: boolean;
    conflict?: { instances: string[]; question: string; volume_mm3: number } | null }
    | { kind: "clarification"; question: string; hardware_suggestion?: boolean } | { kind: "unsupported"; reason: string };
}
export interface MultipartPlanningStatus {
  type: "design.multipart.planning.status"; version: 1; message_id: string; plan_id: string | null;
  phase: "thinking" | "ready" | "clarification" | "unsupported" | "discarded" | "cancelled" | "failed";
  assistant_mode?: "initialize" | "add_group" | null;
}
export interface MultipartCancel { type: "design.multipart.cancel"; version?: 1; message_id: string; request_id: string; }
export interface MultipartCapabilitiesRequest { type: "design.multipart.capabilities"; version?: 1; message_id: string; }
export interface MultipartCapabilitiesResponse extends MultipartCapabilitiesRequest {
  version: 1; session_id: string; revision: number; can_initialize: boolean; can_add_group: boolean; reason: string | null;
  max_new_sources: 8; max_steps_per_source: 24; max_total_steps: 96; max_pattern_copies: 128; max_instances: 16;
  max_sources: 32; max_subassemblies: 8; max_components: 32; max_leaves: 64; max_depth: 3;
  max_expanded_work: 512; batch_timeout_s: 180; creation_version: 3; placement_only: true;
}
export interface MultipartStatus {
  type: "design.multipart.status"; version: 1; message_id: string;
  phase: "admitted" | "compiling" | "building_source" | "building_assembly" | "verifying" | "preview_ready" | "cancelled" | "failed";
  completed_sources: number; total_sources: number; source_name: string | null;
}
export type PartRecipeFeature = PartOperation
  | (Omit<Extract<CommandOperation, { op: "add_linear_pattern" }>, "target_feature"> & { target_local_id: string })
  | (Omit<Extract<CommandOperation, { op: "add_circular_pattern" }>, "target_feature"> & { target_local_id: string });
export interface PartCreationStep { op: "create_step"; local_id: string; feature: PartRecipeFeature; }
export type PartCreate = { type: "design.part.create"; message_id: string; base_revision: number; name: string }
  & ({ creation_version?: 1 | 2; operations: PartOperation[] } | { creation_version: 3; operations: PartCreationStep[] });
export interface PartRename { type: "design.part.rename"; message_id: string; base_revision: number; ledger_id: string; name: string; }
export interface PartPrompt { conversation?: ConversationControl | null; creation_version?: 1 | 2 | 3; type: "design.part.prompt"; message_id: string; base_revision: number; name: string; prompt: string; images: InlineImage[]; }
export interface PartViewRequest { type: "design.part.view"; message_id: string; base_revision: number; ledger_id: string; component_path?: string[] | null; }
export interface PartViewReady { type: "design.part.view_ready"; message_id: string; session_id: string; revision: number;
  ledger_id: string; view_id: string; glb_url: string | null; step_url: string | null; empty: boolean;
  component_path?: string[] | null; source_to_project?: number[] | null; context_glb_url?: string | null; context_warning?: string | null; }
export interface PartCapabilitiesRequest { version?: 1 | 2 | 3; type: "design.part.capabilities"; message_id: string; }
export type PartCapabilitiesResponse = { type: "design.part.capabilities"; message_id: string; session_id: string;
  max_operations: 32; max_sources: 32; source_view: true; source_context?: true; rename_source?: true; }
  & ({ version: 1; starter_kinds: ["box", "cylinder"] } | { version: 2; starter_kinds: ["box", "cylinder", "revolve", "gear"] }
    | { version: 3; starter_kinds: ["box", "cylinder", "revolve", "gear"]; local_references: true;
        pattern_operations: ["add_linear_pattern", "add_circular_pattern"]; max_pattern_copies: 128 });

export type AssemblyOperation =
  | { op: "initialize_assembly"; name: string }
  | { op: "add_instance"; source_ledger_id: string; name: string; placement: AbsoluteAssemblyPlacement }
  | { op: "duplicate_instance"; component_id: string; name: string; placement: AbsoluteAssemblyPlacement }
  | { op: "set_instance_placement"; component_id: string; placement: AbsoluteAssemblyPlacement }
  | { op: "rename_instance"; component_id: string; name: string }
  | { op: "make_independent"; component_id: string; name: string }
  | { op: "remove_instance"; component_id: string }
  | { op: "add_planar_attachment"; component_a: string; component_b: string; target_a: PlanarPick; target_b: PlanarPick }
  | { op: "add_rigid_joint"; component_a: string; component_b: string; target_a: AssemblyAnchor; target_b: AssemblyAnchor }
  | { op: "remove_joint"; joint_id: string }
  | { op: "create_subassembly"; name: string; instance_name: string; placement: AbsoluteAssemblyPlacement;
      children: { source_ledger_id: string; name: string; placement: AbsoluteAssemblyPlacement }[] };
export interface PlanarPick { reference: SurfaceReference; point: Vec3; normal: Vec3; }
export interface AssemblyAnchor { point: [number, number, number]; normal: [number, number, number] | null; }
export interface AbsoluteAssemblyPlacement { origin: [number, number, number]; rotation_deg: [number, number, number]; }
export interface AssemblyCommand { type: "design.assembly.command"; message_id: string; base_revision: number;
  ledger_id: string; owner_path?: string[]; scope: "assembly_definition" | "occurrence"; operations: AssemblyOperation[]; }
export type AssemblyCapabilitiesRequest = { type: "design.assembly.capabilities"; message_id: string } &
  ({ version?: 1 } | { version: 2 | 3 | 4; ledger_id: string; owner_path: string[] });
export type AssemblyCapabilitiesResponse = { type: "design.assembly.capabilities"; message_id: string;
  session_id: string; revision: number; ledger_id: string; can_initialize: boolean; can_edit: boolean;
  reason: string | null; operations: string[]; max_operations: 16; max_components: 32; max_leaves: 128; max_depth: 8; } &
  ({ version: 1 } | { version: 2 | 3 | 4; owner_path: string[]; max_subassemblies: 8; max_initial_children: 16 });

export type ClientMessage =
  | MultipartCreate | MultipartCancel | MultipartCapabilitiesRequest
  | MultipartPrompt | MultipartPlanDecision | MultipartPlanRevise | MultipartPromptCapabilitiesRequest
  | AssemblyCommand | AssemblyCapabilitiesRequest | AssemblyPrompt | AssemblyPromptCapabilitiesRequest
  | PartCreate | PartRename | PartPrompt | PartViewRequest | PartCapabilitiesRequest
  | ClientHello | UserPrompt | SpatialProbe | LedgerRequest | LedgerCreate
  | SessionReset | SessionUndo | SessionRedo | Ping | ClientLog | ParameterEdit | NamedParameterEdit | SketchDimensionEdit | PreviewDecision
  | DraftStart | DraftUpdate | DraftAction | DraftPrompt | DraftProposalDecision | DesignCommand | CapabilitiesRequest
  | DesignPrompt | PromptCapabilitiesRequest | PatternCapabilitiesRequest | GearCapabilitiesRequest | EdgeCapabilitiesRequest | HollowCapabilitiesRequest | PostBoreCapabilitiesRequest | HollowBossCapabilitiesRequest | HollowHoleCapabilitiesRequest | ChamferCapabilitiesRequest | EdgeCandidatesRequest;
export type ClientFrame = ClientMessage;

export interface Limits {
  max_prompt_chars: number;
  max_patch_ops: number;
  max_features: number;
  build_timeout_s: number;
  startup_timeout_s?: number;
  max_images: number;
  max_image_bytes: number;
}

export interface SessionReady {
  conversation_version?: 1;
  unified_chat?: boolean;
  type: "session.ready";
  session_id: string;
  contract_version: string;
  store: Record<string, Ledger>;
  revision: number;
  can_undo: boolean;
  can_redo: boolean;
  project_id: string | null;
  project_name: string;
  saved_revision: number | null;
  limits: Limits;
  primary_ledger_id?: string | null;
  agents_available: boolean;
}

export type AgentPhase =
  | "routing" | "locating" | "thinking" | "patching"
  | "building" | "exporting" | "done";

export interface AgentStatus {
  type: "agent.status";
  message_id: string;
  phase: AgentPhase;
  detail: string;
  elapsed_ms: number;
}

export interface AgentMessage {
  type: "agent.message";
  message_id: string;
  text: string;
  assumptions: Assumption[];
  needs_clarification: boolean;
}

export interface PatchRecord {
  op: string;
  path: string;
  value?: unknown;
  from?: string | null;
  ledger_id?: string | null;
}

export interface LedgerUpdated {
  type: "ledger.updated";
  message_id: string;
  ledger_id?: string | null;
  revision: number;
  store: Record<string, Ledger>;
  can_undo: boolean;
  can_redo: boolean;
  patch: PatchRecord[];
  summary: string;
}

export type ArtifactKind = "glb" | "step";

export interface BlobRef {
  artifact: ArtifactKind;
  content_type: string;
  bytes: number;
  sha256: string;
  url: string;
}
export type BlobDescriptor = BlobRef;

export interface WireBuildStats {
  bbox?: Record<string, number[]> | null;
  volume_mm3?: number | null;
  face_count?: number | null;
  build_ms?: number | null;
  export_ms?: number | null;
}

export interface GeometryReady {
  type: "geometry.ready";
  message_id: string;
  revision: number;
  blobs: BlobRef[];
  stats: WireBuildStats;
  warnings: string[];
  stub: boolean;
  empty: boolean;
}

export interface GeometryFailed {
  type: "geometry.failed";
  message_id: string;
  current_revision: number;
  code: ErrorCode;
  message: string;
  feature_id?: string | null;
  detail?: Record<string, unknown> | null;
}

export interface WireEntityRef { kind: string; index: number; revision: number; }

export interface SpatialHitFrame {
  entity?: WireEntityRef | null;
  point: Vec3;
  normal?: Vec3 | null;
  distance_mm: number;
  component_id?: string | null;
  feature_id?: string | null;
  feature_name?: string | null;
  feature_kind?: string | null;
  descriptor?: string;
  area_mm2?: number | null;
  confidence?: number;
}

export interface SpatialResult {
  type: "spatial.result";
  message_id: string;
  hit: SpatialHitFrame | null;
}

export interface ErrorMessage {
  type: "error";
  message_id?: string | null;
  code: ErrorCode;
  message: string;
  detail?: string | null;
  recoverable: boolean;
  interference?: Interference | null;
}

export interface Pong { type: "pong"; t: number; }

export interface PreviewChange { ledger_id: string; path: string; before: unknown; after: unknown; }
export interface PreviewReady {
  warnings?: string[];
  independence?: { component_path: string[]; old_source_id: string; new_source_id: string; name: string; copied_assemblies: number } | null;
  attachment_contacts?: { definition_id: string; joint_id: string; separation_mm: number; normal_residual: number; area_mm2: number; references_resolved: true; contact_verified: true }[];
  type: "design.preview"; message_id: string; preview_id: string; base_revision: number;
  summary: string; prompt: string; changes: PreviewChange[]; checks: string[];
  assumptions: Assumption[]; glb_url: string | null; step_url: string | null; empty: boolean;
  display_ledger_id?: string | null; source_glb_url?: string | null; source_step_url?: string | null; source_empty?: boolean;
  context_component_path?: string[] | null; source_to_project?: number[] | null; context_warning?: string | null;
  draft_id?: string | null; draft_revision?: number | null;
}
export interface PreviewClosed { type: "design.preview_closed"; message_id: string; preview_id: string; }

export type ServerMessage =
  | ConversationState
  | MultipartCapabilitiesResponse | MultipartStatus
  | MultipartPromptCapabilitiesResponse | MultipartPlanResponse | MultipartPlanningStatus
  | EdgeCapabilitiesResponse | HollowCapabilitiesResponse | PostBoreCapabilitiesResponse | HollowBossCapabilitiesResponse | HollowHoleCapabilitiesResponse | ChamferCapabilitiesResponse | EdgeCandidatesResponse
  | AssemblyCapabilitiesResponse | AssemblyPromptCapabilitiesResponse
  | PartViewReady | PartCapabilitiesResponse | GearCapabilitiesResponse
  | SessionReady | CapabilitiesResponse | PromptCapabilitiesResponse | PatternCapabilitiesResponse | AgentStatus | AgentMessage | LedgerUpdated | GeometryReady
  | GeometryFailed | SpatialResult | ErrorMessage | Pong | PreviewReady | PreviewClosed | DraftState | DraftClosed | DraftProposal;
export type ServerFrame = ServerMessage;

export interface ChamferCapabilitiesRequest { type: "design.chamfer.capabilities"; message_id: string; }
export interface ChamferCapabilitiesResponse extends ChamferCapabilitiesRequest {
  session_id: string; version: 1; operations: ["chamfer"]; mode: "equal_distance";
}
export interface HollowBossCapabilitiesRequest { type: "design.hollow_boss.capabilities"; message_id: string; }
export interface HollowBossCapabilitiesResponse extends HollowBossCapabilitiesRequest {
  session_id: string; version: 1; operations: ["add_hollow_floor_boss", "update_hollow_floor_boss"];
  mode: "solid_floor_post"; source_kinds: ["box", "cylinder"]; max_posts: 16;
}
export interface HollowHoleCapabilitiesRequest { type: "design.hollow_hole.capabilities"; message_id: string; }
export interface HollowHoleCapabilitiesResponse extends HollowHoleCapabilitiesRequest {
  session_id: string; version: 1; operations: ["add_hollow_floor_hole", "update_hollow_floor_hole"];
  mode: "through_floor"; source_kinds: ["box", "cylinder"]; max_holes: 16;
}
export interface HollowCapabilitiesRequest { type: "design.hollow.capabilities"; message_id: string; }
export interface HollowCapabilitiesResponse extends HollowCapabilitiesRequest {
  session_id: string; version: 1; operations: ["add_hollow", "update_hollow"];
  direction: "inward"; source_kinds: ["box", "cylinder"]; max_openings: 1;
}
export interface EdgeCapabilitiesRequest { type: "design.edge.capabilities"; message_id: string; version?: 1 | 2 | 3 | 4 | 5 | 6 | 7; }
export interface EdgeCapabilitiesResponse extends EdgeCapabilitiesRequest {
  session_id: string; version: 1 | 2 | 3 | 4 | 5 | 6 | 7; curves: ["line", "circle"]; operations: ["fillet"];
  reference_versions?: [1, 2] | [1, 2, 3] | [1, 2, 3, 4] | [1, 2, 3, 4, 5] | [1, 2, 3, 4, 5, 6] | [1, 2, 3, 4, 5, 6, 7]; pattern_classes?: ["linear_row", "circular_full"];
  revolve_classes?: ["rectilinear_full"];
  hollow_classes?: ["cup_rims", "floor_hole_openings", "post_tops", "post_bore_entrances"];
  max_hollow_finishes?: 8;
  rectangular_rims?: { operations: ["chamfer"] | ["fillet", "chamfer"]; selection: "complete_perimeter" };
  profile_classes?: ["rectangle", "circle"];
}
export interface EdgeCandidatesRequest {
  type: "design.edge.candidates"; message_id: string; ledger_id: string; base_revision: number; reference_version?: 1 | 2 | 3 | 4 | 5 | 6 | 7;
}
export interface EdgeCandidate { id: string; label: string; reference: import("./ledger").EdgeReference; points: Vec3[]; }
export interface EdgeCandidatesResponse extends EdgeCandidatesRequest { session_id: string; candidates: EdgeCandidate[]; }

export interface BlobHeader {
  type: "geometry.blob";
  revision: number;
  artifact: ArtifactKind;
  bytes: number;
}

export const MAX_BLOB_HEADER_BYTES = 4096;

export function decodeBlobFrame(frame: ArrayBuffer): { header: BlobHeader; payload: ArrayBuffer } {
  if (frame.byteLength < 4) throw new Error("binary frame shorter than its length prefix");
  const view = new DataView(frame);
  const size = view.getUint32(0, false);
  if (size === 0 || size > MAX_BLOB_HEADER_BYTES) {
    throw new Error(`implausible blob header length: ${size}`);
  }
  if (frame.byteLength < 4 + size) throw new Error("binary frame truncated inside its header");
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(frame, 4, size))) as BlobHeader;
  const payload = frame.slice(4 + size);
  if (payload.byteLength !== header.bytes) {
    throw new Error(`blob payload is ${payload.byteLength} bytes, header declared ${header.bytes}`);
  }
  return { header, payload };
}

const SERVER_MESSAGE_TYPES = new Set([
  "conversation.state",
  "design.multipart.capabilities", "design.multipart.status",
  "design.multipart.prompt.capabilities", "design.multipart.plan", "design.multipart.planning.status",
  "design.assembly.prompt.capabilities",
  "design.assembly.capabilities",
  "design.part.capabilities", "design.part.view_ready",
  "design.pattern.capabilities",
  "design.prompt.capabilities",
  "session.ready", "agent.status", "agent.message", "ledger.updated",
  "geometry.ready", "geometry.failed", "spatial.result", "error", "pong",
  "design.preview", "design.preview_closed",
  "design.hollow.capabilities",
  "design.post_bore.capabilities", "design.hollow_boss.capabilities", "design.hollow_hole.capabilities",
  "design.capabilities",
  "sketch.draft_state", "sketch.draft_closed", "sketch.proposal",
]);

const CLIENT_MESSAGE_TYPES = new Set([
  "design.multipart.create", "design.multipart.cancel", "design.multipart.capabilities",
  "design.multipart.prompt", "design.multipart.plan.decision", "design.multipart.plan.revise", "design.multipart.prompt.capabilities",
  "design.assembly.prompt", "design.assembly.prompt.capabilities",
  "design.assembly.command",
  "design.assembly.capabilities",
  "design.part.capabilities", "design.part.create", "design.part.rename", "design.part.prompt", "design.part.view",
  "design.pattern.capabilities",
  "design.prompt", "design.prompt.capabilities",
  "client.hello", "user.prompt", "spatial.probe", "ledger.request",
  "ledger.create", "session.reset", "session.undo", "session.redo", "ping", "client.log",
  "design.parameter", "design.named_parameter", "design.sketch_dimension", "design.preview_decision",
  "sketch.draft_start", "sketch.draft_update", "sketch.draft_action", "sketch.prompt", "sketch.proposal_decision",
  "design.command",
  "design.hollow.capabilities",
  "design.post_bore.capabilities", "design.hollow_boss.capabilities", "design.hollow_hole.capabilities",
  "design.capabilities",
]);

export function isClientMessage(value: unknown): value is ClientMessage {
  return typeof value === "object" && value !== null
    && CLIENT_MESSAGE_TYPES.has(String((value as { type?: unknown }).type));
}

export function isServerMessage(value: unknown): value is ServerMessage {
  return typeof value === "object" && value !== null
    && SERVER_MESSAGE_TYPES.has(String((value as { type?: unknown }).type));
}

export interface PostBoreCapabilitiesRequest { type: "design.post_bore.capabilities"; message_id: string; }
export interface PostBoreCapabilitiesResponse extends PostBoreCapabilitiesRequest {
  session_id: string; version: 1; operations: ["add_hollow_post_bore", "update_hollow_post_bore"];
  modes: ["blind", "to_floor"]; owner_kinds: ["hollow_floor_boss"];
  max_bores: 16; one_per_post: true; preserves_floor: true;
}
