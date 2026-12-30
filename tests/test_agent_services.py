import asyncio
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from agents.service import create_agent_app
from app.agent_client import AgentClient
from app.registry import AgentConfig, AgentRegistry, RegistryConfig
from data.prepare_data import prepare_data

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "synthetic.db"
    prepare_data(ROOT / "data" / "orchestrator_test.db", path)
    return path


@pytest.fixture
def registry():
    return AgentRegistry.from_file(ROOT / "config" / "agents.toml")


@pytest.mark.parametrize(("kind", "agent_id", "action", "context", "expected"), [
    ("planner", "vessel_planner", "get_plan_summary", {"vessel_visit_id": "VV-C-003"}, "PLAN-C-V2"),
    ("dispatcher", "dispatcher", "get_execution_summary", {"vessel_visit_id": "VV-K-010"}, "EXEC-K-001"),
    ("yard", "yard", "get_yard_status", {"vessel_visit_id": "VV-A-001"}, "YARD-A-001"),
])
def test_mock_http_services(database, kind, agent_id, action, context, expected):
    async def run():
        service = create_agent_app(kind, database)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=service), base_url="http://test") as http:
            assert (await http.get("/health")).status_code == 200
            payload = {"request_id": "REQ-1", "agent_id": agent_id, "action": action, "context": context}
            response = await http.post("/agent/execute", json=payload)
            assert response.status_code == 200
            body = response.json()
            assert body["status"] == "success"
            assert body["evidence"][0]["ref"] == expected
            assert body["data"]["vessel_visit_id"] == context["vessel_visit_id"]
            if kind == "dispatcher":
                assert body["data"]["executed_plan_version"] == "V1"
                assert "plan_version" not in body["data"]
                assert len(body["data"]["equipment_events"]) == 2
            if kind == "planner":
                assert body["data"]["plan_version"] == "V2"
            payload["context"] = {"vessel_visit_id": "  "}
            assert (await http.post("/agent/execute", json=payload)).status_code == 422
            payload["context"] = context
            payload["agent_id"] = "wrong"
            assert (await http.post("/agent/execute", json=payload)).status_code == 422
            payload["agent_id"] = agent_id
            payload["action"] = "unsupported"
            assert (await http.post("/agent/execute", json=payload)).status_code == 400
    asyncio.run(run())


def test_client_to_service_and_not_found(database, registry):
    async def run():
        agent, action = registry.for_capability("planning")
        service = create_agent_app("planner", database)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=service)) as http:
            client = AgentClient(http)
            result = await client.call(agent, action, "REQ-1", {"vessel_visit_id": "VV-C-003"})
            assert result.response.data.plan_version == "V2"
            assert len(result.attempts) == 1
            missing = await client.call(agent, action, "REQ-2", {"vessel_visit_id": "VV-B-002"})
            assert missing.response.status == "not_found"
            assert len(missing.attempts) == 1
            assert missing.error is None
    asyncio.run(run())


def test_registry_extension_by_configuration(tmp_path, database):
    path = tmp_path / "agents.toml"
    path.write_text((ROOT / "config" / "agents.toml").read_text() + '''
[[agents]]
id = "yard"
version = "0.1-mock"
endpoint = "http://yard:8000/agent/execute"
timeout_seconds = 2.0
max_retries = 1
[agents.capabilities]
yard_status = "get_yard_status"
''')
    registry = AgentRegistry.from_file(path)
    agent, action = registry.for_capability("yard_status")
    assert (agent.id, action, agent.timeout_seconds) == ("yard", "get_yard_status", 2.0)

    async def run():
        service = create_agent_app("yard", database)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=service)) as http:
            result = await AgentClient(http).call(agent, action, "REQ-Y", {"vessel_visit_id": "VV-A-001"})
            assert result.response.data.yard_block == "BLOCK-1"
    asyncio.run(run())


def test_registry_rejects_duplicate_capabilities_and_invalid_timeout():
    entry = dict(id="one", version="v1", endpoint="http://one/agent/execute",
                 timeout_seconds=1, capabilities={"planning": "get_plan_summary"})
    with pytest.raises(ValidationError, match="Multiple agents"):
        RegistryConfig.model_validate({"agents": [entry, {**entry, "id": "two"}]})
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({**entry, "timeout_seconds": 0})
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({**entry, "max_retries": 2})


def execution_response(request):
    body = json.loads(request.content)
    return httpx.Response(200, json={
        "request_id": body["request_id"], "agent_id": body["agent_id"], "agent_version": "test",
        "status": "success", "data": {"vessel_visit_id": "VV-A-001", "actual_window": {}},
    })


def test_timeout_retries_once_then_succeeds(registry):
    async def run():
        agent, action = registry.for_capability("execution")
        agent = agent.model_copy(update={"timeout_seconds": 0.02})
        calls = 0

        async def transport(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                await asyncio.sleep(0.2)
            return execution_response(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            result = await AgentClient(http).call(agent, action, "REQ-1", {"vessel_visit_id": "VV-A-001"})
        assert calls == 2
        assert result.response.status == "success"
        assert result.error is None
        assert [a.timed_out for a in result.attempts] == [True, False]
        assert [a.retry for a in result.attempts] == [False, True]
    asyncio.run(run())


def test_independent_timeouts_and_exhausted_retry(registry):
    async def run():
        agent, action = registry.for_capability("execution")
        fast = agent.model_copy(update={"id": "fast", "timeout_seconds": 0.3})
        slow = agent.model_copy(update={"id": "slow", "timeout_seconds": 0.02})

        async def transport(request):
            await asyncio.sleep(0.06)
            return execution_response(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            client = AgentClient(http)
            results = await asyncio.gather(*[
                client.call(a, action, "REQ-1", {"vessel_visit_id": "VV-A-001"}) for a in (fast, slow)
            ])
        assert results[0].response.status == "success"
        assert len(results[0].attempts) == 1
        assert results[1].response is None
        assert len(results[1].attempts) == 2
        assert all(a.timed_out for a in results[1].attempts)
        assert results[1].error
    asyncio.run(run())


def test_invalid_response_is_not_retried(registry):
    async def run():
        agent, action = registry.for_capability("execution")
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"status": "success"}))
        async with httpx.AsyncClient(transport=transport) as http:
            result = await AgentClient(http).call(agent, action, "REQ-1", {"vessel_visit_id": "VV-A-001"})
        assert result.response is None
        assert len(result.attempts) == 1
        assert "Invalid agent response" in result.error
    asyncio.run(run())


def test_transient_http_failure_retries_and_identity_mismatch_does_not(registry):
    async def run():
        agent, action = registry.for_capability("execution")
        calls = 0

        def transport(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503)
            response = execution_response(request)
            body = response.json()
            body["request_id"] = "different-request"
            return httpx.Response(200, json=body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            result = await AgentClient(http).call(agent, action, "REQ-1", {"vessel_visit_id": "VV-A-001"})
        assert calls == 2
        assert result.response is None
        assert [a.http_status for a in result.attempts] == [503, 200]
        assert "does not match" in result.error
    asyncio.run(run())
