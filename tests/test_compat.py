# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for the Patch Compatibility Status Checker (Community Broken-Mod Feeds)."""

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
from llamapkg.compat import (
    check_mod_compatibility,
    load_cached_compat_report,
    normalize_compat_status,
    parse_compat_feed_json,
    test_compat_feeds,
)
from llamapkg.config import (
    AppConfig,
    AppPaths,
    CompatConfig,
    load_config,
    save_config,
    set_config_value,
)
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.patchday import run_patch_day_safe_mode
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


def _sample_feed_dict() -> dict[str, object]:
    return {
        "schema_version": 1,
        "name": "Community Sims 4 Patch Feed",
        "game_version": "1.114.46.1020",
        "updated_at": "2026-12-29T12:00:00Z",
        "mods": [
            {
                "name": "UI Cheats Extension",
                "creator": "weerbesu",
                "status": "Broken",
                "slugs": ["ui-cheats"],
                "notes": "Breaks Live Mode UI after patch 1.114.",
                "url": "https://www.patreon.com/posts/ui-cheats-26240068",
            },
            {
                "name": "MC Command Center",
                "creator": "Deaderpool",
                "status": "Updated",
                "curseforge_ids": ["445566"],
                "fixed_version": "2026.2.0",
                "notes": "Updated for 1.114.",
                "url": "https://deaderpool-mccc.com",
            },
            {
                "name": "Better BuildBuy",
                "creator": "TwistedMexi",
                "status": "Updated",
                "filenames": ["Tmex-BetterBuildBuy*.package"],
                "fixed_version": "4.0.0",
                "notes": "Hotfix released.",
                "url": "https://twistedmexi.com",
            },
            {
                "name": "Cozy Kitchen CC",
                "creator": "HouseOfHarlix",
                "status": "Cleared / Compatible",
                "urls": ["https://www.houseofharlix.com/cozy-kitchen"],
                "notes": "No issues reported.",
            },
        ],
    }


