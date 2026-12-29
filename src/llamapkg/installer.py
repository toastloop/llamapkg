# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Core package manager operations: stage, enforce Sims 4 depth rules, link, toggle, remove."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import tempfile

from llamapkg.archives import (
    classify_file,
    extract_source,
    normalize_slug,
    parse_categories,
    sha256_file,
    unwrap_single_root,
)
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.models import DEFAULT_LOAD_PRIORITY, InstallReport, ModFileRecord, ModRecord

MAX_SCRIPT_DEPTH = 1
MAX_PACKAGE_DEPTH = 5


class LlamaPkgError(RuntimeError):
    """Base error for LlamaPkg manager operations."""


class ModAlreadyExistsError(LlamaPkgError):
    """Raised when adding a mod whose slug is already installed."""


class ModNotFoundError(LlamaPkgError):
    """Raised when referencing a slug that is not in the database."""


class DeploymentConflictError(LlamaPkgError):
    """Raised when a target path in Mods/ collides with an existing file."""


class DeploymentError(LlamaPkgError):
    """Raised when linking/copying files into Mods/ fails."""


class DuplicateModError(LlamaPkgError):
    """Raised when `reject_duplicates=True` detects an exact duplicate already installed."""


@dataclass(slots=True)
class _PlannedFile:
    src_path: Path
    rel_stage_path: str
    rel_mods_path: str
    file_type: str


def path_depth(rel_path: str | Path) -> int:
    """Return subfolder depth relative to Mods/ (0 = directly in Mods/, 1 = one folder deep)."""
    parts = Path(rel_path).parts
    return max(0, len(parts) - 1)


def _prune_empty_parents(start_dir: Path, stop_root: Path) -> None:
    """Remove empty directories walking upward until `stop_root` (exclusive)."""
    root_resolved = stop_root.resolve()
    current = start_dir
    while True:
        try:
            if current.resolve() == root_resolved:
                break
            current.resolve().relative_to(root_resolved)
        except (OSError, ValueError):
            break
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def deploy_single_file(
    src: Path,
    dest: Path,
    deploy_mode: str,
    *,
    allow_fallback: bool | None = None,
) -> str:
    """Deploy a single staged file to `dest` and return the effective deploy mode used.

    On Windows (where symlinks require Developer Mode/Admin) or when hardlinks fail
    across drives (EXDEV), gracefully falls back: symlink -> hardlink -> copy.
    """
    fallback = (os.name == "nt") if allow_fallback is None else allow_fallback

    if deploy_mode == "symlink":
        try:
            os.symlink(src, dest)
            return "symlink"
        except OSError:
            if not fallback:
                raise
            try:
                os.link(src, dest)
                return "hardlink"
            except OSError:
                shutil.copy2(src, dest)
                return "copy"
    if deploy_mode == "hardlink":
        try:
            os.link(src, dest)
            return "hardlink"
        except OSError:
            shutil.copy2(src, dest)
            return "copy"
    if deploy_mode == "copy":
        shutil.copy2(src, dest)
        return "copy"
    raise DeploymentError(f"Unsupported deploy_mode: {deploy_mode!r}")


def _symlink_points_within(link_path: Path, allowed_root: Path) -> bool:
    """Return True if `link_path` is a symlink whose target lies inside `allowed_root`."""
    try:
        raw_target = Path(os.readlink(link_path))
        resolved_target = (
            raw_target if raw_target.is_absolute() else (link_path.parent / raw_target)
        )
        target_norm = Path(os.path.normpath(os.path.abspath(str(resolved_target))))
        root_norm = Path(os.path.normpath(os.path.abspath(str(allowed_root))))
        try:
            target_norm.relative_to(root_norm)
            return True
        except ValueError:
            pass
        real_root = Path(os.path.realpath(str(allowed_root)))
        real_target = Path(os.path.realpath(str(resolved_target)))
        try:
            real_target.relative_to(real_root)
            return True
        except ValueError:
            return False
    except OSError:
        return False


