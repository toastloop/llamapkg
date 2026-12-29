# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Automated 50/50 mod bisect troubleshooting (`llamapkg bisect`) for The Sims 4."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any

from llamapkg.archives import parse_categories
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.installer import LlamaPkgError, ModManager, ModNotFoundError


class BisectError(LlamaPkgError):
    """Raised on invalid bisect session transitions."""


@dataclass(slots=True)
class BisectStepLog:
    """Record of a completed 50/50 test step."""

    step: int
    verdict: str  # "good" | "bad"
    tested_count: int
    remaining_after: int
    timestamp: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BisectState:
    """Persisted state of an active 50/50 bisect session."""

    started_at: str
    mods_dir: str
    original_enabled: list[str]
    keep_enabled: list[str]
    suspects: list[str]
    active_half: list[str]
    inactive_half: list[str]
    step: int = 1
    culprit: str | None = None
    clear_cache: bool = True
    history: list[BisectStepLog] = field(default_factory=list)

    @property
    def estimated_steps_remaining(self) -> int:
        if self.culprit is not None or len(self.suspects) <= 1:
            return 0
        return int(math.ceil(math.log2(len(self.suspects))))

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at,
            "mods_dir": self.mods_dir,
            "original_enabled": list(self.original_enabled),
            "keep_enabled": list(self.keep_enabled),
            "suspects": list(self.suspects),
            "active_half": list(self.active_half),
            "inactive_half": list(self.inactive_half),
            "step": self.step,
            "estimated_steps_remaining": self.estimated_steps_remaining,
            "culprit": self.culprit,
            "clear_cache": self.clear_cache,
            "history": [h.to_dict() for h in self.history],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "BisectState":
        history = [
            BisectStepLog(
                step=int(h["step"]),
                verdict=str(h["verdict"]),
                tested_count=int(h["tested_count"]),
                remaining_after=int(h["remaining_after"]),
                timestamp=str(h["timestamp"]),
            )
            for h in (raw.get("history") or [])
            if isinstance(h, dict)
        ]
        return cls(
            started_at=str(raw["started_at"]),
            mods_dir=str(raw["mods_dir"]),
            original_enabled=[str(s) for s in raw.get("original_enabled") or []],
            keep_enabled=[str(s) for s in raw.get("keep_enabled") or []],
            suspects=[str(s) for s in raw.get("suspects") or []],
            active_half=[str(s) for s in raw.get("active_half") or []],
            inactive_half=[str(s) for s in raw.get("inactive_half") or []],
            step=int(raw.get("step", 1)),
            culprit=raw.get("culprit") or None,
            clear_cache=bool(raw.get("clear_cache", True)),
            history=history,
        )


@dataclass(slots=True)
class BisectActionResult:
    """Result returned by bisect start/good/bad/reset operations."""

    action: str
    state: BisectState | None
    enabled_now: list[str] = field(default_factory=list)
    disabled_now: list[str] = field(default_factory=list)
    cache_cleared: bool = False
    warnings: list[str] = field(default_factory=list)
    culprit_disabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "state": self.state.to_dict() if self.state else None,
            "enabled_now": list(self.enabled_now),
            "disabled_now": list(self.disabled_now),
            "cache_cleared": self.cache_cleared,
            "warnings": list(self.warnings),
            "culprit_disabled": self.culprit_disabled,
        }


def bisect_state_file(paths: AppPaths) -> Path:
    return paths.data_dir / "bisect.json"


def load_bisect_state(paths: AppPaths) -> BisectState | None:
    path = bisect_state_file(paths)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise BisectError(f"Corrupted bisect state file: {path}")
        return BisectState.from_dict(raw)
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        raise BisectError(f"Could not read bisect state at {path}: {exc}") from exc


