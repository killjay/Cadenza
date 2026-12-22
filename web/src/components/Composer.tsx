/**
 * The prompt box that is not anchored to a click: how a part gets CREATED,
 * and the only place a sketch can be attached.
 *
 * Point & Speak (`PointAndSpeak.tsx`) answers "change this thing I am pointing
 * at". It cannot answer "make me a thing", because there is nothing to point at
 * yet. This is that entry point, and since the Draftsman is also the agent that
 * reads drawings, attaching an image belongs here rather than on the floating
 * edit box.
 *
 * Three ways in, because people reach for different ones: the paperclip, a
 * drag-and-drop onto the panel, and ⌘V of a screenshot — the last being how
 * anyone with a drawing open on screen will actually try to do it.
 */
import { useEffect, useRef, useState } from "react";
import { imageFilesFrom } from "../lib/image";
import { composerSourceTarget, unifiedPartVersion, useStore } from "../lib/store";
import { assemblyRows } from "../lib/assembly";

function describe(sel: NonNullable<ReturnType<typeof useStore.getState>["selections"][0]>): string {
  if (sel.saved_reference) return sel.label ?? "Saved surface";
  if (sel.faceHash === -1) return sel.label ?? "Previous selection";
  const info = sel.info;
  if (!info) return "resolving face…";
  if (info.surfaceType === "cylinder" && info.radius) {
    return `Ø${(info.radius * 2).toFixed(1)} cylindrical face · ${info.area.toFixed(0)} mm²`;
  }
  return `${info.surfaceType} face · ${info.area.toFixed(0)} mm²`;
}

