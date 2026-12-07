"""Read a solver's equipment-to-slot assignment without changing plant geometry."""

import csv
import json
from io import StringIO
from math import isclose
from pathlib import Path
from zipfile import BadZipFile, ZipFile


_MATCH_TOLERANCE_M = 0.00001
_GEOMETRY_FIELDS = ("x", "y", "width", "height")


def _decode_rows(data, format_name):
    content = data.decode("utf-8-sig")
    if format_name == ".csv":
        reader = csv.DictReader(StringIO(content), strict=True)
        headers = reader.fieldnames
        if not headers or len(set(headers)) != len(headers) or "" in headers:
            raise ValueError("Expected a CSV header with unique column names")
        rows = list(reader)
    else:
        rows = json.loads(content)
        if isinstance(rows, dict):
            rows = rows.get("layout", rows.get("placements"))
    if not isinstance(rows, list) or any(not isinstance(row, dict) or None in row for row in rows):
        raise ValueError("Expected a list of layout rows with named fields")
    return rows


def _read_rows(path):
    try:
        if path.suffix.lower() == ".zip":
            with ZipFile(path) as archive:
                for name in ("result.json", "layout.csv"):
                    if name in archive.namelist():
                        return _decode_rows(archive.read(name), Path(name).suffix)
            raise ValueError("Expected result.json or layout.csv in the ZIP")
        if path.suffix.lower() in {".csv", ".json"}:
            return _decode_rows(path.read_bytes(), path.suffix.lower())
        raise ValueError("Expected a .csv, .json, or .zip layout file")
    except (OSError, ValueError, csv.Error, BadZipFile) as error:
        raise ValueError(f"{path.name}: {error}") from error


def _parse_slot_id(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdecimal():
        return int(value)
    raise ValueError(f"Expected a nonnegative integer slot ID, got {value!r}")


def _matches_mm(value, metres):
    return isclose(float(value) / 1000, metres, rel_tol=0, abs_tol=_MATCH_TOLERANCE_M)


def _target_id(row, targets):
    supplied = [_parse_slot_id(row[key]) for key in ("new_slot", "slot_id")
                if row.get(key) not in (None, "")]
    if supplied:
        if any(slot_id != supplied[0] for slot_id in supplied):
            raise ValueError("new_slot and slot_id disagree")
        if supplied[0] not in targets:
            raise ValueError(f"Unknown target slot {supplied[0]}")
        return supplied[0]
    if any(row.get(key) in (None, "") for key in ("x", "y")):
        raise ValueError("Expected a target slot ID or both x and y")
    matching = [
        slot_id for slot_id, slot in targets.items()
        if all(_matches_mm(row[key], coordinate) for key, coordinate in zip(("x", "y"), slot["origin_m"]))
    ]
    if len(matching) != 1:
        raise ValueError("x and y must identify exactly one existing target slot")
    return matching[0]


def _check_geometry(row, target):
    target_geometry = (*target["origin_m"][:2], *target["slot_extent_m"])
    for key, metres in zip(_GEOMETRY_FIELDS, target_geometry, strict=True):
        if row.get(key) not in (None, "") and not _matches_mm(row[key], metres):
            raise ValueError(f"{key} disagrees with target slot {target['slot_id']}")
    for key in ("origin_m", "slot_extent_m"):
        if key in row:
            given, expected = row[key], target[key]
            if len(given) != len(expected) or not all(
                isclose(float(a), b, rel_tol=0, abs_tol=_MATCH_TOLERANCE_M)
                for a, b in zip(given, expected, strict=True)
            ):
                raise ValueError(f"{key} disagrees with target slot {target['slot_id']}")
    if row.get("bay") not in (None, "", target["bay"]):
        raise ValueError(f"bay disagrees with target slot {target['slot_id']}")


def read_assignment(path, slots):
    """Return {target_slot_id: source_slot_row} for a complete assignment.

    The .csv/.json workbench x, y, width and height are in millimetres;
    the canonical slot origin_m and slot_extent_m use metres. Set path to
    None for the original assignment. Only the equipment's target slot is
    taken from the result; its group and asset come from the plant inventory.
    """
    targets = {}
    equipment = {}
    for row in slots:
        slot_id = _parse_slot_id(row["slot_id"])
        name = row["equipment"]
        if slot_id in targets or not isinstance(name, str) or not name.strip() or name in equipment:
            raise ValueError(f"Duplicate slot ID or missing/duplicate equipment in plant: {slot_id}, {name!r}")
        if not row.get("tool_group") or not row.get("asset_id"):
            raise ValueError(f"Missing device group or asset in plant for equipment {name!r}")
        targets[slot_id] = equipment[name] = row
    if not targets:
        raise ValueError("Expected a plant with at least one equipment slot")
    if path is None:
        return targets
    path = Path(path)
    rows = _read_rows(path)
    if len(rows) != len(targets):
        raise ValueError(f"{path.name}: expected {len(targets)} layout rows, got {len(rows)}")

    assigned = {}
    seen = set()
    for index, row in enumerate(rows, 1):
        try:
            name = row.get("equipment_name") or row.get("equipment")
            if name not in equipment:
                raise ValueError(f"Unknown equipment {name!r}")
            if row.get("equipment_name") and row.get("equipment") and row["equipment"] != name:
                raise ValueError("equipment_name and equipment disagree")
            if name in seen:
                raise ValueError(f"Duplicate equipment {name!r}")
            source = equipment[name]
            group = row.get("tool_group")
            if group and group.casefold() != source["tool_group"].casefold():
                raise ValueError(f"tool_group disagrees with equipment {name!r}")
            target_id = _target_id(row, targets)
            if target_id in assigned:
                raise ValueError(f"Duplicate target slot {target_id}")
            _check_geometry(row, targets[target_id])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{path.name}, layout row {index}: {error}") from error
        assigned[target_id] = source
        seen.add(name)
    return assigned
