# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Tray/ item manager and safe cache cleaner (`llamapkg tray` & `llamapkg cache clear`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
from typing import Any

from llamapkg.archives import (
    classify_file,
    extract_source,
    normalize_slug,
    sha256_file,
    unwrap_single_root,
)
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import utc_now_iso
from llamapkg.installer import (
    DeploymentConflictError,
    DeploymentError,
    LlamaPkgError,
    deploy_single_file,
    is_owned_deployed_file,
)
from llamapkg.logs import clear_log_files, discover_log_files

CACHE_FILE_GLOBS = (
    "localthumbcache.package",
    "avatarcache.package",
    "localsimtexturecache.package",
    "spotlight_*.package",
)
CACHE_SUBDIRS = ("cache", "cachestr", "onlinethumbnailcache")


@dataclass(slots=True)
class TrayItemRecord:
    """A lot, room, or household installed into The Sims 4/Tray/."""

    slug: str
    name: str
    files: list[str]
    deploy_mode: str
    installed_at: str
    has_companion_mods: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TrayItemRecord":
        return cls(
            slug=str(raw["slug"]),
            name=str(raw.get("name") or raw["slug"]),
            files=[str(f) for f in (raw.get("files") or [])],
            deploy_mode=str(raw.get("deploy_mode") or "symlink"),
            installed_at=str(raw.get("installed_at") or utc_now_iso()),
            has_companion_mods=bool(raw.get("has_companion_mods", False)),
        )


@dataclass(slots=True)
class CacheClearResult:
    """Summary of files cleared by `llamapkg cache clear`."""

    game_data_dir: Path
    dry_run: bool
    removed_files: list[str] = field(default_factory=list)
    freed_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_data_dir": str(self.game_data_dir),
            "dry_run": self.dry_run,
            "removed_count": len(self.removed_files),
            "freed_bytes": self.freed_bytes,
            "removed_files": list(self.removed_files),
        }


@dataclass(slots=True)
class TrayScanReport:
    """Summary of scanning The Sims 4/Tray/ for existing or in-game created items."""

    tray_dir: Path
    discovered: list[TrayItemRecord] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    already_tracked: int = 0
    total_items: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "tray_dir": str(self.tray_dir),
            "discovered_count": len(self.discovered),
            "discovered": [item.to_dict() for item in self.discovered],
            "pruned": list(self.pruned),
            "already_tracked": self.already_tracked,
            "total_items": self.total_items,
        }


def clear_sims4_cache(
    game_data_dir: Path,
    *,
    include_logs: bool = False,
    dry_run: bool = False,
) -> CacheClearResult:
    """Safely delete Sims 4 cache files (never touching saves/, Mods/, Tray/, or Options.ini)."""
    game_data_dir = game_data_dir.expanduser()
    if not game_data_dir.is_dir():
        raise FileNotFoundError(f"Sims 4 user data directory does not exist: {game_data_dir}")

    targets: list[Path] = []
    seen: set[Path] = set()

    for pattern in CACHE_FILE_GLOBS:
        for p in sorted(game_data_dir.glob(pattern)):
            if p.is_file() and p not in seen:
                seen.add(p)
                targets.append(p)

    for subdir_name in CACHE_SUBDIRS:
        subdir = game_data_dir / subdir_name
        if not subdir.is_dir():
            continue
        for p in sorted(subdir.rglob("*")):
            if p.is_file() and p not in seen:
                seen.add(p)
                targets.append(p)

    if include_logs:
        for entry in discover_log_files(game_data_dir):
            if entry.path not in seen:
                seen.add(entry.path)
                targets.append(entry.path)

    result = CacheClearResult(game_data_dir=game_data_dir, dry_run=dry_run)
    for path in targets:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                continue
        result.removed_files.append(path.relative_to(game_data_dir).as_posix())
        result.freed_bytes += size

    if include_logs and not dry_run:
        # Ensure any remaining matching logs are cleared.
        clear_log_files(game_data_dir)

    return result


def _tray_index_file(paths: AppPaths) -> Path:
    return paths.data_dir / "tray.json"


def _tray_staging_root(paths: AppPaths) -> Path:
    return paths.data_dir / "tray_staging"


