# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Tray CC Inspector & Exporter (Sims 4 Tray Importer style)."""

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

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.trash import list_trash_items
from llamapkg.tray import scan_tray_folder
from llamapkg.tray_cc import export_tray_with_cc, inspect_tray_cc, trash_matched_tray_cc
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


def _encode_varint(val: int) -> bytes:
    out = bytearray()
    v = val & 0xFFFFFFFFFFFFFFFF
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_field_varint(field_num: int, val: int) -> bytes:
    return _encode_varint((field_num << 3) | 0) + _encode_varint(val)


def _pb_field_bytes(field_num: int, payload: bytes) -> bytes:
    return _encode_varint((field_num << 3) | 2) + _encode_varint(len(payload)) + payload


def _make_trayitem(name: str, kind_code: int = 1, creator: str = "SimBuilder") -> bytes:
    pb = (
        _pb_field_varint(2, kind_code)
        + _pb_field_bytes(4, name.encode("utf-8"))
        + _pb_field_bytes(6, creator.encode("utf-8"))
    )
    return struct.pack("<II", kind_code, len(pb)) + pb


def _make_dbpf21(resources: list[tuple[int, int, int]]) -> bytes:
    payload = b"\x00" * 16
    entries = bytearray(struct.pack("<I", 0))
    for type_id, group_id, inst_id in resources:
        entries.extend(
            struct.pack(
                "<IIIIIIIHH",
                type_id,
                group_id,
                (inst_id >> 32) & 0xFFFFFFFF,
                inst_id & 0xFFFFFFFF,
                96,
                len(payload) | 0x80000000,
                len(payload),
                0,
                1,
            )
        )
    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, 2, 1)
    struct.pack_into("<I", hdr, 36, len(resources))
    struct.pack_into("<I", hdr, 44, len(entries))
    struct.pack_into("<I", hdr, 60, 3)
    struct.pack_into("<Q", hdr, 64, 96 + len(payload))
    return bytes(hdr) + payload + bytes(entries)


