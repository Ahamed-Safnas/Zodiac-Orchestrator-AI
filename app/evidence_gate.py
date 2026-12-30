"""Choose the final status while retaining independent issues."""

from app.models.contracts import OrchestrationStatus


def determine_status(
    *, conflicts: list[str], required_missing: bool, usable: int, failures: int, incomplete: bool,
) -> OrchestrationStatus:
    if conflicts:
        return "conflict"
    if required_missing or usable == 0:
        return "insufficient_evidence"
    if failures or incomplete:
        return "partial"
    return "completed"
