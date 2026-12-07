"""Single-lot replay over the same sampled centerlines used by the Blender rails."""

import math
from collections import defaultdict
from functools import cache
from heapq import heappop, heappush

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

    @cache
    def nodes_between(self, source, target):
        distances = {source: 0.0}
        parents = {}
        queue = [(0.0, source)]
        while queue:
            distance, node = heappop(queue)
            if distance != distances[node]:
                continue
            if node == target:
                links = []
                while node != source:
                    node, name = parents[node]
                    links.append(name)
                return distance, links[::-1]
            for following, name, length in self.next_nodes[node]:
                candidate = distance + length
                if candidate < distances.get(following, math.inf):
                    distances[following], parents[following] = candidate, (node, name)
                    heappush(queue, (candidate, following))
        return None

    @cache
    def between(self, source, target):
        start, a = source
        end, b = target
        if start == end and a <= b:
            distance, points = b - a, self.section(start, a, b)
        else:
            match = self.nodes_between(self.links[start][1], self.links[end][0])
            if match is None:
                return None
            middle, links = match
            finish = self.lengths[start][-1]
            distance = finish - a + middle + b
            points = self.section(start, a, finish)
            for link in links:
                points.extend(self.points[link][1:])
            points.extend(self.section(end, 0.0, b)[1:])
        return distance, [gltf_point(x, y, RAIL_Z) for i, (x, y) in enumerate(points) if i == 0 or points[i - 1] != points[i]]


def transport_replay(scene_path, layout, recipe, operations):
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
        if operations and port_id in ports:
            physical_ports[equipment] = network.port(ports[port_id])
            candidates[machine['tool_group'].casefold()].append(equipment)

    steps, moves = [], []
    now = 0.0
    if operations:
        possible = {device: (0.0, [device], []) for device in sorted(candidates[operations[0][2].casefold()])}
        for operation in operations[1:]:
            reachable = {}
            for target in sorted(candidates[operation[2].casefold()]):
                choices = []
                for source, (cost, chain, transfers) in possible.items():
                    leg = network.between(physical_ports[source], physical_ports[target])
                    if leg is not None:
                        choices.append((cost + leg[0], chain + [target], transfers + [leg]))
                if choices:
                    reachable[target] = min(choices, key=lambda item: (item[0], item[1]))
            if not reachable:
                raise ValueError(f'No directed port path to process {operation[2]}')
            possible = reachable
        _, chain, transfers = min(possible.values(), key=lambda item: (item[0], item[1]))
        for i, (row, equipment) in enumerate(zip(operations, chain, strict=True)):
            end = now + float(row[3]) * 60
            steps.append(dict(number=row[0], group=row[2], machine=equipment, start=now, end=end))
            now = end
            if i < len(transfers):
                distance, path = transfers[i]
                depart = now + HANDOFF_S
                arrive = depart + distance / SPEED
                moves.append(dict(source=equipment, target=chain[i + 1], load=now, depart=depart,
                                  arrive=arrive, finish=arrive + HANDOFF_S, distance=distance, path=path))
                now = moves[-1]['finish']

    return dict(title=scene.get('title') or scene['factory'], factory=scene['factory'], machines=machines,
                bays=sorted({slot['bay'] for slot in slots}), rails=len(network.points), ports=len(ports),
                recipe=recipe, operations=steps, moves=moves, end=now, speed=SPEED, handoff=HANDOFF_S)
