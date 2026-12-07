"""Materialize bay construction plans and save cutaway and interior view layers."""

from mathutils import Vector

import bpy

from bay_plan import Room, merge_ranges, overlap, plan_ceiling, split_span, swept_index


# Material values are scene-linear and have no effect on the planning reservations.
FINISH = {
    "Clean floor": ((.32, .38, .36), .05, .34),
    "Service floor": ((.115, .165, .16), .10, .44),
    "Aisle marking": ((.13, .46, .37), .03, .48),
    "Door markings": ((.63, .39, .09), .06, .47),
    "Flush wall panel": ((.59, .64, .60), .07, .38),
    "Wall framing": ((.37, .47, .43), .25, .40),
    "Wall header": ((.59, .64, .60), .06, .42),
    "Observation glass": ((.23, .37, .34), .05, .18),
    "Service plinth": ((.15, .19, .19), .31, .42),
    "Lithography cabinets": ((.33, .41, .38), .23, .42),
    "Metrology cabinets": ((.49, .58, .57), .22, .39),
    "Wet cabinets": ((.51, .59, .59), .45, .33),
    "Vacuum cabinets": ((.42, .49, .46), .31, .43),
    "Thermal cabinets": ((.45, .49, .48), .37, .42),
    "Implant cabinets": ((.48, .56, .54), .22, .45),
    "Cabinet louvres": ((.044, .071, .065), .10, .44),
    "Cabinet label": ((.70, .52, .12), .04, .44),
    "Service Controls": ((.20, .34, .37), .37, .40),
    "Service Water": ((.09, .43, .45), .19, .39),
    "Service Exhaust": ((.45, .42, .36), .53, .37),
    "Service Vacuum": ((.34, .40, .36), .52, .40),
    "Ceiling cassette": ((.66, .70, .65), .10, .41),
    "Ceiling grid": ((.43, .51, .47), .30, .37),
    "Light diffuser": ((.86, .91, .81), .02, .30),
    "FFU face": ((.31, .39, .36), .18, .37),
    "FFU grille": ((.62, .67, .61), .28, .36),
    "Rail hangers": ((.52, .59, .56), .35, .39),
    "Exterior shell": ((.34, .45, .41), .19, .43),
}


def group(parent, name):
    collection = bpy.data.collections.new(name)
    parent.children.link(collection)
    return collection


def tiled_floor(material):
    nodes, links = material.node_tree.nodes, material.node_tree.links
    pos = nodes.new("ShaderNodeNewGeometry")
    axes = nodes.new("ShaderNodeSeparateXYZ")
    links.new(pos.outputs["Position"], axes.inputs[0])
    seams = []
    for axis in ("X", "Y"):
        repeat = nodes.new("ShaderNodeMath")
        repeat.operation = "PINGPONG"
        repeat.inputs[1].default_value = .30
        links.new(axes.outputs[axis], repeat.inputs[0])
        threshold = nodes.new("ShaderNodeMath")
        threshold.operation = "LESS_THAN"
        threshold.inputs[1].default_value = .0017
        links.new(repeat.outputs[0], threshold.inputs[0])
        seams.append(threshold.outputs[0])
    union = nodes.new("ShaderNodeMath")
    union.operation = "MAXIMUM"
    for index, seam in enumerate(seams):
        links.new(seam, union.inputs[index])
    mix = nodes.new("ShaderNodeMixRGB")
    mix.inputs[1].default_value = material.diffuse_color
    mix.inputs[2].default_value = (.115, .15, .135, 1)
    links.new(union.outputs[0], mix.inputs[0])
    links.new(mix.outputs[0], nodes["Principled BSDF"].inputs["Base Color"])


