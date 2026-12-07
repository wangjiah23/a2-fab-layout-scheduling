"""Build an editable Blender scene from factory geometry and an optional solver result."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bay_plan import build_bay_plan, plan_rooms
from bay_render import (
    adapt_native_b19, configure_view_layers, install_bay_modules, install_service_canopies,
)
from fab_architecture import install_architecture, install_overview_camera
from full_track import install_full_track
from scene_data import (
    clear_visual_intersections,
    fitted_slot,
    intersections,
    load_scene,
    rail_geometry,
    read_json,
    write_json,
)
from solver_layout import read_assignment


PRODUCTION = "Production equipment | assigned by slot"
B19_EQUIPMENT = "B19 original stations | 26 tools and stocker"
B19_TRACK = "B19 original graph | 40 rail links"
B19_TRANSFER = "IMP0107 on-rail transport and FOUP handoff"
RAIL_Z = 3.51


def collection(name, parent):
    group = bpy.data.collections.new(name)
    parent.children.link(group)
    return group


def equipment_instance(target, row, assets, catalog_dir):
    asset_id = row["asset_id"]
    group = bpy.data.collections.get(f"Asset | {asset_id}")
    if group is None:
        file = catalog_dir / assets[asset_id]["files"]["blender"]
        with bpy.data.libraries.load(str(file), link=False) as (source, destination):
            destination.objects = source.objects
        root = next((obj for obj in destination.objects if obj and obj.name == asset_id and not obj.parent), None)
        if root is None:
            raise ValueError(f"{file}: No root object named {asset_id}")
        group = bpy.data.collections.new(f"Asset | {asset_id}")
        for member in (root, *root.children_recursive):
            group.objects.link(member)
    slot_id = row.get("slot_id")
    name = f"S{slot_id:04d} | {row['equipment']}" if slot_id is not None else row["equipment"]
    obj = bpy.data.objects.new(name, None)
    target.objects.link(obj)
    obj.instance_type = "COLLECTION"
    obj.instance_collection = group
    obj.empty_display_size = .11
    obj.location = row["origin_m"]
    obj.rotation_euler.z = math.radians(row.get("yaw_z_deg", 0))
    obj.scale = (row["uniform_visual_scale"],) * 3
    for field in ("equipment", "tool_group", "bay", "asset_id", "slot_extent_m"):
        obj[field] = row[field]
    if slot_id is not None:
        obj["slot_id"] = slot_id
    if row.get("port_id"):
        obj["source_slot_port"] = row["port_id"]
        obj["source_slot_port_xy_m"] = row["port_xy_m"]
    return obj


def remove_reference_device_labels(finish, names):
    for obj in list(finish.objects):
        # Blender appends .001 when the old placard shares a name with its machine.
        base, _, suffix = obj.name.rpartition(".")
        if obj.name in names or (suffix.isdecimal() and base in names):
            bpy.data.objects.remove(obj, do_unlink=True)


def use_b19_reference(path, slots, fixed, rails, assignment):
    """Install the validated close-up only at its native B19 source coordinates."""
    bpy.ops.wm.open_mainfile(filepath=str(path.resolve()), load_ui=False, use_scripts=False)
    reference = bpy.data.collections.get(B19_EQUIPMENT)
    track = bpy.data.collections.get(B19_TRACK)
    if reference is None or track is None:
        raise ValueError("Expected the validated B19 Blender scene as --b19-reference")
    expected = {row["equipment"]: row for row in slots + fixed if row["bay"] == "B19"}
    source = {obj.name: obj for obj in reference.objects}
    if set(expected) != set(source) or len(expected) != 27:
        raise ValueError("The B19 reference does not match the native B19 equipment and rail scope")
    for name, row in expected.items():
        if math.dist(row["origin_m"], source[name].location) > .0001:
            raise ValueError(f"The B19 reference does not match source coordinates for {name}")

    detailed_tracks = {obj["source_link_id"]: obj for obj in track.objects if "source_link_id" in obj}
    local_rails = {row["NAME"]: row for row in rails if row["BAY_NAME"] == "B19"}
    if set(detailed_tracks) != set(local_rails) or len(local_rails) != 40:
        raise ValueError("The B19 reference does not match source rail IDs")
    for name, row in local_rails.items():
        obj = detailed_tracks[name]
        xy = tuple(row[key] for key in ("x0", "y0", "x1", "y1"))
        if (
            math.dist(xy, obj["source_xy_mm"]) > .1
            or row["FROM_NODE"] != obj["source_from"]
            or row["TO_NODE"] != obj["source_to"]
            or row["CURVE"] != obj["source_curve"]
        ):
            raise ValueError(f"The B19 reference does not match source rail {name}")

    unchanged = all(
        assignment[row["slot_id"]]["equipment"] == row["equipment"]
        for row in slots if row["bay"] == "B19"
    )
    base_transforms = {
        obj["slot_id"]: (obj["asset_id"], obj.rotation_euler.z, obj.scale[0])
        for obj in reference.objects if "slot_id" in obj
    }
    for obj in list(reference.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.collections.remove(reference)

    finish = bpy.data.collections["Fixed finish and signs"]
    old_shell = (
        "Stage backdrop", "Backdrop kick panel", "Backlit interbay closure", "Interbay glazed",
        "Interbay sightline", "Interbay flush push plate",
        "Outer wall beneath passing rail", "Outer wall cap at passing rail", "Service aisle perimeter panel",
    )
    for name in ("Bay building | presentation assumptions", finish.name, "Cleanroom practical lighting"):
        for obj in list(bpy.data.collections[name].objects):
            if obj.name.startswith(old_shell):
                bpy.data.objects.remove(obj, do_unlink=True)
    # Keep fixed services and remove machine-specific signs from changed layouts.
    if not unchanged:
        remove_reference_device_labels(finish, expected)
        for obj in finish.objects:
            if obj.name.startswith(("Production zone hanging sign", "WET / CLEAN", "IMPLANT / EPI", "Zone sign drop bracket")):
                obj.hide_render = obj.hide_viewport = True
        transfer = bpy.data.collections[B19_TRANSFER]
        transfer.hide_render = transfer.hide_viewport = True
        services = bpy.data.collections["Maintenance chase | representative imager layout"]
        for obj in services.all_objects:
            if obj.type == "FONT" and any(name in obj.data.body for name in expected):
                obj.data.body = "SERVICE"
        if "SCENE_TRANSFER_FRAMES" in bpy.context.scene:
            del bpy.context.scene["SCENE_TRANSFER_FRAMES"]
    roof = bpy.data.collections["Roof and lighting fixtures 4.25 m"]
    roof.hide_render = roof.hide_viewport = True
    bpy.context.scene["b19_handoff_available"] = unchanged
    return base_transforms if unchanged else {}


def install_ports(parent, ports):
    if not ports:
        return
    group = collection("Source port positions | viewport overlay", parent)
    for row in ports:
        obj = bpy.data.objects.new(row["name"], None)
        obj.empty_display_type = "CIRCLE"
        obj.empty_display_size = .12
        obj.location = (*row["xy_m"], RAIL_Z)
        for field in ("rail_id", "source_equipment"):
            obj[field] = row[field]
        group.objects.link(obj)
    group.hide_viewport = True
    group.hide_render = True


def check_placement(objects, rows):
    max_error = 0.0
    for obj, row in zip(objects, rows, strict=True):
        error = math.dist(obj.location, row["origin_m"])
        max_error = max(max_error, error)
        if obj["equipment"] != row["equipment"] or obj["asset_id"] != row["asset_id"]:
            raise ValueError(f"Blender asset identity differs at {obj.name}")
        if not all(size <= limit + 1e-7 for size, limit in zip(row["visual_extent_m"], row["slot_extent_m"])):
            raise ValueError(f"Model exceeds slot envelope at {obj.name}")
    if max_error > 0.0001:
        raise ValueError(f"Blender coordinate error {max_error} m exceeds 0.1 mm")
    return max_error


def configure_render(scene, args):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 4
    scene.render.resolution_x, scene.render.resolution_y = args.size
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -.22
    world = bpy.data.worlds.new("Fab | neutral studio")
    if world.node_tree is None:
        world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    light = nodes["Background"]
    light.inputs["Color"].default_value = (.77, .83, .89, 1)
    light.inputs["Strength"].default_value = .34
    studio = nodes.new("ShaderNodeBackground")
    studio.inputs["Color"].default_value = (.028, .044, .054, 1)
    studio.inputs["Strength"].default_value = .80
    mix = nodes.new("ShaderNodeMixShader")
    ray = nodes.new("ShaderNodeLightPath")
    links.new(ray.outputs["Is Camera Ray"], mix.inputs[0])
    links.new(light.outputs[0], mix.inputs[1])
    links.new(studio.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes["World Output"].inputs[0])
    scene.world = world


def build(args):
    catalog = read_json(args.assets)["assets"]
    factory = load_scene(args.scene, catalog)
    slots = sorted(factory["placements"], key=lambda row: row["slot_id"])
    fixed = factory.get("fixed_equipment", [])
    assignment = read_assignment(args.layout, slots)
    rails = rail_geometry(factory.get("rails", []))
    ports = factory.get("ports", [])
    placed = [fitted_slot(row, assignment[row["slot_id"]], catalog) for row in slots]
    fixed_placed = [fitted_slot(row, row, catalog) for row in fixed]
    if args.b19_reference:
        base_transforms = use_b19_reference(args.b19_reference, slots, fixed, rails, assignment)
        for row in placed:
            if row["slot_id"] in base_transforms:
                asset_id, yaw, scale = base_transforms[row["slot_id"]]
                if asset_id != row["asset_id"] or not math.isclose(yaw, math.radians(row["yaw_z_deg"]), abs_tol=1e-6):
                    raise ValueError(f"B19 asset or orientation mismatch for {row['equipment']}")
                if not math.isclose(scale, row["uniform_visual_scale"], abs_tol=1e-6):
                    raise ValueError(f"B19 asset scale mismatch for {row['equipment']}")
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)

    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    title = factory.get("title") or factory["factory"]
    scene.name = f"{title} | {args.layout.stem if args.layout else 'source layout'}"
    configure_render(scene, args)

    rows = placed + fixed_placed
    adjusted = clear_visual_intersections(rows, len(placed))
    remaining = list(intersections(rows))
    if any(a < len(placed) or b < len(placed) for a, b in remaining):
        raise ValueError("Visual equipment footprints still overlap")
    if args.b19_reference and set(base_transforms).intersection(adjusted):
        raise ValueError("Visual fitting would move the validated B19 handoff equipment")

    parent = scene.collection
    equipment = collection(PRODUCTION, parent)
    by_bay = {bay: collection(f"Production | {bay}", equipment) for bay in sorted({r["bay"] for r in slots})}
    catalog_dir = args.assets.resolve().parent
    instances = [equipment_instance(by_bay[row["bay"]], row, catalog, catalog_dir) for row in placed]
    facilities = collection("Fixed equipment | outside solver assignment", parent)
    instances.extend(equipment_instance(facilities, row, catalog, catalog_dir) for row in fixed_placed)
    arch = collection("Factory floor and bay markings", parent)
    lights = collection("Factory overview lighting", parent)
    detail = "B19" if args.b19_reference else None
    native_bays = {detail} if detail else set()
    extents = [
        room.world_box(*room.bounds, 0, room.height)[:4]
        for room in plan_rooms(slots, fixed, native_bays, RAIL_Z).values()
    ]
    geometry = install_architecture(
        scene, arch, lights, slots + fixed, rails, detailed_bay=detail, extra_floor_bounds=extents,
    )
    rail_group = collection("AMHS tracks | source topology", parent)
    centerlines = []
    track = install_full_track(
        rail_group, rails, exclude_bays=native_bays, rail_z=RAIL_Z, centerlines=centerlines,
    )
    install_ports(parent, ports)
    rooms, bay_checks = build_bay_plan(
        slots, fixed, rows, catalog, centerlines, geometry["bounds_m"], RAIL_Z, native_bays=native_bays,
    )
    if detail:
        bay_checks[detail]["native_room_clearance"] = adapt_native_b19(rooms[detail], centerlines, RAIL_Z)
    closeups, ceiling, practical = install_bay_modules(scene, rooms, centerlines, RAIL_Z, geometry["bounds_m"])
    service_report = install_service_canopies(rooms, ceiling, practical, centerlines, RAIL_Z)
    cutaway, interior = configure_view_layers(scene, ceiling, practical, lights)

    cameras = ("00 | Full fab cutaway", "05 | Full fab plan")
    scene.camera = install_overview_camera(scene, geometry["bounds_m"], name=cameras[0])
    install_overview_camera(scene, geometry["bounds_m"], name=cameras[1], top=True)
    bpy.context.view_layer.update()
    max_error = check_placement(instances, rows)
    if track["rendered_links"] + track["excluded_links"] != len(rails):
        raise ValueError("Some input rail links were not installed")
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.clip_end = scene.camera.data.clip_end
                area.spaces.active.region_3d.view_perspective = "CAMERA"
                area.spaces.active.shading.color_type = "MATERIAL"

    report = {
        "factory": factory["factory"], "layout_file": args.layout.name if args.layout else None,
        "source_sha256": hashlib.sha256(args.scene.read_bytes()).hexdigest(),
        "solver_result_sha256": hashlib.sha256(args.layout.read_bytes()).hexdigest() if args.layout else None,
        "production_equipment": len(slots), "production_bays": len(by_bay),
        "fixed_equipment": len(fixed), "rail_links": len(rails), "source_ports": len(ports),
        "moved_equipment": sum(a["equipment"] != b["equipment"] for a, b in zip(slots, placed, strict=True)),
        "changed_group_slots": sum(a["tool_group"] != b["tool_group"] for a, b in zip(slots, placed, strict=True)),
        "max_blender_position_error_m": max_error,
        "scaled_production_proxies": sum(row["uniform_visual_scale"] < 1 for row in placed),
        "minimum_production_proxy_scale": min(row["uniform_visual_scale"] for row in placed),
        "visual_overlap_adjusted_slot_ids": adjusted, "remaining_fixed_overlap_pairs": len(remaining),
        "track_geometry": track, "architecture": geometry,
        "bay_fit_out": {
            "generated": sum(not room.native for room in rooms.values()),
            "retained_detailed": sorted(native_bays),
            "construction_profiles": sorted({room.profile for room in rooms.values()}),
            "new_module_clearance_issues": sum(len(check["issues"]) for check in bay_checks.values()),
            "shared_maintenance": service_report,
            "bays": bay_checks,
        },
        "b19_handoff_available": bool(scene.get("b19_handoff_available", False)),
    }
    selected = {}
    for bay in args.interior:
        name, _, style = bay.partition(":")
        camera = closeups.get(name, {}).get(style or "aisle")
        if camera is None:
            raise ValueError(f"Interior view is unavailable for {bay}")
        selected[bay.replace(":", "_")] = camera

    scene["fab3d_report"] = json.dumps(report, ensure_ascii=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = "//" + args.output.with_suffix(".png").name
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output.resolve()), compress=True)
    if args.render:
        args.render.parent.mkdir(parents=True, exist_ok=True)
        scene.render.filepath = str(args.render.resolve())
        bpy.ops.render.render(write_still=True)
    if selected:
        args.interior_dir.mkdir(parents=True, exist_ok=True)
        cutaway.use = False
        interior.use = True
        scene.render.resolution_x, scene.render.resolution_y = 1400, 890
        scene.cycles.adaptive_threshold = .073
        scene.cycles.time_limit = 24
        scene.render.use_persistent_data = True
        for name, camera in selected.items():
            scene.camera = camera
            scene.render.filepath = str((args.interior_dir / f"{name}.png").resolve())
            bpy.ops.render.render(write_still=True, layer=interior.name)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True, help="fab-scene-3d-v1 input")
    parser.add_argument("--assets", type=Path, required=True, help="Asset catalog JSON")
    parser.add_argument("--layout", type=Path, help="Optional solver assignment CSV/JSON/ZIP")
    parser.add_argument("--b19-reference", type=Path, help="Optional native B19 Blender close-up")
    parser.add_argument("--output", type=Path, required=True, help="Output Blender project (.blend)")
    parser.add_argument("--report", type=Path, help="Placement and geometry verification JSON")
    parser.add_argument("--render", type=Path, help="Optional render file (.png)")
    parser.add_argument("--interior", action="append", default=[], metavar="BAY[:aisle|service]",
                        help="Add a rendered bay close-up; repeat to select more bays")
    parser.add_argument("--interior-dir", type=Path, help="Directory for requested interior renders")
    parser.add_argument("--size", type=int, nargs=2, default=(1920, 1100), metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--samples", type=int, default=12)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if args.interior and not args.interior_dir:
        parser.error("--interior-dir is required with --interior")
    if min(*args.size, args.samples) <= 0:
        parser.error("--size and --samples must be positive")
    if args.output.suffix.lower() != ".blend" or (args.render and args.render.suffix.lower() != ".png"):
        parser.error("--output must be a .blend file and --render must be a .png file")
    output_paths = [path.resolve() for path in (args.output, args.render, args.report) if path]
    input_paths = {path.resolve() for path in (args.scene, args.assets, args.layout, args.b19_reference) if path}
    if len(output_paths) != len(set(output_paths)) or input_paths.intersection(output_paths):
        parser.error("Input and output paths must be distinct")
    build(args)


if __name__ == "__main__":
    main()
