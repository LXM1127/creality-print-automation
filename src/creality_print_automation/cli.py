"""Command-line interface for Creality Print automation."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .errors import CrprintError
from .workflow import apply, doctor, inspect, instances, revise, validate_job


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument(
        "--exe",
        help="Explicit CrealityPrint.exe path; defaults to registry and standard locations.",
    )
    parser.add_argument(
        "--creality-version",
        help="Select an installed Creality Print version, such as 7, 7.1, or 7.1.2.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="Explicit Creality Print data-version directory containing Creality.conf.",
    )


def _add_probe_refresh(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--refresh-probe",
        action="store_true",
        help="Ignore a cached compatibility probe for an experimental version.",
    )


def _add_timeout(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--timeout",
        type=int,
        default=900,
        metavar="SECONDS",
        help="Slicing timeout in seconds (default: 900).",
    )


def _add_goal(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--goal",
        choices=("balanced", "strength", "surface", "speed", "economy"),
        default="balanced",
        help="Print objective used by the geometry-driven recommendation engine.",
    )


def _add_orientation(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--orientation",
        default="auto",
        help=(
            "auto, preserve, long_axis_up, or a reviewed candidate such as face_21. "
            "Candidate faces are reported by inspect."
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crprint-auto",
        description=(
            "Inspect Creality Print 3MF projects, apply validated settings, "
            "slice them, and revise a print job."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    instances_parser = subparsers.add_parser(
        "instances",
        help="List discovered Creality Print installations and compatibility status.",
    )
    _add_common(instances_parser)

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Run the complete headless compatibility probe for one installation.",
    )
    _add_common(doctor_parser)
    doctor_parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore the cached probe result and slice the probe model again.",
    )
    _add_timeout(doctor_parser)

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="Read model geometry from 3MF, STL, or OBJ and resolve Creality profiles.",
    )
    inspect_parser.add_argument(
        "input",
        type=Path,
        help="Creality project/plain mesh .3mf, .stl, .obj, .step, or .stp.",
    )
    _add_goal(inspect_parser)
    _add_orientation(inspect_parser)
    inspect_parser.add_argument(
        "--visual-dir",
        type=Path,
        help="Directory for orientation review PNGs when visual review is required.",
    )
    _add_probe_refresh(inspect_parser)
    _add_common(inspect_parser)

    apply_parser = subparsers.add_parser(
        "apply",
        help="Apply a structured change set, validate it, and generate 3MF and G-code.",
    )
    apply_parser.add_argument(
        "input",
        type=Path,
        help="Creality project/plain mesh .3mf, .stl, .obj, .step, or .stp.",
    )
    apply_parser.add_argument(
        "--changes",
        type=Path,
        help="Optional JSON change set applied on top of automatic recommendations.",
    )
    apply_parser.add_argument(
        "--out-dir",
        type=Path,
        help="Job directory; defaults to ./outputs/creality-print/<job-id>.",
    )
    apply_parser.add_argument(
        "--risk-ack",
        help="Exact token returned after reviewing high-risk settings.",
    )
    apply_parser.add_argument(
        "--visual-review-token",
        help="Review token returned by inspect for a model that requires image confirmation.",
    )
    apply_parser.add_argument(
        "--visual-note",
        help="Recorded functional-orientation judgment from the image review.",
    )
    _add_timeout(apply_parser)
    _add_goal(apply_parser)
    _add_orientation(apply_parser)
    _add_probe_refresh(apply_parser)
    _add_common(apply_parser)

    revise_parser = subparsers.add_parser(
        "revise",
        help="Create a new version from the original 3MF and previous cumulative changes.",
    )
    revise_parser.add_argument("job", type=Path, help="job.json or its containing directory.")
    revise_parser.add_argument(
        "--changes",
        type=Path,
        required=True,
        help="JSON change set for this revision.",
    )
    revise_parser.add_argument(
        "--risk-ack",
        help="Exact token returned after reviewing newly introduced high-risk settings.",
    )
    _add_timeout(revise_parser)
    _add_probe_refresh(revise_parser)
    _add_common(revise_parser)

    validate_parser = subparsers.add_parser(
        "validate",
        help="Revalidate the latest delivered 3MF and G-code.",
    )
    validate_parser.add_argument("job", type=Path, help="job.json or its containing directory.")
    _add_probe_refresh(validate_parser)
    _add_common(validate_parser)
    return parser


def _issues_text(result: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for issue in result.get("issues", []):
        severity = str(issue.get("severity", "warning")).upper()
        message = str(issue.get("message", ""))
        key = issue.get("key")
        lines.append(f"[{severity}] {key}: {message}" if key else f"[{severity}] {message}")
    return lines


def _print_result(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    status = result.get("status", "ok")
    print(f"Status: {status}")
    if result.get("configured_3mf"):
        print(f"3MF: {result['configured_3mf']}")
    if result.get("gcode"):
        print(f"G-code: {result['gcode']}")
    if result.get("validation_report"):
        print(f"Validation: {result['validation_report']}")
    selected_install = result.get("selected") or result.get("install")
    if selected_install:
        version = selected_install.get("full_version") or selected_install.get("version")
        compatibility = selected_install.get("compatibility", {}).get("status")
        print(f"Creality Print: {version} ({compatibility})")
    for item in result.get("instances", []):
        version = item.get("full_version") or item.get("version")
        compatibility = item.get("compatibility", {}).get("status")
        print(f"- {version or 'unknown'}: {compatibility} [{item.get('executable')}]")
    for check in result.get("checks", []):
        print(
            f"[{str(check.get('status', 'warning')).upper()}] "
            f"{check.get('code')}: {check.get('message')}"
        )
    visual = result.get("visual_review")
    if visual:
        print(f"Visual review: {visual.get('status')} ({visual.get('basic_class')})")
        for image in visual.get("images", []):
            print(f"Visual image: {image.get('path')}")
        if visual.get("review_token"):
            print(f"Visual review token: {visual['review_token']}")
        for reason in visual.get("reasons", []):
            print(f"[VISUAL] {reason}")
    for line in _issues_text(result):
        print(line)
    if result.get("warnings") and not result.get("issues"):
        for warning in result["warnings"]:
            print(f"[WARNING] {warning}")


def _print_error(error: CrprintError, as_json: bool) -> None:
    payload = error.as_dict()
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(f"Error: {error.message}", file=sys.stderr)
    details = error.details
    if details.get("risk_token"):
        print(f"Risk token: {details['risk_token']}", file=sys.stderr)
        for item in details.get("risky_changes", []):
            print(
                f"  {item.get('key')}: {item.get('from')} -> {item.get('to')}",
                file=sys.stderr,
            )
        print(details.get("instruction", ""), file=sys.stderr)
    elif details:
        print(json.dumps(details, ensure_ascii=False, indent=2), file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    try:
        if args.command == "instances":
            result = instances(
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
            )
        elif args.command == "doctor":
            result = doctor(
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
                refresh=args.refresh,
                timeout_seconds=args.timeout,
            )
        elif args.command == "inspect":
            result = inspect(
                args.input,
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
                refresh_probe=args.refresh_probe,
                goal=args.goal,
                orientation_mode=args.orientation,
                visual_dir=args.visual_dir,
            )
        elif args.command == "apply":
            result = apply(
                args.input,
                args.changes,
                out_dir=args.out_dir,
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
                refresh_probe=args.refresh_probe,
                timeout_seconds=args.timeout,
                risk_ack=args.risk_ack,
                goal=args.goal,
                orientation_mode=args.orientation,
                visual_review_token=args.visual_review_token,
                visual_note=args.visual_note,
            )
        elif args.command == "revise":
            result = revise(
                args.job,
                args.changes,
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
                refresh_probe=args.refresh_probe,
                timeout_seconds=args.timeout,
                risk_ack=args.risk_ack,
            )
        elif args.command == "validate":
            result = validate_job(
                args.job,
                executable=args.exe,
                requested_version=args.creality_version,
                data_dir=args.data_dir,
                refresh_probe=args.refresh_probe,
            )
        else:
            parser.error(f"unknown command: {args.command}")
            return 1
    except CrprintError as exc:
        _print_error(exc, as_json)
        return exc.exit_code
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    _print_result(result, as_json)
    if result.get("status") == "blocked":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

