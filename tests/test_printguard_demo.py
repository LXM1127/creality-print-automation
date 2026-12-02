from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo" / "printguard-aiot"


def test_printguard_demo_contains_course_requirements() -> None:
    html = (DEMO / "index.html").read_text(encoding="utf-8")
    summary = (
        "PrintGuard 融合喷头、顶部、侧面和全景画面，监测温度、耗材与打印异常；"
        "多视角确认风险后自动暂停，并请求人工恢复或终止打印。"
    )

    assert html.count('class="component-card"') == 3
    assert html.count('class="loop-row"') == 2
    assert html.count('class="camera-tile"') == 3
    assert html.count('class="machine-chip') == 4
    assert 'id="printerCanvas"' in html
    assert html.count("data-view=") == 3
    assert len(summary) <= 100
    assert summary.split("；")[0] in html
    assert "http://" not in html
    assert "https://" not in html


def test_printguard_submission_files_are_present() -> None:
    assert (DEMO / "capture_demo.py").is_file()
    assert (DEMO / "submission.md").is_file()
