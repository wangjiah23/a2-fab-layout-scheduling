"""Compare the two fleet dispatch policies with the same layouts and orders."""

import argparse
import csv
import sys
from pathlib import Path

from build_twin import SHOWCASES, showcase_paths, showcase_replay
from fleet import DISPATCH_POLICIES


def metrics(replay):
    lots = replay['lots']
    moves = replay['moves']
    return dict(
        lots=len(lots),
        makespan_h=replay['end'] / 3600,
        mean_lot_cycle_h=sum(lot['operations'][-1]['end'] - lot['release'] for lot in lots) / (3600 * len(lots)),
        machine_wait_h=sum(op['start'] - op['arrival'] for lot in lots for op in lot['operations']) / 3600,
        dispatch_wait_h=sum(move['dispatch'] - move['request'] for move in moves) / 3600,
        empty_km=sum(move['load'] - move['dispatch'] for move in moves) * replay['speed'] / 1000,
        loaded_km=sum(move['distance'] for move in moves) / 1000,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--complete-local', type=Path, required=True)
    parser.add_argument('--showcase', choices=SHOWCASES, action='append')
    args = parser.parse_args()
    writer = None
    for case in args.showcase or SHOWCASES:
        local, source, layout = showcase_paths(args.complete_local.resolve(), case)
        for policy in DISPATCH_POLICIES:
            replay = showcase_replay(source, layout, local, case.startswith('smat'), dispatch_policy=policy)
            row = dict(layout=case, policy=policy, **metrics(replay))
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=list(row), lineterminator='\n')
                writer.writeheader()
            writer.writerow(row)
            sys.stdout.flush()


if __name__ == '__main__':
    main()
