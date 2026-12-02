from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import (
    base_settings,
    write_ascii_cube_stl,
    write_binary_cube_stl,
    write_cube_obj,
    write_fixture_3mf,
    write_gcode,
    write_plain_3mf,
    write_step_box,
)

from creality_print_automation.archive import (
    inspect_project,
    patch_project_settings,
    sha256_file,
)
from creality_print_automation.errors import RiskConfirmationRequired, ValidationBlocked
from creality_print_automation.geometry import analyze_geometry
from creality_print_automation.mesh_formats import convert_mesh_to_project, read_mesh
from creality_print_automation.models import ProfileContext, ResolvedProfile
from creality_print_automation.settings import (
    add_ui_difference_annotation,
    apply_overrides,
    normalize_overrides,
    risk_token,
    risky_changes,
)
from creality_print_automation.validation import validate_configuration, validate_gcode
from creality_print_automation.versioning import ProjectVersionMetadata
from creality_print_automation.workflow import _risk_gate


def _profiles(settings: dict) -> ProfileContext:
    machine = ResolvedProfile(
        "machine",
        settings["printer_settings_id"],
        None,
        {"name": settings["printer_settings_id"]},
    )
    process = ResolvedProfile(
        "process",
        settings["default_print_profile"],
        None,
        {
            "name": settings["default_print_profile"],
            "compatible_printers": [settings["printer_settings_id"]],
        },
    )
    filament = ResolvedProfile(
        "filament",
        settings["filament_settings_id"][0],
        None,
        {
            "name": settings["filament_settings_id"][0],
            "compatible_printers": [settings["printer_settings_id"]],
        },
    )
    return ProfileContext(
        machine=machine,
        process=process,
        filaments=[filament],
        requested_machine=machine.name,
        requested_process=process.name,
        requested_filaments=[filament.name],
        missing=[],
    )


def test_inspect_and_world_geometry(tmp_path: Path) -> None:
    source = write_fixture_3mf(tmp_path / "cube.3mf")
    project = inspect_project(source)
    geometry = analyze_geometry(project)

    assert project.plate_numbers == [1]
    assert project.object_names == ["fixture-cube"]
    assert geometry["world_transforms_applied"] is True
    assert geometry["plate_bbox_mm"] == [50.0, 50.0, 60.0, 60.0]
    assert geometry["model_height_mm"] == 10.0
    assert geometry["volume_mm3"] == 1000.0
    assert geometry["surface_area_mm2"] == 600.0
    assert geometry["aspect_ratio"] == 1.0
    assert geometry["equivalent_diameter_mm"] > 10.0
    assert geometry["bed_contact_area_mm2"] == 100.0
    assert geometry["bed_contact_ratio"] == 1.0


def test_patch_preserves_source_and_round_trips_settings(tmp_path: Path) -> None:
    source = write_fixture_3mf(tmp_path / "cube.3mf")
    before = sha256_file(source)
    project = inspect_project(source)
    updated = dict(project.settings)
    updated["sparse_infill_density"] = "30%"
    output = tmp_path / "configured.3mf"

    patch_project_settings(source, output, updated)

    assert sha256_file(source) == before
    assert inspect_project(output).settings["sparse_infill_density"] == "30%"


def test_normalization_and_risk_token_are_deterministic(tmp_path: Path) -> None:
    settings = base_settings()
    normalized = normalize_overrides(
        settings,
        {
            "sparse_infill_density": 30,
            "wall_loops": 3,
            "nozzle_temperature": 225,
        },
        settings,
    )

    assert normalized["sparse_infill_density"] == "30%"
    assert normalized["wall_loops"] == "3"
    assert normalized["nozzle_temperature"] == ["225"]
    risks = risky_changes(settings, normalized)
    first = risk_token("abc", normalized, risks)
    second = risk_token("abc", normalized, risks)
    assert first == second
    assert any(item["key"] == "nozzle_temperature" for item in risks)


def test_high_risk_gate_requires_exact_token() -> None:
    settings = base_settings()
    overrides = {"nozzle_temperature": ["225"] * 4}
    with pytest.raises(RiskConfirmationRequired) as exc:
        _risk_gate(
            source_sha256="abc",
            base_settings=settings,
            final_overrides=overrides,
            approved_token=None,
            supplied_token=None,
        )
    token = exc.value.details["risk_token"]
    risks, accepted = _risk_gate(
        source_sha256="abc",
        base_settings=settings,
        final_overrides=overrides,
        approved_token=None,
        supplied_token=token,
    )
    assert accepted == token
    assert risks[0]["key"] == "nozzle_temperature"


def test_unknown_setting_is_blocked() -> None:
    settings = base_settings()
    with pytest.raises(ValidationBlocked) as exc:
        normalize_overrides(settings, {"made_up_speed": 10}, settings)
    assert exc.value.code == "unknown_setting_keys"


def test_scalar_expands_for_empty_array_setting() -> None:
    settings = {"filament_colour": []}
    normalized = normalize_overrides(settings, {"filament_colour": "#FF0000"}, settings)
    assert normalized["filament_colour"] == ["#FF0000"]


