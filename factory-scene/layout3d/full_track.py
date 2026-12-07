"""Render the workbook-derived SMAT2022 AMHS network in Blender metres."""

from collections import Counter, defaultdict
import json
from math import hypot, isfinite


# Lateral offset and vertical offset, aligned with the detailed B19 rail envelope.
PROFILE = ((-.137, .027), (-.077, .027), (-.077, .071), (.077, .071),
           (.077, .027), (.137, .027), (.137, .113), (-.137, .113))


def _unit(x, y):
    length = hypot(x, y)
    return (x / length, y / length) if length else (0.0, 0.0)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _curve(a, b, chord, start, finish):
    # Approximate the turn using the adjacent link directions. Parallel tangents
    # produce a smooth lane change. Radii are absent from the source.
    delta = (b[0] - a[0], b[1] - a[1])
    handle = 1 / 3 if _dot(start, finish) > .999 else .55228475
    reach_start = handle * _dot(delta, start)
    reach_finish = handle * _dot(delta, finish)
    c1 = (a[0] + start[0] * reach_start, a[1] + start[1] * reach_start)
    c2 = (b[0] - finish[0] * reach_finish, b[1] - finish[1] * reach_finish)
    yield a, start
    for step in range(1, 8):
        t = step / 8
        s = 1 - t
        x, y = (
            s**3 * a[axis] + 3 * t * s * s * c1[axis]
            + 3 * t * t * s * c2[axis] + t**3 * b[axis]
            for axis in range(2)
        )
        dx, dy = (
            s * s * (c1[axis] - a[axis]) + 2 * s * t * (c2[axis] - c1[axis])
            + t * t * (b[axis] - c2[axis])
            for axis in range(2)
        )
        yield (x, y), _unit(dx, dy) if dx or dy else chord
    yield b, finish


def _tangent(neighbors, chord):
    # Prefer a directly adjacent straight. A shared chord bisector keeps
    # consecutive curves connected where the workbook has no straight approach.
    for curved in (False, True):
        options = (v for is_curve, v in neighbors if is_curve == curved)
        best = max(options, key=lambda v: _dot(chord, v), default=None)
        if best is None:
            continue
        if not curved and _dot(chord, best) > 1e-8:
            return best, False
        if curved and _dot(chord, best) > -.999:
            return _unit(chord[0] + best[0], chord[1] + best[1]), True
    return chord, True


def _sweep(batch, rings, rail_z):
    vertices, faces, dark_faces = batch["vertices"], batch["faces"], batch["dark_faces"]
    width = len(PROFILE)
    offset = len(vertices)
    for (x, y), (dx, dy) in rings:
        vertices.extend((x - dy * side, y + dx * side, rail_z + z) for side, z in PROFILE)
    faces.append(tuple(offset + j for j in reversed(range(width))))
    for ring in range(len(rings) - 1):
        k = offset + ring * width
        for j in range(width):
            end = (j + 1) % width
            if j in (1, 2, 3):
                dark_faces.append(len(faces))
            faces.append((k + j, k + end, k + width + end, k + width + j))
    end_offset = offset + (len(rings) - 1) * width
    faces.append(tuple(end_offset + j for j in range(width)))
    return max(
        hypot(sum(v[0] for v in vertices[k:k + width]) / width - p[0],
              sum(v[1] for v in vertices[k:k + width]) / width - p[1])
        for p, k in ((rings[0][0], offset), (rings[-1][0], end_offset))
    )


