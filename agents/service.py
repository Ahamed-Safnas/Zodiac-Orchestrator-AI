"""FastAPI mock agent service. Set AGENT_KIND and SYNTHETIC_DB to run it."""

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException

from agents.dispatcher import get_execution_summary
from agents.planner import get_plan_summary
from agents.yard import get_yard_status
from app.action_contracts import ACTION_CONTRACTS
from app.data_layer import SyntheticData
from app.models.contracts import AgentRequest, AgentResponse

_MOCKS = {
    "planner": ("vessel_planner", "get_plan_summary", get_plan_summary),
    "dispatcher": ("dispatcher", "get_execution_summary", get_execution_summary),
    "yard": ("yard", "get_yard_status", get_yard_status),
}


def create_agent_app(kind: str, database: Path, agent_id: str | None = None) -> FastAPI:
    if kind not in _MOCKS:
        raise ValueError(f"Unknown mock agent kind: {kind}")
    default_id, action, handler = _MOCKS[kind]
    identity = agent_id or default_id
    contract = ACTION_CONTRACTS[action]
    request_model = AgentRequest[contract.context_model]
    response_model = AgentResponse[contract.data_model]
    data = SyntheticData(database)
    service = FastAPI(title=f"Synthetic {kind} agent", version="0.1-mock")

    @service.get("/health")
    def health() -> dict[str, str]:
        if not data.database.is_file():
            raise HTTPException(status_code=503, detail="Synthetic database is not available")
        return {"status": "ok", "agent_id": identity}

    @service.post("/agent/execute", response_model=response_model)
    def execute(request: request_model) -> Any:
        if request.agent_id != identity:
            raise HTTPException(status_code=422, detail="Agent ID does not match this service")
        if request.action != action:
            raise HTTPException(status_code=400, detail=f"Unsupported action: {request.action}")
        return handler(request, data)

    return service


app = create_agent_app(
    os.environ.get("AGENT_KIND", "planner"),
    Path(os.environ.get("SYNTHETIC_DB", "data/synthetic.db")),
    os.environ.get("AGENT_ID"),
)
