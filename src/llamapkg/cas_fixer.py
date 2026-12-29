# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Studio-lite CAS CC Batch Fixer (pure-Python DBPF 2.1 / CASP).

Provides safe, automatically backed-up batch inspection and binary patching of
Sims 4 ``CASP (0x034AEECB)`` resources inside ``.package`` files:

- **Inspect** CAS CC flags, body types, age/gender masks, species, and ARGB
  swatch colors without opening Sims 4 Studio.
- **Batch Fix** common CC issues via lossless fixed-size bitflag patching
  (zero TGI offset shifts; all non-CASP resources such as meshes, textures,
  and thumbnails are copied verbatim byte-for-byte):
  - ``disallow_random``: Disallow CC for random townies (clears ``AllowForCASRandom`` & ``AllowForLiveRandom``).
  - ``allow_random``: Allow CC for random townies.
  - ``enable_all_genders``: Enable for both masculine & feminine frames (clears opposite-gender restriction).
  - ``enable_teen_to_elder``: Enable Teen, Young Adult, Adult & Elder flags on adult-frame CC.
  - ``strip_deprecated``: Clear deprecated/hidden flags and ensure ``ShowInUI`` is set.
- **Automatic Backup & 1-Click Rollback** under ``paths.data_dir / "cas_backups"``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
from typing import Any
import zlib

from llamapkg.bundler import (
    DBPF_HEADER_SIZE,
    DBPF_MAGIC,
    MAX_DBPF_CHUNK_OFFSET,
    DbpfRawEntry,
    read_dbpf_raw_entries,
)
from llamapkg.cas_cc import CASP_RESOURCE_TYPE, MAX_CASP_PAYLOAD_BYTES, _read_7bit_len
from llamapkg.config import AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import DbpfFormatError

# CASP parmFlags bit definitions (Sims 4 binary spec)
PARM_RESTRICT_OPPOSITE_GENDER = 0x01
PARM_ALLOW_FOR_LIVE_RANDOM = 0x02
PARM_SHOW_IN_CAS_DEMO = 0x04
PARM_SHOW_IN_SIM_INFO_PANEL = 0x08
PARM_SHOW_IN_UI = 0x10
PARM_ALLOW_FOR_CAS_RANDOM = 0x20
PARM_DEFAULT_THUMBNAIL_PART = 0x40
PARM_DEPRECATED = 0x80

# CASP ageGender bit definitions
AGE_BABY = 0x0001
AGE_TODDLER = 0x0002
AGE_CHILD = 0x0004
AGE_TEEN = 0x0008
AGE_YOUNG_ADULT = 0x0010
AGE_ADULT = 0x0020
AGE_ELDER = 0x0040
AGE_INFANT = 0x0080
AGE_TEEN_TO_ELDER = AGE_TEEN | AGE_YOUNG_ADULT | AGE_ADULT | AGE_ELDER

GENDER_MALE = 0x1000
GENDER_FEMALE = 0x2000
GENDER_BOTH = GENDER_MALE | GENDER_FEMALE

_AGE_LABELS: tuple[tuple[int, str], ...] = (
    (AGE_INFANT, "Infant"),
    (AGE_BABY, "Baby"),
    (AGE_TODDLER, "Toddler"),
    (AGE_CHILD, "Child"),
    (AGE_TEEN, "Teen"),
    (AGE_YOUNG_ADULT, "YA"),
    (AGE_ADULT, "Adult"),
    (AGE_ELDER, "Elder"),
)

_SPECIES_NAMES: dict[int, str] = {
    0: "Human",
    1: "Human",
    2: "Dog",
    3: "Cat",
    4: "Small Dog",
    5: "Fox",
    6: "Horse",
}

