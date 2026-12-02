"""Candidate-bed-face search and model-aware orientation scoring."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

Point = tuple[float, float, float]
Triangle = tuple[int, int, int]
Vector = tuple[float, float, float]


@dataclass(frozen=True)
class OrientationMetrics:
    candidate_id: str
    source_normal: Vector
    width_mm: float
    depth_mm: float
    height_mm: float
    footprint_area_mm2: float
    contact_area_mm2: float
    contact_ratio: float
    support_area_mm2: float
    support_projected_area_mm2: float
    support_ratio: float
    center_supported: bool
    score: float
    rotation: tuple[float, ...]
    vertices: tuple[Point, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "source_normal": list(self.source_normal),
            "width_mm": round(self.width_mm, 3),
            "depth_mm": round(self.depth_mm, 3),
            "height_mm": round(self.height_mm, 3),
            "footprint_area_mm2": round(self.footprint_area_mm2, 3),
            "contact_area_mm2": round(self.contact_area_mm2, 3),
            "contact_ratio": round(self.contact_ratio, 5),
            "support_area_mm2": round(self.support_area_mm2, 3),
            "support_projected_area_mm2": round(
                self.support_projected_area_mm2,
                3,
            ),
            "support_ratio": round(self.support_ratio, 5),
            "center_supported": self.center_supported,
            "score": round(self.score, 6),
        }


@dataclass(frozen=True)
class OrientationResult:
    selected: OrientationMetrics
    candidates: list[OrientationMetrics]
    original: OrientationMetrics
    changed: bool
    selection_reason: str
    mode: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "selected": self.selected.as_dict(),
            "original": self.original.as_dict(),
            "changed": self.changed,
            "mode": self.mode,
            "selection_reason": self.selection_reason,
            "candidate_count": len(self.candidates),
            "top_candidates": [
                candidate.as_dict()
                for candidate in sorted(self.candidates, key=lambda item: item.score)[:8]
            ],
        }


def _sub(a: Point, b: Point) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vector, b: Vector) -> Vector:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(value: Vector) -> float:
    return math.sqrt(_dot(value, value))


def _normalized(value: Vector) -> Vector | None:
    length = _length(value)
    if length <= 1e-12:
        return None
    return (value[0] / length, value[1] / length, value[2] / length)


def _triangle_area_normal(a: Point, b: Point, c: Point) -> tuple[float, Vector | None]:
    normal = _cross(_sub(b, a), _sub(c, a))
    length = _length(normal)
    if length <= 1e-12:
        return 0.0, None
    return length / 2.0, (normal[0] / length, normal[1] / length, normal[2] / length)


def _identity_rotation() -> tuple[float, ...]:
    return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def _rotation_for_normal(normal: Vector) -> tuple[float, ...]:
    target = (0.0, 0.0, -1.0)
    dot = max(-1.0, min(1.0, _dot(normal, target)))
    if dot > 1.0 - 1e-10:
        return _identity_rotation()
    if dot < -1.0 + 1e-10:
        return (1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, -1.0)
    axis = _cross(normal, target)
    qw = 1.0 + dot
    qx, qy, qz = axis
    norm = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
    qw, qx, qy, qz = qw / norm, qx / norm, qy / norm, qz / norm
    return (
        1.0 - 2.0 * (qy * qy + qz * qz),
        2.0 * (qx * qy - qz * qw),
        2.0 * (qx * qz + qy * qw),
        2.0 * (qx * qy + qz * qw),
        1.0 - 2.0 * (qx * qx + qz * qz),
        2.0 * (qy * qz - qx * qw),
        2.0 * (qx * qz - qy * qw),
        2.0 * (qy * qz + qx * qw),
        1.0 - 2.0 * (qx * qx + qy * qy),
    )


def _rotate(point: Point, rotation: tuple[float, ...]) -> Point:
    x, y, z = point
    return (
        rotation[0] * x + rotation[1] * y + rotation[2] * z,
        rotation[3] * x + rotation[4] * y + rotation[5] * z,
        rotation[6] * x + rotation[7] * y + rotation[8] * z,
    )


def _convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique = sorted(set(points))
    if len(unique) < 3:
        return unique

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _point_in_convex_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    if len(polygon) < 3:
        return False
    x, y = point
    sign = 0
    for index, first in enumerate(polygon):
        second = polygon[(index + 1) % len(polygon)]
        cross = (second[0] - first[0]) * (y - first[1]) - (second[1] - first[1]) * (
            x - first[0]
        )
        if abs(cross) <= 1e-9:
            continue
        current = 1 if cross > 0 else -1
        if sign == 0:
            sign = current
        elif sign != current:
            return False
    return True


def _volume_center(vertices: list[Point], triangles: list[Triangle]) -> tuple[float, float, float]:
    signed_volume = 0.0
    center = [0.0, 0.0, 0.0]
    for ia, ib, ic in triangles:
        a, b, c = vertices[ia], vertices[ib], vertices[ic]
        volume = _dot(a, _cross(b, c)) / 6.0
        signed_volume += volume
        for axis in range(3):
            center[axis] += volume * (a[axis] + b[axis] + c[axis]) / 4.0
    if abs(signed_volume) > 1e-6:
        return tuple(value / signed_volume for value in center)  # type: ignore[return-value]

    area_sum = 0.0
    center = [0.0, 0.0, 0.0]
    for ia, ib, ic in triangles:
        a, b, c = vertices[ia], vertices[ib], vertices[ic]
        area, normal = _triangle_area_normal(a, b, c)
        if normal is None:
            continue
        area_sum += area
        for axis in range(3):
            center[axis] += area * (a[axis] + b[axis] + c[axis]) / 3.0
    if area_sum <= 1e-12:
        return (0.0, 0.0, 0.0)
    return tuple(value / area_sum for value in center)  # type: ignore[return-value]


def _candidate_metrics(
    *,
    candidate_id: str,
    source_normal: Vector,
    rotation: tuple[float, ...],
    vertices: list[Point],
    triangles: list[Triangle],
    printable_width: float,
    printable_depth: float,
    printable_height: float,
) -> OrientationMetrics | None:
    rotated = [_rotate(point, rotation) for point in vertices]
    min_z = min(point[2] for point in rotated)
    vertices_world = [(x, y, z - min_z) for x, y, z in rotated]
    xs = [point[0] for point in vertices_world]
    ys = [point[1] for point in vertices_world]
    zs = [point[2] for point in vertices_world]
    width = max(xs) - min(xs)
    depth = max(ys) - min(ys)
    height = max(zs) - min(zs)
    if (
        width <= 1e-8
        or depth <= 1e-8
        or height <= 1e-8
        or printable_height <= 0
        or height > printable_height + 1e-6
    ):
        return None
    if not (
        (width <= printable_width + 1e-6 and depth <= printable_depth + 1e-6)
        or (depth <= printable_width + 1e-6 and width <= printable_depth + 1e-6)
    ):
        return None

    contact_tol = max(0.25, height * 0.001)
    contact_area = 0.0
    support_area = 0.0
    support_projected = 0.0
    total_area = 0.0
    contact_points: list[tuple[float, float]] = []
    for ia, ib, ic in triangles:
        a, b, c = vertices_world[ia], vertices_world[ib], vertices_world[ic]
        area, normal = _triangle_area_normal(a, b, c)
        if normal is None:
            continue
        total_area += area
        triangle_min_z = min(a[2], b[2], c[2])
        if normal[2] < -0.85 and triangle_min_z <= contact_tol:
            contact_area += area
            contact_points.extend(((a[0], a[1]), (b[0], b[1]), (c[0], c[1])))
        if normal[2] < -0.70710678 and triangle_min_z > contact_tol:
            support_area += area
            support_projected += area * abs(normal[2])

    contact_hull = _convex_hull(contact_points)
    center = _volume_center(vertices_world, triangles)
    center_supported = _point_in_convex_polygon((center[0], center[1]), contact_hull)
    footprint_area = width * depth
    contact_ratio = contact_area / max(footprint_area, 1e-9)
    support_ratio = support_projected / max(total_area, 1e-9)
    height_ratio = height / printable_height
    footprint_ratio = footprint_area / max(printable_width * printable_depth, 1e-9)
    support_penalty = 3.2 * support_ratio
    height_penalty = 1.0 * height_ratio
    footprint_penalty = 0.6 * footprint_ratio
    stability_penalty = 0.0 if center_supported else 1.8
    thin_base_penalty = max(0.0, 0.06 - contact_ratio) * 12.0
    contact_bonus = 0.6 * min(contact_ratio, 1.0)
    score = (
        support_penalty
        + height_penalty
        + footprint_penalty
        + stability_penalty
        + thin_base_penalty
        - contact_bonus
    )
    return OrientationMetrics(
        candidate_id=candidate_id,
        source_normal=source_normal,
        width_mm=width,
        depth_mm=depth,
        height_mm=height,
        footprint_area_mm2=footprint_area,
        contact_area_mm2=contact_area,
        contact_ratio=contact_ratio,
        support_area_mm2=support_area,
        support_projected_area_mm2=support_projected,
        support_ratio=support_ratio,
        center_supported=center_supported,
        score=score,
        rotation=rotation,
        vertices=tuple(vertices_world),
    )


def select_best_orientation(
    vertices: list[Point],
    triangles: list[Triangle],
    *,
    printable_width: float,
    printable_depth: float,
    printable_height: float,
    mode: str = "auto",
) -> OrientationResult:
    if mode not in {"auto", "preserve", "long_axis_up"} and not mode.startswith("face_"):
        raise ValueError(f"unsupported orientation mode: {mode}")
    if not vertices or not triangles:
        raise ValueError("orientation search requires vertices and triangles")
    clusters: list[dict[str, Any]] = []
    for ia, ib, ic in triangles:
        a, b, c = vertices[ia], vertices[ib], vertices[ic]
        area, normal = _triangle_area_normal(a, b, c)
        if normal is None:
            continue
        match = None
        for cluster in clusters:
            if _dot(normal, cluster["normal"]) >= 0.996:
                match = cluster
                break
        if match is None:
            clusters.append({"normal": normal, "area": area})
        else:
            total = match["area"] + area
            match["normal"] = _normalized(
                (
                    match["normal"][0] * match["area"] + normal[0] * area,
                    match["normal"][1] * match["area"] + normal[1] * area,
                    match["normal"][2] * match["area"] + normal[2] * area,
                )
            ) or normal
            match["area"] = total
    clusters.sort(key=lambda item: item["area"], reverse=True)

    identity = _candidate_metrics(
        candidate_id="original",
        source_normal=(0.0, 0.0, -1.0),
        rotation=_identity_rotation(),
        vertices=vertices,
        triangles=triangles,
        printable_width=printable_width,
        printable_depth=printable_depth,
        printable_height=printable_height,
    )
    if identity is None:
        raise ValueError("the original orientation does not fit the printable volume")
    candidates = [identity]
    seen = {(0.0, 0.0, -1.0)}
    for index, cluster in enumerate(clusters[:32], 1):
        normal = cluster["normal"]
        rounded = tuple(round(value, 5) for value in normal)
        if rounded in seen:
            continue
        seen.add(rounded)
        metrics = _candidate_metrics(
            candidate_id=f"face_{index}",
            source_normal=normal,
            rotation=_rotation_for_normal(normal),
            vertices=vertices,
            triangles=triangles,
            printable_width=printable_width,
            printable_depth=printable_depth,
            printable_height=printable_height,
        )
        if metrics is not None:
            candidates.append(metrics)
    long_axis_candidate = None
    if mode == "long_axis_up":
        extent_pairs = (
            (max(point[0] for point in vertices) - min(point[0] for point in vertices), (1.0, 0.0, 0.0)),
            (max(point[1] for point in vertices) - min(point[1] for point in vertices), (0.0, 1.0, 0.0)),
            (max(point[2] for point in vertices) - min(point[2] for point in vertices), (0.0, 0.0, 1.0)),
        )
        _length_value, long_axis = max(extent_pairs, key=lambda item: item[0])
        long_axis_candidate = _candidate_metrics(
            candidate_id="long_axis",
            source_normal=long_axis,
            rotation=_rotation_for_normal(long_axis),
            vertices=vertices,
            triangles=triangles,
            printable_width=printable_width,
            printable_depth=printable_depth,
            printable_height=printable_height,
        )
        if long_axis_candidate is None:
            raise ValueError("the long-axis-up orientation does not fit the printable volume")
        candidates.append(long_axis_candidate)
    best = min(candidates, key=lambda candidate: candidate.score)
    improvement_threshold = max(0.2, abs(identity.score) * 0.15)
    improved = identity.score - best.score >= improvement_threshold
    forced = next(
        (candidate for candidate in candidates if candidate.candidate_id == mode),
        None,
    )
    if mode.startswith("face_") and forced is None:
        raise ValueError(f"orientation candidate is not available: {mode}")
    selected = (
        long_axis_candidate
        if mode == "long_axis_up"
        else forced or (best if mode == "auto" and improved else identity)
    )
    if mode == "preserve":
        reason = (
            "The original orientation was preserved by the model-specific orientation "
            "constraint."
        )
    elif mode == "long_axis_up":
        reason = (
            "The model was rotated so its longest axis is vertical, allowing a "
            "constant cross-section profile to print along the extrusion direction."
        )
    elif forced is not None:
        reason = (
            f"The orientation was explicitly confirmed as {forced.candidate_id} after "
            "mandatory visual review."
        )
    elif selected is identity:
        reason = (
            "The original orientation was retained because no alternative exceeded "
            f"the material-change threshold of {improvement_threshold:.3f}."
        )
    elif selected.support_projected_area_mm2 > identity.support_projected_area_mm2:
        reason = (
            f"Rotated {selected.candidate_id} to increase stable bed contact from "
            f"{identity.contact_area_mm2:.1f} mm² to "
            f"{selected.contact_area_mm2:.1f} mm² and reduce height from "
            f"{identity.height_mm:.1f} mm to {selected.height_mm:.1f} mm. "
            f"The projected support estimate increased from "
            f"{identity.support_projected_area_mm2:.1f} mm² to "
            f"{selected.support_projected_area_mm2:.1f} mm², so the score change "
            "reflects the combined stability, contact, height, and support tradeoff."
        )
    else:
        reason = (
            f"Rotated {selected.candidate_id} to reduce projected support area from "
            f"{identity.support_projected_area_mm2:.1f} mm² to "
            f"{selected.support_projected_area_mm2:.1f} mm² while preserving bed fit "
            f"and center support."
        )
    return OrientationResult(
        selected=selected,
        candidates=candidates,
        original=identity,
        changed=selected is not identity,
        selection_reason=reason,
        mode=mode,
    )

