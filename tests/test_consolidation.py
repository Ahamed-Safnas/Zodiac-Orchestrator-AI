from datetime import datetime

from app.agent_client import AgentCallResult
from app.feature.consolidator import consolidate
from app.feature.event_relevance import classify_events
from app.models.contracts import (
    AgentResponse, EquipmentEvent, EvidenceRef, ExecutionSummary, PlanSummary, TimeWindow,
)


def plan(version="V1", productivity=30, visit="VV-A-001"):
    return PlanSummary(
        vessel_visit_id=visit, plan_version=version,
        planned_window=TimeWindow(start="2030-01-05T06:00", end="2030-01-06T22:00"),
        planned_moves=1200, planned_hours=40, planned_productivity_mph=productivity, quay_cranes=3,
    )


def execution(version="V1", visit="VV-A-001"):
    return ExecutionSummary(
        vessel_visit_id=visit, executed_plan_version=version,
        actual_window=TimeWindow(start="2030-01-05T06:00", end="2030-01-07T08:00"),
        actual_moves=1200, actual_hours=50, actual_productivity_mph=24, quay_cranes=3,
    )


def call(agent, data=None, status="success", error=None):
    response = None if error else AgentResponse[object](
        request_id="REQ-1", agent_id=agent, agent_version="test", status=status,
        data=data, evidence=[EvidenceRef(source="SYNTHETIC_TEST", ref=agent)] if data else [],
    )
    return AgentCallResult(agent_id=agent, action=agent, response=response, error=error)


def compare(calls, **kwargs):
    return consolidate(visit_id="VV-A-001", capabilities=["planning", "execution"],
                       calls=calls, question="Why was productivity below plan?", **kwargs)


def test_productivity_windows_and_evidence():
    result = compare([("planning", call("PLAN", plan())), ("execution", call("EXEC", execution()))])
    assert result.status == "completed"
    assert result.findings[0].difference_pct == -20
    assert result.findings[0].difference == -6
    assert [e.ref for e in result.findings[0].evidence] == ["PLAN", "EXEC"]
    assert result.time_windows.start_delay_hours == 0
    assert result.time_windows.end_delay_hours == 10
    assert result.time_windows.planned.end == datetime(2030, 1, 6, 22)
    assert result.time_windows.actual.end == datetime(2030, 1, 7, 8)
    assert result.plan_version_check.status == "matches"
    assert not result.conflicts


def test_version_mismatch_is_reported_as_consistency_issue():
    result = compare([("planning", call("PLAN", plan("V2"))), ("execution", call("EXEC", execution("V1")))])
    assert result.status == "completed"
    assert result.plan_version_check.status == "mismatch"
    assert result.issues
    assert not result.conflicts
    unknown = compare([("planning", call("PLAN", plan())), ("execution", call("EXEC", execution(None)))])
    assert unknown.plan_version_check.status == "unknown"


def test_conflict_precedes_timeout_and_preserves_issues():
    result = compare([
        ("planning", call("PLAN", plan(visit="VV-B-002"))),
        ("execution", call("EXEC", error="Agent timed out")),
    ])
    assert result.status == "conflict"
    assert result.conflicts
    assert "EXEC: Agent timed out" in result.issues
    assert result.review_required
    assert not result.findings


def test_competing_latest_claims_and_same_fact_contradictions():
    result = compare([
        ("planning", call("P1", plan("V1"))),
        ("planning", call("P2", plan("V2"))),
        ("execution", call("EXEC", execution())),
    ])
    assert result.status == "conflict"
    assert any("latest" in conflict for conflict in result.conflicts)
    result = compare([
        ("planning", call("P1", plan().model_copy(update={"planned_moves": 1200}))),
        ("planning", call("P2", plan().model_copy(update={"planned_moves": 1300}))),
        ("execution", call("EXEC", execution())),
    ])
    assert result.status == "conflict"
    assert any("planned_moves" in conflict for conflict in result.conflicts)
    assert not result.findings


def test_partial_missing_and_zero_baseline():
    partial = compare([("planning", call("PLAN", error="timeout")), ("execution", call("EXEC", execution()))])
    assert partial.status == "partial"
    missing = compare([("planning", call("PLAN", status="not_found")), ("execution", call("EXEC", execution()))])
    assert missing.status == "insufficient_evidence"
    assert missing.time_windows.actual is not None
    zero = compare([("planning", call("PLAN", plan(productivity=0))), ("execution", call("EXEC", execution()))])
    assert zero.findings[0].difference_pct is None
    missing_metric = compare([
        ("planning", call("PLAN", plan(productivity=None))), ("execution", call("EXEC", execution())),
    ])
    assert missing_metric.status == "insufficient_evidence"


def test_requested_historical_version_is_validated():
    result = consolidate(visit_id="VV-A-001", capabilities=["planning"],
                         calls=[("planning", call("PLAN", plan("V2")))],
                         question="What was planned?", plan_selector="original")
    assert result.status == "conflict"


def test_event_boundaries_and_linkage():
    window = TimeWindow(start="2030-02-01T06:00", end="2030-02-03T00:00")

    def event(ref, start, end, visit="VV-K-010"):
        return EquipmentEvent(event_ref=ref, vessel_visit_id=visit, source="SYNTHETIC_EVENT",
                              start_time=start, end_time=end)

    events = [
        event("before", "2030-01-31T00:00", "2030-01-31T06:00"),
        event("overlap", "2030-02-01T05:00", "2030-02-01T07:00"),
        event("end", "2030-02-03T00:00", "2030-02-03T01:00"),
        event("other", "2030-02-01T08:00", "2030-02-01T09:00", "VV-A-001"),
    ]
    default = classify_events(events, window, "VV-K-010", 12)
    assert [e.event_ref for e in default.in_window] == ["overlap"]
    assert not default.pre_visit
    extended = classify_events(events, window, "VV-K-010", 36)
    assert [c.event.event_ref for c in extended.pre_visit] == ["before"]
    assert "unconfirmed" in extended.pre_visit[0].note
    assert extended.issues


def test_incomplete_actual_window_does_not_infer_event_relevance():
    event = EquipmentEvent(event_ref="E", vessel_visit_id="VV-A-001", source="SYNTHETIC_EVENT",
                           start_time="2030-01-05T18:00", end_time="2030-01-05T20:30")
    result = classify_events([event], TimeWindow(start="2030-01-05T06:00"), "VV-A-001", 12)
    assert not result.in_window and not result.pre_visit
    assert result.issues