export function Composer({ active = true }: { active?: boolean }) {
  const attachments = useStore((s) => s.attachments);
  const multipart = useStore(s => s.multipart);
  const attaching = useStore((s) => s.attaching);
  const busy = useStore((s) => s.busy || !!s.faceAttachment);
  const limits = useStore((s) => s.limits);
  const addFiles = useStore((s) => s.addFiles);
  const removeAttachment = useStore((s) => s.removeAttachment);
  const submitComposer = useStore((s) => s.submitComposer);
  const selections = useStore((s) => s.selections);
  const newPartName = useStore(s => s.newPartName);
  const partQuestion = useStore(s => s.partPromptContext?.question);
  const chat = useStore(s => s.chatContext);
  const unifiedChat = useStore(s => s.unifiedChat);
  const creationReady = useStore(s => unifiedPartVersion(s) !== null);
  const simplifiedThreads = useStore(s => s.chatSimplifiedThreads);
  const sourceLoading = useStore(s => s.sourceLoading);
  const selectedSourceId = useStore(s => s.selectedSourceId);
  const partAvailable = useStore(s => !!s.partCapabilities);
  const storedFeatureTarget = useStore(s => s.featurePromptTarget);
  const sourceChatAvailable = useStore(s => s.sourceChatAvailable);
  useStore(s => s.sessionRevision);
  useStore(s => s.selectedSourcePath);
  const featureBlocked = useStore(s => s.featurePromptBlocked);
  const explicitScope = useStore(s => s.explicitSourceScope);
  const assemblyTarget = useStore(s => s.assemblyPromptTarget);
  const assemblyBlocked = useStore(s => s.assemblyPromptBlocked);
  const assemblyCap = useStore(s => s.assemblyPromptCapabilities);
  const primaryId = useStore(s => s.primaryLedgerId);
  const featureAvailable = useStore(s => s.featurePromptAvailable);
  const ledgers = useStore(s => s.ledgers);
  const featureTarget = storedFeatureTarget ?? (selectedSourceId && sourceChatAvailable && unifiedChat && !newPartName && !assemblyTarget
    ? composerSourceTarget(useStore.getState()) : null);
  const clearFeatureTarget = useStore(s => s.startFeaturePrompt);
  const select = useStore((s) => s.select);

  const [text, setText] = useState("");
  const [dragging, setDragging] = useState(false);
  const preview = useStore(s => s.preview);
  const draft = useStore(s => s.draft);
  const fileRef = useRef<HTMLInputElement>(null);
  const areaRef = useRef<HTMLTextAreaElement>(null);
  const previousTarget = useRef(featureTarget);
  const previousAssemblyTarget = useRef(assemblyTarget);
  useEffect(() => {
    if (!text.trim() && !attachments.length) return;
    const guard = (event: Event) => {
      const decision = (event as CustomEvent<{ discard?: boolean; preservePrompt?: boolean }>).detail;
      if (decision.preservePrompt) return;
      decision.discard ??= window.confirm("Discard unsent edits and change target? Choose Cancel to keep editing.");
      if (decision.discard) { setText(""); useStore.getState().clearAttachments(); }
      else event.preventDefault();
    };
    window.addEventListener("cadenza:discard-numeric-edits", guard);
    return () => window.removeEventListener("cadenza:discard-numeric-edits", guard);
  }, [text, attachments.length]);
  useEffect(() => {
    if (previousAssemblyTarget.current && !assemblyTarget) setText("");
    previousAssemblyTarget.current = assemblyTarget;
  }, [assemblyTarget]);

  useEffect(() => {
    if (previousTarget.current && !featureTarget) setText("");
    previousTarget.current = featureTarget;
  }, [featureTarget]);

  const full = attachments.length >= limits.max_images;
  const draftStarting = useStore(s => s.draftStarting);
  const connection = useStore(s => s.connection);
  const agentsAvailable = useStore(s => s.agentsAvailable);
  const rows = assemblyRows(ledgers, primaryId ?? "");
  const affected = featureTarget ? rows.filter(row => row.source?.project_id === featureTarget.ledgerId) : [];
  const occurrence = featureTarget?.componentPath ? affected.find(row => row.path === featureTarget.componentPath!.join("/")) : null;
  const scopeSupported = explicitScope || (!featureTarget?.componentPath && affected.length <= 1);
  const waitingForCreation = unifiedChat && !newPartName && (!featureTarget || featureTarget.sourceChat) && !assemblyTarget && !creationReady;
  const canSend = connection === "open" && agentsAvailable && !waitingForCreation && !multipart.active && !sourceLoading && (!selectedSourceId || !!featureTarget || !!newPartName) && !busy && !preview && !draft && !draftStarting
    && !assemblyBlocked && !featureBlocked
    && (assemblyTarget ? !!assemblyCap?.available && connection === "open" && text.trim() !== ""
        && (!attachments.length || assemblyCap.vision_available)
      : newPartName ? partAvailable && agentsAvailable && connection === "open" && text.trim() !== ""
      : featureTarget ? featureAvailable && agentsAvailable && connection === "open" && text.trim() !== ""
        && scopeSupported && (affected.length <= 1 || featureTarget.sharedConfirmed || featureTarget.sourceChat)
      : (text.trim() !== "" || attachments.length > 0));

  useEffect(() => {
    const revise = (event: Event) => { setText((event as CustomEvent<string>).detail); requestAnimationFrame(() => {
      if (areaRef.current?.getClientRects().length) areaRef.current.focus();
    }); };
    window.addEventListener("cadenza:revise", revise);
    return () => window.removeEventListener("cadenza:revise", revise);
  }, []);

  // Paste is bound to the window, not the textarea: a user who has just dropped
  // a screenshot into the clipboard has not necessarily focused the input, and
  // making them click first is exactly the friction this is meant to remove.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const files = imageFilesFrom(e.clipboardData);
      if (files.length === 0) return;
      const target = e.target;
      if (target instanceof HTMLElement && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
        && target !== areaRef.current) return;
      const state = useStore.getState();
      if (state.draft || state.draftStarting || state.preview || state.multipart.active) return;
      e.preventDefault();
      if (!active) window.dispatchEvent(new Event("cadenza:assistant"));
      void addFiles(files);
      requestAnimationFrame(() => areaRef.current?.focus());
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [addFiles, active]);

  // Drop is bound to the window for the same reason, plus a worse one: the
  // obvious place to drop a drawing is the big 3D viewport, not this 290px
  // pane. Landing it only on the pane meant a drop onto the model did nothing
  // — and the browser default is to NAVIGATE AWAY to the image file, losing
  // the session. Accept it anywhere and cancel the default everywhere.
  useEffect(() => {
    const hasFiles = (e: DragEvent) =>
      Array.from(e.dataTransfer?.types ?? []).includes("Files");

    const onDragOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setDragging(true);
    };
    const onDragLeave = (e: DragEvent) => {
      if (e.relatedTarget === null) setDragging(false); // left the window
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setDragging(false);
      const state = useStore.getState();
      if (state.draft || state.draftStarting || state.preview || state.multipart.active) return;
      const files = imageFilesFrom(e.dataTransfer);
      if (files.length) { window.dispatchEvent(new Event("cadenza:assistant")); void addFiles(files); }
    };

    window.addEventListener("dragover", onDragOver);
    window.addEventListener("dragleave", onDragLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragover", onDragOver);
      window.removeEventListener("dragleave", onDragLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, [addFiles]);

  const send = () => {
    if (!canSend) return;
    submitComposer(text);
    if ((!featureTarget || featureTarget.sourceChat) && !newPartName && !assemblyTarget && useStore.getState().busy) setText("");
  };

  const primary = primaryId ? ledgers[primaryId] : null;
  const owner = assemblyTarget ? ledgers[assemblyTarget.ledgerId] : null;
  const ownerLabels = assemblyTarget?.ownerPath.length
    ? rows.find(row => row.path === assemblyTarget.ownerPath.join("/"))?.labels.join(" / ") : "Project root";
  const componentName = (id: string) => owner?.assembly?.components.find(component => component.id === id)?.name || "Unnamed instance";

  return (
    <div
      className={`shrink-0 border-t px-2.5 py-2 transition-colors ${
        dragging ? "border-accent bg-accent/10" : "border-hairline"
      }`}
    >
      {chat.enabled && <div className="mb-2 text-11" aria-label="Conversation context">
        {waitingForCreation && <p role="status">Waiting for modelling capabilities. Your message is kept here; reconnect if this persists.</p>}
        <button type="button" className="text-accent disabled:opacity-40" disabled={busy || !!preview || !!draft || draftStarting || multipart.active || sourceLoading || connection !== "open"}
          onClick={() => useStore.getState().newChatTopic()}>New topic</button>
        {!unifiedChat && chat.response?.question && <div role="status"><strong>Answering clarification:</strong> reply below, or start a new topic.
          <details><summary>Review question</summary><p className="max-h-24 overflow-y-auto">{chat.response.question}</p></details></div>}
        {!unifiedChat && chat.response?.simplification_available && <label className="block my-1"><input type="checkbox" checked={simplifiedThreads}
          disabled={busy || !!preview || connection !== "open"} onChange={event => useStore.getState().setChatSimplifiedThreads(event.target.checked)} /> Allow plain bores / smooth fasteners for this task step (no modeled threads)</label>}
        {!!chat.response?.pending.length && <details><summary>Task context (review against the current design)</summary>
          <div className="max-h-24 overflow-y-auto"><p>{chat.response.goal}</p><ul>{chat.response.pending.map((item, i) => <li key={i}>{item}</li>)}</ul></div></details>}
        {!unifiedChat && chat.response?.handoff_name && <button type="button" className="text-accent disabled:opacity-40" disabled={busy || !!preview || !partAvailable}
          onClick={() => useStore.getState().usePartHandoff()}>Create separate part: {chat.response.handoff_name}</button>}
      </div>}
      <div className="mb-2 text-11">
        {multipart.active ? <p>Multipart planning is active. <button type="button" className="text-accent" onClick={() => window.dispatchEvent(new Event("cadenza:multipart"))}>
          {multipart.phase === "ready" ? "Review plan" : "Open Plan"}</button>. Discard it before using another AI mode.</p>
          : <button type="button" className="text-accent disabled:opacity-40" disabled={busy || !!preview || !!draft || draftStarting || connection !== "open" || sourceLoading}
            onClick={() => useStore.getState().openMultipart()}>{primary?.assembly ? "Add a group with AI" : "Create parts & assembly"}</button>}
      </div>
      {(assemblyTarget || assemblyBlocked) && <div className="mb-2 rounded border border-accent/40 p-2 text-11" role="status">
        {assemblyTarget ? <>
          <div>Assembly AI: {owner?.metadata.name} / {{ definition: "Add parts", instance: "Edit instance", attachment: "Edit attachment" }[assemblyTarget.target.kind]}</div>
          <div className="break-words">Location: {ownerLabels || "Assembly"}</div>
          {assemblyTarget.target.kind === "instance" && <div>Instance: {componentName(assemblyTarget.target.component_id)}<br />
            Allowed detachments: {assemblyTarget.target.detach_joint_ids?.length || "None"}</div>}
          {assemblyTarget.target.kind === "attachment" && <div>A: {componentName(assemblyTarget.target.component_a)}<br />
            B: {componentName(assemblyTarget.target.component_b)}<br />{assemblyTarget.target.joint_id ? "Edit attachment" : "New attachment"}</div>}
          <p>Shared definition: affects {assemblyTarget.ownerPath.length ? assemblyRows(ledgers, primaryId ?? "").filter(r => r.source?.project_id === assemblyTarget.ledgerId).length : 1} occurrence(s).
            Use millimetres and degrees relative to this assembly. Review before Apply.</p>
          {!!attachments.length && !assemblyCap?.vision_available && <p>Image interpretation is unavailable. Remove images to send text.</p>}
        </> : <p>The assembly target changed. Select an AI target again.</p>}
        <button type="button" className="text-accent" disabled={busy || !!preview || !!draft || draftStarting}
          onClick={() => useStore.getState().startAssemblyPrompt(null)}>Clear assembly mode</button>
      </div>}
      {newPartName && <div className="mb-2 rounded border border-accent/40 p-2 text-11" role="status">
        Create new part: {newPartName}. Existing parts stay unchanged.
        {partQuestion && <p>Answer the question in chat below. Your original part description is retained.</p>}
        <button type="button" disabled={busy || !!preview} className="ml-2 text-accent"
          onClick={() => useStore.getState().startPartPrompt(null)}>Cancel creation mode</button>
      </div>}
      {featureTarget && <div className="mb-2 rounded border border-accent/40 p-2 text-11" role="status">
        <div>{featureTarget.sourceChat ? "Editing" : featureTarget.postBoreTarget ? "Add post bore" : featureTarget.hollowBossTarget ? "Add mounting post" : featureTarget.hollowFloorTarget ? "Add through-floor hole" : featureTarget.hollowOpening ? "Hollow selected opening" : featureTarget.edge ? featureTarget.edgeOperation === "chamfer" ? "Chamfer selected edge" : "Round selected edge" : featureTarget.face ? featureTarget.face.mode === "edit_feature" ? "Edit this feature" : "Add on this face" : featureTarget.featureId ? "Edit with AI" : "Add with AI"}{featureTarget.sourceChat ? " " : ": "}{ledgers[featureTarget.ledgerId]?.metadata.name ?? "Part"}
          {featureTarget.featureId && ` / ${ledgers[featureTarget.ledgerId]?.features.find(f => f.id === featureTarget.featureId)?.name || "Selected feature"}`}</div>
        {occurrence && <p>Selected part: {occurrence.labels.join(" / ")}</p>}
        <p className="text-10 text-ink-3">Dimensions and feature positions use this source's coordinates (mm), not assembly placement. Review before Apply; attachments may reposition connected parts.</p>
        {affected.length > 1 ? <>
          <details className="my-1"><summary>Shared geometry: {affected.length} placed parts</summary>
            <ul>{affected.map(row => <li key={row.path}>{row.labels.join(" / ")}</li>)}</ul>
          </details>
          <label className="my-2 block"><input type="checkbox" checked={featureTarget.sharedConfirmed}
            disabled={!scopeSupported || busy || !!preview || sourceLoading}
            onChange={event => useStore.getState().confirmSharedSource(event.target.checked)} /> Edit shared geometry for all {affected.length} placed parts</label>
          {occurrence ? <button type="button" className="mb-2 block text-accent disabled:opacity-40" disabled={busy || !!preview || sourceLoading}
            onClick={() => {
              const state = useStore.getState(); state.startIndependence(occurrence.path);
              if (useStore.getState().independenceDraft?.path === occurrence.path)
                window.dispatchEvent(new CustomEvent("cadenza:inspect-feature", { detail: { ledgerId: featureTarget.ledgerId } }));
            }}>Make selected part independent</button> : <p>Select a placed part in the tree to make only that part independent.</p>}
        </> : <p>{affected.length ? "Geometry used by one placed part." : "Standalone or unplaced source geometry."}</p>}
        {!scopeSupported && <p>Update the backend for contextual or shared AI edits. Numeric controls remain available.</p>}
        {storedFeatureTarget && <button disabled={busy || !!preview || !!draft || draftStarting} className="text-accent disabled:opacity-40"
          onClick={() => clearFeatureTarget(null)}>Clear AI target</button>}
      </div>}
      {featureBlocked && <div className="mb-2 text-11" role="status">
        <p>The part target changed. Choose an AI edit action again.</p>
        <button type="button" className="text-accent" disabled={busy || !!preview || !!draft || draftStarting}
          onClick={() => clearFeatureTarget(null)}>Clear part mode</button>
      </div>}
      {!newPartName && !featureTarget && !featureBlocked && !assemblyTarget && !assemblyBlocked && <div className="mb-2 text-11" role="status">
        <p>{selectedSourceId ? `Viewing part: ${ledgers[selectedSourceId]?.metadata.name}. Choose Add with AI or Edit with AI in Properties.`
          : unifiedChat ? "Describe what to create or change. Name a separate part when you need one. Review the preview before applying."
          : primary?.assembly ? `General modelling: project context for ${primary.metadata.name}. This is not an edit of a selected instance. Use Properties for an explicit geometry or assembly action.`
          : primary?.features.length ? `General modelling: ${primary.metadata.name}. Additions modify this part; they do not create separate assembly parts.`
          : "General modelling starts a primary part. For an assembly, create independent parts first."}</p>
        {!unifiedChat && partAvailable && <button type="button" className="text-accent disabled:opacity-40" disabled={busy || !!preview || !!draft || draftStarting}
          onClick={() => window.dispatchEvent(new Event("cadenza:new-part"))}>New independent part</button>}
      </div>}
      {dragging && (
        <div className="mb-1.5 rounded-base border border-dashed border-accent px-2 py-3 text-center text-11 text-accent">
          Drop the drawing anywhere
        </div>
      )}
      {attachments.length > 0 && (
        <div className="mb-1.5 flex flex-wrap gap-1.5">
          {attachments.map((img, i) => (
            <div
              key={img.previewUrl}
              className="group relative h-14 w-14 overflow-hidden rounded-base border border-hairline bg-elevated"
              title={`${img.name ?? "sketch"} — ${img.width}×${img.height}, ${(img.bytes / 1024).toFixed(0)} KB`}
            >
              <img src={img.previewUrl} alt="" className="h-full w-full object-cover" />
              <button
                onClick={() => removeAttachment(i)}
                className="absolute right-0 top-0 hidden h-4 w-4 items-center justify-center bg-canvas/85 text-10 text-ink group-hover:flex"
                aria-label="Remove image"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}

      {selections.length > 0 && (
        <div className="mb-1.5 flex items-center justify-between rounded-base border border-accent bg-accent/5 px-2 py-1.5 text-11">
          <div className="flex flex-col gap-0.5 min-w-0">
            <span className="truncate font-medium text-accent">{selectedSourceId ? "Selected part surface · choose an action in Properties" : describe(selections[0])}</span>
            <span className="font-mono text-10 text-accent/70">
              {selections[0].point[0].toFixed(1)}, {selections[0].point[1].toFixed(1)}, {selections[0].point[2].toFixed(1)}
            </span>
          </div>
          <button
            onClick={() => select(null)}
            className="shrink-0 p-1 text-accent hover:text-accent-hover hover:bg-accent/10 rounded-sm"
            aria-label="Clear selection"
            title="Clear selection"
          >
            ×
          </button>
        </div>
      )}

      <textarea
        ref={areaRef}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            send();
          }
        }}
        rows={2}
        maxLength={limits.max_prompt_chars}
        placeholder={
          assemblyTarget ? "Describe the change in millimetres and degrees relative to this assembly"
          : featureTarget ? "Describe the change, including dimensions and placement"
          : selectedSourceId ? "Choose Add with AI or Edit with AI in Properties"
          : selections.length > 0
            ? "What should happen to this face?"
            : attachments.length
            ? "Anything to add about the drawing? (optional)"
            : "Describe a part, or drop in a sketch…"
        }
        className="w-full resize-none rounded-base border border-hairline bg-elevated px-2 py-1.5 text-12 text-ink placeholder:text-ink-4 focus:border-accent focus:outline-none"
      />

      <div className="mt-1 flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          <input
            ref={fileRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            multiple
            className="hidden"
            onChange={(e) => {
              void addFiles(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
          <button
            onClick={() => fileRef.current?.click()}
            disabled={full || attaching}
            className="rounded-base border border-hairline px-1.5 py-0.5 text-10 text-ink-3 hover:text-ink disabled:opacity-40"
            title={full ? `At most ${limits.max_images} images` : "Attach a sketch or drawing"}
          >
            {attaching ? "reading…" : "📎 sketch"}
          </button>
          <span className="text-9 text-ink-4">drop or ⌘V</span>
        </div>

        <button
          onClick={send}
          disabled={!canSend}
          className="rounded-base bg-accent px-2 py-0.5 text-10 font-medium text-accent-ink disabled:opacity-30"
        >
          {busy ? "working…" : (featureTarget || newPartName || assemblyTarget) ? "Preview with AI" : "Build ⏎"}
        </button>
      </div>
    </div>
  );
}
