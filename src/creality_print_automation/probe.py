"""Runtime compatibility probes and reusable probe cache."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .archive import inspect_project, sha256_file, write_json_atomic
from .discovery import (
    build_project_settings_from_profiles,
    resolve_active_profiles,
)
from .errors import CrprintError, EnvironmentProblem
from .mesh_formats import convert_mesh_to_project
from .models import InstallInfo
from .runner import SliceResult, slice_project
from .validation import validate_gcode
from .versioning import (
    CrealityVersion,
    ProjectVersionMetadata,
    load_compatibility_manifest,
)

PROBE_SCHEMA_VERSION = 1
REQUIRED_SETTING_KEYS = {
    "enable_support",
    "support_type",
    "support_threshold_angle",
    "sparse_infill_density",
    "sparse_infill_pattern",
    "wall_loops",
    "layer_height",
    "outer_wall_speed",
    "inner_wall_speed",
    "different_settings_to_system",
}

_CUBE_VERTICES = [
    (0.0, 0.0, 0.0),
    (10.0, 0.0, 0.0),
    (10.0, 10.0, 0.0),
    (0.0, 10.0, 0.0),
    (0.0, 0.0, 10.0),
    (10.0, 0.0, 10.0),
    (10.0, 10.0, 10.0),
    (0.0, 10.0, 10.0),
]
_CUBE_TRIANGLES = [
    (0, 2, 1),
    (0, 3, 2),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (1, 2, 6),
    (1, 6, 5),
    (2, 3, 7),
    (2, 7, 6),
    (3, 0, 4),
    (3, 4, 7),
]


@dataclass
class ProbeReport:
    install: InstallInfo
    fingerprint: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    cache_hit: bool = False
    started_at: str = ""
    finished_at: str = ""

    @property
    def status(self) -> str:
        statuses = {str(item["status"]) for item in self.checks}
        if "error" in statuses:
            return "blocked"
        if "warning" in statuses:
            return "warning"
        return "pass"

    def add(
        self,
        code: str,
        status: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.checks.append(
            {
                "code": code,
                "status": status,
                "message": message,
                "details": details or {},
            }
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "schema_version": PROBE_SCHEMA_VERSION,
            "cache_hit": self.cache_hit,
            "fingerprint": self.fingerprint,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "install": self.install.as_dict(),
            "checks": self.checks,
        }


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha256_if_file(path: Path | None) -> str | None:
    if not path or not path.is_file():
        return None
    return sha256_file(path)


def probe_fingerprint(install: InstallInfo) -> str:
    """Fingerprint every input that can invalidate an experimental result."""

    process_template = (
        install.resources_dir
        / "profiles_template"
        / "Template"
        / "process"
        / "process template.json"
        if install.resources_dir
        else None
    )
    ui_config = (
        install.resources_dir / "images" / "process" / "ProcessConfig.json"
        if install.resources_dir
        else None
    )
    payload = {
        "schema_version": PROBE_SCHEMA_VERSION,
        "executable": str(install.executable),
        "executable_sha256": _sha256_if_file(install.executable),
        "full_version": install.full_version,
        "identity_status": install.identity_status,
        "compatibility": install.compatibility,
        "data_dir": str(install.data_dir) if install.data_dir else None,
        "config_sha256": _sha256_if_file(
            install.data_dir / "Creality.conf" if install.data_dir else None
        ),
        "process_template_sha256": _sha256_if_file(process_template),
        "ui_config_sha256": _sha256_if_file(ui_config),
        "manifest_digest": install.manifest.get("digest"),
        "manifest": load_compatibility_manifest().summary(),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _cache_dir(explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    configured = os.environ.get("CREALITY_PRINT_PROBE_CACHE")
    if configured:
        return Path(configured).expanduser().resolve()
    local = os.environ.get("LOCALAPPDATA")
    root = Path(local) if local else Path.home() / ".cache"
    return root / "creality-print-automation" / "probe-cache"


def _load_cached_report(cache_dir: Path, fingerprint: str) -> dict[str, Any] | None:
    path = cache_dir / f"{fingerprint}.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        payload.get("schema_version") != PROBE_SCHEMA_VERSION
        or payload.get("fingerprint") != fingerprint
        or payload.get("status") not in {"pass", "warning"}
    ):
        return None
    payload["cache_hit"] = True
    return payload


def _write_probe_stl(path: Path) -> None:
    with path.open("wb") as stream:
        stream.write(b"crprint-auto compatibility probe".ljust(80, b"\0"))
        stream.write(struct.pack("<I", len(_CUBE_TRIANGLES)))
        for indices in _CUBE_TRIANGLES:
            a, b, c = (_CUBE_VERTICES[index] for index in indices)
            stream.write(
                struct.pack(
                    "<12fH",
                    0.0,
                    0.0,
                    0.0,
                    *a,
                    *b,
                    *c,
                    0,
                )
            )


def _metadata_for_install(install: InstallInfo) -> ProjectVersionMetadata:
    version = CrealityVersion.parse(install.full_version)
    if (
        install.identity_status != "consistent"
        or version is None
        or version.build is None
    ):
        raise EnvironmentProblem(
            "incomplete_version_metadata",
            "The runtime probe requires a complete version and build number.",
            details={"install": install.as_dict()},
        )
    return ProjectVersionMetadata(
        app_version=version.full or version.base,
        client_version=(
            f"{version.major:02d}.{version.minor:02d}."
            f"{version.patch:02d}.{version.build:04d}"
        ),
    )


def _run_probe(
    install: InstallInfo,
    *,
    fingerprint: str,
    timeout_seconds: int,
    slicer: Callable[..., SliceResult],
) -> ProbeReport:
    report = ProbeReport(
        install=install,
        fingerprint=fingerprint,
        started_at=_utc_now(),
    )
    if install.identity_status != "consistent":
        report.add(
            "version_identity",
            "error",
            install.identity_reason or "Creality Print identity is not consistent.",
            install.version_sources,
        )
    else:
        report.add(
            "version_identity",
            "pass",
            f"Identified Creality Print {install.full_version}.",
        )

    if install.compatibility not in {"verified", "experimental"}:
        report.add(
            "compatibility_status",
            "error",
            install.compatibility_reason or "This Creality Print version is unsupported.",
            {"status": install.compatibility},
        )
        report.finished_at = _utc_now()
        return report
    report.add(
        "compatibility_status",
        "pass",
        f"Compatibility status is {install.compatibility}.",
    )

    if install.data_dir_match not in {"exact", "manual_exact"}:
        report.add(
            "data_directory",
            "error",
            "Creality Print data directory does not match the selected application version.",
            {"match": install.data_dir_match, "data_dir": str(install.data_dir)},
        )
    elif install.data_dir and (install.data_dir / "Creality.conf").is_file():
        report.add("data_directory", "pass", "Version-matched data directory found.")
    else:
        report.add(
            "data_directory",
            "error",
            "Creality Print data directory is missing or incomplete.",
        )

    if not install.resources_dir:
        report.add("resources_layout", "error", "Creality Print resources were not found.")
    else:
        process_template = (
            install.resources_dir
            / "profiles_template"
            / "Template"
            / "process"
            / "process template.json"
        )
        ui_config = install.resources_dir / "images" / "process" / "ProcessConfig.json"
        missing = [
            str(path)
            for path in (process_template, ui_config)
            if not path.is_file()
        ]
        if missing:
            report.add(
                "resources_layout",
                "warning",
                "Optional process configuration resources are missing; setting discovery may be narrower.",
                {"missing": missing},
            )
        else:
            report.add("resources_layout", "pass", "Required profile resources were found.")

    try:
        names, profiles = resolve_active_profiles(install)
        report.add(
            "active_profiles",
            "pass",
            "Active machine, process, and filament profiles resolved.",
            {
                "machine": names.machine,
                "process": names.process,
                "filaments": names.filaments,
            },
        )
        settings = build_project_settings_from_profiles(names, profiles)
        missing_settings = sorted(REQUIRED_SETTING_KEYS - set(settings))
        if missing_settings:
            report.add(
                "settings_schema",
                "error",
                "The active profile does not expose settings required by this automation.",
                {"missing": missing_settings},
            )
        else:
            report.add(
                "settings_schema",
                "pass",
                "Support, shell, infill, speed, and UI-difference fields are present.",
            )
        metadata = _metadata_for_install(install)
    except CrprintError as exc:
        report.add(
            "runtime_configuration",
            "error",
            exc.message,
            {"code": exc.code, **exc.details},
        )
        report.finished_at = _utc_now()
        return report

    with tempfile.TemporaryDirectory(prefix="crprint-probe-") as temporary:
        work = Path(temporary)
        source = work / "probe.stl"
        project_path = work / "probe.3mf"
        slice_dir = work / "slice"
        _write_probe_stl(source)
        try:
            conversion = convert_mesh_to_project(
                source,
                project_path,
                settings,
                version_metadata=metadata,
                orientation_mode="preserve",
            )
            project = inspect_project(project_path)
            if project.app_version != metadata.app_version:
                raise EnvironmentProblem(
                    "generated_project_metadata_mismatch",
                    "Generated 3MF application metadata does not match the selected version.",
                    details={
                        "expected": metadata.app_version,
                        "actual": project.app_version,
                    },
                )
            if project.client_version != metadata.client_version:
                raise EnvironmentProblem(
                    "generated_project_metadata_mismatch",
                    "Generated 3MF client metadata does not match the selected version.",
                    details={
                        "expected": metadata.client_version,
                        "actual": project.client_version,
                    },
                )
            report.add(
                "generated_project_readback",
                "pass",
                "Generated 3MF metadata and project settings round-tripped.",
                {
                    "app_version": project.app_version,
                    "client_version": project.client_version,
                    "triangle_count": conversion["triangle_count"],
                },
            )
        except CrprintError as exc:
            report.add(
                "generated_project_readback",
                "error",
                exc.message,
                {"code": exc.code, **exc.details},
            )
            report.finished_at = _utc_now()
            return report

        try:
            slice_result = slicer(
                install,
                project_path,
                slice_dir,
                timeout_seconds=timeout_seconds,
            )
            report.add(
                "headless_slice",
                "pass",
                "Creality Print produced G-code through its headless CLI.",
                {
                    "exit_code": slice_result.exit_code,
                    "elapsed_seconds": round(slice_result.elapsed_seconds, 3),
                    "gcode": str(slice_result.gcode_path),
                },
            )
            validation = validate_gcode(
                slice_result.gcode_path,
                {},
                project.settings,
            )
            if validation.status == "blocked":
                report.add(
                    "gcode_readback",
                    "error",
                    "Generated G-code did not pass the runtime compatibility checks.",
                    validation.as_dict(),
                )
            elif validation.status == "warning":
                report.add(
                    "gcode_readback",
                    "warning",
                    "Generated G-code passed with compatibility warnings.",
                    validation.as_dict(),
                )
            else:
                report.add(
                    "gcode_readback",
                    "pass",
                    "Generated G-code passed size, extrusion, start-command, and setting checks.",
                    validation.checks,
                )
        except CrprintError as exc:
            report.add(
                "headless_slice",
                "error",
                exc.message,
                {"code": exc.code, **exc.details},
            )

    report.finished_at = _utc_now()
    return report


def probe_install(
    install: InstallInfo,
    *,
    refresh: bool = False,
    timeout_seconds: int = 180,
    cache_dir: str | Path | None = None,
    slicer: Callable[..., SliceResult] = slice_project,
) -> dict[str, Any]:
    """Run or load a cached runtime probe for one installation."""

    fingerprint = probe_fingerprint(install)
    destination = _cache_dir(cache_dir)
    if not refresh:
        cached = _load_cached_report(destination, fingerprint)
        if cached is not None:
            return cached

    report = _run_probe(
        install,
        fingerprint=fingerprint,
        timeout_seconds=timeout_seconds,
        slicer=slicer,
    )
    payload = report.as_dict()
    write_json_atomic(destination / f"{fingerprint}.json", payload)
    return payload


def require_runtime_probe(
    install: InstallInfo,
    *,
    refresh: bool = False,
    timeout_seconds: int = 180,
    cache_dir: str | Path | None = None,
) -> dict[str, Any] | None:
    """Block experimental installations unless their complete probe passes."""

    if install.compatibility == "verified":
        return None
    if install.compatibility != "experimental":
        raise EnvironmentProblem(
            "unsupported_creality_print_version",
            install.compatibility_reason or "This Creality Print version is unsupported.",
            details={"install": install.as_dict()},
        )
    report = probe_install(
        install,
        refresh=refresh,
        timeout_seconds=timeout_seconds,
        cache_dir=cache_dir,
    )
    if report["status"] == "blocked":
        raise EnvironmentProblem(
            "experimental_probe_failed",
            "The experimental Creality Print version did not pass the runtime probe.",
            details={"probe": report, "install": install.as_dict()},
        )
    return report
