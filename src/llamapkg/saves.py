# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Saves Backup & Rollback manager (`The Sims 4/saves/`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import zipfile

from llamapkg.archives import normalize_slug
from llamapkg.config import AppPaths
from llamapkg.db import utc_now_iso

SAVE_FILE_RE = re.compile(r"^Slot_[0-9a-fA-F]+\.save$", re.IGNORECASE)
SAVE_VER_RE = re.compile(r"^(Slot_[0-9a-fA-F]+\.save)\.ver\d+$", re.IGNORECASE)


@dataclass(slots=True)
class SaveSlotInfo:
    """Summary of a single primary Sims 4 save slot inside `The Sims 4/saves/`."""

    filename: str
    size_bytes: int
    modified_at: str
    version_backups: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SaveBackupRecord:
    """Metadata for a compressed point-in-time snapshot of `The Sims 4/saves/`."""

    backup_id: str
    label: str
    created_at: str
    saves_dir: str
    slot_count: int
    file_count: int
    original_size_bytes: int
    archive_size_bytes: int
    include_versions: bool
    archive_name: str
    slots: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SaveBackupRecord":
        return cls(
            backup_id=str(raw["backup_id"]),
            label=str(raw.get("label") or raw["backup_id"]),
            created_at=str(raw.get("created_at") or utc_now_iso()),
            saves_dir=str(raw.get("saves_dir") or ""),
            slot_count=int(raw.get("slot_count", 0)),
            file_count=int(raw.get("file_count", 0)),
            original_size_bytes=int(raw.get("original_size_bytes", 0)),
            archive_size_bytes=int(raw.get("archive_size_bytes", 0)),
            include_versions=bool(raw.get("include_versions", True)),
            archive_name=str(raw.get("archive_name") or f"{raw['backup_id']}.zip"),
            slots=[str(s) for s in (raw.get("slots") or [])],
        )


@dataclass(slots=True)
class SaveRestoreResult:
    """Outcome of restoring a Sims 4 saves backup snapshot."""

    backup: SaveBackupRecord
    restored_files: int
    safety_backup: SaveBackupRecord | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup": self.backup.to_dict(),
            "restored_files": self.restored_files,
            "safety_backup": self.safety_backup.to_dict() if self.safety_backup else None,
        }


def save_backups_dir(paths: AppPaths) -> Path:
    return paths.data_dir / "save_backups"


def _is_save_backup_target(fname: str, *, include_versions: bool) -> bool:
    if SAVE_FILE_RE.match(fname):
        return True
    if include_versions and SAVE_VER_RE.match(fname):
        return True
    return False


def list_save_slots(saves_dir: Path) -> list[SaveSlotInfo]:
    """List primary Sims 4 save slots (`Slot_*.save`) in `saves_dir`, newest first."""
    saves_root = saves_dir.expanduser()
    if not saves_root.is_dir():
        return []

    ver_counts: dict[str, int] = {}
    primaries: list[Path] = []
    for child in saves_root.iterdir():
        if not child.is_file():
            continue
        if SAVE_FILE_RE.match(child.name):
            primaries.append(child)
        else:
            m = SAVE_VER_RE.match(child.name)
            if m:
                base = m.group(1).lower()
                ver_counts[base] = ver_counts.get(base, 0) + 1

    slots: list[SaveSlotInfo] = []
    for p in primaries:
        try:
            st = p.stat()
        except OSError:
            continue
        mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
        slots.append(
            SaveSlotInfo(
                filename=p.name,
                size_bytes=st.st_size,
                modified_at=mtime_iso,
                version_backups=ver_counts.get(p.name.lower(), 0),
            )
        )
    slots.sort(key=lambda s: (s.modified_at, s.filename.lower()), reverse=True)
    return slots


