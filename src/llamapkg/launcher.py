# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Linux Steam launcher for The Sims 4 (App ID 1222670) with `-disablepacks:...` and stale cache cleanup."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
from urllib import parse as urllib_parse

from llamapkg.config import AppPaths
from llamapkg.packs import build_disable_packs_flag, load_disabled_packs
from llamapkg.tray import clear_sims4_cache

SIMS4_STEAM_APP_ID = "1222670"
FLATPAK_STEAM_APP_ID = "com.valvesoftware.Steam"


@dataclass(slots=True)
class LaunchResult:
    """Outcome of building or executing a Sims 4 Steam launch command."""

    launched: bool
    dry_run: bool
    launcher_kind: str  # "steam" | "flatpak-steam" | "xdg-steam-uri" | "none"
    command: list[str] = field(default_factory=list)
    disable_packs_flag: str = ""
    cache_cleared_files: list[str] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "launched": self.launched,
            "dry_run": self.dry_run,
            "launcher_kind": self.launcher_kind,
            "command": list(self.command),
            "disable_packs_flag": self.disable_packs_flag,
            "cache_cleared_files": list(self.cache_cleared_files),
            "message": self.message,
        }


def _has_flatpak_steam() -> bool:
    if not shutil.which("flatpak"):
        return False
    candidates = (
        Path.home() / ".var" / "app" / FLATPAK_STEAM_APP_ID,
        Path.home() / ".local" / "share" / "flatpak" / "app" / FLATPAK_STEAM_APP_ID,
        Path("/var/lib/flatpak/app") / FLATPAK_STEAM_APP_ID,
    )
    return any(p.exists() for p in candidates)


def _build_steam_uri(game_args: list[str]) -> str:
    if game_args:
        encoded = urllib_parse.quote(" ".join(game_args), safe="")
        return f"steam://run/{SIMS4_STEAM_APP_ID}//{encoded}/"
    return f"steam://rungameid/{SIMS4_STEAM_APP_ID}"


def build_sims4_launch_command(
    *,
    disable_packs_flag: str = "",
    extra_args: list[str] | None = None,
    platform: str | None = None,
) -> tuple[str, list[str]]:
    """Build the best available Steam launch command for The Sims 4 across Linux, Windows, and macOS."""
    game_args: list[str] = []
    if disable_packs_flag:
        game_args.append(disable_packs_flag)
    if extra_args:
        game_args.extend(a for a in extra_args if a and a.strip())

    plat = (platform or sys.platform).lower()

    if plat.startswith("win"):
        steam_bin = shutil.which("steam") or shutil.which("steam.exe")
        if not steam_bin:
            for cand in (
                Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steam.exe",
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam" / "steam.exe",
            ):
                if cand.is_file():
                    steam_bin = str(cand)
                    break
        if steam_bin:
            return "steam", [steam_bin, "-applaunch", SIMS4_STEAM_APP_ID, *game_args]
        uri = _build_steam_uri(game_args)
        return "win-steam-uri", ["cmd", "/c", "start", "", uri]

    if plat == "darwin":
        mac_open = shutil.which("open") or "/usr/bin/open"
        steam_app = Path("/Applications/Steam.app/Contents/MacOS/steam_osx")
        if steam_app.is_file():
            return "steam", [str(steam_app), "-applaunch", SIMS4_STEAM_APP_ID, *game_args]
        return "mac-steam-uri", [mac_open, _build_steam_uri(game_args)]

    steam_bin = shutil.which("steam")
    if steam_bin:
        return "steam", [steam_bin, "-applaunch", SIMS4_STEAM_APP_ID, *game_args]

    if _has_flatpak_steam():
        flatpak_bin = shutil.which("flatpak") or "flatpak"
        return (
            "flatpak-steam",
            [flatpak_bin, "run", FLATPAK_STEAM_APP_ID, "-applaunch", SIMS4_STEAM_APP_ID, *game_args],
        )

    opener = shutil.which("xdg-open") or shutil.which("gio")
    if opener:
        uri = _build_steam_uri(game_args)
        cmd = [opener, "open", uri] if Path(opener).name == "gio" else [opener, uri]
        return "xdg-steam-uri", cmd

    return "none", []


