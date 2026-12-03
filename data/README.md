# 工作台数据接口

学校服务器默认工厂为 SMAT2022 LVHM_E，包含 1,068 台生产设备、48 个固定 AMHS、物理槽位、设备端口和有向轨道。工作台也可以在已登记的工厂之间切换。每个工厂读取独立的设备、机位、工艺路线和有向距离。选择工厂后可上传生产输入、按需导入起始布局，再启动训练或推理。[示例文件](../sample_app/周报演示应用/导入示例/) · [工厂数据来源与版本](../rl/data/README.md)

| 用户输入 | 字段和单位 | 如何参与计算 |
| --- | --- | --- |
| 生产场景 XLSX / CSV | Excel 的“产品需求”表，或 CSV 的 `part,route,demand_lots`。需求单位为 lot。Excel 也支持“新增路线”表。 | 选择内置路线或新路线，重算工艺流量、设备负荷、策略输入和 LP。 |
| SMT2020 `order.txt` | UTF-8 / GBK、制表符分隔，使用组员定义的 13 列表头。 | 沿用 E1 聚合规则，各行计划需求为 0.25 × 10,080 × LOTSPERRPT / REPEAT，同一 PART 累加。RUNITS 填 min。PIECES 改变按片和按批计时的工序用时。已知产品由内置 part 表关联路线。同一产品的片数须一致。优先级、交期与具体到达时刻留给生产仿真使用。 |
| 新工艺路线 | `route,step,step_type,stnfam,time_min_per_lot`，step 为路线内唯一正整数。process 对应本厂设备组，delay 记录等待时间。 | 按序号排序，运输 LP 连接相邻加工工序，delay 保留在场景中。新路线的时间直接按该订单 lot 给出。 |
| 起始布局 `layout.csv` 或 JSON | 当前工厂每台设备一行，`equipment_name,x,y` 必填。可附 `tool_group,bay,width,height,original_slot,new_slot`，其中 `new_slot` 为从 0 开始的目标机位。x、y 是所选工厂坐标系下的设备中心。 | 在所选工厂已有机位上校验坐标、唯一占位和 E3 宽高兼容性，再比较输入布局与相同订单下的 PPO 候选。孤立坐标或不完整设备表也能作为“外部结果”单独绘图。 |
| 场景 JSON 或 `fab-job-v1` | `scenario` 包含 `factory_id,scope,horizon_min,effective_time_fraction,demands,new_routes` 及可选的 `initial_layout`。工作台导出或服务的 `GET /api/input-schema` 提供准确格式。 | 可调整计划期、有效产能系数、每批片数和起始机位。超产能、未知设备组、重复设备或缺失物理机位会返回对应输入错误。 |

订单文件表头如下，列之间为制表符。原始示例来自组员使用的 SMT2020 LVHM 数据。[下载示例](../sample_app/周报演示应用/导入示例/05_订单.txt) · [启发式桌面应用的输入与输出定义](https://github.com/wangjiah23/a2-fab-layout-scheduling/blob/03458d947e71ce017aa4fc548573b7cbe2a6aad8/lp-heuristic/app/docs_text.py)

```text
LOT	PART	PRIOR	PIECES	START	RDIST	REPEAT	RUNITS	RPT#	LOTSPERRPT	DUE	ORDER	HOTLOT
```

完整请求发送到 `POST /api/jobs`，返回任务编号。通过 `GET /api/jobs/{id}` 查询进度，完成后下载同一路径下的 `result.json` 或 `simulation-input.zip`。下面的请求沿用工艺路线 `r_1`，将计划需求设为 6 lot。

```json
{"schema":"fab-job-v1","method":"rl","scenario":{"factory_id":"SMAT2022-LVHM_E","scope":"full","horizon_min":10080,"effective_time_fraction":0.85,"demands":[{"part":"part_1","route":"r_1","demand_lots":6}],"new_routes":[]}}
```

训练使用同一份场景发送到 `POST /api/training`，请求可加整数 `cycles`。通过 `GET /api/training/{id}` 查看训练状态，`request.json` 恢复提交时的场景，`metrics.json` 获取逐轮采样指标。训练记录的 `mean_return` 是相对该场景输入布局的平均 LP 降幅比例，乘以 100 后为百分比。训练完成并生成检查点后，向 `POST /api/jobs` 提交推理场景时可加 `training_job_id` 指定这份权重。结果里的 `replay.checkpoint_sha256` 标识实际用于回放的权重。用其他订单推理时会重新计算新订单的成本，结果记录训练场景和推理场景是否一致。

## 结果和仿真边界

`fab-result-v1` 的 `scenario` 保存实际需求、路线和起始布局。`candidates` 逐项记录权重摘要、轮次、生成方式、种子、成本与 LP 证书。`selected_for_replay` 标记被选中回放的 PPO 候选。`selection` 指示最终采用输入还是策略。`metrics.reference_cost`、`policy_cost`、`optimized_cost` 依次是同一订单下的输入成本、最佳候选成本和推荐成本。只有候选可行成本低于输入布局经认证的成本下界才替换输入。

`layout` 是推荐实施机号表。对同设备组、同尺寸的设备，优先保留输入中已在合适机位的机号。`metrics.moved` 统计实施方案需要搬迁的机号数。`policy_moved` 统计原始候选中移动的机号数，`changed_group_slots` 统计候选相对输入的换组机位数。`replay.slots` 保存原策略每步选择的机位编号，`automatic_steps` 是从 0 开始的规则放置步号。若推荐机号与原始候选不同，`policy_layout` 单独保存该候选以便复现。动作 SHA-256 基于按执行顺序连续存储的小端 int32 槽位编号。LP 上下界衡量给定布局的运输分配精度。

仿真输入 ZIP 含 `layout.csv`、`transport_flow.csv`、`device_utilization.csv`、`from_to_bay.csv`、`summary.json` 和完整结果 JSON。新增的 `process_operations.csv` 给出各产品依次经过的加工组和每 lot 所需分钟数。`product_paths.csv` 给出每份已分配批量及其完整设备编号序列。批量可为小数，代表计划期内的稳态流量。求解器按产品核对需求，按机台核对工时，再按逐弧流量和有向端口距离复核推荐成本。逐车行驶、排队、拥堵、交期和周期时间需要离散事件仿真器、车辆参数和调度规则。

如果改变设备数量、机位、端口或轨道，先编制独立的工厂实例。服务启动时通过 `--factories` 登记工厂包。包内的 `factory.json` 提供厂区编号、展示名、默认 `scene` 与 `routes`，`instance/` 存放求解元数据、槽位阵列、工艺数组和地图数据。厂区内有向距离须从该厂的物理网络计算。检查点随厂区实例指纹验证，提交其他厂区的权重会收到错误。已登记厂区的 `factory_id` 可以直接出现在导入用的场景 JSON 中。[工厂包与服务参数](../rl/README.md)

工作台由 HTML / CSS 和原生 JavaScript 实现，通过 HTML5 Canvas 2D 按真实设备中心、宽高和轨道坐标绘图。新 PPO 回放逐步绘制实际动作；历史第 95 轮展示使用归档抽帧。组员的 LP 桌面应用使用 Tkinter 和 Matplotlib。[工作台绘图实现](../sample_app/周报演示应用/源码/map.js) · [组员桌面绘图实现](https://github.com/wangjiah23/a2-fab-layout-scheduling/blob/03458d947e71ce017aa4fc548573b7cbe2a6aad8/lp-heuristic/app/visualization.py)
