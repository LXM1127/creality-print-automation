# PrintGuard Competition Demo

Use this mode only for the AIoT course prototype or similar interactive PrintGuard demonstrations. It is separate from real Creality Print slicing and must not be described as printer control.

## Deliverable

The self-contained prototype is:

```text
demo/printguard-aiot/index.html
```

It runs directly from the filesystem with no server, CDN, API, or Python process. The page includes:

- an animated print room with four printers, one focused digital twin, and three room cameras;
- a 2.5D-isometric active printer with Z rails, an X gantry, bearings, belt, and cable chain; the toolhead follows the top of the growing part, with front and top view switches;
- perception, decision, and actuator components;
- autonomous-safety and human-confirmation loops;
- spaghetti, temperature, and filament-runout fault injection;
- an automatic recording sequence.
- an automatic demo that ends by resetting all printers and cameras to a normal monitoring state.

## Verify And Capture

Install the optional demo dependency and ensure a Playwright Chromium browser is available:

```powershell
python -m pip install playwright
python -m playwright install chromium
python demo\printguard-aiot\capture_demo.py
```

The capture script verifies the state transitions and responsive layouts, writes desktop/mobile screenshots, and assembles `printguard-demo.gif` with Pillow.

## Course Mapping

- Three components: multimodal perception, edge decision core, actuator module.
- Two loops: sensor-to-actuator safety automation; alert-to-human decision collaboration.
- Print-room logic: PR-01 prints the V3 claw rod, PR-02 prints the V3 base, PR-03 prints the support flange, and PR-04 remains available. CAM 01 provides a ceiling map, CAM 02 the aisle profile, and CAM 03 the robot PTZ close-up.
- Multi-camera logic: the fusion panel reports anomaly score and cross-view agreement, and scenario changes focus the relevant machine and part.
- Failure visuals: spaghetti creates plastic loops and a blob near the nozzle; thermal drift creates stringing and sag; filament runout breaks the feed path and leaves a missing-flow layer.
- Motion synchronization: anomaly detection pauses the printer, and the nozzle, gantry, spool, layer growth, and camera tracking freeze until recovery is confirmed.
- Live prototype: animated HTML with user controls and automatic demonstration.
- Required short description: see `demo/printguard-aiot/submission.md`.

Never claim that the simulation controls a real printer or validates physical print safety.
