# 晶圆厂布局求解 · 3D 数字孪生平台

将「LP + 启发式布局求解」与「3D 数字孪生」整合为**一站式 Web 平台**：

- **导入订单 → 后端 Python 求解（E1 流量 LP → E3 布局-流量联合启发式）→ 实时进度条 + 日志**；
- **导入布局（或求解结果）→ 程序化生成厂房 3D 场景 → 按槽位拼接设备 GLB → OHT 沿轨道搬运回放**。

运行期**不依赖 Blender**：厂房几何/轨道/端口由 `scene.json` 程序化绘制，设备模型使用预导出的 GLB 资产按槽位坐标拼接。

## 目录结构

```
lp-heuristic+digital-twin/
├── run.py                  # 启动入口（uvicorn backend.main:app，端口 8000）
├── requirements.txt        # Python 依赖
├── backend/
│   ├── main.py             # FastAPI：静态服务 + /api/solve + SSE 进度 + 结果接口
│   └── solver.py           # 后台求解线程（复用 lp-heuristic 的 E1/E3 脚本）
├── solver/
│   ├── scripts/            # E0~E3 求解脚本（来自 lp-heuristic）
│   └── data/               # SMT2020_LVHM 生产数据 + SMAT2022 工作簿
├── static/
│   ├── index.html / style.css / app.js / viewer.js   # 前端
│   ├── vendor/             # three.js（本地化，离线可用）
│   ├── scene.json          # SMAT2022 厂房场景（placements / rails / ports）
│   ├── assets/             # 设备 GLB 资产 + asset_map.json（asset_id → GLB）
│   └── sample/             # 示例布局/流量（首屏演示）
└── runs/                   # 求解结果（每次运行一个子目录）
```

## 运行

```powershell
# 1) 安装依赖（首次）
pip install -r requirements.txt

# 2) 启动
python run.py

# 3) 浏览器打开
# http://127.0.0.1:8000/
```

> 依赖：`fastapi uvicorn python-multipart numpy scipy openpyxl matplotlib`。
> 可选但强烈建议安装 `highspy`（见 requirements.txt 注释）：未安装时 E3 内层 LP 冷求解约 60~115 秒/次，会显著拖慢求解；安装后降到 15~18 秒。

## 使用

- **① 求解**：选择订单文件（`order.txt` 格式，覆盖内置 SMT2020_LVHM 订单），可调 `max_epochs / iter_per_epoch / lp_every / warm-start`，点「开始求解」。右侧进度条与日志实时更新，完成后自动加载 3D 布局与搬运回放。
- **② 导入布局**：选择 `layout.csv` / JSON（求解器输出的布局，含 `equipment_name,new_slot,...`）直接 3D 展示，无需求解。「加载示例布局」一键演示内置结果。
- **3D 回放**：底部「播放/暂停」「倍速」「OHT 数」控制搬运小车沿轨道搬运 FOUP；「复位视角」回到全厂总览。

## 求解产物 → 3D 的数据链路

| 阶段 | 产物 | 用途 |
|---|---|---|
| E1 | `transport_flow.csv` | 设备间搬运流量 → OHT 回放任务 |
| E3 | `layout.csv` | 设备 → 槽位映射 → 3D 设备摆放 |
| scene.json | `placements[].origin_m / yaw_z_deg / asset_id / port_xy_m` | 槽位坐标、朝向、模型、端口 |

坐标约定：厂房平面 `(x, y)`（米）→ three.js `(x, 0, y)`（Y 向上）；设备朝向取槽位 `yaw_z_deg` 绕竖直轴旋转。

## 校准与说明

- **设备朝向**：若模型整体镜像/偏转，改 `static/viewer.js` 顶部的 `YAW_SIGN` / `YAW_OFFSET_DEG` 即可全局修正。
- **OHT 回放**：仅演示「小车沿轨道将 FOUP 搬运到目标端口」，不含调度逻辑；任务来自 `transport_flow.csv` 按流量取前 200 条。
- **性能与 LOD**：全厂共 1068 台设备，机台 GLB 原始高达数亿三角形，直接全量渲染会严重卡顿。前端采用两级 LOD：全厂总览只画**实例化彩色占位盒**（5 个 draw call，秒开）；镜头拉近后按距离把附近机台替换为**合并后的 GLB 精模**（约十几台，实测 13ms/帧）。精模数量/半径/距离阈值在 `static/viewer.js` 顶部的 `DETAIL_*` 常量调整，界面「机台精模」开关可整体关闭精模。
- **固定项**：厂房/设备/轨道按 SMAT2022 LVHM_E 固定，仅订单（求解）与布局（展示）可变。
