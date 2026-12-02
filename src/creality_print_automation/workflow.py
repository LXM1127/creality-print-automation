"""End-to-end inspection, configuration, slicing, and revision workflow."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .adaptive import PRINT_GOALS, recommend_print_settings
from .archive import (
    inspect_project,
    patch_project_settings,
    sha256_file,
    write_json_atomic,
)
from .discovery import (
    build_project_settings_from_profiles,
    collect_known_keys,
    discover_install,
    discover_installations,
    resolve_active_profiles,
    resolve_project_profiles,
)
from .errors import (
    CrprintError,
    EnvironmentProblem,
    RiskConfirmationRequired,
    ValidationBlocked,
)
from .geometry import analyze_geometry
from .mesh_formats import convert_mesh_to_project_bundle
from .models import (
    ChangeSet,
    InstallInfo,
    ProfileContext,
    ProjectDocument,
    ValidationReport,
)
from .probe import probe_install, require_runtime_probe
from .runner import SliceResult, slice_project
from .settings import (
    add_ui_difference_annotation,
    apply_overrides,
    build_change_evidence,
    load_change_set,
    merge_override_layers,
    normalize_overrides,
    risk_token,
    risky_changes,
)
from .validation import validate_configuration, validate_gcode
from .versioning import (
    CrealityVersion,
    ProjectVersionMetadata,
    VersionIdentity,
    project_metadata_for_identity,
)
from .visual import (
    assess_visual_review,
    render_orientation_review,
    validate_visual_review,
)

JOB_SCHEMA_VERSION = 1
SUPPORTED_INPUT_SUFFIXES = {".3mf", ".stl", ".obj", ".step", ".stp"}


@dataclass(frozen=True)
class PreparedSource:
    source_path: Path
    source_format: str
    source_sha256: str
    base_3mf: Path
    output_stem: str
    project: ProjectDocument
    install: InstallInfo
    profiles: ProfileContext
    known_keys: set[str]
    geometry: dict[str, Any]
    conversion: dict[str, Any] | None
    probe: dict[str, Any] | None = None
    version_metadata: ProjectVersionMetadata | None = None
    metadata_policy: str = "preserved"
    warnings: list[str] = field(default_factory=list)
    visual_review: dict[str, Any] = field(default_factory=dict)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _safe_id(stem: str, source_hash: str) -> str:
    stem = "".join(
        character if character.isalnum() or character in {"-", "_"} else "-"
        for character in stem
    ).strip("-_")
    return f"{stem or 'print-job'}-{source_hash[:8]}"


def _safe_job_id(project: ProjectDocument) -> str:
    return _safe_id(project.path.stem, project.sha256)


def default_output_dir(project: ProjectDocument) -> Path:
    return Path.cwd() / "outputs" / "creality-print" / _safe_job_id(project)


def default_output_dir_for_source(source: Path, source_hash: str) -> Path:
    return Path.cwd() / "outputs" / "creality-print" / _safe_id(source.stem, source_hash)


def default_visual_dir_for_source(source: Path, source_hash: str) -> Path:
    return (
        Path.cwd()
        / "outputs"
        / "creality-print"
        / "visual"
        / _safe_id(source.stem, source_hash)
    )


def _valid_orientation_mode(value: str) -> bool:
    return value in {"auto", "preserve", "long_axis_up"} or (
        value.startswith("face_") and value[5:].isdigit()
    )


def _version_name(number: int) -> str:
    return f"v{number:03d}"


def _summarize_profiles(profiles: ProfileContext) -> dict[str, Any]:
    return profiles.as_dict()


def _version_binding(
    install: InstallInfo,
    probe: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "install": install.as_dict(),
        "probe": probe,
    }


def _saved_install_from_binding(binding: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(binding, dict):
        return None
    install = binding.get("install")
    return install if isinstance(install, dict) else None


def _has_explicit_selector(
    executable: str | Path | None,
    requested_version: str | None,
    data_dir: str | Path | None,
) -> bool:
    return bool(
        executable
        or requested_version
        or data_dir
        or os.environ.get("CREALITY_PRINT_EXE")
        or os.environ.get("CREALITY_PRINT_VERSION")
        or os.environ.get("CREALITY_PRINT_DATA_DIR")
    )


def _resolve_runnable_install(
    executable: str | Path | None,
    requested_version: str | None,
    data_dir: str | Path | None,
    *,
    binding: dict[str, Any] | None = None,
    refresh_probe: bool = False,
    probe_timeout_seconds: int = 180,
) -> tuple[InstallInfo, dict[str, Any] | None]:
    saved = _saved_install_from_binding(binding)
    if saved and not _has_explicit_selector(executable, requested_version, data_dir):
        saved_executable = Path(str(saved.get("executable", "")))
        saved_data_dir = (
            Path(str(saved["data_dir"])) if saved.get("data_dir") else None
        )
        if saved_executable.is_file():
            install = discover_install(
                saved_executable,
                requested_version=(
                    str(saved.get("full_version"))
                    if saved.get("full_version")
                    else str(saved.get("version") or "") or None
                ),
                data_dir=saved_data_dir if saved_data_dir and saved_data_dir.is_dir() else None,
            )
        else:
            install = discover_install(
                requested_version=(
                    str(saved.get("full_version"))
                    if saved.get("full_version")
                    else str(saved.get("version") or "") or None
                ),
                data_dir=saved_data_dir if saved_data_dir and saved_data_dir.is_dir() else None,
            )
    else:
        install = discover_install(
            executable,
            requested_version=requested_version,
            data_dir=data_dir,
        )

    if install.identity_status != "consistent":
        raise EnvironmentProblem(
            "creality_print_version_identity_conflict",
            install.identity_reason or "The Creality Print version identity is not trustworthy.",
            details={"install": install.as_dict()},
        )
    if install.data_dir_match not in {"exact", "manual_exact"}:
        raise EnvironmentProblem(
            "creality_print_data_dir_mismatch",
            "The selected Creality Print data directory does not match the application version.",
            details={"install": install.as_dict()},
        )
    if install.compatibility not in {"verified", "experimental"}:
        raise EnvironmentProblem(
            "unsupported_creality_print_version",
            install.compatibility_reason or "This Creality Print version is unsupported.",
            details={"install": install.as_dict()},
        )
    probe = require_runtime_probe(
        install,
        refresh=refresh_probe,
        timeout_seconds=probe_timeout_seconds,
    )
    return install, probe


def _source_version_warnings(
    install: InstallInfo,
    project: ProjectDocument,
) -> list[str]:
    source_version = CrealityVersion.parse(project.app_version)
    selected_version = CrealityVersion.parse(install.full_version or install.version)
    if source_version is None or selected_version is None:
        return []
    if source_version.same_base(selected_version):
        return []
    return [
        (
            f"The project was authored with Creality Print {source_version.base}, while "
            f"this job uses {selected_version.base}. Existing project metadata is preserved."
        )
    ]


def _prepared_inspect_result(prepared: PreparedSource, goal: str) -> dict[str, Any]:
    project_info = prepared.project.as_dict()
    project_info["path"] = str(prepared.source_path)
    project_info["sha256"] = prepared.source_sha256
    project_info["converted_project"] = True
    conversion = dict(prepared.conversion or {})
    conversion.pop("output", None)
    return {
        "status": "ok",
        "schema_version": 1,
        "input": {
            "path": str(prepared.source_path),
            "format": prepared.source_format,
            "sha256": prepared.source_sha256,
        },
        "project": project_info,
        "geometry": prepared.geometry,
        "conversion": conversion,
        "profiles": prepared.profiles.as_dict(),
        "environment": prepared.install.as_dict(),
        "version_binding": _version_binding(prepared.install, prepared.probe),
        "probe": prepared.probe,
        "metadata_policy": prepared.metadata_policy,
        "visual_review": prepared.visual_review,
        "known_setting_count": len(prepared.known_keys),
        "known_setting_keys": sorted(prepared.known_keys),
        "recommendation": recommend_print_settings(
            goal,
            prepared.project.settings,
            prepared.geometry,
        ).as_dict(),
        "warnings": list(prepared.warnings),
        "capabilities": {
            "editable_project_settings": True,
            "headless_slice": True,
            "wireless_printer_delivery": False,
            "stl_obj_conversion": True,
            "multi_plate": False,
        },
    }


def inspect(
    input_path: str | Path,
    *,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    refresh_probe: bool = False,
    goal: str = "balanced",
    orientation_mode: str = "auto",
    visual_dir: str | Path | None = None,
) -> dict[str, Any]:
    if goal not in PRINT_GOALS:
        raise ValidationBlocked(
            "unsupported_print_goal",
            f"Unsupported print goal: {goal}",
            details={"supported": sorted(PRINT_GOALS)},
        )
    if not _valid_orientation_mode(orientation_mode):
        raise ValidationBlocked(
            "unsupported_orientation_mode",
            f"Unsupported orientation mode: {orientation_mode}",
            details={"supported": ["auto", "preserve", "long_axis_up", "face_<ID>"]},
        )
    source = Path(input_path).expanduser().resolve()
    if source.suffix.lower() not in SUPPORTED_INPUT_SUFFIXES:
        raise ValidationBlocked(
            "unsupported_input_format",
            "Supported inputs are Creality project/plain mesh .3mf, .stl, .obj, "
            ".step, and .stp.",
            details={"input": str(source), "suffix": source.suffix},
        )
    if source.suffix.lower() == ".3mf":
        try:
            project = inspect_project(source)
        except ValidationBlocked as exc:
            if exc.code != "missing_project_settings":
                raise
            with tempfile.TemporaryDirectory(prefix="crprint-inspect-") as temporary:
                return _prepared_inspect_result(
                    prepare_source(
                        source,
                        Path(temporary),
                        executable,
                        requested_version=requested_version,
                        data_dir=data_dir,
                        refresh_probe=refresh_probe,
                        orientation_mode=orientation_mode,
                        visual_dir=(
                            Path(visual_dir).expanduser().resolve()
                            if visual_dir
                            else default_visual_dir_for_source(
                                source,
                                sha256_file(source),
                            )
                        ),
                    ),
                    goal,
                )
        geometry = analyze_geometry(project)
        result: dict[str, Any] = {
            "status": "ok",
            "schema_version": 1,
            "input": {
                "path": str(source),
                "format": "3mf-project",
                "sha256": sha256_file(source),
            },
            "project": project.as_dict(),
            "geometry": geometry,
            "conversion": None,
            "profiles": None,
            "environment": None,
            "version_binding": None,
            "probe": None,
            "metadata_policy": "preserved",
            "visual_review": {
                "schema_version": 1,
                "status": "skipped",
                "basic_class": "authored_project",
                "reasons": [
                    (
                        "Existing Creality project placement is preserved; no orientation "
                        "image review is required."
                    )
                ],
                "images": [],
                "review_token": None,
            },
            "known_setting_count": len(project.settings),
            "known_setting_keys": sorted(project.settings),
            "recommendation": recommend_print_settings(
                goal,
                project.settings,
                geometry,
            ).as_dict(),
            "warnings": [],
            "capabilities": {
                "editable_project_settings": True,
                "headless_slice": False,
                "wireless_printer_delivery": False,
                "stl_obj_conversion": True,
                "multi_plate": False,
            },
        }
        if len(project.plate_numbers) != 1:
            result["warnings"].append(
                f"Version 0.9 requires one plate; found {project.plate_numbers or 'none'}."
            )
        try:
            install, probe = _resolve_runnable_install(
                executable,
                requested_version,
                data_dir,
                refresh_probe=refresh_probe,
            )
            profiles = resolve_project_profiles(project.settings, install)
            known = collect_known_keys(install, profiles) | set(project.settings)
            result["environment"] = install.as_dict()
            result["version_binding"] = _version_binding(install, probe)
            result["probe"] = probe
            result["profiles"] = _summarize_profiles(profiles)
            result["known_setting_count"] = len(known)
            result["known_setting_keys"] = sorted(known)
            result["capabilities"]["headless_slice"] = True
            result["warnings"].extend(_source_version_warnings(install, project))
        except CrprintError as exc:
            result["environment"] = {
                "available": False,
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
            result["warnings"].append(exc.message)
        return result

    with tempfile.TemporaryDirectory(prefix="crprint-inspect-") as temporary:
        prepared = prepare_source(
            source,
            Path(temporary),
            executable,
            requested_version=requested_version,
            data_dir=data_dir,
            refresh_probe=refresh_probe,
            orientation_mode=orientation_mode,
            visual_dir=(
                Path(visual_dir).expanduser().resolve()
                if visual_dir
                else default_visual_dir_for_source(source, sha256_file(source))
            ),
        )
        return _prepared_inspect_result(prepared, goal)


def _require_supported_install(
    executable: str | Path | None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    *,
    binding: dict[str, Any] | None = None,
    refresh_probe: bool = False,
    probe_timeout_seconds: int = 180,
) -> tuple[InstallInfo, dict[str, Any] | None]:
    return _resolve_runnable_install(
        executable,
        requested_version,
        data_dir,
        binding=binding,
        refresh_probe=refresh_probe,
        probe_timeout_seconds=probe_timeout_seconds,
    )


def _validate_project_context(
    project: ProjectDocument,
    resolved_settings: dict[str, Any],
    profiles: ProfileContext,
    geometry: dict[str, Any],
) -> ValidationReport:
    report = validate_configuration(project, resolved_settings, profiles, geometry)
    if profiles.missing:
        return report
    return report


def _merge_reports(first: ValidationReport, second: ValidationReport) -> ValidationReport:
    merged = ValidationReport(issues=[*first.issues, *second.issues], checks=dict(first.checks))
    merged.checks["gcode"] = second.checks
    return merged


def _report_for_slice_failure(report: ValidationReport, error: CrprintError) -> ValidationReport:
    report.add(
        "error",
        error.code,
        error.message,
        details=error.details,
    )
    return report


def _write_json(context_dir: Path, name: str, value: Any) -> None:
    write_json_atomic(context_dir / name, value)


def _write_checksums(context_dir: Path, files: list[Path]) -> dict[str, str]:
    checksums = {
        str(path.relative_to(context_dir)): sha256_file(path)
        for path in files
        if path.is_file()
    }
    _write_json(context_dir, "checksums.json", checksums)
    return checksums


def _load_job(job_path: str | Path) -> tuple[Path, dict[str, Any]]:
    path = Path(job_path).expanduser().resolve()
    if path.is_dir():
        path = path / "job.json"
    if not path.is_file():
        raise ValidationBlocked("job_not_found", f"Job manifest was not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationBlocked("invalid_job_manifest", f"Job manifest is invalid: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != JOB_SCHEMA_VERSION:
        raise ValidationBlocked(
            "unsupported_job_schema",
            "The job manifest has an unsupported schema version.",
        )
    return path.parent, payload


def _load_existing_project(source: Path, expected_hash: str) -> ProjectDocument:
    project = inspect_project(source)
    if project.sha256 != expected_hash:
        raise ValidationBlocked(
            "source_changed_since_job_creation",
            "The original 3MF changed after this job was created. Create a new job instead.",
            details={
                "source": str(source),
                "expected_sha256": expected_hash,
                "actual_sha256": project.sha256,
            },
        )
    return project


def _prepare_context(
    project: ProjectDocument,
    executable: str | Path | None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    *,
    binding: dict[str, Any] | None = None,
    refresh_probe: bool = False,
) -> tuple[
    InstallInfo,
    ProfileContext,
    set[str],
    dict[str, Any],
    dict[str, Any] | None,
]:
    install, probe = _require_supported_install(
        executable,
        requested_version,
        data_dir,
        binding=binding,
        refresh_probe=refresh_probe,
    )
    profiles = resolve_project_profiles(project.settings, install)
    known_keys = collect_known_keys(install, profiles) | set(project.settings)
    geometry = analyze_geometry(project)
    return install, profiles, known_keys, geometry, probe


def prepare_source(
    input_path: str | Path,
    work_dir: str | Path,
    executable: str | Path | None = None,
    *,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    binding: dict[str, Any] | None = None,
    refresh_probe: bool = False,
    probe_timeout_seconds: int = 180,
    orientation_mode: str = "auto",
    visual_dir: str | Path | None = None,
) -> PreparedSource:
    if not _valid_orientation_mode(orientation_mode):
        raise ValidationBlocked(
            "unsupported_orientation_mode",
            f"Unsupported orientation mode: {orientation_mode}",
            details={"supported": ["auto", "preserve", "long_axis_up", "face_<ID>"]},
        )
    source = Path(input_path).expanduser().resolve()
    if not source.is_file():
        raise ValidationBlocked("input_not_found", f"Input file was not found: {source}")
    source_format = source.suffix.lower().lstrip(".")
    if source.suffix.lower() not in SUPPORTED_INPUT_SUFFIXES:
        raise ValidationBlocked(
            "unsupported_input_format",
            "Supported inputs are Creality project/plain mesh .3mf, .stl, .obj, "
            ".step, and .stp.",
            details={"input": str(source), "suffix": source.suffix},
        )
    install, probe = _require_supported_install(
        executable,
        requested_version,
        data_dir,
        binding=binding,
        refresh_probe=refresh_probe,
        probe_timeout_seconds=probe_timeout_seconds,
    )
    source_hash = sha256_file(source)
    conversion = None
    version_metadata = None
    metadata_policy = "preserved"
    orientation_result = None
    mesh = None
    is_creality_project = False
    project: ProjectDocument | None = None
    profiles: ProfileContext | None = None
    if source.suffix.lower() == ".3mf":
        try:
            base_project = source
            project = inspect_project(base_project)
            profiles = resolve_project_profiles(project.settings, install)
            is_creality_project = True
        except ValidationBlocked as exc:
            if exc.code != "missing_project_settings":
                raise

    if not is_creality_project:
        names, profiles = resolve_active_profiles(install)
        settings = build_project_settings_from_profiles(names, profiles)
        version = CrealityVersion.parse(install.full_version or install.version)
        identity = VersionIdentity(
            version=version,
            status=install.identity_status,
            reason=install.identity_reason or "",
            sources=install.version_sources,
        )
        version_metadata = project_metadata_for_identity(identity)
        source_dir = Path(work_dir).expanduser().resolve() / "source"
        base_project = source_dir / f"{source.stem}_base.3mf"
        bundle = convert_mesh_to_project_bundle(
            source,
            base_project,
            settings,
            version_metadata=version_metadata,
            orientation_mode=orientation_mode,
        )
        conversion = bundle.conversion
        orientation_result = bundle.placement.orientation_result
        mesh = bundle.mesh
        project = inspect_project(base_project)
        metadata_policy = "generated"

    if project is None or profiles is None:
        raise ValidationBlocked(
            "source_preparation_failed",
            "The input could not be converted into an editable Creality project.",
        )
    known_keys = collect_known_keys(install, profiles) | set(project.settings)
    geometry = analyze_geometry(project)
    warnings = _source_version_warnings(install, project)
    if orientation_result is not None and mesh is not None:
        visual_review = assess_visual_review(geometry, conversion.get("orientation"))
        if visual_review["status"] == "required":
            destination = (
                Path(visual_dir).expanduser().resolve()
                if visual_dir
                else Path(work_dir).expanduser().resolve() / "visual"
            )
            rendered = render_orientation_review(
                mesh.vertices,
                mesh.triangles,
                orientation_result,
                destination,
                source_sha256=source_hash,
            )
            rendered["reasons"] = visual_review["reasons"]
            rendered["basic_class"] = visual_review["basic_class"]
            rendered["metrics"] = visual_review["metrics"]
            visual_review = rendered
    else:
        visual_review = {
            "schema_version": 1,
            "status": "skipped",
            "basic_class": "authored_project",
            "reasons": [
                (
                    "Existing Creality project placement is preserved; no orientation "
                    "image review is required."
                )
            ],
            "images": [],
            "review_token": None,
        }
    return PreparedSource(
        source_path=source,
        source_format=(
            "3mf-project"
            if is_creality_project
            else "3mf-mesh"
            if source_format == "3mf"
            else source_format
        ),
        source_sha256=source_hash,
        base_3mf=base_project,
        output_stem=source.stem,
        project=project,
        install=install,
        profiles=profiles,
        known_keys=known_keys,
        geometry=geometry,
        conversion=conversion,
        probe=probe,
        version_metadata=version_metadata,
        metadata_policy=metadata_policy,
        warnings=warnings,
        visual_review=visual_review,
    )


def _risk_gate(
    *,
    source_sha256: str,
    base_settings: dict[str, Any],
    final_overrides: dict[str, Any],
    approved_token: str | None,
    supplied_token: str | None,
) -> tuple[list[dict[str, Any]], str]:
    risks = risky_changes(base_settings, final_overrides)
    token = risk_token(source_sha256, final_overrides, risks)
    if risks and supplied_token != token and approved_token != token:
        raise RiskConfirmationRequired(
            message="High-risk print settings require explicit confirmation.",
            details={
                "risk_token": token,
                "risky_changes": risks,
                "instruction": (
                    "Review the risky changes, then rerun the same command with "
                    f"`--risk-ack {token}`."
                ),
            },
        )
    return risks, token


def _execute_version(
    *,
    job_dir: Path,
    version_number: int,
    output_stem: str,
    project: ProjectDocument,
    install: InstallInfo,
    profiles: ProfileContext,
    geometry: dict[str, Any],
    change_set: ChangeSet,
    added_overrides: dict[str, Any],
    final_overrides: dict[str, Any],
    final_risks: list[dict[str, Any]],
    final_risk_token: str,
    timeout_seconds: int,
    probe: dict[str, Any] | None,
    version_binding: dict[str, Any],
    metadata_policy: str,
    visual_review: dict[str, Any],
) -> dict[str, Any]:
    version_name = _version_name(version_number)
    version_dir = job_dir / version_name
    version_dir.mkdir(parents=True, exist_ok=True)
    configured_path = version_dir / f"{output_stem}_{version_name}.3mf"
    gcode_path = version_dir / f"{output_stem}_{version_name}.gcode"
    for stale_output in (configured_path, gcode_path):
        if stale_output.exists():
            stale_output.unlink()
    resolved_settings = apply_overrides(project.settings, final_overrides)
    resolved_settings = add_ui_difference_annotation(
        project.settings,
        resolved_settings,
        final_overrides,
        profiles,
    )
    evidence = build_change_evidence(project.settings, final_overrides)
    _write_json(
        version_dir,
        "changes.json",
        {
            "new_changes": change_set.as_dict(),
            "added_normalized_overrides": added_overrides,
            "cumulative_overrides": final_overrides,
            "evidence": [item.as_dict() for item in evidence],
            "risky_changes": final_risks,
            "risk_token": final_risk_token,
        },
    )
    _write_json(version_dir, "resolved_settings.json", resolved_settings)

    report = _validate_project_context(project, resolved_settings, profiles, geometry)
    if report.status == "blocked":
        _write_json(version_dir, "validation_report.json", report.as_dict())
        raise ValidationBlocked(
            "configuration_validation_blocked",
            "Configuration validation blocked this job before slicing.",
            details={"job_dir": str(job_dir), "report": report.as_dict()},
        )

    patch_project_settings(
        project.path,
        configured_path,
        resolved_settings,
        overwrite=True,
    )

    slice_dir = version_dir / "slice"
    slice_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.gcode", "*.gcode.tmp"):
        for stale in slice_dir.glob(pattern):
            stale.unlink()
    stale_log = slice_dir / "creality_print.log"
    if stale_log.exists():
        stale_log.unlink()
    try:
        slice_result: SliceResult = slice_project(
            install,
            configured_path,
            slice_dir,
            timeout_seconds=timeout_seconds,
        )
        gcode_validation = validate_gcode(
            slice_result.gcode_path,
            final_overrides,
            resolved_settings,
        )
        report = _merge_reports(report, gcode_validation)
    except CrprintError as exc:
        report = _report_for_slice_failure(report, exc)
        _write_json(version_dir, "validation_report.json", report.as_dict())
        raise

    os.replace(slice_result.gcode_path, gcode_path)
    report.checks.setdefault("gcode", {})["gcode_path"] = str(gcode_path)
    _write_json(version_dir, "validation_report.json", report.as_dict())

    if report.status == "blocked":
        raise ValidationBlocked(
            "gcode_validation_blocked",
            "G-code validation blocked this job.",
            details={"job_dir": str(job_dir), "report": report.as_dict()},
        )

    checksums = _write_checksums(
        version_dir,
        [
            configured_path,
            gcode_path,
            version_dir / "changes.json",
            version_dir / "resolved_settings.json",
            version_dir / "validation_report.json",
        ],
    )
    record = _build_revision_record(
        version_number,
        "ready" if report.status == "pass" else "ready_with_warnings",
        version_dir,
        change_set,
        final_overrides,
        report,
        gcode=gcode_path,
        configured=configured_path,
        checksums=checksums,
    )
    record["slice"] = {
        "exit_code": slice_result.exit_code,
        "elapsed_seconds": round(slice_result.elapsed_seconds, 3),
        "command": [
            str(install.executable),
            "--slice",
            "0",
            "--outputdir",
            str(slice_dir),
            str(configured_path),
        ],
    }
    record["probe"] = probe
    record["version_binding"] = version_binding
    record["metadata_policy"] = metadata_policy
    record["visual_review"] = visual_review
    return record


def _build_revision_record(
    version_number: int,
    status: str,
    version_dir: Path,
    change_set: ChangeSet,
    final_overrides: dict[str, Any],
    report: ValidationReport,
    *,
    gcode: Path | None,
    configured: Path | None = None,
    checksums: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "version": version_number,
        "label": _version_name(version_number),
        "status": status,
        "directory": str(version_dir),
        "configured_3mf": str(configured) if configured else None,
        "gcode": str(gcode) if gcode else None,
        "validation_status": report.status,
        "validation_report": str(version_dir / "validation_report.json"),
        "changes_file": str(version_dir / "changes.json"),
        "resolved_settings": str(version_dir / "resolved_settings.json"),
        "checksums": checksums or {},
        "decision_summary": change_set.decision_summary,
        "assumptions": change_set.assumptions,
        "cumulative_override_keys": sorted(final_overrides),
    }


def apply(
    input_path: str | Path,
    changes_path: str | Path | None,
    *,
    out_dir: str | Path | None = None,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    refresh_probe: bool = False,
    timeout_seconds: int = 900,
    risk_ack: str | None = None,
    goal: str = "balanced",
    orientation_mode: str = "auto",
    visual_review_token: str | None = None,
    visual_note: str | None = None,
) -> dict[str, Any]:
    if goal not in PRINT_GOALS:
        raise ValidationBlocked(
            "unsupported_print_goal",
            f"Unsupported print goal: {goal}",
            details={"supported": sorted(PRINT_GOALS)},
        )
    if not _valid_orientation_mode(orientation_mode):
        raise ValidationBlocked(
            "unsupported_orientation_mode",
            f"Unsupported orientation mode: {orientation_mode}",
            details={"supported": ["auto", "preserve", "face_<ID>"]},
        )
    source = Path(input_path).expanduser().resolve()
    if not source.is_file():
        raise ValidationBlocked("input_not_found", f"Input file was not found: {source}")
    if source.suffix.lower() not in SUPPORTED_INPUT_SUFFIXES:
        raise ValidationBlocked(
            "unsupported_input_format",
            "Supported inputs are Creality project/plain mesh .3mf, .stl, .obj, "
            ".step, and .stp.",
            details={"input": str(source), "suffix": source.suffix},
        )
    source_hash = sha256_file(source)
    job_dir = (
        Path(out_dir).expanduser().resolve()
        if out_dir
        else default_output_dir_for_source(source, source_hash)
    )
    job_dir.mkdir(parents=True, exist_ok=True)
    job_path = job_dir / "job.json"
    existing_job: dict[str, Any] | None = None
    if job_path.is_file():
        _, existing_job = _load_job(job_path)
        if existing_job.get("source_sha256") != source_hash:
            raise ValidationBlocked(
                "job_source_mismatch",
                "The output directory belongs to a different source file.",
            )
        if existing_job.get("revisions"):
            raise ValidationBlocked(
                "job_already_has_revisions",
                "This job already has a completed version. Use `revise` for another version.",
                details={"job": str(job_path)},
            )
        if existing_job.get("status") not in {"risk_confirmation_required", "blocked", "failed"}:
            raise ValidationBlocked(
                "job_already_exists",
                "A job already exists in this directory.",
                details={"job": str(job_path)},
            )

    prepared = prepare_source(
        source,
        job_dir,
        executable,
        requested_version=requested_version,
        data_dir=data_dir,
        binding=existing_job.get("version_binding") if existing_job else None,
        refresh_probe=refresh_probe,
        probe_timeout_seconds=min(timeout_seconds, 180),
        orientation_mode=orientation_mode,
        visual_dir=job_dir / "visual",
    )
    try:
        validate_visual_review(
            prepared.visual_review.get("review_token"),
            visual_review_token,
            visual_note,
        )
    except EnvironmentProblem as exc:
        exc.details.setdefault("visual_review", prepared.visual_review)
        raise
    prepared.visual_review["decision_note"] = (
        visual_note.strip() if visual_note and visual_note.strip() else None
    )
    prepared.visual_review["orientation_mode"] = orientation_mode
    project = prepared.project
    version_binding = _version_binding(prepared.install, prepared.probe)
    job: dict[str, Any] = existing_job or {
        "schema_version": JOB_SCHEMA_VERSION,
        "job_id": _safe_id(source.stem, source_hash),
        "source": str(source),
        "source_name": source.name,
        "source_format": prepared.source_format,
        "source_sha256": source_hash,
        "base_3mf": str(prepared.base_3mf),
        "conversion": prepared.conversion,
        "goal": goal,
        "version_binding": version_binding,
        "probe": prepared.probe,
        "metadata_policy": prepared.metadata_policy,
        "visual_review": prepared.visual_review,
        "created_at": _utc_now(),
        "revisions": [],
        "next_version": 1,
    }
    install = prepared.install
    profiles = prepared.profiles
    known_keys = prepared.known_keys
    geometry = prepared.geometry
    recommendation = recommend_print_settings(goal, project.settings, geometry)
    job["goal"] = goal
    job["recommendation"] = recommendation.as_dict()
    automatic_overrides = normalize_overrides(
        project.settings,
        recommendation.overrides,
        known_keys,
    )
    user_change_set = load_change_set(changes_path) if changes_path else None
    user_overrides = (
        normalize_overrides(project.settings, user_change_set.overrides, known_keys)
        if user_change_set
        else {}
    )
    normalized = {**automatic_overrides, **user_overrides}
    orientation = (
        prepared.conversion.get("orientation")
        if prepared.conversion
        else None
    )
    change_set = ChangeSet(
        schema_version=1,
        overrides=user_overrides,
        assumptions=[
            *recommendation.assumptions,
            *(
                [orientation.get("selection_reason", "")]
                if orientation and orientation.get("selection_reason")
                else []
            ),
            *(user_change_set.assumptions if user_change_set else []),
        ],
        decision_summary=[
            *recommendation.decision_summary,
            *(
                [f"Orientation search: {orientation['selection_reason']}"]
                if orientation and orientation.get("selection_reason")
                else []
            ),
            *(user_change_set.decision_summary if user_change_set else []),
        ],
        source=user_change_set.source if user_change_set else None,
        algorithm=recommendation.as_dict(),
    )
    version_number = int(job.get("next_version", 1))
    approved_token = job.get("approved_risk_token")
    try:
        final_risks, token = _risk_gate(
            source_sha256=source_hash,
            base_settings=project.settings,
            final_overrides=normalized,
            approved_token=approved_token,
            supplied_token=risk_ack,
        )
    except RiskConfirmationRequired as exc:
        job.update(
            {
                "status": "risk_confirmation_required",
                "updated_at": _utc_now(),
                "next_version": version_number,
                "pending": {
                    "version": version_number,
                    "normalized_overrides": normalized,
                    "risk_token": exc.details["risk_token"],
                    "risky_changes": exc.details["risky_changes"],
                },
                "environment": install.as_dict(),
                "version_binding": version_binding,
                "probe": prepared.probe,
                "visual_review": prepared.visual_review,
            }
        )
        _write_json(job_dir, "job.json", job)
        raise
    approved_token = token if final_risks else None

    try:
        record = _execute_version(
            job_dir=job_dir,
            version_number=version_number,
            output_stem=prepared.output_stem,
            project=project,
            install=install,
            profiles=profiles,
            geometry=geometry,
            change_set=change_set,
            added_overrides=normalized,
            final_overrides=normalized,
            final_risks=final_risks,
            final_risk_token=token,
            timeout_seconds=timeout_seconds,
            probe=prepared.probe,
            version_binding=version_binding,
            metadata_policy=prepared.metadata_policy,
            visual_review=prepared.visual_review,
        )
        record["warnings"] = prepared.warnings
    except CrprintError as exc:
        job.update(
            {
                "status": "failed" if exc.code in {"creality_print_timeout", "creality_print_slice_failed"} else "blocked",
                "updated_at": _utc_now(),
                "next_version": version_number,
                "last_error": exc.as_dict(),
                "environment": install.as_dict(),
                "version_binding": version_binding,
                "probe": prepared.probe,
                "visual_review": prepared.visual_review,
            }
        )
        _write_json(job_dir, "job.json", job)
        raise

    job.update(
        {
            "status": record["status"],
            "updated_at": _utc_now(),
            "next_version": version_number + 1,
            "cumulative_overrides": normalized,
            "approved_risk_token": approved_token,
            "revisions": [*job.get("revisions", []), record],
            "base_3mf": str(prepared.base_3mf),
            "source_format": prepared.source_format,
            "conversion": prepared.conversion,
            "goal": goal,
            "recommendation": recommendation.as_dict(),
            "environment": install.as_dict(),
            "version_binding": version_binding,
            "probe": prepared.probe,
            "metadata_policy": prepared.metadata_policy,
            "visual_review": prepared.visual_review,
            "profiles": profiles.as_dict(),
            "last_validation": report_summary(record),
            "pending": None,
            "last_error": None,
        }
    )
    _write_json(job_dir, "job.json", job)
    return _public_result(job, record)


def revise(
    job_path: str | Path,
    changes_path: str | Path,
    *,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    refresh_probe: bool = False,
    timeout_seconds: int = 900,
    risk_ack: str | None = None,
) -> dict[str, Any]:
    job_dir, job = _load_job(job_path)
    if not job.get("revisions"):
        raise ValidationBlocked("job_has_no_ready_revision", "This job has no completed revision.")
    source = Path(job["source"])
    if not source.is_file():
        raise ValidationBlocked(
            "source_missing_since_job_creation",
            "The original source file is missing.",
            details={"source": str(source)},
        )
    actual_source_hash = sha256_file(source)
    if actual_source_hash != job["source_sha256"]:
        raise ValidationBlocked(
            "source_changed_since_job_creation",
            "The original source file changed after this job was created.",
            details={
                "source": str(source),
                "expected_sha256": job["source_sha256"],
                "actual_sha256": actual_source_hash,
            },
        )
    base_3mf = Path(job.get("base_3mf", job["source"]))
    if not base_3mf.is_file():
        raise ValidationBlocked(
            "base_project_missing",
            "The editable base 3MF for this job is missing.",
            details={"base_3mf": str(base_3mf)},
        )
    project = inspect_project(base_3mf)
    install, profiles, known_keys, geometry, probe = _prepare_context(
        project,
        executable,
        requested_version,
        data_dir,
        binding=job.get("version_binding"),
        refresh_probe=refresh_probe,
    )
    version_binding = _version_binding(install, probe)
    previous = job["revisions"][-1]
    previous_settings_path = Path(previous["resolved_settings"])
    try:
        previous_settings = json.loads(
            previous_settings_path.read_text(encoding="utf-8-sig")
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ValidationBlocked(
            "previous_settings_missing",
            "The previous resolved settings could not be read.",
            details={"path": str(previous_settings_path)},
        ) from exc

    change_set = load_change_set(changes_path)
    normalized_new = normalize_overrides(
        previous_settings,
        change_set.overrides,
        known_keys,
    )
    final_overrides = merge_override_layers(
        [job.get("cumulative_overrides", {}), normalized_new]
    )
    version_number = int(job.get("next_version", len(job["revisions"]) + 1))
    try:
        final_risks, token = _risk_gate(
            source_sha256=actual_source_hash,
            base_settings=project.settings,
            final_overrides=final_overrides,
            approved_token=job.get("approved_risk_token"),
            supplied_token=risk_ack,
        )
    except RiskConfirmationRequired as exc:
        job.update(
            {
                "status": "risk_confirmation_required",
                "updated_at": _utc_now(),
                "pending": {
                    "version": version_number,
                    "normalized_overrides": normalized_new,
                    "cumulative_overrides": final_overrides,
                    "risk_token": exc.details["risk_token"],
                    "risky_changes": exc.details["risky_changes"],
                },
                "version_binding": version_binding,
                "probe": probe,
                "visual_review": job.get("visual_review", {}),
            }
        )
        _write_json(job_dir, "job.json", job)
        raise
    approved_token = token if final_risks else None
    try:
        record = _execute_version(
            job_dir=job_dir,
            version_number=version_number,
            output_stem=Path(job.get("source_name", job["source"])).stem,
            project=project,
            install=install,
            profiles=profiles,
            geometry=geometry,
            change_set=change_set,
            added_overrides=normalized_new,
            final_overrides=final_overrides,
            final_risks=final_risks,
            final_risk_token=token,
            timeout_seconds=timeout_seconds,
            probe=probe,
            version_binding=version_binding,
            metadata_policy=job.get("metadata_policy", "preserved"),
            visual_review=job.get("visual_review", {}),
        )
        record["warnings"] = _source_version_warnings(install, project)
    except CrprintError as exc:
        job.update(
            {
                "status": "failed" if exc.code in {"creality_print_timeout", "creality_print_slice_failed"} else "blocked",
                "updated_at": _utc_now(),
                "last_error": exc.as_dict(),
                "version_binding": version_binding,
                "probe": probe,
                "visual_review": job.get("visual_review", {}),
            }
        )
        _write_json(job_dir, "job.json", job)
        raise

    job.update(
        {
            "status": record["status"],
            "updated_at": _utc_now(),
            "next_version": version_number + 1,
            "cumulative_overrides": final_overrides,
            "approved_risk_token": approved_token,
            "revisions": [*job.get("revisions", []), record],
            "environment": install.as_dict(),
            "version_binding": version_binding,
            "probe": probe,
            "visual_review": job.get("visual_review", {}),
            "profiles": profiles.as_dict(),
            "last_validation": report_summary(record),
            "pending": None,
            "last_error": None,
        }
    )
    _write_json(job_dir, "job.json", job)
    return _public_result(job, record)


def instances(
    *,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    installs, selected, reason = discover_installations(
        executable,
        requested_version=requested_version,
        data_dir=data_dir,
        allow_empty_selection=True,
    )
    return {
        "status": "ok",
        "discovered": len(installs),
        "selection_reason": reason,
        "selected": selected.as_dict() if selected else None,
        "instances": [install.as_dict() for install in installs],
    }


def doctor(
    *,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    refresh: bool = False,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    install = discover_install(
        executable,
        requested_version=requested_version,
        data_dir=data_dir,
    )
    return probe_install(
        install,
        refresh=refresh,
        timeout_seconds=timeout_seconds,
    )


def report_summary(record: dict[str, Any]) -> dict[str, Any]:
    path = Path(record["validation_report"])
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {"status": record.get("validation_status"), "issues": []}
    return {
        "status": payload.get("status"),
        "issues": payload.get("issues", []),
    }


def _public_result(job: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": record["status"],
        "job_id": job["job_id"],
        "version": record["label"],
        "job_manifest": str(Path(record["directory"]).parent / "job.json"),
        "configured_3mf": record["configured_3mf"],
        "gcode": record["gcode"],
        "validation_report": record["validation_report"],
        "changes_file": record["changes_file"],
        "resolved_settings": record["resolved_settings"],
        "checksums": record["checksums"],
        "issues": report_summary(record)["issues"],
        "slice": record.get("slice"),
        "version_binding": record.get("version_binding"),
        "probe": record.get("probe"),
        "metadata_policy": record.get("metadata_policy"),
        "visual_review": record.get("visual_review"),
        "warnings": record.get("warnings", []),
    }


def validate_job(
    job_path: str | Path,
    *,
    executable: str | Path | None = None,
    requested_version: str | None = None,
    data_dir: str | Path | None = None,
    refresh_probe: bool = False,
) -> dict[str, Any]:
    job_dir, job = _load_job(job_path)
    if not job.get("revisions"):
        raise ValidationBlocked("job_has_no_ready_revision", "This job has no completed revision.")
    record = job["revisions"][-1]
    configured = Path(record["configured_3mf"])
    gcode = Path(record["gcode"])
    project = inspect_project(configured)
    install, probe = _require_supported_install(
        executable,
        requested_version,
        data_dir,
        binding=job.get("version_binding"),
        refresh_probe=refresh_probe,
    )
    profiles = resolve_project_profiles(project.settings, install)
    geometry = analyze_geometry(project)
    report = _validate_project_context(project, project.settings, profiles, geometry)
    if gcode.is_file():
        gcode_report = validate_gcode(
            gcode,
            job.get("cumulative_overrides", {}),
            project.settings,
        )
        report = _merge_reports(report, gcode_report)
    else:
        report.add("error", "gcode_missing", "The expected G-code file is missing.")
    output = job_dir / "last_revalidation.json"
    write_json_atomic(output, report.as_dict())
    result = report.as_dict()
    result["revalidation_report"] = str(output)
    result["version_binding"] = _version_binding(install, probe)
    result["probe"] = probe
    result["warnings"] = _source_version_warnings(install, project)
    return result

