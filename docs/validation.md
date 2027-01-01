# Final validation results

| Check | Result |
| --- | --- |
| Windows Python 3.12, `python -m pytest` | 45 passed |
| Docker Linux test image | 45 passed, 13 subtests passed |
| Eight-scenario demo, local | 8 passed |
| Eight-scenario demo, Docker test image | 8 passed |
| Default Compose startup | Passed |
| Optional Yard Compose deployment and request | Passed |
| Audit record after orchestrator recreation | Preserved |
| Default service health after Yard verification | OK |

The conflict and timeout demonstrations inject faults in isolated agent responses. The supplied database remains unchanged. The default dataset does not contain a contradictory planned-start assertion for VV-C-003.

The [acceptance results](acceptance-results.json) record each scenario’s status and attempt counts. See the [handover guide](handover.md) for commands and limitations, and the [live response example](example-response.json) for the public schema in use.
