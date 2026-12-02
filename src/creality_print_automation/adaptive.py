"""Geometry-driven print setting recommendations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

PRINT_GOALS = {"balanced", "strength", "surface", "speed", "economy"}


@dataclass(frozen=True)
class Recommendation:
    goal: str
    overrides: dict[str, Any]
    assumptions: list[str]
    decision_summary: list[str]
    metrics: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "algorithm_version": 3,
            "goal": self.goal,
            "overrides": self.overrides,
            "assumptions": self.assumptions,
            "decision_summary": self.decision_summary,
            "metrics": self.metrics,
        }


def _number(settings: dict[str, Any], key: str, default: float) -> float:
    value = settings.get(key)
    if isinstance(value, list):
        value = value[0] if value else None
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _first_value(settings: dict[str, Any], key: str) -> Any:
    value = settings.get(key)
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _text(settings: dict[str, Any], key: str, default: str = "") -> str:
    value = _first_value(settings, key)
    return str(value) if value is not None else default


def _positive_volumetric_limit(settings: dict[str, Any]) -> float | None:
    value = settings.get("filament_max_volumetric_speed")
    values = value if isinstance(value, list) else [value]
    numbers: list[float] = []
    for item in values:
        try:
            number = float(item)
        except (TypeError, ValueError):
            continue
        if number > 0:
            numbers.append(number)
    return min(numbers) if numbers else None


def _flow_limited_speed(
    target: float,
    *,
    line_width: float,
    layer_height: float,
    volumetric_limit: float | None,
    machine_speed: float,
    lower_bound: float,
) -> tuple[int, float]:
    speed_limit = machine_speed
    if volumetric_limit and line_width > 0 and layer_height > 0:
        speed_limit = min(
            speed_limit,
            volumetric_limit * 0.92 / (line_width * layer_height),
        )
    upper_bound = max(1.0, speed_limit)
    speed = _clamp(target, min(lower_bound, upper_bound), upper_bound)
    return round(speed), round(speed_limit, 2)


def _warping_assessment(geometry: dict[str, Any]) -> dict[str, Any]:
    bbox_size = geometry.get("bbox_model_mm", {}).get("size", [0.0, 0.0, 0.0])
    dimensions = sorted(max(float(value), 0.001) for value in bbox_size)
    minimum_extent = dimensions[0]
    height = max(float(bbox_size[2]), 0.001)
    footprint = max(float(bbox_size[0]), 0.001) * max(float(bbox_size[1]), 0.001)
    contact_ratio = float(geometry.get("bed_contact_ratio", 0.0))
    thin_factor = _clamp((4.0 - minimum_extent) / 3.0, 0.0, 1.0)
    flat_factor = _clamp((12.0 - height) / 10.0, 0.0, 1.0)
    area_factor = _clamp(footprint / 12000.0, 0.0, 1.0)
    contact_risk = _clamp((0.08 - contact_ratio) / 0.08, 0.0, 1.0)
    risk = _clamp(
        0.35 * thin_factor
        + 0.25 * flat_factor
        + 0.2 * area_factor
        + 0.2 * contact_risk,
        0.0,
        1.0,
    )
    candidate = minimum_extent <= 4.0 and height <= 12.0 and footprint >= 600.0
    if not candidate or risk < 0.32:
        level = "off"
    elif risk >= 0.62:
        level = "high"
    else:
        level = "medium"
    return {
        "level": level,
        "risk": round(risk, 4),
        "thin_factor": round(thin_factor, 4),
        "flat_factor": round(flat_factor, 4),
        "area_factor": round(area_factor, 4),
        "contact_risk": round(contact_risk, 4),
        "minimum_extent_mm": round(minimum_extent, 4),
        "height_mm": round(height, 4),
        "footprint_area_mm2": round(footprint, 3),
        "bed_contact_ratio": round(contact_ratio, 6),
    }


def recommend_print_settings(
    goal: str,
    settings: dict[str, Any],
    geometry: dict[str, Any],
) -> Recommendation:
    if goal not in PRINT_GOALS:
        raise ValueError(f"unsupported print goal: {goal}")
    bbox_size = geometry.get("bbox_model_mm", {}).get("size", [100.0, 100.0, 50.0])
    dimensions = sorted(max(float(value), 1.0) for value in bbox_size)
    minimum_extent, _middle_extent, maximum_extent = dimensions
    width = max(float(bbox_size[0]), 1.0)
    depth = max(float(bbox_size[1]), 1.0)
    height = max(float(bbox_size[2]), 1.0)
    footprint = width * depth
    triangle_count = max(int(geometry.get("triangle_count", 0)), 1)
    support_ratio = float(geometry.get("overhang_area_ratio", 0.0))
    support_area = float(geometry.get("overhang_area_mm2", 0.0))
    if "geometric_complexity" in geometry:
        complexity = _clamp(float(geometry["geometric_complexity"]), 0.0, 1.0)
    else:
        complexity = _clamp(math.log10(triangle_count + 1) / 6.0, 0.0, 1.0)
    height_factor = _clamp(height / 200.0, 0.0, 1.0)
    vertical_slender = height / max(math.sqrt(footprint), 1.0)
    aspect_ratio = maximum_extent / minimum_extent
    horizontal_slender_factor = _clamp((aspect_ratio - 2.5) / 6.0, 0.0, 1.0)
    vertical_slender_factor = _clamp(vertical_slender / 2.5, 0.0, 1.0)
    slender_factor = max(horizontal_slender_factor, vertical_slender_factor)
    overhang_factor = _clamp(support_ratio / 0.15, 0.0, 1.0)

    min_layer = _number(settings, "min_layer_height", 0.08)
    max_layer = _number(settings, "max_layer_height", 0.32)
    nozzle_diameter = _number(settings, "nozzle_diameter", 0.4)
    max_layer = min(max_layer, max(min_layer, nozzle_diameter * 0.75))
    machine_speed = max(
        _number(settings, "machine_max_speed_x", 800.0),
        _number(settings, "machine_max_speed_y", 800.0),
    )
    base_outer = _number(settings, "outer_wall_speed", 120.0)
    base_inner = _number(settings, "inner_wall_speed", 180.0)
    base_infill = _number(settings, "sparse_infill_speed", 200.0)

    if goal == "strength":
        walls = round(
            _clamp(3.5 + 0.9 * height_factor + 0.7 * slender_factor, 3, 5)
        )
        infill = round(
            _clamp(29 + 7 * slender_factor + 4 * height_factor + 2 * complexity, 28, 40)
        )
        layer = _clamp(0.16, min_layer, max_layer)
        shell_target_mm = 0.8
        speed_factor = 0.58 + 0.08 * complexity
    elif goal == "surface":
        walls = round(_clamp(2.2 + 0.35 * slender_factor + 0.8 * complexity, 2, 4))
        infill = round(
            _clamp(15 + 4 * slender_factor + 3 * height_factor, 15, 24)
        )
        layer = _clamp(
            0.12 if complexity >= 0.35 or overhang_factor >= 0.55 else 0.16,
            min_layer,
            max_layer,
        )
        shell_target_mm = 0.8
        speed_factor = 0.38 + 0.08 * complexity
    elif goal == "speed":
        walls = 3 if slender_factor >= 0.45 or complexity >= 0.45 else 2
        infill = round(
            _clamp(10 + 4 * slender_factor + 2 * height_factor, 10, 18)
        )
        layer = _clamp(0.24, min_layer, max_layer)
        shell_target_mm = 0.6
        speed_factor = 0.82 - 0.12 * complexity
    elif goal == "economy":
        walls = 3 if slender_factor >= 0.5 else 2
        infill = round(
            _clamp(8 + 3 * slender_factor + 2 * height_factor, 8, 14)
        )
        layer = _clamp(0.24, min_layer, max_layer)
        shell_target_mm = 0.6
        speed_factor = 0.70 - 0.08 * complexity
    else:
        walls = round(
            _clamp(2.2 + 0.8 * height_factor + 0.5 * slender_factor, 2, 4)
        )
        infill = round(
            _clamp(
                16 + 7 * slender_factor + 3 * height_factor + 2 * complexity,
                15,
                27,
            )
        )
        layer = _clamp(0.20, min_layer, max_layer)
        shell_target_mm = 0.8
        speed_factor = 0.66 + 0.04 * complexity

    shells = int(_clamp(math.ceil(shell_target_mm / layer - 1e-9), 3, 6))
    existing_support = _text(settings, "enable_support") == "1"
    if support_area >= 35 and support_ratio >= 0.008:
        support_needed = True
        support_source = "geometry_high_evidence"
    elif support_area < 15 or support_ratio < 0.004:
        support_needed = False
        support_source = "geometry_low_evidence"
    else:
        support_needed = existing_support
        support_source = "preserved_input"
    support_threshold = round(_clamp(46 - 9 * overhang_factor, 35, 48))
    interface_target_mm = 0.8 if goal == "surface" else 0.6
    interface_layers = int(
        _clamp(math.ceil(interface_target_mm / layer - 1e-9), 2, 4)
    )

    overrides: dict[str, Any] = {
        "enable_support": "1" if support_needed else "0",
        "sparse_infill_density": f"{infill}%",
        "sparse_infill_pattern": "gyroid",
        "wall_loops": str(walls),
        "top_shell_layers": str(shells),
        "bottom_shell_layers": str(shells),
        "layer_height": f"{layer:.3g}",
    }
    if support_needed:
        overrides.update(
            {
                "support_type": "tree(auto)",
                "support_threshold_angle": str(support_threshold),
                "support_interface_top_layers": str(interface_layers),
                "support_interface_bottom_layers": str(interface_layers),
            }
        )

    material_type = _text(settings, "filament_type").upper()
    if "TPU" in material_type or "TPE" in material_type or "FLEX" in material_type:
        speed_factor *= 0.6
    volumetric_limit = _positive_volumetric_limit(settings)
    line_width = _number(settings, "line_width", nozzle_diameter * 1.05)
    outer_width = _number(settings, "outer_wall_line_width", line_width)
    inner_width = _number(settings, "inner_wall_line_width", line_width)
    infill_width = _number(settings, "sparse_infill_line_width", line_width)
    support_width = _number(settings, "support_line_width", line_width)
    outer_speed, outer_limit = _flow_limited_speed(
        base_outer * speed_factor,
        line_width=outer_width,
        layer_height=layer,
        volumetric_limit=volumetric_limit,
        machine_speed=machine_speed,
        lower_bound=35,
    )
    inner_speed, inner_limit = _flow_limited_speed(
        base_inner * (speed_factor + 0.12),
        line_width=inner_width,
        layer_height=layer,
        volumetric_limit=volumetric_limit,
        machine_speed=machine_speed,
        lower_bound=45,
    )
    infill_speed, infill_limit = _flow_limited_speed(
        base_infill * (speed_factor + 0.18),
        line_width=infill_width,
        layer_height=layer,
        volumetric_limit=volumetric_limit,
        machine_speed=machine_speed,
        lower_bound=50,
    )
    overrides.update(
        {
            "outer_wall_speed": str(outer_speed),
            "inner_wall_speed": str(inner_speed),
            "sparse_infill_speed": str(infill_speed),
        }
    )
    support_limit = machine_speed
    if support_needed:
        support_speed, support_limit = _flow_limited_speed(
            base_inner * (speed_factor + 0.02),
            line_width=support_width,
            layer_height=layer,
            volumetric_limit=volumetric_limit,
            machine_speed=machine_speed,
            lower_bound=45,
        )
        overrides["support_speed"] = str(support_speed)

    warping = _warping_assessment(geometry)
    warping_controls: dict[str, str] = {}
    if warping["level"] != "off":
        high_risk = warping["level"] == "high"
        if "brim_type" in settings:
            overrides["brim_type"] = "auto_brim"
            warping_controls["brim_type"] = "auto_brim"

        if "brim_width" in settings:
            current_brim = _number(settings, "brim_width", 0.0)
            target_brim = max(current_brim, 10.0 if high_risk else 8.0)
            if target_brim > current_brim + 1e-9:
                value = f"{target_brim:g}"
                overrides["brim_width"] = value
                warping_controls["brim_width"] = value

        initial_targets = {
            "initial_layer_speed": 45.0 if high_risk else 50.0,
            "initial_layer_infill_speed": 80.0 if high_risk else 90.0,
        }
        for key, target in initial_targets.items():
            if key not in settings:
                continue
            current = _number(settings, key, target)
            value = min(current, target) if current > 0 else target
            if current <= 0 or value < current - 1e-9:
                rendered = f"{value:g}"
                overrides[key] = rendered
                warping_controls[key] = rendered

        if "initial_layer_line_width" in settings:
            current_width = _number(settings, "initial_layer_line_width", line_width)
            target_width = min(
                nozzle_diameter * 1.4,
                max(current_width, 0.54 if high_risk else 0.5),
            )
            if target_width > current_width + 1e-9:
                value = f"{target_width:g}"
                overrides["initial_layer_line_width"] = value
                warping_controls["initial_layer_line_width"] = value

        fan_layer_targets = {
            "close_fan_the_first_x_layers": 3 if high_risk else 2,
            "full_fan_speed_layer": 3 if high_risk else 2,
        }
        for key, target in fan_layer_targets.items():
            if key not in settings:
                continue
            current = int(_number(settings, key, 0.0))
            if target > current:
                value = str(target)
                overrides[key] = value
                warping_controls[key] = value

        if material_type:
            fan_targets: tuple[float, float] | None = None
            if "PLA" in material_type:
                fan_targets = (85.0, 75.0) if high_risk else (95.0, 85.0)
            elif "PETG" in material_type:
                fan_targets = (70.0, 50.0) if high_risk else (85.0, 60.0)
            elif "ABS" in material_type or "ASA" in material_type:
                fan_targets = (35.0, 20.0) if high_risk else (50.0, 30.0)
            if fan_targets is not None:
                for key, target in zip(
                    ("fan_max_speed", "fan_min_speed"),
                    fan_targets,
                ):
                    if key not in settings:
                        continue
                    current = _number(settings, key, target)
                    if current > target:
                        value = f"{target:g}"
                        overrides[key] = value
                        warping_controls[key] = value

    metrics = {
        "width_mm": round(width, 3),
        "depth_mm": round(depth, 3),
        "height_mm": round(height, 3),
        "footprint_area_mm2": round(footprint, 3),
        "triangle_count": triangle_count,
        "complexity_factor": round(complexity, 4),
        "height_factor": round(height_factor, 4),
        "aspect_ratio": round(aspect_ratio, 4),
        "vertical_slenderness": round(vertical_slender, 4),
        "slenderness_factor": round(slender_factor, 4),
        "overhang_ratio": round(support_ratio, 5),
        "overhang_factor": round(overhang_factor, 4),
        "support_needed": support_needed,
        "support_source": support_source,
        "shell_target_mm": shell_target_mm,
        "material_type": material_type or "unknown",
        "volumetric_limit_mm3_s": round(volumetric_limit, 3)
        if volumetric_limit
        else None,
        "speed_limits_mm_s": {
            "outer_wall": outer_limit,
            "inner_wall": inner_limit,
            "sparse_infill": infill_limit,
            "support": round(support_limit, 2),
        },
        "warping": {
            **warping,
            "controls": warping_controls,
        },
    }
    assumptions = [
        f"User objective `{goal}` is the dominant tradeoff.",
        "The active printer and material profiles remain unchanged.",
        "Tree supports are the default because they are broadly applicable and reduce contact area.",
    ]
    decision_summary = [
        (
            f"Selected {walls} walls, {shells} top/bottom shells, "
            f"{infill}% Gyroid infill from the measured height, slenderness, "
            f"complexity, and overhang evidence."
        ),
        (
            f"Supports are {'on' if support_needed else 'off'} from "
            f"`{support_source}` evidence"
            + (
                f"; tree(auto) uses a {support_threshold}° threshold and "
                f"{interface_layers} interface layers."
                if support_needed
                else "."
            )
        ),
        (
            f"Set layer height to {layer:.3g} mm and outer/inner/infill speeds "
            f"to {outer_speed}/{inner_speed}/{infill_speed} mm/s after applying "
            "profile, machine, and volumetric-flow limits."
        ),
    ]
    if warping["level"] != "off":
        assumptions.append(
            "Thin-part warping controls are active; temperatures, flow, and "
            "machine limits remain unchanged."
        )
        decision_summary.append(
            f"Added {warping['level']} thin-part warping protection with "
            f"{warping_controls.get('brim_width', 'existing')} mm brim and "
            f"first-layer speed {warping_controls.get('initial_layer_speed', 'profile')} mm/s."
        )
    return Recommendation(
        goal=goal,
        overrides=overrides,
        assumptions=assumptions,
        decision_summary=decision_summary,
        metrics=metrics,
    )

