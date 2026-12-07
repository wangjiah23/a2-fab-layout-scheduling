"""Cutaway presentation geometry for fab coordinates in meters.

The ground envelope is inferred from the selected equipment and AMHS centerlines.
Floor finish, markings, lighting and edge profiles are visualization context.
There are no inferred partitions, process equipment or aisle clearance claims.
"""

from collections import defaultdict

import bpy
from mathutils import Vector


PALETTE = {
    "Plinth": ((.037, .061, .068), .15, .58),
    "Edge trim": ((.134, .207, .229), .23, .51),
    "Cleanroom slab": ((.146, .200, .203), .03, .55),
    "Bay epoxy": ((.205, .268, .265), .04, .48),
    "AMHS corridor finish": ((.102, .165, .179), .03, .54),
    "Bay border paint": ((.410, .508, .480), .02, .58),
    "Corridor paint": ((.666, .517, .273), .04, .62),
    "Bay lettering": ((.061, .152, .159), .02, .56),
}

# Known floor panels in the standalone B19 reconstruction, in native scene coordinates.
B19_PATCHES = ((268.56, 289.00, 4.20, 69.72), (272.31, 285.17, 69.71, 72.83))
INTERBAYS = ("InterBay1", "InterBay2", "InterBay3")


def _material(name):
    title = f"Fab architecture | {name}"
    material = bpy.data.materials.get(title)
    if material is None:
        rgb, metal, roughness = PALETTE[name]
        material = bpy.data.materials.new(title)
        material.use_nodes = True
        material.diffuse_color = (*rgb, 1)
        shader = material.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = material.diffuse_color
        shader.inputs["Metallic"].default_value = metal
        shader.inputs["Roughness"].default_value = roughness
    return material


def _bounds(rectangles):
    return (
        min(rect[0] for rect in rectangles), max(rect[1] for rect in rectangles),
        min(rect[2] for rect in rectangles), max(rect[3] for rect in rectangles),
    )


def _subtract(rect, cut):
    """Split a flat rectangle into pieces outside the cut."""
    x0, x1, y0, y1 = rect
    left, right = max(x0, cut[0]), min(x1, cut[1])
    bottom, top = max(y0, cut[2]), min(y1, cut[3])
    if left >= right or bottom >= top:
        return [rect]
    return [
        (x0, left, y0, y1), (right, x1, y0, y1),
        (left, right, y0, bottom), (left, right, top, y1),
    ]


def _surface(collection, name, pieces, *, cuts=()):
    """Install world-space rectangles in one mesh, with closed sides for deep pieces."""
    vertices, faces = [], []
    for rect, top, thickness in pieces:
        clipped = [rect]
        for cut in cuts:
            clipped = [piece for candidate in clipped for piece in _subtract(candidate, cut)]
        for x0, x1, y0, y1 in clipped:
            if x1 - x0 < 1e-6 or y1 - y0 < 1e-6:
                continue
            first = len(vertices)
            ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            vertices.extend((x, y, top) for x, y in ring)
            faces.append(tuple(range(first, first + 4)))
            if thickness:
                vertices.extend((x, y, top - thickness) for x, y in ring)
                faces.append((first + 7, first + 6, first + 5, first + 4))
                for i in range(4):
                    a, b = first + i, first + (i + 1) % 4
                    faces.append((b, a, a + 4, b + 4))
    if not vertices:
        return
    title = f"Fab architecture | {name}"
    mesh = bpy.data.meshes.new(title)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(_material(name))
    obj = bpy.data.objects.new(title, mesh)
    collection.objects.link(obj)


def _outline(rect, width):
    a, b, c, d = rect
    return (
        (a, b, c, c + width), (a, b, d - width, d),
        (a, a + width, c + width, d - width), (b - width, b, c + width, d - width),
    )


def _marked_bays(placements):
    bays = defaultdict(list)
    for row in placements:
        x, y = row["origin_m"][:2]
        w, h = row.get("slot_extent_m") or row.get("visual_extent_m") or (1, 1)
        bays[str(row.get("bay") or "")].append((x - w / 2, x + w / 2, y - h / 2, y + h / 2))
    return {bay: _bounds(rows) for bay, rows in bays.items()}


def _rail_bounds(raw_rails):
    rails = defaultdict(list)
    for row in raw_rails:
        x0, x1 = sorted((row["x0"] / 1000, row["x1"] / 1000))
        y0, y1 = sorted((row["y0"] / 1000, row["y1"] / 1000))
        rails[row.get("BAY_NAME")].append((x0, x1, y0, y1))
    return {bay: _bounds(rows) for bay, rows in rails.items()}


def _lettering(collection, name, x, y, size):
    title = f"Fab bay label | {name}"
    font = bpy.data.curves.new(title, "FONT")
    font.body = name
    font.align_x = "CENTER"
    font.align_y = "CENTER"
    font.size = size
    font.materials.append(_material("Bay lettering"))
    obj = bpy.data.objects.new(title, font)
    obj.location = (x, y, .004)
    collection.objects.link(obj)


def _overview_lighting(collection, x, y, span):
    sun = bpy.data.lights.new("Fab overview | daylight key", "SUN")
    sun.energy = 1.65
    sun.angle = .18
    sun.color = (1, .951, .872)
    sun_object = bpy.data.objects.new(sun.name, sun)
    sun_object.rotation_euler = Vector((.42, .54, -1)).to_track_quat("-Z", "Y").to_euler()
    collection.objects.link(sun_object)

    fill = bpy.data.lights.new("Fab overview | overhead fill", "AREA")
    fill.shape = "DISK"
    fill.size = span * .72
    fill.color = (.85, .91, 1.)
    fill.energy = span * span * 5.5
    fill_object = bpy.data.objects.new(fill.name, fill)
    fill_object.location = (x - span * .14, y + span * .3, span * .32 + 2.4)
    fill_object.rotation_euler = (Vector((x, y, 0)) - fill_object.location).to_track_quat("-Z", "Y").to_euler()
    collection.objects.link(fill_object)


