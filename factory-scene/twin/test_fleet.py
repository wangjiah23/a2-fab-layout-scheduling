"""Run with python factory-scene/twin/test_fleet.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'layout3d'))

from fleet import RELEASE_S, schedule_fleet
from transport import RailNetwork


def test_parallel_trips_and_shared_rail():
    network = RailNetwork([
        dict(name=name, bay=name, from_node=f'{name}1', to_node=f'{name}2', curve=False,
             start_m=[0, y], end_m=[20, y])
        for name, y in [('A', 0), ('B', 10)]
    ])
    ports = {'A1': ('A', 2), 'A2': ('A', 15), 'A3': ('A', 3), 'A4': ('A', 16),
             'B1': ('B', 2), 'B2': ('B', 15)}
    plans = [
        (source, 'r', [dict(number=1, group=source, machine=source, seconds=seconds),
                       dict(number=2, group=target, machine=target, seconds=1)], 1)
        for source, target, seconds in [('A1', 'A2', 2 * RELEASE_S + 1),
                                        ('B1', 'B2', RELEASE_S + 1), ('A3', 'A4', 1)]
    ]
    data = schedule_fleet(network, ports, plans, [('A-1', 'A', 0), ('A-2', 'A', 1), ('B-1', 'B', 0)], 1.5, 8)
    first, other, shared = sorted(data['moves'], key=lambda move: move['lot'])
    assert first['dispatch'] == other['dispatch']
    assert first['depart'] < other['arrive'] and other['depart'] < first['arrive']
    assert shared['request'] < first['finish'] <= shared['dispatch']
    assert data['peak_driving'] == 2


if __name__ == '__main__':
    test_parallel_trips_and_shared_rail()