def _is_thumbcache_stale(mods_dir: Path | None, game_data_dir: Path | None) -> bool:
    if mods_dir is None or game_data_dir is None:
        return False
    thumbcache = game_data_dir / "localthumbcache.package"
    if not thumbcache.is_file() or not mods_dir.is_dir():
        return False
    try:
        cache_mtime = thumbcache.stat().st_mtime
    except OSError:
        return False

    for root_str, _, filenames in os.walk(mods_dir, followlinks=False):
        root_path = Path(root_str)
        for fname in filenames:
            low = fname.lower()
            if not (low.endswith(".package") or low.endswith(".ts4script")):
                continue
            try:
                if (root_path / fname).stat().st_mtime > cache_mtime:
                    return True
            except OSError:
                continue
    return False


def launch_sims4(
    *,
    paths: AppPaths,
    mods_dir: Path | None = None,
    game_data_dir: Path | None = None,
    clear_stale_cache: bool = True,
    force_clear_cache: bool = False,
    apply_disabled_packs: bool = True,
    disabled_packs_override: list[str] | None = None,
    extra_args: list[str] | None = None,
    dry_run: bool = False,
) -> LaunchResult:
    """Optionally clear stale Sims 4 cache and launch The Sims 4 via Steam with `-disablepacks:...`."""
    if game_data_dir is None and mods_dir is not None and mods_dir.name.lower() == "mods":
        game_data_dir = mods_dir.parent

    flag = ""
    if apply_disabled_packs:
        effective_packs = (
            disabled_packs_override
            if disabled_packs_override is not None
            else load_disabled_packs(paths)
        )
        flag = build_disable_packs_flag(effective_packs)

    launcher_kind, cmd = build_sims4_launch_command(
        disable_packs_flag=flag,
        extra_args=extra_args,
    )

    cleared_files: list[str] = []
    if game_data_dir is not None and game_data_dir.is_dir():
        if force_clear_cache:
            res = clear_sims4_cache(game_data_dir, include_logs=False, dry_run=dry_run)
            cleared_files = [str(p.name) for p in res.removed_files]
        elif clear_stale_cache and _is_thumbcache_stale(mods_dir, game_data_dir):
            tc = game_data_dir / "localthumbcache.package"
            if tc.is_file():
                if not dry_run:
                    tc.unlink(missing_ok=True)
                cleared_files = [tc.name]

    if not cmd:
        return LaunchResult(
            launched=False,
            dry_run=dry_run,
            launcher_kind="none",
            command=[],
            disable_packs_flag=flag,
            cache_cleared_files=cleared_files,
            message=(
                "Could not find `steam`, Flatpak Steam, or `xdg-open` on PATH. "
                "Launch The Sims 4 from Steam directly."
            ),
        )

    cache_note = (
        f" (cleared stale {', '.join(cleared_files)})"
        if cleared_files
        else ""
    )
    flag_note = f" with {flag}" if flag else ""

    if dry_run:
        return LaunchResult(
            launched=False,
            dry_run=True,
            launcher_kind=launcher_kind,
            command=cmd,
            disable_packs_flag=flag,
            cache_cleared_files=cleared_files,
            message=f"Dry-run: would launch via {launcher_kind}{flag_note}{cache_note}.",
        )

    try:
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            popen_kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError as exc:
        return LaunchResult(
            launched=False,
            dry_run=False,
            launcher_kind=launcher_kind,
            command=cmd,
            disable_packs_flag=flag,
            cache_cleared_files=cleared_files,
            message=f"Failed to launch Steam ({launcher_kind}): {exc}",
        )

    return LaunchResult(
        launched=True,
        dry_run=False,
        launcher_kind=launcher_kind,
        command=cmd,
        disable_packs_flag=flag,
        cache_cleared_files=cleared_files,
        message=f"Launching The Sims 4 via {launcher_kind}{flag_note}{cache_note}...",
    )
