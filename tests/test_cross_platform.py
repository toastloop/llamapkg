# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Cross-platform tests for Windows and macOS paths, detection, deployment, launchers, and UI defaults."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from llamapkg.config import AppConfig, AppPaths, default_deploy_mode
from llamapkg.detect import detect_prefixes
from llamapkg.handoff import open_in_browser, open_in_file_manager, resolve_browser_downloads_dir
from llamapkg.installer import deploy_single_file
from llamapkg.launcher import build_sims4_launch_command
from llamapkg.notify import send_desktop_notification
from llamapkg.ui import ToolkitProbe, resolve_gui_toolkit


class TestCrossPlatformSupport(unittest.TestCase):
    def test_app_paths_resolve_for_windows_and_macos(self) -> None:
        win_paths = AppPaths.resolve(
            env={
                "USERPROFILE": "/fake/Users/Simmer",
                "APPDATA": "/fake/Users/Simmer/AppData/Roaming",
                "LOCALAPPDATA": "/fake/Users/Simmer/AppData/Local",
            },
            platform="win32",
        )
        self.assertEqual(win_paths.config_dir, Path("/fake/Users/Simmer/AppData/Roaming/LlamaPkg"))
        self.assertEqual(win_paths.data_dir, Path("/fake/Users/Simmer/AppData/Local/LlamaPkg"))
        self.assertEqual(win_paths.cache_dir, Path("/fake/Users/Simmer/AppData/Local/LlamaPkg/Cache"))
        self.assertEqual(default_deploy_mode("win32"), "hardlink")

        mac_paths = AppPaths.resolve(
            env={"HOME": "/fake/Users/simmer"},
            platform="darwin",
        )
        self.assertEqual(
            mac_paths.config_dir,
            Path("/fake/Users/simmer/Library/Application Support/LlamaPkg"),
        )
        self.assertEqual(
            mac_paths.data_dir,
            Path("/fake/Users/simmer/Library/Application Support/LlamaPkg"),
        )
        self.assertEqual(mac_paths.cache_dir, Path("/fake/Users/simmer/Library/Caches/LlamaPkg"))
        self.assertEqual(default_deploy_mode("darwin"), "symlink")
        self.assertEqual(default_deploy_mode("linux"), "symlink")

    def test_detect_prefixes_windows_onedrive_and_macos(self) -> None:
        with tempfile.TemporaryDirectory(prefix="llamapkg-xplat-detect-") as tmp:
            home = Path(tmp)
            native_mods = home / "Documents" / "Electronic Arts" / "The Sims 4" / "Mods"
            native_mods.mkdir(parents=True)
            onedrive_mods = (
                home / "OneDrive" / "Documents" / "Electronic Arts" / "Die Sims 4" / "Mods"
            )
            onedrive_mods.mkdir(parents=True)

            win_found = detect_prefixes(home=home, platform="win32", env={})
            win_kinds = {p.source_kind for p in win_found}
            self.assertIn("windows-native", win_kinds)
            self.assertIn("windows-onedrive", win_kinds)

            mac_found = detect_prefixes(home=home, platform="darwin", env={})
            self.assertEqual(len(mac_found), 1)
            self.assertEqual(mac_found[0].source_kind, "macos-native")
            self.assertEqual(mac_found[0].mods_dir, native_mods)

    def test_deploy_single_file_windows_fallback_chain(self) -> None:
        with tempfile.TemporaryDirectory(prefix="llamapkg-xplat-deploy-") as tmp:
            root = Path(tmp)
            src = root / "staged.package"
            src.write_bytes(b"DBPF-payload")
            dest_hl = root / "out_hl.package"
            dest_cp = root / "out_cp.package"

            # Symlink fails -> falls back to hardlink when allow_fallback=True.
            with mock.patch("os.symlink", side_effect=OSError("WinError 1314")):
                mode = deploy_single_file(src, dest_hl, "symlink", allow_fallback=True)
            self.assertEqual(mode, "hardlink")
            self.assertTrue(dest_hl.is_file())

            # Both symlink and hardlink fail (cross-drive EXDEV) -> falls back to copy.
            with mock.patch("os.symlink", side_effect=OSError("WinError 1314")), mock.patch(
                "os.link", side_effect=OSError("EXDEV")
            ):
                mode2 = deploy_single_file(src, dest_cp, "symlink", allow_fallback=True)
            self.assertEqual(mode2, "copy")
            self.assertEqual(dest_cp.read_bytes(), b"DBPF-payload")

    def test_downloads_launcher_openers_notifications_and_qt_default(self) -> None:
        cfg = AppConfig()
        win_dl = resolve_browser_downloads_dir(
            cfg,
            env={"USERPROFILE": "/fake/Users/Simmer"},
            platform="win32",
        )
        self.assertEqual(win_dl, Path("/fake/Users/Simmer/Downloads"))

        # Launch commands on Windows & macOS.
        with mock.patch("shutil.which", return_value=None):
            kind_w, cmd_w = build_sims4_launch_command(
                disable_packs_flag="-disablepacks:EP01",
                platform="win32",
            )
            self.assertEqual(kind_w, "win-steam-uri")
            self.assertTrue(any("steam://run/1222670" in part for part in cmd_w))

            kind_m, cmd_m = build_sims4_launch_command(
                disable_packs_flag="-disablepacks:EP01",
                platform="darwin",
            )
            self.assertEqual(kind_m, "mac-steam-uri")
            self.assertTrue(any("steam://run/1222670" in part for part in cmd_m))

        # File manager and browser opener on macOS.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch("shutil.which", return_value="/usr/bin/open"), mock.patch(
                "subprocess.Popen"
            ) as popen_mock:
                ok_fm, msg_fm = open_in_file_manager(folder, platform="darwin")
                self.assertTrue(ok_fm, msg_fm)
                ok_br, msg_br = open_in_browser("https://example.com", platform="darwin")
                self.assertTrue(ok_br, msg_br)
                self.assertEqual(popen_mock.call_count, 2)

        # Desktop notifications on macOS & Windows.
        with mock.patch("shutil.which", return_value="/usr/bin/osascript"), mock.patch(
            "subprocess.run",
            return_value=mock.Mock(returncode=0, stdout="", stderr=""),
        ):
            ok_mac, _ = send_desktop_notification("LlamaPkg", "2 updates", platform="darwin")
            self.assertTrue(ok_mac)

        with mock.patch("shutil.which", return_value="powershell.exe"), mock.patch(
            "subprocess.run",
            return_value=mock.Mock(returncode=0, stdout="", stderr=""),
        ):
            ok_win, _ = send_desktop_notification("LlamaPkg", "2 updates", platform="win32")
            self.assertTrue(ok_win)

        # GUI auto-selection prefers Qt6 on both Windows and macOS even when GTK4 is also present.
        both = ToolkitProbe(qt_binding="PyQt6", gtk4_available=True, adwaita_available=True)
        for plat in ("win32", "darwin"):
            tk, _ = resolve_gui_toolkit("auto", probe=both, platform=plat)
            self.assertEqual(tk, "qt")


if __name__ == "__main__":
    unittest.main()
