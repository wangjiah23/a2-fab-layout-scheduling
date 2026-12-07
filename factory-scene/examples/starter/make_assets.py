"""Create simple original Blender proxies for the starter layout."""

import json
import sys
from pathlib import Path

import bpy


def material(name, color):
    finish = bpy.data.materials.new(name)
    finish.diffuse_color = (*color, 1)
    finish.use_nodes = True
    finish.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (*color, 1)
    return finish


def box(root, name, xyz, size, finish):
    bpy.ops.mesh.primitive_cube_add(size=1, location=xyz)
    obj = bpy.context.object
    obj.name = name
    obj.parent = root
    obj.dimensions = size
    obj.data.materials.append(finish)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bevel = obj.modifiers.new("Sheet-metal edges", "BEVEL")
    bevel.width = .025
    bevel.segments = 3


def build(output, name, color, height):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    root = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(root)
    cabinet = material("Cabinet", (.56, .62, .63))
    base = material("Base and controls", (.047, .062, .071))
    panel = material("Service panel", color)
    box(root, "Plinth", (0, 0, .07), (1.30, 1.46, .14), base)
    box(root, "Cabinet", (0, 0, height * .5 + .04), (1.40, 1.56, height - .08), cabinet)
    box(root, "Service panel", (-.14, -.78, height * .52), (.94, .04, height * .69), panel)
    box(root, "Display", (.52, -.79, height * .73), (.22, .06, .18), base)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output / f"{name}.blend"), compress=True)
    return {
        "dimensions_m": {"width": 1.40, "depth": 1.62, "height": height},
        "files": {"blender": f"{name}.blend"},
    }


if __name__ == "__main__":
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    assets = {
        "process_cell": build(output, "process_cell", (.06, .36, .38), 1.92),
        "inspection_cell": build(output, "inspection_cell", (.64, .28, .075), 1.45),
    }
    (output / "asset_catalog.json").write_text(json.dumps({"assets": assets}, indent=2) + "\n")
