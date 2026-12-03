"""Train and apply PPO policies from the hosted A2 layout workbench."""

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

RL = Path(__file__).resolve().parents[1]
WORKBENCH = RL.parent / "sample_app/周报演示应用/晶圆厂布局工作台.html"
ARTIFACTS = ("result.json", "simulation-input.zip")
DEFAULT_CYCLES = 20
MAX_CYCLES = 300
KEY_LENGTH = 40
DEFAULT_FACTORY = "SMAT2022-LVHM_E"
Identifier = Annotated[str, Field(min_length=1, max_length=180)]
FactoryId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
JobKey = Annotated[str, Field(min_length=KEY_LENGTH, max_length=KEY_LENGTH, pattern=r"^[0-9a-f]{40}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Demand(Input):
    part: Identifier
    route: Identifier
    demand_lots: Annotated[Number, Field(ge=0, le=1e9)]
    pieces_per_lot: int = Field(default=25, strict=True, ge=1, le=100000)


class Step(Input):
    route: Identifier
    step: int = Field(strict=True, ge=1)
    step_type: Literal["process", "delay"]
    stnfam: str = Field(default="", max_length=180)
    time_min_per_lot: Annotated[Number, Field(ge=0, le=1e7)]


class Position(Input):
    equipment_name: Identifier
    x: Number
    y: Number
    width: Annotated[Number, Field(gt=0)] | None = None
    height: Annotated[Number, Field(gt=0)] | None = None
    bay: str | None = Field(default=None, max_length=180)
    tool_group: str | None = Field(default=None, max_length=180)
    original_slot: int | None = Field(default=None, ge=0)
    new_slot: int | None = Field(default=None, ge=0)


class Scenario(Input):
    factory_id: FactoryId = DEFAULT_FACTORY
    scope: Literal["full"] = "full"
    horizon_min: Annotated[Number, Field(gt=0, le=1e7)] = 10080
    effective_time_fraction: Annotated[Number, Field(gt=0, le=1)] = 0.85
    demands: list[Demand] = Field(min_length=1, max_length=100)
    new_routes: list[Step] = Field(default_factory=list, max_length=10000)
    initial_layout: list[Position] | None = Field(default=None, min_length=1, max_length=10000)


class JobRequest(Input):
    format: Literal["fab-job-v1"] = Field(alias="schema")
    method: Literal["rl"]
    scenario: Scenario


class Job(JobRequest):
    training_job_id: JobKey | None = None


class TrainingJob(JobRequest):
    cycles: int = Field(default=DEFAULT_CYCLES, strict=True, ge=1, le=MAX_CYCLES)


def write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def has_results(job):
    return all((job / name).is_file() for name in ARTIFACTS)


def read(path):
    return json.loads(path.read_bytes())


@dataclass
class FactoryPack:
    directory: Path
    catalog: dict

    @property
    def instance(self):
        return self.directory / "instance"

    @property
    def checkpoint(self):
        return self.directory / "policy.pt"


def load_factory_packs(directory):
    packs = {}
    if directory is None:
        return packs
    for spec in sorted(directory.glob("*/factory.json")):
        raw = read(spec)
        folder = spec.parent
        instance = folder / "instance"
        scene = Scenario.model_validate(raw["scene"])
        factory_id = raw["factory_id"]
        if factory_id != scene.factory_id or factory_id == DEFAULT_FACTORY or factory_id in packs:
            raise ValueError(f"工厂编号冲突或与默认场景不匹配：{spec}")
        if not all((instance / filename).is_file() for filename in ("arrays.npz", "operations.npz")):
            raise ValueError(f"工厂实例缺少数值或路线文件：{spec}")
        metadata = read(instance / "instance.json")
        plant = read(instance / "plant.json")
        positions = {
            machine["name"]: (
                machine["position_x"],
                machine["position_y"],
                machine["width"],
                machine["height"],
            )
            for machine in metadata["equipment"]
        }
        slots = {r["equipment_name"]: (r["x"], r["y"], r["width"], r["height"]) for r in plant["slots"]}
        if (
            metadata.get("factory_id") != factory_id
            or len(slots) != len(plant["slots"])
            or slots != positions
        ):
            raise ValueError(f"工厂的图形与求解机位不一致：{spec}")
        if scene.initial_layout is not None and len(scene.initial_layout) != len(slots):
            raise ValueError(f"默认场景的设备数与物理机位不一致：{spec}")
        packs[factory_id] = FactoryPack(
            folder,
            dict(
                factory_id=factory_id,
                title=raw["title"],
                scene=scene.model_dump(exclude_none=True),
                plant=plant,
                routes=raw["routes"],
                aliases=raw.get("aliases", {}),
            ),
        )
    return packs


def training_output(job):
    return job / "output"


def training_status(job):
    path = training_output(job) / "status.json"
    return read(path) if path.is_file() else {}


def training_checkpoint(job):
    return training_output(job) / "final.pt"


def has_training_results(job):
    checkpoint = training_checkpoint(job)
    return (
        checkpoint.is_file()
        and checkpoint.stat().st_size > 0
        and training_status(job).get("status") == "completed"
    )


def complete_training(job):
    with training_checkpoint(job).open("rb") as checkpoint:
        digest = hashlib.file_digest(checkpoint, "sha256").hexdigest()
    settings = read(job / "execution.json")
    write(job / "state.json", dict(status="completed", checkpoint_sha256=digest, **settings))


def training_metrics(job):
    path = training_output(job) / "metrics.csv"
    rows = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                try:
                    cycle, episodes = int(row["cycle"]), int(row["episodes"])
                    mean_return, cost = float(row["mean_return"]), float(row["mean_cost"])
                except (KeyError, ValueError, TypeError):
                    # The latest CSV line may still be in flight.
                    continue
                if math.isfinite(mean_return) and math.isfinite(cost):
                    rows[cycle] = dict(
                        cycle=cycle, episodes=episodes, mean_return=mean_return, mean_cost=cost
                    )
    return [rows[cycle] for cycle in sorted(rows)]


def select_gpu():
    """Pick the idle compute GPU with most headroom, otherwise run on CPU."""
    try:

        def query(args):
            return subprocess.check_output(
                ["nvidia-smi", args, "--format=csv,noheader,nounits"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).splitlines()

        occupied = {s.strip() for s in query("--query-compute-apps=gpu_uuid")}
        candidates = []
        for row in query("--query-gpu=uuid,memory.free,utilization.gpu"):
            try:
                uuid, free, load = [f.strip() for f in row.split(",")]
                free_mib, percent = int(free), int(load)
            except ValueError:
                continue
            if uuid not in occupied and free_mib >= 3072 and percent < 20:
                candidates.append((free_mib, uuid))
        return max(candidates)[1] if candidates else ""
    except (OSError, subprocess.SubprocessError):
        return ""


async def run_process(python, device, args, logfile, timeout):
    paths = sorted(python.parent.parent.glob("lib/python*/site-packages/nvidia/*/lib"))
    libs = [*map(str, paths), os.environ.get("LD_LIBRARY_PATH", "")]
    env = {
        **os.environ,
        "CUDA_VISIBLE_DEVICES": device,
        "LD_LIBRARY_PATH": os.pathsep.join(filter(None, libs)),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "PYTHONUNBUFFERED": "1",
    }
    cmd = [
        str(python),
        str(Path(__file__).with_name("launch_solver.py")),
        str(os.getpid()),
        *args,
    ]
    with logfile.open("ab") as log:
        spawn = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *cmd, cwd=RL, env=env, stdout=log, stderr=log, start_new_session=True
            )
        )
        proc = None
        try:
            proc = await asyncio.shield(spawn)
            return await asyncio.wait_for(proc.wait(), timeout=timeout)
        finally:
            if proc is None:
                proc = await spawn
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await proc.wait()


async def run_job(job, python, checkpoint, fallback_checkpoint=None, sample_seed=None, *, instance=None):
    for name in ("progress.json", "error.json", *ARTIFACTS):
        (job / name).unlink(missing_ok=True)
    write(job / "state.json", {"status": "running"})
    device = await asyncio.to_thread(select_gpu)
    args = ["--job", str(job), "--checkpoint", str(checkpoint), "--device", "cuda" if device else "cpu"]
    if fallback_checkpoint is not None:
        args.extend(["--fallback-checkpoint", str(fallback_checkpoint)])
    if sample_seed is not None:
        args.extend(["--sample-seed", str(sample_seed)])
    if instance is not None:
        args.extend(["--instance", str(instance)])
    returncode = await run_process(python, device, args, job / "solver.log", timeout=1200)
    if returncode or not has_results(job):
        detail = (
            read(job / "error.json")["detail"]
            if (job / "error.json").is_file()
            else "本次求解未取得可验证的结果。"
        )
        write(job / "state.json", dict(status="failed", detail=detail))
    else:
        write(job / "state.json", dict(status="completed"))


async def run_training(job, python, rollouts, *, instance=None):
    """Return False if a resumed CUDA run must wait for a free GPU."""
    request = read(job / "request.json")
    output = training_output(job)
    config_path = job / "execution.json"
    resume = (output / "last_rank0.pt").is_file()
    gpu = await asyncio.to_thread(select_gpu)
    if resume:
        settings = read(config_path)
        if not gpu and settings["device"] == "cuda":
            write(job / "state.json", dict(status="queued", phase="等待可用 GPU 以继续训练"))
            return False
    else:
        settings = dict(device="cuda" if gpu else "cpu", rollouts=rollouts)
        if output.exists():
            output.rename(job / f"interrupted-{secrets.token_hex(6)}")
        write(config_path, settings)
    device = settings["device"]
    if device == "cpu":
        gpu = ""
    rollouts = settings["rollouts"]
    write(job / "state.json", dict(status="running", **settings))
    args = [
        "--training",
        "--scene-request",
        str(job / "request.json"),
        "--run",
        str(output),
        "--cycles",
        str(request["cycles"]),
        "--device",
        device,
        "--lp-backend",
        "path-cuda" if gpu else "path-cpu",
        "--slot-compatibility",
        "footprint",
        "--actor-features",
        "local",
        "--critic-features",
        "pooled",
        "--completion-prior",
        "--eval-every",
        "0",
        "--checkpoint-every",
        "1",
        "--envs-per-rank",
        str(rollouts),
        "--lp-workers",
        str(min(rollouts, 8 if gpu else 4)),
        "--decision-samples",
        "256" if rollouts >= 16 else "16",
        "--gradient-batch",
        "64" if gpu else "16",
    ]
    if resume:
        args.append("--resume")
    if instance is not None:
        args.extend(["--instance", str(instance)])
    returncode = await run_process(python, gpu, args, job / "training.log", timeout=12 * 60 * 60)
    if returncode == 0 and has_training_results(job):
        complete_training(job)
    else:
        detail = training_status(job).get("detail") or "训练未生成可用于推理的权重。"
        write(job / "state.json", dict(status="failed", detail=detail))
    return True


async def validate_request(request, schema):
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "请提交 fab-job-v1 JSON。")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 2 * 1024**2:
            raise HTTPException(413, "场景任务超过 2 MiB。")
        raw.extend(chunk)
    try:
        return schema.model_validate_json(bytes(raw))
    except ValidationError as exc:
        first = exc.errors(include_input=False)[0]
        field = ".".join(map(str, first["loc"]))
        raise HTTPException(422, f"场景字段 {field or 'JSON'} 格式错误：{first['msg']}") from None


