# A2 北区试验厂数字孪生大屏

本目录把组员的模块化 Blender 场景导出为 GLB，用于厂区浏览和搬运回放。打开生成的 HTML 后，点击「全屏」进入汇报视图。左侧 Bay 柱图可定位生产区，右侧搬运图可跳转到对应路段并跟车。底部时间轴的高亮区间对应三次搬运。

| 设计参考 | 在 A2 大屏中的应用 |
| --- | --- |
| [图扑高炉工业可视化](https://www.hightopo.com/demo/ht-ironworks/) | 深蓝面板衬托中央工业场景 |
| [Azure 3D Scenes Studio](https://learn.microsoft.com/en-us/azure/digital-twins/concepts-3d-scenes-studio#viewer) | 场景标注、分区定位和对象信息联动 |
| [NVIDIA／KION 搬运数字孪生](https://blogs.nvidia.com/blog/mega-omniverse-blueprint/) | 三维物流场景与搬运指标并置 |
| [SemiconFab 访客展示](https://semiconfab.org/twin?mode=visitor) | 晶圆厂全局与设备近景切换 |

## 本地构建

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
- 轨道中心线来自 Blender 轨道生成器。回放选取北区 `part_1 / r_1` 的前四道加工工序与相连工位。单车恒速 1.5 m/s，装卸各 8 秒，载具和吊具动作按示意建模。
- 输出目录含可编辑 Blender 工程、GLB、回放 JSON、构建报告和回读日志。HTML 内置模型及渲染依赖，可直接离线打开。`factory.glb` 和 `twin.json` 可供后续桌面端复用。
