# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Pure-Python Sims 4 DBPF 2.1 .package merger & 100% reversible CC Bundler.

Merges multiple pure-.package CC mods into a single fast-loading Sims 4 DBPF 2.1
`.package` file (preserving exact raw compressed/uncompressed resource payloads
verbatim) while keeping every constituent mod safely staged in LlamaPkg's staging
store so any bundle can be unmerged or rebuilt in one click without losing files.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import struct
import tempfile
from typing import Any

from llamapkg.archives import normalize_slug, parse_categories
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.dbpf import DBPF_HEADER_SIZE, DBPF_MAGIC, DbpfFormatError
from llamapkg.installer import LlamaPkgError, ModManager
from llamapkg.models import ModRecord

BUNDLE_SCHEMA_VERSION = 1
MAX_DBPF_CHUNK_OFFSET = 0xFFFFFFFF  # DBPF 2.1 index chunk_offset is uint32 (~4 GiB payload limit)
_DELETED_COMPRESSION_TYPE = 0xFFE0
_PACKAGE_MANIFEST_TYPE = 0x73E93EEB


class BundleError(LlamaPkgError):
    """Raised when creating, rebuilding, or unmerging a CC bundle fails."""


@dataclass(slots=True)
class DbpfRawEntry:
    """Raw resource entry parsed from a Sims 4 DBPF 2.1 `.package` index."""

    source_path: Path
    type_id: int
    group_id: int
    inst_hi: int
    inst_lo: int
    chunk_offset: int
    disk_size: int
    mem_size: int
    comp_type: int
    committed: int

    @property
    def tgi(self) -> tuple[int, int, int, int]:
        return (self.type_id, self.group_id, self.inst_hi, self.inst_lo)


@dataclass(slots=True)
class DbpfMergeStats:
    """Statistics produced by merging raw DBPF 2.1 `.package` files."""

    output_path: Path
    source_package_count: int
    total_input_resources: int
    written_resources: int
    overridden_resources: int
    skipped_deleted_resources: int
    source_total_bytes: int
    merged_size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["output_path"] = str(self.output_path)
        return data


@dataclass(slots=True)
class BundleManifest:
    """Reversible metadata manifest stored under `~/.local/share/llamapkg/bundles/`."""

    bundle_slug: str
    name: str
    member_slugs: list[str]
    member_was_enabled: dict[str, bool]
    created_at: str
    updated_at: str
    source_package_count: int = 0
    resource_count: int = 0
    overridden_resource_count: int = 0
    source_total_bytes: int = 0
    merged_size_bytes: int = 0
    categories: list[str] = field(default_factory=list)
    schema_version: int = BUNDLE_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "BundleManifest":
        raw_enabled = raw.get("member_was_enabled")
        enabled_map = (
            {str(k): bool(v) for k, v in raw_enabled.items()}
            if isinstance(raw_enabled, dict)
            else {}
        )
        members = [str(s) for s in (raw.get("member_slugs") or []) if str(s).strip()]
        return cls(
            schema_version=int(raw.get("schema_version", BUNDLE_SCHEMA_VERSION)),
            bundle_slug=normalize_slug(str(raw["bundle_slug"])),
            name=str(raw.get("name") or raw["bundle_slug"]),
            member_slugs=members,
            member_was_enabled=enabled_map,
            created_at=str(raw.get("created_at") or utc_now_iso()),
            updated_at=str(raw.get("updated_at") or utc_now_iso()),
            source_package_count=int(raw.get("source_package_count", 0)),
            resource_count=int(raw.get("resource_count", 0)),
            overridden_resource_count=int(raw.get("overridden_resource_count", 0)),
            source_total_bytes=int(raw.get("source_total_bytes", 0)),
            merged_size_bytes=int(raw.get("merged_size_bytes", 0)),
            categories=parse_categories(raw.get("categories")),
        )


@dataclass(slots=True)
class BundleCreateResult:
    """Result of creating or rebuilding a reversible CC bundle."""

    manifest: BundleManifest
    bundle_mod: ModRecord
    disabled_members: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.to_dict(),
            "bundle_mod": self.bundle_mod.to_dict(),
            "disabled_members": list(self.disabled_members),
        }


