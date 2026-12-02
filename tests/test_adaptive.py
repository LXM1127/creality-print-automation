from __future__ import annotations

from helpers import base_settings
from pytest import approx

from creality_print_automation.adaptive import recommend_print_settings
from creality_print_automation.orientation import select_best_orientation


def _box(width: float, depth: float, height: float):
    vertices = [
        (0.0, 0.0, 0.0),
        (width, 0.0, 0.0),
        (width, depth, 0.0),
        (0.0, depth, 0.0),
        (0.0, 0.0, height),
        (width, 0.0, height),
        (width, depth, height),
        (0.0, depth, height),
    ]
    triangles = [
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
    return vertices, triangles


def test_orientation_search_preserves_authored_face_until_reviewed() -> None:
    vertices, triangles = _box(10.0, 20.0, 30.0)
    result = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
    )

    best = min(result.candidates, key=lambda candidate: candidate.score)
    assert best.score < result.original.score
    assert result.changed is False
    assert result.selected.candidate_id == "original"

    forced = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
        mode=best.candidate_id,
    )
    assert forced.changed is True
    assert forced.selected.candidate_id == best.candidate_id
    assert forced.selected.contact_area_mm2 == approx(600.0)
    assert forced.selected.center_supported is True

    preserved = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
        mode="preserve",
    )
    assert preserved.changed is False
    assert preserved.selected.candidate_id == "original"
    assert preserved.mode == "preserve"


def test_long_axis_up_rotates_the_longest_extent_to_vertical() -> None:
    vertices, triangles = _box(60.0, 20.0, 10.0)
    result = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
        mode="long_axis_up",
    )

    assert result.changed is True
    assert result.selected.candidate_id == "long_axis"
    assert result.selected.height_mm == approx(60.0)
    assert result.selected.width_mm == approx(10.0)
    assert result.selected.depth_mm == approx(20.0)


def test_strength_and_economy_recommendations_differ() -> None:
    settings = base_settings()
    geometry = {
        "bbox_model_mm": {"size": [70.0, 40.0, 110.0]},
        "triangle_count": 12000,
        "overhang_area_ratio": 0.08,
        "overhang_area_mm2": 1200.0,
    }
    strength = recommend_print_settings("strength", settings, geometry)
    economy = recommend_print_settings("economy", settings, geometry)

    assert strength.overrides["support_type"] == "tree(auto)"
    assert strength.overrides["enable_support"] == "1"
    assert int(strength.overrides["wall_loops"]) > int(economy.overrides["wall_loops"])
    assert int(str(strength.overrides["sparse_infill_density"]).rstrip("%")) > int(
        str(economy.overrides["sparse_infill_density"]).rstrip("%")
    )
    assert strength.overrides["sparse_infill_pattern"] == "gyroid"


def test_strength_recommendation_adapts_to_geometry() -> None:
    settings = base_settings()
    large_flat = {
        "bbox_model_mm": {"size": [180.0, 160.0, 25.0]},
        "triangle_count": 500,
        "overhang_area_ratio": 0.005,
        "overhang_area_mm2": 40.0,
    }
    tall_slender = {
        "bbox_model_mm": {"size": [25.0, 25.0, 180.0]},
        "triangle_count": 50000,
        "overhang_area_ratio": 0.10,
        "overhang_area_mm2": 1600.0,
    }
    flat_result = recommend_print_settings("strength", settings, large_flat)
    tall_result = recommend_print_settings("strength", settings, tall_slender)

    assert int(tall_result.overrides["wall_loops"]) >= int(
        flat_result.overrides["wall_loops"]
    )
    assert int(str(tall_result.overrides["sparse_infill_density"]).rstrip("%")) > int(
        str(flat_result.overrides["sparse_infill_density"]).rstrip("%")
    )
    assert tall_result.metrics["slenderness_factor"] > flat_result.metrics[
        "slenderness_factor"
    ]


def test_balanced_horizontal_rod_uses_aspect_ratio_and_flow_limit() -> None:
    settings = base_settings()
    settings.update(
        {
            "line_width": "0.42",
            "outer_wall_line_width": "0.42",
            "inner_wall_line_width": "0.45",
            "sparse_infill_line_width": "0.45",
            "support_line_width": "0.42",
            "filament_type": ["PLA"],
            "filament_max_volumetric_speed": ["23"],
        }
    )
    geometry = {
        "bbox_model_mm": {"size": [20.0, 150.826, 20.0]},
        "triangle_count": 83518,
        "overhang_area_ratio": 0.18987,
        "overhang_area_mm2": 1727.082,
        "geometric_complexity": 0.295,
    }

    result = recommend_print_settings("balanced", settings, geometry)
    density = int(str(result.overrides["sparse_infill_density"]).rstrip("%"))

    assert result.overrides["wall_loops"] == "3"
    assert 20 <= density <= 23
    assert result.overrides["layer_height"] == "0.2"
    assert result.overrides["top_shell_layers"] == "4"
    assert result.overrides["enable_support"] == "1"
    assert result.metrics["support_source"] == "geometry_high_evidence"
    assert int(result.overrides["inner_wall_speed"]) <= 235


