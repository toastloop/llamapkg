# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Pure-Python DBPF 2.1 (.package) index parser and Sims 4 resource conflict detector."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import os
from pathlib import Path
import struct
from typing import Any
import zlib

from llamapkg.db import Database

DBPF_MAGIC = b"DBPF"
DBPF_HEADER_SIZE = 96

# Human-readable Sims 4 resource type names for common DBPF Type IDs.
RESOURCE_TYPE_NAMES: dict[int, str] = {
    0x03B33DDF: "Module Tuning",
    0xE882D22F: "Interaction Tuning",
    0x6017E896: "Buff Tuning",
    0xCB5FDDC7: "Trait Tuning",
    0xB61DE6B4: "Object Tuning",
    0x7DF2169C: "Snippet Tuning",
    0x0C772E27: "Loot Action Tuning",
    0x545AC67A: "SimData",
    0x220557DA: "StringTable (STBL)",
    0x034AEECB: "CAS Part (CASP)",
    0x319E4F1D: "Object Catalog (OBJD)",
    0xC0DB5AE7: "Object Definition",
    0x62ECC59A: "UI Scaleform (GFX)",
    0x00B2D882: "DDS Texture",
    0x2F7D0004: "PNG Image",
    0x015A1849: "CAS Geometry (GEOM)",
    0x01D10F34: "Object Mesh (MLOD)",
    0x0166038C: "NameMap",
    0x73E93EEB: "Package Manifest",
    0x3C1AF1F2: "Thumbnail",
    0x3C2A8647: "Thumbnail",
    0x5B282D45: "Thumbnail",
    0x7FB6AD8A: "Thumbnail",
    0x0580A2B4: "Thumbnail",
    0x0580A2B5: "Thumbnail",
    0x0580A2B6: "Thumbnail",
}

THUMBNAIL_RESOURCE_TYPES = frozenset(
    {
        0x3C1AF1F2,
        0x3C2A8647,
        0x5B282D45,
        0x7FB6AD8A,
        0x0580A2B4,
        0x0580A2B5,
        0x0580A2B6,
        0x3BD45407,
        0x3BD45408,
        0x3BD45409,
        0x3BD4540A,
        0xCD9DE247,
        0xCD9DE248,
        0xCD9DE249,
        0xCD9DE24A,
        0x16CA6BC4,
    }
)
IMAGE_RESOURCE_TYPES = THUMBNAIL_RESOURCE_TYPES | frozenset({0x2F7D0004})
CATALOG_THUMBNAIL_SOURCE_TYPES = frozenset(
    {
        0x034AEECB,  # CAS Part (CASP)
        0x319E4F1D,  # Object Catalog (OBJD)
        0xC0DB5AE7,  # Object Definition
        0x0418FE2A,  # Floor Pattern
        0xD5F0F921,  # Wall Pattern
        0x1D6DF1CF,  # Roof Pattern
        0xB4F762C9,  # Fence
        0x9A20CD1C,  # Stairs
        0xF1EDBD86,  # Foundation
        0x515CA4CD,  # Catalog Misc
        0x9151E6BC,  # Styled Room
        0x3F0C529A,  # Styled Look
    }
)
MAX_THUMBNAIL_PAYLOAD_BYTES = 8 * 1024 * 1024
GEOM_RESOURCE_TYPE = 0x015A1849
MLOD_RESOURCE_TYPE = 0x01D10F34
MESH_RESOURCE_TYPES = frozenset({GEOM_RESOURCE_TYPE, MLOD_RESOURCE_TYPE})
MAX_MESH_PAYLOAD_BYTES = 32 * 1024 * 1024
DEFAULT_HIGH_POLY_THRESHOLD = 15000

# Internal per-package metadata types that commonly share IDs harmlessly.
HARMLESS_METADATA_TYPES = frozenset({0x00000000, 0x0166038C, 0x73E93EEB})

# Resource types whose overrides frequently cause silent gameplay/UI breakage.
HIGH_SEVERITY_TYPES = frozenset(
    {
        0x03B33DDF,  # Module Tuning
        0xE882D22F,  # Interaction Tuning
        0x6017E896,  # Buff Tuning
        0xCB5FDDC7,  # Trait Tuning
        0xB61DE6B4,  # Object Tuning
        0x7DF2169C,  # Snippet Tuning
        0x0C772E27,  # Loot Action Tuning
        0x545AC67A,  # SimData
        0x62ECC59A,  # UI Scaleform (GFX)
        0xC0DB5AE7,  # Object Definition
    }
)


class DbpfFormatError(ValueError):
    """Raised when a .package file is truncated, corrupted, or not valid DBPF."""


@dataclass(frozen=True, slots=True)
class ResourceKey:
    """A Sims 4 DBPF resource identifier: (Type, Group, Instance)."""

    type_id: int
    group_id: int
    instance_id: int

    @property
    def type_name(self) -> str:
        return RESOURCE_TYPE_NAMES.get(self.type_id, f"Type 0x{self.type_id:08X}")

    @property
    def tgi(self) -> str:
        return f"0x{self.type_id:08X}:0x{self.group_id:08X}:0x{self.instance_id:016X}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "tgi": self.tgi,
            "type_id": f"0x{self.type_id:08X}",
            "type_name": self.type_name,
            "group_id": f"0x{self.group_id:08X}",
            "instance_id": f"0x{self.instance_id:016X}",
        }


@dataclass(slots=True)
class DbpfIndexSummary:
    """Parsed DBPF header and unique resource keys from a .package file."""

    path: Path
    major_version: int
    minor_version: int
    entry_count: int
    resources: list[ResourceKey]


