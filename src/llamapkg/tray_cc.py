# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Tray CC Inspector & Exporter (Sims 4 Tray Importer style, pure Python).

Parses `.householdbinary`, `.blueprint`, `.room`, and `.trayitem` binary/protobuf
payloads to extract referenced CAS/Build-Buy 64-bit resource Instance IDs and TGI
ResourceKeys, cross-references them against installed `.package` files in `Mods/`,
and exports a shareable `.zip` containing the Tray item plus its used CC `.package`
files (or lets users quickly move broken CC found on a Sim/Lot to recoverable Trash).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import struct
from typing import Any
import zipfile
import zlib

from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import (
    CATALOG_THUMBNAIL_SOURCE_TYPES,
    RESOURCE_TYPE_NAMES,
    DbpfFormatError,
    read_dbpf_index,
)
from llamapkg.installer import LlamaPkgError, ModManager
from llamapkg.trash import trash_unmanaged_mod_file
from llamapkg.tray import (
    TrayItemRecord,
    _load_tray_index,
    _tray_staging_root,
    read_trayitem_details,
)

# DBPF resource types referenced by Sims 4 Households, Lots, and Rooms.
TRAY_CC_RESOURCE_TYPES: frozenset[int] = CATALOG_THUMBNAIL_SOURCE_TYPES | frozenset(
    {
        0x0354796A,  # Skin Tone (TONE)
        0x9D1AB874,  # Sculpt
        0xC5F6763E,  # Sim Modifier (SMOD)
        0xCB5FDDC7,  # Trait Tuning
        0x71BDB8A2,  # Styled / Catalog Pool/Trim
        0x07936CE0,  # Spandrel / Trim
        0xEBCBB16C,  # Wall Trim / Frieze
        0x3F0C529A,  # Styled Look
    }
)

_EXTRA_TYPE_NAMES: dict[int, str] = {
    0x0354796A: "Skin Tone (TONE)",
    0x9D1AB874: "Sculpt",
    0xC5F6763E: "Sim Modifier (SMOD)",
    0x0418FE2A: "Floor Pattern",
    0xD5F0F921: "Wall Pattern",
    0x1D6DF1CF: "Roof Pattern",
    0xB4F762C9: "Fence",
    0x9A20CD1C: "Stairs",
    0xF1EDBD86: "Foundation",
    0x515CA4CD: "Catalog Misc",
    0x9151E6BC: "Styled Room",
    0x3F0C529A: "Styled Look",
}

# Tray file extensions that hold actual CC part/object references (skip preview image blobs).
_REFERENCE_TRAY_EXTS = frozenset({".householdbinary", ".blueprint", ".room", ".trayitem"})

# Threshold below which raw varint matches require a full (Type, Group, Instance) triplet
# so tiny protobuf enum values (0, 1, 2, ...) never produce false positives.
MIN_LOOSE_INSTANCE_ID = 0x10000


def _type_label(type_id: int) -> str:
    return RESOURCE_TYPE_NAMES.get(type_id) or _EXTRA_TYPE_NAMES.get(
        type_id, f"Type 0x{type_id:08X}"
    )


@dataclass(slots=True)
class MatchedTrayCC:
    """A single `.package` file in `Mods/` referenced by a Tray Household, Lot, or Room."""

    rel_path: str
    abs_path: Path
    size_bytes: int
    owner_slug: str | None
    owner_name: str | None
    owner_enabled: bool
    matched_resource_count: int
    type_breakdown: dict[str, int] = field(default_factory=dict)
    sample_instances: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "abs_path": str(self.abs_path),
            "size_bytes": self.size_bytes,
            "owner_slug": self.owner_slug,
            "owner_name": self.owner_name,
            "owner_enabled": self.owner_enabled,
            "matched_resource_count": self.matched_resource_count,
            "type_breakdown": dict(self.type_breakdown),
            "sample_instances": list(self.sample_instances),
        }


