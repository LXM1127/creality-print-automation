# Conditional Visual Review

Visual review supplements the complete geometric orientation search. It never replaces candidate scoring and it does not automatically outrank geometry.

## Basic Triage

The inexpensive pre-check classifies the model before rendering:

- `small_flat`: longest extent at most 50 mm, shortest extent at most 10 mm, stable contact, low support, and no material orientation change. Skip image review.
- `simple`: no complexity, slenderness, support, stability, closeness-of-score, or orientation-change trigger. Skip image review.
- `complex`: at least 50,000 triangles.
- `slender`: longest-to-shortest extent ratio at least 5.
- `ambiguous`: the top two orientation scores are too close.
- `orientation_change`: geometry found a materially better candidate.

Existing Creality 3MF projects preserve authored placement and skip orientation rendering unless the user explicitly requests reorientation.

## Required Review

When review is required, inspect both generated PNGs:

- `orientation_candidates.png`: original direction and the strongest alternatives;
- `selected_views.png`: isometric, front, side, and bed-contact views.

Use the images to identify functional faces, threads, mating surfaces, openings, and other semantics unavailable to the score. The original direction remains the default. A change requires both a significant geometric advantage and a visual conclusion supporting it.

After inspection, pass the returned token and a factual review note:

```powershell
python scripts\crprint_auto.py apply model.stl `
  --orientation preserve `
  --visual-review-token "<token>" `
  --visual-note "Original flat face is the intended mounting surface; upright alternatives would place the threaded end on the bed." `
  --json
```

Use `--orientation face_<ID>` only when that specific candidate was visually confirmed. A stale token, missing note, or changed source/image hash blocks slicing.

## Boundaries

- PNG rendering is local and offline; it does not open the Creality Print GUI.
- The renderer shows actual triangles, bed contact, overhangs, and candidate metrics, not a generated illustration.
- Visual review is a print-orientation judgment, not a structural simulation.
