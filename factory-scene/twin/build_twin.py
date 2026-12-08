"""Generate a read-back-verified modular Blender scene and browser twin inputs."""

import argparse
import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'layout3d'))
sys.path.insert(0, str(ROOT / 'scripts'))

from fleet import DISPATCH_POLICIES
from prepare_scene import build_scene, from_factory_tracks
from rebuild_showcase import CASES
from scene_data import read_json, write_json
from transport import transport_replay

NORTH_REV = '8303d7287fbd34ee8105419f5569d1a863540181'
NORTH_PREFIX = 'rl/data/factories/north-cell'
SMAT_E1_REV = 'a7ef752e0a059e94d7cabfeb8bb4409df074f843'
SMAT_E1_OPERATIONS = 'lp-heuristic/output/e1_reference_lp_full/operation_flow.csv'
SHOWCASES = {
    'smat': ('SMAT2022_原始布局', '原始布局'),
    'smat-ppo': ('SMAT2022_PPO布局', 'PPO 布局'),
    'smat-lp': ('SMAT2022_LP启发布局', 'LP 启发式布局'),
    'north': ('北区233台_原始布局', '原始布局'),
    'north-ppo': ('北区233台_PPO布局', 'PPO 布局'),
}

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
    recipe, operations = sample_recipe(factory)
    return path, recipe, operations


def sample_recipe(factory):
    recipe = next(row['route'] for row in factory['scene']['demands'] if row['part'] == 'part_1')
    operations = [row for row in factory['routes'][recipe] if row[1] == 'process'][:4]
    return recipe, operations


def smat_batches(operation_flow=None):
    raw = (operation_flow.read_bytes() if operation_flow and operation_flow.is_file()
           else subprocess.check_output(['git', 'show', f'{SMAT_E1_REV}:{SMAT_E1_OPERATIONS}'], cwd=ROOT))
    products = {}
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        operations, flow = products.setdefault((row['part'], row['route']), ({}, {}))
        step = int(row['step'])
        operation = (step, 'process', row['stnfam'], float(row['tau_per_lot_min']))
        if operations.setdefault(step, operation) != operation:
            raise ValueError(f'Inconsistent processing data for {row["route"]} step {step}')
        flow[step] = flow.get(step, 0.0) + float(row['flow_lots'])
    if not products:
        raise ValueError('Missing E1 processing data')
    return [(part, route, [steps[i] for i in sorted(steps)], round(flow[min(steps)]))
            for (part, route), (steps, flow) in products.items()]


