"""Read, validate, and fit the data used by the Blender layout renderer."""

import json
import math
from collections import Counter
from pathlib import Path


SCHEMA = "fab-scene-3d-v1"
CLEARANCE_M = 0.02


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return value


def vector(value, length, label):
    if not isinstance(value, (tuple, list)) or len(value) != length:
        raise ValueError(f"{label} must have {length} coordinates")
    return tuple(number(component, label) for component in value)


def unique(values, label):
    if len(set(values)) != len(values):
        duplicate = next(value for value, count in Counter(values).items() if count > 1)
        raise ValueError(f"Duplicate {label}: {duplicate}")


def load_scene(path, assets):
    doc = read_json(path)
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("distance_unit") != "m":
        raise ValueError(f"Expected {SCHEMA} with distance_unit=m")
    text(doc.get("factory"), "factory")
    slots = doc["placements"]
    fixed = doc.get("fixed_equipment", [])
    rails = doc.get("rails", [])
    ports = doc.get("ports", [])
    if not all(isinstance(rows, list) for rows in (slots, fixed, rails, ports)) or not slots:
        raise ValueError("Expected a nonempty placements list and optional fixed_equipment, rails and ports lists")

    for slot in slots:
        if type(slot["slot_id"]) is not int or slot["slot_id"] < 0:
            raise ValueError("slot_id must be a nonnegative integer")
    unique([row["slot_id"] for row in slots], "slot_id")
    unique([row["equipment"] for row in slots + fixed], "equipment")
    unique([tuple(row["origin_m"][:2]) for row in slots], "production slot center")
    for row in slots + fixed:
        name = text(row["equipment"], "equipment")
        text(row["tool_group"], f"{name} tool_group")
        text(row["bay"], f"{name} bay")
        if row["asset_id"] not in assets:
            raise ValueError(f"{name}: unknown asset_id {row['asset_id']!r}")
        vector(row["origin_m"], 3, f"{name} origin_m")
        if row["origin_m"][2] != 0:
            raise ValueError(f"{name}: use Z=0 for a single-level factory")
        if min(vector(row["slot_extent_m"], 2, f"{name} slot_extent_m")) <= 0:
            raise ValueError(f"{name}: slot extent must be positive")
        number(row.get("yaw_z_deg", 0), f"{name} yaw_z_deg")
        if "port_xy_m" in row:
            vector(row["port_xy_m"], 2, f"{name} port_xy_m")
    unique([row["name"] for row in rails], "rail name")
    for row in rails:
        name = text(row["name"], "rail name")
        text(row["bay"], f"{name} bay")
        text(row["from_node"], f"{name} from_node")
        text(row["to_node"], f"{name} to_node")
        start = vector(row["start_m"], 2, f"{name} start_m")
        end = vector(row["end_m"], 2, f"{name} end_m")
        if math.dist(start, end) < 1e-6 or type(row["curve"]) is not bool:
            raise ValueError(f"{name}: invalid rail segment")
    rail_ids = {row["name"] for row in rails}
    equipment = {row["equipment"] for row in slots + fixed}
    unique([row["name"] for row in ports], "port name")
    for row in ports:
        vector(row["xy_m"], 2, f"{row['name']} xy_m")
        if row["rail_id"] not in rail_ids or row["source_equipment"] not in equipment:
            raise ValueError(f"{row['name']}: invalid rail or source equipment reference")
    by_port = {row["name"]: row for row in ports}
    for row in slots + fixed:
        if row.get("port_id"):
            port = by_port.get(row["port_id"])
            if port is None:
                raise ValueError(f"{row['equipment']}: unknown port {row['port_id']}")
            if "port_xy_m" in row and math.dist(row["port_xy_m"], port["xy_m"]) > 1e-6:
                raise ValueError(f"{row['equipment']}: port_xy_m disagrees with {row['port_id']}")
            row["port_xy_m"] = port["xy_m"]
    return doc


