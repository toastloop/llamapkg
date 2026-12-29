# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Auto-detection for Linux Steam, Flatpak, Debian, and Wine/Proton Sims 4 prefixes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from llamapkg.config import AppConfig
from llamapkg.models import DetectedPrefix

SIMS4_STEAM_APP_ID = "1222670"

# Localized Documents/Electronic Arts/<game> names used by The Sims 4.
SIMS4_GAME_DIR_NAMES = (
    "The Sims 4",
    "Die Sims 4",
    "Les Sims 4",
    "Los Sims 4",
    "De Sims 4",
    "Os Sims 4",
    "The Sims 4 Legacy Edition",
)

SYMLINK_HOSTILE_FS = frozenset({"vfat", "msdos", "fat32", "exfat", "ntfs", "ntfs3", "fuseblk"})

_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
_VDF_LEGACY_LIB_RE = re.compile(r'^\s*"\d+"\s+"(/[^"]+)"\s*$')
_YAML_PREFIX_RE = re.compile(r'^\s*prefix\s*:\s*(.+?)\s*$', re.IGNORECASE)


def _inspect_wine_prefix_root(
    prefix_root: Path,
    source_kind: str,
    *,
    is_flatpak: bool = False,
) -> list[DetectedPrefix]:
    """Inspect a generic Wine or Proton prefix root (`drive_c` or `pfx/drive_c`)."""
    if not prefix_root.is_dir():
        return []
    drive_c = (
        prefix_root / "pfx" / "drive_c"
        if (prefix_root / "pfx" / "drive_c").is_dir()
        else (prefix_root / "drive_c")
    )
    if not drive_c.is_dir():
        return []
    return [
        _build_prefix_record(
            source_kind=source_kind,
            game_data_dir=game_dir,
            prefix_root=prefix_root,
            is_flatpak=is_flatpak,
        )
        for game_dir in _find_game_data_in_drive_c(drive_c)
    ]


def _collect_heroic_prefixes(base_home: Path) -> list[tuple[str, Path, bool]]:
    """Discover Heroic Games Launcher (native & Flatpak) Wine/Proton prefix directories."""
    found: list[tuple[str, Path, bool]] = []
    # 1. Standard Heroic prefix folders (`~/Games/Heroic/Prefixes/...`)
    for rel_parent in (
        base_home / "Games" / "Heroic" / "Prefixes" / "default",
        base_home / "Games" / "Heroic" / "Prefixes",
    ):
        if rel_parent.is_dir():
            try:
                for child in sorted(rel_parent.iterdir()):
                    if child.is_dir():
                        found.append(("heroic", child, False))
            except OSError:
                pass

    # 2. Heroic GamesConfig JSON files (captures custom/SD-card winePrefix paths!)
    config_roots: list[tuple[str, Path, bool]] = [
        ("heroic", base_home / ".config" / "heroic" / "GamesConfig", False),
        (
            "heroic-flatpak",
            base_home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic" / "GamesConfig",
            True,
        ),
    ]
    for kind, cfg_dir, is_fp in config_roots:
        if not cfg_dir.is_dir():
            continue
        try:
            json_files = sorted(cfg_dir.glob("*.json"))
        except OSError:
            continue
        for jf in json_files:
            try:
                raw = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(raw, dict):
                continue
            # Heroic stores `{ "<appName>": { "winePrefix": "/path/to/prefix", ... } }` or top-level `winePrefix`.
            candidates = [raw] + [v for v in raw.values() if isinstance(v, dict)]
            for entry in candidates:
                wp = entry.get("winePrefix")
                if isinstance(wp, str) and wp.strip():
                    found.append((kind, Path(wp.strip()).expanduser(), is_fp))
    return found


