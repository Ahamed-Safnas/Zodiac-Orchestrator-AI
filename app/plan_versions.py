"""Resolve synthetic plan versions by numeric suffix, independent of timestamps."""

import re
from collections.abc import Iterable
from typing import Literal

_VERSION = re.compile(r"V([1-9][0-9]*)\Z")


def version_number(version: str) -> int:
    match = _VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"Invalid plan version {version!r}; expected V1, V2, ...")
    return int(match.group(1))


def resolve_plan_version(available: Iterable[str], requested: str = "latest") -> str | None:
    """Return the actual version, or None if the requested version is absent."""
    versions = set(available)
    for version in versions:
        version_number(version)
    if requested == "latest":
        return max(versions, key=version_number) if versions else None
    target = "V1" if requested == "original" else requested
    version_number(target)
    return target if target in versions else None


def select_planner_version(
    intent: Literal["planning", "plan_vs_actual"], requested: str = "latest",
) -> str:
    """Choose the selector sent to Planner; combined analysis always uses latest."""
    if intent == "plan_vs_actual":
        return "latest"
    if intent != "planning":
        raise ValueError(f"Unsupported planning intent: {intent}")
    if requested not in ("latest", "original"):
        version_number(requested)
    return requested