@dataclass(slots=True)
class PackageConflictPair:
    """Two .package files in Mods/ that define one or more identical TGI resource keys."""

    file_a: str
    owner_a: str | None
    file_b: str
    owner_b: str | None
    severity: str  # "high" | "medium"
    shared_count: int
    type_breakdown: dict[str, int]
    sample_resources: list[ResourceKey] = field(default_factory=list)
    priority_a: int = 500
    priority_b: int = 500
    winning_side: str = "b"  # "a" | "b"
    resolved_by_priority: bool = False
    resolution_reason: str = ""

    @property
    def winning_owner(self) -> str | None:
        return self.owner_a if self.winning_side == "a" else self.owner_b

    @property
    def winning_file(self) -> str:
        return self.file_a if self.winning_side == "a" else self.file_b

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_a": self.file_a,
            "owner_a": self.owner_a,
            "file_b": self.file_b,
            "owner_b": self.owner_b,
            "severity": self.severity,
            "shared_count": self.shared_count,
            "type_breakdown": dict(self.type_breakdown),
            "sample_resources": [r.to_dict() for r in self.sample_resources],
            "priority_a": self.priority_a,
            "priority_b": self.priority_b,
            "winning_side": self.winning_side,
            "winning_owner": self.winning_owner,
            "winning_file": self.winning_file,
            "resolved_by_priority": self.resolved_by_priority,
            "resolution_reason": self.resolution_reason,
        }


@dataclass(slots=True)
class CorruptPackageRecord:
    """A .package file in Mods/ that could not be parsed as valid DBPF."""

    rel_path: str
    owner: str | None
    error: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "owner": self.owner,
            "error": self.error,
        }


@dataclass(slots=True)
class ConflictReport:
    """Full DBPF resource conflict report across a Sims 4 Mods/ directory."""

    mods_dir: Path
    scanned_packages: int = 0
    total_resources_indexed: int = 0
    conflicts: list[PackageConflictPair] = field(default_factory=list)
    corrupt_packages: list[CorruptPackageRecord] = field(default_factory=list)

    @property
    def high_severity_count(self) -> int:
        return sum(1 for c in self.conflicts if c.severity == "high")

    @property
    def medium_severity_count(self) -> int:
        return sum(1 for c in self.conflicts if c.severity == "medium")

    @property
    def resolved_count(self) -> int:
        return sum(1 for c in self.conflicts if c.resolved_by_priority)

    @property
    def unresolved_count(self) -> int:
        return sum(1 for c in self.conflicts if not c.resolved_by_priority)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "summary": {
                "scanned_packages": self.scanned_packages,
                "total_resources_indexed": self.total_resources_indexed,
                "conflict_pairs": len(self.conflicts),
                "high_severity": self.high_severity_count,
                "medium_severity": self.medium_severity_count,
                "resolved_by_priority": self.resolved_count,
                "unresolved": self.unresolved_count,
                "corrupt_packages": len(self.corrupt_packages),
            },
            "conflicts": [c.to_dict() for c in self.conflicts],
            "corrupt_packages": [cp.to_dict() for cp in self.corrupt_packages],
        }


def read_dbpf_index(path: Path) -> DbpfIndexSummary:
    """Parse a DBPF 2.x .package header and index table without reading resource payloads."""
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise DbpfFormatError(f"Cannot stat package file: {exc}") from exc

    if file_size < DBPF_HEADER_SIZE:
        raise DbpfFormatError(
            f"File is too small to be a valid DBPF package ({file_size} bytes < {DBPF_HEADER_SIZE})."
        )

    try:
        with path.open("rb") as fh:
            header = fh.read(DBPF_HEADER_SIZE)
            if len(header) < DBPF_HEADER_SIZE or header[:4] != DBPF_MAGIC:
                raise DbpfFormatError("Missing 'DBPF' magic header (not a valid Sims 4 .package).")

            major, minor = struct.unpack_from("<II", header, 4)
            if major != 2:
                raise DbpfFormatError(f"Unsupported DBPF version {major}.{minor} (expected 2.x).")

            index_count = struct.unpack_from("<I", header, 36)[0]
            index_offset_v1 = struct.unpack_from("<I", header, 40)[0]
            index_size = struct.unpack_from("<I", header, 44)[0]
            index_offset_v2 = struct.unpack_from("<Q", header, 64)[0]

            index_offset = index_offset_v2 if index_offset_v2 != 0 else index_offset_v1
            if index_count == 0:
                return DbpfIndexSummary(
                    path=path,
                    major_version=major,
                    minor_version=minor,
                    entry_count=0,
                    resources=[],
                )

            if index_offset < DBPF_HEADER_SIZE or index_offset >= file_size:
                raise DbpfFormatError(
                    f"Invalid DBPF index offset {index_offset} (file size {file_size})."
                )

            read_len = index_size if index_size > 0 else (file_size - index_offset)
            if index_offset + read_len > file_size:
                raise DbpfFormatError(
                    f"DBPF index table exceeds file size (offset={index_offset}, size={read_len}, file={file_size})."
                )

            fh.seek(index_offset)
            buf = fh.read(read_len)
    except OSError as exc:
        raise DbpfFormatError(f"I/O error reading DBPF package: {exc}") from exc

    pos = 0
    buf_len = len(buf)
    if pos + 4 > buf_len:
        raise DbpfFormatError("Truncated DBPF index flags.")

    (flags,) = struct.unpack_from("<I", buf, pos)
    pos += 4

    const_type: int | None = None
    const_group: int | None = None
    const_inst_hi: int | None = None

    if flags & 0x1:
        if pos + 4 > buf_len:
            raise DbpfFormatError("Truncated DBPF constant type header.")
        (const_type,) = struct.unpack_from("<I", buf, pos)
        pos += 4
    if flags & 0x2:
        if pos + 4 > buf_len:
            raise DbpfFormatError("Truncated DBPF constant group header.")
        (const_group,) = struct.unpack_from("<I", buf, pos)
        pos += 4
    if flags & 0x4:
        if pos + 4 > buf_len:
            raise DbpfFormatError("Truncated DBPF constant instance_ex header.")
        (const_inst_hi,) = struct.unpack_from("<I", buf, pos)
        pos += 4

    resources: list[ResourceKey] = []
    seen: set[ResourceKey] = set()

    for idx in range(index_count):
        if const_type is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"Truncated DBPF index entry #{idx} (type).")
            (res_type,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            res_type = const_type

        if const_group is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"Truncated DBPF index entry #{idx} (group).")
            (res_group,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            res_group = const_group

        if const_inst_hi is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"Truncated DBPF index entry #{idx} (instance_hi).")
            (inst_hi,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            inst_hi = const_inst_hi

        if pos + 16 > buf_len:
            raise DbpfFormatError(f"Truncated DBPF index entry #{idx} (fixed fields).")
        inst_lo, _chunk_offset, file_size_raw, _mem_size = struct.unpack_from("<IIII", buf, pos)
        pos += 16

        # Bit 31 set => 4 extra bytes (uint16 compression_type + uint16 committed).
        if file_size_raw & 0x80000000:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"Truncated DBPF index entry #{idx} (extended flags).")
            pos += 4

        key = ResourceKey(
            type_id=res_type,
            group_id=res_group,
            instance_id=(inst_hi << 32) | inst_lo,
        )
        if key not in seen:
            seen.add(key)
            resources.append(key)

    return DbpfIndexSummary(
        path=path,
        major_version=major,
        minor_version=minor,
        entry_count=index_count,
        resources=resources,
    )


