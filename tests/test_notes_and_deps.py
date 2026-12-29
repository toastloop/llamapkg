# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Mod Notes, Library Dependency Guardrails, Doctor checks, and CLI `meta`."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths, set_config_value
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import ModManager
from llamapkg.trash import restore_trash_item
from llamapkg.ui.controller import LlamaPkgController


class TestModNotesAndDependencies(unittest.TestCase):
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

    def test_notes_dependencies_guardrails_doctor_trash_and_cli_meta(self) -> None:
        lib_pkg = self.root / "xml_injector.package"
        lib_pkg.write_bytes(b"xml-lib")
        self.manager.add(lib_pkg, slug="xml-injector", category="library")

        mod_pkg = self.root / "rpo_core.package"
        mod_pkg.write_bytes(b"rpo-pkg")
        self.manager.add(
            mod_pkg,
            slug="rpo",
            category="gameplay",
            notes="Keep updated after every major patch",
            requires=["xml-injector", "rpo"],  # self-dependency ignored automatically
        )

        rec = self.db.get_mod("rpo")
        assert rec is not None
        self.assertEqual(rec.requires, ["xml-injector"])
        self.assertEqual(rec.notes, "Keep updated after every major patch")

        # Upgrade via --replace preserves notes and requires automatically!
        mod_pkg_v2 = self.root / "rpo_core_v2.package"
        mod_pkg_v2.write_bytes(b"rpo-pkg-v2")
        self.manager.add(mod_pkg_v2, slug="rpo", replace=True)
        upgraded = self.db.get_mod("rpo")
        assert upgraded is not None
        self.assertEqual(upgraded.requires, ["xml-injector"])
        self.assertEqual(upgraded.notes, "Keep updated after every major patch")

        ctrl = LlamaPkgController(
            paths=self.paths, config=self.config, explicit_mods_dir=self.mods_dir
        )

        # Disabling `xml-injector` while `rpo` is enabled emits a guardrail warning!
        ctrl.toggle_mod("xml-injector")
        self.assertIsNotNone(ctrl.last_dependency_warning)
        assert ctrl.last_dependency_warning is not None
        self.assertIn("rpo", ctrl.last_dependency_warning)

        # Doctor flags MISSING_DEPENDENCY for `rpo` while `xml-injector` is disabled!
        doc = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
        )
        self.assertIn("MISSING_DEPENDENCY", {f.code for f in doc.findings})

        # Toggling `rpo` off then back on warns about disabled `xml-injector`!
        ctrl.toggle_mod("rpo")
        ctrl.toggle_mod("rpo")
        self.assertIsNotNone(ctrl.last_dependency_warning)
        assert ctrl.last_dependency_warning is not None
        self.assertIn("xml-injector", ctrl.last_dependency_warning)

        # Re-enabling `xml-injector` clears the Doctor dependency warning!
        ctrl.toggle_mod("xml-injector")
        doc_ok = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
        )
        self.assertNotIn("MISSING_DEPENDENCY", {f.code for f in doc_ok.findings})

        # Mod inspection reports both `dependents` and `requires` cleanly.
        lib_info = ctrl.inspect_mod("xml-injector")
        self.assertEqual(lib_info.dependents, ["rpo"])

        # Search matches notes text!
        self.assertEqual([m.slug for m in ctrl.list_mods(search="major patch")], ["rpo"])

        # Trash + Restore preserves notes and requires!
        self.manager.remove("rpo")
        restore_trash_item(
            "rpo",
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )
        restored = self.db.get_mod("rpo")
        assert restored is not None
        self.assertEqual(restored.requires, ["xml-injector"])
        self.assertEqual(restored.notes, "Keep updated after every major patch")

        # CLI `llamapkg meta rpo --notes ... --requires ... --json`
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(
                    [
                        "meta",
                        "rpo",
                        "--notes",
                        "Verified on 1.114",
                        "--requires",
                        "xml-injector, lot51-core",
                        "--json",
                    ]
                )
        self.assertEqual(code, 0, msg=err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["mod"]["notes"], "Verified on 1.114")
        self.assertEqual(payload["mod"]["requires"], ["lot51-core", "xml-injector"])
        self.assertEqual(payload["missing_requires"], ["lot51-core"])

    def test_v4_database_migrates_cleanly_to_v5_with_requires_column(self) -> None:
        v4_db = self.root / "legacy_v4.db"
        conn = sqlite3.connect(v4_db)
        conn.executescript(
            """
            CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
            INSERT INTO schema_migrations VALUES (4, '2026-01-01T00:00:00+00:00');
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
                notes TEXT
            );
            CREATE TABLE mod_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mod_id INTEGER NOT NULL,
                rel_stage_path TEXT NOT NULL,
                rel_mods_path TEXT NOT NULL,
                file_type TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size_bytes INTEGER NOT NULL
            );
            INSERT INTO mods (slug, name, version, enabled, source_provider, staging_path, deploy_mode, installed_at, updated_at, notes)
            VALUES ('old-mod', 'Old Mod', '1.0', 1, 'local', 'old-mod', 'symlink', '2026-01-01', '2026-01-01', 'Legacy note');
            """
        )
        conn.commit()
        conn.close()

        migrated = Database(v4_db)
        mod = migrated.get_mod("old-mod")
        assert mod is not None
        self.assertEqual(mod.notes, "Legacy note")
        self.assertEqual(mod.requires, [])
        updated = migrated.update_mod_details("old-mod", requires="xml-injector")
        assert updated is not None
        self.assertEqual(updated.requires, ["xml-injector"])


if __name__ == "__main__":
    unittest.main()
