"""Lightweight geometry evidence for model-aware print planning."""

from __future__ import annotations

import math
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from typing import Any

from .models import ProjectDocument

_UNIT_TO_MM = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _float(value: str | None) -> float:
    return float(value or 0.0)


@dataclass(frozen=True)
class Triangle:
    a: tuple[float, float, float]
    b: tuple[float, float, float]
    c: tuple[float, float, float]


@dataclass(frozen=True)
class Transform:
    values: tuple[float, ...] = (
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
    )

    @classmethod
    def parse(cls, value: str | None) -> Transform:
        if not value:
            return cls()
        pieces = value.split()
        if len(pieces) != 12:
            return cls()
        try:
            return cls(tuple(float(item) for item in pieces))
        except ValueError:
            return cls()

    def apply(self, point: tuple[float, float, float]) -> tuple[float, float, float]:
        x, y, z = point
        m = self.values
        return (
            x * m[0] + y * m[3] + z * m[6] + m[9],
            x * m[1] + y * m[4] + z * m[7] + m[10],
            x * m[2] + y * m[5] + z * m[8] + m[11],
        )

    def then(self, next_transform: Transform) -> Transform:
        """Compose this transform followed by `next_transform` for row vectors."""

        first = (
            (self.values[0], self.values[1], self.values[2], 0.0),
            (self.values[3], self.values[4], self.values[5], 0.0),
            (self.values[6], self.values[7], self.values[8], 0.0),
            (self.values[9], self.values[10], self.values[11], 1.0),
        )
        second = (
            (next_transform.values[0], next_transform.values[1], next_transform.values[2], 0.0),
            (next_transform.values[3], next_transform.values[4], next_transform.values[5], 0.0),
            (next_transform.values[6], next_transform.values[7], next_transform.values[8], 0.0),
            (next_transform.values[9], next_transform.values[10], next_transform.values[11], 1.0),
        )
        combined = tuple(
            tuple(sum(first[row][k] * second[k][column] for k in range(4)) for column in range(4))
            for row in range(4)
        )
        return Transform(
            (
                combined[0][0],
                combined[0][1],
                combined[0][2],
                combined[1][0],
                combined[1][1],
                combined[1][2],
                combined[2][0],
                combined[2][1],
                combined[2][2],
                combined[3][0],
                combined[3][1],
                combined[3][2],
            )
        )


@dataclass
class MeshDefinition:
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]


@dataclass
class ComponentDefinition:
    member: str
    object_id: str
    transform: Transform


@dataclass
class ObjectDefinition:
    mesh: MeshDefinition | None = None
    components: list[ComponentDefinition] = field(default_factory=list)


def _path_attribute(element: ET.Element) -> str | None:
    for key, value in element.attrib.items():
        if _local_name(key) == "path":
            return value
    return None


def _normalize_member(parent_member: str, target: str | None) -> str:
    if not target:
        return parent_member
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(parent_member), target))


def _triangle_area_and_normal(triangle: Triangle) -> tuple[float, tuple[float, float, float]]:
    ax, ay, az = triangle.a
    bx, by, bz = triangle.b
    cx, cy, cz = triangle.c
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length <= 1e-12:
        return 0.0, (0.0, 0.0, 0.0)
    return length / 2.0, (nx / length, ny / length, nz / length)


