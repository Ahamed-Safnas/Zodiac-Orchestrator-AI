# Zodiac code walkthrough

## What the system does

Zodiac answers supported questions about synthetic vessel visits. It recognizes the question, resolves one visit, asks the appropriate mock agents for facts, compares the facts, and returns a compact answer for human review. It uses deterministic rules and SQLite. There is no LLM in this flow.

## Read the code in this order

1. `app/models/contracts.py` defines the Pydantic shapes. `AskRequest` is the public input. `AgentRequest[T]` and `AgentResponse[T]` are envelopes around typed context and data. `PlanSummary`, `ExecutionSummary`, and `YardSummary` contain facts. `ContractModel` rejects extra fields.
2. `app/main.py` creates the FastAPI app. `create_app` loads configuration and builds dependencies. Its lifespan initializes audit tables and keeps one HTTPX async client open. `ask` calls the orchestrator, saves the internal snapshot, and uses `format_response` to produce the public shape. `/audit/{request_id}` reads audit metadata.
3. `app/feature/intent.py` loads `config/intents.toml`. Rules are tried in order. Every regular expression in a rule must match. The first matching rule supplies the intent and capability list. No match leads to clarification.
4. `app/feature/visit_resolver.py` looks up visits through `SyntheticData.list_visits`. An explicit ID takes priority and must exist. Otherwise it uses an explicit name or recognizes a name in the question. Exactly one matching visit is required. An unknown ID never falls back to a name.
5. `app/orchestrator.py` coordinates everything. `ask` creates a request ID and begins the audit. `_ask` classifies, resolves, finds routes, chooses the plan selector and runs calls concurrently with `asyncio.gather`. It passes results to `consolidate`. `ask` finishes the audit even for most failures.
6. `app/registry.py` maps capabilities to configured agents and actions. `config/agents.toml` supplies endpoints and timeouts. `app/action_contracts.py` maps action names to context and result schemas. The optional Yard configuration adds a route.
7. `app/agent_client.py` validates outgoing requests and incoming responses. `call` retries once for timeouts, transport failures and HTTP 502/503/504. It records each attempt. Invalid responses and other HTTP errors are not retried.
8. `agents/service.py` hosts the selected mock with `/agent/execute`. `agents/planner.py`, `agents/dispatcher.py`, and `agents/yard.py` call `app/data_layer.py` and wrap the result with evidence references. The data layer reads the working SQLite database.
9. `app/feature/plan_versions.py` resolves numeric versions. `latest` chooses the highest numeric suffix, `original` means V1, and a specific version must exist. Combined analysis always requests latest. The execution record carries `executed_plan_version` for comparison.
10. `app/feature/consolidator.py` checks visit identity and contradictory plans, compares windows and productivity, and builds findings. `app/feature/event_relevance.py` classifies events using the actual window. `app/feature/evidence_gate.py` selects the final status. Recommendations always require review.
11. `app/audit.py` stores request, calls and attempts. `app/response_snapshots.py` stores the full internal response separately. The public formatter omits internal candidates, agent results, pre-visit context and the version check.

## Follow one request

Send `{"question":"Why was VESSEL-A productivity below plan?"}` to `POST /orchestrator/ask`.

1. The comparison rule matches `why` and `productivity`, producing `plan_vs_actual` with planning and execution capabilities.
2. The resolver finds `VV-A-001`. The orchestrator requests the latest plan and execution for that ID in parallel.
3. Planner returns planned productivity 30 and Dispatcher returns actual productivity 24, with their evidence references and windows.
4. The consolidator computes `(24 - 30) / 30 * 100 = -20%`. It compares actual and planned window endpoints; the end is 10 hours later. This is an operational deviation.
5. Events `EVT-A-0457` and `EVT-A-0458` overlap the actual window. The breakdown and waiting event may have contributed to the shortfall. These are unvalidated possible causes. The recommendation asks for human review.
6. The API returns `completed`, the two agent names, findings, windows and audit reference. The full response is stored in `audit_response_snapshot`. Use `GET /audit/{request_id}` for call and attempt metadata.

See `docs/example-response.json` for the recorded response. IDs are generated for each request.

## Understand status decisions

`determine_status` checks conflicts first. Required missing evidence or no usable results produces `insufficient_evidence`. Failures or incomplete information then produce `partial`. Otherwise the result is `completed`. The orchestrator itself returns `clarification_needed` for an unsupported question or unresolved visit and `failed` for orchestration errors. A plan-version mismatch with the executed version is recorded as context, and does not by itself create a conflict.

Event classification uses overlap with the actual visit window. The default 12-hour look-back supplies unconfirmed pre-visit context. Such events do not automatically become possible causes. Missing or incompatible timestamps prevent reliable classification. Event linkage requires the same visit ID.

## Data and deployment

`data/prepare_data.py` copies `data/orchestrator_test.db` to a new working database and adds the copied V2 plan for visit C. It refuses to overwrite an existing destination. The source database remains unchanged. Audit storage is separate.

`Dockerfile` builds the runtime and test targets. `compose.yaml` starts Planner, Dispatcher and the orchestrator. Only the orchestrator is exposed on port 8000. The `audit_data` volume persists audit records across normal container recreation. `compose.yard.yaml` adds Yard and selects the extended registry.

```powershell
docker compose up --build
python -m pytest
python -m scripts.acceptance_demo
```

Use the Docker test profile if local dependencies are unavailable.

```powershell
docker compose --profile test run --build --rm tests
```

## Practice changing the project

Work on a branch and run focused tests before the full suite. These exercises use isolated test data or configuration copies.

1. **Trace a rule.** Read `config/intents.toml` and predict the capability list for a planning question, a delay question and a comparison. Check `tests/test_orchestration.py::test_planning_execution_and_combined_routing`.
2. **Change a rule.** Add a synonym to a planning pattern in a temporary config copy. Write a test for `IntentHandler.from_file(...).classify(...)`, including a question that should still be classified as execution. Rule order matters.
3. **Change look-back.** Read `classify_events`, then compare 12 and 36 hours in `tests/test_consolidation.py::test_event_boundaries_and_linkage`. Assert that pre-visit context stays separate from in-window events. Change the configuration copy for a local experiment.
4. **Change a calculation.** Start with `test_productivity_windows_and_evidence` in `tests/test_consolidation.py`. Add a test for your intended behavior before editing the calculation. Check zero planned productivity as well.
5. **Add a capability.** Use Yard as the example. Trace its contract, data-layer method, handler, service registration, registry entry, intent rule, consolidation and tests. A new action needs a schema in `ACTION_CONTRACTS`. A new deployed service needs Compose configuration.
6. **Change the public response.** Edit `PublicResponse` and `format_response` in `app/main.py`. Check the response-shape assertions in `tests/test_orchestration.py`. Internal snapshots can contain more fields than the public response.

## Meeting outline

Explain the problem and synthetic-data boundary, draw the request path, walk through the VESSEL-A example, then show clarification, missing-plan, conflict and timeout behavior using `scripts/acceptance_demo.py`. Finish with audit persistence, optional Yard registration and the tests. Explain that injected faults demonstrate conflict and timeout behavior without editing the source database.

## Self-check

Without looking at the code, explain why an unknown explicit ID makes zero agent calls, why V10 is newer than V2, why a pre-visit event is not automatically a cause, and why a conflict takes priority over a timeout. Then locate the function and test responsible for each rule.
