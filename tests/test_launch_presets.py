# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Save-Linked Profiles & Launch Presets across core, CLI, TUI, and Qt6."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from llamapkg.bisect import bisect_start
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.packs import load_disabled_packs, save_disabled_packs
from llamapkg.profiles import (
    ProfileError,
    ProfileSpec,
    launch_with_profile,
    load_profile,
    save_profile,
    update_profile_preset,
)
from llamapkg.saves import list_save_backups
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


def _setup_workspace(tmp_root: Path) -> tuple[AppPaths, AppConfig, Path, Path, Database]:
    paths = AppPaths(
        config_dir=tmp_root / "config",
        data_dir=tmp_root / "data",
        cache_dir=tmp_root / "cache",
    )
    game_dir = tmp_root / "The Sims 4"
    mods_dir = game_dir / "Mods"
    saves_dir = game_dir / "saves"
    mods_dir.mkdir(parents=True)
    saves_dir.mkdir(parents=True)
    (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
    (game_dir / "localthumbcache.package").write_bytes(b"DBPF-cache")
    (saves_dir / "Slot_00000002.save").write_bytes(b"save-slot-2-data")
    (saves_dir / "Slot_00000005.save").write_bytes(b"save-slot-5-data")

    config = AppConfig(mods_dir=mods_dir)
    db = Database(paths.db_file)
    mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

    for slug in ("mod-legacy", "mod-medieval", "mod-build"):
        pkg = tmp_root / f"{slug}.package"
        pkg.write_bytes(f"pkg-{slug}".encode())
        mgr.add(pkg, slug=slug)
    return paths, config, mods_dir, game_dir, db


class TestSaveLinkedProfilesAndLaunchPresets(unittest.TestCase):
    def test_v1_profile_json_loads_with_safe_preset_defaults(self) -> None:
        v1_raw = {
            "schema_version": 1,
            "name": "classic",
            "description": "Pre-preset profile",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "enabled_mods": ["mod-a", "mod-b"],
        }
        spec = ProfileSpec.from_dict(v1_raw)
        self.assertEqual(spec.name, "classic")
        self.assertIsNone(spec.linked_save_slot)
        self.assertIsNone(spec.linked_save_label)
        self.assertIsNone(spec.disabled_packs)
        self.assertTrue(spec.clear_cache_on_launch)
        self.assertFalse(spec.backup_save_on_launch)
        self.assertEqual(spec.preset_badges(), [])

    def test_save_update_and_launch_profile_presets_preserve_global_packs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, game_dir, db = _setup_workspace(root)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            # Global disabled packs should NOT be overwritten by profile launches.
            save_disabled_packs(paths, ["GP09"])

            # Save "medieval" profile with only mod-medieval enabled + Save + Pack preset + auto-backup.
            mgr.disable("mod-legacy")
            mgr.disable("mod-build")
            spec = save_profile(
                paths=paths,
                db=db,
                name="medieval",
                description="Historical save",
                linked_save_slot="Slot_00000002.save",
                linked_save_label="Medieval Kingdom",
                disabled_packs=["EP09", "SP18"],
                clear_cache_on_launch=True,
                backup_save_on_launch=True,
            )
            self.assertEqual(spec.enabled_mods, ["mod-medieval"])
            self.assertEqual(spec.linked_save_slot, "Slot_00000002.save")
            self.assertEqual(spec.linked_save_label, "Medieval Kingdom")
            self.assertEqual(spec.disabled_packs, ["EP09", "SP18"])
            self.assertTrue(spec.backup_save_on_launch)
            self.assertIn("Save: Medieval Kingdom (Slot_00000002.save)", spec.preset_badges())

            # Re-saving profile mods without preset kwargs preserves linked save & pack preset!
            mgr.enable("mod-build")
            resaved = save_profile(paths=paths, db=db, name="medieval")
            self.assertEqual(resaved.enabled_mods, ["mod-build", "mod-medieval"])
            self.assertEqual(resaved.linked_save_slot, "Slot_00000002.save")
            self.assertEqual(resaved.disabled_packs, ["EP09", "SP18"])
            self.assertTrue(resaved.backup_save_on_launch)

            # Switch to another mod state so launch_with_profile actually has to switch mods.
            mgr.enable("mod-legacy")
            mgr.disable("mod-medieval")
            mgr.disable("mod-build")

            with (
                mock.patch("llamapkg.launcher.shutil.which", side_effect=lambda b: "/usr/bin/steam" if b == "steam" else None),
                mock.patch("llamapkg.launcher.subprocess.Popen") as mock_popen,
            ):
                # 1) Dry-run previews switch & command without mutating mods or creating backups.
                dry = launch_with_profile(
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                    game_data_dir=game_dir,
                    name="medieval",
                    dry_run=True,
                )
                self.assertTrue(dry.launch.dry_run)
                self.assertFalse(dry.launch.launched)
                self.assertEqual(dry.applied.enabled_now, ["mod-build", "mod-medieval"])
                self.assertEqual(dry.applied.disabled_now, ["mod-legacy"])
                self.assertEqual(dry.effective_disabled_packs, ["EP09", "SP18"])
                self.assertEqual(dry.packs_source, "profile")
                self.assertTrue(dry.save_slot_exists)
                self.assertIn("-disablepacks:EP09,SP18", dry.launch.command)
                self.assertIsNone(dry.backup_record)
                self.assertEqual(list_save_backups(paths), [])
                self.assertTrue(db.get_mod("mod-legacy").enabled)  # type: ignore[union-attr]
                mock_popen.assert_not_called()

                # 2) Live launch switches mods, creates pre-launch saves backup, and launches Steam.
                live = launch_with_profile(
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                    game_data_dir=game_dir,
                    name="medieval",
                    dry_run=False,
                )
                self.assertTrue(live.launch.launched)
                self.assertFalse(db.get_mod("mod-legacy").enabled)  # type: ignore[union-attr]
                self.assertTrue(db.get_mod("mod-medieval").enabled)  # type: ignore[union-attr]
                self.assertTrue(db.get_mod("mod-build").enabled)  # type: ignore[union-attr]
                self.assertIsNotNone(live.backup_record)
                self.assertEqual(len(list_save_backups(paths)), 1)
                self.assertEqual(load_disabled_packs(paths), ["GP09"])  # global untouched!
                mock_popen.assert_called_once()
                self.assertIn("-disablepacks:EP09,SP18", mock_popen.call_args.args[0])

                # 3) Profile with disabled_packs=[] explicitly enables ALL packs despite global GP09.
                update_profile_preset(paths=paths, name="medieval", disabled_packs=[])
                all_packs_res = launch_with_profile(
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                    game_data_dir=game_dir,
                    name="medieval",
                    dry_run=True,
                )
                self.assertEqual(all_packs_res.effective_disabled_packs, [])
                self.assertEqual(all_packs_res.packs_source, "profile")
                self.assertEqual(all_packs_res.launch.disable_packs_flag, "")

                # 4) Profile with disabled_packs=None inherits global GP09.
                update_profile_preset(
                    paths=paths,
                    name="medieval",
                    disabled_packs=None,
                    linked_save_slot="Slot_99999999.save",
                )
                inherit_res = launch_with_profile(
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                    game_data_dir=game_dir,
                    name="medieval",
                    dry_run=True,
                )
                self.assertEqual(inherit_res.effective_disabled_packs, ["GP09"])
                self.assertEqual(inherit_res.packs_source, "global")
                self.assertFalse(inherit_res.save_slot_exists)
                self.assertIn("not found in saves/", inherit_res.message)

            # 5) Bisect guardrail blocks launching a profile while bisect is active.
            mgr.enable("mod-legacy")
            bisect_start(paths=paths, config=config, db=db, mods_dir=mods_dir)
            with self.assertRaises(ProfileError):
                launch_with_profile(
                    paths=paths,
                    config=config,
                    db=db,
                    mods_dir=mods_dir,
                    game_data_dir=game_dir,
                    name="medieval",
                    dry_run=True,
                )

    def test_cli_profile_save_link_show_play_and_play_profile_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, _, mods_dir, _, _ = _setup_workspace(root)
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }

            def _run(argv: list[str]) -> tuple[int, str]:
                buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, env, clear=False),
                    mock.patch(
                        "llamapkg.launcher.shutil.which",
                        side_effect=lambda b: "/usr/bin/steam" if b == "steam" else None,
                    ),
                    contextlib.redirect_stdout(buf),
                ):
                    rc = cli_main(["--mods-dir", str(mods_dir), *argv])
                return rc, buf.getvalue()

            rc, out = _run(
                [
                    "profile",
                    "save",
                    "legacy",
                    "--save-slot",
                    "Slot_00000005.save",
                    "--save-label",
                    "Legacy Family",
                    "--disable-packs",
                    "EP01,GP09",
                    "--backup-on-launch",
                    "--json",
                ]
            )
            self.assertEqual(rc, 0)
            saved_json = json.loads(out)
            self.assertEqual(saved_json["linked_save_slot"], "Slot_00000005.save")
            self.assertEqual(saved_json["linked_save_label"], "Legacy Family")
            self.assertEqual(saved_json["disabled_packs"], ["EP01", "GP09"])
            self.assertTrue(saved_json["backup_save_on_launch"])

            rc, out = _run(["profile", "link", "legacy", "--all-packs", "--no-backup-on-launch", "--json"])
            self.assertEqual(rc, 0)
            linked_json = json.loads(out)
            self.assertEqual(linked_json["disabled_packs"], [])
            self.assertFalse(linked_json["backup_save_on_launch"])

            rc, list_out = _run(["profile", "list"])
            self.assertEqual(rc, 0)
            self.assertIn("Legacy Family (Slot_00000005.save)", list_out)
            self.assertIn("Packs: All Enabled", list_out)

            rc, show_out = _run(["profile", "show", "legacy"])
            self.assertEqual(rc, 0)
            self.assertIn("Linked Save:   Legacy Family (Slot_00000005.save)", show_out)
            self.assertIn("Pack Disabler: all packs enabled", show_out)

            rc, play_out = _run(["profile", "play", "legacy", "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            play_json = json.loads(play_out)
            self.assertEqual(play_json["profile"]["name"], "legacy")
            self.assertTrue(play_json["save_slot_exists"])
            self.assertEqual(play_json["launch"]["disable_packs_flag"], "")

            rc, top_play_out = _run(["play", "--profile", "legacy", "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            top_json = json.loads(top_play_out)
            self.assertEqual(top_json["profile"]["name"], "legacy")
            self.assertTrue(top_json["launch"]["dry_run"])

    def test_tui_profiles_tab_displays_preset_badges_and_launches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, _ = _setup_workspace(root)
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            ctrl.save_profile(
                "build-mode",
                description="Pure build setup",
                linked_save_slot="Slot_00000002.save",
                linked_save_label="Builder",
                disabled_packs=["GP09"],
            )

            tui = LlamaPkgTUI(ctrl)
            tui.tab = 5
            tui.selected = 0
            rows, details = tui._build_rows_for_current_tab()
            self.assertTrue(any("Save: Builder (Slot_00000002.save)" in r[0] for r in rows))
            self.assertTrue(any("Packs: -1 (GP09)" in r[0] for r in rows))
            self.assertTrue(any("[p] play preset" in d for d in details))

            with (
                mock.patch(
                    "llamapkg.launcher.shutil.which",
                    side_effect=lambda b: "/usr/bin/steam" if b == "steam" else None,
                ),
                mock.patch("llamapkg.launcher.subprocess.Popen") as mock_popen,
            ):
                tui._handle_action(None, ord("p"))
                mock_popen.assert_called_once()
                self.assertIn("build-mode", tui.status_message)
                self.assertIn("-disablepacks:GP09", mock_popen.call_args.args[0])

    def test_qt6_profile_preset_dialog_create_edit_and_list_display(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from llamapkg.ui.qt_app import LlamaPkgQtWindow, ProfilePresetDialog, QtWidgets
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"Qt6 not available: {exc}")

        _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths, config, mods_dir, _, _ = _setup_workspace(root)
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)

            # Create mode
            dlg = ProfilePresetDialog(ctrl)
            try:
                dlg.name_edit.setText("legacy-qt")
                dlg.desc_edit.setText("Qt preset test")
                idx = dlg.save_slot_combo.findData("Slot_00000002.save")
                self.assertGreater(idx, 0)
                dlg.save_slot_combo.setCurrentIndex(idx)
                dlg.save_label_edit.setText("Legacy Qt")
                dlg.packs_mode_combo.setCurrentIndex(3)  # Custom
                dlg.packs_custom_edit.setText("EP09, GP09")
                dlg.chk_backup_save.setChecked(True)
                dlg._on_save()
                self.assertIsNotNone(dlg.saved_profile)
                assert dlg.saved_profile is not None
                self.assertEqual(dlg.saved_profile.name, "legacy-qt")
                self.assertEqual(dlg.saved_profile.linked_save_slot, "Slot_00000002.save")
                self.assertEqual(dlg.saved_profile.disabled_packs, ["EP09", "GP09"])
                self.assertTrue(dlg.saved_profile.backup_save_on_launch)
            finally:
                dlg.close()

            # Edit mode
            prof = load_profile(paths, "legacy-qt")
            edit_dlg = ProfilePresetDialog(ctrl, edit_profile=prof)
            try:
                self.assertTrue(edit_dlg.name_edit.isReadOnly())
                edit_dlg.packs_mode_combo.setCurrentIndex(1)  # All packs enabled
                edit_dlg.chk_backup_save.setChecked(False)
                edit_dlg._on_save()
                updated = load_profile(paths, "legacy-qt")
                self.assertEqual(updated.disabled_packs, [])
                self.assertFalse(updated.backup_save_on_launch)
                self.assertEqual(updated.linked_save_slot, "Slot_00000002.save")
            finally:
                edit_dlg.close()

            # Window Profiles list renders linked save & packs badges
            win = LlamaPkgQtWindow(ctrl)
            try:
                self.assertGreaterEqual(win.profiles_list.count(), 1)
                text = win.profiles_list.item(0).text()
                self.assertIn("legacy-qt", text)
                self.assertIn("Save: Legacy Qt (Slot_00000002.save)", text)
                self.assertIn("Packs: All Enabled", text)
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
