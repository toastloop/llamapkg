# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Pure-Python Sims 4 CAS CC Scanner: Missing-Mesh & Required-Pack Warnings.

Inspects `CASP (0x034AEECB)` resources inside `.package` files in `Mods/`:
1. Parses the CASP binary header (`version`, `tgiOffset`, `part_name`) and its
   embedded TGI reference table (`8 + tgiOffset`) to extract referenced
   `GEOM (0x015A1849)` 3D meshes and EA pack group references.
2. Flags **Missing Custom Meshes** (`MISSING_CAS_MESH`) when a CAS recolor
   references a custom CC `GEOM` (`group & 0x80000000 != 0`) that is absent from
   all enabled `.package` files in `Mods/` — and detects if the missing mesh is
   actually sitting inside one of the user's disabled staged mods!
3. Flags **Required Pack Warnings**:
   - `REQUIRED_PACK_DISABLED`: CAS CC depends on a pack currently disabled in
     LlamaPkg's Pack Disabler (`-disablepacks:...`).
   - `REQUIRED_PACK_MISSING`: CAS CC depends on a pack not present in the
     detected Sims 4 installation directory.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import struct
from typing import Any
import zlib

from llamapkg.bundler import DbpfRawEntry, read_dbpf_raw_entries
from llamapkg.config import AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import GEOM_RESOURCE_TYPE, DbpfFormatError
from llamapkg.packs import (
    detect_installed_packs,
    format_pack_label,
    load_disabled_packs,
    pack_code_from_id,
)

CASP_RESOURCE_TYPE = 0x034AEECB
_CUSTOM_CONTENT_GROUP_BIT = 0x80000000
MAX_CASP_PAYLOAD_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap per CASP entry


@dataclass(slots=True)
class ParsedCaspInfo:
    """Extracted mesh and pack metadata from a single Sims 4 CASP (`0x034AEECB`) resource."""

    version: int
    part_name: str
    casp_group: int
    casp_instance: int
    referenced_geoms: list[tuple[int, int]] = field(default_factory=list)  # (group_id, instance_id)
    required_packs: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CasCCIssue:
    """A single missing-mesh or required-pack warning for a CAS `.package` file."""

    code: str  # "MISSING_CAS_MESH" | "REQUIRED_PACK_DISABLED" | "REQUIRED_PACK_MISSING"
    severity: str  # "error" | "warn"
    rel_path: str
    abs_path: Path
    owner_slug: str | None
    part_names: list[str] = field(default_factory=list)
    missing_geom_instances: list[str] = field(default_factory=list)
    found_in_disabled_mods: list[str] = field(default_factory=list)
    required_packs: list[str] = field(default_factory=list)
    title: str = ""
    detail: str = ""
    hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["abs_path"] = str(self.abs_path)
        return data


@dataclass(slots=True)
class CasCCScanReport:
    """Summary of scanning `Mods/` for missing CAS meshes and required-pack warnings."""

    mods_dir: Path
    scanned_packages: int = 0
    scanned_casps: int = 0
    indexed_geoms: int = 0
    disabled_packs: list[str] = field(default_factory=list)
    installed_packs_detected: bool = False
    issues: list[CasCCIssue] = field(default_factory=list)

    @property
    def missing_mesh_count(self) -> int:
        return sum(1 for i in self.issues if i.code == "MISSING_CAS_MESH")

    @property
    def pack_warning_count(self) -> int:
        return sum(
            1
            for i in self.issues
            if i.code in {"REQUIRED_PACK_DISABLED", "REQUIRED_PACK_MISSING"}
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "scanned_packages": self.scanned_packages,
            "scanned_casps": self.scanned_casps,
            "indexed_geoms": self.indexed_geoms,
            "disabled_packs": list(self.disabled_packs),
            "installed_packs_detected": self.installed_packs_detected,
            "missing_mesh_count": self.missing_mesh_count,
            "pack_warning_count": self.pack_warning_count,
            "issues": [i.to_dict() for i in self.issues],
        }


