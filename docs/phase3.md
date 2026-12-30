# Phase 3 — Orchestration

The API classifies questions with ordered rules in `config/intents.toml`, resolves visits against synthetic data, selects registered capabilities and calls independent agents concurrently. No agent is called when intent or visit resolution needs clarification.

## Request examples

`POST /orchestrator/ask`

```json
{"question": "What was planned for VESSEL-A?"}
```

```json
{"question": "Why was VESSEL-A productivity below plan?", "vessel_visit_id": "VV-A-001"}
```

```json
{"question": "What was planned for VESSEL-C?", "plan_version": "V1"}
```

An explicit visit ID takes precedence. An explicit `vessel_name` can also be supplied. Otherwise, the resolver matches known vessel names in the question. Ambiguous names return candidate visits and unknown names require clarification. Combined analysis always requests the latest plan, even if a historical version was supplied.

## Local startup

Generate the working database with `python -m data.prepare_data`. Start the Planner and Dispatcher as described in the Phase 2 guide. Copy `config/agents.toml` to a local configuration file and change the endpoints to ports 8001 and 8002.

```powershell
$env:AGENT_REGISTRY = "config/agents.local.toml"
python -m uvicorn app.main:app --port 8000
```

Open `http://localhost:8000/docs` for the API schema. `GET /health` checks that the synthetic database exists.

## Current response scope

Responses include the selected agents, validated agent results, evidence, attempt details and issues. Identity conflicts take precedence over agent failures. A missing required result yields `insufficient_evidence`, while a failed agent with other usable results yields `partial`.

Phase 4 adds productivity and window calculations, plan-version consistency checks, event classification and evidence-based recommendations. Phase 5 adds durable audit storage and Compose deployment.