def _load_tray_index(paths: AppPaths) -> dict[str, TrayItemRecord]:
    idx_file = _tray_index_file(paths)
    if not idx_file.is_file():
        return {}
    try:
        raw = json.loads(idx_file.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else []
        out: dict[str, TrayItemRecord] = {}
        for entry in items or []:
            if isinstance(entry, dict) and entry.get("slug"):
                rec = TrayItemRecord.from_dict(entry)
                out[rec.slug.lower()] = rec
        return out
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return {}


def _save_tray_index(paths: AppPaths, items: dict[str, TrayItemRecord]) -> None:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    target = _tray_index_file(paths)
    payload = {
        "schema_version": 1,
        "items": [items[k].to_dict() for k in sorted(items.keys())],
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".tray-", suffix=".json", dir=paths.data_dir)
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


def list_tray_items(paths: AppPaths) -> list[TrayItemRecord]:
    items = _load_tray_index(paths)
    return [items[k] for k in sorted(items.keys())]


def add_tray_item(
    source_path: Path,
    *,
    paths: AppPaths,
    config: AppConfig,
    tray_dir: Path,
    slug: str | None = None,
    force: bool = False,
    allow_unsafe: bool = False,
) -> tuple[TrayItemRecord, list[str]]:
    """Extract Tray files (.trayitem/.blueprint/.householdbinary/etc.) and deploy flat to Tray/."""
    source_path = source_path.expanduser()
    item_slug = normalize_slug(slug or source_path.name)
    display_name = slug or source_path.stem

    index = _load_tray_index(paths)
    if item_slug in index and not force:
        raise LlamaPkgError(
            f"Tray item {item_slug!r} is already installed. Pass --force to replace it."
        )

    warnings: list[str] = []
    paths.ensure_dirs()
    stage_root = _tray_staging_root(paths)
    stage_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="llamapkg-tray-") as tmp_raw:
        tmp_dir = Path(tmp_raw)
        if source_path.is_file() and classify_file(source_path) == "tray":
            shutil.copy2(source_path, tmp_dir / source_path.name)
        else:
            extract_source(source_path, tmp_dir)
        payload_root = unwrap_single_root(tmp_dir)

        if config.security.scan_on_install:
            from llamapkg.security import SecurityThreatError, scan_path_security

            sec_report = scan_path_security(
                payload_root,
                target_label=source_path.name,
                security_config=config.security,
            )
            if sec_report.has_blocking_threats and not allow_unsafe:
                raise SecurityThreatError(sec_report)
            for finding in sec_report.findings:
                loc = (
                    f"{finding.relative_path}::{finding.member_path}"
                    if finding.member_path
                    else finding.relative_path
                )
                warnings.append(f"Security [{finding.severity.upper()}]: {finding.title} ({loc})")

        tray_files: list[Path] = []
        companion_mod_count = 0
        for fpath in sorted(p for p in payload_root.rglob("*") if p.is_file()):
            ftype = classify_file(fpath.relative_to(payload_root))
            if ftype == "tray":
                tray_files.append(fpath)
            elif ftype in {"package", "ts4script"}:
                companion_mod_count += 1

        if not tray_files:
            raise LlamaPkgError(
                f"No Sims 4 Tray files (.trayitem, .blueprint, .householdbinary, etc.) found in {source_path.name}."
            )
        if companion_mod_count > 0:
            warnings.append(
                f"Archive also contains {companion_mod_count} .package/.ts4script file(s); "
                f"install those into Mods/ with `llamapkg add {source_path}`."
            )

        # Sims 4 requires Tray files directly inside Tray/ (flat, no subfolders).
        seen_names: set[str] = set()
        for tf in tray_files:
            if tf.name.lower() in seen_names:
                raise LlamaPkgError(f"Duplicate Tray filename inside archive: {tf.name}")
            seen_names.add(tf.name.lower())

        # Check conflicts with other Tray items or unmanaged files in Tray/.
        for other_slug, other_rec in index.items():
            if other_slug == item_slug:
                continue
            overlap = seen_names & {n.lower() for n in other_rec.files}
            if overlap:
                raise DeploymentConflictError(
                    f"Tray file(s) already owned by {other_rec.slug!r}: {', '.join(sorted(overlap))}"
                )

        if not force:
            collisions = [
                tf.name
                for tf in tray_files
                if (tray_dir / tf.name).exists() or (tray_dir / tf.name).is_symlink()
            ]
            if collisions:
                raise DeploymentConflictError(
                    f"File(s) already exist in Tray/: {', '.join(collisions[:5])}. Pass --force to overwrite."
                )

        # Stage files atomically.
        item_stage_dir = stage_root / item_slug
        new_stage = Path(tempfile.mkdtemp(prefix=f".tray-stage-{item_slug}-", dir=stage_root))
        try:
            for tf in tray_files:
                shutil.copy2(tf, new_stage / tf.name)
            if item_stage_dir.exists():
                shutil.rmtree(item_stage_dir)
            new_stage.rename(item_stage_dir)
        except Exception:
            shutil.rmtree(new_stage, ignore_errors=True)
            raise

        # Deploy flat into Tray/.
        tray_dir.mkdir(parents=True, exist_ok=True)
        created: list[Path] = []
        effective_mode = config.deploy_mode
        try:
            for tf in tray_files:
                src = (item_stage_dir / tf.name).resolve()
                dest = tray_dir / tf.name
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                effective_mode = deploy_single_file(src, dest, config.deploy_mode)
                created.append(dest)
        except OSError as exc:
            for p in reversed(created):
                p.unlink(missing_ok=True)
            raise DeploymentError(f"Failed deploying Tray files using {config.deploy_mode}: {exc}") from exc

        record = TrayItemRecord(
            slug=item_slug,
            name=display_name,
            files=[tf.name for tf in tray_files],
            deploy_mode=effective_mode,
            installed_at=utc_now_iso(),
            has_companion_mods=companion_mod_count > 0,
        )
        index[item_slug] = record
        _save_tray_index(paths, index)
        # Touch sha256 helper usage check not needed; return clean record.
        _ = sha256_file
        return record, warnings


