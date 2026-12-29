# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""FreeDesktop `.desktop` launcher & scalable SVG icon installation for Linux desktops."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from typing import Any

from llamapkg import __app_id__, __app_name__


@dataclass(slots=True)
class DesktopInstallStatus:
    """State of LlamaPkg's FreeDesktop application launcher and scalable SVG icon."""

    installed: bool
    desktop_file: Path
    icon_file: Path
    desktop_exists: bool
    icon_exists: bool
    exec_command: str | None = None
    updated_caches: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "desktop_file": str(self.desktop_file),
            "icon_file": str(self.icon_file),
            "desktop_exists": self.desktop_exists,
            "icon_exists": self.icon_exists,
            "exec_command": self.exec_command,
            "updated_caches": list(self.updated_caches),
        }


def default_xdg_data_home() -> Path:
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".local" / "share"


def default_applications_dir() -> Path:
    return default_xdg_data_home() / "applications"


def default_icons_dir() -> Path:
    return default_xdg_data_home() / "icons" / "hicolor" / "scalable" / "apps"


def resolve_llamapkg_exec() -> str:
    """Resolve the best runnable `llamapkg` command prefix for `.desktop` Exec lines."""
    on_path = shutil.which("llamapkg")
    if on_path:
        return shlex.quote(on_path)

    # Check source checkout's ./bin/llamapkg wrapper relative to this module
    repo_bin = Path(__file__).resolve().parents[2] / "bin" / "llamapkg"
    if repo_bin.is_file() and os.access(repo_bin, os.X_OK):
        return shlex.quote(str(repo_bin))

    return f"{shlex.quote(sys.executable)} -m llamapkg"


def render_desktop_entry(exec_prefix: str | None = None) -> str:
    """Render a FreeDesktop-compliant `.desktop` file for LlamaPkg."""
    prefix = (exec_prefix or "").strip() or resolve_llamapkg_exec()
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        f"Name={__app_name__}\n"
        "GenericName=Sims 4 Mod Manager\n"
        "Comment=Linux-native package manager for The Sims 4 mods, Tray items, and saves\n"
        f"Exec={prefix} gui\n"
        f"Icon={__app_id__}\n"
        "Terminal=false\n"
        "Categories=Game;Utility;\n"
        "Keywords=Sims4;The Sims 4;Mods;Custom Content;CC;CurseForge;Patreon;Proton;Steam;\n"
        "StartupNotify=true\n"
        f"StartupWMClass={__app_id__}\n"
        "Actions=play;\n"
        "\n"
        "[Desktop Action play]\n"
        "Name=Launch The Sims 4\n"
        f"Exec={prefix} play\n"
    )


def _refresh_desktop_caches(applications_dir: Path, icons_dir: Path) -> list[str]:
    updated: list[str] = []
    upd_desktop = shutil.which("update-desktop-database")
    if upd_desktop and applications_dir.is_dir():
        try:
            subprocess.run(
                [upd_desktop, str(applications_dir)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
            updated.append("update-desktop-database")
        except (OSError, subprocess.SubprocessError):
            pass

    gtk_icon_cache = shutil.which("gtk-update-icon-cache")
    hicolor_root = icons_dir.parent.parent  # .../icons/hicolor
    if gtk_icon_cache and (hicolor_root / "index.theme").is_file():
        try:
            subprocess.run(
                [gtk_icon_cache, "-f", "-t", str(hicolor_root)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
            updated.append("gtk-update-icon-cache")
        except (OSError, subprocess.SubprocessError):
            pass
    return updated


def _read_exec_from_desktop(desktop_file: Path) -> str | None:
    if not desktop_file.is_file():
        return None
    try:
        for line in desktop_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Exec="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def get_desktop_status(
    *,
    applications_dir: Path | None = None,
    icons_dir: Path | None = None,
) -> DesktopInstallStatus:
    apps_dir = (applications_dir or default_applications_dir()).expanduser()
    ic_dir = (icons_dir or default_icons_dir()).expanduser()
    desktop_file = apps_dir / f"{__app_id__}.desktop"
    icon_file = ic_dir / f"{__app_id__}.svg"
    d_ok = desktop_file.is_file()
    i_ok = icon_file.is_file()
    return DesktopInstallStatus(
        installed=d_ok and i_ok,
        desktop_file=desktop_file,
        icon_file=icon_file,
        desktop_exists=d_ok,
        icon_exists=i_ok,
        exec_command=_read_exec_from_desktop(desktop_file),
    )


def install_desktop_entry(
    *,
    applications_dir: Path | None = None,
    icons_dir: Path | None = None,
    exec_override: str | None = None,
    run_cache_updaters: bool = True,
) -> DesktopInstallStatus:
    """Install LlamaPkg's `.desktop` launcher and scalable SVG icon for the current user."""
    apps_dir = (applications_dir or default_applications_dir()).expanduser()
    ic_dir = (icons_dir or default_icons_dir()).expanduser()
    apps_dir.mkdir(parents=True, exist_ok=True)
    ic_dir.mkdir(parents=True, exist_ok=True)

    desktop_file = apps_dir / f"{__app_id__}.desktop"
    icon_file = ic_dir / f"{__app_id__}.svg"

    # Prefer the high-detail repo SVG asset if available, else bundled ICON_SVGS["app"].
    repo_svg = Path(__file__).resolve().parents[2] / "assets" / f"{__app_id__}.svg"
    if repo_svg.is_file():
        icon_bytes = repo_svg.read_bytes()
    else:
        from llamapkg.ui.icons import get_svg_bytes

        icon_bytes = get_svg_bytes("app")

    icon_file.write_bytes(icon_bytes)
    desktop_file.write_text(render_desktop_entry(exec_override), encoding="utf-8")

    updated = _refresh_desktop_caches(apps_dir, ic_dir) if run_cache_updaters else []
    return DesktopInstallStatus(
        installed=True,
        desktop_file=desktop_file,
        icon_file=icon_file,
        desktop_exists=True,
        icon_exists=True,
        exec_command=_read_exec_from_desktop(desktop_file),
        updated_caches=updated,
    )


def uninstall_desktop_entry(
    *,
    applications_dir: Path | None = None,
    icons_dir: Path | None = None,
    run_cache_updaters: bool = True,
) -> DesktopInstallStatus:
    """Remove LlamaPkg's user `.desktop` launcher and SVG icon."""
    apps_dir = (applications_dir or default_applications_dir()).expanduser()
    ic_dir = (icons_dir or default_icons_dir()).expanduser()
    desktop_file = apps_dir / f"{__app_id__}.desktop"
    icon_file = ic_dir / f"{__app_id__}.svg"
    desktop_file.unlink(missing_ok=True)
    icon_file.unlink(missing_ok=True)
    updated = _refresh_desktop_caches(apps_dir, ic_dir) if run_cache_updaters else []
    return DesktopInstallStatus(
        installed=False,
        desktop_file=desktop_file,
        icon_file=icon_file,
        desktop_exists=False,
        icon_exists=False,
        exec_command=None,
        updated_caches=updated,
    )