@dataclass(slots=True)
class TrayCCReport:
    """Result of inspecting a Tray item for referenced Custom Content `.package` files."""

    item: TrayItemRecord
    kind: str
    creator: str | None
    tray_dir: Path
    mods_dir: Path
    scanned_tray_files: int = 0
    extracted_reference_count: int = 0
    scanned_mod_packages: int = 0
    matched_cc: list[MatchedTrayCC] = field(default_factory=list)

    @property
    def total_cc_bytes(self) -> int:
        return sum(c.size_bytes for c in self.matched_cc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "item": self.item.to_dict(),
            "kind": self.kind,
            "creator": self.creator,
            "tray_dir": str(self.tray_dir),
            "mods_dir": str(self.mods_dir),
            "scanned_tray_files": self.scanned_tray_files,
            "extracted_reference_count": self.extracted_reference_count,
            "scanned_mod_packages": self.scanned_mod_packages,
            "matched_cc_count": len(self.matched_cc),
            "total_cc_bytes": self.total_cc_bytes,
            "matched_cc": [c.to_dict() for c in self.matched_cc],
        }


@dataclass(slots=True)
class TrayExportResult:
    """Result of exporting a Tray item (and optional matched CC `.package` files) to a `.zip`."""

    output_zip: Path
    item_slug: str
    item_name: str
    tray_files_exported: list[str] = field(default_factory=list)
    cc_files_exported: list[str] = field(default_factory=list)
    total_size_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_zip": str(self.output_zip),
            "item_slug": self.item_slug,
            "item_name": self.item_name,
            "tray_files_exported": list(self.tray_files_exported),
            "cc_files_exported": list(self.cc_files_exported),
            "total_size_bytes": self.total_size_bytes,
        }


def _read_varint(buf: bytes, pos: int, end: int) -> tuple[int, int] | None:
    result = 0
    shift = 0
    while pos < end and shift < 70:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    return None


def _try_decode_packed_varints(chunk: bytes) -> list[int]:
    """Attempt to parse a length-delimited protobuf chunk as packed uint64 varints."""
    if len(chunk) < 2 or len(chunk) > 256 * 1024:
        return []
    pos = 0
    end = len(chunk)
    vals: list[int] = []
    while pos < end:
        res = _read_varint(chunk, pos, end)
        if res is None:
            return []
        val, pos = res
        vals.append(val)
    return vals


