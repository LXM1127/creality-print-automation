from __future__ import annotations

from pathlib import Path

import pytest

from creality_print_automation.errors import EnvironmentProblem
from creality_print_automation.orientation import select_best_orientation
from creality_print_automation.visual import (
    assess_visual_review,
    render_orientation_review,
    validate_visual_review,
)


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


def test_small_flat_part_skips_visual_review() -> None:
    assessment = assess_visual_review(
        {
            "bbox_model_mm": {"size": [40.0, 30.0, 5.0]},
            "triangle_count": 5000,
            "overhang_area_ratio": 0.0,
        },
        {
            "changed": False,
            "selected": {
                "contact_ratio": 0.2,
                "support_ratio": 0.0,
                "center_supported": True,
            },
            "top_candidates": [{"score": 0.1}, {"score": 0.8}],
        },
    )
    assert assessment["status"] == "skipped"
    assert assessment["basic_class"] == "small_flat"


def test_complex_slender_part_requires_visual_review() -> None:
    assessment = assess_visual_review(
        {
            "bbox_model_mm": {"size": [20.0, 150.0, 20.0]},
            "triangle_count": 83518,
            "overhang_area_ratio": 0.18,
        },
        {
            "changed": True,
            "selected": {
                "contact_ratio": 0.016,
                "support_ratio": 0.18,
                "center_supported": False,
            },
            "top_candidates": [{"score": 0.4}, {"score": 0.45}],
        },
    )
    assert assessment["status"] == "required"
    assert assessment["basic_class"] == "complex"
    assert len(assessment["reasons"]) >= 3


def test_orientation_review_renders_png_and_token(tmp_path: Path) -> None:
    vertices, triangles = _box(20.0, 30.0, 10.0)
    orientation = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
        mode="preserve",
    )
    result = render_orientation_review(
        vertices,
        triangles,
        orientation,
        tmp_path,
        source_sha256="a" * 64,
    )

    assert result["review_token"]
    assert len(result["images"]) == 2
    for image in result["images"]:
        path = Path(image["path"])
        assert path.is_file()
        assert path.stat().st_size > 1000

    alternatives = [
        candidate
        for candidate in orientation.candidates
        if candidate.candidate_id != "original"
    ]
    assert alternatives
    alternative = min(
        alternatives,
        key=lambda candidate: candidate.score,
    )
    forced_orientation = select_best_orientation(
        vertices,
        triangles,
        printable_width=220.0,
        printable_depth=220.0,
        printable_height=250.0,
        mode=alternative.candidate_id,
    )
    forced_result = render_orientation_review(
        vertices,
        triangles,
        forced_orientation,
        tmp_path / "forced",
        source_sha256="a" * 64,
    )
    assert forced_result["review_token"] == result["review_token"]


def test_visual_token_and_note_are_required() -> None:
    with pytest.raises(EnvironmentProblem) as missing:
        validate_visual_review("expected", None, None)
    assert missing.value.code == "visual_review_required"

    with pytest.raises(EnvironmentProblem) as note:
        validate_visual_review("expected", "expected", "")
    assert note.value.code == "visual_review_note_required"
