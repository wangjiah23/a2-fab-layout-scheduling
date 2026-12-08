"""Export the existing Blender hierarchy with layer and equipment metadata."""

import argparse
import json
import math
import re
import struct
import sys
from collections import defaultdict
from pathlib import Path

import bpy
from mathutils import Quaternion


WALL_PARTS = {'Exterior shell', 'Flush wall panel', 'Wall framing', 'Wall header', 'Observation glass'}
CAMERA = re.compile(r'^Bay (\w+) \| (process aisle|service chase)$')
NATIVE_CAMERAS = {
    '01 | B19 production aisle': 'B19:aisle',
    '03 | East maintenance chase': 'B19:service',
    '02 | IMP0107 carrier handoff': 'B19:handoff',
}
OVERVIEW_SCENE = 'Equipment overview meshes'
JOINTS = (
    ('Loadlock lid pivot | local X', '装载仓盖', (-1, 0, 0), 35),
    ('Left glazed door hinge pivot', '左侧维护门', (0, -1, 0), 42),
    ('Right glazed door hinge pivot', '右侧维护门', (0, 1, 0), 42),
)


def classify(collection):
    name = collection.name.casefold()
    if 'foup handoff' in name:
        return 'transfer'
    if name.startswith('modular bays | floors, walls, glazing and services'):
        return None
    if 'ceiling' in name or name.startswith('roof'):
        return 'roof'
    if 'mainten' in name or 'service' in name:
        return 'services'
    if 'wall' in name or 'enclosure' in name:
        return 'walls'
    if 'track' in name or 'rail' in name:
        return 'rails'
    if 'source port positions' in name:
        return 'ports'
    if 'production' in name or 'fixed equipment' in name or 'original stations' in name:
        return 'equipment'
    return None


def tag_layers(collection, inherited=None):
    layer = classify(collection) or inherited
    for obj in collection.objects:
        category = obj.get('part_category', '')
        role = layer
        if category in WALL_PARTS:
            role = 'walls'
        elif role is None and ('cabinet' in category.casefold() or category.startswith('Service ')):
            role = 'services'
        if role:
            obj['twin_layer'] = role
    for child in collection.children:
        tag_layers(child, layer)


def tag_cameras(scene):
    cameras = []
    for obj in scene.objects:
        if obj.type != 'CAMERA':
            continue
        key = NATIVE_CAMERAS.get(obj.name)
        match = CAMERA.fullmatch(obj.name)
        if match:
            bay, view = match.groups()
            key = f'{bay}:{"aisle" if view == "process aisle" else "service"}'
        if key:
            obj['twin_camera'] = key
            cameras.append(key)
    return sorted(cameras)


def isolate_moving_instances(scene):
    """Keep sampled parent transforms local when animated empties instance collections."""
    for obj in list(scene.objects):
        if not (obj.animation_data and obj.instance_type == 'COLLECTION' and obj.children):
            continue
        geometry = bpy.data.objects.new(obj.name + ' | instanced geometry', None)
        geometry.instance_type = 'COLLECTION'
        geometry.instance_collection = obj.instance_collection
        geometry.parent = obj
        obj.users_collection[0].objects.link(geometry)
        obj.instance_type = 'NONE'
        obj.instance_collection = None


def has_motion(obj):
    while obj is not None and not obj.animation_data:
        obj = obj.parent
    return obj is not None


def add_joint_preview(overview, asset, name):
    found = False
    for prefix, label, axis, angle in JOINTS:
        joint = next((obj for obj in asset.all_objects if obj.name.startswith(prefix) and obj.children), None)
        if joint:
            joint['twin_joint'] = label
            joint['twin_axis'] = axis
            joint['twin_angle'] = angle
            found = True
    if found:
        inspector = bpy.data.objects.new('Articulated | ' + name, None)
        inspector.instance_type = 'COLLECTION'
        inspector.instance_collection = asset
        inspector['twin_articulated_asset'] = name
        overview.collection.objects.link(inspector)


