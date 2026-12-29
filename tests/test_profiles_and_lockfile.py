# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for mod profiles (`llamapkg profile`) and portable lockfile export/restore."""

from __future__ import annotations

import contextlib
from email.message import Message
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from llamapkg.bisect import bisect_start
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.profiles import (
    ProfileError,
    delete_profile,
    list_profiles,
    save_profile,
    use_profile,
)


class _FakeHTTPResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        reason: str = "OK",
        headers: dict[str, str] | None = None,
    ) -> None:
        self._buf = io.BytesIO(body)
        self.status = status
        self.reason = reason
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


class TestProfilesAndLockfile(unittest.TestCase):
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

    def _add_mod(self, slug: str, *, enabled: bool = True) -> None:
        pkg = self.root / f"{slug}.package"
        pkg.write_bytes(f"bytes-{slug}".encode("utf-8"))
        self.manager.add(pkg, slug=slug, enabled=enabled)

    def test_profile_save_use_list_delete_and_bisect_guard(self) -> None:
        self._add_mod("mccc", enabled=True)
        self._add_mod("realism", enabled=True)
        self._add_mod("builder", enabled=False)

        p_full = save_profile(
            paths=self.paths,
            db=self.db,
            name="Realism Pack",
            description="Daily play",
        )
        self.assertEqual(p_full.name, "realism-pack")
        self.assertEqual(p_full.enabled_mods, ["mccc", "realism"])

        p_vanilla = save_profile(paths=self.paths, db=self.db, name="vanilla", empty=True)
        self.assertEqual(p_vanilla.enabled_mods, [])
        self.assertEqual(len(list_profiles(self.paths)), 2)

        # Switch to vanilla -> disables mccc + realism and clears localthumbcache.package.
        thumb = self.game_dir / "localthumbcache.package"
        thumb.write_bytes(b"cache")
        res = use_profile(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            name="vanilla",
            game_data_dir=self.game_dir,
        )
        self.assertTrue(res.cache_cleared)
        self.assertFalse(thumb.exists())
        self.assertEqual(set(res.disabled_now), {"mccc", "realism"})
        self.assertEqual(self.db.list_mods(enabled=True), [])

        # Remove realism, then switch back to realism-pack -> warns about missing mod cleanly.
        self.manager.remove("realism")
        res_back = use_profile(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            name="realism-pack",
            game_data_dir=self.game_dir,
        )
        self.assertEqual(res_back.enabled_now, ["mccc"])
        self.assertEqual(res_back.missing_mods, ["realism"])

        # Guardrail: cannot switch profiles during an active bisect session.
        self.manager.enable("builder")
        bisect_start(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )
        with self.assertRaises(ProfileError):
            use_profile(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
                name="vanilla",
            )

        deleted = delete_profile(self.paths, "vanilla")
        self.assertEqual(deleted, "vanilla")
        self.assertEqual([p.name for p in list_profiles(self.paths)], ["realism-pack"])

    def test_cross_machine_export_and_restore_cli(self) -> None:
        cf_zip = _zip_bytes({"cf_mod.package": b"cf-data"})
        web_zip = _zip_bytes({"web_mod.ts4script": b"web-data"})
        pt_zip = _zip_bytes({"patreon_mod.package": b"pt-data"})
        local_zip = _zip_bytes({"local_only.package": b"local-data"})

        # Set up Machine A and export lockfile.
        mach_a = self.root / "machine_a"
        mods_a = mach_a / "The Sims 4" / "Mods"
        mods_a.mkdir(parents=True)
        (mods_a / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        env_a = {
            "LLAMAPKG_CONFIG_DIR": str(mach_a / "cfg"),
            "LLAMAPKG_DATA_DIR": str(mach_a / "data"),
            "LLAMAPKG_CACHE_DIR": str(mach_a / "cache"),
            "LLAMAPKG_MODS_DIR": str(mods_a),
            "CURSEFORGE_API_KEY": "$2a$10$supersecretkeyshouldneverexport",
        }

        def run_cli(argv: list[str], env: dict[str, str]) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli_main(argv)
            return code, out.getvalue(), err.getvalue()

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url.endswith("/v1/mods/5050"):
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": {
                                "id": 5050,
                                "slug": "cf-mod",
                                "name": "CF Mod",
                                "allowModDistribution": True,
                                "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/cf-mod"},
                            }
                        }
                    ).encode()
                )
            if "/v1/mods/5050/files" in url:
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": 9009,
                                    "displayName": "v1.5",
                                    "fileName": "cf_mod.zip",
                                    "downloadUrl": "https://edge.forgecdn.net/cf_mod.zip",
                                    "isAvailable": True,
                                }
                            ]
                        }
                    ).encode()
                )
            if url == "https://edge.forgecdn.net/cf_mod.zip":
                return _FakeHTTPResponse(cf_zip, headers={"Content-Type": "application/zip"})
            if url == "https://creator.example/web_mod_v1.0.zip":
                return _FakeHTTPResponse(
                    web_zip,
                    headers={"Content-Type": "application/zip", "ETag": '"w1"'},
                )
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            # Install 4 diverse mods on Machine A:
            # 1) CurseForge (disabled!), 2) Direct Web URL (enabled), 3) Patreon (enabled), 4) Local (enabled)
            code, _, err = run_cli(["install", "5050", "--disabled"], env_a)
            self.assertEqual(code, 0, msg=err)
            code, _, err = run_cli(
                ["install", "https://creator.example/web_mod_v1.0.zip", "--name", "web-mod"],
                env_a,
            )
            self.assertEqual(code, 0, msg=err)

            pt_file = mach_a / "Creator_PatreonMod_v1.0.zip"
            pt_file.write_bytes(pt_zip)
            code, _, err = run_cli(
                [
                    "add",
                    str(pt_file),
                    "--name",
                    "patreon-mod",
                    "--patreon-url",
                    "https://www.patreon.com/simcreator",
                    "--file-pattern",
                    "*PatreonMod*",
                ],
                env_a,
            )
            self.assertEqual(code, 0, msg=err)

            loc_file = mach_a / "local_only.zip"
            loc_file.write_bytes(local_zip)
            code, _, err = run_cli(["add", str(loc_file), "--name", "local-only"], env_a)
            self.assertEqual(code, 0, msg=err)

            # Save a profile and export lockfile.
            code, _, err = run_cli(["profile", "save", "deck-sync"], env_a)
            self.assertEqual(code, 0, msg=err)
            lock_path = self.root / "sims4-lock.json"
            code, _, err = run_cli(["export", "-o", str(lock_path)], env_a)
            self.assertEqual(code, 0, msg=err)

            # Verify lockfile contains ZERO secrets or local staging paths.
            lock_text = lock_path.read_text(encoding="utf-8")
            self.assertNotIn("supersecretkeyshouldneverexport", lock_text)
            self.assertNotIn(str(mach_a), lock_text)

            # Now set up fresh Machine B (e.g. Steam Deck) with Patreon zip already in Downloads.
            mach_b = self.root / "machine_b"
            mods_b = mach_b / "The Sims 4" / "Mods"
            mods_b.mkdir(parents=True)
            (mods_b / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            dl_b = mach_b / "Downloads"
            dl_b.mkdir()
            (dl_b / "Creator_PatreonMod_v1.0.zip").write_bytes(pt_zip)
            env_b = {
                "LLAMAPKG_CONFIG_DIR": str(mach_b / "cfg"),
                "LLAMAPKG_DATA_DIR": str(mach_b / "data"),
                "LLAMAPKG_CACHE_DIR": str(mach_b / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_b),
                "LLAMAPKG_BROWSER_DOWNLOADS_DIR": str(dl_b),
                "CURSEFORGE_API_KEY": "$2a$10$deckkey123456789",
            }

            # Dry run previews cleanly without modifying Machine B.
            code, out, err = run_cli(["restore", str(lock_path), "--dry-run", "--json"], env_b)
            self.assertEqual(code, 0, msg=err)
            dry_by_slug = {r["slug"]: r["status"] for r in json.loads(out)["results"]}
            self.assertEqual(dry_by_slug["cf-mod"], "would-install")
            self.assertEqual(dry_by_slug["web-mod"], "would-install")
            self.assertEqual(dry_by_slug["patreon-mod"], "would-install")
            self.assertEqual(dry_by_slug["local-only"], "manual-local")

            # Live restore on Machine B!
            code, out, err = run_cli(["restore", str(lock_path), "--json"], env_b)
            self.assertEqual(code, 0, msg=err)
            res_by_slug = {r["slug"]: r for r in json.loads(out)["results"]}
            self.assertEqual(res_by_slug["cf-mod"]["status"], "installed")
            self.assertFalse(res_by_slug["cf-mod"]["enabled"])
            self.assertEqual(res_by_slug["web-mod"]["status"], "installed")
            self.assertTrue(res_by_slug["web-mod"]["enabled"])
            self.assertEqual(res_by_slug["patreon-mod"]["status"], "installed")
            self.assertEqual(res_by_slug["local-only"]["status"], "manual-local")

            # Verify symlinks on Machine B match Machine A's exact enabled/disabled states!
            self.assertFalse((mods_b / "cf-mod" / "cf_mod.package").exists())
            self.assertTrue((mods_b / "web-mod" / "web_mod.ts4script").is_symlink())
            self.assertTrue((mods_b / "patreon-mod" / "patreon_mod.package").is_symlink())


if __name__ == "__main__":
    unittest.main()
