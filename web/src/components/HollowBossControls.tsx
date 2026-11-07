import { useEffect, useState } from "react";
import { useStore } from "../lib/store";
import type { HollowFeature, HollowFloorBossFeature } from "../lib/types";
import { PostBoreControls } from "./PostBoreControls";
import { NumericInput } from "./NumericInput";
import { hollowDetailCreationMessage, commandAvailable, floorFrameLabels, requestNumericDraftDiscard } from "../lib/featureCommands";

export function HollowBossControls({ledgerId, owner, feature}: {
  ledgerId: string; owner: HollowFeature; feature?: HollowFloorBossFeature;
}) {
  const state = useStore(), ledger = state.ledgers[ledgerId];
  const [addingBore,setAddingBore]=useState(false);
  const bore=feature && ledger?.features.find(f=>f.kind==="hollow_post_bore" && f.parameters.post_feature_id===feature.id);
  const [name, setName] = useState("Mounting post");
  const initial = [String(feature?.parameters.diameter ?? ""), String(feature?.parameters.height ?? ""), ...((feature?.parameters.center_uv ?? [0,0]).map(String))];
  const [values, setValues] = useState(initial), [dirty, setDirty] = useState(false), [requestId, setRequestId] = useState<string>();
  const reset = () => {setValues(initial);setName("Mounting post");setDirty(false);setRequestId(undefined);};
  useEffect(() => {
    if (!dirty) return;
    const guard = (event: Event) => {
      const decision = (event as CustomEvent<{discard?: boolean}>).detail;
      decision.discard ??= window.confirm("Discard unsent mounting-post edits and change target?");
      if (decision.discard) reset(); else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits",guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits",guard);
  });
  const blocked = !state.hollowBossAvailable || !ledger || !state.capabilities || state.busy || !!state.preview || !!state.draft
    || state.draftStarting || state.sourceLoading || !!state.faceAttachment || state.connection !== "open" || state.model?.source === "local";
  const addable = !!ledger && !!state.capabilities && commandAvailable(ledger,state.capabilities,
    {op:"add_hollow_floor_boss",name:"Mounting post",hollow_feature_id:owner.id,diameter:1,height:1,center_uv:[0,0]},null,null,false,false,false,false,state.hollowBossAvailable);
  const disabled = blocked || owner.suppressed || feature?.suppressed || (!feature && !addable);
  const error = requestId ? state.conversation.find(row => row.kind === "error" && row.error?.requestId === requestId) : undefined;
  if (feature && !bore && addingBore) return <div>
    <button type="button" className="text-accent text-11" disabled={blocked} onClick={()=>{
      if (requestNumericDraftDiscard(window)) setAddingBore(false);
    }}>Back to mounting post</button>
    <PostBoreControls key={`${state.sessionId}:${state.sessionRevision}:${feature.id}`} ledgerId={ledgerId} post={feature} />
  </div>;
  return <div className="my-2 space-y-2 text-11">
    {!feature && hollowDetailCreationMessage(ledger) && <p>{hollowDetailCreationMessage(ledger)}</p>}
    <p>{bore && !bore.suppressed ? "Bored support growing" : "Solid support growing"} from the inner floor of {owner.name || "Hollow part"}.</p>
    <p>Offsets from the inner floor centre, in the source frame: {floorFrameLabels[owner.parameters.opening.face.role]}.</p>
    <p>Geometry edits affect all uses of this source. Posts must stay clear of walls, floor holes, other posts and the opening.</p>
    <form aria-label="Mounting post settings" onSubmit={event => {
      event.preventDefault();
      const diameter = Number(values[0]), height = Number(values[1]), center_uv: [number,number] = [Number(values[2]),Number(values[3])];
      if (disabled || values.some(v => !v.trim()) || !Number.isFinite(diameter) || diameter <= 0 || !Number.isFinite(height) || height <= 0 || center_uv.some(v => !Number.isFinite(v))) return;
      setRequestId(state.previewFeatureCommand(ledgerId, [feature
        ? {op:"update_hollow_floor_boss",feature_id:feature.id,diameter,height,center_uv}
        : {op:"add_hollow_floor_boss",name:name.trim(),hollow_feature_id:owner.id,diameter,height,center_uv}]));
    }}>
      <fieldset disabled={disabled} className="space-y-2">
        {!feature && <label className="block">Post name<input aria-label="Post name" required maxLength={100}
          className="w-full rounded border border-hairline bg-canvas p-1" value={name} onChange={e => {setName(e.target.value);setDirty(true);}} /></label>}
        {["Post diameter (mm)","Height above inner floor (mm)","Floor offset U (mm)","Floor offset V (mm)"].map((label,i) => <label key={label} className="block">{label}
          <NumericInput aria-label={label} required min={i<2 ? 1e-7 : -1e9} max={1e9} step="any" value={values[i]}
            className="w-full rounded border border-hairline bg-canvas p-1"
            onChange={e => {setValues(values.map((v,j) => i===j ? e.target.value : v));setDirty(true);}} /></label>)}
        <div className="flex gap-3"><button className="text-accent" disabled={!!feature && !dirty}>Preview mounting post</button>
          <button type="button" className="text-accent" onClick={reset}>Reset</button>
          <button type="button" className="text-accent" disabled={!state.agentsAvailable || !state.featurePromptAvailable}
            onClick={() => feature ? state.startFeaturePrompt(ledgerId,feature.id) : state.startFloorBossPrompt(ledgerId,owner.id)}>Edit with AI</button></div>
      </fieldset>
    </form>
    {error && <p role="alert" className="text-red">{error.text} The accepted part is unchanged.</p>}
    {feature && <div className="flex gap-3">
      <button className="text-accent" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"set_suppressed",feature_id:feature.id,suppressed:!feature.suppressed}]))}>{feature.suppressed ? "Preview restore" : "Preview suppress"}</button>
      <button className="text-red" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"remove_feature",feature_id:feature.id}]))}>Preview removal</button></div>}
    {feature && <div>
      <button type="button" className="text-accent" disabled={blocked || !state.postBoreAvailable || (!bore && feature.suppressed)} onClick={()=>bore
        ? window.dispatchEvent(new CustomEvent("cadenza:inspect-feature",{detail:{ledgerId,featureId:bore.id}})) : requestNumericDraftDiscard(window) && setAddingBore(true)}>{bore ? "Edit post bore" : "Add post bore"}</button>
      {bore?.suppressed && <p>The existing bore is suppressed. Open it to restore or remove it.</p>}
    </div>}
    {!state.hollowBossAvailable && <p>Mounting-post editing is unavailable on this connection.</p>}
    {!feature && !hollowDetailCreationMessage(ledger) && !addable && state.hollowBossAvailable && <p>Use an active supported Hollow with fewer than 16 mounting posts.</p>}
  </div>;
}
