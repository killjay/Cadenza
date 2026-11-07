import { useEffect, useState } from "react";
import { useStore } from "../lib/store";
import type { HollowFeature, HollowOpeningReference } from "../lib/types";
import { NumericInput } from "./NumericInput";
import { hollowDetailCreationMessage, commandAvailable } from "../lib/featureCommands";
import { HollowBossControls } from "./HollowBossControls";
import { HollowHoleControls } from "./HollowHoleControls";

export function HollowControls({ledgerId, feature, opening}: {
  ledgerId: string; feature?: HollowFeature; opening?: HollowOpeningReference;
}) {
  const [addingPost, setAddingPost] = useState(false);
  const state = useStore(), initial = String(feature?.parameters.thickness ?? 2);
  const [thickness, setThickness] = useState(initial), [dirty, setDirty] = useState(false);
  const [requestId, setRequestId] = useState<string>();
  const reset = () => { setThickness(initial); setDirty(false); setRequestId(undefined); };
  const error = requestId ? state.conversation.find(row => row.kind === "error" && row.error?.requestId === requestId) : undefined;
  const blocked = !state.hollowAvailable || state.busy || !!state.preview || !!state.draft || state.draftStarting
    || state.sourceLoading || !!state.faceAttachment || state.connection !== "open" || state.model?.source === "local";
  useEffect(() => {
    if (!dirty) return;
    const guard = (event: Event) => {
      const decision = (event as CustomEvent<{discard?: boolean}>).detail;
      decision.discard ??= window.confirm("Discard unsent hollowing edits and change target?");
      if (decision.discard) reset(); else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits", guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits", guard);
  });
  return <div className="my-2 space-y-2 text-11">
    <p>Opening: {(feature?.parameters.opening ?? opening)?.face.role.replaceAll("_", " ")}. Inward â€” outside size stays unchanged.</p>
    <p>Geometry edits affect all uses of this source. Hollowing starts from one box or cylinder; supported floor holes and mounting posts may follow it.</p>
    <form aria-label="Hollow settings" onSubmit={event => {
      event.preventDefault(); const value = Number(thickness);
      if (blocked || feature?.suppressed || !Number.isFinite(value) || value <= 0) return;
      const id = feature ? state.previewFeatureCommand(ledgerId, [{op:"update_hollow",feature_id:feature.id,thickness:value}])
        : opening ? state.previewFeatureCommand(ledgerId, [{op:"add_hollow",name:"Hollow part",opening,thickness:value}]) : undefined;
      setRequestId(id);
    }}>
      <fieldset disabled={blocked || feature?.suppressed} className="space-y-2">
        <label className="block">Wall thickness (mm)<NumericInput aria-label="Wall thickness (mm)" required min={1e-7} step="any"
          value={thickness} className="w-full rounded border border-hairline bg-canvas p-1"
          onChange={event => {setThickness(event.target.value);setDirty(true);}} /></label>
        <div className="flex gap-3"><button className="text-accent" disabled={!!feature && !dirty}>Preview hollow</button>
          <button type="button" className="text-accent" onClick={reset}>Reset</button>
          <button type="button" className="text-accent" disabled={!state.agentsAvailable || !state.featurePromptAvailable}
            onClick={() => feature ? state.startFeaturePrompt(ledgerId,feature.id) : opening && state.startHollowPrompt(ledgerId,opening)}>Edit with AI</button></div>
      </fieldset>
    </form>
    {error && <p role="alert" className="text-red">{error.text} The accepted part is unchanged.</p>}
    {feature && <><div className="flex gap-3">
      <button className="text-accent" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"set_suppressed",feature_id:feature.id,suppressed:!feature.suppressed}]))}>{feature.suppressed ? "Preview restore" : "Preview suppress"}</button>
      <button className="text-red" disabled={blocked} onClick={() => setRequestId(state.previewFeatureCommand(ledgerId,
        [{op:"remove_feature",feature_id:feature.id}]))}>Preview removal</button></div>
      <p>To change the opening, remove this Hollow feature and create it again on the desired face.</p></>}
    {!state.hollowAvailable && <p>Hollowing is unavailable on this connection.</p>}
    {feature && hollowDetailCreationMessage(state.ledgers[ledgerId]) && <p>{hollowDetailCreationMessage(state.ledgers[ledgerId])}</p>}
    {feature && <div>
      <button type="button" className="text-accent" disabled={blocked || feature.suppressed || !state.hollowBossAvailable || !!hollowDetailCreationMessage(state.ledgers[ledgerId])} onClick={() => setAddingPost(true)}>Add mounting post</button>
      {addingPost && <HollowBossControls key={`${state.sessionId}:${state.sessionRevision}:${feature.id}`} ledgerId={ledgerId} owner={feature} />}
    </div>}
    {feature && <details><summary className="cursor-pointer text-accent">Add floor hole</summary>
      <HollowHoleControls key={`${state.sessionId}:${state.sessionRevision}:${feature.id}`} ledgerId={ledgerId} owner={feature} />
    </details>}
  </div>;
}

export function HollowSelection() {
  const state = useStore(), selection = state.selections.length === 1 ? state.selections[0] : null;
  const [open, setOpen] = useState(false);
  const ref = selection?.surface_reference, identity = selection?.source;
  if (!ref || !identity || selection?.selection_error || selection.mode !== "face"
    || identity.ledgerId !== state.selectedSourceId || identity.revision !== state.sessionRevision || identity.generation !== state.geometryGeneration
    || JSON.stringify(identity.componentPath ?? null) !== JSON.stringify(state.selectedSourcePath ?? null)) return null;
  const ledgerId = identity.ledgerId, ledger = state.ledgers[ledgerId];
  if (!ledger || !state.capabilities) return null;
  if (ref.feature_kind !== "box" && ref.feature_kind !== "cylinder") return null;
  const opening: HollowOpeningReference = {version:1,input_after_feature_id:ref.feature_id,
    face:{feature_id:ref.feature_id,feature_kind:ref.feature_kind,operation:ref.operation,role:ref.role}};
  const supported = commandAvailable(ledger,state.capabilities,{op:"add_hollow",name:"Hollow part",thickness:2,opening},null,null,false,false,true);
  const blocked = !state.hollowAvailable || !supported || state.busy || !!state.preview || !!state.draft || state.draftStarting
    || state.sourceLoading || !!state.faceAttachment || state.connection !== "open" || state.model?.source === "local";
  return <div className="mt-2">
    <button className="text-accent disabled:opacity-40" disabled={blocked} onClick={() => setOpen(true)}>Hollow from this face</button>
    {!supported && <p>Choose a planar side of a single undrafted box or an end of a cylinder, without other active features.</p>}
    {!state.hollowAvailable && <p>Hollowing is unavailable on this connection.</p>}
    {open && supported && <HollowControls key={`${ledgerId}:${ref.feature_id}:${ref.role}:${state.sessionRevision}:${state.geometryGeneration}`}
      ledgerId={ledgerId} opening={opening} />}
  </div>;
}
