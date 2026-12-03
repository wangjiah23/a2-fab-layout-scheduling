"""Run scene changes through the public model inputs, including the group's layout.csv."""

import csv
import io
import json
import tempfile
import unittest
from copy import copy
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import torch

from smat_rl.env import configure_slot_compatibility
from smat_rl.infer_scene import solve
from smat_rl.lp.instance import OriginalSlotLP
from smat_rl.lp.paths import PathLP
from smat_rl.lp.workers import SlotPathWorkers
from smat_rl.runtime import trim_csv_after_cycle
from smat_rl.scene import apply_scenario, initial_permutation, retain_interchangeable_machines
from smat_rl.train import configure_training_scene


class SceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = OriginalSlotLP()

    def setUp(self):
        self.lp = copy(self.base)
        self.scene = dict(
            horizon_min=10080,
            effective_time_fraction=0.85,
            new_routes=[],
            demands=[
                dict(part=p, route="r_" + p.removeprefix("part_"), demand_lots=d)
                for p, d in self.base.meta["demands"].items()
            ],
        )

    def test_reference_and_changed_mix(self):
        self.assertTrue(apply_scenario(self.lp, self.scene))
        self.scene["demands"][0]["demand_lots"] -= 5
        self.scene["demands"][4]["demand_lots"] += 5
        self.assertFalse(apply_scenario(self.lp, self.scene))
        for field in ("flow_weights", "static_graph"):
            self.assertFalse(np.array_equal(self.base.data[field], self.lp.data[field]))
        np.testing.assert_equal(len(self.lp.operations["group_ids"]), 3866)

    def test_new_route_replaces_built_in_edges_and_rejects_overload(self):
        group = self.base.meta["groups"]
        self.scene.update(
            new_routes=[
                dict(route="custom", step=2, step_type="delay", stnfam="", time_min_per_lot=30),
                dict(
                    route="custom", step=3, step_type="process", stnfam=group[1].lower(), time_min_per_lot=6
                ),
                dict(route="custom", step=1, step_type="process", stnfam=group[0], time_min_per_lot=4),
            ],
            demands=[dict(part="A", route="custom", demand_lots=8)],
        )
        self.assertFalse(apply_scenario(self.lp, self.scene))
        np.testing.assert_array_equal(self.lp.operations["group_ids"], [0, 1])
        np.testing.assert_array_equal(self.lp.operations["tau"], [4, 6])
        self.assertEqual(self.lp.data["flow_weights"].sum(), 8)
        self.assertEqual(self.lp.data["flow_weights"][0, 1], 8)
        self.scene["demands"][0]["demand_lots"] = 1e7
        with self.assertRaisesRegex(ValueError, "可用机时"):
            apply_scenario(copy(self.base), self.scene)

    def test_pieces_scale_only_piece_and_batch_operations(self):
        self.scene["demands"][0]["pieces_per_lot"] = 12
        apply_scenario(self.lp, self.scene)
        old = self.base.operations
        first = slice(0, old["product_offsets"][1])
        np.testing.assert_allclose(
            self.lp.operations["tau"][first],
            old["tau"][first] * np.where(old["piece_scaled"][first], 12 / 25, 1),
        )

    def test_legacy_release_validates_piece_scaling_when_requested(self):
        self.lp.operations = {
            key: value for key, value in self.lp.operations.items() if key != "piece_scaled"
        }
        self.assertTrue(apply_scenario(self.lp, self.scene))
        self.scene["demands"][0]["pieces_per_lot"] = 12
        with self.assertRaisesRegex(ValueError, "按片计时"):
            apply_scenario(self.lp, self.scene)

    def two_group_order(self, lots):
        self.scene.update(
            demands=[dict(part="P", route="R", demand_lots=lots)],
            new_routes=[
                dict(route="R", step=i + 1, step_type="process", stnfam=g, time_min_per_lot=2.0)
                for i, g in enumerate(self.lp.meta["groups"][:2])
            ],
        )

    def test_shortest_route_fulfils_a_small_positive_demand(self):
        self.two_group_order(1e-10)
        apply_scenario(self.lp, self.scene)
        lp = PathLP(self.lp)
        identity = np.arange(len(self.lp.data["group_ids"]))
        result = lp.shortest_feasible(identity)
        self.assertGreater(result["cost"], 0)
        self.assertEqual(result["paths"][0][2], 1e-10)
        self.assertLessEqual(result["global_relative_gap_bound"], 1e-7)
        self.assertAlmostEqual(result["loads"].sum(), 4e-10, delta=1e-20)

    def test_training_uses_scenario_reference_and_rejects_cross_scenario_resume(self):
        self.two_group_order(2)
        self.scene["initial_layout"] = self.team_layout_rows()
        configure_slot_compatibility(self.lp, "footprint")
        prototype = copy(self.lp)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            path.write_text(json.dumps({"scenario": self.scene}), encoding="utf-8")
            metadata = configure_training_scene(self.lp, path, None, 0, 1, None)
            expected = PathLP(self.lp).shortest_feasible(self.lp.reference_layout)
            self.assertAlmostEqual(self.lp.reference_cost, expected["cost"])
            raw = np.arange(len(self.lp.data["classes"]), dtype=np.int32)
            workers = SlotPathWorkers(self.lp, self.lp.seed_flow, workers=1)
            try:
                result = workers.submit(raw).result()
            finally:
                workers.shutdown()
            self.assertEqual(result["improvement"], 1 - result["cost"] / expected["cost"])
            self.assertGreater(result["changed_slots"], 0)
            saved = {**metadata, "reference_cost": self.lp.reference_cost}
            resumed = copy(prototype)
            self.assertEqual(configure_training_scene(resumed, None, saved, 0, 1, None), metadata)
            self.assertEqual(resumed.reference_cost, self.lp.reference_cost)
            self.scene["demands"][0]["demand_lots"] = 4
            path.write_text(json.dumps({"scenario": self.scene}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "检查点不匹配"):
                configure_training_scene(copy(prototype), path, saved, 0, 1, None)
            changed = copy(prototype)
            second = configure_training_scene(changed, path, None, 0, 1, None)
            self.assertNotEqual(second["scenario_fingerprint"], metadata["scenario_fingerprint"])
            self.assertAlmostEqual(changed.reference_cost, 2 * expected["cost"])

    def test_training_rejects_a_route_with_zero_reference_cost(self):
        self.two_group_order(2)
        self.scene["new_routes"].pop()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scene.json"
            path.write_text(json.dumps(self.scene), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "运输成本为零"):
                configure_training_scene(self.lp, path, None, 0, 1, None)

    def test_resume_discards_an_uncommitted_cycle_from_the_curve(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metrics.csv"
            path.write_text("cycle,mean_cost\n1,8\n2,13\n3,", encoding="utf-8")
            self.assertEqual(trim_csv_after_cycle(path, 1), ["cycle", "mean_cost"])
            self.assertEqual(path.read_text(encoding="utf-8"), "cycle,mean_cost\n1,8\n")

    @staticmethod
    def team_layout_rows():
        sample = (
            Path(__file__).resolve().parents[2] / "sample_app/周报演示应用/导入示例/03_启发式全厂布局.csv"
        )
        with sample.open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            for key in ("x", "y", "width", "height"):
                row[key] = float(row[key])
        return rows

    def test_team_layout_resolves_physical_slots(self):
        rows = self.team_layout_rows()
        eq = self.base.meta["equipment"]
        layout = initial_permutation(rows, eq)
        np.testing.assert_array_equal(np.sort(layout), np.arange(1068))
        self.assertEqual(eq[layout[int(rows[0]["new_slot"])]]["name"], rows[0]["equipment_name"])
        rows[0]["x"] += 100
        with self.assertRaisesRegex(ValueError, "既有机位"):
            initial_permutation(rows, eq)

    def test_minimum_moves_for_policy_group_layout(self):
        groups = np.array([0, 0, 0, 1, 1, 1, 2, 2])
        initial = np.array([7, 5, 2, 1, 0, 4, 6, 3])
        raw = np.array([6, 4, 1, 3, 2, 0, 5, 7])
        selected = retain_interchangeable_machines(initial, raw, groups)
        np.testing.assert_array_equal(np.sort(selected), np.arange(len(groups)))
        np.testing.assert_array_equal(groups[selected], groups[raw])
        np.testing.assert_array_equal(selected != initial, groups[raw] != groups[initial])

    def test_equivalent_candidates_share_certified_cost_and_preserve_replay(self):
        groups = self.base.meta["groups"]
        self.two_group_order(3)
        raw = np.arange(len(self.base.data["group_ids"]), dtype=np.int32)
        a, b = np.flatnonzero(self.base.data["type_ids"] == self.base.data["type_ids"][0])[:2]
        raw[a], raw[b] = raw[b], raw[a]
        actions = np.argsort(raw)[self.base.data["order"]]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("smat_rl.infer_scene.read_policy", return_value=({"cycle": 120}, "abc")),
            patch("smat_rl.infer_scene.policy_layout", return_value=(actions, raw, np.array([], dtype=int))),
        ):
            directory = Path(tmp)
            (directory / "request.json").write_text(json.dumps({"scenario": self.scene}), encoding="utf-8")
            solve(directory, Path("active.pt"), torch.device("cpu"), Path("previous.pt"), 42)
            package = json.loads((directory / "result.json").read_bytes())
            self.assertEqual(package["selection"], "initial")
            self.assertEqual(package["metrics"]["lp_count"], 1)
            self.assertEqual(package["metrics"]["policy_moved"], 2)
            self.assertEqual(package["metrics"]["moved"], 0)
            self.assertEqual(package["replay"]["slots"], actions.tolist())
            self.assertEqual(len(package["policy_layout"]), len(raw))
            self.assertEqual([c["mode"] for c in package["candidates"]], ["greedy", "sample", "greedy"])
            self.assertEqual(package["candidates"][1]["seed"], 42)
            self.assertEqual(sum(c["selected_for_replay"] for c in package["candidates"]), 1)
            self.assertEqual(package["certificates"]["input"], package["certificates"]["policy"])
            with ZipFile(directory / "simulation-input.zip") as zip_file:

                def table(name):
                    return list(csv.DictReader(io.StringIO(zip_file.read(name).decode("utf-8-sig"))))

                paths = table("product_paths.csv")
                self.assertAlmostEqual(sum(float(r["allocated_lots"]) for r in paths), 3)
                self.assertTrue(all(len(json.loads(r["equipment_path"])) == 2 for r in paths))
                self.assertEqual([r["tool_group"] for r in table("process_operations.csv")], groups[:2])

    def test_winning_trace_comes_from_the_sample_when_fallback_runs_last(self):
        self.two_group_order(3)
        equipment = self.lp.meta["equipment"]
        identity = np.arange(len(equipment), dtype=np.int32)
        improved = initial_permutation(self.team_layout_rows(), equipment)
        candidates = [
            (np.argsort(layout)[self.lp.data["order"]], layout, np.array([], dtype=int))
            for layout in (identity, improved, identity)
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "smat_rl.infer_scene.read_policy", side_effect=[({"cycle": 300}, "a"), ({"cycle": 120}, "b")]
            ),
            patch("smat_rl.infer_scene.policy_layout", side_effect=candidates),
        ):
            root = Path(tmp)
            (root / "request.json").write_text(json.dumps({"scenario": self.scene}), encoding="utf-8")
            solve(root, Path("main.pt"), torch.device("cpu"), Path("older.pt"), sample_seed=42)
            report = json.loads((root / "result.json").read_bytes())
        self.assertEqual(report["selection"], "policy")
        self.assertEqual(report["metrics"]["lp_count"], 2)
        self.assertEqual(report["replay"]["cycle"], 300)
        self.assertEqual(report["replay"]["seed"], 42)
        self.assertEqual(report["replay"]["slots"], candidates[1][0].tolist())
        self.assertTrue(report["candidates"][1]["selected_for_replay"])
        self.assertLess(report["metrics"]["policy_cost"], report["certificates"]["input"]["lower_bound"])
