import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import Job, build_app, select_gpu


class HostedTests(unittest.TestCase):
    def test_job_contains_only_production_inputs(self):
        demand = dict(part="part_1", route="r_1", demand_lots=4)
        job = dict(schema="fab-job-v1", method="rl", scenario=dict(demands=[demand]))
        self.assertEqual(Job.model_validate(job).scenario.demands[0].pieces_per_lot, 25)
        for key in ("host", "checkpoint", "fallback_checkpoint", "sample_seed", "gpu"):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                Job.model_validate({**job, key: "other"})
        for field in (dict(rails=[]), dict(initial_layout=[])):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                Job.model_validate({**job, "scenario": {**job["scenario"], **field}})

    @patch("app.subprocess.check_output")
    def test_choose_idle_gpu_with_most_headroom(self, query):
        query.side_effect = [
            "occupied\n",
            "occupied,24000,0\nbusy,23000,97\ntoo-small,500,0\nsmall,4096,0\nlarge,14500,3\noffline,N/A,N/A\n",
        ]
        self.assertEqual(select_gpu(), "large")
        query.side_effect = ["occupied\n", "occupied,23000,0\nbusy,19000,88\n"]
        self.assertEqual(select_gpu(), "")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("app.RL", self.root))
        self.enterContext(patch("app.select_gpu", return_value=""))
        module = self.root / "smat_rl"
        module.mkdir()
        (module / "__init__.py").touch()
        (module / "infer_scene.py").write_text(
            """import json, os, sys, time
from pathlib import Path
job = Path(sys.argv[sys.argv.index('--job') + 1])
request = json.loads((job / 'request.json').read_bytes())
route = request['scenario']['demands'][0]['route']
with Path('launches.txt').open('a') as launches:
    print(route, file=launches)
(job / 'solver.pid').write_text(str(os.getpid()))
while route == 'slow' and not Path('release').exists():
    time.sleep(0.01)
if route == 'invalid':
    (job / 'error.json').write_text(json.dumps({'detail':'订单超出产能'}))
    sys.exit(1)
result = {'route':route}
if '--fallback-checkpoint' in sys.argv:
    result['second'] = sys.argv[sys.argv.index('--fallback-checkpoint') + 1]
if '--sample-seed' in sys.argv:
    result['sample_seed'] = int(sys.argv[sys.argv.index('--sample-seed') + 1])
if '--instance' in sys.argv:
    result['instance'] = sys.argv[sys.argv.index('--instance') + 1]
    result['weights'] = Path(sys.argv[sys.argv.index('--checkpoint') + 1]).read_text()
if 'training_job_id' in request:
    result['training_job_id'] = request['training_job_id']
    result['weights'] = Path(sys.argv[sys.argv.index('--checkpoint') + 1]).read_text()
(job / 'result.json').write_text(json.dumps(result))
if route != 'missing-zip':
    import zipfile
    with zipfile.ZipFile(job / 'simulation-input.zip', 'w') as archive:
        archive.writestr('layout.csv','equipment_name,new_slot')
""",
            encoding="utf-8",
        )
        (module / "train.py").write_text(
            """import argparse, json, os, sys, time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--scene-request', type=Path, required=True)
parser.add_argument('--run', type=Path, required=True)
parser.add_argument('--cycles', type=int, required=True)
parser.add_argument('--resume', action='store_true')
args, _ = parser.parse_known_args()
request = json.loads(args.scene_request.read_bytes())
route = request['scenario']['demands'][0]['route']
args.run.mkdir(exist_ok=True)
if '--instance' in sys.argv:
    (args.run / 'instance.txt').write_text(sys.argv[sys.argv.index('--instance') + 1])
def save_status(value):
    pending = args.run / 'status.tmp'
    pending.write_text(json.dumps(value))
    pending.replace(args.run / 'status.json')

(args.run / 'trainer.pid').write_text(str(os.getpid()))
with (args.run / 'attempts.txt').open('a') as attempts:
    print(route, args.resume, file=attempts)
save_status({'status': 'running', 'cycle': 1, 'reference_cost': 10})
(args.run / 'metrics.csv').write_text('cycle,episodes,mean_return,mean_cost\\n1,2,0.25,7.5\\n')
(args.run / 'last_rank0.pt').write_text(route)
while route == 'slow' and not Path('release-training').exists():
    time.sleep(0.01)
if route == 'invalid':
    save_status({'status': 'failed', 'detail': '设备组不存在'})
    sys.exit(1)
(args.run / 'final.pt').write_text(route)
save_status({'status': 'completed', 'episodes': 2, 'reference_cost': 10})
""",
            encoding="utf-8",
        )
        self.state = self.root / "jobs"
        self.app = build_app(self.state, Path(sys.executable), self.root / "weights.pt")

    def submit(self, client, route, *, base="/api/jobs", **extra):
        body = dict(
            schema="fab-job-v1",
            method="rl",
            scenario={"demands": [dict(part="product", route=route, demand_lots=1)]},
            **extra,
        )
        response = client.post(base, json=body)
        self.assertEqual(response.status_code, 202, response.text)
        return base + "/" + response.json()["id"]

    def wait(self, read, expected):
        deadline = time.monotonic() + 8
        while True:
            value = read()
            if value == expected:
                return
            if time.monotonic() >= deadline:
                self.fail(f"expected {expected!r}, last value {value!r}")
            time.sleep(0.02)

    def test_restart_restores_jobs_in_order_and_releases_process(self):
        with TestClient(self.app) as client:
            first = self.submit(client, "slow")
            pid_file = self.state / first.rsplit("/", 1)[1] / "solver.pid"
            self.wait(pid_file.exists, True)
            pid = int(pid_file.read_text())
            second = self.submit(client, "second")
            self.assertEqual(client.get(second).json(), {"status": "queued", "queue_position": 1})
            self.assertEqual(client.get(first + "/simulation-input.zip").status_code, 409)
            self.assertEqual(
                client.get(second + "/request.json").json()["scenario"]["demands"][0]["route"], "second"
            )
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        (self.root / "release").touch()
        with TestClient(self.app) as client:
            self.wait(lambda: client.get(second).json()["status"], "completed")
            self.assertEqual(
                (self.root / "launches.txt").read_text().splitlines(), ["slow", "slow", "second"]
            )
            self.assertEqual(client.get(first + "/result.json").json(), {"route": "slow"})
            self.assertEqual(client.get(second + "/simulation-input.zip").status_code, 200)

    def test_error_or_missing_download_fails_job_and_next_job_can_complete(self):
        with TestClient(self.app) as client:
            for route, reason in [
                ("invalid", "订单超出产能"),
                ("missing-zip", "本次求解未取得可验证的结果。"),
            ]:
                with self.subTest(route=route):
                    job = self.submit(client, route)
                    self.wait(lambda: client.get(job).json()["status"], "failed")
                    self.assertEqual(client.get(job).json()["detail"], reason)
                    self.assertEqual(client.get(job + "/result.json").status_code, 409)
            job = self.submit(client, "valid")
            self.wait(lambda: client.get(job).json()["status"], "completed")
            self.assertEqual(client.get(job + "/result.json").json(), {"route": "valid"})

    def test_operator_supplies_comparison_checkpoint_and_seed(self):
        backup = self.root / "previous release.pt"
        app = build_app(self.state, Path(sys.executable), self.root / "current.pt", backup, 42)
        with TestClient(app) as client:
            job = self.submit(client, "valid")
            self.wait(lambda: client.get(job).json()["status"], "completed")
            self.assertEqual(
                client.get(job + "/result.json").json(),
                {"route": "valid", "second": str(backup), "sample_seed": 42},
            )
        with self.assertRaisesRegex(ValueError, "采样种子"):
            build_app(self.state, Path(sys.executable), self.root / "current.pt", sample_seed=2**64)

    def test_two_scenarios_train_independently_and_infer_with_the_selected_checkpoint(self):
        with TestClient(self.app) as client:
            self.assertEqual(
                client.get("/api/input-schema").json()["x-workbench-training"]["max_cycles"], 300
            )
            a = self.submit(client, "route_a", base="/api/training", cycles=1)
            b = self.submit(client, "route_b", base="/api/training", cycles=1)
            for route, training in [("route_a", a), ("route_b", b)]:
                with self.subTest(route=route):
                    self.wait(lambda: client.get(training).json()["status"], "completed")
                    state = client.get(training).json()
                    self.assertTrue(state["checkpoint_ready"])
                    self.assertEqual(state["checkpoint_sha256"], hashlib.sha256(route.encode()).hexdigest())
                    self.assertEqual(
                        (state["cycle"], state["cycles"], state["device"], state["reference_cost"]),
                        (1, 1, "cpu", 10),
                    )
                    self.assertEqual(
                        client.get(training + "/metrics.json").json(),
                        [{"cycle": 1, "episodes": 2, "mean_return": 0.25, "mean_cost": 7.5}],
                    )
                    self.assertEqual(
                        client.get(training + "/request.json").json()["scenario"]["demands"][0]["route"],
                        route,
                    )
                    key = training.rsplit("/", 1)[1]
                    job = self.submit(client, "inference_route", training_job_id=key)
                    self.wait(lambda: client.get(job).json()["status"], "completed")
                    self.assertEqual(
                        client.get(job + "/result.json").json(),
                        {"route": "inference_route", "training_job_id": key, "weights": route},
                    )

    def test_registered_factory_uses_its_own_slot_count_and_weights(self):
        packs = self.root / "factories"
        pack = packs / "second"
        instance = pack / "instance"
        instance.mkdir(parents=True)
        scene = dict(factory_id="FAB-SECOND", demands=[dict(part="p", route="r", demand_lots=1)])
        slots = [dict(equipment_name=name, x=x, y=5, width=2, height=3) for name, x in [("m1", 1), ("m2", 4)]]
        plant = dict(slots=slots, fixed=[], rails=[])
        equipment = [
            dict(name=s["equipment_name"], position_x=s["x"], position_y=s["y"], width=2, height=3)
            for s in slots
        ]
        (pack / "factory.json").write_text(
            json.dumps(dict(factory_id="FAB-SECOND", title="Second factory", scene=scene, routes={}))
        )
        (instance / "instance.json").write_text(
            json.dumps(dict(factory_id="FAB-SECOND", equipment=equipment))
        )
        (instance / "plant.json").write_text(json.dumps(plant))
        (instance / "arrays.npz").touch()
        (instance / "operations.npz").touch()
        (pack / "policy.pt").write_text("second weights")
        app = build_app(self.state, Path(sys.executable), self.root / "old weights.pt", factories=packs)
        body = dict(schema="fab-job-v1", method="rl", scenario={**scene, "initial_layout": slots})
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/factories").json()["factories"][0]["plant"], plant)
            bad = {**body, "scenario": {**scene, "initial_layout": slots[:1]}}
            self.assertEqual(client.post("/api/jobs", json=bad).status_code, 422)
            self.assertEqual(
                client.post(
                    "/api/jobs", json={**body, "scenario": {**scene, "factory_id": "MISSING"}}
                ).status_code,
                422,
            )
            response = client.post("/api/jobs", json=body)
            self.assertEqual(response.status_code, 202, response.text)
            job = "/api/jobs/" + response.json()["id"]
            self.wait(lambda: client.get(job).json()["status"], "completed")
            self.assertEqual(
                client.get(job + "/result.json").json(),
                {"route": "r", "instance": str(instance), "weights": "second weights"},
            )
            response = client.post("/api/training", json={**body, "cycles": 1})
            self.assertEqual(response.status_code, 202, response.text)
            key = response.json()["id"]
            self.wait(lambda: client.get("/api/training/" + key).json()["status"], "completed")
            used = self.state / "training" / key / "output" / "instance.txt"
            self.assertEqual(used.read_text(), str(instance))
            original = {**body, "scenario": {"demands": scene["demands"]}, "training_job_id": key}
            self.assertEqual(client.post("/api/jobs", json=original).status_code, 422)

    def test_stop_training_releases_process_and_unblocks_inference(self):
        with TestClient(self.app) as client:
            training = self.submit(client, "slow", base="/api/training", cycles=2)
            key = training.rsplit("/", 1)[1]
            pid_file = self.state / "training" / key / "output" / "trainer.pid"
            self.wait(pid_file.exists, True)
            pid = int(pid_file.read_text())
            waiting = self.submit(client, "queued", base="/api/training")
            self.assertEqual(client.get(waiting).json()["queue_position"], 1)
            self.assertEqual(client.post(waiting + "/stop").json()["status"], "cancelled")
            infer = dict(
                schema="fab-job-v1",
                method="rl",
                scenario={"demands": [dict(part="product", route="r_1", demand_lots=1)]},
                training_job_id=key,
            )
            self.assertEqual(client.post("/api/jobs", json=infer).status_code, 409)
            rank = self.submit(client, "valid")
            self.assertEqual(client.post(training + "/stop").json()["status"], "stopping")
            self.wait(lambda: client.get(training).json()["status"], "cancelled")
            self.assertFalse(client.get(training).json()["checkpoint_ready"])
            self.wait(lambda: client.get(rank).json()["status"], "completed")
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_restart_resumes_an_interrupted_training_using_its_own_inputs(self):
        with TestClient(self.app) as client:
            training = self.submit(client, "slow", base="/api/training", cycles=2)
            output = self.state / "training" / training.rsplit("/", 1)[1] / "output"
            self.wait((output / "last_rank0.pt").exists, True)
        (self.root / "release-training").touch()
        with TestClient(self.app) as client:
            self.wait(lambda: client.get(training).json()["status"], "completed")
            self.assertEqual((output / "attempts.txt").read_text().splitlines(), ["slow False", "slow True"])

    @unittest.skipUnless(sys.platform == "linux", "the school server uses Linux parent-death signals")
    def test_linux_solver_exits_if_dispatcher_is_killed(self):
        job = self.root / "orphan-test"
        job.mkdir()
        (job / "request.json").write_text(json.dumps({"scenario": {"demands": [{"route": "slow"}]}}))
        launcher = Path(__file__).resolve().parents[1] / "launch_solver.py"
        parent = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import os, subprocess, sys; subprocess.run([sys.executable,sys.argv[1],str(os.getpid()),'--job',sys.argv[2]])",
                str(launcher),
                str(job),
            ],
            cwd=self.root,
        )
        pid = None
        try:
            self.wait((job / "solver.pid").exists, True)
            pid = int((job / "solver.pid").read_text())
            parent.kill()
            parent.wait(timeout=3)

            def alive():
                try:
                    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
                except FileNotFoundError:
                    return False

            self.wait(alive, False)
            pid = None
        finally:
            (self.root / "release").touch()
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            parent.kill()
            parent.wait()

    def test_restart_preserves_published_artifacts_and_isolates_corrupt_job(self):
        with TestClient(self.app) as client:
            job = self.submit(client, "valid")
            self.wait(lambda: client.get(job).json()["status"], "completed")
        complete = self.state / job.rsplit("/", 1)[1]
        (complete / "state.json").write_text('{"status":"running"}')
        broken = self.state / ("f" * 40)
        broken.mkdir()
        (broken / "state.json").write_text("incomplete")
        with TestClient(self.app) as client:
            self.assertEqual(client.get(job).json()["status"], "completed")
            self.assertEqual(client.get(job + "/result.json").json(), {"route": "valid"})
            self.assertEqual(client.get("/api/jobs/" + broken.name).json()["status"], "failed")
            self.assertEqual((self.root / "launches.txt").read_text().splitlines(), ["valid"])