def _parse_definitions(
    zf: zipfile.ZipFile,
) -> tuple[
    dict[str, dict[str, ObjectDefinition]],
    dict[str, Any],
    dict[str, list[tuple[str, Transform]]],
    int,
]:
    definitions: dict[str, dict[str, ObjectDefinition]] = {}
    units: dict[str, float] = {}
    build_items: dict[str, list[tuple[str, Transform]]] = {}
    mesh_count = 0
    for member in zf.namelist():
        if not member.lower().endswith(".model"):
            continue
        try:
            root = ET.fromstring(zf.read(member))
        except (ET.ParseError, KeyError):
            continue
        units[member] = _UNIT_TO_MM.get(root.get("unit", "millimeter").lower(), 1.0)
        member_defs: dict[str, ObjectDefinition] = {}
        for object_element in root.iter():
            if _local_name(object_element.tag) != "object":
                continue
            object_id = object_element.get("id")
            if not object_id:
                continue
            definition = ObjectDefinition()
            for child in object_element:
                child_name = _local_name(child.tag)
                if child_name == "mesh":
                    mesh_count += 1
                    vertices: list[tuple[float, float, float]] = []
                    for element in child.iter():
                        if _local_name(element.tag) == "vertex":
                            vertices.append(
                                (
                                    _float(element.get("x")),
                                    _float(element.get("y")),
                                    _float(element.get("z")),
                                )
                            )
                    triangles: list[tuple[int, int, int]] = []
                    for element in child.iter():
                        if _local_name(element.tag) != "triangle":
                            continue
                        try:
                            indices = (
                                int(element.get("v1", "-1")),
                                int(element.get("v2", "-1")),
                                int(element.get("v3", "-1")),
                            )
                            if min(indices) < 0 or max(indices) >= len(vertices):
                                continue
                        except ValueError:
                            continue
                        triangles.append(indices)
                    definition.mesh = MeshDefinition(vertices, triangles)
                elif child_name == "components":
                    for component in child:
                        if _local_name(component.tag) != "component":
                            continue
                        child_object_id = component.get("objectid")
                        if child_object_id:
                            definition.components.append(
                                ComponentDefinition(
                                    member=_normalize_member(
                                        member,
                                        _path_attribute(component),
                                    ),
                                    object_id=child_object_id,
                                    transform=Transform.parse(component.get("transform")),
                                )
                            )
            member_defs[object_id] = definition
        definitions[member] = member_defs

        build = next(
            (element for element in root if _local_name(element.tag) == "build"),
            None,
        )
        if build is not None:
            for item in build:
                if _local_name(item.tag) != "item":
                    continue
                object_id = item.get("objectid")
                if not object_id:
                    continue
                build_items.setdefault(member, []).append(
                    (object_id, Transform.parse(item.get("transform")))
                )
    return definitions, units, build_items, mesh_count


def _collect_object_triangles(
    *,
    member: str,
    object_id: str,
    transform: Transform,
    definitions: dict[str, dict[str, ObjectDefinition]],
    units: dict[str, float],
    seen: tuple[tuple[str, str], ...] = (),
) -> list[Triangle]:
    identity = (member, object_id)
    if identity in seen:
        return []
    definition = definitions.get(member, {}).get(object_id)
    if not definition:
        return []
    result: list[Triangle] = []
    unit = units.get(member, 1.0)
    if definition.mesh:
        scaled = [
            (x * unit, y * unit, z * unit) for x, y, z in definition.mesh.vertices
        ]
        for indices in definition.mesh.triangles:
            points = [transform.apply(scaled[index]) for index in indices]
            result.append(Triangle(points[0], points[1], points[2]))
    for component in definition.components:
        combined = component.transform.then(transform)
        nested = _collect_object_triangles(
            member=component.member,
            object_id=component.object_id,
            transform=combined,
            definitions=definitions,
            units=units,
            seen=(*seen, identity),
        )
        result.extend(nested)
    return result


def _read_triangles(
    zf: zipfile.ZipFile,
) -> tuple[list[Triangle], list[tuple[float, float, float]], int, bool]:
    definitions, units, build_items, mesh_count = _parse_definitions(zf)
    triangles: list[Triangle] = []
    for member, items in build_items.items():
        for object_id, transform in items:
            triangles.extend(
                _collect_object_triangles(
                    member=member,
                    object_id=object_id,
                    transform=transform,
                    definitions=definitions,
                    units=units,
                )
            )
    transforms_applied = bool(triangles)
    if not triangles:
        for member, objects in definitions.items():
            unit = units.get(member, 1.0)
            for definition in objects.values():
                if not definition.mesh:
                    continue
                vertices = [
                    (x * unit, y * unit, z * unit) for x, y, z in definition.mesh.vertices
                ]
                triangles.extend(
                    Triangle(vertices[a], vertices[b], vertices[c])
                    for a, b, c in definition.mesh.triangles
                )
    vertices_all = [
        point for triangle in triangles for point in (triangle.a, triangle.b, triangle.c)
    ]
    return triangles, vertices_all, mesh_count, transforms_applied


