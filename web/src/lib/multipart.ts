import type { MultipartPlan, MultipartPlanResponse, MultipartPromptCapabilitiesResponse } from "./types";

export interface MultipartState {
  active: boolean;
  mode: "initialize" | "add_group";
  brief: string;
  mountingHandoff?: string;
  capabilities: MultipartPromptCapabilitiesResponse | null;
  discovery: string | null;
  request: { id: string; kind: "prompt" | "revise" | "generate" | "discard"; started?: boolean } | null;
  cancelId: string | null;
  response: MultipartPlanResponse | null;
  phase: "idle" | "planning" | "clarification" | "ready" | "validating" | "generating" | "cancelling" | "preview" | "stale" | "failed";
  error: string | null;
}
export const emptyMultipart = (): MultipartState => ({ active: false, mode: "initialize", brief: "", capabilities: null,
  discovery: null, request: null, cancelId: null, response: null, phase: "idle", error: null });

export interface PlanField { path: (string | number)[]; label: string; value: string | number; integer?: boolean; }
export interface PlanGroup { title: string; note: string; fields: PlanField[]; }

/** Bounded editor; server independently rejects every unlisted structural change. */
export function planGroups(plan: MultipartPlan, sourceNames: Record<string, string> = {}): PlanGroup[] {
  const groups: PlanGroup[] = [];
  const group = (title: string, note: string) => {
    const result: PlanGroup = { title, note, fields: [] }; groups.push(result); return result;
  };
  const field = (g: PlanGroup, path: PlanField["path"], label: string, value: string | number, integer = false) =>
    g.fields.push({ path, label, value, integer });
  const placement = (g: PlanGroup, path: PlanField["path"], value: { origin: number[]; rotation_deg: number[] }, prefix: string) => {
    for (const [key, unit] of [["origin", "mm"], ["rotation_deg", "degrees"]] as const)
      value[key].forEach((v, i) => field(g, [...path, key, i], `${prefix} ${key === "origin" ? "position" : "rotation"} ${"XYZ"[i]} (${unit})`, v));
  };
  const target = group("Assembly", "Placements only. No new mating or motion constraints.");
  field(target, ["target", "name"], "Assembly name", plan.target.name);
  if (plan.target.mode === "add_group") {
    field(target, ["target", "instance_name"], "Group instance name", plan.target.instance_name);
    placement(target, ["target", "placement"], plan.target.placement, "Group in project");
  }
  plan.sources.forEach((source, i) => {
    const count = plan.instances.filter(v => v.source.kind === "new" && v.source.key === source.key).length;
    const g = group(source.name, `New source; used ${count} time(s). ${count > 1 ? "These instances share geometry." : ""} Feature coordinates are source-local.`);
    field(g, ["sources", i, "name"], "Part name", source.name);
    const hardware = source.threaded_hardware;
    if (hardware) {
      g.note += hardware.kind === "bolt"
        ? ` Modeled 6 mm × 1 mm bolt, ${hardware.length} mm under the head with a threaded tip.`
        : " Round nut with modeled 6 mm × 1 mm through thread.";
    }
    source.steps.forEach((step, j) => {
      const f = step.feature, path = ["sources", i, "steps", j, "feature"];
      const label = `${j + 1}. ${f.name}`;
      if (f.op === "add_feature") {
        g.note += ` ${f.name}: ${f.operation === "subtract" ? "remove material with" : "add"} ${f.kind === "box" ? "a box" : f.kind === "cylinder" ? "a cylinder" : "a hole"}.`;
        const labels: Record<string, string> = { length: "length", width: "width", height: "height", diameter: "diameter", depth: "blind depth" };
        for (const [key, value] of Object.entries(f.parameters))
          if (key in labels && typeof value === "number") field(g, [...path, "parameters", key], `${label}: ${labels[key]} (mm)`, value);
        if (f.kind === "hole") g.note += ` ${f.name}: ${f.parameters.through ? "through hole" : "blind hole"}.`;
      } else if (f.op === "add_gear") {
        for (const [key, name] of [["module", "module (mm)"], ["teeth", "teeth"], ["height", "height (mm)"], ["pressure_angle_deg", "pressure angle (degrees)"], ["shift", "profile shift"]] as const)
          field(g, [...path, key], `${label}: ${name}`, f[key], key === "teeth");
      } else if (f.op === "add_revolve") {
        field(g, [...path, "angle"], `${label}: sweep (degrees)`, f.angle);
        g.note += ` ${f.name} profile points (radius, height in mm): ${f.vertices.map(p => p.join(", ")).join("; ")}.`;
      } else {
        field(g, [...path, "count"], `${label}: total copies including original`, f.count, true);
        const seed = source.steps.find(s => s.local_id === f.target_local_id)?.feature.name ?? "Earlier feature";
        if (f.op === "add_linear_pattern") {
          field(g, [...path, "spacing"], `${label}: spacing (mm)`, f.spacing);
          g.note += ` ${f.name}: repeats ${seed} along ${f.direction}.`;
        } else {
          f.center_xy.forEach((value, k) => field(g, [...path, "center_xy", k], `${label}: centre ${"XY"[k]} (mm)`, value));
          g.note += ` ${f.name}: repeats ${seed} through a full circle about Z.`;
        }
      }
      if ("placement" in f) placement(g, [...path, "placement"], f.placement, label);
    });
  });
  plan.instances.forEach((instance, i) => {
    const source = instance.source;
    const name = source.kind === "new" ? plan.sources.find(s => s.key === source.key)?.name : sourceNames[source.ledger_id];
    const g = group(instance.name, `${source.kind === "new" ? "New" : "Reused existing"} source: ${name || "Accepted part"}. Coordinates in ${plan.target.mode === "add_group" ? "new group" : "project"}.`);
    field(g, ["instances", i, "name"], "Instance name", instance.name);
    placement(g, ["instances", i, "placement"], instance.placement, "Instance");
  });
  return groups;
}

export const fieldKey = (field: PlanField) => field.path.join(".");
export function revisePlan(plan: MultipartPlan, edits: Record<string, string>): MultipartPlan {
  const copy: MultipartPlan = JSON.parse(JSON.stringify(plan));
  for (const field of planGroups(plan).flatMap(g => g.fields)) {
    const text = edits[fieldKey(field)];
    if (text === undefined) continue;
    const value = typeof field.value === "number" ? Number(text.trim()) : text.trim();
    if (!text.trim() || (typeof value === "number" && (!Number.isFinite(value) || (field.integer && !Number.isInteger(value)))))
      throw new Error(`Enter a valid value for ${field.label}.`);
    let parent: any = copy;
    for (const key of field.path.slice(0, -1)) parent = parent[key];
    parent[field.path.at(-1)!] = value;
  }
  return copy;
}
