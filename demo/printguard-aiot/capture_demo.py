"""Verify PrintGuard and generate submission screenshots and GIF."""

from __future__ import annotations

import json
import time
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

HERE = Path(__file__).resolve().parent
HTML_PATH = HERE / "index.html"
GIF_PATH = HERE / "printguard-demo.gif"
DESKTOP_PREVIEW = HERE / "preview-human-confirm.png"
MOBILE_PREVIEW = HERE / "preview-mobile.png"
TOP_PREVIEW = HERE / "preview-top-view.png"
FINAL_PREVIEW = HERE / "preview-final-normal.png"
REPORT_PATH = HERE / "verification.json"

WIDTH = 1440
HEIGHT = 900
FRAME_WIDTH = 960
FRAME_HEIGHT = 600
FRAME_INTERVAL_SECONDS = 0.12
MAX_DEMO_SECONDS = 31
BRIEF = (
    "PrintGuard 融合喷头、顶部、侧面和全景画面，监测温度、耗材与打印异常；"
    "多视角确认风险后自动暂停，并请求人工恢复或终止打印。"
)


def wait_for_state(page: Page, machine_state: str, timeout: int = 8000) -> dict:
    page.wait_for_function(
        "(expected) => window.PrintGuard.getState().machineState === expected",
        arg=machine_state,
        timeout=timeout,
    )
    return page.evaluate("window.PrintGuard.getState()")


def validate_interactions(page: Page, console_errors: list[str]) -> dict[str, str]:
    page.goto(HTML_PATH.as_uri(), wait_until="load")
    page.wait_for_timeout(500)
    if "PrintGuard" not in page.title():
        raise RuntimeError("PrintGuard title was not rendered.")
    if page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2"):
        raise RuntimeError("Desktop layout has horizontal overflow.")
    if page.locator(".component-card").count() < 3:
        raise RuntimeError("Blueprint must contain at least three components.")
    if page.locator(".loop-row").count() < 2:
        raise RuntimeError("Blueprint must contain at least two interaction loops.")
    if page.locator(".camera-tile").count() < 3:
        raise RuntimeError("Multi-camera fusion must contain at least three camera feeds.")
    if page.locator(".machine-chip").count() < 4:
        raise RuntimeError("Print-room overview must contain at least four machines.")
    if page.locator("#printerCanvas").count() != 1:
        raise RuntimeError("Single-camera detail view is missing.")
    if page.locator("[data-view]").count() != 3:
        raise RuntimeError("Perspective switcher must provide three views.")
    if len(BRIEF) > 100:
        raise RuntimeError("Submission brief exceeds 100 characters.")
    html_text = HTML_PATH.read_text(encoding="utf-8")
    if "https://" in html_text or "http://" in html_text:
        raise RuntimeError("The prototype must remain self-contained without network assets.")

    page.click('[data-view="front"]')
    if page.evaluate("window.PrintGuard.getState().cameraMode") != "front":
        raise RuntimeError("Front view switch failed.")
    page.click('[data-view="top"]')
    if page.evaluate("window.PrintGuard.getState().cameraMode") != "top":
        raise RuntimeError("Top view switch failed.")
    page.screenshot(path=str(TOP_PREVIEW), full_page=False)
    page.click('[data-view="iso"]')

    page.click("#scenarioSpaghetti")
    human_state = wait_for_state(page, "HUMAN_CONFIRM")
    if human_state["riskScore"] < 0.65:
        raise RuntimeError("Spaghetti event did not cross the safety threshold.")
    if human_state["actuatorState"]["printer"] != "paused":
        raise RuntimeError("Automatic safety loop did not pause the printer.")
    if human_state["activePrinter"] != "PR-01" or human_state["activePart"] != "rod":
        raise RuntimeError("Spaghetti scenario did not focus the V3 rod on PR-01.")
    first_frozen_canvas = page.locator("#printerCanvas").screenshot()
    page.wait_for_timeout(450)
    second_frozen_canvas = page.locator("#printerCanvas").screenshot()
    if first_frozen_canvas != second_frozen_canvas:
        raise RuntimeError("Printer animation continued after the machine paused.")
    page.screenshot(path=str(DESKTOP_PREVIEW), full_page=False)

    page.click("#confirmContinue")
    wait_for_state(page, "NORMAL")

    page.click("#scenarioFilament")
    filament_state = wait_for_state(page, "AUTO_STOP")
    if filament_state["actuatorState"]["power"]:
        raise RuntimeError("Filament runout did not remove actuator power.")
    if filament_state["activePrinter"] != "PR-02" or filament_state["activePart"] != "base":
        raise RuntimeError("Filament scenario did not focus the V3 base on PR-02.")

    page.click("#recoverNormal")
    page.click("#scenarioTemp")
    temperature_state = wait_for_state(page, "HUMAN_CONFIRM")
    if temperature_state["activePrinter"] != "PR-03" or temperature_state["activePart"] != "flange":
        raise RuntimeError("Temperature scenario did not focus the flange on PR-03.")
    page.click("#terminate")
    terminated = wait_for_state(page, "STOPPED")
    if terminated["actuatorState"]["printer"] != "stopped":
        raise RuntimeError("Human terminate decision did not stop the printer.")

    if console_errors:
        raise RuntimeError(f"Browser console errors: {console_errors}")

    return {
        "spaghetti_flow": "HUMAN_CONFIRM -> NORMAL",
        "filament_flow": "AUTO_STOP",
        "temperature_flow": "HUMAN_CONFIRM -> STOPPED",
        "paused_animation_frozen": True,
    }


