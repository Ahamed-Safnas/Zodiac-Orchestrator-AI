import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from app.main import create_app
from data.prepare_data import prepare_data

ROOT = Path(__file__).resolve().parents[1]


def test_audit_database_must_be_separate(tmp_path):
    database = tmp_path / "synthetic.db"
    for audit_path in (database, tmp_path / "orchestrator_test.db", ROOT / "data" / "orchestrator_test.db"):
        with pytest.raises(ValueError, match="separate"):
            create_app(database, ROOT / "config" / "agents.toml", ROOT / "config" / "intents.toml",
                       audit_path=audit_path)


def test_audit_survives_app_recreation_and_records_retries(tmp_path):
    database = tmp_path / "synthetic.db"
    audit = tmp_path / "volume" / "audit.db"
    prepare_data(ROOT / "data" / "orchestrator_test.db", database)
    attempts = 0

    async def transport(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("simulated timeout", request=request)
        payload = json.loads(await request.aread())
        return httpx.Response(200, json={
            "request_id": payload["request_id"], "agent_id": payload["agent_id"],
            "agent_version": "test", "status": "success",
            "data": {
                "vessel_visit_id": "VV-A-001", "plan_version": "V1",
                "planned_window": {"start": "2030-01-05T06:00", "end": "2030-01-06T22:00"},
                "planned_moves": 1200, "planned_hours": 40, "planned_productivity_mph": 30,
            },
            "evidence": [{"source": "SYNTHETIC_PLAN", "ref": "PLAN-A-V1"}],
        })

    def application(transport=None):
        return create_app(database, ROOT / "config" / "agents.toml", ROOT / "config" / "intents.toml",
                          transport=transport, audit_path=audit)

    async def run():
        app = application(httpx.MockTransport(transport))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
                response = (await http.post("/orchestrator/ask", json={
                    "question": "What was planned for VESSEL-A?",
                })).json()
                assert response["status"] == "completed"
                assert response["audit_ref"].startswith("AUD-")
                request_id = response["request_id"]
        recreated = application()
        async with recreated.router.lifespan_context(recreated):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=recreated), base_url="http://api") as http:
                record = (await http.get(f"/audit/{request_id}")).json()
                assert (await http.get("/audit/unknown")).status_code == 404
                assert record["audit_ref"] == response["audit_ref"]
                assert record["original_request"] == {"question": "What was planned for VESSEL-A?"}
                assert record["resolved_vessel_visit_id"] == "VV-A-001"
                assert record["intent"] == "planning"
                assert record["agents_called"] == ["vessel_planner"]
                assert record["status"] == "completed"
                assert record["finished_at"]
                call = record["calls"][0]
                assert len(call["attempts"]) == 2
                assert call["attempts"][0]["timed_out"]
                assert call["attempts"][1]["retry"]
                assert call["duration_seconds"] >= 0
                with closing(sqlite3.connect(audit)) as connection:
                    row = connection.execute(
                        "SELECT response_json FROM audit_response_snapshot WHERE request_id=?", (request_id,),
                    ).fetchone()
                internal = json.loads(row[0])
                assert internal["request_id"] == request_id
                assert internal["audit_ref"] == response["audit_ref"]
                assert internal["agent_results"][0]["response"]["evidence"][0]["ref"] == "PLAN-A-V1"
                assert "plan_version_check" in internal and "issues" in internal
                assert "agent_results" not in response
    asyncio.run(run())


def test_clarification_is_audited(tmp_path):
    database = tmp_path / "synthetic.db"
    prepare_data(ROOT / "data" / "orchestrator_test.db", database)
    app = create_app(database, ROOT / "config" / "agents.toml", ROOT / "config" / "intents.toml")

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
                result = (await http.post("/orchestrator/ask", json={"question": "Weather tomorrow?"})).json()
                record = (await http.get(f"/audit/{result['request_id']}")).json()
                assert record["status"] == "clarification_needed"
                assert record["agents_called"] == []
                assert record["calls"] == []
    asyncio.run(run())


def test_conflict_and_timeout_are_persisted(tmp_path):
    database = tmp_path / "synthetic.db"
    prepare_data(ROOT / "data" / "orchestrator_test.db", database)

    async def transport(request):
        payload = json.loads(await request.aread())
        if payload["agent_id"] == "dispatcher":
            raise httpx.ReadTimeout("simulated timeout", request=request)
        return httpx.Response(200, json={
            "request_id": payload["request_id"], "agent_id": payload["agent_id"],
            "agent_version": "test", "status": "success",
            "data": {"vessel_visit_id": "VV-B-002", "plan_version": "V1", "planned_window": {}},
        })

    app = create_app(database, ROOT / "config" / "agents.toml", ROOT / "config" / "intents.toml",
                     transport=httpx.MockTransport(transport))

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
                result = (await http.post("/orchestrator/ask", json={
                    "question": "Why was VESSEL-A productivity below plan?",
                })).json()
                record = (await http.get(f"/audit/{result['request_id']}")).json()
                assert record["status"] == "conflict"
                assert record["conflicts"] and record["issues"]
                assert all(a["timed_out"] for a in record["calls"][1]["attempts"])
                assert len(record["calls"][1]["attempts"]) == 2
    asyncio.run(run())
