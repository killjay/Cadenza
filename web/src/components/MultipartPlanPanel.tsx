import { useEffect, useRef, useState } from "react";
import { useStore } from "../lib/store";
import { fieldKey, planGroups, revisePlan } from "../lib/multipart";
import { NumericInput } from "./NumericInput";
import { imageFilesFrom } from "../lib/image";

export function MultipartPlanPanel() {
  const s = useStore(), m = s.multipart;
  const [answer, setAnswer] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const briefInput = useRef<HTMLTextAreaElement>(null);
  const response = m.response, ready = response?.result.kind === "ready" ? response.result : null;
  const question = response?.result.kind === "clarification" ? response.result.question : null;
  const dirty = Object.keys(edits).length > 0;
  const blocked = s.busy || !!s.preview || !!s.draft || s.draftStarting || s.sourceLoading || s.connection !== "open";
  useEffect(() => { setEdits({}); setError(""); setAnswer(""); }, [response?.plan_id, m.active]);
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
    if (!m.active || (!dirty && !answer.trim() && (response || !m.brief.trim()))) return;
    const guard = (event: Event) => {
      const detail = (event as CustomEvent<{ discard?: boolean; preservePrompt?: boolean }>).detail;
      if (detail.preservePrompt) return;
      detail.discard ??= window.confirm("Discard unsent plan edits and change selection?");
      if (!detail.discard) event.preventDefault();
      else { setEdits({}); setAnswer(""); if (!response) useStore.getState().setMultipartBrief(""); }
    };
    window.addEventListener("cadenza:discard-numeric-edits", guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits", guard);
  }, [m.active, dirty, answer, response, m.brief]);
  if (!m.active) return null;
  const canPrompt = !blocked && !m.request && m.phase !== "stale" && !ready && (!response || !!question)
    && (question ? !!answer.trim() : !!m.capabilities?.available && !!m.brief.trim()
      && (!s.attachments.length || m.capabilities.vision_available)) && !s.attaching;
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
        {m.discovery ? <p role="status">Checking planning availability...</p> : !m.capabilities?.available && <p role="status">{m.capabilities?.reason || "Planning is unavailable. Reconnect or refresh availability."}</p>}
        {!m.request && !blocked && <button className="text-accent" onClick={s.discoverMultipart}>Refresh availability</button>}
      </>}
      {question && <>
        <p className="rounded border border-hairline p-2">{question}</p>
        <label className="block">Your answer<textarea aria-label="Your answer" value={answer} maxLength={s.limits.max_prompt_chars} disabled={blocked || m.phase === "stale"}
          onChange={e => setAnswer(e.target.value)} className="mt-1 block min-h-24 w-full rounded border border-hairline bg-canvas p-2" /></label>
        <p className="text-11 text-ink-3">Up to four planning turns. Original images remain attached; discard to change the brief or images.</p>
      </>}
      {ready && <>
        <p>{ready.summary}</p><p>{ready.description}</p>
        <ul className="list-disc space-y-1 pl-4 text-11 text-ink-3">{ready.limitations.map((v, i) => <li key={i}>{v}</li>)}</ul>
        {!!ready.assumptions.length && <details><summary>Original AI assumptions{response?.revised_from ? " (not recomputed after your edits)" : ""}</summary>
          {ready.assumptions.map((a, i) => <p key={i}>{String(a.value ?? "Unspecified")}: {a.basis}</p>)}</details>}
        <p className="text-11 text-ink-3">Changing dimensions does not move other features or parts automatically. Check all positions. Reused source geometry is unchanged.</p>
        <form ref={form} onSubmit={e => e.preventDefault()} onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }}>
          {planGroups(ready.plan, Object.fromEntries(Object.entries(s.ledgers).map(([id, l]) => [id, l.metadata.name]))).map((g, i) =>
            <details key={i} open={i === 0} className="mb-2 rounded border border-hairline p-2">
              <summary className="cursor-pointer font-medium">{g.title}</summary>
              <p className="my-2 break-words text-11 text-ink-3">{g.note}</p>
              {g.fields.map(f => <label key={fieldKey(f)} className="mb-2 block text-11">{f.label}
                {typeof f.value === "number" ? <NumericInput required step={f.integer ? 1 : "any"}
                  value={edits[fieldKey(f)] ?? String(f.value)} disabled={blocked || !m.capabilities?.can_revise || m.phase !== "ready"}
                  onChange={e => setEdits(old => ({ ...old, [fieldKey(f)]: e.target.value }))}
                  className="mt-1 block w-full rounded border border-hairline bg-canvas px-2 py-1" />
                  : <input required maxLength={100} value={edits[fieldKey(f)] ?? f.value} disabled={blocked || !m.capabilities?.can_revise || m.phase !== "ready"}
                    onChange={e => setEdits(old => ({ ...old, [fieldKey(f)]: e.target.value }))}
                    className="mt-1 block w-full rounded border border-hairline bg-canvas px-2 py-1" />}
              </label>)}
            </details>)}
        </form>
        {!m.capabilities?.can_revise && <p>Numerical plan editing is unavailable on this server. You can generate the reviewed plan or start a new brief.</p>}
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
          {dirty && <button className="text-accent disabled:opacity-40" disabled={blocked || m.phase !== "ready" || !m.capabilities?.can_revise}
            onClick={() => {
              const invalid = form.current?.querySelector<HTMLInputElement>("input:invalid");
              if (invalid) { const details = invalid.closest("details"); if (details) details.open = true; invalid.reportValidity(); return; }
              try { const plan = revisePlan(ready.plan, edits); setError(""); s.reviseMultipart(plan); }
              catch (cause) { setError(cause instanceof Error ? cause.message : "Check your changes."); } }}>Validate changes</button>}
          {dirty && <button disabled={blocked} onClick={() => { setEdits({}); setError(""); }}>Reset edits</button>}
          <button className="text-accent disabled:opacity-40" disabled={blocked || dirty || m.phase !== "ready"}
            onClick={() => s.decideMultipart("generate")}>Generate preview</button>
        </>}
        {m.request && ["prompt", "generate"].includes(m.request.kind) && <button disabled={!!m.cancelId} onClick={s.cancelMultipart}>Cancel work</button>}
        {!s.preview && <button className="disabled:opacity-40" disabled={blocked || !!m.request || s.attaching} onClick={discard}>Discard plan</button>}
      </div>
    </div>
  </div>;
}
