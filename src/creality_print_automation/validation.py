"""Hard gates and warnings for Creality project and G-code output."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .models import ProfileContext, ProjectDocument, ValidationReport

REQUIRED_COMMENT_KEYS = {
    "enable_support",
    "support_type",
    "support_threshold_angle",
    "sparse_infill_density",
    "sparse_infill_pattern",
    "wall_loops",
    "layer_height",
    "outer_wall_speed",
    "inner_wall_speed",
    "initial_layer_speed",
    "initial_layer_infill_speed",
    "initial_layer_line_width",
    "travel_speed",
    "brim_type",
    "brim_width",
    "close_fan_the_first_x_layers",
    "full_fan_speed_layer",
    "fan_max_speed",
    "fan_min_speed",
}


def _values(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower() in {"nil", "none", ""}:
        return None
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        return float(text)
    except ValueError:
        return None


def _percent(value: Any) -> float | None:
    if isinstance(value, str) and value.strip().endswith("%"):
        return _number(value)
    return None


def _parse_polygon(value: Any) -> list[tuple[float, float]]:
    if not isinstance(value, str):
        return []
    points: list[tuple[float, float]] = []
    for pair in value.split(","):
        pieces = pair.strip().split("x")
        if len(pieces) != 2:
            return []
        try:
            points.append((float(pieces[0]), float(pieces[1])))
        except ValueError:
            return []
    return points


def _profile_compatible(profile: Any, machine_name: str | None) -> bool:
    if not profile or not profile.values or not machine_name:
        return False
    compatible = profile.values.get("compatible_printers")
    if not compatible:
        return True
    return machine_name in [str(item) for item in _values(compatible)]


def validate_configuration(
    project: ProjectDocument,
    resolved_settings: dict[str, Any],
    profiles: ProfileContext,
    geometry: dict[str, Any],
) -> ValidationReport:
    report = ValidationReport()
    report.checks["profiles"] = profiles.as_dict()
    report.checks["geometry"] = geometry

    if len(project.plate_numbers) != 1:
        report.add(
            "error",
            "unsupported_plate_count",
            "Version 0.9 supports exactly one plate in a 3MF project.",
            plate_numbers=project.plate_numbers,
        )
    if profiles.missing:
        report.add(
            "error",
            "missing_installed_profiles",
            "The 3MF names profiles that are not available in this Creality Print installation.",
            missing=profiles.missing,
        )
    machine_name = profiles.requested_machine
    for profile in [profiles.process, *profiles.filaments]:
        if profile and not _profile_compatible(profile, machine_name):
            report.add(
                "error",
                "incompatible_profile",
                f"Profile `{profile.name}` is not compatible with `{machine_name}`.",
                details={"profile": profile.name, "machine": machine_name},
            )

    for key, value in resolved_settings.items():
        if value is None:
            report.add("error", "null_setting", "A setting has a null value.", key=key)
        elif isinstance(value, dict):
            report.add(
                "error",
                "nested_setting_value",
                "Creality settings must be scalar strings or arrays of strings.",
                key=key,
            )

    layer_height = _number(resolved_settings.get("layer_height"))
    min_layer = _number(resolved_settings.get("min_layer_height"))
    max_layer = _number(resolved_settings.get("max_layer_height"))
    if layer_height is not None:
        if layer_height <= 0:
            report.add("error", "invalid_layer_height", "Layer height must be positive.", key="layer_height")
        if min_layer is not None and layer_height < min_layer - 1e-9:
            report.add(
                "error",
                "layer_height_below_machine_min",
                f"Layer height {layer_height:g} mm is below the machine minimum {min_layer:g} mm.",
                key="layer_height",
            )
        if max_layer is not None and layer_height > max_layer + 1e-9:
            report.add(
                "error",
                "layer_height_above_machine_max",
                f"Layer height {layer_height:g} mm exceeds the machine maximum {max_layer:g} mm.",
                key="layer_height",
            )

    infill = _percent(resolved_settings.get("sparse_infill_density"))
    if infill is not None and not 0 <= infill <= 100:
        report.add(
            "error",
            "invalid_infill_density",
            "Sparse infill density must be between 0% and 100%.",
            key="sparse_infill_density",
        )
    elif infill is not None and infill > 50:
        report.add(
            "warning",
            "high_infill_density",
            "Infill above 50% can substantially increase time and material; verify that walls are adequate.",
            key="sparse_infill_density",
        )

    wall_loops = _number(resolved_settings.get("wall_loops"))
    if wall_loops is not None and (wall_loops < 0 or wall_loops > 20 or wall_loops != int(wall_loops)):
        report.add(
            "error",
            "invalid_wall_loops",
            "Wall loops must be an integer from 0 to 20.",
            key="wall_loops",
        )
    elif wall_loops is not None and wall_loops < 2:
        report.add(
            "warning",
            "low_wall_loop_count",
            "Fewer than two walls can reduce strength and produce fragile thin areas.",
            key="wall_loops",
        )

    for key, value in resolved_settings.items():
        for item in _values(value):
            percent = _percent(item)
            if percent is not None and key not in {"sparse_infill_density"}:
                bounded_percentage = key in {
                    "bridge_density",
                    "raft_first_layer_density",
                    "overhang_fan_threshold",
                }
                if percent < 0 or (bounded_percentage and percent > 100):
                    report.add(
                        "error",
                        "percentage_out_of_range",
                        (
                            f"Percentage setting `{key}` must be between 0% and 100%."
                            if bounded_percentage
                            else f"Percentage setting `{key}` cannot be negative."
                        ),
                        key=key,
                        value=item,
                    )

    machine_max_speed = max(
        [
            value
            for key in ("machine_max_speed_x", "machine_max_speed_y", "machine_max_speed_e")
            if (value := _number(resolved_settings.get(key))) is not None
        ]
        or [0.0]
    )
    machine_max_accel = max(
        [
            value
            for key in (
                "machine_max_acceleration_x",
                "machine_max_acceleration_y",
                "machine_max_acceleration_e",
                "machine_max_acceleration_extruding",
            )
            if (value := _number(resolved_settings.get(key))) is not None
        ]
        or [0.0]
    )
    for key, value in resolved_settings.items():
        lower = key.lower()
        values = [_number(item) for item in _values(value)]
        numeric = [item for item in values if item is not None]
        if not numeric:
            continue
        if "speed" in lower and "acceleration" not in lower and machine_max_speed > 0:
            invalid_negative = [
                item
                for item in numeric
                if item < 0 and not (lower.endswith("fan_speed") and item == -1)
            ]
            if invalid_negative:
                report.add("error", "negative_speed", "Speeds cannot be negative.", key=key)
            elif any(item > machine_max_speed + 1e-6 for item in numeric):
                report.add(
                    "error",
                    "speed_above_machine_limit",
                    f"`{key}` exceeds the maximum machine speed of {machine_max_speed:g} mm/s.",
                    key=key,
                    values=numeric,
                )
        if "acceleration" in lower and machine_max_accel > 0:
            if any(item < 0 for item in numeric):
                report.add(
                    "error",
                    "negative_acceleration",
                    "Acceleration cannot be negative.",
                    key=key,
                )
            elif any(item > machine_max_accel + 1e-6 for item in numeric):
                report.add(
                    "error",
                    "acceleration_above_machine_limit",
                    f"`{key}` exceeds the maximum machine acceleration of {machine_max_accel:g} mm/s².",
                    key=key,
                    values=numeric,
                )

    temp_low = min(
        [value for item in _values(resolved_settings.get("nozzle_temperature_range_low")) if (value := _number(item)) is not None]
        or [0.0]
    )
    temp_high = max(
        [value for item in _values(resolved_settings.get("nozzle_temperature_range_high")) if (value := _number(item)) is not None]
        or [0.0]
    )
    if temp_high > 0:
        for key in ("nozzle_temperature", "nozzle_temperature_initial_layer"):
            for item in _values(resolved_settings.get(key)):
                value = _number(item)
                if value is not None and not temp_low <= value <= temp_high:
                    report.add(
                        "error",
                        "nozzle_temperature_out_of_material_range",
                        f"`{key}` value {value:g} °C is outside the material range "
                        f"{temp_low:g}-{temp_high:g} °C.",
                        key=key,
                        value=value,
                    )
    for key, value in resolved_settings.items():
        if "bed_temperature" in key or "_plate_temp" in key:
            for item in _values(value):
                number = _number(item)
                if number is not None and not 0 <= number <= 150:
                    report.add(
                        "error",
                        "bed_temperature_out_of_safe_range",
                        f"`{key}` must be between 0 and 150 °C.",
                        key=key,
                        value=number,
                    )
        elif "chamber_temperature" in key:
            for item in _values(value):
                number = _number(item)
                if number is not None and not 0 <= number <= 100:
                    report.add(
                        "error",
                        "chamber_temperature_out_of_safe_range",
                        f"`{key}` must be between 0 and 100 °C.",
                        key=key,
                        value=number,
                    )

    support_enabled = _number(resolved_settings.get("enable_support")) == 1
    if support_enabled and not str(resolved_settings.get("support_type", "")).strip():
        report.add(
            "error",
            "support_type_missing",
            "Support is enabled but support_type is empty.",
            key="support_type",
        )
    if geometry.get("overhang_signal") in {"medium", "high"} and not support_enabled:
        report.add(
            "warning",
            "overhang_without_support",
            "Geometry contains significant downward-facing area while supports are disabled.",
            details={
                "overhang_area_ratio": geometry.get("overhang_area_ratio"),
                "overhang_area_mm2": geometry.get("overhang_area_mm2"),
            },
        )

    polygon = _parse_polygon(resolved_settings.get("printable_area"))
    plate_bbox = geometry.get("plate_bbox_mm")
    if polygon and isinstance(plate_bbox, list) and len(plate_bbox) == 4:
        min_x = min(point[0] for point in polygon)
        max_x = max(point[0] for point in polygon)
        min_y = min(point[1] for point in polygon)
        max_y = max(point[1] for point in polygon)
        x1, y1, x2, y2 = [float(item) for item in plate_bbox]
        if x1 < min_x - 1e-6 or y1 < min_y - 1e-6 or x2 > max_x + 1e-6 or y2 > max_y + 1e-6:
            report.add(
                "error",
                "model_outside_printable_area",
                "The plate bounding box is outside the machine printable area.",
                details={"plate_bbox_mm": plate_bbox, "printable_area": polygon},
            )
    elif not plate_bbox:
        report.add(
            "warning",
            "plate_geometry_unknown",
            "No plate_1.json bounding box was available; XY build-volume fit was not fully verified.",
        )

    printable_height = _number(resolved_settings.get("printable_height"))
    model_height = geometry.get("model_height_mm")
    if printable_height and isinstance(model_height, (int, float)) and model_height > printable_height:
        report.add(
            "error",
            "model_too_tall",
            f"The model height {model_height:g} mm exceeds the printable height {printable_height:g} mm.",
            details={"model_height_mm": model_height, "printable_height_mm": printable_height},
        )

    return report


_COMMENT_RE = re.compile(r"^;\s*([^=]+?)\s*=\s*(.*?)\s*$")
_FEED_RE = re.compile(r"(?:^|\s)[Ff](\d+(?:\.\d+)?)")
_TEMP_RE = re.compile(r"^M(?:104|109|140|190)\s+S(\d+(?:\.\d+)?)", re.IGNORECASE)


def validate_gcode(
    gcode_path: Path,
    overrides: dict[str, Any],
    resolved_settings: dict[str, Any],
) -> ValidationReport:
    report = ValidationReport()
    if not gcode_path.is_file() or gcode_path.stat().st_size == 0:
        report.add(
            "error",
            "gcode_missing",
            "Creality Print did not produce a non-empty G-code file.",
            details={"path": str(gcode_path)},
        )
        return report

    comments: dict[str, str] = {}
    line_count = 0
    support_markers = 0
    extrusion_moves = 0
    max_feed = 0.0
    start_temperature_command = False
    temperature_values: list[tuple[int, float]] = []

    with gcode_path.open("r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            line_count += 1
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(";"):
                if "TYPE:Support" in line or "FEATURE: Support" in line:
                    support_markers += 1
                match = _COMMENT_RE.match(line)
                if match:
                    comments.setdefault(match.group(1).strip(), match.group(2).strip())
                continue
            if line.startswith(("G0", "G1", "G2", "G3")):
                match = _FEED_RE.search(line)
                if match:
                    max_feed = max(max_feed, float(match.group(1)) / 60.0)
                if re.search(r"\bE-?\d", line):
                    extrusion_moves += 1
            if "START_PRINT" in line:
                start_temperature_command = True
            temp_match = _TEMP_RE.match(line)
            if temp_match:
                start_temperature_command = True
                temperature_values.append((int(line[1:4]), float(temp_match.group(1))))

    if line_count < 100:
        report.add(
            "error",
            "gcode_too_short",
            "G-code contains too few lines to be a plausible sliced result.",
            details={"line_count": line_count},
        )
    if extrusion_moves == 0:
        report.add(
            "error",
            "gcode_has_no_extrusion",
            "G-code contains no extrusion moves.",
        )
    if not start_temperature_command:
        report.add(
            "error",
            "gcode_start_missing",
            "G-code does not contain a recognizable start-temperature command or START_PRINT macro.",
        )

    missing_comments: list[str] = []
    for key, value in overrides.items():
        if key not in REQUIRED_COMMENT_KEYS or isinstance(value, list):
            continue
        expected = str(value).strip()
        actual = comments.get(key)
        if actual != expected:
            missing_comments.append(f"{key}={expected}")
    if missing_comments:
        report.add(
            "error",
            "changed_settings_not_reflected_in_gcode",
            "One or more changed settings were not found in G-code configuration comments.",
            details={"missing": missing_comments},
        )

    if str(resolved_settings.get("enable_support", "")) == "1" and support_markers == 0:
        report.add(
            "warning",
            "support_enabled_without_gcode_markers",
            "Supports are enabled, but no support feature markers were found. The model may not require support.",
        )

    machine_max_speed = max(
        [
            value
            for key in ("machine_max_speed_x", "machine_max_speed_y", "machine_max_speed_e")
            if (value := _number(resolved_settings.get(key))) is not None
        ]
        or [0.0]
    )
    if machine_max_speed and max_feed > machine_max_speed * 1.05:
        report.add(
            "warning",
            "gcode_feedrate_above_configured_machine_limit",
            "Observed G-code feedrate exceeds the configured machine limit; check custom G-code and post-processing.",
            details={"max_feedrate_mm_s": max_feed, "machine_limit_mm_s": machine_max_speed},
        )

    report.checks.update(
        {
            "gcode_path": str(gcode_path),
            "gcode_size": gcode_path.stat().st_size,
            "line_count": line_count,
            "extrusion_moves": extrusion_moves,
            "support_marker_count": support_markers,
            "max_feedrate_mm_s": round(max_feed, 3),
            "temperature_commands": temperature_values[:20],
            "configuration_comments": {
                key: comments.get(key) for key in sorted(REQUIRED_COMMENT_KEYS)
            },
        }
    )
    return report

