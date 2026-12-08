# A2 厂区数字孪生大屏

本目录把组员的模块化 Blender 场景导出为 GLB，用于厂区浏览和搬运回放。打开生成的 HTML 后，点击「全屏」进入汇报视图。左侧 Bay 柱图可定位生产区。

**[数字孪生资源下载](RESOURCES.md)** 包含顺序派工和联合派工工作台、完整构建输入、GLB、两套回放数据及实验结果。

## 下载模型

[`models/`](models/) 提供 OHT 小车、直轨、300 mm FOUP、装载口、刻蚀机和 CMP 六组独立模型。每组都有可编辑的 Blender 工程和自带材质的 GLB。使用 [`asset_catalog.json`](models/asset_catalog.json) 查看尺寸、定位锚点和来源，也可把该文件传给渲染脚本的 `--assets`，搭配引用这些模型的场景数据。

需要其他机台、厂务和 B19 离子注入机变体时，可下载组员发布的完整公开模型库。生成五套布局的精模工作台时，按下文使用组员的完整本地工程。 [下载公开模型库 ZIP](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/download/factory-scene-assets-v1/factory-scene-assets-v1-public.zip) · [公开发行与来源记录](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/factory-scene-assets-v1)

## 布局与搬运工作台

工作台内可切换组员已有的五个布局。SMAT2022 提供原始、PPO 和 LP 启发式，北区提供原始和 PPO。每套方案带对应的厂区、设备分配和验证记录。切换菜单的页面都在工作台目录内，把目录整体复制即可离线使用。

在 `factory-scene/` 中运行。全厂回放读取 A2 的 LP 分支 E1 工序数据。PowerShell 中的 `$blender` 和 `$completeLocal` 分别指向 Blender 5.3 程序和组员的完整本地工程目录。

```powershell
git fetch origin lp-heuristic/implementation
$cases = 'smat', 'smat-ppo', 'smat-lp', 'north', 'north-ppo'
foreach ($caseId in $cases) {
    python twin/build_twin.py --blender $blender --complete-local $completeLocal --showcase $caseId --output "build/twin/cases/$caseId"
    if ($LASTEXITCODE -ne 0) { throw "构建失败 $caseId" }
}
pnpm --dir twin install --frozen-lockfile
node twin/pack.mjs --workbench build/twin/workbench ($cases | ForEach-Object { "build/twin/cases/$_" })
```

打开 `build/twin/workbench/A2-布局与搬运工作台.html`。实时 3D 和 Blender 渲染均可用滚轮或视图底部的按钮缩放和复位。Blender 原图放大后可拖动查看。实时视图使用 Three.js 和 WebGL，并取室内镜头周边的原模型灯具做区域补光。Cycles 成图沿用组员的离线渲染。

SMAT2022 的三套布局读取 LVHM_E 工作簿 `Vehicle` 表的 500 台 OHT 和起始轨道位置，使用 A2 E1 的 10 种产品工序及取整后的首工序流量生成 100 个批次。北区两套布局使用该实例的三条工艺路线和取整后的 66 个批次，演示车队设为 24 台。

各布局默认定位到多车同时行驶的时刻。总览显示行驶数与车队总数，灰色车体为待命车辆。点击「多车时刻」可回到该处，点击车标或右侧搬运路段可跟车，批次下拉框可切换所查工序。

「搬运连播」跳过所有 OHT 都没有任务的时间。离线调度在同工艺组内按预计开工时间选机台，计算时考虑搬运到达和已预约加工。OHT 沿当前布局的有向轨道空车接驳、装盒、载货与卸盒。加工机台和车辆独占执行时段，运行任务按轨段与交汇节点预约通过时间，空闲车在上次交付点待命。

构建时可用 `--dispatch joint` 生成联合派工回放，默认的 `--dispatch nearest` 用于顺序派工对照。五套布局的实测结果和复现命令见[机台与 OHT 联合派工](../docs/transport-dispatch.md)。

在全厂原始布局切换到「B19 交接」可查看「放盒」和「取盒」。放盒沿用原动画，取盒由原车体和关节轨迹重新编排。选择带铰链的刻蚀机或 CMP 后可打开「关节预览」，拖动装载仓盖和维护门的原始转轴。滑杆角度供展示使用。

