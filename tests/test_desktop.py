# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Linux `.desktop` launcher & scalable Llama + Crate SVG app icon integration."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from llamapkg import __app_id__
from llamapkg.cli import main as cli_main
from llamapkg.desktop import (
    get_desktop_status,
    install_desktop_entry,
    render_desktop_entry,
    uninstall_desktop_entry,
)


class TestDesktopLauncherIntegration(unittest.TestCase):
    def test_render_desktop_entry_contains_required_freedesktop_fields(self) -> None:
        text = render_desktop_entry("/usr/local/bin/llamapkg")
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Type=Application", text)
        self.assertIn("Exec=/usr/local/bin/llamapkg gui", text)
        self.assertIn(f"Icon={__app_id__}", text)
        self.assertIn(f"StartupWMClass={__app_id__}", text)
        self.assertIn("[Desktop Action play]", text)
        self.assertIn("Exec=/usr/local/bin/llamapkg play", text)

    def test_install_status_uninstall_and_cli_desktop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            xdg_data = root / "xdg_data"
            env = {"XDG_DATA_HOME": str(xdg_data)}

            def _run(*argv: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False):
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli_main(list(argv))
                return code, out.getvalue(), err.getvalue()

            # Initially not installed
            code, out, err = _run("desktop", "status", "--json")
            self.assertEqual(code, 0, msg=err)
            self.assertFalse(json.loads(out)["installed"])

            # Install via CLI
            with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/llamapkg" if x == "llamapkg" else None):
                code, out, err = _run("desktop", "install", "--json")
            self.assertEqual(code, 0, msg=err)
            payload = json.loads(out)
            self.assertTrue(payload["installed"])
            desktop_path = Path(payload["desktop_file"])
            icon_path = Path(payload["icon_file"])
            self.assertTrue(desktop_path.is_file())
            self.assertTrue(icon_path.is_file())
            self.assertIn("Exec=/usr/bin/llamapkg gui", desktop_path.read_text(encoding="utf-8"))
            svg_text = icon_path.read_text(encoding="utf-8")
            self.assertIn("<svg", svg_text)
            self.assertIn("app-llama", svg_text)
            self.assertIn("app-gem-l", svg_text)

            # Uninstall via CLI
            code, out, err = _run("desktop", "uninstall", "--json")
            self.assertEqual(code, 0, msg=err)
            self.assertFalse(json.loads(out)["installed"])
            self.assertFalse(desktop_path.exists())
            self.assertFalse(icon_path.exists())

            # Direct helper check with custom directories
            apps_dir = root / "apps"
            icons_dir = root / "icons" / "hicolor" / "scalable" / "apps"
            st = install_desktop_entry(
                applications_dir=apps_dir,
                icons_dir=icons_dir,
                exec_override="/opt/llamapkg/bin/llamapkg",
                run_cache_updaters=False,
            )
            self.assertTrue(st.installed)
            self.assertTrue(get_desktop_status(applications_dir=apps_dir, icons_dir=icons_dir).installed)
            uninstall_desktop_entry(
                applications_dir=apps_dir, icons_dir=icons_dir, run_cache_updaters=False
            )
            self.assertFalse(get_desktop_status(applications_dir=apps_dir, icons_dir=icons_dir).installed)


if __name__ == "__main__":
    unittest.main()
