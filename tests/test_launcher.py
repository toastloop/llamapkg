# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Linux Steam Sims 4 Launcher (`llamapkg play`, `-disablepacks:...`, stale cache clear)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.config import AppPaths, set_config_value
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.launcher import build_sims4_launch_command, launch_sims4
from llamapkg.packs import save_disabled_packs


class TestSims4Launcher(unittest.TestCase):
    def test_launch_command_prefers_native_steam_then_xdg_uri(self) -> None:
        with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/steam" if x == "steam" else None):
            kind, cmd = build_sims4_launch_command(disable_packs_flag="-disablepacks:EP09,GP09")
            self.assertEqual(kind, "steam")
            self.assertEqual(cmd, ["/usr/bin/steam", "-applaunch", "1222670", "-disablepacks:EP09,GP09"])

        with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/xdg-open" if x == "xdg-open" else None):
            kind, cmd = build_sims4_launch_command(disable_packs_flag="-disablepacks:GP09")
            self.assertEqual(kind, "xdg-steam-uri")
            self.assertEqual(cmd[0], "/usr/bin/xdg-open")
            self.assertIn("steam://run/1222670//", cmd[1])
            self.assertIn("-disablepacks%3AGP09", cmd[1])

    def test_launch_clears_stale_cache_passes_disabled_packs_and_cli_play(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            game_dir = root / "The Sims 4"
            mods_dir = game_dir / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            set_config_value("mods_dir", str(mods_dir), paths)

            # Create a mod newer than localthumbcache.package
            mod_pkg = mods_dir / "fresh.package"
            mod_pkg.write_bytes(b"mod")
            tc = game_dir / "localthumbcache.package"
            tc.write_bytes(b"stale-cache")
            os.utime(tc, (1_000_000, 1_000_000))

            save_disabled_packs(paths, ["GP09", "SP22"])

            with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/steam" if x == "steam" else None), mock.patch("subprocess.Popen") as popen_mock:
                # 1. Dry-run does not delete cache or spawn Steam
                dry = launch_sims4(paths=paths, mods_dir=mods_dir, dry_run=True)
                self.assertTrue(dry.dry_run)
                self.assertFalse(dry.launched)
                self.assertTrue(tc.is_file())
                self.assertEqual(dry.cache_cleared_files, ["localthumbcache.package"])
                self.assertEqual(dry.disable_packs_flag, "-disablepacks:GP09,SP22")
                popen_mock.assert_not_called()

                # 2. Live CLI `llamapkg play --json` clears stale cache and spawns Steam with -disablepacks
                env = {
                    "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                    "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                    "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                    "LLAMAPKG_MODS_DIR": str(mods_dir),
                }
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False):
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli_main(["play", "--json"])
                self.assertEqual(code, 0, msg=err.getvalue())
                payload = json.loads(out.getvalue())
                self.assertTrue(payload["launched"])
                self.assertFalse(tc.exists())
                self.assertEqual(
                    payload["command"],
                    ["/usr/bin/steam", "-applaunch", "1222670", "-disablepacks:GP09,SP22"],
                )
                popen_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
