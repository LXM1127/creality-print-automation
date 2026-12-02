"""STL/OBJ conversion into editable single-plate Creality 3MF projects."""

from __future__ import annotations

import json
import math
import os
import struct
import tempfile
import zipfile
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from . import __version__
from .errors import ValidationBlocked
from .geometry import _read_triangles
from .orientation import OrientationResult, select_best_orientation
from .versioning import ProjectVersionMetadata

Point = tuple[float, float, float]
TriangleIndices = tuple[int, int, int]


@dataclass(frozen=True)
class MeshData:
    name: str
    vertices: list[Point]
    triangles: list[TriangleIndices]
    source_format: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def bounds(self) -> tuple[Point, Point]:
        if not self.vertices:
            raise ValidationBlocked("empty_mesh", "The input mesh contains no vertices.")
        xs = [point[0] for point in self.vertices]
        ys = [point[1] for point in self.vertices]
        zs = [point[2] for point in self.vertices]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


@dataclass(frozen=True)
class Placement:
    vertices: list[Point]
    bbox: list[float]
    printable_area: list[Point]
    printable_height: float
    rotation_z_deg: int
    orientation: dict[str, Any]
    orientation_result: OrientationResult | None = None


@dataclass(frozen=True)
class MeshProjectBundle:
    conversion: dict[str, Any]
    placement: Placement
    mesh: MeshData


def _is_binary_stl(path: Path) -> bool:
    size = path.stat().st_size
    if size < 84:
        return False
    with path.open("rb") as stream:
        stream.seek(80)
        count = struct.unpack("<I", stream.read(4))[0]
    return size == 84 + count * 50


def _read_binary_stl(path: Path, name: str) -> MeshData:
    vertices: list[Point] = []
    triangles: list[TriangleIndices] = []
    vertex_index: dict[Point, int] = {}
    record = struct.Struct("<12fH")
    with path.open("rb") as stream:
        stream.seek(84)
        while chunk := stream.read(50):
            if len(chunk) != 50:
                raise ValidationBlocked(
                    "truncated_stl",
                    "The binary STL ends in a partial triangle record.",
                )
            values = record.unpack(chunk)
            points = [
                (float(values[3]), float(values[4]), float(values[5])),
                (float(values[6]), float(values[7]), float(values[8])),
                (float(values[9]), float(values[10]), float(values[11])),
            ]
            indices: list[int] = []
            for point in points:
                if not all(math.isfinite(value) for value in point):
                    raise ValidationBlocked(
                        "invalid_stl_coordinate",
                        "The STL contains a non-finite coordinate.",
                    )
                index = vertex_index.get(point)
                if index is None:
                    index = len(vertices)
                    vertex_index[point] = index
                    vertices.append(point)
                indices.append(index)
            if len(set(indices)) == 3:
                triangles.append((indices[0], indices[1], indices[2]))
    return MeshData(name, vertices, triangles, "stl")


def _read_ascii_stl(path: Path, name: str) -> MeshData:
    vertices: list[Point] = []
    triangles: list[TriangleIndices] = []
    pending: list[Point] = []
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            pieces = line.strip().split()
            if not pieces or pieces[0].lower() != "vertex":
                continue
            if len(pieces) < 4:
                raise ValidationBlocked(
                    "invalid_ascii_stl",
                    "An ASCII STL vertex line does not contain x, y, and z.",
                )
            try:
                point = (float(pieces[1]), float(pieces[2]), float(pieces[3]))
            except ValueError as exc:
                raise ValidationBlocked(
                    "invalid_ascii_stl",
                    "An ASCII STL vertex contains a non-numeric coordinate.",
                ) from exc
            pending.append(point)
            if len(pending) == 3:
                start = len(vertices)
                vertices.extend(pending)
                if len(set(pending)) == 3:
                    triangles.append((start, start + 1, start + 2))
                pending = []
    if pending:
        raise ValidationBlocked(
            "truncated_ascii_stl",
            "The ASCII STL ends with an incomplete triangle.",
        )
    return MeshData(name, vertices, triangles, "stl")


