"""Provider-independent dispatch, reply decoding and handoff admission."""
from dataclasses import dataclass
import json
from typing import Any, Callable, Generic, Literal, TypeVar

from cadenza_backend.diagnostics.diagnostics import CURRENT, event
from cadenza_contracts.errors import CadenzaError, ErrorCode
from cadenza_contracts.messages import InlineImage

VERSION = 1
HANDOFFS = {
    "architect": frozenset({"part_creator", "draftsman", "machinist", "librarian", "assembler", "multipart_planner"}),
    "librarian": frozenset({"assembler"}),
    "feature_editor": frozenset({"part_creator", "multipart_planner"}),
}
Payload = TypeVar("Payload")
_QUESTION_TEMPLATE = {"response": {"kind": "clarification", "question": "..."}}


def _is_clarification(value):
    return (isinstance(value, dict) and value.get("kind") == "clarification"
            and isinstance(value.get("question"), str) and bool(value["question"].strip()))


def unwrap_clarification(raw):
    """Read one wrapped question. Its owning card still validates every field."""
    if isinstance(raw, dict) and len(raw) == 1:
        key, value = next(iter(raw.items()))
        if key != "response" and _is_clarification(value):
            return value
    return None


@dataclass(frozen=True)
class AgentInput:
    instruction: str
    images: tuple[tuple[str, bytes], ...] = ()


@dataclass(frozen=True)
class AgentResult(Generic[Payload]):
    agent: str
    payload: Payload
    request_id: str | None = None
    kind: Literal["result", "proposal", "clarification", "unsupported"] = "result"
    version: Literal[1] = VERSION


@dataclass(frozen=True)
class AgentHandoff(Generic[Payload]):
    sender: str
    recipient: str
    request_id: str
    revision: int
    payload: Payload
    version: Literal[1] = VERSION

    def receive(self, recipient: str, revision: int) -> Payload:
        if self.version != VERSION or recipient != self.recipient or recipient not in HANDOFFS.get(self.sender, ()):
            raise CadenzaError(ErrorCode.BAD_MESSAGE, "This agent handoff is not allowed.")
        if revision != self.revision:
            raise CadenzaError(ErrorCode.REVISION_CONFLICT, "The design changed before the agent handoff.")
        event("agent.handoff", sender=self.sender, recipient=recipient,
              request_id=self.request_id, revision=revision, version=self.version)
        return self.payload


@dataclass(frozen=True)
class MountingSelection:
    source_id: str
    occurrence: tuple[str, ...]
    original_prompt: str
    confirmed_choice: Literal["through_bolts_with_nuts"]
    images: tuple[InlineImage, ...]


@dataclass(frozen=True)
class PendingMountingHandoff:
    token: str
    owner: object
    message: AgentHandoff[MountingSelection]


async def dispatch_agent(client, *, validate: Callable[[dict], Payload], agent_card,
                         stage: str, user: str, images=None, **options: Any) -> AgentResult[Payload]:
    """Keep provider and scripted clients behind the same typed result boundary."""
    inputs = agent_card.input_contract(user, tuple(images or ()))
    raw = await client.complete_json(agent_card=agent_card, stage=stage,
        user=inputs.instruction, images=list(inputs.images) if images is not None else None, **options)
    wrapped = unwrap_clarification(raw)
    if wrapped is not None:
        raw = wrapped
        event("agent.clarification_normalized", agent=agent_card.agent_id, format="single_wrapper")
    payload = validate(raw)
    kind = getattr(payload, "kind", None)
    if kind not in ("proposal", "clarification", "unsupported"):
        kind = "clarification" if getattr(payload, "needs_clarification", None) or getattr(payload, "question", None) else "result"
    event("agent.result", agent=agent_card.agent_id, version=VERSION, kind=kind)
    trace = CURRENT.get()
    return AgentResult(agent_card.agent_id, payload, trace.message_id if trace else None, kind)


def decode_conversation(raw, task_fields, *, max_chars):
    """Recover a single complete clarification and preserve strict proposal admission."""
    wrapper = next(iter(raw)) if isinstance(raw, dict) and len(raw) == 1 else None
    candidate = None
    if wrapper in ("input", "$PARAMETER_NAME", "query", "arguments"):
        candidate = raw[wrapper]
    elif wrapper == "args" and isinstance(raw[wrapper], str) and len(raw[wrapper]) <= max_chars:
        encoded = raw[wrapper].rstrip()
        try:
            candidate = json.loads(encoded)
        except json.JSONDecodeError as exc:
            # The recorded clarification omitted only the outer closing brace.
            if exc.pos != len(encoded) or not encoded.endswith("}"):
                raise
            candidate = json.loads(encoded + "}")
    elif wrapper not in (None, "response", "task"):
        candidate = raw[wrapper]
        wrapper = "single_wrapper"
    elif (isinstance(raw, dict) and set(raw) == {"response", "task", "jsonSchema"}
          and raw["jsonSchema"] == _QUESTION_TEMPLATE):
        candidate = {"response": raw["response"], "task": raw["task"]}
        wrapper = "question_template_echo"
    elif isinstance(raw, dict) and "response" in raw and "task" not in raw and set(raw) - {"response"} <= task_fields:
        candidate = {"response": raw["response"], "task": {k: v for k, v in raw.items() if k != "response"}}
        wrapper = "flattened_task"
    if (isinstance(candidate, dict) and set(candidate) == {"response", "task"}
        and isinstance(candidate["response"], dict)
        and (wrapper in ("input", "$PARAMETER_NAME") or _is_clarification(candidate["response"]))):
        return candidate, wrapper
    if not isinstance(raw, dict) or set(raw) != {"response", "task"}:
        raise ValueError("Expected exactly response and task in the conversational result")
    return raw, None
