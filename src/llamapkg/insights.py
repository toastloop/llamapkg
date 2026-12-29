# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Library Insights & Storage Breakdown analyzer for LlamaPkg."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
from typing import Any

from llamapkg.cas_fixer import list_cas_backups
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import run_doctor
from llamapkg.rollback import list_rollback_snapshots
from llamapkg.saves import list_save_backups
from llamapkg.trash import list_trash_items
from llamapkg.tray import list_tray_items


@dataclass(slots=True)
class LargestFileEntry:
    """One large staged mod file surfaced in the Library Insights breakdown."""

    slug: str
    mod_name: str
    rel_mods_path: str
    file_type: str
    size_bytes: int
    enabled: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CategoryBreakdownEntry:
    """Disk usage & count summary for a single mod category."""

    category: str
    mod_count: int
    size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LibraryInsightsReport:
    """Comprehensive overview of Sims 4 Mods, Tray, backups, reclaimable space, and health score."""

    total_mods: int = 0
    enabled_mods: int = 0
    disabled_mods: int = 0
    script_mod_count: int = 0
    cc_mod_count: int = 0
    total_mod_files: int = 0
    package_file_count: int = 0
    script_file_count: int = 0
    mods_size_bytes: int = 0
    enabled_mods_size_bytes: int = 0
    tray_item_count: int = 0
    tray_size_bytes: int = 0
    trash_item_count: int = 0
    trash_size_bytes: int = 0
    rollback_snapshot_count: int = 0
    rollback_size_bytes: int = 0
    cas_backup_count: int = 0
    cas_backup_size_bytes: int = 0
    save_backup_count: int = 0
    save_backup_size_bytes: int = 0
    reclaimable_bytes: int = 0
    total_storage_bytes: int = 0
    doctor_errors: int = 0
    doctor_warnings: int = 0
    health_score: int = 100
    health_grade: str = "A+"
    health_notes: list[str] = field(default_factory=list)
    largest_files: list[LargestFileEntry] = field(default_factory=list)
    categories: list[CategoryBreakdownEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["largest_files"] = [f.to_dict() for f in self.largest_files]
        data["categories"] = [c.to_dict() for c in self.categories]
        return data


def _dir_size_bytes(root: Path) -> int:
    total = 0
    if not root.is_dir():
        return 0
    for dirpath, _, filenames in os.walk(root):
        for fname in filenames:
            try:
                total += (Path(dirpath) / fname).stat().st_size
            except OSError:
                pass
    return total


def _grade_for_score(score: int) -> str:
    if score >= 95:
        return "A+"
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def analyze_library_insights(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path | None = None,
    tray_dir: Path | None = None,
    game_data_dir: Path | None = None,
    top_n: int = 12,
    include_doctor: bool = True,
) -> LibraryInsightsReport:
    """Compute disk usage, largest files, script vs. CC counts, reclaimable space, and health score."""
    mods = db.list_mods()
    total_mods = len(mods)
    enabled_mods = sum(1 for m in mods if m.enabled)
    disabled_mods = total_mods - enabled_mods

    script_mod_count = 0
    cc_mod_count = 0
    total_mod_files = 0
    package_file_count = 0
    script_file_count = 0
    mods_size_bytes = 0
    enabled_mods_size_bytes = 0

    cat_counts: dict[str, int] = {}
    cat_sizes: dict[str, int] = {}
    all_files: list[LargestFileEntry] = []
    uncategorized = 0

    for mod in mods:
        has_script = any(f.file_type == "ts4script" for f in mod.files)
        if has_script:
            script_mod_count += 1
        else:
            cc_mod_count += 1

        mod_bytes = 0
        for f in mod.files:
            total_mod_files += 1
            if f.file_type == "package":
                package_file_count += 1
            elif f.file_type == "ts4script":
                script_file_count += 1
            fsize = max(0, int(f.size_bytes))
            mod_bytes += fsize
            all_files.append(
                LargestFileEntry(
                    slug=mod.slug,
                    mod_name=mod.name,
                    rel_mods_path=f.rel_mods_path,
                    file_type=f.file_type,
                    size_bytes=fsize,
                    enabled=mod.enabled,
                )
            )

        mods_size_bytes += mod_bytes
        if mod.enabled:
            enabled_mods_size_bytes += mod_bytes

        primary_cat = mod.categories[0] if mod.categories else "uncategorized"
        if primary_cat == "uncategorized":
            uncategorized += 1
        cat_counts[primary_cat] = cat_counts.get(primary_cat, 0) + 1
        cat_sizes[primary_cat] = cat_sizes.get(primary_cat, 0) + mod_bytes

    all_files.sort(key=lambda e: (e.size_bytes, e.rel_mods_path.lower()), reverse=True)
    largest_files = all_files[: max(1, int(top_n))]

    categories = [
        CategoryBreakdownEntry(
            category=cat,
            mod_count=cat_counts[cat],
            size_bytes=cat_sizes[cat],
        )
        for cat in sorted(cat_counts.keys(), key=lambda c: (-cat_sizes[c], -cat_counts[c], c))
    ]

    # Tray usage
    tray_items = list_tray_items(paths)
    tray_item_count = len(tray_items)
    tray_size_bytes = 0
    if tray_dir is not None and tray_dir.is_dir():
        for child in tray_dir.iterdir():
            if child.is_file():
                try:
                    tray_size_bytes += child.stat().st_size
                except OSError:
                    pass
    else:
        tray_size_bytes = _dir_size_bytes(paths.data_dir / "tray_staging")

    # Reclaimable & backup storage
    trash_items = list_trash_items(paths)
    trash_item_count = len(trash_items)
    trash_size_bytes = sum(max(0, int(i.size_bytes)) for i in trash_items)

    rollbacks = list_rollback_snapshots(paths)
    rollback_snapshot_count = len(rollbacks)
    rollback_size_bytes = sum(max(0, int(r.size_bytes)) for r in rollbacks)

    cas_backups = list_cas_backups(paths)
    cas_backup_count = len(cas_backups)
    cas_backup_size_bytes = sum(max(0, int(b.size_bytes)) for b in cas_backups)

    save_backups = list_save_backups(paths)
    save_backup_count = len(save_backups)
    save_backup_size_bytes = sum(max(0, int(b.archive_size_bytes)) for b in save_backups)

    reclaimable_bytes = trash_size_bytes + rollback_size_bytes + cas_backup_size_bytes
    total_storage_bytes = (
        mods_size_bytes + tray_size_bytes + reclaimable_bytes + save_backup_size_bytes
    )

    # Health Score calculation
    score = 100
    notes: list[str] = []
    doctor_errors = 0
    doctor_warnings = 0

    if include_doctor and mods_dir is not None and mods_dir.is_dir():
        del config
        gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else None)
        doc = run_doctor(
            paths=paths,
            db=db,
            mods_dir=mods_dir,
            game_data_dir=gdir,
        )
        doctor_errors = sum(1 for f in doc.findings if f.severity == "error")
        doctor_warnings = sum(1 for f in doc.findings if f.severity == "warning")
        if doctor_errors:
            score -= min(45, doctor_errors * 15)
            notes.append(
                f"{doctor_errors} Doctor error(s) detected — run Doctor & Auto-Fix to resolve."
            )
        if doctor_warnings:
            score -= min(25, doctor_warnings * 5)
            notes.append(
                f"{doctor_warnings} Doctor warning(s) detected — review in Doctor & Conflicts."
            )
        if doctor_errors == 0 and doctor_warnings == 0:
            notes.append("Doctor health checks are completely clean (0 errors, 0 warnings).")

    if trash_size_bytes >= 200 * 1024 * 1024:
        score -= 5
        notes.append(
            f"Trash holds {trash_item_count} deleted item(s) — empty Trash to reclaim space."
        )
    elif trash_item_count > 0:
        notes.append(f"Trash holds {trash_item_count} recoverable item(s).")

    if rollback_snapshot_count > 0:
        notes.append(
            f"Pre-update rollback history stores {rollback_snapshot_count} snapshot(s) across updated mods."
        )

    if total_mods >= 5 and uncategorized > total_mods // 2:
        score -= 5
        notes.append(
            f"{uncategorized} of {total_mods} mods are uncategorized — tagging categories speeds up filtering & 50/50 bisect."
        )

    if total_mods == 0:
        notes.append("No mods installed yet — add a .zip/.7z/.package or adopt your existing Mods folder.")

    score = max(0, min(100, score))
    grade = _grade_for_score(score)

    return LibraryInsightsReport(
        total_mods=total_mods,
        enabled_mods=enabled_mods,
        disabled_mods=disabled_mods,
        script_mod_count=script_mod_count,
        cc_mod_count=cc_mod_count,
        total_mod_files=total_mod_files,
        package_file_count=package_file_count,
        script_file_count=script_file_count,
        mods_size_bytes=mods_size_bytes,
        enabled_mods_size_bytes=enabled_mods_size_bytes,
        tray_item_count=tray_item_count,
        tray_size_bytes=tray_size_bytes,
        trash_item_count=trash_item_count,
        trash_size_bytes=trash_size_bytes,
        rollback_snapshot_count=rollback_snapshot_count,
        rollback_size_bytes=rollback_size_bytes,
        cas_backup_count=cas_backup_count,
        cas_backup_size_bytes=cas_backup_size_bytes,
        save_backup_count=save_backup_count,
        save_backup_size_bytes=save_backup_size_bytes,
        reclaimable_bytes=reclaimable_bytes,
        total_storage_bytes=total_storage_bytes,
        doctor_errors=doctor_errors,
        doctor_warnings=doctor_warnings,
        health_score=score,
        health_grade=grade,
        health_notes=notes,
        largest_files=largest_files,
        categories=categories,
    )