_BODY_TYPE_NAMES: dict[int, str] = {
    1: "Hat",
    2: "Hair",
    3: "Head",
    4: "Face",
    5: "Body",
    6: "Top",
    7: "Bottom",
    8: "Full Body",
    9: "Shoes",
    10: "Earrings",
    11: "Glasses",
    12: "Necklace",
    13: "Gloves",
    14: "Bracelet (L)",
    15: "Bracelet (R)",
    16: "Lip Ring (L)",
    17: "Lip Ring (R)",
    18: "Nose Ring (L)",
    19: "Nose Ring (R)",
    20: "Brow Ring (L)",
    21: "Brow Ring (R)",
    22: "Index Ring (L)",
    23: "Index Ring (R)",
    24: "Ring Finger (L)",
    25: "Ring Finger (R)",
    26: "Middle Ring (L)",
    27: "Middle Ring (R)",
    28: "Facial Hair",
    29: "Lipstick",
    30: "Eyeshadow",
    31: "Eyeliner",
    32: "Blush",
    33: "Facepaint",
    34: "Eyebrows",
    35: "Eye Color",
    36: "Socks",
    37: "Tights / Leggings",
    38: "Skin Detail (Forehead)",
    39: "Skin Detail (Freckles)",
    40: "Skin Detail (Dimples)",
    41: "Skin Detail (Mouth)",
    42: "Skin Detail (Mole)",
    43: "Tattoo",
    58: "Skin Overlay",
    72: "Nails (Fingers)",
    73: "Nails (Toes)",
    74: "Eyelashes",
}


@dataclass(frozen=True, slots=True)
class CasBatchFixSpec:
    """Metadata describing a safe CASP batch fix."""

    fix_id: str
    title: str
    description: str


CAS_BATCH_FIXES: tuple[CasBatchFixSpec, ...] = (
    CasBatchFixSpec(
        fix_id="disallow_random",
        title="Disallow for Random (Townies)",
        description="Prevent CC from spawning on randomly generated NPC townies in CAS and Live Mode.",
    ),
    CasBatchFixSpec(
        fix_id="allow_random",
        title="Allow for Random (Townies)",
        description="Re-enable random townie generation flags on selected CAS CC.",
    ),
    CasBatchFixSpec(
        fix_id="enable_all_genders",
        title="Enable Both Masculine & Feminine Frames",
        description="Set both Male and Female gender flags and clear opposite-gender restrictions.",
    ),
    CasBatchFixSpec(
        fix_id="enable_teen_to_elder",
        title="Enable Teen → Elder Ages",
        description="Ensure Teen, Young Adult, Adult, and Elder flags are enabled on adult-frame CC.",
    ),
    CasBatchFixSpec(
        fix_id="strip_deprecated",
        title="Unhide / Clear Deprecated Flag",
        description="Clear the Deprecated flag and ensure ShowInUI is enabled so broken-tag CC appears in CAS.",
    ),
)

VALID_CAS_FIX_IDS: frozenset[str] = frozenset(spec.fix_id for spec in CAS_BATCH_FIXES)


@dataclass(slots=True)
class ParsedCaspFields:
    """Parsed CASP editable header fields, byte offsets, tags, and swatch colors."""

    version: int
    part_name: str
    tgi_start: int
    parm_flags_offset: int
    parm_flags: int
    body_type: int
    age_gender_offset: int
    age_gender: int
    species: int
    tag_count: int
    swatch_colors: list[str] = field(default_factory=list)  # ["#RRGGBB", ...]

    @property
    def allow_for_random(self) -> bool:
        return bool(self.parm_flags & (PARM_ALLOW_FOR_CAS_RANDOM | PARM_ALLOW_FOR_LIVE_RANDOM))

    @property
    def restrict_opposite_gender(self) -> bool:
        return bool(self.parm_flags & PARM_RESTRICT_OPPOSITE_GENDER)

    @property
    def deprecated(self) -> bool:
        return bool(self.parm_flags & PARM_DEPRECATED)

    @property
    def show_in_ui(self) -> bool:
        return bool(self.parm_flags & PARM_SHOW_IN_UI)

    @property
    def body_type_name(self) -> str:
        return _BODY_TYPE_NAMES.get(self.body_type, f"BodyType #{self.body_type}")

    @property
    def species_name(self) -> str:
        return _SPECIES_NAMES.get(self.species, f"Species #{self.species}")

    @property
    def genders(self) -> list[str]:
        out: list[str] = []
        if self.age_gender & GENDER_MALE:
            out.append("Male")
        if self.age_gender & GENDER_FEMALE:
            out.append("Female")
        return out

    @property
    def ages(self) -> list[str]:
        return [label for bit, label in _AGE_LABELS if self.age_gender & bit]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "part_name": self.part_name,
            "body_type": self.body_type,
            "body_type_name": self.body_type_name,
            "allow_for_random": self.allow_for_random,
            "restrict_opposite_gender": self.restrict_opposite_gender,
            "deprecated": self.deprecated,
            "show_in_ui": self.show_in_ui,
            "genders": self.genders,
            "ages": self.ages,
            "species": self.species_name,
            "tag_count": self.tag_count,
            "swatch_colors": list(self.swatch_colors),
        }


