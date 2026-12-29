# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for automated 50/50 mod bisect (`llamapkg bisect`)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from llamapkg.bisect import (
    BisectError,
    bisect_reset,
    bisect_start,
    bisect_step,
    load_bisect_state,
)
from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.installer import ModManager


class TestBisect5050(unittest.TestCase):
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

    def _install_dummy_mod(self, slug: str, *, enabled: bool = True) -> None:
        pkg = self.root / f"{slug}.package"
        pkg.write_bytes(f"data-{slug}".encode("utf-8"))
        self.manager.add(pkg, slug=slug, enabled=enabled)

    def test_full_5050_isolates_culprit_preserves_keep_and_resets_cleanly(self) -> None:
        # Install 8 suspect mods, 1 kept library, and 1 already-disabled mod.
        suspects = [f"mod-{i:02d}" for i in range(1, 9)]
        for slug in suspects:
            self._install_dummy_mod(slug, enabled=True)
        self._install_dummy_mod("xml-injector", enabled=True)
        self._install_dummy_mod("already-off", enabled=False)

        thumbcache = self.game_dir / "localthumbcache.package"
        thumbcache.write_bytes(b"stale-cache")

        culprit = "mod-06"
        res = bisect_start(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            game_data_dir=self.game_dir,
            keep=["xml-injector"],
            clear_cache=True,
        )
        assert res.state is not None
        self.assertTrue(res.cache_cleared)
        self.assertFalse(thumbcache.exists())
        self.assertEqual(len(res.state.suspects), 8)
        self.assertEqual(res.state.estimated_steps_remaining, 3)

        steps = 0
        state = res.state
        while state.culprit is None:
            steps += 1
            # Verify xml-injector stays enabled and already-off stays disabled every step.
            self.assertTrue((self.mods_dir / "xml-injector" / "xml-injector.package").is_symlink())
            self.assertFalse((self.mods_dir / "already-off" / "already-off.package").exists())

            # Verify active_half matches actual symlinks in Mods/.
            for s in state.active_half:
                self.assertTrue((self.mods_dir / s / f"{s}.package").is_symlink())
            for s in state.inactive_half:
                self.assertFalse((self.mods_dir / s / f"{s}.package").exists())

            verdict = "bad" if culprit in state.active_half else "good"
            step_res = bisect_step(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
                verdict=verdict,
                game_data_dir=self.game_dir,
            )
            assert step_res.state is not None
            state = step_res.state

        self.assertEqual(state.culprit, culprit)
        self.assertEqual(steps, 3)
        # Only culprit + xml-injector enabled for optional in-game confirmation.
        enabled_now = {m.slug for m in self.db.list_mods(enabled=True)}
        self.assertEqual(enabled_now, {culprit, "xml-injector"})

        # Further good/bad calls after isolation must raise cleanly.
        with self.assertRaises(BisectError):
            bisect_step(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
                verdict="bad",
            )

        # Reset with --disable-culprit restores all other mods and leaves culprit + already-off disabled.
        reset_res = bisect_reset(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            game_data_dir=self.game_dir,
            disable_culprit=True,
        )
        self.assertTrue(reset_res.culprit_disabled)
        self.assertIsNone(load_bisect_state(self.paths))

        final_enabled = {m.slug for m in self.db.list_mods(enabled=True)}
        expected_enabled = (set(suspects) - {culprit}) | {"xml-injector"}
        self.assertEqual(final_enabled, expected_enabled)
        self.assertFalse((self.mods_dir / culprit / f"{culprit}.package").exists())
        self.assertFalse((self.mods_dir / "already-off" / "already-off.package").exists())

    def test_odd_suspect_count_isolates_last_mod_and_guardrails(self) -> None:
        # Guardrail: < 2 suspects cannot start.
        self._install_dummy_mod("solo-mod", enabled=True)
        with self.assertRaises(BisectError):
            bisect_start(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
            )

        for idx in range(2, 6):
            self._install_dummy_mod(f"m{idx}", enabled=True)

        # Now 5 suspects: m2, m3, m4, m5, solo-mod. Isolate the very last one (`solo-mod`).
        res = bisect_start(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            clear_cache=False,
        )
        assert res.state is not None
        # Guardrail: cannot start twice.
        with self.assertRaises(BisectError):
            bisect_start(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
            )

        state = res.state
        while state.culprit is None:
            verdict = "bad" if "solo-mod" in state.active_half else "good"
            state = bisect_step(
                paths=self.paths,
                config=self.config,
                db=self.db,
                mods_dir=self.mods_dir,
                verdict=verdict,
            ).state
            assert state is not None

        self.assertEqual(state.culprit, "solo-mod")

        # Plain reset (without --disable-culprit) restores all 5 mods.
        bisect_reset(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            disable_culprit=False,
        )
        self.assertEqual(len(self.db.list_mods(enabled=True)), 5)

    def test_cli_bisect_json_workflow(self) -> None:
        for slug in ("alpha", "beta", "gamma"):
            self._install_dummy_mod(slug, enabled=True)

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

        code, out, _ = run_cli(["bisect", "status", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["active"])

        code, out, err = run_cli(["bisect", "start", "--json"])
        self.assertEqual(code, 0, msg=err)
        start_data = json.loads(out)
        # Suspects sorted: [alpha, beta, gamma] -> active_half = [alpha].
        self.assertEqual(start_data["state"]["active_half"], ["alpha"])

        # Mark `bad` -> immediately isolates `alpha`!
        code, out, err = run_cli(["bisect", "bad", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(json.loads(out)["state"]["culprit"], "alpha")

        code, out, err = run_cli(["bisect", "reset", "--disable-culprit", "--json"])
        self.assertEqual(code, 0, msg=err)
        self.assertTrue(json.loads(out)["culprit_disabled"])
        self.assertEqual({m.slug for m in self.db.list_mods(enabled=True)}, {"beta", "gamma"})


if __name__ == "__main__":
    unittest.main()
