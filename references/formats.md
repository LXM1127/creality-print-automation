# Supported Formats

## Inputs

| Format | Support | Notes |
|---|---|---|
| Creality Print `.3mf` project | Verified | Single plate; keeps embedded machine/process/filament settings |
| Plain `.3mf` mesh | Supported | Converted with the currently active Creality profiles |
| Binary STL | Verified | Uses the active Creality Print machine, process, and filament |
| ASCII STL | Supported | Same conversion and validation path as binary STL |
| OBJ mesh | Supported | Triangular faces; polygons are fan-triangulated; vertices/faces only |
| STEP / STP solid | Supported with OCP | B-Rep is validated and tessellated by OpenCascade at 0.08 mm / 0.25 rad defaults |
| Creality `.cxprj` | Not yet verified | Requires real project samples before support can be claimed |
| Existing `.gcode` | Output only | G-code cannot be converted back into editable support/infill settings |

## Raw Mesh Rules

- Raw models keep their dimensions while the orientation engine evaluates all bed candidates. The authored face remains the default until a significant improvement is confirmed.
- Basic triage skips image rendering for small, stable flat parts. Required visual review produces local PNG evidence before applying the selected orientation.
- STEP solids are tessellated without modifying their dimensions; the conversion reports B-Rep validity, face count, and solid count.
- Raw mesh conversion writes `AppVersion` and `X-CX-Client-Version` from the selected Creality Print installation. Existing Creality 3MF metadata is preserved.
- Candidate planar faces are compared for projected support, contact area, center stability, height, and footprint.
- The selected model is centered on the printable-area rectangle and its lowest point becomes the bed.
- A final 90-degree Z rotation is used only when it is required for the footprint to fit.
- Width, depth, and height must fit the active machine profile.
- MTL materials, UVs, colors, and non-triangular OBJ features are not needed for print settings and are ignored.
- One raw file becomes a single mesh object on one plate.

## Outputs

- A Creality-compatible `.3mf` project with editable settings.
- A real `.gcode` file produced by Creality Print.
- Change, validation, checksum, and decision reports.

Open the generated 3MF in Creality Print to continue manual editing. The G-code is the ready-to-print artifact.

