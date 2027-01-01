"""Resolve, route and coordinate independent agent calls."""

import asyncio
import logging
import re
from uuid import uuid4

from pydantic import Field

from app.agent_client import AgentCallResult, AgentClient
from app.intent import IntentHandler
from app.models.contracts import AskRequest, ContractModel, OrchestrationStatus
from app.plan_versions import select_planner_version
from app.registry import AgentRegistry
from app.visit_resolver import VisitCandidate, VisitResolver

logger = logging.getLogger(__name__)


class OrchestrationResponse(ContractModel):
    request_id: str
    status: OrchestrationStatus
    intent: str
    vessel_visit_id: str | None = None
    candidates: list[VisitCandidate] = Field(default_factory=list)
    agents_called: list[str] = Field(default_factory=list)
    agent_results: list[AgentCallResult] = Field(default_factory=list)
    summary: str
    missing_evidence: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    review_required: bool = False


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
    ):
        self.intents = intents
        self.resolver = resolver
        self.registry = registry
        self.client = client

    async def ask(self, request: AskRequest) -> OrchestrationResponse:
        request_id = f"REQ-{uuid4().hex}"
        try:
            return await self._ask(request_id, request)
        except Exception:
            logger.exception("Orchestration failed for %s", request_id)
            return OrchestrationResponse(
                request_id=request_id, status="failed", intent="unknown",
                summary="An orchestration error prevented a usable response.",
                issues=["Orchestration failed; consult service logs using the request ID."],
            )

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
        calls = []
        for capability, agent, action in routes:
            context = {"vessel_visit_id": visit_id}
            if capability == "planning":
                context["plan_version"] = select_planner_version(
                    "plan_vs_actual" if combined else "planning", requested_plan_version(request),
                )
            calls.append(self.client.call(agent, action, request_id, context))
        results = await asyncio.gather(*calls, return_exceptions=True)
        response = OrchestrationResponse(
            request_id=request_id, status="completed", intent=intent.intent, vessel_visit_id=visit_id,
            agents_called=[agent.id for _, agent, _ in routes], summary="Agent results are available.",
        )
        usable = 0
        failures = 0
        for (capability, agent, _), result in zip(routes, results):
            if isinstance(result, Exception):
                response.issues.append(f"{agent.id}: {result}")
                failures += 1
                continue
            if isinstance(result, BaseException):
                raise result
            response.agent_results.append(result)
            if result.error:
                response.issues.append(f"{agent.id}: {result.error}")
                failures += 1
                continue
            reply = result.response
            if reply is None:
                failures += 1
                response.issues.append(f"{agent.id}: No response")
                continue
            if reply.data is not None and getattr(reply.data, "vessel_visit_id", None) != visit_id:
                response.conflicts.append(f"{agent.id}: Returned a different vessel visit ID.")
                continue
            if reply.status == "not_found":
                response.missing_evidence.append(capability)
                response.issues.extend(f"{agent.id}: {error}" for error in reply.errors)
            elif reply.status in ("success", "partial") and reply.data is not None:
                usable += 1
                if reply.status == "partial":
                    failures += 1
                    response.issues.append(f"{agent.id}: Partial response")
                response.issues.extend(f"{agent.id}: {error}" for error in reply.errors)
            else:
                failures += 1
                response.issues.extend(f"{agent.id}: {error}" for error in reply.errors or ["Agent returned an error"])

        if response.conflicts:
            response.status = "conflict"
            response.review_required = True
            response.summary = "Agent responses contain conflicting vessel identity information."
        elif response.missing_evidence or not usable:
            response.status = "insufficient_evidence"
            response.summary = "Required agent evidence is unavailable."
        elif failures:
            response.status = "partial"
            response.summary = "Some agent results are available with issues."
        return response