def consolidate_instances(scene, view_layer):
    """Evaluate and join each shared model once, while preserving its instance transforms."""
    groups = defaultdict(list)
    for obj in scene.objects:
        if obj.instance_type == 'COLLECTION' and obj.instance_collection:
            groups[obj.instance_collection].append(obj)

    temp = bpy.data.collections.new('Twin export preparation')
    scene.collection.children.link(temp)
    overview = bpy.data.scenes.new(OVERVIEW_SCENE)
    for asset, instances in groups.items():
        members = list(asset.all_objects)
        if any(obj.animation_data or obj.instance_type == 'COLLECTION' for obj in members):
            continue
        meshes = []
        for source in members:
            if source.hide_render or source.type not in {'MESH', 'CURVE', 'FONT', 'SURFACE'}:
                continue
            obj = source.copy()
            obj.parent = None
            obj.matrix_world = source.matrix_world.copy()
            temp.objects.link(obj)
            meshes.append(obj)
        if not meshes:
            continue
        view_layer.update()
        # Evaluate each visible modifier before consolidating the material groups.
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for index, obj in enumerate(meshes):
            evaluated = obj.evaluated_get(depsgraph)
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
            if obj.type == 'MESH':
                obj.data = mesh
                obj.modifiers.clear()
            else:
                replacement = bpy.data.objects.new(obj.name + ' Mesh', mesh)
                replacement.matrix_world = obj.matrix_world.copy()
                temp.objects.link(replacement)
                bpy.data.objects.remove(obj, do_unlink=True)
                meshes[index] = replacement
        result = bpy.data.objects.new('Geometry | ' + asset.name, bpy.data.meshes.new(asset.name + ' joined'))
        temp.objects.link(result)
        view_layer.update()
        selection = [result, *meshes]
        with bpy.context.temp_override(active_object=result, selected_objects=selection, selected_editable_objects=selection):
            bpy.ops.object.join()
        if not result.data.polygons:
            raise ValueError(f'No evaluated geometry for {asset.name}')

        prototype = bpy.data.collections.new('Web | ' + asset.name)
        prototype.instance_offset = asset.instance_offset
        prototype.objects.link(result)
        for instance in instances:
            instance.instance_collection = prototype
            if not has_motion(instance) and instance.get('twin_layer') in {'roof', 'services', 'rails', 'walls'}:
                instance['twin_fixture'] = True

        equipment = next((obj for obj in instances if 'equipment' in obj), None)
        if equipment:
            name = equipment['asset_id']
            result['twin_asset'] = name
            add_joint_preview(overview, asset, name)
            # A separate glTF scene supplies lighter geometry for distant views.
            # The normal glTF scene contains the full evaluated geometry.
            distant = bpy.data.objects.new('Overview | ' + name, result.data)
            distant['twin_overview_asset'] = name
            temp.objects.link(distant)
            modifier = distant.modifiers.new('Overview decimation', 'DECIMATE')
            triangles = sum(poly.loop_total - 2 for poly in result.data.polygons)
            modifier.ratio = min(1., 2600 / triangles)
            modifier.use_collapse_triangulate = True
            view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            distant.data = bpy.data.meshes.new_from_object(distant.evaluated_get(depsgraph), depsgraph=depsgraph)
            distant.modifiers.clear()
            overview.collection.objects.link(distant)
            temp.objects.unlink(distant)
        temp.objects.unlink(result)
        print(f'Consolidated {asset.name}: {len(instances)} instances, {len(result.data.polygons)} faces', flush=True)
    scene.collection.children.unlink(temp)
    if not overview.objects:
        raise ValueError('No equipment prototypes available for the overview')


def portable_floor(scene, detailed):
    # Export the original matte colour, with a repeating seam texture for interior views.
    material = bpy.data.materials.get('Modular fab | Clean floor')
    if not material:
        return
    tree = material.node_tree
    color = tree.nodes['Principled BSDF'].inputs['Base Color']
    for link in list(color.links):
        tree.links.remove(link)
    color.default_value = material.diffuse_color
    if not detailed:
        return

    def srgb(value):
        return 12.92 * value if value <= .0031308 else 1.055 * value ** (1 / 2.4) - .055

    size = 256
    surface = [srgb(value) for value in material.diffuse_color[:3]] + [1.]
    seam = [srgb(value) for value in (.115, .15, .135)] + [1.]
    image = bpy.data.images.new('Modular fab floor seams', width=size, height=size)
    image.pixels.foreach_set([v for y in range(size) for x in range(size)
                              for v in (seam if x == 0 or y == 0 else surface)])
    image.pack()
    tile = tree.nodes.new('ShaderNodeTexImage')
    tile.image = image
    tree.links.new(tile.outputs['Color'], color)
    for obj in scene.objects:
        if obj.type == 'MESH' and obj.get('part_category') == 'Clean floor':
            mesh = obj.data
            uv = mesh.uv_layers.new(name='Floor tiles')
            for loop in mesh.loops:
                world = obj.matrix_world @ mesh.vertices[loop.vertex_index].co
                uv.data[loop.index].uv = (world.x / .6, world.y / .6)


