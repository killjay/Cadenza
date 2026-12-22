"""Durable, single-owner evaluation reservations. This is not an account spending cap."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from pydantic import Field

from cadenza_backend.evaluation.design_evaluation import Strict
from cadenza_backend.evaluation.evaluation_budget import EvaluationLimit


class Approval(Strict):
    study_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    provider: str = "anthropic"
    model: str = "claude-sonnet-5-5"
    cap_usd: Decimal = Field(gt=0, le=3)
    max_attempts: int = Field(ge=1, le=21)
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    price_date: str = "2026-11-14"
    rates: tuple[str, str, str, str] = ("2", "10", "2.5", ".1")


class Study:
    def __init__(self, path: Path):
        self.path = path.resolve()

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def create(self, approval: Approval):
        if (approval.provider, approval.model, approval.price_date, approval.rates) != (
                "anthropic", "claude-sonnet-5-5", "2026-11-14", ("2", "10", "2.5", ".1")):
            raise EvaluationLimit("Unreviewed evaluation provider/model/rates")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS study (singleton INTEGER PRIMARY KEY CHECK(singleton=1), approval TEXT NOT NULL, owner TEXT, stopped TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, attempts INTEGER NOT NULL, allowance TEXT NOT NULL, status TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS attempts (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, request_hash TEXT NOT NULL, reservation TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, run_id TEXT, kind TEXT NOT NULL, evidence TEXT NOT NULL)")
            value = approval.model_dump_json()
            existing = db.execute("SELECT approval FROM study").fetchone()
            if existing and existing[0] != value:
                raise EvaluationLimit("Study approval is immutable; allowance or inputs changed")
            db.execute("INSERT OR IGNORE INTO study(singleton,approval) VALUES(1,?)", (value,))

    def start(self, approval: Approval, *, attempts: int, allowance: Decimal) -> str:
        if type(attempts) is not int or not 1 <= attempts <= approval.max_attempts or not allowance.is_finite() or not 0 < allowance <= approval.cap_usd:
            raise EvaluationLimit("Invalid batch allowance")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM study").fetchone()
            if row is None or row['approval'] != approval.model_dump_json():
                raise EvaluationLimit("Study approval mismatch")
            if row['owner'] or row['stopped']:
                raise EvaluationLimit("Study has an active/unfinished owner or requires explicit recovery")
            rows = db.execute("SELECT reservation FROM attempts").fetchall()
            if len(rows) + attempts > approval.max_attempts or sum((Decimal(r[0]) for r in rows), Decimal(0)) >= approval.cap_usd:
                raise EvaluationLimit("Remaining study allowance cannot admit this batch")
            owner = uuid4().hex
            db.execute("INSERT INTO runs VALUES(?,?,?,?)", (owner, attempts, str(allowance), 'active'))
            db.execute("UPDATE study SET owner=?", (owner,))
            return owner

    @staticmethod
    def owned(db, owner):
        row = db.execute("SELECT * FROM study").fetchone()
        if row is None or row['owner'] != owner or row['stopped']:
            raise EvaluationLimit("Not the active study owner")
        return Approval.model_validate_json(row['approval'])

    def reserve(self, owner: str, amount: Decimal, request_hash: str) -> int:
        if not amount.is_finite() or amount <= 0 or len(request_hash) != 64:
            raise EvaluationLimit("Invalid request reservation")
        with self.transaction() as db:
            approval = self.owned(db, owner)
            rows = db.execute("SELECT run_id,reservation FROM attempts").fetchall()
            batch = db.execute("SELECT * FROM runs WHERE id=?", (owner,)).fetchone()
            own = [r for r in rows if r['run_id'] == owner]
            total = sum((Decimal(r['reservation']) for r in rows), Decimal(0))
            current = sum((Decimal(r['reservation']) for r in own), Decimal(0))
            if len(rows) >= approval.max_attempts or len(own) >= batch['attempts'] or total + amount > approval.cap_usd or current + amount > Decimal(batch['allowance']):
                raise EvaluationLimit("Durable study/batch reservation exhausted")
            cursor = db.execute("INSERT INTO attempts(run_id,request_hash,reservation,status) VALUES(?,?,?,?)", (owner, request_hash, str(amount), 'prepared'))
            assert cursor.lastrowid is not None
            return cursor.lastrowid

    def admit(self, owner: str, attempt: int):
        with self.transaction() as db:
            self.owned(db, owner)
            changed = db.execute("UPDATE attempts SET status='admitted' WHERE id=? AND run_id=? AND status='prepared'", (attempt, owner)).rowcount
            if changed != 1:
                raise EvaluationLimit("Attempt already dispatched or not reserved")

    def observe(self, owner: str, attempt: int, evidence: dict):
        with self.transaction() as db:
            self.owned(db, owner)
            row = db.execute("SELECT * FROM attempts WHERE id=? AND run_id=? AND status='admitted'", (attempt, owner)).fetchone()
            if row is None:
                raise EvaluationLimit("Unexpected attempt observation")
            estimated = evidence.get('estimated_cost_usd')
            good = evidence.get('outcome') == 'response' and estimated is not None
            if good:
                assert estimated is not None
                amount = Decimal(estimated)
                good = amount.is_finite() and 0 <= amount <= Decimal(row['reservation'])
            status = 'response' if good else 'uncertain'
            db.execute("UPDATE attempts SET status=?,evidence=? WHERE id=?", (status, json.dumps(evidence, allow_nan=False), attempt))
            if not good:
                db.execute("UPDATE study SET stopped='provider failure, unknown usage or exceeded reservation'")
        if not good:
            raise EvaluationLimit("Unknown/failed billing outcome; reservation retained and study stopped")

    def event(self, owner: str, kind: str, evidence: dict):
        with self.transaction() as db:
            self.owned(db, owner)
            db.execute("INSERT INTO events(run_id,kind,evidence) VALUES(?,?,?)", (owner, kind, json.dumps(evidence, allow_nan=False)))

    def finish(self, owner: str, *, stop_reason: str | None = None):
        with self.transaction() as db:
            row = db.execute("SELECT owner,stopped FROM study").fetchone()
            if row is None or row['owner'] != owner:
                raise EvaluationLimit("Cannot finish another run")
            unresolved = db.execute("SELECT id FROM attempts WHERE run_id=? AND status IN ('prepared','admitted')", (owner,)).fetchall()
            reason = stop_reason or row['stopped'] or ('unfinished reservation' if unresolved else None)
            db.execute("UPDATE attempts SET status='uncertain' WHERE run_id=? AND status IN ('prepared','admitted')", (owner,))
            db.execute("UPDATE runs SET status=? WHERE id=?", ('stopped' if reason else 'complete', owner))
            db.execute("UPDATE study SET owner=NULL,stopped=?", (reason,))

    def recover(self, *, previous_owner_stopped: bool, note: str):
        if previous_owner_stopped is not True or not note.strip():
            raise EvaluationLimit("Explicit stopped-owner confirmation and review note required")
        with self.transaction() as db:
            db.execute("UPDATE attempts SET status='uncertain' WHERE status IN ('prepared','admitted')")
            db.execute("UPDATE runs SET status='recovered' WHERE status='active'")
            db.execute("INSERT INTO events(kind,evidence) VALUES('recovery',?)", (json.dumps(dict(note=note)),))
            db.execute("UPDATE study SET owner=NULL,stopped=NULL")

    def summary(self) -> dict:
        with self.transaction() as db:
            row = db.execute("SELECT * FROM study").fetchone()
            if row is None:
                raise EvaluationLimit("Study not initialized")
            attempts = [dict(r) for r in db.execute("SELECT * FROM attempts ORDER BY id")]
            events = [dict(r) for r in db.execute("SELECT * FROM events ORDER BY id")]
            return dict(approval=json.loads(row['approval']), owner=row['owner'], stop_reason=row['stopped'],
                attempts=attempts, events=events, reserved_usd=str(sum((Decimal(r['reservation']) for r in attempts), Decimal(0))),
                provider_cap=False)