@dataclass(slots=True)
class CasPackageSummary:
    """CASP summary for a single `.package` file."""

    rel_path: str
    abs_path: Path
    owner_slug: str | None
    casp_count: int
    random_enabled_count: int
    restricted_gender_count: int
    deprecated_count: int
    skipped_casp_count: int
    body_types: list[str] = field(default_factory=list)
    ages: list[str] = field(default_factory=list)
    genders: list[str] = field(default_factory=list)
    swatch_colors: list[str] = field(default_factory=list)
    sample_parts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["abs_path"] = str(self.abs_path)
        return data


@dataclass(slots=True)
class CasInspectReport:
    """Inspection summary across a `.package` file or `Mods/` directory."""

    target: Path
    scanned_packages: int = 0
    cas_packages: list[CasPackageSummary] = field(default_factory=list)
    total_casps: int = 0
    total_random_enabled: int = 0
    total_skipped_casps: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": str(self.target),
            "scanned_packages": self.scanned_packages,
            "cas_package_count": len(self.cas_packages),
            "total_casps": self.total_casps,
            "total_random_enabled": self.total_random_enabled,
            "total_skipped_casps": self.total_skipped_casps,
            "cas_packages": [p.to_dict() for p in self.cas_packages],
        }


@dataclass(slots=True)
class CasFixedFileRecord:
    """Record of one `.package` file modified (or slated to change) by a batch fix."""

    rel_path: str
    real_path: Path
    owner_slug: str | None
    modified_casps: int
    skipped_casps: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "real_path": str(self.real_path),
            "owner_slug": self.owner_slug,
            "modified_casps": self.modified_casps,
            "skipped_casps": self.skipped_casps,
        }


@dataclass(slots=True)
class CasBatchFixReport:
    """Preview or execution summary of a CAS CC batch fix run."""

    fix_ids: list[str]
    dry_run: bool
    scanned_packages: int = 0
    modified_packages: list[CasFixedFileRecord] = field(default_factory=list)
    unchanged_packages: int = 0
    skipped_casps: int = 0
    backup_id: str | None = None
    backup_dir: Path | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def total_modified_casps(self) -> int:
        return sum(r.modified_casps for r in self.modified_packages)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fix_ids": list(self.fix_ids),
            "dry_run": self.dry_run,
            "scanned_packages": self.scanned_packages,
            "modified_package_count": len(self.modified_packages),
            "total_modified_casps": self.total_modified_casps,
            "unchanged_packages": self.unchanged_packages,
            "skipped_casps": self.skipped_casps,
            "backup_id": self.backup_id,
            "backup_dir": str(self.backup_dir) if self.backup_dir else None,
            "modified_packages": [r.to_dict() for r in self.modified_packages],
            "errors": list(self.errors),
        }


@dataclass(slots=True)
class CasBackupRecord:
    """Metadata for a timestamped CAS batch-fix backup."""

    backup_id: str
    created_at: str
    fix_ids: list[str]
    file_count: int
    total_bytes: int
    backup_dir: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "created_at": self.created_at,
            "fix_ids": list(self.fix_ids),
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "backup_dir": str(self.backup_dir),
        }