def _detect_image_ext(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _normalize_image_payload(data: bytes) -> tuple[bytes, str] | None:
    """Validate PNG/JPEG/WebP payload and trim trailing Sims 4 alpha data after JPEG EOI."""
    ext = _detect_image_ext(data)
    if ext is None:
        return None
    if ext == ".jpg":
        eoi = data.find(b"\xff\xd9")
        if eoi != -1:
            return data[: eoi + 2], ".jpg"
    return data, ext


@dataclass(slots=True)
class _ThumbCacheEntry:
    offset: int
    disk_size: int
    mem_size: int
    comp_type: int
    res_type: int


class LocalThumbCacheIndex:
    """Fast DBPF index over Sims 4 `localthumbcache.package` for O(1) thumbnail fallback lookup."""

    def __init__(
        self,
        path: Path,
        *,
        mtime_ns: int,
        file_size: int,
        entries: dict[int, _ThumbCacheEntry],
    ) -> None:
        self.path = path
        self.mtime_ns = mtime_ns
        self.file_size = file_size
        self._entries = entries

    @property
    def entry_count(self) -> int:
        return len(self._entries)

    def is_fresh(self) -> bool:
        try:
            st = self.path.stat()
            return st.st_mtime_ns == self.mtime_ns and st.st_size == self.file_size
        except OSError:
            return False

    @classmethod
    def open(cls, path: Path) -> "LocalThumbCacheIndex | None":
        """Parse only the DBPF index table of `localthumbcache.package` (never reads payloads)."""
        try:
            st = path.stat()
        except OSError:
            return None
        file_size = st.st_size
        if file_size < DBPF_HEADER_SIZE:
            return None

        entries: dict[int, _ThumbCacheEntry] = {}
        try:
            with path.open("rb") as fh:
                header = fh.read(DBPF_HEADER_SIZE)
                if len(header) < DBPF_HEADER_SIZE or header[:4] != DBPF_MAGIC:
                    return None
                major, _ = struct.unpack_from("<II", header, 4)
                if major != 2:
                    return None
                index_count = struct.unpack_from("<I", header, 36)[0]
                index_offset_v1 = struct.unpack_from("<I", header, 40)[0]
                index_size = struct.unpack_from("<I", header, 44)[0]
                index_offset_v2 = struct.unpack_from("<Q", header, 64)[0]
                index_offset = index_offset_v2 if index_offset_v2 != 0 else index_offset_v1
                if index_count == 0 or index_offset < DBPF_HEADER_SIZE or index_offset >= file_size:
                    return cls(path, mtime_ns=st.st_mtime_ns, file_size=file_size, entries={})
                read_len = index_size if index_size > 0 else (file_size - index_offset)
                if index_offset + read_len > file_size:
                    return None
                fh.seek(index_offset)
                buf = fh.read(read_len)
        except OSError:
            return None

        pos = 0
        buf_len = len(buf)
        if pos + 4 > buf_len:
            return None
        (flags,) = struct.unpack_from("<I", buf, pos)
        pos += 4

        const_type = const_group = const_inst_hi = None
        if flags & 0x1:
            if pos + 4 > buf_len:
                return None
            (const_type,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        if flags & 0x2:
            if pos + 4 > buf_len:
                return None
            (const_group,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        if flags & 0x4:
            if pos + 4 > buf_len:
                return None
            (const_inst_hi,) = struct.unpack_from("<I", buf, pos)
            pos += 4

        for _ in range(index_count):
            if const_type is None:
                if pos + 4 > buf_len:
                    break
                (res_type,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            else:
                res_type = const_type
            if const_group is None:
                if pos + 4 > buf_len:
                    break
                pos += 4
            if const_inst_hi is None:
                if pos + 4 > buf_len:
                    break
                (inst_hi,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            else:
                inst_hi = const_inst_hi
            if pos + 16 > buf_len:
                break
            inst_lo, chunk_offset, file_size_raw, mem_size = struct.unpack_from("<IIII", buf, pos)
            pos += 16
            comp_type = 0
            if file_size_raw & 0x80000000:
                if pos + 4 > buf_len:
                    break
                comp_type, _ = struct.unpack_from("<HH", buf, pos)
                pos += 4
            disk_size = file_size_raw & 0x7FFFFFFF
            if res_type not in IMAGE_RESOURCE_TYPES:
                continue
            if comp_type not in (0x0000, 0x5A42):
                continue
            if not (16 <= disk_size <= MAX_THUMBNAIL_PAYLOAD_BYTES):
                continue
            if chunk_offset < DBPF_HEADER_SIZE or chunk_offset + disk_size > file_size:
                continue

            instance_id = (inst_hi << 32) | inst_lo
            eff_size = mem_size or disk_size
            prev = entries.get(instance_id)
            if prev is None or eff_size > (prev.mem_size or prev.disk_size):
                entries[instance_id] = _ThumbCacheEntry(
                    offset=chunk_offset,
                    disk_size=disk_size,
                    mem_size=mem_size,
                    comp_type=comp_type,
                    res_type=res_type,
                )

        return cls(path, mtime_ns=st.st_mtime_ns, file_size=file_size, entries=entries)

    def extract_for_package(self, pkg_path: Path) -> tuple[bytes, str] | None:
        """Look up a thumbnail in `localthumbcache.package` matching `pkg_path`'s CASP/OBJD IDs."""
        if not self._entries:
            return None
        try:
            summary = read_dbpf_index(pkg_path)
        except DbpfFormatError:
            return None

        primary_hits: list[_ThumbCacheEntry] = []
        secondary_hits: list[_ThumbCacheEntry] = []
        seen_offsets: set[int] = set()

        for key in summary.resources:
            if key.type_id in HARMLESS_METADATA_TYPES:
                continue
            hit = self._entries.get(key.instance_id)
            if hit is None or hit.offset in seen_offsets:
                continue
            seen_offsets.add(hit.offset)
            if key.type_id in CATALOG_THUMBNAIL_SOURCE_TYPES:
                primary_hits.append(hit)
            else:
                secondary_hits.append(hit)

        ranked = sorted(
            primary_hits, key=lambda e: e.mem_size or e.disk_size, reverse=True
        ) + sorted(
            secondary_hits, key=lambda e: e.mem_size or e.disk_size, reverse=True
        )
        if not ranked:
            return None

        try:
            with self.path.open("rb") as fh:
                for entry in ranked[:12]:
                    fh.seek(entry.offset)
                    raw = fh.read(entry.disk_size)
                    if entry.comp_type == 0x0000:
                        payload = raw
                    elif entry.comp_type == 0x5A42:
                        try:
                            payload = zlib.decompress(raw)
                        except zlib.error:
                            continue
                    else:
                        continue
                    normalized = _normalize_image_payload(payload)
                    if normalized is not None:
                        return normalized
        except OSError:
            return None
        return None


def extract_package_thumbnail(path: Path) -> tuple[bytes, str] | None:
    """Extract the best embedded PNG/JPEG/WebP thumbnail from a Sims 4 DBPF 2.x .package.

    Supports uncompressed (`0x0000`) and zlib-compressed (`0x5A42`) resources using Python stdlib only.
    Returns `(image_bytes, extension)` or `None` if no decodable thumbnail is present.
    """
    try:
        file_size = path.stat().st_size
    except OSError:
        return None
    if file_size < DBPF_HEADER_SIZE:
        return None

    try:
        with path.open("rb") as fh:
            header = fh.read(DBPF_HEADER_SIZE)
            if len(header) < DBPF_HEADER_SIZE or header[:4] != DBPF_MAGIC:
                return None
            major, _ = struct.unpack_from("<II", header, 4)
            if major != 2:
                return None
            index_count = struct.unpack_from("<I", header, 36)[0]
            index_offset_v1 = struct.unpack_from("<I", header, 40)[0]
            index_size = struct.unpack_from("<I", header, 44)[0]
            index_offset_v2 = struct.unpack_from("<Q", header, 64)[0]
            index_offset = index_offset_v2 if index_offset_v2 != 0 else index_offset_v1
            if index_count == 0 or index_offset < DBPF_HEADER_SIZE or index_offset >= file_size:
                return None
            read_len = index_size if index_size > 0 else (file_size - index_offset)
            if index_offset + read_len > file_size:
                return None
            fh.seek(index_offset)
            buf = fh.read(read_len)

            pos = 0
            buf_len = len(buf)
            if pos + 4 > buf_len:
                return None
            (flags,) = struct.unpack_from("<I", buf, pos)
            pos += 4

            const_type = const_group = const_inst_hi = None
            if flags & 0x1:
                if pos + 4 > buf_len:
                    return None
                (const_type,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            if flags & 0x2:
                if pos + 4 > buf_len:
                    return None
                (const_group,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            if flags & 0x4:
                if pos + 4 > buf_len:
                    return None
                (const_inst_hi,) = struct.unpack_from("<I", buf, pos)
                pos += 4

            # Candidate tuple: (priority, mem_size, offset, disk_size, compression_type)
            candidates: list[tuple[int, int, int, int, int]] = []
            for _ in range(index_count):
                if const_type is None:
                    if pos + 4 > buf_len:
                        break
                    (res_type,) = struct.unpack_from("<I", buf, pos)
                    pos += 4
                else:
                    res_type = const_type
                if const_group is None:
                    if pos + 4 > buf_len:
                        break
                    pos += 4
                if const_inst_hi is None:
                    if pos + 4 > buf_len:
                        break
                    pos += 4
                if pos + 16 > buf_len:
                    break
                _, chunk_offset, file_size_raw, mem_size = struct.unpack_from("<IIII", buf, pos)
                pos += 16
                comp_type = 0
                if file_size_raw & 0x80000000:
                    if pos + 4 > buf_len:
                        break
                    comp_type, _ = struct.unpack_from("<HH", buf, pos)
                    pos += 4
                disk_size = file_size_raw & 0x7FFFFFFF
                if res_type in IMAGE_RESOURCE_TYPES and 16 <= disk_size <= MAX_THUMBNAIL_PAYLOAD_BYTES:
                    if chunk_offset >= DBPF_HEADER_SIZE and chunk_offset + disk_size <= file_size:
                        prio = 2 if res_type in THUMBNAIL_RESOURCE_TYPES else 1
                        candidates.append((prio, mem_size or disk_size, chunk_offset, disk_size, comp_type))

            if not candidates:
                return None

            # Prefer dedicated Thumbnail types, then largest image for sharpest card cover.
            candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
            for _, _, offset, disk_size, comp_type in candidates[:12]:
                fh.seek(offset)
                raw = fh.read(disk_size)
                if comp_type == 0x0000:
                    payload = raw
                elif comp_type == 0x5A42:
                    try:
                        payload = zlib.decompress(raw)
                    except zlib.error:
                        continue
                else:
                    continue
                normalized = _normalize_image_payload(payload)
                if normalized is not None:
                    return normalized
    except OSError:
        return None
    return None


def scan_package_conflicts(
    *,
    mods_dir: Path,
    db: Database,
    include_metadata: bool = False,
    include_internal: bool = False,
    filter_slugs: list[str] | None = None,
    sample_limit: int = 10,
) -> ConflictReport:
    """Scan all .package files in `mods_dir` for overlapping DBPF (Type, Group, Instance) IDs."""
    mods_dir = mods_dir.expanduser()
    report = ConflictReport(mods_dir=mods_dir)
    if not mods_dir.is_dir():
        return report

    # Map relative Mods/ paths (lowercased) to owning LlamaPkg mod slug and DB load_priority.
    from llamapkg.priority import (
        determine_conflict_winner,
        effective_package_priority,
        parse_resource_cfg_priorities,
    )

    owner_by_rel: dict[str, str] = {}
    db_priority_by_slug: dict[str, int] = {}
    for mod in db.list_mods():
        db_priority_by_slug[mod.slug.lower()] = mod.load_priority
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = mod.slug

    rc_rules: list[tuple[int, str]] = []
    rc_path = mods_dir / "Resource.cfg"
    if rc_path.is_file():
        try:
            rc_rules = parse_resource_cfg_priorities(
                rc_path.read_text(encoding="utf-8", errors="replace")
            )
        except OSError:
            rc_rules = []

    # Discover all live .package files in Mods/.
    pkg_files: list[tuple[str, Path, str | None]] = []
    for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
        root_path = Path(root_str)
        for fname in sorted(filenames):
            if not fname.lower().endswith(".package"):
                continue
            fpath = root_path / fname
            if fpath.is_symlink() and not fpath.exists():
                continue
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(mods_dir).as_posix()
            owner = owner_by_rel.get(rel.lower())
            pkg_files.append((rel, fpath, owner))

    pkg_files.sort(key=lambda item: item[0].lower())

    # Index resources -> list of (rel_path, owner_slug).
    providers_by_key: dict[ResourceKey, list[tuple[str, str | None]]] = defaultdict(list)

    for rel, fpath, owner in pkg_files:
        try:
            summary = read_dbpf_index(fpath)
        except DbpfFormatError as exc:
            report.corrupt_packages.append(
                CorruptPackageRecord(rel_path=rel, owner=owner, error=str(exc))
            )
            continue

        report.scanned_packages += 1
        for key in summary.resources:
            if not include_metadata and key.type_id in HARMLESS_METADATA_TYPES:
                continue
            report.total_resources_indexed += 1
            providers_by_key[key].append((rel, owner))

    # Aggregate conflicts by colliding (file_a, file_b) pair.
    pair_resources: dict[tuple[str, str], list[ResourceKey]] = defaultdict(list)
    owner_lookup: dict[str, str | None] = {rel: owner for rel, _, owner in pkg_files}

    for key, holders in providers_by_key.items():
        if len(holders) < 2:
            continue
        for i in range(len(holders)):
            rel_a, owner_a = holders[i]
            for j in range(i + 1, len(holders)):
                rel_b, owner_b = holders[j]
                if not include_internal and owner_a is not None and owner_a == owner_b:
                    continue
                pair_key = (rel_a, rel_b) if rel_a <= rel_b else (rel_b, rel_a)
                pair_resources[pair_key].append(key)

    wanted_slugs = {s.lower() for s in filter_slugs} if filter_slugs else None

    pairs: list[PackageConflictPair] = []
    for (rel_a, rel_b), keys in pair_resources.items():
        owner_a = owner_lookup.get(rel_a)
        owner_b = owner_lookup.get(rel_b)
        if wanted_slugs is not None:
            a_match = owner_a is not None and owner_a.lower() in wanted_slugs
            b_match = owner_b is not None and owner_b.lower() in wanted_slugs
            if not (a_match or b_match):
                continue

        type_counts = Counter(k.type_name for k in keys)
        is_high = any(k.type_id in HIGH_SEVERITY_TYPES for k in keys)
        # Prioritize high-severity keys first in sample list.
        sorted_keys = sorted(
            keys,
            key=lambda k: (0 if k.type_id in HIGH_SEVERITY_TYPES else 1, k.type_id, k.group_id, k.instance_id),
        )
        prio_a = effective_package_priority(
            rel_a,
            rc_rules,
            default_priority=db_priority_by_slug.get(owner_a.lower(), 500) if owner_a else 500,
        )
        prio_b = effective_package_priority(
            rel_b,
            rc_rules,
            default_priority=db_priority_by_slug.get(owner_b.lower(), 500) if owner_b else 500,
        )
        if owner_a and db_priority_by_slug.get(owner_a.lower(), 500) != 500 and prio_a == 500:
            prio_a = db_priority_by_slug[owner_a.lower()]
        if owner_b and db_priority_by_slug.get(owner_b.lower(), 500) != 500 and prio_b == 500:
            prio_b = db_priority_by_slug[owner_b.lower()]

        winning_side, reason, resolved = determine_conflict_winner(
            rel_a, owner_a, prio_a, rel_b, owner_b, prio_b
        )
        pairs.append(
            PackageConflictPair(
                file_a=rel_a,
                owner_a=owner_a,
                file_b=rel_b,
                owner_b=owner_b,
                severity="high" if is_high else "medium",
                shared_count=len(keys),
                type_breakdown=dict(sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                sample_resources=sorted_keys[:sample_limit],
                priority_a=prio_a,
                priority_b=prio_b,
                winning_side=winning_side,
                resolved_by_priority=resolved,
                resolution_reason=reason,
            )
        )

    pairs.sort(
        key=lambda c: (
            1 if c.resolved_by_priority else 0,
            0 if c.severity == "high" else 1,
            -c.shared_count,
            c.file_a.lower(),
            c.file_b.lower(),
        )
    )
    report.conflicts = pairs
    return report


# ── Pure-Python Sims 4 GEOM / MLOD Mesh Polygon Scanner ──────────────────────


@dataclass(slots=True)
class MeshStats:
    """Vertex and triangle (polygon) counts parsed from a single GEOM or MLOD resource."""

    kind: str  # "GEOM" | "MLOD"
    polygons: int
    vertices: int
    submeshes: int = 1


@dataclass(slots=True)
class PackagePolyRecord:
    """Aggregated polygon stats for a single .package file containing Sims 4 meshes."""

    rel_path: str
    owner: str | None
    mesh_kind: str  # "CAS (GEOM)" | "Object (MLOD)" | "Mixed"
    max_lod_polys: int
    max_lod_vertices: int
    total_polys: int
    mesh_count: int
    severity: str = "ok"  # "high" | "warning" | "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "owner": self.owner,
            "mesh_kind": self.mesh_kind,
            "max_lod_polys": self.max_lod_polys,
            "max_lod_vertices": self.max_lod_vertices,
            "total_polys": self.total_polys,
            "mesh_count": self.mesh_count,
            "severity": self.severity,
        }


@dataclass(slots=True)
class PolyScanReport:
    """High-poly custom content scan summary across Sims 4 Mods/."""

    mods_dir: Path
    threshold: int = DEFAULT_HIGH_POLY_THRESHOLD
    scanned_packages: int = 0
    mesh_packages: int = 0
    items: list[PackagePolyRecord] = field(default_factory=list)

    @property
    def high_count(self) -> int:
        return sum(1 for i in self.items if i.severity == "high")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.items if i.severity == "warning")

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "threshold": self.threshold,
            "summary": {
                "scanned_packages": self.scanned_packages,
                "mesh_packages": self.mesh_packages,
                "flagged_packages": self.high_count + self.warning_count,
                "high_count": self.high_count,
                "warning_count": self.warning_count,
            },
            "items": [i.to_dict() for i in self.items],
        }


def _iter_rcol_chunks(payload: bytes, expected_magic: bytes) -> list[bytes]:
    """Extract chunks matching `expected_magic` from a Sims 4 RCOL container (or raw payload)."""
    if payload.startswith(expected_magic):
        return [payload]

    n = len(payload)
    if n < 20:
        return []
    _ver, _pub, _unused, ext_count, int_count = struct.unpack_from("<IIIII", payload, 0)
    if int_count == 0 or int_count > 1024 or ext_count > 4096:
        return []
    pos = 20 + (int_count + ext_count) * 16
    if pos + int_count * 8 > n:
        return []

    chunks: list[bytes] = []
    for _ in range(int_count):
        c_off, c_size = struct.unpack_from("<II", payload, pos)
        pos += 8
        if c_off < n and c_size >= 4 and c_off + c_size <= n:
            if payload[c_off : c_off + 4] == expected_magic:
                chunks.append(payload[c_off : c_off + c_size])
    return chunks


def parse_geom_mesh_stats(payload: bytes) -> MeshStats | None:
    """Parse vertex and triangle (polygon) counts from a Sims 4 CAS `GEOM` resource."""
    chunks = _iter_rcol_chunks(payload, b"GEOM")
    if not chunks:
        return None

    total_polys = 0
    total_verts = 0
    parsed = 0

    for chunk in chunks:
        n = len(chunk)
        if n < 36 or chunk[:4] != b"GEOM":
            continue
        _ver, _tgi_off, _tgi_size, embedded_id = struct.unpack_from("<IIII", chunk, 4)
        pos = 20
        if embedded_id != 0:
            if pos + 4 > n:
                continue
            (mtnf_size,) = struct.unpack_from("<I", chunk, pos)
            pos += 4 + mtnf_size
        # merge_group (4) + sort_order (4) + num_vertices (4) + num_vertex_formats (4)
        if pos + 16 > n:
            continue
        _merge, _sort, num_verts, num_vfmts = struct.unpack_from("<IIII", chunk, pos)
        pos += 16
        if num_verts > 5_000_000 or num_vfmts == 0 or num_vfmts > 64:
            continue
        if pos + num_vfmts * 9 > n:
            continue
        stride = 0
        for _ in range(num_vfmts):
            _dtype, _stype, bpe = struct.unpack_from("<IIB", chunk, pos)
            pos += 9
            stride += bpe
        if stride <= 0 or stride > 512:
            continue
        vbuf_len = num_verts * stride
        if pos + vbuf_len + 4 > n:
            continue
        pos += vbuf_len

        (num_face_lists,) = struct.unpack_from("<I", chunk, pos)
        pos += 4
        if num_face_lists == 0 or num_face_lists > 32:
            continue
        chunk_faces = 0
        valid_lists = True
        for _ in range(num_face_lists):
            if pos + 5 > n:
                valid_lists = False
                break
            bpi = chunk[pos]
            (num_face_pts,) = struct.unpack_from("<I", chunk, pos + 1)
            pos += 5
            if bpi not in (2, 4) or num_face_pts > 15_000_000:
                valid_lists = False
                break
            idx_bytes = num_face_pts * bpi
            if pos + idx_bytes > n:
                valid_lists = False
                break
            pos += idx_bytes
            chunk_faces += num_face_pts // 3
        if not valid_lists:
            continue
        total_polys += chunk_faces
        total_verts += num_verts
        parsed += 1

    if parsed == 0:
        return None
    return MeshStats(kind="GEOM", polygons=total_polys, vertices=total_verts, submeshes=parsed)


def parse_mlod_mesh_stats(payload: bytes) -> MeshStats | None:
    """Parse vertex and triangle (polygon) counts from a Sims 4 Object `MLOD` resource."""
    chunks = _iter_rcol_chunks(payload, b"MLOD")
    if not chunks:
        return None

    total_polys = 0
    total_verts = 0
    submeshes = 0

    for chunk in chunks:
        n = len(chunk)
        if n < 12 or chunk[:4] != b"MLOD":
            continue
        _ver, mesh_count = struct.unpack_from("<II", chunk, 4)
        if mesh_count == 0 or mesh_count > 512:
            continue
        pos = 12
        for _ in range(mesh_count):
            if pos + 4 > n:
                break
            (entry_size,) = struct.unpack_from("<I", chunk, pos)
            pos += 4
            if entry_size < 32 or pos + entry_size > n:
                break
            # name_hash(4), mat_idx(4), vfmt_idx(4), vbuf_idx(4), ibuf_idx(4), prim_flags(4),
            # vertex_count(4), primitive_count(4)
            _nh, _mi, _vf, _vb, _ib, prim_flags, vcount, pcount = struct.unpack_from(
                "<IIIIIIII", chunk, pos
            )
            pos += entry_size
            if vcount > 5_000_000 or pcount > 10_000_000:
                continue
            prim_type = prim_flags & 0xFF
            # Primitive type 4 = triangle list (standard Sims 4 MLOD meshes); accept 0 as generic fallback
            if prim_type in (0, 4) and (pcount > 0 or vcount > 0):
                total_polys += pcount
                total_verts += vcount
                submeshes += 1

    if submeshes == 0:
        return None
    return MeshStats(kind="MLOD", polygons=total_polys, vertices=total_verts, submeshes=submeshes)


def inspect_package_polygons(
    path: Path,
    *,
    rel_path: str | None = None,
    owner: str | None = None,
    threshold: int = DEFAULT_HIGH_POLY_THRESHOLD,
) -> PackagePolyRecord | None:
    """Inspect all GEOM/MLOD meshes inside a .package file and return peak LOD0 polygon stats."""
    try:
        file_size = path.stat().st_size
    except OSError:
        return None
    if file_size < DBPF_HEADER_SIZE:
        return None

    try:
        with path.open("rb") as fh:
            header = fh.read(DBPF_HEADER_SIZE)
            if len(header) < DBPF_HEADER_SIZE or header[:4] != DBPF_MAGIC:
                return None
            major, _ = struct.unpack_from("<II", header, 4)
            if major != 2:
                return None
            index_count = struct.unpack_from("<I", header, 36)[0]
            index_offset_v1 = struct.unpack_from("<I", header, 40)[0]
            index_size = struct.unpack_from("<I", header, 44)[0]
            index_offset_v2 = struct.unpack_from("<Q", header, 64)[0]
            index_offset = index_offset_v2 if index_offset_v2 != 0 else index_offset_v1
            if index_count == 0 or index_offset < DBPF_HEADER_SIZE or index_offset >= file_size:
                return None
            read_len = index_size if index_size > 0 else (file_size - index_offset)
            if index_offset + read_len > file_size:
                return None
            fh.seek(index_offset)
            buf = fh.read(read_len)

            pos = 0
            buf_len = len(buf)
            if pos + 4 > buf_len:
                return None
            (flags,) = struct.unpack_from("<I", buf, pos)
            pos += 4
            const_type = const_group = const_inst_hi = None
            if flags & 0x1:
                if pos + 4 > buf_len:
                    return None
                (const_type,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            if flags & 0x2:
                if pos + 4 > buf_len:
                    return None
                (const_group,) = struct.unpack_from("<I", buf, pos)
                pos += 4
            if flags & 0x4:
                if pos + 4 > buf_len:
                    return None
                (const_inst_hi,) = struct.unpack_from("<I", buf, pos)
                pos += 4

            mesh_entries: list[tuple[int, int, int, int]] = []
            for _ in range(index_count):
                if const_type is None:
                    if pos + 4 > buf_len:
                        break
                    (res_type,) = struct.unpack_from("<I", buf, pos)
                    pos += 4
                else:
                    res_type = const_type
                if const_group is None:
                    if pos + 4 > buf_len:
                        break
                    pos += 4
                if const_inst_hi is None:
                    if pos + 4 > buf_len:
                        break
                    pos += 4
                if pos + 16 > buf_len:
                    break
                _, chunk_offset, file_size_raw, _mem_size = struct.unpack_from("<IIII", buf, pos)
                pos += 16
                comp_type = 0
                if file_size_raw & 0x80000000:
                    if pos + 4 > buf_len:
                        break
                    comp_type, _ = struct.unpack_from("<HH", buf, pos)
                    pos += 4
                disk_size = file_size_raw & 0x7FFFFFFF
                if res_type not in MESH_RESOURCE_TYPES:
                    continue
                if comp_type not in (0x0000, 0x5A42):
                    continue
                if disk_size < 16 or disk_size > MAX_MESH_PAYLOAD_BYTES:
                    continue
                if chunk_offset < DBPF_HEADER_SIZE or chunk_offset + disk_size > file_size:
                    continue
                mesh_entries.append((res_type, chunk_offset, disk_size, comp_type))

            if not mesh_entries:
                return None

            parsed_stats: list[MeshStats] = []
            for res_type, offset, disk_size, comp_type in mesh_entries:
                fh.seek(offset)
                raw = fh.read(disk_size)
                if comp_type == 0x0000:
                    payload = raw
                elif comp_type == 0x5A42:
                    try:
                        payload = zlib.decompress(raw)
                    except zlib.error:
                        continue
                else:
                    continue
                st = (
                    parse_geom_mesh_stats(payload)
                    if res_type == GEOM_RESOURCE_TYPE
                    else parse_mlod_mesh_stats(payload)
                )
                if st is not None and st.polygons > 0:
                    parsed_stats.append(st)
    except OSError:
        return None

    if not parsed_stats:
        return None

    peak = max(parsed_stats, key=lambda s: (s.polygons, s.vertices))
    total_polys = sum(s.polygons for s in parsed_stats)
    kinds = {s.kind for s in parsed_stats}
    if kinds == {"GEOM"}:
        mesh_kind = "CAS (GEOM)"
    elif kinds == {"MLOD"}:
        mesh_kind = "Object (MLOD)"
    else:
        mesh_kind = "Mixed"

    if peak.polygons >= threshold * 2:
        severity = "high"
    elif peak.polygons >= threshold:
        severity = "warning"
    else:
        severity = "ok"

    return PackagePolyRecord(
        rel_path=rel_path or path.name,
        owner=owner,
        mesh_kind=mesh_kind,
        max_lod_polys=peak.polygons,
        max_lod_vertices=peak.vertices,
        total_polys=total_polys,
        mesh_count=len(parsed_stats),
        severity=severity,
    )


def scan_high_poly_packages(
    *,
    mods_dir: Path,
    db: Database,
    threshold: int = DEFAULT_HIGH_POLY_THRESHOLD,
    include_all: bool = False,
    filter_slugs: list[str] | None = None,
) -> PolyScanReport:
    """Scan all live .package files in `mods_dir` for high-poly CAS/Object meshes."""
    mods_dir = mods_dir.expanduser()
    eff_threshold = max(1, int(threshold))
    report = PolyScanReport(mods_dir=mods_dir, threshold=eff_threshold)
    if not mods_dir.is_dir():
        return report

    owner_by_rel: dict[str, str] = {}
    for mod in db.list_mods():
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = mod.slug

    wanted_slugs = {s.lower() for s in filter_slugs} if filter_slugs else None
    found: list[PackagePolyRecord] = []

    for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
        root_path = Path(root_str)
        for fname in sorted(filenames):
            if not fname.lower().endswith(".package"):
                continue
            fpath = root_path / fname
            if fpath.is_symlink() and not fpath.exists():
                continue
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(mods_dir).as_posix()
            owner = owner_by_rel.get(rel.lower())
            if wanted_slugs is not None:
                if owner is None or owner.lower() not in wanted_slugs:
                    continue
            report.scanned_packages += 1
            rec = inspect_package_polygons(
                fpath, rel_path=rel, owner=owner, threshold=eff_threshold
            )
            if rec is None:
                continue
            report.mesh_packages += 1
            if include_all or rec.max_lod_polys >= eff_threshold:
                found.append(rec)

    found.sort(key=lambda r: (-r.max_lod_polys, -r.total_polys, r.rel_path.lower()))
    report.items = found
    return report