def _collect_lutris_prefixes(base_home: Path) -> list[tuple[str, Path, bool]]:
    """Discover Lutris (native & Flatpak) Wine prefixes from YAML configs and pga.db."""
    found: list[tuple[str, Path, bool]] = []
    lutris_configs: list[tuple[str, Path, bool]] = [
        ("lutris", base_home / ".config" / "lutris" / "games", False),
        (
            "lutris-flatpak",
            base_home / ".var" / "app" / "net.lutris.Lutris" / "config" / "lutris" / "games",
            True,
        ),
    ]
    for kind, games_dir, is_fp in lutris_configs:
        if not games_dir.is_dir():
            continue
        try:
            yml_files = sorted(list(games_dir.glob("*.yml")) + list(games_dir.glob("*.yaml")))
        except OSError:
            continue
        for yf in yml_files:
            try:
                text = yf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                m = _YAML_PREFIX_RE.match(line)
                if m:
                    raw_p = m.group(1).strip().strip("'\"")
                    if raw_p:
                        found.append((kind, Path(raw_p).expanduser(), is_fp))

    lutris_dbs: list[tuple[str, Path, bool]] = [
        ("lutris", base_home / ".local" / "share" / "lutris" / "pga.db", False),
        (
            "lutris-flatpak",
            base_home / ".var" / "app" / "net.lutris.Lutris" / "data" / "lutris" / "pga.db",
            True,
        ),
    ]
    for kind, db_file, is_fp in lutris_dbs:
        if not db_file.is_file():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "SELECT directory FROM games WHERE directory IS NOT NULL AND directory != ''"
                ).fetchall()
            finally:
                conn.close()
            for (raw_dir,) in rows:
                if isinstance(raw_dir, str) and raw_dir.strip():
                    found.append((kind, Path(raw_dir.strip()).expanduser(), is_fp))
        except sqlite3.Error:
            continue
    return found


def parse_library_folders_vdf(vdf_path: Path) -> list[Path]:
    """Extract Steam library root paths from a `libraryfolders.vdf` file."""
    if not vdf_path.is_file():
        return []
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    found: list[Path] = []
    seen: set[str] = set()

    def _add(raw_path: str) -> None:
        cleaned = raw_path.replace("\\\\", "\\").strip()
        if not cleaned:
            return
        candidate = Path(cleaned).expanduser()
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            found.append(candidate)

    for match in _VDF_PATH_RE.finditer(text):
        _add(match.group(1))
    for line in text.splitlines():
        legacy = _VDF_LEGACY_LIB_RE.match(line)
        if legacy:
            _add(legacy.group(1))
    return found


def detect_filesystem_type(target: Path, proc_mounts: Path = Path("/proc/mounts")) -> str | None:
    """Return the Linux filesystem type hosting `target` by matching `/proc/mounts`."""
    if not proc_mounts.is_file():
        return None
    try:
        probe = target
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        resolved = os.path.realpath(probe)
        lines = proc_mounts.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    best_len = -1
    best_fs: str | None = None
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mountpoint = parts[1].replace("\\040", " ")
        fstype = parts[2]
        if resolved == mountpoint or (
            mountpoint == "/" or resolved.startswith(mountpoint.rstrip("/") + "/")
        ):
            if len(mountpoint) > best_len:
                best_len = len(mountpoint)
                best_fs = fstype
    return best_fs


def _build_prefix_record(
    *,
    source_kind: str,
    game_data_dir: Path,
    mods_dir: Path | None = None,
    prefix_root: Path | None = None,
    is_flatpak: bool = False,
) -> DetectedPrefix:
    actual_mods = mods_dir if mods_dir is not None else (game_data_dir / "Mods")
    fstype = detect_filesystem_type(actual_mods)
    symlink_warning: str | None = None
    if fstype and fstype.lower() in SYMLINK_HOSTILE_FS:
        symlink_warning = (
            f"Mods directory is on a {fstype} filesystem where Linux symlinks may fail; "
            "consider `llamapkg config set deploy_mode copy`."
        )
    elif is_flatpak:
        symlink_warning = (
            "Flatpak Steam runs inside a sandbox; if staging lives outside Flatpak's "
            "filesystem permissions, Proton may not follow symlinks. Grant access to "
            "~/.local/share/llamapkg or use `deploy_mode = copy`."
        )

    return DetectedPrefix(
        source_kind=source_kind,
        mods_dir=actual_mods,
        game_data_dir=game_data_dir,
        prefix_root=prefix_root,
        has_mods_dir=actual_mods.is_dir(),
        has_resource_cfg=(actual_mods / "Resource.cfg").is_file(),
        has_options_ini=(game_data_dir / "Options.ini").is_file(),
        has_thumbcache=(game_data_dir / "localthumbcache.package").is_file(),
        is_flatpak=is_flatpak,
        filesystem_type=fstype,
        symlink_warning=symlink_warning,
    )


def _find_game_data_in_drive_c(drive_c: Path) -> list[Path]:
    """Locate Sims 4 Documents directories inside a Wine `drive_c`."""
    users_dir = drive_c / "users"
    if not users_dir.is_dir():
        return []

    found: list[Path] = []
    # Prefer steamuser first, then any other user dir except Public.
    try:
        user_dirs = sorted(
            [p for p in users_dir.iterdir() if p.is_dir() and p.name.lower() != "public"],
            key=lambda p: (0 if p.name.lower() == "steamuser" else 1, p.name.lower()),
        )
    except OSError:
        return []

    for user_dir in user_dirs:
        ea_dir = user_dir / "Documents" / "Electronic Arts"
        if not ea_dir.is_dir():
            continue
        matched = False
        for game_name in SIMS4_GAME_DIR_NAMES:
            candidate = ea_dir / game_name
            if candidate.is_dir():
                found.append(candidate)
                matched = True
        if not matched:
            # Fallback for unexpected localized folder names containing "Sims 4".
            try:
                for child in ea_dir.iterdir():
                    if child.is_dir() and "sims 4" in child.name.lower():
                        found.append(child)
            except OSError:
                pass
    return found