def is_owned_deployed_file(
    dest: Path,
    *,
    staging_root: Path,
    staged_file: Path | None,
    deploy_mode: str,
    expected_sha256: str | None = None,
) -> bool:
    """Verify LlamaPkg owns `dest` before unlinking so user-replaced files are never lost."""
    if dest.is_symlink():
        return _symlink_points_within(dest, staging_root)
    if not dest.is_file():
        return False

    if deploy_mode == "symlink":
        # A regular file sitting at a symlink-deployed path was manually placed by the user.
        return False

    if deploy_mode == "hardlink":
        if staged_file is not None and staged_file.is_file():
            try:
                if os.path.samefile(dest, staged_file):
                    return True
            except OSError:
                pass
        if expected_sha256:
            try:
                return sha256_file(dest) == expected_sha256
            except OSError:
                return False
        return False

    if deploy_mode == "copy":
        target_hash = expected_sha256
        if not target_hash and staged_file is not None and staged_file.is_file():
            try:
                target_hash = sha256_file(staged_file)
            except OSError:
                target_hash = None
        if target_hash:
            try:
                return sha256_file(dest) == target_hash
            except OSError:
                return False
        return False

    return False


class ModManager:
    """High-level manager coordinating staging, SQLite state, and Mods/ deployment."""

    def __init__(
        self,
        *,
        paths: AppPaths,
        config: AppConfig,
        db: Database,
        mods_dir: Path,
    ) -> None:
        self.paths = paths
        self.config = config
        self.db = db
        self.mods_dir = mods_dir.expanduser()
        self.last_skipped_unowned: list[str] = []
        self.last_effective_deploy_mode: str = config.deploy_mode

    def _plan_files(
        self,
        root: Path,
        slug: str,
        *,
        flat: bool = False,
    ) -> tuple[list[_PlannedFile], list[tuple[str, str]], list[str], int, list[str]]:
        planned: list[_PlannedFile] = []
        hoisted_scripts: list[tuple[str, str]] = []
        skipped_tray: list[str] = []
        ignored_junk = 0
        warnings: list[str] = []

        used_stage_paths: set[str] = set()
        used_mods_paths: set[str] = set()

        all_files = sorted(p for p in root.rglob("*") if p.is_file())
        for src in all_files:
            rel = src.relative_to(root)
            ftype = classify_file(rel)
            if ftype == "junk":
                ignored_junk += 1
                continue
            if ftype == "tray":
                skipped_tray.append(rel.as_posix())
                continue
            if ftype == "archive":
                warnings.append(
                    f"Nested archive ignored inside mod bundle: {rel.as_posix()}"
                )
                continue

            base_rel_mods = rel if flat else (Path(slug) / rel)
            rel_mods = base_rel_mods

            # Enforce The Sims 4's strict `.ts4script` depth <= 1 rule.
            if ftype == "ts4script" and path_depth(rel_mods) > MAX_SCRIPT_DEPTH:
                if flat:
                    # Keep immediate top folder if present, else place in Mods/ root.
                    if len(rel.parts) >= 2:
                        rel_mods = Path(rel.parts[0]) / rel.name
                    else:
                        rel_mods = Path(rel.name)
                else:
                    rel_mods = Path(slug) / rel.name
                hoisted_scripts.append((base_rel_mods.as_posix(), rel_mods.as_posix()))

            if ftype == "package" and path_depth(rel_mods) > MAX_PACKAGE_DEPTH:
                warnings.append(
                    f"Package file exceeds default Resource.cfg depth ({MAX_PACKAGE_DEPTH}): "
                    f"{rel_mods.as_posix()}"
                )

            rel_mods_str = rel_mods.as_posix()
            # Keep stage layout aligned with deployed layout relative to the mod's staging dir.
            if not flat and rel_mods.parts and rel_mods.parts[0] == slug:
                rel_stage_str = Path(*rel_mods.parts[1:]).as_posix()
            else:
                rel_stage_str = rel_mods_str

            if rel_mods_str.lower() in used_mods_paths:
                raise LlamaPkgError(
                    f"Filename collision inside archive after depth normalization: {rel_mods_str}"
                )
            if rel_stage_str.lower() in used_stage_paths:
                raise LlamaPkgError(
                    f"Stage path collision inside archive: {rel_stage_str}"
                )

            used_mods_paths.add(rel_mods_str.lower())
            used_stage_paths.add(rel_stage_str.lower())
            planned.append(
                _PlannedFile(
                    src_path=src,
                    rel_stage_path=rel_stage_str,
                    rel_mods_path=rel_mods_str,
                    file_type=ftype,
                )
            )

        if skipped_tray:
            warnings.append(
                f"Skipped {len(skipped_tray)} Tray file(s) (they belong in Sims 4's Tray/ folder, not Mods/)."
            )

        if not planned:
            if skipped_tray:
                raise LlamaPkgError(
                    "Archive contains only Tray files (.trayitem/.blueprint/etc.), which belong in "
                    "Documents/Electronic Arts/The Sims 4/Tray rather than Mods/."
                )
            raise LlamaPkgError("No installable mod files found in source.")

        has_mod_payload = any(p.file_type in {"package", "ts4script"} for p in planned)
        if not has_mod_payload:
            warnings.append(
                "No .package or .ts4script files detected; staged remaining files anyway."
            )

        return planned, hoisted_scripts, skipped_tray, ignored_junk, warnings

    def _check_deploy_conflicts(
        self,
        rel_mods_paths: list[str],
        *,
        slug: str,
        stage_root: Path | None = None,
        stage_map: dict[str, str] | None = None,
        force: bool = False,
    ) -> None:
        owners = self.db.find_file_owners(rel_mods_paths, exclude_slug=slug)
        if owners:
            sample = ", ".join(f"{path} (owned by {owner})" for path, owner in list(owners.items())[:5])
            raise DeploymentConflictError(
                f"Target path(s) already owned by another installed mod: {sample}"
            )

        if force:
            return

        collisions: list[str] = []
        for rel_mods in rel_mods_paths:
            dest = self.mods_dir / rel_mods
            if not (dest.exists() or dest.is_symlink()):
                continue
            # Allow re-linking if the symlink already points to this mod's exact staged file.
            if dest.is_symlink() and stage_root is not None and stage_map is not None:
                expected = (stage_root / stage_map[rel_mods]).resolve()
                try:
                    if dest.resolve() == expected:
                        continue
                except OSError:
                    pass
            collisions.append(rel_mods)

        if collisions:
            sample = ", ".join(collisions[:5])
            raise DeploymentConflictError(
                f"Unmanaged file(s) already exist in Mods/: {sample}. "
                "Pass --force to overwrite."
            )

    def _deploy_files(
        self,
        stage_root: Path,
        files: list[ModFileRecord],
        *,
        deploy_mode: str,
        force: bool = False,
    ) -> int:
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []
        try:
            for mf in files:
                src = (stage_root / mf.rel_stage_path).resolve()
                if not src.is_file():
                    raise DeploymentError(f"Missing staged file: {src}")
                dest = self.mods_dir / mf.rel_mods_path
                dest.parent.mkdir(parents=True, exist_ok=True)

                if dest.exists() or dest.is_symlink():
                    if dest.is_symlink():
                        try:
                            if dest.resolve() == src:
                                continue
                        except OSError:
                            pass
                    if not force:
                        raise DeploymentConflictError(
                            f"Refusing to overwrite existing path in Mods/: {mf.rel_mods_path}"
                        )
                    if dest.is_dir() and not dest.is_symlink():
                        shutil.rmtree(dest)
                    else:
                        dest.unlink()

                effective_mode = deploy_single_file(src, dest, deploy_mode)
                self.last_effective_deploy_mode = effective_mode
                created.append(dest)
        except OSError as exc:
            for path in reversed(created):
                try:
                    path.unlink(missing_ok=True)
                    _prune_empty_parents(path.parent, self.mods_dir)
                except OSError:
                    pass
            hint = ""
            if deploy_mode == "symlink":
                hint = (
                    " If your Mods folder is on NTFS/exFAT/FAT32 or inside a restricted Flatpak "
                    "sandbox, try `llamapkg config set deploy_mode copy`."
                )
            raise DeploymentError(f"Failed deploying mod using {deploy_mode}: {exc}.{hint}") from exc
        except Exception:
            for path in reversed(created):
                try:
                    path.unlink(missing_ok=True)
                    _prune_empty_parents(path.parent, self.mods_dir)
                except OSError:
                    pass
            raise
        return len(files)

    def _undeploy_files(
        self,
        files: list[ModFileRecord],
        *,
        staging_path: str | None = None,
        deploy_mode: str = "symlink",
    ) -> int:
        removed = 0
        self.last_skipped_unowned = []
        stage_dir = (self.paths.staging_dir / staging_path) if staging_path else None
        for mf in files:
            dest = self.mods_dir / mf.rel_mods_path
            if not (dest.is_symlink() or dest.is_file()):
                continue
            staged_file = (stage_dir / mf.rel_stage_path) if stage_dir is not None else None
            if not is_owned_deployed_file(
                dest,
                staging_root=self.paths.staging_dir,
                staged_file=staged_file,
                deploy_mode=deploy_mode,
                expected_sha256=mf.sha256 or None,
            ):
                self.last_skipped_unowned.append(mf.rel_mods_path)
                continue
            dest.unlink()
            removed += 1
            _prune_empty_parents(dest.parent, self.mods_dir)
        return removed

    def add(
        self,
        source_path: Path,
        *,
        slug: str | None = None,
        display_name: str | None = None,
        version: str = "local",
        enabled: bool = True,
        flat: bool = False,
        force: bool = False,
        replace: bool = False,
        source_provider: str = "local",
        source_id: str | None = None,
        source_file_id: str | None = None,
        source_url: str | None = None,
        source_meta: dict[str, object] | None = None,
        category: str | None = None,
        categories: list[str] | None = None,
        notes: str | None = None,
        requires: list[str] | str | None = None,
        reject_duplicates: bool = False,
        allow_unsafe: bool = False,
        keep_rollback: bool = True,
    ) -> InstallReport:
        """Extract, enforce Sims 4 depth rules, stage, record, and optionally link a mod."""
        source_path = source_path.expanduser()
        mod_slug = normalize_slug(slug or source_path.name)
        mod_name = display_name or (slug or source_path.stem)

        existing = self.db.get_mod(mod_slug)
        if existing is not None and not replace:
            raise ModAlreadyExistsError(
                f"Mod {mod_slug!r} is already installed. Use --replace to overwrite/upgrade it."
            )

        self.paths.ensure_dirs()
        archive_hash = sha256_file(source_path) if source_path.is_file() else None

        with tempfile.TemporaryDirectory(prefix="llamapkg-extract-") as tmp_raw:
            tmp_dir = Path(tmp_raw)
            extract_source(source_path, tmp_dir)
            payload_root = unwrap_single_root(tmp_dir)

            sec_warnings: list[str] = []
            if self.config.security.scan_on_install:
                from llamapkg.security import SecurityThreatError, scan_path_security

                sec_report = scan_path_security(
                    payload_root,
                    owner_slug_default=mod_slug,
                    target_label=source_path.name,
                    security_config=self.config.security,
                )
                if sec_report.has_blocking_threats and not allow_unsafe:
                    raise SecurityThreatError(sec_report)
                for finding in sec_report.findings:
                    loc = (
                        f"{finding.relative_path}::{finding.member_path}"
                        if finding.member_path
                        else finding.relative_path
                    )
                    sec_warnings.append(
                        f"Security [{finding.severity.upper()}]: {finding.title} ({loc})"
                    )

            planned, hoisted, skipped_tray, ignored_junk, warnings = self._plan_files(
                payload_root, mod_slug, flat=flat
            )
            warnings.extend(sec_warnings)

            # Check conflicts before mutating Mods/ or staging.
            rel_mods_list = [p.rel_mods_path for p in planned]
            if enabled:
                # If replacing an existing mod, ignore its own currently deployed paths during check.
                own_old_paths = (
                    {f.rel_mods_path for f in existing.files} if existing is not None else set()
                )
                check_paths = [p for p in rel_mods_list if p not in own_old_paths]
                self._check_deploy_conflicts(check_paths, slug=mod_slug, force=force)

            # Build new staging directory in a sibling temp folder for atomic swap.
            stage_parent = self.paths.staging_dir
            stage_parent.mkdir(parents=True, exist_ok=True)
            target_stage_dir = stage_parent / mod_slug
            new_stage_tmp = Path(tempfile.mkdtemp(prefix=f".staging-{mod_slug}-", dir=stage_parent))
            backup_stage_dir: Path | None = None
            file_records: list[ModFileRecord] = []

            try:
                for item in planned:
                    staged_file = new_stage_tmp / item.rel_stage_path
                    staged_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item.src_path, staged_file)
                    file_records.append(
                        ModFileRecord(
                            rel_stage_path=item.rel_stage_path,
                            rel_mods_path=item.rel_mods_path,
                            file_type=item.file_type,
                            sha256=sha256_file(staged_file),
                            size_bytes=staged_file.stat().st_size,
                        )
                    )

                # Import duplicate check against already-installed mods (exact SHA-256 + same filename).
                from llamapkg.duplicates import find_import_duplicates

                incoming_sig = [
                    (Path(fr.rel_mods_path).name, fr.sha256)
                    for fr in file_records
                    if fr.file_type in {"package", "ts4script"}
                ]
                exact_dups, name_dups = find_import_duplicates(
                    incoming_sig,
                    db=self.db,
                    exclude_slug=mod_slug if (existing is not None and replace) else None,
                    archive_sha256=archive_hash,
                )
                if reject_duplicates and exact_dups:
                    raise DuplicateModError(" ".join(exact_dups))
                warnings.extend(exact_dups)
                warnings.extend(name_dups)

                if existing is not None and existing.enabled:
                    self._undeploy_files(
                        existing.files,
                        staging_path=existing.staging_path,
                        deploy_mode=existing.deploy_mode,
                    )

                if target_stage_dir.exists():
                    backup_stage_dir = stage_parent / f".backup-{mod_slug}-{os.getpid()}"
                    if backup_stage_dir.exists():
                        shutil.rmtree(backup_stage_dir)
                    target_stage_dir.rename(backup_stage_dir)

                new_stage_tmp.rename(target_stage_dir)

                deployed_count = 0
                effective_deploy_mode = self.config.deploy_mode
                if enabled:
                    deployed_count = self._deploy_files(
                        target_stage_dir,
                        file_records,
                        deploy_mode=self.config.deploy_mode,
                        force=force,
                    )
                    effective_deploy_mode = self.last_effective_deploy_mode

                now = utc_now_iso()
                if categories is not None:
                    resolved_cats = parse_categories(categories)
                elif category is not None and category.strip():
                    resolved_cats = parse_categories(category)
                elif existing is not None:
                    resolved_cats = list(existing.categories)
                else:
                    resolved_cats = []
                from llamapkg.db import parse_requires
                from llamapkg.gameversion import read_game_version

                resolved_notes = (
                    notes.strip() or None
                    if notes is not None
                    else (existing.notes if existing is not None else None)
                )
                resolved_requires = (
                    parse_requires(requires, exclude_slug=mod_slug)
                    if requires is not None
                    else (list(existing.requires) if existing is not None else [])
                )
                detected_gv, _ = read_game_version(
                    self.mods_dir.parent if self.mods_dir.name.lower() == "mods" else None
                )
                resolved_game_ver = detected_gv or (existing.game_version if existing is not None else None)
                record = ModRecord(
                    slug=mod_slug,
                    name=mod_name,
                    version=version,
                    enabled=enabled,
                    source_provider=source_provider,
                    source_id=source_id,
                    source_file_id=source_file_id,
                    source_url=source_url,
                    source_meta=dict(source_meta) if source_meta else {},
                    category=resolved_cats[0] if resolved_cats else None,
                    categories=resolved_cats,
                    staging_path=mod_slug,
                    deploy_mode=effective_deploy_mode,
                    archive_sha256=archive_hash,
                    installed_at=existing.installed_at if existing else now,
                    updated_at=now,
                    notes=resolved_notes,
                    requires=resolved_requires,
                    game_version=resolved_game_ver,
                    load_priority=(
                        existing.load_priority
                        if existing is not None
                        else DEFAULT_LOAD_PRIORITY
                    ),
                    files=file_records,
                )
                saved = self.db.save_mod(record)
                if saved.load_priority != DEFAULT_LOAD_PRIORITY:
                    from llamapkg.priority import sync_resource_cfg_priorities

                    sync_resource_cfg_priorities(self.mods_dir, self.db)

                rollback_snapshot_id: str | None = None
                if backup_stage_dir and backup_stage_dir.exists():
                    if existing is not None and replace and keep_rollback:
                        from llamapkg.rollback import capture_rollback_snapshot

                        snap = capture_rollback_snapshot(
                            existing,
                            backup_stage_dir,
                            paths=self.paths,
                            replaced_by_version=saved.version,
                            move_stage_dir=True,
                        )
                        rollback_snapshot_id = snap.snapshot_id
                    else:
                        shutil.rmtree(backup_stage_dir)

                return InstallReport(
                    mod=saved,
                    deployed_count=deployed_count,
                    hoisted_scripts=hoisted,
                    skipped_tray_files=skipped_tray,
                    ignored_junk_count=ignored_junk,
                    warnings=warnings,
                    rollback_snapshot_id=rollback_snapshot_id,
                )
            except Exception:
                if new_stage_tmp.exists():
                    shutil.rmtree(new_stage_tmp, ignore_errors=True)
                if backup_stage_dir and backup_stage_dir.exists():
                    if target_stage_dir.exists():
                        shutil.rmtree(target_stage_dir, ignore_errors=True)
                    backup_stage_dir.rename(target_stage_dir)
                    if existing is not None and existing.enabled:
                        try:
                            self._deploy_files(
                                target_stage_dir,
                                existing.files,
                                deploy_mode=existing.deploy_mode,
                                force=True,
                            )
                        except Exception:
                            pass
                raise

    def enable(self, slug: str, *, force: bool = False) -> tuple[ModRecord, int]:
        """Link a staged mod into the active Mods/ directory."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ModNotFoundError(f"Mod {slug!r} is not installed.")

        stage_root = self.paths.staging_dir / mod.staging_path
        if not stage_root.is_dir():
            raise DeploymentError(
                f"Staging directory missing for {mod.slug!r}: {stage_root}"
            )

        stage_map = {f.rel_mods_path: f.rel_stage_path for f in mod.files}
        self._check_deploy_conflicts(
            [f.rel_mods_path for f in mod.files],
            slug=mod.slug,
            stage_root=stage_root,
            stage_map=stage_map,
            force=force,
        )
        deployed = self._deploy_files(
            stage_root,
            mod.files,
            deploy_mode=self.config.deploy_mode,
            force=force,
        )
        updated = self.db.set_enabled(
            mod.slug,
            True,
            deploy_mode=self.last_effective_deploy_mode,
        )
        if updated is None:
            raise ModNotFoundError(f"Mod {mod.slug!r} disappeared during enable.")
        if updated.load_priority != DEFAULT_LOAD_PRIORITY:
            from llamapkg.priority import sync_resource_cfg_priorities

            sync_resource_cfg_priorities(self.mods_dir, self.db)
        return updated, deployed

    def disable(self, slug: str) -> tuple[ModRecord, int]:
        """Remove a mod's deployed links/copies from Mods/ without deleting staged files."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ModNotFoundError(f"Mod {slug!r} is not installed.")
        removed = self._undeploy_files(
            mod.files,
            staging_path=mod.staging_path,
            deploy_mode=mod.deploy_mode,
        )
        updated = self.db.set_enabled(mod.slug, False)
        if updated is None:
            raise ModNotFoundError(f"Mod {mod.slug!r} disappeared during disable.")
        if updated.load_priority != DEFAULT_LOAD_PRIORITY:
            from llamapkg.priority import sync_resource_cfg_priorities

            sync_resource_cfg_priorities(self.mods_dir, self.db)
        return updated, removed

    def remove(
        self,
        slug: str,
        *,
        keep_staged: bool = False,
        permanent: bool = False,
    ) -> tuple[ModRecord, int]:
        """Disable, delete DB metadata, and move staged files to Trash (or delete permanently)."""
        from llamapkg.trash import trash_mod_files

        mod = self.db.get_mod(slug)
        if mod is None:
            raise ModNotFoundError(f"Mod {slug!r} is not installed.")
        removed = self._undeploy_files(
            mod.files,
            staging_path=mod.staging_path,
            deploy_mode=mod.deploy_mode,
        )
        stage_root = self.paths.staging_dir / mod.staging_path
        if not keep_staged:
            if permanent:
                if stage_root.exists():
                    shutil.rmtree(stage_root)
            else:
                trash_mod_files(mod, stage_root, paths=self.paths)
        self.db.delete_mod(mod.slug)
        if mod.load_priority != DEFAULT_LOAD_PRIORITY:
            from llamapkg.priority import sync_resource_cfg_priorities

            sync_resource_cfg_priorities(self.mods_dir, self.db)
        return mod, removed

    def rename(
        self,
        slug: str,
        *,
        new_slug: str | None = None,
        new_name: str | None = None,
    ) -> ModRecord:
        """Safely rename a mod's display name and/or package slug (updating staging & links)."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ModNotFoundError(f"Mod {slug!r} is not installed.")

        target_name = new_name.strip() if (new_name is not None and new_name.strip()) else mod.name
        target_slug = normalize_slug(new_slug) if (new_slug is not None and new_slug.strip()) else mod.slug

        if target_slug == mod.slug:
            updated = self.db.update_mod_details(mod.slug, name=target_name)
            if updated is None:
                raise ModNotFoundError(f"Mod {mod.slug!r} disappeared during rename.")
            return updated

        if self.db.get_mod(target_slug) is not None:
            raise ModAlreadyExistsError(f"Cannot rename to {target_slug!r}: slug already exists.")

        old_stage_dir = self.paths.staging_dir / mod.staging_path
        new_stage_dir = self.paths.staging_dir / target_slug
        if new_stage_dir.exists():
            raise ModAlreadyExistsError(f"Staging directory already exists: {new_stage_dir}")

        # Build updated file records replacing leading `<old_slug>/` folder prefix if present.
        new_files: list[ModFileRecord] = []
        old_prefix = f"{mod.slug}/"
        for mf in mod.files:
            if mf.rel_mods_path.startswith(old_prefix):
                updated_rel = f"{target_slug}/{mf.rel_mods_path[len(old_prefix):]}"
            else:
                updated_rel = mf.rel_mods_path
            new_files.append(
                ModFileRecord(
                    rel_stage_path=mf.rel_stage_path,
                    rel_mods_path=updated_rel,
                    file_type=mf.file_type,
                    sha256=mf.sha256,
                    size_bytes=mf.size_bytes,
                )
            )

        was_enabled = mod.enabled
        if was_enabled:
            own_old = {f.rel_mods_path for f in mod.files}
            check_new = [f.rel_mods_path for f in new_files if f.rel_mods_path not in own_old]
            self._check_deploy_conflicts(check_new, slug=mod.slug, force=False)
            self._undeploy_files(
                mod.files,
                staging_path=mod.staging_path,
                deploy_mode=mod.deploy_mode,
            )

        stage_renamed = False
        moved_covers: list[tuple[Path, Path]] = []
        try:
            if old_stage_dir.exists():
                old_stage_dir.rename(new_stage_dir)
                stage_renamed = True

            if was_enabled:
                self._deploy_files(
                    new_stage_dir,
                    new_files,
                    deploy_mode=mod.deploy_mode,
                    force=False,
                )

            # Migrate any uploaded custom cover photo and cached thumbnails to the new slug.
            old_cover_key = normalize_slug(mod.slug)
            new_cover_key = normalize_slug(target_slug)
            if old_cover_key != new_cover_key:
                for cover_dir in (self.paths.data_dir / "covers", self.paths.cache_dir / "covers"):
                    if not cover_dir.is_dir():
                        continue
                    # Drop stale negative-cache marker for target slug before migrating.
                    (cover_dir / f"{new_cover_key}.none").unlink(missing_ok=True)
                    for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
                        old_cov = cover_dir / f"{old_cover_key}{ext}"
                        if old_cov.is_file():
                            new_cov = cover_dir / f"{new_cover_key}{ext}"
                            if new_cov.exists():
                                new_cov.unlink(missing_ok=True)
                            old_cov.rename(new_cov)
                            moved_covers.append((old_cov, new_cov))

            # Update DB atomically: delete old row and insert updated slug row preserving metadata.
            self.db.delete_mod(mod.slug)
            saved = self.db.save_mod(
                ModRecord(
                    slug=target_slug,
                    name=target_name,
                    version=mod.version,
                    enabled=was_enabled,
                    source_provider=mod.source_provider,
                    source_id=mod.source_id,
                    source_file_id=mod.source_file_id,
                    source_url=mod.source_url,
                    source_meta=dict(mod.source_meta),
                    category=mod.category,
                    categories=list(mod.categories),
                    staging_path=target_slug,
                    deploy_mode=mod.deploy_mode,
                    archive_sha256=mod.archive_sha256,
                    installed_at=mod.installed_at,
                    updated_at=utc_now_iso(),
                    notes=mod.notes,
                    requires=list(mod.requires),
                    game_version=mod.game_version,
                    load_priority=mod.load_priority,
                    files=new_files,
                )
            )
            return saved
        except Exception:
            for old_cov, new_cov in reversed(moved_covers):
                try:
                    if new_cov.is_file() and not old_cov.exists():
                        new_cov.rename(old_cov)
                except OSError:
                    pass
            if stage_renamed and new_stage_dir.exists() and not old_stage_dir.exists():
                new_stage_dir.rename(old_stage_dir)
            if was_enabled and old_stage_dir.exists():
                try:
                    self._deploy_files(
                        old_stage_dir,
                        mod.files,
                        deploy_mode=mod.deploy_mode,
                        force=True,
                    )
                except Exception:
                    pass
            raise
