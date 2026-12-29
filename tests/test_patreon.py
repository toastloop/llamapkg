# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Patreon URL parsing, RSS/Atom & API v2 checks, DB migration, and CLI workflows."""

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
from urllib import error as urllib_error
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import PatreonConfig
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.providers.patreon import (
    PatreonProvider,
    derive_file_pattern,
    infer_version_from_filename,
    parse_feed_xml,
    parse_patreon_url,
)


class _FakeHTTPResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        reason: str = "OK",
        content_type: str = "application/xml",
    ) -> None:
        self._buf = io.BytesIO(body)
        self.status = status
        self.reason = reason
        self.headers = Message()
        self.headers["Content-Type"] = content_type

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


class TestPatreonHelpersAndProvider(unittest.TestCase):
    def test_parse_patreon_url_variants(self) -> None:
        c1 = parse_patreon_url("https://www.patreon.com/twistedmexi/posts")
        self.assertEqual(c1.kind, "creator")
        self.assertEqual(c1.source_id, "twistedmexi")
        self.assertEqual(c1.url, "https://www.patreon.com/twistedmexi")

        c2 = parse_patreon_url("https://www.patreon.com/c/Lumpinou/posts")
        self.assertEqual(c2.kind, "creator")
        self.assertEqual(c2.source_id, "lumpinou")
        self.assertEqual(c2.url, "https://www.patreon.com/c/Lumpinou")

        p1 = parse_patreon_url("https://www.patreon.com/posts/better-buildbuy-987654")
        self.assertEqual(p1.kind, "post")
        self.assertEqual(p1.post_id, "987654")
        self.assertEqual(p1.source_id, "post:987654")

        u1 = parse_patreon_url("https://www.patreon.com/user?u=4242")
        self.assertEqual(u1.kind, "user")
        self.assertEqual(u1.source_id, "user:4242")

        with self.assertRaises(ValueError):
            parse_patreon_url("https://example.com/not-patreon")

    def test_pattern_derivation_and_version_inference(self) -> None:
        self.assertEqual(derive_file_pattern("Lumpinou_RPO_v2.95.zip", "rpo"), "*lumpinou*rpo*")
        self.assertEqual(
            derive_file_pattern("TwistedMexi_BBB_3.2.1 (1).zip", "bbb"),
            "*twistedmexi*bbb*",
        )
        self.assertEqual(infer_version_from_filename("Lumpinou_RPO_v2.95.zip"), "v2.95")
        self.assertEqual(infer_version_from_filename("MCCC_2026_05_01.zip"), "2026.05.01")

    def test_parse_rss_and_atom_feeds(self) -> None:
        rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <title>Lumpinou</title>
          <item>
            <title>RPO Collection v2.96 Public Release</title>
            <link>https://www.patreon.com/posts/rpo-collection-v296-112233</link>
            <guid>https://www.patreon.com/posts/rpo-collection-v296-112233</guid>
            <pubDate>Tue, 05 May 2026 12:00:00 GMT</pubDate>
          </item>
        </channel></rss>
        """
        rss_posts = parse_feed_xml(rss)
        self.assertEqual(len(rss_posts), 1)
        self.assertEqual(rss_posts[0].post_id, "112233")
        self.assertIn("v2.96", rss_posts[0].title)

        atom = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Creator Feed</title>
          <entry>
            <id>tag:patreon,2026:post/445566</id>
            <title>Better BuildBuy v3.3</title>
            <link rel="alternate" href="https://www.patreon.com/posts/bbb-445566"/>
            <updated>2026-06-01T10:00:00Z</updated>
          </entry>
        </feed>
        """
        atom_posts = parse_feed_xml(atom)
        self.assertEqual(len(atom_posts), 1)
        self.assertEqual(atom_posts[0].post_id, "445566")
        self.assertEqual(atom_posts[0].url, "https://www.patreon.com/posts/bbb-445566")

    def test_patreon_url_host_validation_and_linear_pattern_stripping(self) -> None:
        from llamapkg.providers.patreon import _is_patreon_url

        self.assertTrue(_is_patreon_url("https://www.patreon.com/c/lumpinou"))
        self.assertTrue(_is_patreon_url("https://patreon.com/posts/12345"))
        self.assertFalse(_is_patreon_url("https://evil.example/patreon.com/c/lumpinou"))
        self.assertFalse(_is_patreon_url("https://notpatreon.com/c/lumpinou"))

        # Pathological input that previously triggered exponential backtracking must run linearly.
        adversarial = "\t9" + ("-9" * 2000) + "!.zip"
        pat = derive_file_pattern(adversarial, "safe-slug")
        self.assertTrue(pat.startswith("*") and pat.endswith("*"))

    def test_check_api_modes_and_cloudflare_detection(self) -> None:
        # Without token: ready in browser-handoff + RSS mode.
        no_tok = PatreonProvider(PatreonConfig(access_token=None))
        diag = no_tok.check_api()
        self.assertTrue(diag.ok)
        self.assertIn("browser-handoff", diag.diagnosis)

        # With token & 200 OK: verifies identity and masks Bearer token.
        with_tok = PatreonProvider(PatreonConfig(access_token="secret-patreon-token-9876"))
        ok_body = json.dumps(
            {"data": {"id": "1", "attributes": {"full_name": "Matt Simmer", "vanity": "matt"}}}
        ).encode()
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(ok_body, content_type="application/json"),
        ):
            diag_ok = with_tok.check_api()
        self.assertTrue(diag_ok.ok)
        self.assertIn("Matt Simmer", diag_ok.diagnosis)
        self.assertNotIn("secret-patreon-token-9876", diag_ok.request_headers.get("Authorization", ""))

        # Cloudflare 403 is diagnosed transparently without bypassing.
        hdrs = Message()
        hdrs["Server"] = "cloudflare"
        hdrs["cf-mitigated"] = "challenge"
        hdrs["Content-Type"] = "text/html"
        cf_err = urllib_error.HTTPError(
            url="https://www.patreon.com/api/oauth2/v2/identity",
            code=403,
            msg="Forbidden",
            hdrs=hdrs,
            fp=io.BytesIO(b"<html>Just a moment...</html>"),
        )
        with mock.patch("urllib.request.urlopen", side_effect=cf_err):
            diag_cf = with_tok.check_api()
        self.assertFalse(diag_cf.ok)
        self.assertIn("Cloudflare", diag_cf.diagnosis)

    def test_v1_database_migrates_cleanly_to_v2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                INSERT INTO schema_migrations VALUES (1, '2026-01-01T00:00:00+00:00');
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
                    staging_path TEXT NOT NULL,
                    deploy_mode TEXT NOT NULL DEFAULT 'symlink',
                    archive_sha256 TEXT,
                    installed_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    notes TEXT
                );
                INSERT INTO mods (slug, name, version, enabled, source_provider, staging_path, deploy_mode, installed_at, updated_at)
                VALUES ('legacy-mod', 'Legacy Mod', '1.0', 1, 'local', 'legacy-mod', 'symlink', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
                """
            )
            conn.commit()
            conn.close()

            db = Database(db_path)
            mod = db.get_mod("legacy-mod")
            self.assertIsNotNone(mod)
            assert mod is not None
            self.assertEqual(mod.source_meta, {})


class TestPatreonCLIEndToEnd(unittest.TestCase):
    def _run_cli(self, argv: list[str], env_overrides: dict[str, str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_patreon_add_feed_update_open_and_link_import_downloads(self) -> None:
        v1_bytes = _zip_bytes({"RPO/sub/rpo_core.ts4script": b"rpo-v295"})
        v2_bytes = _zip_bytes({"RPO/sub/rpo_core.ts4script": b"rpo-v296"})
        mccc_v1 = _zip_bytes({"mc_cmd_center.package": b"mccc-v1"})
        mccc_v2 = _zip_bytes({"mc_cmd_center.package": b"mccc-v2"})

        feed_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <title>Lumpinou</title>
          <item>
            <title>Weekly WIP Poll (unrelated)</title>
            <link>https://www.patreon.com/posts/weekly-poll-999999</link>
            <pubDate>Wed, 06 May 2026 12:00:00 GMT</pubDate>
          </item>
          <item>
            <title>RPO Collection v2.96 Update</title>
            <link>https://www.patreon.com/posts/rpo-collection-v296-888888</link>
            <pubDate>Tue, 05 May 2026 12:00:00 GMT</pubDate>
          </item>
        </channel></rss>
        """.encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            browser_dl = root / "Downloads"
            browser_dl.mkdir()

            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
                "LLAMAPKG_BROWSER_DOWNLOADS_DIR": str(browser_dl),
            }

            # 1. `api check patreon` succeeds in browser-handoff/RSS mode.
            code, out, err = self._run_cli(["api", "check", "patreon"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("browser-handoff", out)

            # 2. Add a Patreon mod with feed URL + post filter.
            v1_path = browser_dl / "Lumpinou_RPO_v2.95.zip"
            v1_path.write_bytes(v1_bytes)
            code, out, err = self._run_cli(
                [
                    "add",
                    str(v1_path),
                    "--name",
                    "rpo",
                    "--patreon-url",
                    "https://www.patreon.com/c/lumpinou",
                    "--feed-url",
                    "https://feeds.example/lumpinou.xml",
                    "--post-filter",
                    "RPO",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("[patreon] linked", out)
            self.assertEqual((mods_dir / "rpo" / "rpo_core.ts4script").read_bytes(), b"rpo-v295")

            # 3. `update --check-only` detects post 888888 (ignoring unrelated poll 999999).
            with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(feed_xml)):
                code, out, err = self._run_cli(["update", "rpo", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            chk = json.loads(out)["updates"][0]
            self.assertTrue(chk["update_available"])
            self.assertEqual(chk["latest_file"]["file_id"], "888888")
            self.assertEqual(
                chk["manual_download_url"],
                "https://www.patreon.com/posts/rpo-collection-v296-888888",
            )

            # 4. `update rpo --open` ignores old v2.95 zip (same SHA-256), opens post URL,
            #    waits for v2.96 zip, upgrades cleanly, and records new post ID + version!
            opened_urls: list[str] = []

            def fake_open(url: str) -> tuple[bool, str]:
                opened_urls.append(url)
                (browser_dl / "Lumpinou_RPO_v2.96.zip").write_bytes(v2_bytes)
                return True, f"Opened {url}"

            with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(feed_xml)):
                with mock.patch("llamapkg.cli.open_in_browser", side_effect=fake_open):
                    code, out, err = self._run_cli(
                        ["update", "rpo", "--open", "--wait-timeout", "5"], env
                    )
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(
                opened_urls,
                ["https://www.patreon.com/posts/rpo-collection-v296-888888"],
            )
            self.assertIn("v2.96", out)
            self.assertEqual((mods_dir / "rpo" / "rpo_core.ts4script").read_bytes(), b"rpo-v296")

            # Re-checking feed now reports up-to-date!
            with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(feed_xml)):
                code, out, err = self._run_cli(["update", "rpo", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertFalse(json.loads(out)["updates"][0]["update_available"])

            # 5. Add a plain local mod, then `link` it to Patreon bookmark-only,
            #    drop a new zip in Downloads, and import via `import-downloads`.
            mccc_path = browser_dl / "McCmdCenter_2026_1_0.zip"
            mccc_path.write_bytes(mccc_v1)
            code, _, err = self._run_cli(["add", str(mccc_path), "--name", "mccc"], env)
            self.assertEqual(code, 0, msg=err)

            code, out, err = self._run_cli(
                [
                    "link",
                    "mccc",
                    "--patreon-url",
                    "https://www.patreon.com/deaderpool",
                    "--file-pattern",
                    "*McCmdCenter*",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("Linked mccc -> patreon", out)

            # Before dropping v2, `import-downloads` must ignore v1 (same SHA-256).
            code, out, err = self._run_cli(["import-downloads", "mccc", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(json.loads(out)["imported_count"], 0)

            # Drop v2 into Downloads -> `import-downloads` upgrades cleanly!
            (browser_dl / "McCmdCenter_2026_2_0.zip").write_bytes(mccc_v2)
            code, out, err = self._run_cli(["import-downloads", "mccc", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            res = json.loads(out)
            self.assertEqual(res["imported_count"], 1)
            self.assertEqual(res["results"][0]["version"], "2026.2.0")
            self.assertEqual((mods_dir / "mccc" / "mc_cmd_center.package").read_bytes(), b"mccc-v2")


if __name__ == "__main__":
    unittest.main()
