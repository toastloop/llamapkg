# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for pure-Python DBPF 2.1 (.package) index parser and resource conflict detector."""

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
from llamapkg.dbpf import (
    DBPF_HEADER_SIZE,
    GEOM_RESOURCE_TYPE,
    MLOD_RESOURCE_TYPE,
    DbpfFormatError,
    LocalThumbCacheIndex,
    ResourceKey,
    extract_package_thumbnail,
    inspect_package_polygons,
    parse_geom_mesh_stats,
    parse_mlod_mesh_stats,
    read_dbpf_index,
    scan_high_poly_packages,
    scan_package_conflicts,
)
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import ModManager
from llamapkg.ui.controller import LlamaPkgController


def _build_dbpf_bytes(
    resources: list[ResourceKey],
    *,
    flags: int = 0,
    extended_compression: bool = True,
    use_v1_offset: bool = False,
) -> bytes:
    """Construct a valid little-endian DBPF 2.1 .package binary for testing."""
    payload = b"\x00" * 16  # dummy resource payload block right after header
    index_offset = DBPF_HEADER_SIZE + len(payload)

    index_buf = bytearray()
    index_buf += struct.pack("<I", flags)

    const_type = resources[0].type_id if (resources and (flags & 0x1)) else None
    const_group = resources[0].group_id if (resources and (flags & 0x2)) else None
    const_inst_hi = (resources[0].instance_id >> 32) if (resources and (flags & 0x4)) else None

    if flags & 0x1:
        index_buf += struct.pack("<I", const_type or 0)
    if flags & 0x2:
        index_buf += struct.pack("<I", const_group or 0)
    if flags & 0x4:
        index_buf += struct.pack("<I", const_inst_hi or 0)

    for rk in resources:
        if not (flags & 0x1):
            index_buf += struct.pack("<I", rk.type_id)
        if not (flags & 0x2):
            index_buf += struct.pack("<I", rk.group_id)
        if not (flags & 0x4):
            index_buf += struct.pack("<I", (rk.instance_id >> 32) & 0xFFFFFFFF)

        inst_lo = rk.instance_id & 0xFFFFFFFF
        chunk_offset = DBPF_HEADER_SIZE
        raw_size = 16 | (0x80000000 if extended_compression else 0)
        mem_size = 16
        index_buf += struct.pack("<IIII", inst_lo, chunk_offset, raw_size, mem_size)
        if extended_compression:
            index_buf += struct.pack("<HH", 0x5A42, 1)

    header = bytearray(DBPF_HEADER_SIZE)
    header[0:4] = b"DBPF"
    struct.pack_into("<II", header, 4, 2, 1)  # DBPF 2.1
    struct.pack_into("<I", header, 36, len(resources))
    if use_v1_offset:
        struct.pack_into("<I", header, 40, index_offset)
        struct.pack_into("<Q", header, 64, 0)
    else:
        struct.pack_into("<I", header, 40, 0)
        struct.pack_into("<Q", header, 64, index_offset)
    struct.pack_into("<I", header, 44, len(index_buf))

    return bytes(header) + payload + bytes(index_buf)


