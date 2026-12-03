"""Generate the data-derived North Cell equipment and directed transport instance."""

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(
    description="Rebuild the North Cell demonstration from SMAT and SMT source data"
)
parser.add_argument("--source-repo", type=Path, required=True)
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
sys.path.insert(0, str(root / "rl"))
sys.path.insert(0, str(args.source_repo.resolve() / "scripts"))
from e0_data_audit import load_smat, read_tsv  # noqa: E402
from e1_reference_lp import (  # noqa: E402
    build_equipment_distance_matrix,
    build_operations,
    build_rail_graph,
    equipment_and_ports,
)

from smat_rl.lp.instance import OriginalSlotLP  # noqa: E402
from smat_rl.lp.paths import PathLP  # noqa: E402

pack = args.out.resolve()
instance = pack / "instance"
instance.mkdir(parents=True, exist_ok=True)
source = args.source_repo.resolve() / "data"
workbook = source / "SMAT2022/General Data/dataset 4/SMAT_2022_Model_Data_-_LVHM_E.xlsx"
smt = source / "SMT2020_LVHM"
smat = load_smat(workbook)
tools = {row["STN"] for row in read_tsv(smt / "tool.txt.1l")}
registered, full_by_group, warnings = equipment_and_ports(smat, tools)
assert not warnings, warnings
full_ops, base_lots, warnings = build_operations(
    {"directory": smt, "parts": read_tsv(smt / "part.txt"), "orders": read_tsv(smt / "order.txt")},
    full_by_group,
    10080,
    0.25,
)
assert not warnings, warnings
full_by_product = defaultdict(list)
for row in full_ops:
    full_by_product[row["part"]].append(row)

excerpts = {"part_1": slice(0, 65), "part_5": slice(42, 111), "part_10": slice(279, 343)}
routes_by_part = {part: full_by_product[part][segment] for part, segment in excerpts.items()}
assert all(len(seq) >= 60 for seq in routes_by_part.values())
route_ids = {part: seq[0]["route"] for part, seq in routes_by_part.items()}
groups = sorted({op["stnfam"] for sequence in routes_by_part.values() for op in sequence})
idx = {group: i for i, group in enumerate(groups)}
chosen = []
for group in groups:
    candidates = [registered[i] for i in full_by_group[group]]
    target = min(4, len(candidates))
    for i in np.linspace(0, len(candidates) - 1, target, dtype=int):
        chosen.append(candidates[i])
# Preserve the rough original ordering of technology neighborhoods, then fit an independent compact site.
chosen.sort(key=lambda row: (row["position_x"], row["position_y"], row["name"]))
n = len(chosen)
eta, horizon = 0.85, 10080.0
baseline_work = Counter()
for part, sequence in routes_by_part.items():
    for op in sequence:
        baseline_work[op["stnfam"]] += op["tau_per_lot"] * base_lots[part]
inventory_dict = Counter(row["group"] for row in chosen)
peak = max(baseline_work[g] / (inventory_dict[g] * eta * horizon) for g in groups)
lot_scale = 0.7 / peak
demands = {part: round(base_lots[part] * lot_scale, 4) for part in routes_by_part}
assert all(d > 0 for d in demands.values())

html = next((root / "sample_app").glob("*/晶圆厂布局工作台.html")).read_text()
old = json.loads(re.search(r'<script id="archive" type="application/json">([\s\S]*?)</script>', html)[1])
area_by_name = {machine["equipment_name"]: machine["area"] for machine in old["plant"]["slots"]}
stockers = [row for row in old["plant"]["fixed"] if str(row["tool_group"]).lower().startswith("stocker")]
if len(stockers) < 8:
    stockers = old["plant"]["fixed"]
assert len(stockers) >= 8
bay_rows = (4, 3)
lane_count = 2 * sum(bay_rows)
machines_per_lane = max(len(s) for s in np.array_split(np.arange(n), lane_count))
height = max(row["height"] for row in chosen)
width = max(row["width"] for row in chosen)
pitch = math.ceil(height + 1600)
spine = 2100
inner_height = 5000
rail_half_width = 3280
span = rail_half_width * 2 + 2 * width + 6800
bay_length = (machines_per_lane + 1) * pitch
addresses, rails, metadata, plant_slots, fixed, raster_index = {}, [], [], [], [], []
rack = {}


