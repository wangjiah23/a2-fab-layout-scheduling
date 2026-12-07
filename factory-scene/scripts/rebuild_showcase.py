"""Rebuild a local factory showcase from its scene and solver result."""

import argparse
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FULL = ROOT / "local/showcase/full"
CASES = {
    "smat": ("SMAT2022_LVHM_E.json", None),
    "smat-ppo": ("SMAT2022_LVHM_E.json", "SMAT2022_PPO.json"),
    "smat-lp": ("SMAT2022_LVHM_E.json", "SMAT2022_LP启发式.csv"),
    "north": ("北区试验厂.json", None),
    "north-ppo": ("北区试验厂.json", "北区233台_PPO.zip"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--blender", default="blender")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "build")
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args()
    scene, layout = CASES[args.case]
    inputs = {
        "--scene": FULL / "场景数据" / scene,
        "--assets": ROOT / "local/assets/finished/asset_catalog.json",
    }
    if layout:
        inputs["--layout"] = FULL / "求解结果" / layout
    if scene.startswith("SMAT"):
        inputs["--b19-reference"] = ROOT / "local/showcase/b19/B19_原始布局场景.blend"
    for path in inputs.values():
        if not path.is_file():
            parser.error(f"Missing local input: {path}")
    output = args.output_dir / args.case
    paths = {"--output": output.with_suffix(".blend"), "--report": output.with_suffix(".json")}
    if args.render:
        paths["--render"] = output.with_suffix(".png")
    options = [word for flag, path in (inputs | paths).items() for word in (flag, str(path))]
    subprocess.run([
        args.blender, "--background", "--factory-startup", "--disable-autoexec",
        "--python-exit-code", "1", "--python", str(ROOT / "layout3d/render_scene.py"), "--", *options,
    ], check=True)


if __name__ == "__main__":
    main()
