# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Pre-Update Version Rollback across installer, rollback engine, CLI, TUI, and Qt6."""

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
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.rollback import (
    DEFAULT_MAX_ROLLBACKS_PER_MOD,
    RollbackError,
    delete_rollback_snapshot,
    list_rollback_snapshots,
    prune_rollback_snapshots,
    rollback_mod,
)
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


def _setup_workspace(tmp_root: Path) -> tuple[AppPaths, AppConfig, Path, Path, Database]:
    paths = AppPaths(
        config_dir=tmp_root / "config",
        data_dir=tmp_root / "data",
        cache_dir=tmp_root / "cache",
    )
    game_dir = tmp_root / "The Sims 4"
    mods_dir = game_dir / "Mods"
    mods_dir.mkdir(parents=True)
    (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
    (game_dir / "localthumbcache.package").write_bytes(b"cache-bytes")
    config = AppConfig(mods_dir=mods_dir)
    db = Database(paths.db_file)
    return paths, config, mods_dir, game_dir, db


class TestPreUpdateVersionRollback(unittest.TestCase):
    def test_automatic_capture_reversible_rollback_and_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, game_dir, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # Install v1.0.0
            pkg_v1 = root / "cool-mod-v1.package"
            pkg_v1.write_bytes(b"payload-version-1.0.0")
            rep1 = mgr.add(
                pkg_v1,
                slug="cool-mod",
                display_name="Cool Mod",
                version="1.0.0",
                source_provider="web",
                source_url="https://example.com/cool-mod",
                category="gameplay",
                notes="Works on legacy save",
            )
            self.assertIsNone(rep1.rollback_snapshot_id)
            self.assertEqual(list_rollback_snapshots(paths), [])

            # Update to v2.0.0 (replace=True) -> v1.0.0 is automatically captured!
            pkg_v2 = root / "cool-mod-v2.package"
            pkg_v2.write_bytes(b"payload-version-2.0.0-broken")
            rep2 = mgr.add(
                pkg_v2,
                slug="cool-mod",
                display_name="Cool Mod",
                version="2.0.0",
                replace=True,
                source_provider="web",
                source_url="https://example.com/cool-mod",
            )
            self.assertIsNotNone(rep2.rollback_snapshot_id)
            snaps = list_rollback_snapshots(paths, slug="cool-mod")
            self.assertEqual(len(snaps), 1)
            self.assertEqual(snaps[0].version, "1.0.0")
            self.assertEqual(snaps[0].replaced_by_version, "2.0.0")

            # Verify active deployed file is v2.0.0
            deployed_v2 = mods_dir / "cool-mod" / "cool-mod-v2.package"
            self.assertTrue(deployed_v2.exists())
            self.assertEqual(deployed_v2.read_bytes(), b"payload-version-2.0.0-broken")

            # Roll back in 1 call -> restores v1.0.0 files, clears cache, AND snapshots v2.0.0!
            res = rollback_mod(
                "cool-mod",
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                game_data_dir=game_dir,
            )
            self.assertEqual(res.mod.version, "1.0.0")
            self.assertEqual(res.previous_version, "2.0.0")
            self.assertEqual(res.mod.notes, "Works on legacy save")
            self.assertEqual(res.mod.categories, ["gameplay"])
            self.assertTrue(res.cache_cleared)
            self.assertFalse((game_dir / "localthumbcache.package").exists())
            self.assertFalse(deployed_v2.exists())
            deployed_v1 = mods_dir / "cool-mod" / "cool-mod-v1.package"
            self.assertTrue(deployed_v1.exists())
            self.assertEqual(deployed_v1.read_bytes(), b"payload-version-1.0.0")

            # Rollback itself is reversible: v2.0.0 is now in rollback history!
            self.assertIsNotNone(res.saved_replaced_snapshot)
            after_snaps = list_rollback_snapshots(paths, slug="cool-mod")
            self.assertEqual(len(after_snaps), 1)
            self.assertEqual(after_snaps[0].version, "2.0.0")
            self.assertEqual(after_snaps[0].replaced_by_version, "1.0.0")

            # Undo rollback -> back to v2.0.0!
            res_fwd = rollback_mod(
                "cool-mod",
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                game_data_dir=game_dir,
            )
            self.assertEqual(res_fwd.mod.version, "2.0.0")
            self.assertTrue(deployed_v2.exists())

            # Auto-pruning caps history at DEFAULT_MAX_ROLLBACKS_PER_MOD (3)
            for idx in range(3, 8):
                pkg_n = root / f"cool-mod-v{idx}.package"
                pkg_n.write_bytes(f"payload-version-{idx}.0.0".encode())
                mgr.add(pkg_n, slug="cool-mod", version=f"{idx}.0.0", replace=True)
            capped = list_rollback_snapshots(paths, slug="cool-mod")
            self.assertEqual(len(capped), DEFAULT_MAX_ROLLBACKS_PER_MOD)

            # Delete a single snapshot & prune remaining
            deleted = delete_rollback_snapshot(paths, "cool-mod", capped[-1].snapshot_id)
            self.assertEqual(deleted.snapshot_id, capped[-1].snapshot_id)
            self.assertEqual(len(list_rollback_snapshots(paths, slug="cool-mod")), DEFAULT_MAX_ROLLBACKS_PER_MOD - 1)

            removed, freed = prune_rollback_snapshots(paths, slug="cool-mod", keep=0)
            self.assertEqual(removed, DEFAULT_MAX_ROLLBACKS_PER_MOD - 1)
            self.assertGreater(freed, 0)
            self.assertEqual(list_rollback_snapshots(paths), [])

            with self.assertRaises(RollbackError):
                rollback_mod("cool-mod", paths=paths, config=config, db=db, mods_dir=mods_dir)

    def test_cli_rollback_list_apply_delete_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            p1 = root / "ui-cheats-1.package"
            p1.write_bytes(b"ui-v1")
            mgr.add(p1, slug="ui-cheats", version="1.40")
            p2 = root / "ui-cheats-2.package"
            p2.write_bytes(b"ui-v2")
            mgr.add(p2, slug="ui-cheats", version="1.41", replace=True)

            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }

            def _run(argv: list[str]) -> tuple[int, str]:
                buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, env, clear=False),
                    contextlib.redirect_stdout(buf),
                ):
                    rc = cli_main(["--mods-dir", str(mods_dir), *argv])
                return rc, buf.getvalue()

            rc, list_out = _run(["rollback", "list", "--json"])
            self.assertEqual(rc, 0)
            snaps = json.loads(list_out)["snapshots"]
            self.assertEqual(len(snaps), 1)
            self.assertEqual(snaps[0]["version"], "1.40")

            rc, apply_out = _run(["rollback", "apply", "ui-cheats", "--json"])
            self.assertEqual(rc, 0)
            applied = json.loads(apply_out)
            self.assertEqual(applied["mod"]["version"], "1.40")
            self.assertEqual(applied["previous_version"], "1.41")

            rc, clear_out = _run(["rollback", "clear", "ui-cheats", "--json"])
            self.assertEqual(rc, 0)
            cleared = json.loads(clear_out)
            self.assertEqual(cleared["removed_count"], 1)

    def test_tui_inspector_displays_and_applies_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            p1 = root / "mccc-1.package"
            p1.write_bytes(b"mccc-v1")
            mgr.add(p1, slug="mccc", version="2026.1")
            p2 = root / "mccc-2.package"
            p2.write_bytes(b"mccc-v2")
            mgr.add(p2, slug="mccc", version="2026.2", replace=True)

            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            tui = LlamaPkgTUI(ctrl)
            tui.tab = 0
            tui.inspecting_slug = "mccc"
            rows, details = tui._build_rows_for_current_tab()
            self.assertTrue(any("Rollback History" in r[0] for r in rows))
            self.assertTrue(any("v2026.1" in r[0] for r in rows))
            self.assertTrue(any("[R] roll back" in d for d in details))

            tui._handle_action(None, ord("R"))
            self.assertIn("Rolled back 'mccc'", tui.status_message)
            self.assertEqual(ctrl.db.get_mod("mccc").version, "2026.1")  # type: ignore[union-attr]

    def test_qt6_rollback_dialog_and_mod_info_button(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from llamapkg.ui.qt_app import ModInfoDialog, QtWidgets, RollbackDialog
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"Qt6 not available: {exc}")

        _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            p1 = root / "wicked-1.package"
            p1.write_bytes(b"ver1")
            mgr.add(p1, slug="sample-mod", version="1.0")
            p2 = root / "wicked-2.package"
            p2.write_bytes(b"ver2")
            mgr.add(p2, slug="sample-mod", version="2.0", replace=True)

            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            info_dlg = ModInfoDialog(ctrl, "sample-mod")
            try:
                rb_btns = [
                    b for b in info_dlg.findChildren(QtWidgets.QPushButton)
                    if "Roll Back (1.0)" in b.text()
                ]
                self.assertEqual(len(rb_btns), 1)
            finally:
                info_dlg.close()

            rb_dlg = RollbackDialog(ctrl, slug="sample-mod")
            try:
                self.assertEqual(rb_dlg.table.rowCount(), 1)
                self.assertEqual(rb_dlg.table.item(0, 1).text(), "1.0")
                rb_dlg._on_rollback_selected()
                self.assertTrue(rb_dlg.did_rollback)
                self.assertEqual(ctrl.db.get_mod("sample-mod").version, "1.0")  # type: ignore[union-attr]
                # Replaced v2.0 is now listed in the table!
                self.assertEqual(rb_dlg.table.rowCount(), 1)
                self.assertEqual(rb_dlg.table.item(0, 1).text(), "2.0")
            finally:
                rb_dlg.close()


if __name__ == "__main__":
    unittest.main()
