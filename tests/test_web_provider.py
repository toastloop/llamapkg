# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for custom website (`web`) provider: direct URLs, manifests, RSS, bookmarks, and CLI."""

from __future__ import annotations

import contextlib
from email.message import Message
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib import error as urllib_error
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import WebConfig
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.providers.base import ProviderError
from llamapkg.providers.web import (
    WebProvider,
    candidate_wordpress_feed_urls,
    derive_dropbox_direct_url,
    derive_github_releases_manifest,
    derive_tumblr_rss_url,
    detect_known_file_host,
    extract_html_feed_links,
    extract_html_page_metadata,
    parse_mts_url,
    parse_simfileshare_url,
    parse_tsr_url,
    parse_web_url,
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
        for k, v in (headers or {"Content-Type": "application/octet-stream"}).items():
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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestWebProviderHelpers(unittest.TestCase):
    def test_parse_web_url(self) -> None:
        page = parse_web_url("https://deaderpool-mccc.com/downloads.html")
        self.assertEqual(page.host, "deaderpool-mccc.com")
        self.assertFalse(page.is_direct_download)

        direct = parse_web_url("https://creator.example/files/MyMod_v1.2.zip")
        self.assertTrue(direct.is_direct_download)
        self.assertEqual(direct.suggested_filename, "MyMod_v1.2.zip")

        with self.assertRaises(ValueError):
            parse_web_url("ftp://example.com/mod.zip")

    def test_probe_url_reports_etag_and_cloudflare_transparently(self) -> None:
        provider = WebProvider(WebConfig())
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(
                b"",
                headers={"ETag": '"abc123"', "Content-Type": "application/zip"},
            ),
        ):
            diag = provider.probe_url("https://creator.example/mod.zip")
        self.assertTrue(diag.ok)
        self.assertIn('etag="abc123"', diag.diagnosis)

        hdrs = Message()
        hdrs["Server"] = "cloudflare"
        hdrs["cf-mitigated"] = "challenge"
        hdrs["Content-Type"] = "text/html"
        err = urllib_error.HTTPError(
            url="https://creator.example/",
            code=403,
            msg="Forbidden",
            hdrs=hdrs,
            fp=io.BytesIO(b"<html>Just a moment...</html>"),
        )
        with mock.patch("urllib.request.urlopen", side_effect=err):
            diag_cf = provider.probe_url("https://creator.example/")
        self.assertFalse(diag_cf.ok)
        self.assertIn("Cloudflare", diag_cf.diagnosis)

    def test_manifest_sha256_mismatch_is_rejected(self) -> None:
        provider = WebProvider(WebConfig())
        archive = _zip_bytes({"mod.package": b"unexpected-bytes"})
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "urllib.request.urlopen",
                return_value=_FakeHTTPResponse(
                    archive, headers={"Content-Type": "application/zip"}
                ),
            ):
                with self.assertRaises(ProviderError) as ctx:
                    provider.download_direct_url(
                        "https://creator.example/mod.zip",
                        dest_dir=Path(tmp),
                        expected_sha256="0" * 64,
                    )
            self.assertIn("SHA-256 verification failed", str(ctx.exception))


