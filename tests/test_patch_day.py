# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Patch Day Safe Mode (whole script mods + transitive dependency cascade) and Options.ini helper."""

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
from llamapkg.installer import ModManager
from llamapkg.patchday import (
    find_transitive_dependents,
    fix_options_ini_mods,
    run_patch_day_safe_mode,
)
from llamapkg.profiles import use_profile


class TestPatchDaySafeModeAndDependencyCascade(unittest.TestCase):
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
        self.saves_dir = self.game_dir / "saves"
        self.mods_dir.mkdir(parents=True)
        self.saves_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        (self.saves_dir / "Slot_00000002.save").write_bytes(b"LIVE-SAVE-BEFORE-PATCH")
        set_config_value("mods_dir", str(self.mods_dir), self.paths)
        self.config = AppConfig(mods_dir=self.mods_dir, deploy_mode="symlink")
        self.db = Database(self.paths.db_file)
        self.manager = ModManager(
            paths=self.paths, config=self.config, db=self.db, mods_dir=self.mods_dir
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _add_dir_mod(
        self,
        slug: str,
        files: dict[str, bytes],
        *,
        requires: list[str] | None = None,
    ) -> None:
        src_dir = self.root / f"src-{slug}"
        src_dir.mkdir(parents=True, exist_ok=True)
        for fname, content in files.items():
            (src_dir / fname).write_bytes(content)
        self.manager.add(src_dir, slug=slug, requires=requires)

    def test_patch_day_disables_whole_script_mods_and_transitive_dependents_safely(self) -> None:
        # 1. Whole script mod with BOTH .ts4script and companion .package tuning!
        self._add_dir_mod(
            "xml-injector",
            {"xml_injector.ts4script": b"PK\x03\x04", "xml_injector_tuning.package": b"tuning"},
        )
        # 2. Hop-1 dependent (.package-only, requires xml-injector)
        self._add_dir_mod(
            "trait-framework",
            {"trait_framework.package": b"fw"},
            requires=["xml-injector"],
        )
        # 3. Hop-2 transitive dependent (.package-only, requires trait-framework)
        self._add_dir_mod(
            "cozy-traits",
            {"cozy_traits.package": b"traits"},
            requires=["trait-framework"],
        )
        # 4. Mutual dependency cycle on top of cozy-traits (verifies BFS cycle safety!)
        self._add_dir_mod("cycle-a", {"a.package": b"a"}, requires=["cozy-traits", "cycle-b"])
        self._add_dir_mod("cycle-b", {"b.package": b"b"}, requires=["cycle-a"])
        # 5. Pure CC hair (.package-only, no dependencies) -> MUST remain enabled!
        self._add_dir_mod("alpha-hair", {"alpha_hair.package": b"hair"})

        tc = self.game_dir / "localthumbcache.package"
        tc.write_bytes(b"old-cache")
        (self.game_dir / "Options.ini").write_text(
            "[options]\nmodsdisabled = 1\nscriptmodsenabled = 0\n",
            encoding="utf-8",
        )

        # Dry-run preview must detect all 5 affected mods without mutating anything!
        preview = run_patch_day_safe_mode(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            game_data_dir=self.game_dir,
            dry_run=True,
        )
        self.assertEqual([i.slug for i in preview.script_mods], ["xml-injector"])
        self.assertEqual(
            {i.slug for i in preview.cascade_dependents},
            {"trait-framework", "cozy-traits", "cycle-a", "cycle-b"},
        )
        self.assertEqual(preview.kept_cc_count, 1)
        self.assertTrue(self.db.get_mod("xml-injector").enabled)

        # Live execution via CLI `llamapkg patch-day --enable-options-ini --json`
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(["patch-day", "--enable-options-ini", "--json"])
        self.assertEqual(code, 0, msg=err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["summary"]["total_disabled"], 5)
        self.assertEqual(payload["summary"]["kept_cc_count"], 1)
        self.assertEqual(payload["saved_profile_name"], "pre-patch-day")
        self.assertIsNotNone(payload["save_backup_id"])
        self.assertTrue(payload["cache_cleared"])

        # Whole script mod (BOTH .ts4script AND companion .package) unlinked from Mods/!
        self.assertFalse((self.mods_dir / "xml-injector" / "xml_injector.ts4script").exists())
        self.assertFalse((self.mods_dir / "xml-injector" / "xml_injector_tuning.package").exists())
        # All transitive dependents disabled!
        for slug in ("xml-injector", "trait-framework", "cozy-traits", "cycle-a", "cycle-b"):
            m = self.db.get_mod(slug)
            assert m is not None
            self.assertFalse(m.enabled, msg=f"{slug} should be disabled")
        # Pure CC hair remains enabled!
        hair = self.db.get_mod("alpha-hair")
        assert hair is not None
        self.assertTrue(hair.enabled)
        self.assertTrue((self.mods_dir / "alpha-hair" / "alpha_hair.package").is_symlink())
        # Cache cleared and Options.ini re-enabled!
        self.assertFalse(tc.exists())
        opt_text = (self.game_dir / "Options.ini").read_text(encoding="utf-8")
        self.assertIn("modsdisabled = 0", opt_text)
        self.assertIn("scriptmodsenabled = 1", opt_text)

        # One-click restore via saved `pre-patch-day` profile brings all 6 mods right back!
        use_profile(
            name="pre-patch-day",
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            game_data_dir=self.game_dir,
        )
        self.assertEqual(len(self.db.list_mods(enabled=True)), 6)

        # CLI `llamapkg disable xml-injector --cascade --json` cascades transitively too!
        out2, err2 = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                code2 = cli_main(["disable", "xml-injector", "--cascade", "--json"])
        self.assertEqual(code2, 0, msg=err2.getvalue())
        casc_payload = json.loads(out2.getvalue())
        disabled_slugs = {entry["slug"] for entry in casc_payload["mods"]}
        self.assertEqual(
            disabled_slugs,
            {"xml-injector", "trait-framework", "cozy-traits", "cycle-a", "cycle-b"},
        )
        self.assertTrue(self.db.get_mod("alpha-hair").enabled)

    def test_fix_options_ini_appends_missing_keys_and_handles_missing_file(self) -> None:
        ok_missing, _ = fix_options_ini_mods(self.game_dir)
        self.assertFalse(ok_missing)
        opt = self.game_dir / "Options.ini"
        opt.write_text("[options]\nfullscreen = 1\n", encoding="utf-8")
        ok_set, _ = fix_options_ini_mods(self.game_dir)
        self.assertTrue(ok_set)
        text = opt.read_text(encoding="utf-8")
        self.assertIn("modsdisabled = 0", text)
        self.assertIn("scriptmodsenabled = 1", text)


if __name__ == "__main__":
    unittest.main()
