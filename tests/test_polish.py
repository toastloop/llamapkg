# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Heroic/Lutris prefix detection, Options.ini doctor fix, notify/timer, Markdown export, and CI."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.detect import detect_prefixes
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.installer import ModManager
from llamapkg.notify import (
    get_timer_status,
    install_update_timer,
    send_desktop_notification,
    uninstall_update_timer,
)
from llamapkg.priority import set_mod_priority
from llamapkg.profiles import build_lockfile, render_lockfile_markdown


class TestReleasePolishFeatures(unittest.TestCase):
    def test_detect_heroic_and_lutris_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()

            # 1. Heroic GamesConfig JSON pointing to a custom SD-card Proton prefix (`pfx/drive_c`)
            sd_pfx = Path(tmp) / "sdcard" / "HeroicSims4"
            h_mods = sd_pfx / "pfx" / "drive_c" / "users" / "steamuser" / "Documents" / "Electronic Arts" / "The Sims 4" / "Mods"
            h_mods.mkdir(parents=True)
            cfg_dir = home / ".config" / "heroic" / "GamesConfig"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "sims4.json").write_text(
                json.dumps({"sims4": {"winePrefix": str(sd_pfx)}}), encoding="utf-8"
            )

            # 2. Lutris YAML config pointing to a Wine prefix (`drive_c`)
            lut_pfx = Path(tmp) / "lutris-ea"
            l_mods = lut_pfx / "drive_c" / "users" / "matt" / "Documents" / "Electronic Arts" / "The Sims 4" / "Mods"
            l_mods.mkdir(parents=True)
            lgames = home / ".config" / "lutris" / "games"
            lgames.mkdir(parents=True)
            (lgames / "ea-app-123.yml").write_text(
                f"game:\n  prefix: {lut_pfx}\n", encoding="utf-8"
            )

            # 3. Lutris pga.db SQLite entry pointing to another Wine prefix
            lut_db_pfx = Path(tmp) / "lutris-db-sims4"
            ldb_mods = lut_db_pfx / "drive_c" / "users" / "matt" / "Documents" / "Electronic Arts" / "The Sims 4" / "Mods"
            ldb_mods.mkdir(parents=True)
            pga_db = home / ".local" / "share" / "lutris" / "pga.db"
            pga_db.parent.mkdir(parents=True)
            conn = sqlite3.connect(pga_db)
            conn.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, directory TEXT)")
            conn.execute("INSERT INTO games (directory) VALUES (?)", (str(lut_db_pfx),))
            conn.commit()
            conn.close()

            found = detect_prefixes(home=home, platform="linux")
            by_kind = {(p.source_kind, p.mods_dir) for p in found}
            self.assertIn(("heroic", h_mods), by_kind)
            self.assertIn(("lutris", l_mods), by_kind)
            self.assertIn(("lutris", ldb_mods), by_kind)

    def test_doctor_fix_options_enables_mods_and_backs_up_options_ini(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            game_dir = root / "The Sims 4"
            mods_dir = game_dir / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            opt_file = game_dir / "Options.ini"
            orig_text = "[options]\nmodsdisabled = 1\nscriptmodsenabled = 0\n"
            opt_file.write_text(orig_text, encoding="utf-8")

            db = Database(paths.db_file)
            rep_before = run_doctor(mods_dir=mods_dir, db=db, paths=paths, game_data_dir=game_dir)
            codes_before = {f.code for f in rep_before.findings}
            self.assertIn("OPTIONS_MODS_DISABLED", codes_before)
            self.assertIn("OPTIONS_SCRIPTS_DISABLED", codes_before)

            rep_after = run_doctor(
                mods_dir=mods_dir,
                db=db,
                paths=paths,
                game_data_dir=game_dir,
                fix_options_ini=True,
            )
            self.assertIn("OPTIONS_INI_FIXED", {f.code for f in rep_after.findings})
            updated_text = opt_file.read_text(encoding="utf-8")
            self.assertIn("modsdisabled = 0", updated_text)
            self.assertIn("scriptmodsenabled = 1", updated_text)
            backup = game_dir / "Options.ini.llamapkg.bak"
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_text(encoding="utf-8"), orig_text)

    def test_desktop_notification_and_systemd_user_timer_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "systemd" / "user"
            st0 = get_timer_status(systemd_dir=sdir)
            self.assertFalse(st0.installed)

            st1 = install_update_timer(
                on_calendar="hourly",
                exec_override="/usr/local/bin/llamapkg",
                systemd_dir=sdir,
                run_systemctl=False,
            )
            self.assertTrue(st1.installed)
            self.assertEqual(st1.on_calendar, "hourly")
            self.assertIn("update --check-only --notify", st1.service_file.read_text(encoding="utf-8"))
            self.assertIn("OnCalendar=hourly", st1.timer_file.read_text(encoding="utf-8"))

            st2 = uninstall_update_timer(systemd_dir=sdir, run_systemctl=False)
            self.assertFalse(st2.installed)
            self.assertFalse(st2.service_file.exists())
            self.assertFalse(st2.timer_file.exists())

        with mock.patch("shutil.which", return_value="/usr/bin/notify-send"), mock.patch(
            "subprocess.run", return_value=mock.Mock(returncode=0, stdout="", stderr="")
        ) as run_mock:
            ok, _ = send_desktop_notification("LlamaPkg", "2 updates ready")
            self.assertTrue(ok)
            cmd = run_mock.call_args.args[0]
            self.assertIn("/usr/bin/notify-send", cmd)
            self.assertIn("LlamaPkg", cmd)

    def test_curated_modlist_and_markdown_export_cli(self) -> None:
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

            db = Database(paths.db_file)
            config = AppConfig(mods_dir=mods_dir, deploy_mode="symlink")
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            p1 = root / "mccc.package"
            p1.write_bytes(b"m1")
            p2 = root / "hair.package"
            p2.write_bytes(b"m2")
            mgr.add(
                p1,
                slug="mccc",
                display_name="MC Command Center",
                version="2026.1.0",
                category="gameplay",
                source_provider="web",
                source_url="https://deaderpool-mccc.com",
                notes="Core story progression",
            )
            mgr.add(p2, slug="long-hair", display_name="Long Hair", category="cas")
            set_mod_priority("mccc", 700, db=db, mods_dir=mods_dir)

            lf = build_lockfile(
                paths=paths,
                db=db,
                category="gameplay",
                title="Cozy Gameplay Pack",
                description="Essential gameplay tweaks",
            )
            self.assertEqual([m.slug for m in lf.mods], ["mccc"])
            md = render_lockfile_markdown(lf)
            self.assertIn("# Cozy Gameplay Pack", md)
            self.assertIn("[MC Command Center](https://deaderpool-mccc.com)", md)
            self.assertIn("Priority 700", md)
            self.assertIn("Core story progression", md)
            self.assertNotIn("Long Hair", md)

            # CLI curated Markdown export to file
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out_md = root / "modlist.md"
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(buf):
                rc = cli_main(
                    [
                        "export",
                        "mccc",
                        "--format",
                        "markdown",
                        "--title",
                        "Starter Pack",
                        "-o",
                        str(out_md),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(out_md.is_file())
            self.assertIn("# Starter Pack", out_md.read_text(encoding="utf-8"))

    def test_ci_workflow_and_readme_document_latest_commands(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        ci_file = repo_root / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_file.is_file())
        ci_text = ci_file.read_text(encoding="utf-8")
        self.assertIn("QT_QPA_PLATFORM: offscreen", ci_text)
        self.assertIn("unittest discover", ci_text)

        readme = (repo_root / "README.md").read_text(encoding="utf-8")
        for token in (
            "llamapkg detect",
            "llamapkg doctor --fix",
            "--changelog",
            "https://github.com/toastloop/llamapkg/wiki",
            "https://github.com/toastloop/llamapkg/releases/latest",
            "https://github.com/toastloop/llamapkg/releases/tag/nightly",
        ):
            self.assertIn(token, readme, msg=f"README.md missing {token!r}")


if __name__ == "__main__":
    unittest.main()