def remove_tray_item(
    slug: str,
    *,
    paths: AppPaths,
    tray_dir: Path,
    permanent: bool = False,
) -> tuple[TrayItemRecord, int]:
    """Remove a Tray item's deployed files and move it to Trash (or delete permanently)."""
    from llamapkg.trash import trash_tray_files

    index = _load_tray_index(paths)
    key = normalize_slug(slug)
    rec = index.get(key)
    if rec is None:
        raise LlamaPkgError(f"Tray item {slug!r} is not installed.")

    stage_root = _tray_staging_root(paths)
    stage_dir = stage_root / rec.slug

    # Verify ownership BEFORE moving staging to Trash so symlink/hardlink/copy checks work reliably.
    owned_targets: list[Path] = []
    for fname in rec.files:
        target = tray_dir / fname
        if not (target.is_symlink() or target.is_file()):
            continue
        if rec.deploy_mode == "in-game":
            owned_targets.append(target)
            continue
        staged_file = stage_dir / fname
        if is_owned_deployed_file(
            target,
            staging_root=stage_root,
            staged_file=staged_file,
            deploy_mode=rec.deploy_mode,
        ):
            owned_targets.append(target)

    if not permanent:
        trash_tray_files(rec, paths=paths, tray_dir=tray_dir, stage_dir=stage_dir)

    removed_count = 0
    for target in owned_targets:
        if target.is_symlink() or target.is_file():
            target.unlink()
            removed_count += 1

    if stage_dir.exists():
        shutil.rmtree(stage_dir)

    del index[key]
    _save_tray_index(paths, index)
    return rec, removed_count


_TRAY_TYPE_NAMES = {
    1: "Household",
    2: "Lot",
    3: "Room",
}


def _read_varint(buf: bytes, pos: int) -> tuple[int, int] | None:
    result = 0
    shift = 0
    end = len(buf)
    while pos < end and shift < 64:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    return None


