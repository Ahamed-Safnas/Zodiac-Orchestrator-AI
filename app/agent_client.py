"""Asynchronous contract-validated agent calls with per-agent retry records."""

import asyncio
from time import perf_counter
from typing import Any

import httpx
from pydantic import Field, ValidationError

from app.action_contracts import ACTION_CONTRACTS
from app.models.contracts import AgentRequest, AgentResponse, ContractModel
from app.registry import AgentConfig


class AgentAttempt(ContractModel):
    attempt: int
    retry: bool
    duration_seconds: float
    timed_out: bool = False
    http_status: int | None = None
    error: str | None = None


class AgentCallResult(ContractModel):
    agent_id: str
    action: str
    response: AgentResponse[Any] | None = None
    attempts: list[AgentAttempt] = Field(default_factory=list)
    error: str | None = None


class AgentClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def call(
        self, agent: AgentConfig, action: str, request_id: str, context: dict[str, Any],
    ) -> AgentCallResult:
        if action not in agent.capabilities.values():
            raise ValueError(f"Agent {agent.id} does not provide {action}")
        if action not in ACTION_CONTRACTS:
            raise ValueError(f"No contract registered for action {action}")
        contract = ACTION_CONTRACTS[action]
        request = AgentRequest[contract.context_model].model_validate({
            "request_id": request_id, "agent_id": agent.id, "action": action, "context": context,
        })
        response_model = AgentResponse[contract.data_model]
        result = AgentCallResult(agent_id=agent.id, action=action)

        for number in range(1, agent.max_retries + 2):
            start = perf_counter()
            attempt = AgentAttempt(attempt=number, retry=number > 1, duration_seconds=0)
            retryable = False
            try:
                async with asyncio.timeout(agent.timeout_seconds):
                    response = await self.http.post(
                        agent.endpoint, json=request.model_dump(mode="json"), timeout=agent.timeout_seconds,
                    )
                attempt.http_status = response.status_code
                if response.is_error:
                    attempt.error = f"HTTP {response.status_code}"
                    retryable = response.status_code in (502, 503, 504)
                else:
                    parsed = response_model.model_validate(response.json())
                    if parsed.request_id != request_id or parsed.agent_id != agent.id:
                        attempt.error = "Response request_id or agent_id does not match request"
                    else:
                        result.response = parsed
            except (TimeoutError, httpx.TimeoutException):
                attempt.timed_out = True
                attempt.error = f"Agent timed out after {agent.timeout_seconds:g}s"
                retryable = True
            except httpx.TransportError as exc:
                attempt.error = f"Transport error: {exc}"
                retryable = True
            except (ValidationError, ValueError) as exc:
                attempt.error = f"Invalid agent response: {exc}"
            finally:
                attempt.duration_seconds = perf_counter() - start
                result.attempts.append(attempt)

            if result.response is not None:
                result.error = None
                return result
            result.error = attempt.error
            if not retryable:
                break
        return result
