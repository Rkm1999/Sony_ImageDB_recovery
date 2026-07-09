#!/usr/bin/env python3
from __future__ import annotations

import argparse
import calendar
import collections
import dataclasses
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Iterable


PATH_RE = re.compile(rb"[0-9A-Z]{8}/[._A-Z0-9]{8}\.(?:JPG|ARW)")
PATH_OFFSET_IN_RECORD = 0x45
RECORD_SIZE = 0x80
INDEX_TAG = bytes.fromhex("000c0127")
LIST_TRAILER = bytes.fromhex("000000080122fe5c")
JPEG_IMPORT_PARENT_ID = 0x0006
ROOT_NEXT_OBJECT_OFFSET = 0x34
ROOT_MAX_NODE_ID_OFFSET = 0x80 + 0x40
ALLOC_BITMAP_RECORD_ID = 0x009A
ALLOC_BITMAP_PAYLOAD_OFFSET = 0x0E
SONY_EPOCH_DELTA_SECONDS = 2 * 365 * 24 * 60 * 60
EXIF_DATE_RE = re.compile(rb"(20[0-9]{2}):([01][0-9]):([0-3][0-9]) ([0-2][0-9]):([0-5][0-9]):([0-5][0-9])")


@dataclasses.dataclass(frozen=True)
class ImageRecord:
    source: str
    path: str
    path_offset: int
    record_base: int
    active: bool
    type_value: int
    object_id: int
    link_tag: str
    link_id: int
    raw_first_byte: int
    size_field: int
    record_len_field: int
    group_id: int
    timestamp_a: int
    timestamp_b: int
    timestamp_c: int
    timestamp_d: int

    @property
    def ext(self) -> str:
        return self.path.rsplit(".", 1)[1].upper()

    @property
    def media_type(self) -> str:
        if self.type_value == 1:
            return "JPG"
        if self.type_value == 4:
            return "ARW"
        return f"type-{self.type_value}"

    def as_dict(self) -> dict[str, object]:
        return dataclasses.asdict(self) | {
            "ext": self.ext,
            "media_type": self.media_type,
        }


@dataclasses.dataclass(frozen=True)
class SonyTimestamps:
    adjusted: int
    local_even: int


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise SystemExit(f"missing file: {path}")


def parse_image_records(db_file: Path) -> list[ImageRecord]:
    data = read_bytes(db_file)
    records: list[ImageRecord] = []

    for match in PATH_RE.finditer(data):
        path_offset = match.start()
        record_base = path_offset - PATH_OFFSET_IN_RECORD
        if record_base < 0 or record_base + RECORD_SIZE > len(data):
            continue
        if record_base % RECORD_SIZE != 0:
            continue

        rec = data[record_base : record_base + RECORD_SIZE]
        path = match.group().decode("ascii")

        records.append(
            ImageRecord(
                source=str(db_file),
                path=path,
                path_offset=path_offset,
                record_base=record_base,
                active=rec[0] == 1,
                raw_first_byte=rec[0],
                record_len_field=int.from_bytes(rec[0x14:0x16], "big"),
                group_id=int.from_bytes(rec[0x1A:0x1C], "big"),
                type_value=int.from_bytes(rec[0x30:0x34], "big"),
                object_id=int.from_bytes(rec[0x38:0x3C], "big"),
                timestamp_a=int.from_bytes(rec[0x1E:0x22], "big"),
                timestamp_b=int.from_bytes(rec[0x22:0x26], "big"),
                size_field=int.from_bytes(rec[0x28:0x2C], "big"),
                timestamp_c=int.from_bytes(rec[0x3C:0x40], "big"),
                timestamp_d=int.from_bytes(rec[0x40:0x44], "big"),
                link_tag=rec[0x64:0x68].hex(),
                link_id=int.from_bytes(rec[0x68:0x6C], "big"),
            )
        )

    return records


def find_db_files(root: Path) -> tuple[Path, Path | None, Path | None]:
    avf = root / "AVF_INFO"
    bnp = avf / "AVIN0001.BNP"
    inp = avf / "AVIN0001.INP"
    intr = avf / "AVIN0001.INT"
    return bnp, inp if inp.exists() else None, intr if intr.exists() else None


def dcim_image_paths(root: Path) -> list[str]:
    dcim = root / "DCIM"
    if not dcim.is_dir():
        return []
    out = []
    for p in dcim.glob("*/*"):
        if not p.is_file():
            continue
        if p.name.startswith("._"):
            continue
        if p.suffix.upper() not in {".JPG", ".ARW"}:
            continue
        out.append(str(p.relative_to(dcim)))
    return sorted(out)


def dcim_image_files(root: Path) -> dict[str, Path]:
    dcim = root / "DCIM"
    out: dict[str, Path] = {}
    if not dcim.is_dir():
        return out
    for p in dcim.glob("*/*"):
        if not p.is_file():
            continue
        if p.name.startswith("._"):
            continue
        if p.suffix.upper() not in {".JPG", ".ARW"}:
            continue
        out[str(p.relative_to(dcim))] = p
    return out