def test_small_compact_part_stays_light_and_disables_low_evidence_support() -> None:
    settings = base_settings()
    settings.update(
        {
            "line_width": "0.42",
            "outer_wall_line_width": "0.42",
            "inner_wall_line_width": "0.45",
            "sparse_infill_line_width": "0.45",
            "filament_max_volumetric_speed": ["23"],
        }
    )
    geometry = {
        "bbox_model_mm": {"size": [20.0, 20.0, 10.0]},
        "triangle_count": 3000,
        "overhang_area_ratio": 0.001,
        "overhang_area_mm2": 2.0,
        "geometric_complexity": 0.08,
    }

    result = recommend_print_settings("balanced", settings, geometry)

    assert result.overrides["wall_loops"] == "2"
    assert result.overrides["enable_support"] == "0"
    assert "support_type" not in result.overrides


def test_tpu_speed_is_substantially_reduced() -> None:
    settings = base_settings()
    settings.update(
        {
            "filament_type": ["TPU"],
            "filament_max_volumetric_speed": ["12"],
            "line_width": "0.42",
            "inner_wall_line_width": "0.45",
        }
    )
    geometry = {
        "bbox_model_mm": {"size": [60.0, 60.0, 80.0]},
        "triangle_count": 5000,
        "overhang_area_ratio": 0.02,
        "overhang_area_mm2": 80.0,
        "geometric_complexity": 0.1,
    }

    result = recommend_print_settings("balanced", settings, geometry)

    assert int(result.overrides["outer_wall_speed"]) < 100
    assert int(result.overrides["inner_wall_speed"]) < 120


def test_thin_large_part_gets_warping_protection() -> None:
    settings = base_settings()
    settings.update(
        {
            "brim_type": "no_brim",
            "brim_width": "3",
            "initial_layer_speed": "60",
            "initial_layer_infill_speed": "105",
            "initial_layer_line_width": "0.5",
            "close_fan_the_first_x_layers": ["1"],
            "full_fan_speed_layer": ["0"],
            "fan_max_speed": ["100"],
            "fan_min_speed": ["100"],
            "filament_type": ["PLA"],
        }
    )
    geometry = {
        "bbox_model_mm": {"size": [100.0, 100.0, 2.0]},
        "triangle_count": 5000,
        "overhang_area_ratio": 0.01,
        "overhang_area_mm2": 20.0,
        "geometric_complexity": 0.2,
        "bed_contact_ratio": 0.95,
    }

    result = recommend_print_settings("balanced", settings, geometry)

    assert result.metrics["warping"]["level"] == "high"
    assert result.overrides["brim_type"] == "auto_brim"
    assert result.overrides["brim_width"] == "10"
    assert result.overrides["initial_layer_speed"] == "45"
    assert result.overrides["initial_layer_infill_speed"] == "80"
    assert result.overrides["initial_layer_line_width"] == "0.54"
    assert result.overrides["close_fan_the_first_x_layers"] == "3"
    assert result.overrides["full_fan_speed_layer"] == "3"
    assert result.overrides["fan_max_speed"] == "85"
    assert result.overrides["fan_min_speed"] == "75"
    assert "nozzle_temperature" not in result.overrides


def test_thick_plate_does_not_enable_warping_controls() -> None:
    settings = base_settings()
    settings.update(
        {
            "brim_type": "no_brim",
            "brim_width": "3",
            "initial_layer_speed": "60",
            "initial_layer_infill_speed": "105",
            "initial_layer_line_width": "0.5",
            "close_fan_the_first_x_layers": ["1"],
            "full_fan_speed_layer": ["0"],
            "fan_max_speed": ["100"],
            "fan_min_speed": ["100"],
        }
    )
    geometry = {
        "bbox_model_mm": {"size": [100.0, 100.0, 8.0]},
        "triangle_count": 5000,
        "overhang_area_ratio": 0.01,
        "overhang_area_mm2": 20.0,
        "geometric_complexity": 0.2,
        "bed_contact_ratio": 0.95,
    }

    result = recommend_print_settings("balanced", settings, geometry)

    assert result.metrics["warping"]["level"] == "off"
    assert "brim_width" not in result.overrides
    assert "initial_layer_speed" not in result.overrides
    assert "close_fan_the_first_x_layers" not in result.overrides
    assert "fan_max_speed" not in result.overrides

