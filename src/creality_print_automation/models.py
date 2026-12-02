"""Shared data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class InstallInfo:
    executable: Path
    version: str | None
    display_version: str | None
    data_dir: Path | None
    profiles_dir: Path | None
    resources_dir: Path | None
    preset_folder: str | None
    full_version: str | None = None
    build: int | None = None
    identity_status: str = "unknown"
    identity_reason: str | None = None
    version_sources: dict[str, str | None] = field(default_factory=dict)
    compatibility: str = "unsupported"
    compatibility_rule: str = "unclassified"
    compatibility_reason: str | None = None
    requires_probe: bool = True
    data_dir_match: str | None = None
    selection_reason: str | None = None
    manifest: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "executable": str(self.executable),
            "version": self.version,
            "display_version": self.display_version,
            "full_version": self.full_version,
            "build": self.build,
            "data_dir": str(self.data_dir) if self.data_dir else None,
            "profiles_dir": str(self.profiles_dir) if self.profiles_dir else None,
            "resources_dir": str(self.resources_dir) if self.resources_dir else None,
            "preset_folder": self.preset_folder,
            "identity": {
                "status": self.identity_status,
                "reason": self.identity_reason,
                "sources": self.version_sources,
            },
            "compatibility": {
                "status": self.compatibility,
                "rule": self.compatibility_rule,
                "reason": self.compatibility_reason,
                "requires_probe": self.requires_probe,
            },
            "data_dir_match": self.data_dir_match,
            "selection_reason": self.selection_reason,
            "manifest": self.manifest,
        }


@dataclass
class ResolvedProfile:
    kind: str
    name: str
    source_path: Path | None
    values: dict[str, Any]
    inheritance: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "source_path": str(self.source_path) if self.source_path else None,
            "inheritance": self.inheritance,
            "value_count": len(self.values),
        }


@dataclass
class ProfileContext:
    machine: ResolvedProfile | None
    process: ResolvedProfile | None
    filaments: list[ResolvedProfile]
    requested_machine: str | None
    requested_process: str | None
    requested_filaments: list[str]
    missing: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "requested_machine": self.requested_machine,
            "requested_process": self.requested_process,
            "requested_filaments": self.requested_filaments,
            "machine": self.machine.as_dict() if self.machine else None,
            "process": self.process.as_dict() if self.process else None,
            "filaments": [item.as_dict() for item in self.filaments],
            "missing": self.missing,
        }


@dataclass(frozen=True)
class ActivePresetNames:
    machine: str
    process: str
    filaments: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "machine": self.machine,
            "process": self.process,
            "filaments": self.filaments,
        }


@dataclass
class ProjectDocument:
    path: Path
    sha256: str
    settings: dict[str, Any]
    members: list[str]
    plate_numbers: list[int]
    plate_info: dict[str, Any] | None
    object_names: list[str]
    app_version: str | None = None
    client_version: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "sha256": self.sha256,
            "members": self.members,
            "plate_numbers": self.plate_numbers,
            "plate_info": self.plate_info,
            "object_names": self.object_names,
            "app_version": self.app_version,
            "client_version": self.client_version,
            "settings_count": len(self.settings),
            "settings": self.settings,
        }


@dataclass
class ChangeSet:
    schema_version: int
    overrides: dict[str, Any]
    assumptions: list[str] = field(default_factory=list)
    decision_summary: list[str] = field(default_factory=list)
    source: str | None = None
    algorithm: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "overrides": self.overrides,
            "assumptions": self.assumptions,
            "decision_summary": self.decision_summary,
            "source": self.source,
            "algorithm": self.algorithm,
        }


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    key: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.key:
            result["key"] = self.key
        if self.details:
            result["details"] = self.details
        return result


@dataclass
class ValidationReport:
    issues: list[Issue] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        if any(issue.severity == "error" for issue in self.issues):
            return "blocked"
        if any(issue.severity == "warning" for issue in self.issues):
            return "warning"
        return "pass"

    def add(
        self,
        severity: str,
        code: str,
        message: str,
        key: str | None = None,
        details: dict[str, Any] | None = None,
        **extra_details: Any,
    ) -> None:
        merged = dict(details or {})
        merged.update(extra_details)
        self.issues.append(Issue(severity, code, message, key, merged))

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issues": [issue.as_dict() for issue in self.issues],
            "checks": self.checks,
        }

