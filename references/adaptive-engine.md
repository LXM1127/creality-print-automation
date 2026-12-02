# Adaptive Orientation and Setting Engine

The adaptive engine replaces fixed “strength” templates with two deterministic stages.

## Stage 1: Candidate Bed Orientation

For raw mesh/solid inputs:

1. Cluster triangle normals into candidate planar face directions.
2. Rotate each candidate normal to point downward and place the resulting lowest point on the bed.
3. Reject candidates that exceed printable width, depth, or height.
4. Measure down-facing projected support area, bed-contact area, footprint, height, and whether the center of mass projects inside the contact polygon.
5. Rank candidates using support area, stable contact, height, and footprint penalties.
6. Treat the authored orientation as a strong prior. Suggest a change only when another candidate improves the score by at least `max(0.2, original score * 15%)`.

The report exposes original and selected metrics, the chosen face, candidate count, and the top candidates. Existing Creality 3MF projects keep their authored placement.

Set `mode="preserve"` or CLI `--orientation preserve` when end semantics matter. Examples include externally threaded rods, parts with a required bottom face, and assemblies authored in a functional orientation. The algorithm still reports counterfactual candidates, but keeps the original axis.

Set `mode="long_axis_up"` or CLI `--orientation long_axis_up` when a constant-cross-section profile should stand on its end. This adds a synthetic candidate that rotates the model's longest bounding-box axis to Z; support and contact metrics are still calculated normally.

After numeric scoring, a basic triage decides whether visual confirmation is required. Small/flat/stable and otherwise simple parts skip rendering. Complex, slender, low-contact, high-support, close-score, or orientation-change candidates produce PNG evidence and require a review token before slicing. A reviewed candidate can be forced with `--orientation face_<ID>`.

## Stage 2: Geometry-Driven Settings

The recommendation engine derives normalized factors from:

- model height and footprint;
- height divided by footprint root (slenderness);
- longest-to-shortest extent ratio for horizontally slender parts;
- surface-area-to-volume complexity;
- projected down-facing area;
- measured downward bed-contact ratio;
- profile minimum/maximum layer height, line widths, volumetric flow, material type, and machine speed limits.

Supported goals are `balanced`, `strength`, `surface`, `speed`, and `economy`. The engine changes walls, shells, infill, layer height, speed, support threshold, and interface layers within profile limits.

`tree(auto)` is the default support strategy. Strong down-facing evidence enables supports, weak evidence disables them, and medium evidence preserves the input setting. Top/bottom shell counts are derived from a target shell thickness and current layer height. A user-supplied override file is applied after automatic recommendations, so explicit values have final precedence.

## Thin-Part Warping Protection

For parts no thicker than 4 mm, no taller than 12 mm, and covering at least 600 mm², the engine calculates a separate warping risk from thickness, height, footprint, and measured bed contact. Medium and high risk add larger Brim, reduce initial-layer speeds, and delay full cooling. Temperatures, flow, pressure advance, acceleration, and machine limits are unchanged. See [warping.md](warping.md) for the exact control levels.

## Inspection Output

`inspect --goal <goal> --json` returns:

- `conversion.orientation.original`;
- `conversion.orientation.selected`;
- `conversion.orientation.top_candidates`;
- `visual_review.status`, `.basic_class`, `.reasons`, `.images`, and `.review_token`;
- `recommendation.metrics.warping` and the final warping overrides;
- `recommendation.metrics`;
- `recommendation.overrides`;
- `recommendation.decision_summary`.

The algorithm is a physical-risk heuristic, not a structural simulation. Critical load paths still require engineering review or testing.

