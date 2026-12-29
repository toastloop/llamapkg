# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for the Deep Broken-File & Wrong-Game CC Scanner."""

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
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.health import scan_mod_health, trash_health_issues
from llamapkg.installer import ModManager
from llamapkg.trash import list_trash_items
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


def _make_valid_dbpf21_bytes() -> bytes:
    """Build a minimal valid DBPF 2.1 .package with 0 index entries."""
    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, 2, 1)  # major=2, minor=1 (Sims 4)
    struct.pack_into("<I", hdr, 36, 0)  # index_count = 0
    struct.pack_into("<I", hdr, 44, 4)  # index_size = 4 (flags only)
    struct.pack_into("<Q", hdr, 64, 96)  # index_offset = 96
    return bytes(hdr) + struct.pack("<I", 0)


def _make_wrong_game_dbpf(major: int, minor: int) -> bytes:
    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, major, minor)
    return bytes(hdr)


def _make_valid_ts4script(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("my_mod/main.py", "print('hello sims 4')\n")


class TestDeepBrokenFileAndWrongGameScanner(unittest.TestCase):
    def test_detects_wrong_game_corrupt_empty_stray_and_trashes_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # 1. Valid managed Sims 4 package + valid managed .ts4script (should stay untouched!)
            good_pkg = root / "good_cc.package"
            good_pkg.write_bytes(_make_valid_dbpf21_bytes())
            mgr.add(good_pkg, slug="good-cc")

            good_scr = root / "good_mod.ts4script"
            _make_valid_ts4script(good_scr)
            mgr.add(good_scr, slug="good-script")

            # 2. Managed mod containing a Sims 3 DBPF 2.0 package
            s3_pkg = root / "old_sims3_hair.package"
            s3_pkg.write_bytes(_make_wrong_game_dbpf(2, 0))
            mgr.add(s3_pkg, slug="bad-sims3")

            # 3. Unmanaged broken files dropped loose in Mods/
            (mods_dir / "sims2_couch.package").write_bytes(_make_wrong_game_dbpf(1, 1))
            (mods_dir / "empty_zero.package").write_bytes(b"")
            (mods_dir / "html_404.package").write_bytes(b"<!DOCTYPE html><html>404</html>")
            (mods_dir / "renamed_zip.package").write_bytes(b"PK\x03\x04fakezip")
            (mods_dir / "broken_script.ts4script").write_bytes(b"not a valid zip archive")
            empty_scr = mods_dir / "no_py_script.ts4script"
            with zipfile.ZipFile(empty_scr, "w") as zf:
                zf.writestr("readme.txt", "no python here")
            (mods_dir / "forgot_to_extract.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

            rep = scan_mod_health(mods_dir, db=db, paths=paths)
            by_name = {Path(i.rel_path).name: i for i in rep.issues}

            self.assertNotIn("good_cc.package", by_name)
            self.assertNotIn("good_mod.ts4script", by_name)
            self.assertEqual(by_name["old_sims3_hair.package"].code, "WRONG_GAME_SIMS3")
            self.assertEqual(by_name["old_sims3_hair.package"].owner_slug, "bad-sims3")
            self.assertEqual(by_name["sims2_couch.package"].code, "WRONG_GAME_SIMS2")
            self.assertEqual(by_name["empty_zero.package"].code, "EMPTY_MOD_FILE")
            self.assertEqual(by_name["html_404.package"].code, "CORRUPT_PACKAGE")
            self.assertIn("HTML/XML", by_name["html_404.package"].detail)
            self.assertEqual(by_name["renamed_zip.package"].code, "CORRUPT_PACKAGE")
            self.assertIn("ZIP archive", by_name["renamed_zip.package"].detail)
            self.assertEqual(by_name["broken_script.ts4script"].code, "CORRUPT_SCRIPT")
            self.assertEqual(by_name["no_py_script.ts4script"].code, "EMPTY_SCRIPT")
            self.assertEqual(by_name["no_py_script.ts4script"].severity, "warn")
            self.assertEqual(by_name["forgot_to_extract.zip"].code, "STRAY_ARCHIVE")

            # Doctor surfaces the wrong-game & corrupt findings too.
            doc = run_doctor(mods_dir=mods_dir, db=db, paths=paths)
            doc_codes = {f.code for f in doc.findings}
            self.assertIn("WRONG_GAME_SIMS2", doc_codes)
            self.assertIn("WRONG_GAME_SIMS3", doc_codes)
            self.assertIn("CORRUPT_SCRIPT", doc_codes)

            # TUI `b` overlay on Doctor tab displays findings cleanly.
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 2
            tui._handle_action(None, ord("b"))
            self.assertTrue(tui.showing_health_scan)
            rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("Sims 2 Package" in r[0] for r in rows))
            self.assertTrue(any("Sims 3 Package" in r[0] for r in rows))

            # CLI `llamapkg health --trash-broken --json` moves all error items to recoverable Trash.
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out):
                rc = cli_main(["--mods-dir", str(mods_dir), "--json", "health", "--trash-broken"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["cleanup"]["removed_mods"], ["bad-sims3"])
            self.assertEqual(len(payload["cleanup"]["removed_unmanaged_files"]), 5)

            # Good mods remain untouched; trashed items are recoverable in Trash!
            self.assertIsNotNone(db.get_mod("good-cc"))
            self.assertIsNotNone(db.get_mod("good-script"))
            self.assertIsNone(db.get_mod("bad-sims3"))
            self.assertGreaterEqual(len(list_trash_items(paths)), 6)

            # Re-scan now has 0 error issues (only the 2 warnings: EMPTY_SCRIPT & STRAY_ARCHIVE).
            after = scan_mod_health(mods_dir, db=db, paths=paths)
            self.assertEqual(after.error_count, 0)
            self.assertEqual(after.warning_count, 2)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_health_scan_dialog_populates_and_trashes(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import HealthScanDialog, LlamaPkgQtWindow, QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            (mods_dir / "bad_s2.package").write_bytes(_make_wrong_game_dbpf(1, 0))

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            win = LlamaPkgQtWindow(ctrl)
            dlg = HealthScanDialog(ctrl, win, auto_scan=False)
            try:
                rep = ctrl.scan_mod_health()
                dlg.populate_report(rep)
                self.assertEqual(dlg.table.rowCount(), 1)
                self.assertEqual(len(dlg.selected_issues()), 1)
                dlg.trash_selected()
                self.assertEqual(dlg.table.rowCount(), 0)
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
