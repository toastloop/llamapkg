# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Duplicate mod/CC file detector (exact SHA-256 + same-filename collisions) and safe Trash cleanup."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any

from llamapkg.archives import classify_file, sha256_file
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.models import ModRecord
from llamapkg.trash import trash_unmanaged_mod_file


@dataclass(slots=True)
class DuplicateEntry:
    """A single file participating in a duplicate content or duplicate filename group."""

    rel_path: str
    abs_path: Path
    filename: str
    size_bytes: int
    sha256: str
    owner_slug: str | None = None
    owner_enabled: bool | None = None
    owner_provider: str | None = None
    recommended_keep: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "abs_path": str(self.abs_path),
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "owner_slug": self.owner_slug,
            "owner_enabled": self.owner_enabled,
            "owner_provider": self.owner_provider,
            "recommended_keep": self.recommended_keep,
        }


@dataclass(slots=True)
class DuplicateGroup:
    """Two or more files sharing identical SHA-256 content or identical lowercase filenames."""

    group_id: str
    kind: str  # "exact" | "filename"
    key: str
    entries: list[DuplicateEntry] = field(default_factory=list)

    @property
    def total_size_bytes(self) -> int:
        return sum(e.size_bytes for e in self.entries)

    @property
    def reclaimable_bytes(self) -> int:
        return sum(e.size_bytes for e in self.entries if not e.recommended_keep)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "kind": self.kind,
            "key": self.key,
            "total_size_bytes": self.total_size_bytes,
            "reclaimable_bytes": self.reclaimable_bytes,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass(slots=True)
class DuplicateReport:
    """Full duplicate file scan summary across Sims 4 Mods/ (and optional disabled staged mods)."""

    mods_dir: Path
    scanned_files: int = 0
    exact_groups: list[DuplicateGroup] = field(default_factory=list)
    filename_groups: list[DuplicateGroup] = field(default_factory=list)

    @property
    def total_reclaimable_bytes(self) -> int:
        return sum(g.reclaimable_bytes for g in self.exact_groups)

    @property
    def total_groups(self) -> int:
        return len(self.exact_groups) + len(self.filename_groups)

    def all_groups(self) -> list[DuplicateGroup]:
        return [*self.exact_groups, *self.filename_groups]

    def recommended_removals(self, *, include_filename_collisions: bool = False) -> list[DuplicateEntry]:
        groups = self.all_groups() if include_filename_collisions else self.exact_groups
        out: list[DuplicateEntry] = []
        seen: set[str] = set()
        for grp in groups:
            for entry in grp.entries:
                key = str(entry.abs_path)
                if not entry.recommended_keep and key not in seen:
                    seen.add(key)
                    out.append(entry)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "summary": {
                "scanned_files": self.scanned_files,
                "exact_groups": len(self.exact_groups),
                "filename_groups": len(self.filename_groups),
                "total_reclaimable_bytes": self.total_reclaimable_bytes,
            },
            "exact_groups": [g.to_dict() for g in self.exact_groups],
            "filename_groups": [g.to_dict() for g in self.filename_groups],
        }


@dataclass(slots=True)
class DuplicateCleanupResult:
    """Outcome of moving selected duplicate entries to recoverable Trash (or deleting permanently)."""

    removed_mods: list[str] = field(default_factory=list)
    removed_unmanaged_files: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    reclaimed_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "removed_mods": list(self.removed_mods),
            "removed_unmanaged_files": list(self.removed_unmanaged_files),
            "skipped": list(self.skipped),
            "reclaimed_bytes": self.reclaimed_bytes,
        }


def _keep_rank(entry: DuplicateEntry) -> tuple[int, int, int, int, str]:
    """Lower tuple = better copy to keep."""
    managed_rank = 0 if entry.owner_slug is not None else 1
    remote_rank = (
        0
        if (entry.owner_provider and entry.owner_provider != "local")
        else 1
    )
    enabled_rank = 0 if entry.owner_enabled is not False else 1
    depth_rank = len(Path(entry.rel_path).parts)
    return (managed_rank, remote_rank, enabled_rank, depth_rank, entry.rel_path.lower())


def _assign_recommended_keep(entries: list[DuplicateEntry]) -> list[DuplicateEntry]:
    ordered = sorted(entries, key=_keep_rank)
    for idx, entry in enumerate(ordered):
        entry.recommended_keep = idx == 0
    return ordered