def portable_lights(scene):
    basis = Quaternion((1, 0, 0), -math.pi / 2)
    lights = []
    for obj in scene.objects:
        if obj.type != 'LIGHT' or obj.data.type != 'AREA' or obj.hide_render:
            continue
        position = basis @ obj.matrix_world.translation
        rotation = basis @ obj.matrix_world.to_quaternion()
        light = obj.data
        lights.append({
            'p': list(position), 'q': [rotation.x, rotation.y, rotation.z, rotation.w],
            'w': light.size, 'h': light.size_y if light.shape in ('RECTANGLE', 'ELLIPSE') else light.size,
            'energy': light.energy, 'color': list(light.color),
        })
    return lights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('blend', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--original-info', type=Path, help='Export shared source geometry, cameras and authored motion')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    original = bool(args.original_info)
    bpy.ops.wm.open_mainfile(filepath=str(args.blend.resolve()), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    scene.frame_set(scene.frame_start)
    if original:
        isolate_moving_instances(scene)
    tag_layers(scene.collection)
    portable_floor(scene, original)
    cameras = tag_cameras(scene) if original else []
    export_layer = scene.view_layers.new('Twin export')
    animated = original and bool(scene.get('b19_handoff_available'))
    if animated and 'B19:handoff' not in cameras:
        raise ValueError('The original B19 transfer camera is missing')
    bpy.context.window.view_layer = export_layer
    if original:
        consolidate_instances(scene, export_layer)
    bpy.ops.export_scene.gltf(
        filepath=str(args.output.resolve()), export_format='GLB', export_yup=True,
        export_extras=True, export_apply=not original, export_animations=animated,
        export_animation_mode='ACTIVE_ACTIONS', export_anim_slide_to_zero=True,
        export_nla_strips_merged_animation_name='IMP0107 FOUP handoff',
        export_cameras=original, export_lights=False, use_renderable=True,
        use_active_scene=not original, export_hierarchy_full_collections=True,
    )
    with args.output.open('rb') as source:
        header = source.read(20)
        length, kind = struct.unpack('<I4s', header[12:20])
        if header[:4] != b'glTF' or kind != b'JSON':
            raise ValueError('Invalid GLB header')
        doc = json.loads(source.read(length))
    expected = {obj['equipment'] for obj in scene.objects if 'equipment' in obj and 'slot_id' in obj}
    actual = {node['extras']['equipment'] for node in doc['nodes'] if 'equipment' in node.get('extras', {})}
    if expected - actual or not doc.get('meshes'):
        raise ValueError(f'GLB did not retain original equipment nodes: {sorted(expected - actual)[:10]}')
    if original:
        actual_cameras = {node['extras']['twin_camera'] for node in doc['nodes']
                          if 'camera' in node and 'twin_camera' in node.get('extras', {})}
        if set(cameras) != actual_cameras or (animated and not doc.get('animations')):
            raise ValueError('The GLB did not retain the source cameras or B19 animation')
        report = json.loads(scene['fab3d_report'])
        info = {'report': report, 'cameras': cameras, 'overviewScene': OVERVIEW_SCENE,
                'lights': portable_lights(scene)}
        if animated:
            fps = scene.render.fps / scene.render.fps_base
            info['animation'] = {
                'fps': fps, 'first': scene.frame_start, 'last': scene.frame_end,
                'markers': json.loads(scene['SCENE_TRANSFER_FRAMES']),
            }
        args.original_info.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'GLB validated: {len(expected)} equipment anchors, {len(doc["meshes"])} meshes, '
          f'{len(cameras)} interior cameras, {len(doc.get("animations", []))} animations', flush=True)


if __name__ == '__main__':
    main()
