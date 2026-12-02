from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path
from typing import Any

CUBE_VERTICES = [
    (0.0, 0.0, 0.0),
    (10.0, 0.0, 0.0),
    (10.0, 10.0, 0.0),
    (0.0, 10.0, 0.0),
    (0.0, 0.0, 10.0),
    (10.0, 0.0, 10.0),
    (10.0, 10.0, 10.0),
    (0.0, 10.0, 10.0),
]

CUBE_TRIANGLES = [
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


def base_settings() -> dict[str, Any]:
    return {
        "printer_settings_id": "Fixture Printer 0.4 nozzle",
        "default_print_profile": "0.20mm Standard @Fixture",
        "filament_settings_id": ["Fixture PLA"],
        "enable_support": "0",
        "support_type": "normal(auto)",
        "support_threshold_angle": "45",
        "sparse_infill_density": "15%",
        "sparse_infill_pattern": "grid",
        "wall_loops": "2",
        "top_shell_layers": "3",
        "bottom_shell_layers": "3",
        "layer_height": "0.2",
        "min_layer_height": "0.08",
        "max_layer_height": "0.32",
        "initial_layer_speed": "40",
        "outer_wall_speed": "100",
        "inner_wall_speed": "150",
        "sparse_infill_speed": "180",
        "travel_speed": "500",
        "nozzle_temperature": ["220"],
        "nozzle_temperature_initial_layer": ["220"],
        "nozzle_temperature_range_low": ["190"],
        "nozzle_temperature_range_high": ["240"],
        "hot_plate_temp": "50",
        "printable_area": "0x0,220x0,220x220,0x220",
        "printable_height": "250",
        "machine_max_speed_x": "500",
        "machine_max_speed_y": "500",
        "machine_max_speed_e": "100",
        "machine_max_acceleration_x": "10000",
        "machine_max_acceleration_y": "10000",
        "machine_max_acceleration_e": "5000",
    }


def _model_xml() -> str:
    vertices = "\n".join(
        f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in CUBE_VERTICES
    )
    triangles = "\n".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in CUBE_TRIANGLES
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>
    <object id="1" type="model">
      <mesh>
        <vertices>{vertices}</vertices>
        <triangles>{triangles}</triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1" transform="1 0 0 0 1 0 0 0 1 50 50 0"/>
  </build>
</model>
"""


def model_settings_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="1">
    <metadata key="name" value="fixture-cube"/>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
    <metadata key="plater_name" value="Fixture"/>
  </plate>
</config>
"""


def write_fixture_3mf(
    path: Path,
    *,
    settings: dict[str, Any] | None = None,
) -> Path:
    payload = base_settings()
    if settings:
        payload.update(settings)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="model" '
            'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            '<Default Extension="config" ContentType="text/plain"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            "</Relationships>",
        )
        zf.writestr("3D/3dmodel.model", _model_xml())
        zf.writestr("Metadata/project_settings.config", json.dumps(payload, indent=2))
        zf.writestr("Metadata/model_settings.config", model_settings_xml())
        zf.writestr(
            "Metadata/plate_1.json",
            json.dumps(
                {
                    "bbox_all": [50.0, 50.0, 60.0, 60.0],
                    "nozzle_diameter": 0.4,
                    "version": 2,
                }
            ),
        )
    return path


def write_plain_3mf(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="model" '
            'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            "</Relationships>",
        )
        zf.writestr("3D/3dmodel.model", _model_xml())
    return path


def write_gcode(path: Path, *, support: bool = True) -> Path:
    lines = [
        "; generated by CrealityPrint",
        "; enable_support = 1" if support else "; enable_support = 0",
        "; support_type = normal(auto)",
        "; support_threshold_angle = 45",
        "; sparse_infill_density = 30%",
        "; sparse_infill_pattern = gyroid",
        "; wall_loops = 3",
        "; layer_height = 0.2",
        "; outer_wall_speed = 100",
        "; inner_wall_speed = 150",
        "; initial_layer_speed = 50",
        "; travel_speed = 500",
        "START_PRINT EXTRUDER_TEMP=220 BED_TEMP=50",
    ]
    if support:
        lines.append(";TYPE:Support")
    for index in range(140):
        lines.append(f"G1 X{index % 100}.0 Y{index % 50}.0 E0.4 F3600")
    lines.append("END_PRINT")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_binary_cube_stl(path: Path) -> Path:
    with path.open("wb") as stream:
        stream.write(b"codex-test-binary-stl".ljust(80, b"\0"))
        stream.write(struct.pack("<I", len(CUBE_TRIANGLES)))
        for indices in CUBE_TRIANGLES:
            a, b, c = (CUBE_VERTICES[index] for index in indices)
            stream.write(
                struct.pack(
                    "<12fH",
                    0.0,
                    0.0,
                    0.0,
                    *a,
                    *b,
                    *c,
                    0,
                )
            )
    return path


def write_binary_box_stl(
    path: Path,
    *,
    width: float,
    depth: float,
    height: float,
) -> Path:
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
    with path.open("wb") as stream:
        stream.write(b"codex-test-thin-box".ljust(80, b"\0"))
        stream.write(struct.pack("<I", len(CUBE_TRIANGLES)))
        for indices in CUBE_TRIANGLES:
            a, b, c = (vertices[index] for index in indices)
            stream.write(
                struct.pack(
                    "<12fH",
                    0.0,
                    0.0,
                    0.0,
                    *a,
                    *b,
                    *c,
                    0,
                )
            )
    return path


def write_cube_obj(path: Path) -> Path:
    lines = ["o fixture-cube"]
    lines.extend(f"v {x} {y} {z}" for x, y, z in CUBE_VERTICES)
    lines.extend(
        [
            "f 1 4 3 2",
            "f 5 6 7 8",
            "f 1 2 6 5",
            "f 2 3 7 6",
            "f 3 4 8 7",
            "f 4 1 5 8",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_ascii_cube_stl(path: Path) -> Path:
    lines = ["solid fixture"]
    for indices in CUBE_TRIANGLES:
        lines.extend(
            [
                "  facet normal 0 0 0",
                "    outer loop",
                *(
                    f"      vertex {CUBE_VERTICES[index][0]} "
                    f"{CUBE_VERTICES[index][1]} {CUBE_VERTICES[index][2]}"
                    for index in indices
                ),
                "    endloop",
                "  endfacet",
            ]
        )
    lines.append("endsolid fixture")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_step_box(path: Path, size: float = 10.0) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    writer = STEPControl_Writer()
    shape = BRepPrimAPI_MakeBox(size, size, size).Shape()
    writer.Transfer(shape, STEPControl_StepModelType.STEPControl_AsIs)
    writer.Write(str(path))
    return path

