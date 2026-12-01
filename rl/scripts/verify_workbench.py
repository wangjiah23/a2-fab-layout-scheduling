"""Verify an exported workbench ZIP against the released factory without rerunning the solver."""

import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

import numpy as np


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(archive_path, factory):
    machines = json.loads((factory / "instance.json").read_bytes())["equipment"]
    with np.load(factory / "arrays.npz", allow_pickle=False) as data:
        order, distances = data["order"], data["distances"]
    with ZipFile(archive_path) as archive:

        def rows(name):
            with archive.open(name) as data, io.TextIOWrapper(data, encoding="utf-8-sig") as stream:
                return list(csv.DictReader(stream))

        result = json.loads(archive.read("result.json"))
        metrics = result["metrics"]
        check(metrics == json.loads(archive.read("summary.json")), "Result and summary disagree")
        slots = {m["name"]: i for i, m in enumerate(machines)}
        layout_csv = rows("layout.csv")
        layout = {r["equipment_name"]: int(r["new_slot"]) for r in layout_csv}
        check(len(layout_csv) == len(slots) and layout.keys() == slots.keys(), "Incorrect inventory")
        check(set(layout.values()) == set(slots.values()), "A physical slot was duplicated or omitted")
        check(layout == {r["equipment_name"]: r["new_slot"] for r in result["layout"]}, "Layout mismatch")
        for row in layout_csv:
            name = row["equipment_name"]
            site, machine = machines[layout[name]], machines[slots[name]]
            check((float(row["x"]), float(row["y"])) == (site["position_x"], site["position_y"]), name)
            check(all(round(site[k], 1) == round(machine[k], 1) for k in ("width", "height")), name)

        policy_slots = {
            r["equipment_name"]: r["new_slot"] for r in result.get("policy_layout", result["layout"])
        }
        expected_actions = [policy_slots[machines[i]["name"]] for i in order]
        check(
            result["replay"]["slots"] == expected_actions, "Recorded actions do not reproduce the candidate"
        )
        if digest := result["replay"].get("actions_sha256"):
            raw = np.asarray(expected_actions, dtype="<i4").tobytes()
            check(hashlib.sha256(raw).hexdigest() == digest, "Replay digest mismatch")
        cost = 0.0
        for row in rows("transport_flow.csv"):
            a, b = layout[row["source_equipment"]], layout[row["target_equipment"]]
            distance = float(distances[a, b])
            check(math.isclose(distance, float(row["path_distance"])), "Incorrect directed port distance")
            cost += float(row["flow_lots"]) * distance
        check(math.isclose(cost, metrics["optimized_cost"], rel_tol=1e-7, abs_tol=0.1), "Cost mismatch")
        if "product_paths.csv" in archive.namelist():
            delivered = Counter()
            for row in rows("product_paths.csv"):
                delivered[row["part"]] += float(row["allocated_lots"])
            demands = {
                p["part"]: p["demand_lots"] for p in result["scenario"]["demands"] if p["demand_lots"] > 0
            }
            check(delivered.keys() == demands.keys(), "Product inventory mismatch")
            for part, lots in demands.items():
                check(math.isclose(lots, delivered[part], rel_tol=1e-7), "Unfulfilled demand for " + part)
    return cost


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument(
        "--factory", type=Path, default=Path(__file__).resolve().parents[1] / "data/original_slot_instance"
    )
    args = parser.parse_args()
    for path in args.archives:
        print(f"{path.name}  verified cost {verify(path, args.factory):,.3f}")
