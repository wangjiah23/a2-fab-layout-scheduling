"""Plan modular bay fit-out against slot, walking, and overhead reservations."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from math import ceil, floor, hypot, sqrt


# Presentation geometry in metres. These are scene envelopes, not installed tolerances.
AISLE_WIDTH = 2.2
SERVICE_WIDTH = 1.10
WALL_HALF = .065
RAIL_RADIUS = .54
RAIL_ENVELOPE_BELOW = .70
RAIL_ENVELOPE_ABOVE = .19
EPSILON = .000001

# Profile height, filter interval, luminaire RGB, service equipment and cabinet finish.
PROFILES = {
    "Lithography": (4.28, 3, (1, .83, .54), "Controls", "Lithography cabinets"),
    "Metrology": (4.28, 4, (.91, .97, 1), "Controls", "Metrology cabinets"),
    "Wet / CMP": (4.26, 4, (.96, .99, 1), "Water", "Wet cabinets"),
    "Etch / vacuum": (4.34, 4, (.90, .97, 1), "Vacuum", "Vacuum cabinets"),
    "Deposition": (4.36, 4, (.94, .99, 1), "Vacuum", "Vacuum cabinets"),
    "Thermal": (4.57, 4, (1, .94, .85), "Exhaust", "Thermal cabinets"),
    "Implant": (4.40, 4, (.92, .98, 1), "Controls", "Implant cabinets"),
    "Mixed": (4.34, 4, (.95, .98, 1), "Controls", "Metrology cabinets"),
}
PROFILE_BY_ASSET = {
    "lithography_stepper": "Lithography", "litho_track": "Lithography",
    "defect_review_sem": "Metrology", "film_metrology_ellipsometer": "Metrology",
    "litho_metrology_optical": "Metrology",
    "wet_etch_bench": "Wet / CMP", "cmp_polisher": "Wet / CMP",
    "dry_etch_icp": "Etch / vacuum",
    "thin_film_pvd": "Deposition", "dielectric_pecvd": "Deposition",
    "ald_reactor": "Deposition", "epitaxy_reactor": "Deposition",
    "thermal_furnace": "Thermal", "thermal_rtp600": "Thermal",
    "ion_implanter": "Implant",
}
NATIVE_B19 = (272.31, 285.17, 4.20, 69.72)


def overlap(a, b):
    return all(min(a[i + 1], b[i + 1]) - max(a[i], b[i]) > EPSILON for i in (0, 2, 4))


def spacing(a, b):
    return sqrt(sum(max(0, a[i] - b[i + 1], b[i] - a[i + 1]) ** 2 for i in (0, 2, 4)))


class BoxIndex:
    """Grid keyed by world-space XY cells, with exact box tests within a cell."""

    def __init__(self, cell_size=4):
        self.cell_size = cell_size
        self.cells = defaultdict(list)
        self.entries = []

    def keys(self, box):
        *xy, _, _ = box
        xmin, xmax, ymin, ymax = (floor(point / self.cell_size) for point in xy)
        return ((x, y) for x in range(xmin, xmax + 1) for y in range(ymin, ymax + 1))

    def add(self, box, label=None):
        index = len(self.entries)
        self.entries.append((box, label))
        for key in self.keys(box):
            self.cells[key].append(index)

    def candidates(self, box):
        ids = {index for key in self.keys(box) for index in self.cells[key]}
        return (self.entries[index] for index in sorted(ids))

    def conflicts(self, box):
        return ((candidate, label) for candidate, label in self.candidates(box) if overlap(box, candidate))

    def intersects(self, box):
        return next(self.conflicts(box), None) is not None


def merge_ranges(ranges):
    merged = []
    for start, end in sorted(ranges):
        if not merged or start > merged[-1][1] + EPSILON:
            merged.append([start, end])
        else:
            merged[-1][1] = max(end, merged[-1][1])
    return merged


def subtract_ranges(start, end, exclusions):
    clipped = merge_ranges((max(start, a), min(end, b)) for a, b in exclusions if a < end and b > start)
    position = start
    for a, b in clipped:
        if a - position > EPSILON:
            yield position, a
        position = max(position, b)
    if end - position > EPSILON:
        yield position, end


def split_span(start, end, pitch):
    return zip(
        (start + pitch * i for i in range(ceil((end - start) / pitch))),
        (min(end, start + pitch * (i + 1)) for i in range(ceil((end - start) / pitch))),
    )


@dataclass
class Room:
    bay: str
    long_axis: int
    bounds: tuple
    aisle: tuple
    profile: str
    height: float
    native: bool = False
    solids: dict = field(default_factory=lambda: defaultdict(list))
    finishes: dict = field(default_factory=lambda: defaultdict(list))
    overhead: dict = field(default_factory=lambda: defaultdict(list))
    luminaires: list = field(default_factory=list)
    services: list = field(default_factory=list)
    wall_rail_gaps: int = 0

    def world_box(self, cross0, cross1, long0, long1, z0, z1):
        if self.long_axis == 1:
            return cross0, cross1, long0, long1, z0, z1
        return long0, long1, cross0, cross1, z0, z1

    def coordinates(self, world_box):
        if self.long_axis == 1:
            return world_box
        return (*world_box[2:4], *world_box[:2], *world_box[4:])

    def point(self, cross, longitudinal, height):
        box = self.world_box(cross, cross, longitudinal, longitudinal, height, height)
        return box[0], box[2], height

    def place(self, group, name, local_box):
        getattr(self, group)[name].append(self.world_box(*local_box))


def equipment_box(row, assets, *, slot=False):
    x, y, z = row["origin_m"]
    w, d = row["slot_extent_m" if slot else "visual_extent_m"]
    height = assets[row["asset_id"]]["dimensions_m"]["height"] * row.get("uniform_visual_scale", 1)
    return (x - w / 2, x + w / 2, y - d / 2, y + d / 2, z, z + height)


def plan_rooms(slots, fixed, native_bays, rail_z):
    groups = defaultdict(list)
    for row in slots:
        groups[row["bay"]].append(row)
    all_groups = {bay: rows.copy() for bay, rows in groups.items()}
    for row in fixed:
        if row["bay"] in all_groups:
            all_groups[row["bay"]].append(row)
    rooms = {}
    for bay, production in sorted(groups.items()):
        rows = all_groups[bay]
        centers = list(zip(*(row["origin_m"][:2] for row in production)))
        long_axis = max(range(2), key=lambda axis: max(centers[axis]) - min(centers[axis]))
        cross_axis = 1 - long_axis
        dims = ("slot_extent_m", "origin_m")

        def spans(axis):
            return [
                (row[dims[1]][axis] - row[dims[0]][axis] / 2,
                 row[dims[1]][axis] + row[dims[0]][axis] / 2)
                for row in rows
            ]

        long_spans, cross_spans = spans(long_axis), merge_ranges(spans(cross_axis))
        start, end = min(a for a, _ in long_spans) - .5, max(b for _, b in long_spans) + .5
        left, right = cross_spans[0][0] - .24, cross_spans[-1][1] + .24
        gap = max(((a[1], b[0]) for a, b in zip(cross_spans, cross_spans[1:])),
                  key=lambda interval: interval[1] - interval[0], default=None)
        if gap is None or gap[1] - gap[0] < 1.25:
            gap = (right + .10, right + AISLE_WIDTH + .20)
            right = gap[1] + .32
        middle = sum(gap) / 2
        width = min(AISLE_WIDTH, gap[1] - gap[0] - .10)
        profiles = Counter(PROFILE_BY_ASSET.get(row["asset_id"].removesuffix("_compact"), "Mixed") for row in production)
        profile, count = profiles.most_common(1)[0]
        if count * 2 <= len(production):
            profile = "Mixed"
        ceiling = max(PROFILES[profile][0], rail_z + RAIL_ENVELOPE_ABOVE + .30)
        native = bay in native_bays
        if native:
            left, right, start, end = NATIVE_B19
            ceiling = 4.25
        rooms[bay] = Room(bay, long_axis, (left, right, start, end),
                          (middle - width / 2, middle + width / 2), profile, ceiling, native)
    return rooms


def swept_index(centerlines, rail_z):
    index = BoxIndex()
    for name, bay, points in centerlines:
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            # Expanded segment bounds also cover the turning radius of the proxy.
            index.add((min(x1, x2) - RAIL_RADIUS, max(x1, x2) + RAIL_RADIUS,
                       min(y1, y2) - RAIL_RADIUS, max(y1, y2) + RAIL_RADIUS,
                       rail_z - RAIL_ENVELOPE_BELOW, rail_z + RAIL_ENVELOPE_ABOVE), (bay, name))
    return index


def plan_walls(room, protected, rails, rail_z):
    left, right, start, end = room.bounds
    aisle_low, aisle_high = room.aisle
    ceiling = room.height
    lower_rail = rail_z - RAIL_ENVELOPE_BELOW - .06
    upper_rail = rail_z + RAIL_ENVELOPE_ABOVE + .07
    if lower_rail <= 2.4:
        raise ValueError("Rail envelope is too low for the bay doorway preset")

    def wall(axis, line, begin, finish, doors):
        def box(a, b, z0, z1):
            if axis == "side":
                return room.world_box(line - WALL_HALF, line + WALL_HALF, a, b, z0, z1)
            return room.world_box(a, b, line - WALL_HALF, line + WALL_HALF, z0, z1)

        def ranges(index, z0, z1):
            values = (room.coordinates(value) for value, _ in index.conflicts(box(begin, finish, z0, z1)))
            n = 2 if axis == "side" else 0
            return [(value[n] - .035, value[n + 1] + .035) for value in values]

        reserved = ranges(protected, 0, ceiling) + doors
        crossings = merge_ranges(ranges(rails, lower_rail, upper_rail))
        room.wall_rail_gaps += len(crossings)
        for a, b in subtract_ranges(begin, finish, reserved):
            for c, d in split_span(a, b, 1.22):
                if d - c < .035:
                    continue
                panel = "Flush wall panel"
                if axis == "side" and (round((c - begin) / 1.22) % 8 == 4) and d - c > .86:
                    room.solids[panel].append(box(c + .018, d - .018, 0, 1.13))
                    room.solids["Observation glass"].append(box(c + .035, d - .035, 1.16, 2.10))
                    room.solids[panel].append(box(c + .018, d - .018, 2.12, lower_rail))
                else:
                    room.solids[panel].append(box(c + .012, d - .012, 0, lower_rail))
                room.solids["Wall framing"].append(box(c, min(c + .028, d), 0, lower_rail))
                room.solids["Wall framing"].append(box(c, d, lower_rail - .033, lower_rail))
            for c, d in subtract_ranges(a, b, crossings):
                room.solids["Flush wall panel"].append(box(c, d, lower_rail, upper_rail))
        for a, b in subtract_ranges(begin, finish, ranges(protected, upper_rail, ceiling)):
            room.solids["Wall header"].append(box(a, b, upper_rail, ceiling))

    # Full-height end openings follow the personnel strip. Local wall apertures
    # and the lower panel cut stay outside the swept AMHS box.
    for end_wall in (start, end):
        wall("end", end_wall, left, right, [(aisle_low - .18, aisle_high + .18)])
    for side_wall in (left, right):
        doors = [(t - .70, t + .70) for t in range(8, int(end - start - 4), 19)]
        wall("side", side_wall, start, end, [(start + a, start + b) for a, b in doors])


def service_edges(room, rooms, building):
    left, right, start, end = room.bounds
    cross0, cross1, *_ = room.coordinates((*building, 0, 0))
    for wall, sign, edge in ((left, -1, cross0), (right, 1, cross1)):
        nearest = edge
        for other in rooms.values():
            if other is room:
                continue
            a, b, low, high = other.bounds
            world = other.world_box(a, b, low, high, 0, 0)
            lo, hi, oa, ob, *_ = room.coordinates(world)
            if min(end, ob) - max(start, oa) < .5:
                continue
            if lo < wall < hi:
                nearest = wall
                continue
            if sign == -1 and hi <= wall:
                nearest = max(nearest, hi)
            if sign == 1 and lo >= wall:
                nearest = min(nearest, lo)
        yield wall, sign, nearest


def plan_services(room, rooms, building, hard, circulation):
    _, _, start, end = room.bounds
    _, _, _, service, finish = PROFILES[room.profile]
    for wall, sign, edge in service_edges(room, rooms, building):
        # Neighbouring bays share the reserved strip. Cabinet depths on either
        # side are limited by the strip, not by the neighbouring tool layout.
        distance = abs(edge - wall) - 2 * WALL_HALF
        if distance < .40:
            continue
        core = min(SERVICE_WIDTH, distance)
        midpoint = (wall + edge) / 2
        sa, sb = midpoint - core / 2, midpoint + core / 2
        strip = room.world_box(sa, sb, start + .24, end - .24, .01, 2.18)
        if hard.intersects(strip):
            continue
        circulation.add(strip, (room.bay, "Service route"))
        room.place("finishes", "Service floor", (sa, sb, start + .24, end - .24, .006, .012))
        distance_to_route = (distance - core) / 2
        depth = min(.49, distance_to_route - .07)
        cabinets = 0
        for t in range(6, int(end - start) - 3, 9):
            if depth < .24:
                break
            u0, u1 = sorted((wall + sign * (WALL_HALF + .052), wall + sign * (WALL_HALF + .052 + depth)))
            first, last = start + t - .60, start + t + .60
            height = 1.95 if service == "Exhaust" else 1.72
            box = room.world_box(u0, u1, first, last, .045, height)
            if hard.intersects(box) or circulation.intersects(box):
                continue
            cabinets += 1
            hard.add(box, (room.bay, "Maintenance cabinet"))
            room.solids[finish].append(box)
            room.place("solids", "Service plinth", (u0, u1, first, last, .01, .105))
            face = u1 if sign > 0 else u0
            for j in range(5):
                z = .27 + j * .075
                # The vent is recessed into the reserved cabinet envelope.
                a, b = sorted((face, face - sign * .025))
                room.place("solids", "Cabinet louvres", (a, b, first + .18, last - .15, z, z + .028))
            room.place("solids", "Cabinet label", (a, b, first + .15, first + .40, height - .34, height - .27))
        chase_low, chase_high = sorted((wall + sign * WALL_HALF, edge - sign * WALL_HALF))
        room.services.append({
            "ceiling_bounds_m": room.world_box(chase_low, chase_high, start, end, 0, 0)[:4],
            "side": "low" if sign < 0 else "high",
            "modeled_strip_m": core,
            "cabinets": cabinets,
            "bounds_m": strip,
        })
        pipe_cross = wall + sign * (WALL_HALF + min(.16, distance / 4))
        pipe_z = 2.46 if service in ("Water", "Controls") else 2.53
        for first, last in split_span(start + .34, end - .34, 5.6):
            for offset in (0, .13):
                bundle = (pipe_cross - .055, pipe_cross + .055, first, last,
                          pipe_z + offset, pipe_z + .075 + offset)
                pipe = room.world_box(*bundle)
                if not hard.intersects(pipe):
                    room.place("solids", f"Service {service}", bundle)


def plan_ceiling(room, centerlines, rail_z):
    left, right, start, end = room.bounds
    height = room.height
    _, frequency, tint, _, _ = PROFILES[room.profile]
    light_rows = set()
    first_light = min(3, max(0, floor((end - start) / 2.4)))
    light_column = 1 if right - left >= 2.4 else 0
    for i, (a, b) in enumerate(split_span(left, right, 1.2)):
        for j, (c, d) in enumerate(split_span(start, end, 1.2)):
            if min(b - a, d - c) < .08:
                continue
            style = "Ceiling cassette"
            if j % 5 == first_light and i % 4 == light_column:
                style = "Light diffuser"
                light_rows.add(j)
            elif (i + 2 * j) % frequency == 0:
                style = "FFU face"
            z = height - (.05 if style == "Light diffuser" else .035)
            room.place("overhead", style, (a + .018, b - .018, c + .018, d - .018, z, height + .045))
            if style == "FFU face":
                for n in range(7):
                    y = c + .10 + (d - c - .20) * n / 6
                    room.place("overhead", "FFU grille", (a + .10, b - .10, y, y + .014, z - .005, z))
        room.place("overhead", "Ceiling grid", (a - .012, a + .012, start, end, height - .024, height + .05))
    for c, _ in split_span(start, end, 1.2):
        room.place("overhead", "Ceiling grid", (left, right, c - .012, c + .012, height - .024, height + .05))
    for j in sorted(light_rows):
        room.luminaires.append((room.point((left + right) / 2, min(end - .25, start + 1.2 * (j + .5)), height - .10),
                                right - left, tint))

    for _, bay, points in centerlines:
        if bay != room.bay or len(points) != 2:
            continue
        ax, ay = points[0]
        bx, by = points[1]
        length = hypot(bx - ax, by - ay)
        if length < 2:
            continue
        for step in range(max(1, round(length / 5.4))):
            weight = (step + .5) / max(1, round(length / 5.4))
            x, y = ax + (bx - ax) * weight, ay + (by - ay) * weight
            u, v = (x, y) if room.long_axis == 1 else (y, x)
            if left + .3 < u < right - .3 and start + .3 < v < end - .3:
                # Hanger contact with the top of the rail is intentional.
                room.place("overhead", "Rail hangers", (u - .025, u + .025, v - .025, v + .025,
                                                        rail_z + .113, height - .026))


def audit_room(room, visual, slot_bounds, rails, paths, rail_top, rail_bottom):
    left, right, start, end = room.bounds
    low, high = room.aisle
    inner_route = room.world_box(low, high, start, end, .02, 2.20)
    within_room = room.world_box(left, right, start, end, 0, room.height)
    joints = {"Rail hangers"}
    volumes = [(name, box) for group in (room.solids, room.overhead)
               for name, boxes in group.items() if name not in joints for box in boxes]
    issues = set()
    margin = room.height - rail_top
    for name, box in volumes:
        if rails.intersects(box):
            issues.add(f"{name} intersects swept rail envelope")
        if visual.intersects(box):
            issues.add(f"{name} intersects modeled equipment")
        if paths.intersects(box):
            issues.add(f"{name} enters a protected walking strip")
        if name in ("FFU grille", "Ceiling grid", "Light diffuser"):
            margin = min(margin, box[4] - rail_top)
    intrusions = [label for _, label in slot_bounds.conflicts(inner_route)]
    if intrusions:
        issues.add("A source footprint enters the proposed central aisle")
    if not room.native and high - low < 1.2:
        issues.add("Modeled central aisle below the scene target")
    rail_cabinets = []
    for box, label in visual.candidates(within_room):
        if not overlap(box, within_room):
            continue
        test_box = (*box[:4], rail_bottom + .001, rail_top - .001)
        if rails.intersects(test_box):
            rail_cabinets.append((rail_bottom - box[5], label))
    equipment_margin = min(rail_cabinets, default=(None, None))
    if equipment_margin[0] is not None and equipment_margin[0] < -EPSILON:
        issues.add("Modeled equipment enters the AMHS travel envelope")
    return {
        "construction": "retained B19 close-up" if room.native else "generated",
        "profile": room.profile,
        "bounds_m": within_room,
        "aisle_axis": "Y" if room.long_axis == 1 else "X",
        "aisle_width_m": high - low,
        "checked_aisle_clear_height_m": 2.20,
        "aisle_footprint_intrusions": intrusions,
        "service_sides": room.services,
        "ceiling_underside_m": room.height - .05,
        "modeled_ceiling_to_swept_rail_m": margin,
        "minimum_swept_rail_to_equipment_m": equipment_margin[0],
        "limiting_equipment": equipment_margin[1],
        "equipment_projected_under_swept_track": len(rail_cabinets),
        "rail_wall_apertures": room.wall_rail_gaps,
        "solid_parts": len(volumes),
        "practical_lights": len(room.luminaires),
        "issues": sorted(issues),
    }


def build_bay_plan(slots, fixed, placed, assets, centerlines, bounds, rail_z, *, native_bays=()):
    rooms = plan_rooms(slots, fixed, native_bays, rail_z)
    rails = swept_index(centerlines, rail_z)
    visual = BoxIndex()
    footprints = BoxIndex()
    hard = BoxIndex()
    circulation = BoxIndex()
    for row in placed:
        installed = equipment_box(row, assets)
        source = equipment_box(row, assets, slot=True)
        visual.add(installed, row["equipment"])
        footprints.add(source, row["equipment"])
        hard.add(source, row["equipment"])
    for room in rooms.values():
        _, _, start, end = room.bounds
        circulation.add(room.world_box(*room.aisle, start, end, .02, 2.20), (room.bay, "Main aisle"))
    if "B19" in native_bays:
        # Reserve the sampled extents of the retained refurbishment and its utilities.
        hard.add((271.26, 272.375, 4.20, 69.72, 0, 4.25), ("B19", "Native west fixtures"))
        hard.add((285.105, 286.22, 4.20, 69.72, 0, 4.25), ("B19", "Native east fixtures"))

    for room in rooms.values():
        if room.native:
            continue
        plan_services(room, rooms, bounds, hard, circulation)
    for room in rooms.values():
        if room.native:
            continue
        protected = BoxIndex()
        for index in (footprints, circulation):
            for box, label in index.candidates(room.world_box(-1 + room.bounds[0], 1 + room.bounds[1],
                                                              -1 + room.bounds[2], 1 + room.bounds[3], 0, 6)):
                # Upper headers may bridge a walking strip above its clear height.
                protected.add(box, label)
        plan_walls(room, protected, rails, rail_z)
        plan_ceiling(room, centerlines, rail_z)
    report = {
        bay: audit_room(room, visual, footprints, rails, circulation,
                        rail_z + RAIL_ENVELOPE_ABOVE, rail_z - RAIL_ENVELOPE_BELOW)
        for bay, room in rooms.items()
    }
    return rooms, report
