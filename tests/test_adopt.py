# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for `llamapkg adopt`: scanning, dry-run, depth hoisting, grouping, and rollback safety."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

from llamapkg.adopt import adopt_mods
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import path_depth


class TestAdoptMods(unittest.TestCase):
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
        self.mods_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        self.db = Database(self.paths.db_file)
        self.config = AppConfig(mods_dir=self.mods_dir, deploy_mode="symlink")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dry_run_and_live_adopt_hoists_scripts_pairs_loose_and_preserves_unadopted(self) -> None:
        # 1. Folder with deeply nested .ts4script (depth 2) + .package + misplaced Tray file.
        mccc_dir = self.mods_dir / "MCCC"
        (mccc_dir / "scripts").mkdir(parents=True)
        (mccc_dir / "scripts" / "mc_cmd_center.ts4script").write_bytes(b"mccc-script")
        (mccc_dir / "mc_cmd_center.package").write_bytes(b"mccc-pkg")
        (mccc_dir / "keep_me.trayitem").write_bytes(b"tray-bytes")

        # 2. Loose paired script + package sharing stem.
        (self.mods_dir / "UI_Cheats_Extension.ts4script").write_bytes(b"ui-script")
        (self.mods_dir / "UI_Cheats_Extension.package").write_bytes(b"ui-pkg")

        # 3. Items that must be skipped safely.
        (self.mods_dir / "unextracted.zip").write_bytes(b"PK")
        (self.mods_dir / "lot.trayitem").write_bytes(b"tray")
        os.symlink(self.root / "missing.package", self.mods_dir / "broken.package")

        # Dry run must not mutate Mods/ or DB.
        dry = adopt_mods(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            dry_run=True,
        )
        self.assertEqual(len(dry.errors), 0)
        self.assertEqual({c.slug for c in dry.adopted}, {"mccc", "ui-cheats-extension"})
        self.assertEqual(self.db.list_mods(), [])
        self.assertTrue((mccc_dir / "scripts" / "mc_cmd_center.ts4script").is_file())
        self.assertFalse((mccc_dir / "scripts" / "mc_cmd_center.ts4script").is_symlink())

        # Live adoption.
        live = adopt_mods(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            dry_run=False,
        )
        self.assertEqual(len(live.errors), 0)
        self.assertEqual({c.slug for c in live.adopted}, {"mccc", "ui-cheats-extension"})

        # Resource.cfg untouched.
        self.assertTrue((self.mods_dir / "Resource.cfg").is_file())

        # MCCC .ts4script hoisted to depth 1 and symlinked!
        hoisted = self.mods_dir / "mccc" / "mc_cmd_center.ts4script"
        self.assertTrue(hoisted.is_symlink())
        self.assertEqual(path_depth(hoisted.relative_to(self.mods_dir)), 1)
        self.assertEqual(hoisted.read_bytes(), b"mccc-script")
        self.assertTrue((self.mods_dir / "mccc" / "mc_cmd_center.package").is_symlink())

        # Tray file inside MCCC/ was NOT deleted!
        self.assertTrue((mccc_dir / "keep_me.trayitem").is_file())

        # Loose paired UI_Cheats files adopted together into one package!
        ui_mod = self.db.get_mod("ui-cheats-extension")
        self.assertIsNotNone(ui_mod)
        assert ui_mod is not None
        self.assertEqual(len(ui_mod.files), 2)
        self.assertTrue((self.mods_dir / "ui-cheats-extension" / "UI_Cheats_Extension.ts4script").is_symlink())
        self.assertTrue((self.mods_dir / "ui-cheats-extension" / "UI_Cheats_Extension.package").is_symlink())

        # Skipped top-level items remain untouched.
        self.assertTrue((self.mods_dir / "unextracted.zip").is_file())
        self.assertTrue((self.mods_dir / "lot.trayitem").is_file())
        self.assertTrue((self.mods_dir / "broken.package").is_symlink())

        # Re-running adopt is idempotent: managed mods are skipped cleanly.
        again = adopt_mods(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )
        self.assertEqual(again.adopted, [])
        skipped_reasons = {s.rel_path: s.reason for s in again.skipped}
        self.assertEqual(skipped_reasons.get("mccc"), "Already managed by LlamaPkg")
        self.assertEqual(skipped_reasons.get("ui-cheats-extension"), "Already managed by LlamaPkg")

    def test_group_loose_and_selective_targets(self) -> None:
        (self.mods_dir / "HairA.package").write_bytes(b"hair-a")
        (self.mods_dir / "HairB.package").write_bytes(b"hair-b")
        (self.mods_dir / "LeaveAlone").mkdir()
        (self.mods_dir / "LeaveAlone" / "mod.package").write_bytes(b"stay")

        # Adopt only HairA and HairB bundled into `loose-cc`.
        res = adopt_mods(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            targets=["HairA.package", "HairB.package"],
            group_loose="loose-cc",
        )
        self.assertEqual(len(res.errors), 0)
        self.assertEqual([c.slug for c in res.adopted], ["loose-cc"])
        self.assertEqual(res.adopted[0].file_count, 2)
        self.assertTrue((self.mods_dir / "loose-cc" / "HairA.package").is_symlink())
        self.assertTrue((self.mods_dir / "loose-cc" / "HairB.package").is_symlink())
        # Unselected folder remains untouched and unmanaged.
        self.assertTrue((self.mods_dir / "LeaveAlone" / "mod.package").is_file())
        self.assertFalse((self.mods_dir / "LeaveAlone" / "mod.package").is_symlink())
        self.assertIsNone(self.db.get_mod("leavealone"))

    def test_rollback_restores_originals_if_symlink_deployment_fails(self) -> None:
        mod_dir = self.mods_dir / "MyMod"
        mod_dir.mkdir()
        orig_file = mod_dir / "important.package"
        orig_file.write_bytes(b"precious-data")

        with mock.patch("os.symlink", side_effect=OSError("Operation not permitted")):
            res = adopt_mods(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
            )

        self.assertEqual(res.adopted, [])
        self.assertEqual(len(res.errors), 1)
        # Original file MUST be restored intact and DB/staging clean.
        self.assertTrue(orig_file.is_file())
        self.assertFalse(orig_file.is_symlink())
        self.assertEqual(orig_file.read_bytes(), b"precious-data")
        self.assertIsNone(self.db.get_mod("mymod"))
        self.assertFalse((self.paths.staging_dir / "mymod").exists())

    def test_cli_adopt_end_to_end_and_doctor_clean(self) -> None:
        (self.mods_dir / "WickedMod").mkdir()
        hdr = bytearray(96)
        hdr[0:4] = b"DBPF"
        struct.pack_into("<II", hdr, 4, 2, 1)
        struct.pack_into("<I", hdr, 36, 0)
        struct.pack_into("<I", hdr, 44, 4)
        struct.pack_into("<Q", hdr, 64, 96)
        (self.mods_dir / "WickedMod" / "wicked.package").write_bytes(
            bytes(hdr) + struct.pack("<I", 0)
        )
        with zipfile.ZipFile(self.mods_dir / "WickedMod" / "wicked.ts4script", "w") as zf:
            zf.writestr("wicked/main.py", "print('ok')\n")

        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }

        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(["adopt", "--json"])
        self.assertEqual(code, 0, msg=stderr.getvalue())
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["summary"]["adopted_mods"], 1)
        self.assertEqual(payload["adopted"][0]["slug"], "wickedmod")

        # Doctor confirms zero errors after adoption.
        doc = run_doctor(
            mods_dir=self.mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_dir,
        )
        self.assertEqual(doc.error_count, 0)


if __name__ == "__main__":
    unittest.main()
