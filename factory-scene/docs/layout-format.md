# 晶圆厂 3D 布局接口

渲染入口接收厂区场景、设备资产索引和可选的求解结果，输出可编辑的 Blender 文件。RL、LP 或 MILP 可以导出与求解器无关的设备分配表。

| 要改动的内容 | 提交的数据 |
| --- | --- |
| 设备在现有机位之间的分配 | 保留 `--scene`，将求解输出传给 `--layout` |
| 新厂区的机位数量、坐标、尺寸、轨道 | 将新的 `fab-scene-3d-v1` 文件传给 `--scene`，需要时再传同厂区的 `--layout` |

## 渲染入口

需要 Blender 5.3 和设备模型目录。将 `--assets` 指向资产目录内的 `asset_catalog.json`，保留其与内部 `Blender/` 模型文件的相对路径。以下命令从仓库根目录运行，macOS 可将 `blender` 替换为 `/Applications/Blender.app/Contents/MacOS/Blender`。

```sh
blender --background --disable-autoexec --python-exit-code 1 --python layout3d/render_scene.py -- \
  --scene /path/to/factory.json \
  --assets /path/to/asset_catalog.json \
  --layout /path/to/result.zip \
  --output /path/to/result.blend \
  --render /path/to/result.png \
  --report /path/to/validation.json
```

省略 `--layout` 可渲染输入场景里的初始设备分配。省略 `--render` 可只生成 Blender 工程。对 SMAT2022 原厂区，可用 `--b19-reference` 引入已有的 B19 详细工程。

## 求解器输出

最简 CSV 写入完整的设备分配，每个生产机位与每台生产设备各出现一次。保留原位的设备也需要写入。下面示例将两台设备互换，机位和设备编号以输入场景为准。

```csv
slot_id,equipment
0,M02
1,M01
```

也可以传入工作台结果 JSON（`layout` 数组）、标准布局 CSV（`equipment_name,new_slot`）或带有 `result.json` 或 `layout.csv` 的 ZIP。可选的 `x,y,width,height` 使用毫米，如有提供则与目标机位核对。坐标表也可通过 `x,y` 定位唯一的机位。设备组和模型取自场景设备清单，地面设施、轨道、端口和目标机位几何继续使用场景定义。

在 Python 中，`solver_layout.read_assignment(path, scene["placements"])` 返回以目标槽位编号为键、设备来源记录为值的字典。准备数据和读取分配只需 Python 标准库。

## 建立新场景

以下两台设备场景可保存为 JSON 直接传给 `--scene`。改变设备数量、Bay 和坐标后也沿用该格式。

```json
{
  "schema": "fab-scene-3d-v1",
  "factory": "example-two-tools",
  "distance_unit": "m",
  "placements": [
    {"slot_id": 0, "equipment": "M01", "tool_group": "ETCH", "bay": "N1",
     "asset_id": "dry_etch_icp", "origin_m": [0, 0, 0], "slot_extent_m": [3, 4],
     "yaw_z_deg": 90},
    {"slot_id": 1, "equipment": "M02", "tool_group": "LITHO", "bay": "N1",
     "asset_id": "lithography_stepper", "origin_m": [7, 0, 0], "slot_extent_m": [4, 4]}
  ]
}
```

- `origin_m` 是机位中心在地面上的三维坐标，当前场景采用单层地面，Z 为 0。`slot_extent_m` 是沿厂区 X、Y 轴的矩形全宽。可用 `yaw_z_deg` 指定机位朝向。
- `asset_id` 指向资产索引中的模型。新增工艺组可为设备指定已有的近似模型，或在目录补入相应资产。
- 按需加入 `fixed_equipment`、`rails` 和 `ports`。固定设施采用与生产机台相同的几何字段，省略 `slot_id`。轨道行使用 `name,bay,from_node,to_node,curve,start_m,end_m`，端点为平面米制坐标。端口行使用 `name,rail_id,source_equipment,xy_m`，机位可通过 `port_id` 引用端口，必要时加 `yaw_z_deg` 指定机台朝向。
- 展示模型按目标机位匹配尺寸。弯轨外形、围护及照明是场景展示设计，交接校验应使用实际设备和搬运系统数据。

233 台北区试验厂的实例包 ZIP 可直接转换。组别映射可以是 `{"工艺组名": "asset_id"}`，也可使用项目的 `tool_group_mapping.json`。

```sh
python3 layout3d/prepare_scene.py \
  --factory-bundle /path/to/新工厂实例包.zip \
  --group-map /path/to/tool_group_mapping.json \
  --output /path/to/north-cell.json
```

将生成的 `north-cell.json` 作为 `--scene` 输入。文件散放时，改用 `--instance instance.json`，按需附上 `--rail-ports rail_ports.json` 和 `--plant plant.json`。原厂区可附上解析后含端点与端口位置的 `--html-source` JSON。

## 核对生成结果

`--report` 记录设备、Bay、固定设施、轨道及端口数量，输入文件的 SHA-256，移动设备数和换组机位数，以及拟合后的渲染坐标误差。渲染会检查完整设备分配和机位坐标，不对求解器重新计算成本。Blender 工程含材质与模型，打开后可按 Bay 查找实例，切换剖切总览和俯视相机，或开启端口图层查验轨道站位。

B19 近景交接使用旧版的机台与端口配合关系。覆盖 B19 设备分配后，全厂工程仍可查看该 Bay 的布局，原有的交接动画和专用维护构件会自动隐藏。