class TestWebCLIEndToEnd(unittest.TestCase):
    def _run_cli(self, argv: list[str], env_overrides: dict[str, str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_direct_url_install_and_etag_auto_update(self) -> None:
        v1 = _zip_bytes({"CoolMod/nested/cool.ts4script": b"cool-v1"})
        v2 = _zip_bytes({"CoolMod/nested/cool.ts4script": b"cool-v2"})
        state = {"version": 1}

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url == "https://creator.example/files/CoolMod_v1.0.zip":
                if state["version"] == 1:
                    return _FakeHTTPResponse(
                        b"" if req.get_method() == "HEAD" else v1,
                        headers={
                            "Content-Type": "application/zip",
                            "ETag": '"etag-v1"',
                            "Content-Disposition": 'attachment; filename="CoolMod_v1.0.zip"',
                        },
                    )
                return _FakeHTTPResponse(
                    b"" if req.get_method() == "HEAD" else v2,
                    headers={
                        "Content-Type": "application/zip",
                        "ETag": '"etag-v2"',
                        "Content-Disposition": 'attachment; filename="CoolMod_v2.0.zip"',
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                # Auto-selects `web` provider for https:// URL!
                code, out, err = self._run_cli(
                    ["install", "https://creator.example/files/CoolMod_v1.0.zip", "--name", "cool-mod"],
                    env,
                )
                self.assertEqual(code, 0, msg=err)
                self.assertIn("Installed cool-mod", out)
                deployed = mods_dir / "cool-mod" / "cool.ts4script"
                self.assertTrue(deployed.is_symlink())
                self.assertEqual(deployed.read_bytes(), b"cool-v1")

                # Unchanged ETag -> up-to-date.
                code, out, err = self._run_cli(["update", "cool-mod", "--check-only", "--json"], env)
                self.assertEqual(code, 0, msg=err)
                self.assertFalse(json.loads(out)["updates"][0]["update_available"])

                # Changed ETag -> downloads & upgrades automatically!
                state["version"] = 2
                code, out, err = self._run_cli(["update", "cool-mod"], env)
                self.assertEqual(code, 0, msg=err)
                self.assertIn("[updated] cool-mod", out)
                self.assertEqual(deployed.read_bytes(), b"cool-v2")

                # Subsequent check is up-to-date again with new ETag persisted.
                code, out, err = self._run_cli(["update", "cool-mod", "--check-only", "--json"], env)
                self.assertEqual(code, 0, msg=err)
                self.assertFalse(json.loads(out)["updates"][0]["update_available"])

    def test_github_manifest_auto_update_and_bookmark_import_downloads(self) -> None:
        gh_v1 = _zip_bytes({"gh_mod.package": b"gh-v1"})
        gh_v2 = _zip_bytes({"gh_mod.package": b"gh-v2"})
        site_v1 = _zip_bytes({"site_mod.package": b"site-v1"})
        site_v2 = _zip_bytes({"site_mod.package": b"site-v2"})

        gh_manifest = json.dumps(
            {
                "tag_name": "v2.1.0",
                "html_url": "https://github.com/simmer/awesome-mod/releases/tag/v2.1.0",
                "assets": [
                    {
                        "name": "AwesomeMod_v2.1.0.zip",
                        "browser_download_url": "https://github.com/simmer/awesome-mod/releases/download/v2.1.0/AwesomeMod_v2.1.0.zip",
                    }
                ],
            }
        ).encode("utf-8")

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url == "https://api.github.com/repos/simmer/awesome-mod/releases/latest":
                return _FakeHTTPResponse(gh_manifest, headers={"Content-Type": "application/json"})
            if url.endswith("AwesomeMod_v2.1.0.zip"):
                return _FakeHTTPResponse(gh_v2, headers={"Content-Type": "application/zip"})
            raise AssertionError(f"Unexpected URL: {url}")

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

            # 1. `api check web` works out of the box.
            code, out, err = self._run_cli(["api", "check", "web"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("Custom website provider ready", out)

            # 2. Add a GitHub Releases manifest-tracked mod and update automatically.
            gh_zip = browser_dl / "AwesomeMod_v1.0.0.zip"
            gh_zip.write_bytes(gh_v1)
            code, out, err = self._run_cli(
                [
                    "add",
                    str(gh_zip),
                    "--name",
                    "awesome-mod",
                    "--url",
                    "https://github.com/simmer/awesome-mod",
                    "--manifest-url",
                    "https://api.github.com/repos/simmer/awesome-mod/releases/latest",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertIn("[web] linked", out)

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "awesome-mod"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("v2.1.0", out)
            self.assertEqual((mods_dir / "awesome-mod" / "gh_mod.package").read_bytes(), b"gh-v2")

            # 3. Webpage bookmark-only custom site: `add --url` -> `--open` browser handoff -> `import-downloads`.
            site_zip_1 = browser_dl / "CreatorMod_v1.0.zip"
            site_zip_1.write_bytes(site_v1)
            code, _, err = self._run_cli(
                [
                    "add",
                    str(site_zip_1),
                    "--name",
                    "creator-mod",
                    "--url",
                    "https://creator-site.example/downloads",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)

            # Bookmark check-only reports manual website bookmark.
            code, out, err = self._run_cli(["update", "creator-mod", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(json.loads(out)["updates"][0]["status"], "bookmark")

            # Drop v2 into Downloads (v1 is still there, must be ignored via SHA-256!) and import.
            (browser_dl / "CreatorMod_v2.0.zip").write_bytes(site_v2)
            code, out, err = self._run_cli(["import-downloads", "creator-mod", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            res = json.loads(out)
            self.assertEqual(res["imported_count"], 1)
            self.assertEqual(res["results"][0]["version"], "v2.0")
            self.assertEqual(
                (mods_dir / "creator-mod" / "site_mod.package").read_bytes(),
                b"site-v2",
            )
            self.assertEqual(
                _sha256(site_v2),
                res["results"][0]["match"]["sha256"],
            )

    def test_smart_github_repo_auto_convert_and_wordpress_feed_discovery(self) -> None:
        # 1. GitHub repo URL auto-conversion rules (strict host & path checks)
        self.assertEqual(
            derive_github_releases_manifest("https://github.com/simmer/awesome-mod"),
            "https://api.github.com/repos/simmer/awesome-mod/releases/latest",
        )
        self.assertEqual(
            derive_github_releases_manifest("https://github.com/simmer/awesome-mod.git"),
            "https://api.github.com/repos/simmer/awesome-mod/releases/latest",
        )
        self.assertEqual(
            derive_github_releases_manifest("https://github.com/simmer/awesome-mod/releases"),
            "https://api.github.com/repos/simmer/awesome-mod/releases/latest",
        )
        self.assertIsNone(
            derive_github_releases_manifest("https://github.com/simmer/awesome-mod/releases/download/v1.0/mod.zip")
        )
        self.assertIsNone(
            derive_github_releases_manifest("https://evil-github.com/simmer/awesome-mod")
        )
        self.assertIsNone(derive_github_releases_manifest("https://github.com/explore/sims4"))

        parsed_gh = parse_web_url("https://github.com/simmer/awesome-mod")
        self.assertEqual(
            parsed_gh.auto_manifest_url,
            "https://api.github.com/repos/simmer/awesome-mod/releases/latest",
        )

        # 2. HTML <link rel="alternate"> extraction & WordPress /feed/ candidates
        html = (
            '<html><head>'
            '<link rel="alternate" type="application/rss+xml" href="/comments/feed/" />'
            '<link rel="alternate" type="application/rss+xml" href="/news/feed/" />'
            '</head><body>Hello</body></html>'
        )
        self.assertEqual(
            extract_html_feed_links(html, "https://creator.example/mods"),
            ["https://creator.example/news/feed/"],
        )
        self.assertEqual(
            candidate_wordpress_feed_urls("https://creator.example/mods"),
            ["https://creator.example/mods/feed/", "https://creator.example/feed/"],
        )

        # 3. End-to-end bare GitHub URL (NO --manifest-url!) & WordPress /feed/ auto-discovery
        gh_v1 = _zip_bytes({"gh.package": b"v1"})
        gh_v2 = _zip_bytes({"gh.package": b"v2"})
        gh_release_json = json.dumps(
            {
                "tag_name": "v3.0.0",
                "html_url": "https://github.com/simmer/auto-mod/releases/tag/v3.0.0",
                "body": "### Changelog\n- Auto-detected GitHub release!",
                "assets": [
                    {
                        "name": "AutoMod_v3.0.0.zip",
                        "browser_download_url": "https://github.com/simmer/auto-mod/releases/download/v3.0.0/AutoMod_v3.0.0.zip",
                    }
                ],
            }
        ).encode("utf-8")

        wp_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Creator Sims 4 Mods</title>
<item><title>Patch 1.114 Update</title>
<link>https://wpcreator.example/patch-1114</link>
<guid>wp-post-99</guid>
<description>Updated all mods for Patch 1.114</description>
</item></channel></rss>"""

        def fake_urlopen(req, timeout=20):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url == "https://api.github.com/repos/simmer/auto-mod/releases/latest":
                return _FakeHTTPResponse(gh_release_json, headers={"Content-Type": "application/json"})
            if url.endswith("AutoMod_v3.0.0.zip"):
                return _FakeHTTPResponse(gh_v2, headers={"Content-Type": "application/zip"})
            if url == "https://wpcreator.example/downloads":
                return _FakeHTTPResponse(b"<html><body>Creator Downloads</body></html>", headers={"Content-Type": "text/html"})
            if url == "https://wpcreator.example/feed/":
                return _FakeHTTPResponse(wp_rss, headers={"Content-Type": "application/rss+xml"})
            raise urllib_error.HTTPError(url, 404, "Not Found", Message(), io.BytesIO(b""))

        provider = WebProvider(WebConfig())
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            diag_gh = provider.probe_url("https://github.com/simmer/auto-mod")
            self.assertTrue(diag_gh.ok)
            self.assertIn("Auto-detected GitHub Releases API", diag_gh.diagnosis)

            diag_wp = provider.probe_url("https://wpcreator.example/downloads")
            self.assertTrue(diag_wp.ok)
            self.assertIn("https://wpcreator.example/feed/", diag_wp.hint or "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }

            # Bare GitHub repo URL auto-populates manifest_url without passing --manifest-url
            z_gh = root / "AutoMod_v1.0.zip"
            z_gh.write_bytes(gh_v1)
            code, out, err = self._run_cli(
                ["add", str(z_gh), "--name", "auto-mod", "--url", "https://github.com/simmer/auto-mod", "--json"],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            added_gh = json.loads(out)
            self.assertEqual(
                added_gh["mod"]["source_meta"]["manifest_url"],
                "https://api.github.com/repos/simmer/auto-mod/releases/latest",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "auto-mod"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("v3.0.0", out)
            self.assertEqual((mods_dir / "auto-mod" / "gh.package").read_bytes(), b"v2")

            # WordPress creator site auto-discovers /feed/ without passing --feed-url
            z_wp = root / "WpMod_v1.0.zip"
            z_wp.write_bytes(gh_v1)
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(
                    ["add", str(z_wp), "--name", "wp-mod", "--url", "https://wpcreator.example/downloads", "--json"],
                    env,
                )
            self.assertEqual(code, 0, msg=err)
            added_wp = json.loads(out)
            self.assertEqual(
                added_wp["mod"]["source_meta"]["feed_url"],
                "https://wpcreator.example/feed/",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "wp-mod", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            upd_wp = json.loads(out)["updates"][0]
            self.assertTrue(upd_wp["update_available"])
            self.assertIn("Patch 1.114", upd_wp["note"])

    def test_tumblr_rss_and_simfileshare_support(self) -> None:
        # 1. Tumblr RSS derivation & strict hostname/path validation
        self.assertEqual(
            derive_tumblr_rss_url("https://simblreen.tumblr.com/"),
            "https://simblreen.tumblr.com/rss",
        )
        self.assertEqual(
            derive_tumblr_rss_url("https://simblreen.tumblr.com/tagged/ts4cc"),
            "https://simblreen.tumblr.com/tagged/ts4cc/rss",
        )
        self.assertEqual(
            derive_tumblr_rss_url("https://www.tumblr.com/simblreen/tagged/hair"),
            "https://simblreen.tumblr.com/tagged/hair/rss",
        )
        self.assertEqual(
            derive_tumblr_rss_url("https://www.tumblr.com/simblreen"),
            "https://simblreen.tumblr.com/rss",
        )
        self.assertIsNone(derive_tumblr_rss_url("https://www.tumblr.com/explore"))
        self.assertIsNone(derive_tumblr_rss_url("https://assets.tumblr.com/logo.png"))
        self.assertIsNone(derive_tumblr_rss_url("https://evil-tumblr.com/simblreen"))

        t_tumblr = parse_web_url("https://simblreen.tumblr.com/tagged/ts4cc")
        self.assertEqual(t_tumblr.site_kind, "tumblr")
        self.assertEqual(t_tumblr.auto_feed_url, "https://simblreen.tumblr.com/tagged/ts4cc/rss")

        # 2. SimFileShare /download/<id> and /folder/<id> recognition
        self.assertEqual(
            parse_simfileshare_url("https://simfileshare.net/download/123456/"),
            ("download", "https://simfileshare.net/download/123456/"),
        )
        self.assertEqual(
            parse_simfileshare_url("https://www.simfileshare.net/d/123456"),
            ("download", "https://simfileshare.net/download/123456/"),
        )
        self.assertEqual(
            parse_simfileshare_url("https://simfileshare.net/folder/7890/"),
            ("folder", "https://simfileshare.net/folder/7890/"),
        )
        self.assertIsNone(parse_simfileshare_url("https://evil-simfileshare.net/download/123/"))

        t_sfs_dl = parse_web_url("https://simfileshare.net/download/123456/")
        self.assertEqual(t_sfs_dl.site_kind, "simfileshare-download")
        self.assertTrue(t_sfs_dl.is_direct_download)
        self.assertEqual(t_sfs_dl.auto_download_url, "https://simfileshare.net/download/123456/")

        t_sfs_fld = parse_web_url("https://simfileshare.net/folder/7890/")
        self.assertEqual(t_sfs_fld.site_kind, "simfileshare-folder")
        self.assertFalse(t_sfs_fld.is_direct_download)

        # 3. End-to-end Tumblr RSS update detection & SimFileShare ETag/Content-Disposition direct update + HTML fallback
        tumblr_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Simblreen CC</title>
<item><title>Boho Hair Pack v2</title>
<link>https://simblreen.tumblr.com/post/999111</link>
<guid>tumblr-post-999111</guid>
<description>&lt;p&gt;Added 18 EA swatches + toddler conversion&lt;/p&gt;</description>
</item></channel></rss>"""
        sfs_v1 = _zip_bytes({"boho_hair.package": b"sfs-v1"})
        sfs_v2 = _zip_bytes({"boho_hair.package": b"sfs-v2"})

        sfs_mode = ["direct"]

        def fake_urlopen(req, timeout=20):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            method = req.get_method() if hasattr(req, "get_method") else "GET"
            if url == "https://simblreen.tumblr.com/tagged/ts4cc/rss":
                return _FakeHTTPResponse(tumblr_rss, headers={"Content-Type": "application/rss+xml"})
            if url == "https://simblreen.tumblr.com/tagged/ts4cc":
                return _FakeHTTPResponse(b"<html>Tumblr Tag Page</html>", headers={"Content-Type": "text/html"})
            if url == "https://simfileshare.net/download/123456/":
                if sfs_mode[0] == "html":
                    return _FakeHTTPResponse(b"<html>Please wait...</html>", headers={"Content-Type": "text/html"})
                hdrs = {
                    "Content-Type": "application/zip",
                    "Content-Disposition": 'attachment; filename="BohoHair_v2.zip"',
                    "ETag": '"sfs-etag-v2"',
                    "Content-Length": str(len(sfs_v2)),
                }
                return _FakeHTTPResponse(b"" if method == "HEAD" else sfs_v2, headers=hdrs)
            if url == "https://simfileshare.net/folder/7890/":
                return _FakeHTTPResponse(b"<html>SimFileShare Folder</html>", headers={"Content-Type": "text/html"})
            raise urllib_error.HTTPError(url, 404, "Not Found", Message(), io.BytesIO(b""))

        provider = WebProvider(WebConfig())
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            d_t = provider.probe_url("https://simblreen.tumblr.com/tagged/ts4cc")
            self.assertIn("Auto-detected Tumblr RSS feed", d_t.hint or "")

            d_sfs = provider.probe_url("https://simfileshare.net/download/123456/")
            self.assertIn("BohoHair_v2.zip", d_sfs.diagnosis)
            self.assertIn("SimFileShare direct download ready", d_sfs.hint or "")

            d_fld = provider.probe_url("https://simfileshare.net/folder/7890/")
            self.assertIn("SimFileShare folder detected", d_fld.hint or "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }

            # Tumblr add -> auto feed_url -> update --check-only detects post + changelog
            z_t = root / "BohoHair_v1.zip"
            z_t.write_bytes(sfs_v1)
            code, out, err = self._run_cli(
                ["add", str(z_t), "--name", "boho-tumblr", "--url", "https://simblreen.tumblr.com/tagged/ts4cc", "--json"],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(
                json.loads(out)["mod"]["source_meta"]["feed_url"],
                "https://simblreen.tumblr.com/tagged/ts4cc/rss",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "boho-tumblr", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            t_upd = json.loads(out)["updates"][0]
            self.assertTrue(t_upd["update_available"])
            self.assertIn("18 EA swatches", t_upd["changelog"] or "")

            # SimFileShare /download/<id> -> auto download_url -> direct update succeeds
            z_s = root / "SfsHair_v1.zip"
            z_s.write_bytes(sfs_v1)
            code, out, err = self._run_cli(
                ["add", str(z_s), "--name", "boho-sfs", "--url", "https://simfileshare.net/download/123456/", "--json"],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(
                json.loads(out)["mod"]["source_meta"]["download_url"],
                "https://simfileshare.net/download/123456/",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "boho-sfs"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertEqual((mods_dir / "boho-sfs" / "boho_hair.package").read_bytes(), b"sfs-v2")

            # SimFileShare HTML interstitial gracefully falls back to browser handoff
            sfs_mode[0] = "html"
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "boho-sfs", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            html_upd = json.loads(out)["updates"][0]
            self.assertTrue(html_upd["requires_manual_download"])
            self.assertIn("browser handoff", html_upd["note"])

    def test_mts_tsr_dropbox_and_file_hosts_support(self) -> None:
        # 1. MTS URL parser & strict host checks
        self.assertEqual(
            parse_mts_url("https://modthesims.info/d/654321/cool-mod.html"),
            ("654321", "https://modthesims.info/d/654321/"),
        )
        self.assertEqual(
            parse_mts_url("https://www.modthesims.info/download.php?t=654321"),
            ("654321", "https://modthesims.info/d/654321/"),
        )
        self.assertIsNone(parse_mts_url("https://evil-modthesims.info/d/654321/"))

        t_mts = parse_web_url("https://modthesims.info/d/654321/cool-mod.html")
        self.assertEqual(t_mts.site_kind, "mts")
        self.assertEqual(t_mts.url, "https://modthesims.info/d/654321/")

        # 2. TSR URL parser & strict host checks
        self.assertEqual(
            parse_tsr_url("https://www.thesimsresource.com/downloads/1654321"),
            ("1654321", "https://www.thesimsresource.com/downloads/1654321"),
        )
        self.assertEqual(
            parse_tsr_url(
                "https://www.thesimsresource.com/downloads/details/category/sims4-hair/title/cozy/id/1654321/"
            ),
            ("1654321", "https://www.thesimsresource.com/downloads/1654321"),
        )
        self.assertIsNone(parse_tsr_url("https://evil-thesimsresource.com/downloads/1654321"))

        t_tsr = parse_web_url("https://www.thesimsresource.com/downloads/1654321")
        self.assertEqual(t_tsr.site_kind, "tsr")

        # 3. Dropbox direct ?dl=1 conversion vs folder & known file hosts
        self.assertEqual(
            derive_dropbox_direct_url("https://www.dropbox.com/s/abc123/MyMod.zip?dl=0"),
            ("file", "https://www.dropbox.com/s/abc123/MyMod.zip?dl=1"),
        )
        self.assertEqual(
            derive_dropbox_direct_url("https://www.dropbox.com/scl/fi/xyz/MyMod.zip?rlkey=123&dl=0"),
            ("file", "https://www.dropbox.com/scl/fi/xyz/MyMod.zip?rlkey=123&dl=1"),
        )
        dbx_folder = derive_dropbox_direct_url("https://www.dropbox.com/sh/abc123/folder")
        self.assertIsNotNone(dbx_folder)
        assert dbx_folder is not None
        self.assertEqual(dbx_folder[0], "folder")
        self.assertIsNone(derive_dropbox_direct_url("https://evil-dropbox.com/s/abc/Mod.zip"))

        self.assertEqual(detect_known_file_host("https://www.loverslab.com/files/file/123-mod/"), "loverslab")
        self.assertEqual(detect_known_file_host("https://drive.google.com/file/d/abc/view"), "google-drive")
        self.assertEqual(detect_known_file_host("https://mega.nz/file/abc#key"), "mega")
        self.assertEqual(detect_known_file_host("https://www.mediafire.com/file/abc/Mod.zip/file"), "mediafire")

        t_dbx = parse_web_url("https://www.dropbox.com/s/abc123/MyMod.zip?dl=0")
        self.assertEqual(t_dbx.site_kind, "dropbox-file")
        self.assertTrue(t_dbx.is_direct_download)
        self.assertEqual(t_dbx.auto_download_url, "https://www.dropbox.com/s/abc123/MyMod.zip?dl=1")

        # 4. HTML page metadata extraction & MTS/TSR/Dropbox end-to-end flows
        mts_html = b"""<html><head>
<meta property="og:title" content="Better Autonomy Mod" />
<meta property="og:description" content="Fixes Sims 4 autonomy queues for Patch 1.114." />
<meta property="article:modified_time" content="2026-12-29T00:00:00Z" />
</head><body>MTS</body></html>"""
        tsr_html = b"""<html><head>
<meta property="og:title" content="Velvet Curtain Set" />
<meta property="og:image" content="https://cdn.thesimsresource.com/preview/1654321.jpg" />
<meta property="og:description" content="12 swatches of velvet curtains." />
</head><body>TSR</body></html>"""
        pmeta = extract_html_page_metadata(mts_html.decode("utf-8"))
        self.assertEqual(pmeta["title"], "Better Autonomy Mod")
        self.assertEqual(pmeta["updated_at"], "2026-12-29T00:00:00Z")

        dbx_v1 = _zip_bytes({"dbx.package": b"dbx-v1"})
        dbx_v2 = _zip_bytes({"dbx.package": b"dbx-v2"})

        def fake_urlopen(req, timeout=20):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            method = req.get_method() if hasattr(req, "get_method") else "GET"
            if url == "https://modthesims.info/d/654321/":
                return _FakeHTTPResponse(mts_html, headers={"Content-Type": "text/html"})
            if url == "https://www.thesimsresource.com/downloads/1654321":
                return _FakeHTTPResponse(tsr_html, headers={"Content-Type": "text/html"})
            if url == "https://www.dropbox.com/s/abc123/MyMod.zip?dl=1":
                hdrs = {
                    "Content-Type": "application/zip",
                    "Content-Disposition": 'attachment; filename="MyMod_v2.zip"',
                    "ETag": '"dbx-v2"',
                    "Content-Length": str(len(dbx_v2)),
                }
                return _FakeHTTPResponse(b"" if method == "HEAD" else dbx_v2, headers=hdrs)
            if url == "https://www.mediafire.com/file/abc/Mod.zip/file":
                return _FakeHTTPResponse(b"<html>MediaFire</html>", headers={"Content-Type": "text/html"})
            raise urllib_error.HTTPError(url, 404, "Not Found", Message(), io.BytesIO(b""))

        provider = WebProvider(WebConfig())
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            d_mts = provider.probe_url("https://modthesims.info/d/654321/")
            self.assertIn("Better Autonomy Mod", d_mts.hint or "")
            d_tsr = provider.probe_url("https://www.thesimsresource.com/downloads/1654321")
            self.assertIn("Velvet Curtain Set", d_tsr.hint or "")
            self.assertIn("thumbnail available", d_tsr.hint or "")
            d_mf = provider.probe_url("https://www.mediafire.com/file/abc/Mod.zip/file")
            self.assertIn("MediaFire", d_mf.hint or "")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }

            # MTS mod tracks last-updated timestamp & changelog while staying browser-handoff safe
            z_mts = root / "Autonomy_v1.zip"
            z_mts.write_bytes(dbx_v1)
            code, _, err = self._run_cli(
                [
                    "add",
                    str(z_mts),
                    "--name",
                    "autonomy-mts",
                    "--url",
                    "https://modthesims.info/d/654321/",
                    "--post-id",
                    "2026-12-01T00:00:00Z",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "autonomy-mts", "--check-only", "--json"], env)
            self.assertEqual(code, 0, msg=err)
            mts_upd = json.loads(out)["updates"][0]
            self.assertTrue(mts_upd["update_available"])
            self.assertTrue(mts_upd["requires_manual_download"])
            self.assertIn("Patch 1.114", mts_upd["changelog"] or "")

            # Dropbox ?dl=0 auto-converts to ?dl=1 and updates directly!
            z_dbx = root / "MyMod_v1.zip"
            z_dbx.write_bytes(dbx_v1)
            code, out, err = self._run_cli(
                [
                    "add",
                    str(z_dbx),
                    "--name",
                    "dropbox-mod",
                    "--url",
                    "https://www.dropbox.com/s/abc123/MyMod.zip?dl=0",
                    "--json",
                ],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            self.assertEqual(
                json.loads(out)["mod"]["source_meta"]["download_url"],
                "https://www.dropbox.com/s/abc123/MyMod.zip?dl=1",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["update", "dropbox-mod"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertEqual((mods_dir / "dropbox-mod" / "dbx.package").read_bytes(), b"dbx-v2")

            # MTS baseline page_updated_at & TSR thumbnail auto-captured on add, and alt_links preserved on relink
            z_tsr = root / "TSRHair_v1.zip"
            z_tsr.write_bytes(dbx_v1)
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(
                    [
                        "add",
                        str(z_tsr),
                        "--name",
                        "tsr-hair",
                        "--url",
                        "https://www.thesimsresource.com/downloads/1654321",
                        "--json",
                    ],
                    env,
                )
            self.assertEqual(code, 0, msg=err)
            tsr_meta = json.loads(out)["mod"]["source_meta"]
            self.assertEqual(
                tsr_meta.get("thumbnail_url"),
                "https://cdn.thesimsresource.com/preview/1654321.jpg",
            )

            code, _, err = self._run_cli(
                ["meta", "tsr-hair", "--add-link", "Creator Blog=https://creator.example/blog"],
                env,
            )
            self.assertEqual(code, 0, msg=err)
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(
                    ["link", "tsr-hair", "--url", "https://modthesims.info/d/654321/", "--json"],
                    env,
                )
            self.assertEqual(code, 0, msg=err)
            relinked = json.loads(out)
            self.assertEqual(relinked["source_meta"].get("page_updated_at"), "2026-12-29T00:00:00Z")
            self.assertEqual(len(relinked["source_meta"].get("alt_links", [])), 1)

            # `info` displays alt_links and page metadata cleanly
            code, info_out, err = self._run_cli(["info", "tsr-hair"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("AltLinks (1):", info_out)
            self.assertIn("2026-12-29T00:00:00Z", info_out)


if __name__ == "__main__":
    unittest.main()
