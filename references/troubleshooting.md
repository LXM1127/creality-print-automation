# Troubleshooting

## Creality Print not found

Set the executable explicitly:

```powershell
$env:CREALITY_PRINT_EXE = "C:\Program Files\Creality\Creality Print 7.2\CrealityPrint.exe"
```

The CLI also searches the Windows uninstall registry and the standard Program Files location.

Environment equivalents are `CREALITY_PRINT_EXE`, `CREALITY_PRINT_VERSION`, and `CREALITY_PRINT_DATA_DIR`. Command-line selectors take precedence.

To list every discovered installation and its compatibility status:

```powershell
python scripts\crprint_auto.py instances --json
```

## Profiles missing

The input 3MF names a machine, process, or filament profile that is absent from:

```text
%APPDATA%\Creality\Creality Print\<data-version>\system\Creality
%APPDATA%\Creality\Creality Print\<data-version>\user\<preset-folder>
```

Open the project once in Creality Print and install or import the missing profile. Version 0.9 does not guess substitute profiles.

## Unsupported version

Creality Print `7.2.2` is currently verified. Other 7.x releases are supported in `experimental` mode only after the automatic probe passes. Version 6.x and 8.x are intentionally blocked.

Run the complete probe for a specific installation:

```powershell
python scripts\crprint_auto.py doctor `
  --creality-version 7.1 `
  --refresh `
  --json
```

If the version was identified from the wrong installation, use `--exe` or `--data-dir` explicitly. An executable selector and a version selector must agree.

The compatibility policy is stored in `src/creality_print_automation/data/compatibility.json`. Add `verified` evidence only after a real regression run.

## Data directory version looks wrong

Do not infer the application version from the `%APPDATA%` directory name. A directory named `7.0` can belong to Creality Print 7.2.2.

The Skill reads the version from `Creality.conf`, the Windows uninstall registry, and the executable version resource. Use `--data-dir` or `CREALITY_PRINT_DATA_DIR` to select one data-version directory explicitly.

## Multiple plates or no project settings

Version 0.9 is intentionally single-plate. Creality project inputs require `Metadata/project_settings.config`; plain 3MF meshes are wrapped with the active profile.

## G-code is modified but the GUI shows system values

Creality Print 7.2.2 uses `different_settings_to_system` to decide which embedded values are project overrides. The compatibility probe verifies that this field exists for other 7.x versions before they can start a job.

The Skill updates `different_settings_to_system` automatically. A correctly modified project shows an asterisk next to the process preset and the changed fields in the Prepare panel. If an older output does not show the changes, regenerate it with the current Skill version.

## Slice timeout

Tree supports and highly detailed meshes can take several minutes. Increase `--timeout` only after confirming the process is making progress. The runner terminates its own Creality Print process tree on timeout.

## High-risk token mismatch

The token changes when a high-risk old or new value changes. Re-inspect the reported changes and obtain user approval again. Do not retry with an old token.

## Thin part curls at the bed edge

Check `recommendation.metrics.warping`. Medium and high risk automatically increase Brim, slow the first layer, and delay full cooling. The module does not change temperatures or flow. If the part still lifts, verify the build plate is clean, then consider an explicit temperature or flow change only with the required confirmation.

## STL export-3mf crash

Creality Print 7.2.2 headless `--export-3mf` was observed to crash when converting raw meshes directly. Version 0.9 avoids that code path by building the Creality-compatible 3MF project itself, then using Creality Print only for production slicing.

## Visual review required

`visual_review_required` means the basic triage found a complex, slender, unstable, support-heavy, close-score, or orientation-change condition. Open the returned PNGs, select the orientation, and rerun `apply` with the exact `--visual-review-token` plus a factual `--visual-note`.

Small, stable flat parts are classified as `small_flat` and skip rendering. If a token becomes stale, rerun `inspect`; the source or candidate evidence changed.

## STEP import dependency missing

STEP/STP inputs use OpenCascade through the optional `cadquery-ocp` package:

```powershell
python -m pip install -e ".[step]"
```

The converter validates the B-Rep, tessellates curved faces, and reports the conversion tolerance. A tessellated STEP model is suitable for slicing but is no longer a parametric CAD solid.

