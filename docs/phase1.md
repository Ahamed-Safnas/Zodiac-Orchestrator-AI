# Phase 1 — Contracts and synthetic data

## Scope

Phase 1 supplies typed Pydantic envelopes and action data, read-only synthetic data access, a Planner action handler, numeric version resolution and automated tests. HTTP services, routing integration, consolidation and audit persistence follow in later phases.

## Version rules

`latest` selects the greatest numeric suffix, `original` selects `V1`, and a specific version selects that exact version. Missing versions return `not_found` with an explanation. Successful responses contain the resolved version. Version names use `V` followed by a positive integer without leading zeros. Invalid stored versions are rejected.

The selector policy in `app.feature.plan_versions` forces `latest` for combined analysis. Phase 3 will wire it into orchestration. Historical planning requests may select `original` or a specific version. Phase 4 will compare the Dispatcher’s optional `executed_plan_version` with the resolved latest version.

## Synthetic working copy

The supplied `data/orchestrator_test.db` is preserved. Generate a working copy with `python -m data.prepare_data`. The command refuses to overwrite an existing output. Use `--output` for a different path.

For VV-C-003, the builder copies V1’s values into a new V2 record. The source schema and existing records remain unchanged. No timestamps or additional planned-start assertions are added. Version selection uses the numeric suffix only.

The working copy therefore contains no added same-fact conflict for VV-C-003. Conflict-handling tests in a later phase can use isolated agent-response fixtures without changing the dataset.

The source has no separate delay table. Execution data retains recorded events; the `delays` list is empty until a defined mapping is implemented. The source’s timestamps lack timezone offsets, so Phase 1 preserves them as supplied.

## Verification

Install development dependencies with `python -m pip install -e ".[dev]"`, then run `python -m pytest`. Tests also support `python -m unittest discover -s tests -v`.
