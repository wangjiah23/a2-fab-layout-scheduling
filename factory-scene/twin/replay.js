function fraction(time, start, end) {
  return end > start ? Math.max(0, Math.min(1, (time - start) / (end - start))) : 1;
}

function vehicleFrame(trip, time) {
  const { move, index, vehicle } = trip;
  const dispatch = move.dispatch ?? move.load;
  if (time < move.load) {
    return { vehicle, index, move, phase: '空车接驳', phaseType: 'move', empty: true, driving: true,
      progress: fraction(time, dispatch, move.load), lower: 0 };
  }
  if (time < move.depart) {
    return { vehicle, index, move, phase: '装载 FOUP', phaseType: 'handoff', driving: false,
      progress: 0, lower: 1 - fraction(time, move.load, move.depart) };
  }
  if (time < move.arrive) {
    return { vehicle, index, move, phase: '载货运输', phaseType: 'move', driving: true,
      progress: fraction(time, move.depart, move.arrive), lower: 0 };
  }
  return { vehicle, index, move, phase: '卸载 FOUP', phaseType: 'handoff', driving: false,
    progress: 1, lower: fraction(time, move.arrive, move.finish) };
}

export function createReplay(data) {
  const lots = data.lots ?? [{ id: 'LOT-01', part: 'part_1', recipe: data.recipe, release: 0, operations: data.operations }];
  const vehicles = data.fleet ?? (data.moves.length ? ['OHT'] : []);
  const lotById = new Map(lots.map(lot => [lot.id, lot]));
  const byLot = new Map(lots.map(lot => [lot.id, []]));
  const byVehicle = new Map(vehicles.map(vehicle => [vehicle, []]));
  const byOperation = new Map(lots.map(lot => [lot.id, new Map()]));
  const windows = [];
  const trips = data.moves.map((move, index) => ({ move, index, vehicle: move.vehicle ?? 'OHT' }));
  for (const trip of trips) {
    const { move, index, vehicle } = trip;
    const lot = move.lot ?? lots[0].id;
    byLot.get(lot).push(trip);
    byVehicle.get(vehicle).push(trip);
    byOperation.get(lot).set(move.operation ?? index, trip);
    const start = move.dispatch ?? move.load;
    const previous = windows.at(-1);
    if (previous && start <= previous.end) previous.end = Math.max(previous.end, move.finish);
    else windows.push({ start, end: move.finish });
  }

  const parkedAt = new Map();
  function parkingPose(vehicle, trip) {
    if (!trip) return data.vehicle_starts[vehicle];
    const key = trip.move.path;
    if (!parkedAt.has(key)) {
      const path = points(trip.move, false);
      const position = path.at(-1);
      const previous = path.at(-2) ?? position;
      parkedAt.set(key, { position, heading: -Math.atan2(position[2] - previous[2], position[0] - previous[0]) });
    }
    return parkedAt.get(key);
  }

  function vehiclesAt(time, parked) {
    const active = [];
    for (const [vehicle, queue] of byVehicle) {
      let lo = 0, hi = queue.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        const move = queue[mid].move;
        if ((move.dispatch ?? move.load) <= time) lo = mid + 1;
        else hi = mid;
      }
      const trip = queue[lo - 1];
      if (trip && time < trip.move.finish) active.push(vehicleFrame(trip, time));
      else if (parked) parked.push(parkingPose(vehicle, trip));
    }
    return active;
  }

  function frame(lotId, time) {
    const lot = lotById.get(lotId);
    const index = lot.operations.findLastIndex(op => (op.arrival ?? op.start) <= time);
    const op = lot.operations[index];
    const trip = byOperation.get(lotId).get(index);
    const parked = data.vehicle_starts ? [] : null;
    const active = vehiclesAt(time, parked);
    const task = active.find(item => item.index === trip?.index);
    const done = time >= (lot.operations.at(-1)?.end ?? data.end);
    let phase = '机台加工', phaseType = 'process';
    if (done) {
      phase = '批次完成'; phaseType = 'done';
    } else if (task) {
      ({ phase, phaseType } = task);
    } else if (!op) {
      phase = '待投片'; phaseType = 'wait';
    } else if (time < op.start || time >= op.end) {
      phase = time < op.start ? '等待机台' : '等待 OHT'; phaseType = 'wait';
    }
    return { index, op, lot, trip, task, active, parked, phase, phaseType };
  }

  function points(move, empty) {
    const path = empty ? move.empty_path : move.path;
    return data.paths ? data.paths[path].map(index => data.path_points[index]) : path;
  }

  return { lots, vehicles, lotById, byLot, windows, vehiclesAt, frame, points };
}
