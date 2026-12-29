# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for automatic Sims 4 patch detection via GameVersion.txt."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.gameversion import (
    acknowledge_game_version,
    check_game_version,
    parse_game_version_bytes,
)
from llamapkg.installer import ModManager
from llamapkg.patchday import run_patch_day_safe_mode
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits


class TestGameVersionPatchDetection(unittest.TestCase):
    def test_parse_game_version_binary_prefix_utf8_and_utf16(self) -> None:
        # Native Sims 4 binary-prefixed GameVersion.txt format: 4-byte LE len + ASCII
        ver = b"1.112.481.1030"
        native_bytes = struct.pack("<I", len(ver)) + ver
        self.assertEqual(parse_game_version_bytes(native_bytes), "1.112.481.1030")
        self.assertEqual(parse_game_version_bytes(b"1.113.277.1030\n"), "1.113.277.1030")
        self.assertEqual(
            parse_game_version_bytes("1.114.12.1030".encode("utf-16")),
            "1.114.12.1030",
        )
        self.assertIsNone(parse_game_version_bytes(b""))
        self.assertIsNone(parse_game_version_bytes(b"no version here"))

    def test_end_to_end_patch_detection_doctor_auto_stamp_and_cli(self) -> None:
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

            gv_file = game_dir / "GameVersion.txt"
            v1 = b"1.112.481.1030"
            gv_file.write_bytes(struct.pack("<I", len(v1)) + v1)

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # First check silently records baseline without a false patch warning.
            st1 = check_game_version(paths, game_dir, db=db)
            self.assertEqual(st1.current_version, "1.112.481.1030")
            self.assertEqual(st1.last_seen_version, "1.112.481.1030")
            self.assertFalse(st1.updated_since_last_seen)

            # Install a script mod -> automatically stamps game_version = 1.112.481.1030.
            scr = root / "mccc.ts4script"
            scr.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            rep = mgr.add(scr, slug="mccc")
            self.assertEqual(rep.mod.game_version, "1.112.481.1030")

            # Simulate EA releasing a new Sims 4 patch!
            v2 = b"1.113.277.1030"
            gv_file.write_bytes(struct.pack("<I", len(v2)) + v2)

            st2 = check_game_version(paths, game_dir, db=db)
            self.assertTrue(st2.updated_since_last_seen)
            self.assertEqual(st2.last_seen_version, "1.112.481.1030")
            self.assertEqual(st2.current_version, "1.113.277.1030")
            self.assertEqual(st2.stale_script_mods, ["mccc"])

            # Doctor surfaces GAME_PATCH_DETECTED warning.
            doc = run_doctor(mods_dir=mods_dir, db=db, paths=paths, game_data_dir=game_dir)
            codes = {f.code for f in doc.findings}
            self.assertIn("GAME_PATCH_DETECTED", codes)

            # CLI `patch-day --status --json` reports the update.
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out):
                rc = cli_main(["--mods-dir", str(mods_dir), "--json", "patch-day", "--status"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["updated_since_last_seen"])
            self.assertEqual(payload["stale_script_mods"], ["mccc"])

            # CLI `patch-day --mark-verified` acknowledges patch and stamps enabled mods.
            out2 = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out2):
                rc2 = cli_main(["--mods-dir", str(mods_dir), "--json", "patch-day", "--mark-verified"])
            self.assertEqual(rc2, 0)
            p2 = json.loads(out2.getvalue())
            self.assertEqual(p2["marked_verified"], 1)
            self.assertFalse(p2["game_version"]["updated_since_last_seen"])
            self.assertEqual(db.get_mod("mccc").game_version, "1.113.277.1030")

            # Another patch -> running Patch Day Safe Mode auto-acknowledges it.
            gv_file.write_text("1.114.99.1030\n", encoding="utf-8")
            pd_rep = run_patch_day_safe_mode(
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                game_data_dir=game_dir,
                dry_run=False,
            )
            self.assertEqual(pd_rep.acknowledged_game_version, "1.114.99.1030")
            self.assertFalse(check_game_version(paths, game_dir, db=db).updated_since_last_seen)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_displays_game_version_pill_and_patch_detected_banner(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import LlamaPkgQtWindow, QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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
            gv_file = game_dir / "GameVersion.txt"
            gv_file.write_text("1.112.481.1030\n", encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            win = LlamaPkgQtWindow(ctrl)
            try:
                # Baseline: pill visible, patch banner hidden.
                self.assertFalse(win.game_ver_pill.isHidden())
                self.assertIn("1.112.481.1030", win.game_ver_pill.text())
                self.assertTrue(win.patch_banner.isHidden())

                # Patch arrives -> refresh_all shows patch banner!
                gv_file.write_text("1.113.277.1030\n", encoding="utf-8")
                win.refresh_all()
                self.assertIn("1.113.277.1030", win.game_ver_pill.text())
                self.assertFalse(win.patch_banner.isHidden())
                self.assertIn("1.112.481.1030", win.patch_banner_label.text())

                # Acknowledge clears the banner cleanly.
                win._on_acknowledge_patch()
                self.assertTrue(win.patch_banner.isHidden())
            finally:
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
