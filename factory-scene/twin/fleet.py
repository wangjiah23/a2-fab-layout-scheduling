"""Schedule concurrent lots, empty runs and port-to-port moves on directed rails."""

from bisect import bisect_right, insort
from collections import defaultdict
from functools import lru_cache
from heapq import heapify, heappop, heappush
from math import atan2, inf


RELEASE_S = 120
CLEARANCE_S = .75


def trip_profile(network, empty, loaded, speed, handoff):
    occupied = defaultdict(list)

    def reserve(resource, start, end):
        end += CLEARANCE_S
        intervals = occupied[resource]
        if intervals and intervals[-1][1] >= start:
            intervals[-1] = intervals[-1][0], max(end, intervals[-1][1])
        else:
            intervals.append((start, end))

    def drive(spans, time):
        for link, start, end in spans:
            finish = time + (end - start) / speed
            if end > start:
                reserve(('rail', link), time, finish)
            if start == 0:
                reserve(('node', network.links[link][0]), time, time)
            if end == network.lengths[link][-1]:
                reserve(('node', network.links[link][1]), finish, finish)
            time = finish
        return time

    load = drive(empty, 0.0)
    depart = load + handoff
    reserve(('rail', loaded[0][0]), load, depart)
    arrive = drive(loaded, depart)
    finish = arrive + handoff
    reserve(('rail', loaded[-1][0]), arrive, finish)
    intervals = [(resource, start, end) for resource, periods in occupied.items() for start, end in periods]
    return load, depart, arrive, finish, intervals


def first_available(release, intervals, reservations):
    while True:
        delayed = release
        for resource, start, end in intervals:
            periods = reservations.get(resource)
            if not periods:
                continue
            entry = release + start
            i = bisect_right(periods, (entry, inf))
            if i and periods[i - 1][1] > entry:
                delayed = max(delayed, periods[i - 1][1] - start)
            if i < len(periods) and periods[i][0] < release + end:
                delayed = max(delayed, periods[i][1] - start)
        if delayed <= release:
            return release
        release = delayed + 1e-6


def preview_window(moves):
    changes = defaultdict(int)
    for move in moves:
        for start, end in ((move['dispatch'], move['load']), (move['depart'], move['arrive'])):
            if end > start:
                changes[start] += 1
                changes[end] -= 1
    times = sorted(changes)
    count = 0
    best = (0, 0.0, 0.0)
    for start, end in zip(times, times[1:]):
        count += changes[start]
        best = max(best, (count, end - start, -start))
    peak, seconds, negative_start = best
    return -negative_start + min(seconds * .1, 1.0), peak


def schedule_fleet(network, ports, plans, vehicles, speed, handoff):
    if not vehicles or len({vehicle for vehicle, _, _ in vehicles}) != len(vehicles):
        raise ValueError('Fleet playback requires unique vehicle IDs')
    cars = {}
    starts = {}
    for vehicle, link, offset in vehicles:
        if link not in network.links or not 0 <= offset <= network.lengths[link][-1]:
            raise ValueError(f'{vehicle}: initial position is outside {link}')
        cars[vehicle] = (0.0, (link, offset))
        before = network.point(link, max(0, offset - .05))
        after = network.point(link, offset + .05)
        starts[vehicle] = dict(rail=link, offset=offset, position=network.render_path([(link, offset, offset)])[0],
                               heading=atan2(after[1] - before[1], after[0] - before[0]))
    demand = [(part, recipe, plan) for i in range(max(count for _, _, _, count in plans))
              for part, recipe, plan, count in plans if i < count]
    lots = [dict(id=f'LOT-{i + 1:02}', part=part, recipe=recipe, release=i * RELEASE_S, operations=[])
            for i, (part, recipe, _) in enumerate(demand)]
    pending = [(lot['release'], i, 0, False) for i, lot in enumerate(lots)]
    heapify(pending)
    machines = defaultdict(float)
    reservations = defaultdict(list)
    moves = []
    paths, points = [], []
    point_indices, path_indices = {}, {}

    @lru_cache(maxsize=262144)
    def pickup_distance(at, source):
        return network.distance(at, source)

    @lru_cache(maxsize=4096)
    def journey(at, source, target):
        empty = network.spans(at, source)
        loaded = network.spans(source, target)
        if empty is None or loaded is None:
            return None
        offsets = trip_profile(network, empty, loaded, speed, handoff)
        return empty, loaded, offsets

    def encode_path(source, target, spans):
        key = source, target
        if key in path_indices:
            return path_indices[key]
        indices = []
        for position in network.render_path(spans):
            key_point = tuple(position)
            index = point_indices.setdefault(key_point, len(points))
            if index == len(points):
                points.append(position)
            indices.append(index)
        index = path_indices[key] = len(paths)
        paths.append(indices)
        return index

    while pending:
        time, lot_index, step_index, request = heappop(pending)
        lot = lots[lot_index]
        plan = demand[lot_index][2]
        step = plan[step_index]
        device = step['machine']
        if not request:
            start = max(time, machines[device])
            end = start + step['seconds']
            machines[device] = end
            lot['operations'].append(dict(number=step['number'], group=step['group'], machine=device,
                                          arrival=time, start=start, end=end))
            if step_index + 1 < len(plan):
                heappush(pending, (end, lot_index, step_index, True))
            continue

        target = plan[step_index + 1]['machine']
        if target == device:
            heappush(pending, (time, lot_index, step_index + 1, False))
            continue
        source_port, target_port = ports[device], ports[target]
        pickup, vehicle = min((max(time, available) + pickup_distance(position, source_port) / speed, vehicle)
                              for vehicle, (available, position) in cars.items())
        if pickup == inf:
            raise ValueError(f'No OHT can serve {device} → {target}')
        available, position = cars[vehicle]
        empty, loaded, offsets = journey(position, source_port, target_port)
        load, depart, arrive, finish, intervals = offsets
        dispatch = first_available(max(time, available), intervals, reservations)
        delivered = dispatch + finish
        for resource, start, end in intervals:
            insort(reservations[resource], (dispatch + start, dispatch + end))
        cars[vehicle] = delivered, target_port
        moves.append(dict(lot=lot['id'], vehicle=vehicle, operation=step_index, source=device, target=target,
                          request=time, dispatch=dispatch, load=dispatch + load, depart=dispatch + depart,
                          arrive=dispatch + arrive, finish=delivered, distance=(arrive - depart) * speed,
                          empty_path=encode_path(position, source_port, empty),
                          path=encode_path(source_port, target_port, loaded)))
        heappush(pending, (delivered, lot_index, step_index + 1, False))

    moves.sort(key=lambda move: (move['dispatch'], move['vehicle']))
    time, peak = preview_window(moves)
    return dict(fleet=[vehicle for vehicle, _, _ in vehicles], lots=lots, moves=moves,
                vehicle_starts=starts, paths=paths, path_points=points,
                end=max(lot['operations'][-1]['end'] for lot in lots), preview_time=time, peak_driving=peak)
