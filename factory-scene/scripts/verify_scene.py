"""Read a saved Blender project and verify its placement and source geometry."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "layout3d"))
from scene_data import load_scene, read_json
from solver_layout import read_assignment

PRODUCTION = "Production equipment | assigned by slot"
FACILITIES = "Fixed equipment | outside solver assignment"
TRACK = "AMHS tracks | source topology"
DETAIL_TRACK = "B19 original graph | 40 rail links"
TRANSFER = "IMP0107 on-rail transport and FOUP handoff"
PORTS = "Source port positions | viewport overlay"
POSITION_TOLERANCE_M = 0.0001


def check(condition, description):
    if not condition:
        raise ValueError(description)


def near(actual, expected):
    return math.dist(actual, expected) <= POSITION_TOLERANCE_M


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("blend", "scene", "assets"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--layout", type=Path)
    parser.add_argument("--compare-fixed", type=Path)
    parser.add_argument("--expect-b19", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])

    assets = read_json(args.assets)["assets"]
    source = load_scene(args.scene, assets)
    slots = source["placements"]
    fixed = source.get("fixed_equipment", [])
    assignment = read_assignment(args.layout, slots)
    bpy.ops.wm.open_mainfile(filepath=str(args.blend.resolve()), load_ui=False, use_scripts=False)
    report = json.loads(bpy.context.scene["fab3d_report"])
    check(report["source_sha256"] == hashlib.sha256(args.scene.read_bytes()).hexdigest(), "Incorrect source digest")
    layout_digest = hashlib.sha256(args.layout.read_bytes()).hexdigest() if args.layout else None
    check(report["solver_result_sha256"] == layout_digest, "Incorrect solver result digest")

    installed = verify_equipment(slots, fixed, assignment, assets)
    detail_tracks = bpy.data.collections.get(DETAIL_TRACK)
    check(bool(detail_tracks) == args.expect_b19, "Unexpected B19 detail track state")
    rails = verify_tracks(source.get("rails", []), detail_tracks)
    ports = verify_ports(source.get("ports", []))
    handoff = verify_transfer(slots, assignment, args.expect_b19)
    architecture = verify_fit_out(report, {row["bay"] for row in slots})
    fixed_signature = facility_transforms()
    if args.compare_fixed:
        bpy.ops.wm.open_mainfile(filepath=str(args.compare_fixed.resolve()), load_ui=False, use_scripts=False)
        check(fixed_signature == facility_transforms(), "A fixed facility transform differs from the original")
        if architecture is not None:
            baseline = json.loads(bpy.context.scene["fab3d_report"])
            check(architecture_signature(report) == architecture_signature(baseline),
                  "Bay profiles, room boundaries, or service routes differ from the original")

    moved = sum(assignment[row["slot_id"]]["equipment"] != row["equipment"] for row in slots)
    group_changes = sum(assignment[row["slot_id"]]["tool_group"] != row["tool_group"] for row in slots)
    check(report["moved_equipment"] == moved, "Report moved equipment count disagrees")
    check(report["changed_group_slots"] == group_changes, "Report changed group count disagrees")
    print(json.dumps({
        "blend": args.blend.name,
        "checked_production": installed,
        "moved_equipment": moved,
        "changed_group_slots": group_changes,
        "checked_fixed": len(fixed_signature),
        "fixed_match_original": True if args.compare_fixed else None,
        "checked_rails": rails,
        "checked_source_ports": ports,
        "b19_transfer_visible": handoff,
        "checked_bay_fit_outs": architecture,
    }, ensure_ascii=False), flush=True)


def architecture_signature(report):
    fields = ("profile", "bounds_m", "aisle_axis", "aisle_width_m", "service_sides", "ceiling_underside_m",
              "rail_wall_apertures", "practical_lights")
    return {bay: tuple(row[key] for key in fields)
            for bay, row in report["bay_fit_out"]["bays"].items()}


def verify_fit_out(report, bay_names):
    fit_out = report.get("bay_fit_out")
    if fit_out is None:
        return None
    rows = fit_out["bays"]
    check(rows.keys() == bay_names, "Architectural bay coverage differs from the source")
    scene = bpy.context.scene
    for bay, row in rows.items():
        check(not row["issues"], f"{bay}: {row['issues']}")
        if row["construction"] != "generated":
            check(row["native_room_clearance"]["verified_static_bounds"] > 0, f"{bay}: missing native audit")
            continue
        walls = bpy.data.collections.get(f"{bay} | {row['profile']}")
        roof = bpy.data.collections.get(f"{bay} | ceiling and AMHS supports")
        lights = bpy.data.collections.get(f"{bay} | luminaire emitters")
        check(walls and any(obj.get("part_category") == "Flush wall panel" for obj in walls.objects),
              f"{bay}: missing wall geometry")
        check(roof and any(obj.get("part_category") == "Ceiling cassette" for obj in roof.objects),
              f"{bay}: missing ceiling geometry")
        check(lights and len(lights.objects) == row["practical_lights"] > 0, f"{bay}: missing practical lamps")
        check(bpy.data.objects.get(f"Bay {bay} | process aisle"), f"{bay}: missing aisle camera")
    check({"Cutaway", "Interior"} <= {layer.name for layer in scene.view_layers}, "Missing cutaway or interior layer")
    return len(rows)


def verify_equipment(slots, fixed, assignment, assets):
    def instance(obj, site, machine):
        label = machine["equipment"]
        check(obj["equipment"] == label and obj["tool_group"] == machine["tool_group"], f"{obj.name}: wrong machine")
        check(obj["bay"] == site["bay"] and near(obj.location, site["origin_m"]), f"{label}: wrong site")
        check(near(obj["slot_extent_m"], site["slot_extent_m"]), f"{label}: wrong slot envelope")
        yaw = math.radians(site.get("yaw_z_deg", 0))
        check(near(obj.rotation_euler, (0, 0, yaw)), f"{label}: wrong yaw")
        asset_id = obj["asset_id"]
        basis = assets[asset_id].get("compact_of", asset_id)
        expected = assets[machine["asset_id"]].get("compact_of", machine["asset_id"])
        check(basis == expected, f"{label}: {basis} asset instead of {expected}")
        group = obj.instance_collection
        check(obj.instance_type == "COLLECTION" and group and group.name == f"Asset | {asset_id}", f"{label}: wrong collection")
        check(group in mesh_assets, f"{label}: asset is not backed by an installed mesh")
        scale = obj.scale.x
        check(0 < scale <= 1.000001 and near(obj.scale, (scale,) * 3), f"{label}: invalid scale")
        dim = assets[asset_id]["dimensions_m"]
        sin, cos = abs(math.sin(yaw)), abs(math.cos(yaw))
        w = scale * (cos * dim["width"] + sin * dim["depth"])
        d = scale * (sin * dim["width"] + cos * dim["depth"])
        check(all(size <= limit + 1e-5 for size, limit in zip((w, d), site["slot_extent_m"])), f"{label}: asset exceeds slot")
        check(obj.get("source_slot_port") == site.get("port_id"), f"{label}: wrong source slot port")
        if site.get("port_id"):
            check(near(obj["source_slot_port_xy_m"], site["port_xy_m"]), f"{label}: wrong port coordinates")

    mesh_assets = {
        group for group in bpy.data.collections if group.name.startswith("Asset | ")
        and any(obj.type == "MESH" and obj.data.polygons for obj in group.objects)
    }
    slots_by_id = {row["slot_id"]: row for row in slots}
    groups = bpy.data.collections[PRODUCTION].children
    check({group.name for group in groups} == {f"Production | {row['bay']}" for row in slots}, "Wrong production Bay list")
    installed = set()
    for group in groups:
        for obj in group.objects:
            slot_id = obj["slot_id"]
            check(slot_id not in installed and slot_id in slots_by_id, f"Unknown or repeated slot {slot_id}")
            site = slots_by_id[slot_id]
            check(group.name == f"Production | {site['bay']}", f"{obj.name}: linked to wrong Bay")
            instance(obj, site, assignment[slot_id])
            installed.add(slot_id)
    check(installed == slots_by_id.keys(), "Production slots missing")
    fixed_by_name = {row["equipment"]: row for row in fixed}
    fixed_objects = bpy.data.collections[FACILITIES].objects
    check(len(fixed_objects) == len(fixed) and {obj["equipment"] for obj in fixed_objects} == fixed_by_name.keys(), "Fixed facilities differ")
    for obj in fixed_objects:
        site = fixed_by_name[obj["equipment"]]
        instance(obj, site, site)
    return len(installed)


def facility_transforms():
    return {
        obj["equipment"]: (tuple(obj.location), tuple(obj.rotation_euler), tuple(obj.scale), obj["asset_id"])
        for obj in bpy.data.collections[FACILITIES].objects
    }


def verify_tracks(rails, detail_tracks):
    expected = {rail["name"]: rail for rail in rails}
    seen = set()

    def check_link(name, bay, from_node, to_node, curve, coordinates):
        check(name not in seen and name in expected, f"Unknown or repeated rail {name}")
        row = expected[name]
        check((bay, from_node, to_node, bool(curve)) == (row["bay"], row["from_node"], row["to_node"], row["curve"]), f"{name}: wrong topology")
        check(near(tuple(value / 1000 for value in coordinates), (*row["start_m"], *row["end_m"])), f"{name}: wrong endpoints")
        seen.add(name)

    group = bpy.data.collections[TRACK]
    check(not group.hide_viewport and not group.hide_render, "Plant rail collection is hidden")
    for batch in group.objects:
        links = json.loads(batch["source_links_json"])
        check(len(links) == batch["source_link_count"] and batch.type == "MESH" and batch.data.polygons, f"{batch.name}: missing rail mesh")
        for link in links:
            name = link["NAME"]
            check(link["BAY_NAME"] == batch["bay"], f"{name}: wrong rail batch")
            check_link(name, link["BAY_NAME"], link["FROM_NODE"], link["TO_NODE"], link["CURVE"],
                       tuple(link[key] for key in ("x0", "y0", "x1", "y1")))
    if detail_tracks:
        check(not detail_tracks.hide_viewport and not detail_tracks.hide_render, "B19 detail track is hidden")
        for obj in detail_tracks.objects:
            if "source_link_id" in obj:
                geometry = obj.instance_collection or any(
                    child.type == "MESH" and child.data.polygons for child in (obj, *obj.children_recursive)
                )
                check(geometry, f"{obj.name}: missing rail geometry")
                check_link(obj["source_link_id"], "B19", obj["source_from"], obj["source_to"],
                           obj["source_curve"], obj["source_xy_mm"])
    check(seen == expected.keys(), f"Missing {len(expected.keys() - seen)} rail links")
    return len(seen)


def verify_ports(ports):
    expected = {row["name"]: row for row in ports}
    group = bpy.data.collections.get(PORTS)
    if not expected:
        check(not group or not group.objects, "Unexpected port markers")
        return 0
    check(group and len(group.objects) == len(expected), "Source port count differs")
    checked = set()
    for obj in group.objects:
        name = obj.name
        # Blender may suffix a marker if the B19 detail already owns that object name.
        if name not in expected:
            name = name.rpartition(".")[0]
        check(name not in checked and name in expected, f"Unknown or repeated source port {name}")
        row = expected[name]
        check(near(obj.location[:2], row["xy_m"]), f"{name}: wrong port position")
        check(obj["source_equipment"] == row["source_equipment"] and obj["rail_id"] == row["rail_id"], f"{name}: wrong port owner or rail")
        checked.add(name)
    return len(checked)


def verify_transfer(slots, assignment, expect_b19):
    scene = bpy.context.scene
    group = bpy.data.collections.get(TRANSFER)
    available = expect_b19 and all(
        assignment[row["slot_id"]]["equipment"] == row["equipment"] for row in slots if row["bay"] == "B19"
    )
    check(bool(scene.get("b19_handoff_available")) == available, "Wrong B19 handoff state")
    check(bool(group) == expect_b19, "Unexpected handoff collection")
    if group:
        check(group.hide_viewport == group.hide_render == (not available), "Stale or hidden B19 handoff geometry")
        check(("SCENE_TRANSFER_FRAMES" in scene) == available, "Stale or missing B19 transfer markers")
    return available


if __name__ == "__main__":
    main()
