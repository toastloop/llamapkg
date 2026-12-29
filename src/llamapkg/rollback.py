# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Pre-Update Version Rollback snapshots for safely reverting updated Sims 4 mods."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from llamapkg.archives import normalize_slug
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.installer import LlamaPkgError
from llamapkg.models import DEFAULT_LOAD_PRIORITY, ModFileRecord, ModRecord

ROLLBACK_SCHEMA_VERSION = 1
DEFAULT_MAX_ROLLBACKS_PER_MOD = 3


class RollbackError(LlamaPkgError):
    """Raised when a mod version rollback snapshot cannot be found or restored."""


@dataclass(slots=True)
class RollbackSnapshot:
    """Metadata for a pre-update mod version stored in `data_dir/rollbacks/<slug>/<snapshot_id>/`."""

    snapshot_id: str
    slug: str
    name: str
    version: str
    replaced_by_version: str | None
    captured_at: str
    was_enabled: bool
    file_count: int
    size_bytes: int
    metadata: dict[str, Any]
    schema_version: int = ROLLBACK_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RollbackSnapshot:
        return cls(
            schema_version=int(raw.get("schema_version", ROLLBACK_SCHEMA_VERSION)),
            snapshot_id=str(raw["snapshot_id"]),
            slug=str(raw["slug"]),
            name=str(raw.get("name") or raw["slug"]),
            version=str(raw.get("version") or "local"),
            replaced_by_version=(
                str(raw["replaced_by_version"]) if raw.get("replaced_by_version") else None
            ),
            captured_at=str(raw.get("captured_at") or utc_now_iso()),
            was_enabled=bool(raw.get("was_enabled", True)),
            file_count=int(raw.get("file_count", 0)),
            size_bytes=int(raw.get("size_bytes", 0)),
            metadata=dict(raw.get("metadata") or {}),
        )


@dataclass(slots=True)
class RollbackResult:
    """Outcome of rolling back an installed mod to a captured pre-update snapshot."""

    mod: ModRecord
    restored_from: RollbackSnapshot
    previous_version: str | None = None
    saved_replaced_snapshot: RollbackSnapshot | None = None
    deployed_count: int = 0
    cache_cleared: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mod": self.mod.to_dict(),
            "restored_from": self.restored_from.to_dict(),
            "previous_version": self.previous_version,
            "saved_replaced_snapshot": (
                self.saved_replaced_snapshot.to_dict()
                if self.saved_replaced_snapshot is not None
                else None
            ),
            "deployed_count": self.deployed_count,
            "cache_cleared": self.cache_cleared,
        }


def _dir_size_bytes(root: Path) -> int:
    total = 0
    if not root.exists():
        return 0
    for dirpath, _, filenames in os.walk(root):
        for fname in filenames:
            try:
                total += (Path(dirpath) / fname).stat().st_size
            except OSError:
                pass
    return total


