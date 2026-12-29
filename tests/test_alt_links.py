# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Multi-Source / Alternate Mod Links (core, CLI, update fallback, TUI, and Qt6)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from llamapkg.alt_links import (
    add_alt_link_to_meta,
    format_alt_links_text,
    infer_link_provider,
    normalize_alt_links,
    parse_alt_link_spec,
    remove_alt_link_from_meta,
    resolve_alt_link,
)
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.providers.base import UpdateCheckResult
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


class TestMultiSourceAlternateLinks(unittest.TestCase):
    def test_parse_infer_deduplicate_remove_and_reject_unsafe_urls(self) -> None:
        self.assertEqual(infer_link_provider("https://www.patreon.com/deaderpool"), "patreon")
        self.assertEqual(infer_link_provider("https://creator.itch.io/sims-mod"), "itch")
        self.assertEqual(infer_link_provider("https://github.com/user/repo"), "github")
        self.assertEqual(infer_link_provider("https://simfileshare.net/download/123/"), "simfileshare")
        self.assertEqual(infer_link_provider("https://deaderpool-mccc.com/downloads.html"), "web")

        labeled = parse_alt_link_spec("Creator Site=https://deaderpool-mccc.com/downloads.html")
        self.assertEqual(labeled["label"], "Creator Site")
        self.assertEqual(labeled["provider"], "web")
        self.assertEqual(labeled["url"], "https://deaderpool-mccc.com/downloads.html")

        bare = parse_alt_link_spec("https://www.patreon.com/deaderpool")
        self.assertEqual(bare["label"], "Patreon")
        self.assertEqual(bare["provider"], "patreon")

        with self.assertRaises(ValueError):
            parse_alt_link_spec("Evil=javascript:alert(1)")
        with self.assertRaises(ValueError):
            parse_alt_link_spec("file:///etc/passwd")

        # Multiline parsing & deduplication
        links = normalize_alt_links(
            "Creator Site=https://deaderpool-mccc.com/\n"
            "https://deaderpool-mccc.com\n"
            "Patreon=https://www.patreon.com/deaderpool\n"
        )
        self.assertEqual(len(links), 2)
        self.assertIn("Creator Site=https://deaderpool-mccc.com/", format_alt_links_text(links))

        meta, added = add_alt_link_to_meta({}, "Docs=https://deaderpool-mccc.com/docs")
        self.assertEqual(added["label"], "Docs")
        meta, _ = add_alt_link_to_meta(meta, "https://www.patreon.com/deaderpool")
        self.assertEqual(len(meta["alt_links"]), 2)
        self.assertEqual(resolve_alt_link(meta["alt_links"], "patreon")["provider"], "patreon")
        self.assertEqual(resolve_alt_link(meta["alt_links"], "1")["label"], "Docs")

        meta, removed = remove_alt_link_from_meta(meta, "Docs")
        self.assertIsNotNone(removed)
        self.assertEqual(len(meta["alt_links"]), 1)

    def test_cli_meta_open_page_preservation_update_fallback_and_tui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            pkg = root / "mccc.package"
            pkg.write_bytes(b"DBPF" + b"\x00" * 92)
            ctrl.add_mod(pkg, slug="mccc", category="utility")
            ctrl.update_and_link_mod(
                "mccc",
                provider="curseforge",
                curseforge_id="123456",
                source_url="https://www.curseforge.com/sims4/mods/mccc",
                alt_links=[
                    {"label": "Creator Site", "url": "https://deaderpool-mccc.com/downloads.html"},
                    {"label": "Patreon", "url": "https://www.patreon.com/deaderpool"},
                ],
            )
            mod = ctrl.db.get_mod("mccc")
            assert mod is not None
            self.assertEqual(len(mod.alt_links), 2)

            # Updating primary fields without passing alt_links must preserve them!
            ctrl.update_and_link_mod(
                "mccc",
                name="MC Command Center",
                provider="curseforge",
                curseforge_id="123456",
                source_url="https://www.curseforge.com/sims4/mods/mccc",
            )
            mod_after = ctrl.db.get_mod("mccc")
            assert mod_after is not None
            self.assertEqual(len(mod_after.alt_links), 2)

            # CLI meta --add-link / --remove-link & open-page --alt --print-only
            env_patch = {
                "XDG_CONFIG_HOME": str(paths.config_dir.parent),
                "XDG_DATA_HOME": str(paths.data_dir.parent),
                "XDG_CACHE_HOME": str(paths.cache_dir.parent),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }
            # Point CLI directly at our isolated paths via AppPaths.resolve patch
            with mock.patch("llamapkg.cli.AppPaths.resolve", return_value=paths):
                buf = io.StringIO()
                with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "meta",
                            "mccc",
                            "--add-link",
                            "GitHub=https://github.com/deaderpool/mccc",
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                meta_out = json.loads(buf.getvalue())
                self.assertEqual(len(meta_out["alt_links"]), 3)

                buf2 = io.StringIO()
                with contextlib.redirect_stdout(buf2):
                    rc2 = cli_main(["open-page", "mccc", "--alt", "Creator Site", "--print-only"])
                self.assertEqual(rc2, 0)
                self.assertEqual(buf2.getvalue().strip(), "https://deaderpool-mccc.com/downloads.html")

                buf3 = io.StringIO()
                with contextlib.redirect_stdout(buf3):
                    rc3 = cli_main(["open-page", "mccc", "--all", "--print-only", "--json"])
                self.assertEqual(rc3, 0)
                all_out = json.loads(buf3.getvalue())
                self.assertEqual(len(all_out["links"]), 4)  # 1 primary + 3 alt

                # Remove one alt link via CLI
                buf4 = io.StringIO()
                with contextlib.redirect_stdout(buf4):
                    rc4 = cli_main(["meta", "mccc", "--remove-link", "GitHub", "--json"])
                self.assertEqual(rc4, 0)
                self.assertEqual(len(json.loads(buf4.getvalue())["alt_links"]), 2)

            # Optional multi-source update check fallback spots hotfix on alternate link even when primary is up to date!
            primary_up_to_date = UpdateCheckResult(
                slug="mccc",
                provider="curseforge",
                source_id="123456",
                installed_version="2026.1.0",
                installed_file_id="1",
                update_available=False,
            )
            fake_alt_hits = [
                {
                    "label": "Creator Site",
                    "provider": "web",
                    "url": "https://deaderpool-mccc.com/downloads.html",
                    "update_available": True,
                    "latest_version": "2026.1.1-hotfix",
                    "message": "New hotfix release posted on creator site",
                }
            ]
            with (
                mock.patch("llamapkg.providers.curseforge.CurseForgeProvider.check_update", return_value=primary_up_to_date),
                mock.patch("llamapkg.alt_links.check_alt_links_for_updates", return_value=fake_alt_hits),
            ):
                checks = ctrl.check_updates(check_alt_links=True)
            self.assertEqual(len(checks), 1)
            _, chk, err = checks[0]
            self.assertIsNone(err)
            assert chk is not None
            self.assertTrue(chk.update_available)
            self.assertTrue(chk.requires_manual_download)
            self.assertEqual(chk.manual_download_url, "https://deaderpool-mccc.com/downloads.html")
            self.assertIn("Creator Site", chk.note or "")

            # TUI Mod Info displays AltLink rows and 'O' opens the first alternate link
            tui = LlamaPkgTUI(ctrl)
            tui.inspecting_slug = "mccc"
            rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("AltLink[1]: Creator Site" in r[0] for r in rows))
            with mock.patch("llamapkg.ui.controller.open_in_browser", return_value=(True, "Opened")) as open_mock:
                tui._handle_action(None, ord("a"))
            open_mock.assert_called_once_with("https://deaderpool-mccc.com/downloads.html")

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_edit_and_info_dialogs_manage_and_open_alt_links(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import EditModDialog, ModInfoDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            pkg = root / "rpo.package"
            pkg.write_bytes(b"DBPF" + b"\x00" * 92)
            ctrl.add_mod(pkg, slug="rpo")

            edit_dlg = EditModDialog(ctrl, "rpo")
            try:
                edit_dlg.show()
                edit_dlg.alt_links_input.setPlainText(
                    "Creator Site=https://lumpinoumods.com/rpo\nhttps://www.patreon.com/lumpinou"
                )
                edit_dlg._on_save()
            finally:
                edit_dlg.close()

            mod = ctrl.db.get_mod("rpo")
            assert mod is not None
            self.assertEqual(len(mod.alt_links), 2)

            info_dlg = ModInfoDialog(ctrl, "rpo")
            try:
                info_dlg.show()
                app.processEvents()
                btn_texts = [b.text() for b in info_dlg.findChildren(QtWidgets.QPushButton)]
                self.assertIn("Creator Site (web)", btn_texts)
                self.assertIn("Patreon (patreon)", btn_texts)
            finally:
                info_dlg.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
