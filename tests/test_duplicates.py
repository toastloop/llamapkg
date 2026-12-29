# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Interactive Duplicate Finder, safe Trash cleanup, and Import Duplicate Check."""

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
from llamapkg.config import AppConfig, AppPaths, set_config_value
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.duplicates import scan_duplicates, trash_duplicate_entries
from llamapkg.installer import DuplicateModError, ModManager
from llamapkg.trash import list_trash_items, restore_trash_item


class TestDuplicatesAndImportCheck(unittest.TestCase):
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
        set_config_value("mods_dir", str(self.mods_dir), self.paths)
        self.config = AppConfig(mods_dir=self.mods_dir, deploy_mode="symlink")
        self.db = Database(self.paths.db_file)
        self.manager = ModManager(
            paths=self.paths, config=self.config, db=self.db, mods_dir=self.mods_dir
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_import_duplicate_warnings_and_no_duplicates_guard(self) -> None:
        src1 = self.root / "cool_hair.package"
        src1.write_bytes(b"EXACT-HAIR-MESH-BYTES-001")
        rep1 = self.manager.add(src1, slug="cool-hair")
        self.assertEqual(rep1.warnings, [])

        # 1. Exact duplicate under another filename -> warning emitted by default
        src_dup = self.root / "cool_hair_copy.package"
        src_dup.write_bytes(b"EXACT-HAIR-MESH-BYTES-001")
        rep_dup = self.manager.add(src_dup, slug="cool-hair-copy")
        self.assertTrue(any("Duplicate content:" in w for w in rep_dup.warnings))

        # 2. Same filename with different content -> same-filename warning
        src_v2 = self.root / "v2" / "cool_hair.package"
        src_v2.parent.mkdir()
        src_v2.write_bytes(b"UPDATED-HAIR-MESH-BYTES-002")
        rep_v2 = self.manager.add(src_v2, slug="cool-hair-v2")
        self.assertTrue(any("Same filename:" in w for w in rep_v2.warnings))

        # 3. `reject_duplicates=True` raises DuplicateModError and does not install
        src_dup2 = self.root / "cool_hair_third.package"
        src_dup2.write_bytes(b"EXACT-HAIR-MESH-BYTES-001")
        with self.assertRaises(DuplicateModError):
            self.manager.add(src_dup2, slug="cool-hair-third", reject_duplicates=True)
        self.assertIsNone(self.db.get_mod("cool-hair-third"))

        # 4. CLI `llamapkg add --no-duplicates` exits 1 cleanly
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(["add", str(src_dup2), "--name", "cli-dup", "--no-duplicates"])
        self.assertEqual(code, 1)
        self.assertIn("Duplicate", err.getvalue())
        self.assertIsNone(self.db.get_mod("cli-dup"))

    def test_scan_duplicates_smart_keep_trash_and_restore_unmanaged_file(self) -> None:
        # Install a remote-linked managed mod (preferred KEEP!)
        p1 = self.root / "sofa.package"
        p1.write_bytes(b"SOFA-EXACT-BYTES-1234567890")
        self.manager.add(
            p1,
            slug="modern-sofa",
            source_provider="curseforge",
            source_id="12345",
        )

        # Drop an unmanaged exact copy into Mods/Subfolder/
        unmanaged_dup = self.mods_dir / "LooseCC" / "sofa_renamed.package"
        unmanaged_dup.parent.mkdir(parents=True)
        unmanaged_dup.write_bytes(b"SOFA-EXACT-BYTES-1234567890")

        # Drop a same-filename collision with DIFFERENT bytes
        unmanaged_old = self.mods_dir / "OldVersion" / "sofa.package"
        unmanaged_old.parent.mkdir(parents=True)
        unmanaged_old.write_bytes(b"OLDER-SOFA-VERSION-BYTES")

        # Install a multi-file mod that shares one file's bytes with another mod to verify safety guard
        multi_dir = self.root / "MultiPack"
        multi_dir.mkdir()
        (multi_dir / "part1.package").write_bytes(b"SHARED-PART-BYTES")
        (multi_dir / "part2.package").write_bytes(b"UNIQUE-PART-BYTES")
        self.manager.add(multi_dir, slug="multi-pack")

        single_shared = self.root / "part1_solo.package"
        single_shared.write_bytes(b"SHARED-PART-BYTES")
        self.manager.add(single_shared, slug="part1-solo")

        rep = scan_duplicates(mods_dir=self.mods_dir, db=self.db, paths=self.paths)
        self.assertEqual(len(rep.exact_groups), 2)
        self.assertEqual(len(rep.filename_groups), 1)
        self.assertGreater(rep.total_reclaimable_bytes, 0)

        # In the sofa exact group, the CurseForge-linked managed mod must be recommended_keep!
        sofa_group = next(
            g for g in rep.exact_groups if any(e.owner_slug == "modern-sofa" for e in g.entries)
        )
        kept = [e for e in sofa_group.entries if e.recommended_keep]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].owner_slug, "modern-sofa")

        # Safety guard: trying to trash only 1 file of a 2-file mod skips it cleanly!
        multi_entry = next(
            e
            for g in rep.exact_groups
            for e in g.entries
            if e.owner_slug == "multi-pack"
        )
        skip_res = trash_duplicate_entries(
            [multi_entry],
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )
        self.assertEqual(skip_res.removed_mods, [])
        self.assertEqual(len(skip_res.skipped), 1)
        self.assertIsNotNone(self.db.get_mod("multi-pack"))

        # CLI `llamapkg duplicates --trash-recommended --json` safely trashes the unmanaged exact dup!
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(["duplicates", "--trash-recommended", "--json"])
        self.assertEqual(code, 0, msg=err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertIn("LooseCC/sofa_renamed.package", payload["cleanup"]["removed_unmanaged_files"])
        self.assertFalse(unmanaged_dup.exists())
        # Original CurseForge-linked sofa and OldVersion/sofa.package (different content) remain intact!
        self.assertIsNotNone(self.db.get_mod("modern-sofa"))
        self.assertTrue(unmanaged_old.is_file())

        # Unmanaged file moved to Trash can be restored right back to Mods/LooseCC/sofa_renamed.package!
        trashed = [t for t in list_trash_items(self.paths) if t.kind == "file"]
        self.assertEqual(len(trashed), 1)
        restore_trash_item(
            trashed[0].trash_id,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )
        self.assertTrue(unmanaged_dup.is_file())
        self.assertEqual(unmanaged_dup.read_bytes(), b"SOFA-EXACT-BYTES-1234567890")


if __name__ == "__main__":
    unittest.main()