def smat_vehicles(workbook):
    ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
          'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    with ZipFile(workbook) as archive:
        sheets = ET.fromstring(archive.read('xl/workbook.xml')).find('x:sheets', ns)
        sheet = next(sheet for sheet in sheets if sheet.get('name') == 'Vehicle')
        relationship = sheet.get(f'{{{ns["r"]}}}id')
        rels = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        target = next(rel.get('Target') for rel in rels if rel.get('Id') == relationship)
        name = target[1:] if target.startswith('/') else f'xl/{target}'
        rows = ET.fromstring(archive.read(name)).find('x:sheetData', ns)
        strings = [''.join(item.itertext()) for item in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
    def values(row):
        for cell in row:
            value = cell.findtext('x:v', namespaces=ns)
            yield strings[int(value)] if cell.get('t') == 's' else value
    header, *records = rows
    columns = list(values(header))
    vehicles = []
    for record in records:
        row = dict(zip(columns, values(record), strict=True))
        name = row['NAME'].replace('SMT_oht_', 'OHT-')
        vehicles.append((name, row['RAILLINE_NAME'], float(row['DISTANCE']) / 1000))
    return vehicles


def showcase_replay(source, layout, local, is_full, *, dispatch_policy='nearest'):
    if is_full:
        source_data = local / 'source-data/smat2022'
        batches = smat_batches(source_data / 'e1_operation_flow.csv')
        vehicles = smat_vehicles(source_data / 'LVHM_E.xlsx')
    else:
        with ZipFile(local / 'source-data/north-cell/factory.zip') as bundle:
            factory = json.loads(bundle.read('north-cell/factory.json'))
        batches = [(row['part'], row['route'], [step for step in factory['routes'][row['route']] if step[1] == 'process'],
                    round(row['demand_lots']))
                   for row in factory['scene']['demands']]
        rails = read_json(source)['rails']
        fleet_size = 24
        vehicles = [(f'OHT-{i + 1:02}', rails[i * len(rails) // fleet_size]['name'], 0.0) for i in range(fleet_size)]
    return transport_replay(source, layout, batches[0][1], [], batches=batches, vehicles=vehicles,
                            dispatch_policy=dispatch_policy)


def assemble(runtime, output, source, assets, layout, b19_reference, blend):
    common = ['--scene', source, '--assets', assets]
    if layout:
        common.extend(['--layout', layout])
    if blend is None:
        blend = output / 'factory.blend'
        args = [*common, '--output', blend, '--report', output / 'report.json']
        if b19_reference:
            args.extend(['--b19-reference', b19_reference])
        blender_job(runtime, ROOT / 'layout3d/render_scene.py', args, output, '02 modular scene')
    verify = ['--blend', blend, *common, *(['--expect-b19'] if b19_reference else [])]
    blender_job(runtime, ROOT / 'scripts/verify_scene.py', verify, output, '03 Blender readback')
    return blend


def export_detailed(runtime, output, blend):
    info_path = output / 'original-info.json'
    blender_job(runtime, HERE / 'export_glb.py',
                [blend, output / 'factory.glb', '--original-info', info_path], output, '04 glTF export')
    return read_json(info_path)


def add_transfer(metadata, source, info, validation):
    animation = info.get('animation')
    if not animation:
        return
    transfer = read_json(validation)
    frames = animation['markers']
    if transfer['frames'] != frames or transfer['animated_fps'] != animation['fps']:
        raise ValueError('The B19 validation record does not match the scene keyframes')
    scene = read_json(source)
    port = next(row for row in scene['ports'] if row['name'] == transfer['station_id'])
    if (port['source_equipment'], port['rail_id']) != (transfer['tool'], transfer['source_rail']):
        raise ValueError('The B19 handoff station does not match the source rail data')

    start, finish, fps = (animation[k] for k in ('first', 'last', 'fps'))
    transfer.update(first=start, last=finish, fps=fps,
                    cues=[dict(frame=frames[key], label=label) for key, label in KEYFRAMES])
    metadata['transfer'] = transfer


def source_renders(full, key, stem):
    pictures = {'plant': full / '渲染' / f'{stem}.png'}
    if key in ('smat', 'smat-ppo'):
        pictures['B19:aisle'] = full / '渲染' / f'{stem}_B19操作区.png'
    images = full / '厂务近景'
    if key == 'smat':
        pictures.update({f'{bay}:aisle': images / f'{bay}.png' for bay in ('A2', 'A20', 'B3', 'B6', 'B17', 'B20')})
        pictures['B18:service'] = images / 'B18_service.png'
    if key == 'smat-ppo':
        pictures['A2:aisle'] = images / 'A2_PPO.png'
    return pictures


def showcase_paths(local, key):
    if (local / 'local').is_dir():
        local = local / 'local'
    full = local / 'showcase/full'
    source_name, layout_name = CASES[key]
    source = full / '场景数据' / source_name
    layout = full / '求解结果' / layout_name if layout_name else None
    return local, source, layout


def full_twin(local, output, runtime, key, override=None, *, dispatch_policy='nearest'):
    local, source, layout = showcase_paths(local, key)
    full = local / 'showcase/full'
    stem, label = SHOWCASES[key]
    assets = local / 'assets/finished/asset_catalog.json'
    layout = override or layout
    is_full = key.startswith('smat')
    reference = local / 'showcase/b19/B19_原始布局场景.blend' if is_full else None
    blend = assemble(runtime, output, source, assets, layout, reference,
                     None if override else full / f'{stem}.blend')
    info = export_detailed(runtime, output, blend)
    report = info['report']
    title = 'SMAT2022 全厂' if is_full else '北区试验厂'
    metadata = showcase_replay(source, layout, local, is_full, dispatch_policy=dispatch_policy)
    if is_full:
        metadata['recipe_source'] = 'A2 E1'
    metadata.update(title=title, cameras=info['cameras'], overviewScene=info['overviewScene'],
                    lights=info.get('lights', []), architecture=report['bay_fit_out'], starter_assets=False,
                    blend_sha256=hashlib.sha256(blend.read_bytes()).hexdigest(),
                    layout_choice={'id': 'custom' if override else key,
                                   'label': f'{title} · {"自定义布局" if override else label}',
                                   'moved': report['moved_equipment'], 'b19': report['b19_handoff_available'],
                                   'file': report['layout_file']})
    if is_full:
        add_transfer(metadata, source, info, local / 'showcase/b19/交接几何验证.json')
    if not override:
        render_dir = output / 'renders'
        render_dir.mkdir(exist_ok=True)
        renders = {}
        for view, image in source_renders(full, key, stem).items():
            if image.is_file():
                filename = view.replace(':', '-') + '.png'
                shutil.copy2(image, render_dir / filename)
                renders[view] = f'renders/{filename}'
        metadata['renders'] = renders
    write_json(output / 'twin.json', metadata)
    write_json(output / 'report.json', report)
    shutil.copy2(source, output / 'scene.json')
    if blend != output / 'factory.blend':
        shutil.copy2(blend, output / 'factory.blend')
    print(json.dumps({k: report[k] for k in ('production_equipment', 'production_bays', 'moved_equipment',
                                            'rail_links', 'source_ports', 'b19_handoff_available')}), flush=True)
    print(output, flush=True)


def build_scene_twin(runtime, output, source, assets, args, recipe, operations):
    blend = assemble(runtime, output, source, assets, args.layout, args.b19_reference, None)
    metadata = transport_replay(source, args.layout, recipe, operations)
    if args.assets:
        info = export_detailed(runtime, output, blend)
        metadata.update(cameras=info['cameras'], overviewScene=info['overviewScene'], lights=info.get('lights', []))
        if args.b19_reference:
            validation = args.b19_reference.parent / '交接几何验证.json'
            if validation.is_file():
                add_transfer(metadata, source, info, validation)
    else:
        blender_job(runtime, HERE / 'export_glb.py', [blend, output / 'factory.glb'], output, '04 glTF export')
    report = read_json(output / 'report.json')
    metadata.update(source_revision=NORTH_REV if operations else None,
                    model_revision=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True, cwd=ROOT).strip(),
                    starter_assets=not bool(args.assets), architecture=report['bay_fit_out'])
    write_json(output / 'twin.json', metadata)
    print(json.dumps({key: report[key] for key in ('production_equipment', 'production_bays', 'fixed_equipment',
                                                  'rail_links', 'source_ports', 'max_blender_position_error_m')}), flush=True)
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
                        help='Team member’s complete local project')
    parser.add_argument('--showcase', choices=SHOWCASES, help='Local factory and solution to load')
    parser.add_argument('--dispatch', choices=DISPATCH_POLICIES, help='Fleet dispatch policy for a complete local showcase')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if bool(args.scene) != bool(args.assets):
        parser.error('--scene and --assets must be supplied together for an external scene')
    if args.complete_local and (args.scene or args.b19_reference or args.case != 'north'):
        parser.error('--complete-local supplies its own scene, assets and B19 reference')
    if args.showcase and not args.complete_local:
        parser.error('--showcase requires --complete-local')
    if args.dispatch and not args.complete_local:
        parser.error('--dispatch requires --complete-local')
    runtime = [
        args.blender, '--background', '--factory-startup', '--disable-autoexec',
        '--python-exit-code', '1', '--python',
    ]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.complete_local:
        full_twin(args.complete_local.resolve(), output, runtime, args.showcase or 'smat',
                  args.layout.resolve() if args.layout else None, dispatch_policy=args.dispatch or 'nearest')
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

    build_scene_twin(runtime, output, scene, assets, args, recipe, operations)


if __name__ == '__main__':
    main()
