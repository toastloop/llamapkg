# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for CurseForge ID linking, hash-verified ~/Downloads import, and browser handoff."""

from __future__ import annotations

import contextlib
from email.message import Message
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.handoff import (
    find_matching_download,
    resolve_browser_downloads_dir,
    wait_for_matching_download,
)
from llamapkg.providers.base import RemoteFile


class _FakeHTTPResponse:
    def __init__(self, body: bytes, *, status: int = 200, reason: str = "OK") -> None:
        self._buf = io.BytesIO(body)
        self.status = status
        self.reason = reason
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"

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


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


class TestHandoffHelpers(unittest.TestCase):
    def test_resolve_browser_downloads_dir_xdg_user_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg_dir = home / ".config"
            cfg_dir.mkdir()
            (cfg_dir / "user-dirs.dirs").write_text(
                'XDG_DOWNLOAD_DIR="$HOME/MyDownloads"\n',
                encoding="utf-8",
            )
            resolved = resolve_browser_downloads_dir(
                AppConfig(),
                env={"HOME": str(home), "XDG_CONFIG_HOME": str(cfg_dir)},
            )
            self.assertEqual(resolved, home / "MyDownloads")

    def test_find_matching_download_matches_renamed_file_by_sha1_and_skips_partials(self) -> None:
        payload = _zip_bytes({"mod.package": b"valid-payload"})
        target = RemoteFile(
            file_id="9001",
            display_name="v1.0",
            file_name="AwesomeMod.zip",
            file_length=len(payload),
            sha1=_sha1(payload),
            md5=_md5(payload),
        )

        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp)
            # Partial download must be ignored even if content matches.
            (dl / "AwesomeMod.zip.crdownload").write_bytes(payload)
            # Corrupt file with the exact filename must be rejected by SHA-1.
            (dl / "AwesomeMod.zip").write_bytes(b"corrupted" + b"0" * (len(payload) - 9))
            self.assertIsNone(find_matching_download(dl, target))

            # Browser-renamed duplicate with matching SHA-1 must be matched!
            renamed = dl / "AwesomeMod (1).zip"
            renamed.write_bytes(payload)
            match = find_matching_download(dl, target)
            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(match.path, renamed)
            self.assertEqual(match.verified_by, "sha1")

    def test_wait_for_matching_download_detects_delayed_completion(self) -> None:
        payload = _zip_bytes({"mod.package": b"delayed-download"})
        target = RemoteFile(
            file_id="9002",
            display_name="v2.0",
            file_name="DelayedMod.zip",
            file_length=len(payload),
            sha1=_sha1(payload),
        )

        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp)
            partial = dl / "DelayedMod.zip.part"
            final = dl / "DelayedMod.zip"

            def writer() -> None:
                partial.write_bytes(payload[:10])
                time.sleep(0.1)
                partial.write_bytes(payload)
                partial.rename(final)

            t = threading.Thread(target=writer, daemon=True)
            t.start()
            match = wait_for_matching_download(
                dl,
                target,
                timeout_seconds=3.0,
                poll_interval=0.05,
                stability_delay=0.05,
            )
            t.join(timeout=2.0)

            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(match.path, final)
            self.assertEqual(match.verified_by, "sha1")


