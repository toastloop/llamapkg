# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Sims 4 Load-Order / Override Priority Rules & Resource.cfg Conflict Resolution."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import scan_package_conflicts
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import ModManager
from llamapkg.priority import (
    MANAGED_BLOCK_BEGIN,
    MANAGED_BLOCK_END,
    effective_package_priority,
    is_resource_cfg_priority_synced,
    parse_resource_cfg_priorities,
    reset_mod_priority,
    resolve_conflict_priority,
    set_mod_priority,
)
from llamapkg.profiles import build_lockfile, read_lockfile, write_lockfile
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


def _make_dbpf21_with_resources(resources: list[tuple[int, int, int]]) -> bytes:
    """Build a valid minimal DBPF 2.1 .package containing the given (Type, Group, Instance) keys."""
    # Uncompressed index with flags = 0 (each entry: 32 bytes: T, G, I_hi, I_lo, off, fsize, msize, comp)
    data_offset = 96
    payload = b"\x00" * 16
    index_offset = data_offset + len(payload)
    entries = bytearray()
    entries.extend(struct.pack("<I", 0))  # flags = 0
    for type_id, group_id, inst_id in resources:
        i_hi = (inst_id >> 32) & 0xFFFFFFFF
        i_lo = inst_id & 0xFFFFFFFF
        entries.extend(
            struct.pack(
                "<IIIIIIII",
                type_id,
                group_id,
                i_hi,
                i_lo,
                data_offset,
                len(payload),
                len(payload),
                0,
            )
        )
    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, 2, 1)  # DBPF 2.1
    struct.pack_into("<I", hdr, 36, len(resources))  # index_count
    struct.pack_into("<I", hdr, 44, len(entries))  # index_size
    struct.pack_into("<Q", hdr, 64, index_offset)  # index_offset
    return bytes(hdr) + payload + bytes(entries)


