# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for the dedicated itch.io (`itch`) provider, CLI, controller, config, and Qt6 UI."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths, ItchConfig, load_config, save_config, set_config_value
from llamapkg.doctor import STANDARD_RESOURCE_CFG
from llamapkg.providers.base import ManualDownloadRequiredError, RemoteFile, RemoteMod
from llamapkg.providers.itch import ItchProvider, parse_itch_url
from llamapkg.providers.registry import build_default_registry
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.controller import LlamaPkgController

SAMPLE_DATA_JSON = json.dumps(
    {
        "id": 987654,
        "title": "Cozy Cottage Overhaul",
        "authors": [{"name": "SimMaker", "url": "https://simmaker.itch.io"}],
        "cover_image": "https://img.itch.zone/aW1nLzEyMzQ1LnBuZw==/original/abc.png",
        "tags": ["sims-4", "cas", "mod"],
        "links": {
            "self": "https://simmaker.itch.io/cozy-cottage",
            "devlog": "https://simmaker.itch.io/cozy-cottage/devlog",
        },
    }
).encode("utf-8")

SAMPLE_DEVLOG_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Cozy Cottage Overhaul devlog</title>
    <item>
      <title>v2.1.0 — Patch 1.114 Fix</title>
      <link>https://simmaker.itch.io/cozy-cottage/devlog/777111/v2-1-0</link>
      <guid>https://simmaker.itch.io/cozy-cottage/devlog/777111/v2-1-0</guid>
      <pubDate>Tue, 29 Dec 2026 01:00:00 GMT</pubDate>
      <description>&lt;ul&gt;&lt;li&gt;Updated tuning for Patch 1.114&lt;/li&gt;&lt;li&gt;Added 4 new swatches&lt;/li&gt;&lt;/ul&gt;</description>
    </item>
  </channel>
