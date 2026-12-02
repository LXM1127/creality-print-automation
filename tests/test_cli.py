from __future__ import annotations

from pathlib import Path

import pytest

from creality_print_automation import cli


def test_parser_accepts_multi_version_selectors() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(
        [
            "apply",
            "model.stl",
            "--creality-version",
            "7.1",
            "--data-dir",
            "C:/profiles/7.1",
            "--refresh-probe",
            "--orientation",
            "face_21",
            "--visual-review-token",
            "review-token",
            "--visual-note",
            "Confirmed from the bed-contact render.",
        ]
    )
    assert args.creality_version == "7.1"
    assert args.data_dir == Path("C:/profiles/7.1")
    assert args.refresh_probe is True
    assert args.orientation == "face_21"
    assert args.visual_review_token == "review-token"


def test_instances_command_passes_selection_options(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    captured: dict[str, object] = {}

    def fake_instances(**kwargs):
        captured.update(kwargs)
        return {
            "status": "ok",
            "discovered": 1,
            "selected": None,
            "instances": [],
        }

    monkeypatch.setattr(cli, "instances", fake_instances)
    code = cli.main(
        [
            "instances",
            "--creality-version",
            "7.1",
            "--data-dir",
            "C:/profiles/7.1",
            "--json",
        ]
    )
    assert code == 0
    assert captured["requested_version"] == "7.1"
    assert Path(str(captured["data_dir"])) == Path("C:/profiles/7.1")
    assert '"status": "ok"' in capsys.readouterr().out


def test_top_level_version_is_tool_version() -> None:
    parser = cli.build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--version"])
    assert exc.value.code == 0
