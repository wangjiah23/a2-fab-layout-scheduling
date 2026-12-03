# 全厂原槽位布局优化 · PPO

从空布局开始，按固定顺序将 1,068 台设备放入同尺寸的原始槽位。48 个 AMHS 设施固定。策略在 907 个决策时点给合法槽位打分，其余 161 次放置由同组规则确定。中间奖励为零，终局由完整运输 LP 计算降幅 `1 − 当前布局费用 / 原厂布局费用`。原厂费用约为 5,803,123,608.50。[建模与实验口径](docs/model.md)

## 安装

以下命令均在仓库的 `rl/` 目录执行。全厂实例、工艺路线数组和 LP 初值已随仓库提供。需要 uv 和支持 C++17 的 `c++` 编译器，路径定价内核在首次运行时编译。[数据来源与文件说明](data/README.md)

| 环境 | 安装命令 |
| --- | --- |
| Apple Silicon，CPU | `uv sync --locked --python 3.14` |
| Linux x86_64，CUDA 12.1，Python 3.10 或 3.11 | `uv sync --locked --python 3.10 --extra cuda` |

GPU 定价使用 CuPy 的 NVRTC 内核，运行环境需要可用的 NVIDIA 驱动和 CUDA 12.x 运行库。

## 在工作台上运行

打开工作台网址，导入生产场景或订单，按需导入起始布局，再点击“开始求解”。学校汇报版生成三份全厂 PPO 候选，分别采用第 300 轮确定性推理、第 300 轮固定种子 42 采样和第 120 轮确定性推理。服务按本次订单评估输入和候选。同设备组、同尺寸的等价摆放复用 LP。只有候选可行成本低于输入布局的 LP 下界时才替换输入。网页显示每份候选的独立成本、推荐布局、真实动作回放和静态物流分配。[输入、输出与支持范围](../data/README.md) · [三分钟汇报与实测案例](../sample_app/周报演示应用/周报演示与导入说明.md)

在同一工作台导入场景后，打开“在线训练”，选择轮数并点击“开始训练”。工作台保存当次输入，展示训练轮次与采样曲线。训练完成后点“用此权重推理”，服务使用该任务生成的权重和当前选中的生产场景评估布局。需要复评相同订单时，从训练任务恢复原场景后再点推理。工作台显示权重来源、训练轮次及完整放置动作。

训练使用所选工厂的物理机位。每个场景重新生成路线、工艺图和机时约束，并用该场景的输入布局 LP 成本作为奖励分母。输入可以更换需求、产品配比、已知设备组上的工序路线，以及 E3 兼容的起始摆放。训练要求输入布局有正的运输成本。[场景与训练接口](../data/README.md)

### 服务端启动

一次性由维护者在 Linux 服务器准备上述 RL 环境和本厂已验证的 E3 检查点，将任务目录放在该账号可写的持久磁盘上。在 `rl/console/` 执行以下命令。使用已有计算环境时可加 `--python /path/to/rl/.venv/bin/python`。

```bash
uv run --locked --python 3.11 python app.py \
  --checkpoint /path/to/validated-policy.pt --state /path/to/workbench/jobs
```

复现学校汇报配置时，将主权重指向第 300 轮，并追加 `--sample-seed 42 --fallback-checkpoint /path/to/e3-ppo-cycle120.pt`。单独指定主权重执行一次确定性推理。固定种子使用当前计算设备的 PyTorch 随机流。跨机器核对时，先对照权重 SHA-256、设备与动作摘要。归档包含当次回放的完整 1,068 步，展示时可直接重放。

服务监听服务器的回环地址 `127.0.0.1:7860`。发布时将浏览器访问的一个 HTTPS 域名反向代理到该服务。如果 HTTPS 网关和后端部署在同一台机器，可在 Caddy 中配置如下。

```caddyfile
{$A2_WORKBENCH_HOST} {
    reverse_proxy 127.0.0.1:7860
}
```

用已分配且可签发证书的域名设置 `A2_WORKBENCH_HOST`。如果由学校网关提供 HTTPS，则网关将同一个站点下的首页和 API 转发到工作台的已授权内网入口。网页请求使用同源路径，浏览器和下载客户端均只需站点网址。

### 登记另一座工厂

