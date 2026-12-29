# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Update Changelogs Before Applying across providers, CLI, Controller, TUI, and Qt6."""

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
from llamapkg.config import AppConfig, AppPaths, CurseForgeConfig
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.providers.base import UpdateCheckResult, clean_changelog_text
from llamapkg.providers.curseforge import CurseForgeProvider
from llamapkg.ui import LlamaPkgController, probe_gui_toolkits
from llamapkg.ui.tui import LlamaPkgTUI


class _FakeHTTPResponse:
    def __init__(self, body: bytes, *, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self._body = body
        self.status = status
        self.reason = "OK"
        self.headers = headers or {"Content-Type": "application/json"}

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_: object) -> None:
        return None


class TestUpdateChangelogs(unittest.TestCase):
    def test_clean_changelog_text_strips_html_and_preserves_bullets(self) -> None:
        raw = (
            "<h3>Patch 1.112 Hotfix</h3>"
            "<p>Updated for latest game patch &amp; fixed UI.</p>"
            "<script>alert('ignore')</script>"
            "<ul><li>Fixed crash on lot load</li><li>Improved CAS thumbnails</li></ul>"
        )
        cleaned = clean_changelog_text(raw)
        assert cleaned is not None
        self.assertIn("Patch 1.112 Hotfix", cleaned)
        self.assertIn("Updated for latest game patch & fixed UI.", cleaned)
        self.assertIn("• Fixed crash on lot load", cleaned)
        self.assertIn("• Improved CAS thumbnails", cleaned)
        self.assertNotIn("alert", cleaned)
        self.assertNotIn("<li>", cleaned)
        self.assertIsNone(clean_changelog_text("   "))

    def test_curseforge_patreon_and_web_changelogs_cli_tui_and_controller(self) -> None:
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

            db = Database(paths.db_file)
            config = AppConfig(
                mods_dir=mods_dir,
                curseforge=CurseForgeConfig(api_key="$2a$10$testkey1234567890"),
            )
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # 1. Install CurseForge-linked mod
            cf_pkg = root / "cf_mod.package"
            cf_pkg.write_bytes(b"cf-v1")
            mgr.add(
                cf_pkg,
                slug="better-buildbuy",
                display_name="Better BuildBuy",
                version="v1.0",
                source_provider="curseforge",
                source_id="4242",
                source_file_id="1001",
                source_url="https://www.curseforge.com/sims4/mods/better-buildbuy",
            )

            # 2. Install Patreon RSS-tracked mod
            pat_pkg = root / "pat_mod.package"
            pat_pkg.write_bytes(b"pat-v1")
            mgr.add(
                pat_pkg,
                slug="ui-cheats",
                display_name="UI Cheats Extension",
                version="v1.40",
                source_provider="patreon",
                source_id="weerbesu",
                source_file_id="old-post-1",
                source_url="https://www.patreon.com/weerbesu",
                source_meta={"feed_url": "https://example.test/patreon.rss"},
            )

            # 3. Install GitHub Releases manifest-tracked web mod
            web_pkg = root / "web_mod.package"
            web_pkg.write_bytes(b"web-v1")
            mgr.add(
                web_pkg,
                slug="sim-tools",
                display_name="Sim Tools",
                version="v2.0.0",
                source_provider="web",
                source_id="https://github.com/creator/sim-tools",
                source_file_id="v2.0.0",
                source_url="https://github.com/creator/sim-tools",
                source_meta={
                    "manifest_url": "https://api.github.com/repos/creator/sim-tools/releases/latest"
                },
            )

            rss_xml = (
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b"<rss version='2.0'><channel><title>Creator</title>"
                b"<item>"
                b"<title>UI Cheats v1.41</title>"
                b"<link>https://www.patreon.com/posts/ui-cheats-9999</link>"
                b"<guid>9999</guid>"
                b"<description>&lt;p&gt;Updated for Patch 1.112&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Fixed right-click needs&lt;/li&gt;&lt;/ul&gt;</description>"
                b"</item></channel></rss>"
            )

            gh_release = json.dumps(
                {
                    "tag_name": "v2.1.0",
                    "html_url": "https://github.com/creator/sim-tools/releases/tag/v2.1.0",
                    "body": "## What's New\n- Added compatibility with Life & Death\n- Fixed script error",
                    "assets": [
                        {
                            "name": "sim_tools_v2.1.0.zip",
                            "browser_download_url": "https://example.test/sim_tools_v2.1.0.zip",
                        }
                    ],
                }
            ).encode("utf-8")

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
                                    "links": {
                                        "websiteUrl": "https://www.curseforge.com/sims4/mods/better-buildbuy"
                                    },
                                }
                            }
                        ).encode()
                    )
                if url.endswith("/v1/mods/4242/files/2002/changelog"):
                    return _FakeHTTPResponse(
                        json.dumps(
                            {
                                "data": "<p><strong>BBB v2.0</strong></p><ul><li>Fixed organized debug filter</li></ul>"
                            }
                        ).encode()
                    )
                if "/v1/mods/4242/files" in url:
                    return _FakeHTTPResponse(
                        json.dumps(
                            {
                                "data": [
                                    {
                                        "id": 2002,
                                        "displayName": "v2.0",
                                        "fileName": "bbb_v2.zip",
                                        "fileDate": "2026-07-01T00:00:00Z",
                                        "downloadUrl": "https://edge.forgecdn.net/bbb_v2.zip",
                                        "isAvailable": True,
                                    }
                                ]
                            }
                        ).encode()
                    )
                if url == "https://example.test/patreon.rss":
                    return _FakeHTTPResponse(rss_xml, headers={"Content-Type": "application/rss+xml"})
                if url == "https://api.github.com/repos/creator/sim-tools/releases/latest":
                    return _FakeHTTPResponse(gh_release)
                raise AssertionError(f"Unexpected URL: {url}")

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                # Direct CurseForge changelog helper
                cf_prov = CurseForgeProvider(config.curseforge)
                cf_notes = cf_prov.get_file_changelog("4242", "2002")
                assert cf_notes is not None
                self.assertIn("Fixed organized debug filter", cf_notes)

                # Controller check_updates(include_changelogs=True) populates all 3 providers!
                ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
                checks = ctrl.check_updates(include_changelogs=True)
                by_slug = {m.slug: c for m, c, e in checks if e is None and c is not None}
                self.assertIn("Fixed organized debug filter", by_slug["better-buildbuy"].changelog or "")
                self.assertIn("Fixed right-click needs", by_slug["ui-cheats"].changelog or "")
                self.assertIn("Life & Death", by_slug["sim-tools"].changelog or "")

                # TUI `u` opens the Updates & Changelogs view with all 3 changelogs visible before applying
                tui = LlamaPkgTUI(ctrl)
                tui.tab = 0
                tui._handle_action(None, ord("u"))
                self.assertTrue(tui.showing_updates)
                rows, _ = tui._build_rows_for_current_tab()
                joined = "\n".join(r[0] for r in rows)
                self.assertIn("Fixed organized debug filter", joined)
                self.assertIn("Fixed right-click needs", joined)
                self.assertIn("Life & Death", joined)
                tui._handle_action(None, 27)
                self.assertFalse(tui.showing_updates)

                # CLI `llamapkg update --check-only --changelog` prints all changelogs in text & JSON
                env = {
                    "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                    "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                    "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                    "LLAMAPKG_MODS_DIR": str(mods_dir),
                    "CURSEFORGE_API_KEY": "$2a$10$testkey1234567890",
                }
                out_txt = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out_txt):
                    rc = cli_main(["update", "--check-only", "--changelog"])
                self.assertEqual(rc, 0)
                txt = out_txt.getvalue()
                self.assertIn("changelog:", txt)
                self.assertIn("Fixed organized debug filter", txt)
                self.assertIn("Fixed right-click needs", txt)
                self.assertIn("Life & Death", txt)

                out_json = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(out_json):
                    rc = cli_main(["update", "--check-only", "--changelog", "--json"])
                self.assertEqual(rc, 0)
                payload = json.loads(out_json.getvalue())
                j_by_slug = {u["slug"]: u for u in payload["updates"]}
                self.assertIn("Fixed organized debug filter", j_by_slug["better-buildbuy"]["changelog"])

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_updates_dialog_renders_changelog_on_selection(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.providers.base import RemoteFile
        from llamapkg.ui.qt_app import LlamaPkgQtWindow, QtWidgets, UpdatesDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            pkg = root / "demo.package"
            pkg.write_bytes(b"demo")
            ctrl.add_mod(pkg, slug="better-buildbuy", category="utility")
            mod = ctrl.db.get_mod("better-buildbuy")
            assert mod is not None

            win = LlamaPkgQtWindow(ctrl)
            dlg = UpdatesDialog(ctrl, win, auto_check=False)
            try:
                chk = UpdateCheckResult(
                    slug=mod.slug,
                    provider="curseforge",
                    source_id="4242",
                    installed_version="v1.0",
                    installed_file_id="1001",
                    update_available=True,
                    latest_file=RemoteFile(
                        file_id="2002",
                        display_name="v2.0",
                        file_name="bbb_v2.zip",
                        download_url="https://edge.forgecdn.net/bbb_v2.zip",
                    ),
                    changelog="Patch 1.112 Compatibility\n• Fixed catalog search lag",
                )
                dlg.populate_checks([(mod, chk, None)])
                self.assertIn("Fixed catalog search lag", dlg.changelog_view.toPlainText())
                self.assertIn("v2.0", dlg.changelog_header.text())
            finally:
                dlg.close()
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