def _read_7bit_len(buf: bytes, pos: int) -> tuple[int, int] | None:
    result = 0
    shift = 0
    end = len(buf)
    while pos < end and shift < 35:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    return None


def _pack_code_from_group(group_id: int) -> str | None:
    """Extract official EA DLC Pack code from a DBPF Group ID's pack nibble (`(group >> 16) & 0x0FFF`)."""
    # Only interpret EA pack bits on non-custom groups OR explicit pack-tagged CASP groups.
    raw_pack = (group_id >> 16) & 0x0FFF
    if raw_pack == 0:
        return None
    return pack_code_from_id(raw_pack)


def _decompress_entry_payload(fh: Any, entry: DbpfRawEntry) -> bytes | None:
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


def parse_casp_payload(
    data: bytes,
    *,
    casp_group: int = 0,
    casp_instance: int = 0,
) -> ParsedCaspInfo | None:
    """Parse a Sims 4 CASP (`0x034AEECB`) binary payload for its part name, GEOM meshes, and pack refs."""
    n = len(data)
    if n < 16:
        return None

    version, tgi_offset, _preset_count = struct.unpack_from("<III", data, 0)
    # Valid Sims 4 CASP versions span 0x18 (~24) through 0x40+ (~64).
    if version < 0x10 or version > 0x80:
        return None

    tgi_start = 8 + tgi_offset
    if tgi_start < 12 or tgi_start >= n:
        return None

    # Best-effort decode of the UTF-16BE .NET-prefixed part name starting at byte 12.
    part_name = ""
    len_res = _read_7bit_len(data, 12)
    if len_res is not None:
        byte_len, str_pos = len_res
        if 2 <= byte_len <= 512 and byte_len % 2 == 0 and str_pos + byte_len <= tgi_start:
            try:
                decoded = data[str_pos : str_pos + byte_len].decode("utf-16-be").strip("\x00 ")
                if decoded and all(ch.isprintable() for ch in decoded):
                    part_name = decoded
            except UnicodeDecodeError:
                part_name = ""

    # TGI table at `8 + tgi_offset`: 1-byte count followed by count * 16-byte entries.
    tgi_count = data[tgi_start]
    table_pos = tgi_start + 1
    if tgi_count == 0 or table_pos + tgi_count * 16 > n:
        return ParsedCaspInfo(
            version=version,
            part_name=part_name,
            casp_group=casp_group,
            casp_instance=casp_instance,
        )

    geoms: list[tuple[int, int]] = []
    packs: set[str] = set()

    # Check CASP resource's own group ID for EA pack tags.
    own_pack = _pack_code_from_group(casp_group)
    if own_pack:
        packs.add(own_pack)

    # Standard Sims 4 CASP TGI block stores entries in IGT order: (instance:u64, group:u32, type:u32),
    # while some tools write TGI order: (type:u32, group:u32, instance:u64). Support both cleanly!
    for idx in range(tgi_count):
        off = table_pos + idx * 16
        inst_igt, grp_igt, type_igt = struct.unpack_from("<QII", data, off)
        type_tgi, grp_tgi, inst_tgi = struct.unpack_from("<IIQ", data, off)

        if type_igt == GEOM_RESOURCE_TYPE:
            if inst_igt != 0:
                geoms.append((grp_igt, inst_igt))
                if (grp_igt & _CUSTOM_CONTENT_GROUP_BIT) == 0:
                    pk = _pack_code_from_group(grp_igt)
                    if pk:
                        packs.add(pk)
        elif type_tgi == GEOM_RESOURCE_TYPE:
            if inst_tgi != 0:
                geoms.append((grp_tgi, inst_tgi))
                if (grp_tgi & _CUSTOM_CONTENT_GROUP_BIT) == 0:
                    pk = _pack_code_from_group(grp_tgi)
                    if pk:
                        packs.add(pk)
        else:
            # Also detect EA pack references on non-GEOM linked resources (e.g. EA swatch/region/texture)
            for cand_type, cand_grp in ((type_igt, grp_igt), (type_tgi, grp_tgi)):
                if cand_type in {0x00B2D882, 0x3453CF95, 0xAC16FBEC, 0x062C8204}:
                    if (cand_grp & _CUSTOM_CONTENT_GROUP_BIT) == 0:
                        pk = _pack_code_from_group(cand_grp)
                        if pk:
                            packs.add(pk)

    return ParsedCaspInfo(
        version=version,
        part_name=part_name,
        casp_group=casp_group,
        casp_instance=casp_instance,
        referenced_geoms=geoms,
        required_packs=sorted(packs),
    )