def _walk_protobuf_wire(
    buf: bytes,
    start: int,
    end: int,
    *,
    instance_ids: set[int],
    exact_tgis: set[tuple[int, int, int]],
    depth: int = 0,
) -> bool:
    """Walk a Protobuf wire buffer and harvest 64-bit Instance IDs & ResourceKey (TGI) structs.

    Returns True if the slice parsed cleanly to `end` as valid Protobuf wire framing.
    """
    if depth > 12 or start >= end:
        return False

    pos = start
    fields_parsed = 0
    # Track candidate Sims 4 ResourceKey message fields (1=type:uint32, 2=group:uint32, 3=instance:uint64).
    rk_type: int | None = None
    rk_group: int | None = None
    rk_inst: int | None = None
    only_rk_fields = True

    while pos < end:
        tag_res = _read_varint(buf, pos, end)
        if tag_res is None:
            return False
        tag, pos = tag_res
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 0 or field_num > 536870911:
            return False

        if wire_type == 0:  # varint (uint32 / uint64 / int64)
            v_res = _read_varint(buf, pos, end)
            if v_res is None:
                return False
            val, pos = v_res
            val64 = val & 0xFFFFFFFFFFFFFFFF
            if val64 >= MIN_LOOSE_INSTANCE_ID:
                instance_ids.add(val64)
            if field_num == 1 and val64 <= 0xFFFFFFFF:
                rk_type = val64
            elif field_num == 2 and val64 <= 0xFFFFFFFF:
                rk_group = val64
            elif field_num == 3:
                rk_inst = val64
            else:
                only_rk_fields = False
        elif wire_type == 1:  # fixed64
            if pos + 8 > end:
                return False
            (val64,) = struct.unpack_from("<Q", buf, pos)
            pos += 8
            if val64 >= MIN_LOOSE_INSTANCE_ID:
                instance_ids.add(val64)
            if field_num == 3:
                rk_inst = val64
            else:
                only_rk_fields = False
        elif wire_type == 2:  # length-delimited (nested message, packed repeated, bytes, string)
            only_rk_fields = False
            len_res = _read_varint(buf, pos, end)
            if len_res is None:
                return False
            slen, pos = len_res
            if slen < 0 or pos + slen > end:
                return False
            sub_start = pos
            sub_end = pos + slen
            pos = sub_end

            if slen >= 2:
                # Try recursive nested protobuf message first.
                sub_ok = _walk_protobuf_wire(
                    buf,
                    sub_start,
                    sub_end,
                    instance_ids=instance_ids,
                    exact_tgis=exact_tgis,
                    depth=depth + 1,
                )
                # Always also test packed repeated uint64 varints (used by Sims 4 OutfitData.parts.ids!).
                chunk = buf[sub_start:sub_end]
                packed_vals = _try_decode_packed_varints(chunk)
                if packed_vals:
                    for pv in packed_vals:
                        pv64 = pv & 0xFFFFFFFFFFFFFFFF
                        if pv64 >= MIN_LOOSE_INSTANCE_ID:
                            instance_ids.add(pv64)
                # Also test packed fixed64 arrays if 8-byte aligned and not a valid nested message.
                if not sub_ok and slen % 8 == 0 and slen <= 65536:
                    for off in range(0, slen, 8):
                        (v64,) = struct.unpack_from("<Q", chunk, off)
                        if v64 >= MIN_LOOSE_INSTANCE_ID:
                            instance_ids.add(v64)
        elif wire_type == 5:  # fixed32
            if pos + 4 > end:
                return False
            (val32,) = struct.unpack_from("<I", buf, pos)
            pos += 4
            if field_num == 1:
                rk_type = val32
            elif field_num == 2:
                rk_group = val32
            else:
                only_rk_fields = False
        else:
            return False

        fields_parsed += 1

    if only_rk_fields and rk_type is not None and rk_inst is not None:
        if rk_type in TRAY_CC_RESOURCE_TYPES:
            exact_tgis.add((rk_type, rk_group or 0, rk_inst))
            instance_ids.add(rk_inst)

    return fields_parsed > 0 and pos == end


def _scan_raw_tgi_triplets(
    buf: bytes,
    *,
    instance_ids: set[int],
    exact_tgis: set[tuple[int, int, int]],
) -> None:
    """Scan binary payload for raw little-endian `(type_id:u32, group_id:u32, instance_id:u64)` TGI records."""
    n = len(buf)
    if n < 16:
        return
    # Look up the 4-byte little-endian signature of each known CC resource type.
    for type_id in TRAY_CC_RESOURCE_TYPES:
        needle = struct.pack("<I", type_id)
        start = 0
        while True:
            idx = buf.find(needle, start)
            if idx < 0 or idx + 16 > n:
                break
            _, group_id, inst_id = struct.unpack_from("<IIQ", buf, idx)
            if inst_id > 0:
                exact_tgis.add((type_id, group_id, inst_id))
                if inst_id >= MIN_LOOSE_INSTANCE_ID:
                    instance_ids.add(inst_id)
            start = idx + 4


