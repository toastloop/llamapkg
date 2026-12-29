# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for UI toolkit resolution, shared controller, curses TUI, and offscreen Qt6 GUI."""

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

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths, CurseForgeConfig, load_config, set_config_value
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.ui import (
    LlamaPkgController,
    ToolkitProbe,
    ToolkitUnavailableError,
    probe_gui_toolkits,
    resolve_gui_toolkit,
)
from llamapkg.ui.icons import ICON_SVGS, make_qt_icon
from llamapkg.ui.theme import build_gtk_css, build_qt_stylesheet
from llamapkg.ui.tui import LlamaPkgTUI


class TestToolkitResolutionAndController(unittest.TestCase):
    def test_resolve_gui_toolkit_desktop_preference_and_fallbacks(self) -> None:
        both = ToolkitProbe(qt_binding="PyQt6", gtk4_available=True, adwaita_available=True)
        qt_only = ToolkitProbe(qt_binding="PyQt6", gtk4_available=False, adwaita_available=False)
        gtk_only = ToolkitProbe(qt_binding=None, gtk4_available=True, adwaita_available=True)
        none_avail = ToolkitProbe(qt_binding=None, gtk4_available=False, adwaita_available=False)

        self.assertEqual(resolve_gui_toolkit("auto", desktop_env="KDE", probe=both, platform="linux")[0], "qt")
        self.assertEqual(resolve_gui_toolkit("auto", desktop_env="GNOME", probe=both, platform="linux")[0], "gtk")
        self.assertEqual(resolve_gui_toolkit("auto", desktop_env="GNOME", probe=qt_only, platform="linux")[0], "qt")
        self.assertEqual(resolve_gui_toolkit("auto", desktop_env="KDE", probe=gtk_only, platform="linux")[0], "gtk")
        self.assertEqual(resolve_gui_toolkit("qt", desktop_env="GNOME", probe=both, platform="linux")[0], "qt")
        self.assertEqual(resolve_gui_toolkit("gtk", desktop_env="KDE", probe=both, platform="linux")[0], "gtk")

        with self.assertRaises(ToolkitUnavailableError):
            resolve_gui_toolkit("gtk", probe=qt_only)
        with self.assertRaises(ToolkitUnavailableError):
            resolve_gui_toolkit("qt", probe=gtk_only)
        with self.assertRaises(ToolkitUnavailableError):
            resolve_gui_toolkit("auto", probe=none_avail)

    def test_ui_toolkit_config_persistence_and_cli_check_toolkits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            set_config_value("ui.toolkit", "qt", paths)
            loaded = load_config(paths, env={})
            self.assertEqual(loaded.ui.toolkit, "qt")

            overridden = load_config(paths, env={"LLAMAPKG_GUI_TOOLKIT": "gtk"})
            self.assertEqual(overridden.ui.toolkit, "gtk")

            out, err = io.StringIO(), io.StringIO()
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli_main(["gui", "--check-toolkits", "--json"])
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["tui_available"])
            self.assertIn("qt_available", payload)
            self.assertIn("gtk4_available", payload)
            if payload["qt_available"] or payload["gtk4_available"]:
                self.assertEqual(code, 0)

    def test_controller_and_tui_view_models(self) -> None:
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
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            controller = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            for slug, cat in (("xml-injector", "library"), ("mccc", "utility"), ("rpo", "gameplay")):
                p = root / f"{slug}.package"
                p.write_bytes(f"data-{slug}".encode())
                controller.add_mod(p, slug=slug, category=cat)

            self.assertEqual(controller.summary().total_mods, 3)
            self.assertEqual([m.slug for m in controller.list_mods(category="utility")], ["mccc"])

            mod, _ = controller.toggle_mod("rpo")
            self.assertFalse(mod.enabled)
            self.assertEqual([m.slug for m in controller.list_mods(state="disabled")], ["rpo"])
            controller.toggle_mod("rpo")

            # Verify TUI renders all 8 tabs cleanly without a TTY.
            tui = LlamaPkgTUI(controller)
            for tab_idx in range(8):
                tui.tab = tab_idx
                rows, details = tui._build_rows_for_current_tab()
                self.assertTrue(len(rows) >= 1)
                self.assertIsInstance(details, list)

            # Verify TUI Tray tab scan (`s`), Mods Enable/Disable All (`D`/`E`), and Settings cycling (`Space`).
            tray_dir = mods_dir.parent / "Tray"
            tray_dir.mkdir(parents=True, exist_ok=True)
            (tray_dir / "0x00000001!0x99887766.trayitem").write_bytes(b"raw")
            (tray_dir / "0x00000000!0x99887766.blueprint").write_bytes(b"bp")
            tui.tab = 1
            tui._handle_action(None, ord("s"))
            self.assertEqual(len(controller.list_tray_items()), 1)

            # Verify Tray Item Inspector in controller and TUI (`v` overlay on Tray tab).
            tray_slug = controller.list_tray_items()[0].slug
            tinfo = controller.inspect_tray_item(tray_slug)
            self.assertEqual(len(tinfo.files), 2)
            self.assertEqual(tinfo.kind, "Lot")
            self.assertTrue(all(f.deployed_exists for f in tinfo.files))
            self.assertEqual(tinfo.files[0].status_label, "In-Game File")

            tui.selected = 0
            tui._handle_action(None, ord("v"))
            self.assertEqual(tui.inspecting_tray_slug, tray_slug)
            tinsp_rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("Tray Item Inspector" in r[0] for r in tinsp_rows))
            self.assertTrue(any("In-Game File" in r[0] for r in tinsp_rows))
            tui._handle_action(None, ord("v"))
            self.assertIsNone(tui.inspecting_tray_slug)

            tui.tab = 0
            tui._handle_action(None, ord("D"))
            self.assertEqual(controller.summary().enabled_mods, 0)
            tui._handle_action(None, ord("E"))
            self.assertEqual(controller.summary().enabled_mods, 3)

            tui.tab = 6  # Settings tab: index 3 = deploy_mode, index 4 = ui_toolkit
            tui.selected = 3
            tui._handle_action(None, ord(" "))
            self.assertEqual(controller.load_persisted_config().deploy_mode, "hardlink")
            tui.selected = 4
            tui._handle_action(None, ord(" "))
            self.assertEqual(controller.load_persisted_config().ui.toolkit, "qt")

            tui.tab = 0
            tui._cycle_category_filter()
            self.assertNotEqual(tui.category_filter, "all")

            # Verify Mod File Inspector in controller and TUI (`v` overlay).
            info = controller.inspect_mod("mccc")
            self.assertEqual(len(info.files), 1)
            self.assertTrue(info.files[0].deployed_exists)
            self.assertTrue(info.files[0].is_symlink)
            self.assertEqual(info.files[0].status_label, "Symlink OK")

            tui.category_filter = "all"
            tui.selected = 0
            tui._handle_action(None, ord("v"))
            self.assertIsNotNone(tui.inspecting_slug)
            insp_rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("Mod File Inspector" in r[0] for r in insp_rows))
            self.assertTrue(any("Symlink OK" in r[0] for r in insp_rows))
            tui._handle_action(None, ord("v"))
            self.assertIsNone(tui.inspecting_slug)

            # Verify TUI Log Picker (`n`/`p` cycling across multiple exception logs).
            game_dir = mods_dir.parent
            (game_dir / "lastException_old.txt").write_text(
                "<root><report><desyncdata>ValueError: old boom</desyncdata></report></root>",
                encoding="utf-8",
            )
            (game_dir / "lastUIException.txt").write_text(
                "<root><report><desyncdata>KeyError: ui boom</desyncdata></report></root>",
                encoding="utf-8",
            )
            tui.tab = 4
            tui.log_entries = []
            tui.cached_log = None
            rows_a, _ = tui._build_rows_for_current_tab()
            self.assertEqual(len(tui.log_entries), 2)
            first_log_name = tui.log_entries[0].path.name
            self.assertTrue(any(first_log_name in r[0] for r in rows_a))
            tui._handle_action(None, ord("n"))
            self.assertEqual(tui.active_log_index, 1)
            rows_b, _ = tui._build_rows_for_current_tab()
            second_log_name = tui.log_entries[1].path.name
            self.assertTrue(any(second_log_name in r[0] for r in rows_b))

            # Verify TUI Shift+O / Shift+T shortcuts open Mods/ and Tray/ in file manager.
            with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/xdg-open" if x == "xdg-open" else None), mock.patch("subprocess.Popen") as popen_mock:
                tui._handle_action(None, ord("O"))
                tui._handle_action(None, ord("T"))
                called_paths = [call.args[0][1] for call in popen_mock.call_args_list]
                self.assertIn(str(mods_dir), called_paths)
                self.assertIn(str(tray_dir), called_paths)

            # Test controller rename (display name + slug) & linking to Patreon / Web / CurseForge.
            updated = controller.update_and_link_mod(
                "mccc",
                name="MC Command Center",
                new_slug="mc-command-center",
                version="2026.2.0",
                category="utility",
                provider="web",
                source_url="https://deaderpool-mccc.com/downloads.html",
                file_pattern="*McCmdCenter*",
            )
            self.assertEqual(updated.name, "MC Command Center")
            self.assertEqual(updated.slug, "mc-command-center")
            self.assertEqual(updated.source_provider, "web")
            self.assertTrue((mods_dir / "mc-command-center" / "mccc.package").is_symlink())
            self.assertFalse((mods_dir / "mccc").exists())

    def test_controller_remote_search_install_and_apply_updates(self) -> None:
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

            def __enter__(self) -> _FakeHTTPResponse:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        def _zip_bytes(entries: dict[str, bytes]) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for name, data in entries.items():
                    zf.writestr(name, data)
            return buf.getvalue()

        cf_v1_zip = _zip_bytes({"bbb.package": b"v1"})
        cf_v2_zip = _zip_bytes({"bbb.package": b"v2"})
        web_zip = _zip_bytes({"custom_mod.package": b"web-v1"})
        stage = {"cf_latest_id": 7001}

        def fake_urlopen(req, timeout=20.0):
            url = req.full_url
            if "/v1/mods/search" in url:
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": 8080,
                                    "slug": "better-buildbuy",
                                    "name": "Better BuildBuy",
                                    "authors": [{"name": "TwistedMexi"}],
                                    "downloadCount": 123456,
                                    "allowModDistribution": True,
                                    "categories": [{"name": "Build/Buy"}],
                                    "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/better-buildbuy"},
                                }
                            ]
                        }
                    ).encode()
                )
            if url.endswith("/v1/mods/8080"):
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": {
                                "id": 8080,
                                "slug": "better-buildbuy",
                                "name": "Better BuildBuy",
                                "allowModDistribution": True,
                                "categories": [{"name": "Build/Buy"}],
                                "links": {"websiteUrl": "https://www.curseforge.com/sims4/mods/better-buildbuy"},
                            }
                        }
                    ).encode()
                )
            if "/v1/mods/8080/files" in url:
                fid = stage["cf_latest_id"]
                ver = "v1.0" if fid == 7001 else "v2.0"
                fname = "bbb_v1.zip" if fid == 7001 else "bbb_v2.zip"
                return _FakeHTTPResponse(
                    json.dumps(
                        {
                            "data": [
                                {
                                    "id": fid,
                                    "displayName": ver,
                                    "fileName": fname,
                                    "downloadUrl": f"https://edge.forgecdn.net/{fname}",
                                    "isAvailable": True,
                                }
                            ]
                        }
                    ).encode()
                )
            if url == "https://edge.forgecdn.net/bbb_v1.zip":
                return _FakeHTTPResponse(cf_v1_zip, headers={"Content-Type": "application/zip"})
            if url == "https://edge.forgecdn.net/bbb_v2.zip":
                return _FakeHTTPResponse(cf_v2_zip, headers={"Content-Type": "application/zip"})
            if url == "https://creator.example/files/MyMod_v1.0.zip":
                return _FakeHTTPResponse(
                    web_zip,
                    headers={"Content-Type": "application/zip", "ETag": '"etag-v1"'},
                )
            raise AssertionError(f"Unexpected URL: {url}")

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
            config = AppConfig(
                mods_dir=mods_dir,
                deploy_mode="symlink",
                curseforge=CurseForgeConfig(api_key="$2a$10$testkey1234567890"),
            )
            controller = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                # 1. Search CurseForge
                found = controller.search_remote("Better BuildBuy")
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].mod_id, "8080")

                # 2. Install from CurseForge ID
                res_cf = controller.install_remote("8080")
                self.assertEqual(res_cf.status, "installed")
                assert res_cf.mod is not None
                self.assertEqual(res_cf.mod.slug, "better-buildbuy")
                self.assertEqual(res_cf.mod.version, "v1.0")
                self.assertEqual(res_cf.mod.categories, ["build-buy"])

                # 3. Install from direct archive URL
                res_web = controller.install_remote("https://creator.example/files/MyMod_v1.0.zip", slug="my-web-mod")
                self.assertEqual(res_web.status, "installed")
                assert res_web.mod is not None
                self.assertEqual(res_web.mod.source_provider, "web")
                self.assertEqual(res_web.mod.slug, "my-web-mod")

                # 4. Publish v2.0 on CurseForge and apply updates
                stage["cf_latest_id"] = 7002
                applied = controller.apply_updates(slugs=["better-buildbuy"], open_manual=False)
                self.assertEqual(len(applied), 1)
                self.assertEqual(applied[0].status, "updated")
                self.assertEqual(applied[0].new_version, "v2.0")
                updated_mod = controller.db.get_mod("better-buildbuy")
                assert updated_mod is not None
                self.assertEqual(updated_mod.version, "v2.0")

                # 5. Export lockfile, wipe a fresh target machine, preview dry-run & restore via controller!
                lock_file = root / "exported-lock.json"
                controller.export_lockfile(lock_file)

                # Fresh workspace on "second machine"
                root2 = root / "machine2"
                paths2 = AppPaths(
                    config_dir=root2 / "cfg",
                    data_dir=root2 / "data",
                    cache_dir=root2 / "cache",
                )
                mods_dir2 = root2 / "The Sims 4" / "Mods"
                mods_dir2.mkdir(parents=True)
                (mods_dir2 / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
                cfg2 = AppConfig(
                    mods_dir=mods_dir2,
                    deploy_mode="symlink",
                    curseforge=CurseForgeConfig(api_key="$2a$10$testkey1234567890"),
                )
                ctrl2 = LlamaPkgController(paths=paths2, config=cfg2, explicit_mods_dir=mods_dir2)

                dry_rep = ctrl2.restore_lockfile(lock_file, dry_run=True)
                self.assertEqual(len(dry_rep.items), 2)
                self.assertTrue(all(i.status == "would-install" for i in dry_rep.items))

                live_rep = ctrl2.restore_lockfile(lock_file, dry_run=False)
                self.assertEqual(live_rep.installed_count, 2)
                self.assertEqual(live_rep.error_count, 0)
                restored_cf = ctrl2.db.get_mod("better-buildbuy")
                assert restored_cf is not None
                self.assertEqual(restored_cf.categories, ["build-buy"])
                self.assertTrue(restored_cf.enabled)

                # 6. Probe custom website / direct archive URL transparently.
                diag = controller.probe_web_url("https://creator.example/files/MyMod_v1.0.zip")
                self.assertTrue(diag.ok)
                self.assertEqual(diag.status_code, 200)
                self.assertIn("etag=", diag.diagnosis.lower())


@unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 (PyQt6/PySide6) not installed")
class TestQt6OffscreenGUI(unittest.TestCase):
    def test_qt6_window_instantiates_populates_and_toggles_offscreen(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import (
            AdoptModsDialog,
            BisectStartDialog,
            CurseForgeMatchDialog,
            DuplicatesDialog,
            EditModDialog,
            LlamaPkgQtWindow,
            ModInfoDialog,
            PackDisablerDialog,
            PatchDayDialog,
            PolyScanDialog,
            QtCore,
            QtWidgets,
            QuickPreviewDialog,
            RemoteInstallDialog,
            RestoreLockfileDialog,
            SavesBackupDialog,
            TrashDialog,
            TrayInfoDialog,
            UpdatesDialog,
        )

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
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            controller = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            for slug, cat in (("mccc", "utility"), ("rpo", "gameplay")):
                p = root / f"{slug}.package"
                p.write_bytes(b"pkg")
                controller.add_mod(p, slug=slug, category=cat)

            win = LlamaPkgQtWindow(controller)
            try:
                # Both Mods and Tray default to Card Grid View.
                self.assertEqual(win.mods_view_stack.currentIndex(), 1)
                self.assertTrue(win.btn_view_grid.isChecked())
                self.assertFalse(win.btn_view_list.isChecked())
                self.assertEqual(win.tray_view_stack.currentIndex(), 1)
                self.assertTrue(win.btn_tray_view_grid.isChecked())
                self.assertFalse(win.btn_tray_view_list.isChecked())

                self.assertEqual(win.mods_table.rowCount(), 2)
                # Filter by search input.
                win.search_input.setText("mccc")
                self.assertEqual(win.mods_table.rowCount(), 1)
                win.search_input.setText("")
                self.assertEqual(win.mods_table.rowCount(), 2)

                # Toggle selected row off and verify DB + UI update.
                win.mods_table.selectRow(0)
                slug = win._selected_mod_slug()
                self.assertIsNotNone(slug)
                win._on_toggle_selected()
                assert slug is not None
                toggled = controller.db.get_mod(slug)
                assert toggled is not None
                self.assertFalse(toggled.enabled)

                # Test EditModDialog offscreen: rename display name, select multiple categories + custom tag, & link to Patreon!
                dlg = EditModDialog(controller, "rpo", win)
                dlg.name_input.setText("Relationship & Pregnancy Overhaul")
                self.assertTrue(dlg.category_checkboxes["gameplay"].isChecked())
                dlg.category_checkboxes["utility"].setChecked(True)
                dlg.custom_categories_input.setText("occult, Story")
                dlg.requires_input.setText("mccc")
                dlg.notes_input.setText("Core relationship overhaul")
                dlg.provider_combo.setCurrentText("patreon")
                dlg.url_input.setText("https://www.patreon.com/c/lumpinou")
                dlg.pattern_input.setText("*Lumpinou*RPO*")
                dlg._on_save()
                self.assertIsNotNone(dlg.saved_mod)
                self.assertEqual(dlg.saved_mod.name, "Relationship & Pregnancy Overhaul")
                self.assertEqual(
                    dlg.saved_mod.categories,
                    ["gameplay", "occult", "story", "utility"],
                )
                self.assertEqual(dlg.saved_mod.requires, ["mccc"])
                self.assertEqual(dlg.saved_mod.notes, "Core relationship overhaul")
                self.assertEqual(dlg.saved_mod.source_provider, "patreon")
                win.refresh_all()
                # Verify table displays all comma-separated categories.
                cat_cells = [
                    win.mods_table.item(r, 3).text()
                    for r in range(win.mods_table.rowCount())
                ]
                self.assertIn("gameplay, occult, story, utility", cat_cells)
                dlg.close()

                # Save empty vanilla profile and inspect logs cleanly.
                win._on_save_vanilla()
                self.assertEqual(win.profiles_list.count(), 1)
                win._on_inspect_logs()
                self.assertIn("No lastException", win.logs_output.toPlainText())

                # Test Settings tab offscreen: update mods dir, tray dir, deploy mode, toolkit, downloads dir, and CurseForge key.
                dl_dir = root / "CustomDownloads"
                dl_dir.mkdir()
                custom_tray = root / "CustomTray"
                custom_tray.mkdir()
                win.set_mods_dir_input.setText(str(mods_dir))
                win.set_tray_dir_input.setText(str(custom_tray))
                win.set_downloads_dir_input.setText(str(dl_dir))
                win.set_deploy_mode_combo.setCurrentText("copy")
                win.set_toolkit_combo.setCurrentText("gtk")
                win.set_cf_key_input.setText("$2a$10$guiTestKey123456")
                win.set_cf_timeout_input.setText("30")
                win._on_save_settings()

                persisted = controller.load_persisted_config()
                self.assertEqual(persisted.mods_dir, mods_dir)
                self.assertEqual(persisted.tray_dir, custom_tray)
                self.assertEqual(controller.tray_dir, custom_tray)
                self.assertEqual(persisted.browser_downloads_dir, dl_dir)
                self.assertEqual(persisted.deploy_mode, "copy")
                self.assertEqual(persisted.ui.toolkit, "gtk")
                self.assertEqual(persisted.curseforge.api_key, "$2a$10$guiTestKey123456")
                self.assertEqual(persisted.curseforge.timeout_seconds, 30.0)
                self.assertIn("copy", win.header_label.text())

                # Reload resets unsaved form edits back to persisted values.
                win.set_deploy_mode_combo.setCurrentText("symlink")
                win.set_tray_dir_input.setText("")
                win._load_settings_fields()
                self.assertEqual(win.set_deploy_mode_combo.currentText(), "copy")
                self.assertEqual(win.set_tray_dir_input.text(), str(custom_tray))

                # Test RemoteInstallDialog and UpdatesDialog offscreen rendering.
                from llamapkg.providers.base import RemoteMod
                from llamapkg.ui.controller import UpdateApplyItem

                rdlg = RemoteInstallDialog(controller, win)
                rdlg.populate_results(
                    [
                        RemoteMod(
                            provider="curseforge",
                            mod_id="8080",
                            slug="better-buildbuy",
                            name="Better BuildBuy",
                            authors=["TwistedMexi"],
                            download_count=42000,
                            allow_distribution=True,
                            categories=["Build/Buy"],
                        )
                    ]
                )
                self.assertEqual(rdlg.results_table.rowCount(), 1)
                self.assertEqual(rdlg.results_table.item(0, 4).text(), "Direct")
                rdlg.close()

                udlg = UpdatesDialog(controller, win, auto_check=False)
                udlg.populate_apply_results(
                    [
                        UpdateApplyItem(
                            slug="better-buildbuy",
                            provider="curseforge",
                            status="updated",
                            old_version="v1.0",
                            new_version="v2.0",
                            message="Updated v1.0 -> v2.0",
                        )
                    ]
                )
                self.assertEqual(udlg.updates_table.rowCount(), 1)
                self.assertIn("Applied 1 update(s)", udlg.feedback_label.text())
                udlg.close()

                # Test CurseForgeMatchDialog offscreen rendering.
                from llamapkg.match import CurseForgeAutoMatchItem, CurseForgeAutoMatchReport

                mdlg = CurseForgeMatchDialog(controller, win, auto_scan=False)
                mdlg.populate_report(
                    CurseForgeAutoMatchReport(
                        dry_run=True,
                        scanned_mods=2,
                        scanned_files=2,
                        matched=[
                            CurseForgeAutoMatchItem(
                                slug="mccc",
                                local_name="mccc",
                                matched_file_rel="mccc.package",
                                fingerprint=123456,
                                remote_mod_id="99999",
                                remote_name="MC Command Center",
                                remote_url="https://www.curseforge.com/sims4/mods/mccc",
                                matched_file_id="100",
                                matched_version="v1.0",
                                latest_file_id="101",
                                latest_version="v2.0",
                                update_available=True,
                                categories=["utility"],
                                applied=False,
                            )
                        ],
                        unmatched_slugs=["rpo"],
                        skipped_already_linked=0,
                    )
                )
                self.assertEqual(mdlg.table.rowCount(), 1)
                self.assertTrue(mdlg.btn_apply.isEnabled())
                self.assertIn("1 CurseForge match(es)", mdlg.feedback_label.text())
                mdlg.close()

                # Test DuplicatesDialog offscreen: detect an unmanaged exact duplicate and move it to Trash!
                dup_file = mods_dir / "DuplicateCopy" / "mccc_copy.package"
                dup_file.parent.mkdir(parents=True, exist_ok=True)
                dup_file.write_bytes(b"pkg")  # identical to mccc.package / rpo.package
                ddlg = DuplicatesDialog(controller, win, on_changed=win.refresh_all, auto_scan=False)
                ddlg.populate_report(controller.scan_duplicates())
                self.assertGreaterEqual(ddlg.table.rowCount(), 2)
                # Ensure the unmanaged duplicate row is pre-checked and move it to Trash
                self.assertTrue(any(e.owner_slug is None for e in ddlg.selected_entries()))
                ddlg.trash_selected()
                self.assertFalse(dup_file.exists())
                ddlg.close()

                # Test PolyScanDialog offscreen rendering.
                from llamapkg.dbpf import PackagePolyRecord, PolyScanReport

                pdlg = PolyScanDialog(controller, win, on_changed=win.refresh_all, auto_scan=False)
                pdlg.populate_report(
                    PolyScanReport(
                        mods_dir=mods_dir,
                        threshold=15000,
                        scanned_packages=2,
                        mesh_packages=1,
                        items=[
                            PackagePolyRecord(
                                rel_path="rpo/rpo.package",
                                owner="rpo",
                                mesh_kind="CAS (GEOM)",
                                max_lod_polys=36000,
                                max_lod_vertices=24000,
                                total_polys=44000,
                                mesh_count=2,
                                severity="high",
                            )
                        ],
                    )
                )
                self.assertEqual(pdlg.table.rowCount(), 1)
                self.assertEqual(pdlg.table.item(0, 0).text(), "HIGH")
                self.assertTrue(pdlg.btn_disable_mod.isEnabled())
                pdlg.close()

                # Test PackDisablerDialog offscreen: check packs, add custom code, save & verify flag!
                pkdlg = PackDisablerDialog(controller, win)
                pkdlg.search_input.setText("Batuu")
                self.assertEqual(pkdlg.packs_list.count(), 1)
                pkdlg.packs_list.item(0).setCheckState(QtCore.Qt.CheckState.Checked)
                pkdlg.custom_input.setText("EP20")
                self.assertEqual(pkdlg.flag_output.text(), "-disablepacks:EP20,GP09")
                pkdlg._on_save()
                self.assertEqual(controller.get_disable_packs_flag(), "-disablepacks:EP20,GP09")
                pkdlg.close()

                # Test SavesBackupDialog offscreen: create backup, mutate save, restore with safety snapshot!
                saves_dir = mods_dir.parent / "saves"
                saves_dir.mkdir(parents=True, exist_ok=True)
                sfile = saves_dir / "Slot_00000002.save"
                sfile.write_bytes(b"HEALTHY-QT-SAVE-DATA")
                sdlg = SavesBackupDialog(controller, win)
                sdlg.label_input.setText("Pre-Mod Snapshot")
                sdlg.create_backup_now(sync=True)
                self.assertEqual(sdlg.table.rowCount(), 1)
                sfile.write_bytes(b"MODIFIED-AFTER-BACKUP")
                sdlg.table.selectRow(0)
                sdlg.restore_selected(skip_confirm=True)
                self.assertEqual(sfile.read_bytes(), b"HEALTHY-QT-SAVE-DATA")
                self.assertEqual(sdlg.table.rowCount(), 2)  # original + automatic safety backup
                sdlg.close()

                # Test PatchDayDialog offscreen: script mod + dependent mod cascaded while pure CC stays active!
                scr_dir = root / "script-lib"
                scr_dir.mkdir()
                (scr_dir / "core.ts4script").write_bytes(b"PK\x03\x04")
                (scr_dir / "core.package").write_bytes(b"core-pkg")
                controller.add_mod(scr_dir, slug="script-lib")
                dep_pkg = root / "dep_mod.package"
                dep_pkg.write_bytes(b"dep-pkg")
                controller.add_mod(dep_pkg, slug="dep-mod")
                controller.db.update_mod_details("dep-mod", requires=["script-lib"])

                pddlg = PatchDayDialog(controller, win, on_changed=win.refresh_all)
                self.assertEqual(pddlg.table.rowCount(), 2)
                pddlg.apply_safe_mode()
                self.assertFalse(controller.db.get_mod("script-lib").enabled)
                self.assertFalse(controller.db.get_mod("dep-mod").enabled)
                self.assertTrue(controller.db.get_mod("rpo").enabled)
                pddlg.close()
                controller.remove_mod("script-lib", permanent=True)
                controller.remove_mod("dep-mod", permanent=True)

                # Verify Qt6 Play Sims 4 button invokes Steam with saved -disablepacks flag!
                with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/steam" if x == "steam" else None), mock.patch("subprocess.Popen") as popen_mock:
                    win._on_play_game()
                    popen_mock.assert_called_once()
                    launched_cmd = popen_mock.call_args.args[0]
                    self.assertEqual(launched_cmd[:3], ["/usr/bin/steam", "-applaunch", "1222670"])
                    self.assertIn("-disablepacks:EP20,GP09", launched_cmd)

                # Test RestoreLockfileDialog offscreen dry-run preview rendering.
                lock_path = root / "qt-lock.json"
                controller.export_lockfile(lock_path)
                ldlg = RestoreLockfileDialog(controller, lock_path, win, auto_preview=False)
                ldlg.populate_report(controller.restore_lockfile(lock_path, dry_run=True))
                self.assertEqual(ldlg.table.rowCount(), 2)
                self.assertIn("Dry-run preview", ldlg.feedback_label.text())
                ldlg.close()

                # Test ModInfoDialog offscreen rendering.
                idlg = ModInfoDialog(controller, "rpo", win)
                self.assertEqual(idlg.files_table.rowCount(), 1)
                self.assertEqual(idlg.files_table.item(0, 0).text(), "package")
                self.assertIn("rpo.package", idlg.files_table.item(0, 1).text())
                idlg.close()

                # Test AdoptModsDialog offscreen: preview ungrouped vs grouped loose CC + default categories, then adopt.
                (mods_dir / "hair_alpha.package").write_bytes(b"hair1")
                (mods_dir / "couch_modern.package").write_bytes(b"couch1")
                adlg = AdoptModsDialog(controller, win, on_adopted=win.refresh_all)
                # Without group_loose, the 2 loose files preview as 2 separate packages.
                self.assertEqual(len(adlg.last_report.adopted), 2)
                self.assertTrue(adlg.last_report.dry_run)
                # With group_loose='loose-cc' and default categories, they bundle into 1 package!
                adlg.group_loose_input.setText("loose-cc")
                adlg.categories_input.setText("cas, build-buy")
                adlg.run_preview()
                self.assertEqual(len(adlg.last_report.adopted), 1)
                self.assertEqual(adlg.last_report.adopted[0].slug, "loose-cc")
                self.assertEqual(adlg.last_report.adopted[0].file_count, 2)
                # Execute live adopt and verify DB + categories!
                adlg.run_adopt()
                adopted_mod = controller.db.get_mod("loose-cc")
                self.assertIsNotNone(adopted_mod)
                assert adopted_mod is not None
                self.assertEqual(adopted_mod.categories, ["build-buy", "cas"])
                self.assertEqual(len(adopted_mod.files), 2)
                adlg.close()

                # Test Log Picker dropdown in Qt6 with multiple exception logs.
                gdir = mods_dir.parent
                (gdir / "lastException_1.txt").write_text(
                    "<root><report><desyncdata>ValueError: first error</desyncdata></report></root>",
                    encoding="utf-8",
                )
                (gdir / "lastUIException_2.txt").write_text(
                    "<root><report><desyncdata>RuntimeError: second ui error</desyncdata></report></root>",
                    encoding="utf-8",
                )
                win.logs_output.clear()
                win.tabs.setCurrentIndex(3)
                self.assertEqual(win.log_file_combo.count(), 2)
                text0 = win.logs_output.toPlainText()
                self.assertIn("Report #1:", text0)
                win.log_file_combo.setCurrentIndex(1)
                text1 = win.logs_output.toPlainText()
                self.assertNotEqual(text0, text1)

                # Test BisectStartDialog offscreen: pin a specific mod + keep category, verify bisect state.
                for extra_slug, extra_cat in (("lib-core", "library"), ("mod-x", "gameplay"), ("mod-y", "gameplay")):
                    ep = root / f"{extra_slug}.package"
                    ep.write_bytes(b"pkg")
                    controller.add_mod(ep, slug=extra_slug, category=extra_cat)
                controller.set_all_enabled(True)
                bdlg = BisectStartDialog(controller, win)
                self.assertTrue(bdlg.category_checkboxes["library"].isChecked())
                # Pin `mod-x` specifically via checkbox in mods_list!
                for idx in range(bdlg.mods_list.count()):
                    it = bdlg.mods_list.item(idx)
                    if it.data(QtCore.Qt.ItemDataRole.UserRole) == "mod-x":
                        it.setCheckState(QtCore.Qt.CheckState.Checked)
                self.assertIn("mod-x", bdlg.selected_keep_slugs())
                bdlg._on_start()
                self.assertIsNotNone(bdlg.result_action)
                bstate = bdlg.result_action.state
                self.assertIn("lib-core", bstate.keep_enabled)
                self.assertIn("mod-x", bstate.keep_enabled)
                self.assertNotIn("mod-x", bstate.suspects)
                bdlg.close()
                win.refresh_all()
                self.assertTrue(win.btn_bisect_start.isHidden())
                self.assertFalse(win.btn_bisect_reset.isHidden())
                controller.bisect_reset()
                win.refresh_all()
                self.assertFalse(win.btn_bisect_start.isHidden())
                self.assertTrue(win.btn_bisect_reset.isHidden())

                # Test category-scoped bulk toggle via the existing category filter dropdown!
                controller.set_all_enabled(True)
                win.refresh_all()
                self.assertEqual(win.btn_dis_all.text(), "Disable All")
                win.cat_filter.setCurrentText("library")
                self.assertEqual(win.btn_dis_all.text(), "Disable library")
                self.assertEqual(win.btn_en_all.text(), "Enable library")
                win._on_set_all(False)
                lib_mod = controller.db.get_mod("lib-core")
                gp_mod = controller.db.get_mod("mod-x")
                assert lib_mod is not None and gp_mod is not None
                self.assertFalse(lib_mod.enabled)
                self.assertTrue(gp_mod.enabled)
                win._on_set_all(True)
                lib_mod_after = controller.db.get_mod("lib-core")
                assert lib_mod_after is not None
                self.assertTrue(lib_mod_after.enabled)
                win.cat_filter.setCurrentText("all")
                self.assertEqual(win.btn_dis_all.text(), "Disable All")

                # Test recoverable Trash & Undo Delete via Qt6 TrashDialog!
                controller.remove_mod("mod-y")
                win.refresh_all()
                self.assertIn("Trash (", win.btn_trash.text())
                tdlg = TrashDialog(controller, win, on_changed=win.refresh_all)
                self.assertGreaterEqual(tdlg.table.rowCount(), 1)
                tdlg.table.selectRow(0)
                tdlg.restore_selected()
                self.assertIsNotNone(controller.db.get_mod("mod-y"))
                tdlg.close()

                # Test Custom Cover Photo + Card Grid View switching offscreen!
                from llamapkg.ui.qt_app import QtGui

                sample_png = root / "sample_cover.png"
                img = QtGui.QImage(16, 16, QtGui.QImage.Format.Format_RGB32)
                img.fill(QtGui.QColor("#10B981"))
                self.assertTrue(img.save(str(sample_png), "PNG"))
                saved_cover = controller.set_mod_cover("rpo", sample_png)
                self.assertTrue(saved_cover.is_file())
                self.assertTrue(controller.has_custom_cover("rpo"))
                self.assertEqual(controller.get_mod_cover_path("rpo"), saved_cover)

                win.set_mods_view_mode("grid")
                self.assertEqual(win.mods_view_stack.currentIndex(), 1)
                self.assertGreaterEqual(len(win._grid_cards), 2)
                win._on_select_grid_card("rpo")
                self.assertEqual(win._selected_mod_slug(), "rpo")

                # Regression test for Issue #6: editing mod metadata AND renaming slug must preserve custom cover photo!
                controller.set_mod_priority("rpo", 700)
                ed_same = EditModDialog(controller, "rpo", win)
                self.assertTrue(ed_same.btn_clear_cover.isEnabled())
                self.assertFalse(ed_same.btn_clear_cover.autoDefault())
                ed_same.name_input.setText("RPO Edited")
                ed_same.notes_input.setText("Still has cover photo")
                ed_same._on_save()
                ed_same.close()
                self.assertTrue(controller.has_custom_cover("rpo"))
                self.assertEqual(controller.get_mod_cover_path("rpo"), saved_cover)

                # Renaming the mod's slug migrates the uploaded cover photo & preserves load_priority.
                ed_ren = EditModDialog(controller, "rpo", win)
                ed_ren.slug_input.setText("rpo-renamed")
                ed_ren.name_input.setText("RPO Renamed")
                ed_ren._on_save()
                ed_ren.close()
                self.assertTrue(controller.has_custom_cover("rpo-renamed"))
                self.assertFalse(controller.has_custom_cover("rpo"))
                migrated_cover = controller.get_mod_cover_path("rpo-renamed")
                self.assertIsNotNone(migrated_cover)
                assert migrated_cover is not None
                self.assertTrue(migrated_cover.is_file())
                renamed_mod = controller.db.get_mod("rpo-renamed")
                self.assertIsNotNone(renamed_mod)
                assert renamed_mod is not None
                self.assertEqual(renamed_mod.load_priority, 700)

                # Re-selecting the already-stored cover file itself must never self-delete.
                re_saved = controller.set_mod_cover("rpo-renamed", migrated_cover)
                self.assertTrue(re_saved.is_file())

                # Rename back to "rpo" so subsequent test assertions keep using "rpo".
                controller.update_and_link_mod("rpo-renamed", new_slug="rpo", name="RPO", provider="local")
                self.assertTrue(controller.has_custom_cover("rpo"))

                win.set_mods_view_mode("list")
                self.assertEqual(win.mods_view_stack.currentIndex(), 0)

                controller.clear_mod_cover("rpo")
                self.assertFalse(controller.has_custom_cover("rpo"))

                # Test Search by Inner Filename (matches `hair_alpha.package` inside `loose-cc`)!
                win.search_input.setText("hair_alpha.package")
                self.assertEqual(win.mods_table.rowCount(), 1)
                self.assertEqual(win.mods_table.item(0, 2).text(), "loose-cc")
                win.search_input.setText("")

                # Test Drag-and-Drop / Folder import onto Mods and Tray!
                dropped_mod_dir = root / "UnzippedCreatorMod"
                dropped_mod_dir.mkdir()
                (dropped_mod_dir / "creator_chair.package").write_bytes(b"chair-pkg")
                win._import_dropped_paths([dropped_mod_dir], target="mods")
                self.assertIsNotNone(controller.db.get_mod("unzippedcreatormod"))

                dropped_tray_dir = root / "DroppedLot"
                dropped_tray_dir.mkdir()
                (dropped_tray_dir / "0x00000001!0x55667788.trayitem").write_bytes(b"meta")
                win._import_dropped_paths([dropped_tray_dir], target="tray")
                self.assertTrue(
                    any(i.slug == "droppedlot" for i in controller.list_tray_items())
                )
                controller.remove_tray_item("droppedlot", permanent=True)

                # Test Tray tab offscreen: install a Tray archive, filter it, inspect detail, and remove.
                tray_zip = root / "CozyCottage.zip"
                with zipfile.ZipFile(tray_zip, "w") as zf:
                    zf.writestr("0x00000001!0x01.trayitem", b"tray-meta")
                    zf.writestr("0x00000001!0x01.blueprint", b"tray-bp")
                rec, _ = controller.add_tray_item(tray_zip, slug="cozy-cottage")
                self.assertEqual(rec.slug, "cozy-cottage")
                win.refresh_all()
                self.assertEqual(win.tray_table.rowCount(), 1)
                self.assertEqual(win.tray_table.item(0, 1).text(), "cozy-cottage")
                win.tray_search_input.setText("nonexistent")
                self.assertEqual(win.tray_table.rowCount(), 0)
                win.tray_search_input.setText("cozy")
                self.assertEqual(win.tray_table.rowCount(), 1)
                win.tray_table.selectRow(0)
                self.assertIn("0x00000001!0x01.trayitem", win.tray_detail_label.text())
                controller.remove_tray_item("cozy-cottage")
                win.tray_search_input.setText("")
                win.refresh_all()
                self.assertEqual(win.tray_table.rowCount(), 0)

                # Test `Scan Tray` button discovers in-game files created directly inside Tray/.
                tray_dir = controller.tray_dir
                assert tray_dir is not None
                tray_dir.mkdir(parents=True, exist_ok=True)
                (tray_dir / "0x00000001!0xabcdef0123456789.trayitem").write_bytes(b"raw")
                (tray_dir / "0x00000000!0xabcdef0123456789.blueprint").write_bytes(b"bp")
                # Embed a valid real JPEG inside a .bpi file with a 24-byte Sims 4 header!
                tmp_jpg = root / "lot_preview.jpg"
                jimg = QtGui.QImage(24, 24, QtGui.QImage.Format.Format_RGB32)
                jimg.fill(QtGui.QColor("#F59E0B"))
                self.assertTrue(jimg.save(str(tmp_jpg), "JPG"))
                (tray_dir / "0x00000002!0xabcdef0123456789.bpi").write_bytes(
                    b"\x00" * 24 + tmp_jpg.read_bytes()
                )
                win._on_scan_tray()
                self.assertEqual(win.tray_table.rowCount(), 1)
                self.assertEqual(win.tray_table.item(0, 3).text(), "in-game")
                self.assertIn("discovered 1 new item(s)", win.tray_detail_label.text())

                # Verify Tray auto-extracted cover photo & Card Grid View offscreen!
                scanned_slug = controller.list_tray_items()[0].slug
                tray_cover = controller.get_tray_cover_path(scanned_slug)
                self.assertIsNotNone(tray_cover)
                assert tray_cover is not None
                self.assertTrue(tray_cover.is_file())
                win.set_tray_view_mode("grid")
                self.assertEqual(win.tray_view_stack.currentIndex(), 1)
                self.assertEqual(len(win._tray_grid_cards), 1)
                win._on_select_tray_card(scanned_slug)
                self.assertEqual(win._selected_tray_slug(), scanned_slug)
                win.set_tray_view_mode("list")
                self.assertEqual(win.tray_view_stack.currentIndex(), 0)

                # Verify TrayInfoDialog offscreen rendering (preview photo, metadata, and live file rows).
                ti_dlg = TrayInfoDialog(controller, scanned_slug, win)
                self.assertEqual(ti_dlg.files_table.rowCount(), 3)
                self.assertEqual(ti_dlg.inspection.kind, "Lot")
                self.assertIsNotNone(ti_dlg.inspection.cover_path)
                ti_dlg.close()

                # Verify QuickPreviewDialog offscreen for both Mods (cycling + toggle) and Tray!
                all_mod_slugs = [m.slug for m in controller.list_mods()]
                self.assertGreaterEqual(len(all_mod_slugs), 2)
                qp_mod = QuickPreviewDialog(
                    controller,
                    kind="mod",
                    slugs=all_mod_slugs,
                    start_slug=all_mod_slugs[0],
                    parent=win,
                    on_changed=win.refresh_all,
                )
                self.assertEqual(qp_mod.current_slug, all_mod_slugs[0])
                qp_mod.next_item()
                self.assertEqual(qp_mod.current_slug, all_mod_slugs[1])
                qp_mod.prev_item()
                self.assertEqual(qp_mod.current_slug, all_mod_slugs[0])
                before_en = controller.db.get_mod(all_mod_slugs[0]).enabled
                qp_mod.toggle_current()
                self.assertNotEqual(controller.db.get_mod(all_mod_slugs[0]).enabled, before_en)
                qp_mod.toggle_current()  # restore
                qp_mod.close()

                qp_tray = QuickPreviewDialog(
                    controller,
                    kind="tray",
                    slugs=[scanned_slug],
                    start_slug=scanned_slug,
                    parent=win,
                )
                self.assertEqual(qp_tray.current_slug, scanned_slug)
                self.assertIn("Lot", qp_tray.state_pill.text())
                qp_tray.close()

                # Verify Open Folder invokes xdg-open for both Mods/ and Tray/.
                with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/xdg-open" if x == "xdg-open" else None), mock.patch("subprocess.Popen") as popen_mock:
                    ok_m, _ = controller.open_mods_folder()
                    ok_t, _ = controller.open_tray_folder()
                    self.assertTrue(ok_m)
                    self.assertTrue(ok_t)
                    called_paths = [call.args[0][1] for call in popen_mock.call_args_list]
                    self.assertIn(str(mods_dir), called_paths)
                    self.assertIn(str(tray_dir), called_paths)

                # Every bundled SVG icon decodes cleanly in Qt6!
                from llamapkg.ui.qt_app import QtGui

                for icon_name in ICON_SVGS:
                    icon = make_qt_icon(icon_name, QtGui)
                    self.assertFalse(icon.isNull(), msg=f"Qt6 failed to decode icon {icon_name!r}")
                self.assertIn("#10B981", build_qt_stylesheet())
            finally:
                win.close()
                app.processEvents()


@unittest.skipUnless(probe_gui_toolkits().gtk4_available, "GTK4 not installed")
class TestGtk4ThemeAndIcons(unittest.TestCase):
    def test_all_svg_icons_decode_and_gtk_css_parses_cleanly(self) -> None:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk  # type: ignore[import-not-found]

        from llamapkg.ui.icons import get_svg_bytes

        # Every bundled SVG icon must decode cleanly via Gdk.Texture.
        for icon_name in ICON_SVGS:
            tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(get_svg_bytes(icon_name)))
            self.assertGreater(tex.get_width(), 0, msg=f"GTK4 failed icon {icon_name!r}")
            self.assertGreater(tex.get_height(), 0, msg=f"GTK4 failed icon {icon_name!r}")

        # Validate GTK4 CSS parses with zero syntax errors.
        css_errors: list[str] = []
        provider = Gtk.CssProvider()
        provider.connect(
            "parsing-error",
            lambda _prov, _sec, err: css_errors.append(str(err)),
        )
        provider.load_from_string(build_gtk_css())
        self.assertEqual(css_errors, [], msg=f"GTK4 CSS parse errors: {css_errors}")

    def test_webp_and_misnamed_covers_normalize_and_decode_in_gtk4(self) -> None:
        import shutil
        import subprocess

        if not (shutil.which("ffmpeg") or shutil.which("dwebp") or shutil.which("magick")):
            self.skipTest("No WebP CLI transcoder installed")

        import gi  # type: ignore[import-not-found]

        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib  # type: ignore[import-not-found]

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
            ctrl.add_mod(pkg, slug="demo")

            src_png = root / "src.png"
            src_webp = root / "cover.webp"
            fake_jpg_webp = root / "misnamed_webp.jpg"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x10B981:s=24x24:d=1",
                    "-frames:v",
                    "1",
                    str(src_png),
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(src_png), str(src_webp)],
                check=True,
                capture_output=True,
            )
            fake_jpg_webp.write_bytes(src_webp.read_bytes())

            # 1. Existing pre-uploaded .webp file decodes cleanly via GTK-compatible cache helper
            raw_gtk = ctrl.get_gtk_compatible_cover_bytes(src_webp)
            assert raw_gtk is not None
            tex1 = Gdk.Texture.new_from_bytes(GLib.Bytes.new(raw_gtk))
            self.assertEqual((tex1.get_width(), tex1.get_height()), (24, 24))

            # 2. Uploading a misnamed WebP-saved-as-.jpg normalizes cleanly to PNG on save!
            saved = ctrl.set_mod_cover("demo", fake_jpg_webp)
            self.assertEqual(saved.suffix, ".png")
            tex2 = Gdk.Texture.new_from_bytes(GLib.Bytes.new(saved.read_bytes()))
            self.assertEqual((tex2.get_width(), tex2.get_height()), (24, 24))


