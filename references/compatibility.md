# Creality Print 7.x Compatibility

## Status meanings

- `verified`: the same Creality Print base version and workflow have passed real installation, project conversion, slicing, and G-code regression tests.
- `experimental`: the version is in the supported 7.x range, but the local installation must pass the headless probe before slicing.
- `unsupported`: the version is outside 7.x or its identity evidence conflicts.

The current verified baseline is Creality Print `7.2.2`. Other 7.x releases remain experimental until exact release evidence is added to the packaged compatibility manifest.

Current repository evidence:

| Version | Status | Evidence |
| --- | --- | --- |
| `7.2.2.5483` | verified | Real headless probe, Creality 3MF, STL, OBJ, STEP, G-code, revision, and revalidation tests on Windows 11; installer SHA-256 `d33fe413b48cb5bc16a2a05e57f2be55632c0fe4ebef1c8ec6c8859b348c4a1c` |
| `7.0.x` | experimental | Adapter and simulated multi-install tests only |
| `7.1.x` | experimental | Adapter and simulated multi-install tests only |

## Version identity

The application version is resolved from independent sources:

- Windows uninstall registry `DisplayVersion` for the base version;
- `Creality.conf` header for the configuration version and build;
- CrealityPrint.exe version information for the build when available.

The `%APPDATA%\Creality\Creality Print\<name>` folder name is not a version source. Base versions and build numbers must agree across the available sources.

## Installation selection

Selection precedence:

1. `--exe`, with `CREALITY_PRINT_EXE` as the environment fallback;
2. `--creality-version`, with `CREALITY_PRINT_VERSION` as the environment fallback;
3. highest compatible 7.x installation.

An explicit executable and version selector must match. `--data-dir` or `CREALITY_PRINT_DATA_DIR` may select a data-version directory containing `Creality.conf`.

`--creality-version` accepts a partial prefix:

- `7` selects the highest installed 7.x;
- `7.1` selects the highest installed 7.1.x;
- `7.1.2` matches that base version;
- `7.1.2.5483` matches the full build.

## Probe

The runtime probe checks:

- consistent version identity and supported compatibility status;
- exact or explicitly matched data directory;
- resource and active profile availability;
- support, infill, speed, shell, and UI-difference settings;
- generated 3MF metadata and settings round-trip;
- a real headless CLI slice of a controlled 10 mm cube;
- non-empty G-code with extrusion, start commands, and expected configuration comments.

Any critical failure blocks slicing. Probe results are cached by executable, configuration, resource, active profile, and compatibility-manifest fingerprints.

Set `CREALITY_PRINT_PROBE_CACHE` to override the default cache under `%LOCALAPPDATA%\creality-print-automation\probe-cache`. Use `doctor --refresh` or `--refresh-probe` when investigating a changed installation.

## Promoting a version

A 7.x release can be moved from `experimental` to `verified` only when the repository has evidence for:

1. the exact release and installer checksum;
2. existing Creality 3MF rewrite;
3. raw STL conversion and slicing;
4. generated 3MF metadata matching the selected version;
5. valid G-code and settings read-back;
6. a successful second revision on the same installation.

Update the packaged manifest with the tested range, date, and concise evidence. Do not mark an entire 7.x minor series verified from a single patch release.
