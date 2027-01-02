# Zodiac AI Orchestrator

A deterministic, synthetic-data vessel orchestration MVP. FastAPI services route questions to the Planner and Dispatcher, compare their results and return evidence-linked findings for human review.

## Start with Docker

From the project root, run

```powershell
docker compose up --build
```

The API is available at [http://localhost:8000/docs](http://localhost:8000/docs). The Planner and Dispatcher run on the Compose network. The image generates a working copy of the supplied synthetic database during the build.

```powershell
$body = @{ question = "Why was VESSEL-A productivity below plan?" } | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri http://localhost:8000/orchestrator/ask -ContentType application/json -Body $body
$result
Invoke-RestMethod -Uri ("http://localhost:8000/audit/" + $result.request_id)
```

The response includes compact findings, time windows, possible causes and a review recommendation. All operational data is synthetic.

## Audit storage

The orchestrator writes requests, agent calls, individual attempts, timeouts, conflicts and final statuses to `/app/audit/audit.db` on the named `audit_data` volume. The audit endpoint retrieves records by request ID.

The complete internal response is also stored as JSON in the `audit_response_snapshot` table. The audit endpoint retains its existing response format. Snapshots are available directly from the audit database for review.

```powershell
docker compose down
docker compose up
```

The named volume is retained across these commands and container recreation. Removing the volume also removes its audit records.

## Tests

```powershell
docker compose --profile test run --build --rm tests
```

For local development, install Python 3.11 or newer and run

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```

## Optional Yard Agent

```powershell
docker compose -f compose.yaml -f compose.yard.yaml up --build
```

The override registers the Yard endpoint through `config/agents-with-yard.toml`. Ask “What is the yard status for VESSEL-A?” to exercise it.

## Architecture

- `app/main.py` exposes the API and audit lookup.
- `app/orchestrator.py` resolves visits and routes capabilities.
- `app/agent_client.py` handles typed calls, timeouts and retries.
- `app/feature/consolidator.py` and `app/feature/evidence_gate.py` produce findings and statuses.
- `app/feature/event_relevance.py` classifies actual-window and pre-visit events.
- `app/audit.py` persists request and attempt history.
- `agents/` contains the mock services.
- `data/prepare_data.py` builds the working synthetic database without changing the supplied file.

Agent endpoints, timeouts and capabilities are configured in `config/agents.toml`. Intent rules are in `config/intents.toml`. The event look-back defaults to 12 hours in `config/evidence.toml`.

See the [handover guide](docs/handover.md), [HTTP examples](docs/requests.http) and [validation results](docs/validation.md) for behavior and limitations.
