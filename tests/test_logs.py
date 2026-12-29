# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Sims 4 lastException / lastUIException inspector (`llamapkg logs`)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager
from llamapkg.logs import clear_log_files, discover_log_files, inspect_log_file


def _make_ts4script(dest: Path, module_entries: dict[str, bytes]) -> Path:
    """Create a realistic .ts4script (ZIP archive containing compiled .pyc/.py modules)."""
    with zipfile.ZipFile(dest, "w") as zf:
        for name, data in module_entries.items():
            zf.writestr(name, data)
    return dest


class TestLogsInspector(unittest.TestCase):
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
        self.manager = ModManager(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_attributes_windows_build_path_via_staged_ts4script_zip_contents(self) -> None:
        # Install a realistic MCCC .ts4script ZIP containing mc_cmd_center/mc_injections.pyc.
        script_path = _make_ts4script(
            self.root / "mc_cmd_center.ts4script",
            {
                "mc_cmd_center/__init__.pyc": b"\x00\x00",
                "mc_cmd_center/mc_injections.pyc": b"\x00\x00",
            },
        )
        self.manager.add(script_path, slug="mccc")

        # Realistic Sims 4 lastException.txt where traceback shows EA frames + Windows build path
        # (NO .ts4script filename in the traceback at all!).
        le_xml = """<?xml version="1.0" ?><root>
<report>
  <version>2</version>
  <gameversion>1.112.481.1030</gameversion>
  <datetime>2026-12-28 05:30:00</datetime>
  <categoryid>mc_injections.py:142</categoryid>
  <desyncdata>Exception in Sim Timeline: Exception running Element (AttributeError: 'NoneType' object has no attribute 'sim_info')
Traceback (most recent call last):
  File "T:\\InGame\\Gameplay\\Scripts\\Server\\scheduling.py", line 219, in simulate
  File "T:\\InGame\\Gameplay\\Scripts\\Server\\alarms.py", line 260, in _run
  File "E:\\Builds\\MCCC_2026\\mc_cmd_center\\mc_injections.py", line 142, in inject_sim_tick
AttributeError: 'NoneType' object has no attribute 'sim_info'
  </desyncdata>
</report>
</root>
"""
        le_file = self.game_dir / "lastException.txt"
        le_file.write_text(le_xml, encoding="utf-8")

        result = inspect_log_file(le_file, db=self.db, paths=self.paths)
        self.assertEqual(result.game_version, "1.112.481.1030")
        self.assertEqual(result.total_reports, 1)
        self.assertEqual(len(result.reports[0].frames), 3)
        # Only the non-EA frame should appear in mod_frames!
        self.assertEqual(len(result.reports[0].mod_frames), 1)
        self.assertIn("mc_injections.py", result.reports[0].mod_frames[0].file_path)

        # Must attribute back to `mccc` via staged .ts4script ZIP inspection!
        self.assertEqual(len(result.suspected_mods), 1)
        self.assertEqual(result.suspected_mods[0].slug, "mccc")
        self.assertEqual(result.suspected_mods[0].matched_by, "script-module")
        self.assertEqual(result.suspected_mods[0].script_file, "mccc/mc_cmd_center.ts4script")

    def test_explicit_ts4script_path_unmatched_script_and_malformed_xml_fallback(self) -> None:
        # Install one tracked script mod; leave a second script untracked.
        tracked = _make_ts4script(self.root / "ui_cheats.ts4script", {"ui_cheats.pyc": b"x"})
        self.manager.add(tracked, slug="ui-cheats")

        # Malformed/truncated XML log referencing both tracked and untracked .ts4script files.
        malformed = """<root><report><desyncdata>
Traceback (most recent call last):
  File "T:\\InGame\\Gameplay\\Scripts\\Core\\sims4\\utils.py", line 179, in wrapper
  File "C:\\Users\\steamuser\\Documents\\Electronic Arts\\The Sims 4\\Mods\\ui-cheats\\ui_cheats.ts4script\\ui_cheats.py", line 55, in on_click
  File "C:\\Users\\steamuser\\Documents\\Electronic Arts\\The Sims 4\\Mods\\Other\\mystery_mod.ts4script\\broken.py", line 9, in fail
RuntimeError: boom
"""
        log_path = self.game_dir / "lastUIException.txt"
        log_path.write_text(malformed, encoding="utf-8")

        result = inspect_log_file(log_path, db=self.db, paths=self.paths)
        self.assertEqual(result.kind, "ui-exception")
        self.assertEqual([m.slug for m in result.suspected_mods], ["ui-cheats"])
        self.assertEqual(result.suspected_mods[0].matched_by, "ts4script-path")
        self.assertEqual(result.unmatched_scripts, ["mystery_mod.ts4script"])
        self.assertIn("RuntimeError: boom", result.reports[0].exception_summary)

    def test_cli_logs_list_inspect_file_and_clear(self) -> None:
        script_path = _make_ts4script(self.root / "cool_mod.ts4script", {"cool_mod/core.pyc": b"1"})
        self.manager.add(script_path, slug="cool-mod")

        le_file = self.game_dir / "lastException.txt"
        le_file.write_text(
            '<root><report><gameversion>1.112</gameversion><desyncdata>\n'
            '  File "Mods/cool-mod/cool_mod.ts4script/cool_mod/core.py", line 12, in run\n'
            "ValueError: bad tuning\n"
            "</desyncdata></report></root>",
            encoding="utf-8",
        )
        crash_file = self.game_dir / "lastCrash_1234.txt"
        crash_file.write_text("crash dump", encoding="utf-8")

        env = {
            "LLAMAPKG_CONFIG_DIR": str(self.paths.config_dir),
            "LLAMAPKG_DATA_DIR": str(self.paths.data_dir),
            "LLAMAPKG_CACHE_DIR": str(self.paths.cache_dir),
            "LLAMAPKG_MODS_DIR": str(self.mods_dir),
        }

        def run_cli(argv: list[str]) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli_main(argv)
            return code, out.getvalue(), err.getvalue()

        # --list sees both logs.
        code, out, err = run_cli(["logs", "--list", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(len(json.loads(out)["logs"]), 2)

        # Default `logs` picks lastException.txt and blames cool-mod.
        code, out, err = run_cli(["logs", "--json"])
        self.assertEqual(code, 0, msg=err)
        data = json.loads(out)
        self.assertEqual(data["suspected_mods"][0]["slug"], "cool-mod")

        # --file works directly on an explicit path.
        code, out, err = run_cli(["logs", "--file", str(le_file)])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("cool-mod", out)
        self.assertIn("llamapkg update cool-mod", out)

        # --clear removes both log files cleanly.
        code, out, err = run_cli(["logs", "--clear", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(len(json.loads(out)["removed"]), 2)
        self.assertEqual(discover_log_files(self.game_dir), [])
        self.assertEqual(clear_log_files(self.game_dir), [])


if __name__ == "__main__":
    unittest.main()
