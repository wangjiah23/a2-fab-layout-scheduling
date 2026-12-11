# -*- coding: utf-8 -*-
"""后台求解任务：上传订单 → E1 参考流量 LP → E3 布局-流量联合启发式，流式输出进度/日志。

复用 lp-heuristic 的 scripts/（E1/E3 脚本）与 data/（SMT2020 生产数据 + SMAT2022 工作簿）。
求解结果落到 runs/<run_id>/，供前端读取布局与流量做 3D 展示。
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_ROOT.parent
SOLVER_ROOT = PROJECT_ROOT / "solver"
SCRIPTS_DIR = SOLVER_ROOT / "scripts"
DATA_ROOT = SOLVER_ROOT / "data"
RUNS_ROOT = PROJECT_ROOT / "runs"
SMAT_FILE = DATA_ROOT / "SMAT2022" / "General Data" / "dataset 4" / "SMAT_2022_Model_Data_-_LVHM_E.xlsx"

_EPOCH_RE = re.compile(r"epoch\s+(\d+)\s+完成")

# E1/E3 产物 -> run 目录内文件名
_RESULT_FILES = {
    "layout.csv": "e3/layout.csv",
    "transport_flow.csv": "e1/transport_flow.csv",
    "operation_flow.csv": "e1/operation_flow.csv",
    "from_to_bay.csv": "e1/from_to_bay.csv",
    "device_utilization.csv": "e1/device_utilization.csv",
    "selected_equipment_ports.csv": "e1/selected_equipment_ports.csv",
}


def prepare_data_root(run_dir: Path, order_file: Path) -> Path:
    """复制内置 LVHM 生产数据到临时目录，并用上传的订单覆盖 order.txt。"""
    tmp = run_dir / "tmp_data"
    shutil.copytree(DATA_ROOT / "SMT2020_LVHM", tmp / "SMT2020_LVHM")
    shutil.copyfile(order_file, tmp / "SMT2020_LVHM" / "order.txt")
    return tmp


def run_stage(argv: list[str], on_line) -> int:
    """运行一个脚本阶段，逐行回调输出，返回退出码。"""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, *argv],
        cwd=str(SOLVER_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        if line.strip():
            on_line(line)
    proc.wait()
    return proc.returncode


class SolveTask(threading.Thread):
    """后台求解线程，通过 ``queue`` 发出事件：

        {"type": "log", "line": ...}
        {"type": "progress", "stage": "E1"/"E3"/"save", "pct": 0-100, "line": ...}
        {"type": "done", "summary": {...}}
        {"type": "error", "message": ...}
    """

    def __init__(self, run_id: str, order_file: str, params: dict):
        super().__init__(daemon=True)
        self.run_id = run_id
        self.order_file = Path(order_file)
        self.params = params or {}
        self.queue: queue.Queue[dict] = queue.Queue()
        self.run_dir = RUNS_ROOT / run_id
        self.error: str | None = None
        self.summary: dict = {}

    # -- 工具 --------------------------------------------------------------
    def emit(self, type_: str, **kw) -> None:
        self.queue.put({"type": type_, **kw})

    def _load_json(self, path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    # -- 主流程 ------------------------------------------------------------
    def run(self) -> None:
        try:
            self._run_training()
        except Exception as exc:  # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            self.emit("error", message=self.error)

    def _run_training(self) -> None:
        if not self.order_file.exists():
            self.emit("error", message=f"订单文件不存在：{self.order_file}")
            return

        self.run_dir.mkdir(parents=True, exist_ok=True)
        p = self.params
        max_epochs = int(p.get("max_epochs", 20))
        iter_per_epoch = int(p.get("iter_per_epoch", 100))
        lp_every = int(p.get("lp_every", 20))
        warm_start = bool(p.get("warm_start", True))

        # 1) 数据准备
        self.emit("log", line="准备数据：复制内置生产数据并替换订单 ...")
        data_root = prepare_data_root(self.run_dir, self.order_file)
        smat = str(SMAT_FILE)

        # 2) E1：参考流量 LP
        e1_out = self.run_dir / "e1"
        e1_argv = [
            str(SCRIPTS_DIR / "e1_reference_lp.py"),
            "--data-root", str(data_root),
            "--smat-file", smat,
            "--production-model", "LVHM",
            "--output-dir", str(e1_out),
        ]
        if p.get("top_k"):
            e1_argv += ["--top-k", str(int(p["top_k"]))]
        if p.get("edge_length_mode"):
            e1_argv += ["--edge-length-mode", str(p["edge_length_mode"])]

        self.emit("progress", stage="E1", pct=1, line="阶段 E1：求解参考布局流量 LP ...")
        last_line = ""

        def _on_e1(line: str) -> None:
            nonlocal last_line
            last_line = line
            self.emit("progress", stage="E1", pct=5, line=line)

        rc = run_stage(e1_argv, _on_e1)
        if rc != 0:
            self.emit("error", message=f"E1 阶段失败（退出码 {rc}）：{last_line}")
            return

        # 3) E3：全局布局-流量联合启发式
        e3_out = self.run_dir / "e3"
        e3_argv = [
            str(SCRIPTS_DIR / "e3_heuristic.py"),
            "--data-root", str(data_root),
            "--smat-file", smat,
            "--production-model", "LVHM",
            "--e1-dir", str(e1_out),
            "--output-dir", str(e3_out),
            "--max-epochs", str(max_epochs),
            "--iter-per-epoch", str(iter_per_epoch),
            "--lp-every", str(lp_every),
        ]
        if p.get("top_k"):
            e3_argv += ["--top-k", str(int(p["top_k"]))]
        if warm_start:
            e3_argv.append("--warm-start")
        else:
            e3_argv.append("--no-warm-start")

        self.emit("progress", stage="E3", pct=20, line="阶段 E3：布局-流量联合启发式（SA + LNS + LP）...")

        def _on_e3(line: str) -> None:
            self.emit("progress", stage="E3", pct=None, line=line)
            m = _EPOCH_RE.search(line)
            if m and max_epochs > 0:
                epoch = int(m.group(1))
                pct = 20 + 78 * (epoch / max_epochs)
                self.emit("progress", stage="E3", pct=min(98.0, pct), line=line)

        rc = run_stage(e3_argv, _on_e3)
        if rc != 0:
            self.emit("error", message=f"E3 阶段失败（退出码 {rc}）")
            return

        # 4) 汇总结果到 runs/<run_id>/
        self.emit("progress", stage="save", pct=99, line="整理并保存结果 ...")
        for out_name, rel in _RESULT_FILES.items():
            src = self.run_dir / rel
            if src.exists():
                shutil.copyfile(src, self.run_dir / out_name)

        e1_summary = self._load_json(e1_out / "e1_summary.json")
        e3_summary = self._load_json(e3_out / "e3_summary.json")
        self.summary = {
            "run_id": self.run_id,
            "order_file": self.order_file.name,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "reference_cost": e3_summary.get("reference_cost"),
            "optimized_cost": e3_summary.get("optimized_cost"),
            "cost_reduction_pct": e3_summary.get("cost_reduction_pct"),
            "moved": e3_summary.get("moved"),
            "equipment_count": e3_summary.get("equipment_count"),
            "e1": {k: e1_summary.get(k) for k in
                   ("objective_value", "equipment_count", "operation_count", "solver_status")},
            "e3": {k: e3_summary.get(k) for k in ("lp_count", "elapsed_sec")},
        }
        (self.run_dir / "summary.json").write_text(
            json.dumps(self.summary, ensure_ascii=False, indent=2), encoding="utf-8")

        self.emit("progress", stage="save", pct=100, line="完成。")
        self.emit("done", summary=self.summary)
