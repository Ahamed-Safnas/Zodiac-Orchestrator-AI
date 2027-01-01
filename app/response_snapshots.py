"""Store complete internal responses alongside the existing audit records."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.orchestrator import OrchestrationResponse


def initialize_snapshots(database: Path) -> None:
    with closing(sqlite3.connect(database, timeout=10)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS audit_response_snapshot (
                request_id TEXT PRIMARY KEY REFERENCES audit_request(request_id),
                response_json TEXT NOT NULL
            )
        """)


def save_snapshot(database: Path, response: "OrchestrationResponse") -> None:
    with closing(sqlite3.connect(database, timeout=10)) as connection, connection:
        connection.execute(
            "INSERT INTO audit_response_snapshot (request_id, response_json) VALUES (?, ?)",
            (response.request_id, response.model_dump_json()),
        )
