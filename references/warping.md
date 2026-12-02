# Thin-Part Warping Protection

This module addresses bed-corner lift and first-layer shrinkage on thin, broad parts. It is independent of the user's primary quality goal and does not change temperatures, flow, pressure advance, or machine limits.

## Detection

The engine combines:

- minimum model extent, with higher risk below 4 mm;
- model height, with higher risk below 12 mm;
- footprint area, with higher risk as the first layer becomes broad;
- measured downward bed-contact ratio.

The control activates only for a thin, broad part with a footprint of at least 600 mm². Risk is reported as `off`, `medium`, or `high`.

## Medium Protection

- use `brim_type=auto_brim`;
- ensure `brim_width` is at least 8 mm;
- reduce `initial_layer_speed` to at most 50 mm/s;
- reduce `initial_layer_infill_speed` to at most 90 mm/s;
- delay full cooling with at least two closed-fan layers and two fan-ramp layers.
- cap continuous cooling at PLA 95/85%, PETG 85/60%, or ABS/ASA 50/30% for fan maximum/minimum.

## High Protection

- ensure `brim_width` is at least 10 mm;
- reduce first-layer speeds to at most 45/80 mm/s;
- increase `initial_layer_line_width` conservatively, capped at 1.4 times nozzle diameter;
- delay full cooling with at least three closed-fan layers and three fan-ramp layers.
- lower continuous cooling for the detected material: PLA to 85/75%, PETG to 70/50%, and ABS/ASA to 35/20% for fan maximum/minimum.

Existing lower speeds are preserved. User-supplied changes still override automatic values.

## Validation

Any warping setting changed by the engine is verified against the G-code configuration comments. Temperature, flow, acceleration, and machine limits remain outside this automatic module.
