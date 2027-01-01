import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from agents.service import create_agent_app
from app.main import create_app
from data.prepare_data import prepare_data

ROOT = Path(__file__).resolve().parents[1]


def snapshot(database, request_id):
    with closing(sqlite3.connect(database.parent / "audit.db")) as connection:
        row = connection.execute(
            "SELECT response_json FROM audit_response_snapshot WHERE request_id=?", (request_id,),
        ).fetchone()
    return json.loads(row[0])


@pytest.fixture
def database(tmp_path):
    db = tmp_path / "synthetic.db"
    prepare_data(ROOT / "data" / "orchestrator_test.db", db)
    return db


class LocalAgents(httpx.AsyncBaseTransport):
    def __init__(self, database, require_parallel=False):
        self.apps = {
            "vessel-planner": create_agent_app("planner", database),
            "dispatcher": create_agent_app("dispatcher", database),
            "yard": create_agent_app("yard", database),
        }
        self.calls = []
        self.require_parallel = require_parallel
        self.started = asyncio.Event()

    async def handle_async_request(self, request):
        payload = json.loads(await request.aread())
        self.calls.append(payload)
        if self.require_parallel:
            if len(self.calls) == 2:
                self.started.set()
            await asyncio.wait_for(self.started.wait(), timeout=1)
        transport = httpx.ASGITransport(app=self.apps[request.url.host])
        return await transport.handle_async_request(request)


async def ask(database, payloads, *, parallel=False, registry_path=None, evidence_path=None):
    transport = LocalAgents(database, require_parallel=parallel)
    app = create_app(database, registry_path or ROOT / "config" / "agents.toml",
                     ROOT / "config" / "intents.toml", transport, evidence_path)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as http:
            responses = []
            for payload in payloads:
                response = await http.post("/orchestrator/ask", json=payload)
                assert response.status_code == 200
                responses.append(response.json())
    return responses, transport.calls


def test_planning_execution_and_combined_routing(database):
    responses, calls = asyncio.run(ask(database, [
        {"question": "What was planned for VESSEL-A?"},
        {"question": "What delays happened on VESSEL-A?"},
        {"question": "Why was VESSEL-A productivity below plan?"},
    ]))
    assert [r["status"] for r in responses] == ["completed"] * 3
    assert [r["agents_called"] for r in responses] == [
        ["vessel_planner"], ["dispatcher"], ["vessel_planner", "dispatcher"],
    ]
    assert len(calls) == 4
    assert all(c["context"]["vessel_visit_id"] == "VV-A-001" for c in calls)
    assert responses[0]["confidence_note"] is None
    assert responses[0]["recommendation"] is None
    assert responses[0]["possible_causes"] == []
    assert "Plan V1" in responses[0]["summary"]
    assert "1200 moves" in responses[0]["summary"]
    assert "1200 actual moves" in responses[1]["summary"]
    assert snapshot(database, responses[2]["request_id"])["agent_results"][0]["response"]["evidence"][0]["ref"] == "PLAN-A-V1"


def test_combined_calls_are_parallel_and_always_latest(database):
    responses, calls = asyncio.run(ask(database, [{
        "question": "Compare planned and actual productivity for VESSEL-C",
        "plan_version": "V1",
    }], parallel=True))
    assert responses[0]["status"] == "completed"
    planner = next(c for c in calls if c["agent_id"] == "vessel_planner")
    assert planner["context"]["plan_version"] == "latest"
    assert snapshot(database, responses[0]["request_id"])["agent_results"][0]["response"]["data"]["plan_version"] == "V2"


def test_historical_planning_and_missing_version(database):
    responses, calls = asyncio.run(ask(database, [
        {"question": "What was planned for VESSEL-C originally?", "plan_version": "original"},
        {"question": "What was planned in V2 for VESSEL-C?"},
        {"question": "What was planned for VESSEL-C?", "plan_version": "V9"},
        {"question": "What was originally planned for VESSEL-C?"},
    ]))
    assert [c["context"]["plan_version"] for c in calls] == ["original", "V2", "V9", "original"]
    assert snapshot(database, responses[0]["request_id"])["agent_results"][0]["response"]["data"]["plan_version"] == "V1"
    assert snapshot(database, responses[1]["request_id"])["agent_results"][0]["response"]["data"]["plan_version"] == "V2"
    assert responses[2]["status"] == "insufficient_evidence"
    assert snapshot(database, responses[3]["request_id"])["agent_results"][0]["response"]["data"]["plan_version"] == "V1"


def test_clarification_prevents_calls(database):
    responses, calls = asyncio.run(ask(database, [
        {"question": "What is the weather tomorrow?", "vessel_visit_id": "VV-A-001"},
        {"question": "What was planned for VESSEL-Z?"},
        {"question": "What was planned?"},
        {"question": "What was planned?", "vessel_name": "unknown"},
    ]))
    assert all(r["status"] == "clarification_needed" for r in responses)
    assert calls == []