def _save_bisect_state(paths: AppPaths, state: BisectState) -> Path:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    target = bisect_state_file(paths)
    fd, tmp_name = tempfile.mkstemp(prefix=".bisect-", suffix=".json", dir=paths.data_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_dict(), fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _clear_bisect_state(paths: AppPaths) -> None:
    bisect_state_file(paths).unlink(missing_ok=True)


def _clear_thumbcache(mods_dir: Path, game_data_dir: Path | None) -> bool:
    game_dir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else None)
    if game_dir is None:
        return False
    thumb = game_dir / "localthumbcache.package"
    if thumb.is_file():
        try:
            thumb.unlink()
            return True
        except OSError:
            return False
    return False


def _sync_enabled_set(
    manager: ModManager,
    db: Database,
    *,
    desired_enabled: set[str],
    scope_slugs: set[str],
) -> tuple[list[str], list[str], list[str]]:
    """Enable/disable mods within `scope_slugs` to match `desired_enabled`."""
    enabled_now: list[str] = []
    disabled_now: list[str] = []
    warnings: list[str] = []

    current_by_slug = {m.slug: m for m in db.list_mods()}
    for slug in sorted(scope_slugs):
        mod = current_by_slug.get(slug)
        if mod is None:
            warnings.append(f"Mod {slug!r} is no longer in the database; skipped.")
            continue
        want_on = slug in desired_enabled
        if want_on and not mod.enabled:
            manager.enable(slug)
            enabled_now.append(slug)
        elif not want_on and mod.enabled:
            manager.disable(slug)
            disabled_now.append(slug)

    return enabled_now, disabled_now, warnings


def bisect_start(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    game_data_dir: Path | None = None,
    keep: list[str] | None = None,
    keep_categories: list[str] | None = None,
    clear_cache: bool = True,
) -> BisectActionResult:
    """Start a new 50/50 bisect session across currently enabled mods."""
    existing = load_bisect_state(paths)
    if existing is not None:
        raise BisectError(
            "A bisect session is already in progress. "
            "Run `llamapkg bisect status` to inspect it or `llamapkg bisect reset` to finish it."
        )

    enabled_mods = db.list_mods(enabled=True)
    original_enabled = sorted(m.slug for m in enabled_mods)
    enabled_set = set(original_enabled)

    keep_normalized: list[str] = []
    for raw_slug in keep or []:
        mod = db.get_mod(raw_slug)
        if mod is None:
            raise ModNotFoundError(f"Cannot --keep unknown mod {raw_slug!r}.")
        if mod.slug not in enabled_set:
            raise BisectError(
                f"Mod {mod.slug!r} passed to --keep is currently disabled; enable it first."
            )
        if mod.slug not in keep_normalized:
            keep_normalized.append(mod.slug)

    if keep_categories:
        wanted_cats = set(parse_categories(keep_categories))
        for mod in enabled_mods:
            if any(c in wanted_cats for c in mod.categories) and mod.slug not in keep_normalized:
                keep_normalized.append(mod.slug)

    keep_set = set(keep_normalized)
    suspects = [s for s in original_enabled if s not in keep_set]

    if len(suspects) < 2:
        raise BisectError(
            f"Need at least 2 enabled suspect mods to start a 50/50 bisect (found {len(suspects)})."
        )

    mid = len(suspects) // 2
    active_half = suspects[:mid]
    inactive_half = suspects[mid:]

    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
    desired = set(active_half) | keep_set
    enabled_now, disabled_now, warnings = _sync_enabled_set(
        manager,
        db,
        desired_enabled=desired,
        scope_slugs=enabled_set,
    )
    cache_cleared = _clear_thumbcache(mods_dir, game_data_dir) if clear_cache else False

    state = BisectState(
        started_at=utc_now_iso(),
        mods_dir=str(mods_dir),
        original_enabled=original_enabled,
        keep_enabled=keep_normalized,
        suspects=suspects,
        active_half=active_half,
        inactive_half=inactive_half,
        step=1,
        culprit=None,
        clear_cache=clear_cache,
        history=[],
    )
    _save_bisect_state(paths, state)

    return BisectActionResult(
        action="start",
        state=state,
        enabled_now=enabled_now,
        disabled_now=disabled_now,
        cache_cleared=cache_cleared,
        warnings=warnings,
    )