def scan_cas_cc_dependencies(
    mods_dir: Path,
    *,
    db: Database,
    paths: AppPaths,
    installed_packs: set[str] | None = None,
    game_install_dir: Path | None = None,
) -> CasCCScanReport:
    """Scan all `.package` files in `Mods/` for missing custom CAS meshes and required-pack warnings."""
    mods_dir = mods_dir.expanduser()
    disabled_packs_list = load_disabled_packs(paths)
    disabled_packs = set(disabled_packs_list)
    resolved_installed = (
        set(installed_packs)
        if installed_packs is not None
        else detect_installed_packs(game_install_dir)
    )

    report = CasCCScanReport(
        mods_dir=mods_dir,
        disabled_packs=disabled_packs_list,
        installed_packs_detected=resolved_installed is not None,
    )
    if not mods_dir.is_dir():
        return report

    all_mods = db.list_mods()
    owner_by_rel: dict[str, str] = {}
    for mod in all_mods:
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = mod.slug

    # Index GEOMs inside disabled staged mods so we can point users straight to a disabled mesh!
    disabled_geom_owners: dict[int, set[str]] = {}
    for mod in all_mods:
        if mod.enabled:
            continue
        stage_dir = paths.staging_dir / mod.staging_path
        for mf in mod.files:
            if mf.file_type != "package":
                continue
            sp = stage_dir / mf.rel_stage_path
            if not sp.is_file():
                continue
            try:
                raw_entries = read_dbpf_raw_entries(sp)
            except DbpfFormatError:
                continue
            for e in raw_entries:
                if e.type_id == GEOM_RESOURCE_TYPE:
                    inst = (e.inst_hi << 32) | e.inst_lo
                    disabled_geom_owners.setdefault(inst, set()).add(mod.slug)

    # Pass 1: Collect all live `.package` DBPF entries & index every available GEOM in Mods/.
    pkg_entries: list[tuple[str, Path, str | None, list[DbpfRawEntry]]] = []
    installed_geom_instances: set[int] = set()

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
            try:
                entries = read_dbpf_raw_entries(fpath)
            except DbpfFormatError:
                continue
            report.scanned_packages += 1
            rel = fpath.relative_to(mods_dir).as_posix()
            owner = owner_by_rel.get(rel.lower())
            pkg_entries.append((rel, fpath, owner, entries))
            for e in entries:
                if e.type_id == GEOM_RESOURCE_TYPE:
                    installed_geom_instances.add((e.inst_hi << 32) | e.inst_lo)

    report.indexed_geoms = len(installed_geom_instances)

    # Pass 2: Parse CASP resources in each `.package` and validate custom meshes & required packs.
    for rel, fpath, owner, entries in pkg_entries:
        casp_entries = [e for e in entries if e.type_id == CASP_RESOURCE_TYPE]
        if not casp_entries:
            continue

        missing_geoms: set[int] = set()
        disabled_mesh_mods: set[str] = set()
        disabled_pack_hits: set[str] = set()
        missing_pack_hits: set[str] = set()
        part_names: list[str] = []

        try:
            with fpath.open("rb") as fh:
                for ce in casp_entries:
                    payload = _decompress_entry_payload(fh, ce)
                    if payload is None:
                        continue
                    casp_inst = (ce.inst_hi << 32) | ce.inst_lo
                    parsed = parse_casp_payload(
                        payload, casp_group=ce.group_id, casp_instance=casp_inst
                    )
                    if parsed is None:
                        continue
                    report.scanned_casps += 1
                    if parsed.part_name and parsed.part_name not in part_names and len(part_names) < 5:
                        part_names.append(parsed.part_name)

                    # 1. Missing custom mesh check (custom GEOMs have bit 31 set on group_id).
                    for g_group, g_inst in parsed.referenced_geoms:
                        if (g_group & _CUSTOM_CONTENT_GROUP_BIT) == 0:
                            continue
                        if g_inst not in installed_geom_instances:
                            missing_geoms.add(g_inst)
                            if g_inst in disabled_geom_owners:
                                disabled_mesh_mods.update(disabled_geom_owners[g_inst])

                    # 2. Required Pack check (against Pack Disabler & detected game install).
                    for pcode in parsed.required_packs:
                        if pcode in disabled_packs:
                            disabled_pack_hits.add(pcode)
                        elif resolved_installed is not None and pcode not in resolved_installed:
                            missing_pack_hits.add(pcode)
        except OSError:
            continue

        if missing_geoms:
            inst_strs = [f"0x{i:016X}" for i in sorted(missing_geoms)[:8]]
            part_preview = f" ({', '.join(part_names[:2])})" if part_names else ""
            if disabled_mesh_mods:
                mods_txt = ", ".join(sorted(disabled_mesh_mods))
                detail = (
                    f"Recolor{part_preview} references {len(missing_geoms)} missing custom mesh GEOM(s), "
                    f"which are present in disabled mod(s): {mods_txt}."
                )
                hint = f"Re-enable {mods_txt} (e.g. `llamapkg enable {sorted(disabled_mesh_mods)[0]}`)."
            else:
                detail = (
                    f"Recolor{part_preview} references {len(missing_geoms)} custom mesh GEOM(s) "
                    f"not found in Mods/ ({', '.join(inst_strs[:3])}). Sims wearing this CC may appear invisible."
                )
                hint = "Download and install the original creator's required mesh .package, or remove this recolor."
            report.issues.append(
                CasCCIssue(
                    code="MISSING_CAS_MESH",
                    severity="error",
                    rel_path=rel,
                    abs_path=fpath,
                    owner_slug=owner,
                    part_names=part_names,
                    missing_geom_instances=inst_strs,
                    found_in_disabled_mods=sorted(disabled_mesh_mods),
                    title=f"Missing custom mesh for CAS CC: {rel}",
                    detail=detail,
                    hint=hint,
                )
            )

        if disabled_pack_hits:
            sorted_packs = sorted(disabled_pack_hits)
            labels = ", ".join(format_pack_label(p) for p in sorted_packs)
            report.issues.append(
                CasCCIssue(
                    code="REQUIRED_PACK_DISABLED",
                    severity="warn",
                    rel_path=rel,
                    abs_path=fpath,
                    owner_slug=owner,
                    part_names=part_names,
                    required_packs=sorted_packs,
                    title=f"CAS CC requires disabled pack(s): {', '.join(sorted_packs)}",
                    detail=f"{rel} references assets from {labels}, currently disabled via -disablepacks.",
                    hint=f"Re-enable {', '.join(sorted_packs)} in Pack Disabler or disable this CC.",
                )
            )

        if missing_pack_hits:
            sorted_packs = sorted(missing_pack_hits)
            labels = ", ".join(format_pack_label(p) for p in sorted_packs)
            report.issues.append(
                CasCCIssue(
                    code="REQUIRED_PACK_MISSING",
                    severity="warn",
                    rel_path=rel,
                    abs_path=fpath,
                    owner_slug=owner,
                    part_names=part_names,
                    required_packs=sorted_packs,
                    title=f"CAS CC requires unowned/missing pack(s): {', '.join(sorted_packs)}",
                    detail=f"{rel} references assets from {labels}, not detected in your Sims 4 installation.",
                    hint="Install the required pack or remove this pack-dependent CC.",
                )
            )

    report.issues.sort(
        key=lambda i: (0 if i.severity == "error" else 1, i.code, i.rel_path.lower())
    )
    return report