def build_app(
    state,
    python,
    checkpoint,
    fallback_checkpoint=None,
    sample_seed=None,
    training_rollouts=16,
    factories=None,
):
    if sample_seed is not None and (type(sample_seed) is not int or not -(2**63) <= sample_seed < 2**64):
        raise ValueError("采样种子超出 PyTorch 允许的整数范围。")
    if not 2 <= training_rollouts <= 64:
        raise ValueError("每轮训练布局数应在 2 到 64 之间。")
    state = state.resolve()
    training = state / "training"
    plants = load_factory_packs(factories)

    async def execute(job, is_training):
        request = read(job / "request.json")
        factory_id = request["scenario"].get("factory_id", DEFAULT_FACTORY)
        pack = plants.get(factory_id)
        if factory_id != DEFAULT_FACTORY and pack is None:
            write(job / "state.json", dict(status="failed", detail="任务的工厂实例已下线。"))
            return True
        instance = pack.instance if pack else None
        if is_training:
            return await run_training(job, python, training_rollouts, instance=instance)
        source = request.get("training_job_id")
        if source is not None:
            selected = training_checkpoint(training / source)
            if not selected.is_file():
                write(job / "state.json", dict(status="failed", detail="本次训练权重暂不可用。"))
            else:
                await run_job(job, python, selected, instance=instance)
        elif pack is not None:
            await run_job(job, python, pack.checkpoint, instance=instance)
        else:
            await run_job(job, python, checkpoint, fallback_checkpoint, sample_seed)
        return True

    async def work(app):
        pending, wake = app.state.pending, app.state.wake
        while True:
            if not pending:
                wake.clear()
                await wake.wait()
                continue
            job = pending.popleft()
            is_training = job.parent == training
            execution = asyncio.create_task(execute(job, is_training))
            app.state.running = (job, execution)
            try:
                if not await execution:
                    pending.append(job)
                    await asyncio.sleep(2)
            except asyncio.CancelledError:
                requested = read(job / "state.json").get("status") == "stopping"
                if requested:
                    write(job / "state.json", dict(status="cancelled", detail="训练已停止。"))
                elif is_training and has_training_results(job):
                    complete_training(job)
                else:
                    write(job / "state.json", dict(status="completed" if has_results(job) else "queued"))
                if asyncio.current_task().cancelling():
                    raise
            except Exception as exc:
                logging.exception("Workbench job %s failed", job.name)
                detail = "任务服务暂时不可用。"
                if isinstance(exc, TimeoutError):
                    detail = "本次训练超过 12 小时。" if is_training else "本次求解超过 20 分钟。"
                write(job / "state.json", dict(status="failed", detail=detail))
            finally:
                app.state.running = None

    @asynccontextmanager
    async def lifespan(app):
        import fcntl

        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        training.mkdir(exist_ok=True, mode=0o700)
        with (state / "service.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            waiting = []
            for directory in (state, training):
                for path in directory.glob("*/state.json"):
                    job = path.parent
                    if not re.fullmatch(r"[0-9a-f]{40}", job.name):
                        continue
                    try:
                        status = read(path)["status"]
                        if status == "stopping":
                            write(path, dict(status="cancelled", detail="训练已停止。"))
                        elif status in ("queued", "running"):
                            if directory == training and has_training_results(job):
                                complete_training(job)
                            elif directory == state and has_results(job):
                                write(path, dict(status="completed"))
                            else:
                                waiting.append(((job / "request.json").stat().st_mtime_ns, job))
                                write(path, dict(status="queued"))
                    except (ValueError, KeyError, TypeError, FileNotFoundError):
                        write(path, dict(status="failed", detail="任务记录不完整，请重新提交。"))
            app.state.pending = deque(job for _, job in sorted(waiting))
            app.state.wake = asyncio.Event()
            app.state.running = None
            runner = asyncio.create_task(work(app))
            try:
                yield
            finally:
                runner.cancel()
                await asyncio.gather(runner, return_exceptions=True)

    app = FastAPI(
        title="A2 晶圆厂布局工作台", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/")
    @app.get("/rl/")
    def home():
        return FileResponse(WORKBENCH, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/input-schema")
    def input_schema():
        return {
            **Job.model_json_schema(by_alias=True),
            "x-workbench-training": dict(min_cycles=1, max_cycles=MAX_CYCLES, default_cycles=DEFAULT_CYCLES),
        }

    @app.get("/api/templates/order.txt")
    def order_template():
        return FileResponse(WORKBENCH.parent / "导入示例/05_订单.txt", filename="order.txt")

    @app.get("/api/factories")
    def factories_view(response: Response):
        response.headers["Cache-Control"] = "no-cache"
        return {
            "factories": [
                {**pack.catalog, "has_checkpoint": pack.checkpoint.is_file()} for pack in plants.values()
            ]
        }

    def validate_factory(scene):
        pack = plants.get(scene.factory_id)
        if scene.factory_id != DEFAULT_FACTORY and pack is None:
            raise HTTPException(422, "工厂未部署，请先选择一个已登记的工厂实例。")
        count = len(pack.catalog["plant"]["slots"]) if pack else 1068
        if scene.initial_layout is not None and len(scene.initial_layout) != count:
            raise HTTPException(422, f"起始布局须包含所选工厂的 {count} 台设备。")
        return pack

    def enqueue(directory, task):
        if len(app.state.pending) >= 8 or shutil.disk_usage(state).free < 512 * 1024**2:
            raise HTTPException(503, "任务队列或磁盘暂时已满，请稍后提交。")
        job = directory / secrets.token_hex(KEY_LENGTH // 2)
        job.mkdir(mode=0o700)
        try:
            write(job / "request.json", task.model_dump(by_alias=True, exclude_none=True))
            write(job / "state.json", {"status": "queued"})
        except OSError:
            shutil.rmtree(job, ignore_errors=True)
            raise HTTPException(503, "暂时无法保存任务，请稍后提交。") from None
        app.state.pending.append(job)
        app.state.wake.set()
        return {"id": job.name}

    def job_for(directory, key):
        if not re.fullmatch(r"[0-9a-f]{40}", key) or not (directory / key / "state.json").is_file():
            raise HTTPException(404, "找不到这次任务。")
        return directory / key

    def job_status(job, response):
        response.headers["Cache-Control"] = "private, no-store"
        view = read(job / "state.json")
        if view["status"] == "queued" and job in app.state.pending:
            view["queue_position"] = app.state.pending.index(job) + 1
        return view

    @app.post("/api/jobs", status_code=202)
    async def submit(request: Request):
        task = await validate_request(request, Job)
        pack = validate_factory(task.scenario)
        if task.training_job_id is not None:
            source = job_for(training, task.training_job_id)
            if read(source / "state.json")["status"] != "completed" or not has_training_results(source):
                raise HTTPException(409, "训练尚未生成可用权重。")
            trained_factory = read(source / "request.json")["scenario"].get("factory_id", DEFAULT_FACTORY)
            if trained_factory != task.scenario.factory_id:
                raise HTTPException(422, "这份权重对应另一座工厂，请选择当前工厂的检查点。")
        elif pack is not None and not pack.checkpoint.is_file():
            raise HTTPException(409, "所选工厂暂无默认检查点，请先训练或选择该厂已完成的训练权重。")
        return enqueue(state, task)

    @app.post("/api/training", status_code=202)
    async def submit_training(request: Request):
        task = await validate_request(request, TrainingJob)
        validate_factory(task.scenario)
        return enqueue(training, task)

    @app.get("/api/training/{key}")
    async def training_view(key: str, response: Response):
        job = job_for(training, key)
        view = job_status(job, response)
        progress = training_status(job)
        cycles = read(job / "request.json")["cycles"]
        view.update(
            cycles=cycles,
            cycle=cycles if view["status"] == "completed" else progress.get("cycle", 0),
            episodes=progress.get("episodes", 0),
            checkpoint_ready=view["status"] == "completed" and has_training_results(job),
        )
        if progress.get("reference_cost") is not None:
            view["reference_cost"] = progress["reference_cost"]
        if view["status"] == "running":
            view["phase"] = "PPO 训练中" if view["cycle"] else "正在校验场景与计算运输成本基准"
        return view

    @app.get("/api/training/{key}/metrics.json")
    def metrics_view(key: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return training_metrics(job_for(training, key))

    @app.get("/api/training/{key}/request.json")
    def training_request(key: str):
        job = job_for(training, key)
        if not (job / "request.json").is_file():
            raise HTTPException(410, "训练输入已不可用，请重新提交。")
        return FileResponse(job / "request.json", headers={"Cache-Control": "private, no-store"})

    @app.post("/api/training/{key}/stop")
    async def stop_training(key: str):
        job = job_for(training, key)
        status = read(job / "state.json")["status"]
        if status in ("queued", "running"):
            if job in app.state.pending:
                app.state.pending.remove(job)
                status = "cancelled"
                write(job / "state.json", dict(status=status, detail="已取消排队中的训练。"))
            elif app.state.running and app.state.running[0] == job:
                status = "stopping"
                write(job / "state.json", dict(status=status))
                app.state.running[1].cancel()
        return {"status": status}

    @app.get("/api/jobs/{key}")
    async def status(key: str, response: Response):
        job = job_for(state, key)
        view = job_status(job, response)
        if view["status"] == "running" and (job / "progress.json").is_file():
            view.update(read(job / "progress.json"))
        return view

    @app.get("/api/jobs/{key}/{artifact}")
    def result(key: str, artifact: str):
        job = job_for(state, key)
        if artifact not in ("request.json", *ARTIFACTS):
            raise HTTPException(404)
        if artifact in ARTIFACTS and read(job / "state.json")["status"] != "completed":
            raise HTTPException(409, "任务尚未完成。")
        if not (job / artifact).is_file():
            raise HTTPException(410, "任务文件已不可用，请重新提交。")
        return FileResponse(job / artifact, filename=artifact, headers={"Cache-Control": "private, no-store"})

    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkpoint", type=Path, required=True)
    p.add_argument("--fallback-checkpoint", type=Path, help="可选的第二份已验证 PPO 权重")
    p.add_argument("--sample-seed", type=int, help="主权重额外采样一次使用的固定种子")
    p.add_argument("--training-rollouts", type=int, default=16, help="每轮 PPO 采样的完整布局数")
    p.add_argument("--factories", type=Path, help="附加工厂目录，每座工厂为一个子目录")
    p.add_argument("--python", type=Path, default=RL / ".venv/bin/python")
    p.add_argument("--state", type=Path, default=Path.home() / ".local/share/a2-workbench/jobs")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=7860)
    opt = p.parse_args()
    if not opt.checkpoint.is_file() or not os.access(opt.python, os.X_OK):
        p.error("请指定已部署的 PPO 权重和 RL Python 环境。")
    if opt.fallback_checkpoint is not None and not opt.fallback_checkpoint.is_file():
        p.error("第二份 PPO 权重不存在。")
    os.umask(0o077)
    uvicorn.run(
        build_app(
            opt.state,
            Path(os.path.abspath(opt.python)),
            opt.checkpoint.resolve(),
            opt.fallback_checkpoint.resolve() if opt.fallback_checkpoint is not None else None,
            opt.sample_seed,
            opt.training_rollouts,
            opt.factories.resolve() if opt.factories is not None else None,
        ),
        host=opt.host,
        port=opt.port,
        access_log=False,
    )
