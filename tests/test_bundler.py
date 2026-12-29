# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Reversible .package Merger (CC Bundler): DBPF 2.1 binary round-trip, CLI, TUI, and Qt6."""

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
import zlib

from llamapkg.bundler import (
    BundleError,
    create_cc_bundle,
    list_cc_bundles,
    merge_dbpf_packages,
    read_dbpf_raw_entries,
)
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import read_dbpf_index
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.health import scan_mod_health
from llamapkg.installer import ModManager
from llamapkg.priority import set_mod_priority
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


def _build_dbpf21(
    items: list[tuple[int, int, int, bytes, bool]],
) -> bytes:
    """Build a valid Sims 4 DBPF 2.1 .package from `(type_id, group_id, inst_id, raw_data, compress_zlib)`."""
    payloads = bytearray()
    meta: list[tuple[int, int, int, int, int, int, int]] = []
    offset = 96
    for type_id, group_id, inst_id, raw_data, use_zlib in items:
        disk_bytes = zlib.compress(raw_data) if use_zlib else raw_data
        comp_type = 0x5A42 if use_zlib else 0x0000
        meta.append((type_id, group_id, inst_id, offset, len(disk_bytes), len(raw_data), comp_type))
        payloads.extend(disk_bytes)
        offset += len(disk_bytes)

    index_offset = 96 + len(payloads)
    idx_buf = bytearray(struct.pack("<I", 0))  # flags = 0
    for type_id, group_id, inst_id, off, disk_sz, mem_sz, comp_type in meta:
        i_hi = (inst_id >> 32) & 0xFFFFFFFF
        i_lo = inst_id & 0xFFFFFFFF
        idx_buf.extend(
            struct.pack(
                "<IIIIIIIHH",
                type_id,
                group_id,
                i_hi,
                i_lo,
                off,
                disk_sz | 0x80000000,
                mem_sz,
                comp_type,
                1,
            )
        )

    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, 2, 1)
    struct.pack_into("<I", hdr, 36, len(meta))
    struct.pack_into("<I", hdr, 44, len(idx_buf))
    struct.pack_into("<I", hdr, 60, 3)
    struct.pack_into("<Q", hdr, 64, index_offset)
    return bytes(hdr) + bytes(payloads) + bytes(idx_buf)


