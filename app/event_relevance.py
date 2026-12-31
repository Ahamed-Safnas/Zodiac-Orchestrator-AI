"""Classify visit-linked events using the actual vessel window."""

from datetime import timedelta
from pathlib import Path
import tomllib

from pydantic import Field

from app.models.contracts import ContractModel, EquipmentEvent, TimeWindow


class EvidenceConfig(ContractModel):
    lookback_hours: float = Field(default=12, ge=0, allow_inf_nan=False)

    @classmethod
    def from_file(cls, path: Path) -> "EvidenceConfig":
        with path.open("rb") as file:
            return cls.model_validate(tomllib.load(file))


class PreVisitContext(ContractModel):
    event: EquipmentEvent
    note: str = "The relationship to the visit outcome is unconfirmed."


class EventClassification(ContractModel):
    in_window: list[EquipmentEvent] = Field(default_factory=list)
    pre_visit: list[PreVisitContext] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


def classify_events(
    events: list[EquipmentEvent], window: TimeWindow, visit_id: str, lookback_hours: float,
) -> EventClassification:
    result = EventClassification()
    if window.start is None or window.end is None:
        if events:
            result.issues.append("Events cannot be classified without a complete actual window.")
        return result
    try:
        if window.end <= window.start:
            result.issues.append("Events cannot be classified using an invalid actual window.")
            return result
        earliest = window.start - timedelta(hours=lookback_hours)
    except (TypeError, OverflowError):
        result.issues.append("Actual window timestamps are incompatible.")
        return result

    for event in events:
        # The supplied data links events directly to visits. Resource identity alone
        # cannot establish an assignment without a resource-assignment record.
        if event.vessel_visit_id != visit_id:
            result.issues.append(f"{event.event_ref}: Event is linked to a different visit.")
            continue
        start, end = event.start_time, event.end_time
        if start is None or end is None:
            result.issues.append(f"{event.event_ref}: Event timestamps are incomplete.")
            continue
        try:
            if end < start:
                result.issues.append(f"{event.event_ref}: Event ends before it starts.")
            elif (start < window.end and end > window.start) or (
                start == end and window.start <= start < window.end
            ):
                result.in_window.append(event)
            elif lookback_hours > 0 and end <= window.start and (
                end > earliest or (start == end == earliest)
            ):
                result.pre_visit.append(PreVisitContext(event=event))
        except TypeError:
            result.issues.append(f"{event.event_ref}: Event and visit timestamps are incompatible.")
    return result
