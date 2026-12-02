# Creality Setting Mapping

The CLI accepts all keys present in the input project, installed resolved profiles, the process template, and the Creality process UI schema. Unknown keys are blocked.

## Common Natural-Language Mapping

| User wording | Primary keys |
|---|---|
| 支撑开关 | `enable_support` |
| 普通支撑 / 树状支撑 | `support_type` = `normal(auto)` / `tree(auto)` |
| 支撑角度 | `support_threshold_angle` |
| 支撑接触距离 | `support_top_z_distance`, `support_bottom_z_distance` |
| 填充比例 | `sparse_infill_density` |
| 填充图案 | `sparse_infill_pattern` |
| 墙数 | `wall_loops` |
| 顶/底实心层 | `top_shell_layers`, `bottom_shell_layers` |
| 层高 | `layer_height` |
| 外壁速度 | `outer_wall_speed` |
| 内壁速度 | `inner_wall_speed` |
| 填充速度 | `sparse_infill_speed` |
| 首层速度 | `initial_layer_speed` |
| 首层填充速度 | `initial_layer_infill_speed` |
| 首层线宽 | `initial_layer_line_width` |
| 移动速度 | `travel_speed` |
| 裙边 / Brim | `brim_type`, `brim_width`, `brim_object_gap` |
| 前几层关闭风扇 | `close_fan_the_first_x_layers` |
| 风扇逐层爬升 | `full_fan_speed_layer` |
| 喷嘴温度 | `nozzle_temperature`, `nozzle_temperature_initial_layer` |
| 热床温度 | detected `*_plate_temp` keys |

“Strength” is a combination, not one key. Prefer walls, shells, and a moderate verified infill pattern over blindly setting 100%.

Thin-part warping protection uses first-layer adhesion and fan-ramp settings. It deliberately avoids temperatures, flow, and acceleration unless the user separately confirms those high-risk changes.

## Change File

```json
{
  "schema_version": 1,
  "overrides": {
    "enable_support": "1",
    "support_type": "tree(auto)",
    "support_threshold_angle": "45",
    "sparse_infill_density": "20%",
    "sparse_infill_pattern": "gyroid",
    "wall_loops": "3"
  },
  "assumptions": [
    "The user wants general durability without a rated load."
  ],
  "decision_summary": [
    "Enabled tree supports for isolated down-facing geometry.",
    "Used walls and moderate infill for a balanced strength profile."
  ]
}
```

## Value Rules

- Creality stores most profile values as strings; the CLI converts JSON numbers and booleans to strings.
- If the current value is a per-filament array, a scalar override applies to every element. A replacement array must have the same length.
- Percent strings retain their `%` suffix. A numeric value supplied for an existing percent setting receives the suffix automatically.
- `nil` values are preserved only when intentional. Do not turn `nil` into a guessed machine value.

## High-Risk Settings

The CLI requires an exact confirmation token for changes involving:

- temperatures;
- flow, volumetric speed, and pressure advance;
- Z offset;
- custom start/end/layer-change G-code;
- machine maximum/minimum limits;
- acceleration settings.

Explain the old value, new value, and reason before asking for approval. Never invent or guess the token.

