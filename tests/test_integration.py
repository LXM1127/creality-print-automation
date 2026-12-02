from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest
from helpers import write_binary_box_stl, write_cube_obj, write_plain_3mf

from creality_print_automation.errors import CrprintError
from creality_print_automation.workflow import (
    apply,
    doctor,
    inspect,
    revise,
    validate_job,
)


def _visual_arguments(source: Path, tmp_path: Path, *, goal: str = "balanced") -> dict:
    result = inspect(
        source,
        goal=goal,
        orientation_mode="auto",
        visual_dir=tmp_path / "visual-review",
    )
    review = result["visual_review"]
    if review["status"] != "required":
        return {}
    return {
        "visual_review_token": review["review_token"],
        "visual_note": "Integration fixture orientation confirmed from generated views.",
    }


@pytest.mark.integration
def test_real_version_probe() -> None:
    try:
        result = doctor(requested_version="7.2.2", refresh=True, timeout_seconds=300)
    except CrprintError as exc:
        pytest.skip(f"Creality Print 7.2.2 is not available: {exc}")
    assert result["status"] == "pass"
    assert result["install"]["full_version"].startswith("7.2.2.")
    checks = {item["code"]: item for item in result["checks"]}
    assert checks["headless_slice"]["status"] == "pass"
    assert checks["gcode_readback"]["status"] == "pass"


@pytest.mark.integration
def test_real_creality_print_slice(tmp_path: Path) -> None:
    source_value = os.environ.get("CREALITY_PRINT_TEST_3MF")
    if not source_value:
        pytest.skip("Set CREALITY_PRINT_TEST_3MF to a single-plate Creality Print 3MF.")
    source = Path(source_value)
    if not source.is_file():
        pytest.skip(f"Integration fixture does not exist: {source}")

    changes = tmp_path / "changes.json"
    changes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {
                    "enable_support": "0",
                    "sparse_infill_density": "15%",
                    "sparse_infill_pattern": "grid",
                    "wall_loops": "2",
                    "layer_height": "0.2",
                    "outer_wall_speed": "100",
                    "inner_wall_speed": "150",
                },
                "assumptions": ["Integration test uses a conservative single-material preset."],
                "decision_summary": ["Exercise project rewrite, slicing, and G-code validation."],
            }
        ),
        encoding="utf-8",
    )
    result = apply(source, changes, out_dir=tmp_path / "job", timeout_seconds=300)

    assert result["status"] in {"ready", "ready_with_warnings"}
    assert Path(result["configured_3mf"]).is_file()
    assert Path(result["gcode"]).is_file()
    with zipfile.ZipFile(result["configured_3mf"]) as archive:
        configured_settings = json.loads(
            archive.read("Metadata/project_settings.config").decode("utf-8")
        )
    assert any(configured_settings.get("different_settings_to_system", []))
    report = json.loads(Path(result["validation_report"]).read_text(encoding="utf-8"))
    assert report["status"] in {"pass", "warning"}
    assert report["checks"]["gcode"]["gcode_size"] > 0

    revision = tmp_path / "revision.json"
    revision.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {
                    "sparse_infill_density": "20%",
                    "outer_wall_speed": "80",
                },
                "assumptions": ["Surface quality is preferred for the second version."],
                "decision_summary": ["Reduce infill and outer-wall speed."],
            }
        ),
        encoding="utf-8",
    )
    revised = revise(result["job_manifest"], revision, timeout_seconds=300)
    assert revised["version"] == "v002"
    assert Path(revised["configured_3mf"]).is_file()
    assert Path(revised["gcode"]).is_file()
    assert validate_job(result["job_manifest"])["status"] in {"pass", "warning"}


@pytest.mark.integration
def test_real_stl_conversion_and_slice(tmp_path: Path) -> None:
    source_value = os.environ.get("CREALITY_PRINT_TEST_STL")
    if not source_value:
        pytest.skip("Set CREALITY_PRINT_TEST_STL to an STL file.")
    source = Path(source_value)
    if not source.is_file():
        pytest.skip(f"Integration STL does not exist: {source}")

    changes = tmp_path / "stl-changes.json"
    changes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {
                    "sparse_infill_density": "20%",
                    "sparse_infill_pattern": "gyroid",
                    "wall_loops": "3",
                    "layer_height": "0.2",
                    "outer_wall_speed": "100",
                },
                "assumptions": ["Integration conversion uses the active K2 Pro profile."],
                "decision_summary": ["Exercise STL to 3MF conversion and slicing."],
            }
        ),
        encoding="utf-8",
    )
    result = apply(
        source,
        changes,
        out_dir=tmp_path / "stl-job",
        timeout_seconds=300,
        **_visual_arguments(source, tmp_path),
    )

    assert result["status"] in {"ready", "ready_with_warnings"}
    manifest = json.loads(Path(result["job_manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_format"] == "stl"
    assert result["visual_review"]["status"] == "required"
    assert result["visual_review"]["review_token"]
    assert Path(manifest["base_3mf"]).is_file()
    assert Path(result["configured_3mf"]).is_file()
    assert Path(result["gcode"]).is_file()
    with zipfile.ZipFile(result["configured_3mf"]) as archive:
        configured_settings = json.loads(
            archive.read("Metadata/project_settings.config").decode("utf-8")
        )
    assert any(configured_settings.get("different_settings_to_system", []))

    revision = tmp_path / "stl-revision.json"
    revision.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {"layer_height": "0.16"},
                "assumptions": ["Keep the STL orientation and active profiles."],
                "decision_summary": ["Create a finer second version."],
            }
        ),
        encoding="utf-8",
    )
    revised = revise(result["job_manifest"], revision, timeout_seconds=300)
    assert revised["version"] == "v002"
    assert Path(revised["configured_3mf"]).is_file()
    assert Path(revised["gcode"]).is_file()


