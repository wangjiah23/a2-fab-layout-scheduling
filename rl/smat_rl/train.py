"""Train or evaluate PPO on the full original-slot factory layout."""

import hashlib
import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel as DDP

from .cli import configure_ppo_settings, parse_args
from .env import DEFAULT_FACTORY_ID, OriginalSlotEnv, configure_slot_compatibility
from .lp import OriginalSlotLP, SlotPathWorkers
from .lp.paths import PathLP
from .model import SlotActorCritic
from .placement import GroupDecisionTargets, GroupSlotPlan
from .ppo import fit_cuda_gradient_batch, ppo_update
from .rollout import collect_policy
from .runtime import append_csv, collective_sum, json_save, torch_save, trim_csv_after_cycle
from .scene import (
    apply_scenario,
    default_scenario,
    initial_permutation,
    load_scenario_file,
    scenario_fingerprint,
)


def certify(pool, layouts, run, cycle, rank, phase):
    evaluations = [pool.submit(layout) for layout in layouts]
    results = [evaluation.result() for evaluation in evaluations]
    bad = [
        {"row": i, "device_at_slot": layouts[i].tolist(), "result": item}
        for i, item in enumerate(results)
        if "error" in item
    ]
    if bad:
        json_save(run / f"lp_rejections_{phase}_rank{rank}_cycle{cycle}.json", bad)
    return results, len(bad)


def configure_training_scene(lp, source, saved, rank, world, status):
    """Configure the reference layout and cost before workers or actor buffers are built."""
    scenario = load_scenario_file(source, lp.factory_id) if source else (saved or {}).get("scenario")
    if scenario is None and lp.factory_id != DEFAULT_FACTORY_ID:
        scenario = default_scenario(lp)
    if scenario is None:
        return {}
    if rank == 0 and status is not None:
        json_save(status, dict(status="starting", phase="计算训练场景的参考运输成本"))
    initial = initial_permutation(scenario.get("initial_layout"), lp.meta["equipment"])
    original = apply_scenario(lp, scenario)
    lp.reference_layout = lp.validate_layout(initial)
    fingerprint = scenario_fingerprint(lp, lp.reference_layout)
    if saved is not None:
        if saved.get("scenario_fingerprint") != fingerprint:
            raise ValueError("训练场景与检查点不匹配。请使用原订单、路线及起始布局续训。")
        reference = saved["reference_cost"]
    else:
        # Resolve once for all DDP ranks so that reward scales agree exactly.
        anchor = [None, None]
        if rank == 0:
            try:
                solver = PathLP(lp, seed_flow=lp.seed_flow if original else None)
                result = solver.shortest_feasible(initial) or solver.solve(initial)
                anchor[0] = result["cost"]
            except (RuntimeError, ValueError) as error:
                anchor[1] = str(error)
        if world > 1:
            dist.broadcast_object_list(anchor, src=0)
        reference, failure = anchor
        if failure is not None:
            raise ValueError(f"训练场景的参考布局未能取得运输 LP 证书。{failure}")
    if not math.isfinite(reference) or reference <= 0:
        raise ValueError("参考布局的运输成本为零，无法用相对降幅训练。请添加有跨设备运输的工艺路线。")
    lp.reference_cost = float(reference)
    return {"scenario": scenario, "scenario_fingerprint": fingerprint}