@dataclass(slots=True)
class CasRestoreResult:
    """Result of restoring a CAS batch-fix backup."""

    backup_id: str
    restored_files: list[str] = field(default_factory=list)
    missing_backups: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_casp_fields(data: bytes) -> ParsedCaspFields | None:
    """Strictly parse editable CASP header fields, offsets, tags, and swatch colors.

    Returns ``None`` if the payload does not match a known valid Sims 4 CASP layout
    so callers never corrupt unfamiliar or malformed resources.
    """
    n = len(data)
    if n < 64:
        return None

    version, tgi_offset, _preset_count = struct.unpack_from("<III", data, 0)
    if version < 0x18 or version > 0x60:
        return None

    tgi_start = 8 + tgi_offset
    if tgi_start < 40 or tgi_start >= n:
        return None

    # 1. Part name (.NET 7-bit length-prefixed UTF-16BE string at offset 12)
    len_res = _read_7bit_len(data, 12)
    if len_res is None:
        return None
    byte_len, str_pos = len_res
    if byte_len > 1024 or byte_len % 2 != 0 or str_pos + byte_len > tgi_start:
        return None
    try:
        part_name = data[str_pos : str_pos + byte_len].decode("utf-16-be").strip("\x00 ")
    except UnicodeDecodeError:
        return None
    pos = str_pos + byte_len

    # 2. sortPriority (f32), secondarySortIndex (u16), propertyID (u32), auralMaterialHash (u32) = 14 bytes
    if pos + 15 > tgi_start:
        return None
    pos += 14

    # 3. parmFlags (u8) [+ parmFlags2 (u8) for version >= 0x27]
    parm_flags_offset = pos
    parm_flags = data[pos]
    pos += 1
    if version >= 0x27:
        if pos + 1 > tgi_start:
            return None
        pos += 1

    # 4. excludePartFlags (u64) [+ excludePartFlags2 (u64) for version >= 0x29]
    pos += 8
    if version >= 0x29:
        pos += 8

    # 5. excludeModifierRegionFlags (u64 for version >= 0x24 else u32)
    pos += 8 if version >= 0x24 else 4

    # 6. Tags table: tagCount (u32) + tagCount * (cat:u16 + val:u32|u16)
    if pos + 4 > tgi_start:
        return None
    (tag_count,) = struct.unpack_from("<I", data, pos)
    pos += 4
    if tag_count > 2000:
        return None
    tag_entry_size = 6 if version >= 0x25 else 4
    if pos + tag_count * tag_entry_size > tgi_start:
        return None
    pos += tag_count * tag_entry_size

    # 7. price (u32), partTitleKey (u32), partDescriptionKey (u32) [+ createDescriptionKey (u32) for v >= 0x2B]
    pos += 12
    if version >= 0x2B:
        pos += 4

    # 8. uniqueTextureSpace (u8), bodyType (u32), bodySubType/unused1 (u32), ageGender (u32)
    if pos + 13 > tgi_start:
        return None
    pos += 1  # uniqueTextureSpace
    (body_type,) = struct.unpack_from("<I", data, pos)
    pos += 4
    pos += 4  # bodySubType / unused1
    age_gender_offset = pos
    (age_gender,) = struct.unpack_from("<I", data, pos)
    pos += 4

    if body_type > 0x1000:
        return None

    # 9. species (u32 for version >= 0x20)
    species = 1
    if version >= 0x20:
        if pos + 4 > tgi_start:
            return None
        (species,) = struct.unpack_from("<I", data, pos)
        pos += 4
        if species > 20:
            return None

    # 10. packID/packFlags/reserved2 (12 bytes for v >= 0x22) or unused2/unused3 (8 bytes)
    pos += 12 if version >= 0x22 else 8

    # 11. swatchColorCodeCount (u8) + count * u32 ARGB colors
    swatch_colors: list[str] = []
    if pos + 1 <= tgi_start:
        swatch_count = data[pos]
        pos += 1
        if swatch_count <= 16 and pos + swatch_count * 4 <= tgi_start:
            for _ in range(swatch_count):
                (argb,) = struct.unpack_from("<I", data, pos)
                pos += 4
                rgb = argb & 0x00FFFFFF
                swatch_colors.append(f"#{rgb:06X}")

    return ParsedCaspFields(
        version=version,
        part_name=part_name,
        tgi_start=tgi_start,
        parm_flags_offset=parm_flags_offset,
        parm_flags=parm_flags,
        body_type=body_type,
        age_gender_offset=age_gender_offset,
        age_gender=age_gender,
        species=species,
        tag_count=tag_count,
        swatch_colors=swatch_colors,
    )