def read_stl(path: Path) -> MeshData:
    mesh = (
        _read_binary_stl(path, path.stem)
        if _is_binary_stl(path)
        else _read_ascii_stl(path, path.stem)
    )
    if not mesh.triangles:
        raise ValidationBlocked("empty_stl", "The STL contains no non-degenerate triangles.")
    return mesh


def read_obj(path: Path) -> MeshData:
    vertices: list[Point] = []
    triangles: list[TriangleIndices] = []
    name = path.stem
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            pieces = line.split()
            keyword = pieces[0].lower()
            if keyword == "o" and len(pieces) > 1:
                name = " ".join(pieces[1:])
            elif keyword == "v":
                if len(pieces) < 4:
                    raise ValidationBlocked(
                        "invalid_obj_vertex",
                        f"OBJ vertex line {line_number} has fewer than three coordinates.",
                    )
                try:
                    point = (float(pieces[1]), float(pieces[2]), float(pieces[3]))
                except ValueError as exc:
                    raise ValidationBlocked(
                        "invalid_obj_vertex",
                        f"OBJ vertex line {line_number} contains a non-numeric coordinate.",
                    ) from exc
                vertices.append(point)
            elif keyword == "f":
                if len(pieces) < 4:
                    continue
                face: list[int] = []
                for token in pieces[1:]:
                    raw_index = token.split("/", 1)[0]
                    try:
                        index = int(raw_index)
                    except ValueError as exc:
                        raise ValidationBlocked(
                            "invalid_obj_face",
                            f"OBJ face line {line_number} contains an invalid index.",
                        ) from exc
                    resolved = index - 1 if index > 0 else len(vertices) + index
                    if resolved < 0 or resolved >= len(vertices):
                        raise ValidationBlocked(
                            "invalid_obj_face_index",
                            f"OBJ face line {line_number} references a missing vertex.",
                        )
                    face.append(resolved)
                for index in range(1, len(face) - 1):
                    triangle = (face[0], face[index], face[index + 1])
                    if len(set(triangle)) == 3:
                        triangles.append(triangle)
    if not vertices or not triangles:
        raise ValidationBlocked(
            "empty_obj",
            "The OBJ contains no printable vertices and faces.",
        )
    return MeshData(name, vertices, triangles, "obj")


def read_3mf(path: Path) -> MeshData:
    try:
        with zipfile.ZipFile(path, "r") as archive:
            triangles, _vertices, _mesh_count, _transformed = _read_triangles(archive)
    except zipfile.BadZipFile as exc:
        raise ValidationBlocked(
            "invalid_3mf_archive",
            f"The input is not a valid ZIP-based 3MF file: {exc}",
        ) from exc
    if not triangles:
        raise ValidationBlocked("empty_3mf_mesh", "The 3MF contains no printable mesh objects.")
    vertices: list[Point] = []
    indices: list[TriangleIndices] = []
    index_by_point: dict[Point, int] = {}
    for triangle in triangles:
        triple: list[int] = []
        for point in (triangle.a, triangle.b, triangle.c):
            index = index_by_point.get(point)
            if index is None:
                index = len(vertices)
                index_by_point[point] = index
                vertices.append(point)
            triple.append(index)
        if len(set(triple)) == 3:
            indices.append((triple[0], triple[1], triple[2]))
    return MeshData(path.stem, vertices, indices, "3mf")


def read_step(path: Path) -> MeshData:
    from .step_import import read_step_mesh

    step = read_step_mesh(path)
    return MeshData(
        name=path.stem,
        vertices=step.vertices,
        triangles=step.triangles,
        source_format="step",
        metadata={
            "face_count": step.face_count,
            "solid_count": step.solid_count,
            "valid_brep": step.valid_brep,
            "linear_deflection_mm": step.linear_deflection_mm,
            "angular_deflection_rad": step.angular_deflection_rad,
        },
    )