def point(name, x, y):
    addresses[name] = (x, y)
    return name


def edge(source_name, target_name, bay):
    assert source_name != target_name
    start = addresses[source_name]
    end = addresses[target_name]
    assert start != end and (start[0] == end[0] or start[1] == end[1])
    label = f"NL-{len(rails) + 1:03d}"
    rails.append({"NAME": label, "FROM_NODE": source_name, "TO_NODE": target_name, "BAY_NAME": bay})
    return label


for side_idx, (side, quantity) in enumerate(zip("AB", bay_rows)):
    direction = 1 if side == "A" else -1
    axis_start = 0 if side == "A" else 0.5 * span
    for j in range(quantity):
        bay = f"N{side}{j + 1}"
        center = axis_start + j * span
        left, right = center - rail_half_width, center + rail_half_width
        x_values = (left, right) if side == "A" else (right, left)
        end_y = direction * (inner_height + bay_length)
        gate_names = [point(f"{bay}-G{k}", x, direction * spine) for k, x in enumerate(x_values)]
        inner_names = [point(f"{bay}-I{k}", x, direction * inner_height) for k, x in enumerate(x_values)]
        outer_names = [point(f"{bay}-O{k}", x, end_y) for k, x in enumerate(x_values)]
        edge(gate_names[0], inner_names[0], bay)
        outward = edge(inner_names[0], outer_names[0], bay)
        edge(outer_names[0], outer_names[1], bay)
        inward = edge(outer_names[1], inner_names[1], bay)
        edge(inner_names[1], gate_names[1], bay)
        rack[bay] = (x_values, direction, outward, inward)
        stock = dict(stockers[len(fixed)])
        stock.update(bay=bay, x=center, y=end_y + direction * (stock["height"] / 2 + 1750))
        fixed.append(stock)

end_west = min(x for x, _ in addresses.values()) - 5000
end_east = max(x for x, _ in addresses.values()) + 5000
for direction in (1, -1):
    point(f"spine-west-{direction}", end_west, direction * spine)
    point(f"spine-east-{direction}", end_east, direction * spine)
    all_nodes = sorted(
        [name for name, (x, y) in addresses.items() if y == direction * spine],
        key=lambda p: direction * addresses[p][0],
    )
    for start, end in zip(all_nodes, all_nodes[1:]):
        edge(start, end, "NAisle")
edge("spine-east-1", "spine-east--1", "NAisle")
edge("spine-west--1", "spine-west-1", "NAisle")

for lane_index, portion in enumerate(np.array_split(np.arange(n), lane_count)):
    bay_index, side = divmod(lane_index, 2)
    bay = list(rack)[bay_index]
    x_values, direction, outside, inside = rack[bay]
    x = x_values[side]
    width_dir = -1 if x < max(x_values) else 1
    lane_y = range(len(portion)) if side == 0 else range(len(portion) - 1, -1, -1)
    for index, row in zip(portion, lane_y):
        machine = dict(chosen[int(index)])
        distance = (row + 1) * pitch
        slot_x = x + width_dir * (1100 + machine["width"] / 2)
        slot_y = direction * (inner_height + distance)
        rail_name = outside if side == 0 else inside
        offset = distance if side == 0 else bay_length - distance
        machine.update(
            index=len(metadata),
            bay=bay,
            position_x=slot_x,
            position_y=slot_y,
            rail_name=rail_name,
            port_distance=float(offset),
            port_name=machine["name"] + "-NEW-PORT",
            port_selection="designed-aisle",
        )
        metadata.append(machine)
        plant_slots.append(
            dict(
                equipment_name=machine["name"],
                tool_group=machine["group"],
                bay=bay,
                x=slot_x,
                y=slot_y,
                width=machine["width"],
                height=machine["height"],
                area=area_by_name[machine["name"]],
                new_slot=len(metadata) - 1,
            )
        )
        raster_index.append(row * lane_count + lane_index)

