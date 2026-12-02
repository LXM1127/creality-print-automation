"""Creality Print version identity, compatibility policy, and 3MF metadata."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .errors import EnvironmentProblem

MANIFEST_SCHEMA_VERSION = 1
SUPPORTED_STATUSES = {"verified", "experimental", "unsupported"}
_VERSION_RE = re.compile(
    r"(?<!\d)(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?(?!\d)"
)
_SELECTOR_RE = re.compile(r"^\s*[vV]?(\d+(?:\.\d+){0,3})\s*$")


@dataclass(frozen=True)
class CrealityVersion:
    """A Creality Print base version with an optional build component."""

    major: int
    minor: int
    patch: int = 0
    build: int | None = None

    @property
    def base(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def full(self) -> str | None:
        return f"{self.base}.{self.build}" if self.build is not None else None

    @property
    def sort_key(self) -> tuple[int, int, int, int]:
        return (self.major, self.minor, self.patch, self.build or -1)

    def same_base(self, other: CrealityVersion) -> bool:
        return (self.major, self.minor, self.patch) == (
            other.major,
            other.minor,
            other.patch,
        )

    @classmethod
    def parse(cls, value: str | None) -> CrealityVersion | None:
        if not value:
            return None
        match = _VERSION_RE.search(str(value))
        if not match:
            return None
        build = int(match.group(4)) if match.group(4) is not None else None
        return cls(
            major=int(match.group(1)),
            minor=int(match.group(2)),
            patch=int(match.group(3) or 0),
            build=build,
        )


@dataclass(frozen=True)
class VersionSelector:
    parts: tuple[int, ...]
    text: str

    @classmethod
    def parse(cls, value: str) -> VersionSelector:
        match = _SELECTOR_RE.match(value)
        if not match:
            raise EnvironmentProblem(
                "invalid_creality_version_selector",
                f"Invalid Creality Print version selector: {value!r}.",
                details={"selector": value},
            )
        parts = tuple(int(item) for item in match.group(1).split("."))
        return cls(parts=parts, text=match.group(1))

    def matches(self, version: CrealityVersion | None) -> bool:
        if version is None:
            return False
        values = (version.major, version.minor, version.patch, version.build)
        if len(self.parts) > len(values):
            return False
        for expected, actual in zip(self.parts, values):
            if expected != actual:
                return False
        return True


@dataclass(frozen=True)
class VersionIdentity:
    version: CrealityVersion | None
    status: str
    reason: str
    sources: dict[str, str | None] = field(default_factory=dict)

    @property
    def base_version(self) -> str | None:
        return self.version.base if self.version else None

    @property
    def build(self) -> int | None:
        return self.version.build if self.version else None

    @property
    def full_version(self) -> str | None:
        return self.version.full if self.version else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "base_version": self.base_version,
            "build": self.build,
            "full_version": self.full_version,
            "status": self.status,
            "reason": self.reason,
            "sources": self.sources,
        }


def build_version_identity(
    *,
    registry_version: str | None,
    config_header: str | None,
    executable_build: int | None,
) -> VersionIdentity:
    """Combine independent version sources without guessing from folder names."""

    registry = CrealityVersion.parse(registry_version)
    config = CrealityVersion.parse(config_header)
    sources = {
        "registry_display_version": registry_version,
        "config_header_version": config.full if config else None,
        "executable_build": str(executable_build) if executable_build is not None else None,
    }

    if registry and config and not registry.same_base(config):
        return VersionIdentity(
            version=None,
            status="conflict",
            reason=(
                "The registry display version and Creality.conf header identify "
                "different Creality Print base versions."
            ),
            sources=sources,
        )

    base = registry or config
    if base is None:
        return VersionIdentity(
            version=None,
            status="unknown",
            reason="No registry display version or Creality.conf version was available.",
            sources=sources,
        )

    config_build = config.build if config else None
    if (
        config_build is not None
        and executable_build is not None
        and config_build != executable_build
    ):
        return VersionIdentity(
            version=None,
            status="conflict",
            reason=(
                "The Creality.conf build number and executable build number do not match."
            ),
            sources=sources,
        )

    build = config_build if config_build is not None else executable_build
    version = CrealityVersion(base.major, base.minor, base.patch, build)
    if build is None:
        return VersionIdentity(
            version=version,
            status="partial",
            reason=(
                "The base version is known, but the executable build number could not be "
                "confirmed."
            ),
            sources=sources,
        )
    return VersionIdentity(
        version=version,
        status="consistent",
        reason="Registry, configuration, and executable build evidence are consistent.",
        sources=sources,
    )


@dataclass(frozen=True)
class CompatibilityRule:
    id: str
    min: CrealityVersion
    max_exclusive: CrealityVersion
    status: str
    require_probe: bool
    verified_at: str | None
    evidence: list[str]

    def contains(self, version: CrealityVersion) -> bool:
        key = (version.major, version.minor, version.patch)
        return (
            (self.min.major, self.min.minor, self.min.patch)
            <= key
            < (self.max_exclusive.major, self.max_exclusive.minor, self.max_exclusive.patch)
        )


@dataclass(frozen=True)
class CompatibilityDecision:
    status: str
    rule_id: str
    reason: str
    requires_probe: bool
    verified_at: str | None = None
    evidence: list[str] = field(default_factory=list)

    @property
    def runnable(self) -> bool:
        return self.status in {"verified", "experimental"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "rule_id": self.rule_id,
            "reason": self.reason,
            "requires_probe": self.requires_probe,
            "verified_at": self.verified_at,
            "evidence": self.evidence,
        }


@dataclass(frozen=True)
class CompatibilityManifest:
    schema_version: int
    family: str
    supported_major: int
    reviewed_at: str
    digest: str
    rules: list[CompatibilityRule]

    def classify(self, identity: VersionIdentity) -> CompatibilityDecision:
        if identity.status == "conflict":
            return CompatibilityDecision(
                status="unsupported",
                rule_id="identity-conflict",
                reason=identity.reason,
                requires_probe=False,
            )
        if identity.version is None:
            return CompatibilityDecision(
                status="unsupported",
                rule_id="identity-unknown",
                reason=identity.reason,
                requires_probe=False,
            )
        for rule in self.rules:
            if rule.contains(identity.version):
                return CompatibilityDecision(
                    status=rule.status,
                    rule_id=rule.id,
                    reason=f"Matched compatibility rule {rule.id}.",
                    requires_probe=rule.require_probe,
                    verified_at=rule.verified_at,
                    evidence=list(rule.evidence),
                )
        return CompatibilityDecision(
            status="unsupported",
            rule_id="outside-supported-range",
            reason=(
                f"Creality Print {identity.base_version} is outside the supported "
                f"{self.supported_major}.x compatibility manifest."
            ),
            requires_probe=False,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "family": self.family,
            "supported_major": self.supported_major,
            "reviewed_at": self.reviewed_at,
            "digest": self.digest,
        }


@lru_cache(maxsize=1)
def load_compatibility_manifest() -> CompatibilityManifest:
    try:
        raw = (
            files("creality_print_automation")
            .joinpath("data/compatibility.json")
            .read_text(encoding="utf-8")
        )
        payload = json.loads(raw)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise EnvironmentProblem(
            "compatibility_manifest_invalid",
            f"The packaged Creality Print compatibility manifest cannot be read: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise EnvironmentProblem(
            "compatibility_manifest_invalid",
            "The compatibility manifest must contain a JSON object.",
        )
    if payload.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise EnvironmentProblem(
            "compatibility_manifest_invalid",
            "The compatibility manifest schema version is not supported.",
            details={"schema_version": payload.get("schema_version")},
        )
    rules: list[CompatibilityRule] = []
    for item in payload.get("rules", []):
        minimum = CrealityVersion.parse(str(item.get("min", "")))
        maximum = CrealityVersion.parse(str(item.get("max_exclusive", "")))
        status = str(item.get("status", ""))
        if minimum is None or maximum is None or status not in SUPPORTED_STATUSES:
            raise EnvironmentProblem(
                "compatibility_manifest_invalid",
                "A compatibility rule has an invalid range or status.",
                details={"rule": item},
            )
        rules.append(
            CompatibilityRule(
                id=str(item.get("id", "")),
                min=minimum,
                max_exclusive=maximum,
                status=status,
                require_probe=bool(item.get("require_probe", status == "experimental")),
                verified_at=(
                    str(item["verified_at"]) if item.get("verified_at") is not None else None
                ),
                evidence=[str(entry) for entry in item.get("evidence", [])],
            )
        )
    if not rules:
        raise EnvironmentProblem(
            "compatibility_manifest_invalid",
            "The compatibility manifest does not contain any rules.",
        )
    return CompatibilityManifest(
        schema_version=MANIFEST_SCHEMA_VERSION,
        family=str(payload.get("family", "Creality Print")),
        supported_major=int(payload.get("supported_major", 7)),
        reviewed_at=str(payload.get("reviewed_at", "")),
        digest=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        rules=rules,
    )


@dataclass(frozen=True)
class ProjectVersionMetadata:
    app_version: str
    client_version: str

    def as_dict(self) -> dict[str, str]:
        return {
            "app_version": self.app_version,
            "client_version": self.client_version,
        }


def project_metadata_for_identity(identity: VersionIdentity) -> ProjectVersionMetadata:
    version = identity.version
    if identity.status != "consistent" or version is None or version.build is None:
        raise EnvironmentProblem(
            "incomplete_version_metadata",
            "A complete Creality Print version and build number are required to generate a 3MF project.",
            details={"identity": identity.as_dict()},
        )
    return ProjectVersionMetadata(
        app_version=version.full or version.base,
        client_version=(
            f"{version.major:02d}.{version.minor:02d}."
            f"{version.patch:02d}.{version.build:04d}"
        ),
    )
