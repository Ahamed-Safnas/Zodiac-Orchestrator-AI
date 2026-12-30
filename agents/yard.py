"""Optional Yard mock for demonstrating capability registration."""

from app.data_layer import SyntheticData
from app.models.contracts import AgentRequest, AgentResponse, VisitContext, YardSummary


def get_yard_status(
    request: AgentRequest[VisitContext], data: SyntheticData,
) -> AgentResponse[YardSummary]:
    if request.action != "get_yard_status":
        return AgentResponse[YardSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="error", errors=[f"Unsupported action: {request.action}"],
        )
    result = data.get_yard(request.context.vessel_visit_id)
    if result is None:
        return AgentResponse[YardSummary](
            request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
            status="not_found", errors=[f"No yard record for {request.context.vessel_visit_id}."],
        )
    yard, evidence = result
    return AgentResponse[YardSummary](
        request_id=request.request_id, agent_id=request.agent_id, agent_version="0.1-mock",
        status="success", data=yard, evidence=evidence,
    )