def analyze_geometry(project: ProjectDocument) -> dict[str, Any]:
    with zipfile.ZipFile(project.path, "r") as zf:
        triangles, vertices, mesh_count, transforms_applied = _read_triangles(zf)

    if not vertices:
        return {
            "mesh_count": mesh_count,
            "triangle_count": 0,
            "bbox_model_mm": None,
            "plate_bbox_mm": None,
            "model_height_mm": None,
            "overhang_area_mm2": 0.0,
            "bed_contact_area_mm2": 0.0,
            "bed_contact_ratio": 0.0,
            "triangle_area_mm2": 0.0,
            "overhang_area_ratio": 0.0,
            "complexity": "unknown",
            "overhang_signal": "unknown",
            "volume_mm3": 0.0,
            "surface_area_mm2": 0.0,
            "aspect_ratio": 1.0,
            "minimum_extent_mm": 0.0,
            "middle_extent_mm": 0.0,
            "maximum_extent_mm": 0.0,
            "average_cross_section_mm2": 0.0,
            "equivalent_diameter_mm": 0.0,
            "geometric_complexity": 0.0,
            "world_transforms_applied": transforms_applied,
        }

    xs = [vertex[0] for vertex in vertices]
    ys = [vertex[1] for vertex in vertices]
    zs = [vertex[2] for vertex in vertices]
    bbox = {
        "min": [min(xs), min(ys), min(zs)],
        "max": [max(xs), max(ys), max(zs)],
        "size": [max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)],
    }
    min_z = min(zs)
    contact_band = max(0.4, (max(zs) - min_z) * 0.002)

    triangle_area = 0.0
    overhang_area = 0.0
    contact_area = 0.0
    signed_volume = 0.0
    for triangle in triangles:
        area, normal = _triangle_area_and_normal(triangle)
        triangle_area += area
        ax, ay, az = triangle.a
        bx, by, bz = triangle.b
        cx, cy, cz = triangle.c
        signed_volume += (
            ax * (by * cz - bz * cy)
            + ay * (bz * cx - bx * cz)
            + az * (bx * cy - by * cx)
        ) / 6.0
        if normal[2] >= -0.5 or area <= 1e-12:
            continue
        triangle_min_z = min(triangle.a[2], triangle.b[2], triangle.c[2])
        if triangle_min_z <= min_z + contact_band:
            if normal[2] < -0.85:
                contact_area += area
            continue
        overhang_area += area

    ratio = overhang_area / triangle_area if triangle_area else 0.0
    complexity = (
        "low"
        if len(triangles) < 50_000
        else "medium"
        if len(triangles) < 250_000
        else "high"
    )
    overhang_signal = "low" if ratio < 0.01 else "medium" if ratio < 0.08 else "high"
    size = sorted(float(value) for value in bbox["size"])
    minimum_extent = max(size[0], 0.001)
    maximum_extent = max(size[-1], 0.001)
    aspect_ratio = maximum_extent / minimum_extent
    footprint_area = bbox["size"][0] * bbox["size"][1]
    contact_ratio = contact_area / max(footprint_area, 1e-9)
    volume = abs(signed_volume)
    average_cross_section = volume / maximum_extent
    equivalent_diameter = (
        2.0 * math.sqrt(average_cross_section / math.pi)
        if average_cross_section > 1e-9
        else minimum_extent
    )
    if volume > 1e-9 and triangle_area > 1e-9:
        area_ratio = triangle_area / (volume ** (2.0 / 3.0))
        geometric_complexity = max(0.0, min(1.0, (area_ratio - 4.0) / 20.0))
    else:
        geometric_complexity = max(
            0.0,
            min(1.0, math.log10(len(triangles) + 1) / 6.0),
        )
    plate_bbox = None
    if project.plate_info and isinstance(project.plate_info.get("bbox_all"), list):
        value = project.plate_info["bbox_all"]
        if len(value) == 4:
            plate_bbox = [float(item) for item in value]
    if plate_bbox is None:
        plate_bbox = [min(xs), min(ys), max(xs), max(ys)]

    return {
        "mesh_count": mesh_count,
        "triangle_count": len(triangles),
        "bbox_model_mm": bbox,
        "plate_bbox_mm": plate_bbox,
        "model_height_mm": bbox["size"][2],
        "overhang_area_mm2": round(overhang_area, 3),
        "bed_contact_area_mm2": round(contact_area, 3),
        "bed_contact_ratio": round(contact_ratio, 6),
        "triangle_area_mm2": round(triangle_area, 3),
        "overhang_area_ratio": round(ratio, 6),
        "complexity": complexity,
        "overhang_signal": overhang_signal,
        "volume_mm3": round(volume, 3),
        "surface_area_mm2": round(triangle_area, 3),
        "aspect_ratio": round(aspect_ratio, 5),
        "minimum_extent_mm": round(size[0], 5),
        "middle_extent_mm": round(size[1], 5),
        "maximum_extent_mm": round(size[2], 5),
        "average_cross_section_mm2": round(average_cross_section, 5),
        "equivalent_diameter_mm": round(equivalent_diameter, 5),
        "geometric_complexity": round(geometric_complexity, 6),
        "world_transforms_applied": transforms_applied,
    }

