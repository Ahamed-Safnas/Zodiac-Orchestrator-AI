"""Combine validated agent data into evidence-supported findings."""

import re
from typing import Literal

from pydantic import Field

from app.agent_client import AgentCallResult
from app.feature.event_relevance import PreVisitContext, classify_events
from app.feature.evidence_gate import determine_status
from app.models.contracts import (
    ContractModel, EquipmentEvent, EvidenceRef, ExecutionSummary, OrchestrationStatus,
    PlanSummary, ReviewRecommendation, TimeWindow, YardSummary,
)


class ProductivityFinding(ContractModel):
    metric: Literal["productivity_mph"] = "productivity_mph"
    planned: float
    actual: float
    difference: float
    difference_pct: float | None
    evidence: list[EvidenceRef]


class WindowComparison(ContractModel):
    planned: TimeWindow | None = None
    actual: TimeWindow | None = None
    start_delay_hours: float | None = None
    end_delay_hours: float | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)


class VersionCheck(ContractModel):
    status: Literal["matches", "mismatch", "unknown", "not_applicable"]
    planned_version: str | None = None
    executed_plan_version: str | None = None


class PossibleCause(ContractModel):
    description: str
    evidence_refs: list[str] = Field(min_length=1)


class ConsolidationResult(ContractModel):
    status: OrchestrationStatus = "completed"
    summary: str = "Agent results are available."
    findings: list[ProductivityFinding] = Field(default_factory=list)
    time_windows: WindowComparison | None = None
    plan_version_check: VersionCheck | None = None
    in_window_events: list[EquipmentEvent] = Field(default_factory=list)
    pre_visit_context: list[PreVisitContext] = Field(default_factory=list)
    possible_causes: list[PossibleCause] = Field(default_factory=list)
    recommendations: list[ReviewRecommendation] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    review_required: bool = False


def _compare_windows(
    plan: PlanSummary | None, execution: ExecutionSummary | None,
    evidence: list[EvidenceRef], result: ConsolidationResult,
) -> WindowComparison | None:
    if plan is None and execution is None:
        return None
    windows = WindowComparison(
        planned=plan.planned_window if plan else None,
        actual=execution.actual_window if execution else None,
        evidence=evidence,
    )
    for name, window in (("planned", windows.planned), ("actual", windows.actual)):
        if window is None:
            continue
        if window.start is None or window.end is None:
            result.missing_evidence.append(f"{name}_window")
        else:
            try:
                if window.end < window.start:
                    result.issues.append(f"{name} window ends before it starts.")
            except TypeError:
                result.issues.append(f"{name} window timestamps use different timezone conventions.")
    if windows.planned and windows.actual:
        for endpoint in ("start", "end"):
            planned = getattr(windows.planned, endpoint)
            actual = getattr(windows.actual, endpoint)
            if planned is not None and actual is not None:
                try:
                    setattr(windows, f"{endpoint}_delay_hours", (actual - planned).total_seconds() / 3600)
                except TypeError:
                    result.issues.append(f"Cannot compare {endpoint} timestamps with different timezone conventions.")
    return windows


def _plan_conflicts(plans: list[PlanSummary], selector: str) -> list[str]:
    conflicts = []
    if selector == "latest" and len({plan.plan_version for plan in plans}) > 1:
        conflicts.append("Agents report different versions as the latest plan.")
    expected = "V1" if selector == "original" else selector
    if selector != "latest" and any(plan.plan_version != expected for plan in plans):
        conflicts.append(f"Planner returned a version other than requested {expected}.")
    for index, left in enumerate(plans):
        for right in plans[index + 1:]:
            if left.plan_version != right.plan_version:
                continue
            for field in ("planned_moves", "planned_hours", "planned_productivity_mph", "quay_cranes"):
                a, b = getattr(left, field), getattr(right, field)
                if a is not None and b is not None and a != b:
                    conflicts.append(f"{left.plan_version}: Contradictory {field} values.")
            for field in ("start", "end"):
                a, b = getattr(left.planned_window, field), getattr(right.planned_window, field)
                if a is not None and b is not None and a != b:
                    conflicts.append(f"{left.plan_version}: Contradictory planned window {field} values.")
    return list(dict.fromkeys(conflicts))