def test_ui_difference_table_marks_process_and_filament_overrides() -> None:
    settings = base_settings()
    settings["filament_settings_id"] = ["Fixture PLA", "Fixture PLA"]
    settings["nozzle_temperature"] = ["220", "220"]
    profiles = _profiles(settings)
    profiles.filaments = [
        ResolvedProfile("filament", "Fixture PLA", None, {"nozzle_temperature": "220"}),
        ResolvedProfile("filament", "Fixture PLA", None, {"nozzle_temperature": "220"}),
    ]
    overrides = {
        "layer_height": "0.16",
        "nozzle_temperature": ["225", "225"],
    }
    resolved = apply_overrides(settings, overrides)
    annotated = add_ui_difference_annotation(settings, resolved, overrides, profiles)
    table = annotated["different_settings_to_system"]

    assert len(table) == 4
    assert "layer_height" in table[0]
    assert table[1] == ""
    assert "nozzle_temperature" in table[2]
    assert "nozzle_temperature" in table[3]


def test_binary_stl_and_obj_inputs_convert_to_editable_project(tmp_path: Path) -> None:
    stl_path = write_binary_cube_stl(tmp_path / "cube.stl")
    obj_path = write_cube_obj(tmp_path / "cube.obj")
    stl = read_mesh(stl_path)
    obj = read_mesh(obj_path)
    assert len(stl.triangles) == 12
    assert len(obj.triangles) == 12
    assert obj.name == "fixture-cube"

    output = tmp_path / "converted.3mf"
    metadata = ProjectVersionMetadata("7.4.1.6201", "07.04.01.6201")
    result = convert_mesh_to_project(
        stl_path,
        output,
        base_settings(),
        version_metadata=metadata,
    )
    assert result["source_format"] == "stl"
    project = inspect_project(output)
    assert project.plate_numbers == [1]
    assert project.settings["printer_settings_id"] == "Fixture Printer 0.4 nozzle"
    assert project.app_version == "7.4.1.6201"
    assert project.client_version == "07.04.01.6201"

    updated = dict(project.settings)
    updated["sparse_infill_density"] = "35%"
    patched = tmp_path / "patched.3mf"
    patch_project_settings(output, patched, updated)
    patched_project = inspect_project(patched)
    assert patched_project.app_version == "7.4.1.6201"
    assert patched_project.client_version == "07.04.01.6201"


def test_ascii_stl_is_supported(tmp_path: Path) -> None:
    mesh = read_mesh(write_ascii_cube_stl(tmp_path / "ascii.stl"))
    assert len(mesh.vertices) == 36
    assert len(mesh.triangles) == 12


def test_plain_3mf_mesh_without_project_settings_is_readable(tmp_path: Path) -> None:
    mesh = read_mesh(write_plain_3mf(tmp_path / "plain.3mf"))
    assert len(mesh.triangles) == 12
    assert mesh.source_format == "3mf"


def test_step_solid_is_tessellated(tmp_path: Path) -> None:
    pytest.importorskip("OCP")
    path = write_step_box(tmp_path / "box.step")
    mesh = read_mesh(path)
    assert mesh.source_format == "step"
    assert mesh.metadata["valid_brep"] is True
    assert mesh.metadata["solid_count"] == 1
    assert len(mesh.triangles) >= 12


def test_configuration_validation_blocks_machine_violations(tmp_path: Path) -> None:
    source = write_fixture_3mf(tmp_path / "cube.3mf")
    project = inspect_project(source)
    geometry = analyze_geometry(project)
    settings = apply_overrides(
        project.settings,
        {
            "outer_wall_speed": "900",
            "sparse_infill_density": "130%",
            "layer_height": "0.5",
        },
    )
    report = validate_configuration(project, settings, _profiles(project.settings), geometry)
    codes = {issue.code for issue in report.issues if issue.severity == "error"}
    assert report.status == "blocked"
    assert "speed_above_machine_limit" in codes
    assert "invalid_infill_density" in codes
    assert "layer_height_above_machine_max" in codes


def test_gcode_validation_requires_reflected_settings(tmp_path: Path) -> None:
    source = write_fixture_3mf(tmp_path / "cube.3mf")
    project = inspect_project(source)
    settings = dict(project.settings)
    overrides = {
        "enable_support": "1",
        "sparse_infill_density": "30%",
        "wall_loops": "3",
        "outer_wall_speed": "100",
    }
    settings.update(overrides)
    gcode = write_gcode(tmp_path / "plate.gcode", support=True)
    report = validate_gcode(gcode, overrides, settings)

    assert report.status == "pass"
    assert report.checks["support_marker_count"] == 1
    assert report.checks["gcode_size"] > 0


def test_changes_contract_example_is_valid() -> None:
    root = Path(__file__).resolve().parents[1]
    payload = json.loads((root / "examples" / "balanced-strong.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["overrides"]["sparse_infill_density"] == "30%"

