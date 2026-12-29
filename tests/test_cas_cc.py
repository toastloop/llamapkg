# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Missing-Mesh & Required-Pack Warnings for CAS CC."""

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
import zlib

from llamapkg.cas_cc import (
    CASP_RESOURCE_TYPE,
    parse_casp_payload,
    scan_cas_cc_dependencies,
)
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import GEOM_RESOURCE_TYPE
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import ModManager
from llamapkg.packs import save_disabled_packs
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


def _build_casp_payload(
    part_name: str,
    tgi_entries: list[tuple[int, int, int]],  # (type_id, group_id, inst_id)
    *,
    version: int = 0x2B,
) -> bytes:
    """Build a valid Sims 4 CASP (0x034AEECB) payload with UTF-16BE part_name & IGT TGI table."""
    name_bytes = part_name.encode("utf-16-be")
    body = bytearray()
    body.extend(struct.pack("<I", 0))  # preset_count = 0
    body.append(len(name_bytes))  # 7-bit length prefix (< 128)
    body.extend(name_bytes)
    body.extend(b"\x00" * 16)  # sample CASP properties body
    tgi_offset = len(body)  # offset from byte 8
    body.append(len(tgi_entries))
    for type_id, group_id, inst_id in tgi_entries:
        # Standard Sims 4 CASP IGT order: (instance:u64, group:u32, type:u32)
        body.extend(struct.pack("<QII", inst_id, group_id, type_id))
    return struct.pack("<II", version, tgi_offset) + bytes(body)


def _build_dbpf21(entries: list[tuple[int, int, int, bytes, bool]]) -> bytes:
    payloads = bytearray()
    meta: list[tuple[int, int, int, int, int, int, int]] = []
    off = 96
    for type_id, group_id, inst_id, data, use_zlib in entries:
        disk = zlib.compress(data) if use_zlib else data
        comp = 0x5A42 if use_zlib else 0x0000
        meta.append((type_id, group_id, inst_id, off, len(disk), len(data), comp))
        payloads.extend(disk)
        off += len(disk)

    idx_off = 96 + len(payloads)
    idx_buf = bytearray(struct.pack("<I", 0))
    for type_id, group_id, inst_id, chunk_off, disk_sz, mem_sz, comp in meta:
        idx_buf.extend(
            struct.pack(
                "<IIIIIIIHH",
                type_id,
                group_id,
                (inst_id >> 32) & 0xFFFFFFFF,
                inst_id & 0xFFFFFFFF,
                chunk_off,
                disk_sz | 0x80000000,
                mem_sz,
                comp,
                1,
            )
        )
    hdr = bytearray(96)
    hdr[0:4] = b"DBPF"
    struct.pack_into("<II", hdr, 4, 2, 1)
    struct.pack_into("<I", hdr, 36, len(meta))
    struct.pack_into("<I", hdr, 44, len(idx_buf))
    struct.pack_into("<I", hdr, 60, 3)
    struct.pack_into("<Q", hdr, 64, idx_off)
    return bytes(hdr) + bytes(payloads) + bytes(idx_buf)


