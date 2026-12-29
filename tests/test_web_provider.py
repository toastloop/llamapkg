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
from llamapkg.providers.web import WebProvider, parse_web_url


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


if __name__ == "__main__":
    unittest.main()
