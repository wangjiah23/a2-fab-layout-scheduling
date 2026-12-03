"""Exercise the independent factory path using new geometry and its own PPO checkpoint."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import torch

from smat_rl.cli import parse_args
from smat_rl.infer_scene import solve
from smat_rl.lp.instance import OriginalSlotLP
from smat_rl.scene import factory_descriptor
from smat_rl.train import main as train


def write_factory(path, factory_id):
    """A four-machine, two-group factory with no legacy LP assets."""
    path.mkdir()
    x, y = np.array([0, 8, 23, 40]), np.array([1, 1, 11, 1])
    groups = ("Etch", "Inspect")
    ids = np.array([0, 0, 1, 1], np.int16)
    equipment = [
        dict(
            name=f"M{i + 1}",
            group=groups[group],
            bay="B1",
            width=2,
            height=3,
            position_x=int(x[i]),
            position_y=int(y[i]),
        )
        for i, group in enumerate(ids)
    ]
    (path / "instance.json").write_text(
        json.dumps(
            dict(
                factory_id=factory_id,
                title="Four-machine validation plant",
                equipment=equipment,
                groups=groups,
                types=[dict(group=g, **{"class": 0}) for g in groups],
                image_shape=[3, 4],
                physical_steps=2,
                horizon_min=100.0,
                eta=0.85,
                demands={"prototype": 3.0},
                product_routes={"prototype": "pilot-route"},
            )
        )
    )
    np.savez(
        path / "arrays.npz",
        classes=np.zeros(4, np.int16),
        type_ids=ids,
        type_group=np.arange(2, dtype=np.int16),
        group_ids=ids,
        inventory=np.bincount(ids),
        counts=np.bincount(ids),
        order=np.arange(4, dtype=np.int16),
        distances=(abs(x[:, None] - x) + abs(y[:, None] - y) + 3 * (x[:, None] < x)).astype(float),
        flow_weights=np.array([[0.0, 3.0], [0.0, 0.0]]),
        static_graph=np.zeros((2, 6), dtype=np.float32),
        slot_features=np.zeros((4, 6), dtype=np.float32),
        raster_index=np.array([0, 1, 6, 11]),
    )
    np.savez(
        path / "operations.npz",
        group_ids=np.array([0, 1], dtype=np.int16),
        tau=np.array([2.0, 4.0]),
        product_offsets=np.array([0, 2], dtype=np.int32),
        demands=np.array([3.0]),
    )
    plant = dict(
        slots=[
            dict(
                equipment_name=m["name"],
                tool_group=m["group"],
                x=m["position_x"],
                y=m["position_y"],
                bay=m["bay"],
                width=m["width"],
                height=m["height"],
            )
            for m in equipment
        ],
        rails=[["B1", 0, 1, 40, 1]],
        fixed=[],
    )
    (path / "plant.json").write_text(json.dumps(plant))


class VariableFactoryTests(unittest.TestCase):
    def test_train_and_infer_with_a_distinct_machine_count_and_geometry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            instance, training, job = root / "plant", root / "train", root / "job"
            write_factory(instance, "four-machine")
            original = OriginalSlotLP(instance)
            self.assertIsNone(original.arc_matrix)
            factory = factory_descriptor(original)
            self.assertEqual([s[2] for s in factory["routes"]["pilot-route"]], ["Etch", "Inspect"])
            job.mkdir()
            (job / "request.json").write_text(json.dumps({"scenario": factory["scene"]}))
            args = [
                "train",
                "--instance",
                str(instance),
                "--run",
                str(training),
                "--cycles",
                "1",
                "--device",
                "cpu",
                "--lp-backend",
                "path-cpu",
                "--lp-workers",
                "1",
                "--envs-per-rank",
                "2",
                "--decision-samples",
                "2",
                "--minibatches-per-epoch",
                "1",
                "--ppo-epochs",
                "1",
                "--gradient-batch",
                "2",
                "--eval-every",
                "0",
                "--actor-features",
                "local",
                "--critic-features",
                "pooled",
            ]
            with patch("sys.argv", args):
                train(parse_args())
            config = json.loads((training / "config.json").read_bytes())
            self.assertEqual(config["scenario"]["factory_id"], "four-machine")
            self.assertGreater(config["reference_cost"], 0)

            checkpoint = training / "final.pt"
            solve(job, checkpoint, torch.device("cpu"), instance=instance)
            result = json.loads((job / "result.json").read_bytes())
            self.assertEqual(result["factory"], factory)
            self.assertEqual(sorted(result["replay"]["slots"]), [0, 1, 2, 3])
            self.assertEqual(len(result["layout"]), 4)
            self.assertEqual(len(result["reference_layout"]), 4)
            self.assertTrue(result["candidates"][0]["same_training_scenario"])
            with ZipFile(job / "simulation-input.zip") as bundle:
                self.assertEqual(json.loads(bundle.read("result.json"))["factory"], factory)

            different = root / "different"
            write_factory(different, "other-factory")
            request = {"scenario": {**factory["scene"], "factory_id": "other-factory"}}
            (job / "request.json").write_text(json.dumps(request))
            with self.assertRaisesRegex(ValueError, "检查点与所选工厂实例不匹配"):
                solve(job, checkpoint, torch.device("cpu"), instance=different)