def _inspect_compatdata(
    compat_dir: Path, source_kind: str, *, is_flatpak: bool = False
) -> list[DetectedPrefix]:
    """Inspect a `compatdata/1222670` directory."""
    if not compat_dir.is_dir():
        return []
    pfx_dir = compat_dir / "pfx"
    drive_c = pfx_dir / "drive_c" if (pfx_dir / "drive_c").is_dir() else (compat_dir / "drive_c")
    if not drive_c.is_dir():
        return []

    game_dirs = _find_game_data_in_drive_c(drive_c)
    if not game_dirs:
        # Prefix exists (e.g. Steam created compatdata) even if game hasn't created Mods yet.
        default_game = drive_c / "users" / "steamuser" / "Documents" / "Electronic Arts" / "The Sims 4"
        return [
            _build_prefix_record(
                source_kind=source_kind,
                game_data_dir=default_game,
                prefix_root=compat_dir,
                is_flatpak=is_flatpak,
            )
        ]

    return [
        _build_prefix_record(
            source_kind=source_kind,
            game_data_dir=game_dir,
            prefix_root=compat_dir,
            is_flatpak=is_flatpak,
        )
        for game_dir in game_dirs
    ]


def _collect_native_documents_prefixes(
    base_home: Path,
    *,
    platform: str,
    env: dict[str, str] | None = None,
) -> list[DetectedPrefix]:
    """Discover native Windows or macOS `Documents/Electronic Arts/The Sims 4` directories."""
    environ = os.environ if env is None else env
    doc_roots: list[tuple[str, Path]] = []

    if platform.startswith("win"):
        doc_roots.append(("windows-native", base_home / "Documents"))
        for od_key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            od_val = environ.get(od_key)
            if od_val:
                doc_roots.append(("windows-onedrive", Path(od_val).expanduser() / "Documents"))
        doc_roots.append(("windows-onedrive", base_home / "OneDrive" / "Documents"))
    elif platform == "darwin":
        doc_roots.append(("macos-native", base_home / "Documents"))

    found: list[DetectedPrefix] = []
    seen: set[str] = set()
    for kind, docs_dir in doc_roots:
        ea_dir = docs_dir / "Electronic Arts"
        if not ea_dir.is_dir():
            continue
        for game_name in SIMS4_GAME_DIR_NAMES:
            game_dir = ea_dir / game_name
            if not game_dir.is_dir():
                continue
            key = os.path.realpath(game_dir)
            if key in seen:
                continue
            seen.add(key)
            found.append(
                _build_prefix_record(
                    source_kind=kind,
                    game_data_dir=game_dir,
                    prefix_root=docs_dir,
                    is_flatpak=False,
                )
            )
    return found


