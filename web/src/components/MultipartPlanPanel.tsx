import { useEffect, useRef, useState } from "react";
import { useStore } from "../lib/store";
import { fieldKey, planGroups, revisePlan } from "../lib/multipart";
import type { MultipartPlanResponse, PlacementFit } from "../lib/types";
import { NumericInput } from "./NumericInput";
import { imageFilesFrom } from "../lib/image";

function FitControls({ ready, disabled, onChange }: {
  ready: Extract<MultipartPlanResponse["result"], { kind: "ready" }>;
  disabled: boolean;
  onChange: (fit?: PlacementFit) => void;
}) {
  const pair = ready.conflict?.instances;
  const choices = ready.plan.instances.filter(i => (!pair || pair.includes(i.key)) &&
    i.source.kind === "new" && !i.placement.rotation_deg.some(Boolean));
  const [axis, setAxis] = useState<PlacementFit["axis"]>("Z");
  const [lower, setLower] = useState(choices[0]?.key);
  const [upper, setUpper] = useState(choices[1]?.key);
  const [enabled, setEnabled] = useState(!!pair);
  const [movable, setMovable] = useState("");
  const [lo, setLo] = useState("");
  const [hi, setHi] = useState("");
  const available = !ready.fixed_geometry && choices.length >= 2;
  useEffect(() => {
    onChange(enabled && available ? { lower, upper, axis, movable: movable || undefined,
      lower_tolerance: lo.trim() ? Number(lo) : undefined, upper_tolerance: hi.trim() ? Number(hi) : undefined } : undefined);
  }, [enabled, available, lower, upper, axis, movable, lo, hi, onChange]);
  if (!available) return pair ? <p>Edit the conflicting positions below and validate your changes.</p> : null;
  return <fieldset disabled={disabled} className="space-y-2 rounded border border-hairline p-2">
    <label><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} /> Check a pair of placements</label>
    {enabled && <>
      <p>Choose their order along the positive axis. Only new, unrotated instances are available.</p>
      <label className="block">Axis <select value={axis} onChange={e => { setAxis(e.target.value as PlacementFit["axis"]); setMovable(""); }}>
        {["X", "Y", "Z"].map(v => <option key={v}>{v}</option>)}</select></label>
      {(["Lower", "Upper"] as const).map((label, i) => <div key={label}>
        <label>{label} instance <select value={i ? upper : lower} onChange={e => {
          (i ? setUpper : setLower)(e.target.value); setMovable("");
        }}>{choices.map(v => <option key={v.key} value={v.key}>{v.name}</option>)}</select></label>
        <label className="block">Facing limit tolerance (+/- mm, optional)
          <NumericInput min="0" max="100000" value={i ? hi : lo} className="ml-1 w-20 border bg-canvas p-1"
            onChange={e => (i ? setHi : setLo)(e.target.value)} /></label>
      </div>)}
      <label className="block">If they overlap <select value={movable} onChange={e => setMovable(e.target.value)}>
        <option value="">Keep both fixed</option>
        {choices.filter(v => v.key === lower || v.key === upper).map(v =>
          <option key={v.key} value={v.key}>Move {v.name} only</option>)}
      </select></label>
      <p>Movement aligns the outer limits along {axis} and reruns the assembly check once. Review the result before Apply.</p>
    </>}
  </fieldset>;
}