def record_map(records: Iterable[ImageRecord], active_only: bool = False) -> dict[str, ImageRecord]:
    out: dict[str, ImageRecord] = {}
    for rec in records:
        if active_only and not rec.active:
            continue
        out[rec.path] = rec
    return out


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def path_stem(path: str) -> str:
    return path.rsplit(".", 1)[0]


def sony_seconds(dt: _dt.datetime) -> int:
    return calendar.timegm(dt.timetuple()) - SONY_EPOCH_DELTA_SECONDS


def capture_datetime_from_file(path: Path) -> _dt.datetime:
    with path.open("rb") as f:
        sample = f.read(2 * 1024 * 1024)
    match = EXIF_DATE_RE.search(sample)
    if match:
        year, month, day, hour, minute, second = (int(part) for part in match.groups())
        return _dt.datetime(year, month, day, hour, minute, second)
    return _dt.datetime.utcfromtimestamp(path.stat().st_mtime).replace(microsecond=0)


def infer_adjusted_time_offset(records: Iterable[ImageRecord]) -> int:
    offsets: collections.Counter[int] = collections.Counter()
    for rec in records:
        if not rec.active or not rec.timestamp_a or not rec.timestamp_c:
            continue
        raw_offset = rec.timestamp_a - rec.timestamp_c
        if -14 * 3600 <= raw_offset <= 14 * 3600:
            offsets[round(raw_offset / 3600) * 3600] += 1
    if not offsets:
        return 0
    return offsets.most_common(1)[0][0]


def target_timestamps(root: Path, target_path: str, adjusted_offset: int) -> SonyTimestamps:
    target_file = root / "DCIM" / target_path
    captured = capture_datetime_from_file(target_file)
    local_even = captured.replace(second=captured.second & ~1, microsecond=0)
    return SonyTimestamps(
        adjusted=sony_seconds(captured) + adjusted_offset,
        local_even=sony_seconds(local_even),
    )


def classify_recovery(root: Path) -> dict[str, object]:
    bnp, inp, intr = find_db_files(root)
    records = parse_image_records(bnp)
    active = record_map(records, active_only=True)
    raw = record_map(records, active_only=False)
    files = dcim_image_files(root)
    file_paths = set(files)

    missing_from_db = sorted(file_paths - set(active))
    extra_active = sorted(set(active) - file_paths)
    inactive_paths = sorted(p for p, rec in raw.items() if not rec.active)

    missing_stems: dict[str, set[str]] = {}
    for path in missing_from_db:
        missing_stems.setdefault(path_stem(path), set()).add(path.rsplit(".", 1)[1].upper())

    add_jpg: list[str] = []
    add_raw_pairs: list[tuple[str, str]] = []
    unsupported_adds: list[str] = []
    consumed: set[str] = set()
    for stem, exts in sorted(missing_stems.items()):
        jpg = stem + ".JPG"
        arw = stem + ".ARW"
        if exts == {"JPG"}:
            add_jpg.append(jpg)
            consumed.add(jpg)
        elif exts == {"JPG", "ARW"}:
            add_raw_pairs.append((jpg, arw))
            consumed.update({jpg, arw})
        else:
            for ext in sorted(exts):
                path = stem + "." + ext
                unsupported_adds.append(path)
                consumed.add(path)

    for path in missing_from_db:
        if path not in consumed:
            unsupported_adds.append(path)

    return {
        "root": str(root),
        "filesystem_image_paths": len(file_paths),
        "raw_db_path_strings": len(raw),
        "active_db_image_records": len(active),
        "inactive_db_image_records": len(inactive_paths),
        "missing_from_active_db": missing_from_db,
        "extra_active_db_paths": extra_active,
        "inactive_paths": inactive_paths,
        "supported_add_jpg": add_jpg,
        "supported_add_raw_pairs": add_raw_pairs,
        "unsupported_add_raw_pairs": [],
        "unsupported_add_other": sorted(set(unsupported_adds)),
        "will_mark_inactive": extra_active,
        "bnp_exists": bnp.exists(),
        "inp_exists": inp is not None and inp.exists(),
        "int_exists": intr is not None and intr.exists(),
    }