def read_mesh(path: str | Path) -> MeshData:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValidationBlocked("input_not_found", f"Input mesh was not found: {source}")
    suffix = source.suffix.lower()
    if suffix == ".stl":
        return read_stl(source)
    if suffix == ".obj":
        return read_obj(source)
    if suffix == ".3mf":
        return read_3mf(source)
    if suffix in {".step", ".stp"}:
        return read_step(source)
    raise ValidationBlocked(
        "unsupported_mesh_format",
        "Supported mesh inputs are .3mf, .stl, .obj, .step, and .stp.",
        details={"input": str(source)},
    )


def _parse_printable_area(value: Any) -> list[Point]:
    raw_points: list[str] = []
    if isinstance(value, list):
        raw_points = [str(item) for item in value]
    elif isinstance(value, str):
        raw_points = [item for item in value.split(",") if item.strip()]
    points: list[Point] = []
    for raw in raw_points:
        pieces = raw.strip().split("x")
        if len(pieces) != 2:
            continue
        try:
            points.append((float(pieces[0]), float(pieces[1]), 0.0))
        except ValueError:
            continue
    if len(points) < 3:
        raise ValidationBlocked(
            "invalid_printable_area",
            "The active Creality profile has no usable printable area polygon.",
            details={"printable_area": value},
        )
    return points


def place_mesh(
    mesh: MeshData,
    settings: dict[str, Any],
    *,
    orientation_mode: str = "auto",
) -> Placement:
    minimum, maximum = mesh.bounds()
    original_width = maximum[0] - minimum[0]
    original_depth = maximum[1] - minimum[1]
    original_height = maximum[2] - minimum[2]
    if (
        original_width <= 1e-9
        or original_depth <= 1e-9
        or original_height <= 1e-9
    ):
        raise ValidationBlocked(
            "mesh_has_no_volume",
            "The input mesh has zero width, depth, or height and cannot be sliced.",
            details={
                "width_mm": original_width,
                "depth_mm": original_depth,
                "height_mm": original_height,
            },
        )
    area = _parse_printable_area(settings.get("printable_area"))
    min_x = min(point[0] for point in area)
    max_x = max(point[0] for point in area)
    min_y = min(point[1] for point in area)
    max_y = max(point[1] for point in area)
    bed_width = max_x - min_x
    bed_depth = max_y - min_y
    try:
        printable_height = float(settings.get("printable_height", 0))
    except (TypeError, ValueError) as exc:
        raise ValidationBlocked(
            "invalid_printable_height",
            "The active Creality profile has no numeric printable height.",
        ) from exc
    if printable_height <= 0:
        raise ValidationBlocked(
            "invalid_printable_height",
            "The active Creality profile has no positive printable height.",
        )

    try:
        orientation = select_best_orientation(
            mesh.vertices,
            mesh.triangles,
            printable_width=bed_width,
            printable_depth=bed_depth,
            printable_height=printable_height,
            mode=orientation_mode,
        )
    except ValueError as exc:
        raise ValidationBlocked(
            "orientation_search_failed",
            f"No viable bed orientation was found: {exc}",
        ) from exc
    width = orientation.selected.width_mm
    depth = orientation.selected.depth_mm
    height = orientation.selected.height_mm
    rotation = 0
    if width > bed_width + 1e-6 or depth > bed_depth + 1e-6:
        if depth <= bed_width + 1e-6 and width <= bed_depth + 1e-6:
            rotation = 90
        else:
            raise ValidationBlocked(
                "mesh_exceeds_printable_area",
                "The mesh footprint exceeds the active printer's printable area.",
                details={
                    "mesh_width_mm": width,
                    "mesh_depth_mm": depth,
                    "bed_width_mm": bed_width,
                    "bed_depth_mm": bed_depth,
                },
            )
    if printable_height > 0 and height > printable_height + 1e-6:
        raise ValidationBlocked(
            "mesh_exceeds_printable_height",
            "The mesh height exceeds the active printer's printable height.",
            details={"mesh_height_mm": height, "printable_height_mm": printable_height},
        )

    selected_vertices = list(orientation.selected.vertices)
    if rotation == 90:
        rotated = [(point[1], -point[0], point[2]) for point in selected_vertices]
    else:
        rotated = selected_vertices
    xs = [point[0] for point in rotated]
    ys = [point[1] for point in rotated]
    zs = [point[2] for point in rotated]
    target_x = (min_x + max_x) / 2
    target_y = (min_y + max_y) / 2
    dx = target_x - (min(xs) + max(xs)) / 2
    dy = target_y - (min(ys) + max(ys)) / 2
    dz = -min(zs)
    placed = [(x + dx, y + dy, z + dz) for x, y, z in rotated]
    placed_x = [point[0] for point in placed]
    placed_y = [point[1] for point in placed]
    return Placement(
        vertices=placed,
        bbox=[min(placed_x), min(placed_y), max(placed_x), max(placed_y)],
        printable_area=area,
        printable_height=printable_height,
        rotation_z_deg=rotation,
        orientation=orientation.as_dict(),
        orientation_result=orientation,
    )