class TestReversibleCCBundler(unittest.TestCase):
    def test_lossless_dbpf21_binary_merge_preserves_uncompressed_and_zlib_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "hair_a.package"
            p2 = root / "hair_b.package"
            out_pkg = root / "merged.package"

            shared_inst = 0x1111222233334444
            p1.write_bytes(
                _build_dbpf21(
                    [
                        (0x034AEECB, 0, 0x0000000000000001, b"RAW_CASP_ONE", False),
                        (0x220557DA, 0, shared_inst, b"OLD_STBL_VALUE", True),
                    ]
                )
            )
            p2.write_bytes(
                _build_dbpf21(
                    [
                        (0x034AEECB, 0, 0x0000000000000002, b"ZLIB_CASP_TWO_PAYLOAD" * 5, True),
                        (0x220557DA, 0, shared_inst, b"WINNING_STBL_VALUE", True),
                    ]
                )
            )

            stats = merge_dbpf_packages([p1, p2], out_pkg)
            self.assertEqual(stats.source_package_count, 2)
            self.assertEqual(stats.total_input_resources, 4)
            self.assertEqual(stats.written_resources, 3)
            self.assertEqual(stats.overridden_resources, 1)

            # Standard index parser & raw entry reader both validate cleanly!
            idx = read_dbpf_index(out_pkg)
            self.assertEqual((idx.major_version, idx.minor_version), (2, 1))
            self.assertEqual(idx.entry_count, 3)

            raw_entries = read_dbpf_raw_entries(out_pkg)
            by_inst = {((e.inst_hi << 32) | e.inst_lo): e for e in raw_entries}
            with out_pkg.open("rb") as fh:
                e1 = by_inst[0x0000000000000001]
                fh.seek(e1.chunk_offset)
                self.assertEqual(fh.read(e1.disk_size), b"RAW_CASP_ONE")
                self.assertEqual(e1.comp_type, 0x0000)

                e2 = by_inst[0x0000000000000002]
                fh.seek(e2.chunk_offset)
                self.assertEqual(zlib.decompress(fh.read(e2.disk_size)), b"ZLIB_CASP_TWO_PAYLOAD" * 5)
                self.assertEqual(e2.comp_type, 0x5A42)

                es = by_inst[shared_inst]
                fh.seek(es.chunk_offset)
                self.assertEqual(zlib.decompress(fh.read(es.disk_size)), b"WINNING_STBL_VALUE")

    def test_reversible_bundle_lifecycle_script_guard_priority_order_cli_and_tui(self) -> None:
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

            # Install 3 pure-.package CC mods (one initially disabled) + 1 script mod
            shared_inst = 0x5555666677778888
            cc1 = root / "cc_chair.package"
            cc1.write_bytes(
                _build_dbpf21(
                    [
                        (0x319E4F1D, 0, 101, b"CHAIR_DATA", False),
                        (0x220557DA, 0, shared_inst, b"CHAIR_WINS_AT_P700", False),
                    ]
                )
            )
            cc2 = root / "cc_sofa.package"
            cc2.write_bytes(
                _build_dbpf21(
                    [
                        (0x319E4F1D, 0, 102, b"SOFA_DATA", True),
                        (0x220557DA, 0, shared_inst, b"SOFA_LOSES_AT_P500", False),
                    ]
                )
            )
            cc3 = root / "cc_lamp.package"
            cc3.write_bytes(_build_dbpf21([(0x319E4F1D, 0, 103, b"LAMP_DATA", False)]))

            script_zip = root / "gameplay_script.zip"
            with zipfile.ZipFile(script_zip, "w") as zf:
                zf.writestr("my_script.ts4script", b"PK\x05\x06" + b"\x00" * 18)
                zf.writestr("my_script.package", _build_dbpf21([(0x319E4F1D, 0, 104, b"S", False)]))

            mgr.add(cc1, slug="cc-chair", category="build-buy")
            mgr.add(cc2, slug="cc-sofa", category="build-buy")
            mgr.add(cc3, slug="cc-lamp", category="build-buy", enabled=False)
            mgr.add(script_zip, slug="gameplay-script", category="gameplay")

            # Boost cc-chair priority above cc-sofa -> bundle merge must respect priority order!
            set_mod_priority("cc-chair", 700, db=db, mods_dir=mods_dir)

            # Guardrail: script mods cannot be bundled!
            with self.assertRaises(BundleError) as ctx:
                create_cc_bundle(
                    "Bad Bundle",
                    ["cc-chair", "gameplay-script"],
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                )
            self.assertIn("gameplay-script", str(ctx.exception))

            # CLI `llamapkg bundle create` with --all-category build-buy
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out):
                rc = cli_main(
                    [
                        "--mods-dir",
                        str(mods_dir),
                        "--json",
                        "bundle",
                        "create",
                        "Living Room CC",
                        "--all-category",
                        "build-buy",
                    ]
                )
            self.assertEqual(rc, 0)
            created = json.loads(out.getvalue())
            bm = created["manifest"]
            self.assertEqual(bm["bundle_slug"], "living-room-cc")
            self.assertEqual(set(bm["member_slugs"]), {"cc-chair", "cc-sofa", "cc-lamp"})
            self.assertEqual(bm["resource_count"], 4)
            self.assertEqual(bm["overridden_resource_count"], 1)

            # Individual member mods are now disabled in Mods/, while the merged bundle is enabled!
            self.assertFalse(db.get_mod("cc-chair").enabled)
            self.assertFalse(db.get_mod("cc-sofa").enabled)
            self.assertFalse(db.get_mod("cc-lamp").enabled)
            self.assertTrue(db.get_mod("living-room-cc").enabled)
            merged_live = mods_dir / "living-room-cc" / "living-room-cc.package"
            self.assertTrue(merged_live.is_file())

            # Merged .package passes deep health scanner cleanly & kept cc-chair's P700 override!
            health = scan_mod_health(mods_dir, db=db, paths=paths)
            pkg_errors = [i for i in health.issues if i.owner_slug == "living-room-cc"]
            self.assertEqual(pkg_errors, [])
            raw_merged = read_dbpf_raw_entries(merged_live)
            win_entry = next(e for e in raw_merged if ((e.inst_hi << 32) | e.inst_lo) == shared_inst)
            with merged_live.open("rb") as fh:
                fh.seek(win_entry.chunk_offset)
                self.assertEqual(fh.read(win_entry.disk_size), b"CHAIR_WINS_AT_P700")

            # TUI `B` overlay lists & rebuilds the bundle cleanly
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 0
            tui._handle_action(None, ord("B"))
            self.assertTrue(tui.showing_bundles)
            rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("living-room-cc" in r[0] for r in rows))
            tui._handle_action(None, ord("R"))
            self.assertIn("Rebuilt CC bundle", tui.status_message)

            # CLI `llamapkg bundle unmerge` restores exact pre-bundle enabled states!
            out_unm = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out_unm):
                rc = cli_main(["--mods-dir", str(mods_dir), "--json", "bundle", "unmerge", "living-room-cc"])
            self.assertEqual(rc, 0)
            unm = json.loads(out_unm.getvalue())
            self.assertEqual(set(unm["restored_enabled_members"]), {"cc-chair", "cc-sofa"})
            self.assertEqual(unm["kept_disabled_members"], ["cc-lamp"])

            self.assertIsNone(db.get_mod("living-room-cc"))
            self.assertFalse(merged_live.exists())
            self.assertTrue(db.get_mod("cc-chair").enabled)
            self.assertTrue(db.get_mod("cc-sofa").enabled)
            self.assertFalse(db.get_mod("cc-lamp").enabled)
            self.assertEqual(list_cc_bundles(paths), [])

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_cc_bundler_dialog_create_rebuild_and_unmerge(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import CCBundlerDialog, LlamaPkgQtWindow, QtCore, QtWidgets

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
            p1 = root / "hat1.package"
            p1.write_bytes(_build_dbpf21([(0x034AEECB, 0, 1, b"HAT1", False)]))
            p2 = root / "hat2.package"
            p2.write_bytes(_build_dbpf21([(0x034AEECB, 0, 2, b"HAT2", False)]))
            ctrl.add_mod(p1, slug="hat-1", category="cas")
            ctrl.add_mod(p2, slug="hat-2", category="cas")

            win = LlamaPkgQtWindow(ctrl)
            dlg = CCBundlerDialog(ctrl, win)
            try:
                self.assertEqual(dlg.eligible_table.rowCount(), 2)
                dlg.bundle_name_input.setText("CAS Hats")
                dlg._set_all_checked(True)
                dlg.create_bundle()
                self.assertEqual(dlg.bundles_table.rowCount(), 1)
                self.assertEqual(dlg.eligible_table.rowCount(), 0)
                dlg.rebuild_selected()
                dlg.unmerge_selected()
                self.assertEqual(dlg.bundles_table.rowCount(), 0)
                self.assertEqual(dlg.eligible_table.rowCount(), 2)
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