def bisect_step(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    verdict: str,  # "good" | "bad"
    game_data_dir: Path | None = None,
) -> BisectActionResult:
    """Record a 'good' or 'bad' verdict for the active half and advance the 50/50 split."""
    if verdict not in {"good", "bad"}:
        raise ValueError(f"Invalid bisect verdict {verdict!r}; expected 'good' or 'bad'.")

    state = load_bisect_state(paths)
    if state is None:
        raise BisectError("No active bisect session. Run `llamapkg bisect start` first.")
    if state.culprit is not None:
        raise BisectError(
            f"Bisect already isolated culprit {state.culprit!r}. "
            "Run `llamapkg bisect reset --disable-culprit` (or `llamapkg bisect reset`) to finish."
        )

    # bad => bug reproduced with active_half enabled => culprit is inside active_half.
    # good => no bug with active_half enabled => culprit is inside inactive_half.
    next_suspects = list(state.active_half if verdict == "bad" else state.inactive_half)
    state.history.append(
        BisectStepLog(
            step=state.step,
            verdict=verdict,
            tested_count=len(state.active_half),
            remaining_after=len(next_suspects),
            timestamp=utc_now_iso(),
        )
    )

    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
    scope = set(state.original_enabled)
    keep_set = set(state.keep_enabled)

    if len(next_suspects) == 1:
        culprit = next_suspects[0]
        state.suspects = next_suspects
        state.active_half = next_suspects
        state.inactive_half = []
        state.culprit = culprit

        # Leave only the isolated culprit (+ keep mods) enabled so the user can optionally verify it.
        enabled_now, disabled_now, warnings = _sync_enabled_set(
            manager,
            db,
            desired_enabled={culprit} | keep_set,
            scope_slugs=scope,
        )
        cache_cleared = _clear_thumbcache(mods_dir, game_data_dir) if state.clear_cache else False
        _save_bisect_state(paths, state)
        return BisectActionResult(
            action=verdict,
            state=state,
            enabled_now=enabled_now,
            disabled_now=disabled_now,
            cache_cleared=cache_cleared,
            warnings=warnings,
        )

    mid = len(next_suspects) // 2
    state.suspects = next_suspects
    state.active_half = next_suspects[:mid]
    state.inactive_half = next_suspects[mid:]
    state.step += 1

    enabled_now, disabled_now, warnings = _sync_enabled_set(
        manager,
        db,
        desired_enabled=set(state.active_half) | keep_set,
        scope_slugs=scope,
    )
    cache_cleared = _clear_thumbcache(mods_dir, game_data_dir) if state.clear_cache else False
    _save_bisect_state(paths, state)

    return BisectActionResult(
        action=verdict,
        state=state,
        enabled_now=enabled_now,
        disabled_now=disabled_now,
        cache_cleared=cache_cleared,
        warnings=warnings,
    )


def bisect_reset(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    game_data_dir: Path | None = None,
    disable_culprit: bool = False,
) -> BisectActionResult:
    """Restore original enabled mods (optionally leaving the found culprit disabled) and clear session."""
    state = load_bisect_state(paths)
    if state is None:
        raise BisectError("No active bisect session to reset.")

    desired = set(state.original_enabled)
    culprit_disabled = False
    if disable_culprit and state.culprit:
        desired.discard(state.culprit)
        culprit_disabled = True

    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
    enabled_now, disabled_now, warnings = _sync_enabled_set(
        manager,
        db,
        desired_enabled=desired,
        scope_slugs=set(state.original_enabled),
    )
    cache_cleared = _clear_thumbcache(mods_dir, game_data_dir) if state.clear_cache else False
    _clear_bisect_state(paths)

    return BisectActionResult(
        action="reset",
        state=state,
        enabled_now=enabled_now,
        disabled_now=disabled_now,
        cache_cleared=cache_cleared,
        warnings=warnings,
        culprit_disabled=culprit_disabled,
    )