def read_trayitem_details(path: Path) -> tuple[str | None, str | None, str | None, str | None]:
    """Best-effort parser for Sims 4 `.trayitem` header + protobuf metadata.

    Returns `(name, kind, creator, description)` with `None` for any unavailable field.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return None, None, None, None
    if len(raw) < 10:
        return None, None, None, None

    header_type, payload_len = struct.unpack("<II", raw[:8])
    kind = _TRAY_TYPE_NAMES.get(header_type)
    if payload_len <= 0 or 8 + payload_len > len(raw):
        return None, kind, None, None

    payload = raw[8 : 8 + payload_len]
    pos = 0
    end = len(payload)
    name: str | None = None
    description: str | None = None
    creator: str | None = None

    while pos < end:
        tag_res = _read_varint(payload, pos)
        if tag_res is None:
            break
        tag, pos = tag_res
        field_num = tag >> 3
        wire_type = tag & 0x07

        if wire_type == 0:
            v_res = _read_varint(payload, pos)
            if v_res is None:
                break
            val, pos = v_res
            if field_num == 2 and val in _TRAY_TYPE_NAMES:
                kind = _TRAY_TYPE_NAMES[val]
        elif wire_type == 1:
            pos += 8
        elif wire_type == 2:
            len_res = _read_varint(payload, pos)
            if len_res is None:
                break
            slen, pos = len_res
            if pos + slen > end:
                break
            chunk = payload[pos : pos + slen]
            pos += slen
            if field_num in (4, 5, 6):
                try:
                    decoded = chunk.decode("utf-8").strip()
                except UnicodeDecodeError:
                    decoded = ""
                if decoded and all(ch.isprintable() or ch in "\t\r\n" for ch in decoded):
                    if field_num == 4 and not name:
                        name = decoded
                    elif field_num == 5 and not description:
                        description = decoded
                    elif field_num == 6 and not creator:
                        creator = decoded
        elif wire_type == 5:
            pos += 4
        else:
            break

    return name, kind, creator, description


def _parse_trayitem_metadata(path: Path) -> tuple[str | None, str | None, str | None]:
    """Return `(name, kind, creator)` from a `.trayitem` binary file."""
    name, kind, creator, _ = read_trayitem_details(path)
    return name, kind, creator


def _tray_group_key(filename: str) -> str:
    """Group related Sims 4 Tray files (`0x...!0x<instance>.ext`) by shared instance ID."""
    stem = Path(filename).stem
    if "!" in stem:
        return stem.split("!", 1)[1].lower()
    return stem.lower()


def _infer_tray_kind(filenames: list[str], parsed_kind: str | None) -> str:
    if parsed_kind:
        return parsed_kind
    exts = {Path(f).suffix.lower() for f in filenames}
    if exts & {".householdbinary", ".hhi", ".sgi"}:
        return "Household"
    if exts & {".blueprint", ".bpi"}:
        return "Lot"
    if exts & {".room", ".rmi"}:
        return "Room"
    return "Tray Item"


def scan_tray_folder(
    *,
    paths: AppPaths,
    tray_dir: Path,
) -> TrayScanReport:
    """Scan The Sims 4/Tray/ for existing/in-game items and register them non-destructively.

    - Groups related `.trayitem`/`.blueprint`/`.bpi`/`.householdbinary`/`.hhi`/`.sgi`/`.room`/`.rmi`
      files by their shared Sims 4 instance ID.
    - Reads the in-game lot/household/room name from `.trayitem` headers when available.
    - Leaves files untouched in `Tray/` (`deploy_mode = "in-game"`).
    - Prunes previously scanned `in-game` entries whose files were deleted inside the game.
    """
    tray_dir = tray_dir.expanduser()
    index = _load_tray_index(paths)
    report = TrayScanReport(tray_dir=tray_dir)

    if not tray_dir.is_dir():
        report.already_tracked = len(index)
        report.total_items = len(index)
        return report

    # Prune stale `in-game` records if all of their files were deleted from Tray/.
    stale_keys: list[str] = []
    for key, rec in index.items():
        if rec.deploy_mode == "in-game":
            still_exists = any(
                (tray_dir / fname).exists() or (tray_dir / fname).is_symlink()
                for fname in rec.files
            )
            if not still_exists:
                stale_keys.append(key)
    for key in stale_keys:
        report.pruned.append(index[key].slug)
        del index[key]

    report.already_tracked = len(index)

    tracked_files: set[str] = set()
    for rec in index.values():
        for fname in rec.files:
            tracked_files.add(fname.lower())

    # Discover unmanaged Tray files directly inside Tray/.
    groups: dict[str, list[Path]] = {}
    for entry in sorted(tray_dir.iterdir(), key=lambda p: p.name.lower()):
        if not (entry.is_file() or entry.is_symlink()):
            continue
        if classify_file(entry) != "tray":
            continue
        if entry.name.lower() in tracked_files:
            continue
        gkey = _tray_group_key(entry.name)
        groups.setdefault(gkey, []).append(entry)

    for gkey, file_paths in sorted(groups.items()):
        filenames = [p.name for p in file_paths]
        parsed_name: str | None = None
        parsed_kind: str | None = None
        parsed_creator: str | None = None

        for p in file_paths:
            if p.suffix.lower() == ".trayitem":
                parsed_name, parsed_kind, parsed_creator = _parse_trayitem_metadata(p)
                break

        kind = _infer_tray_kind(filenames, parsed_kind)
        short_id = gkey[-8:] if len(gkey) > 8 else gkey

        if parsed_name:
            display_name = f"{parsed_name} ({kind})"
            base_slug = normalize_slug(parsed_name)
        else:
            display_name = f"{kind} {short_id}"
            base_slug = normalize_slug(f"{kind}-{short_id}")

        slug = base_slug
        if slug in index:
            slug = normalize_slug(f"{base_slug}-{short_id}")
        counter = 2
        while slug in index:
            slug = f"{base_slug}-{counter}"
            counter += 1

        # Use newest file mtime as installed_at timestamp.
        try:
            newest_mtime = max(p.stat().st_mtime for p in file_paths)
            ts = datetime.fromtimestamp(newest_mtime, tz=timezone.utc).isoformat(timespec="seconds")
        except OSError:
            ts = utc_now_iso()

        if parsed_creator and parsed_name:
            display_name = f"{parsed_name} ({kind} · by {parsed_creator})"

        rec = TrayItemRecord(
            slug=slug,
            name=display_name,
            files=filenames,
            deploy_mode="in-game",
            installed_at=ts,
            has_companion_mods=False,
        )
        index[slug] = rec
        report.discovered.append(rec)

    if report.discovered or report.pruned:
        _save_tray_index(paths, index)

    report.total_items = len(index)
    return report


_TRAY_IMAGE_PRIORITY: dict[str, int] = {
    ".hhi": 4,  # Household family portrait (prefer over individual .sgi)
    ".bpi": 3,  # Lot exterior / floor preview
    ".rmi": 3,  # Room preview
    ".sgi": 2,  # Individual Sim portrait
    ".png": 1,
    ".jpg": 1,
    ".jpeg": 1,
}
MAX_TRAY_IMAGE_BYTES = 16 * 1024 * 1024


def _extract_embedded_image(raw: bytes) -> tuple[bytes, str] | None:
    """Locate an embedded JPEG or PNG inside a Sims 4 .bpi/.hhi/.sgi/.rmi image file."""
    if not raw or len(raw) < 16:
        return None
    head = raw[:256]

    png_pos = head.find(b"\x89PNG\r\n\x1a\n")
    if png_pos >= 0:
        iend = raw.find(b"IEND", png_pos)
        if iend >= 0 and iend + 8 <= len(raw):
            return raw[png_pos : iend + 8], ".png"
        return raw[png_pos:], ".png"

    jpg_pos = head.find(b"\xff\xd8\xff")
    if jpg_pos >= 0:
        # Sims 4 .bpi/.hhi/.sgi/.rmi files often append an alpha mask after the JPEG EOI marker.
        eoi_pos = raw.find(b"\xff\xd9", jpg_pos + 3)
        if eoi_pos >= 0:
            return raw[jpg_pos : eoi_pos + 2], ".jpg"
        return raw[jpg_pos:], ".jpg"

    return None


def extract_tray_thumbnail(file_paths: list[Path]) -> tuple[bytes, str] | None:
    """Extract the best embedded JPEG/PNG preview photo from a Tray item's files.

    Prefers `.hhi` (household portrait), `.bpi` (lot exterior), `.rmi` (room), then `.sgi`.
    Within the same extension (e.g., multiple `.bpi` floors), prefers the lowest type prefix
    (exterior shot) and largest image payload.
    """
    candidates: list[tuple[int, int, str, Path]] = []
    for p in file_paths:
        ext = p.suffix.lower()
        prio = _TRAY_IMAGE_PRIORITY.get(ext, 0)
        if prio <= 0 or not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        if size < 16 or size > MAX_TRAY_IMAGE_BYTES:
            continue
        # Lowest filename prefix (e.g. 0x00000002!...) is typically the main exterior/group shot.
        candidates.append((prio, size, p.name.lower(), p))

    if not candidates:
        return None

    # Sort by highest priority first, then lowest type-prefix filename (main exterior), then largest size.
    candidates.sort(key=lambda c: (-c[0], c[2], -c[1]))
    for _, _, _, path in candidates[:12]:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        extracted = _extract_embedded_image(raw)
        if extracted is not None:
            return extracted
    return None