@dataclass(slots=True)
class BundleUnmergeResult:
    """Result of cleanly unmerging a CC bundle back to its individual staged mods."""

    bundle_slug: str
    restored_enabled_members: list[str] = field(default_factory=list)
    kept_disabled_members: list[str] = field(default_factory=list)
    missing_members: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_dbpf_raw_entries(path: Path) -> list[DbpfRawEntry]:
    """Parse all resource index records (offsets, sizes, compression flags) from a DBPF 2.1 file."""
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise DbpfFormatError(f"Cannot stat {path.name}: {exc}") from exc

    if file_size < DBPF_HEADER_SIZE:
        raise DbpfFormatError(
            f"{path.name} is too small to be a DBPF 2.1 .package ({file_size} bytes)."
        )

    try:
        with path.open("rb") as fh:
            header = fh.read(DBPF_HEADER_SIZE)
            if len(header) < DBPF_HEADER_SIZE or header[:4] != DBPF_MAGIC:
                raise DbpfFormatError(f"{path.name}: missing DBPF magic header.")

            major, minor = struct.unpack_from("<II", header, 4)
            if (major, minor) != (2, 1):
                raise DbpfFormatError(
                    f"{path.name}: DBPF {major}.{minor} is not a Sims 4 DBPF 2.1 package."
                )

            index_count = struct.unpack_from("<I", header, 36)[0]
            index_offset_v1 = struct.unpack_from("<I", header, 40)[0]
            index_size = struct.unpack_from("<I", header, 44)[0]
            index_offset_v2 = struct.unpack_from("<Q", header, 64)[0]
            index_offset = index_offset_v2 if index_offset_v2 != 0 else index_offset_v1

            if index_count == 0:
                return []

            if index_offset < DBPF_HEADER_SIZE or index_offset >= file_size:
                raise DbpfFormatError(
                    f"{path.name}: invalid DBPF index offset {index_offset} (file size {file_size})."
                )
            read_len = index_size if index_size > 0 else (file_size - index_offset)
            if index_offset + read_len > file_size:
                raise DbpfFormatError(f"{path.name}: DBPF index table exceeds file size.")

            fh.seek(index_offset)
            buf = fh.read(read_len)
    except OSError as exc:
        raise DbpfFormatError(f"{path.name}: I/O error reading DBPF index: {exc}") from exc

    pos = 0
    buf_len = len(buf)
    if pos + 4 > buf_len:
        raise DbpfFormatError(f"{path.name}: truncated DBPF index flags.")

    (flags,) = struct.unpack_from("<I", buf, pos)
    pos += 4

    const_type = const_group = const_inst_hi = None
    if flags & 0x1:
        if pos + 4 > buf_len:
            raise DbpfFormatError(f"{path.name}: truncated constant type.")
        (const_type,) = struct.unpack_from("<I", buf, pos)
        pos += 4
    if flags & 0x2:
        if pos + 4 > buf_len:
            raise DbpfFormatError(f"{path.name}: truncated constant group.")
        (const_group,) = struct.unpack_from("<I", buf, pos)
        pos += 4
    if flags & 0x4:
        if pos + 4 > buf_len:
            raise DbpfFormatError(f"{path.name}: truncated constant instance_hi.")
        (const_inst_hi,) = struct.unpack_from("<I", buf, pos)
        pos += 4

    entries: list[DbpfRawEntry] = []
    for idx in range(index_count):
        if const_type is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"{path.name}: truncated entry #{idx} type.")
            (res_type,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            res_type = const_type

        if const_group is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"{path.name}: truncated entry #{idx} group.")
            (res_group,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            res_group = const_group

        if const_inst_hi is None:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"{path.name}: truncated entry #{idx} inst_hi.")
            (inst_hi,) = struct.unpack_from("<I", buf, pos)
            pos += 4
        else:
            inst_hi = const_inst_hi

        if pos + 16 > buf_len:
            raise DbpfFormatError(f"{path.name}: truncated entry #{idx} fixed fields.")
        inst_lo, chunk_offset, file_size_raw, mem_size = struct.unpack_from("<IIII", buf, pos)
        pos += 16

        disk_size = file_size_raw & 0x7FFFFFFF
        comp_type = 0
        committed = 1
        if file_size_raw & 0x80000000:
            if pos + 4 > buf_len:
                raise DbpfFormatError(f"{path.name}: truncated entry #{idx} extended flags.")
            comp_type, committed = struct.unpack_from("<HH", buf, pos)
            pos += 4

        if chunk_offset < DBPF_HEADER_SIZE or chunk_offset + disk_size > file_size:
            raise DbpfFormatError(
                f"{path.name}: entry #{idx} payload out of bounds "
                f"(offset={chunk_offset}, size={disk_size}, file={file_size})."
            )

        entries.append(
            DbpfRawEntry(
                source_path=path,
                type_id=res_type,
                group_id=res_group,
                inst_hi=inst_hi,
                inst_lo=inst_lo,
                chunk_offset=chunk_offset,
                disk_size=disk_size,
                mem_size=mem_size,
                comp_type=comp_type,
                committed=committed,
            )
        )
    return entries


