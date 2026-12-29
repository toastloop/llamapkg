# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Automatic Sims 4 patch detection via `The Sims 4/GameVersion.txt`."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from llamapkg.config import AppPaths
from llamapkg.db import Database, utc_now_iso

# Sims 4 GameVersion.txt stores a 4-part dotted version like `1.113.277.1030`
# (often preceded by a 4-byte little-endian binary string length prefix).
_GAME_VERSION_RE = re.compile(r"\b(\d+\.\d+\.\d+\.\d+)\b")
_GAME_VERSION_FALLBACK_RE = re.compile(r"\b(\d+\.\d+\.\d+)\b")


@dataclass(slots=True)
class GameVersionStatus:
    """Snapshot of the detected Sims 4 patch version versus LlamaPkg's last acknowledged version."""

    current_version: str | None = None
    last_seen_version: str | None = None
    version_file: Path | None = None
    updated_since_last_seen: bool = False
    acknowledged_at: str | None = None
    history: list[dict[str, str]] = field(default_factory=list)
    stale_script_mods: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["version_file"] = str(self.version_file) if self.version_file else None
        return data


def _state_file(paths: AppPaths) -> Path:
    return paths.data_dir / "game_version.json"


def parse_game_version_bytes(raw: bytes) -> str | None:
    """Extract the Sims 4 version string from raw `GameVersion.txt` bytes.

    Handles both native Sims 4 binary length-prefixed files (e.g., 4-byte LE length
    followed by ASCII) and plain UTF-8 / UTF-16 text files.
    """
    if not raw:
        return None

    candidates: list[str] = []
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            candidates.append(raw.decode("utf-16", errors="ignore"))
        except Exception:
            pass
    # Strip NUL bytes so UTF-16 without BOM or LE length prefixes decode cleanly.
    stripped = raw.replace(b"\x00", b"")
    candidates.append(stripped.decode("utf-8", errors="ignore"))
    candidates.append(stripped.decode("latin-1", errors="ignore"))

    for text in candidates:
        match = _GAME_VERSION_RE.search(text)
        if match:
            return match.group(1)
    for text in candidates:
        match = _GAME_VERSION_FALLBACK_RE.search(text)
        if match:
            return match.group(1)
    return None


def find_game_version_file(game_data_dir: Path | None) -> Path | None:
    """Locate `GameVersion.txt` case-insensitively inside `The Sims 4/`."""
    if game_data_dir is None or not game_data_dir.is_dir():
        return None
    direct = game_data_dir / "GameVersion.txt"
    if direct.is_file():
        return direct
    try:
        for child in game_data_dir.iterdir():
            if child.is_file() and child.name.lower() == "gameversion.txt":
                return child
    except OSError:
        return None
    return None


def read_game_version(game_data_dir: Path | None) -> tuple[str | None, Path | None]:
    """Read and parse `GameVersion.txt` from `The Sims 4/` user data folder."""
    vfile = find_game_version_file(game_data_dir)
    if vfile is None:
        return None, None
    try:
        raw = vfile.read_bytes()
    except OSError:
        return None, vfile
    return parse_game_version_bytes(raw), vfile


def _load_state(paths: AppPaths) -> dict[str, Any]:
    path = _state_file(paths)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(paths: AppPaths, payload: dict[str, Any]) -> None:
    target = _state_file(paths)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".gamever-", suffix=".json", dir=target.parent)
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


def _find_stale_script_mods(db: Database | None, current_version: str | None) -> list[str]:
    if db is None or not current_version:
        return []
    stale: list[str] = []
    for mod in db.list_mods(enabled=True):
        has_script = any(
            f.file_type == "ts4script" or f.rel_mods_path.lower().endswith(".ts4script")
            for f in mod.files
        )
        if not has_script:
            continue
        if mod.game_version != current_version:
            stale.append(mod.slug)
    return sorted(stale)


def check_game_version(
    paths: AppPaths,
    game_data_dir: Path | None,
    *,
    db: Database | None = None,
    auto_record_first: bool = True,
) -> GameVersionStatus:
    """Compare `GameVersion.txt` against LlamaPkg's last acknowledged Sims 4 patch version.

    On first observation (when no baseline has ever been recorded), silently stores the
    current version as the baseline so fresh setups are not falsely flagged as patched.
    """
    current_ver, vfile = read_game_version(game_data_dir)
    state = _load_state(paths)
    last_seen = str(state.get("last_seen_version") or "").strip() or None
    ack_at = str(state.get("acknowledged_at") or "").strip() or None
    raw_hist = state.get("history")
    history: list[dict[str, str]] = (
        [dict(item) for item in raw_hist if isinstance(item, dict)]
        if isinstance(raw_hist, list)
        else []
    )

    if current_ver and last_seen is None and auto_record_first:
        now = utc_now_iso()
        last_seen = current_ver
        ack_at = now
        history.append({"version": current_ver, "detected_at": now, "event": "baseline"})
        _save_state(
            paths,
            {
                "last_seen_version": last_seen,
                "acknowledged_at": ack_at,
                "history": history[-30:],
            },
        )

    updated = bool(current_ver and last_seen and current_ver != last_seen)
    stale_scripts = _find_stale_script_mods(db, current_ver)
    return GameVersionStatus(
        current_version=current_ver,
        last_seen_version=last_seen,
        version_file=vfile,
        updated_since_last_seen=updated,
        acknowledged_at=ack_at,
        history=history,
        stale_script_mods=stale_scripts,
    )


def acknowledge_game_version(
    paths: AppPaths,
    game_data_dir: Path | None,
    *,
    version: str | None = None,
    db: Database | None = None,
) -> GameVersionStatus:
    """Record the current Sims 4 patch version as acknowledged, clearing the patch alert."""
    detected_ver, vfile = read_game_version(game_data_dir)
    target_ver = (version or "").strip() or detected_ver
    state = _load_state(paths)
    prev = str(state.get("last_seen_version") or "").strip() or None
    raw_hist = state.get("history")
    history: list[dict[str, str]] = (
        [dict(item) for item in raw_hist if isinstance(item, dict)]
        if isinstance(raw_hist, list)
        else []
    )

    if not target_ver:
        return GameVersionStatus(
            current_version=None,
            last_seen_version=prev,
            version_file=vfile,
            updated_since_last_seen=False,
            acknowledged_at=state.get("acknowledged_at"),
            history=history,
            stale_script_mods=[],
        )

    now = utc_now_iso()
    if target_ver != prev:
        entry: dict[str, str] = {"version": target_ver, "detected_at": now, "event": "patch"}
        if prev:
            entry["previous_version"] = prev
        history.append(entry)
    _save_state(
        paths,
        {
            "last_seen_version": target_ver,
            "acknowledged_at": now,
            "history": history[-30:],
        },
    )
    return GameVersionStatus(
        current_version=detected_ver or target_ver,
        last_seen_version=target_ver,
        version_file=vfile,
        updated_since_last_seen=False,
        acknowledged_at=now,
        history=history[-30:],
        stale_script_mods=_find_stale_script_mods(db, detected_ver or target_ver),
    )
