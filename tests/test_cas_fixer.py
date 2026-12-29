# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for the Sims 4 Studio-lite CAS CC Batch Fixer (`llamapkg.cas_fixer`)."""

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

from llamapkg.bundler import DBPF_HEADER_SIZE, DBPF_MAGIC, read_dbpf_raw_entries
from llamapkg.cas_cc import CASP_RESOURCE_TYPE
from llamapkg.cas_fixer import (
    AGE_ADULT,
    AGE_TEEN,
    AGE_YOUNG_ADULT,
    GENDER_FEMALE,
    GENDER_MALE,
    PARM_ALLOW_FOR_CAS_RANDOM,
    PARM_ALLOW_FOR_LIVE_RANDOM,
    PARM_DEPRECATED,
    PARM_RESTRICT_OPPOSITE_GENDER,
    PARM_SHOW_IN_UI,
    apply_cas_batch_fix,
    inspect_cas_packages,
    list_cas_backups,
    parse_casp_fields,
    patch_casp_payload,
    restore_cas_backup,
)
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


def _build_casp_payload(
    *,
    version: int = 0x2B,
    part_name: str = "yfTop_CozySweater",
    parm_flags: int = PARM_ALLOW_FOR_CAS_RANDOM | PARM_ALLOW_FOR_LIVE_RANDOM | PARM_SHOW_IN_UI,
    body_type: int = 6,
    age_gender: int = AGE_YOUNG_ADULT | AGE_ADULT | GENDER_FEMALE,
    species: int = 1,
    swatches: list[int] | None = None,
) -> bytes:
    """Build a spec-compliant synthetic Sims 4 CASP (`0x034AEECB`) binary resource."""
    name_bytes = part_name.encode("utf-16-be")
    body = bytearray()
    # 7-bit length prefix (fine for <= 127 bytes)
    body.append(len(name_bytes))
    body.extend(name_bytes)
    # sortPriority (f32), secondarySortIndex (u16), propertyID (u32), auralMaterialHash (u32)
    body.extend(struct.pack("<fHII", 1.0, 0, 0x11223344, 0x55667788))
    # parmFlags (+ parmFlags2 for v >= 0x27)
    body.append(parm_flags & 0xFF)
    if version >= 0x27:
        body.append(0)
    # excludePartFlags (+ excludePartFlags2 for v >= 0x29)
    body.extend(struct.pack("<Q", 0))
    if version >= 0x29:
        body.extend(struct.pack("<Q", 0))
    # excludeModifierRegionFlags
    body.extend(struct.pack("<Q" if version >= 0x24 else "<I", 0))
    # tags (1 tag entry)
    body.extend(struct.pack("<I", 1))
    if version >= 0x25:
        body.extend(struct.pack("<HI", 0x0044, 0x00000010))
    else:
        body.extend(struct.pack("<HH", 0x0044, 0x0010))
    # price, partTitleKey, partDescriptionKey (+ createDescriptionKey for v >= 0x2B)
    body.extend(struct.pack("<III", 0, 0x100, 0x200))
    if version >= 0x2B:
        body.extend(struct.pack("<I", 0x300))
    # uniqueTextureSpace, bodyType, bodySubType, ageGender
    body.append(0)
    body.extend(struct.pack("<III", body_type, 0, age_gender))
    # species (v >= 0x20)
    if version >= 0x20:
        body.extend(struct.pack("<I", species))
    # packID/packFlags/reserved2 (12 bytes for v >= 0x22)
    body.extend(b"\x00" * (12 if version >= 0x22 else 8))
    # swatches
    sw_list = swatches if swatches is not None else [0xFF2B2D42, 0xFFE63946]
    body.append(len(sw_list))
    for argb in sw_list:
        body.extend(struct.pack("<I", argb))
    # trailing padding before TGI table
    body.extend(b"\x00" * 16)

    tgi_offset = 4 + len(body)  # relative to byte 8 (presetCount is 4 bytes at offset 8)
    header = struct.pack("<III", version, tgi_offset, 0)
    # 1 TGI entry (16 bytes)
    tgi_block = bytes([1]) + struct.pack("<QII", 0x0102030405060708, 0x80000000, 0x015A1849)
    return header + bytes(body) + tgi_block


