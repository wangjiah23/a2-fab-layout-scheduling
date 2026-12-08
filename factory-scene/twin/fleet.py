"""Schedule concurrent lots, empty runs and port-to-port moves on directed rails."""

from bisect import bisect_right, insort
from collections import defaultdict
from functools import lru_cache
from heapq import heapify, heappop, heappush, nsmallest
from math import atan2, inf


RELEASE_S = 120
CLEARANCE_S = .75
DISPATCH_POLICIES = ('nearest', 'joint')
VEHICLE_CANDIDATES = 4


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


def schedule_fleet(network, ports, plans, vehicles, speed, handoff, *, dispatch_policy='nearest'):
    if dispatch_policy not in DISPATCH_POLICIES:
        raise ValueError(f'Unknown dispatch policy: {dispatch_policy}')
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
    pending = [(lot['release'], i, -1) for i, lot in enumerate(lots)]
    heapify(pending)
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

    def machine_start(device, arrival, seconds):
        return first_available(arrival, [(('machine', device), 0.0, seconds)], reservations)

    def plan_trip(time, vehicle, source_port, target_port):
        available, position = cars[vehicle]
        empty, loaded, offsets = journey(position, source_port, target_port)
        load, depart, arrive, finish, intervals = offsets
        dispatch = first_available(max(time, available), intervals, reservations)
        timing = dict(dispatch=dispatch, load=dispatch + load, depart=dispatch + depart,
                      arrive=dispatch + arrive, finish=dispatch + finish, distance=(arrive - depart) * speed)
        return timing, empty, loaded, intervals

    def select_assignment(time, device, step):
        source_port = ports[device]
        seconds = step['seconds']
        pickups = ((max(time, available) + pickup_distance(position, source_port) / speed, vehicle)
                   for vehicle, (available, position) in cars.items())
        count = VEHICLE_CANDIDATES if dispatch_policy == 'joint' else 1
        nearby = nsmallest(count, pickups)
        choices = []
        for target in step['machines']:
            if target == device:
                choices.append((machine_start(target, time, seconds), 0.0, target, ''))
                continue
            distance = pickup_distance(source_port, ports[target])
            for pickup, vehicle in nearby:
                arrival = pickup + 2 * handoff + distance / speed
                if arrival < inf:
                    choices.append((machine_start(target, arrival, seconds), distance, target, vehicle))
        if not choices:
            raise ValueError(f'No reachable machine for {step["group"]} from {device}')
        if dispatch_policy == 'nearest':
            _, _, target, vehicle = min(choices)
            trip = plan_trip(time, vehicle, source_port, ports[target]) if vehicle else None
            return target, vehicle, trip

        best_score = (inf,)
        assignment = None
        # With no rail waits, the estimated machine start is a lower bound.
        for earliest, distance, target, vehicle in sorted(choices):
            if earliest > best_score[0] + 1e-6:
                break
            trip = plan_trip(time, vehicle, source_port, ports[target]) if vehicle else None
            arrival = trip[0]['finish'] if trip else time
            empty = pickup_distance(cars[vehicle][1], source_port) if vehicle else 0.0
            score = (machine_start(target, arrival, seconds), empty, distance, arrival, target, vehicle)
            if score < best_score:
                best_score = score
                assignment = target, vehicle, trip
        return assignment

    def book_step(lot_index, step_index, device, arrival):
        plan = demand[lot_index][2]
        step = plan[step_index]
        start = machine_start(device, arrival, step['seconds'])
        end = start + step['seconds']
        insort(reservations[('machine', device)], (start, end))
        lots[lot_index]['operations'].append(dict(number=step['number'], group=step['group'], machine=device,
                                                 arrival=arrival, start=start, end=end))
        if step_index + 1 < len(plan):
            heappush(pending, (end, lot_index, step_index))

    while pending:
        time, lot_index, previous_index = heappop(pending)
        lot = lots[lot_index]
        step_index = previous_index + 1
        step = demand[lot_index][2][step_index]
        seconds = step['seconds']
        if previous_index < 0:
            device = min(step['machines'], key=lambda name: (machine_start(name, time, seconds), name))
            book_step(lot_index, step_index, device, time)
            continue

        device = lot['operations'][-1]['machine']
        target, vehicle, trip = select_assignment(time, device, step)
        if target == device:
            book_step(lot_index, step_index, device, time)
            continue

        timing, empty, loaded, intervals = trip
        dispatch, delivered = timing['dispatch'], timing['finish']
        _, position = cars[vehicle]
        for resource, start, end in intervals:
            insort(reservations[resource], (dispatch + start, dispatch + end))
        cars[vehicle] = delivered, ports[target]
        moves.append(dict(lot=lot['id'], vehicle=vehicle, operation=previous_index, source=device, target=target,
                          request=time, **timing,
                          empty_path=encode_path(position, ports[device], empty),
                          path=encode_path(ports[device], ports[target], loaded)))
        book_step(lot_index, step_index, target, delivered)

    moves.sort(key=lambda move: (move['dispatch'], move['vehicle']))
    time, peak = preview_window(moves)
    return dict(fleet=[vehicle for vehicle, _, _ in vehicles], lots=lots, moves=moves,
                vehicle_starts=starts, paths=paths, path_points=points,
                end=max(lot['operations'][-1]['end'] for lot in lots), preview_time=time, peak_driving=peak,
                dispatch_policy=dispatch_policy)
