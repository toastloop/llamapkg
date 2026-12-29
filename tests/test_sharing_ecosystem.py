# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for Sharing & Ecosystem: .llamapack Collections, Opt-In Self-Update, and gettext i18n."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from llamapkg.cli import main as cli_main
from llamapkg.collections import (
    CollectionModItem,
    ModCollection,
    apply_collection_metadata,
    build_collection,
    preview_collection_import,
    read_collection,
    write_collection,
)
from llamapkg.config import AppConfig, AppPaths, load_config, set_config_value
from llamapkg.db import Database
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.i18n import (
    _,
    compile_po_file,
    default_locales_dir,
    normalize_locale_code,
    resolve_locale,
    set_locale,
)
from llamapkg.installer import ModManager
from llamapkg.selfupdate import (
    check_for_app_update,
    is_newer_version,
    parse_semver_tuple,
)
from llamapkg.ui.controller import LlamaPkgController


class _FakeHTTPResponse:
    def __init__(self, payload: object) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._data

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestSharingAndEcosystem(unittest.TestCase):
    def tearDown(self) -> None:
        set_locale("en")

    def test_llamapack_collection_export_inspect_import_cli_and_qt6(self) -> None:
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
            config = AppConfig(mods_dir=mods_dir)
            db = Database(paths.db_file)
            mgr = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

            pkg = root / "mccc.package"
            pkg.write_bytes(b"mod-binary-payload-not-exported")
            mgr.add(
                pkg,
                slug="mccc",
                display_name="MC Command Center",
                version="2026.1",
                source_provider="web",
                source_url="https://deaderpool-mccc.com/",
                category="utility",
                notes="Core tuning mod",
            )

            # Export collection (auto-appends .llamapack and excludes binary payloads)
            coll = build_collection(
                paths=paths,
                db=db,
                title="Cozy Realism",
                author="toastloop",
                description="Lightweight creator-respecting collection",
                tags="realism, maxis-match",
                game_version="1.112.519.1020",
            )
            written = write_collection(coll, root / "cozy-realism")
            self.assertEqual(written.suffix, ".llamapack")
            raw_text = written.read_text(encoding="utf-8")
            self.assertNotIn("mod-binary-payload", raw_text)

            reloaded = read_collection(written)
            self.assertEqual(reloaded.title, "Cozy Realism")
            self.assertEqual(reloaded.author, "toastloop")
            self.assertEqual(reloaded.tags, ["maxis-match", "realism"])
            self.assertEqual(len(reloaded.mods), 1)

            # Build a richer incoming collection with installed, CurseForge, creator-link, and local-only mods
            # Strip metadata from installed mccc first to test apply_collection_metadata!
            db.set_categories("mccc", [])
            db.update_mod_details("mccc", notes=None, requires=[])

            shared = ModCollection(
                title="Shared Pack",
                author="creator",
                exported_at="2026-12-29T00:00:00+00:00",
                mods=[
                    CollectionModItem(
                        slug="mccc",
                        name="MC Command Center",
                        source_provider="web",
                        source_url="https://deaderpool-mccc.com/",
                        alt_links=[{"label": "Patreon", "provider": "patreon", "url": "https://www.patreon.com/mccc"}],
                        categories=["utility", "gameplay"],
                        load_priority=600,
                        notes="Curated note",
                        requires=["xml-injector"],
                    ),
                    CollectionModItem(
                        slug="xml-injector",
                        name="XML Injector",
                        source_provider="curseforge",
                        source_id="998877",
                        source_url="https://www.curseforge.com/sims4/mods/xml-injector",
                        categories=["library"],
                    ),
                    CollectionModItem(
                        slug="patreon-hair",
                        name="Patreon Hair",
                        source_provider="patreon",
                        source_url="https://www.patreon.com/posts/12345",
                        categories=["cas"],
                    ),
                    CollectionModItem(
                        slug="custom-local",
                        name="Local Only Mod",
                        source_provider="local",
                    ),
                ],
            )
            shared_path = write_collection(shared, root / "shared.llamapack")

            plan = preview_collection_import(read_collection(shared_path), db)
            self.assertEqual(plan.installed_count, 1)
            self.assertEqual(plan.auto_installable_count, 1)
            self.assertEqual(plan.manual_link_count, 1)
            self.assertEqual(plan.local_only_count, 1)

            updated = apply_collection_metadata(shared, db)
            self.assertEqual(updated, ["mccc"])
            mccc_after = db.get_mod("mccc")
            self.assertIsNotNone(mccc_after)
            assert mccc_after is not None
            self.assertEqual(mccc_after.categories, ["gameplay", "utility"])
            self.assertEqual(mccc_after.notes, "Curated note")
            self.assertEqual(mccc_after.load_priority, 600)
            self.assertEqual(mccc_after.requires, ["xml-injector"])
            self.assertEqual(len(mccc_after.alt_links), 1)

            # CLI collection export & inspect --json
            env = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
            }
            out_cli = root / "cli-export.llamapack"
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(buf):
                rc = cli_main(
                    [
                        "--mods-dir",
                        str(mods_dir),
                        "collection",
                        "export",
                        str(out_cli),
                        "--title",
                        "CLI Pack",
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(out_cli.is_file())

            buf2 = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(buf2):
                rc2 = cli_main(
                    [
                        "--mods-dir",
                        str(mods_dir),
                        "collection",
                        "inspect",
                        str(shared_path),
                        "--json",
                    ]
                )
            self.assertEqual(rc2, 0)
            insp_data = json.loads(buf2.getvalue())
            self.assertEqual(insp_data["summary"]["total"], 4)

            # Qt6 CollectionImportDialog
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            try:
                from llamapkg.ui.qt_app import CollectionImportDialog, QtWidgets
            except Exception:
                return
            _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
            ctrl = LlamaPkgController(paths=paths, config=config, explicit_mods_dir=mods_dir)
            dlg = CollectionImportDialog(ctrl, shared_path)
            try:
                self.assertEqual(dlg.table.rowCount(), 4)
                dlg._on_apply_metadata()
            finally:
                dlg.close()

    def test_opt_in_self_update_stable_nightly_caching_and_cli(self) -> None:
        self.assertEqual(parse_semver_tuple("v0.4.0"), (0, 4, 0))
        self.assertTrue(is_newer_version("0.4.0", "0.3.0"))
        self.assertFalse(is_newer_version("0.3.0", "0.3.0"))
        self.assertFalse(is_newer_version("0.2.9", "0.3.0"))

        fake_releases = [
            {
                "tag_name": "nightly",
                "prerelease": True,
                "draft": False,
                "html_url": "https://github.com/toastloop/llamapkg/releases/tag/nightly",
                "published_at": "2026-12-29T04:00:00Z",
                "body": "Nightly rolling build",
            },
            {
                "tag_name": "v0.4.0",
                "prerelease": False,
                "draft": False,
                "html_url": "https://github.com/toastloop/llamapkg/releases/tag/v0.4.0",
                "published_at": "2026-12-30T12:00:00Z",
                "body": "Big release notes",
            },
            {
                "tag_name": "v0.3.0",
                "prerelease": False,
                "draft": False,
                "html_url": "https://github.com/toastloop/llamapkg/releases/tag/v0.3.0",
                "published_at": "2026-12-29T12:00:00Z",
                "body": "Older release",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            # Strictly opt-in by default
            default_cfg = load_config(paths, env={})
            self.assertFalse(default_cfg.ui.check_updates)
            self.assertEqual(default_cfg.ui.update_channel, "stable")

            set_config_value("ui.check_updates", "true", paths)
            set_config_value("ui.update_channel", "nightly", paths)
            updated_cfg = load_config(paths, env={})
            self.assertTrue(updated_cfg.ui.check_updates)
            self.assertEqual(updated_cfg.ui.update_channel, "nightly")

            with mock.patch(
                "llamapkg.selfupdate.urllib_request.urlopen",
                return_value=_FakeHTTPResponse(fake_releases),
            ) as mock_open:
                stable = check_for_app_update(
                    paths, channel="stable", current_version="0.3.0", refresh=True
                )
                self.assertTrue(stable.update_available)
                self.assertEqual(stable.latest_version, "0.4.0")
                self.assertFalse(stable.from_cache)
                self.assertEqual(mock_open.call_count, 1)

                # Cached call does NOT hit the network
                cached = check_for_app_update(paths, channel="stable", current_version="0.3.0")
                self.assertTrue(cached.from_cache)
                self.assertEqual(cached.latest_version, "0.4.0")
                self.assertEqual(mock_open.call_count, 1)

                # Nightly channel selects rolling nightly tag
                nightly = check_for_app_update(
                    paths, channel="nightly", current_version="0.3.0", refresh=True
                )
                self.assertTrue(nightly.update_available)
                self.assertEqual(nightly.tag_name, "nightly")

                # CLI `llamapkg self-update --channel stable --json`
                env = {
                    "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                    "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                    "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                }
                buf = io.StringIO()
                with mock.patch.dict(os.environ, env, clear=False), contextlib.redirect_stdout(buf):
                    rc = cli_main(["self-update", "--channel", "stable", "--refresh", "--json"])
                self.assertEqual(rc, 0)
                cli_data = json.loads(buf.getvalue())
                self.assertEqual(cli_data["latest_version"], "0.4.0")

    def test_gettext_i18n_locale_resolution_po_compilation_and_translation(self) -> None:
        self.assertEqual(normalize_locale_code("es_ES.UTF-8"), "es")
        self.assertEqual(normalize_locale_code("pt-br"), "pt_BR")
        self.assertEqual(normalize_locale_code("C.UTF-8"), "en")
        self.assertEqual(resolve_locale("auto", env={"LANG": "fr_FR.UTF-8"}), "fr")
        self.assertEqual(
            resolve_locale("de", env={"LLAMAPKG_LANG": "ja", "LANG": "fr_FR.UTF-8"}),
            "ja",
        )

        # Verify shipped POT & ES .po catalog compile cleanly into a temp locales dir
        repo_locales = default_locales_dir()
        es_po = repo_locales / "es" / "LC_MESSAGES" / "llamapkg.po"
        self.assertTrue(es_po.is_file())
        self.assertTrue((repo_locales / "llamapkg.pot").is_file())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_locales = Path(tmp) / "locales"
            target_po = tmp_locales / "es" / "LC_MESSAGES" / "llamapkg.po"
            target_po.parent.mkdir(parents=True)
            shutil.copy2(es_po, target_po)

            mo_path = compile_po_file(target_po, tmp_locales / "es" / "LC_MESSAGES" / "llamapkg.mo")
            self.assertTrue(mo_path.is_file())

            active = set_locale("es", locales_dir=tmp_locales)
            self.assertEqual(active, "es")
            self.assertEqual(_("Play Sims 4"), "Jugar a Los Sims 4")
            self.assertEqual(_("Settings"), "Configuración")

            set_locale("en", locales_dir=tmp_locales)
            self.assertEqual(_("Play Sims 4"), "Play Sims 4")

            # Config persistence for ui.language
            paths = AppPaths(
                config_dir=Path(tmp) / "cfg",
                data_dir=Path(tmp) / "data",
                cache_dir=Path(tmp) / "cache",
            )
            cfg = set_config_value("ui.language", "pt_BR", paths)
            self.assertEqual(cfg.ui.language, "pt_BR")
            self.assertEqual(load_config(paths, env={}).ui.language, "pt_BR")


if __name__ == "__main__":
    unittest.main()
