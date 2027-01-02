"""FastAPI entry point for the orchestration service."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request

from app.agent_client import AgentClient
from app.audit import AuditLogger, AuditRecord
from app.feature.consolidator import WindowComparison
from app.data_layer import SyntheticData
from app.feature.event_relevance import EvidenceConfig
from app.feature.intent import IntentHandler
from app.models.contracts import AskRequest, ContractModel, OrchestrationStatus
from app.orchestrator import OrchestrationResponse, Orchestrator
from app.registry import AgentRegistry
from app.response_snapshots import initialize_snapshots, save_snapshot
from app.feature.visit_resolver import VisitResolver

ROOT = Path(__file__).resolve().parents[1]


class PublicMetric(ContractModel):
    metric: str
    planned: float
    actual: float
    difference_pct: float | None


class PublicObservation(ContractModel):
    observation: str
    source_agent: Literal["dispatcher"] = "dispatcher"
    evidence: str


class PublicResponse(ContractModel):
    request_id: str
    status: OrchestrationStatus
    intent: str
    agents_called: list[str]
    summary: str
    time_windows: WindowComparison | None
    findings: list[PublicMetric | PublicObservation]
    possible_causes: list[str]
    confidence_note: str | None
    recommendation: str | None
    missing_evidence: list[str]
    conflicts: list[str]
    review_required: bool
    audit_ref: str | None


def format_response(response: OrchestrationResponse) -> PublicResponse:
    findings: list[PublicMetric | PublicObservation] = [
        PublicMetric(metric=finding.metric, planned=finding.planned, actual=finding.actual,
                     difference_pct=finding.difference_pct)
        for finding in response.findings
    ]
    findings.extend(
        PublicObservation(observation=event.description or event.event_type or event.event_ref,
                          evidence=event.event_ref)
        for event in response.in_window_events
    )
    return PublicResponse(
        request_id=response.request_id, status=response.status, intent=response.intent,
        agents_called=response.agents_called, summary=response.summary, time_windows=response.time_windows,
        findings=findings, possible_causes=[cause.description for cause in response.possible_causes],
        confidence_note="Cause is supported by synthetic event data; not validated." if response.possible_causes else None,
        recommendation=response.recommendations[0].text if response.recommendations else None,
        missing_evidence=response.missing_evidence, conflicts=response.conflicts,
        review_required=response.review_required, audit_ref=response.audit_ref,
    )


def create_app(
    database: Path, registry_path: Path, intents_path: Path,
    transport: httpx.AsyncBaseTransport | None = None,
    evidence_path: Path | None = None,
    audit_path: Path | None = None,
) -> FastAPI:
    registry = AgentRegistry.from_file(registry_path)
    intents = IntentHandler.from_file(intents_path)
    data = SyntheticData(database)
    evidence = EvidenceConfig.from_file(evidence_path or ROOT / "config" / "evidence.toml")
    audit_database = audit_path or database.parent / "audit.db"
    protected_databases = {
        database.resolve(), (database.parent / "orchestrator_test.db").resolve(),
        (ROOT / "data" / "orchestrator_test.db").resolve(),
    }
    if audit_database.resolve() in protected_databases:
        raise ValueError("Audit storage must be separate from the synthetic databases")
    audit = AuditLogger(audit_database)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        await asyncio.to_thread(audit.initialize)
        await asyncio.to_thread(initialize_snapshots, audit_database)
        async with httpx.AsyncClient(transport=transport) as http:
            application.state.orchestrator = Orchestrator(
                intents, VisitResolver(data), registry, AgentClient(http), evidence, audit=audit,
            )
            yield

    application = FastAPI(title="Zodiac AI Orchestrator", version="0.5.0", lifespan=lifespan)

    @application.get("/health")
    async def health() -> dict[str, str]:
        if not data.database.is_file():
            raise HTTPException(status_code=503, detail="Synthetic database is not available")
        return {"status": "ok"}

    @application.post("/orchestrator/ask", response_model=PublicResponse)
    async def ask(body: AskRequest, request: Request) -> PublicResponse:
        response = await request.app.state.orchestrator.ask(body)
        if response.audit_ref is not None:
            await asyncio.to_thread(save_snapshot, audit_database, response)
        return format_response(response)

    @application.get("/audit/{request_id}", response_model=AuditRecord)
    async def get_audit(request_id: str) -> AuditRecord:
        record = await asyncio.to_thread(audit.get, request_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Audit request not found")
        return record

    return application


app = create_app(
    Path(os.environ.get("SYNTHETIC_DB", str(ROOT / "data" / "synthetic.db"))),
    Path(os.environ.get("AGENT_REGISTRY", str(ROOT / "config" / "agents.toml"))),
    Path(os.environ.get("INTENT_CONFIG", str(ROOT / "config" / "intents.toml"))),
    evidence_path=Path(os.environ.get("EVIDENCE_CONFIG", str(ROOT / "config" / "evidence.toml"))),
    audit_path=Path(os.environ.get("AUDIT_DB", str(ROOT / "data" / "audit.db"))),
)
