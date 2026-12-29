# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Sims 4 Saves Backup & Rollback (`The Sims 4/saves/`)."""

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
from llamapkg.config import AppPaths, set_config_value
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.saves import (
    create_save_backup,
    delete_save_backup,
    list_save_backups,
    list_save_slots,
    restore_save_backup,
)


class TestSims4SavesBackup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.paths = AppPaths(
            config_dir=self.root / "cfg",
            data_dir=self.root / "data",
            cache_dir=self.root / "cache",
        )
        self.game_dir = self.root / "The Sims 4"
        self.mods_dir = self.game_dir / "Mods"
        self.saves_dir = self.game_dir / "saves"
        self.mods_dir.mkdir(parents=True)
        self.saves_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        set_config_value("mods_dir", str(self.mods_dir), self.paths)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_backup_restore_with_safety_snapshot_preserves_scratch_and_cli(self) -> None:
        slot2 = self.saves_dir / "Slot_00000002.save"
        slot2_ver0 = self.saves_dir / "Slot_00000002.save.ver0"
        scratch = self.saves_dir / "scratch" / "temp.dat"
        scratch.parent.mkdir(parents=True)
        slot2.write_bytes(b"GEN1-HEALTHY-SAVE-DATA" * 100)
        slot2_ver0.write_bytes(b"GEN1-VER0-BACKUP" * 50)
        scratch.write_bytes(b"transient")

        slots = list_save_slots(self.saves_dir)
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0].filename, "Slot_00000002.save")
        self.assertEqual(slots[0].version_backups, 1)

        # Create backup via CLI
        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }

        def _run(*argv: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli_main(list(argv))
            return code, out.getvalue(), err.getvalue()

        code, out, err = _run("saves", "backup", "Before Patch", "--json")
        self.assertEqual(code, 0, msg=err)
        bak_payload = json.loads(out)
        self.assertEqual(bak_payload["slot_count"], 1)
        self.assertEqual(bak_payload["file_count"], 2)  # .save + .ver0 (scratch excluded!)
        self.assertLess(bak_payload["archive_size_bytes"], bak_payload["original_size_bytes"])
        first_id = bak_payload["backup_id"]

        # Primary-only backup excludes .ver0
        rec_prim = create_save_backup(
            self.saves_dir, paths=self.paths, label="Primary Only", include_versions=False
        )
        self.assertEqual(rec_prim.file_count, 1)

        # Simulate a broken mod corrupting Slot_00000002.save and creating Slot_00000003.save
        slot2.write_bytes(b"CORRUPTED-SAVE-AFTER-PATCH")
        slot3 = self.saves_dir / "Slot_00000003.save"
        slot3.write_bytes(b"NEW-SLOT-3")

        # Restore original backup via CLI -> creates automatic pre-restore safety backup!
        code, out, err = _run("saves", "restore", first_id, "--json")
        self.assertEqual(code, 0, msg=err)
        rest_payload = json.loads(out)
        self.assertEqual(rest_payload["restored_files"], 2)
        self.assertIsNotNone(rest_payload["safety_backup"])
        self.assertEqual(slot2.read_bytes(), b"GEN1-HEALTHY-SAVE-DATA" * 100)
        self.assertEqual(slot2_ver0.read_bytes(), b"GEN1-VER0-BACKUP" * 50)
        self.assertFalse(slot3.exists())
        # Transient scratch/ untouched
        self.assertTrue(scratch.is_file())

        # Rolling forward to the automatic safety backup recovers Slot_00000003.save!
        safety_id = rest_payload["safety_backup"]["backup_id"]
        res2 = restore_save_backup(
            safety_id,
            saves_dir=self.saves_dir,
            paths=self.paths,
            create_safety_backup=False,
        )
        self.assertTrue(slot3.is_file())
        self.assertEqual(slot2.read_bytes(), b"CORRUPTED-SAVE-AFTER-PATCH")
        self.assertEqual(res2.backup.backup_id, safety_id)

        # CLI `open saves --print-only` points to The Sims 4/saves
        code, out, _ = _run("open", "saves", "--print-only")
        self.assertEqual(code, 0)
        self.assertEqual(Path(out.strip()), self.saves_dir)

        # Delete backup cleanly
        before_cnt = len(list_save_backups(self.paths))
        delete_save_backup(rec_prim.backup_id, paths=self.paths)
        self.assertEqual(len(list_save_backups(self.paths)), before_cnt - 1)


if __name__ == "__main__":
    unittest.main()