def build_rail_batches(raw_rails, *, exclude_bays=(), rail_z=3.51, centerlines=None):
    """Return bay meshes and geometry QA. Input coordinates are millimetres."""
    if not isfinite(rail_z):
        raise ValueError("Rail elevation must be finite")
    valid = []
    seen = set()
    node_positions = defaultdict(set)
    incoming, outgoing = defaultdict(list), defaultdict(list)
    excluded = set(exclude_bays)
    counts = Counter()
    for row in raw_rails:
        name = row["NAME"]
        if name in seen:
            raise ValueError(f"Duplicate rail link {name}")
        seen.add(name)
        a, b = ((float(row[f"x{i}"]) / 1000, float(row[f"y{i}"]) / 1000) for i in (0, 1))
        if not all(isfinite(v) for v in (*a, *b)):
            raise ValueError(f"Non-finite endpoint on rail link {name}")
        src, dst = row["FROM_NODE"], row["TO_NODE"]
        node_positions[src].add(a)
        node_positions[dst].add(b)
        curve_flag = row["CURVE"]
        if curve_flag not in (0, 1, "0", "1"):
            raise ValueError(f"Invalid CURVE flag on rail link {name}: {curve_flag!r}")
        curved = bool(int(curve_flag))
        counts["input_curved_links" if curved else "input_straight_links"] += 1
        chord = _unit(b[0] - a[0], b[1] - a[1])
        if chord != (0.0, 0.0):
            incoming[dst].append((curved, chord))
            outgoing[src].append((curved, chord))
        else:
            counts["degenerate_links"] += 1
        valid.append((row, curved, a, b, chord))

    batches = {}
    max_endpoint_error = 0.0
    for row, curved, a, b, chord in valid:
        bay = row["BAY_NAME"]
        if chord == (0.0, 0.0):
            counts["skipped_degenerate_links"] += 1
            continue
        if curved:
            start, inferred_start = _tangent(incoming[row["FROM_NODE"]], chord)
            finish, inferred_finish = _tangent(outgoing[row["TO_NODE"]], chord)
            rings = list(_curve(a, b, chord, start, finish))
        else:
            rings = [(a, chord), (b, chord)]
        if centerlines is not None:
            centerlines.append((row["NAME"], bay, tuple(point for point, _ in rings)))
        if bay in excluded:
            counts["excluded_links"] += 1
            continue
        batch = batches.setdefault(bay, {"vertices": [], "faces": [], "dark_faces": [], "links": []})
        if curved:
            if inferred_start or inferred_finish:
                counts["inferred_tangent_curves"] += 1
            counts["rendered_curved_links"] += 1
        else:
            counts["rendered_straight_links"] += 1
        max_endpoint_error = max(max_endpoint_error, _sweep(batch, rings, rail_z))
        batch["links"].append(row)

    stats = {key: counts[key] for key in (
        "input_straight_links", "input_curved_links", "excluded_links",
        "rendered_straight_links", "rendered_curved_links", "inferred_tangent_curves",
        "degenerate_links", "skipped_degenerate_links",
    )}
    stats.update(
        input_links=len(valid),
        rendered_links=counts["rendered_curved_links"] + counts["rendered_straight_links"],
        source_nodes=len(node_positions),
        junction_nodes=sum(len(incoming[n]) > 1 or len(outgoing[n]) > 1 for n in node_positions),
        nodes_with_conflicting_coordinates=sum(len(positions) > 1 for positions in node_positions.values()),
        mesh_objects=len(batches),
        mesh_vertices=sum(len(batch["vertices"]) for batch in batches.values()),
        mesh_faces=sum(len(batch["faces"]) for batch in batches.values()),
        max_endpoint_center_error_m=max_endpoint_error,
    )
    return batches, stats


def install_full_track(collection, raw_rails, *, exclude_bays=(), rail_z=3.51, centerlines=None):
    """Place one mesh per bay into a Blender collection. Return geometry QA."""
    import bpy

    batches, stats = build_rail_batches(
        raw_rails, exclude_bays=exclude_bays, rail_z=rail_z, centerlines=centerlines,
    )
    if not batches:
        return stats

    materials = []
    for name, color, metallic, roughness in (
        ("AMHS rail | brushed aluminium", (.20, .24, .27, 1), .50, .37),
        ("AMHS rail | recessed running channel", (.048, .063, .072, 1), .42, .45),
    ):
        material = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        material.diffuse_color = color
        material.use_nodes = True
        shader = material.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Metallic"].default_value = metallic
        shader.inputs["Roughness"].default_value = roughness
        materials.append(material)

    for bay, batch in batches.items():
        name = f"AMHS tracks | {bay}"
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(batch["vertices"], [], batch["faces"])
        for material in materials:
            mesh.materials.append(material)
        for index in batch["dark_faces"]:
            mesh.polygons[index].material_index = 1
        mesh.update()

        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        obj["bay"] = bay
        obj["source_link_count"] = len(batch["links"])
        obj["source_links_json"] = json.dumps(batch["links"], ensure_ascii=False, separators=(",", ":"))
        obj["curve_geometry"] = "Workbook endpoints; visual bends inferred from adjacent links"
    return stats


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Verify SMAT2022 AMHS mesh geometry without Blender")
    parser.add_argument("source")
    parser.add_argument("--exclude-bay", action="append", default=[])
    args = parser.parse_args()
    with open(args.source, encoding="utf-8") as source_file:
        source = json.load(source_file)
    batches, stats = build_rail_batches(source["rails"], exclude_bays=args.exclude_bay)
    assert stats["rendered_links"] + stats["excluded_links"] + stats["skipped_degenerate_links"] == stats["input_links"]
    assert stats["max_endpoint_center_error_m"] < 1e-9, stats
    print(json.dumps(stats, indent=2))
