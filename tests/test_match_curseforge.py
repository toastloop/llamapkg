# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for CurseForge MurmurHash2 fingerprinting and auto-matching adopted/local mods."""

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

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths, CurseForgeConfig, set_config_value
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.match import auto_match_curseforge_mods
from llamapkg.providers.base import ProviderError
from llamapkg.providers.curseforge import (
    CurseForgeProvider,
    compute_curseforge_fingerprint_bytes,
    compute_curseforge_fingerprint_file,
)


class _FakeHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)
        self.status = 200
        self.reason = "OK"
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


class TestCurseForgeFingerprintAutoMatch(unittest.TestCase):
    def test_murmur2_fingerprint_strips_whitespace_and_handles_all_tail_lengths(self) -> None:
        # Whitespace bytes (0x09, 0x0A, 0x0D, 0x20) must be ignored per CurseForge spec.
        raw_clean = b"DBPF_SIMS4_MOD_PAYLOAD"
        raw_ws = b" \tDBPF_SIMS4\r\n_MOD_ PAYLOAD\n"
        fp_clean = compute_curseforge_fingerprint_bytes(raw_clean)
        fp_ws = compute_curseforge_fingerprint_bytes(raw_ws)
        self.assertEqual(fp_clean, fp_ws)
        self.assertGreater(fp_clean, 0)
        self.assertLessEqual(fp_clean, 0xFFFFFFFF)

        # Exercise remainder lengths 0, 1, 2, 3 and verify file helper matches bytes helper.
        with tempfile.TemporaryDirectory() as tmp:
            for length in (0, 1, 2, 3, 4, 5, 6, 7, 15, 16, 17):
                payload = bytes((i * 37 + 11) % 251 for i in range(length))
                p = Path(tmp) / f"f_{length}.package"
                p.write_bytes(payload)
                self.assertEqual(
                    compute_curseforge_fingerprint_file(p),
                    compute_curseforge_fingerprint_bytes(payload),
                )

    def test_auto_match_dry_run_live_link_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            set_config_value("mods_dir", str(mods_dir), paths)
            set_config_value("curseforge.api_key", "$2a$10$testKeyFingerprint", paths)

            cfg = AppConfig(
                mods_dir=mods_dir,
                deploy_mode="symlink",
                curseforge=CurseForgeConfig(api_key="$2a$10$testKeyFingerprint"),
            )
            db = Database(paths.db_file)
            mgr = ModManager(paths=paths, config=cfg, db=db, mods_dir=mods_dir)

            # 1. Local adopted mod that WILL match CurseForge (with an update available)
            pkg_match = root / "ui_cheats_v1.package"
            pkg_match.write_bytes(b"SIMS4-UI-CHEATS-V1-BINARY")
            fp_match = compute_curseforge_fingerprint_file(pkg_match)
            mgr.add(pkg_match, slug="ui-cheats-local", display_name="UI Cheats Local")

            # 2. Local mod that will NOT match CurseForge
            pkg_unmatched = root / "custom_cc.package"
            pkg_unmatched.write_bytes(b"PRIVATE-UNPUBLISHED-CC")
            mgr.add(pkg_unmatched, slug="private-cc")

            # 3. Already-linked mod (should be skipped unless include_linked=True)
            pkg_linked = root / "already_linked.package"
            pkg_linked.write_bytes(b"ALREADY-LINKED-MOD")
            mgr.add(
                pkg_linked,
                slug="linked-mod",
                source_provider="patreon",
                source_url="https://www.patreon.com/c/example",
            )

            seen_requests: list[tuple[str, dict]] = []

            def fake_urlopen(req, timeout=20.0):
                url = req.full_url
                body = json.loads(req.data.decode("utf-8")) if req.data else {}
                seen_requests.append((url, body))
                if url.endswith("/v1/fingerprints/78062"):
                    sent_fps = body.get("fingerprints") or []
                    exact = []
                    if fp_match in sent_fps:
                        exact.append(
                            {
                                "id": 554433,
                                "file": {
                                    "id": 1001,
                                    "modId": 554433,
                                    "displayName": "UI Cheats Extension v1.40",
                                    "fileName": "UI_Cheats_v1.40.package",
                                    "fileDate": "2026-01-10T00:00:00Z",
                                    "fileFingerprint": fp_match,
                                    "isAvailable": True,
                                },
                                "latestFiles": [
                                    {
                                        "id": 1002,
                                        "modId": 554433,
                                        "displayName": "UI Cheats Extension v1.41",
                                        "fileName": "UI_Cheats_v1.41.package",
                                        "fileDate": "2026-03-01T00:00:00Z",
                                        "isAvailable": True,
                                    }
                                ],
                            }
                        )
                    return _FakeHTTPResponse(
                        json.dumps({"data": {"isCacheBuilt": True, "exactMatches": exact}}).encode()
                    )
                if url.endswith("/v1/mods"):
                    return _FakeHTTPResponse(
                        json.dumps(
                            {
                                "data": [
                                    {
                                        "id": 554433,
                                        "slug": "ui-cheats-extension",
                                        "name": "UI Cheats Extension",
                                        "allowModDistribution": True,
                                        "categories": [{"slug": "ui", "name": "UI"}],
                                        "links": {
                                            "websiteUrl": "https://www.curseforge.com/sims4/mods/ui-cheats-extension"
                                        },
                                    }
                                ]
                            }
                        ).encode()
                    )
                raise AssertionError(f"Unexpected URL: {url}")

            provider = CurseForgeProvider(cfg.curseforge)
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                # Dry-run preview
                dry = auto_match_curseforge_mods(
                    paths=paths, db=db, provider=provider, dry_run=True
                )
                self.assertTrue(dry.dry_run)
                self.assertEqual(dry.scanned_mods, 2)
                self.assertEqual(dry.skipped_already_linked, 1)
                self.assertEqual(len(dry.matched), 1)
                self.assertEqual(dry.unmatched_slugs, ["private-cc"])
                hit = dry.matched[0]
                self.assertEqual(hit.slug, "ui-cheats-local")
                self.assertEqual(hit.remote_mod_id, "554433")
                self.assertEqual(hit.remote_name, "UI Cheats Extension")
                self.assertTrue(hit.update_available)
                self.assertEqual(hit.latest_file_id, "1002")
                self.assertFalse(hit.applied)
                # Ensure DB untouched during dry-run
                before = db.get_mod("ui-cheats-local")
                assert before is not None
                self.assertEqual(before.source_provider, "local")

                # CLI live run with --json
                env = {
                    "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                    "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                    "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                }
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False):
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli_main(["match-curseforge", "--json"])
                self.assertEqual(code, 0, msg=err.getvalue())
                payload = json.loads(out.getvalue())
                self.assertEqual(payload["matched_count"], 1)
                self.assertTrue(payload["matched"][0]["applied"])

                after = db.get_mod("ui-cheats-local")
                assert after is not None
                self.assertEqual(after.source_provider, "curseforge")
                self.assertEqual(after.source_id, "554433")
                self.assertEqual(after.source_file_id, "1001")
                self.assertEqual(
                    after.source_url,
                    "https://www.curseforge.com/sims4/mods/ui-cheats-extension",
                )
                self.assertEqual(after.categories, ["ui"])

    def test_match_fingerprints_requires_api_key(self) -> None:
        provider = CurseForgeProvider(CurseForgeConfig(api_key=None))
        with self.assertRaises(ProviderError):
            provider.match_fingerprints([123456789])


if __name__ == "__main__":
    unittest.main()