class TestPatchCompatibilityChecker(unittest.TestCase):
    def test_status_normalization_and_feed_parsing(self) -> None:
        self.assertEqual(normalize_compat_status("Broken / Obsolete"), "broken")
        self.assertEqual(normalize_compat_status("Minor Issues"), "needs_update")
        self.assertEqual(normalize_compat_status("Updated for patch"), "updated")
        self.assertEqual(normalize_compat_status("Cleared & Working"), "compatible")
        self.assertEqual(normalize_compat_status("Untested"), "unknown")

        # Supports both object with 'mods' and flat list JSON
        payload_obj = parse_compat_feed_json(json.dumps(_sample_feed_dict()), source="feed.json")
        self.assertEqual(payload_obj.name, "Community Sims 4 Patch Feed")
        self.assertEqual(payload_obj.game_version, "1.114.46.1020")
        self.assertEqual(len(payload_obj.entries), 4)

        flat_list = [{"name": "Test Mod", "status": "broken", "slug": "test-mod"}]
        payload_list = parse_compat_feed_json(json.dumps(flat_list), source="flat.json")
        self.assertEqual(len(payload_list.entries), 1)
        self.assertEqual(payload_list.entries[0].status, "broken")

        with self.assertRaises(ValueError):
            parse_compat_feed_json("{not valid json", source="bad.json")

    def test_matching_version_elevation_doctor_patchday_cli_and_tui(self) -> None:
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

            feed_file = root / "community_feed.json"
            feed_file.write_text(json.dumps(_sample_feed_dict()), encoding="utf-8")

            # Config round-trip & set_config_value
            cfg = AppConfig(
                mods_dir=mods_dir,
                compat=CompatConfig(feed_urls=[str(feed_file)], timeout_seconds=12.0),
            )
            save_config(cfg, paths)
            loaded = load_config(paths, env={})
            self.assertEqual(loaded.compat.feed_urls, [str(feed_file)])
            self.assertEqual(loaded.compat.timeout_seconds, 12.0)

            set_config_value("compat.timeout_seconds", "18", paths)
            self.assertEqual(load_config(paths, env={}).compat.timeout_seconds, 18.0)

            # test_compat_feeds returns ok=True for valid local file, ok=False when empty
            self.assertFalse(test_compat_feeds(CompatConfig()).ok)
            diag_ok = test_compat_feeds(loaded.compat)
            self.assertTrue(diag_ok.ok)
            self.assertIn("4 mod entry", diag_ok.diagnosis)

            ctrl = LlamaPkgController(paths=paths, config=loaded, explicit_mods_dir=mods_dir)

            # Install 4 mods exercising all match strategies + dependency cascade
            p_ui = root / "UI_Cheats.package"
            p_ui.write_bytes(b"DBPF" + b"\x00" * 92)
            ctrl.add_mod(p_ui, slug="ui-cheats")  # pure .package flagged BROKEN by slug!

            p_dep = root / "UI_Addon.package"
            p_dep.write_bytes(b"DBPF" + b"\x01" * 92)
            ctrl.add_mod(p_dep, slug="ui-addon")
            ctrl.db.update_mod_details("ui-addon", requires=["ui-cheats"])

            p_mccc = root / "MCCC.package"
            p_mccc.write_bytes(b"DBPF" + b"\x02" * 92)
            ctrl.add_mod(p_mccc, slug="mccc")
            ctrl.db.update_mod_details("mccc", version="2026.1.0")  # older than 2026.2.0!
            ctrl.db.update_source_link(
                "mccc",
                source_provider="curseforge",
                source_meta={"mod_id": "445566"},
            )

            p_bbb = root / "Tmex-BetterBuildBuy_v4.package"
            p_bbb.write_bytes(b"DBPF" + b"\x03" * 92)
            ctrl.add_mod(p_bbb, slug="buildbuy-custom")
            ctrl.db.update_mod_details("buildbuy-custom", version="4.0.0")  # meets fixed_version!

            p_cc = root / "CozyKitchen.package"
            p_cc.write_bytes(b"DBPF" + b"\x04" * 92)
            ctrl.add_mod(p_cc, slug="kitchen-set")
            ctrl.db.update_source_link(
                "kitchen-set",
                source_provider="web",
                source_meta={"url": "https://houseofharlix.com/cozy-kitchen/"},
            )

            # Live check populates cache & matches all 4 installed mods accurately
            rep = check_mod_compatibility(ctrl.db, paths, loaded.compat, refresh=True)
            self.assertFalse(rep.from_cache)
            self.assertEqual(rep.total_feed_entries, 4)
            self.assertEqual(len(rep.matches), 4)
            by_slug = rep.by_slug()
            self.assertEqual(by_slug["ui-cheats"].status, "broken")
            self.assertEqual(by_slug["ui-cheats"].matched_by, "slug")
            # MCCC installed 2026.1.0 < fixed 2026.2.0 -> elevated to needs_update!
            self.assertEqual(by_slug["mccc"].status, "needs_update")
            self.assertEqual(by_slug["mccc"].matched_by, "curseforge_id")
            # BBB installed 4.0.0 >= fixed 4.0.0 -> stays updated!
            self.assertEqual(by_slug["buildbuy-custom"].status, "updated")
            self.assertEqual(by_slug["buildbuy-custom"].matched_by, "filename")
            # Kitchen matched by normalized URL (ignoring www. & trailing /)
            self.assertEqual(by_slug["kitchen-set"].status, "compatible")
            self.assertEqual(by_slug["kitchen-set"].matched_by, "url")

            # Offline cache reload works with zero network calls
            cached = load_cached_compat_report(ctrl.db, paths)
            self.assertTrue(cached.from_cache)
            self.assertEqual(cached.broken_count, 1)
            self.assertEqual(cached.needs_update_count, 1)

            # Doctor surfaces COMPAT_BROKEN (error) & COMPAT_NEEDS_UPDATE (warn)
            doc = run_doctor(mods_dir=mods_dir, db=ctrl.db, paths=paths)
            codes = {f.code for f in doc.findings}
            self.assertIn("COMPAT_BROKEN", codes)
            self.assertIn("COMPAT_NEEDS_UPDATE", codes)

            # Patch Day Safe Mode dry-run includes feed-flagged broken pure-.package mod + its dependent!
            pd = run_patch_day_safe_mode(
                paths=paths, config=loaded, db=ctrl.db, mods_dir=mods_dir, dry_run=True
            )
            target_slugs = [i.slug for i in pd.all_targets()]
            self.assertIn("ui-cheats", target_slugs)
            self.assertIn("ui-addon", target_slugs)

            # Remote HTTP fetch validates scheme and parses mocked response
            class _FakeHTTPResp:
                def __enter__(self) -> _FakeHTTPResp:
                    return self

                def __exit__(self, *args: object) -> None:
                    return None

                def read(self, _n: int = -1) -> bytes:
                    return json.dumps(_sample_feed_dict()).encode("utf-8")

            with mock.patch("llamapkg.compat.urllib.request.urlopen", return_value=_FakeHTTPResp()):
                http_rep = check_mod_compatibility(
                    ctrl.db,
                    paths,
                    CompatConfig(feed_urls=["https://example.org/sims4-compat.json"]),
                    refresh=True,
                )
            self.assertEqual(http_rep.broken_count, 1)

            # CLI `compat check`, `compat feeds`, `api check compat`, and `compat disable-broken`
            env_patch = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf):
                rc_chk = cli_main(["compat", "check", "--json"])
            self.assertEqual(rc_chk, 1)  # exit 1 when broken mods exist
            self.assertEqual(json.loads(buf.getvalue())["summary"]["broken"], 1)

            buf_api = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf_api):
                rc_api = cli_main(["api", "check", "compat", "--json"])
            self.assertEqual(rc_api, 0)
            self.assertTrue(json.loads(buf_api.getvalue())["ok"])

            # TUI `K` opens Patch Compatibility view on Tab 2
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 2
            tui._handle_action(None, ord("K"))
            self.assertTrue(tui.showing_compat)
            self.assertIsNotNone(tui.cached_compat)
            self.assertEqual(tui.cached_compat.broken_count, 1)

            # CLI `compat disable-broken` disables ui-cheats + cascades ui-addon
            buf_dis = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf_dis):
                rc_dis = cli_main(["compat", "disable-broken", "--json"])
            self.assertEqual(rc_dis, 0)
            dis_payload = json.loads(buf_dis.getvalue())
            self.assertEqual(dis_payload["broken_slugs"], ["ui-cheats"])
            self.assertEqual(dis_payload["cascaded_dependents"], ["ui-addon"])
            self.assertFalse(ctrl.db.get_mod("ui-cheats").enabled)
            self.assertFalse(ctrl.db.get_mod("ui-addon").enabled)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_compat_dialog_settings_and_mod_card_badge(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import CompatCheckDialog, LlamaPkgQtWindow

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

            feed_file = root / "compat.json"
            feed_file.write_text(json.dumps(_sample_feed_dict()), encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir),
                explicit_mods_dir=mods_dir,
            )
            pkg = root / "UI_Cheats.package"
            pkg.write_bytes(b"DBPF" + b"\x00" * 92)
            ctrl.add_mod(pkg, slug="ui-cheats")

            win = LlamaPkgQtWindow(ctrl)
            try:
                win.show()
                app.processEvents()

                # Save compat feed in Settings tab & verify persistence
                win.set_compat_feeds_input.setText(str(feed_file))
                win.set_compat_timeout_input.setText("22")
                win._on_save_settings()
                saved = ctrl.load_persisted_config()
                self.assertEqual(saved.compat.feed_urls, [str(feed_file)])
                self.assertEqual(saved.compat.timeout_seconds, 22.0)

                # CompatCheckDialog fetches feed, populates table, shows BROKEN badge on Mod card, and disables broken mod
                dlg = CompatCheckDialog(ctrl, win, on_changed=win.refresh_all, auto_check=False)
                try:
                    dlg.show()
                    dlg.start_check(refresh=True, sync=True)
                    app.processEvents()
                    self.assertEqual(dlg.table.rowCount(), 1)
                    self.assertEqual(dlg.table.item(0, 0).text(), "BROKEN")
                    self.assertTrue(dlg.btn_disable_broken.isEnabled())

                    # Mod card now renders the BROKEN pill!
                    card = win._grid_cards["ui-cheats"]
                    pill_texts = [lbl.text() for lbl in card.findChildren(QtWidgets.QLabel)]
                    self.assertIn("BROKEN", pill_texts)

                    disabled_cnt = dlg.disable_broken(skip_confirm=True)
                    app.processEvents()
                    self.assertEqual(disabled_cnt, 1)
                    self.assertFalse(ctrl.db.get_mod("ui-cheats").enabled)
                finally:
                    dlg.close()
            finally:
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