def _write_dbpf_package(path: Path, resources: list[tuple[int, int, int, bytes, bool]]) -> None:
    """Write a minimal valid DBPF 2.1 `.package` with optional zlib compression per resource."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as out:
        out.write(b"\x00" * DBPF_HEADER_SIZE)
        meta: list[tuple[int, int, int, int, int, int, int, int]] = []
        for type_id, group_id, inst_id, payload, use_zlib in resources:
            off = out.tell()
            mem_size = len(payload)
            if use_zlib:
                disk = zlib.compress(payload, level=6)
                comp_type = 0x5A42
            else:
                disk = payload
                comp_type = 0x0000
            out.write(disk)
            inst_hi = (inst_id >> 32) & 0xFFFFFFFF
            inst_lo = inst_id & 0xFFFFFFFF
            meta.append((type_id, group_id, inst_hi, inst_lo, off, len(disk), mem_size, comp_type))
        idx_off = out.tell()
        idx_buf = bytearray(struct.pack("<I", 0))
        for t, g, hi, lo, off, dsz, msz, ctype in meta:
            idx_buf.extend(
                struct.pack("<IIIIIIIHH", t, g, hi, lo, off, (dsz & 0x7FFFFFFF) | 0x80000000, msz, ctype, 1)
            )
        out.write(idx_buf)
        hdr = bytearray(DBPF_HEADER_SIZE)
        hdr[0:4] = DBPF_MAGIC
        struct.pack_into("<II", hdr, 4, 2, 1)
        struct.pack_into("<I", hdr, 36, len(meta))
        struct.pack_into("<I", hdr, 44, len(idx_buf))
        struct.pack_into("<I", hdr, 60, 3)
        struct.pack_into("<Q", hdr, 64, idx_off)
        out.seek(0)
        out.write(hdr)


class TestCasCCBatchFixer(unittest.TestCase):
    def test_parse_and_patch_casp_payload_flags_swatches_and_versions(self) -> None:
        raw = _build_casp_payload(
            version=0x2B,
            part_name="yfHair_Waves",
            parm_flags=(
                PARM_ALLOW_FOR_CAS_RANDOM
                | PARM_ALLOW_FOR_LIVE_RANDOM
                | PARM_RESTRICT_OPPOSITE_GENDER
                | PARM_DEPRECATED
            ),
            body_type=2,
            age_gender=AGE_YOUNG_ADULT | GENDER_FEMALE,
            swatches=[0xFF10B981, 0xFFF59E0B],
        )
        parsed = parse_casp_fields(raw)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.part_name, "yfHair_Waves")
        self.assertEqual(parsed.body_type_name, "Hair")
        self.assertTrue(parsed.allow_for_random)
        self.assertTrue(parsed.restrict_opposite_gender)
        self.assertTrue(parsed.deprecated)
        self.assertFalse(parsed.show_in_ui)
        self.assertEqual(parsed.genders, ["Female"])
        self.assertEqual(parsed.ages, ["YA"])
        self.assertEqual(parsed.swatch_colors, ["#10B981", "#F59E0B"])

        # Apply all fixes in one pass and verify byte length is strictly preserved
        patched, changed, supported = patch_casp_payload(
            raw,
            ["disallow_random", "enable_all_genders", "enable_teen_to_elder", "strip_deprecated"],
        )
        self.assertTrue(supported)
        self.assertTrue(changed)
        self.assertEqual(len(patched), len(raw))

        after = parse_casp_fields(patched)
        assert after is not None
        self.assertFalse(after.allow_for_random)
        self.assertFalse(after.restrict_opposite_gender)
        self.assertFalse(after.deprecated)
        self.assertTrue(after.show_in_ui)
        self.assertEqual(after.genders, ["Male", "Female"])
        self.assertEqual(set(after.ages), {"Teen", "YA", "Adult", "Elder"})
        self.assertEqual(after.swatch_colors, ["#10B981", "#F59E0B"])

        # Idempotent on second run
        patched2, changed2, supported2 = patch_casp_payload(
            patched,
            ["disallow_random", "enable_all_genders", "enable_teen_to_elder", "strip_deprecated"],
        )
        self.assertTrue(supported2)
        self.assertFalse(changed2)
        self.assertEqual(patched2, patched)

        # Older CASP version (0x24) also parses & patches cleanly
        v24 = _build_casp_payload(version=0x24, part_name="ymTop_Tee", age_gender=AGE_TEEN | GENDER_MALE)
        p24 = parse_casp_fields(v24)
        self.assertIsNotNone(p24)
        assert p24 is not None
        self.assertEqual(p24.body_type_name, "Top")

        # Malformed payload is rejected safely (never mutated)
        bad, bad_changed, bad_supported = patch_casp_payload(b"NOT_A_CASP", ["disallow_random"])
        self.assertFalse(bad_supported)
        self.assertFalse(bad_changed)
        self.assertEqual(bad, b"NOT_A_CASP")

    def test_end_to_end_lossless_rewrite_backup_rollback_cli_and_tui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            casp_raw = _build_casp_payload(part_name="yfTop_Sweater_Raw")
            casp_zlib = _build_casp_payload(part_name="yfTop_Sweater_Zlib")
            untouched_tex = b"RLE2_UNTOUCHED_TEXTURE_PAYLOAD_BYTES" * 8

            src_pkg = root / "CozySweater.package"
            _write_dbpf_package(
                src_pkg,
                [
                    (CASP_RESOURCE_TYPE, 0x80000000, 0x1001, casp_raw, False),
                    (CASP_RESOURCE_TYPE, 0x80000000, 0x1002, casp_zlib, True),
                    (0x3453CF95, 0x80000000, 0x2001, untouched_tex, False),
                ],
            )
            orig_bytes = src_pkg.read_bytes()

            ctrl = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir),
                explicit_mods_dir=mods_dir,
            )
            ctrl.add_mod(src_pkg, slug="cozy-sweater")

            # Inspect reports 1 CAS package with 2 random-enabled CASPs
            ins = inspect_cas_packages(mods_dir, db=ctrl.db)
            self.assertEqual(len(ins.cas_packages), 1)
            self.assertEqual(ins.total_casps, 2)
            self.assertEqual(ins.total_random_enabled, 2)
            self.assertEqual(ins.cas_packages[0].owner_slug, "cozy-sweater")

            # Dry run reports 2 CASPs without mutating file or creating backup
            dry = apply_cas_batch_fix(
                ["disallow_random"], mods_dir=mods_dir, paths=paths, db=ctrl.db, dry_run=True
            )
            self.assertEqual(dry.total_modified_casps, 2)
            self.assertIsNone(dry.backup_id)
            self.assertEqual(inspect_cas_packages(mods_dir, db=ctrl.db).total_random_enabled, 2)

            # Live apply patches both CASPs, preserves untouched texture verbatim, and saves backup
            live = apply_cas_batch_fix(
                ["disallow_random"], mods_dir=mods_dir, paths=paths, db=ctrl.db, dry_run=False
            )
            self.assertEqual(live.total_modified_casps, 2)
            self.assertIsNotNone(live.backup_id)
            assert live.backup_id is not None

            ins_after = inspect_cas_packages(mods_dir, db=ctrl.db)
            self.assertEqual(ins_after.total_random_enabled, 0)

            # Verify non-CASP texture resource is byte-for-byte intact!
            deployed_pkg = (mods_dir / "cozy-sweater" / "CozySweater.package").resolve()
            entries = read_dbpf_raw_entries(deployed_pkg)
            tex_entry = next(e for e in entries if e.type_id == 0x3453CF95)
            with deployed_pkg.open("rb") as fh:
                fh.seek(tex_entry.chunk_offset)
                self.assertEqual(fh.read(tex_entry.disk_size), untouched_tex)

            # Backup listing & atomic restore restores exact original bytes!
            baks = list_cas_backups(paths)
            self.assertEqual(len(baks), 1)
            self.assertEqual(baks[0].backup_id, live.backup_id)

            restored = restore_cas_backup(live.backup_id, paths=paths)
            self.assertEqual(len(restored.restored_files), 1)
            self.assertEqual(deployed_pkg.read_bytes(), orig_bytes)
            self.assertEqual(inspect_cas_packages(mods_dir, db=ctrl.db).total_random_enabled, 2)

            # CLI end-to-end: inspect, apply --dry-run, apply, backups, restore
            env_patch = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf):
                rc1 = cli_main(["cas-fix", "inspect", "--json"])
            self.assertEqual(rc1, 0)
            self.assertEqual(json.loads(buf.getvalue())["total_random_enabled"], 2)

            buf2 = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf2):
                rc2 = cli_main(["cas-fix", "apply", "--fix", "disallow_random", "--json"])
            self.assertEqual(rc2, 0)
            cli_bid = json.loads(buf2.getvalue())["backup_id"]
            self.assertTrue(cli_bid)

            buf3 = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf3):
                rc3 = cli_main(["cas-fix", "restore", cli_bid, "--json"])
            self.assertEqual(rc3, 0)
            self.assertEqual(inspect_cas_packages(mods_dir, db=ctrl.db).total_random_enabled, 2)

            # TUI `C` opens CAS Fixer, `F` applies Disallow for Random, `R` restores backup
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 2
            tui._handle_action(None, ord("C"))
            self.assertTrue(tui.showing_cas_fix)
            self.assertEqual(tui.cached_cas_fix.total_random_enabled, 2)
            tui._handle_action(None, ord("F"))
            self.assertEqual(tui.cached_cas_fix.total_random_enabled, 0)
            tui._handle_action(None, ord("R"))
            self.assertEqual(tui.cached_cas_fix.total_random_enabled, 2)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_cas_batch_fixer_dialog_preview_apply_and_restore(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import CasBatchFixerDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            src_pkg = root / "HairMesh.package"
            _write_dbpf_package(
                src_pkg,
                [(CASP_RESOURCE_TYPE, 0x80000000, 0x3001, _build_casp_payload(body_type=2), False)],
            )
            ctrl = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir),
                explicit_mods_dir=mods_dir,
            )
            ctrl.add_mod(src_pkg, slug="hair-mesh")

            dlg = CasBatchFixerDialog(ctrl, auto_scan=False)
            try:
                dlg.show()
                dlg.start_inspect(sync=True)
                app.processEvents()
                self.assertEqual(dlg.table.rowCount(), 1)
                self.assertIn("1 random", dlg.table.item(0, 3).text())

                # Preview dry-run
                dry = dlg.run_fixes(dry_run=True, sync=True)
                self.assertEqual(dry.total_modified_casps, 1)

                # Live apply + verify backup appears & random count drops to 0
                live = dlg.run_fixes(dry_run=False, sync=True)
                app.processEvents()
                self.assertEqual(live.total_modified_casps, 1)
                self.assertIn("0 random", dlg.table.item(0, 3).text())
                self.assertTrue(dlg.btn_restore.isEnabled())

                # Rollback restores random count back to 1
                res = dlg.restore_selected_backup(sync=True)
                app.processEvents()
                self.assertIsNotNone(res)
                self.assertIn("1 random", dlg.table.item(0, 3).text())
            finally:
                dlg.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