def _model_xml(mesh: MeshData, placement: Placement) -> bytes:
    namespace = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    ET.register_namespace("", namespace)

    def qname(name: str) -> str:
        return f"{{{namespace}}}{name}"

    model = ET.Element(
        qname("model"),
        {
            "unit": "millimeter",
            "{http://www.w3.org/XML/1998/namespace}lang": "zh-CN",
        },
    )
    metadata = ET.SubElement(model, qname("metadata"), {"name": "Application"})
    metadata.text = f"Creality_Print Automation {__version__}"
    resources = ET.SubElement(model, qname("resources"))
    obj = ET.SubElement(resources, qname("object"), {"id": "1", "type": "model"})
    mesh_element = ET.SubElement(obj, qname("mesh"))
    vertices = ET.SubElement(mesh_element, qname("vertices"))
    for x, y, z in placement.vertices:
        ET.SubElement(
            vertices,
            qname("vertex"),
            {"x": f"{x:.7f}", "y": f"{y:.7f}", "z": f"{z:.7f}"},
        )
    triangles = ET.SubElement(mesh_element, qname("triangles"))
    for a, b, c in mesh.triangles:
        ET.SubElement(
            triangles,
            qname("triangle"),
            {"v1": str(a), "v2": str(b), "v3": str(c)},
        )
    build = ET.SubElement(model, qname("build"))
    ET.SubElement(build, qname("item"), {"objectid": "1", "printable": "1"})
    return ET.tostring(model, encoding="utf-8", xml_declaration=True)


def _write_project(
    output: Path,
    mesh: MeshData,
    placement: Placement,
    settings: dict[str, Any],
    version_metadata: ProjectVersionMetadata,
) -> None:
    safe_name = escape(mesh.name, quote=True)
    model_settings = f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="1">
    <metadata key="name" value="{safe_name}"/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="{safe_name}"/>
      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>
    </part>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
    <metadata key="plater_name" value=""/>
    <model_instance>
      <metadata key="object_id" value="1"/>
      <metadata key="instance_id" value="0"/>
      <metadata key="identify_id" value="1"/>
    </model_instance>
  </plate>
  <assemble>
    <assemble_item object_id="1" instance_id="0" transform="1 0 0 0 1 0 0 0 1 0 0 0" offset="0 0 0"/>
  </assemble>