def patch_casp_payload(data: bytes, fix_ids: list[str]) -> tuple[bytes, bool, bool]:
    """Apply fixed-size bitflag fixes to a decompressed CASP payload.

    Returns ``(new_bytes, changed, supported)``. If *supported* is ``False``,
    the payload did not pass strict structural validation and is returned unchanged.
    """
    parsed = parse_casp_fields(data)
    if parsed is None:
        return data, False, False

    new_parm = parsed.parm_flags
    new_age_gender = parsed.age_gender

    for fid in fix_ids:
        if fid == "disallow_random":
            new_parm &= ~(PARM_ALLOW_FOR_CAS_RANDOM | PARM_ALLOW_FOR_LIVE_RANDOM)
        elif fid == "allow_random":
            new_parm |= PARM_ALLOW_FOR_CAS_RANDOM | PARM_ALLOW_FOR_LIVE_RANDOM
        elif fid == "enable_all_genders":
            new_age_gender |= GENDER_BOTH
            new_parm &= ~PARM_RESTRICT_OPPOSITE_GENDER
        elif fid == "enable_teen_to_elder":
            if new_age_gender & AGE_TEEN_TO_ELDER:
                new_age_gender |= AGE_TEEN_TO_ELDER
        elif fid == "strip_deprecated":
            new_parm &= ~PARM_DEPRECATED
            new_parm |= PARM_SHOW_IN_UI

    if new_parm == parsed.parm_flags and new_age_gender == parsed.age_gender:
        return data, False, True

    patched = bytearray(data)
    patched[parsed.parm_flags_offset] = new_parm & 0xFF
    struct.pack_into("<I", patched, parsed.age_gender_offset, new_age_gender & 0xFFFFFFFF)
    return bytes(patched), True, True


def _decompress_entry(fh: Any, entry: DbpfRawEntry) -> bytes | None:
    if entry.disk_size <= 0 or entry.disk_size > MAX_CASP_PAYLOAD_BYTES:
        return None
    fh.seek(entry.chunk_offset)
    raw = fh.read(entry.disk_size)
    if len(raw) < entry.disk_size:
        return None
    if entry.comp_type == 0x0000:
        return raw
    if entry.comp_type == 0x5A42:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return None
    return None