class TestAccessibilityCompliance(unittest.TestCase):
    def test_a11y_helpers_wcag_contrast_and_focus_rings(self) -> None:
        from llamapkg.ui.a11y import (
            GUI_SHORTCUT_SECTIONS,
            TUI_SHORTCUT_SECTIONS,
            format_tooltip,
            qt_shortcut_to_aria,
            strip_mnemonic,
        )
        from llamapkg.ui.theme import PALETTE

        self.assertEqual(strip_mnemonic("Doctor && Conflicts"), "Doctor & Conflicts")
        self.assertEqual(strip_mnemonic("&Save Changes"), "Save Changes")
        self.assertEqual(format_tooltip("Add a mod archive", "Ctrl+O"), "Add a mod archive (Ctrl+O)")
        self.assertEqual(
            format_tooltip("Open preview (P)", "P"), "Open preview (P)"
        )
        self.assertEqual(qt_shortcut_to_aria("Ctrl+Return"), "Control+Enter")
        self.assertGreaterEqual(len(GUI_SHORTCUT_SECTIONS), 4)
        self.assertGreaterEqual(len(TUI_SHORTCUT_SECTIONS), 4)

        # Verify WCAG 2.1 AA contrast (>= 4.5:1) for all text tiers on all dark surfaces.
        def _lum(hex_c: str) -> float:
            hex_c = hex_c.lstrip("#")
            rgb = [int(hex_c[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def _contrast(c1: str, c2: str) -> float:
            l1, l2 = _lum(c1), _lum(c2)
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

        for fg in ("text_primary", "text_secondary", "text_muted"):
            for bg in ("bg_window", "bg_surface", "bg_input"):
                self.assertGreaterEqual(
                    _contrast(PALETTE[fg], PALETTE[bg]),
                    4.5,
                    msg=f"WCAG AA contrast failure for {fg} on {bg}",
                )

        # Verify visible focus indicators exist in both Qt6 QSS and GTK4 CSS.
        qss = build_qt_stylesheet()
        self.assertIn("QPushButton:focus", qss)
        self.assertIn("QTabBar::tab:focus", qss)
        self.assertIn("QFrame#ModCard:focus", qss)
        gtk_css = build_gtk_css()
        self.assertIn("button:focus-visible", gtk_css)
        self.assertIn("switch:focus-visible", gtk_css)

    def test_tui_help_overlay_and_gtk_button_ast_audit(self) -> None:
        import ast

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
            tui = LlamaPkgTUI(ctrl)
            self.assertFalse(tui.showing_help)
            tui._handle_action(None, ord("?"))
            self.assertTrue(tui.showing_help)
            rows, details = tui._build_rows_for_current_tab()
            self.assertTrue(any("Keyboard Shortcuts" in r[0] for r in rows))
            self.assertTrue(any("LLAMAPKG_SCREEN_READER" in r[0] for r in rows))
            self.assertTrue(len(details) >= 1)
            tui._handle_action(None, 27)  # Esc closes help overlay
            self.assertFalse(tui.showing_help)

        # AST audit: every GTK4 icon button must supply a tooltip or accessible_description.
        gtk_src = (
            Path(__file__).resolve().parents[1] / "src" / "llamapkg" / "ui" / "gtk_app.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(gtk_src)
        missing_tips: list[int] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "make_gtk_icon_button":
                    kws = {kw.arg for kw in node.keywords}
                    if "tooltip" not in kws and "accessible_description" not in kws:
                        missing_tips.append(node.lineno)
        self.assertEqual(
            missing_tips,
            [],
            msg=f"GTK4 make_gtk_icon_button missing tooltip/description at lines: {missing_tips}",
        )

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_every_button_has_accessible_name_description_and_tooltip(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import (
            AdoptModsDialog,
            BatchCategoriesDialog,
            BatchProfileDialog,
            BisectStartDialog,
            CasBatchFixerDialog,
            CasCCCheckDialog,
            CCBundlerDialog,
            CollectionImportDialog,
            CompatCheckDialog,
            CurseForgeMatchDialog,
            DuplicatesDialog,
            EditModDialog,
            HealthScanDialog,
            LibraryInsightsDialog,
            LlamaPkgQtWindow,
            ModInfoDialog,
            PackDisablerDialog,
            PatchDayDialog,
            PolyScanDialog,
            PriorityRulesDialog,
            ProfilePresetDialog,
            QtCore,
            QtWidgets,
            QuickPreviewDialog,
            RemoteInstallDialog,
            RestoreLockfileDialog,
            RollbackDialog,
            SavesBackupDialog,
            ShortcutsHelpDialog,
            TrashDialog,
            TrayCCInspectorDialog,
            TrayInfoDialog,
            UpdatesDialog,
        )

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
            tray_dir = mods_dir.parent / "Tray"
            tray_dir.mkdir(parents=True)
            (tray_dir / "0x00000001!0x99887766.trayitem").write_bytes(b"raw")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            pkg = root / "demo.package"
            pkg.write_bytes(b"demo")
            ctrl.add_mod(pkg, slug="demo", category="utility")
            ctrl.scan_tray()
            tray_slug = ctrl.list_tray_items()[0].slug
            lock_path = root / "lock.json"
            ctrl.export_lockfile(lock_path)
            coll_path, _ = ctrl.export_collection(root / "demo.llamapack", title="Demo Pack")

            win = LlamaPkgQtWindow(ctrl)
            try:
                self.assertGreaterEqual(len(win._shortcuts), 25)
                win.set_mods_view_mode("grid")
                for card in win._grid_cards.values():
                    self.assertEqual(card.focusPolicy(), QtCore.Qt.FocusPolicy.StrongFocus)
                    self.assertTrue(card.accessibleName())
                    self.assertTrue(card.accessibleDescription())

                win.set_tray_view_mode("grid")
                for tcard in win._tray_grid_cards.values():
                    self.assertEqual(tcard.focusPolicy(), QtCore.Qt.FocusPolicy.StrongFocus)
                    self.assertTrue(tcard.accessibleName())
                    self.assertTrue(tcard.accessibleDescription())

                dialogs: list[tuple[str, QtWidgets.QWidget]] = [
                    ("LlamaPkgQtWindow", win),
                    ("BatchCategoriesDialog", BatchCategoriesDialog(ctrl, ["demo"], win)),
                    ("BatchProfileDialog", BatchProfileDialog(ctrl, ["demo"], win)),
                    ("ProfilePresetDialog", ProfilePresetDialog(ctrl, win)),
                    ("ShortcutsHelpDialog", ShortcutsHelpDialog(win)),
                    ("EditModDialog", EditModDialog(ctrl, "demo", win)),
                    ("RemoteInstallDialog", RemoteInstallDialog(ctrl, win)),
                    ("UpdatesDialog", UpdatesDialog(ctrl, win, auto_check=False)),
                    ("RestoreLockfileDialog", RestoreLockfileDialog(ctrl, lock_path, win, auto_preview=False)),
                    ("CollectionImportDialog", CollectionImportDialog(ctrl, coll_path, win)),
                    ("RollbackDialog", RollbackDialog(ctrl, win)),
                    ("LibraryInsightsDialog", LibraryInsightsDialog(ctrl, win)),
                    ("ModInfoDialog", ModInfoDialog(ctrl, "demo", win)),
                    ("AdoptModsDialog", AdoptModsDialog(ctrl, win)),
                    ("BisectStartDialog", BisectStartDialog(ctrl, win)),
                    ("TrashDialog", TrashDialog(ctrl, win)),
                    ("TrayInfoDialog", TrayInfoDialog(ctrl, tray_slug, win)),
                    ("TrayCCInspectorDialog", TrayCCInspectorDialog(ctrl, tray_slug, win, auto_scan=False)),
                    ("CurseForgeMatchDialog", CurseForgeMatchDialog(ctrl, win, auto_scan=False)),
                    ("DuplicatesDialog", DuplicatesDialog(ctrl, win, auto_scan=False)),
                    ("HealthScanDialog", HealthScanDialog(ctrl, win, auto_scan=False)),
                    ("PolyScanDialog", PolyScanDialog(ctrl, win, auto_scan=False)),
                    ("PriorityRulesDialog", PriorityRulesDialog(ctrl, win, auto_scan=False)),
                    ("CCBundlerDialog", CCBundlerDialog(ctrl, win)),
                    ("CasCCCheckDialog", CasCCCheckDialog(ctrl, win, auto_scan=False)),
                    ("CasBatchFixerDialog", CasBatchFixerDialog(ctrl, win, auto_scan=False)),
                    ("CompatCheckDialog", CompatCheckDialog(ctrl, win, auto_check=False)),
                    ("PackDisablerDialog", PackDisablerDialog(ctrl, win)),
                    ("QuickPreviewDialog", QuickPreviewDialog(ctrl, kind="mod", slugs=["demo"], parent=win)),
                    ("SavesBackupDialog", SavesBackupDialog(ctrl, win)),
                    ("PatchDayDialog", PatchDayDialog(ctrl, win)),
                ]
                for dlg_name, widget in dialogs:
                    for btn in widget.findChildren(QtWidgets.QPushButton):
                        self.assertTrue(
                            btn.accessibleName(),
                            msg=f"{dlg_name}: QPushButton {btn.text()!r} missing accessibleName",
                        )
                        self.assertTrue(
                            btn.accessibleDescription(),
                            msg=f"{dlg_name}: QPushButton {btn.text()!r} missing accessibleDescription",
                        )
                        self.assertTrue(
                            btn.toolTip(),
                            msg=f"{dlg_name}: QPushButton {btn.text()!r} missing toolTip",
                        )
                    if widget is not win:
                        widget.close()
            finally:
                win.close()
                app.processEvents()


class TestMultiSelectAndBatchActions(unittest.TestCase):
    def test_controller_and_tui_batch_actions(self) -> None:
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
            tray_dir = mods_dir.parent / "Tray"
            tray_dir.mkdir(parents=True)
            (tray_dir / "0x00000001!0x11112222.trayitem").write_bytes(b"lot1")
            (tray_dir / "0x00000001!0x33334444.trayitem").write_bytes(b"lot2")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            for slug, cat in (("core-lib", "library"), ("mod-a", "gameplay"), ("mod-b", "cas")):
                p = root / f"{slug}.package"
                p.write_bytes(f"data-{slug}".encode())
                ctrl.add_mod(p, slug=slug, category=cat)
            # mod-b depends on core-lib so disabling core-lib cascades to mod-b.
            ctrl.db.update_mod_details("mod-b", requires=["core-lib"])

            # Batch disable core-lib & mod-a -> cascades mod-b automatically!
            dis = ctrl.batch_set_enabled(["core-lib", "mod-a"], False, cascade_dependents=True)
            self.assertEqual(set(dis.succeeded), {"core-lib", "mod-a"})
            self.assertEqual(dis.cascaded, ["mod-b"])
            self.assertEqual(ctrl.summary().enabled_mods, 0)

            # Batch toggle re-enables all 3
            en = ctrl.batch_toggle_mods(["core-lib", "mod-a", "mod-b"])
            self.assertEqual(en.action, "enable")
            self.assertEqual(len(en.succeeded), 3)
            self.assertEqual(ctrl.summary().enabled_mods, 3)

            # Batch categories: add, remove, replace
            add_res = ctrl.batch_update_categories(["mod-a", "mod-b"], ["favorite", "ui"], mode="add")
            self.assertEqual(len(add_res.succeeded), 2)
            self.assertIn("favorite", ctrl.db.get_mod("mod-a").categories)
            self.assertIn("gameplay", ctrl.db.get_mod("mod-a").categories)

            rm_res = ctrl.batch_update_categories(["mod-a", "mod-b"], ["favorite"], mode="remove")
            self.assertEqual(len(rm_res.succeeded), 2)
            self.assertNotIn("favorite", ctrl.db.get_mod("mod-a").categories)

            rep_res = ctrl.batch_update_categories(["mod-a", "mod-b"], ["override"], mode="replace")
            self.assertEqual(len(rep_res.succeeded), 2)
            self.assertEqual(ctrl.db.get_mod("mod-a").categories, ["override"])

            # Batch save to profile (replace + add/merge)
            p1 = ctrl.batch_save_to_profile(["core-lib", "mod-a"], "batch-test", mode="replace")
            self.assertEqual(p1.enabled_mods, ["core-lib", "mod-a"])
            p2 = ctrl.batch_save_to_profile(["mod-b"], "batch-test", mode="add")
            self.assertEqual(p2.enabled_mods, ["core-lib", "mod-a", "mod-b"])

            # TUI Vim hjkl + arrow navigation across tabs & list items
            import curses

            tui = LlamaPkgTUI(ctrl)
            tui.tab = 0
            self.assertTrue(tui._handle_navigation_key(ord("j"), list_len=3, list_height=10))
            self.assertEqual(tui.selected, 1)
            self.assertTrue(tui._handle_navigation_key(ord("k"), list_len=3, list_height=10))
            self.assertEqual(tui.selected, 0)
            # `l` and Right arrow advance tabs; `h` and Left arrow move back (wrapping cleanly)
            self.assertTrue(tui._handle_navigation_key(ord("l"), list_len=3, list_height=10))
            self.assertEqual(tui.tab, 1)
            self.assertTrue(tui._handle_navigation_key(curses.KEY_RIGHT, list_len=3, list_height=10))
            self.assertEqual(tui.tab, 2)
            self.assertTrue(tui._handle_navigation_key(curses.KEY_LEFT, list_len=3, list_height=10))
            self.assertEqual(tui.tab, 1)
            self.assertTrue(tui._handle_navigation_key(ord("h"), list_len=3, list_height=10))
            self.assertEqual(tui.tab, 0)
            self.assertTrue(tui._handle_navigation_key(ord("h"), list_len=3, list_height=10))
            self.assertEqual(tui.tab, 7)  # wraps from Tab 1 (Mods) to Tab 8 (Trash)
            self.assertTrue(tui._handle_navigation_key(ord("l"), list_len=3, list_height=10))
            self.assertEqual(tui.tab, 0)  # wraps back to Tab 1 (Mods)

            # Vim-style filter clearing (`Ctrl+L` and `Esc`) on Mods and Tray tabs
            tui.search_query = "mod-a"
            tui.category_filter = "gameplay"
            tui._handle_action(None, 27)  # Esc clears search query first
            self.assertEqual(tui.search_query, "")
            self.assertEqual(tui.category_filter, "gameplay")
            tui._handle_action(None, 27)  # second Esc resets category filter
            self.assertEqual(tui.category_filter, "all")

            tui.search_query = "mod-b"
            tui.category_filter = "override"
            tui._handle_action(None, 12)  # Ctrl+L clears both search & category filter at once
            self.assertEqual(tui.search_query, "")
            self.assertEqual(tui.category_filter, "all")

            tui.tab = 1
            tui.tray_search_query = "house"
            tui._handle_action(None, 27)  # Esc clears Tray search filter
            self.assertEqual(tui.tray_search_query, "")
            tui.tray_search_query = "sim"
            tui._handle_action(None, 12)  # Ctrl+L clears Tray search filter
            self.assertEqual(tui.tray_search_query, "")

            # TUI mark (`m`, `*`), batch toggle (`Space`), and Esc clear
            tui.tab = 0
            tui._handle_action(None, ord("*"))
            self.assertEqual(len(tui.marked_mod_slugs), 3)
            tui._handle_action(None, ord(" "))
            self.assertEqual(ctrl.summary().enabled_mods, 0)
            tui._handle_action(None, 27)
            self.assertEqual(len(tui.marked_mod_slugs), 0)

            # Batch move mods & Tray items to recoverable Trash
            tr_res = ctrl.batch_remove_mods(["mod-a", "mod-b"], permanent=False)
            self.assertEqual(len(tr_res.succeeded), 2)
            self.assertEqual(ctrl.summary().total_mods, 1)

            ctrl.scan_tray()
            tray_slugs = [t.slug for t in ctrl.list_tray_items()]
            self.assertEqual(len(tray_slugs), 2)
            ttr = ctrl.batch_remove_tray_items(tray_slugs, permanent=False)
            self.assertEqual(len(ttr.succeeded), 2)
            self.assertEqual(len(ctrl.list_tray_items()), 0)
            self.assertEqual(len(ctrl.list_trash_items()), 4)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "Qt6 not installed")
    def test_qt6_multi_select_table_grid_and_batch_dialogs(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from llamapkg.ui.qt_app import (
            BatchCategoriesDialog,
            BatchProfileDialog,
            LlamaPkgQtWindow,
            QtCore,
            QtWidgets,
        )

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
            tray_dir = mods_dir.parent / "Tray"
            tray_dir.mkdir(parents=True)
            (tray_dir / "0x00000001!0x55556666.trayitem").write_bytes(b"lot1")
            (tray_dir / "0x00000001!0x77778888.trayitem").write_bytes(b"lot2")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            for slug in ("alpha", "beta", "gamma"):
                p = root / f"{slug}.package"
                p.write_bytes(f"data-{slug}".encode())
                ctrl.add_mod(p, slug=slug, category="gameplay")
            ctrl.scan_tray()

            win = LlamaPkgQtWindow(ctrl)
            try:
                self.assertEqual(
                    win.mods_table.selectionMode(),
                    QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection,
                )
                self.assertEqual(
                    win.tray_table.selectionMode(),
                    QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection,
                )

                # Table multi-select -> batch bar shows count & batch disable works
                win.select_all_visible_mods()
                self.assertEqual(len(win._selected_mod_slugs()), 3)
                self.assertFalse(win.mods_batch_bar.isHidden())
                self.assertEqual(win.mods_batch_label.text(), "3 selected")

                win._on_batch_set_enabled(False)
                self.assertEqual(ctrl.summary().enabled_mods, 0)

                win.clear_mods_selection()
                self.assertTrue(win.mods_batch_bar.isHidden())

                # Card Grid multi-select with Ctrl+Click & Shift+Click
                win.set_mods_view_mode("grid")
                win._on_select_grid_card("alpha", QtCore.Qt.KeyboardModifier.NoModifier)
                win._on_select_grid_card("gamma", QtCore.Qt.KeyboardModifier.ShiftModifier)
                self.assertEqual(win._selected_mod_slugs(), ["alpha", "beta", "gamma"])
                win._on_select_grid_card("beta", QtCore.Qt.KeyboardModifier.ControlModifier)
                self.assertEqual(win._selected_mod_slugs(), ["alpha", "gamma"])

                # BatchCategoriesDialog & BatchProfileDialog direct actions
                cat_dlg = BatchCategoriesDialog(ctrl, ["alpha", "gamma"], win)
                cat_dlg.category_checkboxes["ui"].setChecked(True)
                cat_dlg._on_apply()
                self.assertIn("ui", ctrl.db.get_mod("alpha").categories)
                self.assertIn("ui", ctrl.db.get_mod("gamma").categories)
                self.assertNotIn("ui", ctrl.db.get_mod("beta").categories)
                cat_dlg.close()

                prof_dlg = BatchProfileDialog(ctrl, ["alpha", "gamma"], win)
                prof_dlg.profile_combo.setCurrentText("my-batch")
                prof_dlg._on_save()
                self.assertIsNotNone(prof_dlg.saved_profile)
                self.assertEqual(prof_dlg.saved_profile.enabled_mods, ["alpha", "gamma"])
                prof_dlg.close()

                # Tray multi-select shows Tray batch bar
                win.select_all_visible_tray()
                self.assertEqual(len(win._selected_tray_slugs()), 2)
                self.assertFalse(win.tray_batch_bar.isHidden())
                win.clear_tray_selection()
                self.assertTrue(win.tray_batch_bar.isHidden())
            finally:
                win.close()
                app.processEvents()


class TestGuiAuditRegressions(unittest.TestCase):
    def test_ast_private_self_attributes_exist_in_qt_and_gtk_frontends(self) -> None:
        import ast

        repo_root = Path(__file__).resolve().parent.parent
        for rel in ("src/llamapkg/ui/qt_app.py", "src/llamapkg/ui/gtk_app.py"):
            src = (repo_root / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, rel)
            missing: list[str] = []
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                defined: set[str] = set()
                for sub in ast.walk(node):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        defined.add(sub.name)
                    elif isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            if (
                                isinstance(t, ast.Attribute)
                                and isinstance(t.value, ast.Name)
                                and t.value.id == "self"
                            ):
                                defined.add(t.attr)
                    elif isinstance(sub, (ast.AnnAssign, ast.AugAssign)):
                        t = sub.target
                        if (
                            isinstance(t, ast.Attribute)
                            and isinstance(t.value, ast.Name)
                            and t.value.id == "self"
                        ):
                            defined.add(t.attr)
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.Attribute)
                        and isinstance(sub.value, ast.Name)
                        and sub.value.id == "self"
                        and isinstance(sub.ctx, ast.Load)
                        and sub.attr.startswith("_")
                        and not sub.attr.startswith("__")
                        and sub.attr not in defined
                    ):
                        missing.append(f"{rel}:{sub.lineno} {node.name}.self.{sub.attr}")
            self.assertEqual(missing, [], msg=f"Undefined self.<attr> references: {missing}")

    def test_qt_stylesheet_has_valid_checkbox_and_item_view_indicators(self) -> None:
        qss = build_qt_stylesheet()
        # Pseudo-state must come after ::indicator (QCheckBox:focus::indicator breaks Qt6 QSS)
        self.assertNotIn("QCheckBox:focus::indicator", qss)
        self.assertIn("QCheckBox::indicator:focus", qss)
        # Table/list checkable indicators must be explicitly styled for dark backgrounds
        self.assertIn("QAbstractItemView::indicator", qss)
        self.assertIn("QAbstractItemView::indicator:checked", qss)

    def test_update_and_link_mod_preserves_categories_when_omitted(self) -> None:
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
            pkg = root / "mccc.package"
            pkg.write_bytes(b"pkg")
            ctrl.add_mod(pkg, slug="mccc", category="utility,gameplay")

            # Omitting both category and categories must preserve existing categories
            updated = ctrl.update_and_link_mod("mccc", notes="Important note")
            self.assertEqual(updated.categories, ["gameplay", "utility"])
            self.assertEqual(updated.notes, "Important note")

            # Passing explicit categories=[] clears categories intentionally
            cleared = ctrl.update_and_link_mod("mccc", categories=[])
            self.assertEqual(cleared.categories, [])

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_gui_audit_layout_mnemonics_and_grid_rebuild(self) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import (
            CurseForgeMatchDialog,
            EditModDialog,
            LlamaPkgQtWindow,
            ShortcutsHelpDialog,
            TrayInfoDialog,
        )

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            mods_dir = root / "The Sims 4" / "Mods"
            tray_dir = root / "The Sims 4" / "Tray"
            mods_dir.mkdir(parents=True)
            tray_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            (tray_dir / "0x00000001!0x0011223344556677.trayitem").write_bytes(b"item")

            ctrl = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir, tray_dir=tray_dir),
                explicit_mods_dir=mods_dir,
            )
            pkg = root / "hair.package"
            pkg.write_bytes(b"pkg")
            ctrl.add_mod(pkg, slug="hair", category="cas")

            win = LlamaPkgQtWindow(ctrl)
            try:
                win.resize(1280, 820)
                win.show()
                app.processEvents()

                # Tray grid starts empty (placeholder label visible), then scanning must immediately
                # remove the empty placeholder without ghost labels lingering behind cards.
                win.tabs.setCurrentIndex(1)
                app.processEvents()
                win._on_scan_tray()
                app.processEvents()
                lingering_empty = [
                    lbl.text()
                    for lbl in win.tray_grid_container.findChildren(QtWidgets.QLabel)
                    if "No Tray items tracked yet" in lbl.text()
                ]
                self.assertEqual(lingering_empty, [])

                # Check no unescaped single '&' mnemonics on key buttons
                win.tabs.setCurrentIndex(2)
                app.processEvents()
                for btn in win.findChildren(QtWidgets.QPushButton):
                    txt = btn.text()
                    if "&" in txt:
                        self.assertNotRegex(
                            txt,
                            r"(?<!&)&(?!&)",
                            msg=f"Unescaped single '&' mnemonic in button {txt!r}",
                        )

                # EditModDialog must be wide enough that Choose Image... is not cramped
                edit_dlg = EditModDialog(ctrl, "hair", win)
                edit_dlg.show()
                app.processEvents()
                for btn in edit_dlg.findChildren(QtWidgets.QPushButton):
                    if btn.isVisible() and btn.text():
                        self.assertGreaterEqual(
                            btn.width() + 4,
                            btn.sizeHint().width(),
                            msg=f"EditModDialog button cramped: {btn.text()!r}",
                        )
                edit_dlg.close()

                # Dialogs with previously broken single '&' mnemonics now escape '&&'
                tray_slug = ctrl.list_tray_items()[0].slug
                for dlg in (
                    TrayInfoDialog(ctrl, tray_slug, win),
                    CurseForgeMatchDialog(ctrl, win, auto_scan=False),
                    ShortcutsHelpDialog(win),
                ):
                    dlg.show()
                    app.processEvents()
                    for btn in dlg.findChildren(QtWidgets.QPushButton):
                        txt = btn.text()
                        if "&" in txt:
                            self.assertNotRegex(
                                txt,
                                r"(?<!&)&(?!&)",
                                msg=f"Unescaped '&' in {type(dlg).__name__}: {txt!r}",
                            )
                    dlg.close()
            finally:
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
