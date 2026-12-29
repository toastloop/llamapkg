# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for CurseForge API diagnostics, search/install/update, and end-to-end CLI."""

from __future__ import annotations

import contextlib
from email.message import Message
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
from urllib import error as urllib_error
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import CurseForgeConfig
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.providers.base import ProviderError
from llamapkg.providers.curseforge import CurseForgeProvider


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


def _make_http_error(
    url: str,
    code: int,
    reason: str,
    body: str,
    headers: dict[str, str],
) -> urllib_error.HTTPError:
    msg = Message()
    for k, v in headers.items():
        msg[k] = v
    return urllib_error.HTTPError(
        url=url,
        code=code,
        msg=reason,
        hdrs=msg,
        fp=io.BytesIO(body.encode("utf-8")),
    )


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestCurseForgeDiagnostics(unittest.TestCase):
    def test_api_check_missing_key(self) -> None:
        provider = CurseForgeProvider(CurseForgeConfig(api_key=None))
        diag = provider.check_api()
        self.assertFalse(diag.ok)
        self.assertIn("not configured", diag.diagnosis)
        self.assertIn("single quotes", diag.hint or "")

    def test_api_check_distinguishes_cloudflare_403_from_api_403(self) -> None:
        provider = CurseForgeProvider(CurseForgeConfig(api_key="$2a$10$validlookingkey12345"))

        cf_waf_error = _make_http_error(
            "https://api.curseforge.com/v1/games/78062",
            403,
            "Forbidden",
            "<html><title>Attention Required! | Cloudflare</title></html>",
            {
                "Server": "cloudflare",
                "cf-mitigated": "challenge",
                "cf-ray": "9999abcd-DEN",
                "Content-Type": "text/html",
            },
        )
        with mock.patch("urllib.request.urlopen", side_effect=cf_waf_error):
            diag = provider.check_api()
        self.assertFalse(diag.ok)
        self.assertEqual(diag.status_code, 403)
        self.assertIn("Cloudflare/WAF", diag.diagnosis)
        self.assertEqual(diag.response_headers.get("cf-ray"), "9999abcd-DEN")
        # Request header must mask API key.
        self.assertNotIn("validlookingkey12345", diag.request_headers.get("x-api-key", ""))

        api_key_error = _make_http_error(
            "https://api.curseforge.com/v1/games/78062",
            403,
            "Forbidden",
            '{"error":"Forbidden"}',
            {"Server": "nginx", "Content-Type": "application/json"},
        )
        with mock.patch("urllib.request.urlopen", side_effect=api_key_error):
            diag2 = provider.check_api()
        self.assertFalse(diag2.ok)
        self.assertEqual(diag2.status_code, 403)
        self.assertNotIn("Cloudflare/WAF", diag2.diagnosis)
        self.assertIn("$2a$10$", diag2.hint or "")

    def test_api_check_success_reports_game_identity(self) -> None:
        provider = CurseForgeProvider(CurseForgeConfig(api_key="$2a$10$goodkey987654321"))
        payload = json.dumps({"data": {"id": 78062, "name": "The Sims 4", "slug": "sims4"}}).encode()
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
            diag = provider.check_api()
        self.assertTrue(diag.ok)
        self.assertEqual(diag.status_code, 200)
        self.assertIn("The Sims 4", diag.diagnosis)

    def test_disallowed_distribution_raises_clear_manual_hint(self) -> None:
        provider = CurseForgeProvider(CurseForgeConfig(api_key="$2a$10$goodkey987654321"))
        mod_payload = json.dumps(
            {
                "data": {
                    "id": 555,
                    "slug": "manual-mod",
                    "name": "Manual Only Mod",
                    "allowModDistribution": False,
                    "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/manual-mod"},
                }
            }
        ).encode()
        files_payload = json.dumps(
            {
                "data": [
                    {
                        "id": 9001,
                        "displayName": "v1.0",
                        "fileName": "manual.zip",
                        "downloadUrl": None,
                        "isAvailable": True,
                    }
                ]
            }
        ).encode()

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url.endswith("/v1/mods/555"):
                return _FakeHTTPResponse(mod_payload)
            if "/v1/mods/555/files" in url:
                return _FakeHTTPResponse(files_payload)
            raise AssertionError(f"Unexpected URL {url}")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                with self.assertRaises(ProviderError) as ctx:
                    provider.download_file("555", dest_dir=Path(tmp))
            self.assertIn("allowModDistribution=false", str(ctx.exception))
            self.assertIn("https://www.curseforge.com/sims4/mods/manual-mod", str(ctx.exception))


