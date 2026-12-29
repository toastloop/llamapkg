# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for mod categories: tagging, filtering, toggling, bisect --keep-category, and migration."""

from __future__ import annotations

import contextlib
from email.message import Message
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG


class _FakeHTTPResponse:
    def __init__(self, body: bytes, *, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(body)
        self.status = 200
        self.reason = "OK"
        self.headers = Message()
        for k, v in (headers or {"Content-Type": "application/json"}).items():
            self.headers[k] = v

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestCategories(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.game_dir = self.root / "The Sims 4"
        self.mods_dir = self.game_dir / "Mods"
        self.mods_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        self.env = {
            "LLAMAPKG_CONFIG_DIR": str(self.root / "cfg"),
            "LLAMAPKG_DATA_DIR": str(self.root / "data"),
            "LLAMAPKG_CACHE_DIR": str(self.root / "cache"),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
            "CURSEFORGE_API_KEY": "$2a$10$testkey1234567890",
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def _add_dummy(self, slug: str, category: str | None = None) -> None:
        p = self.root / f"{slug}.package"
        p.write_bytes(f"bytes-{slug}".encode("utf-8"))
        cmd = ["add", str(p), "--name", slug]
        if category:
            cmd.extend(["-c", category])
        code, _, err = self._run_cli(cmd)
        self.assertEqual(code, 0, msg=err)

    def test_category_set_clear_list_filter_and_toggle(self) -> None:
        self._add_dummy("xml-injector", "library")
        self._add_dummy("mccc", "utility")
        self._add_dummy("lag-fix", "Bug Fix")  # normalizes to `bug-fix`
        self._add_dummy("rpo", "gameplay")
        self._add_dummy("random-hair")  # uncategorized

        # Bulk-tag custom category, then clear.
        code, _, err = self._run_cli(["category", "set", "cas", "random-hair"])
        self.assertEqual(code, 0, msg=err)

        code, out, err = self._run_cli(["category", "list", "--json"])
        self.assertEqual(code, 0, msg=err)
        counts = json.loads(out)["counts"]
        self.assertEqual(counts["bug-fix"], 1)
        self.assertEqual(counts["library"], 1)
        self.assertEqual(counts["cas"], 1)

        # Filter list by category.
        code, out, err = self._run_cli(["list", "-c", "Bug Fix", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual([m["slug"] for m in json.loads(out)["mods"]], ["lag-fix"])

        # Clear category and filter by `uncategorized`.
        code, _, err = self._run_cli(["category", "clear", "random-hair"])
        self.assertEqual(code, 0, msg=err)
        code, out, err = self._run_cli(["list", "-c", "uncategorized", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual([m["slug"] for m in json.loads(out)["mods"]], ["random-hair"])

        # Bulk disable/enable by category!
        code, out, err = self._run_cli(["disable", "-c", "gameplay", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual([m["slug"] for m in json.loads(out)["mods"]], ["rpo"])
        self.assertFalse((self.mods_dir / "rpo" / "rpo.package").exists())
        self.assertTrue((self.mods_dir / "mccc" / "mccc.package").is_symlink())

        code, out, err = self._run_cli(["enable", "-c", "gameplay", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertTrue((self.mods_dir / "rpo" / "rpo.package").is_symlink())

        # Re-adding with --replace preserves existing category if -c omitted!
        p2 = self.root / "mccc_v2.package"
        p2.write_bytes(b"v2-bytes")
        code, _, err = self._run_cli(["add", str(p2), "--name", "mccc", "--replace"])
        self.assertEqual(code, 0, msg=err)
        code, out, _ = self._run_cli(["info", "mccc", "--json"])
        self.assertEqual(json.loads(out)["category"], "utility")

    def test_bisect_keep_category_keeps_all_libraries_enabled(self) -> None:
        self._add_dummy("xml-injector", "library")
        self._add_dummy("lot51-core", "library")
        self._add_dummy("mod-a", "gameplay")
        self._add_dummy("mod-b", "gameplay")
        self._add_dummy("mod-c", "bug-fix")

        code, out, err = self._run_cli(
            ["bisect", "start", "--keep-category", "library", "--json"]
        )
        self.assertEqual(code, 0, msg=err)
        state = json.loads(out)["state"]
        self.assertEqual(set(state["keep_enabled"]), {"xml-injector", "lot51-core"})
        self.assertEqual(set(state["suspects"]), {"mod-a", "mod-b", "mod-c"})
        self.assertTrue((self.mods_dir / "xml-injector" / "xml-injector.package").is_symlink())
        self.assertTrue((self.mods_dir / "lot51-core" / "lot51-core.package").is_symlink())

    def test_curseforge_auto_category_and_lockfile_preservation(self) -> None:
        cf_zip = _zip_bytes({"bbb.package": b"bbb-data"})

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url.endswith("/v1/mods/8080"):
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": {
                                "id": 8080,
                                "slug": "better-buildbuy",
                                "name": "Better BuildBuy",
                                "allowModDistribution": True,
                                "categories": [{"id": 1, "name": "Build/Buy", "slug": "build-buy"}],
                                "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/better-buildbuy"},
                            }
                        }
                    ).encode()
                )
            if "/v1/mods/8080/files" in url:
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": 7001,
                                    "displayName": "v3.0",
                                    "fileName": "bbb.zip",
                                    "downloadUrl": "https://edge.forgecdn.net/bbb.zip",
                                    "isAvailable": True,
                                }
                            ]
                        }
                    ).encode()
                )
            if url == "https://edge.forgecdn.net/bbb.zip":
                return _FakeHTTPResponse(cf_zip, headers={"Content-Type": "application/zip"})
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            code, _, err = self._run_cli(["install", "8080"])
            self.assertEqual(code, 0, msg=err)
            code, out, _ = self._run_cli(["info", "better-buildbuy", "--json"])
            self.assertEqual(json.loads(out)["category"], "build-buy")

            # Export lockfile includes category cleanly.
            lock_path = self.root / "lock.json"
            code, _, err = self._run_cli(["export", "-o", str(lock_path)])
            self.assertEqual(code, 0, msg=err)
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(lock_data["mods"][0]["category"], "build-buy")

    def test_v2_database_migrates_cleanly_to_v3(self) -> None:
        db_path = self.root / "v2.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
            INSERT INTO schema_migrations VALUES (2, '2026-01-01T00:00:00+00:00');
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
                staging_path TEXT NOT NULL,
                deploy_mode TEXT NOT NULL DEFAULT 'symlink',
                archive_sha256 TEXT,
                installed_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                notes TEXT
            );
            INSERT INTO mods (slug, name, version, enabled, source_provider, staging_path, deploy_mode, installed_at, updated_at)
            VALUES ('old-mod', 'Old Mod', '1.0', 1, 'local', 'old-mod', 'symlink', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            """
        )
        conn.commit()
        conn.close()

        db = Database(db_path)
        mod = db.get_mod("old-mod")
        self.assertIsNotNone(mod)
        assert mod is not None
        self.assertIsNone(mod.category)
        updated = db.set_category("old-mod", "bug-fix")
        assert updated is not None
        self.assertEqual(updated.category, "bug-fix")
        self.assertEqual(updated.categories, ["bug-fix"])

    def test_v3_database_migrates_cleanly_to_v4_with_categories_backfill(self) -> None:
        db_path = self.root / "v3.db"
        conn = sqlite3.connect(db_path)
        conn.executescript(
            """
            CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
            INSERT INTO schema_migrations VALUES (3, '2026-01-01T00:00:00+00:00');
            CREATE TABLE mods (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                category TEXT,
                enabled INTEGER NOT NULL DEFAULT 1,
                source_provider TEXT NOT NULL DEFAULT 'local',
                source_id TEXT,
                source_file_id TEXT,
                source_url TEXT,
                source_meta TEXT,
                staging_path TEXT NOT NULL,
                deploy_mode TEXT NOT NULL DEFAULT 'symlink',
                archive_sha256 TEXT,
                installed_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                notes TEXT
            );
            INSERT INTO mods (slug, name, version, category, enabled, source_provider, staging_path, deploy_mode, installed_at, updated_at)
            VALUES ('v3-mod', 'V3 Mod', '1.0', 'utility', 1, 'local', 'v3-mod', 'symlink', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            """
        )
        conn.commit()
        conn.close()

        db = Database(db_path)
        mod = db.get_mod("v3-mod")
        self.assertIsNotNone(mod)
        assert mod is not None
        self.assertEqual(mod.category, "utility")
        self.assertEqual(mod.categories, ["utility"])

        updated = db.add_categories("v3-mod", ["bug-fix", "custom-tag"])
        assert updated is not None
        self.assertEqual(updated.categories, ["bug-fix", "custom-tag", "utility"])
        self.assertEqual(updated.category, "bug-fix")

    def test_multi_category_cli_add_remove_filter_bisect_and_curseforge(self) -> None:
        # Comma-separated on `add`
        p1 = self.root / "mccc.package"
        p1.write_bytes(b"mccc")
        code, _, err = self._run_cli(["add", str(p1), "--name", "mccc", "-c", "utility,gameplay"])
        self.assertEqual(code, 0, msg=err)

        # Repeated `-c` flags on `add`
        p2 = self.root / "xml-inj.package"
        p2.write_bytes(b"xml")
        code, _, err = self._run_cli(
            ["add", str(p2), "--name", "xml-injector", "-c", "library", "-c", "utility"]
        )
        self.assertEqual(code, 0, msg=err)

        # Plain gameplay mod
        self._add_dummy("rpo", "gameplay")

        # Add & remove individual categories
        code, _, err = self._run_cli(["category", "add", "bug-fix,ui", "mccc"])
        self.assertEqual(code, 0, msg=err)
        code, out, _ = self._run_cli(["info", "mccc", "--json"])
        self.assertEqual(json.loads(out)["categories"], ["bug-fix", "gameplay", "ui", "utility"])

        code, _, err = self._run_cli(["category", "remove", "ui", "mccc"])
        self.assertEqual(code, 0, msg=err)
        code, out, _ = self._run_cli(["info", "mccc", "--json"])
        self.assertEqual(json.loads(out)["categories"], ["bug-fix", "gameplay", "utility"])

        # Filtering matches any assigned category
        code, out, _ = self._run_cli(["list", "-c", "utility", "--json"])
        self.assertEqual({m["slug"] for m in json.loads(out)["mods"]}, {"mccc", "xml-injector"})

        # Disable/enable by one of a mod's multiple categories
        code, out, err = self._run_cli(["disable", "-c", "bug-fix", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual([m["slug"] for m in json.loads(out)["mods"]], ["mccc"])
        code, _, err = self._run_cli(["enable", "-c", "bug-fix"])
        self.assertEqual(code, 0, msg=err)

        # Bisect --keep-category matches multi-category mod (`xml-injector` has library + utility)
        code, out, err = self._run_cli(["bisect", "start", "--keep-category", "library", "--json"])
        self.assertEqual(code, 0, msg=err)
        state = json.loads(out)["state"]
        self.assertEqual(state["keep_enabled"], ["xml-injector"])
        self.assertEqual(set(state["suspects"]), {"mccc", "rpo"})
        self._run_cli(["bisect", "reset"])

        # CurseForge multiple categories map into `categories` list & lockfile
        cf_zip = _zip_bytes({"multi.package": b"multi-data"})

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url.endswith("/v1/mods/9090"):
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": {
                                "id": 9090,
                                "slug": "multi-cat-mod",
                                "name": "Multi Cat Mod",
                                "allowModDistribution": True,
                                "categories": [
                                    {"id": 1, "name": "Build/Buy", "slug": "build-buy"},
                                    {"id": 2, "name": "Gameplay", "slug": "gameplay"},
                                ],
                                "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/multi-cat-mod"},
                            }
                        }
                    ).encode()
                )
            if "/v1/mods/9090/files" in url:
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": 9001,
                                    "displayName": "v1.0",
                                    "fileName": "multi.zip",
                                    "downloadUrl": "https://edge.forgecdn.net/multi.zip",
                                    "isAvailable": True,
                                }
                            ]
                        }
                    ).encode()
                )
            if url == "https://edge.forgecdn.net/multi.zip":
                return _FakeHTTPResponse(cf_zip, headers={"Content-Type": "application/zip"})
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            code, _, err = self._run_cli(["install", "9090"])
            self.assertEqual(code, 0, msg=err)
            code, out, _ = self._run_cli(["info", "multi-cat-mod", "--json"])
            self.assertEqual(json.loads(out)["categories"], ["build-buy", "gameplay"])

            lock_path = self.root / "multi-lock.json"
            code, _, err = self._run_cli(["export", "-o", str(lock_path)])
            self.assertEqual(code, 0, msg=err)
            entries = {m["slug"]: m for m in json.loads(lock_path.read_text(encoding="utf-8"))["mods"]}
            self.assertEqual(entries["multi-cat-mod"]["categories"], ["build-buy", "gameplay"])
            self.assertEqual(entries["mccc"]["categories"], ["bug-fix", "gameplay", "utility"])


if __name__ == "__main__":
    unittest.main()
