"""Planner action handler. HTTP service wiring is part of Phase 2."""

from app.data_layer import SyntheticData
from app.models.contracts import AgentRequest, AgentResponse, PlanningContext, PlanSummary


def get_plan_summary(
    request: AgentRequest[PlanningContext], data: SyntheticData,
) -> AgentResponse[PlanSummary]:
    if request.action != "get_plan_summary":
        return AgentResponse[PlanSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="error", errors=[f"Unsupported action: {request.action}"],
        )
    result = data.get_plan(request.context.vessel_visit_id, request.context.plan_version)
    if result is None:
        return AgentResponse[PlanSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="not_found",
            errors=[f"Plan version {request.context.plan_version} does not exist for {request.context.vessel_visit_id}."],
        )
    plan, evidence = result
    return AgentResponse[PlanSummary](
        request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
        status="success", data=plan, evidence=evidence,
    )