def merge_dbpf_packages(
    source_packages: list[Path],
    output_path: Path,
    *,
    skip_manifests: bool = True,
) -> DbpfMergeStats:
    """Losslessly merge multiple DBPF 2.1 `.package` files into one Sims 4 `.package`.

    Input order is respected: later packages override earlier packages when two files
    define an identical `(Type, Group, Instance)` resource key.
    """
    if not source_packages:
        raise BundleError("At least one .package file is required to merge.")

    deduped: dict[tuple[int, int, int, int], DbpfRawEntry] = {}
    total_input = 0
    overridden = 0
    skipped_deleted = 0
    source_total_bytes = 0

    for pkg_path in source_packages:
        try:
            source_total_bytes += pkg_path.stat().st_size
        except OSError as exc:
            raise BundleError(f"Missing source package {pkg_path}: {exc}") from exc

        try:
            raw_entries = read_dbpf_raw_entries(pkg_path)
        except DbpfFormatError as exc:
            raise BundleError(f"Cannot merge corrupt/non-Sims-4 package: {exc}") from exc

        for entry in raw_entries:
            total_input += 1
            if entry.comp_type == _DELETED_COMPRESSION_TYPE:
                skipped_deleted += 1
                continue
            if skip_manifests and entry.type_id == _PACKAGE_MANIFEST_TYPE:
                continue
            key = entry.tgi
            if key in deduped:
                overridden += 1
            deduped[key] = entry

    ordered_entries = list(deduped.values())
    total_payload_bytes = sum(e.disk_size for e in ordered_entries)
    if DBPF_HEADER_SIZE + total_payload_bytes > MAX_DBPF_CHUNK_OFFSET:
        raise BundleError(
            "Merged .package payload would exceed the 4 GiB DBPF 2.1 32-bit chunk offset limit. "
            "Split your CC into two smaller bundles instead."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".merge-", suffix=".package", dir=output_path.parent)
    tmp_path = Path(tmp_name)

    try:
        with os.fdopen(fd, "wb") as out:
            # Reserve 96-byte DBPF 2.1 header placeholder.
            out.write(b"\x00" * DBPF_HEADER_SIZE)

            # Group file handles per source_path to minimize open/close churn while streaming verbatim.
            written_meta: list[tuple[DbpfRawEntry, int]] = []
            by_source: dict[Path, list[DbpfRawEntry]] = {}
            for entry in ordered_entries:
                by_source.setdefault(entry.source_path, []).append(entry)

            for src_path, src_entries in by_source.items():
                with src_path.open("rb") as src_fh:
                    for entry in src_entries:
                        new_offset = out.tell()
                        src_fh.seek(entry.chunk_offset)
                        remaining = entry.disk_size
                        while remaining > 0:
                            chunk = src_fh.read(min(remaining, 1024 * 1024))
                            if not chunk:
                                raise BundleError(
                                    f"Unexpected EOF reading resource from {src_path.name}."
                                )
                            out.write(chunk)
                            remaining -= len(chunk)
                        written_meta.append((entry, new_offset))

            index_offset = out.tell()
            index_buf = bytearray()
            index_buf.extend(struct.pack("<I", 0))  # flags = 0 (no constant fields)
            for entry, new_offset in written_meta:
                size_with_ext = (entry.disk_size & 0x7FFFFFFF) | 0x80000000
                index_buf.extend(
                    struct.pack(
                        "<IIIIIIIHH",
                        entry.type_id,
                        entry.group_id,
                        entry.inst_hi,
                        entry.inst_lo,
                        new_offset,
                        size_with_ext,
                        entry.mem_size,
                        entry.comp_type,
                        entry.committed,
                    )
                )
            out.write(index_buf)
            index_size = len(index_buf)

            # Finalize 96-byte DBPF 2.1 header.
            header = bytearray(DBPF_HEADER_SIZE)
            header[0:4] = DBPF_MAGIC
            struct.pack_into("<II", header, 4, 2, 1)  # DBPF 2.1 (The Sims 4)
            struct.pack_into("<I", header, 36, len(written_meta))  # index_count
            struct.pack_into("<I", header, 40, 0)  # legacy index offset unused in 2.1
            struct.pack_into("<I", header, 44, index_size)  # index_size
            struct.pack_into("<I", header, 60, 3)  # index_minor = 3 (Sims 4 standard)
            struct.pack_into("<Q", header, 64, index_offset)  # 64-bit index_offset
            out.seek(0)
            out.write(header)

        os.replace(tmp_path, output_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return DbpfMergeStats(
        output_path=output_path,
        source_package_count=len(source_packages),
        total_input_resources=total_input,
        written_resources=len(ordered_entries),
        overridden_resources=overridden,
        skipped_deleted_resources=skipped_deleted,
        source_total_bytes=source_total_bytes,
        merged_size_bytes=output_path.stat().st_size,
    )


def _bundle_manifest_path(paths: AppPaths, bundle_slug: str) -> Path:
    return paths.bundles_dir / f"{normalize_slug(bundle_slug)}.json"


def _write_manifest(paths: AppPaths, manifest: BundleManifest) -> Path:
    paths.bundles_dir.mkdir(parents=True, exist_ok=True)
    target = _bundle_manifest_path(paths, manifest.bundle_slug)
    fd, tmp_name = tempfile.mkstemp(prefix=".bundle-", suffix=".json", dir=paths.bundles_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(manifest.to_dict(), fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def list_cc_bundles(paths: AppPaths) -> list[BundleManifest]:
    """List all reversible CC bundle manifests sorted by name."""
    if not paths.bundles_dir.is_dir():
        return []
    items: list[BundleManifest] = []
    for path in sorted(paths.bundles_dir.glob("*.json"), key=lambda p: p.name.lower()):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            items.append(BundleManifest.from_dict(raw))
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            continue
    return items


def load_cc_bundle(paths: AppPaths, bundle_slug: str) -> BundleManifest:
    path = _bundle_manifest_path(paths, bundle_slug)
    if not path.is_file():
        raise BundleError(f"CC bundle {bundle_slug!r} does not exist.")
    try:
        return BundleManifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        raise BundleError(f"Failed to read bundle manifest {path}: {exc}") from exc


def list_bundle_eligible_mods(db: Database, paths: AppPaths) -> list[ModRecord]:
    """Return installed pure-.package CC mods eligible to be merged into a new bundle."""
    active_members: set[str] = set()
    for bm in list_cc_bundles(paths):
        active_members.update(s.lower() for s in bm.member_slugs)

    eligible: list[ModRecord] = []
    for mod in db.list_mods():
        if mod.source_provider == "bundle":
            continue
        if mod.slug.lower() in active_members:
            continue
        has_script = any(f.file_type == "ts4script" for f in mod.files)
        has_pkg = any(f.file_type == "package" for f in mod.files)
        if has_pkg and not has_script:
            eligible.append(mod)
    return eligible


def _validate_and_collect_members(
    member_slugs: list[str],
    *,
    db: Database,
    paths: AppPaths,
    exclude_bundle_slug: str | None = None,
) -> tuple[list[ModRecord], list[Path]]:
    ordered_slugs = list(dict.fromkeys(normalize_slug(s) for s in member_slugs if str(s).strip()))
    if len(ordered_slugs) < 2:
        raise BundleError("Select at least 2 pure-.package CC mods to merge into a bundle.")

    existing_bundles = list_cc_bundles(paths)
    already_bundled: dict[str, str] = {}
    for bm in existing_bundles:
        if exclude_bundle_slug and bm.bundle_slug == normalize_slug(exclude_bundle_slug):
            continue
        for ms in bm.member_slugs:
            already_bundled[ms.lower()] = bm.bundle_slug

    members: list[ModRecord] = []
    script_offenders: list[str] = []
    for slug in ordered_slugs:
        mod = db.get_mod(slug)
        if mod is None:
            raise BundleError(f"Mod {slug!r} is not installed.")
        if mod.source_provider == "bundle":
            raise BundleError(
                f"Mod {mod.slug!r} is already a CC bundle (nested bundles are not allowed)."
            )
        if mod.slug.lower() in already_bundled:
            raise BundleError(
                f"Mod {mod.slug!r} is already inside bundle {already_bundled[mod.slug.lower()]!r}. "
                "Unmerge that bundle first."
            )
        if any(f.file_type == "ts4script" for f in mod.files):
            script_offenders.append(mod.slug)
            continue
        if not any(f.file_type == "package" for f in mod.files):
            raise BundleError(f"Mod {mod.slug!r} has no .package files to merge.")
        members.append(mod)

    if script_offenders:
        raise BundleError(
            "Script mods (.ts4script) cannot be merged into .package bundles: "
            + ", ".join(script_offenders)
            + ". Only pure-.package CC mods are safe to merge."
        )

    # Sort members ascending by load_priority, then slug, so higher-priority mods override lower ones!
    members.sort(key=lambda m: (m.load_priority, m.slug.lower()))

    pkg_paths: list[Path] = []
    for mod in members:
        stage_root = paths.staging_dir / mod.staging_path
        for mf in sorted(mod.files, key=lambda f: f.rel_mods_path.lower()):
            if mf.file_type != "package":
                continue
            sp = stage_root / mf.rel_stage_path
            if not sp.is_file():
                raise BundleError(
                    f"Missing staged .package file for {mod.slug!r}: {sp}"
                )
            pkg_paths.append(sp)

    if not pkg_paths:
        raise BundleError("No staged .package files found in the selected mods.")
    return members, pkg_paths


def create_cc_bundle(
    name: str,
    member_slugs: list[str],
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    categories: list[str] | str | None = None,
    replace: bool = False,
) -> BundleCreateResult:
    """Merge pure-.package CC mods into a reversible managed bundle and disable individual copies."""
    clean_name = name.strip()
    if not clean_name:
        raise BundleError("Bundle name cannot be empty.")
    bundle_slug = normalize_slug(clean_name)
    if not bundle_slug:
        raise BundleError(f"Invalid bundle name: {name!r}.")

    existing_mod = db.get_mod(bundle_slug)
    existing_manifest_path = _bundle_manifest_path(paths, bundle_slug)
    if (existing_mod is not None or existing_manifest_path.is_file()) and not replace:
        raise BundleError(
            f"A mod or bundle named {bundle_slug!r} already exists. "
            "Choose a different name or pass replace=True / use `rebuild`."
        )

    prev_enabled_map: dict[str, bool] = {}
    prev_created_at: str | None = None
    if replace and existing_manifest_path.is_file():
        try:
            old_m = load_cc_bundle(paths, bundle_slug)
            prev_enabled_map = dict(old_m.member_was_enabled)
            prev_created_at = old_m.created_at
        except BundleError:
            pass

    members, pkg_paths = _validate_and_collect_members(
        member_slugs,
        db=db,
        paths=paths,
        exclude_bundle_slug=bundle_slug if replace else None,
    )

    member_was_enabled = {
        m.slug: prev_enabled_map.get(m.slug, m.enabled) for m in members
    }

    paths.ensure_dirs()
    with tempfile.TemporaryDirectory(prefix="llamapkg-bundle-") as tmp:
        merged_pkg = Path(tmp) / f"{bundle_slug}.package"
        stats = merge_dbpf_packages(pkg_paths, merged_pkg)

        # Inherit common categories or use caller-specified categories
        resolved_cats = parse_categories(categories) if categories is not None else []
        if not resolved_cats:
            shared = sorted({c for m in members for c in m.categories})
            resolved_cats = shared[:3] if shared else ["cc-bundle"]

        manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
        now = utc_now_iso()
        manifest = BundleManifest(
            bundle_slug=bundle_slug,
            name=clean_name,
            member_slugs=[m.slug for m in members],
            member_was_enabled=member_was_enabled,
            created_at=prev_created_at or now,
            updated_at=now,
            source_package_count=stats.source_package_count,
            resource_count=stats.written_resources,
            overridden_resource_count=stats.overridden_resources,
            source_total_bytes=stats.source_total_bytes,
            merged_size_bytes=stats.merged_size_bytes,
            categories=resolved_cats,
        )

        # Disable enabled member mods first so Mods/ has zero duplicate resources with the new bundle.
        disabled_members: list[str] = []
        for m in members:
            if m.enabled:
                manager.disable(m.slug)
                disabled_members.append(m.slug)

        try:
            rep = manager.add(
                merged_pkg,
                slug=bundle_slug,
                display_name=clean_name,
                version=f"bundle-{len(members)}mods",
                enabled=True,
                replace=replace,
                source_provider="bundle",
                source_id=bundle_slug,
                source_meta={
                    "is_cc_bundle": True,
                    "member_slugs": list(manifest.member_slugs),
                    "source_package_count": stats.source_package_count,
                    "resource_count": stats.written_resources,
                },
                categories=resolved_cats,
                notes=(
                    f"Reversible CC bundle merging {len(members)} mod(s) "
                    f"({stats.source_package_count} .package, {stats.written_resources} resources): "
                    + ", ".join(manifest.member_slugs[:8])
                    + ("..." if len(manifest.member_slugs) > 8 else "")
                ),
            )
            _write_manifest(paths, manifest)
        except Exception:
            # Roll back: re-enable any members we disabled so nothing is left broken!
            for slug in disabled_members:
                try:
                    manager.enable(slug)
                except Exception:
                    pass
            raise

    return BundleCreateResult(
        manifest=manifest,
        bundle_mod=rep.mod,
        disabled_members=disabled_members,
    )


def rebuild_cc_bundle(
    bundle_slug: str,
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
) -> BundleCreateResult:
    """Re-merge an existing CC bundle from its members' latest staged `.package` files."""
    manifest = load_cc_bundle(paths, bundle_slug)
    return create_cc_bundle(
        manifest.name,
        manifest.member_slugs,
        paths=paths,
        config=config,
        db=db,
        mods_dir=mods_dir,
        categories=manifest.categories,
        replace=True,
    )


def unmerge_cc_bundle(
    bundle_slug: str,
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
) -> BundleUnmergeResult:
    """Reverse a CC bundle: remove merged .package and restore original individual mod symlinks."""
    manifest = load_cc_bundle(paths, bundle_slug)
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

    if db.get_mod(manifest.bundle_slug) is not None:
        # Remove the generated merged artifact cleanly (members remain intact in staging!).
        manager.remove(manifest.bundle_slug, permanent=True)

    restored_enabled: list[str] = []
    kept_disabled: list[str] = []
    missing: list[str] = []

    for slug in manifest.member_slugs:
        mod = db.get_mod(slug)
        if mod is None:
            missing.append(slug)
            continue
        should_enable = manifest.member_was_enabled.get(slug, True)
        if should_enable:
            if not mod.enabled:
                manager.enable(mod.slug)
            restored_enabled.append(mod.slug)
        else:
            kept_disabled.append(mod.slug)

    manifest_path = _bundle_manifest_path(paths, manifest.bundle_slug)
    manifest_path.unlink(missing_ok=True)

    return BundleUnmergeResult(
        bundle_slug=manifest.bundle_slug,
        restored_enabled_members=restored_enabled,
        kept_disabled_members=kept_disabled,
        missing_members=missing,
    )
