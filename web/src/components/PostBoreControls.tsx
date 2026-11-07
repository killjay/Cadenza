import { useEffect, useState } from "react";
import { useStore } from "../lib/store";
import type { HollowFloorBossFeature, HollowPostBoreFeature, PostBoreSettings } from "../lib/types";
import { NumericInput } from "./NumericInput";
import { hollowDetailCreationMessage, commandAvailable } from "../lib/featureCommands";

export function PostBoreControls({ledgerId,post,feature}: {
  ledgerId: string; post: HollowFloorBossFeature; feature?: HollowPostBoreFeature;
}) {
  const state=useStore(), ledger=state.ledgers[ledgerId];
  const [name,setName]=useState("Post bore"), [diameter,setDiameter]=useState(String(feature?.parameters.diameter ?? ""));
  const [mode,setMode]=useState<"blind"|"to_floor">(feature?.parameters.mode ?? "blind");
  const [depth,setDepth]=useState(String(feature?.parameters.depth ?? ""));
  const [dirty,setDirty]=useState(false),[requestId,setRequestId]=useState<string>();
  const reset=()=>{setName("Post bore");setDiameter(String(feature?.parameters.diameter ?? ""));setMode(feature?.parameters.mode ?? "blind");setDepth(String(feature?.parameters.depth ?? ""));setDirty(false);setRequestId(undefined);};
  useEffect(()=>{
    if (!dirty) return;
    const guard=(event: Event)=>{
      const decision=(event as CustomEvent<{discard?: boolean}>).detail;
      decision.discard ??= window.confirm("Discard unsent post-bore edits and change target?");
      if (decision.discard) reset(); else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits",guard);
    return ()=>window.removeEventListener("cadenza:discard-numeric-edits",guard);
  });
  const blocked=!state.postBoreAvailable || !ledger || !state.capabilities || state.busy || !!state.preview || !!state.draft
    || state.draftStarting || state.sourceLoading || !!state.faceAttachment || state.connection!=="open" || state.model?.source==="local";
  const addable=!!ledger && !!state.capabilities && commandAvailable(ledger,state.capabilities,
    {op:"add_hollow_post_bore",name:"Post bore",post_feature_id:post.id,diameter:1,mode:"blind",depth:1},null,null,false,false,false,false,false,state.postBoreAvailable);
  const disabled=blocked || post.suppressed || feature?.suppressed || (!feature && !addable);
  const error=requestId ? state.conversation.find(row=>row.kind==="error" && row.error?.requestId===requestId) : undefined;
  return <div className="my-2 space-y-2 text-11">
    {!feature && hollowDetailCreationMessage(ledger) && <p>{hollowDetailCreationMessage(ledger)}</p>}
    <p>Centred bore in {post.name || "Mounting post"}. Accepted post: diameter {post.parameters.diameter} mm, height {post.parameters.height} mm above the inner floor.</p>
    <p>The enclosure floor stays closed. Geometry edits affect all uses of this source.</p>
    <form aria-label="Post bore settings" onSubmit={event=>{
      event.preventDefault();const d=Number(diameter),h=Number(depth);
      if (disabled || !diameter.trim() || !Number.isFinite(d) || d<=0 || (mode==="blind" && (!depth.trim() || !Number.isFinite(h) || h<=0))) return;
      const settings: PostBoreSettings=mode==="blind" ? {diameter:d,mode,depth:h} : {diameter:d,mode,depth:null};
      setRequestId(state.previewFeatureCommand(ledgerId,[feature
        ? {op:"update_hollow_post_bore",feature_id:feature.id,...settings}
        : {op:"add_hollow_post_bore",name:name.trim(),post_feature_id:post.id,...settings}]));
    }}>
      <fieldset disabled={disabled} className="space-y-2">
        {!feature && <label className="block">Bore name<input aria-label="Bore name" required maxLength={100} className="w-full rounded border border-hairline bg-canvas p-1" value={name} onChange={e=>{setName(e.target.value);setDirty(true);}} /></label>}
        <label className="block">Bore diameter (mm)<NumericInput aria-label="Bore diameter (mm)" required min={1e-7} max={1e9} step="any" value={diameter} className="w-full rounded border border-hairline bg-canvas p-1" onChange={e=>{setDiameter(e.target.value);setDirty(true);}} /></label>
        <label className="block">Bore termination<select aria-label="Bore termination" className="w-full rounded border border-hairline bg-canvas p-1" value={mode} onChange={e=>{setMode(e.target.value as "blind"|"to_floor");setDirty(true);}}>
          <option value="blind">Blind</option><option value="to_floor">To inner floor (floor stays closed)</option>
        </select></label>
        {mode==="blind" ? <label className="block">Depth from post top (mm)<NumericInput aria-label="Depth from post top (mm)" required min={1e-7} max={1e9} step="any" value={depth} className="w-full rounded border border-hairline bg-canvas p-1" onChange={e=>{setDepth(e.target.value);setDirty(true);}} /></label>
          : <p>Depth follows the accepted post height: {post.parameters.height} mm.</p>}
        <div className="flex gap-3"><button className="text-accent" disabled={!!feature && !dirty}>Preview post bore</button>
          <button type="button" className="text-accent" onClick={reset}>Reset</button>
          <button type="button" className="text-accent" disabled={!state.agentsAvailable || !state.featurePromptAvailable} onClick={()=>feature ? state.startFeaturePrompt(ledgerId,feature.id) : state.startPostBorePrompt(ledgerId,post.id)}>Edit with AI</button></div>
      </fieldset>
    </form>
    {error && <p role="alert" className="text-red">{error.text} The accepted part is unchanged.</p>}
    {feature && <div className="flex gap-3">
      <button className="text-accent" disabled={blocked} onClick={()=>setRequestId(state.previewFeatureCommand(ledgerId,[{op:"set_suppressed",feature_id:feature.id,suppressed:!feature.suppressed}]))}>{feature.suppressed ? "Preview restore" : "Preview suppress"}</button>
      <button className="text-red" disabled={blocked} onClick={()=>setRequestId(state.previewFeatureCommand(ledgerId,[{op:"remove_feature",feature_id:feature.id}]))}>Preview removal</button></div>}
    {!state.postBoreAvailable && <p>Post-bore editing is unavailable on this connection.</p>}
    {!feature && !hollowDetailCreationMessage(ledger) && !addable && state.postBoreAvailable && <p>Choose an active mounting post without an existing bore.</p>}
  </div>;
}
