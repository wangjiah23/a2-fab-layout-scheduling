"""Generate a read-back-verified modular Blender scene and browser twin inputs."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'layout3d'))

from prepare_scene import build_scene, from_factory_tracks
from scene_data import read_json, write_json
from transport import transport_replay

NORTH_REV = '8303d7287fbd34ee8105419f5569d1a863540181'
NORTH_PREFIX = 'rl/data/factories/north-cell'

KEYFRAMES = (
    ('approach', '沿轨进站'), ('source_stop', '停在源站'), ('clearance', '准备横移'),
    ('slide_extended', '横移到机台'), ('lowering', '吊具下降'), ('seated', 'FOUP 落座'),
    ('released', '抓手释放'), ('hoist_clear', '吊具回升'), ('stowed', '空车离站'),
)


def blender_job(runtime, script, options, log_dir, name):
    args = [*runtime, str(script), '--', *map(str, options)]
    log = log_dir / f'{name}.log'
    with log.open('wb') as sink:
        result = subprocess.run(args, stdout=sink, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f'{name} failed. {log}\n{log.read_text("utf-8", errors="replace")[-4000:]}')
    print(name, flush=True)


def north_inputs(output):
    source = output / 'source'
    source.mkdir(exist_ok=True)
    names = ('factory.json', 'instance/instance.json', 'instance/plant.json', 'rail_ports.json', 'validation.json')
    for rel in names:
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = subprocess.check_output(['git', 'show', f'{NORTH_REV}:{NORTH_PREFIX}/{rel}'], cwd=ROOT)
        path.write_bytes(raw)

    instance = read_json(source / 'instance/instance.json')
    factory = read_json(source / 'factory.json')
    rails, ports = from_factory_tracks(read_json(source / 'rail_ports.json'))
    fixed = [dict(row, asset_id='process_cell') for row in read_json(source / 'instance/plant.json')['fixed']]
    groups = {row['group']: 'inspection_cell' if 'met' in row['group'].casefold() else 'process_cell'
              for row in instance['equipment']}
    scene = build_scene(instance, rails, ports, fixed, groups, factory['factory_id'], factory['title'])
    path = output / 'scene.json'
    write_json(path, scene)
    recipe = next(row['route'] for row in factory['scene']['demands'] if row['part'] == 'part_1')
    operations = [row for row in factory['routes'][recipe] if row[1] == 'process'][:4]
    return path, recipe, operations


def full_twin(local, output, runtime):
    if (local / 'local').is_dir():
        local = local / 'local'
    full = local / 'showcase/full'
    source = full / '场景数据/SMAT2022_LVHM_E.json'
    blend = full / 'SMAT2022_原始布局.blend'
    assets = local / 'assets/finished/asset_catalog.json'
    transfer = read_json(local / 'showcase/b19/交接几何验证.json')
    blender_job(runtime, ROOT / 'scripts/verify_scene.py',
                ['--blend', blend, '--scene', source, '--assets', assets, '--expect-b19'],
                output, '03 Blender readback')
    info_path = output / 'original-info.json'
    blender_job(runtime, HERE / 'export_glb.py',
                [blend, output / 'factory.glb', '--original-info', info_path], output, '04 glTF export')
    info = read_json(info_path)
    report = info['report']
    animation = info['animation']
    frames = animation['markers']
    if transfer['frames'] != frames or transfer['animated_fps'] != animation['fps']:
        raise ValueError('The B19 validation record does not match the scene keyframes')
    scene = read_json(source)
    port = next(row for row in scene['ports'] if row['name'] == transfer['station_id'])
    if (port['source_equipment'], port['rail_id']) != (transfer['tool'], transfer['source_rail']):
        raise ValueError('The B19 handoff station does not match the source rail data')

    metadata = transport_replay(source, None, None, [])
    start, finish, fps = (animation[k] for k in ('first', 'last', 'fps'))
    transfer.update(first=start, last=finish, fps=fps,
                    cues=[dict(frame=frames[key], label=label) for key, label in KEYFRAMES])
    digest = hashlib.sha256(blend.read_bytes()).hexdigest()
    metadata.update(title='SMAT2022 全厂', end=(finish - start) / fps,
                    transfer=transfer, cameras=info['cameras'], overviewScene=info['overviewScene'],
                    architecture=report['bay_fit_out'], starter_assets=False, blend_sha256=digest)
    write_json(output / 'twin.json', metadata)
    write_json(output / 'report.json', report)
    shutil.copy2(source, output / 'scene.json')
    shutil.copy2(blend, output / 'factory.blend')
    print(json.dumps({key: report[key] for key in ('production_equipment', 'production_bays', 'fixed_equipment',
                                                  'rail_links', 'source_ports', 'b19_handoff_available')}), flush=True)
    print(output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender', default='blender', help='Blender 5.3 executable')
    parser.add_argument('--case', choices=('north', 'starter'), default='north')
    parser.add_argument('--scene', type=Path, help='Own fab-scene-3d-v1 input')
    parser.add_argument('--assets', type=Path, help='Own asset_catalog.json')
    parser.add_argument('--layout', type=Path)
    parser.add_argument('--b19-reference', type=Path)
    parser.add_argument('--complete-local', type=Path,
                        help='Team member’s complete local project, with the original full-plant Blender file')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if bool(args.scene) != bool(args.assets):
        parser.error('--scene and --assets must be supplied together for an external scene')
    if args.complete_local and (args.scene or args.layout or args.b19_reference or args.case != 'north'):
        parser.error('--complete-local uses the team’s verified original scene and layout')
    runtime = [
        args.blender, '--background', '--factory-startup', '--disable-autoexec',
        '--python-exit-code', '1', '--python',
    ]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.complete_local:
        full_twin(args.complete_local.resolve(), output, runtime)
        return
    recipe, operations = None, []
    if args.scene:
        scene, assets = args.scene.resolve(), args.assets.resolve()
    else:
        generated = output / 'starter-assets'
        blender_job(runtime, ROOT / 'examples/starter/make_assets.py', [generated], output, '01 assets')
        assets = generated / 'asset_catalog.json'
        if args.case == 'north':
            scene, recipe, operations = north_inputs(output)
        else:
            scene = ROOT / 'examples/starter/scene.json'

    blend = output / 'factory.blend'
    report_path = output / 'report.json'
    common = ['--scene', scene, '--assets', assets]
    if args.layout:
        common.extend(['--layout', args.layout.resolve()])
    render = [*common, '--output', blend, '--report', report_path]
    if args.b19_reference:
        render.extend(['--b19-reference', args.b19_reference.resolve()])
    blender_job(runtime, ROOT / 'layout3d/render_scene.py', render, output, '02 modular scene')
    verify = ['--blend', blend, *common, *(['--expect-b19'] if args.b19_reference else [])]
    blender_job(runtime, ROOT / 'scripts/verify_scene.py', verify, output, '03 Blender readback')
    blender_job(runtime, HERE / 'export_glb.py', [blend, output / 'factory.glb'], output, '04 glTF export')

    report = read_json(report_path)
    metadata = transport_replay(scene, args.layout, recipe, operations)
    metadata.update(source_revision=NORTH_REV if operations else None,
                    model_revision=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True, cwd=ROOT).strip(),
                    starter_assets=not bool(args.assets), architecture=report['bay_fit_out'])
    write_json(output / 'twin.json', metadata)
    print(json.dumps({key: report[key] for key in ('production_equipment', 'production_bays', 'fixed_equipment',
                                                  'rail_links', 'source_ports', 'max_blender_position_error_m')}), flush=True)
    print(output, flush=True)


if __name__ == '__main__':
    main()
