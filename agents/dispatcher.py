"""Dispatcher action handler for synthetic execution records."""

from app.data_layer import SyntheticData
from app.models.contracts import AgentRequest, AgentResponse, ExecutionSummary, VisitContext


def get_execution_summary(
    request: AgentRequest[VisitContext], data: SyntheticData,
) -> AgentResponse[ExecutionSummary]:
    if request.action != "get_execution_summary":
        return AgentResponse[ExecutionSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="error", errors=[f"Unsupported action: {request.action}"],
        )
    result = data.get_execution(request.context.vessel_visit_id)
    if result is None:
        return AgentResponse[ExecutionSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="not_found", errors=[f"No execution record for {request.context.vessel_visit_id}."],
        )
    execution, evidence = result
    return AgentResponse[ExecutionSummary](
        request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
        status="success", data=execution, evidence=evidence,
    )