通过服务端参数 `--factories /path/to/factories` 加载额外工厂。每个子目录内的 `factory.json` 含 `factory_id`、`title`、默认 `scene`、内置 `routes` 与可选 `aliases`。`instance/` 内的 `instance.json`、`arrays.npz`、`operations.npz` 和 `plant.json` 分别给出工厂元数据、物理与模型数组、工序、地图。新增厂区的几何、机位和端口距离由该厂的实例定义。权重保存在工厂目录根部的 `policy.pt`。训练完成后也可直接使用本次训练的权重。厂区检查点通过物理实例指纹校验。

服务一次执行一个计算任务，排队上限八个。服务自动选择低负载、空闲显存充足的 GPU。训练和推理各有独立进程，退出后释放资源。浏览器关闭后任务继续，带任务编号的网址可以恢复当前场景和进度。训练服务重启时使用已落盘的检查点自动恢复。用户停止训练后可以查看已有曲线和另起训练。线上默认每轮采样 16 份完整布局，可通过服务端 `--training-rollouts` 调整。旧版 SSH / Gradio 管理工具位于 [rl/gradio 分支](https://github.com/wangjiah23/a2-fab-layout-scheduling/tree/rl/gradio)。

从仓库根目录下载或取得结果 ZIP 后，可在 `rl/` 目录运行 `uv run --locked python scripts/verify_workbench.py /path/to/result.zip`。验证器按工厂端口距离复算运输成本，核对完整轨迹、可行机位、设备清单以及产品批量。检查北区试验厂时追加 `--factory data/factories/north-cell/instance`。[北区试验厂的数据与拓扑](data/factories/north-cell/数据与拓扑.md)

## 从空布局运行一轮

以下 CPU 命令在完整工厂上采样两个布局，分别求解终局 LP，再执行一轮 PPO 更新。

```bash
uv run --locked python -m smat_rl.train --run runs/cpu-check \
  --device cpu --lp-backend path-cpu --cycles 1 --envs-per-rank 2 \
  --lp-workers 2 --decision-samples 16 --gradient-batch 4 --eval-every 0 --completion-prior
```

## 四卡训练与评估

```bash
bash scripts/train_4gpu.sh runs/e3-routing
bash scripts/train_4gpu.sh runs/e3-local --actor-features local
```

默认种子为 42。每组运行 120 轮，每轮每卡采 64 个完整布局，全局 256 个 LP 标签、16 次 Adam 更新。对照组沿用相同 critic、组合数先验及训练预算。恢复训练时重复原训练命令并追加 `--resume`。每个 rank 从自己的 `last_rankN.pt` 续训，`final.pt` 用于独立评估。

以下命令使用单卡评估一个检查点，输出一个确定性布局，并以固定的独立采样种子评估另外 32 个布局。CPU 评估可使用 `--device cpu --lp-backend path-cpu`。

```bash
uv run --locked --extra cuda python -m smat_rl.train \
  --evaluate-checkpoint runs/e3-routing/final.pt --run runs/eval-routing \
  --device cuda --lp-backend path-cuda --diagnostic-samples 32
```

训练目录内的 `config.json` 记录实例指纹和超参数，`metrics.csv` 是训练采样统计，`update_cycle*.json` 记录 PPO 更新。评估目录内的 `evaluations.csv` 分别记录确定性结果、采样均值和采样最优费用，`evaluation_cycle*.json` 保留各布局的结果与 LP 证书。两个策略的收益以相同评估样本数和种子比较。

## 代码与测试

| 位置 | 职责 |
| --- | --- |
| `smat_rl/env.py`、`placement.py` | 物理环境、尺寸兼容、合法动作和自动填充 |
| `smat_rl/model.py`、`candidate_transport.py` | CNN、GCN、候选槽打分、状态价值和有向端口距离 |
| `smat_rl/rollout.py`、`ppo.py` | 完整布局采样、优势估计与 PPO 更新 |
| `smat_rl/train.py`、`cli.py`、`runtime.py` | 单机和多卡训练、评估、命令行与检查点 |
| `smat_rl/lp/` | 运输 LP、CPU/CUDA 路径定价与终局证书 |

```bash
uv run --locked python -m unittest discover -s tests -v
```
