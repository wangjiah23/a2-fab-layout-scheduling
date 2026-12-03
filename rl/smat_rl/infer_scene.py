"""Infer one submitted factory layout and certify both alternatives on its own orders."""

import argparse
import csv
import hashlib
import io
import json
import os
import time
from collections import defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import torch

from .env import DEFAULT_FACTORY_ID, DEFAULT_INSTANCE, OriginalSlotEnv, configure_slot_compatibility
from .lp.instance import OriginalSlotLP
from .lp.paths import PathLP
from .model import SlotActorCritic
from .placement import GroupDecisionTargets, GroupSlotPlan
from .rollout import collect_policy
from .runtime import json_save
from .scene import (
    apply_scenario,
    factory_descriptor,
    initial_permutation,
    layout_rows,
    retain_interchangeable_machines,
    scenario_fingerprint,
)


@torch.inference_mode()
def policy_layout(lp, saved, device, sample_seed=None):
    env = OriginalSlotEnv(lp, evaluate_terminal=False)
    config = saved["config"]
    plan = GroupSlotPlan(env)
    targets = GroupDecisionTargets(env, plan, device)
    with np.errstate(divide="ignore"):
        targets.log_completion_counts = torch.as_tensor(np.log(plan.completion_counts), device=device)
    model = SlotActorCritic(env, routing_actor=config.get("actor_features") == "routing").to(device).eval()
    # Instance buffers encode the submitted routes. Only learned actor parameters transfer.
    for name, parameter in model.named_parameters():
        if not name.startswith("critic."):
            parameter.copy_(saved["model"][name])
    actions, layout, _ = collect_policy(
        model,
        env,
        plan,
        targets,
        1,
        torch.Generator(device=device).manual_seed(config["seed"] if sample_seed is None else sample_seed),
        config["temperature"],
        greedy=sample_seed is None,
        completion_prior=config["completion_prior"],
    )
    return actions[0], layout[0], np.flatnonzero(~plan.is_decision)


def write_deliverables(directory, package, allocation, lp, placement):
    rows = package["layout"]
    equipment = lp.meta["equipment"]
    locations = np.argsort(placement)
    distances = lp.data["distances"]
    flows = np.zeros(distances.shape, dtype=np.float64)
    products = [p for p in package["scenario"]["demands"] if p["demand_lots"] > 0]
    delivered = np.zeros(len(products))
    machine_load = np.zeros(len(equipment))
    offsets = lp.operations["product_offsets"]
    for product, path, lots in allocation["paths"]:
        operations = slice(offsets[product], offsets[product + 1])
        if not np.array_equal(lp.data["group_ids"][path], lp.operations["group_ids"][operations]):
            raise RuntimeError("导出的设备路径与产品工序不一致。")
        delivered[product] += lots
        np.add.at(machine_load, path, lp.operations["tau"][operations] * lots)
        np.add.at(flows, (path[:-1], path[1:]), lots)
    if not np.allclose(delivered, [p["demand_lots"] for p in products], rtol=1e-7, atol=0):
        raise RuntimeError("导出路径的产品批量与提交需求不一致。")
    if not np.allclose(machine_load, allocation["loads"], rtol=1e-7, atol=1e-5):
        raise RuntimeError("按路径复算的机时与 LP 分配不一致。")
    bay_flow = defaultdict(float)
    cost = 0.0
    links = []
    for a, b in zip(*np.nonzero(flows)):
        origin, dest = int(locations[a]), int(locations[b])
        lots, distance = float(flows[a, b]), float(distances[origin, dest])
        bay_a, bay_b = equipment[origin]["bay"], equipment[dest]["bay"]
        links.append((equipment[a]["name"], equipment[b]["name"], lots, distance, bay_a, bay_b))
        bay_flow[bay_a, bay_b] += lots
        cost += lots * distance
    if not np.isclose(cost, package["metrics"]["optimized_cost"], rtol=1e-7, atol=0.1):
        raise RuntimeError("导出的逐弧物流与终局运输成本不一致。")
    capacity = lp.meta["horizon_min"] * lp.meta["eta"]

    def csv_file(archive, name, fields, items):
        with (
            archive.open(name, "w") as raw,
            io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream,
        ):
            writer = csv.writer(stream)
            writer.writerow(fields)
            writer.writerows(items)

    with ZipFile(directory / "simulation-input.zip.tmp", "w", ZIP_DEFLATED) as archive:
        csv_file(archive, "layout.csv", rows[0].keys(), (r.values() for r in rows))
        csv_file(
            archive,
            "product_paths.csv",
            ["part", "route", "allocated_lots", "equipment_path"],
            (
                (
                    products[p]["part"],
                    products[p]["route"],
                    lots,
                    json.dumps([equipment[i]["name"] for i in path], separators=(",", ":")),
                )
                for p, path, lots in allocation["paths"]
            ),
        )
        csv_file(
            archive,
            "process_operations.csv",
            ["part", "route", "process_index", "tool_group", "time_min_per_lot"],
            (
                (
                    p["part"],
                    p["route"],
                    op - offsets[i] + 1,
                    lp.meta["groups"][lp.operations["group_ids"][op]],
                    lp.operations["tau"][op],
                )
                for i, p in enumerate(products)
                for op in range(offsets[i], offsets[i + 1])
            ),
        )
        csv_file(
            archive,
            "transport_flow.csv",
            [
                "source_equipment",
                "target_equipment",
                "flow_lots",
                "path_distance",
                "source_bay",
                "target_bay",
            ],
            links,
        )
        csv_file(
            archive,
            "device_utilization.csv",
            ["equipment_name", "available_time_min", "load_min", "utilization"],
            ((m["name"], capacity, load, load / capacity) for m, load in zip(equipment, allocation["loads"])),
        )
        csv_file(
            archive,
            "from_to_bay.csv",
            ["source_bay", "target_bay", "flow_lots"],
            ((a, b, lots) for (a, b), lots in sorted(bay_flow.items())),
        )
        archive.writestr("summary.json", json.dumps(package["metrics"], ensure_ascii=False, allow_nan=False))
        archive.writestr("result.json", json.dumps(package, ensure_ascii=False, allow_nan=False))
    (directory / "simulation-input.zip.tmp").replace(directory / "simulation-input.zip")