export function MultipartPlanPanel() {
  const s = useStore(), m = s.multipart;
  const [fit, setFit] = useState<PlacementFit>();
  const [answer, setAnswer] = useState("");
  const [plate, setPlate] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const briefInput = useRef<HTMLTextAreaElement>(null);
  const answerInput = useRef<HTMLTextAreaElement>(null);
  const response = m.response, ready = response?.result.kind === "ready" ? response.result : null;
  const question = response?.result.kind === "clarification" ? response.result.question : null;
  const hardwareSuggestion = response?.result.kind === "clarification" && response.result.hardware_suggestion;
  const dirty = Object.keys(edits).length > 0;
  const blocked = s.busy || !!s.preview || !!s.draft || s.draftStarting || s.sourceLoading || s.connection !== "open";
  useEffect(() => { if (!ready) setFit(undefined); setEdits({}); setError(""); setAnswer(""); setPlate(null); }, [response?.plan_id, m.active]);
  useEffect(() => {
    if (!m.active) return;
    const allowed = () => {
      const state = useStore.getState();
      return state.multipart.active && !state.multipart.response && !state.multipart.request && state.multipart.phase !== "stale"
        && !state.busy && !state.preview && !state.draft && !state.draftStarting && !!state.multipart.capabilities?.vision_available;
    };
    const attach = (files: File[]) => {
      if (!files.length || !allowed()) return;
      window.dispatchEvent(new Event("cadenza:multipart"));
      void useStore.getState().addFiles(files);
    };
    const paste = (event: ClipboardEvent) => {
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
        && target !== briefInput.current) return;
      const files = imageFilesFrom(event.clipboardData);
      if (files.length) { event.preventDefault(); attach(files); }
    };
    const drop = (event: DragEvent) => {
      if (Array.from(event.dataTransfer?.types ?? []).includes("Files")) { event.preventDefault(); attach(imageFilesFrom(event.dataTransfer)); }
    };
    window.addEventListener("paste", paste); window.addEventListener("drop", drop);
    return () => { window.removeEventListener("paste", paste); window.removeEventListener("drop", drop); };
  }, [m.active]);
  useEffect(() => {
    if (!m.active || (!dirty && !answer.trim() && !plate?.trim() && (response || !m.brief.trim()))) return;
    const guard = (event: Event) => {
      const detail = (event as CustomEvent<{ discard?: boolean; preservePrompt?: boolean }>).detail;
      if (detail.preservePrompt) return;
      detail.discard ??= window.confirm("Discard unsent plan edits and change selection?");
      if (!detail.discard) event.preventDefault();
      else { setEdits({}); setAnswer(""); setPlate(null); if (!response) useStore.getState().setMultipartBrief(""); }
    };
    window.addEventListener("cadenza:discard-numeric-edits", guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits", guard);
  }, [m.active, dirty, answer, plate, response, m.brief]);
  if (!m.active) return null;
  const canRevise = m.capabilities?.can_revise && !ready?.fixed_geometry;
  const canReply = !blocked && !m.request && m.phase !== "stale" && !s.attaching;
  const canPrompt = canReply && !ready && (!response || !!question)
    && (question ? !!answer.trim() : !!m.capabilities?.available && !!m.brief.trim()
      && (!s.attachments.length || m.capabilities.vision_available));
  const discard = () => {
    if ((dirty || answer.trim() || m.brief.trim() || response) && !window.confirm("Discard this multipart plan and its unsent edits?")) return;
    s.decideMultipart("discard");
  };
  return <div className="flex min-h-0 flex-1 flex-col text-12" aria-label="Multipart planner">
    <div className="shrink-0 border-b border-hairline p-3">
      <h2 className="font-medium">{m.mode === "initialize" ? "Create parts & assembly" : "Add a group with AI"}</h2>
      <p className="text-11 text-ink-3">Plan, review, generate a preview, then Apply. Dimensions use mm; rotations use degrees.</p>
      {m.phase === "stale" && <p role="alert">This plan is stale. Discard it before starting again.</p>}
    </div>
    <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3" aria-label="Plan details" tabIndex={0}>
      {!response && m.phase !== "preview" && <>
        <label className="block">Describe the parts and assembly
          <textarea ref={briefInput} aria-label="Describe the parts and assembly" className="mt-1 block min-h-28 w-full rounded border border-hairline bg-canvas p-2" value={m.brief}
            maxLength={s.limits.max_prompt_chars} disabled={blocked || !!m.request || m.phase === "stale"}
            onChange={e => s.setMultipartBrief(e.target.value)} /></label>
        <p className="text-11 text-ink-3">Include sizes, quantities, names and positions. Supported recipes include boxes, cylinders, holes, gears, revolves and patterns. New mating constraints are not created.</p>
        <label className="block text-11">Attach reference images
          <input type="file" accept="image/*" multiple disabled={blocked || !!m.request || !m.capabilities?.vision_available || s.attaching}
            className="block w-full" onChange={e => { void s.addFiles(Array.from(e.target.files ?? [])); e.target.value = ""; }} /></label>
        {s.attachments.map((image, i) => <div className="flex items-center gap-2" key={image.previewUrl}>
          <img src={image.previewUrl} alt="Planning reference" className="h-12 w-12 object-cover" />
          <span className="min-w-0 flex-1 truncate">{image.name || "Reference image"}</span>
          <button type="button" disabled={blocked || !!m.request} onClick={() => s.removeAttachment(i)}>Remove</button>
        </div>)}
        {m.discovery ? <p role="status">Checking planning availability...</p> : !m.request && !m.capabilities?.available && <p role="status">{m.capabilities?.reason || "Planning is unavailable. Reconnect or refresh availability."}</p>}
        {!m.request && !blocked && <button className="text-accent" onClick={s.discoverMultipart}>Refresh availability</button>}
      </>}
      {question && <>
        <p className="rounded border border-hairline p-2">{question}</p>
        {hardwareSuggestion && <div className="flex flex-wrap gap-3">
          <button type="button" className="text-accent disabled:opacity-40" disabled={!canReply}
            onClick={() => s.promptMultipart("Use suggested size")}>Use suggested size</button>
          <button type="button" className="text-accent disabled:opacity-40" disabled={!canReply}
            onClick={() => setPlate("")}>Add mounting plate thickness</button>
          <button type="button" className="text-accent disabled:opacity-40" disabled={!canReply}
            onClick={() => { setPlate(null); answerInput.current?.focus(); }}>Enter my own dimensions</button>
        </div>}
        {hardwareSuggestion && plate !== null && <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
          event.preventDefault();
          const thickness = Number(plate);
          if (canReply && Number.isFinite(thickness) && thickness > 0)
            s.promptMultipart(`Mounting plate thickness: ${thickness} mm`);
        }}>
          <label>Extra plate thickness (mm)<NumericInput required min="0" step="any" value={plate}
            disabled={!canReply} className="ml-2 w-20 rounded border border-hairline bg-canvas p-1"
            onChange={event => setPlate(event.target.value)} /></label>
          <button type="submit" className="text-accent disabled:opacity-40"
            disabled={!canReply || !Number.isFinite(Number(plate)) || Number(plate) <= 0}>Update suggestion</button>
        </form>}
        <label className="block">Your answer<textarea ref={answerInput} aria-label="Your answer" value={answer} maxLength={s.limits.max_prompt_chars} disabled={blocked || m.phase === "stale"}
          onChange={e => setAnswer(e.target.value)} className="mt-1 block min-h-24 w-full rounded border border-hairline bg-canvas p-2" /></label>
        <p className="text-11 text-ink-3">Up to four planning turns. Original images remain attached; discard to change the brief or images.</p>
      </>}
      {ready && <>
        {ready.conflict && <p role="alert" className="font-medium">{ready.conflict.question}</p>}
        <p>{ready.summary}</p><p>{ready.description}</p>
        <ul className="list-disc space-y-1 pl-4 text-11 text-ink-3">{ready.limitations.map((v, i) => <li key={i}>{v}</li>)}</ul>
        {!!ready.assumptions.length && <details><summary>Planning assumptions{response?.revised_from ? " (not recomputed after your edits)" : ""}</summary>
          {ready.assumptions.map((a, i) => <p key={i}>{a.field} · {String(a.value ?? "Unspecified")} · {a.basis}</p>)}</details>}
        {ready.can_refine && <form className="space-y-2" onSubmit={event => {
          event.preventDefault();
          if (canReply && s.promptMultipart(answer)) setAnswer("");
        }}>
          <label className="block">Change piston diameter or stroke
            <input className="mt-1 block w-full rounded border border-hairline bg-canvas p-2" value={answer}
              maxLength={s.limits.max_prompt_chars} disabled={!canReply} onChange={e => setAnswer(e.target.value)} />
          </label>
          <button type="submit" className="text-accent disabled:opacity-40" disabled={!canReply || !answer.trim()}>Update plan</button>
        </form>}
        <p className="text-11 text-ink-3">{ready.can_refine ? "Updating the dimensions recalculates the engine parts and placements." : ready.fixed_geometry
          ? "Positions follow the selected hole pattern. Start a new plan to change the hardware or stack thickness."
          : "Changing dimensions does not move other features or parts automatically. Check all positions. Reused source geometry is unchanged."}</p>
        <form ref={form} onSubmit={e => e.preventDefault()} onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }}>
          <FitControls key={response?.plan_id} ready={ready} disabled={blocked || dirty} onChange={setFit} />
          {planGroups(ready.plan, Object.fromEntries(Object.entries(s.ledgers).map(([id, l]) => [id, l.metadata.name]))).map((g, i) =>
            <details key={i} open={i === 0} className="mb-2 rounded border border-hairline p-2">
              <summary className="cursor-pointer font-medium">{g.title}</summary>
              <p className="my-2 break-words text-11 text-ink-3">{g.note}</p>
              {g.fields.map(f => <label key={fieldKey(f)} className="mb-2 block text-11">{f.label}
                {typeof f.value === "number" ? <NumericInput required step={f.integer ? 1 : "any"}
                  value={edits[fieldKey(f)] ?? String(f.value)} disabled={blocked || !canRevise || m.phase !== "ready"}
                  onChange={e => setEdits(old => ({ ...old, [fieldKey(f)]: e.target.value }))}
                  className="mt-1 block w-full rounded border border-hairline bg-canvas px-2 py-1" />
                  : <input required maxLength={100} value={edits[fieldKey(f)] ?? f.value} disabled={blocked || !canRevise || m.phase !== "ready"}
                    onChange={e => setEdits(old => ({ ...old, [fieldKey(f)]: e.target.value }))}
                    className="mt-1 block w-full rounded border border-hairline bg-canvas px-2 py-1" />}
              </label>)}
            </details>)}
        </form>
        {!ready.fixed_geometry && !m.capabilities?.can_revise && <p>Numerical plan editing is unavailable on this server. You can generate the reviewed plan or start a new brief.</p>}
      </>}
      {m.phase === "preview" && <p>The preview is ready for review. Use Apply changes or Cancel above. No changes are accepted until Apply.</p>}
      {(m.error || error) && <p role="alert" className="break-words rounded border border-red/40 p-2 text-red">{error || m.error}</p>}
    </div>
    <div className="shrink-0 space-y-2 border-t border-hairline p-3">
      {m.request && <p role="status">{s.phase || "Working"}</p>}
      {dirty && <p role="status" className="text-11">Unvalidated changes. Validate before generating.</p>}
      <div className="flex flex-wrap gap-3">
        {!ready && m.phase !== "preview" && <button className="text-accent disabled:opacity-40" disabled={!canPrompt}
          onClick={() => { if (s.promptMultipart(question ? answer : m.brief)) setAnswer(""); }}>{question ? "Send answer" : "Plan design"}</button>}
        {ready && <>
          {dirty && <button className="text-accent disabled:opacity-40" disabled={blocked || m.phase !== "ready" || !canRevise}
            onClick={() => {
              const invalid = form.current?.querySelector<HTMLInputElement>("input:invalid");
              if (invalid) { const details = invalid.closest("details"); if (details) details.open = true; invalid.reportValidity(); return; }
              try { const plan = revisePlan(ready.plan, edits); setError(""); s.reviseMultipart(plan); }
              catch (cause) { setError(cause instanceof Error ? cause.message : "Check your changes."); } }}>Validate changes</button>}
          {dirty && <button disabled={blocked} onClick={() => { setEdits({}); setError(""); }}>Reset edits</button>}
          <button className="text-accent disabled:opacity-40" disabled={blocked || dirty || m.phase !== "ready"}
            onClick={() => {
              if (fit && (fit.lower === fit.upper || [fit.lower_tolerance, fit.upper_tolerance].some(
                v => v !== undefined && (!Number.isFinite(v) || v < 0 || v > 100000)))) {
                setError("Select two different instances and enter valid nonnegative tolerances."); return;
              }
              if (ready.conflict && !fit?.movable) {
                setError("Choose which placement may move or edit the positions and validate changes."); return;
              }
              setError(""); s.decideMultipart("generate", fit);
            }}>Generate preview</button>
        </>}
        {m.request && ["prompt", "generate"].includes(m.request.kind) && <button disabled={!!m.cancelId} onClick={s.cancelMultipart}>Cancel work</button>}
        {!s.preview && <button className="disabled:opacity-40" disabled={blocked || !!m.request || s.attaching} onClick={discard}>Discard plan</button>}
      </div>
    </div>
  </div>;
}