class TestCasCCMissingMeshAndPacks(unittest.TestCase):
    def test_parse_casp_payload_extracts_name_geoms_and_ea_pack(self) -> None:
        custom_geom = 0x9988776655443322
        ea_seasons_geom = 0x1122334455667788
        raw = _build_casp_payload(
            "yfHair_LongWaves",
            [
                (GEOM_RESOURCE_TYPE, 0x80000000, custom_geom),
                (GEOM_RESOURCE_TYPE, 0x001A0000, ea_seasons_geom),  # 0x1A = EP05 Seasons
            ],
        )
        parsed = parse_casp_payload(raw, casp_group=0x80000000, casp_instance=0x1234)
        assert parsed is not None
        self.assertEqual(parsed.part_name, "yfHair_LongWaves")
        self.assertEqual(len(parsed.referenced_geoms), 2)
        self.assertEqual(parsed.required_packs, ["EP05"])

    def test_detects_missing_mesh_disabled_mesh_disabled_pack_missing_pack_doctor_cli_tui(self) -> None:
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

            # Fake Sims 4 install dir with only EP01 & EP05 installed (EP04 Cats & Dogs NOT installed).
            install_dir = root / "SteamSims4"
            (install_dir / "Game").mkdir(parents=True)
            (install_dir / "EP01").mkdir()
            (install_dir / "EP05").mkdir()

            # Disable EP05 (Seasons) via Pack Disabler.
            save_disabled_packs(paths, ["EP05"])

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # 1. Complete self-contained CAS item (CASP + custom GEOM together) -> 0 issues!
            ok_geom = 0xAAAA000000000001
            p_ok = root / "complete_dress.package"
            p_ok.write_bytes(
                _build_dbpf21(
                    [
                        (
                            CASP_RESOURCE_TYPE,
                            0x80000000,
                            0x1001,
                            _build_casp_payload("yfBody_CompleteDress", [(GEOM_RESOURCE_TYPE, 0x80000000, ok_geom)]),
                            True,
                        ),
                        (GEOM_RESOURCE_TYPE, 0x80000000, ok_geom, b"GEOM_BYTES", False),
                    ]
                )
            )
            mgr.add(p_ok, slug="complete-dress", category="cas")

            # 2. Disabled mesh mod + Enabled recolor referencing that disabled mesh!
            dis_geom = 0xBBBB000000000002
            p_mesh = root / "hair_mesh.package"
            p_mesh.write_bytes(
                _build_dbpf21([(GEOM_RESOURCE_TYPE, 0x80000000, dis_geom, b"MESH_DATA", False)])
            )
            mgr.add(p_mesh, slug="hair-mesh-base", category="cas", enabled=False)

            p_recol = root / "hair_recolor.package"
            p_recol.write_bytes(
                _build_dbpf21(
                    [
                        (
                            CASP_RESOURCE_TYPE,
                            0x80000000,
                            0x1002,
                            _build_casp_payload("yfHair_Recolor", [(GEOM_RESOURCE_TYPE, 0x80000000, dis_geom)]),
                            False,
                        )
                    ]
                )
            )
            mgr.add(p_recol, slug="hair-recolor", category="cas")

            # 3. Orphan recolor whose custom mesh is completely absent from Mods/ & staging!
            orphan_geom = 0xCCCC000000000003
            p_orphan = root / "orphan_shoes.package"
            p_orphan.write_bytes(
                _build_dbpf21(
                    [
                        (
                            CASP_RESOURCE_TYPE,
                            0x80000000,
                            0x1003,
                            _build_casp_payload("yfShoes_Orphan", [(GEOM_RESOURCE_TYPE, 0x80000000, orphan_geom)]),
                            True,
                        )
                    ]
                )
            )
            mgr.add(p_orphan, slug="orphan-shoes", category="cas")

            # 4. Pack-dependent CAS CC referencing EP05 (disabled!) & EP04 (missing/unowned!)
            p_packs = root / "pack_coat.package"
            p_packs.write_bytes(
                _build_dbpf21(
                    [
                        (
                            CASP_RESOURCE_TYPE,
                            0x80000000,
                            0x1004,
                            _build_casp_payload(
                                "yfTop_WinterCoat",
                                [
                                    (GEOM_RESOURCE_TYPE, 0x001A0000, 0x5001),  # EP05 Seasons (disabled)
                                    (GEOM_RESOURCE_TYPE, 0x00190000, 0x5002),  # EP04 Cats & Dogs (not installed)
                                ],
                            ),
                            False,
                        )
                    ]
                )
            )
            mgr.add(p_packs, slug="pack-coat", category="cas")

            rep = scan_cas_cc_dependencies(
                mods_dir, db=db, paths=paths, game_install_dir=install_dir
            )
            self.assertEqual(rep.scanned_casps, 4)
            self.assertEqual(rep.missing_mesh_count, 2)
            self.assertEqual(rep.pack_warning_count, 2)

            by_owner_code = {(i.owner_slug, i.code): i for i in rep.issues}
            self.assertNotIn(("complete-dress", "MISSING_CAS_MESH"), by_owner_code)
            self.assertEqual(
                by_owner_code[("hair-recolor", "MISSING_CAS_MESH")].found_in_disabled_mods,
                ["hair-mesh-base"],
            )
            self.assertEqual(
                by_owner_code[("orphan-shoes", "MISSING_CAS_MESH")].found_in_disabled_mods,
                [],
            )
            self.assertEqual(
                by_owner_code[("pack-coat", "REQUIRED_PACK_DISABLED")].required_packs,
                ["EP05"],
            )
            self.assertEqual(
                by_owner_code[("pack-coat", "REQUIRED_PACK_MISSING")].required_packs,
                ["EP04"],
            )

            # Doctor surfaces MISSING_CAS_MESH & REQUIRED_PACK_DISABLED automatically!
            doc = run_doctor(mods_dir=mods_dir, db=db, paths=paths)
            doc_codes = {f.code for f in doc.findings}
            self.assertIn("MISSING_CAS_MESH", doc_codes)
            self.assertIn("REQUIRED_PACK_DISABLED", doc_codes)

            # CLI `llamapkg cas-check --json`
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
                        "cas-check",
                        "--game-install-dir",
                        str(install_dir),
                    ]
                )
            self.assertEqual(rc, 1)  # exit 1 when missing custom meshes detected
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["missing_mesh_count"], 2)
            self.assertEqual(payload["pack_warning_count"], 2)

            # TUI Tab 3 `c` overlay displays findings & `f` quick-fixes disabled mesh mod!
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 2
            tui._handle_action(None, ord("c"))
            self.assertTrue(tui.showing_cas_check)
            rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("hair-recolor" in r[0] for r in rows))
            # Select hair-recolor issue row & press `f` to auto-enable hair-mesh-base!
            hair_idx = next(
                idx for idx, iss in enumerate(tui.cached_cas_check.issues) if iss.owner_slug == "hair-recolor"
            )
            tui.selected = hair_idx
            tui._handle_action(None, ord("f"))
            self.assertTrue(db.get_mod("hair-mesh-base").enabled)
            self.assertEqual(tui.cached_cas_check.missing_mesh_count, 1)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_cas_cc_check_dialog_populates_and_quick_fixes(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import CasCCCheckDialog, LlamaPkgQtWindow, QtWidgets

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
            save_disabled_packs(paths, ["EP05"])

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            p_pack = root / "seasons_hat.package"
            p_pack.write_bytes(
                _build_dbpf21(
                    [
                        (
                            CASP_RESOURCE_TYPE,
                            0x80000000,
                            0x2001,
                            _build_casp_payload("yfHat_Winter", [(GEOM_RESOURCE_TYPE, 0x001A0000, 0x9999)]),
                            False,
                        )
                    ]
                )
            )
            ctrl.add_mod(p_pack, slug="seasons-hat", category="cas")

            win = LlamaPkgQtWindow(ctrl)
            dlg = CasCCCheckDialog(ctrl, win, auto_scan=False)
            try:
                dlg.populate_report(ctrl.scan_cas_cc())
                self.assertEqual(dlg.table.rowCount(), 1)
                dlg.quick_fix_selected()
                self.assertEqual(ctrl.get_disabled_packs(), [])
                self.assertEqual(dlg.table.rowCount(), 0)
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