def _rewrite_dbpf_with_overrides(
    pkg_path: Path,
    entries: list[DbpfRawEntry],
    patched_payloads: dict[int, bytes],
) -> None:
    """Atomically rewrite a DBPF 2.1 `.package`, replacing only specified entry indices."""
    fd, tmp_name = tempfile.mkstemp(prefix=".casfix-", suffix=".package", dir=pkg_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with pkg_path.open("rb") as src_fh, os.fdopen(fd, "wb") as out:
            out.write(b"\x00" * DBPF_HEADER_SIZE)
            written_meta: list[tuple[DbpfRawEntry, int, int, int, int]] = []

            for idx, entry in enumerate(entries):
                new_offset = out.tell()
                if new_offset > MAX_DBPF_CHUNK_OFFSET:
                    raise DbpfFormatError(f"{pkg_path.name}: exceeds 4 GiB DBPF chunk offset limit.")
                if idx in patched_payloads:
                    plain = patched_payloads[idx]
                    mem_size = len(plain)
                    if entry.comp_type == 0x5A42:
                        disk_bytes = zlib.compress(plain, level=6)
                        comp_type = 0x5A42
                    else:
                        disk_bytes = plain
                        comp_type = 0x0000
                    out.write(disk_bytes)
                    written_meta.append((entry, new_offset, len(disk_bytes), mem_size, comp_type))
                else:
                    src_fh.seek(entry.chunk_offset)
                    remaining = entry.disk_size
                    while remaining > 0:
                        chunk = src_fh.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise DbpfFormatError(f"{pkg_path.name}: unexpected EOF while rewriting.")
                        out.write(chunk)
                        remaining -= len(chunk)
                    written_meta.append(
                        (entry, new_offset, entry.disk_size, entry.mem_size, entry.comp_type)
                    )

            index_offset = out.tell()
            index_buf = bytearray()
            index_buf.extend(struct.pack("<I", 0))
            for entry, new_offset, disk_size, mem_size, comp_type in written_meta:
                size_with_ext = (disk_size & 0x7FFFFFFF) | 0x80000000
                index_buf.extend(
                    struct.pack(
                        "<IIIIIIIHH",
                        entry.type_id,
                        entry.group_id,
                        entry.inst_hi,
                        entry.inst_lo,
                        new_offset,
                        size_with_ext,
                        mem_size,
                        comp_type,
                        entry.committed,
                    )
                )
            out.write(index_buf)
            index_size = len(index_buf)

            header = bytearray(DBPF_HEADER_SIZE)
            header[0:4] = DBPF_MAGIC
            struct.pack_into("<II", header, 4, 2, 1)
            struct.pack_into("<I", header, 36, len(written_meta))
            struct.pack_into("<I", header, 40, 0)
            struct.pack_into("<I", header, 44, index_size)
            struct.pack_into("<I", header, 60, 3)
            struct.pack_into("<Q", header, 64, index_offset)
            out.seek(0)
            out.write(header)

        os.replace(tmp_path, pkg_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _collect_packages(target: Path) -> list[tuple[str, Path]]:
    target = target.expanduser()
    if target.is_file():
        return [(target.name, target)]
    if not target.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(target):
        dirs.sort()
        for fname in sorted(files):
            if fname.lower().endswith(".package"):
                full = Path(root) / fname
                rel = full.relative_to(target).as_posix()
                found.append((rel, full))
    return found


def _owner_map(db: Database | None) -> dict[str, str]:
    if db is None:
        return {}
    mapping: dict[str, str] = {}
    for mod in db.list_mods():
        for mf in mod.files:
            mapping[mf.rel_mods_path.replace("\\", "/").lower()] = mod.slug
    return mapping


def inspect_cas_packages(
    target: Path,
    *,
    db: Database | None = None,
) -> CasInspectReport:
    """Inspect all CASP resources inside a `.package` file or `Mods/` directory."""
    target = target.expanduser()
    owners = _owner_map(db)
    report = CasInspectReport(target=target)

    for rel_path, pkg_path in _collect_packages(target):
        report.scanned_packages += 1
        try:
            entries = read_dbpf_raw_entries(pkg_path)
        except DbpfFormatError:
            continue

        casp_entries = [e for e in entries if e.type_id == CASP_RESOURCE_TYPE]
        if not casp_entries:
            continue

        casp_ok = 0
        rand_cnt = 0
        restrict_cnt = 0
        depr_cnt = 0
        skip_cnt = 0
        body_types: list[str] = []
        ages_seen: list[str] = []
        genders_seen: list[str] = []
        swatches: list[str] = []
        parts: list[str] = []

        try:
            with pkg_path.open("rb") as fh:
                for ce in casp_entries:
                    payload = _decompress_entry(fh, ce)
                    parsed = parse_casp_fields(payload) if payload is not None else None
                    if parsed is None:
                        skip_cnt += 1
                        continue
                    casp_ok += 1
                    if parsed.allow_for_random:
                        rand_cnt += 1
                    if parsed.restrict_opposite_gender or len(parsed.genders) < 2:
                        restrict_cnt += 1
                    if parsed.deprecated or not parsed.show_in_ui:
                        depr_cnt += 1
                    if parsed.body_type_name not in body_types:
                        body_types.append(parsed.body_type_name)
                    for a in parsed.ages:
                        if a not in ages_seen:
                            ages_seen.append(a)
                    for g in parsed.genders:
                        if g not in genders_seen:
                            genders_seen.append(g)
                    for sw in parsed.swatch_colors:
                        if sw not in swatches and len(swatches) < 12:
                            swatches.append(sw)
                    if parsed.part_name and len(parts) < 5 and parsed.part_name not in parts:
                        parts.append(parsed.part_name)
        except OSError:
            continue

        report.total_casps += casp_ok
        report.total_random_enabled += rand_cnt
        report.total_skipped_casps += skip_cnt
        report.cas_packages.append(
            CasPackageSummary(
                rel_path=rel_path,
                abs_path=pkg_path,
                owner_slug=owners.get(rel_path.lower()),
                casp_count=casp_ok,
                random_enabled_count=rand_cnt,
                restricted_gender_count=restrict_cnt,
                deprecated_count=depr_cnt,
                skipped_casp_count=skip_cnt,
                body_types=body_types,
                ages=ages_seen,
                genders=genders_seen,
                swatch_colors=swatches,
                sample_parts=parts,
            )
        )
    return report


def cas_backups_root(paths: AppPaths) -> Path:
    return paths.data_dir / "cas_backups"


def apply_cas_batch_fix(
    fix_ids: list[str],
    *,
    mods_dir: Path,
    paths: AppPaths,
    db: Database | None = None,
    target_paths: list[Path] | None = None,
    dry_run: bool = False,
    create_backup: bool = True,
) -> CasBatchFixReport:
    """Preview or apply safe CAS CC batch fixes with automatic backup before modifying files."""
    cleaned_ids: list[str] = []
    for fid in fix_ids:
        norm = fid.strip().lower().replace("-", "_")
        if norm not in VALID_CAS_FIX_IDS:
            raise ValueError(
                f"Unknown CAS batch fix {fid!r}. Valid fixes: {', '.join(sorted(VALID_CAS_FIX_IDS))}"
            )
        if norm not in cleaned_ids:
            cleaned_ids.append(norm)
    if not cleaned_ids:
        raise ValueError("Select at least one CAS batch fix to apply.")

    mods_dir = mods_dir.expanduser()
    owners = _owner_map(db)
    report = CasBatchFixReport(fix_ids=cleaned_ids, dry_run=dry_run)

    if target_paths:
        candidates: list[tuple[str, Path]] = []
        for tp in target_paths:
            expanded = tp.expanduser()
            try:
                rel = expanded.relative_to(mods_dir).as_posix()
            except ValueError:
                rel = expanded.name
            candidates.append((rel, expanded))
    else:
        candidates = _collect_packages(mods_dir)

    pending: list[tuple[str, Path, list[DbpfRawEntry], dict[int, bytes], int]] = []
    seen_real_paths: set[Path] = set()

    for rel_path, pkg_path in candidates:
        real_path = pkg_path.resolve()
        if real_path in seen_real_paths or not real_path.is_file():
            continue
        seen_real_paths.add(real_path)
        report.scanned_packages += 1

        try:
            entries = read_dbpf_raw_entries(real_path)
        except DbpfFormatError:
            report.unchanged_packages += 1
            continue

        casp_indices = [i for i, e in enumerate(entries) if e.type_id == CASP_RESOURCE_TYPE]
        if not casp_indices:
            report.unchanged_packages += 1
            continue

        patched_map: dict[int, bytes] = {}
        skip_cnt = 0
        try:
            with real_path.open("rb") as fh:
                for idx in casp_indices:
                    payload = _decompress_entry(fh, entries[idx])
                    if payload is None:
                        skip_cnt += 1
                        continue
                    new_bytes, changed, supported = patch_casp_payload(payload, cleaned_ids)
                    if not supported:
                        skip_cnt += 1
                        continue
                    if changed:
                        patched_map[idx] = new_bytes
        except OSError as exc:
            report.errors.append(f"{rel_path}: {exc}")
            continue

        report.skipped_casps += skip_cnt
        if not patched_map:
            report.unchanged_packages += 1
            continue

        pending.append((rel_path, real_path, entries, patched_map, skip_cnt))

    if not pending:
        return report

    if dry_run:
        for rel_path, real_path, _entries, patched_map, skip_cnt in pending:
            report.modified_packages.append(
                CasFixedFileRecord(
                    rel_path=rel_path,
                    real_path=real_path,
                    owner_slug=owners.get(rel_path.lower()),
                    modified_casps=len(patched_map),
                    skipped_casps=skip_cnt,
                )
            )
        return report

    # Create automatic backup BEFORE mutating any .package file.
    backup_dir: Path | None = None
    backup_manifest_entries: list[dict[str, Any]] = []
    if create_backup:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        b_root = cas_backups_root(paths)
        b_root.mkdir(parents=True, exist_ok=True)
        bid = f"{stamp}-{'-'.join(cleaned_ids[:2])}"
        candidate_dir = b_root / bid
        suffix = 2
        while candidate_dir.exists():
            bid = f"{stamp}-{'-'.join(cleaned_ids[:2])}-{suffix}"
            candidate_dir = b_root / bid
            suffix += 1
        candidate_dir.mkdir(parents=True, exist_ok=True)
        backup_dir = candidate_dir
        report.backup_id = bid
        report.backup_dir = backup_dir

        for idx, (rel_path, real_path, _entries, _pmap, _skip) in enumerate(pending):
            bak_name = f"{idx:04d}_{real_path.name}"
            shutil.copy2(real_path, backup_dir / bak_name)
            backup_manifest_entries.append(
                {
                    "backup_file": bak_name,
                    "original_path": str(real_path),
                    "rel_path": rel_path,
                    "size_bytes": real_path.stat().st_size,
                }
            )
        manifest = {
            "schema_version": 1,
            "backup_id": bid,
            "created_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "fix_ids": cleaned_ids,
            "files": backup_manifest_entries,
        }
        (backup_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Apply atomic DBPF 2.1 rewrites now that backup is safely on disk.
    for rel_path, real_path, entries, patched_map, skip_cnt in pending:
        try:
            _rewrite_dbpf_with_overrides(real_path, entries, patched_map)
            report.modified_packages.append(
                CasFixedFileRecord(
                    rel_path=rel_path,
                    real_path=real_path,
                    owner_slug=owners.get(rel_path.lower()),
                    modified_casps=len(patched_map),
                    skipped_casps=skip_cnt,
                )
            )
        except Exception as exc:
            report.errors.append(f"{rel_path}: {exc}")

    return report


def list_cas_backups(paths: AppPaths) -> list[CasBackupRecord]:
    """List saved CAS batch-fix backups sorted newest first."""
    b_root = cas_backups_root(paths)
    if not b_root.is_dir():
        return []
    records: list[CasBackupRecord] = []
    for child in sorted(b_root.iterdir(), reverse=True):
        mfile = child / "manifest.json"
        if not child.is_dir() or not mfile.is_file():
            continue
        try:
            doc = json.loads(mfile.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        files_list = doc.get("files") if isinstance(doc.get("files"), list) else []
        total_b = sum(int(f.get("size_bytes", 0)) for f in files_list if isinstance(f, dict))
        records.append(
            CasBackupRecord(
                backup_id=str(doc.get("backup_id") or child.name),
                created_at=str(doc.get("created_at") or ""),
                fix_ids=[str(x) for x in (doc.get("fix_ids") or [])],
                file_count=len(files_list),
                total_bytes=total_b,
                backup_dir=child,
            )
        )
    return records


def restore_cas_backup(backup_id: str, *, paths: AppPaths) -> CasRestoreResult:
    """Restore original `.package` files from a CAS batch-fix backup."""
    b_root = cas_backups_root(paths)
    target_dir = b_root / backup_id
    mfile = target_dir / "manifest.json"
    if not mfile.is_file():
        raise FileNotFoundError(f"CAS batch-fix backup {backup_id!r} not found.")
    doc = json.loads(mfile.read_text(encoding="utf-8"))
    files_list = doc.get("files") if isinstance(doc.get("files"), list) else []

    res = CasRestoreResult(backup_id=backup_id)
    for item in files_list:
        if not isinstance(item, dict):
            continue
        bak_path = target_dir / str(item.get("backup_file") or "")
        orig_path = Path(str(item.get("original_path") or ""))
        if not bak_path.is_file():
            res.missing_backups.append(str(item.get("rel_path") or bak_path.name))
            continue
        orig_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".casrestore-", suffix=".package", dir=orig_path.parent)
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copy2(bak_path, tmp_path)
            os.replace(tmp_path, orig_path)
            res.restored_files.append(str(item.get("rel_path") or orig_path.name))
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    return res