def rail_geometry(rails):
    """Convert metres to the track builder's source-coordinate convention."""
    return [
        {
            "NAME": row["name"], "BAY_NAME": row["bay"],
            "FROM_NODE": row["from_node"], "TO_NODE": row["to_node"],
            "CURVE": int(row["curve"]),
            "x0": row["start_m"][0] * 1000, "y0": row["start_m"][1] * 1000,
            "x1": row["end_m"][0] * 1000, "y1": row["end_m"][1] * 1000,
        }
        for row in rails
    ]


def heading(origin, port, extent):
    dx, dy = (port[0] - origin[0], port[1] - origin[1])
    if abs(dx) / extent[0] >= abs(dy) / extent[1] and dx:
        return 90 if dx > 0 else -90
    return 180 if dy > 0 else 0


def fitted_slot(slot, machine, assets):
    """Fit the incoming visual model inside the target footprint at its slot yaw."""
    yaw = slot.get("yaw_z_deg", 0)
    sine, cosine = abs(math.sin(math.radians(yaw))), abs(math.cos(math.radians(yaw)))
    width, depth = slot["slot_extent_m"]
    margin = min(CLEARANCE_M, width * 0.1, depth * 0.1)
    asset_id = machine["asset_id"]
    asset = assets[asset_id]
    base = asset.get("compact_of", asset_id)
    options = [base]
    if f"{base}_compact" in assets:
        options.append(f"{base}_compact")
    best = None
    for option in options:
        dim = assets[option]["dimensions_m"]
        w = cosine * dim["width"] + sine * dim["depth"]
        d = sine * dim["width"] + cosine * dim["depth"]
        scale = min(1.0, (width - 2 * margin) / w, (depth - 2 * margin) / d)
        if best is None or scale > best[0] + 0.005:
            best = scale, option, [w * scale, d * scale]
    scale, variant, visual_extent = best
    return {
        **slot,
        "equipment": machine["equipment"],
        "tool_group": machine["tool_group"],
        "asset_id": variant,
        "visual_extent_m": visual_extent,
        "uniform_visual_scale": scale,
    }


def intersections(rows):
    spans = []
    for index, row in enumerate(rows):
        x, y, _ = row["origin_m"]
        w, d = row["visual_extent_m"]
        spans.append((x - w / 2, x + w / 2, y - d / 2, y + d / 2, index))
    spans.sort()
    for index, (_, right, bottom, top, first) in enumerate(spans):
        for left, _, other_bottom, other_top, second in spans[index + 1:]:
            if left >= right - 1e-7:
                break
            if min(top, other_top) - max(bottom, other_bottom) > 1e-7:
                yield first, second


def clear_visual_intersections(rows, fixed_start):
    """Shrink visual proxies as needed, leaving source slots and fixed assets in place."""
    adjusted = set()
    for first, second in list(intersections(rows)):
        a, b = rows[first], rows[second]
        shrink_a, shrink_b = first < fixed_start, second < fixed_start
        if not (shrink_a or shrink_b):
            continue
        limits = []
        for axis in (0, 1):
            distance = abs(a["origin_m"][axis] - b["origin_m"][axis])
            extents = (a["visual_extent_m"][axis], b["visual_extent_m"][axis])
            movable = sum(size for size, can_shrink in zip(extents, (shrink_a, shrink_b)) if can_shrink)
            anchored = sum(extents) - movable
            limits.append((2 * max(0.0, distance - .010) - anchored) / movable)
        scale = max(limits)
        if scale >= 1:
            continue
        if scale <= 0:
            raise ValueError(f"Equipment centers conflict: {a['equipment']} and {b['equipment']}")
        for index, row in ((first, a), (second, b)):
            if index < fixed_start:
                row["uniform_visual_scale"] *= scale
                row["visual_extent_m"] = [size * scale for size in row["visual_extent_m"]]
                adjusted.add(row["slot_id"])
    return sorted(adjusted)