class TestLoadOrderAndPriorityRules(unittest.TestCase):
    def test_resource_cfg_parser_and_effective_priority(self) -> None:
        sample = """
        Priority 500
        PackedFile *.package
        PackedFile */*.package

        Priority 1000
        PackedFile Overrides/*.package
        PackedFile custom-mod/patch.package
        """
        rules = parse_resource_cfg_priorities(sample)
        self.assertEqual(effective_package_priority("normal/test.package", rules), 500)
        self.assertEqual(effective_package_priority("Overrides/hair.package", rules), 1000)
        self.assertEqual(effective_package_priority("custom-mod/patch.package", rules), 1000)

    def test_v6_database_migrates_cleanly_to_v7_with_default_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "llamapkg.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                INSERT INTO schema_migrations VALUES (6, '2026-01-01T00:00:00+00:00');
                CREATE TABLE mods (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    source_provider TEXT NOT NULL DEFAULT 'local',
                    source_id TEXT,
                    source_file_id TEXT,
                    source_url TEXT,
                    source_meta TEXT,
                    category TEXT,
                    categories TEXT,
                    staging_path TEXT NOT NULL,
                    deploy_mode TEXT NOT NULL DEFAULT 'symlink',
                    archive_sha256 TEXT,
                    installed_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    notes TEXT,
                    requires TEXT,
                    game_version TEXT
                );
                CREATE TABLE mod_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mod_id INTEGER NOT NULL REFERENCES mods(id) ON DELETE CASCADE,
                    rel_stage_path TEXT NOT NULL,
                    rel_mods_path TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL
                );
                INSERT INTO mods (slug, name, version, enabled, source_provider, staging_path, deploy_mode, installed_at, updated_at)
                VALUES ('legacy-mod', 'Legacy Mod', '1.0', 1, 'local', 'legacy-mod', 'symlink', '2026-01-01', '2026-01-01');
                """
            )
            conn.commit()
            conn.close()

            db = Database(db_path)
            mod = db.get_mod("legacy-mod")
            assert mod is not None
            self.assertEqual(mod.load_priority, 500)

    def test_end_to_end_conflict_resolution_resource_cfg_doctor_cli_lockfile_and_tui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            custom_rc = STANDARD_RESOURCE_CFG + "\n# User custom note\n"
            (mods_dir / "Resource.cfg").write_text(custom_rc, encoding="utf-8")

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            shared_tgi = (0xE882D22F, 0x00000000, 0x1122334455667788)  # Interaction Tuning
            pkg_a = root / "mod_a.package"
            pkg_a.write_bytes(_make_dbpf21_with_resources([shared_tgi]))
            pkg_b = root / "mod_b.package"
            pkg_b.write_bytes(_make_dbpf21_with_resources([shared_tgi]))

            mgr.add(pkg_a, slug="mod-a", display_name="Mod A")
            mgr.add(pkg_b, slug="mod-b", display_name="Mod B")

            # 1. Initially unresolved equal-priority conflict (P500 vs P500)
            rep_before = scan_package_conflicts(mods_dir=mods_dir, db=db)
            self.assertEqual(len(rep_before.conflicts), 1)
            self.assertFalse(rep_before.conflicts[0].resolved_by_priority)
            self.assertEqual(rep_before.unresolved_count, 1)
            self.assertEqual(rep_before.resolved_count, 0)

            # 2. Resolve via CLI `llamapkg priority resolve mod-a mod-b`
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out):
                rc = cli_main(["--mods-dir", str(mods_dir), "--json", "priority", "resolve", "mod-a", "mod-b"])
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["winner_slug"], "mod-a")
            self.assertEqual(payload["winner_priority"], 600)
            self.assertEqual(payload["loser_priority"], 500)

            # Resource.cfg preserves user content AND appends managed Priority 600 block
            rc_text = (mods_dir / "Resource.cfg").read_text(encoding="utf-8")
            self.assertIn("# User custom note", rc_text)
            self.assertIn(MANAGED_BLOCK_BEGIN, rc_text)
            self.assertIn("Priority 600", rc_text)
            self.assertIn("PackedFile mod-a/mod_a.package", rc_text)
            self.assertIn(MANAGED_BLOCK_END, rc_text)
            self.assertTrue(is_resource_cfg_priority_synced(mods_dir, db))

            # 3. Conflict scan now marks pair RESOLVED with mod-a winning!
            rep_after = scan_package_conflicts(mods_dir=mods_dir, db=db)
            self.assertEqual(rep_after.resolved_count, 1)
            self.assertEqual(rep_after.unresolved_count, 0)
            pair = rep_after.conflicts[0]
            self.assertTrue(pair.resolved_by_priority)
            self.assertEqual(pair.winning_owner, "mod-a")
            self.assertEqual(pair.priority_a, 600)
            self.assertEqual(pair.priority_b, 500)

            # 4. Disabling mod-a removes its managed block cleanly; re-enabling restores it!
            mgr.disable("mod-a")
            self.assertNotIn(MANAGED_BLOCK_BEGIN, (mods_dir / "Resource.cfg").read_text(encoding="utf-8"))
            mgr.enable("mod-a")
            self.assertIn("Priority 600", (mods_dir / "Resource.cfg").read_text(encoding="utf-8"))

            # 5. Manual drift in Resource.cfg is detected by Doctor and auto-fixed by --fix-resource-cfg
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            doc_drift = run_doctor(mods_dir=mods_dir, db=db, paths=paths)
            self.assertIn("RESOURCE_CFG_PRIORITY_DRIFT", {f.code for f in doc_drift.findings})
            doc_fixed = run_doctor(mods_dir=mods_dir, db=db, paths=paths, fix_resource_cfg=True)
            self.assertIn("RESOURCE_CFG_PRIORITY_SYNCED", {f.code for f in doc_fixed.findings})
            self.assertTrue(is_resource_cfg_priority_synced(mods_dir, db))

            # 6. Lockfile preserves load_priority
            lf_path = root / "lock.json"
            write_lockfile(build_lockfile(paths=paths, db=db), lf_path)
            loaded = read_lockfile(lf_path)
            by_slug = {m.slug: m for m in loaded.mods}
            self.assertEqual(by_slug["mod-a"].load_priority, 600)
            self.assertEqual(by_slug["mod-b"].load_priority, 500)

            # 7. TUI Conflicts tab (`b` makes Mod B win, `P` opens Priorities overlay, `0` resets)
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 3
            tui._build_rows_for_current_tab()
            tui._handle_action(None, ord("b"))
            self.assertEqual(db.get_mod("mod-b").load_priority, 700)
            tui._handle_action(None, ord("P"))
            self.assertTrue(tui.showing_priorities)
            tui.selected = 0  # mod-b (highest priority P700)
            tui._handle_action(None, ord("+"))
            self.assertEqual(db.get_mod("mod-b").load_priority, 800)
            tui._handle_action(None, ord("0"))
            self.assertEqual(db.get_mod("mod-b").load_priority, 500)

            # Reset mod-a back to default removes managed block cleanly
            reset_mod_priority("mod-a", db=db, mods_dir=mods_dir)
            self.assertNotIn(MANAGED_BLOCK_BEGIN, (mods_dir / "Resource.cfg").read_text(encoding="utf-8"))

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_priority_rules_dialog_resolves_and_adjusts(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import LlamaPkgQtWindow, PriorityRulesDialog, QtWidgets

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

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            tgi = (0xE882D22F, 0x00000000, 0xAABBCCDDEEFF0011)
            pa = root / "a.package"
            pa.write_bytes(_make_dbpf21_with_resources([tgi]))
            pb = root / "b.package"
            pb.write_bytes(_make_dbpf21_with_resources([tgi]))
            ctrl.add_mod(pa, slug="alpha")
            ctrl.add_mod(pb, slug="beta")

            win = LlamaPkgQtWindow(ctrl)
            dlg = PriorityRulesDialog(ctrl, win, auto_scan=False)
            try:
                dlg.populate_conflicts(ctrl.scan_conflicts())
                self.assertEqual(dlg.conflicts_table.rowCount(), 1)
                dlg.resolve_selected("a")
                self.assertEqual(ctrl.db.get_mod("alpha").load_priority, 600)
                dlg.priority_table.selectRow(0)  # alpha (P600)
                dlg.adjust_selected_priority(100)
                self.assertEqual(ctrl.db.get_mod("alpha").load_priority, 700)
                dlg.reset_selected_priority()
                self.assertEqual(ctrl.db.get_mod("alpha").load_priority, 500)
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
