# -*- coding: utf-8 -*-
"""一站式晶圆厂布局求解 + 3D 数字孪生平台（FastAPI 后端）。

启动：python run.py  （或 uvicorn backend.main:app --port 8000）
"""

from __future__ import annotations

import csv
import io
import json
import queue
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .solver import RUNS_ROOT, SolveTask

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"

app = FastAPI(title="晶圆厂布局求解与数字孪生平台")

# run_id -> SolveTask（进程内注册表）
_TASKS: dict[str, SolveTask] = {}


@app.middleware("http")
async def _no_cache_static(request, call_next):
    """演示期静态资源禁用缓存，避免前端改动后浏览器仍用旧脚本。"""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


def _csv_rows(path: Path) -> list[dict]:
    """读取 CSV（自动处理 BOM），返回 dict 列表。"""
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _layout_json(run_id: str) -> dict:
    path = RUNS_ROOT / run_id / "layout.csv"
    if not path.exists():
        return {"rows": [], "error": "layout.csv 不存在"}
    return {"rows": _csv_rows(path)}


def _flows_json(run_id: str, top: int = 200) -> dict:
    path = RUNS_ROOT / run_id / "transport_flow.csv"
    if not path.exists():
        return {"rows": [], "error": "transport_flow.csv 不存在"}
    rows = _csv_rows(path)
    rows.sort(key=lambda r: _float(r.get("flow_lots")), reverse=True)
    return {"rows": rows[:top]}


def _float(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


@app.get("/")
async def root():
    return RedirectResponse(url="/static/")


@app.post("/api/solve")
async def solve(order: UploadFile = File(...),
                max_epochs: int = Form(20),
                iter_per_epoch: int = Form(100),
                lp_every: int = Form(20),
                warm_start: bool = Form(True),
                top_k: int = Form(12)):
    run_id = uuid.uuid4().hex[:12]
    order_bytes = await order.read()
    upload_dir = RUNS_ROOT / "_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    order_path = upload_dir / f"{run_id}_{order.filename or 'order.txt'}"
    order_path.write_bytes(order_bytes)

    params = {
        "max_epochs": max_epochs,
        "iter_per_epoch": iter_per_epoch,
        "lp_every": lp_every,
        "warm_start": warm_start,
        "top_k": top_k,
    }
    task = SolveTask(run_id, str(order_path), params)
    _TASKS[run_id] = task
    task.start()
    return {"run_id": run_id}


@app.get("/api/solve/{run_id}/events")
async def events(run_id: str):
    task = _TASKS.get(run_id)
    if task is None:
        return JSONResponse({"type": "error", "message": "未知任务"}, status_code=404)

    def gen():
        # 先补发历史事件（进度条可恢复），再等待新事件
        sent = 0
        while True:
            try:
                evt = task.queue.get(timeout=15)
                sent += 1
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                if evt["type"] in ("done", "error"):
                    return
            except queue.Empty:
                yield ": keepalive\n\n"
                if not task.is_alive():
                    yield f"data: {json.dumps({'type': 'error', 'message': '任务已结束'}, ensure_ascii=False)}\n\n"
                    return

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.get("/api/result/{run_id}/layout")
async def result_layout(run_id: str):
    return _layout_json(run_id)


@app.get("/api/result/{run_id}/flows")
async def result_flows(run_id: str, top: int = 200):
    return _flows_json(run_id, top)


@app.get("/api/result/{run_id}/summary")
async def result_summary(run_id: str):
    path = RUNS_ROOT / run_id / "summary.json"
    if not path.exists():
        return {"error": "summary.json 不存在"}
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/result/{run_id}/operation_flow")
async def result_operation_flow(run_id: str):
    path = RUNS_ROOT / run_id / "operation_flow.csv"
    if not path.exists():
        return {"rows": [], "error": "operation_flow.csv 不存在"}
    return {"rows": _csv_rows(path)}


# 静态资源（前端 + scene.json + GLB 资产），必须最后挂载
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
