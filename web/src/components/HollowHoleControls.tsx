import { useEffect, useState } from "react";
import { useStore } from "../lib/store";
import type { HollowFeature, HollowFloorHoleFeature } from "../lib/types";
import { NumericInput } from "./NumericInput";
import { hollowDetailCreationMessage, commandAvailable, floorFrameLabels } from "../lib/featureCommands";

export function HollowHoleControls({ledgerId, owner, feature}: {
  ledgerId: string; owner: HollowFeature; feature?: HollowFloorHoleFeature;
}) {
  const state = useStore(), ledger = state.ledgers[ledgerId];
  const [name, setName] = useState("Floor hole");
  const initial = [String(feature?.parameters.diameter ?? ""), ...((feature?.parameters.center_uv ?? [0,0]).map(String))];
  const [values, setValues] = useState(initial), [dirty, setDirty] = useState(false), [requestId, setRequestId] = useState<string>();
  const reset = () => {setValues(initial);setName("Floor hole");setDirty(false);setRequestId(undefined);};
  useEffect(() => {
    if (!dirty) return;
    const guard = (event: Event) => {
      const decision = (event as CustomEvent<{discard?: boolean}>).detail;
      decision.discard ??= window.confirm("Discard unsent floor-hole edits and change target?");
      if (decision.discard) reset(); else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits",guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits",guard);
  });
  const blocked = !state.hollowHoleAvailable || !ledger || !state.capabilities || state.busy || !!state.preview || !!state.draft
    || state.draftStarting || state.sourceLoading || !!state.faceAttachment || state.connection !== "open" || state.model?.source === "local";
  const addable = !!ledger && !!state.capabilities && commandAvailable(ledger,state.capabilities,
    {op:"add_hollow_floor_hole",name:"Floor hole",hollow_feature_id:owner.id,diameter:1,center_uv:[0,0]},null,null,false,false,false,state.hollowHoleAvailable);
  const disabled = blocked || owner.suppressed || feature?.suppressed || (!feature && !addable);
  const error = requestId ? state.conversation.find(row => row.kind === "error" && row.error?.requestId === requestId) : undefined;
  return <div className="my-2 space-y-2 text-11">
    {!feature && hollowDetailCreationMessage(ledger) && <p>{hollowDetailCreationMessage(ledger)}</p>}
    <p>Through the closed wall opposite the opening of {owner.name || "Hollow part"}.</p>
    <p>Offsets from the inner floor centre, in the source frame: {floorFrameLabels[owner.parameters.opening.face.role]}.</p>
    <p>Geometry edits affect all uses of this source. Holes must stay clear of walls, other holes and mounting posts.</p>
    <form aria-label="Floor hole settings" onSubmit={event => {
      event.preventDefault();
      const diameter = Number(values[0]), center_uv: [number,number] = [Number(values[1]),Number(values[2])];
      if (disabled || values.some(v => !v.trim()) || !Number.isFinite(diameter) || diameter <= 0 || center_uv.some(v => !Number.isFinite(v))) return;
      setRequestId(state.previewFeatureCommand(ledgerId, [feature
        ? {op:"update_hollow_floor_hole",feature_id:feature.id,diameter,center_uv}
        : {op:"add_hollow_floor_hole",name:name.trim(),hollow_feature_id:owner.id,diameter,center_uv}]));
    }}>
      <fieldset disabled={disabled} className="space-y-2">
        {!feature && <label className="block">Hole name<input aria-label="Hole name" required maxLength={100}
          className="w-full rounded border border-hairline bg-canvas p-1" value={name} onChange={e => {setName(e.target.value);setDirty(true);}} /></label>}
        {["Hole diameter (mm)","Floor offset U (mm)","Floor offset V (mm)"].map((label,i) => <label key={label} className="block">{label}
          <NumericInput aria-label={label} required min={i===0 ? 1e-7 : -1e9} max={1e9} step="any" value={values[i]}
            className="w-full rounded border border-hairline bg-canvas p-1"
            onChange={e => {setValues(values.map((v,j) => i===j ? e.target.value : v));setDirty(true);}} /></label>)}
        <div className="flex gap-3"><button className="text-accent" disabled={!!feature && !dirty}>Preview floor hole</button>
          <button type="button" className="text-accent" onClick={reset}>Reset</button>
          <button type="button" className="text-accent" disabled={!state.agentsAvailable || !state.featurePromptAvailable}
            onClick={() => feature ? state.startFeaturePrompt(ledgerId,feature.id) : state.startFloorHolePrompt(ledgerId,owner.id)}>Edit with AI</button></div>
      </fieldset>
    </form>
    {error && <p role="alert" className="text-red">{error.text} The accepted part is unchanged.</p>}
    {feature && <div className="flex gap-3">
      <button className="text-accent" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"set_suppressed",feature_id:feature.id,suppressed:!feature.suppressed}]))}>{feature.suppressed ? "Preview restore" : "Preview suppress"}</button>
      <button className="text-red" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"remove_feature",feature_id:feature.id}]))}>Preview removal</button></div>}
    {!state.hollowHoleAvailable && <p>Floor-hole editing is unavailable on this connection.</p>}
    {!feature && !hollowDetailCreationMessage(ledger) && !addable && state.hollowHoleAvailable && <p>Use an active supported Hollow with fewer than 16 floor holes.</p>}
  </div>;
}