## 生成新布局

在已有厂区换设备分配时，把 CSV、JSON 或 ZIP 求解结果传给同一入口的 `--layout`，例如以下北区命令。构建会根据目标机位拟合模型，并核查设备、端口与轨道。

```powershell
python twin/build_twin.py --blender $blender --complete-local $completeLocal --showcase north --layout path/to/result.zip --output build/twin/cases/custom
node twin/pack.mjs build/twin/cases/custom 自定义布局.html
```

换厂区几何时用 `--scene`、`--assets` 和可选的 `--layout` 构建。把新的输出目录加到 `pack.mjs --workbench` 参数中即可从工作台选择它。[厂区和求解数据格式](../docs/layout-format.md)

## SMAT2022 全厂精模版

用组员提供的完整本地工程构建。入参目录包含 `local/showcase/full/SMAT2022_原始布局.blend` 以及对应场景数据、精模目录和 B19 交接校验记录。在 `factory-scene/` 下运行以下命令。

```text
git fetch origin lp-heuristic/implementation
python twin/build_twin.py --blender /path/to/blender --complete-local /path/to/factory-scene-complete-local --output build/twin/full
pnpm --dir twin install --frozen-lockfile
node twin/pack.mjs build/twin/full A2全厂数字孪生-组员精模.html
```

浏览器中选择 Bay 后，可以切换「走廊」和「夹道」，也可在工位面板直接选 A2 刻蚀区、B3 光刻区等原始镜头。「B19 交接」和时间轴可查看组员制作的 IMP0107 交接动画，支持按关键帧跳转。

GLB 从原始 Blender 文件导出。总览远景默认使用简化网格，放大后可见范围自动显示设备精模。保持全厂构图时，可在「模型图层」勾选「全厂精模」。室内透视沿用原工程相机，灯光和部分程序材质由浏览器实时呈现。输出中的 `factory.blend` 为原工程的副本。

| 设计参考 | 在 A2 大屏中的应用 |
| --- | --- |
| [图扑高炉工业可视化](https://www.hightopo.com/demo/ht-ironworks/) | 深蓝面板衬托中央工业场景 |
| [Azure 3D Scenes Studio](https://learn.microsoft.com/en-us/azure/digital-twins/concepts-3d-scenes-studio#viewer) | 场景标注、分区定位和对象信息联动 |
| [NVIDIA／KION 搬运数字孪生](https://blogs.nvidia.com/blog/mega-omniverse-blueprint/) | 三维物流场景与搬运指标并置 |
| [SemiconFab 访客展示](https://semiconfab.org/twin?mode=visitor) | 晶圆厂全局与设备近景切换 |

## 北区示例版

在 `factory-scene/` 目录执行。使用 Blender 5.3、Python 3.10 以上、Node.js 24 和 pnpm 11。

```text
git fetch origin rl/hosted-workbench
python twin/build_twin.py --blender /path/to/blender --output build/twin/north
pnpm --dir twin install --frozen-lockfile
node twin/pack.mjs build/twin/north 北区试验厂-数字孪生.html
```

默认读取 A2 工作台 `8303d72` 版本的北区 233 台试验厂。`--case starter` 可生成分支自带小场景。可以通过 `--scene` 和 `--assets` 使用组员的场景 JSON 和资产目录，通过 `--layout` 载入设备分配结果，通过 `--b19-reference` 保留适用的 B19 工程。

## 口径

- 北区版使用组员分支的厂务模块、围护、吊顶和轨道。机台外形使用分支公开的两类占位模型。
- 轨道中心线来自 Blender 轨道生成器。多车演示按 120 秒间隔释放各批次，车速为 1.5 m/s，装卸各 8 秒。独立的北区入门示例回放 `part_1 / r_1` 的前四道工序。
- 输出目录含可编辑 Blender 工程、GLB、回放 JSON、构建报告和回读日志。HTML 内置模型及渲染依赖，可直接离线打开。`factory.glb` 和 `twin.json` 可供后续桌面端复用。