def _make_backup_id(root: Path, label: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = normalize_slug(label) if (label and label.strip()) else "snapshot"
    base = f"{stamp}-{slug}"
    candidate = base
    counter = 2
    while (root / f"{candidate}.json").exists() or (root / f"{candidate}.zip").exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _write_json_atomic(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".save-meta-", suffix=".json", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def create_save_backup(
    saves_dir: Path,
    *,
    paths: AppPaths,
    label: str | None = None,
    include_versions: bool = True,
) -> SaveBackupRecord:
    """Create a compressed zip snapshot of `The Sims 4/saves/`."""
    saves_root = saves_dir.expanduser()
    if not saves_root.is_dir():
        raise FileNotFoundError(f"Sims 4 saves directory does not exist: {saves_root}")

    files_to_pack = sorted(
        (
            p
            for p in saves_root.iterdir()
            if p.is_file() and _is_save_backup_target(p.name, include_versions=include_versions)
        ),
        key=lambda p: p.name.lower(),
    )
    if not files_to_pack:
        raise ValueError(f"No Sims 4 save files (Slot_*.save) found in {saves_root}.")

    out_dir = save_backups_dir(paths)
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_label = (label or "").strip() or f"Saves Snapshot ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
    backup_id = _make_backup_id(out_dir, label)
    archive_name = f"{backup_id}.zip"
    archive_path = out_dir / archive_name
    meta_path = out_dir / f"{backup_id}.json"

    orig_bytes = 0
    primary_slots: list[str] = []

    fd, tmp_zip = tempfile.mkstemp(prefix=".save-zip-", suffix=".zip", dir=out_dir)
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for fpath in files_to_pack:
                orig_bytes += fpath.stat().st_size
                if SAVE_FILE_RE.match(fpath.name):
                    primary_slots.append(fpath.name)
                zf.write(fpath, arcname=fpath.name)
        os.replace(tmp_zip, archive_path)
    except Exception:
        try:
            os.unlink(tmp_zip)
        except OSError:
            pass
        raise

    record = SaveBackupRecord(
        backup_id=backup_id,
        label=clean_label,
        created_at=utc_now_iso(),
        saves_dir=str(saves_root),
        slot_count=len(primary_slots),
        file_count=len(files_to_pack),
        original_size_bytes=orig_bytes,
        archive_size_bytes=archive_path.stat().st_size,
        include_versions=include_versions,
        archive_name=archive_name,
        slots=primary_slots,
    )
    _write_json_atomic(meta_path, record.to_dict())
    return record


def list_save_backups(paths: AppPaths) -> list[SaveBackupRecord]:
    """List all stored Sims 4 save backups, newest first."""
    out_dir = save_backups_dir(paths)
    if not out_dir.is_dir():
        return []
    records: list[SaveBackupRecord] = []
    for meta_file in out_dir.glob("*.json"):
        try:
            raw = json.loads(meta_file.read_text(encoding="utf-8"))
            rec = SaveBackupRecord.from_dict(raw)
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            continue
        if (out_dir / rec.archive_name).is_file():
            records.append(rec)
    records.sort(key=lambda r: (r.created_at, r.backup_id), reverse=True)
    return records


def resolve_save_backup(paths: AppPaths, query: str) -> SaveBackupRecord:
    """Resolve a save backup by exact backup_id, unique prefix, or latest matching label."""
    needle = query.strip()
    if not needle:
        raise ValueError("Specify a save backup ID or label.")
    items = list_save_backups(paths)
    for item in items:
        if item.backup_id == needle:
            return item
    low = needle.lower()
    for item in items:
        if item.label.lower() == low:
            return item
    prefixes = [i for i in items if i.backup_id.lower().startswith(low)]
    if len(prefixes) == 1:
        return prefixes[0]
    if len(prefixes) > 1:
        raise ValueError(f"Ambiguous save backup prefix {query!r}; matches {len(prefixes)} backups.")
    raise ValueError(f"No save backup matching {query!r} found.")


def restore_save_backup(
    query: str,
    *,
    saves_dir: Path,
    paths: AppPaths,
    create_safety_backup: bool = True,
) -> SaveRestoreResult:
    """Restore a compressed saves snapshot back into `The Sims 4/saves/`.

    Automatically snapshots existing saves first (unless `create_safety_backup=False`) so
    rollbacks are always reversible.
    """
    record = resolve_save_backup(paths, query)
    out_dir = save_backups_dir(paths)
    archive_path = out_dir / record.archive_name
    if not archive_path.is_file():
        raise FileNotFoundError(f"Save backup archive missing: {archive_path}")

    saves_root = saves_dir.expanduser()
    saves_root.mkdir(parents=True, exist_ok=True)

    # Validate zip archive members before mutating live saves (prevent zip-slip).
    with zipfile.ZipFile(archive_path, "r") as zf:
        members = [info for info in zf.infolist() if not info.is_dir()]
        for info in members:
            name = Path(info.filename).name
            if name != info.filename or ".." in info.filename or not _is_save_backup_target(name, include_versions=True):
                raise ValueError(f"Refusing unsafe or non-save archive member: {info.filename!r}")

    # Take an automatic pre-restore safety snapshot if live saves currently exist.
    safety: SaveBackupRecord | None = None
    if create_safety_backup and list_save_slots(saves_root):
        safety = create_save_backup(
            saves_root,
            paths=paths,
            label=f"pre-restore ({record.label})",
            include_versions=True,
        )

    # Remove existing Slot_*.save / .ver* files so the restored snapshot matches cleanly
    # (never touches `scratch/` or unrelated user files).
    for existing in list(saves_root.iterdir()):
        if existing.is_file() and _is_save_backup_target(existing.name, include_versions=True):
            existing.unlink(missing_ok=True)

    restored = 0
    with zipfile.ZipFile(archive_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            dest = saves_root / Path(info.filename).name
            with zf.open(info, "r") as src, dest.open("wb") as dst:
                dst.write(src.read())
            restored += 1

    return SaveRestoreResult(
        backup=record,
        restored_files=restored,
        safety_backup=safety,
    )


def delete_save_backup(query: str, *, paths: AppPaths) -> SaveBackupRecord:
    """Permanently delete a stored save backup archive and its metadata."""
    record = resolve_save_backup(paths, query)
    out_dir = save_backups_dir(paths)
    (out_dir / record.archive_name).unlink(missing_ok=True)
    (out_dir / f"{record.backup_id}.json").unlink(missing_ok=True)
    return record