rail_source = {
    "Address": [dict(NAME=name, POSITION_X=x, POSITION_Y=y) for name, (x, y) in addresses.items()],
    "Rail": rails,
}
graph, node_ids, rail_meta, stats = build_rail_graph(rail_source, "manhattan")
assert stats["bad_edges"] == 0
distances, stats = build_equipment_distance_matrix(metadata, rail_meta, node_ids, graph)
assert stats["unreachable_equipment_pairs"] == 0
assert np.any(distances != distances.T) and np.all(np.diag(distances) == 0)
# Machines have independent slot sites and their footprint rectangles are disjoint, including fixed infrastructure.
for i, a in enumerate([*plant_slots, *fixed]):
    for b in [*plant_slots, *fixed][i + 1 :]:
        assert (
            abs(a["x"] - b["x"]) >= (a["width"] + b["width"]) / 2
            or abs(a["y"] - b["y"]) >= (a["height"] + b["height"]) / 2
        ), (a, b)

group_ids = np.array([idx[e["group"]] for e in metadata], dtype=np.int16)
inventory = np.bincount(group_ids, minlength=len(groups)).astype(np.int16)
footprint = [(round(e["width"], 1), round(e["height"], 1)) for e in metadata]
class_keys = sorted(set(footprint))
classes = np.asarray([class_keys.index(value) for value in footprint], dtype=np.int16)
type_keys = sorted({(int(cls), int(group)) for cls, group in zip(classes, group_ids)})
type_lookup = {key: i for i, key in enumerate(type_keys)}
type_ids = np.asarray(
    [type_lookup[(int(cls), int(group))] for cls, group in zip(classes, group_ids)], dtype=np.int16
)
counts = np.bincount(type_ids, minlength=len(type_keys)).astype(np.int16)
order = np.array(sorted(range(n), key=lambda i: (int(type_ids[i]), i)), dtype=np.int16)
assert len(set(raster_index)) == n
xys = np.array([(m["position_x"], m["position_y"]) for m in metadata])
xy = (xys - xys.min(0)) / np.maximum(np.ptp(xys, axis=0), 1)
dimensions = np.array([(m["width"], m["height"]) for m in metadata])
features = np.c_[
    xy,
    dimensions / dimensions.max(0),
    [((list(rack).index(m["bay"]) % 4) + 1) / 4 for m in metadata],
    [m["bay"].startswith("NA") for m in metadata],
].astype(np.float32)
flows = np.zeros((len(groups), len(groups)), dtype=np.float32)
work = Counter()
coverage = defaultdict(set)
ids, times, piece_scaled, offsets = [], [], [], [0]
for part, sequence in routes_by_part.items():
    demand = demands[part]
    for a, b in zip(sequence, sequence[1:]):
        flows[idx[a["stnfam"]], idx[b["stnfam"]]] += demand
    for op in sequence:
        g = op["stnfam"]
        ids.append(idx[g])
        times.append(op["tau_per_lot"])
        piece_scaled.append(op["ptper"] in ("per_piece", "per_batch"))
        work[g] += op["tau_per_lot"] * demand
        coverage[g].add(part)
    offsets.append(len(times))
