"""Plan batch replays over the same sampled centerlines used by the Blender rails."""

import math
from collections import defaultdict
from heapq import heappop, heappush

from fleet import schedule_fleet
from full_track import build_rail_batches
from scene_data import rail_geometry, read_json
from solver_layout import read_assignment

RAIL_Z = 3.51  # layout3d/render_scene.py
SPEED = 1.5
HANDOFF_S = 8


def gltf_point(x, y, z=0):
    return [x, z, -y]


class RailNetwork:
    def __init__(self, rails):
        centerlines = []
        build_rail_batches(rail_geometry(rails), rail_z=RAIL_Z, centerlines=centerlines)
        self.points = {name: points for name, _, points in centerlines}
        self.lengths = {}
        self.trees = {}
        self.links = {row['name']: (row['from_node'], row['to_node']) for row in rails if row['name'] in self.points}
        self.next_nodes = defaultdict(list)
        for name, points in self.points.items():
            lengths = [0.0]
            for a, b in zip(points, points[1:]):
                lengths.append(lengths[-1] + math.dist(a, b))
            self.lengths[name] = lengths
            start, end = self.links[name]
            self.next_nodes[start].append((end, name, lengths[-1]))

    def point(self, name, distance):
        points, lengths = self.points[name], self.lengths[name]
        for i, end in enumerate(lengths[1:]):
            if distance <= end and end > lengths[i]:
                u = (distance - lengths[i]) / (end - lengths[i])
                return tuple(a + (b - a) * u for a, b in zip(points[i], points[i + 1]))
        return points[-1]

    def port(self, row):
        name = row['rail_id']
        position = row['xy_m']
        candidates = []
        for i, (a, b) in enumerate(zip(self.points[name], self.points[name][1:])):
            delta = (b[0] - a[0], b[1] - a[1])
            length = math.hypot(*delta)
            if not length:
                continue
            u = max(0.0, min(1.0, sum((v - x) * d for v, x, d in zip(position, a, delta)) / length ** 2))
            point = (a[0] + delta[0] * u, a[1] + delta[1] * u)
            candidates.append((math.dist(point, position), self.lengths[name][i] + u * length))
        error, offset = min(candidates)
        if error > 0.15:
            raise ValueError(f"Port {row['name']} is {error:.3f} m off the Blender centerline")
        return name, offset

    def section(self, name, start, end):
        points = [self.point(name, start)]
        points.extend(point for point, along in zip(self.points[name], self.lengths[name]) if start < along < end)
        return points + [self.point(name, end)]

    def routes_from(self, source):
        if source in self.trees:
            return self.trees[source]
        distances = {source: 0.0}
        parents = {}
        queue = [(0.0, source)]
        while queue:
            distance, node = heappop(queue)
            if distance != distances[node]:
                continue
            for following, name, length in self.next_nodes[node]:
                candidate = distance + length
                if candidate < distances.get(following, math.inf):
                    distances[following], parents[following] = candidate, (node, name)
                    heappush(queue, (candidate, following))
        self.trees[source] = distances, parents
        return distances, parents

    def distance(self, source, target):
        start, a = source
        end, b = target
        if start == end and a <= b:
            return b - a
        distances, _ = self.routes_from(self.links[start][1])
        middle = distances.get(self.links[end][0], math.inf)
        return self.lengths[start][-1] - a + middle + b

    def spans(self, source, target):
        start, a = source
        end, b = target
        if start == end and a <= b:
            return [(start, a, b)]
        start_node, node = self.links[start][1], self.links[end][0]
        distances, parents = self.routes_from(start_node)
        if node not in distances:
            return None
        links = []
        while node != start_node:
            node, name = parents[node]
            links.append((name, 0.0, self.lengths[name][-1]))
        return [(start, a, self.lengths[start][-1]), *reversed(links), (end, 0.0, b)]

    def render_path(self, spans):
        points = []
        for name, start, end in spans:
            section = self.section(name, start, end)
            points.extend(section[1:] if points else section)
        return [gltf_point(x, y, RAIL_Z) for i, (x, y) in enumerate(points) if i == 0 or points[i - 1] != points[i]]

    def between(self, source, target):
        spans = self.spans(source, target)
        return (self.distance(source, target), self.render_path(spans)) if spans is not None else None


