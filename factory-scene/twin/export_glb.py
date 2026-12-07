"""Export the existing Blender hierarchy with layer and equipment metadata."""

import json
import struct
import sys
from pathlib import Path

import bpy


WALL_PARTS = {'Exterior shell', 'Flush wall panel', 'Wall framing', 'Wall header', 'Observation glass'}


def classify(collection):
    name = collection.name.casefold()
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


def main():
    blend, output = (Path(value).resolve() for value in sys.argv[sys.argv.index('--') + 1:])
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    tag_layers(scene.collection)
    # glTF does not export Blender's procedural tile shader. Keep the source floor colour.
    floor = bpy.data.materials.get('Modular fab | Clean floor')
    if floor:
        color = floor.node_tree.nodes['Principled BSDF'].inputs['Base Color']
        for link in list(color.links):
            floor.node_tree.links.remove(link)
        color.default_value = floor.diffuse_color
    export_layer = scene.view_layers.new('Twin export')
    with bpy.context.temp_override(view_layer=export_layer):
        bpy.ops.export_scene.gltf(filepath=str(output), export_format='GLB', export_yup=True,
                                  export_extras=True, export_apply=True, export_animations=False,
                                  export_cameras=False, export_lights=False, use_renderable=True,
                                  export_hierarchy_full_collections=True)
    with output.open('rb') as source:
        header = source.read(20)
        length, kind = struct.unpack('<I4s', header[12:20])
        if header[:4] != b'glTF' or kind != b'JSON':
            raise ValueError('Invalid GLB header')
        doc = json.loads(source.read(length))
    expected = {obj['equipment'] for obj in scene.objects if 'equipment' in obj and 'slot_id' in obj}
    actual = {node['extras']['equipment'] for node in doc['nodes'] if 'equipment' in node.get('extras', {})}
    if expected - actual or not doc.get('meshes'):
        raise ValueError(f'GLB did not retain original equipment nodes: {sorted(expected - actual)[:10]}')
    print(f'GLB validated: {len(expected)} equipment anchors and {len(doc["meshes"])} meshes', flush=True)


if __name__ == '__main__':
    main()