def extract_tray_cc_references(raw: bytes) -> tuple[set[int], set[tuple[int, int, int]]]:
    """Extract candidate 64-bit resource Instance IDs & exact TGI triplets from a Tray binary blob."""
    instance_ids: set[int] = set()
    exact_tgis: set[tuple[int, int, int]] = set()
    if not raw or len(raw) < 8:
        return instance_ids, exact_tgis

    blobs: list[bytes] = [raw]

    # Sims 4 Tray files frequently wrap a Protobuf payload after an 8-byte `(type/ver, length)` header
    # or a 16-byte header, and some `.blueprint`/`.room` payloads contain a zlib-compressed stream.
    for hdr_off in (8, 12, 16):
        if len(raw) > hdr_off:
            if hdr_off == 8:
                _, plen = struct.unpack_from("<II", raw, 0)
                if 2 <= plen <= len(raw) - 8:
                    blobs.append(raw[8 : 8 + plen])
            blobs.append(raw[hdr_off:])

    # Detect embedded zlib stream headers (`78 9c`, `78 da`, `78 01`).
    for magic in (b"\x78\x9c", b"\x78\xda", b"\x78\x01"):
        zpos = raw.find(magic, 0, min(len(raw), 512))
        if zpos >= 0:
            try:
                decompressed = zlib.decompress(raw[zpos:])
                if decompressed:
                    blobs.append(decompressed)
            except zlib.error:
                pass

    seen_slices: set[tuple[int, bytes]] = set()
    for blob in blobs:
        sig = (len(blob), blob[:24])
        if sig in seen_slices:
            continue
        seen_slices.add(sig)
        _walk_protobuf_wire(
            blob,
            0,
            len(blob),
            instance_ids=instance_ids,
            exact_tgis=exact_tgis,
        )
        _scan_raw_tgi_triplets(
            blob,
            instance_ids=instance_ids,
            exact_tgis=exact_tgis,
        )

    return instance_ids, exact_tgis


def _resolve_tray_item_record(
    slug: str,
    *,
    paths: AppPaths,
) -> TrayItemRecord:
    index = _load_tray_index(paths)
    rec = index.get(slug.lower())
    if rec is None:
        for candidate in index.values():
            if candidate.slug.lower() == slug.lower():
                rec = candidate
                break
    if rec is None:
        raise LlamaPkgError(
            f"Tray item {slug!r} not found. Run `llamapkg tray scan` to discover in-game items."
        )
    return rec


def _resolve_tray_item_files(
    rec: TrayItemRecord,
    *,
    paths: AppPaths,
    tray_dir: Path,
) -> list[Path]:
    stage_dir = _tray_staging_root(paths) / rec.slug
    resolved: list[Path] = []
    for fname in rec.files:
        live = tray_dir / fname
        staged = stage_dir / fname
        if live.is_file():
            resolved.append(live)
        elif staged.is_file():
            resolved.append(staged)
    return resolved