def scan_duplicates(
    *,
    mods_dir: Path,
    db: Database,
    paths: AppPaths,
    include_disabled: bool = False,
) -> DuplicateReport:
    """Scan Sims 4 Mods/ for exact-content (SHA-256) and same-filename duplicates."""
    mods_dir = mods_dir.expanduser()
    report = DuplicateReport(mods_dir=mods_dir)
    if not mods_dir.is_dir():
        return report

    all_mods = db.list_mods()
    # Map lowercase rel_mods_path -> (ModRecord, ModFileRecord)
    owner_by_rel: dict[str, tuple[ModRecord, Any]] = {}
    for mod in all_mods:
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = (mod, mf)

    scanned: list[DuplicateEntry] = []

    # 1. Live mod files inside Mods/
    for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
        root_path = Path(root_str)
        for fname in sorted(filenames):
            fpath = root_path / fname
            ftype = classify_file(fpath)
            if ftype not in {"package", "ts4script"}:
                continue
            if fpath.is_symlink() and not fpath.exists():
                continue
            if not fpath.is_file():
                continue
            rel = fpath.relative_to(mods_dir).as_posix()
            owned = owner_by_rel.get(rel.lower())
            try:
                size_b = fpath.stat().st_size
            except OSError:
                continue
            if owned is not None:
                mod_rec, mf_rec = owned
                # Reuse recorded SHA-256 when size matches, else re-hash live file.
                if mf_rec.sha256 and mf_rec.size_bytes == size_b:
                    digest = mf_rec.sha256
                else:
                    try:
                        digest = sha256_file(fpath)
                    except OSError:
                        continue
                scanned.append(
                    DuplicateEntry(
                        rel_path=rel,
                        abs_path=fpath,
                        filename=fname,
                        size_bytes=size_b,
                        sha256=digest,
                        owner_slug=mod_rec.slug,
                        owner_enabled=mod_rec.enabled,
                        owner_provider=mod_rec.source_provider,
                    )
                )
            else:
                try:
                    digest = sha256_file(fpath)
                except OSError:
                    continue
                scanned.append(
                    DuplicateEntry(
                        rel_path=rel,
                        abs_path=fpath,
                        filename=fname,
                        size_bytes=size_b,
                        sha256=digest,
                        owner_slug=None,
                        owner_enabled=None,
                        owner_provider=None,
                    )
                )

    # 2. Optionally include disabled managed mods from staging
    if include_disabled:
        for mod in all_mods:
            if mod.enabled:
                continue
            stage_dir = paths.staging_dir / mod.staging_path
            for mf in mod.files:
                if mf.file_type not in {"package", "ts4script"}:
                    continue
                sp = stage_dir / mf.rel_stage_path
                if not sp.is_file():
                    continue
                digest = mf.sha256 or sha256_file(sp)
                scanned.append(
                    DuplicateEntry(
                        rel_path=f"[disabled] {mf.rel_mods_path}",
                        abs_path=sp,
                        filename=sp.name,
                        size_bytes=mf.size_bytes or sp.stat().st_size,
                        sha256=digest,
                        owner_slug=mod.slug,
                        owner_enabled=False,
                        owner_provider=mod.source_provider,
                    )
                )

    report.scanned_files = len(scanned)

    by_sha: dict[str, list[DuplicateEntry]] = defaultdict(list)
    by_name: dict[str, list[DuplicateEntry]] = defaultdict(list)
    for entry in scanned:
        by_sha[entry.sha256].append(entry)
        by_name[entry.filename.lower()].append(entry)

    exact_groups: list[DuplicateGroup] = []
    for idx, (digest, group_entries) in enumerate(
        sorted(by_sha.items(), key=lambda kv: (-sum(e.size_bytes for e in kv[1][1:]), kv[0])),
        start=1,
    ):
        if len(group_entries) < 2:
            continue
        cloned = [
            DuplicateEntry(
                rel_path=e.rel_path,
                abs_path=e.abs_path,
                filename=e.filename,
                size_bytes=e.size_bytes,
                sha256=e.sha256,
                owner_slug=e.owner_slug,
                owner_enabled=e.owner_enabled,
                owner_provider=e.owner_provider,
            )
            for e in group_entries
        ]
        exact_groups.append(
            DuplicateGroup(
                group_id=f"exact-{idx}",
                kind="exact",
                key=digest,
                entries=_assign_recommended_keep(cloned),
            )
        )

    filename_groups: list[DuplicateGroup] = []
    for idx, (lname, group_entries) in enumerate(
        sorted(by_name.items(), key=lambda kv: kv[0]),
        start=1,
    ):
        if len(group_entries) < 2:
            continue
        # Only flag as filename collision if there are at least 2 distinct content hashes
        # (pure exact duplicates are already reported in `exact_groups`).
        distinct_hashes = {e.sha256 for e in group_entries}
        if len(distinct_hashes) < 2:
            continue
        cloned = [
            DuplicateEntry(
                rel_path=e.rel_path,
                abs_path=e.abs_path,
                filename=e.filename,
                size_bytes=e.size_bytes,
                sha256=e.sha256,
                owner_slug=e.owner_slug,
                owner_enabled=e.owner_enabled,
                owner_provider=e.owner_provider,
            )
            for e in group_entries
        ]
        filename_groups.append(
            DuplicateGroup(
                group_id=f"name-{idx}",
                kind="filename",
                key=lname,
                entries=_assign_recommended_keep(cloned),
            )
        )

    report.exact_groups = exact_groups
    report.filename_groups = filename_groups
    return report


