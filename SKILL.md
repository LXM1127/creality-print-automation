---
name: creality-print-automation
description: Analyze Creality Print projects or 3MF/STL/OBJ/STEP models, search candidate bed orientations, choose geometry-driven support, infill, speed, and quality settings, and produce validated editable 3MF and G-code. Use for Creality Print 7.x slicing with capability probing, not CAD modeling or direct printer control.
---

# Creality Print Automation

Turn a Creality Print 3MF project into a model-aware print configuration. The Skill chooses settings from geometry and user intent, then uses deterministic scripts to rewrite settings, slice, and verify the result.

Version 0.9 is Windows-only and supports Creality Print 7.x. `verified` versions have passed real regression tests. `experimental` versions must pass an automatic headless compatibility probe before a job can start. The current verified baseline is 7.2.2; other 7.x versions remain experimental until their exact patch releases are tested. It accepts a single-plate Creality 3MF project, plain 3MF mesh, STL, triangulated OBJ, STEP, or STP. Raw models receive candidate-bed orientation search, long-axis-up orientation, basic visual-review triage, geometry-driven parameter recommendations, and thin-part warping protection. STEP tessellation requires the optional `cadquery-ocp` dependency.

Read [references/formats.md](references/formats.md) when the input is not already a Creality 3MF project.
Read [references/compatibility.md](references/compatibility.md) when installation selection, version evidence, or experimental status affects the result.
Read [references/visual-review.md](references/visual-review.md) when `visual_review.status` is `required` or an orientation conflict needs resolution.
Read [references/warping.md](references/warping.md) when a thin, broad part may curl or when the recommendation reports active warping protection.

## AIoT Competition Demo

When the user asks for the PrintGuard AIoT course prototype, robot simulation, or competition demo, read [references/printguard-demo.md](references/printguard-demo.md) and use `demo/printguard-aiot/index.html`. This is a standalone front-end simulation, not printer control; do not invoke slicing commands for the demo.

## Workflow

1. Run inspection before proposing settings:

   ```powershell
   python "{baseDir}/scripts/crprint_auto.py" inspect "<input>" --goal strength --json
   ```

2. Read the selected Creality Print version, compatibility status, probe result, detected profiles, selected bed orientation, original-versus-selected support estimate, height, contact ratio, stability, complexity, basic visual-review class, and generated recommendation. Use `instances` or `doctor` when installation selection is ambiguous. Do not infer a model's purpose from its filename alone.

   If `visual_review.status` is `required`, open every returned PNG before applying settings. Confirm whether the authored orientation is appropriate, identify functional faces, and choose whether to keep the original, accept a materially better geometric candidate, or explicitly select a reported `face_<ID>`. Small, flat, stable parts may be classified as `small_flat`; do not render or demand image review for them.

3. Map the user's words to one of `balanced`, `strength`, `surface`, `speed`, or `economy`. Honor explicit numeric constraints as overrides.

4. Read [references/adaptive-engine.md](references/adaptive-engine.md) before overriding the recommendation. Use [references/decision-guide.md](references/decision-guide.md) for physical tradeoffs and [references/settings.md](references/settings.md) for exact keys.

5. For applicable raw models, treat the authored bed orientation as a strong prior. Keep it unless geometry and visual confirmation both support a materially better candidate. Tree supports are the default general-purpose support style. A change JSON is optional and overrides only the fields the user specifically requires; automatic recommendations remain underneath it.

   Use `--orientation preserve` for externally threaded rods, parts whose functional face must remain down/up, pre-oriented assemblies, and any model where flipping ends changes function. Use `long_axis_up` for constant-section profiles or long parts that should print along their longest axis to avoid horizontal support. `auto` searches bed faces and applies the significant-change threshold; a visually confirmed `face_<ID>` forces that specific candidate.

6. Apply the change set:

   ```powershell
   python "{baseDir}/scripts/crprint_auto.py" apply "<input.3mf|stl|obj|step|stp>" `
     --goal strength --out-dir "<job-dir>" --json
   ```

   When inspect requires visual review, pass its token plus the actual visual conclusion:

   ```powershell
   python "{baseDir}/scripts/crprint_auto.py" apply "<input>" `
     --orientation preserve `
     --visual-review-token "<token>" `
     --visual-note "<functional-face reasoning>" `
     --json
   ```

   Add `--creality-version 7.1`, `--exe "<CrealityPrint.exe>"`, or `--data-dir "<data-version-dir>"` only when the user requires a specific installation. Explicit executable and version selectors must match.

7. If the result is `risk_confirmation_required`, explain every high-risk change to the user. Only rerun the same command with the returned token after the user explicitly approves those changes.

8. For later adjustments, use `revise` rather than `apply`, so the original 3MF and previous settings stay traceable:

   ```powershell
   python "{baseDir}/scripts/crprint_auto.py" revise "<job.json>" `
     --changes "<changes.json>" --json
   ```

9. Report the configured 3MF, G-code, validation status, material assumptions, and any warnings. Link only files from the active task's user-facing output directory.

## Required Judgment

- Treat supports as a geometry decision. Use inspection evidence, the intended surface, and user preference; do not enable or disable them solely from a generic default.
- For thin, broad parts, preserve the automatic first-layer and cooling protection unless the user explicitly overrides it.
- Start from `tree(auto)` for ordinary models. Use another support type only when geometry or the user's surface needs justify it.
- Do not reuse a fixed parameter template. Use the adaptive recommendation and change it only for explicit user constraints.
- Improve strength with walls, top/bottom shells, and appropriate infill rather than automatically maximizing infill.
- Preserve the profile's first-layer and material safety values unless the user's request genuinely requires changing them.
- Prefer direct outer-wall speed changes for surface quality and broader speed changes for time saving. Never exceed machine speed or acceleration limits.
- Keep layer height within the detected nozzle's minimum and maximum. Do not claim that a slicer pass guarantees a successful physical print.
- Read [references/validation.md](references/validation.md) before overriding a blocked result or explaining whether a job is technically usable.

## Hard Boundaries

- Never modify the source 3MF in place.
- Never bypass unknown-setting, machine-limit, material-temperature, build-volume, G-code, or high-risk confirmation gates.
- Do not expose arbitrary JSON keys that are absent from the detected Creality profile model.
- Do not treat an existing G-code file as an editable project, control the GUI, upload to Creality Cloud, or send a job to a printer in version 0.9.
- Never bypass a failed version probe, identity conflict, or data-directory mismatch. Do not describe an `experimental` result as verified.
- Never bypass a required visual-review token or fabricate a visual note. The note must reflect the actual rendered model.
- A `pass` result means the project passed the implemented technical gates. It does not certify structural strength, surface quality, or physical print success.
