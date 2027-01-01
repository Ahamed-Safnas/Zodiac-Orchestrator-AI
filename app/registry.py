"""Load capability routing and per-agent execution settings from TOML."""

import tomllib
from pathlib import Path

from pydantic import Field, HttpUrl, field_validator, model_validator

from app.models.contracts import ContractModel


class AgentConfig(ContractModel):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    endpoint: str
    capabilities: dict[str, str] = Field(min_length=1)
    timeout_seconds: float = Field(gt=0, allow_inf_nan=False)
    max_retries: int = Field(default=1, ge=1, le=1)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        HttpUrl(value)
        return value


class RegistryConfig(ContractModel):
    agents: list[AgentConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_routes(self) -> "RegistryConfig":
        ids: set[str] = set()
        capabilities: set[str] = set()
        for agent in self.agents:
            if agent.id in ids:
                raise ValueError(f"Duplicate agent ID: {agent.id}")
            ids.add(agent.id)
            for capability in agent.capabilities:
                if capability in capabilities:
                    raise ValueError(f"Multiple agents registered for capability: {capability}")
                capabilities.add(capability)
        return self


class AgentRegistry:
    def __init__(self, config: RegistryConfig):
        self._routes = {
            capability: agent for agent in config.agents for capability in agent.capabilities
        }

    @classmethod
    def from_file(cls, path: Path) -> "AgentRegistry":
        with path.open("rb") as file:
            return cls(RegistryConfig.model_validate(tomllib.load(file)))

    def for_capability(self, capability: str) -> tuple[AgentConfig, str]:
        try:
            agent = self._routes[capability]
        except KeyError:
            raise KeyError(f"No agent registered for capability {capability!r}") from None
        return agent, agent.capabilities[capability]