</config>
"""
    nozzle_value = settings.get("nozzle_diameter", 0.4)
    if isinstance(nozzle_value, list):
        nozzle_value = nozzle_value[0] if nozzle_value else 0.4
    try:
        nozzle_diameter = float(nozzle_value)
    except (TypeError, ValueError):
        nozzle_diameter = 0.4
    plate_info = {
        "bbox_all": placement.bbox,
        "bbox_objects": [
            {
                "id": 1,
                "name": mesh.name,
                "bbox": placement.bbox,
            }
        ],
        "bed_type": "hot_plate",
        "filament_colors": [],
        "filament_ids": [],
        "first_extruder": 0,
        "is_seq_print": False,
        "nozzle_diameter": nozzle_diameter,
        "version": 2,
    }
    creality_config = f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <metadata key="Company" value="Creality"/>
  <metadata key="Application" value="Creality_Print"/>
  <metadata key="AppVersion" value="{escape(version_metadata.app_version, quote=True)}"/>
  <metadata key="AppStage" value="Release"/>
  <metadata key="FileVersion" value="1.0"/>
  <metadata key="FileType" value="Undefined"/>
</config>
"""
    slice_info = f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <header>
    <header_item key="X-CX-Client-Type" value="creality_print"/>
    <header_item key="X-CX-Client-Version" value="{escape(version_metadata.client_version, quote=True)}"/>
  </header>
</config>
"""
    content_types = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
  <Default Extension="png" ContentType="image/png"/>
  <Default Extension="gcode" ContentType="text/x.gcode"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{output.stem}.", suffix=".3mf.tmp", dir=output.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(
            temp_path,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as archive:
            archive.writestr("[Content_Types].xml", content_types)
            archive.writestr("_rels/.rels", rels)
            archive.writestr("3D/3dmodel.model", _model_xml(mesh, placement))
            archive.writestr(
                "Metadata/project_settings.config",
                json.dumps(settings, ensure_ascii=False, indent=4),
            )
            archive.writestr("Metadata/model_settings.config", model_settings)
            archive.writestr("Metadata/plate_1.json", json.dumps(plate_info, ensure_ascii=False, indent=2))
            archive.writestr("Metadata/creality.config", creality_config)
            archive.writestr("Metadata/slice_info.config", slice_info)
        os.replace(temp_path, output)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def convert_mesh_to_project_bundle(
    input_path: str | Path,
    output_path: str | Path,
    settings: dict[str, Any],
    *,
    version_metadata: ProjectVersionMetadata | None = None,
    orientation_mode: str = "auto",
) -> MeshProjectBundle:
    if version_metadata is None:
        raise ValidationBlocked(
            "version_metadata_required",
            "A complete target Creality Print version is required for raw mesh conversion.",
        )
    mesh = read_mesh(input_path)
    placement = place_mesh(mesh, settings, orientation_mode=orientation_mode)
    output = Path(output_path).expanduser().resolve()
    _write_project(output, mesh, placement, settings, version_metadata)
    conversion = {
        "input": str(Path(input_path).expanduser().resolve()),
        "output": str(output),
        "source_format": mesh.source_format,
        "object_name": mesh.name,
        "triangle_count": len(mesh.triangles),
        "vertex_count": len(mesh.vertices),
        "bbox_mm": placement.bbox,
        "rotation_z_deg": placement.rotation_z_deg,
        "orientation": placement.orientation,
        "version_metadata": version_metadata.as_dict(),
        "metadata": mesh.metadata,
    }
    return MeshProjectBundle(
        conversion=conversion,
        placement=placement,
        mesh=mesh,
    )


def convert_mesh_to_project(
    input_path: str | Path,
    output_path: str | Path,
    settings: dict[str, Any],
    *,
    version_metadata: ProjectVersionMetadata | None = None,
    orientation_mode: str = "auto",
) -> dict[str, Any]:
    return convert_mesh_to_project_bundle(
        input_path,
        output_path,
        settings,
        version_metadata=version_metadata,
        orientation_mode=orientation_mode,
    ).conversion

