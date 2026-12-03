"""Checkpoint I/O and cross-rank reductions used by the trainer."""

import csv
import json

import torch
import torch.distributed as dist


def json_save(path, value):
    pending = path.with_name(path.name + ".tmp")
    pending.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pending.replace(path)


def torch_save(path, value):
    pending = path.with_name(path.name + ".tmp")
    torch.save(value, pending)
    pending.replace(path)


def append_csv(path, row):
    exists = path.exists()
    with path.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def trim_csv_after_cycle(path, cycle):
    """Discard rows written before an interrupted cycle's checkpoint committed."""
    if not path.exists():
        return None
    with path.open(newline="") as handle:
        reader = csv.reader(handle)
        columns = next(reader, None)
        rows = list(reader)
    if not columns:
        return None
    cycle_column = columns.index("cycle")
    committed = [row for row in rows if len(row) == len(columns) and int(row[cycle_column]) <= cycle]
    if len(committed) != len(rows):
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows(committed)
        temporary.replace(path)
    return columns


def collective_sum(values, device, world):
    tensor = torch.as_tensor(values, dtype=torch.float64, device=device)
    if world > 1:
        dist.all_reduce(tensor)
    return tensor.cpu().tolist()