def material_for(name):
    label = f"Modular fab | {name}"
    material = bpy.data.materials.get(label)
    if material:
        return material
    rgb, metal, rough = FINISH[name]
    material = bpy.data.materials.new(label)
    material.use_nodes = True
    material.diffuse_color = (*rgb, 1)
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = material.diffuse_color
    shader.inputs["Metallic"].default_value = metal
    shader.inputs["Roughness"].default_value = rough
    if name == "Light diffuser":
        shader.inputs["Emission Color"].default_value = (.84, .95, 1, 1)
        shader.inputs["Emission Strength"].default_value = .38
    if name == "Observation glass":
        shader.inputs["Transmission Weight"].default_value = .73
    if name == "Clean floor":
        tiled_floor(material)
    return material


def mesh_boxes(collection, name, boxes, bay, material=None):
    vertices = []
    faces = []
    template = (
        (0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
        (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
    )
    for x0, x1, y0, y1, z0, z1 in boxes:
        if min(x1 - x0, y1 - y0, z1 - z0) < 1e-6:
            continue
        offset = len(vertices)
        vertices.extend((x, y, z) for z in (z0, z1)
                        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        faces.extend(tuple(offset + index for index in face) for face in template)
    if not vertices:
        return
    title = f"{bay} | {name}"
    mesh = bpy.data.meshes.new(title)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material or material_for(name))
    mesh.update()
    obj = bpy.data.objects.new(title, mesh)
    collection.objects.link(obj)
    obj["bay"] = bay
    obj["part_category"] = name
    return obj


def add_camera(target, name, origin, subject, lens):
    data = bpy.data.cameras.new(name)
    data.lens = lens
    data.clip_start = .05
    data.clip_end = 450
    camera = bpy.data.objects.new(name, data)
    camera.location = origin
    camera.rotation_euler = (Vector(subject) - Vector(origin)).to_track_quat("-Z", "Y").to_euler()
    target.objects.link(camera)
    return camera


def add_bay_label(target, room):
    left, right, start, _ = room.bounds
    center = (left + right) / 2
    font = bpy.data.curves.new(f"Bay {room.bay} | entry marking", "FONT")
    font.body = f"{room.bay}   {room.profile.upper()}"
    font.align_x = "CENTER"
    font.size = min(.43, (right - left) / (len(font.body) + .5))
    font.materials.append(material_for("Aisle marking"))
    obj = bpy.data.objects.new(font.name, font)
    obj.location = room.point(center, start + .45, .023)
    if room.long_axis == 0:
        obj.rotation_euler.z = -1.5707963267948966
    target.objects.link(obj)


def fitting_render_groups(parent):
    return (
        group(parent, "Modular bays | floors, walls, glazing and services"),
        group(parent, "Modular bays | ceiling, filters and hangers"),
        group(parent, "Modular bays | practical lighting"),
        group(parent, "Bay cameras | aisle and maintenance"),
    )


def strip_finishes(room):
    left, right, start, end = room.bounds
    low, high = room.aisle
    room.place("finishes", "Clean floor", (left, right, start, end, .005, .010))
    for edge in (low, high):
        room.place("finishes", "Aisle marking", (edge - .013, edge + .013, start + .1, end - .1, .011, .015))
    for t in (start + 1.10, end - 1.12):
        room.place("finishes", "Door markings", (low, high, t, t + .026, .011, .015))


def install_room(room, walls, overhead, lighting, cameras):
    shell = group(walls, f"{room.bay} | {room.profile}")
    roof = group(overhead, f"{room.bay} | ceiling and AMHS supports")
    fixtures = group(lighting, f"{room.bay} | luminaire emitters")
    for parts, target in ((room.finishes, shell), (room.solids, shell), (room.overhead, roof)):
        for name, boxes in parts.items():
            # Service strip coordinates carry top and bottom in presentation order.
            boxes = [(*box[:4], min(box[4:]), max(box[4:])) for box in boxes]
            mesh_boxes(target, name, boxes, room.bay)
    for i, (position, span, color) in enumerate(room.luminaires, 1):
        name = f"{room.bay} | ceiling wash {i:02d}"
        light = bpy.data.lights.new(name, "AREA")
        light.shape = "RECTANGLE"
        light.size = 1.0
        light.size_y = min(7.5, span * .72)
        light.energy = 315 + span * 28
        light.color = color
        obj = bpy.data.objects.new(name, light)
        obj.location = position
        if room.long_axis == 0:
            obj.rotation_euler.z = 1.5707963267948966
        fixtures.objects.link(obj)

    add_bay_label(shell, room)
    _, _, start, end = room.bounds
    low, high = room.aisle
    cross = (low + high) / 2
    length = end - start
    front = start + min(3.5, length * .20)
    focus = min(end - .55, front + min(12, length * .46))
    inside = add_camera(cameras, f"Bay {room.bay} | process aisle",
                        room.point(cross + .15, front, 1.63), room.point(cross + .78, focus, 1.59), 24)
    service_cam = None
    candidates = [entry for entry in room.services if entry["modeled_strip_m"] >= .70]
    if candidates:
        service = max(candidates, key=lambda item: (item["cabinets"], item["modeled_strip_m"]))
        a, b, c, d, *_ = room.coordinates(service["bounds_m"])
        u = (a + b) / 2
        v = c + min(3.0, (d - c) / 4)
        bias = .28 if service["side"] == "low" else -.28
        service_cam = add_camera(cameras, f"Bay {room.bay} | service chase",
                                 room.point(u, v, 1.58), room.point(u + bias, min(d - .2, v + 8), 1.52), 21)
    return {"aisle": inside, "service": service_cam}


def install_cross_corridors(rooms, centerlines, walls, overhead, lighting, rail_z, bounds):
    nodes = {}
    for _, name, points in centerlines:
        if name not in rooms:
            nodes.setdefault(name, []).extend(points)
    ceiling = max(room.height for room in rooms.values()) + .16
    for name, points in sorted(nodes.items()):
        xs, ys = zip(*points)
        length_x, length_y = max(xs) - min(xs), max(ys) - min(ys)
        long_axis = int(length_y > length_x)
        along, across = (ys, xs) if long_axis else (xs, ys)
        if max(along) - min(along) < 8:
            continue
        width = max(2.75, max(across) - min(across))
        center = (min(across) + max(across)) / 2
        c0, c1 = center - width / 2, center + width / 2
        room = Room(name, long_axis, (c0, c1, min(along) - .35, max(along) + .35), (c0, c1), "Mixed", ceiling)
        plan_ceiling(room, (), rail_z)
        target = group(overhead, f"{name} | cross-aisle ceiling")
        for part, boxes in room.overhead.items():
            mesh_boxes(target, part, boxes, name)
        for i, (pos, _, _) in enumerate(room.luminaires[::2]):
            light = bpy.data.lights.new(f"{name} | cross-aisle fill {i + 1}", "AREA")
            light.energy = 470
            light.shape = "DISK"
            light.size = 4
            fixture = bpy.data.objects.new(light.name, light)
            fixture.location = pos
            lighting.objects.link(fixture)
    x0, x1, y0, y1 = bounds
    h = ceiling + .13
    # Perimeter wall bands are outside the observed equipment and track bounds.
    boxes = [
        (x0, x0 + .18, y0, y1, 0, h), (x1 - .18, x1, y0, y1, 0, h),
        (x0, x1, y0, y0 + .18, 0, h), (x0, x1, y1 - .18, y1, 0, h),
    ]
    mesh_boxes(walls, "Exterior shell", boxes, "Factory perimeter")


def install_bay_modules(scene, rooms, centerlines, rail_z, bounds):
    walls, ceiling, lighting, cameras = fitting_render_groups(scene.collection)
    views = {}
    service_floors = {}
    for room in rooms.values():
        for box in room.finishes.pop("Service floor", ()):
            cross0, cross1, long0, long1, z0, z1 = room.coordinates(box)
            key = room.long_axis, round(cross0, 6), round(cross1, 6), z0, z1
            service_floors.setdefault(key, (room, []))[1].append((long0, long1))
    shared = group(walls, "Shared maintenance routes | floor finish")
    for (_, cross0, cross1, z0, z1), (room, spans) in service_floors.items():
        boxes = [room.world_box(cross0, cross1, a, b, z0, z1) for a, b in merge_ranges(spans)]
        mesh_boxes(shared, "Service floor", boxes, room.bay)
    for bay, room in rooms.items():
        if room.native:
            views[bay] = {
                "aisle": bpy.data.objects.get("01 | B19 production aisle"),
                "service": bpy.data.objects.get("03 | East maintenance chase"),
            }
            continue
        strip_finishes(room)
        views[bay] = install_room(room, walls, ceiling, lighting, cameras)
    install_cross_corridors(rooms, centerlines, walls, ceiling, lighting, rail_z, bounds)
    return views, ceiling, lighting


def configure_view_layers(scene, ceiling, practical, overview_lighting):
    cutaway = scene.view_layers[0]
    cutaway.name = "Cutaway"
    interior = scene.view_layers.new("Interior")
    actual_roof = bpy.data.collections.get("Roof and lighting fixtures 4.25 m")
    actual_lighting = bpy.data.collections.get("Cleanroom practical lighting")
    for group in (ceiling, practical, actual_roof, actual_lighting):
        if group and group.name in cutaway.layer_collection.children:
            group.hide_render = group.hide_viewport = False
            cutaway.layer_collection.children[group.name].exclude = True
    interior.layer_collection.children[overview_lighting.name].exclude = True
    # A normal F12 render uses the displayed cutaway. Batch rendering selects
    # the named interior layer explicitly when an aisle camera is requested.
    interior.use = False
    return cutaway, interior


def box_difference(box, exclusion):
    """Partition a rectangular solid around one reserved volume."""
    inside = list(box)
    pieces = []
    for axis in (0, 2, 4):
        low, high = exclusion[axis:axis + 2]
        if low > inside[axis]:
            piece = inside.copy()
            piece[axis + 1] = inside[axis] = low
            pieces.append(piece)
        if high < inside[axis + 1]:
            piece = inside.copy()
            piece[axis] = inside[axis + 1] = high
            pieces.append(piece)
    return pieces


def world_bounds(obj):
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    return tuple(edge for i in range(3) for edge in (min(v[i] for v in corners), max(v[i] for v in corners)))


def adapt_native_b19(room, centerlines, rail_z):
    """Keep the pilot facade and cut its legacy static pieces around all through rails."""
    route = room.world_box(*room.aisle, *room.bounds[2:], .02, 2.20)
    reserve = swept_index(centerlines, rail_z)
    updates = []
    checked = []
    omitted_decoration = ("Production zone hanging sign", "Zone sign drop bracket", "WET / CLEAN", "IMPLANT / EPI")
    attachment = ("AMHS hanger stem", "Rail hanger lower channel")
    groups = [
        bpy.data.collections[name] for name in (
            "Bay building | presentation assumptions",
            "Roof and lighting fixtures 4.25 m",
            "Fixed finish and signs",
            "Maintenance chase | representative imager layout",
        )
    ]
    bpy.context.view_layer.update()
    for collection in groups:
        if collection.hide_render and not collection.name.startswith("Roof"):
            continue
        for obj in list(collection.all_objects):
            if obj.name.startswith(omitted_decoration):
                bpy.data.objects.remove(obj, do_unlink=True)
                continue
            if obj.type != "MESH" or obj.hide_render or obj.name.startswith(attachment):
                continue
            box = world_bounds(obj)
            conflicts = [solid for solid, _ in reserve.conflicts(box)]
            if overlap(box, route):
                conflicts.append(route)
            if not conflicts:
                checked.append((obj.name, box))
                continue
            old_name = obj.name
            existing = next(iter(obj.data.materials), None)
            target = obj.users_collection[0]
            fragments = [box]
            for exclusion in conflicts:
                expanded = tuple(bound + (-.03 if i % 2 == 0 else .03)
                                 for i, bound in enumerate(exclusion))
                fragments = [
                    part for candidate in fragments
                    for part in (box_difference(candidate, expanded)
                                 if overlap(candidate, expanded) else [candidate])
                    if all(part[i + 1] - part[i] >= .015 for i in (0, 2, 4))
                ]
            bpy.data.objects.remove(obj, do_unlink=True)
            if fragments:
                mesh_boxes(target, "Flush wall panel", fragments, old_name, material=existing)
                checked.extend((old_name, fragment) for fragment in fragments)
            updates.append({"piece": old_name, "remaining_fragments": len(fragments)})
    unresolved = [
        name for name, box in checked if reserve.intersects(box) or overlap(box, route)
    ]
    if unresolved:
        raise ValueError(f"B19 static volumes still enter clearance envelopes: {unresolved}")
    return {
        "verified_static_bounds": len(checked),
        "adjusted_static_parts": updates,
        "intentional_exclusions": ["rail support contact surfaces", "animated carrier handoff"],
    }


def install_service_canopies(rooms, overhead, lighting, rails, rail_z):
    """Close and light both sides of the originally open shared maintenance chases."""
    beams = group(overhead, "Shared maintenance routes | ceiling")
    fixtures = group(lighting, "Shared maintenance routes | utility lamps")
    covers = {}
    for room in rooms.values():
        for route in room.services:
            a, b, c, d, *_ = room.coordinates((*route["ceiling_bounds_m"], 0, 0))
            key = room.long_axis, round(a, 6), round(b, 6)
            covers.setdefault(key, (room, []))[1].append((c, d))

    z = max(rail_z + .60, max(room.height for room in rooms.values()) + .11)
    enclosure = []
    diffusers = []
    lowest = z
    for i, ((_, a, b), (room, spans)) in enumerate(covers.items(), 1):
        for low, high in merge_ranges(spans):
            for c, d in split_span(low, high, 2.35):
                if d - c <= .05:
                    continue
                enclosure.append(room.world_box(a, b, c, d, z, z + .074))
                if round((c - low) / 2.35) % 2:
                    continue
                mid, cross = (c + d) / 2, (a + b) / 2
                depth = min(1.0, d - c - .036) / 2
                diffuser = room.world_box(cross - .072, cross + .072, mid - depth, mid + depth, z - .05, z)
                diffusers.append(diffuser)
                lowest = min(lowest, diffuser[4])
                name = f"Maintenance strip {i:02d} | work light"
                lamp = bpy.data.lights.new(name, "AREA")
                lamp.shape = "RECTANGLE"
                lamp.size, lamp.size_y = .21, min(1.90, d - c)
                lamp.energy = 105
                lamp.color = (.89, .97, 1)
                obj = bpy.data.objects.new(lamp.name, lamp)
                obj.location = room.point(cross, mid, z - .10)
                if room.long_axis == 0:
                    obj.rotation_euler.z = 1.5707963267948966
                fixtures.objects.link(obj)
    reserve = swept_index(rails, rail_z)
    if any(reserve.intersects(box) for box in enclosure + diffusers):
        raise ValueError("The maintenance ceiling enters the swept AMHS clearance envelope")
    mesh_boxes(beams, "Ceiling cassette", enclosure, "Shared service")
    mesh_boxes(beams, "Light diffuser", diffusers, "Shared service")
    return {
        "shared_chase_sections": sum(len(merge_ranges(spans)) for _, spans in covers.values()),
        "practical_service_lights": len(diffusers),
        "minimum_service_ceiling_m": lowest if enclosure else None,
    }
