"""Recoverable local Trash bin for safely deleted LlamaPkg mods and Tray items."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from llamapkg.archives import normalize_slug
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.models import ModFileRecord, ModRecord

TRASH_SCHEMA_VERSION = 1


@dataclass(slots=True)
class TrashItemRecord:
    """Metadata for a recoverable mod or Tray item stored in `~/.local/share/llamapkg/trash/`."""

    trash_id: str
    kind: str  # "mod" | "tray"
    slug: str
    name: str
    version: str
    deleted_at: str
    was_enabled: bool
    file_count: int
    size_bytes: int
    metadata: dict[str, Any]
    schema_version: int = TRASH_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TrashItemRecord":
        return cls(
            schema_version=int(raw.get("schema_version", TRASH_SCHEMA_VERSION)),
            trash_id=str(raw["trash_id"]),
            kind=str(raw["kind"]),
            slug=str(raw["slug"]),
            name=str(raw.get("name") or raw["slug"]),
            version=str(raw.get("version") or "local"),
            deleted_at=str(raw.get("deleted_at") or utc_now_iso()),
            was_enabled=bool(raw.get("was_enabled", True)),
            file_count=int(raw.get("file_count", 0)),
            size_bytes=int(raw.get("size_bytes", 0)),
            metadata=dict(raw.get("metadata") or {}),
        )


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


def _make_trash_id(paths: AppPaths, kind: str, slug: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = f"{stamp}-{kind}-{normalize_slug(slug)}"
    candidate = base
    counter = 2
    while (paths.trash_dir / candidate).exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _write_manifest(entry_dir: Path, record: TrashItemRecord) -> None:
    target = entry_dir / "manifest.json"
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest-", suffix=".json", dir=entry_dir)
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


def trash_mod_files(
    mod: ModRecord,
    stage_dir: Path,
    *,
    paths: AppPaths,
) -> TrashItemRecord:
    """Move a staged mod directory into Trash with full recoverable metadata."""
    paths.trash_dir.mkdir(parents=True, exist_ok=True)
    trash_id = _make_trash_id(paths, "mod", mod.slug)
    entry_dir = paths.trash_dir / trash_id
    entry_dir.mkdir(parents=True, exist_ok=True)
    payload_dir = entry_dir / "payload"

    try:
        if stage_dir.exists():
            shutil.move(str(stage_dir), str(payload_dir))
        else:
            payload_dir.mkdir(parents=True, exist_ok=True)

        size_bytes = _dir_size_bytes(payload_dir)
        record = TrashItemRecord(
            trash_id=trash_id,
            kind="mod",
            slug=mod.slug,
            name=mod.name,
            version=mod.version,
            deleted_at=utc_now_iso(),
            was_enabled=mod.enabled,
            file_count=len(mod.files),
            size_bytes=size_bytes,
            metadata=mod.to_dict(),
        )
        _write_manifest(entry_dir, record)
        return record
    except Exception:
        # Roll back move if manifest creation failed.
        if payload_dir.exists() and not stage_dir.exists():
            try:
                shutil.move(str(payload_dir), str(stage_dir))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise


def trash_tray_files(
    tray_record: Any,
    *,
    paths: AppPaths,
    tray_dir: Path,
    stage_dir: Path,
) -> TrashItemRecord:
    """Move staged or in-game Tray files into Trash with full recoverable metadata."""
    paths.trash_dir.mkdir(parents=True, exist_ok=True)
    trash_id = _make_trash_id(paths, "tray", tray_record.slug)
    entry_dir = paths.trash_dir / trash_id
    entry_dir.mkdir(parents=True, exist_ok=True)
    payload_dir = entry_dir / "payload"

    try:
        if stage_dir.is_dir():
            shutil.move(str(stage_dir), str(payload_dir))
        else:
            payload_dir.mkdir(parents=True, exist_ok=True)
            for fname in tray_record.files:
                src = tray_dir / fname
                if src.is_file() and not src.is_symlink():
                    shutil.copy2(src, payload_dir / fname)

        size_bytes = _dir_size_bytes(payload_dir)
        record = TrashItemRecord(
            trash_id=trash_id,
            kind="tray",
            slug=tray_record.slug,
            name=tray_record.name,
            version=tray_record.deploy_mode,
            deleted_at=utc_now_iso(),
            was_enabled=True,
            file_count=len(tray_record.files),
            size_bytes=size_bytes,
            metadata=tray_record.to_dict(),
        )
        _write_manifest(entry_dir, record)
        return record
    except Exception:
        if payload_dir.exists() and not stage_dir.exists() and tray_record.deploy_mode != "in-game":
            try:
                shutil.move(str(payload_dir), str(stage_dir))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise


def trash_unmanaged_mod_file(
    file_path: Path,
    *,
    mods_dir: Path,
    paths: AppPaths,
) -> TrashItemRecord:
    """Move a single unmanaged file inside Mods/ into recoverable Trash."""
    file_path = file_path.expanduser()
    mods_root = mods_dir.expanduser().resolve()
    rel_path = file_path.resolve().relative_to(mods_root).as_posix()

    paths.trash_dir.mkdir(parents=True, exist_ok=True)
    trash_id = _make_trash_id(paths, "file", file_path.stem)
    entry_dir = paths.trash_dir / trash_id
    entry_dir.mkdir(parents=True, exist_ok=True)
    payload_dir = entry_dir / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    dest_payload = payload_dir / file_path.name

    try:
        shutil.move(str(file_path), str(dest_payload))
        size_bytes = dest_payload.stat().st_size if dest_payload.is_file() else 0
        record = TrashItemRecord(
            trash_id=trash_id,
            kind="file",
            slug=normalize_slug(file_path.stem),
            name=file_path.name,
            version="unmanaged",
            deleted_at=utc_now_iso(),
            was_enabled=True,
            file_count=1,
            size_bytes=size_bytes,
            metadata={"rel_mods_path": rel_path, "filename": file_path.name},
        )
        _write_manifest(entry_dir, record)
        return record
    except Exception:
        if dest_payload.exists() and not file_path.exists():
            try:
                shutil.move(str(dest_payload), str(file_path))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise


def list_trash_items(paths: AppPaths) -> list[TrashItemRecord]:
    """List all recoverable items currently in Trash, newest first."""
    if not paths.trash_dir.is_dir():
        return []
    items: list[TrashItemRecord] = []
    for child in paths.trash_dir.iterdir():
        manifest = child / "manifest.json"
        if not child.is_dir() or not manifest.is_file():
            continue
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            items.append(TrashItemRecord.from_dict(raw))
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            continue
    items.sort(key=lambda r: (r.deleted_at, r.trash_id), reverse=True)
    return items


def resolve_trash_item(paths: AppPaths, query: str) -> TrashItemRecord:
    """Resolve a trash entry by exact trash_id, unique prefix, or latest matching slug."""
    needle = query.strip()
    if not needle:
        raise ValueError("Specify a Trash ID or mod/tray slug.")
    items = list_trash_items(paths)
    # 1. Exact trash_id match
    for item in items:
        if item.trash_id == needle:
            return item
    # 2. Exact slug match (newest first because items are sorted descending)
    low = needle.lower()
    for item in items:
        if item.slug.lower() == low:
            return item
    # 3. Prefix match on trash_id
    prefixes = [i for i in items if i.trash_id.lower().startswith(low)]
    if len(prefixes) == 1:
        return prefixes[0]
    if len(prefixes) > 1:
        raise ValueError(f"Ambiguous Trash ID prefix {query!r}; matches {len(prefixes)} items.")
    raise ValueError(f"No item matching {query!r} found in Trash.")


def restore_trash_item(
    query: str,
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path | None = None,
    tray_dir: Path | None = None,
    force: bool = False,
) -> TrashItemRecord:
    """Restore a trashed mod or Tray item back to its active staging, DB/index, and game folder."""
    record = resolve_trash_item(paths, query)
    entry_dir = paths.trash_dir / record.trash_id
    payload_dir = entry_dir / "payload"
    if not payload_dir.is_dir():
        raise FileNotFoundError(f"Trash payload missing for {record.trash_id}: {payload_dir}")

    if record.kind == "mod":
        from llamapkg.installer import ModAlreadyExistsError, ModManager

        if mods_dir is None:
            raise FileNotFoundError("Mods directory is not configured or detected.")
        meta = record.metadata
        slug = str(meta.get("slug") or record.slug)
        if db.get_mod(slug) is not None:
            raise ModAlreadyExistsError(
                f"Cannot restore {slug!r} from Trash: a mod with that slug is already installed."
            )
        paths.ensure_dirs()
        stage_rel = str(meta.get("staging_path") or slug)
        target_stage = paths.staging_dir / stage_rel
        if target_stage.exists():
            raise ModAlreadyExistsError(
                f"Cannot restore {slug!r}: staging folder already exists at {target_stage}."
            )

        files = [
            ModFileRecord(
                rel_stage_path=str(f["rel_stage_path"]),
                rel_mods_path=str(f["rel_mods_path"]),
                file_type=str(f.get("file_type") or "package"),
                sha256=str(f.get("sha256") or ""),
                size_bytes=int(f.get("size_bytes") or 0),
            )
            for f in (meta.get("files") or [])
        ]

        manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
        if record.was_enabled:
            manager._check_deploy_conflicts([f.rel_mods_path for f in files], slug=slug, force=force)

        shutil.move(str(payload_dir), str(target_stage))
        try:
            if record.was_enabled:
                manager._deploy_files(
                    target_stage,
                    files,
                    deploy_mode=config.deploy_mode,
                    force=force,
                )
            now = utc_now_iso()
            restored_mod = ModRecord(
                slug=slug,
                name=str(meta.get("name") or record.name),
                version=str(meta.get("version") or record.version),
                enabled=record.was_enabled,
                source_provider=str(meta.get("source_provider") or "local"),
                source_id=meta.get("source_id") or None,
                source_file_id=meta.get("source_file_id") or None,
                source_url=meta.get("source_url") or None,
                source_meta=dict(meta.get("source_meta") or {}),
                category=meta.get("category") or None,
                categories=list(meta.get("categories") or []),
                staging_path=stage_rel,
                deploy_mode=config.deploy_mode,
                archive_sha256=meta.get("archive_sha256") or None,
                installed_at=str(meta.get("installed_at") or now),
                updated_at=now,
                notes=meta.get("notes") or None,
                requires=list(meta.get("requires") or []),
                files=files,
            )
            db.save_mod(restored_mod)
        except Exception:
            if target_stage.exists() and not payload_dir.exists():
                try:
                    shutil.move(str(target_stage), str(payload_dir))
                except OSError:
                    pass
            raise

        shutil.rmtree(entry_dir, ignore_errors=True)
        return record

    if record.kind == "tray":
        from llamapkg.installer import DeploymentConflictError, DeploymentError, LlamaPkgError
        from llamapkg.tray import (
            TrayItemRecord,
            _load_tray_index,
            _save_tray_index,
            _tray_staging_root,
        )

        if tray_dir is None:
            raise FileNotFoundError("Tray directory is not configured or detected.")
        trec = TrayItemRecord.from_dict(record.metadata)
        index = _load_tray_index(paths)
        key = normalize_slug(trec.slug)
        if key in index:
            raise LlamaPkgError(
                f"Cannot restore Tray item {trec.slug!r}: an item with that slug is already installed."
            )

        tray_dir.mkdir(parents=True, exist_ok=True)
        if not force:
            collisions = [
                fname
                for fname in trec.files
                if (tray_dir / fname).exists() or (tray_dir / fname).is_symlink()
            ]
            if collisions:
                raise DeploymentConflictError(
                    f"Tray file(s) already exist in Tray/: {', '.join(collisions[:5])}. Pass --force to overwrite."
                )

        if trec.deploy_mode == "in-game":
            for fname in trec.files:
                src = payload_dir / fname
                dest = tray_dir / fname
                if src.is_file():
                    if dest.exists() or dest.is_symlink():
                        dest.unlink()
                    shutil.move(str(src), str(dest))
        else:
            stage_root = _tray_staging_root(paths)
            stage_root.mkdir(parents=True, exist_ok=True)
            target_stage = stage_root / trec.slug
            if target_stage.exists():
                shutil.rmtree(target_stage)
            shutil.move(str(payload_dir), str(target_stage))
            created: list[Path] = []
            try:
                for fname in trec.files:
                    src = (target_stage / fname).resolve()
                    dest = tray_dir / fname
                    if dest.exists() or dest.is_symlink():
                        dest.unlink()
                    if config.deploy_mode == "symlink":
                        os.symlink(src, dest)
                    elif config.deploy_mode == "hardlink":
                        os.link(src, dest)
                    elif config.deploy_mode == "copy":
                        shutil.copy2(src, dest)
                    else:
                        raise DeploymentError(f"Unsupported deploy_mode: {config.deploy_mode!r}")
                    created.append(dest)
            except OSError as exc:
                for p in reversed(created):
                    p.unlink(missing_ok=True)
                if target_stage.exists() and not payload_dir.exists():
                    shutil.move(str(target_stage), str(payload_dir))
                raise DeploymentError(f"Failed restoring Tray files: {exc}") from exc
            trec.deploy_mode = config.deploy_mode

        index[key] = trec
        _save_tray_index(paths, index)
        shutil.rmtree(entry_dir, ignore_errors=True)
        return record

    if record.kind == "file":
        from llamapkg.installer import DeploymentConflictError

        if mods_dir is None:
            raise FileNotFoundError("Mods directory is not configured or detected.")
        rel_path = str(record.metadata.get("rel_mods_path") or record.name)
        fname = str(record.metadata.get("filename") or Path(rel_path).name)
        src = payload_dir / fname
        if not src.is_file():
            raise FileNotFoundError(f"Trash file payload missing: {src}")
        dest = mods_dir / rel_path
        if (dest.exists() or dest.is_symlink()) and not force:
            raise DeploymentConflictError(
                f"Cannot restore {rel_path}: path already exists in Mods/. Pass --force to overwrite."
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() or dest.is_symlink():
            dest.unlink()
        shutil.move(str(src), str(dest))
        shutil.rmtree(entry_dir, ignore_errors=True)
        return record

    raise ValueError(f"Unsupported Trash item kind: {record.kind!r}")


def purge_trash_item(query: str, *, paths: AppPaths) -> TrashItemRecord:
    """Permanently delete a single item from Trash."""
    record = resolve_trash_item(paths, query)
    entry_dir = paths.trash_dir / record.trash_id
    if entry_dir.exists():
        shutil.rmtree(entry_dir)
    return record


def empty_trash(*, paths: AppPaths) -> tuple[int, int]:
    """Permanently delete all items in Trash. Returns `(removed_count, freed_bytes)`."""
    items = list_trash_items(paths)
    freed = 0
    for item in items:
        entry_dir = paths.trash_dir / item.trash_id
        freed += item.size_bytes
        if entry_dir.exists():
            shutil.rmtree(entry_dir)
    return len(items), freed
