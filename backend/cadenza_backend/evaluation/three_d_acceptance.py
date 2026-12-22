"""Bounded offline acceptance of the existing 3D editing lifecycle.

Run with ``python -m cadenza_backend.evaluation.three_d_acceptance --output <new-directory>``.
No live adapter is constructed here. Fixture expectations never enter agent context.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import hashlib
import json
import platform
import subprocess
import sys
from contextlib import ExitStack
from importlib.metadata import version
from pathlib import Path
from time import monotonic
from typing import Annotated, Any, Literal, Union
from unittest.mock import patch

from pydantic import Field, model_validator

from cadenza_backend.assembly import assembly_commands
from cadenza_backend.assembly import assembly_prompts
from cadenza_backend.design import design_prompts
from cadenza_backend.assembly import multipart_plans
from cadenza_backend.parts import part_commands
from cadenza_backend.agents.assembly_editor import assembly_editor_client as assembly_intents
from cadenza_backend.agents.runtime import design_intents
from cadenza_backend.agents.runtime import edge_intents
from cadenza_backend.agents.runtime import hollow_intents
from cadenza_backend.agents.multipart_planner import multipart_planner_client as multipart_intents
from cadenza_backend.agents.runtime.model_client import ModelClient
from cadenza_backend.design.design import accept_design
from cadenza_backend.design.design_commands import handle_design_command
from cadenza_backend.diagnostics import diagnostics
from cadenza_backend.evaluation.design_evaluation import (ROOT, Strict, QuietLogger, canonical, differences, documents,
    equal, require, state)
from cadenza_backend.design.edit_preview import decide_preview, preview_parameter
from cadenza_backend.evaluation.evaluation_observer import Observer
from cadenza_backend.geometry_gateway.geometry_jobs import build_design, runner
from cadenza_backend.state.projects import ProjectRepository
from cadenza_backend.state.session import LedgerStore, Session
from cadenza_backend.evaluation.three_d_acceptance_report import write_report
from cadenza_contracts.assembly_commands import AssemblyCommand
from cadenza_contracts.design_commands import DesignCommand
from cadenza_contracts.errors import CadenzaError
from cadenza_contracts.ledger import Ledger
from cadenza_contracts.messages import (AssemblyPrompt, DesignPrompt, MultipartPrompt, ParameterEdit,
    PartPrompt, PreviewDecision)
from cadenza_contracts.multipart_commands import MultipartPlan, MultipartPlanDecision, MultipartPlanRevise
from cadenza_contracts.project import ProjectDocument, document_version

FIXTURES = ROOT / "backend/tests/fixtures/three_d_acceptance"
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]


class MaterialPoint(Strict):
    point: Vec3
    inside: bool


class Cylinder(Strict):
    radius: float = Field(gt=0)
    axis: Vec3
    center: Vec3
    minimum: Vec3
    maximum: Vec3
    inward: bool

    @model_validator(mode="after")
    def unit_axis(self):
        if abs(sum(v*v for v in self.axis)-1) > 1e-7:
            raise ValueError("A cylindrical oracle requires a unit axis")
        return self


class SolidMeasure(Strict):
    minimum: Vec3
    maximum: Vec3
    volume: list[float] = Field(min_length=2, max_length=2)
    bounds_tolerance: float = Field(default=1e-5, gt=0, le=0.1)

    @model_validator(mode="after")
    def ordered_bounds(self):
        if not 0 < self.volume[0] <= self.volume[1] or any(a >= b for a, b in zip(self.minimum, self.maximum)):
            raise ValueError("Expected solid requires positive volume and ordered nonempty bounds")
        return self


class Measurement(SolidMeasure):
    solids: int = Field(ge=1)
    per_solid: list[SolidMeasure] = Field(default_factory=list, max_length=128)
    material: list[MaterialPoint] = Field(default_factory=list, max_length=256)
    cylinders: list[Cylinder] = Field(default_factory=list, max_length=256)
    exact_cylinders: bool = True

    @model_validator(mode="after")
    def volume_range(self):
        if self.solids > 1 and len(self.per_solid) != self.solids:
            raise ValueError("Assemblies require an independent measurement for every solid")
        return self


class Oracle(Strict):
    ledgers: dict[str, dict]
    target: str
    geometry: Measurement

    @model_validator(mode="after")
    def complete_state(self):
        if self.target not in self.ledgers:
            raise ValueError("Measurement target must exist in the complete expected state")
        self.ledgers = {key: Ledger.model_validate(value).model_dump(mode="json") for key, value in self.ledgers.items()}
        if any(key != value["project_id"] for key, value in self.ledgers.items()):
            raise ValueError("Ledger keys must match their identities")
        return self


class EditExpectation(Strict):
    outcome: Literal["proposal", "clarification", "unsupported", "rejection"]
    oracle: str | None = None
    decision: Literal["apply", "cancel"] = "cancel"
    rejection_code: str | None = None
    rejection_contains: str | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.outcome == "proposal") != (self.oracle is not None):
            raise ValueError("Only proposals require a full state/geometry oracle")
        if self.outcome != "proposal" and self.decision != "cancel":
            raise ValueError("Only proposals can be applied")
        if (self.outcome == "rejection") != (self.rejection_code is not None):
            raise ValueError("Only rejections require an exact error code")
        return self


class Prompt(EditExpectation):
    kind: Literal["prompt"]
    route: Literal["part", "source", "assembly"]
    request: dict[str, Any]
    card: str
    response: dict[str, Any]
    image: str | None = None


class Command(EditExpectation):
    kind: Literal["command"]
    route: Literal["source", "parameter", "assembly"]
    request: dict[str, Any]


class PlanPrompt(Strict):
    kind: Literal["plan_prompt"]
    request: dict[str, Any]
    response: dict[str, Any]
    outcome: Literal["ready", "clarification", "unsupported"]
    image: str | None = None


class PlanRevise(Strict):
    kind: Literal["plan_revise"]
    plan: dict[str, Any]


class PlanDecision(Strict):
    kind: Literal["plan_decision"]
    decision: Literal["generate", "discard"]
    oracle: str | None = None
    preview_decision: Literal["apply", "cancel"] = "cancel"

    @model_validator(mode="after")
    def expected(self):
        if (self.decision == "generate") != (self.oracle is not None):
            raise ValueError("Generate requires an oracle; Discard cannot have one")
        if self.decision == "discard" and self.preview_decision != "cancel":
            raise ValueError("Discard cannot apply geometry")
        return self


class History(Strict):
    kind: Literal["undo", "redo"]
    oracle: str


class SaveReopen(Strict):
    kind: Literal["save_reopen"]
    oracle: str


Action = Annotated[Union[Prompt, Command, PlanPrompt, PlanRevise, PlanDecision, History, SaveReopen], Field(discriminator="kind")]


class Scenario(Strict):
    id: str = Field(pattern=r"^[A-Z]+[0-9]{2}$")
    variant: str = Field(pattern=r"^[a-z0-9_]+$")
    split: Literal["development", "holdout"]
    family: Literal["plate", "revolve", "enclosure", "fixture", "drivetrain"]
    primary: str
    seed: dict[str, dict]
    oracles: dict[str, Oracle]
    actions: list[Action] = Field(min_length=1, max_length=24)

    @model_validator(mode="after")
    def references(self):
        self.seed = {key: Ledger.model_validate(value).model_dump(mode="json") for key, value in self.seed.items()}
        if self.primary not in self.seed or any(k != v["project_id"] for k, v in self.seed.items()):
            raise ValueError("Invalid accepted seed/root")
        for action in self.actions:
            oracle = getattr(action, "oracle", None)
            if oracle is not None and oracle not in self.oracles:
                raise ValueError("Unknown oracle")
        return self


class Corpus(Strict):
    version: Literal[1]
    cases: list[Scenario] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique(self):
        identities = [(c.id, c.variant) for c in self.cases]
        if len(set(identities)) != len(identities):
            raise ValueError("Duplicate case identity")
        return self


CARDS = {card.name: (card, adapter) for card, adapter in (
    (design_intents.CARD, design_intents.INTENT), (design_intents.RECIPE_CARD, design_intents.RECIPE_INTENT),
    (assembly_intents.CARD, assembly_intents.INTENT), (multipart_intents.CARD, multipart_intents.INTENT),
    (edge_intents.CARD, edge_intents.INTENT), (edge_intents.CHAMFER_CARD, edge_intents.CHAMFER_INTENT),
    (hollow_intents.CARD, hollow_intents.INTENT), (hollow_intents.FLOOR_CARD, hollow_intents.FLOOR_INTENT),
    (hollow_intents.BOSS_CARD, hollow_intents.BOSS_INTENT), (hollow_intents.BORE_CARD, hollow_intents.BORE_INTENT))}
REQUESTS = {"part": PartPrompt, "source": DesignPrompt, "assembly": AssemblyPrompt}
COMMANDS = {"source": DesignCommand, "parameter": ParameterEdit, "assembly": AssemblyCommand}
IDENTITIES = {"id", "project_id", "ledger_id", "primary_ledger_id", "source_ledger_id", "feature_id",
    "target_feature", "sub_assembly_id", "part_id", "relative_to", "component_id", "component_a", "component_b",
    "joint_id", "owner_path", "component_path", "detach_joint_ids"}


def identities(value: Any, mapping: dict[str, str], key="", *, aliases=False) -> Any:
    if isinstance(value, dict):
        return {k: identities(v, mapping, k, aliases=aliases) for k, v in value.items()}
    if isinstance(value, list):
        return [identities(v, mapping, key, aliases=aliases) for v in value]
    if isinstance(value, str) and (key in IDENTITIES or key.endswith("_feature_id")):
        if aliases and value.startswith("@"):
            require(value[1:] in mapping, f"Unknown identity alias: {value}")
            return mapping[value[1:]]
        return mapping.get(value, value)
    return value


def mapped(ledgers, bindings):
    return {bindings.get(k, k): identities(v, bindings) for k, v in ledgers.items()}


def without_revision(ledgers):
    return {key: {**value, "revision": 0} for key, value in ledgers.items()}


class FixtureClient(ModelClient):
    def __init__(self, card: str, response: dict, images: list):
        self.card, self.response, self.images = card, copy.deepcopy(response), images
        self.calls = 0
        self.context: str | None = None

    async def complete_json(self, *args, **kwargs):
        self.calls += 1
        require(self.calls == 1, "Unexpected extra interpretation call")
        actual, expected = kwargs["agent_card"], CARDS[self.card][0]
        # Normal part/face routes append scope instructions to the same card.
        require(actual.name == expected.name and actual.output_schema == expected.output_schema
            and actual.tools == expected.tools, "Wrong interpreter card/schema")
        require(kwargs.get("images", []) == self.images, "Wrong interpreter image bytes")
        self.context = kwargs["user"]
        CARDS[self.card][1].validate_python(self.response)
        return copy.deepcopy(self.response)


def image_payload(fixtures: Path, name: str | None):
    if name is None:
        return []
    if Path(name).name != name or not name.endswith(".png"):
        raise ValueError("Use a local PNG basename")
    data = (fixtures / "images" / name).read_bytes()
    require(len(data) <= 2 * 1024 * 1024 and data.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid or oversized synthetic image")
    return [("image/png", data)]


def load(fixtures: Path = FIXTURES) -> Corpus:
    payload = (fixtures / "corpus.json").read_bytes()
    require(len(payload) <= 8 * 1024 * 1024, "Corpus exceeds the 8 MiB bound")
    freeze = json.loads((fixtures / "freeze.json").read_bytes())
    require(hashlib.sha256(payload).hexdigest() == freeze["sha256"], "Frozen corpus hash mismatch")
    for name, digest in freeze["images"].items():
        images = image_payload(fixtures, name)
        require(hashlib.sha256(images[0][1]).hexdigest() == digest, "Frozen image hash mismatch")
    corpus = Corpus.model_validate_json(payload)
    for case in corpus.cases:
        # Preflight uses authored IDs only, never a kernel/compiler-generated expectation.
        pool = {**case.seed}
        for oracle in case.oracles.values():
            pool.update(oracle.ledgers)
        aliases = {k: k for k in pool}
        for ledger in pool.values():
            for item in [*ledger["features"], *(ledger.get("assembly") or {}).get("components", [])]:
                aliases[item["id"]] = item["id"]
        for action in case.actions:
            if isinstance(action, (Prompt, PlanPrompt)):
                image_payload(fixtures, action.image)
                require(action.image is None or action.image in freeze["images"], "Image missing from freeze manifest")
                card = action.card if isinstance(action, Prompt) else multipart_intents.CARD.name
                require(card in CARDS, f"Unknown interpreter {card}")
                CARDS[card][1].validate_python(identities(action.response, aliases, aliases=True))
            if isinstance(action, (Command, Prompt, PlanPrompt)):
                raw = identities(action.request, aliases, aliases=True)
                require(not {"base_revision", "message_id", "plan_id", "reply_to", "images"} & raw.keys(), "Runner owns revisions, tokens and images")
                raw.update(message_id="preflight", base_revision=0)
                model = MultipartPrompt if isinstance(action, PlanPrompt) else COMMANDS[action.route] if isinstance(action, Command) else REQUESTS[action.route]
                model.model_validate(raw)
            elif isinstance(action, PlanRevise):
                MultipartPlan.model_validate(identities(action.plan, aliases, aliases=True))
    return corpus


def check_measurement(actual: dict, expected: Measurement):
    require(actual["valid"], "Invalid exported solid")
    require(actual["solids"] == expected.solids, "Solid count mismatch")
    require(all(abs(a-b) <= expected.bounds_tolerance for a, b in zip(actual["minimum"], expected.minimum)), "Minimum bounds mismatch")
    require(all(abs(a-b) <= expected.bounds_tolerance for a, b in zip(actual["maximum"], expected.maximum)), "Maximum bounds mismatch")
    require(expected.volume[0] - 1e-5 <= actual["volume"] <= expected.volume[1] + 1e-5, "Volume mismatch")
    require(actual["material"] == [p.inside for p in expected.material], "Wall/floor/material mismatch")
    remaining_solids = copy.deepcopy(actual["per_solid"])
    for wanted in expected.per_solid:
        matches = [i for i, solid in enumerate(remaining_solids) if
            wanted.volume[0]-1e-5 <= solid["volume"] <= wanted.volume[1]+1e-5
            and all(abs(a-b) <= wanted.bounds_tolerance for key in ("minimum", "maximum")
                for a, b in zip(solid[key], getattr(wanted, key)))]
        require(len(matches) == 1, "Per-solid placement/volume missing or ambiguous")
        remaining_solids.pop(matches[0])
    require(not expected.per_solid or not remaining_solids, "Unexpected exported solid")
    remaining = copy.deepcopy(actual["cylinders"])
    for wanted in expected.cylinders:
        matches = []
        for i, surface in enumerate(remaining):
            axis = surface["axis"]
            parallel = abs(sum(a*b for a, b in zip(axis, wanted.axis)))
            offset = [a-b for a, b in zip(surface["origin"], wanted.center)]
            axial = sum(a*b for a, b in zip(offset, wanted.axis))
            on_axis = all(abs(a-axial*b) < 1e-5 for a, b in zip(offset, wanted.axis))
            if equal(surface["radius"], wanted.radius) and abs(parallel-1) < 1e-7 and on_axis and (
                surface["inward"] == wanted.inward and equal(surface["minimum"], wanted.minimum) and equal(surface["maximum"], wanted.maximum)):
                matches.append(i)
        require(len(matches) == 1, "Cylindrical surface position/radius/depth missing or ambiguous")
        remaining.pop(matches[0])
    require(not expected.exact_cylinders or not remaining, "Unexpected cylindrical surface")


async def inspect_export(path: Path, oracle: Measurement, *, reopen_args=()):
    points = path.with_suffix(".points.json")
    points.write_text(json.dumps([p.point for p in oracle.material]), encoding="utf-8")
    def run():
        try:
            result = subprocess.run([sys.executable, str(ROOT / "backend/scripts/inspect_3d_acceptance_step.py"),
                str(path), "--points", str(points), *reopen_args], capture_output=True, text=True, timeout=60, check=True)
        except subprocess.CalledProcessError as exc:
            path.with_suffix(".inspection-error.txt").write_text(exc.stderr[-20000:], encoding="utf-8")
            raise
        return json.loads(result.stdout)
    measured = await asyncio.to_thread(run)
    path.with_suffix(".measurements.json").write_text(json.dumps(measured, indent=2), encoding="utf-8")
    check_measurement(measured, oracle)
    return measured


class Lifecycle:
    def __init__(self, case: Scenario, directory: Path, fixtures: Path, observer: Observer):
        self.case, self.directory, self.fixtures, self.observer = case, directory, fixtures, observer
        self.session = Session(primary_ledger_id=case.primary,
            stores={k: LedgerStore(Ledger.model_validate(v)) for k, v in case.seed.items()})
        self.session.logger = QuietLogger()
        self.bindings: dict[str, str] = {}
        self.owner = object()
        self.events: list[dict] = []
        self.client: FixtureClient | None = None
        self.last_accepted: tuple[str, bytes, bytes | None] | None = None

    async def emit(self, event):
        self.events.append(event.model_dump(mode="json"))

    def resolve(self, value: Any) -> Any:
        aliases = {k: k for k in self.case.seed}
        for ledger in self.case.seed.values():
            for item in [*ledger["features"], *(ledger.get("assembly") or {}).get("components", [])]:
                aliases[item["id"]] = item["id"]
        aliases.update({alias: actual for actual, alias in self.bindings.items()})
        return identities(value, aliases, aliases=True)

    async def wait_owned(self):
        run = self.session.multipart_run
        if run and run.task:
            await run.task  # Owner already enforces its deadline; never hold session.lock here.

    async def prompt(self, route: str, raw: dict, client):
        """Invoke existing owners without an external lock around async planning."""
        if route == "plan":
            if self.session.multipart_plan:
                raw = dict(raw, reply_to=self.session.multipart_plan.plan_id)
            multipart_plans.start_planning(self.session, MultipartPrompt.model_validate(raw), self.emit, self.owner, client=client)
            await self.wait_owned()
        else:
            async with self.session.lock:
                handler = {"part": part_commands.prompt_part, "source": design_prompts.handle_design_prompt,
                    "assembly": assembly_prompts.handle_assembly_prompt}[route]
                await handler(self.session, REQUESTS[route].model_validate(raw), self.emit, client=client)

    def check_state(self, ledgers, oracle, before=None):
        actual = documents(ledgers)
        expected = without_revision(oracle.ledgers)
        current = without_revision(mapped(actual, self.bindings))
        if before is not None:
            created = {}
            canonical(current, without_revision(mapped(before, self.bindings)), expected, created)
            self.bindings.update(created)
            current = without_revision(mapped(actual, self.bindings))
        require(equal(current, expected), "Complete design mismatch: " + "; ".join(differences(current, expected)))

    async def export(self, ledgers, oracle, directory, phase, row):
        target = self.resolve({"ledger_id": "@" + oracle.target})["ledger_id"]
        outcome = await build_design(ledgers, target)
        require(outcome.ok and not outcome.stub and bool(outcome.step), f"Real {phase} geometry unavailable: {outcome.detail}")
        assert outcome.step is not None
        path = directory / f"{phase}.step"
        path.write_bytes(outcome.step)
        if outcome.glb:
            (directory / f"{phase}.glb").write_bytes(outcome.glb)
        row["assets"][phase] = path.relative_to(self.directory.parent).as_posix()
        await self.observer.publish(phase, glb=outcome.glb, target=target)
        await inspect_export(path, oracle.geometry)
        return target, outcome.step, outcome.glb

    async def candidate(self, oracle_name, decision, before, directory, row):
        candidate = self.session.preview
        require(candidate is not None, "Expected a geometry preview")
        assert candidate is not None
        oracle = self.case.oracles[oracle_name]
        old_bindings = dict(self.bindings)
        self.check_state(candidate.ledgers, oracle, before["ledgers"])
        require(all(l.revision == self.session.revision + 1 for l in candidate.ledgers.values()), "Wrong candidate revision")
        (directory / "candidate.json").write_text(json.dumps(documents(candidate.ledgers), indent=2), encoding="utf-8")
        view = await self.export(candidate.ledgers, oracle, directory, "candidate", row)
        await decide_preview(self.session, PreviewDecision(message_id="acceptance-decision", base_revision=self.session.revision,
            preview_id=candidate.id, action=decision), self.emit)
        require(self.session.preview is None, "Decision did not consume preview")
        if decision == "cancel":
            require(state(self.session) == before, "Cancel changed accepted state/history/artifacts")
            self.bindings = old_bindings
            await self.observer.publish("cancel", accepted=self.observer.current.before if self.observer.current else None,
                detail="Cancelled: the previous accepted design is retained")
        else:
            self.check_state(self.session.snapshot(), oracle)
            require(self.session.snapshot() == candidate.ledgers, "Apply differs from reviewed candidate")
            # Apply adopts the exact inspected candidate; copy its bytes, not a second build.
            target, step, glb = view
            (directory / "accepted.step").write_bytes(step)
            if glb:
                (directory / "accepted.glb").write_bytes(glb)
            row["assets"]["accepted"] = (directory / "accepted.step").relative_to(self.directory.parent).as_posix()
            await self.observer.publish("apply", target=target,
                accepted=self.observer.current.proposal if self.observer.current else None,
                detail="Applied: accepted state equals the independently inspected candidate")
            self.last_accepted = view

    async def action(self, action, index, row):
        session = self.session
        directory = self.directory / str(index)
        directory.mkdir()
        before = state(session)
        self.events, self.client = [], None
        row["assets"] = {"events": (directory / "events.json").relative_to(self.directory.parent).as_posix()}
        (directory / "before.json").write_text(json.dumps(before["ledgers"], indent=2), encoding="utf-8")
        self.observer.current = None
        if self.last_accepted:
            _, step, glb = self.last_accepted
            (directory / "before.step").write_bytes(step)
            if glb:
                (directory / "before.glb").write_bytes(glb)
            row["assets"]["before"] = (directory / "before.step").relative_to(self.directory.parent).as_posix()
        await self.observer.publish("before", step=f"{self.case.id}/{self.case.variant}/{index}",
            prompt=getattr(action, "request", {}).get("prompt", ""), target=self.case.primary,
            glb=self.last_accepted[2] if self.last_accepted else None,
            detail="Accepted state captured before this action.")
        try:
            if isinstance(action, (Command, Prompt, PlanPrompt)):
                raw = dict(self.resolve(action.request), message_id=f"acceptance-{index}", base_revision=session.revision)
                error = None
                if isinstance(action, (Prompt, PlanPrompt)):
                    images = image_payload(self.fixtures, action.image)
                    if images:
                        raw["images"] = [dict(media_type=media, data=base64.b64encode(data).decode()) for media, data in images]
                        (directory / "input.png").write_bytes(images[0][1])
                        row["assets"]["input drawing"] = (directory / "input.png").relative_to(self.directory.parent).as_posix()
                    self.client = FixtureClient(action.card if isinstance(action, Prompt) else multipart_intents.CARD.name,
                        self.resolve(action.response), images)
                try:
                    if isinstance(action, (Prompt, PlanPrompt)):
                        await self.prompt("plan" if isinstance(action, PlanPrompt) else action.route, raw, self.client)
                    else:
                        async with session.lock:
                            handler = {"source": handle_design_command, "parameter": preview_parameter,
                                "assembly": assembly_commands.handle_assembly_command}[action.route]
                            await handler(session, COMMANDS[action.route].model_validate(raw), self.emit)
                except CadenzaError as exc:
                    error = exc
                require(state(session) == before, "Accepted state changed before Apply")
                if self.client:
                    require(self.client.calls == 1, "Expected exactly one offline interpretation")
                if isinstance(action, PlanPrompt):
                    require(error is None and session.multipart_plan is not None, f"Planning failed: {error or self.events}")
                    assert session.multipart_plan is not None
                    response = json.loads(session.multipart_plan.response_json)
                    require(response["result"]["kind"] == action.outcome, "Wrong planning outcome")
                    require(session.preview is None, "Planning produced geometry without Generate")
                    row["plan"] = response
                    await self.observer.publish(action.outcome, target=session.primary_ledger_id,
                        detail=response["result"].get("summary") or response["result"].get("question") or response["result"].get("reason", ""))
                else:
                    messages = [e for e in self.events if e["type"] == "agent.message"]
                    observed = ("rejection" if error else "proposal" if session.preview else
                        "clarification" if messages and messages[-1].get("needs_clarification") else "unsupported" if messages else "missing")
                    require(observed == action.outcome, f"Expected {action.outcome}, observed {observed}: {error}")
                    if error:
                        require(error.code.value == action.rejection_code, f"Wrong rejection: {error.code.value}: {error.message}")
                        if action.rejection_contains:
                            require(action.rejection_contains in error.message, f"Wrong rejection reason: {error.message}")
                        row["rejection"] = dict(code=error.code.value, message=error.message)
                    if action.oracle:
                        await self.candidate(action.oracle, action.decision, before, directory, row)
                    else:
                        require(session.preview is None, "Nonproposal left a preview")
            elif isinstance(action, (PlanRevise, PlanDecision)):
                pending = session.multipart_plan
                require(pending is not None, "No owned plan")
                assert pending is not None
                raw = dict(message_id=f"acceptance-{index}", primary_ledger_id=session.primary_ledger_id,
                    base_revision=session.revision, plan_id=pending.plan_id)
                if isinstance(action, PlanRevise):
                    await multipart_plans.revise(session, MultipartPlanRevise.model_validate(dict(raw, plan=self.resolve(action.plan))), self.emit, self.owner)
                    assert session.multipart_plan is not None
                    require(session.multipart_plan.plan_id != pending.plan_id, "Revision reused an executable token")
                    row["plan"] = json.loads(session.multipart_plan.response_json)
                    await self.observer.publish("plan revised", detail="Numerical changes validated; executable plan token replaced")
                else:
                    await self.observer.publish("generating" if action.decision == "generate" else "discarding")
                    await multipart_plans.decide(session, MultipartPlanDecision.model_validate(dict(raw, action=action.decision)), self.emit, self.owner)
                    await self.wait_owned()
                    if action.decision == "discard":
                        await self.observer.publish("discarded", detail="Reviewed plan discarded; accepted design retained")
                require(state(session) == before, "Plan action mutated accepted state before Apply")
                if isinstance(action, PlanDecision) and action.oracle:
                    await self.candidate(action.oracle, action.preview_decision, before, directory, row)
            elif isinstance(action, History):
                async with session.lock:
                    undo_index = None
                    if action.kind == "undo":
                        staged = session.stage_undo()
                        require(staged is not None, "Nothing to undo")
                        assert staged is not None
                        ledgers, undo_index = staged
                    else:
                        ledgers = session.stage_redo()
                    require(ledgers is not None, "Nothing to redo")
                    assert ledgers is not None
                    outcome = await build_design(ledgers, session.primary_ledger_id)
                    require(outcome.ok, "History build failed")
                    await accept_design(session, ledgers, outcome, "acceptance-history", self.emit,
                        undo_index=undo_index, redo=action.kind == "redo")
                oracle = self.case.oracles[action.oracle]
                self.check_state(session.snapshot(), oracle)
                self.last_accepted = await self.export(session.snapshot(), oracle, directory, action.kind, row)
            elif isinstance(action, SaveReopen):
                oracle = self.case.oracles[action.oracle]
                self.check_state(session.snapshot(), oracle)
                doc = ProjectDocument(document_version=document_version([session.snapshot(), *session.history, *session.redo]),
                    name=f"Acceptance {self.case.id}", primary_ledger_id=session.primary_ledger_id,
                    ledgers=session.snapshot(), history=session.history, redo=session.redo)
                database = directory / "project.sqlite3"
                project, _ = ProjectRepository(database).save(doc, None, 0)
                target = self.resolve({"ledger_id": "@" + oracle.target})["ledger_id"]
                path = directory / "reopened.step"
                measured = await inspect_export(path, oracle.geometry, reopen_args=("--database", str(database),
                    "--project", project, "--target", target))
                require(equal(measured["restored"]["document"], doc.model_dump(mode="json")), "Fresh-process save/reopen lost state/history")
                row["assets"]["reopened"] = path.relative_to(self.directory.parent).as_posix()
                require(state(session) == before, "Save/reopen mutated the editing session")
        finally:
            (directory / "events.json").write_text(json.dumps(self.events, indent=2), encoding="utf-8")
            if self.client:
                (directory / "interpretation.json").write_text(json.dumps(dict(card=self.client.card, calls=self.client.calls,
                    context=self.client.context, response=self.client.response), indent=2), encoding="utf-8")


async def evaluate(output: Path, *, fixtures: Path = FIXTURES, case_ids=(), split="all", repeats=1):
    if repeats not in (1, 2, 3):
        raise ValueError("Use one to three separately reported repeats")
    corpus = load(fixtures)
    require(set(case_ids) <= {c.id for c in corpus.cases}, "Unknown case ID")
    selected = [c for c in corpus.cases if (not case_ids or c.id in case_ids) and (split == "all" or c.split == split)]
    require(bool(selected), "No scenarios selected")
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    observer = Observer(output)
    inputs = [p for p in fixtures.rglob("*") if p.is_file()]
    sources = [p for directory in ("backend/cadenza_backend", "backend/scripts", "shared/cadenza_contracts", "geometry")
        for p in (ROOT / directory).rglob("*.py") if "__pycache__" not in p.parts]
    result: dict[str, Any] = dict(version=1, mode="offline", status="running", human_review="pending", live_accuracy="unmeasured",
        browser_rehearsal="pending", second_environment="pending", paid_calls=0,
        commit=subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip(),
        environment=dict(python=sys.version, platform=platform.platform(), processor=platform.processor(),
            dependencies={name: version(name) for name in ("pydantic", "build123d", "fastapi")}),
        hashes={p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*inputs, *sources]}, cases=[])
    write_report(output, result)
    context = ExitStack()
    diagnostic_store = diagnostics.DiagnosticStore(output / "diagnostics")
    context.enter_context(patch.object(diagnostics, "store", return_value=diagnostic_store))
    try:
        for repeat in range(1, repeats + 1):
            for case in selected:
                directory = output / f"{case.id}-{case.variant}-{repeat}"
                directory.mkdir()
                lifecycle = Lifecycle(case, directory, fixtures, observer)
                item: dict[str, Any] = dict(id=case.id, variant=case.variant, split=case.split, repeat=repeat, status="running", actions=[])
                result["cases"].append(item)
                for index, action in enumerate(case.actions, 1):
                    row: dict[str, Any] = dict(index=index, input=action.model_dump(mode="json"), status="running")
                    item["actions"].append(row)
                    write_report(output, result)
                    started = monotonic()
                    try:
                        with diagnostics.request_trace(lifecycle.session, dict(type="acceptance.action", message_id=f"acceptance-{index}")) as trace:
                            assert trace is not None
                            row["diagnostic"] = dict(session_id=trace.session_id, request_id=trace.id)
                            await lifecycle.action(action, index, row)
                        row["status"] = "passed"
                    except Exception as exc:
                        row.update(status="failed", error=f"{type(exc).__name__}: {exc}")
                        item["status"] = "failed"
                    except BaseException as exc:
                        row.update(status="interrupted", error=type(exc).__name__)
                        item["status"] = "interrupted"
                        raise
                    finally:
                        row["elapsed_ms"] = round((monotonic() - started) * 1000, 2)
                        write_report(output, result)
                    if item["status"] == "failed":
                        break
                if item["status"] == "running":
                    item["status"] = "passed"
        result["status"] = "passed" if all(c["status"] == "passed" for c in result["cases"]) else "failed"
    except BaseException:
        result["status"] = "interrupted"
        raise
    finally:
        runner.close()
        context.close()
        await observer.finish("completed" if result["status"] == "passed" else result["status"])
        result["observer_error"] = observer.manifest.observer_error
        result["diagnostics_dropped"] = diagnostic_store.dropped
        if (observer.failed or diagnostic_store.dropped) and result["status"] == "passed":
            result["status"] = "evidence_incomplete"
        write_report(output, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--split", choices=("all", "development", "holdout"), default="all")
    parser.add_argument("--repeats", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    result = asyncio.run(evaluate(args.output, case_ids=args.case, split=args.split, repeats=args.repeats))
    print(json.dumps(dict(status=result["status"], report=str(args.output / "report.html"))))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
