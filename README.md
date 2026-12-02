# Creality Print Automation

模型感知的 Creality Print 3MF、STL、OBJ 与 STEP 参数规划及切片 Skill。它读取模型几何和现有机器配置，根据用户目标选择支撑、填充、墙数、速度与层高，再调用 Creality Print 完成真实切片并验证结果。

> 当前版本为 `v0.9.0` alpha。已验证环境：Windows、Creality Print 7.2.2.5483、Creality K2 Pro 0.4 mm、Hyper PLA、单盘 Creality 3MF、STL/OBJ/普通 3MF 转换、STEP B-Rep 三角化、候选贴床面搜索、长轴竖放、按需视觉复核、薄件翘边保护、PrintGuard AIoT 比赛原型，以及完整的无界面兼容探针。

## 功能

- 分析模型世界坐标、成型范围、体积、表面积、等效截面、长径比、复杂度和朝下表面比例。
- 对原始 3MF/STL/OBJ/STEP 搜索多个候选贴床面，比较支撑投影、接触面积、重心稳定性、高度和占地。
- 用户原始方向作为强先验，只有几何显著改善时才建议翻转。
- 基础预判会跳过小而扁、方向稳定零件的图像审核；复杂、细长、接触不稳或候选接近时才生成 PNG 并强制确认。
- 可用 `--orientation auto`、`--orientation preserve` 或视觉确认后的 `--orientation face_<ID>`。
- `balanced`、`strength`、`surface`、`speed`、`economy` 五种目标根据几何、层高、壳厚、材料体积流量和机器限制动态计算参数。
- 薄而大的零件会单独评估翘边风险，自动加强 Brim、降低首层速度并延迟风扇全速；不修改温度、流量和加速度。
- 普通用途默认采用 `tree(auto)` 树状支撑；支撑使用高、中、低三态证据，证据不足时保留输入设置。
- 自动识别 3MF 中保存的机器、工艺和材料配置。
- 自动枚举、选择并报告多个 Creality Print 7.x 安装，未指定时选最高兼容版本。
- 不根据 AppData 目录名猜测版本；基础版本、构建号、配置 header 会交叉校验。
- `verified` 版本直接走已回归路径；`experimental` 版本首次使用前自动执行隔离探针并缓存结果。
- 探针覆盖活动档案、设置字段、3MF 元数据回读、CLI 切片和 G-code 回读；关键检查失败时阻止正式切片。
- 裸模型生成的 3MF 跟随当前选中版本，已有 Creality 3MF 保留原工程版本元数据。
- 接受 Creality 3MF 工程、普通 3MF 网格、二进制/ASCII STL、三角面 OBJ 和 STEP AP203/AP214 实体。
- 对 STL/OBJ 自动使用 Creality Print 当前启用的机器、工艺和材料，并封装成可编辑 3MF。
- 自动将原始网格居中、落到热床，并在必要时旋转 90° 以适配成型范围。
- 允许修改 Creality 配置模型中存在的全部已知参数，同时阻断未知键。
- 根据模型和用户意图规划支撑、填充、墙数、速度与层高。
- 高风险温度、流量、Z Offset、机器限制和自定义 G-code 需要精确确认令牌。
- 非破坏性复制原 3MF，只替换 `Metadata/project_settings.config`。
- 同步更新 Creality Print 的界面差异表，打开工程时会显示星号修改标记和项目内参数。
- 调用选中的 Creality Print 7.x 完成真实切片并检查生成的 G-code。
- 支持 `v001`、`v002` 等连续调整，始终从原始工程重新构建。
- 输出 3MF、G-code、变更记录、判断理由、校验报告和 SHA-256。

## 安装

要求：

- Windows 10/11 x64
- Creality Print 7.x；`7.2.2` 为当前 `verified` 基线
- Python 3.11+

克隆仓库后可以直接通过启动脚本运行：

```powershell
python scripts\crprint_auto.py --version
```

也可以安装为命令：

```powershell
python -m pip install .
crprint-auto --version
```

STEP/STP 需要额外安装 OpenCascade：

```powershell
python -m pip install -e ".[step]"
```

作为 Codex Skill 使用时，将整个目录放到：

```text
%USERPROFILE%\.codex\skills\creality-print-automation
```

## 使用流程

先查看本机安装和兼容状态：

```powershell
python scripts\crprint_auto.py instances --json
```

需要完整检查某个版本时运行：

```powershell
python scripts\crprint_auto.py doctor --creality-version 7.1 --refresh --json
```

先检查文件并查看对应目标的推荐：

```powershell
python scripts\crprint_auto.py inspect "C:\models\part.stl" --goal strength --json
```

如果 `visual_review.status` 为 `required`，查看返回的 `orientation_candidates.png` 和 `selected_views.png`，再决定保持原方向、采用数值候选或指定 `face_<ID>`。`small_flat` 和 `simple` 模型不会生成图片。

```powershell
python scripts\crprint_auto.py apply "C:\models\part.stl" `
  --goal balanced `
  --orientation preserve `
  --visual-review-token "<inspect 返回的令牌>" `
  --visual-note "原底面为装配面，替代方向会使螺纹端贴床" `
  --json