</rss>
""".encode("utf-8")


class _FakeHTTPResp:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.reason = "OK"
        self.headers = {"Content-Type": "application/json"}

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


class TestItchProvider(unittest.TestCase):
    def test_parse_itch_url_and_strict_hostname_validation(self) -> None:
        t1 = parse_itch_url("https://simmaker.itch.io/cozy-cottage/")
        self.assertEqual(t1.creator, "simmaker")
        self.assertEqual(t1.project, "cozy-cottage")
        self.assertEqual(t1.source_id, "simmaker/cozy-cottage")
        self.assertEqual(t1.url, "https://simmaker.itch.io/cozy-cottage")
        self.assertEqual(t1.data_json_url, "https://simmaker.itch.io/cozy-cottage/data.json")
        self.assertEqual(t1.devlog_rss_url, "https://simmaker.itch.io/cozy-cottage/devlog.rss")
        self.assertIsNone(t1.post_id)

        t2 = parse_itch_url("simmaker.itch.io/cozy-cottage/devlog/777111/v2-1-0")
        self.assertEqual(t2.post_id, "777111")

        # Strict hostname rejection (no subdomain spoofing or non-itch hosts)
        for bad in (
            "",
            "https://evil-itch.io/cozy-cottage",
            "https://itch.io.evil.com/cozy-cottage",
            "https://itch.io/games",
            "https://simmaker.itch.io/",
            "ftp://simmaker.itch.io/cozy-cottage",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                parse_itch_url(bad)

    def test_config_roundtrip_env_override_and_secret_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(config_dir=root / "cfg", data_dir=root / "data", cache_dir=root / "cache")
            paths.ensure_dirs()

            cfg = AppConfig(itch=ItchConfig(api_key="itch-secret-abc"))
            save_config(cfg, paths)
            loaded = load_config(paths, env={})
            self.assertEqual(loaded.itch.api_key, "itch-secret-abc")
            self.assertNotIn("itch-secret-abc", json.dumps(loaded.to_safe_dict()))

            env_loaded = load_config(paths, env={"ITCH_API_KEY": "env-itch-key-xyz"})
            self.assertEqual(env_loaded.itch.api_key, "env-itch-key-xyz")

            updated = set_config_value("itch.timeout_seconds", "30", paths)
            self.assertEqual(updated.itch.timeout_seconds, 30.0)

            self.assertIn("itch", build_default_registry().available())

    def test_check_api_public_and_authenticated_modes_mask_key(self) -> None:
        # Zero-auth public mode
        pub = ItchProvider(ItchConfig()).check_api()
        self.assertTrue(pub.ok)
        self.assertIn("zero-auth", pub.diagnosis.lower())

        # Authenticated API check masks api_key in endpoint diagnostics
        me_payload = json.dumps({"user": {"id": 42, "username": "simmaker"}}).encode("utf-8")
        with mock.patch("llamapkg.providers.itch.urlopen", return_value=_FakeHTTPResp(me_payload)):
            diag = ItchProvider(ItchConfig(api_key="SUPER_SECRET_ITCH_KEY")).check_api()
        self.assertTrue(diag.ok)
        self.assertIn("@simmaker", diag.diagnosis)
        self.assertNotIn("SUPER_SECRET_ITCH_KEY", diag.endpoint)
        self.assertIn("<api_key>", diag.endpoint)

    def test_zero_auth_devlog_updates_changelogs_and_authenticated_direct_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(config_dir=root / "cfg", data_dir=root / "data", cache_dir=root / "cache")
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            # Install local archive linked to itch.io via CLI `--itch-url`
            src_zip = root / "CozyCottage_v2.0.zip"
            with zipfile.ZipFile(src_zip, "w") as zf:
                zf.writestr("CozyCottage.package", b"DBPF" + b"\x00" * 92)

            with mock.patch("llamapkg.cli.AppPaths.resolve", return_value=paths):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "add",
                            str(src_zip),
                            "--mods-dir",
                            str(mods_dir),
                            "--itch-url",
                            "https://simmaker.itch.io/cozy-cottage",
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                add_data = json.loads(buf.getvalue())
                self.assertEqual(add_data["mod"]["source_provider"], "itch")
                self.assertEqual(add_data["mod"]["source_id"], "simmaker/cozy-cottage")

                # `llamapkg api check itch --json` succeeds in zero-auth mode
                buf_api = io.StringIO()
                with contextlib.redirect_stdout(buf_api):
                    rc_api = cli_main(["api", "check", "itch", "--json"])
                self.assertEqual(rc_api, 0)
                self.assertTrue(json.loads(buf_api.getvalue())["ok"])

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )

            # 1. Zero-auth check_update uses data.json + devlog.rss and extracts clean changelog
            def _fake_public_urlopen(req, timeout=20.0):
                url = req.full_url
                if url.endswith("/data.json"):
                    return _FakeHTTPResp(SAMPLE_DATA_JSON)
                if url.endswith("/devlog.rss"):
                    return _FakeHTTPResp(SAMPLE_DEVLOG_RSS)
                raise AssertionError(f"Unexpected URL: {url}")

            with mock.patch("llamapkg.providers.itch.urlopen", side_effect=_fake_public_urlopen):
                checks = ctrl.check_updates(include_changelogs=True)
            self.assertEqual(len(checks), 1)
            mod, chk, err = checks[0]
            self.assertIsNone(err)
            assert chk is not None
            self.assertTrue(chk.update_available)
            self.assertTrue(chk.requires_manual_download)
            self.assertIn("Updated tuning for Patch 1.114", chk.changelog or "")

            # Zero-auth download_file hands off cleanly to browser
            with self.assertRaises(ManualDownloadRequiredError):
                ItchProvider(ItchConfig()).download_file(
                    RemoteMod(provider="itch", mod_id="simmaker/cozy-cottage", slug="cozy-cottage", name="Cozy Cottage", website_url="https://simmaker.itch.io/cozy-cottage"),
                    RemoteFile(file_id="777111", display_name="v2.1.0", file_name="v2.1.0"),
                    root / "dl",
                )

            # 2. Authenticated itch.io API uploads + direct download via apply_updates()
            new_zip_bytes = io.BytesIO()
            with zipfile.ZipFile(new_zip_bytes, "w") as zf:
                zf.writestr("CozyCottage.package", b"DBPF" + b"\x01" * 92)
            raw_new_zip = new_zip_bytes.getvalue()

            uploads_json = json.dumps(
                {
                    "uploads": [
                        {
                            "id": 555444,
                            "filename": "CozyCottage_v2.1.zip",
                            "display_name": "Cozy Cottage v2.1",
                            "size": len(raw_new_zip),
                            "updated_at": "2026-12-29T02:00:00Z",
                        }
                    ]
                }
            ).encode("utf-8")
            dl_meta_json = json.dumps({"url": "https://cdn.itch.zone/signed/CozyCottage_v2.1.zip"}).encode("utf-8")

            def _fake_auth_urlopen(req, timeout=20.0):
                url = req.full_url
                if url.endswith("/data.json"):
                    return _FakeHTTPResp(SAMPLE_DATA_JSON)
                if url.endswith("/devlog.rss"):
                    return _FakeHTTPResp(SAMPLE_DEVLOG_RSS)
                if "/game/987654/uploads" in url:
                    return _FakeHTTPResp(uploads_json)
                if "/upload/555444/download" in url:
                    return _FakeHTTPResp(dl_meta_json)
                if "cdn.itch.zone" in url:
                    return _FakeHTTPResp(raw_new_zip)
                raise AssertionError(f"Unexpected URL: {url}")

            ctrl_auth = LlamaPkgController(
                paths=paths,
                config=AppConfig(mods_dir=mods_dir, itch=ItchConfig(api_key="test-itch-key")),
                explicit_mods_dir=mods_dir,
            )
            with mock.patch("llamapkg.providers.itch.urlopen", side_effect=_fake_auth_urlopen):
                applied = ctrl_auth.apply_updates(open_manual=False)
            self.assertEqual(len(applied), 1)
            self.assertEqual(applied[0].status, "updated")
            refreshed = ctrl_auth.db.get_mod(mod.slug)
            assert refreshed is not None
            self.assertEqual(refreshed.source_file_id, "555444")

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_edit_dialog_links_mod_to_itch_provider(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]
        from llamapkg.ui.qt_app import EditModDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(config_dir=root / "cfg", data_dir=root / "data", cache_dir=root / "cache")
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            pkg = root / "cottage.package"
            pkg.write_bytes(b"DBPF" + b"\x00" * 92)
            ctrl.add_mod(pkg, slug="cottage")

            dlg = EditModDialog(ctrl, "cottage")
            try:
                dlg.show()
                dlg.provider_combo.setCurrentText("itch")
                dlg.url_input.setText("https://simmaker.itch.io/cozy-cottage")
                dlg._on_save()
                app.processEvents()
            finally:
                dlg.close()

            updated = ctrl.db.get_mod("cottage")
            assert updated is not None
            self.assertEqual(updated.source_provider, "itch")
            self.assertEqual(updated.source_id, "simmaker/cozy-cottage")
            self.assertEqual(updated.source_url, "https://simmaker.itch.io/cozy-cottage")

    def test_cli_itch_import_downloads_update_and_lockfile_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            dl_dir = root / "Downloads"
            dl_dir.mkdir()

            pkg_v1 = root / "CozyMod_v1.0.package"
            pkg_v1.write_bytes(b"DBPF" + b"\x01" * 92)
            pkg_v2 = dl_dir / "CozyMod_v2.0.package"
            pkg_v2.write_bytes(b"DBPF" + b"\x02" * 92)

            env = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg"),
                "LLAMAPKG_DATA_DIR": str(root / "data"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }

            def _fake_urlopen(req, timeout=20):  # noqa: ANN001, ARG001
                url = req.full_url if hasattr(req, "full_url") else str(req)
                if url.endswith("/data.json"):
                    return _FakeHTTPResp(
                        json.dumps({"id": 777, "title": "Cozy Mod"}).encode("utf-8")
                    )
                if url.endswith("/devlog.rss"):
                    return _FakeHTTPResp(
                        b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <guid>devlog-20</guid>
    <title>Cozy Mod v2.0</title>
    <link>https://simmaker.itch.io/cozy-mod/devlog/20/v2</link>
    <description>Updated for latest patch.</description>
  </item>
</channel></rss>"""
                    )
                raise AssertionError(f"Unexpected URL: {url}")

            with mock.patch.dict(os.environ, env, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "add",
                            str(pkg_v1),
                            "--name",
                            "cozy-mod",
                            "--itch-url",
                            "https://simmaker.itch.io/cozy-mod",
                            "--file-pattern",
                            "*CozyMod*",
                            "--post-id",
                            "devlog-10",
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)

                # CLI import-downloads picks up the newer itch archive by file_pattern
                buf = io.StringIO()
                with (
                    mock.patch("llamapkg.providers.itch.urlopen", side_effect=_fake_urlopen),
                    contextlib.redirect_stdout(buf),
                ):
                    rc = cli_main(
                        [
                            "import-downloads",
                            "cozy-mod",
                            "--downloads-dir",
                            str(dl_dir),
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                imp = json.loads(buf.getvalue())
                self.assertEqual(imp["imported_count"], 1)
                self.assertEqual(imp["results"][0]["status"], "imported")
                self.assertEqual(imp["results"][0]["file_id"], "devlog-20")

                # Export lockfile and restore into a fresh environment via Downloads pattern
                lock_path = root / "lock.json"
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli_main(["export", "-o", str(lock_path)])
                self.assertEqual(rc, 0)

            mods_dir_2 = root / "Fresh" / "Mods"
            mods_dir_2.mkdir(parents=True)
            (mods_dir_2 / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            env2 = {
                "LLAMAPKG_CONFIG_DIR": str(root / "cfg2"),
                "LLAMAPKG_DATA_DIR": str(root / "data2"),
                "LLAMAPKG_CACHE_DIR": str(root / "cache2"),
                "LLAMAPKG_MODS_DIR": str(mods_dir_2),
            }
            with mock.patch.dict(os.environ, env2, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "restore",
                            str(lock_path),
                            "--downloads-dir",
                            str(dl_dir),
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                restored = json.loads(buf.getvalue())
                self.assertEqual(restored["results"][0]["status"], "installed")


if __name__ == "__main__":
    unittest.main()
