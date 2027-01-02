"""Resolve, route and coordinate independent agent calls."""

import asyncio
import logging
import re
from uuid import uuid4

from pydantic import Field

from app.agent_client import AgentCallResult, AgentClient
from app.audit import AuditLogger
from app.feature.consolidator import ConsolidationResult, consolidate
from app.feature.event_relevance import EvidenceConfig
from app.feature.intent import IntentHandler
from app.models.contracts import AskRequest
from app.feature.plan_versions import select_planner_version
from app.registry import AgentRegistry
from app.feature.visit_resolver import VisitCandidate, VisitResolver

logger = logging.getLogger(__name__)


class OrchestrationResponse(ConsolidationResult):
    request_id: str
    audit_ref: str | None = None
    intent: str
    vessel_visit_id: str | None = None
    candidates: list[VisitCandidate] = Field(default_factory=list)
    agents_called: list[str] = Field(default_factory=list)
    agent_results: list[AgentCallResult] = Field(default_factory=list)


def requested_plan_version(request: AskRequest) -> str:
    if "plan_version" in request.model_fields_set:
        return request.plan_version
    match = re.search(r"\b(original(?:ly)?|latest|V[1-9][0-9]*)\b", request.question, re.IGNORECASE)
    if not match:
        return "latest"
    value = match.group(1)
    if value.lower() == "originally":
        return "original"
    return value.lower() if value.lower() in ("original", "latest") else value.upper()


class Orchestrator:
    def __init__(
        self, intents: IntentHandler, resolver: VisitResolver, registry: AgentRegistry, client: AgentClient,
        evidence: EvidenceConfig | None = None,
        *, audit: AuditLogger,
    ):
        self.intents = intents
        self.resolver = resolver
        self.registry = registry
        self.client = client
        self.evidence = evidence or EvidenceConfig()
        self.audit = audit

    async def ask(self, request: AskRequest) -> OrchestrationResponse:
        request_id = f"REQ-{uuid4().hex}"
        try:
            audit_ref = await asyncio.to_thread(self.audit.begin, request_id, request)
        except Exception:
            logger.exception("Could not start audit for %s", request_id)
            return OrchestrationResponse(
                request_id=request_id, status="failed", intent="unknown",
                summary="The request could not be recorded in the audit store.",
                issues=["Audit storage is unavailable."],
            )
        try:
            response = await self._ask(request_id, request)
        except asyncio.CancelledError:
            cancelled = OrchestrationResponse(
                request_id=request_id, audit_ref=audit_ref, status="failed", intent="unknown",
                summary="Request cancelled.", issues=["Orchestration was cancelled."],
            )
            try:
                await asyncio.shield(asyncio.to_thread(self.audit.finish, cancelled))
            except Exception:
                logger.exception("Could not finish cancelled audit for %s", request_id)
            raise
        except Exception:
            logger.exception("Orchestration failed for %s", request_id)
            response = OrchestrationResponse(
                request_id=request_id, status="failed", intent="unknown",
                summary="An orchestration error prevented a usable response.",
                issues=["Orchestration failed; consult service logs using the request ID."],
            )
        response.audit_ref = audit_ref
        try:
            await asyncio.to_thread(self.audit.finish, response)
        except Exception:
            logger.exception("Could not finish audit for %s", request_id)
            response.issues.append("The audit record could not be finalized.")
            if response.status == "completed":
                response.status = "partial"
        return response

    async def _ask(self, request_id: str, request: AskRequest) -> OrchestrationResponse:
        intent = self.intents.classify(request.question)
        if intent is None:
            return OrchestrationResponse(
                request_id=request_id, status="clarification_needed", intent="unknown",
                summary="Please ask about vessel planning, execution or a supported operational comparison.",
            )
        resolution = self.resolver.resolve(request)
        if resolution.vessel_visit_id is None:
            return OrchestrationResponse(
                request_id=request_id, status="clarification_needed", intent=intent.intent,
                candidates=resolution.candidates, summary=resolution.error or "Please specify a vessel visit.",
            )

        visit_id = resolution.vessel_visit_id
        try:
            routes = [(capability, *self.registry.for_capability(capability)) for capability in intent.capabilities]
        except KeyError as exc:
            return OrchestrationResponse(
                request_id=request_id, status="failed", intent=intent.intent, vessel_visit_id=visit_id,
                summary="A required capability is not configured.", issues=[str(exc)],
            )

        combined = "planning" in intent.capabilities and "execution" in intent.capabilities
        plan_selector = select_planner_version(
            "plan_vs_actual" if combined else "planning", requested_plan_version(request),
        )
        calls = []
        for capability, agent, action in routes:
            context = {"vessel_visit_id": visit_id}
            if capability == "planning":
                context["plan_version"] = plan_selector
            calls.append(self.client.call(agent, action, request_id, context))
        results = await asyncio.gather(*calls, return_exceptions=True)
        agent_results = []
        for (_, agent, action), result in zip(routes, results):
            if isinstance(result, Exception):
                result = AgentCallResult(agent_id=agent.id, action=action, error=str(result))
            if isinstance(result, BaseException):
                raise result
            agent_results.append(result)
        consolidated = consolidate(
            visit_id=visit_id, capabilities=intent.capabilities,
            calls=[(route[0], result) for route, result in zip(routes, agent_results)],
            question=request.question, plan_selector=plan_selector, lookback_hours=self.evidence.lookback_hours,
        )
        return OrchestrationResponse(
            **consolidated.model_dump(), request_id=request_id, intent=intent.intent, vessel_visit_id=visit_id,
            agents_called=[agent.id for _, agent, _ in routes], agent_results=agent_results,
        )