def inspect_tray_cc(
    tray_slug: str,
    *,
    paths: AppPaths,
    db: Database,
    tray_dir: Path,
    mods_dir: Path,
    include_disabled: bool = False,
) -> TrayCCReport:
    """Inspect a Tray Household, Lot, or Room and match all used CC `.package` files in `Mods/`."""
    rec = _resolve_tray_item_record(tray_slug, paths=paths)
    tray_files = _resolve_tray_item_files(rec, paths=paths, tray_dir=tray_dir)

    kind = "Tray Item"
    creator: str | None = None
    for p in tray_files:
        if p.suffix.lower() == ".trayitem":
            _, k, cr, _ = read_trayitem_details(p)
            if k:
                kind = k
            if cr:
                creator = cr
            break
    if kind == "Tray Item":
        exts = {p.suffix.lower() for p in tray_files}
        if exts & {".householdbinary", ".hhi", ".sgi"}:
            kind = "Household"
        elif exts & {".blueprint", ".bpi"}:
            kind = "Lot"
        elif exts & {".room", ".rmi"}:
            kind = "Room"

    report = TrayCCReport(
        item=rec,
        kind=kind,
        creator=creator,
        tray_dir=tray_dir,
        mods_dir=mods_dir,
    )

    all_instances: set[int] = set()
    all_tgis: set[tuple[int, int, int]] = set()
    for p in tray_files:
        if p.suffix.lower() not in _REFERENCE_TRAY_EXTS:
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        report.scanned_tray_files += 1
        insts, tgis = extract_tray_cc_references(raw)
        all_instances.update(insts)
        all_tgis.update(tgis)

    report.extracted_reference_count = len(all_instances) + len(all_tgis)
    if not all_instances and not all_tgis:
        return report

    # Map Mods/-relative lowercase path -> owning ModRecord.
    all_mods = db.list_mods()
    owner_by_rel: dict[str, Any] = {}
    for mod in all_mods:
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = mod

    # Collect candidate `.package` files from live Mods/ (and optionally disabled staged mods).
    pkg_candidates: list[tuple[str, Path, Any | None, bool]] = []
    if mods_dir.is_dir():
        for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
            rpath = Path(root_str)
            for fname in sorted(filenames):
                if not fname.lower().endswith(".package"):
                    continue
                fpath = rpath / fname
                if fpath.is_symlink() and not fpath.exists():
                    continue
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(mods_dir).as_posix()
                owner = owner_by_rel.get(rel.lower())
                pkg_candidates.append(
                    (rel, fpath, owner, owner.enabled if owner is not None else True)
                )

    if include_disabled:
        for mod in all_mods:
            if mod.enabled:
                continue
            stage_dir = paths.staging_dir / mod.staging_path
            for mf in mod.files:
                if mf.file_type != "package":
                    continue
                sp = stage_dir / mf.rel_stage_path
                if sp.is_file():
                    pkg_candidates.append((f"[disabled] {mf.rel_mods_path}", sp, mod, False))

    matches: list[MatchedTrayCC] = []
    for rel, fpath, owner, is_enabled in pkg_candidates:
        try:
            idx = read_dbpf_index(fpath)
        except DbpfFormatError:
            continue
        report.scanned_mod_packages += 1

        type_counts: Counter[str] = Counter()
        matched_insts: list[str] = []
        matched_cnt = 0

        for rk in idx.resources:
            if rk.type_id not in TRAY_CC_RESOURCE_TYPES:
                continue
            exact_hit = (rk.type_id, rk.group_id, rk.instance_id) in all_tgis
            inst_hit = rk.instance_id >= MIN_LOOSE_INSTANCE_ID and rk.instance_id in all_instances
            if exact_hit or inst_hit:
                matched_cnt += 1
                type_counts[_type_label(rk.type_id)] += 1
                if len(matched_insts) < 8:
                    matched_insts.append(f"0x{rk.instance_id:016X}")

        if matched_cnt > 0:
            try:
                sz = fpath.stat().st_size
            except OSError:
                sz = 0
            matches.append(
                MatchedTrayCC(
                    rel_path=rel,
                    abs_path=fpath,
                    size_bytes=sz,
                    owner_slug=owner.slug if owner is not None else None,
                    owner_name=owner.name if owner is not None else None,
                    owner_enabled=is_enabled,
                    matched_resource_count=matched_cnt,
                    type_breakdown=dict(
                        sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
                    ),
                    sample_instances=matched_insts,
                )
            )

    matches.sort(key=lambda m: (-m.matched_resource_count, m.rel_path.lower()))
    report.matched_cc = matches
    return report


