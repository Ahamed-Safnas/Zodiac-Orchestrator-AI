"""Action schemas used to validate requests and responses at agent boundaries."""

from dataclasses import dataclass

from app.models.contracts import (
    ContractModel, ExecutionSummary, PlanningContext, PlanSummary, VisitContext, YardSummary,
)


@dataclass(frozen=True)
class ActionContract:
    context_model: type[ContractModel]
    data_model: type[ContractModel]


ACTION_CONTRACTS = {
    "get_plan_summary": ActionContract(PlanningContext, PlanSummary),
    "get_execution_summary": ActionContract(VisitContext, ExecutionSummary),
    "get_yard_status": ActionContract(VisitContext, YardSummary),
}