def validate_widths(page: Page) -> dict[str, bool]:
    results: dict[str, bool] = {}
    page.click("#recoverNormal")
    page.wait_for_timeout(500)
    for width in (320, 736, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(120)
        fits = page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth + 2"
        )
        results[str(width)] = bool(fits)
        if not fits:
            raise RuntimeError(f"Layout overflows at {width}px.")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(700)
    page.screenshot(path=str(MOBILE_PREVIEW), full_page=True)
    page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
    return results


def capture_demo(page: Page) -> tuple[int, float]:
    page.goto(HTML_PATH.as_uri(), wait_until="load")
    page.wait_for_timeout(700)
    page.click("#autoDemo")
    started = time.monotonic()
    frames: list[Image.Image] = []
    frame_times: list[float] = []
    final_state = None
    saw_auto_stop = False

    while time.monotonic() - started < MAX_DEMO_SECONDS:
        frame_times.append(time.monotonic() - started)
        screenshot = page.screenshot(animations="allow")
        frame = Image.open(BytesIO(screenshot)).convert("RGB")
        frame = frame.resize((FRAME_WIDTH, FRAME_HEIGHT), Image.Resampling.LANCZOS)
        frames.append(frame.convert("P", palette=Image.Palette.ADAPTIVE, colors=160))
        final_state = page.evaluate("window.PrintGuard.getState()")
        if final_state["machineState"] == "AUTO_STOP":
            saw_auto_stop = True
        if saw_auto_stop and final_state["machineState"] == "NORMAL":
            for _ in range(10):
                page.wait_for_timeout(80)
                frame_times.append(time.monotonic() - started)
                hold_shot = page.screenshot(animations="allow")
                hold_frame = Image.open(BytesIO(hold_shot)).convert("RGB")
                hold_frame = hold_frame.resize(
                    (FRAME_WIDTH, FRAME_HEIGHT), Image.Resampling.LANCZOS
                )
                frames.append(
                    hold_frame.convert(
                        "P", palette=Image.Palette.ADAPTIVE, colors=160
                    )
                )
            break
        page.wait_for_timeout(int(FRAME_INTERVAL_SECONDS * 1000))

    if not saw_auto_stop:
        raise RuntimeError("Automatic demo never demonstrated the AUTO_STOP state.")
    if final_state is None or final_state["machineState"] != "NORMAL":
        raise RuntimeError("Automatic demo did not finish in the NORMAL state.")
    page.screenshot(path=str(FINAL_PREVIEW), full_page=False)
    if len(frames) < 80:
        raise RuntimeError(f"Demo GIF has too few frames: {len(frames)}.")

    durations = [
        max(80, round((frame_times[index + 1] - frame_times[index]) * 1000))
        for index in range(len(frame_times) - 1)
    ]
    durations.append(500)
    frames[0].save(
        GIF_PATH,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )
    return len(frames), round(sum(durations) / 1000, 2)


def main() -> None:
    if not HTML_PATH.is_file():
        raise FileNotFoundError(HTML_PATH)
    console_errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": WIDTH, "height": HEIGHT},
            color_scheme="dark",
        )
        page.on(
            "pageerror",
            lambda error: console_errors.append(str(error)),
        )
        page.on(
            "console",
            lambda message: (
                console_errors.append(message.text)
                if message.type == "error"
                else None
            ),
        )
        flows = validate_interactions(page, console_errors)
        widths = validate_widths(page)
        frame_count, gif_duration_seconds = capture_demo(page)
        browser.close()

    report = {
        "status": "pass",
        "html": HTML_PATH.relative_to(HERE).as_posix(),
        "gif": GIF_PATH.relative_to(HERE).as_posix(),
        "gif_bytes": GIF_PATH.stat().st_size,
        "gif_frames": frame_count,
        "gif_duration_seconds": gif_duration_seconds,
        "auto_demo_final_state": "NORMAL",
        "desktop_preview": DESKTOP_PREVIEW.relative_to(HERE).as_posix(),
        "mobile_preview": MOBILE_PREVIEW.relative_to(HERE).as_posix(),
        "top_view_preview": TOP_PREVIEW.relative_to(HERE).as_posix(),
        "final_normal_preview": FINAL_PREVIEW.relative_to(HERE).as_posix(),
        "viewport_checks": widths,
        "interaction_flows": flows,
        "course_requirements": {
            "core_components": 3,
            "interaction_loops": 2,
            "print_machines": 4,
            "cameras": 3,
            "brief_characters": len(BRIEF),
        },
        "console_errors": console_errors,
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
