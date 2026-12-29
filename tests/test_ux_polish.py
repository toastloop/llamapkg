# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Everyday UX & Polish: Theme Switcher, Library Insights, Context Menus, and Downloads Watcher."""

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
from llamapkg.config import (
    VALID_UI_THEMES,
    AppConfig,
    AppPaths,
    load_config,
    save_config,
    set_config_value,
)
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.insights import analyze_library_insights
from llamapkg.installer import ModManager
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.theme import (
    THEME_PALETTES,
    build_gtk_css,
    build_qt_stylesheet,
    detect_system_theme,
    resolve_theme_mode,
)
from llamapkg.ui.tui import LlamaPkgTUI


def _contrast_ratio(hex_a: str, hex_b: str) -> float:
    def _lum(h: str) -> float:
        s = h.lstrip("#")
        vals = []
        for i in (0, 2, 4):
            c = int(s[i : i + 2], 16) / 255.0
            vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

    l1, l2 = sorted((_lum(hex_a), _lum(hex_b)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _setup_workspace(tmp_root: Path) -> tuple[AppPaths, AppConfig, Path, Path, Path, Path, Database]:
    paths = AppPaths(
        config_dir=tmp_root / "config",
        data_dir=tmp_root / "data",
        cache_dir=tmp_root / "cache",
    )
    game_dir = tmp_root / "The Sims 4"
    mods_dir = game_dir / "Mods"
    tray_dir = game_dir / "Tray"
    dl_dir = tmp_root / "Downloads"
    mods_dir.mkdir(parents=True)
    tray_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)
    (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
    (tray_dir / "0x00000001!0x11223344.trayitem").write_bytes(b"tray-raw" * 20)

    config = AppConfig(mods_dir=mods_dir, tray_dir=tray_dir, browser_downloads_dir=dl_dir)
    save_config(config, paths)
    db = Database(paths.db_file)
    return paths, config, mods_dir, tray_dir, game_dir, dl_dir, db


class TestEverydayUXAndPolish(unittest.TestCase):
    def test_theme_config_system_detection_wcag_contrast_and_stylesheets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            for theme in VALID_UI_THEMES:
                cfg = set_config_value("ui.theme", theme, paths)
                self.assertEqual(cfg.ui.theme, theme)
                reloaded = load_config(paths, env={})
                self.assertEqual(reloaded.ui.theme, theme)

            env_cfg = load_config(paths, env={"LLAMAPKG_UI_THEME": "high-contrast"})
            self.assertEqual(env_cfg.ui.theme, "high-contrast")

            with self.assertRaises(ValueError):
                set_config_value("ui.theme", "neon-unicorn", paths)

        self.assertEqual(
            detect_system_theme(platform="linux", env={"GTK_THEME": "Adwaita:light"}),
            "light",
        )
        self.assertEqual(
            detect_system_theme(platform="linux", env={"GTK_THEME": "Adwaita:dark"}),
            "dark",
        )
        self.assertEqual(
            resolve_theme_mode("system", platform="linux", env={"GTK_THEME": "Breeze-Light"}),
            "light",
        )

        # Verify WCAG 2.1 AA (>= 4.5:1) across all concrete palettes
        for mode_name, pal in THEME_PALETTES.items():
            for bg_key in ("bg_window", "bg_surface", "bg_header"):
                for fg_key in ("text_primary", "text_secondary", "text_muted"):
                    ratio = _contrast_ratio(pal[fg_key], pal[bg_key])
                    self.assertGreaterEqual(
                        ratio,
                        4.5,
                        msg=f"Theme {mode_name!r}: {fg_key} on {bg_key} has contrast {ratio:.2f}:1 (<4.5:1)",
                    )
            qss = build_qt_stylesheet(mode_name)
            css = build_gtk_css(mode_name)
            self.assertIn(pal["bg_window"], qss)
            self.assertIn(pal["bg_window"], css)
            self.assertIn(pal["primary_btn_text"], qss)
            self.assertIn(pal["primary_btn_text"], css)

    def test_library_insights_storage_health_cli_and_tui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, tray_dir, game_dir, _, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # 1) Pure CC mod (large .package)
            cc_pkg = root / "hair-pack.package"
            cc_pkg.write_bytes(b"X" * 8192)
            mgr.add(cc_pkg, slug="hair-pack", category="cas", version="1.0")
            # Replace to create a rollback snapshot too!
            cc_pkg_v2 = root / "hair-pack-v2.package"
            cc_pkg_v2.write_bytes(b"Y" * 10240)
            mgr.add(cc_pkg_v2, slug="hair-pack", category="cas", version="2.0", replace=True)

            # 2) Script mod (.ts4script)
            sc_file = root / "helper.ts4script"
            sc_file.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            mgr.add(sc_file, slug="helper-script", category="utility", version="1.0")

            # 3) Trashed mod so trash_size_bytes > 0
            old_pkg = root / "old.package"
            old_pkg.write_bytes(b"Z" * 4096)
            mgr.add(old_pkg, slug="old-mod", category="other")
            mgr.remove("old-mod", permanent=False)

            report = analyze_library_insights(
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                tray_dir=tray_dir,
                game_data_dir=game_dir,
                include_doctor=True,
            )
            self.assertEqual(report.total_mods, 2)
            self.assertEqual(report.enabled_mods, 2)
            self.assertEqual(report.script_mod_count, 1)
            self.assertEqual(report.cc_mod_count, 1)
            self.assertGreaterEqual(report.mods_size_bytes, 10240)
            self.assertGreater(report.tray_size_bytes, 0)
            self.assertEqual(report.trash_item_count, 1)
            self.assertEqual(report.rollback_snapshot_count, 1)
            self.assertGreater(report.reclaimable_bytes, 0)
            self.assertEqual(report.largest_files[0].slug, "hair-pack")
            self.assertGreaterEqual(report.health_score, 80)

            # CLI `llamapkg insights --json`
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, env, clear=False),
                contextlib.redirect_stdout(buf),
            ):
                rc = cli_main(["--mods-dir", str(mods_dir), "insights", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["total_mods"], 2)
            self.assertEqual(payload["largest_files"][0]["slug"], "hair-pack")

            # TUI `I` overlay
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 0
            tui._handle_action(None, ord("I"))
            self.assertTrue(tui.showing_insights)
            rows, _ = tui._build_rows_for_current_tab()
            self.assertTrue(any("Library Insights" in r[0] for r in rows))
            self.assertTrue(any("hair-pack" in r[0] for r in rows))
            tui._handle_action(None, 27)
            self.assertFalse(tui.showing_insights)

    def test_qt6_theme_insights_context_menus_and_downloads_watcher(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from llamapkg.ui.qt_app import LibraryInsightsDialog, LlamaPkgQtWindow, QtWidgets
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"Qt6 not available: {exc}")

        _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, _, dl_dir, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # Pre-existing download file should NOT trigger watcher banner at startup.
            (dl_dir / "old-download.zip").write_bytes(b"already-there")
            (dl_dir / "ignored.crdownload").write_bytes(b"partial")

            pkg1 = root / "demo-v1.package"
            pkg1.write_bytes(b"demo-v1" * 100)
            mgr.add(
                pkg1,
                slug="demo-mod",
                version="1.0",
                source_provider="web",
                source_url="https://example.com/demo",
            )
            pkg2 = root / "demo-v2.package"
            pkg2.write_bytes(b"demo-v2" * 120)
            mgr.add(
                pkg2,
                slug="demo-mod",
                version="2.0",
                replace=True,
                source_provider="web",
                source_url="https://example.com/demo",
            )

            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            ctrl.scan_tray()
            tray_slug = ctrl.list_tray_items()[0].slug

            # LibraryInsightsDialog
            ins_dlg = LibraryInsightsDialog(ctrl)
            try:
                self.assertEqual(ins_dlg.files_table.rowCount(), 1)
                self.assertIn("Health Score:", ins_dlg.headline_label.text())
            finally:
                ins_dlg.close()

            win = LlamaPkgQtWindow(ctrl)
            try:
                # 1) Theme Switcher live application
                self.assertEqual(win.apply_theme("light"), "light")
                self.assertEqual(win.apply_theme("high-contrast"), "high-contrast")
                self.assertEqual(win.apply_theme("dark"), "dark")

                # 2) Right-click Mod context menu (all expected actions + toggle security exclusion)
                mod_menu = win._build_mod_context_menu("demo-mod")
                action_texts = [a.text() for a in mod_menu.actions() if not a.isSeparator()]
                self.assertIn("Disable Mod", action_texts)
                self.assertIn("Edit / Link...", action_texts)
                self.assertIn("Inspect Files && Info...", action_texts)
                self.assertIn("Open Remote Page", action_texts)
                self.assertIn("Open Staging Folder", action_texts)
                self.assertTrue(any("Roll Back (1.0)" in t for t in action_texts))
                self.assertIn("Exclude from Security Scan", action_texts)
                self.assertIn("Move to Trash", action_texts)

                excl_act = next(a for a in mod_menu.actions() if a.text() == "Exclude from Security Scan")
                excl_act.trigger()
                self.assertIn("demo-mod", ctrl.list_security_exclusions())
                mod_menu2 = win._build_mod_context_menu("demo-mod")
                self.assertIn(
                    "Include in Security Scan",
                    [a.text() for a in mod_menu2.actions() if not a.isSeparator()],
                )

                # 3) Right-click Tray context menu
                tray_menu = win._build_tray_context_menu(tray_slug)
                tray_texts = [a.text() for a in tray_menu.actions() if not a.isSeparator()]
                self.assertIn("Inspect Tray Item...", tray_texts)
                self.assertIn("Inspect Used CC && Export...", tray_texts)
                self.assertIn("Move to Trash", tray_texts)

                # 4) Live ~/Downloads Watcher Banner
                self.assertFalse(win.downloads_banner.isVisible())
                self.assertEqual(win.poll_downloads_watcher(), [])
                self.assertFalse(win.downloads_banner.isVisible())

                # Drop a new completed archive into ~/Downloads
                new_dl = dl_dir / "FreshMod_v3.zip"
                new_dl.write_bytes(b"fresh-zip-bytes")
                detected = win.poll_downloads_watcher()
                self.assertEqual([p.name for p in detected], ["FreshMod_v3.zip"])
                self.assertFalse(win.downloads_banner.isHidden())
                self.assertIn("FreshMod_v3.zip", win.downloads_banner_label.text())

                # Dismiss keeps it hidden until another new file arrives
                win._on_dismiss_downloads_banner()
                self.assertTrue(win.downloads_banner.isHidden())
                self.assertEqual(win.poll_downloads_watcher(), [])
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
