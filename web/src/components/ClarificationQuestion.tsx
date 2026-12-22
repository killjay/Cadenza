import { useState } from "react";
import type { ConversationState } from "../lib/types";
import { canHandOffMounting, conversationTarget, useStore } from "../lib/store";

/** One owned question in the transcript; choices never apply geometry. */
export function ClarificationQuestion({ question }: { question: ConversationState }) {
  const state = useStore();
  const choices = question.choices ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const [text, setText] = useState("");
  const current = state.chatContext.response;
  const active = state.connection === "open" && current?.reply_to === question.message_id
    && current.topic_id === question.topic_id && current.revision === state.sessionRevision
    && (!state.chatContext.targetKey || state.chatContext.targetKey === conversationTarget(state));
  const blocked = state.busy || !!state.preview || !!state.draft || state.draftStarting || state.sourceLoading || state.multipart.active;
  const custom = !choices.length || selected === "";
  if (!active) return <p className="mt-1 text-10 text-ink-4">This question is no longer active.</p>;
  return <form className="mt-2 space-y-2" aria-label="Clarification answer" onSubmit={event => {
    event.preventDefault();
    state.answerClarification(question.message_id, custom ? null : selected, text);
  }}>
    <fieldset disabled={blocked} className="space-y-2">
      <legend className="sr-only">Choose an answer</legend>
      {choices.map(choice => <label key={choice.id} className="flex items-start gap-2">
        <input type="radio" name={`answer-${question.message_id}`} checked={selected === choice.id}
          onChange={() => setSelected(choice.id)} className="mt-1" />
        <span>{choice.label}</span>
      </label>)}
      {!!choices.length && <label className="flex items-start gap-2">
        <input type="radio" name={`answer-${question.message_id}`} checked={selected === ""}
          onChange={() => setSelected("")} className="mt-1" /><span>Something else…</span>
      </label>}
      {custom && <label className="block">Your answer
        <textarea value={text} onChange={event => setText(event.target.value)} maxLength={state.limits.max_prompt_chars}
          rows={3} className="mt-1 block w-full resize-y rounded border border-hairline bg-canvas p-2" />
      </label>}
      {question.simplification_available && <label className="flex items-start gap-2">
        <input type="checkbox" checked={state.chatSimplifiedThreads}
          onChange={event => state.setChatSimplifiedThreads(event.target.checked)} className="mt-1" />
        <span>Allow plain bores / smooth fasteners for this task step (no modeled threads)</span>
      </label>}
      <button type="submit" disabled={custom ? !text.trim() : selected === null}
        className="rounded border border-accent px-3 py-1 text-accent disabled:opacity-40">
        {selected === "bolt_nut" && canHandOffMounting(state) ? "Open mounting planner" : "Continue"}
      </button>
    </fieldset>
  </form>;
}
