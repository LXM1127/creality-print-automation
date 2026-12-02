# Validation and Delivery

The implementation is verification-first. A successful Creality Print process exit is not enough to deliver a job.

## Gate Sequence

1. Resolve and probe the selected Creality Print installation.
2. Run basic visual-review triage and require a valid token plus review note when rendering is triggered.
3. Validate the 3MF archive and `Metadata/project_settings.config`.
4. Resolve the named machine, process, and filament profiles from the installed Creality Print data.
5. Validate known keys, value types, arrays, and material/machine compatibility.
6. Check layer height, temperature range, speed, acceleration, support dependencies, and percentage semantics.
7. Check the world-space plate bounding box against `printable_area` and model height against `printable_height`.
8. Copy the original 3MF and replace only project settings.
9. Run `CrealityPrint.exe --slice 0 --outputdir ...`.
10. Require exactly one non-empty G-code result for the single-plate project.
11. Read configuration comments from the G-code and verify required changed keys.
12. Check start-temperature evidence, extrusion moves, support evidence, and observed maximum feedrate.

## Status

- `pass`: no implemented hard error or warning.
- `warning` / `ready_with_warnings`: files are usable under this technical scope, but the listed risks need review.
- `blocked`: no deliverable should be presented as ready.

Hard errors are never bypassed by asking the model to ignore them. A high-risk setting uses a separate exact-token approval gate before configuration validation.

## Technical Scope

This Skill checks:

- valid and known Creality settings;
- machine/material range compatibility;
- one-plate build-volume fit;
- successful slicing and non-empty G-code;
- reflected settings and basic G-code sanity.

It does not certify:

- real-world strength, fatigue, sealing, or dimensional tolerance;
- physical printer calibration;
- exact visual quality;
- complex multi-plate behavior;
- STL/OBJ project conversion;
- direct network or cloud printing.

Report technical pass and physical-print uncertainty separately.

