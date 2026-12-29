# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""LlamaPkg UI package: pluggable TUI (curses) and GUI (Qt6 / GTK4) frontends."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Sequence

from llamapkg.config import VALID_GUI_TOOLKITS, AppConfig, AppPaths, load_config
from llamapkg.installer import LlamaPkgError
from llamapkg.ui.controller import LlamaPkgController


class ToolkitUnavailableError(LlamaPkgError):
    """Raised when no requested GUI toolkit is installed on the system."""


@dataclass(slots=True)
class ToolkitProbe:
    """Detected availability of optional GUI toolkits on the current Linux system."""

    qt_binding: str | None = None  # "PyQt6" | "PySide6" | None
    gtk4_available: bool = False
    adwaita_available: bool = False

    @property
    def qt_available(self) -> bool:
        return self.qt_binding is not None


def probe_gui_toolkits() -> ToolkitProbe:
    """Detect whether PyQt6/PySide6 and GTK4/libadwaita are importable."""
    qt_binding: str | None = None
    for candidate in ("PyQt6", "PySide6"):
        try:
            __import__(f"{candidate}.QtWidgets")
            qt_binding = candidate
            break
        except Exception:
            continue

    gtk4_ok = False
    adw_ok = False
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk  # type: ignore[import-not-found]

        _ = Gtk
        gtk4_ok = True
        try:
            gi.require_version("Adw", "1")
            from gi.repository import Adw  # type: ignore[import-not-found]

            _ = Adw
            adw_ok = True
        except Exception:
            adw_ok = False
    except Exception:
        gtk4_ok = False

    return ToolkitProbe(
        qt_binding=qt_binding,
        gtk4_available=gtk4_ok,
        adwaita_available=adw_ok,
    )


def resolve_gui_toolkit(
    preferred: str = "auto",
    *,
    desktop_env: str | None = None,
    probe: ToolkitProbe | None = None,
    platform: str | None = None,
) -> tuple[str, str]:
    """Select the active GUI toolkit ('qt' or 'gtk') and explain why.

    Honors explicit `qt`/`gtk` choice, prefers Qt6 on Windows/macOS, or uses
    `$XDG_CURRENT_DESKTOP` on Linux in `auto` mode with automatic fallback.
    """
    choice = preferred.strip().lower()
    if choice not in VALID_GUI_TOOLKITS:
        raise ValueError(
            f"Unknown GUI toolkit {preferred!r}; expected one of: {', '.join(VALID_GUI_TOOLKITS)}."
        )

    avail = probe if probe is not None else probe_gui_toolkits()

    if choice == "qt":
        if avail.qt_available:
            return "qt", f"Using Qt6 ({avail.qt_binding})"
        raise ToolkitUnavailableError(
            "Qt6 GUI requested, but neither PyQt6 nor PySide6 is installed. "
            "Install `python3-pyqt6` (or `pip install PyQt6`), try `--toolkit gtk`, "
            "or run `llamapkg tui`."
        )

    if choice == "gtk":
        if avail.gtk4_available:
            label = "GTK4 + libadwaita" if avail.adwaita_available else "GTK4"
            return "gtk", f"Using {label}"
        raise ToolkitUnavailableError(
            "GTK4 GUI requested, but PyGObject + GTK4 (`gir1.2-gtk-4.0`) are not installed. "
            "Install `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`, try `--toolkit qt`, "
            "or run `llamapkg tui`."
        )

    plat = (platform or sys.platform).lower()
    if plat.startswith("win") or plat == "darwin":
        prefers_qt = True
    else:
        desktop = (
            desktop_env
            if desktop_env is not None
            else (os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or "")
        ).lower()
        prefers_qt = any(token in desktop for token in ("kde", "plasma", "lxqt"))
    order = ("qt", "gtk") if prefers_qt else ("gtk", "qt")

    for candidate in order:
        if candidate == "qt" and avail.qt_available:
            return "qt", f"Auto-selected Qt6 ({avail.qt_binding})"
        if candidate == "gtk" and avail.gtk4_available:
            label = "GTK4 + libadwaita" if avail.adwaita_available else "GTK4"
            return "gtk", f"Auto-selected {label}"

    raise ToolkitUnavailableError(
        "No GUI toolkit found (neither PyQt6/PySide6 nor PyGObject/GTK4 is installed). "
        "Install `python3-pyqt6` or `python3-gi gir1.2-gtk-4.0`, or launch the zero-dependency "
        "terminal UI with `llamapkg tui`."
    )


def launch_tui(
    *,
    paths: AppPaths,
    config: AppConfig,
    explicit_mods_dir: Path | None = None,
) -> int:
    from llamapkg.ui.tui import run_tui

    controller = LlamaPkgController(
        paths=paths,
        config=config,
        explicit_mods_dir=explicit_mods_dir,
    )
    return run_tui(controller)


def launch_gui(
    *,
    paths: AppPaths,
    config: AppConfig,
    toolkit: str | None = None,
    explicit_mods_dir: Path | None = None,
    runner_override: dict[str, Callable[[LlamaPkgController], int]] | None = None,
) -> int:
    preferred = toolkit or config.ui.toolkit or "auto"
    selected, _ = resolve_gui_toolkit(preferred)
    controller = LlamaPkgController(
        paths=paths,
        config=config,
        explicit_mods_dir=explicit_mods_dir,
    )
    if runner_override and selected in runner_override:
        return runner_override[selected](controller)

    if selected == "qt":
        from llamapkg.ui.qt_app import run_qt_gui

        return run_qt_gui(controller)
    from llamapkg.ui.gtk_app import run_gtk_gui

    return run_gtk_gui(controller)


def main_gui(argv: Sequence[str] | None = None) -> int:
    """Direct entrypoint for `llamapkg-gui` desktop launcher."""
    from llamapkg.cli import main as cli_main

    extra = list(argv) if argv is not None else sys.argv[1:]
    return cli_main(["gui", *extra])


__all__ = [
    "LlamaPkgController",
    "ToolkitProbe",
    "ToolkitUnavailableError",
    "launch_gui",
    "launch_tui",
    "main_gui",
    "probe_gui_toolkits",
    "resolve_gui_toolkit",
]
