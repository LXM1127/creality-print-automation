"""Optional STEP AP203/AP214 tessellation through OpenCascade (OCP)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .errors import EnvironmentProblem, ValidationBlocked

Point = tuple[float, float, float]
Triangle = tuple[int, int, int]


@dataclass(frozen=True)
class StepMesh:
    vertices: list[Point]
    triangles: list[Triangle]
    face_count: int
    solid_count: int
    valid_brep: bool
    linear_deflection_mm: float
    angular_deflection_rad: float


def read_step_mesh(
    path: str | Path,
    *,
    linear_deflection_mm: float = 0.08,
    angular_deflection_rad: float = 0.25,
) -> StepMesh:
    try:
        from OCP.BRep import BRep_Tool
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS
    except ImportError as exc:
        raise EnvironmentProblem(
            "step_import_dependency_missing",
            "STEP support requires the optional `cadquery-ocp` dependency. "
            "Install it with `python -m pip install -e \".[step]\"`.",
        ) from exc

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValidationBlocked("input_not_found", f"STEP input was not found: {source}")
    reader = STEPControl_Reader()
    status = reader.ReadFile(str(source))
    if status != IFSelect_RetDone:
        raise ValidationBlocked(
            "step_read_failed",
            f"OpenCascade could not read the STEP file (status {status}).",
        )
    if reader.TransferRoots() <= 0:
        raise ValidationBlocked(
            "step_transfer_failed",
            "The STEP file contains no transferable B-Rep shape.",
        )
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValidationBlocked("empty_step_shape", "The STEP file produced an empty shape.")

    valid_brep = bool(BRepCheck_Analyzer(shape).IsValid())
    solid_count = 0
    solid_explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while solid_explorer.More():
        solid_count += 1
        solid_explorer.Next()

    mesher = BRepMesh_IncrementalMesh(
        shape,
        float(linear_deflection_mm),
        False,
        float(angular_deflection_rad),
        True,
    )
    if not mesher.IsDone():
        raise ValidationBlocked(
            "step_tessellation_failed",
            "OpenCascade could not tessellate the STEP B-Rep.",
        )

    vertices: list[Point] = []
    triangles: list[Triangle] = []
    vertex_by_point: dict[Point, int] = {}
    face_count = 0
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face_count += 1
        face = TopoDS.Face_s(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is not None:
            transform = location.Transformation()
            face_vertices: list[int] = []
            for index in range(1, triangulation.NbNodes() + 1):
                node = triangulation.Node(index)
                if not location.IsIdentity():
                    node = node.Transformed(transform)
                point = (float(node.X()), float(node.Y()), float(node.Z()))
                if not all(math.isfinite(value) for value in point):
                    raise ValidationBlocked(
                        "invalid_step_coordinate",
                        "STEP tessellation produced a non-finite coordinate.",
                    )
                key = tuple(round(value, 9) for value in point)
                vertex_index = vertex_by_point.get(key)
                if vertex_index is None:
                    vertex_index = len(vertices)
                    vertex_by_point[key] = vertex_index
                    vertices.append(point)
                face_vertices.append(vertex_index)
            reversed_face = face.Orientation() == TopAbs_REVERSED
            for index in range(1, triangulation.NbTriangles() + 1):
                triangle = triangulation.Triangle(index).Get()
                a, b, c = (
                    face_vertices[triangle[0] - 1],
                    face_vertices[triangle[1] - 1],
                    face_vertices[triangle[2] - 1],
                )
                if reversed_face:
                    b, c = c, b
                if len({a, b, c}) == 3:
                    triangles.append((a, b, c))
        explorer.Next()

    if not faces_have_mesh(face_count, triangles):
        raise ValidationBlocked(
            "empty_step_mesh",
            "STEP tessellation produced no non-degenerate triangles.",
        )
    return StepMesh(
        vertices=vertices,
        triangles=triangles,
        face_count=face_count,
        solid_count=solid_count,
        valid_brep=valid_brep,
        linear_deflection_mm=linear_deflection_mm,
        angular_deflection_rad=angular_deflection_rad,
    )


def faces_have_mesh(face_count: int, triangles: list[Triangle]) -> bool:
    return face_count > 0 and bool(triangles)

