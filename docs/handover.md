# Zodiac AI Orchestrator handover

## Delivery

The MVP provides a FastAPI orchestrator, synthetic Planner and Dispatcher services, an optional Yard service, SQLite audit storage and Docker Compose deployment. The public API returns compact findings. Full internal responses are stored in `audit_response_snapshot` alongside the audit records.

## Start and verify

```powershell
docker compose up --build
docker compose --profile test run --build --rm tests
```

Open [the API documentation](http://localhost:8000/docs). The [HTTP collection](requests.http) contains example requests. Retrieve request and attempt metadata with `GET /audit/{request_id}`.

For a reproducible demonstration of all eight scenarios, install the development dependencies and run

```powershell
python -m pip install -e ".[dev]"
python -m scripts.acceptance_demo
```

The same demonstration runs in the test container after building it. The command is `docker compose --profile test run --rm tests python -m scripts.acceptance_demo`.

The demonstration uses temporary SQLite files and in-process HTTP transports. The conflict and timeout scenarios inject agent-response faults. The supplied data is unchanged. The [recorded results](acceptance-results.json) show the status, agents and attempt counts for each scenario.

## Acceptance mapping

| Scenario | Verification |
| --- | --- |
| Planning only | Planner called once |
| Execution only | Dispatcher called once |
| Combined | Both agents called, productivity and window differences returned |
| Missing plan | VV-B-002 returns `insufficient_evidence` with execution retained internally |
| Conflict | An injected mismatched visit ID for VV-C-003 returns `conflict` |
| Timeout | Injected Dispatcher timeout retries once, preserving the Planner result |
| Unknown question | `clarification_needed` with no calls |
| Yard extension | Registered through `agents-with-yard.toml` |

The test suite also covers explicit ID validation, unique and ambiguous names, missing names, numeric version ordering, original and specific versions, missing versions, executed-version comparisons, conflict precedence, event boundaries, configurable look-back, per-agent timeouts, audit persistence and compact response formatting.

## API and example

| Endpoint | Purpose |
| --- | --- |
| `POST /orchestrator/ask` | Ask a planning, execution or comparison question |
| `GET /audit/{request_id}` | Retrieve audit metadata and attempts |
| `GET /health` | Check the orchestrator |
| `GET /docs` | Interactive OpenAPI documentation |

Example request

```json
{"question":"Why was VESSEL-A productivity below plan?"}
```

The response includes a generated request ID and audit reference. Its findings include the following metric and event observations.

```json
{
  "findings": [
    {"metric":"productivity_mph","planned":30,"actual":24,"difference_pct":-20},
    {"observation":"QC-02 breakdown for 2.5 hours","source_agent":"dispatcher","evidence":"EVT-A-0457"}
  ],
  "confidence_note":"Cause is supported by synthetic event data; not validated."
}
```

This is a response excerpt. The [complete live response](example-response.json) includes the windows, remaining observation, possible causes, recommendation and status fields.

For historical planning, send `"plan_version":"V1"` or `"plan_version":"original"`. Combined comparisons always request `latest`. Versions are ordered by numeric suffix.

## Architecture

```text
API → intent rules → visit resolver → capability registry
    → parallel agent client → consolidator → evidence gate → public formatter
                                               |
                                    SQLite audit and snapshots
```

The Planner, Dispatcher and optional Yard service share typed envelopes. Each agent has its own timeout and one retry. The orchestrator preserves evidence references and generates review-only recommendations.

## Deployment and persistence

Compose generates a working synthetic database in the image. The source database remains unchanged. The named `audit_data` volume holds `/app/audit/audit.db` and survives container recreation and ordinary `docker compose down`.

The optional Yard deployment is available with

```powershell
docker compose -f compose.yaml -f compose.yard.yaml up --build
```

The audit endpoint exposes its existing metadata format. Full internal responses, including candidates and pre-visit context, are stored in the `audit_response_snapshot` table for direct database review. Snapshots are created for new requests.

## Remaining limitations

- The intent handler uses configurable English keyword rules. Questions outside those rules may need clarification.
- The supplied database has no separate resource-assignment or delay table. Event linkage uses the visit ID and reported delays are grounded in recorded events.
- Source timestamps have no timezone offsets. Comparisons assume consistent source-local timestamps.
- The default 12-hour look-back excludes VESSEL-K's earlier event. Set `lookback_hours = 36` in a copy of `config/evidence.toml` to include it as unconfirmed context.
- The public response omits candidate lists and pre-visit context by request. They remain in the internal snapshot.
- VV-C-003 has a copied V2 plan and no added planned-start contradiction. Conflict validation uses isolated injected responses.
- Possible causes are unvalidated and all recommendations require human review. No operational actions are executed.
