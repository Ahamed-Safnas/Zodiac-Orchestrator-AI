"""Run the eight acceptance scenarios against isolated synthetic services."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

import httpx

from agents.service import create_agent_app
from app.main import create_app
from data.prepare_data import prepare_data

ROOT = Path(__file__).resolve().parents[1]


class DemoAgents(httpx.AsyncBaseTransport):
    def __init__(self, database: Path):
        self.services = {
            "vessel-planner": create_agent_app("planner", database),
            "dispatcher": create_agent_app("dispatcher", database),
            "yard": create_agent_app("yard", database),
        }
        self.fault: str | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "dispatcher" and self.fault == "timeout":
            raise httpx.ReadTimeout("Injected demo timeout", request=request)
        response = await httpx.ASGITransport(app=self.services[request.url.host]).handle_async_request(request)
        if request.url.host == "dispatcher" and self.fault == "conflict":
            # Inject an inconsistent response identity without changing any data.
            await response.aread()
            body = response.json()
            body["data"]["vessel_visit_id"] = "VV-A-001"
            return httpx.Response(response.status_code, json=body)
        return response


async def run_demo() -> list[dict]:
    scenarios = [
        ("planning", "What was planned for VESSEL-A?", "completed", ["vessel_planner"], None),
        ("execution", "What delays happened on VESSEL-A?", "completed", ["dispatcher"], None),
        ("combined", "Why was VESSEL-A productivity below plan?", "completed", ["vessel_planner", "dispatcher"], None),
        ("missing_plan", "Why was VESSEL-B productivity below plan?", "insufficient_evidence", ["vessel_planner", "dispatcher"], None),
        ("conflict", "Why was VESSEL-C productivity below plan?", "conflict", ["vessel_planner", "dispatcher"], "conflict"),
        ("timeout", "Why was VESSEL-A productivity below plan?", "partial", ["vessel_planner", "dispatcher"], "timeout"),
        ("unknown", "What is the weather tomorrow?", "clarification_needed", [], None),
        ("yard_extension", "What is the yard status for VESSEL-A?", "completed", ["yard"], None),
    ]
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "synthetic.db"
        prepare_data(ROOT / "data" / "orchestrator_test.db", database)
        transport = DemoAgents(database)
        app = create_app(database, ROOT / "config" / "agents-with-yard.toml",
                         ROOT / "config" / "intents.toml", transport=transport)
        results = []
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo") as http:
                for name, question, expected, agents, fault in scenarios:
                    transport.fault = fault
                    reply = await http.post("/orchestrator/ask", json={"question": question})
                    reply.raise_for_status()
                    body = reply.json()
                    assert body["status"] == expected, (name, body)
                    assert body["agents_called"] == agents, (name, body)
                    audit = (await http.get(f"/audit/{body['request_id']}")).json()
                    assert audit["status"] == expected
                    if name == "combined":
                        assert body["findings"][0]["difference_pct"] == -20
                        assert body["time_windows"]["end_delay_hours"] == 10
                    if name == "conflict":
                        assert body["conflicts"]
                    if name == "timeout":
                        attempts = audit["calls"][1]["attempts"]
                        assert len(attempts) == 2 and all(a["timed_out"] for a in attempts)
                    results.append({
                        "scenario": name, "status": body["status"], "agents_called": body["agents_called"],
                        "attempt_counts": {call["agent_id"]: len(call["attempts"]) for call in audit["calls"]},
                        "passed": True,
                    })
        return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the validation results as JSON")
    args = parser.parse_args()
    output = json.dumps(asyncio.run(run_demo()), indent=2)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
