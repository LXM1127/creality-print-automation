# Model-Aware Decision Guide

Use these rules as starting points, not as substitutes for inspection evidence. The user's explicit objective outranks inferred preferences.

## Evidence Order

1. Explicit user constraints.
2. Detected printer, nozzle, material, and process limits.
3. World-space build-volume and geometry evidence.
4. Profile baseline values.
5. Balanced defaults listed below.

For raw models, treat the authored bed orientation as a strong prior while still calculating every candidate. For existing Creality projects, preserve the authored placement unless the user asks for reorientation. Do not change printer, process, filament, temperatures, or machine limits merely because a model is complex.

## Print Objectives

| Objective | Prefer | Avoid |
|---|---|---|
| General balanced | Existing profile, 2-3 walls, 15-25% infill | Large unilateral jumps |
| Load-bearing | 3-5 walls, 4-5 top/bottom layers, 25-40% gyroid/cubic | Assuming 100% infill is required |
| Surface quality | Existing walls, lower outer-wall speed, finer safe layer height | Excessively low infill under thin shells |
| Fast prototype | Existing first layer, higher safe non-critical speeds, coarser safe layer height | Raising machine limits |
| Material saving | Fewer supports where safe, 8-15% infill for non-structural parts | Removing supports that prevent failure |

## Supports

- `overhang_signal=low` and low absolute down-facing area may justify no added supports if the input already has supports disabled.
- `overhang_signal=medium` requires checking absolute area, height, complexity, contact surfaces, and the intended appearance.
- `overhang_signal=high` generally justifies supports unless the geometry is intentionally bridged or the user accepts the risk.
- Start with `tree(auto)` as the general-purpose default.
- Use `normal(auto)` only when a broad planar underside, support stability requirement, or explicit user preference makes it demonstrably better.
- Preserve existing support settings when the evidence is inconclusive. State the uncertainty.

## Thin-Part Warping

- Treat broad parts below roughly 4 mm thick as a warping-risk class even when their overall shape is simple.
- Increase Brim before changing bed or nozzle temperature.
- Slow the first layer before reducing all print speeds.
- Delay full part cooling for the first few layers on thin parts.
- Do not change temperatures, flow, pressure advance, acceleration, or machine limits as part of automatic warping protection.

## Orientation

- Evaluate multiple planar face candidates as potential beds.
- Favor low projected support area, a large stable contact polygon, center-of-mass support, and a lower height.
- Do not choose a tiny face merely because it reduces one local overhang.
- Keep the original orientation unless the best candidate clears the significant-change threshold and visual review does not reveal a functional conflict.
- Preserve the original orientation for threaded rods, functional mating faces, and parts where flipping the ends changes assembly behavior.
- For extruded constant-section profiles, evaluate `long_axis_up`; standing the profile on its end can eliminate the wide horizontal underside and its support.
- Skip visual rendering for the `small_flat` triage class. For `required` review, open the images before selecting `preserve`, `auto`, or `face_<ID>`.

## Infill and Shells

- Use the adaptive engine first; walls and shells usually contribute more predictable strength than very high sparse infill.
- Safe starting ranges:
  - decorative/non-structural: 8-15% gyroid or grid, 2-3 walls;
  - general functional: 15-25% gyroid or cubic, 2-3 walls;
  - load-bearing: 25-40% gyroid or cubic, 3-5 walls;
  - special solid regions: use explicit object-level reasoning before considering near-100% sparse infill.
- Raise top and bottom shells when the request concerns impact, sealing, or surface durability.
- Do not set sparse infill below 5% for a functional part without an explicit lightweight request.

## Speed and Layer Height

- Lower `outer_wall_speed` before reducing all speeds when surface quality is the goal.
- Raise infill, support, and internal-wall speeds before raising visible outer-wall speed when speed is the goal.
- Preserve `initial_layer_speed` near the profile baseline unless there is a specific adhesion issue.
- Use finer layers for small details and coarser layers for large visual prototypes, always within `min_layer_height` and `max_layer_height`.
- If the slicer reports a timeout or Voronoi-heavy support generation, reduce complexity or support scope before raising the timeout indefinitely.

## Required Change Metadata

Every change set should contain:

- `assumptions`: user intent that was not explicit, plus preserved context.
- `decision_summary`: why each group of settings changed.

Keep summaries factual. Do not claim physical strength or success from geometry statistics alone.