def test_ambiguous_names_and_explicit_id_priority(database):
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("UPDATE vessel_visit SET vessel_name='VESSEL-A' WHERE vessel_visit_id='VV-B-002'")
    responses, calls = asyncio.run(ask(database, [
        {"question": "What was planned for VESSEL-A?"},
        {"question": "What was planned for VESSEL-A?", "vessel_visit_id": "VV-A-001"},
    ]))
    assert responses[0]["status"] == "clarification_needed"
    assert [v["vessel_visit_id"] for v in snapshot(database, responses[0]["request_id"])["candidates"]] == [
        "VV-A-001", "VV-B-002",
    ]
    assert "candidates" not in responses[0]
    assert responses[1]["status"] == "completed"
    assert len(calls) == 1


def test_explicit_unknown_id_does_not_fall_back(database):
    responses, calls = asyncio.run(ask(database, [
        {"question": "What was planned for VESSEL-A?", "vessel_name": "VESSEL-A",
         "vessel_visit_id": "VV-UNKNOWN"},
        {"question": "What was planned for VESSEL-A?", "vessel_visit_id": "  "},
        {"question": "What was planned for VESSEL-B?", "vessel_visit_id": " VV-A-001 "},
    ]))
    assert responses[0]["status"] == "clarification_needed"
    assert responses[0]["summary"] == "Unknown vessel_visit_id: VV-UNKNOWN"
    assert responses[1]["status"] == "clarification_needed"
    assert responses[1]["summary"] == "Unknown vessel_visit_id: "
    assert len(calls) == 1
    assert calls[0]["context"]["vessel_visit_id"] == "VV-A-001"


def test_missing_plan_preserves_execution(database):
    responses, _ = asyncio.run(ask(database, [
        {"question": "Why was VESSEL-B productivity below plan?"},
    ]))
    result = responses[0]
    assert result["status"] == "insufficient_evidence"
    assert result["missing_evidence"] == ["planning"]
    assert result["time_windows"]["actual"]["start"] == "2030-01-08T06:00:00"
    assert snapshot(database, result["request_id"])["agent_results"][1]["response"]["data"]["actual_productivity_mph"] == 23.9


def test_yard_registered_through_configuration(database, tmp_path):
    config = tmp_path / "agents.toml"
    config.write_text((ROOT / "config" / "agents.toml").read_text() + '''
[[agents]]
id = "yard"
version = "0.1-mock"
endpoint = "http://yard:8000/agent/execute"
timeout_seconds = 2
max_retries = 1
[agents.capabilities]
yard_status = "get_yard_status"
''')
    responses, calls = asyncio.run(ask(database, [
        {"question": "What is the yard status for VESSEL-A?"},
    ], registry_path=config))
    assert responses[0]["status"] == "completed"
    assert responses[0]["agents_called"] == ["yard"]
    assert "BLOCK-1" in responses[0]["summary"]
    assert "YARD-A-001" in responses[0]["summary"]
    assert calls[0]["action"] == "get_yard_status"


def test_missing_database_returns_failed_without_calls(database):
    responses, calls = asyncio.run(ask(database.parent / "absent.db", [
        {"question": "What was planned for VESSEL-A?"},
    ]))
    assert responses[0]["status"] == "failed"
    assert calls == []


def test_combined_response_has_calculations_and_supported_causes(database):
    responses, _ = asyncio.run(ask(database, [{"question": "Why was VESSEL-A productivity below plan?"}]))
    result = responses[0]
    assert result["status"] == "completed"
    assert result["findings"][0]["difference_pct"] == -20
    assert result["time_windows"]["start_delay_hours"] == 0
    assert result["time_windows"]["end_delay_hours"] == 10
    assert set(result["findings"][0]) == {"metric", "planned", "actual", "difference_pct"}
    assert {f["evidence"] for f in result["findings"] if "observation" in f} == {
        "EVT-A-0457", "EVT-A-0458",
    }
    assert all(f["source_agent"] == "dispatcher" for f in result["findings"] if "observation" in f)
    assert all("may have contributed" in cause for cause in result["possible_causes"])
    assert result["confidence_note"] == "Cause is supported by synthetic event data; not validated."
    assert isinstance(result["recommendation"], str) and result["review_required"]
    internal = snapshot(database, result["request_id"])
    assert internal["plan_version_check"]["status"] == "matches"
    assert all(rec["review_required"] for rec in internal["recommendations"])
    assert result["recommendation"] == internal["recommendations"][0]["text"]
    assert set(result) == {
        "request_id", "status", "intent", "agents_called", "summary", "time_windows", "findings",
        "possible_causes", "confidence_note", "recommendation", "missing_evidence", "conflicts",
        "review_required", "audit_ref",
    }


def test_vessel_k_lookback_is_configurable(database, tmp_path):
    config = tmp_path / "evidence.toml"
    config.write_text("lookback_hours = 36\n")
    question = [{"question": "Why was VESSEL-K productivity below plan?"}]
    default, _ = asyncio.run(ask(database, question))
    extended, _ = asyncio.run(ask(database, question, evidence_path=config))
    assert snapshot(database, default[0]["request_id"])["pre_visit_context"] == []
    result = extended[0]
    context = snapshot(database, result["request_id"])["pre_visit_context"]
    assert [c["event"]["event_ref"] for c in context] == ["EVT-K-0900"]
    assert "unconfirmed" in context[0]["note"]
    assert [f["evidence"] for f in result["findings"] if "observation" in f] == ["EVT-K-0901"]
    assert len(result["possible_causes"]) == 1
