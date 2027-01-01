"""Persistent SQLite request and agent-attempt audit storage."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import Field

from app.agent_client import AgentAttempt
from app.models.contracts import AskRequest, ContractModel, OrchestrationStatus

if TYPE_CHECKING:
    from app.orchestrator import OrchestrationResponse


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AuditAgentCall(ContractModel):
    agent_id: str
    action: str
    response_status: str | None
    error: str | None
    duration_seconds: float
    attempts: list[AgentAttempt] = Field(default_factory=list)


class AuditRecord(ContractModel):
    request_id: str
    audit_ref: str
    original_request: dict[str, Any]
    resolved_vessel_visit_id: str | None
    intent: str | None
    agents_called: list[str]
    calls: list[AuditAgentCall]
    conflicts: list[str]
    issues: list[str]
    missing_evidence: list[str]
    status: OrchestrationStatus | None
    started_at: str
    finished_at: str | None


class AuditLogger:
    def __init__(self, database: Path):
        self.database = database

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS audit_request (
                    request_id TEXT PRIMARY KEY,
                    audit_ref TEXT NOT NULL UNIQUE,
                    original_request TEXT NOT NULL,
                    resolved_vessel_visit_id TEXT,
                    intent TEXT,
                    agents_called TEXT NOT NULL DEFAULT '[]',
                    conflicts TEXT NOT NULL DEFAULT '[]',
                    issues TEXT NOT NULL DEFAULT '[]',
                    missing_evidence TEXT NOT NULL DEFAULT '[]',
                    status TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS audit_call (
                    request_id TEXT NOT NULL REFERENCES audit_request(request_id),
                    call_index INTEGER NOT NULL,
                    agent_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    response_status TEXT,
                    error TEXT,
                    duration_seconds REAL NOT NULL,
                    PRIMARY KEY (request_id, call_index)
                );
                CREATE TABLE IF NOT EXISTS audit_attempt (
                    request_id TEXT NOT NULL,
                    call_index INTEGER NOT NULL,
                    attempt INTEGER NOT NULL,
                    retry INTEGER NOT NULL,
                    duration_seconds REAL NOT NULL,
                    timed_out INTEGER NOT NULL,
                    http_status INTEGER,
                    error TEXT,
                    PRIMARY KEY (request_id, call_index, attempt),
                    FOREIGN KEY (request_id, call_index) REFERENCES audit_call(request_id, call_index)
                );
            """)

    def begin(self, request_id: str, request: AskRequest) -> str:
        audit_ref = f"AUD-{uuid4().hex}"
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO audit_request (request_id, audit_ref, original_request, started_at) VALUES (?, ?, ?, ?)",
                (request_id, audit_ref, request.model_dump_json(exclude_unset=True), utc_now()),
            )
        return audit_ref

    def finish(self, response: "OrchestrationResponse") -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """UPDATE audit_request SET resolved_vessel_visit_id=?, intent=?, agents_called=?,
                   conflicts=?, issues=?, missing_evidence=?, status=?, finished_at=? WHERE request_id=?""",
                (response.vessel_visit_id, response.intent, json.dumps(response.agents_called),
                 json.dumps(response.conflicts), json.dumps(response.issues), json.dumps(response.missing_evidence),
                 response.status, utc_now(), response.request_id),
            )
            for index, call in enumerate(response.agent_results):
                connection.execute(
                    "INSERT INTO audit_call VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (response.request_id, index, call.agent_id, call.action,
                     call.response.status if call.response else None, call.error,
                     sum(attempt.duration_seconds for attempt in call.attempts)),
                )
                for attempt in call.attempts:
                    connection.execute(
                        "INSERT INTO audit_attempt VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (response.request_id, index, attempt.attempt, attempt.retry, attempt.duration_seconds,
                         attempt.timed_out, attempt.http_status, attempt.error),
                    )

    def get(self, request_id: str) -> AuditRecord | None:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT * FROM audit_request WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                return None
            calls = []
            for call in connection.execute(
                "SELECT * FROM audit_call WHERE request_id=? ORDER BY call_index", (request_id,),
            ):
                attempts = [
                    AgentAttempt(
                        attempt=a["attempt"], retry=bool(a["retry"]), duration_seconds=a["duration_seconds"],
                        timed_out=bool(a["timed_out"]), http_status=a["http_status"], error=a["error"],
                    )
                    for a in connection.execute(
                        "SELECT * FROM audit_attempt WHERE request_id=? AND call_index=? ORDER BY attempt",
                        (request_id, call["call_index"]),
                    )
                ]
                calls.append(AuditAgentCall(
                    agent_id=call["agent_id"], action=call["action"], response_status=call["response_status"],
                    error=call["error"], duration_seconds=call["duration_seconds"], attempts=attempts,
                ))
            return AuditRecord(
                request_id=row["request_id"], audit_ref=row["audit_ref"],
                original_request=json.loads(row["original_request"]),
                resolved_vessel_visit_id=row["resolved_vessel_visit_id"], intent=row["intent"],
                agents_called=json.loads(row["agents_called"]), calls=calls,
                conflicts=json.loads(row["conflicts"]), issues=json.loads(row["issues"]),
                missing_evidence=json.loads(row["missing_evidence"]), status=row["status"],
                started_at=row["started_at"], finished_at=row["finished_at"],
            )
