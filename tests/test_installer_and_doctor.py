# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for archive extraction, .ts4script depth enforcement, staging/linking, and doctor."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from llamapkg.archives import ArchiveError
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import (
    DeploymentConflictError,
    ModAlreadyExistsError,
    ModManager,
    path_depth,
)


def _make_zip(zip_path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return zip_path


class TestInstallerAndDoctor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.paths = AppPaths(
            config_dir=self.root / "config",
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

    def test_add_enforces_script_depth_and_filters_junk_and_tray(self) -> None:
        archive = _make_zip(
            self.root / "MCCC_2026.zip",
            {
                "MCCC_Wrapper/scripts/nested/mc_cmd_center.ts4script": b"script-bytes",
                "MCCC_Wrapper/modules/mc_cmd_center.package": b"package-bytes",
                "MCCC_Wrapper/__MACOSX/._mc_cmd_center.package": b"junk",
                "MCCC_Wrapper/.DS_Store": b"junk",
                "MCCC_Wrapper/house.trayitem": b"tray-data",
            },
        )

        report = self.manager.add(archive, slug="MCCC")
        self.assertEqual(report.mod.slug, "mccc")
        self.assertTrue(report.mod.enabled)
        self.assertEqual(report.ignored_junk_count, 2)
        self.assertEqual(report.skipped_tray_files, ["house.trayitem"])
        self.assertEqual(len(report.hoisted_scripts), 1)

        # Deployed .ts4script must be hoisted to depth <= 1 (Mods/mccc/mc_cmd_center.ts4script).
        deployed_script = self.mods_dir / "mccc" / "mc_cmd_center.ts4script"
        self.assertTrue(deployed_script.is_symlink())
        self.assertEqual(path_depth(deployed_script.relative_to(self.mods_dir)), 1)
        self.assertEqual(deployed_script.read_bytes(), b"script-bytes")

        # .package preserves relative subfolder structure inside Mods/mccc/.
        deployed_pkg = self.mods_dir / "mccc" / "modules" / "mc_cmd_center.package"
        self.assertTrue(deployed_pkg.is_symlink())
        self.assertEqual(deployed_pkg.read_bytes(), b"package-bytes")

        # Tray file must not be deployed into Mods/.
        self.assertFalse((self.mods_dir / "mccc" / "house.trayitem").exists())

        # Adding duplicate slug without --replace fails.
        with self.assertRaises(ModAlreadyExistsError):
            self.manager.add(archive, slug="mccc")

    def test_disable_enable_and_remove_preserve_staging_properly(self) -> None:
        archive = _make_zip(
            self.root / "ui_cheats.zip",
            {
                "UI_Cheats_Extension.ts4script": b"ui-script",
                "UI_Cheats_Extension.package": b"ui-pkg",
            },
        )
        self.manager.add(archive, slug="ui-cheats")
        stage_dir = self.paths.staging_dir / "ui-cheats"
        link_script = self.mods_dir / "ui-cheats" / "UI_Cheats_Extension.ts4script"

        self.assertTrue(link_script.is_symlink())
        self.assertTrue((stage_dir / "UI_Cheats_Extension.ts4script").is_file())

        # Disable removes links & prunes empty folder in Mods/, keeps staging intact!
        mod, removed = self.manager.disable("ui-cheats")
        self.assertFalse(mod.enabled)
        self.assertEqual(removed, 2)
        self.assertFalse(link_script.exists())
        self.assertFalse((self.mods_dir / "ui-cheats").exists())
        self.assertTrue((stage_dir / "UI_Cheats_Extension.ts4script").is_file())

        # Re-enable restores symlinks cleanly.
        mod, deployed = self.manager.enable("ui-cheats")
        self.assertTrue(mod.enabled)
        self.assertEqual(deployed, 2)
        self.assertTrue(link_script.is_symlink())

        # Remove deletes links, DB entry, and staging.
        self.manager.remove("ui-cheats")
        self.assertIsNone(self.db.get_mod("ui-cheats"))
        self.assertFalse(link_script.exists())
        self.assertFalse(stage_dir.exists())

    def test_zip_slip_archive_rejected(self) -> None:
        bad_zip = _make_zip(
            self.root / "evil.zip",
            {"../../escaped.package": b"nope"},
        )
        with self.assertRaises(ArchiveError):
            self.manager.add(bad_zip, slug="evil")

    @unittest.skipUnless(shutil.which("7z"), "7z binary not installed")
    def test_add_7z_archive(self) -> None:
        src_dir = self.root / "src_7z"
        (src_dir / "nested" / "deep").mkdir(parents=True)
        (src_dir / "nested" / "deep" / "cool.ts4script").write_bytes(b"7z-script")
        (src_dir / "cool.package").write_bytes(b"7z-pkg")
        archive_7z = self.root / "cool_mod.7z"
        proc = subprocess.run(
            ["7z", "a", str(archive_7z), "."],
            cwd=src_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

        report = self.manager.add(archive_7z, slug="cool-mod")
        self.assertEqual(len(report.hoisted_scripts), 1)
        self.assertTrue((self.mods_dir / "cool-mod" / "cool.ts4script").is_symlink())
        self.assertTrue((self.mods_dir / "cool-mod" / "cool.package").is_symlink())

    def test_conflict_detection_and_copy_mode(self) -> None:
        # Unmanaged file collision raises DeploymentConflictError without --force.
        unmanaged = self.mods_dir / "my-mod" / "clash.package"
        unmanaged.parent.mkdir(parents=True)
        unmanaged.write_bytes(b"existing-unmanaged")

        archive = _make_zip(self.root / "mod.zip", {"clash.package": b"new-content"})
        with self.assertRaises(DeploymentConflictError):
            self.manager.add(archive, slug="my-mod")

        # Copy mode with force succeeds and writes a real file, not a symlink.
        self.config.deploy_mode = "copy"
        self.manager.add(archive, slug="my-mod", force=True)
        self.assertTrue(unmanaged.is_file())
        self.assertFalse(unmanaged.is_symlink())
        self.assertEqual(unmanaged.read_bytes(), b"new-content")

    def test_doctor_flags_all_common_sims4_issues_and_fixes_safely(self) -> None:
        # Remove Resource.cfg to trigger missing error.
        (self.mods_dir / "Resource.cfg").unlink()

        # Create deeply nested .ts4script (depth 2).
        deep_script = self.mods_dir / "SomeMod" / "sub" / "broken.ts4script"
        deep_script.parent.mkdir(parents=True)
        deep_script.write_bytes(b"script")

        # Create duplicate identical .package files in two locations.
        dup_a = self.mods_dir / "A" / "hair.package"
        dup_b = self.mods_dir / "B" / "hair_copy.package"
        dup_a.parent.mkdir(parents=True)
        dup_b.parent.mkdir(parents=True)
        dup_a.write_bytes(b"same-dbpf-bytes")
        dup_b.write_bytes(b"same-dbpf-bytes")

        # Create broken symlink, stray zip, and misplaced tray file.
        os.symlink(self.root / "does-not-exist.package", self.mods_dir / "dangling.package")
        (self.mods_dir / "forgot_to_extract.zip").write_bytes(b"PK")
        (self.mods_dir / "lot.trayitem").write_bytes(b"tray")

        # Create a nested empty folder chain and a non-empty sibling that must stay untouched.
        empty_nested = self.mods_dir / "EmptyCreator" / "OldHairSet"
        empty_nested.mkdir(parents=True)
        non_empty_dir = self.mods_dir / "KeepMe"
        non_empty_dir.mkdir(parents=True)
        (non_empty_dir / "real.package").write_bytes(b"real")

        # Create stale localthumbcache.package older than mod files.
        cache_file = self.game_dir / "localthumbcache.package"
        cache_file.write_bytes(b"old-cache")
        os.utime(cache_file, (1_000_000, 1_000_000))

        # Create Options.ini with script mods disabled.
        (self.game_dir / "Options.ini").write_text(
            "[options]\nmodsdisabled = 0\nscriptmodsenabled = 0\n",
            encoding="utf-8",
        )

        report = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
        )
        codes = {f.code for f in report.findings}
        self.assertIn("RESOURCE_CFG_MISSING", codes)
        self.assertIn("NESTED_SCRIPT", codes)
        self.assertIn("DUPLICATE_CONTENT", codes)
        self.assertIn("BROKEN_SYMLINK", codes)
        self.assertIn("STRAY_ARCHIVE", codes)
        self.assertIn("MISPLACED_TRAY", codes)
        self.assertIn("EMPTY_DIRS", codes)
        self.assertIn("STALE_THUMBCACHE", codes)
        self.assertIn("OPTIONS_SCRIPTS_DISABLED", codes)

        # Now test --fix-cache, --fix-resource-cfg, and --fix-empty-dirs.
        fixed = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
            fix_cache=True,
            fix_resource_cfg=True,
            fix_empty_dirs=True,
        )
        self.assertTrue((self.mods_dir / "Resource.cfg").is_file())
        self.assertFalse(cache_file.exists())
        self.assertFalse((self.mods_dir / "EmptyCreator").exists())
        self.assertTrue((non_empty_dir / "real.package").is_file())
        fixed_codes = {f.code for f in fixed.findings}
        self.assertIn("RESOURCE_CFG_FIXED", fixed_codes)
        self.assertIn("CACHE_CLEARED", fixed_codes)
        self.assertIn("EMPTY_DIRS_CLEANED", fixed_codes)

    def test_ownership_safety_checks_protect_unmanaged_files_on_disable_and_remove(self) -> None:
        # 1. Symlink mode: if a user replaces LlamaPkg's symlink with their own file or external symlink,
        #    disable/remove MUST NOT delete it!
        pkg = self.root / "safe_mod.package"
        pkg.write_bytes(b"original-mod-bytes")
        self.manager.add(pkg, slug="safe-mod")
        deployed = self.mods_dir / "safe-mod" / "safe_mod.package"
        self.assertTrue(deployed.is_symlink())

        # Case A: external symlink pointing outside LlamaPkg staging
        external_file = self.root / "external_user_mod.package"
        external_file.write_bytes(b"external-precious")
        deployed.unlink()
        os.symlink(external_file, deployed)
        _, removed = self.manager.disable("safe-mod")
        self.assertEqual(removed, 0)
        self.assertTrue(deployed.is_symlink())
        self.assertEqual(self.manager.last_skipped_unowned, ["safe-mod/safe_mod.package"])

        # Case B: regular file manually dropped in place of a symlink
        deployed.unlink()
        deployed.write_bytes(b"user-edited-manual-file")
        _, removed = self.manager.remove("safe-mod")
        self.assertEqual(removed, 0)
        self.assertTrue(deployed.is_file())
        self.assertEqual(deployed.read_bytes(), b"user-edited-manual-file")
        deployed.unlink()

        # 2. Copy mode: unmodified LlamaPkg copy IS unlinked; user-modified copy (different SHA-256) is PROTECTED!
        copy_mgr = ModManager(
            paths=self.paths,
            config=AppConfig(mods_dir=self.mods_dir, deploy_mode="copy"),
            db=self.db,
            mods_dir=self.mods_dir,
        )
        pkg2 = self.root / "copy_mod.package"
        pkg2.write_bytes(b"v1-copy-bytes")
        copy_mgr.add(pkg2, slug="copy-mod")
        dep2 = self.mods_dir / "copy-mod" / "copy_mod.package"
        self.assertTrue(dep2.is_file() and not dep2.is_symlink())

        # User edits the file in Mods/ -> disable protects it!
        dep2.write_bytes(b"user-custom-tweaked-tuning")
        _, removed2 = copy_mgr.disable("copy-mod")
        self.assertEqual(removed2, 0)
        self.assertTrue(dep2.is_file())
        self.assertEqual(dep2.read_bytes(), b"user-custom-tweaked-tuning")
        self.assertEqual(copy_mgr.last_skipped_unowned, ["copy-mod/copy_mod.package"])

        # Restore original content -> remove cleanly unlinks it!
        dep2.write_bytes(b"v1-copy-bytes")
        _, removed3 = copy_mgr.remove("copy-mod")
        self.assertEqual(removed3, 1)
        self.assertFalse(dep2.exists())


if __name__ == "__main__":
    unittest.main()
