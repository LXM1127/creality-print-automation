"""Basic visual-review triage and offline orientation rendering."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .errors import EnvironmentProblem, ValidationBlocked
from .orientation import OrientationMetrics, OrientationResult

VISUAL_POLICY_VERSION = 1
Point = tuple[float, float, float]
Triangle = tuple[int, int, int]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def assess_visual_review(
    geometry: dict[str, Any],
    orientation: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run the cheap gate that decides whether image review is required."""

    bbox_size = geometry.get("bbox_model_mm", {}).get("size", [0.0, 0.0, 0.0])
    extents = sorted(max(_number(value), 0.001) for value in bbox_size)
    longest, shortest = extents[-1], extents[0]
    triangle_count = int(geometry.get("triangle_count", 0) or 0)
    aspect_ratio = longest / shortest
    support_ratio = _number(geometry.get("overhang_area_ratio"))
    reasons: list[str] = []

    selected = (orientation or {}).get("selected", {})
    changed = bool((orientation or {}).get("changed", False))
    contact_ratio = _number(selected.get("contact_ratio"), 1.0)
    center_supported = bool(selected.get("center_supported", True))
    selected_support_ratio = _number(selected.get("support_ratio"), support_ratio)
    top_candidates = list((orientation or {}).get("top_candidates", []))
    top_margin: float | None = None
    close_candidates = False
    if len(top_candidates) >= 2:
        first = _number(top_candidates[0].get("score"), 0.0)
        second = _number(top_candidates[1].get("score"), first)
        top_margin = abs(second - first)
        close_candidates = top_margin < max(0.2, abs(first) * 0.2)

    small_flat = (
        longest <= 50.0
        and shortest <= 10.0
        and not changed
        and selected_support_ratio < 0.03
        and contact_ratio >= 0.03
        and center_supported
    )
    if small_flat:
        return {
            "status": "skipped",
            "schema_version": VISUAL_POLICY_VERSION,
            "basic_class": "small_flat",
            "reasons": [
                "Small, flat, stable orientation has no orientation-change or support warning."
            ],
            "metrics": {
                "longest_extent_mm": round(longest, 3),
                "shortest_extent_mm": round(shortest, 3),
                "aspect_ratio": round(aspect_ratio, 5),
                "contact_ratio": round(contact_ratio, 5),
                "support_ratio": round(selected_support_ratio, 5),
            },
        }

    if triangle_count >= 50_000:
        reasons.append("High mesh complexity (at least 50,000 triangles).")
    if aspect_ratio >= 5.0:
        reasons.append("Long slender shape may have a functionally important direction.")
    if changed:
        reasons.append("Geometry recommends a materially different bed orientation.")
    if close_candidates:
        reasons.append("The top orientation candidates have a narrow score margin.")
    if contact_ratio < 0.03:
        reasons.append("The selected bed contact is unusually small.")
    if not center_supported:
        reasons.append("The model center of mass is not fully supported by the contact face.")
    if selected_support_ratio > 0.08:
        reasons.append("The selected orientation has a high projected support ratio.")

    basic_class = "simple"
    if triangle_count >= 50_000:
        basic_class = "complex"
    elif aspect_ratio >= 5.0:
        basic_class = "slender"
    elif close_candidates:
        basic_class = "ambiguous"
    elif changed:
        basic_class = "orientation_change"

    return {
        "status": "required" if reasons else "skipped",
        "schema_version": VISUAL_POLICY_VERSION,
        "basic_class": basic_class,
        "reasons": reasons or ["Basic geometry checks are sufficient for this orientation."],
        "metrics": {
            "longest_extent_mm": round(longest, 3),
            "shortest_extent_mm": round(shortest, 3),
            "aspect_ratio": round(aspect_ratio, 5),
            "contact_ratio": round(contact_ratio, 5),
            "support_ratio": round(selected_support_ratio, 5),
            "top_candidate_margin": round(top_margin, 5)
            if top_margin is not None
            else None,
        },
    }


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Point, b: Point) -> Point:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _normal(a: Point, b: Point, c: Point) -> Point:
    vector = _cross(
        (b[0] - a[0], b[1] - a[1], b[2] - a[2]),
        (c[0] - a[0], c[1] - a[1], c[2] - a[2]),
    )
    length = math.sqrt(_dot(vector, vector))
    if length <= 1e-12:
        return (0.0, 0.0, 0.0)
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _project(point: Point, view: str) -> tuple[float, float, float]:
    x, y, z = point
    if view == "iso":
        return (0.866 * x - 0.866 * y, 0.5 * x + 0.5 * y - z, x + y + z)
    if view == "front":
        return (x, -z, y)
    if view == "side":
        return (y, -z, x)
    return (x, y, -z)