def export_tray_with_cc(
    tray_slug: str,
    output_zip: Path,
    *,
    paths: AppPaths,
    db: Database,
    tray_dir: Path,
    mods_dir: Path,
    include_cc: bool = True,
    selected_cc_paths: list[str] | None = None,
    include_disabled: bool = False,
) -> TrayExportResult:
    """Export a Tray item and its matched CC `.package` files into a shareable `.zip` archive."""
    report = inspect_tray_cc(
        tray_slug,
        paths=paths,
        db=db,
        tray_dir=tray_dir,
        mods_dir=mods_dir,
        include_disabled=include_disabled,
    )
    tray_files = _resolve_tray_item_files(report.item, paths=paths, tray_dir=tray_dir)
    if not tray_files:
        raise LlamaPkgError(f"No live or staged Tray files found for {report.item.slug!r}.")

    cc_to_export: list[MatchedTrayCC] = []
    if include_cc:
        if selected_cc_paths is not None:
            wanted = {p.lower() for p in selected_cc_paths}
            cc_to_export = [c for c in report.matched_cc if c.rel_path.lower() in wanted]
        else:
            cc_to_export = list(report.matched_cc)

    output_zip = output_zip.expanduser()
    if output_zip.suffix.lower() != ".zip":
        output_zip = output_zip.with_suffix(".zip")
    output_zip.parent.mkdir(parents=True, exist_ok=True)

    exported_tray: list[str] = []
    exported_cc: list[str] = []
    used_cc_names: set[str] = set()

    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for tf in tray_files:
            zf.write(tf, arcname=f"Tray/{tf.name}")
            exported_tray.append(tf.name)

        for cc in cc_to_export:
            if not cc.abs_path.is_file():
                continue
            clean_rel = cc.rel_path.removeprefix("[disabled] ").lstrip("/")
            arc_rel = clean_rel
            if arc_rel.lower() in used_cc_names:
                stem = Path(arc_rel).stem
                suf = Path(arc_rel).suffix
                arc_rel = f"{stem}_{len(used_cc_names)}{suf}"
            used_cc_names.add(arc_rel.lower())
            zf.write(cc.abs_path, arcname=f"Mods/{arc_rel}")
            exported_cc.append(arc_rel)

        readme_lines = [
            f"LlamaPkg Tray & CC Export — {report.item.name} ({report.kind})",
            "=" * 64,
            f"Slug:    {report.item.slug}",
            f"Type:    {report.kind}",
            f"Creator: {report.creator or 'Unknown'}",
            "",
            f"Included Tray Files ({len(exported_tray)}):",
            *[f"  - Tray/{f}" for f in exported_tray],
            "",
            f"Included Custom Content .package Files ({len(exported_cc)}):",
        ]
        if cc_to_export:
            for cc in cc_to_export:
                owner = cc.owner_slug or "unmanaged"
                bd = ", ".join(f"{cnt}x {t}" for t, cnt in cc.type_breakdown.items())
                readme_lines.append(f"  - Mods/{cc.rel_path} [{owner}] ({bd})")
        else:
            readme_lines.append("  (None included)")
        readme_lines.extend(
            [
                "",
                "How to Install:",
                "  1. Extract Tray/ files directly into: The Sims 4/Tray/",
                "  2. Extract Mods/ files into:          The Sims 4/Mods/",
                "  Or with LlamaPkg: `llamapkg tray add <this.zip>` and `llamapkg add <this.zip>`.",
            ]
        )
        zf.writestr("README-LlamaPkg.txt", "\n".join(readme_lines) + "\n")

    return TrayExportResult(
        output_zip=output_zip,
        item_slug=report.item.slug,
        item_name=report.item.name,
        tray_files_exported=exported_tray,
        cc_files_exported=exported_cc,
        total_size_bytes=output_zip.stat().st_size,
    )


def trash_matched_tray_cc(
    items: list[MatchedTrayCC],
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
) -> tuple[list[str], list[str]]:
    """Safely move selected matched CC mods/files (e.g. broken CAS CC) into recoverable Trash."""
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
    trashed_mods: list[str] = []
    trashed_files: list[str] = []
    seen_mods: set[str] = set()
    seen_paths: set[Path] = set()

    for item in items:
        if item.owner_slug:
            if item.owner_slug in seen_mods:
                continue
            seen_mods.add(item.owner_slug)
            if db.get_mod(item.owner_slug) is not None:
                manager.remove(item.owner_slug, permanent=False)
                trashed_mods.append(item.owner_slug)
        else:
            if item.abs_path in seen_paths or not item.abs_path.exists():
                continue
            seen_paths.add(item.abs_path)
            trash_unmanaged_mod_file(item.abs_path, mods_dir=mods_dir, paths=paths)
            trashed_files.append(item.rel_path)

    return trashed_mods, trashed_files
