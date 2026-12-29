# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for CLI QoL shortcuts: enable/disable --all, cache clear, tray, and shell completions."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.completion import SUPPORTED_SHELLS, generate_completion
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.tray import extract_tray_thumbnail


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestCLIQoLShortcuts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.game_dir = self.root / "The Sims 4"
        self.mods_dir = self.game_dir / "Mods"
        self.mods_dir.mkdir(parents=True)
        (self.mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
        self.env = {
            "LLAMAPKG_CONFIG_DIR": str(self.root / "cfg"),
            "LLAMAPKG_DATA_DIR": str(self.root / "data"),
            "LLAMAPKG_CACHE_DIR": str(self.root / "cache"),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_enable_and_disable_all(self) -> None:
        for slug in ("mod-a", "mod-b"):
            p = self.root / f"{slug}.package"
            p.write_bytes(b"pkg")
            code, _, err = self._run_cli(["add", str(p), "--name", slug])
            self.assertEqual(code, 0, msg=err)

        # Neither slug nor --all fails cleanly.
        code, _, err = self._run_cli(["disable"])
        self.assertEqual(code, 1)
        self.assertIn("--all", err)

        # `disable --all` unlinks both mods.
        code, out, err = self._run_cli(["disable", "--all", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(len(json.loads(out)["mods"]), 2)
        self.assertFalse((self.mods_dir / "mod-a" / "mod-a.package").exists())
        self.assertFalse((self.mods_dir / "mod-b" / "mod-b.package").exists())

        # `enable --all` restores both mods.
        code, out, err = self._run_cli(["enable", "--all", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(len(json.loads(out)["mods"]), 2)
        self.assertTrue((self.mods_dir / "mod-a" / "mod-a.package").is_symlink())
        self.assertTrue((self.mods_dir / "mod-b" / "mod-b.package").is_symlink())

    def test_cache_clear_deletes_only_cache_and_optional_logs(self) -> None:
        (self.game_dir / "localthumbcache.package").write_bytes(b"thumb" * 10)
        (self.game_dir / "avatarcache.package").write_bytes(b"avatar")
        (self.game_dir / "cache").mkdir()
        (self.game_dir / "cache" / "icon.jpg").write_bytes(b"jpg")
        (self.game_dir / "cachestr").mkdir()
        (self.game_dir / "cachestr" / "spotlight.dat").write_bytes(b"dat")
        (self.game_dir / "lastException.txt").write_text("<root/>", encoding="utf-8")

        # Protected files that must NEVER be touched!
        (self.game_dir / "saves").mkdir()
        save_slot = self.game_dir / "saves" / "Slot_00000002.save"
        save_slot.write_bytes(b"precious-save")
        options_ini = self.game_dir / "Options.ini"
        options_ini.write_text("[options]\n", encoding="utf-8")

        # Dry run leaves everything intact.
        code, out, err = self._run_cli(["cache", "clear", "--dry-run", "--json"])
        self.assertEqual(code, 0, msg=err)
        dry = json.loads(out)
        self.assertEqual(dry["removed_count"], 4)
        self.assertTrue((self.game_dir / "localthumbcache.package").exists())

        # Live clear with --include-logs removes caches + lastException.txt, keeps saves & Options.ini!
        code, out, err = self._run_cli(["cache", "clear", "--include-logs", "--json"])
        self.assertEqual(code, 0, msg=err)
        live = json.loads(out)
        self.assertEqual(live["removed_count"], 5)
        self.assertFalse((self.game_dir / "localthumbcache.package").exists())
        self.assertFalse((self.game_dir / "lastException.txt").exists())
        self.assertTrue(save_slot.is_file())
        self.assertTrue(options_ini.is_file())
        self.assertTrue((self.mods_dir / "Resource.cfg").is_file())

    def test_tray_add_list_remove_deploys_flat_and_notes_companion_cc(self) -> None:
        lot_zip = self.root / "CozyCottage.zip"
        lot_zip.write_bytes(
            _zip_bytes(
                {
                    "CozyCottage/TrayFiles/0x001.trayitem": b"tray-item",
                    "CozyCottage/TrayFiles/0x001.blueprint": b"blueprint",
                    "CozyCottage/CC/cozy_rug.package": b"rug-cc",
                }
            )
        )

        code, out, err = self._run_cli(["tray", "add", str(lot_zip), "--name", "cozy-cottage"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("Added Tray item cozy-cottage", out)
        self.assertIn("llamapkg add", out)  # companion CC hint!

        tray_dir = self.game_dir / "Tray"
        # Deployed flat directly in Tray/ (no nested folders!).
        self.assertTrue((tray_dir / "0x001.trayitem").is_symlink())
        self.assertTrue((tray_dir / "0x001.blueprint").is_symlink())
        self.assertFalse((tray_dir / "cozy_rug.package").exists())

        code, out, err = self._run_cli(["tray", "list", "--json"])
        self.assertEqual(code, 0, msg=err)
        listed = json.loads(out)["tray_items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["slug"], "cozy-cottage")

        code, out, err = self._run_cli(["tray", "remove", "cozy-cottage", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out)["removed"][0]["files_removed"], 2)
        self.assertFalse((tray_dir / "0x001.trayitem").exists())
        self.assertFalse((tray_dir / "0x001.blueprint").exists())

    def test_tray_scan_discovers_ingame_lots_households_parses_metadata_and_prunes(self) -> None:
        tray_dir = self.game_dir / "Tray"
        tray_dir.mkdir(parents=True, exist_ok=True)

        # Build a realistic Sims 4 `.trayitem` header + protobuf payload:
        # field 2 (varint): type=2 (Lot), field 4 (string): name="Sunset Villa", field 6 (string): creator="Matt"
        def _pb_str(field_num: int, text: str) -> bytes:
            enc = text.encode("utf-8")
            return bytes([(field_num << 3) | 2, len(enc)]) + enc

        lot_pb = bytes([(2 << 3) | 0, 2]) + _pb_str(4, "Sunset Villa") + _pb_str(6, "Matt")
        lot_trayitem = struct.pack("<II", 2, len(lot_pb)) + lot_pb

        # Multi-file Lot sharing instance ID `0x0a1b2c3d4e5f6789`
        (tray_dir / "0x00000001!0x0a1b2c3d4e5f6789.trayitem").write_bytes(lot_trayitem)
        (tray_dir / "0x00000000!0x0a1b2c3d4e5f6789.blueprint").write_bytes(b"bp")
        (tray_dir / "0x00000002!0x0a1b2c3d4e5f6789.bpi").write_bytes(b"bpi")

        # Multi-file Household without protobuf metadata (falls back cleanly to extension inference)
        (tray_dir / "0x00000001!0x1122334455667788.trayitem").write_bytes(b"plain")
        (tray_dir / "0x00000000!0x1122334455667788.householdbinary").write_bytes(b"hh")
        (tray_dir / "0x00000002!0x1122334455667788.hhi").write_bytes(b"hhi")

        code, out, err = self._run_cli(["tray", "scan", "--json"])
        self.assertEqual(code, 0, msg=err)
        rep = json.loads(out)
        self.assertEqual(rep["discovered_count"], 2)
        self.assertEqual(rep["total_items"], 2)
        by_slug = {i["slug"]: i for i in rep["discovered"]}
        self.assertIn("sunset-villa", by_slug)
        self.assertEqual(by_slug["sunset-villa"]["name"], "Sunset Villa (Lot · by Matt)")
        self.assertEqual(len(by_slug["sunset-villa"]["files"]), 3)
        self.assertEqual(by_slug["sunset-villa"]["deploy_mode"], "in-game")

        hh_item = next(i for s, i in by_slug.items() if s != "sunset-villa")
        self.assertIn("Household", hh_item["name"])
        self.assertEqual(len(hh_item["files"]), 3)

        # Re-scanning is idempotent (0 new, 2 already tracked).
        code, out, err = self._run_cli(["tray", "scan", "--json"])
        self.assertEqual(code, 0, msg=err)
        rep2 = json.loads(out)
        self.assertEqual(rep2["discovered_count"], 0)
        self.assertEqual(rep2["already_tracked"], 2)

        # Deleting the household in-game and re-scanning prunes its stale record!
        for f in hh_item["files"]:
            (tray_dir / f).unlink()
        code, out, err = self._run_cli(["tray", "scan", "--json"])
        self.assertEqual(code, 0, msg=err)
        rep3 = json.loads(out)
        self.assertEqual(rep3["pruned"], [hh_item["slug"]])
        self.assertEqual(rep3["total_items"], 1)

    def test_open_folder_cli_targets_and_print_only(self) -> None:
        tray_dir = self.game_dir / "Tray"
        tray_dir.mkdir(parents=True, exist_ok=True)

        # --print-only prints the exact path without launching a file manager.
        code, out, err = self._run_cli(["open", "mods", "--print-only"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(out.strip(), str(self.mods_dir))

        code, out, err = self._run_cli(["open", "tray", "--print-only"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(out.strip(), str(tray_dir))

        code, out, err = self._run_cli(["open", "game", "--print-only"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(out.strip(), str(self.game_dir))

        # Launching via mocked xdg-open works for mods, tray, staging, and config.
        with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/xdg-open" if x == "xdg-open" else None), mock.patch("subprocess.Popen") as popen_mock:
            for target in ("mods", "tray", "staging", "config"):
                code, out, err = self._run_cli(["open", target, "--json"])
                self.assertEqual(code, 0, msg=err)
                payload = json.loads(out)
                self.assertTrue(payload["opened"])
                self.assertEqual(payload["target"], target)
            self.assertEqual(popen_mock.call_count, 4)

    def test_recoverable_trash_for_mods_and_tray_items_restore_purge_and_empty(self) -> None:
        # 1. Add a categorized mod, remove it (goes to Trash), and restore it intact!
        pkg = self.root / "cool-mod.package"
        pkg.write_bytes(b"cool-mod-data")
        code, _, err = self._run_cli(["add", str(pkg), "--name", "cool-mod", "-c", "gameplay,utility"])
        self.assertEqual(code, 0, msg=err)

        # CLI `list -s` matches inner .package filename!
        code, out, err = self._run_cli(["list", "-s", "cool-mod.package", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual([m["slug"] for m in json.loads(out)["mods"]], ["cool-mod"])

        code, out, err = self._run_cli(["remove", "cool-mod", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertTrue(json.loads(out)["removed"][0]["trashed"])
        self.assertFalse((self.mods_dir / "cool-mod" / "cool-mod.package").exists())

        code, out, err = self._run_cli(["trash", "list", "--json"])
        self.assertEqual(code, 0, msg=err)
        trash_items = json.loads(out)["trash_items"]
        self.assertEqual(len(trash_items), 1)
        self.assertEqual(trash_items[0]["slug"], "cool-mod")
        self.assertEqual(trash_items[0]["kind"], "mod")

        code, _, err = self._run_cli(["trash", "restore", "cool-mod"])
        self.assertEqual(code, 0, msg=err)
        self.assertTrue((self.mods_dir / "cool-mod" / "cool-mod.package").is_symlink())
        code, out, _ = self._run_cli(["info", "cool-mod", "--json"])
        restored_info = json.loads(out)
        self.assertEqual(restored_info["categories"], ["gameplay", "utility"])
        self.assertTrue(restored_info["enabled"])

        # 2. Removing an in-game scanned Tray item also moves it safely to Trash and restores it!
        tray_dir = self.game_dir / "Tray"
        tray_dir.mkdir(parents=True, exist_ok=True)
        (tray_dir / "0x00000001!0xdeadcafe.trayitem").write_bytes(b"meta")
        (tray_dir / "0x00000000!0xdeadcafe.blueprint").write_bytes(b"bp")
        code, _, err = self._run_cli(["tray", "scan"])
        self.assertEqual(code, 0, msg=err)
        code, out, _ = self._run_cli(["tray", "list", "--json"])
        tray_slug = json.loads(out)["tray_items"][0]["slug"]

        code, _, err = self._run_cli(["tray", "remove", tray_slug])
        self.assertEqual(code, 0, msg=err)
        self.assertFalse((tray_dir / "0x00000001!0xdeadcafe.trayitem").exists())

        code, _, err = self._run_cli(["trash", "restore", tray_slug])
        self.assertEqual(code, 0, msg=err)
        self.assertTrue((tray_dir / "0x00000001!0xdeadcafe.trayitem").is_file())

        # 3. --permanent skips Trash; trash purge and empty clean up Trash permanently.
        code, _, err = self._run_cli(["remove", "cool-mod", "--permanent"])
        self.assertEqual(code, 0, msg=err)
        code, out, _ = self._run_cli(["trash", "list", "--json"])
        self.assertEqual(json.loads(out)["trash_items"], [])

        code, _, err = self._run_cli(["tray", "remove", tray_slug])
        self.assertEqual(code, 0, msg=err)
        code, out, err = self._run_cli(["trash", "empty", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out)["emptied_count"], 1)
        code, out, _ = self._run_cli(["trash", "list", "--json"])
        self.assertEqual(json.loads(out)["trash_items"], [])

    def test_extract_tray_thumbnail_strips_sims4_header_and_prefers_hhi_over_sgi(self) -> None:
        # Realistic Sims 4 .bpi: 24-byte binary header + JPEG SOI..EOI + trailing alpha payload.
        lot_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x11" * 32 + b"\xff\xd9"
        bpi_file = self.root / "0x00000002!0x1234.bpi"
        bpi_file.write_bytes(b"\x01\x00\x00\x00" * 6 + lot_jpg + b"ALPHA_MASK_BYTES")
        got = extract_tray_thumbnail([bpi_file])
        self.assertIsNotNone(got)
        assert got is not None
        self.assertEqual(got[1], ".jpg")
        self.assertEqual(got[0], lot_jpg)

        # Household with both .hhi (family portrait) and .sgi (individual Sim): .hhi wins!
        fam_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF_FAMILY" + b"\x22" * 20 + b"\xff\xd9"
        sim_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF_SINGLE" + b"\x33" * 40 + b"\xff\xd9"
        hhi_file = self.root / "0x00000002!0x5678.hhi"
        sgi_file = self.root / "0x00000012!0x5678.sgi"
        hhi_file.write_bytes(b"\x00" * 24 + fam_jpg)
        sgi_file.write_bytes(b"\x00" * 24 + sim_jpg)
        got_hh = extract_tray_thumbnail([sgi_file, hhi_file])
        self.assertIsNotNone(got_hh)
        assert got_hh is not None
        self.assertEqual(got_hh[0], fam_jpg)

    def test_shell_completion_generators_and_bash_syntax(self) -> None:
        for shell in SUPPORTED_SHELLS:
            code, out, err = self._run_cli(["completion", shell])
            self.assertEqual(code, 0, msg=err)
            self.assertIn("llamapkg", out)
            self.assertIn("bisect", out)
            self.assertIn("profile", out)

        bash_script = generate_completion("bash")
        proc = subprocess.run(
            ["bash", "-n"],
            input=bash_script,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)


if __name__ == "__main__":
    unittest.main()
