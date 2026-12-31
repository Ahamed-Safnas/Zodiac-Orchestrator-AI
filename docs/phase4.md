# Phase 4 — Consolidation and evidence

The orchestrator now returns structured findings, planned and actual windows, version checks, classified events, possible causes and review-only recommendations. Agent responses and attempt details remain available in `agent_results`.

## Calculations

Productivity values come directly from agents. The percentage deviation is `(actual - planned) / planned * 100`. A zero baseline leaves the percentage unavailable. Start and end delays are signed differences in hours. Missing endpoints remain null.

For VV-A-001, productivity is 30 mph planned and 24 mph actual, giving a -20% deviation. The start delay is 0 hours and the end delay is 10 hours.

## Consistency and status

Different visit IDs, competing claims about the latest version, or contradictory values for the same plan version produce `conflict`. A planned/actual window difference is an operational deviation. An executed version differing from the latest plan is reported in `plan_version_check` and `issues` as a consistency concern. It does not independently establish contradictory facts.

Conflict takes precedence over timeouts. Missing required results produce `insufficient_evidence`. Usable results alongside recoverable failures or incomplete fields produce `partial`. Orchestration errors produce `failed` and unresolved requests produce `clarification_needed`.

## Events

Events overlapping the actual window are eligible for possible causes when their type is relevant. In combined productivity analysis, causes are offered only for a measured shortfall. Each cause references its supporting event. Recommendations require human review and trigger no operational action.

Visit-linked events before arrival can appear in `pre_visit_context`. Their relationship to the outcome is unconfirmed. Configure `lookback_hours` in `config/evidence.toml` or point `EVIDENCE_CONFIG` at another TOML file.

The default is 12 hours. EVT-K-0900 ended 24 hours before VESSEL-K arrived, so it is excluded by default. A 36-hour look-back includes it as context. EVT-K-0901 remains the only possible-cause event for that visit.

The supplied data has no separate resource-assignment records. Event inclusion therefore relies on the explicit visit link.

## Verification

Run `python -m pytest`. Conflict tests use isolated agent responses, leaving the supplied database and its planned values unchanged.