def default_backup_root() -> Path:
    override = os.environ.get("SONY_AVF_BACKUP_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home() / "sony-card-db-backups"


def make_avf_backup(root: Path, label: str, backup_root: Path | None = None) -> Path:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = (backup_root or default_backup_root()) / f"{stamp}-{label}"
    backup.mkdir(parents=True, exist_ok=False)
    avf = root / "AVF_INFO"
    if avf.exists():
        shutil.copytree(avf, backup / "AVF_INFO")
    private_marker = root / "PRIVATE" / "SONY" / "SONYCARD.IND"
    if private_marker.exists():
        target = backup / "PRIVATE" / "SONY"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(private_marker, target / "SONYCARD.IND")
    return backup


def find_free_record_base(data: bytes, min_base: int) -> int:
    base = ((min_base + RECORD_SIZE - 1) // RECORD_SIZE) * RECORD_SIZE
    while base + RECORD_SIZE <= len(data):
        if data[base : base + RECORD_SIZE] == b"\0" * RECORD_SIZE:
            return base
        base += RECORD_SIZE
    raise RuntimeError("no free 128-byte record slot found")


def find_free_record_run(data: bytes, min_base: int, count: int) -> int:
    base = ((min_base + RECORD_SIZE - 1) // RECORD_SIZE) * RECORD_SIZE
    empty = b"\0" * (RECORD_SIZE * count)
    while base + len(empty) <= len(data):
        if data[base : base + len(empty)] == empty:
            return base
        base += RECORD_SIZE
    raise RuntimeError(f"no free run of {count} 128-byte record slots found")


def find_record_offsets(data: bytes) -> dict[str, int]:
    out: dict[str, int] = {}
    for match in PATH_RE.finditer(data):
        base = match.start() - PATH_OFFSET_IN_RECORD
        if base >= 0 and base % RECORD_SIZE == 0:
            out[match.group().decode("ascii")] = base
    return out


def write_be(data: bytearray, offset: int, value: int, width: int) -> None:
    data[offset : offset + width] = value.to_bytes(width, "big")


def read_u16(data: bytes | bytearray, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "big")


def write_u16(data: bytearray, offset: int, value: int) -> None:
    write_be(data, offset, value, 2)


def active_ext_counts(records: Iterable[ImageRecord]) -> dict[str, int]:
    counts = {"JPG": 0, "ARW": 0}
    for rec in records:
        if rec.active and rec.ext in counts:
            counts[rec.ext] += 1
    return counts


def find_index_record_base(data: bytes | bytearray, active_count: int, ext: str) -> int:
    candidates: list[int] = []
    for base in range(0, len(data), RECORD_SIZE):
        rec = data[base : base + RECORD_SIZE]
        if len(rec) < RECORD_SIZE:
            break
        if rec[0] != 1:
            continue
        if rec[0x28:0x2C] != INDEX_TAG:
            continue
        if read_u16(rec, 0x30) == active_count:
            candidates.append(base)

    if len(candidates) != 1:
        pretty = ", ".join(hex(c) for c in candidates) or "none"
        raise RuntimeError(
            f"cannot uniquely locate {ext} top index record for active count {active_count}: {pretty}"
        )
    return candidates[0]


def find_list_trailer(data: bytes | bytearray, start: int, stop: int) -> int:
    trailer = bytes(data).find(LIST_TRAILER, start, stop)
    if trailer < 0:
        raise RuntimeError(f"cannot find Sony list trailer near 0x{start:x}")
    return trailer


def last_index_group_id(data: bytes | bytearray, index_base: int) -> int:
    trailer_index, stream = find_list_trailer_in_stream(data, index_base, 0x2000)
    if trailer_index < 2:
        raise RuntimeError(f"unexpected index entry before trailer near 0x{index_base:x}")
    entry = bytes(data[stream[trailer_index - 2 + index]] for index in range(2))
    return int.from_bytes(entry, "big")


def find_group_helper_base(data: bytes | bytearray, group_id: int, ext: str) -> int:
    helper_id = group_id + 1
    candidates: list[int] = []
    for base in range(0, len(data), RECORD_SIZE):
        rec = data[base : base + RECORD_SIZE]
        if len(rec) < RECORD_SIZE:
            break
        if rec[0] == 1 and read_u16(rec, 0x0C) == helper_id and LIST_TRAILER in bytes(rec):
            candidates.append(base)
    if len(candidates) != 1:
        pretty = ", ".join(hex(c) for c in candidates) or "none"
        raise RuntimeError(
            f"cannot uniquely locate {ext} helper record for group 0x{group_id:04x}: {pretty}"
        )
    return candidates[0]


def list_stream_offsets(list_base: int, search_span: int) -> list[int]:
    offsets: list[int] = []
    stop = list_base + search_span
    for record_base in range(list_base, stop, RECORD_SIZE):
        if record_base == list_base:
            start = record_base + 0x38
        else:
            start = record_base + 0x0E
        offsets.extend(range(start, record_base + RECORD_SIZE))
    return offsets


def find_list_trailer_in_stream(
    data: bytes | bytearray,
    list_base: int,
    search_span: int,
) -> tuple[int, list[int]]:
    stream = [offset for offset in list_stream_offsets(list_base, search_span) if offset < len(data)]
    values = bytes(data[offset] for offset in stream)
    trailer_index = values.find(LIST_TRAILER)
    if trailer_index < 0:
        raise RuntimeError(f"cannot find Sony list trailer near 0x{list_base:x}")
    return trailer_index, stream


def append_id_to_list_record(data: bytearray, list_base: int, entry_id: int, search_span: int = RECORD_SIZE) -> None:
    trailer_index, stream = find_list_trailer_in_stream(data, list_base, search_span)
    insert_index = trailer_index + 2

    free_index = None
    for index in range(insert_index, len(stream) - 3):
        if all(data[stream[index + shift]] == 0 for shift in range(4)):
            free_index = index
            break
    if free_index is None:
        raise RuntimeError(f"list at 0x{list_base:x} has no room for another entry")

    for index in range(free_index - 1, insert_index - 1, -1):
        data[stream[index + 4]] = data[stream[index]]

    for index, value in enumerate(entry_id.to_bytes(2, "big") + b"\0\0"):
        data[stream[insert_index + index]] = value
    write_u16(data, list_base + 0x14, read_u16(data, list_base + 0x14) + 4)
    write_u16(data, list_base + 0x34, read_u16(data, list_base + 0x34) + 4)


def find_allocation_bitmap_base(data: bytes | bytearray) -> int:
    for base in range(0, len(data), RECORD_SIZE):
        rec = data[base : base + RECORD_SIZE]
        if len(rec) < RECORD_SIZE:
            break
        if rec[0] == 2 and read_u16(rec, 0x0C) == ALLOC_BITMAP_RECORD_ID:
            return base
    raise RuntimeError("cannot locate Sony allocation bitmap record")


def find_allocation_bitmap_bases(data: bytes | bytearray) -> list[int]:
    anchor = find_allocation_bitmap_base(data)
    bases = [anchor]

    base = anchor
    record_id = read_u16(data, base + 0x0C)
    while base - RECORD_SIZE >= 0:
        previous = base - RECORD_SIZE
        rec = data[previous : previous + RECORD_SIZE]
        if len(rec) < RECORD_SIZE or rec[0] != 2 or read_u16(rec, 0x0C) != record_id - 1:
            break
        bases.insert(0, previous)
        base = previous
        record_id -= 1

    base = anchor
    record_id = read_u16(data, base + 0x0C)
    while base + RECORD_SIZE < len(data):
        following = base + RECORD_SIZE
        rec = data[following : following + RECORD_SIZE]
        if len(rec) < RECORD_SIZE or rec[0] != 2 or read_u16(rec, 0x0C) != record_id + 1:
            break
        bases.append(following)
        base = following
        record_id += 1

    return bases


def last_set_payload_bit(data: bytes | bytearray, base: int) -> int:
    start = base + ALLOC_BITMAP_PAYLOAD_OFFSET
    stop = base + RECORD_SIZE
    last_set = -1
    for byte_index, value in enumerate(data[start:stop]):
        if value == 0:
            continue
        for bit_index in range(8):
            if value & (1 << (7 - bit_index)):
                last_set = byte_index * 8 + bit_index
    return last_set


def mark_next_allocation_bits(data: bytearray, count: int) -> None:
    if count <= 0:
        return
    bases = find_allocation_bitmap_bases(data)
    payload_bits = (RECORD_SIZE - ALLOC_BITMAP_PAYLOAD_OFFSET) * 8
    tail_index = -1
    last_set = -1
    for index, base in enumerate(bases):
        record_last_set = last_set_payload_bit(data, base)
        if record_last_set >= 0:
            tail_index = index
            last_set = record_last_set

    if tail_index < 0:
        raise RuntimeError("allocation bitmap has no allocated bits")

    bit_pos = last_set + 1
    while count:
        if bit_pos >= payload_bits:
            tail_index += 1
            bit_pos = 0
            if tail_index >= len(bases):
                raise RuntimeError("allocation bitmap has no room for more node IDs")
        base = bases[tail_index]
        start = base + ALLOC_BITMAP_PAYLOAD_OFFSET
        byte_index = bit_pos // 8
        bit_index = bit_pos % 8
        data[start + byte_index] |= 1 << (7 - bit_index)
        bit_pos += 1
        count -= 1


def allocate_node_ids(data: bytearray, count: int) -> list[int]:
    if count <= 0:
        return []
    first = read_u16(data, ROOT_MAX_NODE_ID_OFFSET) + 1
    ids = list(range(first, first + count))
    mark_next_allocation_bits(data, count)
    write_u16(data, ROOT_MAX_NODE_ID_OFFSET, ids[-1])
    return ids


def allocate_object_ids(data: bytearray, count: int) -> list[int]:
    if count <= 0:
        return []
    first = read_u16(data, ROOT_NEXT_OBJECT_OFFSET)
    ids = list(range(first, first + count))
    write_u16(data, ROOT_NEXT_OBJECT_OFFSET, first + count)
    return ids


def set_index_count(data: bytearray, index_base: int, new_count: int) -> None:
    write_u16(data, index_base + 0x30, new_count)


def choose_donor_record(root: Path, records: list[ImageRecord], target_path: str) -> ImageRecord:
    files = dcim_image_files(root)
    target_file = files[target_path]
    target_size = target_file.stat().st_size
    target_ext = target_path.rsplit(".", 1)[1].upper()

    candidates = [r for r in records if r.active and r.ext == target_ext and r.path in files]
    if candidates:
        if target_ext == "JPG":
            typed = [r for r in candidates if r.type_value == 1]
            if typed:
                candidates = typed
        if target_ext == "ARW":
            by_type = {}
            for r in candidates:
                by_type.setdefault(r.type_value, []).append(r)
            # Incremental camera DBs used type 4 for ARW; full regenerations on
            # this card used type 2. Use whichever is already dominant.
            candidates = max(by_type.values(), key=len)
        return min(candidates, key=lambda r: abs(files[r.path].stat().st_size - target_size))
    raise RuntimeError(f"no donor {target_ext} record available for {target_path}")


def build_image_record(
    root: Path,
    data: bytes | bytearray,
    donor: ImageRecord,
    target_path: str,
    group_id: int,
    object_id: int,
    link_tag: bytes,
    link_id: int,
    timestamps: SonyTimestamps | None = None,
) -> bytes:
    offsets = find_record_offsets(bytes(data))
    donor_base = offsets[donor.path]
    rec = bytearray(data[donor_base : donor_base + RECORD_SIZE])
    files = dcim_image_files(root)
    path_bytes = target_path.encode("ascii")
    if len(path_bytes) > 24:
        raise RuntimeError(f"path is too long for observed image record field: {target_path}")

    rec[0] = 1
    write_u16(rec, 0x14, 0x5E if link_tag else 0x54)
    write_u16(rec, 0x1A, group_id)
    write_be(rec, 0x28, files[target_path].stat().st_size << 16, 8)
    write_be(rec, 0x30, donor.type_value, 4)
    write_be(rec, 0x38, object_id, 4)
    if timestamps is not None:
        write_be(rec, 0x1E, timestamps.adjusted, 4)
        write_be(rec, 0x22, timestamps.adjusted, 4)
        write_be(rec, 0x3C, timestamps.local_even, 4)
        write_be(rec, 0x40, timestamps.local_even, 4)
    rec[0x45 : 0x45 + 24] = b"\0" * 24
    rec[0x45 : 0x45 + len(path_bytes)] = path_bytes
    if link_tag:
        rec[0x64:0x68] = link_tag
        write_be(rec, 0x68, link_id, 4)
    else:
        rec[0x64:0x6C] = b"\0" * 8
    return bytes(rec)


def build_import_helper_record(
    helper_id: int,
    parent_id: int,
    leaf_id: int,
    donor: ImageRecord,
    timestamp_a: int | None = None,
    timestamp_b: int | None = None,
) -> bytes:
    rec = bytearray(RECORD_SIZE)
    rec[0] = 1
    write_u16(rec, 0x0C, helper_id)
    write_u16(rec, 0x10, 0x01C8)
    write_u16(rec, 0x14, 0x002C)
    write_u16(rec, 0x16, 0x0002)
    write_u16(rec, 0x1A, parent_id)
    write_be(rec, 0x1E, donor.timestamp_a if timestamp_a is None else timestamp_a, 4)
    write_be(rec, 0x22, donor.timestamp_b if timestamp_b is None else timestamp_b, 4)
    rec[0x28:0x2D] = bytes.fromhex("000c010111")
    write_u16(rec, 0x30, leaf_id)
    rec[0x32:0x3A] = LIST_TRAILER
    return bytes(rec)


def build_jpg_import_helper_record(
    helper_id: int,
    leaf_id: int,
    donor: ImageRecord,
    timestamp_a: int | None = None,
    timestamp_b: int | None = None,
) -> bytes:
    return build_import_helper_record(
        helper_id,
        JPEG_IMPORT_PARENT_ID,
        leaf_id,
        donor,
        timestamp_a,
        timestamp_b,
    )


def build_empty_type2_record(record_id: int | None = None) -> bytes:
    rec = bytearray(RECORD_SIZE)
    rec[0] = 2
    if record_id is not None:
        write_u16(rec, 0x0C, record_id)
    return bytes(rec)


def write_record(data: bytearray, base: int, rec: bytes) -> None:
    if len(rec) != RECORD_SIZE:
        raise RuntimeError(f"record has wrong length: {len(rec)}")
    data[base : base + RECORD_SIZE] = rec


def append_record(data: bytearray, rec: bytes, min_base: int) -> int:
    new_base = find_free_record_base(bytes(data), min_base)
    data[new_base : new_base + RECORD_SIZE] = rec
    return new_base


def patch_one_db_for_recovery(root: Path, db_file: Path, plan: dict[str, object]) -> bytes:
    data = bytearray(read_bytes(db_file))
    records = parse_image_records(db_file)
    offsets = find_record_offsets(bytes(data))
    active_before = record_map(records, active_only=True)
    counts_before = active_ext_counts(records)
    adjusted_time_offset = infer_adjusted_time_offset(records)
    root_modified_timestamp: int | None = None
    jpg_index_timestamp: int | None = None
    arw_index_timestamp: int | None = None

    # Mark active records whose files are gone as inactive. Camera delete keeps the
    # path text and flips the active byte; later full recovery can compact them.
    for path in plan["will_mark_inactive"]:
        base = offsets.get(path)
        if base is None:
            raise RuntimeError(f"{db_file.name}: cannot find stale path record: {path}")
        data[base] = 0

    add_jpg = [p for p in plan["supported_add_jpg"] if p not in offsets]
    add_pairs = [(jpg, arw) for jpg, arw in plan["supported_add_raw_pairs"] if jpg not in offsets and arw not in offsets]
    add_jpg_count = len(add_jpg) + len(add_pairs)
    add_arw_count = len(add_pairs)
    stale_jpg_count = sum(1 for p in plan["will_mark_inactive"] if active_before[p].ext == "JPG")
    stale_arw_count = sum(1 for p in plan["will_mark_inactive"] if active_before[p].ext == "ARW")

    jpg_index_base = None
    arw_index_base = None

    if add_jpg_count or stale_jpg_count:
        jpg_index_base = find_index_record_base(data, counts_before["JPG"], "JPG")
    if add_arw_count or stale_arw_count:
        arw_index_base = find_index_record_base(data, counts_before["ARW"], "ARW")

    node_ids = allocate_node_ids(data, 5 * len(add_jpg) + 10 * len(add_pairs))
    object_ids = allocate_object_ids(data, len(add_jpg) + 2 * len(add_pairs))
    node_iter = iter(node_ids)
    object_iter = iter(object_ids)
    max_record_base = max((r.record_base for r in records), default=0)
    next_base = max_record_base + RECORD_SIZE

    for target_path in add_jpg:
        group_id = next(node_iter)
        helper_id = next(node_iter)
        type2_a_id = next(node_iter)
        type2_b_id = next(node_iter)
        leaf_id = next(node_iter)
        object_id = next(object_iter)
        if jpg_index_base is None:
            raise RuntimeError("missing JPEG index record for JPG addition")
        append_id_to_list_record(data, jpg_index_base, group_id, search_span=0x4000)
        donor = choose_donor_record(root, records, target_path)
        timestamps = target_timestamps(root, target_path, adjusted_time_offset)
        helper_timestamp = timestamps.adjusted
        jpg_index_timestamp = max(jpg_index_timestamp or helper_timestamp, helper_timestamp)
        root_modified_timestamp = max(root_modified_timestamp or helper_timestamp, helper_timestamp)

        run_base = find_free_record_run(bytes(data), next_base, 5)
        write_record(
            data,
            run_base,
            build_jpg_import_helper_record(
                helper_id,
                leaf_id,
                donor,
                timestamps.adjusted,
                helper_timestamp,
            ),
        )
        write_record(data, run_base + RECORD_SIZE, build_empty_type2_record(type2_a_id))
        write_record(data, run_base + 2 * RECORD_SIZE, build_empty_type2_record(type2_b_id))
        write_record(data, run_base + 3 * RECORD_SIZE, build_empty_type2_record())
        image_record = build_image_record(
            root,
            data,
            donor,
            target_path,
            group_id,
            object_id,
            b"",
            0,
            timestamps,
        )
        write_record(data, run_base + 4 * RECORD_SIZE, image_record)
        next_base = run_base + 5 * RECORD_SIZE

    for jpg_path, arw_path in add_pairs:
        jpg_group_id = next(node_iter)
        jpg_helper_id = next(node_iter)
        jpg_type2_a_id = next(node_iter)
        jpg_type2_b_id = next(node_iter)
        arw_link_id = next(node_iter)
        arw_group_id = next(node_iter)
        arw_helper_id = next(node_iter)
        arw_type2_a_id = next(node_iter)
        arw_type2_b_id = next(node_iter)
        jpg_link_id = next(node_iter)
        jpg_object_id = next(object_iter)
        arw_object_id = next(object_iter)
        if jpg_index_base is None or arw_index_base is None:
            raise RuntimeError("missing still index record for RAW+JPG addition")

        append_id_to_list_record(data, jpg_index_base, jpg_group_id, search_span=0x4000)
        append_id_to_list_record(data, arw_index_base, arw_group_id, search_span=0x4000)

        jpg_donor = choose_donor_record(root, records, jpg_path)
        arw_donor = choose_donor_record(root, records, arw_path)
        arw_parent_id = read_u16(data, arw_index_base + 0x0C) - 1
        jpg_timestamps = target_timestamps(root, jpg_path, adjusted_time_offset)
        arw_timestamps = target_timestamps(root, arw_path, adjusted_time_offset)
        jpg_helper_timestamp = jpg_timestamps.adjusted + 1
        arw_helper_timestamp = arw_timestamps.adjusted + 2
        jpg_index_timestamp = max(jpg_index_timestamp or jpg_helper_timestamp, jpg_helper_timestamp)
        arw_index_timestamp = max(arw_index_timestamp or arw_helper_timestamp, arw_helper_timestamp)
        root_modified_timestamp = max(root_modified_timestamp or arw_helper_timestamp, arw_helper_timestamp)

        run_base = find_free_record_run(bytes(data), next_base, 10)
        write_record(
            data,
            run_base,
            build_jpg_import_helper_record(
                jpg_helper_id,
                arw_link_id,
                jpg_donor,
                jpg_timestamps.adjusted,
                jpg_helper_timestamp,
            ),
        )
        write_record(data, run_base + RECORD_SIZE, build_empty_type2_record(jpg_type2_a_id))
        write_record(data, run_base + 2 * RECORD_SIZE, build_empty_type2_record(jpg_type2_b_id))
        write_record(data, run_base + 3 * RECORD_SIZE, build_empty_type2_record())
        jpg_record = build_image_record(
            root,
            data,
            jpg_donor,
            jpg_path,
            jpg_group_id,
            jpg_object_id,
            bytes.fromhex("000a0104"),
            jpg_link_id,
            jpg_timestamps,
        )
        write_record(data, run_base + 4 * RECORD_SIZE, jpg_record)

        write_record(
            data,
            run_base + 5 * RECORD_SIZE,
            build_import_helper_record(
                arw_helper_id,
                arw_parent_id,
                jpg_link_id,
                arw_donor,
                arw_timestamps.adjusted,
                arw_helper_timestamp,
            ),
        )
        write_record(data, run_base + 6 * RECORD_SIZE, build_empty_type2_record(arw_type2_a_id))
        write_record(data, run_base + 7 * RECORD_SIZE, build_empty_type2_record(arw_type2_b_id))
        write_record(data, run_base + 8 * RECORD_SIZE, build_empty_type2_record())
        arw_record = build_image_record(
            root,
            data,
            arw_donor,
            arw_path,
            arw_group_id,
            arw_object_id,
            bytes.fromhex("000a0105"),
            arw_link_id,
            arw_timestamps,
        )
        write_record(data, run_base + 9 * RECORD_SIZE, arw_record)
        next_base = run_base + 10 * RECORD_SIZE

    if jpg_index_base is not None:
        set_index_count(data, jpg_index_base, counts_before["JPG"] - stale_jpg_count + add_jpg_count)
        if jpg_index_timestamp is not None:
            write_be(data, jpg_index_base + 0x22, jpg_index_timestamp, 4)
    if arw_index_base is not None:
        set_index_count(data, arw_index_base, counts_before["ARW"] - stale_arw_count + add_arw_count)
        if arw_index_timestamp is not None:
            write_be(data, arw_index_base + 0x22, arw_index_timestamp, 4)
    if root_modified_timestamp is not None:
        write_be(data, 0x1A, root_modified_timestamp, 4)

    return bytes(data)


def install_recovered_db(root: Path, outputs: dict[str, bytes]) -> None:
    avf = root / "AVF_INFO"
    for name, data in outputs.items():
        target = avf / name
        tmp = avf / f".{name}.pc-recover-tmp"
        tmp.write_bytes(data)
        os.replace(tmp, target)


def cmd_summary(args: argparse.Namespace) -> int:
    root = Path(args.root)
    bnp, inp, intr = find_db_files(root)
    db_files = [p for p in [bnp, inp] if p is not None]

    summary: dict[str, object] = {
        "root": str(root),
        "filesystem_image_paths": len(dcim_image_paths(root)),
        "db_files": {},
        "int_exists": intr is not None,
    }

    for db in db_files:
        records = parse_image_records(db)
        summary["db_files"][db.name] = {
            "records": len(records),
            "active": sum(1 for r in records if r.active),
            "inactive": sum(1 for r in records if not r.active),
            "first_base": hex(records[0].record_base) if records else None,
            "last_base": hex(records[-1].record_base) if records else None,
            "last_paths": [r.path for r in records[-8:]],
        }

    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    root = Path(args.root)
    bnp, inp, _ = find_db_files(root)
    records = parse_image_records(bnp)
    active = record_map(records, active_only=True)
    raw = record_map(records, active_only=False)
    files = set(dcim_image_paths(root))

    missing = sorted(files - set(active))
    extra = sorted(set(active) - files)
    inactive = sorted(path for path, rec in raw.items() if not rec.active)

    result = {
        "root": str(root),
        "filesystem_image_paths": len(files),
        "raw_db_path_strings": len(raw),
        "active_db_image_records": len(active),
        "inactive_db_image_records": len(inactive),
        "missing_from_active_db": missing,
        "extra_active_db_paths": extra,
        "inactive_paths": inactive,
        "bnp_inp_byte_identical": None,
    }

    if inp is not None and inp.exists():
        result["bnp_inp_byte_identical"] = read_bytes(bnp) == read_bytes(inp)
        inp_records = parse_image_records(inp)
        result["inp_active_matches_bnp"] = set(record_map(inp_records, True)) == set(active)

    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if not missing and not extra else 1


def cmd_recover_plan(args: argparse.Namespace) -> int:
    root = Path(args.root)
    plan = classify_recovery(root)
    print(json.dumps(plan, indent=2, sort_keys=True))
    unsupported = plan["unsupported_add_raw_pairs"] or plan["unsupported_add_other"]
    return 2 if unsupported else 0


def cmd_recover(args: argparse.Namespace) -> int:
    root = Path(args.root)
    plan = classify_recovery(root)

    unsupported_pairs = plan["unsupported_add_raw_pairs"]
    unsupported_other = plan["unsupported_add_other"]
    if unsupported_pairs or unsupported_other:
        print(
            json.dumps(
                {
                    "error": "unsupported additions present; refusing to write",
                    "unsupported_add_raw_pairs": unsupported_pairs,
                    "unsupported_add_other": unsupported_other,
                    "note": "ARW-only additions and non-still indexes are not implemented.",
                },
                indent=2,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2

    changes = (
        len(plan["will_mark_inactive"])
        + len(plan["supported_add_jpg"])
        + len(plan["supported_add_raw_pairs"])
    )
    if changes == 0:
        print(json.dumps({"root": str(root), "changed": False, "message": "DB already matches active still files"}, indent=2))
        return 0

    bnp, inp, _ = find_db_files(root)
    db_files = [bnp]
    if inp is not None and inp.exists():
        db_files.append(inp)

    if not args.write:
        print(
            json.dumps(
                {
                    "root": str(root),
                    "changed": False,
                    "dry_run": True,
                    "message": "run again with --write to modify AVF_INFO",
                    "plan": plan,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    backup_root = Path(args.backup_root).expanduser() if args.backup_root else None
    backup = make_avf_backup(root, "pc-recover-stills-before", backup_root)
    outputs: dict[str, bytes] = {}
    for db in db_files:
        outputs[db.name] = patch_one_db_for_recovery(root, db, plan)

    install_recovered_db(root, outputs)

    after = classify_recovery(root)
    result = {
        "root": str(root),
        "changed": True,
        "backup": str(backup),
        "written_files": sorted(outputs),
        "before": plan,
        "after": after,
        "warning": (
            "experimental still-image DB recovery. It updates active still records and Sony-style "
            "JPG/RAW+JPG import blocks; video indexes and AVIN0001.INT rebuilds are disabled."
        ),
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    db_file = Path(args.db)
    records = parse_image_records(db_file)
    if args.active:
        records = [r for r in records if r.active]
    if args.inactive:
        records = [r for r in records if not r.active]
    if args.folder:
        records = [r for r in records if r.path.startswith(args.folder + "/")]
    if args.limit:
        records = records[: args.limit]

    if args.json:
        print(json.dumps([r.as_dict() for r in records], indent=2, sort_keys=True))
    else:
        for r in records:
            state = "active" if r.active else "inactive"
            print(
                f"{r.path}\t{state}\t{r.media_type}\t"
                f"obj=0x{r.object_id:04x}\tbase=0x{r.record_base:x}\t"
                f"group=0x{r.group_id:04x}\t"
                f"link={r.link_tag}:0x{r.link_id:04x}"
            )
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    before = parse_image_records(Path(args.before))
    after = parse_image_records(Path(args.after))
    bmap = record_map(before, active_only=args.active_only)
    amap = record_map(after, active_only=args.active_only)

    added = sorted(set(amap) - set(bmap))
    removed = sorted(set(bmap) - set(amap))
    common = sorted(set(bmap) & set(amap))
    changed = []
    for path in common:
        b = bmap[path]
        a = amap[path]
        if (
            b.active != a.active
            or b.object_id != a.object_id
            or b.record_base != a.record_base
            or b.group_id != a.group_id
            or b.link_tag != a.link_tag
            or b.link_id != a.link_id
            or b.type_value != a.type_value
        ):
            changed.append(
                {
                    "path": path,
                    "before": {
                        "active": b.active,
                        "object_id": b.object_id,
                        "record_base": b.record_base,
                        "group_id": b.group_id,
                        "link_tag": b.link_tag,
                        "link_id": b.link_id,
                        "type_value": b.type_value,
                    },
                    "after": {
                        "active": a.active,
                        "object_id": a.object_id,
                        "record_base": a.record_base,
                        "group_id": a.group_id,
                        "link_tag": a.link_tag,
                        "link_id": a.link_id,
                        "type_value": a.type_value,
                    },
                }
            )

    result = {
        "before": str(args.before),
        "after": str(args.after),
        "active_only": args.active_only,
        "before_records": len(bmap),
        "after_records": len(amap),
        "added": added,
        "removed": removed,
        "changed_count": len(changed),
        "changed": changed[: args.changed_limit],
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sony AVF_INFO still-image database verifier and recovery tool."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    summary = sub.add_parser("summary", help="summarize AVF_INFO under a card root")
    summary.add_argument("root", help="card root, e.g. /run/media/ryu/disk")
    summary.set_defaults(func=cmd_summary)

    verify = sub.add_parser("verify", help="compare active DB records with DCIM files")
    verify.add_argument("root", help="card root, e.g. /run/media/ryu/disk")
    verify.set_defaults(func=cmd_verify)

    recover_plan = sub.add_parser(
        "recover-plan",
        help="show still-image DB recovery actions without writing",
    )
    recover_plan.add_argument("root", help="card root, e.g. /run/media/ryu/disk")
    recover_plan.set_defaults(func=cmd_recover_plan)

    recover = sub.add_parser(
        "recover",
        help="experimentally repair active still-image DB records",
    )
    recover.add_argument("root", help="card root, e.g. /run/media/ryu/disk")
    recover.add_argument(
        "--backup-root",
        help=(
            "directory for AVF_INFO backups; defaults to ~/sony-card-db-backups "
            "or SONY_AVF_BACKUP_ROOT"
        ),
    )
    recover.add_argument("--write", action="store_true", help="actually modify AVF_INFO after creating a backup")
    recover.set_defaults(func=cmd_recover)

    list_cmd = sub.add_parser("list", help="list parsed image records from a BNP/INP file")
    list_cmd.add_argument("db", help="path to AVIN0001.BNP or AVIN0001.INP")
    list_cmd.add_argument("--active", action="store_true", help="show active records only")
    list_cmd.add_argument("--inactive", action="store_true", help="show inactive records only")
    list_cmd.add_argument("--folder", help="filter by 8-char folder name")
    list_cmd.add_argument("--limit", type=int, help="limit output rows")
    list_cmd.add_argument("--json", action="store_true", help="emit JSON")
    list_cmd.set_defaults(func=cmd_list)

    diff = sub.add_parser("diff", help="diff image records between two BNP/INP files")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("--active-only", action="store_true")
    diff.add_argument("--changed-limit", type=int, default=20)
    diff.set_defaults(func=cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
