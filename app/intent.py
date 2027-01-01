"""Deterministic, configurable question classification."""

import re
import tomllib
from pathlib import Path

from pydantic import Field

from app.models.contracts import ContractModel


class IntentRule(ContractModel):
    intent: str = Field(min_length=1)
    capabilities: list[str] = Field(min_length=1)
    patterns: list[str] = Field(min_length=1)


class IntentConfig(ContractModel):
    rules: list[IntentRule] = Field(min_length=1)


class IntentHandler:
    def __init__(self, config: IntentConfig):
        self.rules = [
            (rule, [re.compile(pattern, re.IGNORECASE) for pattern in rule.patterns])
            for rule in config.rules
        ]

    @classmethod
    def from_file(cls, path: Path) -> "IntentHandler":
        with path.open("rb") as file:
            return cls(IntentConfig.model_validate(tomllib.load(file)))

    def classify(self, question: str) -> IntentRule | None:
        for rule, patterns in self.rules:
            if all(pattern.search(question) for pattern in patterns):
                return rule
        return None
