"""FastAPI entry point for the orchestration service."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request

from app.agent_client import AgentClient
from app.data_layer import SyntheticData
from app.intent import IntentHandler
from app.models.contracts import AskRequest
from app.orchestrator import OrchestrationResponse, Orchestrator
from app.registry import AgentRegistry
from app.visit_resolver import VisitResolver

ROOT = Path(__file__).resolve().parents[1]


def create_app(
    database: Path, registry_path: Path, intents_path: Path,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    registry = AgentRegistry.from_file(registry_path)
    intents = IntentHandler.from_file(intents_path)
    data = SyntheticData(database)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with httpx.AsyncClient(transport=transport) as http:
            application.state.orchestrator = Orchestrator(intents, VisitResolver(data), registry, AgentClient(http))
            yield

    application = FastAPI(title="Zodiac AI Orchestrator", version="0.3.0", lifespan=lifespan)

    @application.get("/health")
    async def health() -> dict[str, str]:
        if not data.database.is_file():
            raise HTTPException(status_code=503, detail="Synthetic database is not available")
        return {"status": "ok"}

    @application.post("/orchestrator/ask", response_model=OrchestrationResponse)
    async def ask(body: AskRequest, request: Request) -> OrchestrationResponse:
        return await request.app.state.orchestrator.ask(body)

    return application


app = create_app(
    Path(os.environ.get("SYNTHETIC_DB", str(ROOT / "data" / "synthetic.db"))),
    Path(os.environ.get("AGENT_REGISTRY", str(ROOT / "config" / "agents.toml"))),
    Path(os.environ.get("INTENT_CONFIG", str(ROOT / "config" / "intents.toml"))),
)
