# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Frozen PyInstaller entry point for LlamaPkg (Windows .exe & macOS .app)."""

from __future__ import annotations

import os
import sys


def main() -> int:
    # macOS Finder passes a `-psn_0_...` process serial number argument when double-clicked.
    args = [arg for arg in sys.argv[1:] if not arg.startswith("-psn_")]

    # Prefer Qt6 in standalone Windows/macOS bundles.
    os.environ.setdefault("LLAMAPKG_GUI_TOOLKIT", "qt")

    if not args:
        from llamapkg.ui import main_gui

        return int(main_gui(["--toolkit", "qt"]))

    from llamapkg.cli import main as cli_main

    return int(cli_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
