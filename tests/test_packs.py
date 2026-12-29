# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Sims 4 Pack Disabler (`-disablepacks:...` helper & CLI)."""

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
from llamapkg.config import AppPaths
from llamapkg.packs import (
    build_disable_packs_flag,
    list_packs_with_state,
    load_disabled_packs,
    normalize_pack_code,
    parse_pack_codes,
    save_disabled_packs,
)


class TestSims4PackDisabler(unittest.TestCase):
    def test_normalize_parse_sort_and_build_flag(self) -> None:
        self.assertEqual(normalize_pack_code("gp09"), "GP09")
        self.assertEqual(normalize_pack_code("ep1"), "EP01")
        with self.assertRaises(ValueError):
            normalize_pack_code("INVALID")

        codes = parse_pack_codes("-disablepacks:SP22, gp09, ep09, GP09, ep01")
        self.assertEqual(codes, ["EP01", "EP09", "GP09", "SP22"])
        self.assertEqual(
            build_disable_packs_flag(codes),
            "-disablepacks:EP01,EP09,GP09,SP22",
        )
        self.assertEqual(build_disable_packs_flag([]), "")

    def test_persistence_and_cli_packs_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }

            def _run(*argv: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False):
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli_main(list(argv))
                return code, out.getvalue(), err.getvalue()

            code, out, err = _run("packs", "disable", "gp09", "ep09", "ep99", "--json")
            self.assertEqual(code, 0, msg=err)
            payload = json.loads(out)
            self.assertEqual(payload["disabled_packs"], ["EP09", "EP99", "GP09"])
            self.assertEqual(payload["launch_flag"], "-disablepacks:EP09,EP99,GP09")

            # Custom future code EP99 appears cleanly in list_packs_with_state
            listed = dict((p.code, dis) for p, dis in list_packs_with_state(paths))
            self.assertTrue(listed["EP99"])
            self.assertTrue(listed["GP09"])
            self.assertFalse(listed["EP01"])

            # `packs flag` prints exact raw Steam Launch Options string
            code, out, _ = _run("packs", "flag")
            self.assertEqual(code, 0)
            self.assertEqual(out.strip(), "-disablepacks:EP09,EP99,GP09")

            # Re-enable one pack
            code, out, _ = _run("packs", "enable", "EP99", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["launch_flag"], "-disablepacks:EP09,GP09")

            # Re-enable all packs
            code, out, _ = _run("packs", "enable", "--all", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(load_disabled_packs(paths), [])
            self.assertEqual(json.loads(out)["launch_flag"], "")

            # Save directly via helper
            save_disabled_packs(paths, ["SP22"])
            self.assertEqual(load_disabled_packs(paths), ["SP22"])


if __name__ == "__main__":
    unittest.main()