def _camera_vector(view: str) -> Point:
    if view == "iso":
        return (1.0, -1.0, 1.0)
    if view == "front":
        return (0.0, -1.0, 0.0)
    if view == "side":
        return (1.0, 0.0, 0.0)
    return (0.0, 0.0, -1.0)


def _fit_projection(
    points: list[tuple[float, float]],
    box: tuple[int, int, int, int],
) -> Any:
    left, top, right, bottom = box
    min_x = min(point[0] for point in points)
    max_x = max(point[0] for point in points)
    min_y = min(point[1] for point in points)
    max_y = max(point[1] for point in points)
    scale = min(
        (right - left - 40) / max(max_x - min_x, 1e-6),
        (bottom - top - 60) / max(max_y - min_y, 1e-6),
    )

    def convert(point: tuple[float, float]) -> tuple[float, float]:
        return (
            left + 20 + (point[0] - min_x) * scale,
            top + 50 + (point[1] - min_y) * scale,
        )

    return convert


def _draw_grid(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    width_mm: float,
    depth_mm: float,
    camera: str,
) -> None:
    left, top, _right, _bottom = box
    points = [
        (x, y, 0.0)
        for x in (-width_mm / 2.0, width_mm / 2.0)
        for y in (-depth_mm / 2.0, depth_mm / 2.0)
    ]
    projected = [_project(point, camera)[:2] for point in points]
    convert = _fit_projection(projected, box)
    corners = [convert(point) for point in projected]
    draw.polygon(corners, fill=(246, 244, 237), outline=(210, 205, 194))
    draw.text((left + 18, top + 16), f"{camera.upper()}  BED", fill=(50, 58, 56))


def _draw_mesh(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    vertices: list[Point],
    triangles: list[Triangle],
    box: tuple[int, int, int, int],
    view: str,
) -> None:
    projected = [_project(point, view) for point in vertices]
    convert = _fit_projection([(point[0], point[1]) for point in projected], box)
    camera = _camera_vector(view)
    light = (0.35, -0.5, 0.8)
    faces: list[tuple[float, tuple[tuple[float, float], ...], tuple[int, int, int]]] = []
    min_z = min(point[2] for point in vertices)
    contact_tol = max(0.3, (max(point[2] for point in vertices) - min_z) * 0.003)
    for ia, ib, ic in triangles:
        a, b, c = vertices[ia], vertices[ib], vertices[ic]
        normal = _normal(a, b, c)
        if _dot(normal, camera) <= 0:
            continue
        polygon = tuple(convert(projected[index][:2]) for index in (ia, ib, ic))
        triangle_min_z = min(a[2], b[2], c[2])
        if normal[2] < -0.70710678 and triangle_min_z <= min_z + contact_tol:
            color = (82, 176, 130)
        elif normal[2] < -0.70710678:
            color = (224, 137, 71)
        else:
            shade = int(150 + 80 * max(0.0, _dot(normal, light)))
            color = (max(55, shade - 45), max(80, shade - 15), max(70, shade))
        faces.append((sum(projected[index][2] for index in (ia, ib, ic)), polygon, color))
    faces.sort(key=lambda item: item[0], reverse=True)
    for _depth, polygon, color in faces:
        draw.polygon(polygon, fill=color)


def _panel(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    *,
    title: str,
    subtitle: str,
    vertices: list[Point],
    triangles: list[Triangle],
    view: str,
    bed_size: tuple[float, float],
) -> None:
    draw.rounded_rectangle(box, radius=12, fill=(254, 253, 249), outline=(211, 207, 198))
    inner = (box[0] + 8, box[1] + 36, box[2] - 8, box[3] - 8)
    _draw_grid(draw, inner, bed_size[0], bed_size[1], view)
    _draw_mesh(image, draw, vertices, triangles, inner, view)
    draw.text((box[0] + 16, box[1] + 10), title, fill=(20, 36, 33))
    draw.text((box[0] + 16, box[3] - 22), subtitle, fill=(75, 83, 80))


def _candidate_subtitle(metrics: OrientationMetrics) -> str:
    return (
        f"contact {metrics.contact_area_mm2:.1f} mm2 | "
        f"support {metrics.support_area_mm2:.1f} mm2 | score {metrics.score:.3f}"
    )