class TestDbpfParserAndConflicts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.paths = AppPaths(
            config_dir=self.root / "cfg",
            data_dir=self.root / "data",
            cache_dir=self.root / "cache",
        )
        self.game_dir = self.root / "The Sims 4"
        self.mods_dir = self.game_dir / "Mods"
        self.mods_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        self.db = Database(self.paths.db_file)
        self.config = AppConfig(mods_dir=self.mods_dir, deploy_mode="symlink")
        self.manager = ModManager(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_read_dbpf_index_all_format_variants(self) -> None:
        rk1 = ResourceKey(0xE882D22F, 0x00000000, 0x1122334455667788)
        rk2 = ResourceKey(0x545AC67A, 0x80000000, 0xAABBCCDDEEFF0011)

        # 1. Standard flags=0, extended compression (32-byte entries), 64-bit offset.
        p1 = self.root / "std.package"
        p1.write_bytes(_build_dbpf_bytes([rk1, rk2], flags=0, extended_compression=True))
        s1 = read_dbpf_index(p1)
        self.assertEqual((s1.major_version, s1.minor_version), (2, 1))
        self.assertEqual(s1.resources, [rk1, rk2])

        # 2. Constant type + group + instance_hi (flags=0x7), 28-byte entries, v1 offset fallback.
        rk_a = ResourceKey(0x034AEECB, 0x00000000, 0xCAFEBABE00000001)
        rk_b = ResourceKey(0x034AEECB, 0x00000000, 0xCAFEBABE00000002)
        p2 = self.root / "const.package"
        p2.write_bytes(
            _build_dbpf_bytes([rk_a, rk_b], flags=0x7, extended_compression=False, use_v1_offset=True)
        )
        s2 = read_dbpf_index(p2)
        self.assertEqual(s2.resources, [rk_a, rk_b])

        # 3. Invalid magic raises DbpfFormatError.
        bad = self.root / "bad.package"
        bad.write_bytes(b"NOT_A_PACKAGE" * 10)
        with self.assertRaises(DbpfFormatError):
            read_dbpf_index(bad)

    def test_scan_conflicts_filters_metadata_and_intra_mod_and_integrates_with_doctor(self) -> None:
        shared_tuning = ResourceKey(0xE882D22F, 0x00000000, 0x0000000000012345)  # Interaction Tuning
        shared_simdata = ResourceKey(0x545AC67A, 0x00000000, 0x0000000000012345)  # SimData
        shared_casp = ResourceKey(0x034AEECB, 0x00000000, 0x0000000000099999)  # CAS Part
        harmless_namemap = ResourceKey(0x0166038C, 0x00000000, 0x0000000000000001)  # NameMap
        internal_key = ResourceKey(0xB61DE6B4, 0x00000000, 0x0000000000077777)

        # Mod A has TWO .package files sharing `internal_key` (intra-mod override) + `shared_tuning` + `harmless_namemap`.
        mod_a_zip = self.root / "mod_a.zip"
        with zipfile.ZipFile(mod_a_zip, "w") as zf:
            zf.writestr(
                "part1.package",
                _build_dbpf_bytes([shared_tuning, shared_simdata, harmless_namemap, internal_key]),
            )
            zf.writestr(
                "part2_addon.package",
                _build_dbpf_bytes([internal_key, harmless_namemap]),
            )
        self.manager.add(mod_a_zip, slug="mod-a")

        # Mod B conflicts on Interaction Tuning + SimData (HIGH severity) and shares harmless NameMap.
        mod_b_pkg = self.root / "mod_b.package"
        mod_b_pkg.write_bytes(_build_dbpf_bytes([shared_tuning, shared_simdata, harmless_namemap]))
        self.manager.add(mod_b_pkg, slug="mod-b")

        # Mod C + Mod D conflict ONLY on a CAS Part (MEDIUM severity).
        mod_c_pkg = self.root / "mod_c.package"
        mod_c_pkg.write_bytes(_build_dbpf_bytes([shared_casp, harmless_namemap]))
        self.manager.add(mod_c_pkg, slug="mod-c")

        mod_d_pkg = self.root / "mod_d.package"
        mod_d_pkg.write_bytes(_build_dbpf_bytes([shared_casp, harmless_namemap]))
        self.manager.add(mod_d_pkg, slug="mod-d")

        # Also drop one corrupted unmanaged .package.
        (self.mods_dir / "broken_download.package").write_bytes(b"corrupt")

        # Default scan ignores harmless NameMap and intra-mod overrides!
        report = scan_package_conflicts(mods_dir=self.mods_dir, db=self.db)
        self.assertEqual(report.scanned_packages, 5)
        self.assertEqual(len(report.corrupt_packages), 1)
        self.assertEqual(len(report.conflicts), 2)
        self.assertEqual(report.high_severity_count, 1)
        self.assertEqual(report.medium_severity_count, 1)

        high = report.conflicts[0]
        self.assertEqual(high.severity, "high")
        self.assertEqual({high.owner_a, high.owner_b}, {"mod-a", "mod-b"})
        self.assertEqual(high.shared_count, 2)
        self.assertEqual(high.type_breakdown, {"Interaction Tuning": 1, "SimData": 1})

        med = report.conflicts[1]
        self.assertEqual(med.severity, "medium")
        self.assertEqual({med.owner_a, med.owner_b}, {"mod-c", "mod-d"})

        # With include_internal=True, Mod A's part1 <-> part2_addon appears.
        with_internal = scan_package_conflicts(
            mods_dir=self.mods_dir, db=self.db, include_internal=True
        )
        self.assertEqual(len(with_internal.conflicts), 3)

        # With include_metadata=True, NameMap conflicts across all mods appear.
        with_meta = scan_package_conflicts(
            mods_dir=self.mods_dir, db=self.db, include_metadata=True
        )
        self.assertGreater(len(with_meta.conflicts), 2)

        # Doctor surfaces both PACKAGE_CONFLICT and CORRUPT_PACKAGE warnings!
        doc = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
        )
        codes = {f.code for f in doc.findings}
        self.assertIn("PACKAGE_CONFLICT", codes)
        self.assertIn("CORRUPT_PACKAGE", codes)

        # CLI `llamapkg conflicts mod-c --verbose --json` filters accurately and exits 1 (corrupt pkg).
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(["conflicts", "mod-c", "--verbose", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(len(payload["conflicts"]), 1)
        self.assertEqual(
            payload["conflicts"][0]["sample_resources"][0]["tgi"],
            shared_casp.tgi,
        )

    def test_extract_package_thumbnail_uncompressed_png_and_zlib_jpeg(self) -> None:
        # Minimal valid 1x1 PNG bytes and JPEG header bytes
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 40
        jpg_zlib = zlib.compress(jpg_bytes)

        def _build_pkg_with_payload(res_type: int, raw: bytes, comp_type: int, mem_size: int) -> bytes:
            index_offset = DBPF_HEADER_SIZE + len(raw)
            index_buf = bytearray()
            index_buf += struct.pack("<I", 0)  # flags = 0
            index_buf += struct.pack("<IIII", res_type, 0, 0, 1)
            raw_size_flag = len(raw) | 0x80000000
            index_buf += struct.pack("<III", DBPF_HEADER_SIZE, raw_size_flag, mem_size)
            index_buf += struct.pack("<HH", comp_type, 1)
            header = bytearray(DBPF_HEADER_SIZE)
            header[0:4] = b"DBPF"
            struct.pack_into("<II", header, 4, 2, 1)
            struct.pack_into("<I", header, 36, 1)
            struct.pack_into("<Q", header, 64, index_offset)
            struct.pack_into("<I", header, 44, len(index_buf))
            return bytes(header) + raw + bytes(index_buf)

        # 1. Uncompressed PNG thumbnail (`0x3C1AF1F2`, comp=0x0000)
        p_png = self.root / "hair_thumb.package"
        p_png.write_bytes(_build_pkg_with_payload(0x3C1AF1F2, png_bytes, 0x0000, len(png_bytes)))
        got_png = extract_package_thumbnail(p_png)
        self.assertIsNotNone(got_png)
        assert got_png is not None
        self.assertEqual(got_png[1], ".png")
        self.assertEqual(got_png[0], png_bytes)

        # 2. Zlib-compressed JPEG thumbnail (`0x5B282D45`, comp=0x5A42)
        p_jpg = self.root / "chair_thumb.package"
        p_jpg.write_bytes(_build_pkg_with_payload(0x5B282D45, jpg_zlib, 0x5A42, len(jpg_bytes)))
        got_jpg = extract_package_thumbnail(p_jpg)
        self.assertIsNotNone(got_jpg)
        assert got_jpg is not None
        self.assertEqual(got_jpg[1], ".jpg")
        self.assertEqual(got_jpg[0], jpg_bytes)

    def test_localthumbcache_thumbnail_fallback_and_cache_invalidation(self) -> None:
        casp_instance = 0x1122334455667788
        casp_key = ResourceKey(0x034AEECB, 0x00000000, casp_instance)

        # Install a CAS CC .package with NO embedded thumbnail.
        cc_pkg = self.root / "alpha_hair.package"
        cc_pkg.write_bytes(_build_dbpf_bytes([casp_key]))
        self.manager.add(cc_pkg, slug="alpha-hair")

        controller = LlamaPkgController(
            paths=self.paths,
            config=self.config,
            explicit_mods_dir=self.mods_dir,
        )

        # Before localthumbcache.package exists, no cover is found and `.none` marker is written.
        self.assertIsNone(controller.get_mod_cover_path("alpha-hair"))
        marker = controller.cached_covers_dir / "alpha-hair.none"
        self.assertTrue(marker.is_file())

        # Now Sims 4 writes `localthumbcache.package` with a zlib-compressed JPEG + trailing alpha bytes
        # matching the CASP's 64-bit instance_id.
        clean_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x11" * 24 + b"\xff\xd9"
        raw_with_alpha = clean_jpg + b"SIMS4_TRAILING_ALPHA_MASK"
        comp_jpg = zlib.compress(raw_with_alpha)

        inst_hi = (casp_instance >> 32) & 0xFFFFFFFF
        inst_lo = casp_instance & 0xFFFFFFFF
        index_offset = DBPF_HEADER_SIZE + len(comp_jpg)
        index_buf = bytearray()
        index_buf += struct.pack("<I", 0)  # flags = 0
        index_buf += struct.pack("<IIII", 0x3C2A8647, 0, inst_hi, inst_lo)
        index_buf += struct.pack("<III", DBPF_HEADER_SIZE, len(comp_jpg) | 0x80000000, len(raw_with_alpha))
        index_buf += struct.pack("<HH", 0x5A42, 1)
        header = bytearray(DBPF_HEADER_SIZE)
        header[0:4] = b"DBPF"
        struct.pack_into("<II", header, 4, 2, 1)
        struct.pack_into("<I", header, 36, 1)
        struct.pack_into("<Q", header, 64, index_offset)
        struct.pack_into("<I", header, 44, len(index_buf))

        thumbcache_path = self.game_dir / "localthumbcache.package"
        thumbcache_path.write_bytes(bytes(header) + comp_jpg + bytes(index_buf))
        # Ensure localthumbcache.package has a strictly newer mtime than `.none` marker.
        future_ts = marker.stat().st_mtime + 10.0
        os.utime(thumbcache_path, (future_ts, future_ts))

        # Direct index check
        idx = LocalThumbCacheIndex.open(thumbcache_path)
        self.assertIsNotNone(idx)
        assert idx is not None
        self.assertEqual(idx.entry_count, 1)

        # Controller automatically invalidates `.none`, extracts from localthumbcache, and trims trailing alpha!
        cover = controller.get_mod_cover_path("alpha-hair")
        self.assertIsNotNone(cover)
        assert cover is not None
        self.assertEqual(cover.suffix, ".jpg")
        self.assertEqual(cover.read_bytes(), clean_jpg)
        self.assertFalse(marker.exists())

        # Even after clearing Sims 4's localthumbcache.package, the cached cover photo persists!
        controller.clear_cache()
        self.assertFalse(thumbcache_path.exists())
        self.assertEqual(controller.get_mod_cover_path("alpha-hair"), cover)

    def test_geom_and_mlod_polygon_parser_and_cli_poly_scan(self) -> None:
        def _wrap_rcol(chunk: bytes) -> bytes:
            # RCOL header (20 bytes) + 1 internal TGI (16 bytes) + 1 chunk table entry (8 bytes)
            chunk_off = 20 + 16 + 8
            hdr = struct.pack("<IIIII", 3, 1, 0, 0, 1)
            tgi = b"\x00" * 16
            ctbl = struct.pack("<II", chunk_off, len(chunk))
            return hdr + tgi + ctbl + chunk

        def _make_geom_chunk(num_verts: int, num_tris: int, *, with_mtnf: bool = True) -> bytes:
            buf = bytearray()
            buf += b"GEOM"
            buf += struct.pack("<IIII", 12, 0, 0, 1 if with_mtnf else 0)
            if with_mtnf:
                mtnf = b"MTNF" + b"\x00" * 12
                buf += struct.pack("<I", len(mtnf)) + mtnf
            # merge_group, sort_order, num_verts, num_vfmts=1
            buf += struct.pack("<IIII", 0, 0, num_verts, 1)
            # 1 vertex format: position float3 (12 bytes)
            buf += struct.pack("<IIB", 1, 1, 12)
            # Vertex buffer
            buf += b"\x00" * (num_verts * 12)
            # 1 face point list: bpi=2 (uint16), num_face_points = num_tris * 3
            num_pts = num_tris * 3
            buf += struct.pack("<I", 1)
            buf += struct.pack("<BI", 2, num_pts)
            buf += b"\x00" * (num_pts * 2)
            return bytes(buf)

        def _make_mlod_chunk(submeshes: list[tuple[int, int]]) -> bytes:
            buf = bytearray()
            buf += b"MLOD"
            buf += struct.pack("<II", 0x00000202, len(submeshes))
            for verts, tris in submeshes:
                # entry_size=36 (32 fixed header bytes + 4 padding bytes)
                entry = struct.pack("<IIIIIIII", 0, 0, 0, 0, 0, 4, verts, tris) + b"\x00\x00\x00\x00"
                buf += struct.pack("<I", len(entry)) + entry
            return bytes(buf)

        def _build_multi_resource_pkg(items: list[tuple[int, int, bytes, int]]) -> bytes:
            # items: (res_type, inst_lo, raw_bytes, comp_type)
            payload_blob = bytearray()
            offsets: list[tuple[int, int, int, int, int, int]] = []
            cur_off = DBPF_HEADER_SIZE
            for res_type, inst_lo, plain, comp_type in items:
                raw = zlib.compress(plain) if comp_type == 0x5A42 else plain
                offsets.append((res_type, inst_lo, cur_off, len(raw), len(plain), comp_type))
                payload_blob += raw
                cur_off += len(raw)

            index_buf = bytearray()
            index_buf += struct.pack("<I", 0)  # flags = 0
            for res_type, inst_lo, off, disk_sz, mem_sz, comp_type in offsets:
                index_buf += struct.pack("<IIII", res_type, 0, 0, inst_lo)
                index_buf += struct.pack("<III", off, disk_sz | 0x80000000, mem_sz)
                index_buf += struct.pack("<HH", comp_type, 1)

            header = bytearray(DBPF_HEADER_SIZE)
            header[0:4] = b"DBPF"
            struct.pack_into("<II", header, 4, 2, 1)
            struct.pack_into("<I", header, 36, len(offsets))
            struct.pack_into("<Q", header, 64, cur_off)
            struct.pack_into("<I", header, 44, len(index_buf))
            return bytes(header) + bytes(payload_blob) + bytes(index_buf)

        # 1. Direct parser unit checks
        geom_lod0 = _wrap_rcol(_make_geom_chunk(1200, 32000, with_mtnf=True))
        geom_lod1 = _wrap_rcol(_make_geom_chunk(600, 8000, with_mtnf=False))
        st_geom = parse_geom_mesh_stats(geom_lod0)
        self.assertIsNotNone(st_geom)
        assert st_geom is not None
        self.assertEqual(st_geom.polygons, 32000)
        self.assertEqual(st_geom.vertices, 1200)

        mlod_obj = _wrap_rcol(_make_mlod_chunk([(800, 12000), (400, 6000)]))
        st_mlod = parse_mlod_mesh_stats(mlod_obj)
        self.assertIsNotNone(st_mlod)
        assert st_mlod is not None
        self.assertEqual(st_mlod.polygons, 18000)
        self.assertEqual(st_mlod.vertices, 1200)

        # 2. Install high-poly CAS hair (LOD0=32k + LOD1=8k -> peak LOD0 must be 32k, HIGH!)
        hair_pkg = self.root / "heavy_alpha_hair.package"
        hair_pkg.write_bytes(
            _build_multi_resource_pkg(
                [
                    (GEOM_RESOURCE_TYPE, 1, geom_lod0, 0x0000),
                    (GEOM_RESOURCE_TYPE, 2, geom_lod1, 0x5A42),
                ]
            )
        )
        self.manager.add(hair_pkg, slug="heavy-alpha-hair")

        # 3. Install warning-level Build/Buy sofa (zlib-compressed MLOD=18k -> WARNING!)
        sofa_pkg = self.root / "plush_sofa.package"
        sofa_pkg.write_bytes(
            _build_multi_resource_pkg([(MLOD_RESOURCE_TYPE, 1, mlod_obj, 0x5A42)])
        )
        self.manager.add(sofa_pkg, slug="plush-sofa")

        # 4. Install low-poly Maxis Match hat (4k polys -> OK, excluded unless include_all=True)
        low_geom = _wrap_rcol(_make_geom_chunk(500, 4000))
        hat_pkg = self.root / "mm_hat.package"
        hat_pkg.write_bytes(
            _build_multi_resource_pkg([(GEOM_RESOURCE_TYPE, 1, low_geom, 0x0000)])
        )
        self.manager.add(hat_pkg, slug="mm-hat")

        rec_hair = inspect_package_polygons(hair_pkg)
        self.assertIsNotNone(rec_hair)
        assert rec_hair is not None
        self.assertEqual(rec_hair.max_lod_polys, 32000)
        self.assertEqual(rec_hair.total_polys, 40000)
        self.assertEqual(rec_hair.severity, "high")

        # Scan with default threshold=15000 -> finds heavy-alpha-hair (HIGH) and plush-sofa (WARN)
        rep = scan_high_poly_packages(mods_dir=self.mods_dir, db=self.db, threshold=15000)
        self.assertEqual(rep.mesh_packages, 3)
        self.assertEqual(len(rep.items), 2)
        self.assertEqual(rep.items[0].owner, "heavy-alpha-hair")
        self.assertEqual(rep.items[0].severity, "high")
        self.assertEqual(rep.items[1].owner, "plush-sofa")
        self.assertEqual(rep.items[1].severity, "warning")

        # Controller Mod Info surfaces mesh polygon summary automatically!
        ctrl = LlamaPkgController(paths=self.paths, config=self.config, explicit_mods_dir=self.mods_dir)
        mod_info = ctrl.inspect_mod("heavy-alpha-hair")
        self.assertEqual(mod_info.max_poly_count, 32000)
        self.assertIsNotNone(mod_info.mesh_summary)
        assert mod_info.mesh_summary is not None
        self.assertIn("32,000 tris", mod_info.mesh_summary)

        # CLI `llamapkg poly-scan --all --json` returns all 3 sorted descending
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(["poly-scan", "--all", "--json"])
        self.assertEqual(code, 0, msg=err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(len(payload["items"]), 3)
        self.assertEqual([i["max_lod_polys"] for i in payload["items"]], [32000, 18000, 4000])


if __name__ == "__main__":
    unittest.main()
