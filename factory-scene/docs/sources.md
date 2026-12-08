# 来源与许可

## 本地资源

| 资源 | 证据与用途 |
| --- | --- |
| SMAT2022 LVHM E | 原工作簿、实例和转换后的轨道及端口坐标在 local/source-data/smat2022/。来源为 [SMAT2022 数据项目](https://github.com/kwoo-lee/SMAT2022)；源文件摘要见 [checksums.json](../local/source-data/checksums.json)。 |
| 北区 233 台 | 课程项目独立合成实例包、轨网和端口。求解文件沿用实际工作台推理结果。 |
| 工艺设备与厂务照片 | [实拍索引](../local/references/curated.json)保存图片地址、发布方、角度、尺寸证据和摘要。设备照片表示所选参考型号；工作簿给出工艺组而未提供逐台厂牌型号。 |
| 外部 3D 原件 | local/assets/upstream/ 保留外部模型及上游来源。包括 Build the Simulation 教学资产、HIWIN STEP 等。各文件按原提供方的具体条款处理。 |
| SimReady 样例 | Yamato 防火柜样例附 [原始来源记录](../local/assets/upstream/SimReady-Yamato/SOURCE.json)，记载该版本的署名与品牌限制；仅用于研究对照。检索参考 [NVIDIA SimReady Central](https://docs.omniverse.nvidia.com/simready/latest/simready-central.html)。 |
| 精模与场景 | 合并后的 Blender 工程可能含外部模型几何。资产索引提供模型来源、参考照片、安装包络及锚点。 |

项目中的厂务围护、部分装载和弯轨外形为演示估绘。带有机械交接的 B19 演示采用独立验证记录。资料中的尺寸、计算和终局布局复核以各自来源为准。

Git 忽略本地数据和二进制库。准备公开发行时，由项目组确认代码许可，逐项查验需要随发行提供的模型、照片、数据和贴图的再分发与署名条款。来源清单记录证据，供做该决定时使用。

## GitHub 资产包

[公开发行](https://github.com/wangjiah23/a2-fab-layout-scheduling/releases/tag/factory-scene-assets-v1)包含项目建模文件及已核对 CC0 的 tevy 风淋。目录中的来源链接、作者信息和模型锚点随包提供。[tevy 资产许可](https://tevy.dev/models/cleanroom-airlock)

完整厂房工作区还含厂商手册、照片、授权待核实的第三方原始模型及其衍生文件。以 Factory Mutual 的 stocker_fm.pdf 为例，原件注明复制或传播须取得书面许可。