def read_policy(checkpoint, instance_fingerprint):
    with checkpoint.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        stream.seek(0)
        with torch.serialization.safe_globals([torch.torch_version.TorchVersion]):
            saved = torch.load(stream, map_location="cpu", weights_only=True)
    if saved["config"]["instance_fingerprint"] != instance_fingerprint:
        raise ValueError("检查点与所选工厂实例不匹配，请使用在该实例上训练的权重。")
    return saved, digest.hexdigest()


def certificate(solution):
    return dict(
        upper_bound=solution["cost"],
        lower_bound=solution["dual_lower_bound"],
        relative_gap_bound=solution["global_relative_gap_bound"],
        primal_infeasibility=solution["primal_infeasibility"],
    )


def solve(
    directory, checkpoint, device, fallback_checkpoint=None, sample_seed=None, *, instance=DEFAULT_INSTANCE
):
    started = time.monotonic()
    request = json.loads((directory / "request.json").read_bytes())
    scene = request["scenario"]

    def phase(label):
        json_save(directory / "progress.json", {"phase": label})

    phase("校验场景、机位与产能")
    if device.type == "cuda":
        # Each hosted job runs in a fresh process, before its first cuBLAS handle exists.
        os.environ["CUBLAS_WORKSPACE_CONFIG"] = ":4096:8"
        torch.use_deterministic_algorithms(True)
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True
    torch.set_num_threads(1)
    torch.set_float32_matmul_precision("highest")
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    lp = OriginalSlotLP(instance)
    factory = factory_descriptor(lp) if lp.factory_id != DEFAULT_FACTORY_ID else None
    configure_slot_compatibility(lp, "footprint")
    initial = initial_permutation(scene.get("initial_layout"), lp.meta["equipment"])
    original = apply_scenario(lp, scene)
    lp.validate_layout(initial)
    fingerprint = scenario_fingerprint(lp, initial)
    groups = lp.data["group_ids"]
    kwargs = dict(seed_flow=lp.seed_flow if original else None, columns_per_product=3)
    master = PathLP(lp, **kwargs)
    pricer = None
    if device.type == "cuda":
        from .lp.gpu_path_pricing import CudaPathPricer

        try:
            pricer = CudaPathPricer(
                master.distance,
                master.product_offsets,
                master.operation_offsets,
                master.eligible_machines,
                master.tau,
                device=0,
            )
        except Exception as exc:
            print(f"CUDA pricing unavailable: {exc}", flush=True)

    def certify(layout):
        independent = master.shortest_feasible(layout)
        if independent is not None:
            return independent
        inverse = np.argsort(layout).astype(np.int32)
        try:
            pricing = (lambda _distance, dual: pricer.price(dual, inverse)) if pricer is not None else None
            return master.solve(layout, pricing=pricing, include_allocation=True)
        except RuntimeError as exc:
            print(f"Retrying this scenario with a cold CPU path master: {exc}", flush=True)
            return PathLP(lp, seed_flow=kwargs["seed_flow"]).solve(layout, include_allocation=True)

    phase("计算本次输入布局的运输 LP")
    baseline = certify(initial)
    evaluated = {groups[initial].tobytes(): (initial, baseline)}
    candidates = []
    best = None
    checkpoints = [(checkpoint, [None] if sample_seed is None else [None, sample_seed])]
    if fallback_checkpoint is not None and fallback_checkpoint.resolve() != checkpoint.resolve():
        checkpoints.append((fallback_checkpoint, [None]))
    for path, seeds in checkpoints:
        saved, digest = read_policy(path, lp.fingerprint)
        for seed in seeds:
            phase(f"第 {saved['cycle']} 轮 PPO {'确定性' if seed is None else '采样'}放置")
            actions, raw, automatic = policy_layout(lp, saved, device, seed)
            lp.validate_layout(raw)
            key = groups[raw].tobytes()
            if key not in evaluated:
                implementation = retain_interchangeable_machines(initial, raw, groups)
                lp.validate_layout(implementation)
                phase(f"计算第 {len(candidates) + 1} 份 PPO 候选的运输 LP")
                evaluated[key] = implementation, certify(implementation)
            placement, solution = evaluated[key]
            record = dict(
                cycle=saved["cycle"],
                checkpoint=path.name,
                checkpoint_sha256=digest,
                mode="greedy" if seed is None else "sample",
                seed=seed,
                actions_sha256=hashlib.sha256(actions.astype("<i4", copy=False).tobytes()).hexdigest(),
                cost=solution["cost"],
                policy_moved=int(np.count_nonzero(initial != raw)),
                changed_group_slots=int(np.count_nonzero(groups[initial] != groups[raw])),
                certificate=certificate(solution),
                selected_for_replay=False,
            )
            training_fingerprint = saved.get("config", {}).get("scenario_fingerprint")
            if training_fingerprint:
                record["training_scenario_fingerprint"] = training_fingerprint
                record["same_training_scenario"] = training_fingerprint == fingerprint
            candidates.append(record)
            if best is None or solution["cost"] < best[0]["cost"]:
                best = solution, placement, raw, actions, automatic, record
    candidate, implementation, proposed, actions, automatic, winner = best
    winner["selected_for_replay"] = True
    # A feasible candidate must improve on the input's dual bound to claim a gain.
    keep = candidate["cost"] >= min(baseline["cost"], baseline["dual_lower_bound"])
    allocation, selected = (baseline, initial) if keep else (candidate, implementation)
    rows = layout_rows(lp.meta["equipment"], selected, initial)
    metrics = dict(
        reference_cost=baseline["cost"],
        optimized_cost=allocation["cost"],
        policy_cost=candidate["cost"],
        moved=int(np.count_nonzero(initial != selected)),
        policy_moved=winner["policy_moved"],
        changed_group_slots=winner["changed_group_slots"],
        lp_count=len(evaluated),
        global_relative_gap_bound=allocation["global_relative_gap_bound"],
        primal_infeasibility=allocation["primal_infeasibility"],
        elapsed_sec=time.monotonic() - started,
    )
    if baseline["cost"] > 0:
        metrics["cost_reduction_pct"] = 100 * (1 - allocation["cost"] / baseline["cost"])
    package = dict(
        schema="fab-result-v1",
        method="rl",
        policy_device=torch.cuda.get_device_name(device) if device.type == "cuda" else "CPU",
        scenario=scene,
        scenario_fingerprint=fingerprint,
        layout=rows,
        metrics=metrics,
        selection="initial" if keep else "policy",
        candidates=candidates,
        certificates=dict(input=certificate(baseline), policy=winner["certificate"]),
        replay=dict(
            slots=actions.tolist(),
            automatic_steps=automatic.tolist(),
            **{
                key: winner[key]
                for key in ("cycle", "checkpoint", "checkpoint_sha256", "mode", "seed", "actions_sha256")
            },
            instance_fingerprint=lp.fingerprint,
        ),
    )
    if request.get("training_job_id"):
        package["training_job_id"] = request["training_job_id"]
    if factory is not None:
        package["factory"] = factory
    if factory is not None or scene.get("initial_layout"):
        package["reference_layout"] = layout_rows(lp.meta["equipment"], initial, initial)
    if keep or not np.array_equal(proposed, selected):
        package["policy_layout"] = layout_rows(lp.meta["equipment"], proposed, initial)
    phase("导出布局、动作记录与物流分配")
    write_deliverables(directory, package, allocation, lp, selected)
    json_save(directory / "result.json", package)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--fallback-checkpoint", type=Path)
    parser.add_argument("--sample-seed", type=int)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--instance", type=Path, default=DEFAULT_INSTANCE)
    args = parser.parse_args()
    try:
        solve(
            args.job,
            args.checkpoint,
            torch.device(args.device),
            args.fallback_checkpoint,
            args.sample_seed,
            instance=args.instance,
        )
    except ValueError as exc:
        json_save(args.job / "error.json", {"detail": str(exc)})
        raise


if __name__ == "__main__":
    main()
