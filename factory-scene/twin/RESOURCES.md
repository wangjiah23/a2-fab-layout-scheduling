# A2 数字孪生资源下载

| 用途 | 下载 | 内容 |
| --- | --- | --- |
| 直接运行 | [联合派工工作台](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/a2-workbench-joint-v1.zip) | 五套布局、3D 总览、多车回放与 B19 交接 |
| 对照运行 | [顺序派工工作台](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/a2-workbench-nearest-v1.zip) | 同一套布局与订单的顺序派工回放 |
| 编辑模型与重新构建 | [完整构建包](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/a2-twin-build-v1.zip) | 构建代码、五份厂区 Blender 工程、B19 原场景、模块资产库、场景数据、布局结果、渲染、校验记录和构建说明 |
| 复用三维场景与时间轴 | [GLB 和回放数据](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/a2-twin-runtime-v1.zip) | 五份 `factory.glb`，对应的两套回放 JSON、源场景和验证报告 |
| 查阅调度方法 | [算法设计与对照实验](../docs/transport-dispatch.md) · [对照结果 CSV](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/a2-dispatch-comparison-v1.csv) | 派工规则、资源约束、五套布局的等待、完工与里程指标 |
| 按模型查找 | [独立模型](models/) · [组员公开模型库](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/factory-scene-assets-v1) | OHT、FOUP、刻蚀机、CMP 等 Blender／GLB 资产，及尺寸和定位锚点 |
| 核对下载 | [发行页](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/a2-digital-twin-v1) · [SHA-256](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/a2-digital-twin-v1/SHA256SUMS.txt) | 发行文件与校验摘要 |

## 直接打开工作台

将任一工作台 ZIP 整体解压，再用 Chrome 或 Edge 打开 `A2-布局与搬运工作台.html`。五个布局页面共用同一文件夹。右上角可切换原始、PPO 和 LP 启发布局，以及两个北区布局。两种调度策略各有一个下载包。

## 修改与构建

完整构建包内有 `factory-scene/` 源码及其 `local/` 输入目录。运行 `factory-scene/twin/build_twin.py` 可重算 Blender 导出与调度数据，`factory-scene/twin/pack.mjs` 生成离线 HTML。复算两种派工策略可运行 `factory-scene/twin/compare_dispatch.py`。[构建命令](README.md#布局与搬运工作台)

运行数据包内按布局分目录，`twin.json` 为顺序派工，`twin-joint.json` 为联合派工。两套数据使用同一份 GLB。Blender 中可通过「追加」复用构建包中的独立模块和原场景。

## 数据与参考出处

SMAT2022 的 E1 工序流量和原工作簿可在 A2 的 LP 分支查阅，PPO 工作台和北区算例在 RL 分支。厂商手册、参考照片和 CAD 按原出处访问。 [LP 与 E1 实验](https://github.com/wangjiah23/a2-fab-layout-scheduling/tree/lp-heuristic/implementation) · [RL 工作台](https://github.com/wangjiah23/a2-fab-layout-scheduling/tree/rl/hosted-workbench) · [参考来源索引](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/factory-scene-assets-v1/factory-scene-reference-sources.csv)
