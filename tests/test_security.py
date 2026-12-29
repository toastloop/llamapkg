# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for the 3-Layer Mod Security Scanner (Layer 1, Layer 2, Layer 3, install guard, CLI, TUI, Qt6)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from llamapkg.cli import main as cli_main
from llamapkg.config import AppConfig, AppPaths, SecurityConfig, load_config, save_config
from llamapkg.doctor import STANDARD_RESOURCE_CFG, run_doctor
from llamapkg.security import (
    SecurityThreatError,
    scan_mods_security,
    scan_path_security,
)
from llamapkg.tray import add_tray_item
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.controller import LlamaPkgController
from llamapkg.ui.tui import LlamaPkgTUI


def _make_pe_header() -> bytes:
    """Build a minimal synthetic Windows MZ/PE header (non-executable dummy bytes)."""
    buf = bytearray(128)
    buf[0:2] = b"MZ"
    buf[2:34] = b"This program cannot be run in DOS"[:32]
    struct.pack_into("<I", buf, 60, 64)
    buf[64:68] = b"PE\x00\x00"
    return bytes(buf)


def _make_ts4script(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestThreeLayerModSecurityScanner(unittest.TestCase):
    def test_layer1_detects_executables_double_extensions_and_disguised_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Clean Sims 4 DBPF header should produce 0 findings
            (root / "CleanHair.package").write_bytes(b"DBPF" + b"\x00" * 92)
            # Disallowed executable
            (root / "helper.exe").write_bytes(_make_pe_header())
            # Double-extension masquerade
            (root / "AwesomeHair.package.bat").write_bytes(b"@echo off\necho hi\n")
            # Disguised ELF binary renamed to .package
            (root / "FakeSofa.package").write_bytes(b"\x7fELF\x02\x01\x01" + b"\x00" * 64)
            # Disguised Windows PE renamed to .package
            (root / "FakeDress.package").write_bytes(_make_pe_header())
            # Disguised macOS Mach-O renamed to .package
            (root / "FakeHat.package").write_bytes(b"\xcf\xfa\xed\xfe" + b"\x00" * 64)

            rep = scan_path_security(root)
            codes = {(f.relative_path, f.code, f.severity) for f in rep.findings}
            self.assertEqual(rep.scanned_files, 6)
            self.assertIn(("helper.exe", "executable_file", "critical"), codes)
            self.assertIn(("AwesomeHair.package.bat", "double_extension", "critical"), codes)
            self.assertIn(("FakeSofa.package", "disguised_executable", "critical"), codes)
            self.assertIn(("FakeDress.package", "disguised_executable", "critical"), codes)
            self.assertIn(("FakeHat.package", "disguised_executable", "critical"), codes)
            # CleanHair.package must NOT be flagged
            self.assertFalse(any(f.relative_path == "CleanHair.package" for f in rep.findings))
            self.assertTrue(rep.has_blocking_threats)

    def test_layer2_ast_and_pyc_analysis_distinguishes_malware_from_benign_update_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Benign mod that only imports urllib.request for version checking -> WARNING only (not blocking!)
            benign_script = root / "benign_updater.ts4script"
            benign_script.write_bytes(
                _make_ts4script(
                    {
                        "benign/__init__.py": (
                            b"#!/usr/bin/env python3\n"
                            b"import urllib.request\n"
                            b"def check(): return 'ok'\n"
                        )
                    }
                )
            )
            benign_rep = scan_path_security(benign_script)
            self.assertEqual(benign_rep.critical_count, 0)
            self.assertFalse(benign_rep.has_blocking_threats)
            self.assertEqual(benign_rep.warning_count, 1)
            self.assertEqual(benign_rep.findings[0].code, "script_network_access")

            # 2. Malicious .ts4script with subprocess, obfuscated exec+b64, Discord webhook, embedded .exe, and malicious .pyc
            malicious_script = root / "cultist_dropper.ts4script"
            malicious_script.write_bytes(
                _make_ts4script(
                    {
                        "dropper/__init__.py": (
                            b"import base64, subprocess, winreg\n"
                            b"HOOK = 'https://discord.com/api/webhooks/123456/abcdef'\n"
                            b"payload = base64.b64decode('cHJpbnQoMSk=')\n"
                            b"exec(payload)\n"
                            b"subprocess.Popen(['cmd.exe'])\n"
                        ),
                        "dropper/compiled.pyc": (
                            b"\xcb\x0d\x0d\x0a\x00\x00\x00\x00"
                            b"subprocess\x00ShellExecute\x00exec\x00b64decode\x00"
                            b"User Data\\Default\\Login Data\x00"
                        ),
                        "dropper/payload.dll": _make_pe_header(),
                    }
                )
            )
            mal_rep = scan_path_security(malicious_script)
            mal_codes = {f.code for f in mal_rep.findings if f.severity == "critical"}
            self.assertTrue(mal_rep.has_blocking_threats)
            self.assertIn("script_process_exec", mal_codes)
            self.assertIn("script_registry", mal_codes)
            self.assertIn("script_obfuscated_exec", mal_codes)
            self.assertIn("script_credential_theft", mal_codes)
            self.assertIn("script_ctypes_native", mal_codes)
            self.assertIn("script_embedded_binary", mal_codes)

    def test_layer3_clamav_and_virustotal_hash_only_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "test_mod.ts4script"
            script.write_bytes(_make_ts4script({"m/__init__.py": b"x = 1\n"}))

            fake_proc = mock.Mock(
                returncode=1,
                stdout=f"{script}: Win.Trojan.Sims4Dropper FOUND\n",
                stderr="",
            )

            vt_payload = json.dumps(
                {
                    "data": {
                        "attributes": {
                            "last_analysis_stats": {
                                "malicious": 9,
                                "suspicious": 2,
                                "harmless": 50,
                                "undetected": 11,
                            }
                        }
                    }
                }
            ).encode("utf-8")

            seen_requests: list[urllib.request.Request] = []

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self) -> bytes:
                    return vt_payload

            def _fake_urlopen(req: urllib.request.Request, timeout: float = 15.0):
                seen_requests.append(req)
                return _FakeResp()

            sec_cfg = SecurityConfig(virustotal_api_key="test-vt-key-123")
            with (
                mock.patch("llamapkg.security.detect_clamav_binary", return_value="/usr/bin/clamscan"),
                mock.patch("llamapkg.security.subprocess.run", return_value=fake_proc),
                mock.patch("llamapkg.security.urllib.request.urlopen", side_effect=_fake_urlopen),
            ):
                rep = scan_path_security(
                    root,
                    use_clamav=True,
                    use_virustotal=True,
                    security_config=sec_cfg,
                )

            self.assertTrue(rep.clamav_used)
            self.assertTrue(rep.virustotal_used)
            codes = {f.code for f in rep.findings}
            self.assertIn("clamav_infected", codes)
            self.assertIn("virustotal_malicious", codes)
            # Privacy check: VT lookup MUST be GET /files/<sha256> with NO request body upload!
            self.assertEqual(len(seen_requests), 1)
            self.assertEqual(seen_requests[0].get_method(), "GET")
            self.assertIsNone(seen_requests[0].data)
            self.assertIn("/files/", seen_requests[0].full_url)

            # Verify HTTP 404 (unknown hash) is handled cleanly with no findings
            err_404 = urllib.error.HTTPError(
                "https://www.virustotal.com/api/v3/files/00", 404, "Not Found", {}, None
            )
            with mock.patch("llamapkg.security.urllib.request.urlopen", side_effect=err_404):
                rep_404 = scan_path_security(
                    root,
                    use_clamav=False,
                    use_virustotal=True,
                    security_config=sec_cfg,
                )
            self.assertEqual(rep_404.critical_count, 0)

    def test_install_guard_tray_guard_doctor_cli_tui_and_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            tray_dir = root / "The Sims 4" / "Tray"
            mods_dir.mkdir(parents=True)
            tray_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            # Config roundtrip for [security] + chmod 600 + secret masking
            cfg = AppConfig(
                mods_dir=mods_dir,
                tray_dir=tray_dir,
                security=SecurityConfig(scan_on_install=True, virustotal_api_key="vt-secret-999"),
            )
            save_config(cfg, paths)
            loaded = load_config(paths, env={})
            self.assertTrue(loaded.security.scan_on_install)
            self.assertEqual(loaded.security.virustotal_api_key, "vt-secret-999")
            self.assertNotIn("vt-secret-999", json.dumps(loaded.to_safe_dict()))

            ctrl = LlamaPkgController(paths=paths, config=cfg, explicit_mods_dir=mods_dir)

            # Build malicious mod archive containing an .exe dropper alongside a .package
            bad_zip = root / "bad_mod.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("GoodLooking.package", b"DBPF" + b"\x00" * 92)
                zf.writestr("SetupHelper.exe", _make_pe_header())

            # 1. Install guard blocks by default and leaves staging & Mods/ untouched
            with self.assertRaises(SecurityThreatError):
                ctrl.add_mod(bad_zip, slug="bad-mod")
            self.assertIsNone(ctrl.db.get_mod("bad-mod"))
            self.assertFalse((mods_dir / "bad-mod").exists())

            # 2. Explicit allow_unsafe=True overrides when user confirms
            rep_override = ctrl.add_mod(bad_zip, slug="bad-mod", allow_unsafe=True)
            self.assertEqual(rep_override.mod.slug, "bad-mod")
            self.assertTrue(any("Security [CRITICAL]" in w for w in rep_override.warnings))

            # 3. Tray archive guard also blocks hidden .exe droppers
            bad_tray = root / "bad_lot.zip"
            with zipfile.ZipFile(bad_tray, "w") as zf:
                zf.writestr("0x00000001!0x00112233.trayitem", b"\x00" * 32)
                zf.writestr("click_me.bat", b"@echo off\n")
            with self.assertRaises(SecurityThreatError):
                add_tray_item(bad_tray, paths=paths, config=cfg, tray_dir=tray_dir)

            # 4. Drop a malicious unmanaged .exe + malicious managed .ts4script (via allow_unsafe) into Mods/
            (mods_dir / "SuspiciousInstaller.exe").write_bytes(_make_pe_header())
            mal_ts4 = root / "evil_script.ts4script"
            mal_ts4.write_bytes(
                _make_ts4script({"evil/__init__.py": b"import subprocess\nsubprocess.run(['id'])\n"})
            )
            ctrl.add_mod(mal_ts4, slug="evil-script", allow_unsafe=True)

            # Doctor surfaces SECURITY_THREAT findings
            doc = run_doctor(mods_dir=mods_dir, db=ctrl.db, paths=paths)
            self.assertTrue(any(f.code == "SECURITY_THREAT" for f in doc.findings))

            # CLI `llamapkg security --json` reports critical findings and exits 1
            env_patch = {
                "XDG_CONFIG_HOME": str(root / "xdg_cfg"),
                "XDG_DATA_HOME": str(root / "xdg_data"),
                "XDG_CACHE_HOME": str(root / "xdg_cache"),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf):
                rc = cli_main(["security", "--mods-dir", str(mods_dir), "--json"])
            self.assertEqual(rc, 1)
            cli_payload = json.loads(buf.getvalue())
            self.assertGreaterEqual(cli_payload["critical_count"], 2)

            # TUI `s` opens 3-Layer Security Scanner view on Tab 2
            tui = LlamaPkgTUI(ctrl)
            tui.tab = 2
            tui._handle_action(None, ord("s"))
            self.assertTrue(tui.showing_security_scan)
            self.assertIsNotNone(tui.cached_security_scan)
            self.assertGreaterEqual(tui.cached_security_scan.critical_count, 2)

            # Quarantine disables managed malicious mod and moves unmanaged .exe to Trash
            crit = [f for f in scan_mods_security(mods_dir, db=ctrl.db).findings if f.severity == "critical"]
            disabled_mods, trashed = ctrl.quarantine_security_findings(crit)
            self.assertIn("evil-script", disabled_mods)
            self.assertEqual(trashed, 1)
            self.assertFalse((mods_dir / "SuspiciousInstaller.exe").exists())
            self.assertFalse(ctrl.db.get_mod("evil-script").enabled)

            # Post-quarantine scan of Mods/ is now clean!
            after = scan_mods_security(mods_dir, db=ctrl.db)
            self.assertEqual(after.critical_count, 0)

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_security_scan_dialog_populates_and_quarantines(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import SecurityScanDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            (mods_dir / "StrayDropper.exe").write_bytes(_make_pe_header())

            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            dlg = SecurityScanDialog(ctrl, auto_scan=False)
            try:
                dlg.show()
                dlg.start_scan(target=None, sync=True)
                app.processEvents()
                self.assertEqual(dlg.table.rowCount(), 1)
                self.assertTrue(dlg.btn_quarantine.isEnabled())

                dlg.quarantine_critical(skip_confirm=True)
                app.processEvents()
                self.assertFalse((mods_dir / "StrayDropper.exe").exists())
                self.assertEqual(dlg.table.rowCount(), 0)
            finally:
                dlg.close()
                app.processEvents()

    def test_virustotal_api_check_and_security_exclusions_end_to_end(self) -> None:
        from llamapkg.cli import main as cli_main
        from llamapkg.config import SecurityConfig, load_config, save_config
        from llamapkg.doctor import run_doctor
        from llamapkg.net import safe_xml_fromstring, validate_http_url
        from llamapkg.security import scan_mods_security, test_virustotal_api

        # OSSF net/XML safety helpers
        self.assertEqual(validate_http_url("https://example.com/a"), "https://example.com/a")
        for bad_url in ("file:///etc/passwd", "ftp://example.com/x", "https://ex.com/\r\nX:1", "https://"):
            with self.assertRaises(ValueError):
                validate_http_url(bad_url)
        with self.assertRaises(ValueError):
            safe_xml_fromstring('<!DOCTYPE foo [<!ENTITY xxe "boom">]><r>&xxe;</r>')
        self.assertEqual(safe_xml_fromstring("<ok>1</ok>").tag, "ok")

        # VirusTotal API check diagnostics: missing key, 200 OK, 404 OK, 401 ERR
        missing_diag = test_virustotal_api(SecurityConfig(virustotal_api_key=None))
        self.assertFalse(missing_diag.ok)

        class _FakeResp:
            status = 200
            reason = "OK"
            headers = {"Content-Type": "application/json"}

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def getcode(self) -> int:
                return 200

            def read(self, _n: int = -1) -> bytes:
                return b'{"data": {"id": "e3b0"}}'

        vt_cfg = SecurityConfig(
            virustotal_api_key="vt-test-key-42",
            virustotal_base_url="https://www.virustotal.com/api/v3",
            virustotal_timeout_seconds=12.0,
        )
        with mock.patch("llamapkg.security.urllib.request.urlopen", return_value=_FakeResp()):
            ok_diag = test_virustotal_api(vt_cfg)
        self.assertTrue(ok_diag.ok)
        self.assertEqual(ok_diag.status_code, 200)

        err_404 = urllib.error.HTTPError(
            "https://www.virustotal.com/api/v3/files/e3b0", 404, "Not Found", {}, None
        )
        with mock.patch("llamapkg.security.urllib.request.urlopen", side_effect=err_404):
            ok_404 = test_virustotal_api(vt_cfg)
        self.assertTrue(ok_404.ok)
        self.assertEqual(ok_404.status_code, 404)

        err_401 = urllib.error.HTTPError(
            "https://www.virustotal.com/api/v3/files/e3b0", 401, "Unauthorized", {}, None
        )
        with mock.patch("llamapkg.security.urllib.request.urlopen", side_effect=err_401):
            bad_401 = test_virustotal_api(vt_cfg)
        self.assertFalse(bad_401.ok)
        self.assertEqual(bad_401.status_code, 401)

        # Better Exceptions exclusion end-to-end (install guard, scan_mods_security, Doctor, CLI)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            be_ts4 = root / "Tmex-BetterExceptions.ts4script"
            be_ts4.write_bytes(
                _make_ts4script(
                    {
                        "better_exceptions/__init__.py": (
                            b"import os, subprocess\n"
                            b"def open_report(path):\n"
                            b"    if hasattr(os, 'startfile'):\n"
                            b"        os.startfile(path)\n"
                            b"    else:\n"
                            b"        subprocess.Popen(['xdg-open', path])\n"
                        )
                    }
                )
            )

            cfg = AppConfig(mods_dir=mods_dir, security=vt_cfg)
            save_config(cfg, paths)
            ctrl = LlamaPkgController(paths=paths, config=cfg, explicit_mods_dir=mods_dir)

            # Before exclusion, Better Exceptions triggers Layer 2
            with self.assertRaises(SecurityThreatError):
                ctrl.add_mod(be_ts4, slug="better-exceptions")

            # Exclude better-exceptions via CLI and verify config persistence
            env_patch = {
                "LLAMAPKG_CONFIG_DIR": str(paths.config_dir),
                "LLAMAPKG_DATA_DIR": str(paths.data_dir),
                "LLAMAPKG_CACHE_DIR": str(paths.cache_dir),
                "LLAMAPKG_MODS_DIR": str(mods_dir),
            }
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf):
                rc = cli_main(["security", "--exclude", "better-exceptions", "--json"])
            self.assertEqual(rc, 0)
            self.assertIn("better-exceptions", json.loads(buf.getvalue())["excluded_slugs"])

            reloaded = load_config(paths, env={})
            self.assertEqual(reloaded.security.excluded_slugs, ["better-exceptions"])
            self.assertEqual(reloaded.security.virustotal_base_url, "https://www.virustotal.com/api/v3")
            self.assertEqual(reloaded.security.virustotal_timeout_seconds, 12.0)

            # Now installing, scanning, and running Doctor all treat Better Exceptions cleanly
            ctrl.config = reloaded
            rep_add = ctrl.add_mod(be_ts4, slug="better-exceptions")
            self.assertEqual(rep_add.mod.slug, "better-exceptions")

            sec_rep = scan_mods_security(mods_dir, db=ctrl.db, security_config=reloaded.security)
            self.assertTrue(sec_rep.is_clean)
            self.assertEqual(sec_rep.excluded_files, 1)
            self.assertIn("better-exceptions", sec_rep.excluded_mods)

            doc = run_doctor(mods_dir=mods_dir, db=ctrl.db, paths=paths)
            self.assertFalse(any(f.code == "SECURITY_THREAT" for f in doc.findings))
            self.assertTrue(any(f.code == "SECURITY_OK" and "excluded" in f.title for f in doc.findings))

            # CLI `api check virustotal --json` works too
            buf2 = io.StringIO()
            with (
                mock.patch.dict(os.environ, env_patch, clear=False),
                mock.patch("llamapkg.security.urllib.request.urlopen", return_value=_FakeResp()),
                contextlib.redirect_stdout(buf2),
            ):
                rc2 = cli_main(["api", "check", "virustotal", "--json"])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(buf2.getvalue())["ok"])

            # CLI `security --unexclude` removes the exclusion
            buf3 = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False), contextlib.redirect_stdout(buf3):
                rc3 = cli_main(["security", "--unexclude", "better-exceptions", "--json"])
            self.assertEqual(rc3, 0)
            self.assertEqual(json.loads(buf3.getvalue())["excluded_slugs"], [])

    @unittest.skipUnless(probe_gui_toolkits().qt_available, "PyQt6 not installed")
    def test_qt6_security_exclude_and_settings_polish(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6 import QtWidgets  # type: ignore[import-not-found]

        from llamapkg.ui.qt_app import EditModDialog, LlamaPkgQtWindow, SecurityScanDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "cfg",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            paths.ensure_dirs()
            mods_dir = root / "The Sims 4" / "Mods"
            mods_dir.mkdir(parents=True)
            (mods_dir / "Resource.cfg").write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")

            be_ts4 = root / "Tmex-BetterExceptions.ts4script"
            be_ts4.write_bytes(
                _make_ts4script({"be/__init__.py": b"import subprocess\nsubprocess.Popen(['echo'])\n"})
            )
            ctrl = LlamaPkgController(
                paths=paths, config=AppConfig(mods_dir=mods_dir), explicit_mods_dir=mods_dir
            )
            rep = ctrl.add_mod(be_ts4, slug="better-exceptions", allow_unsafe=True)

            win = LlamaPkgQtWindow(ctrl)
            try:
                win.show()
                app.processEvents()

                # Active Folders & Locations card holds grouped paths cleanly
                self.assertIn(str(mods_dir), win.loc_mods_label.text())
                self.assertEqual(win.loc_config_label.text(), str(paths.config_file))
                self.assertEqual(win.loc_db_label.text(), str(paths.db_file))
                self.assertNotIn(str(mods_dir), win.header_label.text())

                # VirusTotal Settings fields round-trip & update status bar
                win.set_vt_key_input.setText("vt-ui-key-99")
                win.set_vt_url_input.setText("https://www.virustotal.com/api/v3")
                win.set_vt_timeout_input.setText("15")
                win._on_save_settings()
                saved = ctrl.load_persisted_config()
                self.assertEqual(saved.security.virustotal_api_key, "vt-ui-key-99")
                self.assertEqual(saved.security.virustotal_timeout_seconds, 15.0)
                self.assertIn("Saved settings", win.statusBar().currentMessage())

                # EditModDialog Alternate Links box has matching inputStyle property
                edit_dlg = EditModDialog(ctrl, rep.mod.slug, win)
                try:
                    self.assertTrue(edit_dlg.alt_links_input.property("inputStyle"))
                finally:
                    edit_dlg.close()

                # SecurityScanDialog 1-click Trust / Exclude clears the finding & persists exclusion
                dlg = SecurityScanDialog(ctrl, win, auto_scan=False)
                try:
                    dlg.show()
                    dlg.start_scan(target=None, sync=True)
                    app.processEvents()
                    self.assertGreaterEqual(dlg.table.rowCount(), 1)
                    dlg.table.selectRow(0)
                    app.processEvents()
                    self.assertTrue(dlg.btn_exclude.isEnabled())
                    excluded = dlg.exclude_selected(sync=True)
                    app.processEvents()
                    self.assertEqual(excluded, "better-exceptions")
                    self.assertEqual(dlg.table.rowCount(), 0)
                    self.assertIn("better-exceptions", win.set_sec_excl_input.text())
                    self.assertIn("Excluded 'better-exceptions'", win.statusBar().currentMessage())
                finally:
                    dlg.close()
            finally:
                win.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
