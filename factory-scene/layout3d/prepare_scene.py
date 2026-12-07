"""Convert project instance files and track data to fab-scene-3d-v1."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from scene_data import SCHEMA, heading, read_json, write_json


def meters(*values):
    return [float(value) / 1000 for value in values]


def from_html(doc):
    rails = [
        {
            "name": row["NAME"], "bay": row["BAY_NAME"], "from_node": row["FROM_NODE"],
            "to_node": row["TO_NODE"], "curve": bool(int(row["CURVE"])),
            "start_m": meters(row["x0"], row["y0"]), "end_m": meters(row["x1"], row["y1"]),
        }
        for row in doc["rails"]
    ]
    ports = [
        {
            "name": row["NAME"], "source_equipment": row["EQP_NAME"],
            "rail_id": row["RAILLINE_NAME"], "xy_m": meters(row["derived_x"], row["derived_y"]),
        }
        for row in doc["ports"]
    ]
    fixed = [
        {
            "equipment_name": row["NAME"], "tool_group": row["TOOL_GROUP"], "bay": row["BAY"],
            "x": row["POSITION_X"], "y": row["POSITION_Y"], "width": row["WIDTH"],
            "height": row["HEIGHT"],
        }
        for row in doc["equipment"]
        if row["kind"] != "PRODUCTION"
    ]
    return rails, ports, fixed


def from_factory_tracks(doc):
    nodes = {row["NAME"]: meters(row["POSITION_X"], row["POSITION_Y"]) for row in doc["Address"]}
    rails = [
        {
            "name": row["NAME"], "bay": row["BAY_NAME"], "from_node": row["FROM_NODE"],
            "to_node": row["TO_NODE"], "curve": bool(int(row.get("CURVE", 0))),
            "start_m": nodes[row["FROM_NODE"]], "end_m": nodes[row["TO_NODE"]],
        }
        for row in doc["Rail"]
    ]
    by_name = {row["name"]: row for row in rails}
    ports = []
    for row in doc["ports"]:
        rail = by_name[row["rail_name"]]
        start, end = rail["start_m"], rail["end_m"]
        length = sum((a - b) ** 2 for a, b in zip(start, end)) ** 0.5
        if not length:
            raise ValueError(f"Zero-length rail: {rail['name']}")
        if rail["curve"]:
            raise ValueError(f"{row['port_name']}: curved rails require explicit port coordinates")
        fraction = float(row["port_distance"]) / (1000 * length)
        if not -1e-6 <= fraction <= 1 + 1e-6:
            raise ValueError(f"{row['port_name']}: distance falls outside rail")
        ports.append({
            "name": row["port_name"], "source_equipment": row["name"],
            "rail_id": row["rail_name"], "xy_m": [a + fraction * (b - a) for a, b in zip(start, end)],
        })
    return rails, ports


def build_scene(instance, rails, ports, fixed_rows, group_assets, factory, title):
    by_port = {row["name"]: row for row in ports}
    ports_by_machine = {}
    for row in ports:
        ports_by_machine.setdefault(row["source_equipment"], row)
    slots = []
    for machine in instance["equipment"]:
        group = machine["group"]
        model = machine.get("asset_id") or group_assets.get(group)
        if not model:
            raise ValueError(f"{machine['name']}: add an asset_id for process group {group}")
        center = meters(machine["position_x"], machine["position_y"], 0)
        extent = meters(machine["width"], machine["height"])
        slot = {
            "slot_id": machine["index"], "equipment": machine["name"], "tool_group": group,
            "bay": machine["bay"], "asset_id": model, "origin_m": center, "slot_extent_m": extent,
            "yaw_z_deg": machine.get("yaw_z_deg", 0),
        }
        port = by_port.get(machine.get("port_name"))
        if port:
            slot["port_id"] = port["name"]
            slot["port_xy_m"] = port["xy_m"]
            slot["yaw_z_deg"] = machine.get("yaw_z_deg", heading(center, port["xy_m"], extent))
        slots.append(slot)
    fixed = []
    for row in fixed_rows:
        center = meters(row["x"], row["y"], 0)
        extent = meters(row["width"], row["height"])
        port = ports_by_machine.get(row["equipment_name"])
        stocker = row["tool_group"] == "STOCKER"
        fixed.append({
            "equipment": row["equipment_name"], "tool_group": row["tool_group"], "bay": row["bay"],
            "asset_id": row.get("asset_id") or ("stocker" if stocker else "efem"),
            "origin_m": center, "slot_extent_m": extent,
            "yaw_z_deg": heading(center, port["xy_m"], extent) if port else 0,
            **({"port_id": port["name"], "port_xy_m": port["xy_m"]} if port else {}),
        })
    return {
        "schema": SCHEMA, "distance_unit": "m", "factory": factory, "title": title or factory,
        "placements": slots, "fixed_equipment": fixed, "rails": rails, "ports": ports,
    }


def factory_bundle(path):
    with ZipFile(path) as archive:
        files = [name for name in archive.namelist() if name.endswith("/instance/instance.json")]
        if len(files) != 1:
            raise ValueError("Expected one factory directory with instance/instance.json")
        prefix = files[0].removesuffix("instance/instance.json")

        def read(name, default):
            member = prefix + name
            if member not in archive.namelist():
                return default
            return json.loads(archive.read(member))

        return (
            read("instance/instance.json", {}),
            read("rail_ports.json", {"Address": [], "Rail": [], "ports": []}),
            read("instance/plant.json", {}).get("fixed", []),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--instance", type=Path, help="Project instance.json")
    source.add_argument("--factory-bundle", type=Path, help="Packaged project factory ZIP")
    tracks = parser.add_mutually_exclusive_group()
    tracks.add_argument("--html-source", type=Path, help="SMAT parsed workbook/HTML data")
    tracks.add_argument("--rail-ports", type=Path, help="Project rail_ports.json")
    parser.add_argument("--plant", type=Path, help="Optional plant.json with fixed equipment")
    parser.add_argument("--group-map", type=Path, help="Group-to-asset mapping JSON or project asset mapping")
    parser.add_argument("--factory-id", help="Override the input factory identifier")
    parser.add_argument("--title")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    fixed = []
    rails = []
    ports = []
    if args.factory_bundle:
        instance, doc, fixed = factory_bundle(args.factory_bundle)
        rails, ports = from_factory_tracks(doc)
    else:
        instance = read_json(args.instance)
    if args.html_source:
        rails, ports, fixed = from_html(read_json(args.html_source))
    if args.rail_ports:
        rails, ports = from_factory_tracks(read_json(args.rail_ports))
    if args.plant:
        fixed = read_json(args.plant).get("fixed", [])
    groups = {}
    if args.group_map:
        source_map = read_json(args.group_map)
        if "factories" in source_map:
            for factory in source_map["factories"].values():
                groups.update({name: mapping["asset_id"] for name, mapping in factory["groups"].items()})
        else:
            groups = source_map
    factory = args.factory_id or instance.get("factory_id") or "smat2022-lvhm-e"
    doc = build_scene(instance, rails, ports, fixed, groups, factory, args.title or instance.get("title"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, doc)
    print(f"{args.output} — {len(doc['placements'])} slots, {len(rails)} rails, {len(ports)} ports")


if __name__ == "__main__":
    main()