def _make_snapshot_id(mod_rollback_dir: Path, version: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    ver_slug = normalize_slug(version or "local")[:32]
    base = f"{stamp}-{ver_slug}"
    candidate = base
    counter = 2
    while (mod_rollback_dir / candidate).exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _write_manifest(entry_dir: Path, record: RollbackSnapshot) -> None:
    target = entry_dir / "manifest.json"
    fd, tmp_name = tempfile.mkstemp(prefix=".rollback-", suffix=".json", dir=entry_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record.to_dict(), fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _snapshot_dir(paths: AppPaths, slug: str, snapshot_id: str) -> Path:
    return paths.rollbacks_dir / normalize_slug(slug) / snapshot_id


def capture_rollback_snapshot(
    mod: ModRecord,
    stage_dir: Path,
    *,
    paths: AppPaths,
    replaced_by_version: str | None = None,
    move_stage_dir: bool = False,
    max_per_mod: int = DEFAULT_MAX_ROLLBACKS_PER_MOD,
) -> RollbackSnapshot:
    """Archive a mod's current staged files and metadata before an update replaces them."""
    slug = normalize_slug(mod.slug)
    mod_dir = paths.rollbacks_dir / slug
    mod_dir.mkdir(parents=True, exist_ok=True)
    snapshot_id = _make_snapshot_id(mod_dir, mod.version)
    entry_dir = mod_dir / snapshot_id
    entry_dir.mkdir(parents=True, exist_ok=True)
    payload_dir = entry_dir / "payload"

    try:
        if stage_dir.is_dir():
            if move_stage_dir:
                shutil.move(str(stage_dir), str(payload_dir))
            else:
                shutil.copytree(stage_dir, payload_dir)
        else:
            payload_dir.mkdir(parents=True, exist_ok=True)

        size_bytes = _dir_size_bytes(payload_dir)
        record = RollbackSnapshot(
            snapshot_id=snapshot_id,
            slug=slug,
            name=mod.name,
            version=mod.version,
            replaced_by_version=replaced_by_version,
            captured_at=utc_now_iso(),
            was_enabled=mod.enabled,
            file_count=len(mod.files),
            size_bytes=size_bytes,
            metadata=mod.to_dict(),
        )
        _write_manifest(entry_dir, record)
    except Exception:
        if move_stage_dir and payload_dir.exists() and not stage_dir.exists():
            try:
                shutil.move(str(payload_dir), str(stage_dir))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise

    if max_per_mod > 0:
        prune_rollback_snapshots(paths, slug=slug, keep=max_per_mod)

    return record


def list_rollback_snapshots(
    paths: AppPaths,
    *,
    slug: str | None = None,
) -> list[RollbackSnapshot]:
    """List captured pre-update rollback snapshots, newest first."""
    root = paths.rollbacks_dir
    if not root.is_dir():
        return []

    mod_dirs: list[Path] = []
    if slug is not None:
        target = root / normalize_slug(slug)
        if target.is_dir():
            mod_dirs.append(target)
    else:
        mod_dirs = [p for p in sorted(root.iterdir()) if p.is_dir()]

    snapshots: list[RollbackSnapshot] = []
    for mod_dir in mod_dirs:
        for entry_dir in mod_dir.iterdir():
            if not entry_dir.is_dir():
                continue
            manifest = entry_dir / "manifest.json"
            if not manifest.is_file():
                continue
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8"))
                snapshots.append(RollbackSnapshot.from_dict(raw))
            except (OSError, KeyError, ValueError, json.JSONDecodeError):
                continue

    snapshots.sort(key=lambda s: (s.captured_at, s.snapshot_id), reverse=True)
    return snapshots


def find_rollback_snapshot(
    paths: AppPaths,
    slug: str,
    snapshot_id: str | None = None,
) -> RollbackSnapshot:
    """Resolve the latest snapshot for `slug` or match a specific `snapshot_id` / prefix."""
    norm_slug = normalize_slug(slug)
    snaps = list_rollback_snapshots(paths, slug=norm_slug)
    if not snaps:
        raise RollbackError(f"No pre-update rollback snapshots found for mod {slug!r}.")
    if not snapshot_id:
        return snaps[0]

    q = snapshot_id.strip().lower()
    exact = [s for s in snaps if s.snapshot_id.lower() == q]
    if exact:
        return exact[0]
    prefix = [s for s in snaps if s.snapshot_id.lower().startswith(q) or s.version.lower() == q]
    if len(prefix) == 1:
        return prefix[0]
    if len(prefix) > 1:
        ids = ", ".join(s.snapshot_id for s in prefix[:5])
        raise RollbackError(
            f"Ambiguous rollback snapshot {snapshot_id!r} for {slug!r}; matches: {ids}"
        )
    raise RollbackError(f"Rollback snapshot {snapshot_id!r} not found for mod {slug!r}.")


def delete_rollback_snapshot(
    paths: AppPaths,
    slug: str,
    snapshot_id: str,
) -> RollbackSnapshot:
    """Permanently delete a single rollback snapshot to reclaim disk space."""
    snap = find_rollback_snapshot(paths, slug, snapshot_id)
    entry_dir = _snapshot_dir(paths, snap.slug, snap.snapshot_id)
    if entry_dir.exists():
        shutil.rmtree(entry_dir)
    mod_dir = entry_dir.parent
    try:
        if mod_dir.is_dir() and not any(mod_dir.iterdir()):
            mod_dir.rmdir()
    except OSError:
        pass
    return snap


def prune_rollback_snapshots(
    paths: AppPaths,
    *,
    slug: str | None = None,
    keep: int = 0,
) -> tuple[int, int]:
    """Delete older rollback snapshots beyond `keep` per mod. Returns `(removed_count, freed_bytes)`."""
    keep_n = max(0, int(keep))
    snaps = list_rollback_snapshots(paths, slug=slug)
    by_slug: dict[str, list[RollbackSnapshot]] = {}
    for s in snaps:
        by_slug.setdefault(s.slug, []).append(s)

    removed = 0
    freed = 0
    for mod_slug, group in by_slug.items():
        # Group is already newest-first.
        for victim in group[keep_n:]:
            entry_dir = _snapshot_dir(paths, mod_slug, victim.snapshot_id)
            size = _dir_size_bytes(entry_dir)
            if entry_dir.exists():
                shutil.rmtree(entry_dir, ignore_errors=True)
                removed += 1
                freed += size
        mod_dir = paths.rollbacks_dir / mod_slug
        try:
            if mod_dir.is_dir() and not any(mod_dir.iterdir()):
                mod_dir.rmdir()
        except OSError:
            pass
    return removed, freed


def _reconstruct_mod_record(
    snap: RollbackSnapshot,
    *,
    current_mod: ModRecord | None,
    enabled: bool,
    deploy_mode: str,
) -> ModRecord:
    meta = dict(snap.metadata or {})
    raw_files = meta.get("files") or []
    files = [
        ModFileRecord(
            rel_stage_path=str(f["rel_stage_path"]),
            rel_mods_path=str(f["rel_mods_path"]),
            file_type=str(f.get("file_type") or "other"),
            sha256=str(f.get("sha256") or ""),
            size_bytes=int(f.get("size_bytes", 0)),
        )
        for f in raw_files
        if isinstance(f, dict) and f.get("rel_stage_path") and f.get("rel_mods_path")
    ]
    raw_cats = meta.get("categories")
    if isinstance(raw_cats, list):
        cats = [str(c) for c in raw_cats if str(c).strip()]
    elif meta.get("category"):
        cats = [str(meta["category"]).strip()]
    else:
        cats = list(current_mod.categories) if current_mod is not None else []

    raw_reqs = meta.get("requires")
    reqs = (
        [str(r) for r in raw_reqs if str(r).strip()]
        if isinstance(raw_reqs, list)
        else (list(current_mod.requires) if current_mod is not None else [])
    )
    raw_prio = meta.get(
        "load_priority",
        current_mod.load_priority if current_mod is not None else DEFAULT_LOAD_PRIORITY,
    )
    try:
        prio = int(raw_prio)
    except (TypeError, ValueError):
        prio = DEFAULT_LOAD_PRIORITY

    source_meta = meta.get("source_meta")
    now = utc_now_iso()
    return ModRecord(
        slug=snap.slug,
        name=str(meta.get("name") or snap.name),
        version=str(meta.get("version") or snap.version),
        enabled=enabled,
        source_provider=str(meta.get("source_provider") or "local"),
        source_id=meta.get("source_id") or None,
        source_file_id=meta.get("source_file_id") or None,
        source_url=meta.get("source_url") or None,
        source_meta=dict(source_meta) if isinstance(source_meta, dict) else {},
        category=cats[0] if cats else None,
        categories=cats,
        staging_path=snap.slug,
        deploy_mode=deploy_mode,
        archive_sha256=meta.get("archive_sha256") or None,
        installed_at=str(
            meta.get("installed_at")
            or (current_mod.installed_at if current_mod is not None else now)
        ),
        updated_at=now,
        notes=meta.get("notes") if "notes" in meta else (current_mod.notes if current_mod else None),
        requires=reqs,
        game_version=meta.get("game_version") or None,
        load_priority=prio,
        files=files,
    )


def rollback_mod(
    slug: str,
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    snapshot_id: str | None = None,
    game_data_dir: Path | None = None,
    clear_cache: bool = True,
    snapshot_current: bool = True,
    force: bool = False,
) -> RollbackResult:
    """Restore a mod to a captured pre-update version (and optionally snapshot the replaced version)."""
    from llamapkg.installer import ModManager

    snap = find_rollback_snapshot(paths, slug, snapshot_id)
    entry_dir = _snapshot_dir(paths, snap.slug, snap.snapshot_id)
    payload_dir = entry_dir / "payload"
    if not payload_dir.is_dir():
        raise RollbackError(
            f"Rollback snapshot {snap.snapshot_id!r} for {snap.slug!r} is missing its staged payload."
        )

    current_mod = db.get_mod(snap.slug)
    previous_version = current_mod.version if current_mod is not None else None
    target_enabled = current_mod.enabled if current_mod is not None else snap.was_enabled

    restored_preview = _reconstruct_mod_record(
        snap,
        current_mod=current_mod,
        enabled=target_enabled,
        deploy_mode=config.deploy_mode,
    )

    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

    # Check deploy conflicts against other mods before mutating anything.
    if target_enabled and restored_preview.files:
        own_old_paths = (
            {f.rel_mods_path for f in current_mod.files} if current_mod is not None else set()
        )
        check_paths = [
            f.rel_mods_path
            for f in restored_preview.files
            if f.rel_mods_path not in own_old_paths
        ]
        if check_paths:
            manager._check_deploy_conflicts(check_paths, slug=snap.slug, force=force)

    stage_parent = paths.staging_dir
    stage_parent.mkdir(parents=True, exist_ok=True)
    target_stage_dir = stage_parent / snap.slug
    new_stage_tmp = Path(tempfile.mkdtemp(prefix=f".rollback-stage-{snap.slug}-", dir=stage_parent))
    backup_stage_dir: Path | None = None

    try:
        shutil.copytree(payload_dir, new_stage_tmp, dirs_exist_ok=True)

        if current_mod is not None and current_mod.enabled:
            manager._undeploy_files(
                current_mod.files,
                staging_path=current_mod.staging_path,
                deploy_mode=current_mod.deploy_mode,
            )

        if target_stage_dir.exists():
            backup_stage_dir = stage_parent / f".rollback-prev-{snap.slug}-{os.getpid()}"
            if backup_stage_dir.exists():
                shutil.rmtree(backup_stage_dir)
            target_stage_dir.rename(backup_stage_dir)

        new_stage_tmp.rename(target_stage_dir)

        deployed_count = 0
        effective_mode = config.deploy_mode
        if target_enabled:
            deployed_count = manager._deploy_files(
                target_stage_dir,
                restored_preview.files,
                deploy_mode=config.deploy_mode,
                force=force,
            )
            effective_mode = manager.last_effective_deploy_mode

        restored_record = _reconstruct_mod_record(
            snap,
            current_mod=current_mod,
            enabled=target_enabled,
            deploy_mode=effective_mode,
        )
        saved = db.save_mod(restored_record)

        if saved.load_priority != DEFAULT_LOAD_PRIORITY:
            from llamapkg.priority import sync_resource_cfg_priorities

            sync_resource_cfg_priorities(mods_dir, db)

        # Save the replaced version into rollback history so rollback itself can be undone!
        saved_replaced_snap: RollbackSnapshot | None = None
        if snapshot_current and current_mod is not None and backup_stage_dir and backup_stage_dir.is_dir():
            saved_replaced_snap = capture_rollback_snapshot(
                current_mod,
                backup_stage_dir,
                paths=paths,
                replaced_by_version=saved.version,
                move_stage_dir=True,
            )
        elif backup_stage_dir and backup_stage_dir.exists():
            shutil.rmtree(backup_stage_dir, ignore_errors=True)

        # Remove the consumed snapshot cleanly (it is now the active version).
        shutil.rmtree(entry_dir, ignore_errors=True)
        try:
            if entry_dir.parent.is_dir() and not any(entry_dir.parent.iterdir()):
                entry_dir.parent.rmdir()
        except OSError:
            pass

        cache_cleared = False
        if clear_cache:
            gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else None)
            if gdir is not None:
                thumb = gdir / "localthumbcache.package"
                if thumb.is_file():
                    try:
                        thumb.unlink()
                        cache_cleared = True
                    except OSError:
                        pass

        return RollbackResult(
            mod=saved,
            restored_from=snap,
            previous_version=previous_version,
            saved_replaced_snapshot=saved_replaced_snap,
            deployed_count=deployed_count,
            cache_cleared=cache_cleared,
        )
    except Exception:
        shutil.rmtree(new_stage_tmp, ignore_errors=True)
        if backup_stage_dir is not None and backup_stage_dir.exists():
            if target_stage_dir.exists():
                shutil.rmtree(target_stage_dir, ignore_errors=True)
            backup_stage_dir.rename(target_stage_dir)
            if current_mod is not None and current_mod.enabled:
                try:
                    manager._deploy_files(
                        target_stage_dir,
                        current_mod.files,
                        deploy_mode=current_mod.deploy_mode,
                        force=True,
                    )
                except Exception:
                    pass
        raise