def detect_prefixes(
    *,
    home: Path | None = None,
    explicit_mods_dir: Path | None = None,
    extra_steam_roots: list[Path] | None = None,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> list[DetectedPrefix]:
    """Discover all Sims 4 Mods directories on Linux (Steam/Proton/Heroic/Lutris/Bottles), Windows, or macOS."""
    plat = (platform or sys.platform).lower()
    base_home = (home or Path.home()).expanduser()
    results: list[DetectedPrefix] = []
    seen_mods_realpaths: set[str] = set()

    def _add(record: DetectedPrefix) -> None:
        key = os.path.realpath(record.mods_dir)
        if key not in seen_mods_realpaths:
            seen_mods_realpaths.add(key)
            results.append(record)

    if explicit_mods_dir is not None:
        mods_path = explicit_mods_dir.expanduser()
        game_dir = mods_path.parent if mods_path.name.lower() == "mods" else mods_path
        _add(
            _build_prefix_record(
                source_kind="configured",
                game_data_dir=game_dir,
                mods_dir=mods_path,
                prefix_root=None,
                is_flatpak=".var/app/com.valvesoftware.Steam" in str(mods_path),
            )
        )

    if plat.startswith("win") or plat == "darwin":
        for rec in _collect_native_documents_prefixes(base_home, platform=plat, env=env):
            _add(rec)
        return results

    steam_roots: list[tuple[str, Path, bool]] = [
        ("steam-native", base_home / ".local" / "share" / "Steam", False),
        ("steam-native", base_home / ".steam" / "steam", False),
        ("steam-debian", base_home / ".steam" / "debian-installation", False),
        (
            "steam-flatpak",
            base_home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            True,
        ),
        (
            "steam-flatpak",
            base_home / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
            True,
        ),
    ]
    for extra in extra_steam_roots or []:
        steam_roots.append(("steam-custom", extra.expanduser(), False))

    visited_libs: set[str] = set()
    for kind, steam_root, is_flatpak in steam_roots:
        if not steam_root.is_dir():
            continue
        libs_to_check: list[tuple[str, Path]] = [(kind, steam_root)]
        vdf = steam_root / "steamapps" / "libraryfolders.vdf"
        for lib_path in parse_library_folders_vdf(vdf):
            libs_to_check.append((f"{kind}-library", lib_path))

        for lib_kind, lib_root in libs_to_check:
            lib_real = os.path.realpath(lib_root)
            if lib_real in visited_libs:
                continue
            visited_libs.add(lib_real)
            compat = lib_root / "steamapps" / "compatdata" / SIMS4_STEAM_APP_ID
            for rec in _inspect_compatdata(compat, lib_kind, is_flatpak=is_flatpak):
                _add(rec)

    # Check Heroic Games Launcher (EA App / Epic on Linux & Steam Deck) and Lutris prefixes.
    for kind, pfx_root, is_flatpak in (
        _collect_heroic_prefixes(base_home) + _collect_lutris_prefixes(base_home)
    ):
        for rec in _inspect_wine_prefix_root(pfx_root, kind, is_flatpak=is_flatpak):
            _add(rec)

    # Check Bottles and generic Wine/Games prefixes.
    bottle_roots = [
        ("bottles", base_home / ".local" / "share" / "bottles" / "bottles", False),
        (
            "bottles-flatpak",
            base_home / ".var" / "app" / "com.usebottles.bottles" / "data" / "bottles" / "bottles",
            True,
        ),
        ("wine-games", base_home / "Games", False),
    ]
    for kind, parent_dir, is_flatpak in bottle_roots:
        if not parent_dir.is_dir():
            continue
        try:
            children = sorted(parent_dir.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            for rec in _inspect_wine_prefix_root(child, kind, is_flatpak=is_flatpak):
                _add(rec)

    return results


def resolve_mods_dir(
    config: AppConfig,
    *,
    explicit_mods_dir: Path | None = None,
    home: Path | None = None,
) -> tuple[Path, Path | None, DetectedPrefix | None]:
    """Resolve the active Mods directory and parent Sims 4 data directory.

    Precedence:
    1. Explicit `--mods-dir` flag
    2. `mods_dir` from config / `LLAMAPKG_MODS_DIR`
    3. Auto-detected Steam/Proton/Wine prefix
    """
    chosen = explicit_mods_dir or config.mods_dir
    if chosen is not None:
        mods_path = chosen.expanduser()
        game_dir = mods_path.parent if mods_path.name.lower() == "mods" else None
        detected = _build_prefix_record(
            source_kind="configured",
            game_data_dir=game_dir or mods_path.parent,
            mods_dir=mods_path,
            is_flatpak=".var/app/com.valvesoftware.Steam" in str(mods_path),
        )
        return mods_path, game_dir, detected

    prefixes = detect_prefixes(home=home)
    if not prefixes:
        raise FileNotFoundError(
            "Could not locate a Sims 4 prefix or Mods directory automatically. "
            "Run `llamapkg detect` or set one with `llamapkg config set mods_dir /path/to/Mods`."
        )
    primary = prefixes[0]
    return primary.mods_dir, primary.game_data_dir, primary


def resolve_tray_dir(
    config: AppConfig,
    *,
    explicit_mods_dir: Path | None = None,
    explicit_tray_dir: Path | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the active Sims 4 Tray directory.

    Precedence:
    1. Explicit `explicit_tray_dir`
    2. `tray_dir` from config.toml / `LLAMAPKG_TRAY_DIR`
    3. Sibling `Tray/` folder inside the resolved Sims 4 user data directory
    """
    if explicit_tray_dir is not None:
        return explicit_tray_dir.expanduser()
    if config.tray_dir is not None:
        return config.tray_dir.expanduser()
    mods_dir, game_data_dir, _ = resolve_mods_dir(
        config, explicit_mods_dir=explicit_mods_dir, home=home
    )
    gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir)
    return gdir / "Tray"