class TestTrayCCInspectorAndExporter(unittest.TestCase):
    def test_household_and_blueprint_cc_matching_export_zip_cli_trash_and_tui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            game_dir = root / "The Sims 4"
            mods_dir = game_dir / "Mods"
            tray_dir = game_dir / "Tray"
            mods_dir.mkdir(parents=True)
            tray_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, tray_dir=tray_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # Create 3 CC packages:
            # 1) Managed hair CASP (used by household)
            hair_inst = 0xA1B2C3D4E5F60001
            p_hair = root / "dream_hair.package"
            p_hair.write_bytes(_make_dbpf21([(0x034AEECB, 0, hair_inst)]))
            mgr.add(p_hair, slug="dream-hair", category="cas")

            # 2) Unmanaged loose skin tone TONE (used by household via ResourceKey message)
            skin_inst = 0xB2C3D4E5F6070002
            p_skin = mods_dir / "loose_skin.package"
            p_skin.write_bytes(_make_dbpf21([(0x0354796A, 0x80000000, skin_inst)]))

            # 3) Unrelated CC sofa (NOT used by household — must NOT match!)
            sofa_inst = 0xC3D4E5F607080003
            p_sofa = root / "unused_sofa.package"
            p_sofa.write_bytes(_make_dbpf21([(0x319E4F1D, 0, sofa_inst)]))
            mgr.add(p_sofa, slug="unused-sofa", category="build-buy")

            # Build a realistic Household Tray item referencing hair_inst (packed varints in OutfitData)
            # and skin_inst (ResourceKey submessage), plus small enum values (1, 2, 3).
            packed_parts = _encode_varint(hair_inst) + _encode_varint(0x0000000000000002)
            outfit_msg = _pb_field_bytes(1, packed_parts) + _pb_field_varint(2, 1)
            rk_msg = (
                _pb_field_varint(1, 0x0354796A)
                + _pb_field_varint(2, 0x80000000)
                + _pb_field_varint(3, skin_inst)
            )
            hh_pb = _pb_field_bytes(10, outfit_msg) + _pb_field_bytes(11, rk_msg)
            hh_blob = struct.pack("<II", 1, len(hh_pb)) + hh_pb

            (tray_dir / "0x00000001!0x0011223344556677.trayitem").write_bytes(
                _make_trayitem("Bella Styled", kind_code=1, creator="SimCreator")
            )
            (tray_dir / "0x00000000!0x0011223344556677.householdbinary").write_bytes(hh_blob)

            # Also build a Lot `.blueprint` (zlib-compressed + raw TGI triplet) referencing sofa_inst!
            bp_raw = (
                b"BLUE"
                + struct.pack("<IIQ", 0x319E4F1D, 0, sofa_inst)
                + b"\x00\x00\x00\x00"
            )
            bp_blob = struct.pack("<II", 2, len(bp_raw)) + zlib.compress(bp_raw)
            (tray_dir / "0x00000002!0x008899AABBCCDDEE.trayitem").write_bytes(
                _make_trayitem("Cozy Cottage", kind_code=2, creator="Builder")
            )
            (tray_dir / "0x00000000!0x008899AABBCCDDEE.blueprint").write_bytes(bp_blob)

            scan_rep = scan_tray_folder(paths=paths, tray_dir=tray_dir)
            self.assertEqual(len(scan_rep.discovered), 2)

            # 1. Inspect Household CC -> matches dream-hair & loose_skin, NOT unused-sofa!
            hh_rep = inspect_tray_cc(
                "bella-styled", paths=paths, db=db, tray_dir=tray_dir, mods_dir=mods_dir
            )
            self.assertEqual(hh_rep.kind, "Household")
            matched_rels = {c.rel_path for c in hh_rep.matched_cc}
            self.assertEqual(matched_rels, {"dream-hair/dream_hair.package", "loose_skin.package"})

            # 2. Inspect Lot CC (zlib blueprint) -> matches unused-sofa!
            lot_rep = inspect_tray_cc(
                "cozy-cottage", paths=paths, db=db, tray_dir=tray_dir, mods_dir=mods_dir
            )
            self.assertEqual(lot_rep.kind, "Lot")
            self.assertEqual([c.owner_slug for c in lot_rep.matched_cc], ["unused-sofa"])

            # 3. CLI `llamapkg tray cc` and `llamapkg tray export`
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out_cc = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out_cc):
                rc = cli_main(["--mods-dir", str(mods_dir), "--json", "tray", "cc", "bella-styled"])
            self.assertEqual(rc, 0)
            cc_json = json.loads(out_cc.getvalue())
            self.assertEqual(cc_json["matched_cc_count"], 2)

            exp_zip = root / "bella-share.zip"
            out_exp = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out_exp):
                rc = cli_main(
                    [
                        "--mods-dir",
                        str(mods_dir),
                        "--json",
                        "tray",
                        "export",
                        "bella-styled",
                        str(exp_zip),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(exp_zip.is_file())
            with zipfile.ZipFile(exp_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("Tray/0x00000001!0x0011223344556677.trayitem", names)
                self.assertIn("Tray/0x00000000!0x0011223344556677.householdbinary", names)
                self.assertIn("Mods/dream-hair/dream_hair.package", names)
                self.assertIn("Mods/loose_skin.package", names)
                self.assertNotIn("Mods/unused-sofa/unused_sofa.package", names)
                self.assertIn("README-LlamaPkg.txt", names)

            # 4. TUI Tab 2 `c` opens Tray CC Inspector overlay
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 1
            tui.selected = 0  # bella-styled (sorted alphabetically before cozy-cottage)
            tui._handle_action(None, ord("c"))
            self.assertEqual(tui.inspecting_tray_cc_slug, "bella-styled")
            rows, _ = tui._build_rows_for_current_tab()
            joined = "\n".join(r[0] for r in rows)
            self.assertIn("dream-hair", joined)
            self.assertIn("loose_skin.package", joined)

            # 5. Broken CC hunting workflow: trash matched CC safely into recoverable Trash
            m_tr, f_tr = trash_matched_tray_cc(
                hh_rep.matched_cc,
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
            )
            self.assertEqual(m_tr, ["dream-hair"])
            self.assertEqual(f_tr, ["loose_skin.package"])
            self.assertIsNone(db.get_mod("dream-hair"))
            self.assertFalse(p_skin.exists())
            self.assertGreaterEqual(len(list_trash_items(paths)), 2)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_tray_cc_inspector_dialog_populates_exports_and_trashes(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import LlamaPkgQtWindow, QtWidgets, TrayCCInspectorDialog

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
            tray_dir = game_dir / "Tray"
            mods_dir.mkdir(parents=True)
            tray_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir, tray_dir=tray_dir),
                explicit_mods_dir=mods_dir,
            )
            casp_inst = 0xDEADBEEF12345678
            p_cc = root / "eyeliner.package"
            p_cc.write_bytes(_make_dbpf21([(0x034AEECB, 0, casp_inst)]))
            ctrl.add_mod(p_cc, slug="eyeliner-cc", category="cas")

            hh_pb = _pb_field_bytes(1, _encode_varint(casp_inst))
            (tray_dir / "0x00000001!0xAA00BB11CC22DD33.trayitem").write_bytes(
                _make_trayitem("Test Sim", kind_code=1)
            )
            (tray_dir / "0x00000000!0xAA00BB11CC22DD33.householdbinary").write_bytes(
                struct.pack("<II", 1, len(hh_pb)) + hh_pb
            )
            ctrl.scan_tray()

            win = LlamaPkgQtWindow(ctrl)
            dlg = TrayCCInspectorDialog(ctrl, "test-sim", win, auto_scan=False)
            try:
                dlg.populate_report(ctrl.inspect_tray_cc("test-sim"))
                self.assertEqual(dlg.table.rowCount(), 1)
                out_zip = root / "qt-export.zip"
                res = dlg.export_to_path(out_zip)
                self.assertTrue(out_zip.is_file())
                self.assertEqual(len(res.cc_files_exported), 1)
                dlg.trash_selected_cc()
                self.assertEqual(dlg.table.rowCount(), 0)
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