def assign_machines(network, candidates, ports, operations):
    first_group = operations[0][2]
    possible = {device: (0.0, [device]) for device in candidates[first_group.casefold()]}
    if not possible:
        raise ValueError(f'No equipment with a rail port for process {first_group}')
    for operation in operations[1:]:
        reachable = {}
        for target in candidates[operation[2].casefold()]:
            choices = []
            for source, (cost, chain) in possible.items():
                distance = network.distance(ports[source], ports[target])
                if math.isfinite(distance):
                    choices.append((cost + distance, chain))
            if choices:
                cost, chain = min(choices)
                reachable[target] = cost, chain + [target]
        if not reachable:
            raise ValueError(f'No directed port path to process {operation[2]}')
        possible = reachable
    _, chain = min(possible.values())
    return [dict(number=row[0], group=row[2], machine=device, seconds=float(row[3]) * 60)
            for row, device in zip(operations, chain, strict=True)]


def transport_replay(scene_path, layout, recipe, operations, *, batches=(), vehicles=(), dispatch_policy='nearest'):
    scene = read_json(scene_path)
    slots = scene['placements']
    fitted = read_assignment(layout, slots)
    network = RailNetwork(scene.get('rails', []))
    ports = {row['name']: row for row in scene.get('ports', [])}
    machines = []
    candidates = defaultdict(list)
    physical_ports = {}
    for slot in slots:
        machine = fitted[slot['slot_id']]
        port_id = slot.get('port_id')
        equipment = machine['equipment']
        x, y, z = slot['origin_m']
        machines.append(dict(id=equipment, group=machine['tool_group'], bay=slot['bay'], slot=slot['slot_id'],
                             position=gltf_point(x, y, z), port=port_id))
        if (operations or batches) and port_id in ports:
            physical_ports[equipment] = network.port(ports[port_id])
            candidates[machine['tool_group'].casefold()].append(equipment)

    data = dict(title=scene.get('title') or scene['factory'], factory=scene['factory'], machines=machines,
                bays=sorted({slot['bay'] for slot in slots}), rails=len(network.points), ports=len(ports),
                recipe=recipe, speed=SPEED, handoff=HANDOFF_S)
    if batches:
        plans = []
        for part, route, rows, count in batches:
            if count <= 0:
                continue
            steps = []
            for number, _, group, minutes, *_ in rows:
                devices = sorted(candidates[group.casefold()])
                if not devices:
                    raise ValueError(f'No equipment with a rail port for process {group}')
                steps.append(dict(number=number, group=group, machines=devices, seconds=float(minutes) * 60))
            plans.append((part, route, steps, count))
        data.update(schedule_fleet(network, physical_ports, plans, vehicles, SPEED, HANDOFF_S,
                                   dispatch_policy=dispatch_policy))
        data['operations'] = data['lots'][0]['operations']
        return data

    steps, moves = [], []
    now = 0.0
    if operations:
        plan = assign_machines(network, candidates, physical_ports, operations)
        for i, step in enumerate(plan):
            equipment = step['machine']
            end = now + step['seconds']
            steps.append(dict(number=step['number'], group=step['group'], machine=equipment, start=now, end=end))
            now = end
            if i + 1 < len(plan) and equipment != plan[i + 1]['machine']:
                target = plan[i + 1]['machine']
                distance, path = network.between(physical_ports[equipment], physical_ports[target])
                depart = now + HANDOFF_S
                arrive = depart + distance / SPEED
                moves.append(dict(operation=i, source=equipment, target=target, load=now, depart=depart,
                                  arrive=arrive, finish=arrive + HANDOFF_S, distance=distance, path=path))
                now = moves[-1]['finish']

    return dict(data, operations=steps, moves=moves, end=now)
