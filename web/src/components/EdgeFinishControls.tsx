import { useEffect, useState } from "react";
import { useStore } from "../lib/store";
import type { EdgeReference, FilletFeature, ChamferFeature } from "../lib/types";
import { NumericInput } from "./NumericInput";
import { requestNumericDraftDiscard } from "../lib/featureCommands";

export function EdgeFinishControls({ ledgerId, feature, edge, operation = "fillet" }: {
  ledgerId: string; feature?: FilletFeature | ChamferFeature; edge?: EdgeReference; operation?: "fillet" | "chamfer";
}) {
  const state = useStore();
  const reference = feature?.parameters.edge ?? edge;
  const rectangular = reference?.version === 6 || reference?.version === 7;
  const chamfer = (feature?.kind ?? operation) === "chamfer", label = chamfer ? "Chamfer" : "Fillet";
  const initial = String(feature ? feature.kind === "chamfer" ? feature.parameters.width : feature.parameters.radius : 1);
  const [radius, setRadius] = useState(initial), [dirty, setDirty] = useState(false);
  const [requestId, setRequestId] = useState<string | undefined>();
  const error = requestId ? state.conversation.find(item => item.kind === "error" && item.error?.requestId === requestId) : undefined;
  const reset = () => { setRadius(initial); setDirty(false); setRequestId(undefined); };
  useEffect(() => setRequestId(undefined), [ledgerId, feature?.id, edge, state.sessionId, state.sessionRevision]);
  useEffect(() => {
    if (!dirty) return;
    const guard = (event: Event) => {
      const decision = (event as CustomEvent<{ discard?: boolean }>).detail;
      decision.discard ??= window.confirm("Discard unsent edge finishing edits and change target?");
      if (decision.discard) reset(); else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits", guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits", guard);
  });
  const blocked = !state.edgeAvailable || (reference?.version === 6 && !chamfer) || (feature?.parameters.edge.version ?? edge?.version ?? 1) > state.edgeVersion || (chamfer && !state.chamferAvailable) || state.busy || !!state.preview || !!state.draft || state.draftStarting
    || state.sourceLoading || state.connection !== "open" || state.model?.source === "local" || !!state.faceAttachment;
  return <div className="space-y-2 text-11">
    <p>{rectangular ? `${chamfer ? "Chamfer" : "Round"} complete ${reference.perimeter} rim - 4 sides and their corners.` : `${chamfer ? "Chamfer" : "Round"} one straight edge or full circular rim.`} Geometry edits affect all uses of this source.</p>
    {chamfer && <p>Distance is measured on each original face, not across the slanted bevel. Supported corners produce a 45Â° bevel.</p>}
    <form aria-label={`${label} settings`} onSubmit={event => {
      event.preventDefault(); const value = Number(radius);
      if (blocked || feature?.suppressed || !Number.isFinite(value) || value <= 0) return;
      if (feature) setRequestId(state.previewFeatureCommand(ledgerId, [chamfer
        ? { op: "update_chamfer", feature_id: feature.id, width: value }
        : { op: "update_fillet", feature_id: feature.id, radius: value }]));
      else if (edge) setRequestId(state.previewFeatureCommand(ledgerId, [chamfer
        ? { op: "add_chamfer", name: "Edge chamfer", width: value, edge }
        : { op: "add_fillet", name: "Edge fillet", radius: value, edge }]));
    }}>
      <fieldset disabled={blocked || feature?.suppressed} className="space-y-2">
        <label className="block">{chamfer ? "Distance on each face (mm)" : "Radius (mm)"}<NumericInput aria-label={chamfer ? "Chamfer distance on each face (mm)" : "Fillet radius (mm)"} required min={1e-7} step="any"
          value={radius} className="w-full rounded border border-hairline bg-canvas p-1"
          onChange={event => { setRadius(event.target.value); setDirty(true); }} /></label>
        <div className="flex gap-3"><button className="text-accent" disabled={!!feature && !dirty}>Preview {chamfer ? "chamfer" : "fillet"}</button>
          <button type="button" className="text-accent" onClick={reset}>Reset</button>
          <button type="button" className="text-accent" disabled={!state.agentsAvailable || !state.featurePromptAvailable}
            onClick={() => feature ? state.startFeaturePrompt(ledgerId, feature.id) : edge && state.startEdgePrompt(ledgerId, edge, operation)}>Edit with AI</button></div>
      </fieldset>
    </form>
    {error && <p role="alert" className="text-red">{error.text} Cancel this edit or try a smaller size. The accepted part is unchanged.</p>}
    {feature && <div className="flex gap-3">
      <button className="text-accent" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{ op: "set_suppressed", feature_id: feature.id, suppressed: !feature.suppressed }]))}>{feature.suppressed ? "Preview restore" : "Preview suppress"}</button>
      <button className="text-red" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{ op: "remove_feature", feature_id: feature.id }]))}>Preview removal</button>
    </div>}
    <p className="text-ink-3">If an upstream edit loses the edge, cancel that edit or suppress/remove this feature first. Choose a different edge by removing and recreating the feature.</p>
  </div>;
}

