# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Safe discovery and adoption of existing unmanaged mods in The Sims 4 Mods/ folder."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from llamapkg.archives import classify_file, normalize_slug, parse_categories, sha256_file
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.installer import (
    MAX_PACKAGE_DEPTH,
    MAX_SCRIPT_DEPTH,
    ModManager,
    _prune_empty_parents,
    path_depth,
)
from llamapkg.models import ModFileRecord, ModRecord


@dataclass(slots=True)
class AdoptCandidate:
    """A planned unmanaged mod package discovered in Mods/."""

    slug: str
    display_name: str
    source_paths: list[str]  # relative to Mods/
    file_count: int
    script_count: int
    package_count: int
    hoisted_scripts: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "display_name": self.display_name,
            "source_paths": list(self.source_paths),
            "file_count": self.file_count,
            "script_count": self.script_count,
            "package_count": self.package_count,
            "hoisted_scripts": [
                {"original": orig, "deployed": dep} for orig, dep in self.hoisted_scripts
            ],
            "warnings": list(self.warnings),
        }


@dataclass(slots=True)
class AdoptSkipped:
    """An item in Mods/ intentionally skipped during adoption."""

    rel_path: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AdoptReport:
    """Result of scanning or executing `llamapkg adopt`."""

    mods_dir: Path
    dry_run: bool
    adopted: list[AdoptCandidate] = field(default_factory=list)
    skipped: list[AdoptSkipped] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "dry_run": self.dry_run,
            "summary": {
                "adopted_mods": len(self.adopted),
                "adopted_files": sum(c.file_count for c in self.adopted),
                "skipped_items": len(self.skipped),
                "errors": len(self.errors),
            },
            "adopted": [c.to_dict() for c in self.adopted],
            "skipped": [s.to_dict() for s in self.skipped],
            "errors": list(self.errors),
        }


@dataclass(slots=True)
class _PlannedAdoptFile:
    abs_original: Path
    rel_original: str
    rel_stage_path: str
    rel_mods_path: str
    file_type: str


@dataclass(slots=True)
class _PreparedAdoption:
    candidate: AdoptCandidate
    files: list[_PlannedAdoptFile]


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def _collect_managed_paths(db: Database, mods_dir: Path, staging_dir: Path) -> set[str]:
    """Return normalized relative paths in Mods/ currently owned by LlamaPkg."""
    managed: set[str] = set()
    for mod in db.list_mods():
        for mf in mod.files:
            managed.add(mf.rel_mods_path.lower())
    # Also detect symlinks already pointing into LlamaPkg's staging dir even if moved.
    if mods_dir.is_dir() and staging_dir.exists():
        for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
            root_path = Path(root_str)
            for fname in filenames:
                fpath = root_path / fname
                if fpath.is_symlink() and _is_within(fpath, staging_dir):
                    managed.add(fpath.relative_to(mods_dir).as_posix().lower())
    return managed


def _plan_item_files(
    *,
    slug: str,
    file_entries: list[tuple[Path, Path]],  # (abs_path, rel_within_package)
    mods_dir: Path,
    flat: bool,
) -> tuple[list[_PlannedAdoptFile], list[tuple[str, str]], list[str]]:
    """Plan stage/deployed paths for a set of unmanaged files, enforcing depth <= 1."""
    planned: list[_PlannedAdoptFile] = []
    hoisted: list[tuple[str, str]] = []
    warnings: list[str] = []
    used_mods: set[str] = set()
    used_stage: set[str] = set()

    for abs_path, rel_in_pkg in sorted(file_entries, key=lambda x: x[1].as_posix().lower()):
        ftype = classify_file(rel_in_pkg)
        if ftype == "junk":
            continue
        if ftype == "tray":
            warnings.append(
                f"Left Tray file untouched in Mods/: {abs_path.relative_to(mods_dir).as_posix()}"
            )
            continue
        if ftype == "archive":
            warnings.append(
                f"Left unextracted archive untouched in Mods/: {abs_path.relative_to(mods_dir).as_posix()}"
            )
            continue

        base_rel_mods = rel_in_pkg if flat else (Path(slug) / rel_in_pkg)
        rel_mods = base_rel_mods

        if ftype == "ts4script" and path_depth(rel_mods) > MAX_SCRIPT_DEPTH:
            if flat:
                rel_mods = Path(rel_in_pkg.parts[0]) / rel_in_pkg.name if len(rel_in_pkg.parts) >= 2 else Path(rel_in_pkg.name)
            else:
                rel_mods = Path(slug) / rel_in_pkg.name
            hoisted.append((abs_path.relative_to(mods_dir).as_posix(), rel_mods.as_posix()))

        if ftype == "package" and path_depth(rel_mods) > MAX_PACKAGE_DEPTH:
            warnings.append(
                f"Package exceeds default Resource.cfg depth ({MAX_PACKAGE_DEPTH}): {rel_mods.as_posix()}"
            )

        rel_mods_str = rel_mods.as_posix()
        if not flat and rel_mods.parts and rel_mods.parts[0] == slug:
            rel_stage_str = Path(*rel_mods.parts[1:]).as_posix()
        else:
            rel_stage_str = rel_mods_str

        if rel_mods_str.lower() in used_mods or rel_stage_str.lower() in used_stage:
            raise ValueError(
                f"Filename collision inside {slug!r} after depth normalization: {rel_mods_str}"
            )
        used_mods.add(rel_mods_str.lower())
        used_stage.add(rel_stage_str.lower())

        planned.append(
            _PlannedAdoptFile(
                abs_original=abs_path,
                rel_original=abs_path.relative_to(mods_dir).as_posix(),
                rel_stage_path=rel_stage_str,
                rel_mods_path=rel_mods_str,
                file_type=ftype,
            )
        )

    return planned, hoisted, warnings