def render_orientation_review(
    vertices: list[Point],
    triangles: list[Triangle],
    result: OrientationResult,
    output_dir: str | Path,
    *,
    source_sha256: str,
) -> dict[str, Any]:
    """Render candidate and selected-view contact sheets as PNG evidence."""

    destination = Path(output_dir).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if not vertices or not triangles:
        raise ValidationBlocked(
            "visual_review_empty_mesh",
            "Visual review requires a non-empty mesh.",
        )

    candidate_image = Image.new("RGB", (1400, 900), (238, 236, 230))
    candidate_draw = ImageDraw.Draw(candidate_image)
    candidates: list[OrientationMetrics] = [result.original]
    if result.selected.candidate_id != result.original.candidate_id:
        candidates.append(result.selected)
    for item in sorted(result.candidates, key=lambda candidate: candidate.score):
        if all(item.candidate_id != existing.candidate_id for existing in candidates):
            candidates.append(item)
        if len(candidates) == 4:
            break
    boxes = [
        (16, 16, 692, 442),
        (708, 16, 1384, 442),
        (16, 458, 692, 884),
        (708, 458, 1384, 884),
    ]
    for metrics, box in zip(candidates, boxes):
        label = (
            "ORIGINAL"
            if metrics.candidate_id == result.original.candidate_id
            else metrics.candidate_id.upper()
        )
        _panel(
            candidate_image,
            candidate_draw,
            box,
            title=label,
            subtitle=_candidate_subtitle(metrics),
            vertices=list(metrics.vertices),
            triangles=triangles,
            view="iso",
            bed_size=(metrics.width_mm + 30.0, metrics.depth_mm + 30.0),
        )
    candidates_path = destination / "orientation_candidates.png"
    candidate_image.save(candidates_path)

    selected = result.selected
    selected_image = Image.new("RGB", (1400, 900), (238, 236, 230))
    selected_draw = ImageDraw.Draw(selected_image)
    view_specs = [
        ("iso", "ISOMETRIC"),
        ("front", "FRONT"),
        ("side", "SIDE"),
        ("bottom", "BED CONTACT / BOTTOM"),
    ]
    for (view, label), box in zip(view_specs, boxes):
        _panel(
            selected_image,
            selected_draw,
            box,
            title=f"{selected.candidate_id.upper()}  {label}",
            subtitle=_candidate_subtitle(selected),
            vertices=list(selected.vertices),
            triangles=triangles,
            view=view,
            bed_size=(selected.width_mm + 30.0, selected.depth_mm + 30.0),
        )
    selected_path = destination / "selected_views.png"
    selected_image.save(selected_path)

    image_records = [
        {
            "path": str(candidates_path),
            "sha256": _sha256(candidates_path),
            "width": candidate_image.width,
            "height": candidate_image.height,
        },
        {
            "path": str(selected_path),
            "sha256": _sha256(selected_path),
            "width": selected_image.width,
            "height": selected_image.height,
        },
    ]
    candidate_signatures = [
        {
            "id": item.candidate_id,
            "score": round(item.score, 6),
            "contact_ratio": round(item.contact_ratio, 6),
            "support_ratio": round(item.support_ratio, 6),
            "center_supported": item.center_supported,
        }
        for item in sorted(result.candidates, key=lambda candidate: candidate.score)[:8]
    ]
    token_payload = json.dumps(
        {
            "policy_version": VISUAL_POLICY_VERSION,
            "source_sha256": source_sha256,
            "candidate_image_sha256": image_records[0]["sha256"],
            "candidates": candidate_signatures,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        "schema_version": VISUAL_POLICY_VERSION,
        "status": "required",
        "images": image_records,
        "review_token": hashlib.sha256(token_payload.encode("utf-8")).hexdigest(),
        "algorithm_candidate": result.selected.candidate_id,
        "original_candidate": result.original.candidate_id,
    }


def validate_visual_review(
    expected_token: str | None,
    supplied_token: str | None,
    visual_note: str | None,
) -> None:
    if not expected_token:
        return
    if not supplied_token or supplied_token != expected_token:
        raise EnvironmentProblem(
            "visual_review_required",
            "Visual review is required before this model can be sliced.",
            details={"review_token": expected_token},
        )
    if not visual_note or not visual_note.strip():
        raise EnvironmentProblem(
            "visual_review_note_required",
            "Record the visual orientation decision before slicing.",
            details={"review_token": expected_token},
        )