export function EdgeSelection({ ledgerId }: { ledgerId: string }) {
  const state = useStore(), view = state.edgeView?.ledgerId === ledgerId ? state.edgeView : null;
  const [operation, setOperation] = useState<"fillet" | "chamfer">("fillet");
  const selected = view?.candidates.find(c => c.id === view.selected);
  const rectangular = selected?.reference.version === 6;
  const activeOperation = rectangular ? "chamfer" : state.chamferAvailable ? operation : "fillet";
  const disabled = !state.edgeAvailable || state.busy || !!state.preview || !!state.draft || state.draftStarting
    || state.sourceLoading || !!state.faceAttachment || state.model?.source === "local" || state.model?.pickMs === undefined
    || state.connection !== "open" || ledgerId !== (state.selectedSourceId ?? state.primaryLedgerId);
  return <details className="my-2" open={view ? true : undefined}><summary className="text-accent">Round or chamfer an edge</summary>
    <p className="my-2">Choose an edge on the visible part. {state.edgeVersion === 7
      ? "Rectangular opening rims support rounding or chamfering around all four sides. Circular rims, floor holes, post tops and bore entrances remain supported. Use up to 8 finishes total; add floor details first. Finishes must leave material between them."
      : state.edgeVersion === 6
      ? "Rectangular opening rims support a chamfer around all four sides. Circular cup rims, floor holes, post tops and bore entrances support rounding or chamfering. Use up to 8 finishes total; add floor details first. Rounded rectangular rims and interacting finishes are unavailable."
      : state.edgeVersion === 5
      ? "Hollow parts support up to 8 circular finishes on cup rims, floor holes, post tops and bore entrances. Add floor details first; existing details remain editable. Rectangular enclosure rims and interacting finishes are unavailable."
      : state.edgeVersion === 4
      ? "Prepared full-circle turned parts support outer rims, bore openings and inside shoulders. Profile extrusions and supported hole patterns are also available. Partial arcs and interacting finishes are unavailable."
      : state.edgeVersion === 3
      ? "Straight rectangular or circular profile extrusions and supported hole patterns are available, one opening per bore. Seams, partial arcs and interacting finishes are unavailable."
      : state.edgeVersion === 2
      ? "Single-row and full-circle hole patterns are supported, one opening per hole. Seams and partial arcs are unavailable."
      : "Circular rims are supported; seams, patterned holes and partial arcs are unavailable."}</p>
    <button className="text-accent disabled:opacity-40" disabled={disabled} aria-pressed={!!view}
      onClick={() => state.setEdgeMode(view ? null : ledgerId)}>{view ? "Return to face selection" : "Select edge"}</button>
    {!state.edgeAvailable && <p>Edge finishing is unavailable on this connection.</p>}
    {view?.loading && <p>Loading native edgesâ€¦</p>}{view?.error && <p role="alert">{view.error}</p>}
    {view && !view.loading && !view.error && !view.candidates.length && <p>No supported, uniquely identifiable edges on this part.</p>}
    {view && !!view.candidates.length && <label className="block my-2">Selected edge
      <select aria-label="Selected edge" className="w-full bg-canvas" value={view.selected ?? ""}
        onChange={event => { if (event.target.value !== (view.selected ?? "")) state.selectEdge(event.target.value || null); }}>
        <option value="">Choose in the viewport or here</option>
        {view.candidates.map(candidate => <option key={candidate.id} value={candidate.id}>{candidate.label}</option>)}
      </select></label>}
    {selected && <>
      <label className="block my-2">Edge finish<select aria-label="Edge finish" className="w-full bg-canvas" disabled={disabled}
        value={activeOperation} onChange={event => {
          if (!requestNumericDraftDiscard(window)) return;
          if (state.featurePromptTarget?.edge) state.invalidateFeaturePrompt();
          setOperation(event.target.value as "fillet" | "chamfer");
        }}><option value="fillet" disabled={rectangular}>Round (fillet)</option><option value="chamfer" disabled={!state.chamferAvailable}>Chamfer</option></select></label>
      <EdgeFinishControls key={`${ledgerId}:${state.sessionRevision}:${selected.id}:${activeOperation}`} ledgerId={ledgerId} edge={selected.reference} operation={activeOperation} />
    </>}
  </details>;
}
