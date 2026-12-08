# Factory Scene

根据厂房数据和设备分配表，在 Blender 中生成可编辑的工业场景。示范包括 SMAT2022 的 40 个生产 Bay 和 233 台北区的 7 个 Bay。厂务架构随几何和工艺用途生成，B19 另保留精建的交接演示。

**[数字孪生资源下载](twin/RESOURCES.md)** 提供五套布局的离线工作台、可编辑工程、调度数据和构建包。

[查看制作过程](制作过程.html) · [打开全厂布局对照](local/showcase/full/全厂布局预览.html) · [查看逐 Bay 净空](local/showcase/full/厂务模块与净空.html) · [查看实拍参考](local/references/index.html)

## 目录

| 目录 | 内容 |
| --- | --- |
| layout3d/ | 厂区数据转换、设备分配解析、轨道和 Blender 场景生成 |
| examples/starter/ | 独立的小型厂区、换位表和程序生成的原创建模占位件 |
| scripts/ | 重建现有演示与回读 Blender 校验 |
| docs/ | 布局约定和资源来源 |
| skills/ | 可用于其他厂房和工业大场景的建模工作流 |
| local/ | 本地精模、白模及初版模型、上游原件、参考照片、数据和展示文件 |

## 运行最小示例

从项目目录运行。使用 Blender 5.3 验证。macOS 可将 blender 替换为 /Applications/Blender.app/Contents/MacOS/Blender。

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  --python examples/starter/make_assets.py -- build/starter-assets

blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  --python layout3d/render_scene.py -- \
  --scene examples/starter/scene.json \
  --assets build/starter-assets/asset_catalog.json \
  --layout examples/starter/layout.csv \
  --output build/starter.blend --render build/starter.png --report build/starter.json
```

换原厂的设备分配时，用 --layout 指定结果。更换厂区时，用 --scene 指定新的几何和设备数据。工作台 JSON、CSV、ZIP 以及简洁的槽位分配 CSV 均可接入。[输入格式与扩展方式](docs/layout-format.md) · [厂务模块与净空口径](docs/bay-fit-out.md)

## 下载 3D 模型

[GitHub 资产包](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/factory-scene-assets-v1)包含 32 对精模、14 对初版模型、B19 离子注入机变体和 tevy CC0 风淋 GLB。解压到单独目录。结合自己的场景数据渲染时，将 --assets 指向包内的 assets/finished/asset_catalog.json。发行页同时提供 SHA-256 校验文件。

## 本地示范

```sh
python3 scripts/rebuild_showcase.py north-ppo --render
```

还可选 smat、smat-ppo、smat-lp、north。SMAT 三例用原厂几何和 B19 近景，北区两例用独立实例。现成的工程、渲染和逐项报告位于 [演示目录](local/showcase/)。

- [精模资产索引](local/assets/finished/asset_catalog.json)收录 33 对 Blender／GLB。
- [白模及初版索引](local/assets/whitebox/asset_catalog.json)收录 27 对初期模型。部分初期模型沿用了供应方材质，按构建阶段归入初版。
- [实拍索引](local/references/curated.json)记录 62 张已核照片。[补充照片文件索引](local/references/files.json)一并记录其余保存的照片。
- [构建技能](skills/factory-scene-modeling/SKILL.md)包含 Blender／MCP、规范和实拍研究、资产检索、精模打磨及布局验证。

本地素材和生成文件分别由 Git 忽略。最小示例自行生成模型，适合在仅有代码的检出中复现。发布前由项目组指定代码许可，并逐项确认拟分发来源。 [来源与许可记录](docs/sources.md)