def find_import_duplicates(
    incoming_files: list[tuple[str, str]],
    *,
    db: Database,
    exclude_slug: str | None = None,
    archive_sha256: str | None = None,
) -> tuple[list[str], list[str]]:
    """Compare incoming `(filename, sha256)` pairs against already-installed mods.

    Returns `(exact_duplicate_warnings, same_filename_warnings)`.
    """
    existing_by_sha: dict[str, list[tuple[str, str]]] = defaultdict(list)
    existing_by_name: dict[str, list[tuple[str, str]]] = defaultdict(list)
    existing_archive_slugs: list[str] = []

    excl_lower = exclude_slug.lower() if exclude_slug else None
    for mod in db.list_mods():
        if excl_lower is not None and mod.slug.lower() == excl_lower:
            continue
        if archive_sha256 and mod.archive_sha256 and mod.archive_sha256 == archive_sha256:
            existing_archive_slugs.append(mod.slug)
        for mf in mod.files:
            if mf.file_type not in {"package", "ts4script"}:
                continue
            fname = Path(mf.rel_mods_path).name
            if mf.sha256:
                existing_by_sha[mf.sha256].append((mod.slug, fname))
            existing_by_name[fname.lower()].append((mod.slug, mf.sha256))

    exact_warnings: list[str] = []
    name_warnings: list[str] = []

    if existing_archive_slugs:
        exact_warnings.append(
            "Duplicate archive: exact same archive SHA-256 is already installed as "
            + ", ".join(repr(s) for s in sorted(set(existing_archive_slugs)))
            + "."
        )

    seen_exact: set[tuple[str, str]] = set()
    seen_name: set[tuple[str, str]] = set()

    for fname, digest in incoming_files:
        sha_hits = existing_by_sha.get(digest) or []
        if sha_hits:
            for owner_slug, existing_fname in sha_hits:
                pair = (fname.lower(), owner_slug.lower())
                if pair in seen_exact:
                    continue
                seen_exact.add(pair)
                alias_note = (
                    f" (as {existing_fname!r})" if existing_fname.lower() != fname.lower() else ""
                )
                exact_warnings.append(
                    f"Duplicate content: {fname!r} is identical to a file already installed in "
                    f"mod {owner_slug!r}{alias_note}."
                )
            continue

        name_hits = existing_by_name.get(fname.lower()) or []
        for owner_slug, existing_sha in name_hits:
            if existing_sha == digest:
                continue
            pair = (fname.lower(), owner_slug.lower())
            if pair in seen_name:
                continue
            seen_name.add(pair)
            name_warnings.append(
                f"Same filename: {fname!r} also exists in mod {owner_slug!r} (different version/content)."
            )

    return exact_warnings, name_warnings


def trash_duplicate_entries(
    entries: list[DuplicateEntry],
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    permanent: bool = False,
) -> DuplicateCleanupResult:
    """Safely move selected duplicate entries into Trash (or permanently delete if requested).

    - Unmanaged duplicate files in `Mods/` are moved into recoverable Trash (with empty parent pruning).
    - Managed mods are moved to Trash ONLY when every mod file in that package is selected for removal,
      preventing accidental partial breakage of multi-file mods.
    """
    from llamapkg.installer import ModManager, _prune_empty_parents

    result = DuplicateCleanupResult()
    if not entries:
        return result

    mods_root = mods_dir.expanduser()
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_root)

    # Group selected managed entries by owner_slug
    managed_by_slug: dict[str, list[DuplicateEntry]] = defaultdict(list)
    unmanaged: list[DuplicateEntry] = []
    seen_abs: set[str] = set()

    for entry in entries:
        key = str(entry.abs_path)
        if key in seen_abs:
            continue
        seen_abs.add(key)
        if entry.owner_slug is not None:
            managed_by_slug[entry.owner_slug].append(entry)
        else:
            unmanaged.append(entry)

    # 1. Handle unmanaged files in Mods/
    for entry in unmanaged:
        target = entry.abs_path
        if not target.exists() and not target.is_symlink():
            result.skipped.append(f"{entry.rel_path}: already removed")
            continue
        if permanent:
            target.unlink(missing_ok=True)
            _prune_empty_parents(target.parent, mods_root)
        else:
            trash_unmanaged_mod_file(target, mods_dir=mods_root, paths=paths)
            _prune_empty_parents(target.parent, mods_root)
        result.removed_unmanaged_files.append(entry.rel_path)
        result.reclaimed_bytes += entry.size_bytes

    # 2. Handle managed mods safely
    for slug, selected_entries in managed_by_slug.items():
        mod = db.get_mod(slug)
        if mod is None:
            result.skipped.append(f"{slug}: already removed")
            continue
        mod_file_count = sum(1 for mf in mod.files if mf.file_type in {"package", "ts4script"})
        if len(selected_entries) < max(1, mod_file_count):
            result.skipped.append(
                f"{slug}: only {len(selected_entries)}/{mod_file_count} file(s) selected — "
                "skipped to avoid breaking a multi-file mod"
            )
            continue
        manager.remove(slug, permanent=permanent)
        result.removed_mods.append(slug)
        result.reclaimed_bytes += sum(e.size_bytes for e in selected_entries)

    return result
