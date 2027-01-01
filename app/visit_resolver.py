"""Resolve visit IDs using explicit IDs or exact synthetic vessel names."""

import re

from pydantic import Field

from app.data_layer import SyntheticData
from app.models.contracts import AskRequest, ContractModel


class VisitCandidate(ContractModel):
    vessel_visit_id: str
    vessel_name: str


class VisitResolution(ContractModel):
    vessel_visit_id: str | None = None
    candidates: list[VisitCandidate] = Field(default_factory=list)
    error: str | None = None


class VisitResolver:
    def __init__(self, data: SyntheticData):
        self.data = data

    def resolve(self, request: AskRequest) -> VisitResolution:
        visits = self.data.list_visits()
        if request.vessel_visit_id is not None:
            visit_id = request.vessel_visit_id.strip()
            if any(available_id == visit_id for available_id, _ in visits):
                return VisitResolution(vessel_visit_id=visit_id)
            return VisitResolution(error=f"Unknown vessel_visit_id: {visit_id}")

        if request.vessel_name and request.vessel_name.strip():
            name = request.vessel_name.strip().casefold()
            matches = [(visit_id, vessel) for visit_id, vessel in visits if vessel.casefold() == name]
        else:
            names = {
                vessel.casefold() for _, vessel in visits
                if re.search(r"(?<![\w-])" + re.escape(vessel) + r"(?![\w-])", request.question, re.IGNORECASE)
            }
            matches = [(visit_id, vessel) for visit_id, vessel in visits if vessel.casefold() in names]

        if len(matches) == 1:
            return VisitResolution(vessel_visit_id=matches[0][0])
        candidates = [VisitCandidate(vessel_visit_id=visit_id, vessel_name=name) for visit_id, name in matches]
        if candidates:
            return VisitResolution(candidates=candidates, error="Multiple visits match. Specify a vessel_visit_id.")
        return VisitResolution(error="No matching vessel visit found. Specify a vessel_visit_id or vessel name.")