def main(args):
    rank, local_rank, world = (
        int(os.environ.get(key, default))
        for key, default in [("RANK", 0), ("LOCAL_RANK", 0), ("WORLD_SIZE", 1)]
    )
    evaluation_state = None
    if args.evaluate_checkpoint:
        if world != 1 or args.resume:
            raise ValueError(
                "Checkpoint evaluation requires a single process and a separate output directory"
            )
        evaluation_state = torch.load(args.evaluate_checkpoint, map_location="cpu", weights_only=False)
        saved = evaluation_state["config"]
        args.slot_compatibility = saved.get("slot_compatibility", "process-phase")
        args.temperature = saved["temperature"]
        args.completion_prior = saved["completion_prior"]
        args.seed = saved["seed"]
        args.ppo_epochs = saved["ppo_epochs"]
    torch.set_num_threads(args.cpu_threads)
    device = torch.device(f"cuda:{local_rank}" if args.device == "cuda" else "cpu")
    if device.type == "cuda":
        torch.cuda.set_device(device)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_float32_matmul_precision("highest")
    if world > 1:
        dist.init_process_group("nccl" if device.type == "cuda" else "gloo", timeout=timedelta(minutes=45))
    run = Path(args.run).resolve()
    run.mkdir(parents=True, exist_ok=True)
    if not args.resume and (run / "config.json").exists():
        raise ValueError("Choose a fresh run directory or --resume")
    state = evaluation_state
    if args.resume:
        state = torch.load(run / f"last_rank{rank}.pt", map_location="cpu", weights_only=False)
    if args.slot_compatibility is None:
        args.slot_compatibility = (
            state["config"].get("slot_compatibility", "process-phase") if state else "footprint"
        )
    configure_ppo_settings(args, state["config"] if state is not None else None)
    torch.manual_seed(args.seed)
    lp = OriginalSlotLP(args.instance)
    configure_slot_compatibility(lp, args.slot_compatibility)
    try:
        scene_config = configure_training_scene(
            lp,
            getattr(args, "scenario", None),
            state["config"] if state else None,
            rank,
            world,
            run / "status.json" if evaluation_state is None else None,
        )
    except (KeyError, TypeError, ValueError) as error:
        detail = str(error) if isinstance(error, ValueError) else "训练场景字段无效，请检查订单和路线。"
        if rank == 0:
            json_save(run / "status.json", dict(status="failed", detail=detail))
        if world > 1 and dist.is_initialized():
            dist.destroy_process_group()
        raise ValueError(detail) from error
    env = OriginalSlotEnv(lp, evaluate_terminal=False)
    plan = GroupSlotPlan(env)
    local_samples = args.envs_per_rank * min(
        args.decision_samples or plan.decision_count, plan.decision_count
    )
    if evaluation_state is None and not 1 <= args.minibatches_per_epoch <= local_samples:
        raise ValueError("Each PPO optimizer minibatch needs at least one decision per rank")
    targets = GroupDecisionTargets(env, plan, device)
    log_counts = np.full_like(plan.completion_counts, -np.inf)
    np.log(plan.completion_counts, out=log_counts, where=plan.completion_counts > 0)
    targets.log_completion_counts = torch.as_tensor(log_counts, dtype=torch.float32, device=device)
    actor = (
        SlotActorCritic(
            env,
            transport_critic=args.critic_features == "transport",
            routing_actor=args.actor_features == "routing",
        )
        .to(device)
        .eval()
    )
    transport_history = None
    if actor.placed_transport is not None and evaluation_state is None:
        transport_history = actor.distance.new_empty(
            (args.envs_per_rank, plan.decision_count, actor.placed_transport.width)
        )
    if args.gpu_memory_fraction and evaluation_state is None:
        args.gradient_batch = fit_cuda_gradient_batch(actor, env, plan, targets, args, device, rank, world)
    optimizer = torch.optim.Adam(actor.parameters(), lr=args.lr)
    data_generator = torch.Generator(device=device).manual_seed(args.seed + 1009 * rank)
    gradient_generator = torch.Generator(device=device).manual_seed(args.seed + 1000003 + 1009 * rank)
    config = {
        **vars(args),
        **scene_config,
        "world_size": world,
        "global_episodes_per_cycle": world * args.envs_per_rank,
        "instance_fingerprint": lp.fingerprint,
        "reference_cost": lp.reference_cost,
        "machines": env.M,
        "decision_steps": plan.decision_count,
        "group_slots": True,
        "algorithm": "masked on-policy PPO-Clip",
        "reward": "only terminal 1-C/Cref; gamma=1",
        "critic_target": "MC terminal return at every decision for both lambdas",
        "advantage_normalization": "global fixed pre-update mean/std over nonforced decision states",
        "objective": "static decision mean clipped actor + value_coef times MC critic MSE; no entropy bonus",
        "optimizer_steps_per_cycle": args.ppo_epochs * args.minibatches_per_epoch,
        "actor_routing_width": actor.candidate_transport.feature_dim
        if actor.candidate_transport is not None
        else 0,
        "critic_transport_edges": actor.placed_transport.width if actor.placed_transport is not None else 0,
        "precision": "FP32 actor and critic, TF32 disabled",
        "diagnostic_schedule": "cycle0 and final cycle only, fixed independent sample seed"
        if args.eval_every
        else "off",
        "initialization": "seeded random actor, zero-output state critic, no demonstrations",
        "torch_version": str(torch.__version__),
    }
    start_cycle = episodes = training_lp = evaluation_lp = updates = 0
    best = float("inf")
    if evaluation_state is not None:
        if evaluation_state["config"]["instance_fingerprint"] != lp.fingerprint:
            raise ValueError("Checkpoint instance mismatch")
        actor.load_state_dict(evaluation_state["model"])
        episodes = evaluation_state.get("episodes", 0)
        training_lp = evaluation_state.get("training_lp_attempts", 0)
    if args.resume:
        if state["config"].get("slot_compatibility", "process-phase") != args.slot_compatibility:
            raise ValueError("Resume mismatch: slot_compatibility")
        for key in [
            "instance_fingerprint",
            "world_size",
            "envs_per_rank",
            "completion_prior",
            "temperature",
            "gae_lambda",
            "ppo_epochs",
            "decision_samples",
            "lr",
            "value_coef",
            "clip_epsilon",
        ]:
            if state["config"][key] != config[key]:
                raise ValueError(f"Resume mismatch: {key}")
        actor.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        data_generator.set_state(state["data_rng"].cpu())
        gradient_generator.set_state(state["gradient_rng"].cpu())
        start_cycle, episodes, training_lp, evaluation_lp, updates, best = (
            state[key]
            for key in [
                "cycle",
                "episodes",
                "training_lp_attempts",
                "evaluation_lp_attempts",
                "updates",
                "best_cost",
            ]
        )
        if start_cycle > args.cycles:
            raise ValueError("训练目标轮次不能小于检查点已完成的轮次。")
        if world > 1:
            checkpoints = [None] * world
            dist.all_gather_object(checkpoints, (start_cycle, updates))
            if len(set(checkpoints)) != 1:
                raise ValueError("Rank checkpoints have different cycle/update counts")
    metrics_path = run / "metrics.csv"
    existing_fields = None
    if args.resume and rank == 0:
        existing_fields = trim_csv_after_cycle(metrics_path, start_cycle)
        trim_csv_after_cycle(run / "evaluations.csv", start_cycle)
    ddp = (
        DDP(
            actor,
            device_ids=[local_rank] if device.type == "cuda" else None,
            broadcast_buffers=False,
            gradient_as_bucket_view=True,
        )
        if world > 1
        else actor
    )
    pool = SlotPathWorkers(
        lp,
        args.lp_seed or lp.seed_flow,
        args.lp_workers,
        local_rank if args.lp_backend == "path-cuda" else None,
    )
    started = time.perf_counter()

    def evaluate(cycle):
        nonlocal evaluation_lp, best
        if rank == 0:
            begin = time.perf_counter()
            actions, layouts, _ = collect_policy(
                actor,
                env,
                plan,
                targets,
                1,
                data_generator,
                args.temperature,
                greedy=True,
                completion_prior=args.completion_prior,
            )
            diagnostic_count = (
                args.diagnostic_samples if evaluation_state is not None or cycle in (0, args.cycles) else 0
            )
            if diagnostic_count:
                generator = torch.Generator(device=device).manual_seed(args.seed + 123456)
                _, sampled, _ = collect_policy(
                    actor,
                    env,
                    plan,
                    targets,
                    diagnostic_count,
                    generator,
                    args.temperature,
                    completion_prior=args.completion_prior,
                )
                layouts = np.concatenate([layouts, sampled])
            results, failures = certify(pool, layouts, run, cycle, rank, "evaluation")
            evaluation_lp += len(layouts)
            if failures:
                raise RuntimeError("An evaluation LP failed certification")
            result = results[0]
            row = dict(
                cycle=cycle,
                episodes=episodes,
                cost=result["cost"],
                improvement=result["improvement"],
                training_lp_attempts=training_lp,
                evaluation_lp_attempts=evaluation_lp,
                total_lp_attempts=training_lp + evaluation_lp,
                diagnostic_samples=diagnostic_count,
                sampled_mean_cost=float(np.mean([item["cost"] for item in results[1:]]))
                if diagnostic_count
                else "",
                sampled_best_cost=min(item["cost"] for item in results[1:]) if diagnostic_count else "",
                seconds=time.perf_counter() - begin,
            )
            append_csv(run / "evaluations.csv", row)
            json_save(run / f"evaluation_cycle{cycle}.json", dict(summary=row, results=results))
            if result["cost"] < best:
                best = float(result["cost"])
                if evaluation_state is None:
                    torch_save(
                        run / "best.pt",
                        dict(
                            model=actor.state_dict(), config=config, cycle=cycle, cost=best, updates=updates
                        ),
                    )
                json_save(
                    run / "best_policy_layout.json",
                    {
                        **result,
                        "actions": actions[0].tolist(),
                        "device_at_slot": layouts[0].tolist(),
                        "cycle": cycle,
                        "source": "greedy_PPO_policy",
                    },
                )
            print(json.dumps({"event": "evaluation", **row}), flush=True)
        if world > 1:
            values = torch.tensor([best, evaluation_lp], device=device, dtype=torch.float64)
            dist.broadcast(values, 0)
            best, evaluation_lp = float(values[0]), int(values[1])

    try:
        if evaluation_state is not None:
            json_save(run / "config.json", config)
            evaluate(evaluation_state["cycle"])
            return
        if rank == 0:
            json_save(run / "config.json", config)
            if scene_config:
                json_save(run / "scenario.json", scene_config["scenario"])
            json_save(
                run / "status.json",
                dict(**config, status="starting", cycle=start_cycle),
            )
        if args.eval_every and not args.resume:
            evaluate(0)
        for cycle in range(start_cycle + 1, args.cycles + 1):
            cycle_started = time.perf_counter()
            actions, layouts, old_log_probs, old_values, active = collect_policy(
                actor,
                env,
                plan,
                targets,
                args.envs_per_rank,
                data_generator,
                args.temperature,
                completion_prior=args.completion_prior,
                return_values=True,
                return_active=True,
                transport_history=transport_history,
            )
            rollout_seconds = time.perf_counter() - cycle_started
            lp_started = time.perf_counter()
            results, rejected = certify(pool, layouts, run, cycle, rank, "training")
            lp_seconds = time.perf_counter() - lp_started
            counts = collective_sum([len(layouts), len(layouts) - rejected], device, world)
            training_lp += int(counts[0])
            records = [
                dict(
                    episode=index,
                    action_sha256=hashlib.sha256(actions[index].tobytes()).hexdigest(),
                    layout_sha256=hashlib.sha256(layout.tobytes()).hexdigest(),
                    result=result,
                )
                for index, (layout, result) in enumerate(zip(layouts, results))
            ]
            json_save(
                run / f"trajectories_rank{rank}_cycle{cycle}.json",
                dict(
                    cycle=cycle,
                    rank=rank,
                    actions_sha256=hashlib.sha256(actions.tobytes()).hexdigest(),
                    records=records,
                ),
            )
            if counts[0] != counts[1]:
                raise RuntimeError("Training LP failed certification; PPO update skipped on all ranks")
            rewards = torch.tensor([item["improvement"] for item in results], device=device)
            histories = torch.as_tensor(actions, device=device)
            update_started = time.perf_counter()
            if device.type == "cuda" and cycle == start_cycle + 1:
                torch.cuda.reset_peak_memory_stats(device)
            diagnostics = ppo_update(
                ddp,
                optimizer,
                histories,
                old_log_probs,
                old_values,
                active,
                rewards,
                targets,
                gradient_generator,
                args,
                world,
                transport_history,
            )
            if device.type == "cuda" and cycle == start_cycle + 1:
                print(
                    json.dumps(
                        dict(
                            event="cuda_update_memory",
                            rank=rank,
                            cycle=cycle,
                            allocated_mib=torch.cuda.max_memory_allocated(device) // 2**20,
                            reserved_mib=torch.cuda.max_memory_reserved(device) // 2**20,
                        )
                    ),
                    flush=True,
                )
            update_seconds = time.perf_counter() - update_started
            updates += diagnostics["optimizer_steps"]
            episodes += int(counts[1])
            totals = collective_sum(
                [
                    float(rewards.sum()),
                    sum(item["cost"] for item in results),
                    rollout_seconds,
                    lp_seconds,
                    update_seconds,
                ],
                device,
                world,
            )
            if rank == 0:
                row = dict(
                    cycle=cycle,
                    episodes=episodes,
                    updates=updates,
                    attempted=int(counts[0]),
                    accepted=int(counts[1]),
                    training_lp_attempts=training_lp,
                    evaluation_lp_attempts=evaluation_lp,
                    mean_return=totals[0] / counts[1],
                    mean_cost=totals[1] / counts[1],
                    rollout_seconds=totals[2] / world,
                    lp_seconds=totals[3] / world,
                    update_seconds=totals[4] / world,
                    **{key: value for key, value in diagnostics.items() if key != "epochs"},
                )
                # Keep the existing CSV header on resume. JSON contains the full diagnostics.
                append_csv(metrics_path, {k: row.get(k) for k in existing_fields} if existing_fields else row)
                json_save(run / f"update_cycle{cycle}.json", diagnostics)
                print(json.dumps({"event": "cycle", **row}), flush=True)
            if args.eval_every and (cycle % args.eval_every == 0 or cycle == args.cycles):
                evaluate(cycle)
            if cycle % args.checkpoint_every == 0 or cycle == args.cycles:
                torch_save(
                    run / f"last_rank{rank}.pt",
                    dict(
                        model=actor.state_dict(),
                        optimizer=optimizer.state_dict(),
                        data_rng=data_generator.get_state(),
                        gradient_rng=gradient_generator.get_state(),
                        cycle=cycle,
                        episodes=episodes,
                        updates=updates,
                        training_lp_attempts=training_lp,
                        evaluation_lp_attempts=evaluation_lp,
                        best_cost=best,
                        config=config,
                    ),
                )
            if rank == 0:
                if (
                    cycle < args.cycles
                    and args.policy_snapshot_every
                    and cycle % args.policy_snapshot_every == 0
                ):
                    torch_save(
                        run / f"policy_cycle{cycle}.pt",
                        dict(
                            model=actor.state_dict(),
                            config=config,
                            cycle=cycle,
                            episodes=episodes,
                            updates=updates,
                            training_lp_attempts=training_lp,
                        ),
                    )
                json_save(
                    run / "status.json",
                    dict(
                        status="running",
                        cycle=cycle,
                        cycles=args.cycles,
                        episodes=episodes,
                        updates=updates,
                        training_lp_attempts=training_lp,
                        evaluation_lp_attempts=evaluation_lp,
                        best_cost=best if math.isfinite(best) else None,
                        reference_cost=lp.reference_cost,
                        wall_seconds=time.perf_counter() - started,
                        cycle_seconds=time.perf_counter() - cycle_started,
                    ),
                )
            if world > 1:
                dist.barrier()
        if rank == 0:
            torch_save(
                run / "final.pt",
                dict(
                    model=actor.state_dict(),
                    config=config,
                    cycle=args.cycles,
                    episodes=episodes,
                    updates=updates,
                    training_lp_attempts=training_lp,
                ),
            )
            json_save(
                run / "status.json",
                dict(
                    status="completed",
                    cycle=args.cycles,
                    cycles=args.cycles,
                    episodes=episodes,
                    updates=updates,
                    training_lp_attempts=training_lp,
                    evaluation_lp_attempts=evaluation_lp,
                    best_cost=best if math.isfinite(best) else None,
                    reference_cost=lp.reference_cost,
                    wall_seconds=time.perf_counter() - started,
                ),
            )
    except BaseException as error:
        failure = dict(status="failed", rank=rank, error=repr(error), detail=str(error))
        json_save(run / f"failure_rank{rank}.json", failure)
        if rank == 0:
            json_save(run / "status.json", failure)
        raise
    finally:
        pool.shutdown()
        if world > 1 and dist.is_initialized():
            dist.destroy_process_group()


if __name__ == "__main__":
    main(parse_args())