class TestCLIEndToEnd(unittest.TestCase):
    def _run_cli(self, argv: list[str], env_overrides: dict[str, str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_lifecycle_local_and_curseforge_update(self) -> None:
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
                "CURSEFORGE_API_KEY": "$2a$10$testkey1234567890",
            }

            # 1. Local add -> list --json -> disable -> enable -> doctor
            hdr = bytearray(96)
            hdr[0:4] = b"DBPF"
            struct.pack_into("<II", hdr, 4, 2, 1)
            struct.pack_into("<I", hdr, 36, 0)
            struct.pack_into("<I", hdr, 44, 4)
            struct.pack_into("<Q", hdr, 64, 96)
            valid_pkg = bytes(hdr) + struct.pack("<I", 0)
            valid_script = _zip_bytes({"mc_cmd_center/main.py": b"print('mccc')\n"})
            local_zip = root / "MCCC.zip"
            local_zip.write_bytes(
                _zip_bytes(
                    {
                        "MCCC/deep/sub/mc_cmd_center.ts4script": valid_script,
                        "MCCC/mc_cmd_center.package": valid_pkg,
                    }
                )
            )
            code, out, err = self._run_cli(["add", str(local_zip), "--name", "MCCC"], env)
            self.assertEqual(code, 0, msg=err)
            self.assertIn("hoisted", out)

            code, out, _ = self._run_cli(["list", "--json"], env)
            self.assertEqual(code, 0)
            listed = json.loads(out)
            self.assertEqual(len(listed["mods"]), 1)
            self.assertEqual(listed["mods"][0]["slug"], "mccc")

            code, _, _ = self._run_cli(["disable", "mccc"], env)
            self.assertEqual(code, 0)
            self.assertFalse((mods_dir / "mccc" / "mc_cmd_center.ts4script").exists())

            code, _, _ = self._run_cli(["enable", "mccc"], env)
            self.assertEqual(code, 0)
            self.assertTrue((mods_dir / "mccc" / "mc_cmd_center.ts4script").is_symlink())

            code, out, _ = self._run_cli(["doctor", "--json"], env)
            self.assertEqual(code, 0)
            doc = json.loads(out)
            self.assertEqual(doc["summary"]["errors"], 0)

            # 2. CurseForge install + update flow using mocked HTTP responses.
            v1_bytes = _zip_bytes({"better_buildbuy.package": b"bbb-v1"})
            v2_bytes = _zip_bytes({"better_buildbuy.package": b"bbb-v2"})
            state = {"latest_id": 1001}

            def fake_urlopen(req, timeout=20.0):
                url = req.full_url
                if url.endswith("/v1/mods/4242"):
                    return _FakeHTTPResponse(
                        json.dumps(
                            {
                                "data": {
                                    "id": 4242,
                                    "slug": "better-buildbuy",
                                    "name": "Better BuildBuy",
                                    "allowModDistribution": True,
                                    "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/better-buildbuy"},
                                }
                            }
                        ).encode()
                    )
                if "/v1/mods/4242/files" in url:
                    files = [
                        {
                            "id": 1001,
                            "displayName": "v1.0",
                            "fileName": "bbb_v1.zip",
                            "fileDate": "2026-01-01T00:00:00Z",
                            "downloadUrl": "https://edge.forgecdn.net/bbb_v1.zip",
                            "isAvailable": True,
                        }
                    ]
                    if state["latest_id"] == 1002:
                        files.insert(
                            0,
                            {
                                "id": 1002,
                                "displayName": "v2.0",
                                "fileName": "bbb_v2.zip",
                                "fileDate": "2026-06-01T00:00:00Z",
                                "downloadUrl": "https://edge.forgecdn.net/bbb_v2.zip",
                                "isAvailable": True,
                            },
                        )
                    return _FakeHTTPResponse(json.dumps({"data": files}).encode())
                if url == "https://edge.forgecdn.net/bbb_v1.zip":
                    return _FakeHTTPResponse(v1_bytes, headers={"Content-Type": "application/zip"})
                if url == "https://edge.forgecdn.net/bbb_v2.zip":
                    return _FakeHTTPResponse(v2_bytes, headers={"Content-Type": "application/zip"})
                raise AssertionError(f"Unexpected URL: {url}")

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                code, out, err = self._run_cli(["install", "4242"], env)
                self.assertEqual(code, 0, msg=err)
                self.assertIn("Installed better-buildbuy", out)
                self.assertEqual(
                    (mods_dir / "better-buildbuy" / "better_buildbuy.package").read_bytes(),
                    b"bbb-v1",
                )

                # Simulate new CurseForge release and verify `update --check-only` then `update`.
                state["latest_id"] = 1002
                code, out, err = self._run_cli(["update", "--check-only", "--json"], env)
                self.assertEqual(code, 0, msg=err)
                upd_check = json.loads(out)
                self.assertTrue(upd_check["updates"][0]["update_available"])
                self.assertFalse(upd_check["updates"][0]["applied"])

                code, out, err = self._run_cli(["update"], env)
                self.assertEqual(code, 0, msg=err)
                self.assertIn("[updated] better-buildbuy", out)
                self.assertEqual(
                    (mods_dir / "better-buildbuy" / "better_buildbuy.package").read_bytes(),
                    b"bbb-v2",
                )


if __name__ == "__main__":
    unittest.main()