@pytest.mark.integration
def test_real_obj_conversion_and_slice(tmp_path: Path) -> None:
    source = write_cube_obj(tmp_path / "fixture.obj")
    changes = tmp_path / "obj-changes.json"
    changes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {"wall_loops": "3"},
                "assumptions": ["Use the active Creality profile for the OBJ cube."],
                "decision_summary": ["Verify OBJ conversion and slicing."],
            }
        ),
        encoding="utf-8",
    )
    result = apply(
        source,
        changes,
        out_dir=tmp_path / "obj-job",
        timeout_seconds=300,
        **_visual_arguments(source, tmp_path),
    )
    manifest = json.loads(Path(result["job_manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_format"] == "obj"
    assert result["visual_review"]["status"] == "skipped"
    assert Path(result["configured_3mf"]).is_file()
    assert Path(result["gcode"]).is_file()


@pytest.mark.integration
def test_real_plain_3mf_is_wrapped_and_sliced(tmp_path: Path) -> None:
    source = write_plain_3mf(tmp_path / "plain.3mf")
    changes = tmp_path / "plain-changes.json"
    changes.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "overrides": {"wall_loops": "3"},
                "assumptions": ["Use the active Creality profile for the plain 3MF."],
                "decision_summary": ["Verify plain 3MF wrapping and slicing."],
            }
        ),
        encoding="utf-8",
    )
    result = apply(
        source,
        changes,
        out_dir=tmp_path / "plain-job",
        timeout_seconds=300,
        **_visual_arguments(source, tmp_path),
    )
    manifest = json.loads(Path(result["job_manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_format"] == "3mf-mesh"
    assert result["visual_review"]["status"] == "skipped"
    assert Path(result["configured_3mf"]).is_file()
    assert Path(result["gcode"]).is_file()


@pytest.mark.integration
def test_real_step_conversion_and_slice(tmp_path: Path) -> None:
    source_value = os.environ.get("CREALITY_PRINT_TEST_STEP")
    if not source_value:
        pytest.skip("Set CREALITY_PRINT_TEST_STEP to a STEP file.")
    source = Path(source_value)
    if not source.is_file():
        pytest.skip(f"Integration STEP does not exist: {source}")

    result = apply(
        source,
        None,
        out_dir=tmp_path / "step-job",
        timeout_seconds=300,
        goal="strength",
        **_visual_arguments(source, tmp_path, goal="strength"),
    )
    manifest = json.loads(Path(result["job_manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_format"] == "step"
    assert manifest["conversion"]["metadata"]["valid_brep"] is True
    assert manifest["conversion"]["orientation"]["candidate_count"] >= 2
    assert manifest["recommendation"]["overrides"]["support_type"] == "tree(auto)"
    assert Path(result["configured_3mf"]).is_file()
    assert Path(result["gcode"]).is_file()


@pytest.mark.integration
def test_real_thin_plate_warping_controls(tmp_path: Path) -> None:
    source = write_binary_box_stl(
        tmp_path / "thin_plate.stl",
        width=60.0,
        depth=40.0,
        height=1.6,
    )
    try:
        visual_arguments = _visual_arguments(source, tmp_path)
    except CrprintError as exc:
        pytest.skip(f"Creality Print is unavailable: {exc}")

    result = apply(
        source,
        None,
        out_dir=tmp_path / "thin-plate-job",
        timeout_seconds=300,
        **visual_arguments,
    )
    manifest = json.loads(Path(result["job_manifest"]).read_text(encoding="utf-8"))
    warping = manifest["recommendation"]["metrics"]["warping"]
    resolved = json.loads(
        Path(result["resolved_settings"]).read_text(encoding="utf-8")
    )

    assert warping["level"] in {"medium", "high"}
    assert 0 <= warping["bed_contact_ratio"] <= 1
    assert float(resolved["brim_width"]) >= 8
    assert resolved["brim_type"] == "auto_brim"
    assert float(resolved["initial_layer_speed"]) <= 50
    assert float(resolved["initial_layer_infill_speed"]) <= 90
    close_fan_layers = resolved["close_fan_the_first_x_layers"]
    full_fan_layer = resolved["full_fan_speed_layer"]
    if isinstance(close_fan_layers, list):
        close_fan_layers = close_fan_layers[0]
    if isinstance(full_fan_layer, list):
        full_fan_layer = full_fan_layer[0]
    assert int(str(close_fan_layers)) >= 2
    assert int(str(full_fan_layer)) >= 2
    fan_max = resolved["fan_max_speed"]
    if isinstance(fan_max, list):
        fan_max = fan_max[0]
    assert float(fan_max) <= 95
    report = json.loads(Path(result["validation_report"]).read_text(encoding="utf-8"))
    assert report["status"] in {"pass", "warning"}

