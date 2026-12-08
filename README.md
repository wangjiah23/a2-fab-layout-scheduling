# A2 组｜数据驱动的半导体制造系统布局与物料搬运调度优化

本仓库用于 A2 组课程设计，汇总半导体工厂设备布局与物料搬运调度的模型、代码和实验。项目包括线性规划（LP）＋启发式与强化学习（RL）两条技术路线。

## 数字孪生当前进度

**2026-12-08 发布 v1 离线工作台。** 下载工作台 ZIP 并整体解压，用 Chrome 或 Edge 打开 `A2-布局与搬运工作台.html`。 [发行与下载](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/a2-digital-twin-v1) · [模型与数据索引](https://github.com/wangjiah23/a2-fab-layout-scheduling/blob/a2-digital-twin-v1/factory-scene/twin/RESOURCES.md) · [数字孪生源码](https://github.com/wangjiah23/a2-fab-layout-scheduling/tree/demo/modular-bays-digital-twin/factory-scene)

- **模型与布局**已接入组员的模块化 Blender 厂房，支持 SMAT2022 原始、PPO、LP 启发式及北区原始、PPO 共五套布局。实时 3D 可从全厂总览切到走廊和机台近景。
- **全厂搬运**已实现跨区批次回放、多台 OHT 并行和跟车查看。B19 支持晶圆盒（FOUP）取放，刻蚀机和 CMP 支持关节预览。
- **调度对照**已实现顺序派工和机台与 OHT 联合派工。固定布局和订单后，联合派工使五套算例的累计派车等待比顺序派工减少 5.8%～13.1%。 [方法与实验结果](https://github.com/wangjiah23/a2-fab-layout-scheduling/blob/a2-digital-twin-v1/factory-scene/docs/transport-dispatch.md)
- **桌面端**计划在现有工作台基础上封装，继续复用 GLB 场景和调度回放数据。

### 效果展示

SMAT2022 原始布局的联合派工回放。截图时有 13 台 OHT 同时行驶，车队共 500 台。

![SMAT2022 全厂实时 3D 总览，显示 OHT 位置与回放时间轴](docs/media/digital-twin/smat2022-fleet-overview.png)

| A2 生产走廊实时 3D | B19 放盒动画（组员 Blender 渲染） |
| --- | --- |
| <img src="docs/media/digital-twin/a2-aisle-realtime.png" width="380" alt="A2 走廊内的机台、顶部轨道和厂务模型"> | <img src="docs/media/digital-twin/b19-foup-dropoff.gif" width="380" alt="B19 的 OHT 将晶圆盒降至装载口并驶离"> |

## 项目结构

| 目录 | 内容 |
| --- | --- |
| [`lp-heuristic/`](lp-heuristic/) | LP 模型、启发式算法、配置与运行入口 |
| [`rl/`](rl/) | 强化学习环境、策略、训练与评估代码 |
| [`data/`](data/) | 两个模块共用的数据说明与可公开的小型算例 |
| [`docs/`](docs/) | 问题定义、实验对比与项目文档 |

## 组员提交

获得仓库写权限后，从 `main` 创建分支。以 LP＋启发式模块为例，先克隆仓库，然后将文件放进 `lp-heuristic/`。

```bash
git clone https://github.com/wangjiah23/a2-fab-layout-scheduling.git
cd a2-fab-layout-scheduling
git switch -c lp-heuristic/implementation
# 将代码、依赖和运行说明放入 lp-heuristic/ 后提交。
git add lp-heuristic/
git commit -m "Add LP and heuristic implementation"
git push -u origin HEAD
```

RL 模块同样从 `main` 建立分支，例如 `rl/environment`，提交 `rl/` 目录下的文件。推送后向 `main` 发起 Pull Request，在描述中写明更新内容、运行命令和验证结果。