def install_architecture(
    scene, architecture, lights, placements, raw_rails=(), *, detailed_bay=None, extra_floor_bounds=(),
):
    """Build open-top architecture from placements and optional SMAT2022 raw AMHS links.

    Placements use names in ``bay``, meters in ``origin_m``, and world-aligned
    footprint dimensions in ``slot_extent_m``. Raw AMHS links are source HTML
    rows with x0/y0/x1/y1 in mm. Use ``detailed_bay='B19'`` only when installing
    the native B19 detailed floor panels. Set ``lights=None`` to keep scene lighting.
    """
    bays = _marked_bays(placements)
    rails = _rail_bounds(raw_rails)
    evidence = [*bays.values(), *rails.values(), *extra_floor_bounds]
    if not evidence:
        raise ValueError("At least one placement or AMHS link is required for a fab scene")
    x0, x1, y0, y1 = _bounds(evidence)
    span = max(1, x1 - x0, y1 - y0)
    margin = min(4.5, max(1.7, span * .013))
    outline = (x0 - margin, x1 + margin, y0 - margin, y1 + margin)
    a, b, c, d = outline
    center = ((a + b) / 2, (c + d) / 2)
    cuts = B19_PATCHES if detailed_bay == "B19" and "B19" in bays else ()

    _surface(architecture, "Plinth", [(outline, -.20, .46)])
    _surface(architecture, "Cleanroom slab", [(outline, 0, .20)], cuts=cuts)
    rim_width = min(.36, margin * .18)
    _surface(architecture, "Edge trim", [(rect, .15, .36) for rect in _outline(outline, rim_width)])

    corridors, stripes = [], []
    for name in INTERBAYS:
        if name not in rails:
            continue
        _, _, low, high = rails[name]
        if high - low < 1:
            continue
        rect = (a + rim_width, b - rim_width, low, high)
        corridors.append((rect, .001, 0))
        for start in (low + .11, high - .19):
            stripes.append(((rect[0], rect[1], start, start + .08), .003, 0))
    _surface(architecture, "AMHS corridor finish", corridors, cuts=cuts)
    _surface(architecture, "Corridor paint", stripes, cuts=cuts)

    bay_zones, bay_paint = [], []
    for bay, (left, right, low, high) in sorted(bays.items()):
        if not bay or bay in INTERBAYS:
            continue
        zone = (left - .20, right + .20, low - .35, high + .35)
        bay_zones.append((zone, .002, 0))
        bay_paint.extend((rect, .003, 0) for rect in _outline(zone, .065))
        if bay != detailed_bay:
            size = min(1.57, max(.34, (right - left) / (max(2, len(bay)) + 1)))
            x = (left + right) / 2
            y = low - .8 - size / 2 if "InterBay2" in rails and low > rails["InterBay2"][3] else high + .8 + size / 2
            if not any(left <= x <= right and low <= y <= high for left, right, low, high in bays.values()):
                _lettering(architecture, bay, x, y, size)
    _surface(architecture, "Bay epoxy", bay_zones, cuts=cuts)
    _surface(architecture, "Bay border paint", bay_paint, cuts=cuts)
    if lights is not None:
        _overview_lighting(lights, *center, span)
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    return {
        "bounds_m": outline,
        "content_bounds_m": (x0, x1, y0, y1),
        "center_m": center,
        "bay_count": len([bay for bay in bays if bay and bay not in INTERBAYS]),
        "corridor_count": len(corridors),
        "detailed_bay": detailed_bay if cuts else None,
    }


def install_overview_camera(scene, bounds, *, resolution=None, name="Fab overview", top=False):
    """Fit the open-top fab to the requested aspect ratio including rail height."""
    a, b, c, d = bounds
    span = max(1, b - a, d - c)
    target = Vector(((a + b) / 2, (c + d) / 2, 1.8))
    width, height = resolution or (scene.render.resolution_x, scene.render.resolution_y)
    width *= scene.render.pixel_aspect_x
    height *= scene.render.pixel_aspect_y
    dx, dy, dz = (0, -1e-4, 1) if top else (.16, -.77, 1.10)
    if (b - a > d - c) != (width >= height):
        dx, dy = -dy, dx
    direction = Vector((dx, dy, dz)).normalized()
    rotation = (-direction).to_track_quat("-Z", "Y")
    right = rotation @ Vector((1, 0, 0))
    up = rotation @ Vector((0, 1, 0))
    corners = [Vector((x, y, z)) - target for x in (a, b) for y in (c, d) for z in (-.66, 5)]
    horizontal = 2 * max(abs(point.dot(right)) for point in corners)
    vertical = 2 * max(abs(point.dot(up)) for point in corners)
    camera = bpy.data.cameras.new(name)
    camera.type = "ORTHO"
    camera.ortho_scale = 1.09 * max(horizontal, vertical * width / height) if width >= height else 1.09 * max(vertical, horizontal * height / width)
    camera.clip_end = span * 5 + 30
    view = bpy.data.objects.new(name, camera)
    view.location = target + direction * (span * 1.9 + 10)
    view.rotation_euler = rotation.to_euler()
    scene.collection.objects.link(view)
    return view
