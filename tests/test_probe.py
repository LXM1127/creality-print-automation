from __future__ import annotations

from pathlib import Path

import pytest

from creality_print_automation import probe
from creality_print_automation.errors import EnvironmentProblem
from creality_print_automation.models import InstallInfo
from creality_print_automation.probe import (
    ProbeReport,
    probe_install,
    require_runtime_probe,
)


def _install(tmp_path: Path, *, compatibility: str = "experimental") -> InstallInfo:
    executable = tmp_path / "CrealityPrint.exe"
    executable.write_bytes(b"fixture")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "Creality.conf").write_text("{}", encoding="utf-8")
    return InstallInfo(
        executable=executable,
        version="7.1.3",
        display_version="7.1.3",
        data_dir=data_dir,
        profiles_dir=data_dir / "system" / "Creality",
        resources_dir=None,
        preset_folder="fixture",
        full_version="7.1.3.5100",
        build=5100,
        identity_status="consistent",
        identity_reason="fixture",
        compatibility=compatibility,
        compatibility_rule="fixture",
        compatibility_reason="fixture",
        requires_probe=True,
        data_dir_match="exact",
        manifest={"digest": "fixture"},
    )


def test_probe_cache_round_trip_and_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install = _install(tmp_path)
    cache_dir = tmp_path / "cache"
    calls = 0

    def fake_run_probe(
        selected: InstallInfo,
        *,
        fingerprint: str,
        timeout_seconds: int,
        slicer,
    ) -> ProbeReport:
        nonlocal calls
        calls += 1
        report = ProbeReport(
            install=selected,
            fingerprint=fingerprint,
            started_at="start",
            finished_at="finish",
        )
        report.add("fixture", "pass", "fixture probe passed")
        return report

    monkeypatch.setattr(probe, "_run_probe", fake_run_probe)
    first = probe_install(install, cache_dir=cache_dir)
    second = probe_install(install, cache_dir=cache_dir)
    refreshed = probe_install(install, cache_dir=cache_dir, refresh=True)

    assert first["status"] == "pass"
    assert first["cache_hit"] is False
    assert second["cache_hit"] is True
    assert refreshed["cache_hit"] is False
    assert calls == 2


def test_experimental_probe_failure_blocks_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install = _install(tmp_path)
    monkeypatch.setattr(
        probe,
        "probe_install",
        lambda *args, **kwargs: {
            "status": "blocked",
            "checks": [{"code": "headless_slice", "status": "error"}],
        },
    )
    with pytest.raises(EnvironmentProblem) as exc:
        require_runtime_probe(install, cache_dir=tmp_path / "cache")
    assert exc.value.code == "experimental_probe_failed"
