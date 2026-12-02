from __future__ import annotations

import json
from pathlib import Path

import pytest

from creality_print_automation.discovery import (
    _DataDirCandidate,
    _InstallCandidate,
    discover_install,
    discover_installations,
)
from creality_print_automation.errors import EnvironmentProblem
from creality_print_automation.versioning import (
    CrealityVersion,
    ProjectVersionMetadata,
    VersionIdentity,
    VersionSelector,
    build_version_identity,
    load_compatibility_manifest,
    project_metadata_for_identity,
)


def _identity(version: str, *, source_status: str = "consistent") -> VersionIdentity:
    parsed = CrealityVersion.parse(version)
    return VersionIdentity(parsed, source_status, "fixture")


def test_compatibility_manifest_classifies_verified_experimental_and_unsupported() -> None:
    manifest = load_compatibility_manifest()

    assert manifest.classify(_identity("7.2.2.5483")).status == "verified"
    experimental = manifest.classify(_identity("7.1.3.6100"))
    assert experimental.status == "experimental"
    assert experimental.requires_probe is True
    assert manifest.classify(_identity("6.2.0.100")).status == "unsupported"
    assert manifest.classify(_identity("8.0.0.100")).status == "unsupported"


def test_version_identity_requires_consistent_sources() -> None:
    identity = build_version_identity(
        registry_version="7.2.2",
        config_header="CrealityPrint 7.2.2.5483",
        executable_build=5483,
    )
    assert identity.status == "consistent"
    assert identity.full_version == "7.2.2.5483"

    conflict = build_version_identity(
        registry_version="7.1.0",
        config_header="CrealityPrint 7.2.2.5483",
        executable_build=5483,
    )
    assert conflict.status == "conflict"
    assert conflict.version is None


def test_version_selector_supports_major_minor_patch_and_build() -> None:
    version = CrealityVersion.parse("7.1.2.5483")
    assert version is not None
    assert VersionSelector.parse("7").matches(version)
    assert VersionSelector.parse("7.1").matches(version)
    assert VersionSelector.parse("7.1.2").matches(version)
    assert VersionSelector.parse("7.1.2.5483").matches(version)
    assert not VersionSelector.parse("7.2").matches(version)


def test_project_metadata_uses_selected_build_without_hardcoding() -> None:
    metadata = project_metadata_for_identity(_identity("7.4.1.6201"))
    assert metadata == ProjectVersionMetadata("7.4.1.6201", "07.04.01.6201")

    with pytest.raises(EnvironmentProblem) as exc:
        project_metadata_for_identity(_identity("7.4.1", source_status="partial"))
    assert exc.value.code == "incomplete_version_metadata"


def _write_conf(path: Path, header: str) -> None:
    path.mkdir(parents=True)
    (path / "Creality.conf").write_text(
        json.dumps(
            {
                "header": header,
                "app": {"preset_folder": "fixture"},
                "presets": {
                    "machine": "fixture-machine",
                    "process": "fixture-process",
                    "filaments": ["fixture-filament"],
                },
            }
        ),
        encoding="utf-8",
    )
    (path / "system" / "Creality").mkdir(parents=True)
    (path / "user" / "fixture").mkdir(parents=True)


def test_discovery_selects_highest_and_honors_explicit_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_exe = tmp_path / "old" / "CrealityPrint.exe"
    new_exe = tmp_path / "new" / "CrealityPrint.exe"
    old_exe.parent.mkdir()
    new_exe.parent.mkdir()
    old_exe.write_bytes(b"old")
    new_exe.write_bytes(b"new")

    appdata = tmp_path / "appdata"
    # Directory names are deliberately misleading; only Creality.conf decides.
    _write_conf(appdata / "Creality" / "Creality Print" / "7.2", "CrealityPrint 7.1.3.5100")
    _write_conf(appdata / "Creality" / "Creality Print" / "7.0", "CrealityPrint 7.2.2.5483")

    monkeypatch.setenv("APPDATA", str(appdata))
    for key in (
        "CREALITY_PRINT_EXE",
        "CREALITY_PRINT_VERSION",
        "CREALITY_PRINT_DATA_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        "creality_print_automation.discovery._executable_build",
        lambda path: None,
    )
    monkeypatch.setattr(
        "creality_print_automation.discovery._registry_candidates",
        lambda: [
            _InstallCandidate(old_exe, "7.1.3", "fixture"),
            _InstallCandidate(new_exe, "7.2.2", "fixture"),
        ],
    )
    monkeypatch.setattr(
        "creality_print_automation.discovery._glob_candidates",
        list,
    )

    installs, selected, reason = discover_installations()
    assert len(installs) == 2
    assert selected is not None
    assert selected.full_version == "7.2.2.5483"
    assert selected.data_dir_match == "exact"
    assert selected.data_dir is not None
    assert selected.data_dir.name == "7.0"
    assert reason == "highest_compatible"

    _, requested, _ = discover_installations(requested_version="7.1")
    assert requested is not None
    assert requested.full_version == "7.1.3.5100"
    assert requested.compatibility == "experimental"

    with pytest.raises(EnvironmentProblem) as exc:
        discover_installations(str(old_exe), requested_version="7.2.2")
    assert exc.value.code == "selector_conflict"


def test_data_dir_candidate_is_never_interpreted_from_its_name() -> None:
    candidate = _DataDirCandidate(
        path=Path("C:/AppData/7.0"),
        config={"header": "CrealityPrint 7.2.2.5483"},
        version=CrealityVersion.parse("7.2.2.5483"),
    )
    assert candidate.version is not None
    assert candidate.version.base == "7.2.2"


def test_explicit_data_dir_identifies_unregistered_isolated_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "isolated" / "CrealityPrint.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"fixture")
    data_dir = tmp_path / "profiles"
    _write_conf(data_dir, "CrealityPrint 7.1.3.5100")
    monkeypatch.setattr(
        "creality_print_automation.discovery._executable_build",
        lambda path: None,
    )
    monkeypatch.setattr(
        "creality_print_automation.discovery._registry_candidates",
        list,
    )

    install = discover_install(str(executable), data_dir=data_dir)
    assert install.full_version == "7.1.3.5100"
    assert install.compatibility == "experimental"
    assert install.data_dir_match == "manual_exact"


def test_instances_mode_can_report_unsupported_only_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executable = tmp_path / "future" / "CrealityPrint.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"fixture")
    appdata = tmp_path / "appdata"
    _write_conf(appdata / "Creality" / "Creality Print" / "slot", "CrealityPrint 8.0.0.100")
    monkeypatch.setenv("APPDATA", str(appdata))
    for key in (
        "CREALITY_PRINT_EXE",
        "CREALITY_PRINT_VERSION",
        "CREALITY_PRINT_DATA_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        "creality_print_automation.discovery._executable_build",
        lambda path: None,
    )
    monkeypatch.setattr(
        "creality_print_automation.discovery._registry_candidates",
        lambda: [_InstallCandidate(executable, "8.0.0", "fixture")],
    )
    monkeypatch.setattr(
        "creality_print_automation.discovery._glob_candidates",
        list,
    )

    installs, selected, reason = discover_installations(allow_empty_selection=True)
    assert len(installs) == 1
    assert installs[0].compatibility == "unsupported"
    assert selected is None
    assert reason == "no_compatible_install"
