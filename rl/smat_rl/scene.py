"""Prepare a workbench scenario on the installed SMAT2022 plant."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .env import DEFAULT_FACTORY_ID


def group_index(meta):
    return {name.casefold(): i for i, name in enumerate(meta["groups"])}


def load_scenario_file(path, factory_id=DEFAULT_FACTORY_ID):
    try:
        data = json.loads(Path(path).read_bytes())
        scene = data.get("scenario", data)
        if not isinstance(scene, dict) or not isinstance(scene.get("demands"), list):
            raise ValueError()
    except (AttributeError, OSError, ValueError) as exc:
        raise ValueError("训练场景必须是合法的 fab-job-v1 JSON 或包含 demands 的场景 JSON。") from exc
    return {
        "factory_id": factory_id,
        "scope": "full",
        "horizon_min": 10080,
        "effective_time_fraction": 0.85,
        "new_routes": [],
        **scene,
    }


def installed_products(lp):
    """Map the packed route offsets to their stable product and route IDs."""
    route_ids = lp.meta.get("product_routes", {})
    for index, part in enumerate(lp.meta["demands"]):
        route = route_ids.get(part, "r_" + part.removeprefix("part_"))
        lo, hi = lp.operations["product_offsets"][index : index + 2]
        yield index, part, route, slice(lo, hi)


def default_scenario(lp):
    return dict(
        factory_id=lp.factory_id,
        scope="full",
        horizon_min=lp.meta["horizon_min"],
        effective_time_fraction=lp.meta["eta"],
        demands=[
            dict(part=part, route=route, demand_lots=float(lp.operations["demands"][index]))
            for index, part, route, _ in installed_products(lp)
        ],
        new_routes=[],
    )


def factory_descriptor(lp):
    """Carry installed plant geometry and route IDs alongside portable results."""
    path = lp.instance / "plant.json"
    try:
        plant = json.loads(path.read_bytes())
        slots = {row["equipment_name"]: row for row in plant["slots"]}
        equipment = lp.meta["equipment"]
        if (
            len(plant["slots"]) != len(equipment)
            or len(slots) != len(equipment)
            or not isinstance(plant["fixed"], list)
            or not isinstance(plant["rails"], list)
        ):
            raise ValueError()
        for item in equipment:
            slot = slots[item["name"]]
            if slot["tool_group"] != item["group"] or any(
                not np.isclose(slot[row], item[field], rtol=0, atol=0.01)
                for row, field in (
                    ("x", "position_x"),
                    ("y", "position_y"),
                    ("width", "width"),
                    ("height", "height"),
                )
            ):
                raise ValueError()
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"工厂 {lp.factory_id} 的 plant.json 与已部署机位不一致。") from error

    groups = lp.meta["groups"]
    routes = {
        route: [
            [position, "process", groups[int(group)], float(tau), ""]
            for position, (group, tau) in enumerate(
                zip(lp.operations["group_ids"][section], lp.operations["tau"][section]), 1
            )
        ]
        for _, _, route, section in installed_products(lp)
    }
    return dict(
        factory_id=lp.factory_id,
        title=lp.meta.get("title", lp.meta.get("factory_title", lp.factory_id)),
        scene=default_scenario(lp),
        plant=plant,
        routes=routes,
        aliases=lp.meta.get("aliases", {}),
    )


def scenario_fingerprint(lp, layout):
    """Identify the LP instance and exact reference used to normalize the reward."""
    digest = hashlib.sha256(bytes.fromhex(lp.fingerprint))
    for array, dtype in (
        (lp.operations["group_ids"], "<i2"),
        (lp.operations["tau"], "<f8"),
        (lp.operations["demands"], "<f8"),
        (lp.operations["product_offsets"], "<i4"),
        ((lp.meta["horizon_min"], lp.meta["eta"]), "<f8"),
        (layout, "<i4"),
    ):
        value = np.asarray(array, dtype=dtype).tobytes()
        digest.update(len(value).to_bytes(8, "little"))
        digest.update(value)
    return digest.hexdigest()


def initial_permutation(rows, equipment):
    """Resolve a layout.csv by physical coordinates; a supplied slot ID must agree."""
    count = len(equipment)
    if rows is None:
        return np.arange(count, dtype=np.int32)
    if not isinstance(rows, list) or len(rows) != count:
        raise ValueError(f"起始布局须包含全部 {count} 台设备，每台恰好一次。")
    by_name = {m["name"]: i for i, m in enumerate(equipment)}
    xy = np.array([(m["position_x"], m["position_y"]) for m in equipment])
    layout = np.full(count, -1, np.int32)
    seen = set()
    for row in rows:
        name = row["equipment_name"]
        if name not in by_name or name in seen:
            raise ValueError(f"起始布局设备编号未知或重复：{name}")
        seen.add(name)
        machine = by_name[name]
        x, y = row["x"], row["y"]
        match = np.flatnonzero(np.max(np.abs(xy - [x, y]), axis=1) <= 0.01)
        if len(match) != 1:
            raise ValueError(f"{name} 的坐标未对应既有机位。新增机位或轨道需建立新的工厂实例。")
        slot = int(match[0])
        target, source = equipment[slot], equipment[machine]
        if layout[slot] != -1 or row.get("new_slot") not in (None, "", slot, str(slot)):
            raise ValueError(f"{name} 的坐标、机位编号或机位占用有冲突。")
        if row.get("tool_group") and row["tool_group"].casefold() != source["group"].casefold():
            raise ValueError(f"{name} 的设备组与工厂设备清单不符。")
        if row.get("bay") and row["bay"] != target["bay"]:
            raise ValueError(f"{name} 的 Bay 与坐标不符。")
        for key in ("width", "height"):
            dim = round(target[key], 1)
            if round(source[key], 1) != dim or (row.get(key) is not None and round(row[key], 1) != dim):
                raise ValueError(f"{name} 与该机位的宽高不兼容。")
        layout[slot] = machine
    return layout


def retain_interchangeable_machines(initial, proposal, groups):
    """Realize a compatible policy layout with the fewest physical machine moves.

    Both layouts fit the same slot footprints. A machine may stay exactly when
    the slot retains its process group. Swapping its ID with the current owner
    preserves both group and footprint, and cannot displace an earlier fixed ID.
    """
    placement = proposal.copy()
    location = np.argsort(placement)
    stay = (groups[initial] == groups[proposal]) & (initial != proposal)
    for slot in np.flatnonzero(stay):
        desired, current = initial[slot], placement[slot]
        other = location[desired]
        placement[slot], placement[other] = desired, current
        location[desired], location[current] = slot, other
    return placement


def apply_scenario(lp, scene):
    """Rebuild routes, LP capacities, directed flow weights and GCN features in memory."""
    meta, data = lp.meta, lp.data
    fields = {
        "factory_id",
        "scope",
        "horizon_min",
        "effective_time_fraction",
        "demands",
        "new_routes",
        "initial_layout",
    }
    unknown = scene.keys() - fields
    if unknown:
        raise ValueError(f"场景不支持字段 {'、'.join(sorted(unknown))}。物理机位和轨道沿用原厂实例。")
    if scene.get("factory_id", lp.factory_id) != lp.factory_id or scene.get("scope", "full") != "full":
        raise ValueError(f"提交场景与已选工厂实例 {lp.factory_id} 不匹配。")
    groups = group_index(meta)
    original = lp.operations
    scale_mask = original.get("piece_scaled")
    # The release publishes its product offsets in the original part-table order.
    catalog = {}
    for _, _, route, section in installed_products(lp):
        catalog[route] = (
            original["group_ids"][section],
            original["tau"][section],
            None if scale_mask is None else scale_mask[section],
        )
    new_routes = defaultdict(dict)
    for step in scene["new_routes"]:
        route, pos = step["route"], step["step"]
        if route in catalog or pos in new_routes[route]:
            raise ValueError(f"路线 {route} 与已有路线重名，或工序 {pos} 重复。")
        group = groups.get(step["stnfam"].casefold())
        if step["step_type"] == "process" and group is None:
            raise ValueError(f"路线 {route} 的设备族 {step['stnfam']} 无法映射到本厂。")
        new_routes[route][pos] = (group, step["time_min_per_lot"]) if step["step_type"] == "process" else None
    for route, positions in new_routes.items():
        ops = [v for _, v in sorted(positions.items()) if v is not None]
        if not ops:
            raise ValueError(f"路线 {route} 至少需要一道加工工序。")
        ids, tau = zip(*ops)
        catalog[route] = np.asarray(ids, np.int16), np.asarray(tau, np.float64), None

    time_capacity = scene["horizon_min"] * scene["effective_time_fraction"]
    if not np.isfinite(time_capacity) or time_capacity <= 0:
        raise ValueError("计划期和有效产能系数必须给出正的有限加工容量。")
    group_load = np.zeros(len(groups))
    group_parts = np.zeros(len(groups))
    flow = np.zeros_like(data["flow_weights"])
    ids, times, loads, offsets = [], [], [], [0]
    parts = set()
    for product in scene["demands"]:
        part, route, lots = product["part"], product["route"], product["demand_lots"]
        if part in parts or route not in catalog:
            raise ValueError(f"产品 {part} 重复或尚未定义路线 {route}。")
        if not np.isfinite(lots) or lots < 0:
            raise ValueError(f"产品 {part} 的需求必须为非负有限数。")
        parts.add(part)
        if not lots:
            continue
        g, tau, piece_scaled = catalog[route]
        pieces = product.get("pieces_per_lot", 25)
        if pieces != 25 and piece_scaled is None and route not in new_routes:
            raise ValueError("本厂工序文件缺少按片计时标记，须更新 operations.npz 才能更改每批片数。")
        if piece_scaled is not None and pieces != 25:
            tau = np.where(piece_scaled, tau * pieces / 25, tau)
        if offsets[-1] + len(g) > 30000:
            raise ValueError("一个任务最多可展开 30,000 道加工工序。")
        ids.append(g)
        times.append(tau)
        loads.append(lots)
        offsets.append(offsets[-1] + len(g))
        np.add.at(group_load, g, tau * lots)
        np.add.at(flow, (g[:-1], g[1:]), lots)
        group_parts[np.unique(g)] += 1
    if not ids:
        raise ValueError("至少需要一个有正需求的产品。")
    utilization = group_load / (data["inventory"].astype(np.float64) * time_capacity)
    peak = int(utilization.argmax())
    if not np.isfinite(utilization).all() or utilization[peak] > 1 + 1e-10:
        raise ValueError(
            f"订单超过设备组 {meta['groups'][peak]} 的可用机时，负荷为 {utilization[peak]:.1%}。"
        )
    operations = dict(
        group_ids=np.concatenate(ids),
        tau=np.concatenate(times),
        demands=np.asarray(loads),
        product_offsets=np.asarray(offsets, np.int32),
    )
    same_routes = all(np.array_equal(original[k], v) for k, v in operations.items())
    same_capacity = (
        scene["horizon_min"] == meta["horizon_min"] and scene["effective_time_fraction"] == meta["eta"]
    )
    if same_routes and same_capacity:
        return True
    static = data["static_graph"].copy()
    static[:, 3] = utilization
    static[:, 4] = group_parts / len(ids)
    lp.operations = operations
    lp.data = {**data, "flow_weights": flow, "static_graph": static}
    lp.meta = {**meta, "horizon_min": scene["horizon_min"], "eta": scene["effective_time_fraction"]}
    lp.original_operations = False
    return False


def layout_rows(equipment, permutation, initial):
    origin = np.argsort(initial)
    return [
        dict(
            equipment_name=equipment[m]["name"],
            tool_group=equipment[m]["group"],
            bay=s["bay"],
            x=s["position_x"],
            y=s["position_y"],
            width=s["width"],
            height=s["height"],
            original_slot=int(origin[m]),
            new_slot=i,
        )
        for i, (m, s) in enumerate(zip(permutation, equipment))
    ]