def consolidate(
    *, visit_id: str, capabilities: list[str], calls: list[tuple[str, AgentCallResult]],
    question: str, plan_selector: str = "latest", lookback_hours: float = 12,
) -> ConsolidationResult:
    result = ConsolidationResult()
    plans: list[PlanSummary] = []
    executions: list[ExecutionSummary] = []
    yards: list[YardSummary] = []
    yard_evidence: list[EvidenceRef] = []
    plan_evidence: list[EvidenceRef] = []
    execution_evidence: list[EvidenceRef] = []
    failures = 0
    usable = 0
    required_missing = False
    for capability, call in calls:
        if call.error or call.response is None:
            failures += 1
            result.issues.append(f"{call.agent_id}: {call.error or 'No response'}")
            continue
        reply = call.response
        data = reply.data
        if data is not None and getattr(data, "vessel_visit_id", None) != visit_id:
            result.conflicts.append(f"{call.agent_id}: Returned a different vessel visit ID.")
            continue
        if reply.status == "not_found":
            required_missing = True
            result.missing_evidence.append(capability)
            result.issues.extend(f"{call.agent_id}: {error}" for error in reply.errors)
            continue
        if reply.status not in ("success", "partial") or data is None:
            failures += 1
            result.issues.extend(f"{call.agent_id}: {error}" for error in reply.errors or ["Agent returned an error"])
            continue
        usable += 1
        if reply.status == "partial":
            failures += 1
            result.issues.append(f"{call.agent_id}: Partial response")
        result.issues.extend(f"{call.agent_id}: {error}" for error in reply.errors)
        result.missing_evidence.extend(f"{capability}.{field}" for field in reply.missing_fields)
        if isinstance(data, PlanSummary):
            plans.append(data)
            plan_evidence.extend(reply.evidence)
        elif isinstance(data, ExecutionSummary):
            executions.append(data)
            execution_evidence.extend(reply.evidence)
        elif isinstance(data, YardSummary):
            yards.append(data)
            yard_evidence.extend(reply.evidence)

    plan_conflicts = _plan_conflicts(plans, plan_selector)
    result.conflicts.extend(plan_conflicts)
    plan = plans[0] if plans and not plan_conflicts else None
    execution = executions[0] if executions else None
    combined = "planning" in capabilities and "execution" in capabilities
    mismatch_note = None
    if plan:
        for field in ("planned_moves", "planned_hours", "planned_productivity_mph"):
            if getattr(plan, field) is None:
                result.missing_evidence.append(field)
                if field == "planned_productivity_mph" and re.search(r"\bproductivity\b", question, re.IGNORECASE):
                    required_missing = True
    if execution:
        for field in ("actual_moves", "actual_hours", "actual_productivity_mph"):
            if getattr(execution, field) is None:
                result.missing_evidence.append(field)
                if field == "actual_productivity_mph" and re.search(r"\bproductivity\b", question, re.IGNORECASE):
                    required_missing = True
    if plan and execution and combined:
        version = execution.executed_plan_version
        state = "unknown" if version is None else "matches" if version == plan.plan_version else "mismatch"
        result.plan_version_check = VersionCheck(
            status=state, planned_version=plan.plan_version, executed_plan_version=version,
        )
        if state == "mismatch":
            mismatch_note = f"Execution used {version}; the latest plan is {plan.plan_version}."
            result.issues.append(mismatch_note)

    result.time_windows = _compare_windows(plan, execution, plan_evidence + execution_evidence, result)
    if plan and execution and combined:
        planned = plan.planned_productivity_mph
        actual = execution.actual_productivity_mph
        if planned is not None and actual is not None:
            difference = actual - planned
            percentage = difference / planned * 100 if planned != 0 else None
            result.findings.append(ProductivityFinding(
                planned=planned, actual=actual, difference=difference, difference_pct=percentage,
                evidence=plan_evidence + execution_evidence,
            ))
            if planned == 0:
                result.issues.append("Percentage deviation is unavailable because planned productivity is zero.")
        else:
            result.missing_evidence.append("productivity")
            if re.search(r"\b(productivity|why)\b", question, re.IGNORECASE):
                required_missing = True

    if execution:
        classified = classify_events(execution.equipment_events, execution.actual_window, visit_id, lookback_hours)
        result.in_window_events = classified.in_window
        result.pre_visit_context = classified.pre_visit
        result.issues.extend(classified.issues)
        shortfall = bool(result.findings and result.findings[0].difference < 0)
        for event in classified.in_window:
            if event.event_type not in {"breakdown", "waiting", "weather"}:
                continue
            if not shortfall and combined:
                continue
            label = event.description or event.event_type
            effect = "reduced productivity" if shortfall else "operational delays"
            result.possible_causes.append(PossibleCause(
                description=f"{label} may have contributed to {effect}.", evidence_refs=[event.event_ref],
            ))
            result.recommendations.append(ReviewRecommendation(
                text=f"Review the recorded {event.event_type} event {event.event_ref} for operational implications.",
                evidence_refs=[event.event_ref],
            ))

    # A version mismatch is useful context and does not itself invalidate the answer.
    incomplete = bool(result.missing_evidence or any(issue != mismatch_note for issue in result.issues))
    result.status = determine_status(
        conflicts=result.conflicts, required_missing=required_missing, usable=usable,
        failures=failures, incomplete=incomplete,
    )
    result.review_required = bool(result.conflicts or result.recommendations)
    if result.status == "conflict":
        result.summary = "Contradictory agent information requires review."
    elif result.status == "insufficient_evidence":
        result.summary = "Required evidence is unavailable."
    elif result.findings:
        finding = result.findings[0]
        suffix = f" ({finding.difference_pct:g}%)" if finding.difference_pct is not None else ""
        result.summary = f"Actual productivity was {finding.actual:g} mph against {finding.planned:g} mph planned{suffix}."
    elif plan and not combined:
        parts = [f"Plan {plan.plan_version}"]
        if plan.planned_moves is not None:
            parts.append(f"{plan.planned_moves} moves")
        if plan.planned_hours is not None:
            parts.append(f"{plan.planned_hours:g} hours")
        if plan.planned_productivity_mph is not None:
            parts.append(f"{plan.planned_productivity_mph:g} mph planned productivity")
        result.summary = ", ".join(parts) + "."
    elif execution and not combined:
        parts = []
        if execution.actual_moves is not None:
            parts.append(f"{execution.actual_moves} actual moves")
        if execution.actual_hours is not None:
            parts.append(f"{execution.actual_hours:g} actual hours")
        if execution.actual_productivity_mph is not None:
            parts.append(f"{execution.actual_productivity_mph:g} mph actual productivity")
        result.summary = ", ".join(parts) + "." if parts else "Execution data is available."
    elif yards:
        yard = yards[0]
        parts = []
        if yard.yard_block is not None:
            parts.append(f"Yard block {yard.yard_block}")
        if yard.containers_staged is not None:
            parts.append(f"{yard.containers_staged} containers staged")
        if yard.rehandles is not None:
            parts.append(f"{yard.rehandles} rehandles")
        if yard.yard_occupancy_pct is not None:
            parts.append(f"{yard.yard_occupancy_pct:g}% occupancy")
        refs = ", ".join(ref.ref for ref in yard_evidence)
        result.summary = (", ".join(parts) or "Yard data is available") + (f" (evidence: {refs})" if refs else "") + "."
    elif result.status == "partial":
        result.summary = "Some results are available with missing information or issues."
    return result