class TestCurseForgeLinkingAndBrowserHandoffCLI(unittest.TestCase):
    def _run_cli(self, argv: list[str], env_overrides: dict[str, str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, env_overrides, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_add_with_curseforge_id_hash_verification_and_update_handoff(self) -> None:
        v1_bytes = _zip_bytes({"ManualMod/deep/sub/manual.ts4script": b"manual-v1"})
        v2_bytes = _zip_bytes({"ManualMod/deep/sub/manual.ts4script": b"manual-v2"})
        v3_bytes = _zip_bytes({"ManualMod/deep/sub/manual.ts4script": b"manual-v3"})
        state = {"latest": 1}

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if url.endswith("/v1/mods/777"):
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": {
                                "id": 777,
                                "slug": "manual-script-mod",
                                "name": "Manual Script Mod",
                                "allowModDistribution": False,
                                "links": {
                                    "websiteUrl": "https://www.curseforge.com/sims4/mods/manual-script-mod"
                                },
                            }
                        }
                    ).encode()
                )
            if "/v1/mods/777/files" in url:
                entries = [
                    {
                        "id": 2001,
                        "displayName": "v1.0",
                        "fileName": "ManualScript_v1.zip",
                        "fileDate": "2026-01-01T00:00:00Z",
                        "fileLength": len(v1_bytes),
                        "downloadUrl": None,
                        "isAvailable": True,
                        "hashes": [
                            {"algo": 1, "value": _sha1(v1_bytes)},
                            {"algo": 2, "value": _md5(v1_bytes)},
                        ],
                    }
                ]
                if state["latest"] >= 2:
                    entries.insert(
                        0,
                        {
                            "id": 2002,
                            "displayName": "v2.0",
                            "fileName": "ManualScript_v2.zip",
                            "fileDate": "2026-03-01T00:00:00Z",
                            "fileLength": len(v2_bytes),
                            "downloadUrl": None,
                            "isAvailable": True,
                            "hashes": [
                                {"algo": 1, "value": _sha1(v2_bytes)},
                                {"algo": 2, "value": _md5(v2_bytes)},
                            ],
                        },
                    )
                if state["latest"] >= 3:
                    entries.insert(
                        0,
                        {
                            "id": 2003,
                            "displayName": "v3.0",
                            "fileName": "ManualScript_v3.zip",
                            "fileDate": "2026-05-01T00:00:00Z",
                            "fileLength": len(v3_bytes),
                            "downloadUrl": None,
                            "isAvailable": True,
                            "hashes": [
                                {"algo": 1, "value": _sha1(v3_bytes)},
                                {"algo": 2, "value": _md5(v3_bytes)},
                            ],
                        },
                    )
                return _FakeHTTPResponse(json.dumps({"data": entries}).encode())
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
                "CURSEFORGE_API_KEY": "$2a$10$testkey1234567890",
            }

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                # 1. Tampered zip with matching filename must be rejected on --curseforge-id.
                bad_zip = browser_dl / "ManualScript_v1.zip"
                bad_zip.write_bytes(_zip_bytes({"ManualMod/manual.ts4script": b"tampered"}))
                code, _, err = self._run_cli(
                    ["add", str(bad_zip), "--curseforge-id", "777"], env
                )
                self.assertEqual(code, 1)
                self.assertIn("failed SHA-1 verification", err)

                # 2. Valid zip (even renamed!) links cleanly via SHA-1 and hoists .ts4script.
                good_v1 = browser_dl / "ManualScript_v1 (1).zip"
                good_v1.write_bytes(v1_bytes)
                code, out, err = self._run_cli(
                    ["add", str(good_v1), "--curseforge-id", "777"], env
                )
                self.assertEqual(code, 0, msg=err)
                self.assertIn("verified by sha1", out)
                deployed = mods_dir / "manual-script-mod" / "manual.ts4script"
                self.assertTrue(deployed.is_symlink())
                self.assertEqual(deployed.read_bytes(), b"manual-v1")

                # 3. Release v2: `update --open` opens official /files/2002 URL & waits for download.
                state["latest"] = 2
                opened_urls: list[str] = []

                def fake_open(url: str) -> tuple[bool, str]:
                    opened_urls.append(url)
                    # Simulate user clicking Download in browser right after page opens.
                    (browser_dl / "ManualScript_v2.zip").write_bytes(v2_bytes)
                    return True, f"Opened {url} via xdg-open"

                with mock.patch("llamapkg.cli.open_in_browser", side_effect=fake_open):
                    code, out, err = self._run_cli(
                        ["update", "--open", "--wait-timeout", "5"], env
                    )
                self.assertEqual(code, 0, msg=err)
                self.assertEqual(
                    opened_urls,
                    ["https://www.curseforge.com/sims4/mods/manual-script-mod/files/2002"],
                )
                self.assertIn("verified by sha1", out)
                self.assertEqual(deployed.read_bytes(), b"manual-v2")

                # 4. Release v3: user downloads manually (with browser "(2)" suffix), then `import-downloads`.
                state["latest"] = 3
                (browser_dl / "ManualScript_v3 (2).zip").write_bytes(v3_bytes)
                code, out, err = self._run_cli(["import-downloads", "--json"], env)
                self.assertEqual(code, 0, msg=err)
                imported = json.loads(out)
                self.assertEqual(imported["imported_count"], 1)
                self.assertEqual(imported["results"][0]["file_id"], "2003")
                self.assertEqual(deployed.read_bytes(), b"manual-v3")

                # 5. Direct `install 777 --open --no-wait` for a fresh manual-only mod opens browser cleanly.
                code, _, _ = self._run_cli(["remove", "manual-script-mod"], env)
                self.assertEqual(code, 0)
                (browser_dl / "ManualScript_v3 (2).zip").unlink()

                opened_urls.clear()
                with mock.patch(
                    "llamapkg.cli.open_in_browser",
                    side_effect=lambda u: (opened_urls.append(u) or (True, f"Opened {u}")),
                ):
                    code, out, err = self._run_cli(
                        ["install", "777", "--open", "--no-wait", "--json"], env
                    )
                self.assertEqual(code, 0, msg=err)
                payload = json.loads(out)
                self.assertEqual(payload["status"], "browser-opened")
                self.assertEqual(
                    opened_urls,
                    ["https://www.curseforge.com/sims4/mods/manual-script-mod/files/2003"],
                )


if __name__ == "__main__":
    unittest.main()