def _resolve_target_entries(mods_dir: Path, targets: list[str] | None) -> list[Path]:
    """Return top-level (or user-specified) entries inside `mods_dir` to inspect."""
    if not targets:
        return sorted(mods_dir.iterdir(), key=lambda p: p.name.lower())

    mods_resolved = mods_dir.resolve()
    chosen: list[Path] = []
    seen: set[str] = set()
    for raw in targets:
        p = Path(raw).expanduser()
        candidate = p if p.is_absolute() else (mods_dir / raw)
        if not (candidate.exists() or candidate.is_symlink()):
            raise FileNotFoundError(f"Adoption target not found in Mods/: {raw}")
        try:
            candidate.resolve().relative_to(mods_resolved)
        except ValueError as exc:
            raise ValueError(f"Adoption target must be inside {mods_dir}: {raw}") from exc
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            chosen.append(candidate)
    return chosen


def adopt_mods(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    targets: list[str] | None = None,
    group_loose: str | None = None,
    category: str | list[str] | None = None,
    flat: bool = False,
    dry_run: bool = False,
) -> AdoptReport:
    """Discover and safely adopt unmanaged mods in `mods_dir` into LlamaPkg."""
    mods_dir = mods_dir.expanduser()
    if not mods_dir.is_dir():
        raise FileNotFoundError(f"Mods directory does not exist: {mods_dir}")

    report = AdoptReport(mods_dir=mods_dir, dry_run=dry_run)
    managed_paths = _collect_managed_paths(db, mods_dir, paths.staging_dir)
    existing_slugs = {m.slug.lower() for m in db.list_mods()}
    planned_slugs: set[str] = set()

    entries = _resolve_target_entries(mods_dir, targets)
    prepared: list[_PreparedAdoption] = []
    loose_files: list[Path] = []

    for entry in entries:
        rel_entry = entry.relative_to(mods_dir).as_posix()

        # Never touch Resource.cfg or LlamaPkg's own temp backup dirs.
        if entry.name.lower() == "resource.cfg" or entry.name.startswith(".llamapkg-adopt-"):
            continue

        if entry.is_symlink() and not entry.exists():
            report.skipped.append(AdoptSkipped(rel_entry, "Broken symlink"))
            continue

        if entry.is_file() or (entry.is_symlink() and entry.is_file()):
            if rel_entry.lower() in managed_paths:
                report.skipped.append(AdoptSkipped(rel_entry, "Already managed by LlamaPkg"))
                continue
            ftype = classify_file(entry)
            if ftype == "junk":
                continue
            if ftype == "archive":
                report.skipped.append(
                    AdoptSkipped(rel_entry, "Unextracted archive (use `llamapkg add` instead)")
                )
                continue
            if ftype == "tray":
                report.skipped.append(
                    AdoptSkipped(rel_entry, "Tray file (belongs in The Sims 4/Tray/, not Mods/)")
                )
                continue
            if ftype not in {"package", "ts4script"}:
                report.skipped.append(
                    AdoptSkipped(rel_entry, f"Non-mod loose file ({entry.suffix or 'no extension'})")
                )
                continue
            loose_files.append(entry)
            continue

        if entry.is_dir():
            dir_files: list[Path] = []
            managed_inside = 0
            unmanaged_inside = 0
            broken_inside = 0

            for root_str, _, filenames in os.walk(entry, followlinks=False):
                root_path = Path(root_str)
                for fname in filenames:
                    fpath = root_path / fname
                    if fpath.is_symlink() and not fpath.exists():
                        broken_inside += 1
                        continue
                    rel_file = fpath.relative_to(mods_dir).as_posix()
                    if rel_file.lower() in managed_paths:
                        managed_inside += 1
                    else:
                        unmanaged_inside += 1
                        dir_files.append(fpath)

            if managed_inside > 0 and unmanaged_inside == 0:
                report.skipped.append(AdoptSkipped(rel_entry, "Already managed by LlamaPkg"))
                continue
            if managed_inside > 0 and unmanaged_inside > 0:
                report.skipped.append(
                    AdoptSkipped(
                        rel_entry,
                        f"Mixed folder ({managed_inside} managed, {unmanaged_inside} unmanaged files); "
                        "adopt unmanaged files individually or move them out first",
                    )
                )
                continue
            if not dir_files:
                reason = "Contains only broken symlinks" if broken_inside else "Empty directory"
                report.skipped.append(AdoptSkipped(rel_entry, reason))
                continue

            try:
                slug = normalize_slug(entry.name)
            except ValueError:
                report.skipped.append(AdoptSkipped(rel_entry, "Cannot derive valid slug from folder name"))
                continue

            if slug in existing_slugs or slug in planned_slugs:
                report.skipped.append(
                    AdoptSkipped(rel_entry, f"Slug {slug!r} already installed or collides with another folder")
                )
                continue

            file_pairs = [(f, f.relative_to(entry)) for f in dir_files]
            try:
                planned_files, hoisted, warnings = _plan_item_files(
                    slug=slug, file_entries=file_pairs, mods_dir=mods_dir, flat=flat
                )
            except ValueError as exc:
                report.skipped.append(AdoptSkipped(rel_entry, str(exc)))
                continue

            has_payload = any(pf.file_type in {"package", "ts4script"} for pf in planned_files)
            if not planned_files or not has_payload:
                report.skipped.append(
                    AdoptSkipped(rel_entry, "No .package or .ts4script files found in directory")
                )
                continue

            planned_slugs.add(slug)
            candidate = AdoptCandidate(
                slug=slug,
                display_name=entry.name,
                source_paths=[rel_entry],
                file_count=len(planned_files),
                script_count=sum(1 for pf in planned_files if pf.file_type == "ts4script"),
                package_count=sum(1 for pf in planned_files if pf.file_type == "package"),
                hoisted_scripts=hoisted,
                warnings=warnings,
            )
            prepared.append(_PreparedAdoption(candidate=candidate, files=planned_files))

    # Group loose top-level .package/.ts4script files either into one named bundle or by matching stem.
    if loose_files:
        if group_loose:
            groups: dict[str, tuple[str, list[Path]]] = {
                normalize_slug(group_loose): (group_loose, loose_files)
            }
        else:
            by_stem: dict[str, list[Path]] = defaultdict(list)
            for lf in loose_files:
                by_stem[lf.stem.lower()].append(lf)
            groups = {}
            for _, group_paths in sorted(by_stem.items()):
                disp = group_paths[0].stem
                slug = normalize_slug(disp)
                if slug in groups:
                    groups[slug][1].extend(group_paths)
                else:
                    groups[slug] = (disp, list(group_paths))

        for slug, (display_name, group_paths) in groups.items():
            rel_sources = [p.relative_to(mods_dir).as_posix() for p in group_paths]
            if slug in existing_slugs or slug in planned_slugs:
                report.skipped.append(
                    AdoptSkipped(
                        ", ".join(rel_sources),
                        f"Slug {slug!r} already installed or collides with another item",
                    )
                )
                continue

            file_pairs = [(p, Path(p.name)) for p in group_paths]
            try:
                planned_files, hoisted, warnings = _plan_item_files(
                    slug=slug, file_entries=file_pairs, mods_dir=mods_dir, flat=flat
                )
            except ValueError as exc:
                report.skipped.append(AdoptSkipped(", ".join(rel_sources), str(exc)))
                continue

            planned_slugs.add(slug)
            candidate = AdoptCandidate(
                slug=slug,
                display_name=display_name,
                source_paths=rel_sources,
                file_count=len(planned_files),
                script_count=sum(1 for pf in planned_files if pf.file_type == "ts4script"),
                package_count=sum(1 for pf in planned_files if pf.file_type == "package"),
                hoisted_scripts=hoisted,
                warnings=warnings,
            )
            prepared.append(_PreparedAdoption(candidate=candidate, files=planned_files))

    if dry_run:
        report.adopted = [p.candidate for p in prepared]
        return report

    paths.ensure_dirs()
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

    for item in prepared:
        slug = item.candidate.slug
        target_stage_dir = paths.staging_dir / slug
        new_stage_tmp = Path(tempfile.mkdtemp(prefix=f".adopt-stage-{slug}-", dir=paths.staging_dir))
        backup_dir = Path(tempfile.mkdtemp(prefix=f".llamapkg-adopt-{slug}-", dir=mods_dir))
        moved_originals: list[tuple[Path, Path]] = []  # (backup_path, original_path)
        file_records: list[ModFileRecord] = []

        try:
            # 1. Copy every adopted file into staging first and compute hashes.
            for pf in item.files:
                staged_file = new_stage_tmp / pf.rel_stage_path
                staged_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pf.abs_original, staged_file)
                file_records.append(
                    ModFileRecord(
                        rel_stage_path=pf.rel_stage_path,
                        rel_mods_path=pf.rel_mods_path,
                        file_type=pf.file_type,
                        sha256=sha256_file(staged_file),
                        size_bytes=staged_file.stat().st_size,
                    )
                )

            # 2. Verify no collisions against files OTHER than this package's own originals.
            own_originals_lower = {pf.rel_original.lower() for pf in item.files}
            check_other_paths = [
                mf.rel_mods_path
                for mf in file_records
                if mf.rel_mods_path.lower() not in own_originals_lower
            ]
            manager._check_deploy_conflicts(check_other_paths, slug=slug, force=False)

            # 3. Promote staging dir into place.
            if target_stage_dir.exists():
                raise RuntimeError(f"Staging directory already exists: {target_stage_dir}")
            new_stage_tmp.rename(target_stage_dir)

            # 4. Move original files in Mods/ into sibling rollback backup (leaving untouched files intact!).
            for idx, pf in enumerate(item.files):
                bkp_path = backup_dir / f"{idx}_{pf.abs_original.name}"
                shutil.move(str(pf.abs_original), str(bkp_path))
                moved_originals.append((bkp_path, pf.abs_original))
                _prune_empty_parents(pf.abs_original.parent, mods_dir)

            # 5. Deploy symlinks/hardlinks/copies from staging into Mods/.
            manager._deploy_files(
                target_stage_dir,
                file_records,
                deploy_mode=config.deploy_mode,
                force=False,
            )

            # 6. Persist DB record atomically.
            from llamapkg.gameversion import read_game_version

            now = utc_now_iso()
            normalized_cats = parse_categories(category)
            detected_gv, _ = read_game_version(
                mods_dir.parent if mods_dir.name.lower() == "mods" else None
            )
            db.save_mod(
                ModRecord(
                    slug=slug,
                    name=item.candidate.display_name,
                    version="adopted",
                    enabled=True,
                    source_provider="local",
                    category=normalized_cats[0] if normalized_cats else None,
                    categories=normalized_cats,
                    staging_path=slug,
                    deploy_mode=config.deploy_mode,
                    installed_at=now,
                    updated_at=now,
                    notes="Adopted from existing Mods/ directory",
                    game_version=detected_gv,
                    files=file_records,
                )
            )

            # 7. Only now remove the rollback backup.
            shutil.rmtree(backup_dir, ignore_errors=True)
            report.adopted.append(item.candidate)

        except Exception as exc:
            # Roll back: restore moved originals, clean up staging and backup.
            for bkp_path, orig_path in reversed(moved_originals):
                if bkp_path.exists():
                    orig_path.parent.mkdir(parents=True, exist_ok=True)
                    if orig_path.exists() or orig_path.is_symlink():
                        orig_path.unlink(missing_ok=True)
                    shutil.move(str(bkp_path), str(orig_path))
            if new_stage_tmp.exists():
                shutil.rmtree(new_stage_tmp, ignore_errors=True)
            if target_stage_dir.exists() and db.get_mod(slug) is None:
                shutil.rmtree(target_stage_dir, ignore_errors=True)
            shutil.rmtree(backup_dir, ignore_errors=True)
            report.errors.append({"slug": slug, "error": str(exc)})

    return report