static = np.array(
    [
        [
            inventory[i] / inventory.max(),
            np.mean(dimensions[group_ids == i, 1]) / height,
            1.0,
            work[g] / (horizon * eta * inventory[i]),
            len(coverage[g]) / len(routes_by_part),
            1.0,
        ]
        for i, g in enumerate(groups)
    ],
    dtype=np.float32,
)
assert 0.65 < static[:, 3].max() < 0.75
factory_id = "SMAT2022-NORTH-CELL"
meta = {
    "factory_id": factory_id,
    "scope": "full",
    "title": "北区试验厂",
    "equipment": metadata,
    "groups": groups,
    "types": [{"group": groups[g], "class": c} for c, g in type_keys],
    "class_keys": class_keys,
    "image_shape": [machines_per_lane, lane_count],
    "fixed_amhs_count": len(fixed),
    "machines": n,
    "slots": n,
    "physical_steps": len(times),
    "horizon_min": horizon,
    "eta": eta,
    "demands": demands,
    "product_routes": route_ids,
    "demand_scale": lot_scale,
    "reference_cost": 0,
    "source": {
        "workbook": workbook.name,
        "sha256": hashlib.sha256(workbook.read_bytes()).hexdigest(),
        "route_processing_slices": {k: [v.start, v.stop] for k, v in excerpts.items()},
        "geometry": "Independent seven-Bay experimental geometry synthesized for the selected source equipment. Actual equipment dimensions and process times are retained. Rails and ports are independently designed.",
    },
}
plant = dict(
    slots=plant_slots,
    fixed=fixed,
    rails=[[rail["BAY_NAME"], *addresses[rail["FROM_NODE"]], *addresses[rail["TO_NODE"]]] for rail in rails],
)
scene = dict(
    factory_id=factory_id,
    scope="full",
    horizon_min=horizon,
    effective_time_fraction=eta,
    demands=[dict(part=p, route=route_ids[p], demand_lots=lots) for p, lots in demands.items()],
    new_routes=[],
)
descriptor = {
    "factory_id": factory_id,
    "title": f"北区试验厂 · {n} 台设备",
    "scene": scene,
    "routes": {
        route_ids[p]: [[op["step"], "process", op["stnfam"], op["tau_per_lot"], op["desc"]] for op in ops]
        for p, ops in routes_by_part.items()
    },
    "aliases": {op["raw_stnfam"]: op["stnfam"] for ops in routes_by_part.values() for op in ops},
}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


save(instance / "instance.json", meta)
save(instance / "plant.json", plant)
save(pack / "factory.json", descriptor)
save(pack / "scene.json", dict(schema="fab-job-v1", method="rl", scenario=scene))
save(
    pack / "rail_ports.json",
    dict(
        **rail_source,
        ports=[
            {key: e[key] for key in ("name", "port_name", "rail_name", "port_distance")} for e in metadata
        ],
    ),
)
np.savez_compressed(
    instance / "arrays.npz",
    classes=classes,
    slot_class=classes,
    type_ids=type_ids,
    type_class=np.array([c for c, g in type_keys], dtype=np.int16),
    type_group=np.array([g for c, g in type_keys], dtype=np.int16),
    order=order,
    machine_order=order,
    sequence=type_ids[order],
    group_ids=group_ids,
    counts=counts,
    inventory=inventory,
    distances=distances,
    flow_weights=flows,
    static_graph=static,
    raster_index=np.array(raster_index, dtype=np.int64),
    slot_features=features,
)
np.savez_compressed(
    instance / "operations.npz",
    group_ids=np.array(ids, dtype="<i2"),
    tau=np.array(times, dtype="<f8"),
    product_offsets=np.array(offsets, dtype="<i4"),
    demands=np.array(list(demands.values()), dtype="<f8"),
    piece_scaled=np.array(piece_scaled, dtype=np.bool_),
)

with (pack / "initial_layout.csv").open("w", encoding="utf-8-sig", newline="") as handle:
    fields = ["equipment_name", "tool_group", "bay", "x", "y", "width", "height", "new_slot"]
    writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(plant_slots)
lp = OriginalSlotLP(instance)
solver = PathLP(lp)
layout = np.arange(n, dtype=np.int32)
solved = solver.shortest_feasible(layout) or solver.solve(layout)
assert solved["cost"] > 0
meta["reference_cost"] = solved["cost"]
save(instance / "instance.json", meta)
save(
    pack / "validation.json",
    {
        "factory_id": factory_id,
        "equipment": n,
        "tool_groups": len(groups),
        "bays": len(rack),
        "rails": len(rails),
        "all_directed_port_pairs": n * n,
        "reference_cost": solved["cost"],
        "primal_infeasibility": solved["primal_infeasibility"],
        "global_relative_gap_bound": solved["global_relative_gap_bound"],
        "max_utilization": float(static[:, 3].max()),
        "product_demands_lots": demands,
        "manufacturing_operations": len(times),
        "machine_positions_unchanged_from_source": sum(
            (m["position_x"], m["position_y"]) == (s["position_x"], s["position_y"])
            for m, s in zip(metadata, chosen)
        ),
        "selected_source_machine_count": len(chosen),
        "maximum_track_length": float(max(rail["length"] for rail in rail_meta.values())),
    },
)
print((pack / "validation.json").read_text())