```

Skill/Agent 根据检查结果编写参数变更。示例见 [examples/balanced-strong.json](examples/balanced-strong.json)。

```json
{
  "schema_version": 1,
  "overrides": {
    "enable_support": "1",
    "support_type": "tree(auto)",
    "support_threshold_angle": "45",
    "sparse_infill_density": "20%",
    "sparse_infill_pattern": "gyroid",
    "wall_loops": "3",
    "outer_wall_speed": "100"
  },
  "assumptions": [
    "The user wants general durability without a rated load."
  ],
  "decision_summary": [
    "Enabled tree supports for isolated down-facing geometry.",
    "Balanced shell strength and moderate infill."
  ]
}
```

当视觉预判为 `skipped` 时，可直接采用自动推荐并切片：

```powershell
python scripts\crprint_auto.py apply "C:\models\part.stl" `
  --goal strength `
  --out-dir ".\outputs\part-job" `
  --json
```

若预判为 `required`，上述命令必须补上已核验的 `--visual-review-token` 和 `--visual-note`。

如果有明确参数要求，再提供可选 `--changes .\changes.json`，显式参数会覆盖自动推荐。

多版本共存时可以显式选择安装；未指定时自动选择最高兼容的 7.x：

```powershell
python scripts\crprint_auto.py apply "C:\models\part.stl" `
  --creality-version 7.1 `
  --json
```

`--exe` 和 `--creality-version` 同时出现时必须相互匹配。也可以用 `--data-dir` 指定包含 `Creality.conf` 的数据版本目录。

状态定义、版本证据和升级验证流程见 [多版本兼容说明](references/compatibility.md)。

继续调整：

```powershell
python scripts\crprint_auto.py revise ".\outputs\part-job\job.json" `
  --changes ".\revision.json" `
  --json
```

重新验证最后一次交付：

```powershell
python scripts\crprint_auto.py validate ".\outputs\part-job\job.json" --json
```

## 输出结构

```text
part-job/
├── job.json
├── visual/
│   ├── orientation_candidates.png
│   └── selected_views.png
├── v001/
│   ├── part_v001.3mf
│   ├── part_v001.gcode
│   ├── changes.json
│   ├── resolved_settings.json
│   ├── validation_report.json
│   └── checksums.json
└── v002/
    └── ...
```

`job.json` 和公开结果中的 `version_binding` 记录最终选中的可执行文件、完整版本、数据目录和兼容状态；`visual_review` 保存基础分类、图片哈希、复核令牌和方向判断；`probe` 保存实验版本的探针证据。

## 判断原则

- 用户明确目标优先，其次遵守机器和材料限制。
- 支撑由实际悬空面积、高度、复杂性和表面要求决定。
- 强度优先增加墙数和实心层，再选择合理填充，不默认追求 100%。
- 表面质量优先降低外壁速度；提高速度时优先调整内部结构。
- 任何建议都必须经过真实切片和 G-code 回读。

方向和参数算法见 [自适应引擎](references/adaptive-engine.md)，按需图像复核见 [视觉复核](references/visual-review.md)，薄件翘边保护见 [翘边控制](references/warping.md)，完整规则见 [Skill 入口](SKILL.md)。

## 安全与边界

- 不覆盖源文件，不修改 Creality Print 的全局机器档案。
- 不绕过硬校验，不接受未知参数键。
- 不直接把任务发送到打印机或云端。
- `pass` 表示参数合法、位于成型范围且 G-code 通过技术核验，不代表实物强度或打印一定成功。
- 当前支持 Creality Print 7.x 的单盘 Creality 3MF、普通 3MF、二进制/ASCII STL、三角面 OBJ 和 STEP/STP；其中 7.2.2 为已验证基线，其他 7.x 版本通过探针后以实验模式使用。
- Creality `.cxprj`、多个盘、MCP、GUI 自动化和直接打印属于后续版本。
- 已有 G-code 只能作为输出，不能从工具路径反向恢复支撑、填充等可编辑参数。

## 测试

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```

真实 Creality Print 集成测试需要本机安装软件和一个单盘 3MF：

```powershell
$env:CREALITY_PRINT_TEST_3MF = "C:\models\part.3mf"
python -m pytest -m integration
```

完整兼容探针：

```powershell
python scripts\crprint_auto.py doctor --creality-version 7.2.2 --refresh --json
```

## AIoT 比赛演示

独立前端原型位于 `demo/printguard-aiot/index.html`。它同屏展示四台打印机的打印室数字孪生、三路全室摄像头融合、目标设备精检和执行闭环；主场景支持 2.5D、正视、俯视切换，并演示拉丝、过热和断料等物理故障，不连接或控制真实打印机。

```powershell
python -m pip install -e ".[demo]"
python -m playwright install chromium
python demo\printguard-aiot\capture_demo.py
```

脚本会验证交互与响应式布局，并生成 GIF 和截图。

## 许可

[MIT](LICENSE)。本项目为独立的社区工具，与 Creality 官方无隶属关系。

