"""Common envelopes and action-specific synthetic agent data contracts."""

from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

Version = Annotated[str, Field(pattern=r"^V[1-9][0-9]*$")]
VersionSelector = Annotated[str, Field(pattern=r"^(latest|original|V[1-9][0-9]*)$")]
AgentStatus = Literal["success", "partial", "not_found", "error"]
OrchestrationStatus = Literal[
    "completed", "partial", "insufficient_evidence", "conflict", "failed",
    "clarification_needed",
]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceRef(ContractModel):
    source: str
    ref: str


class TimeWindow(ContractModel):
    start: datetime | None = None
    end: datetime | None = None


class VisitContext(ContractModel):
    vessel_visit_id: str = Field(min_length=1)


class PlanningContext(VisitContext):
    plan_version: VersionSelector = "latest"


ContextT = TypeVar("ContextT", bound=ContractModel)
DataT = TypeVar("DataT", bound=ContractModel)


class AgentRequest(ContractModel, Generic[ContextT]):
    request_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    context: ContextT


class AgentResponse(ContractModel, Generic[DataT]):
    request_id: str
    agent_id: str
    agent_version: str
    status: AgentStatus
    data: DataT | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_success_data(self) -> "AgentResponse[DataT]":
        if self.status == "success" and self.data is None:
            raise ValueError("Successful agent responses require data")
        return self


class PlannedStartAssertion(ContractModel):
    planned_start: datetime
    evidence: EvidenceRef


class PlanSummary(ContractModel):
    vessel_visit_id: str
    plan_version: Version
    created_at: datetime | None = None
    planned_window: TimeWindow
    planned_moves: int | None = None
    planned_hours: float | None = None
    planned_productivity_mph: float | None = None
    quay_cranes: int | None = None
    planned_start_assertions: list[PlannedStartAssertion] = Field(default_factory=list)


class EquipmentEvent(ContractModel):
    event_ref: str
    vessel_visit_id: str
    equipment_id: str | None = None
    event_type: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    duration_hours: float | None = None
    description: str | None = None
    source: str


class Delay(ContractModel):
    description: str
    duration_hours: float | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ExecutionSummary(ContractModel):
    vessel_visit_id: str
    actual_window: TimeWindow
    actual_moves: int | None = None
    actual_hours: float | None = None
    actual_productivity_mph: float | None = None
    quay_cranes: int | None = None
    executed_plan_version: Version | None = None
    equipment_events: list[EquipmentEvent] = Field(default_factory=list)
    delays: list[Delay] = Field(default_factory=list)


class YardSummary(ContractModel):
    vessel_visit_id: str
    yard_block: str | None = None
    containers_staged: int | None = None
    rehandles: int | None = None
    yard_occupancy_pct: float | None = None


class AskRequest(ContractModel):
    question: str = Field(min_length=1)
    vessel_visit_id: str | None = None
    vessel_name: str | None = None
    plan_version: VersionSelector = "latest"


class ReviewRecommendation(ContractModel):
    text: str
    review_required: Literal[True] = True
    evidence_refs: list[str] = Field(min_length=1)
