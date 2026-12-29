# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests for XDG paths, TOML config management, and Sims 4 Linux/Proton prefix detection."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from llamapkg.config import AppPaths, load_config, mask_secret, set_config_value
from llamapkg.detect import detect_prefixes, parse_library_folders_vdf, resolve_tray_dir


class TestConfigAndPaths(unittest.TestCase):
    def test_xdg_resolution_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths.resolve(
                env={
                    "HOME": str(root),
                    "XDG_CONFIG_HOME": str(root / "cfg"),
                    "XDG_DATA_HOME": str(root / "data"),
                    "XDG_CACHE_HOME": str(root / "cache"),
                },
                platform="linux",
            )
            self.assertEqual(paths.config_dir, root / "cfg" / "llamapkg")
            self.assertEqual(paths.data_dir, root / "data" / "llamapkg")
            self.assertEqual(paths.cache_dir, root / "cache" / "llamapkg")

            direct = AppPaths.resolve(
                env={
                    "HOME": str(root),
                    "LLAMAPKG_CONFIG_DIR": str(root / "custom_cfg"),
                    "LLAMAPKG_DATA_DIR": str(root / "custom_data"),
                },
                platform="linux",
            )
            self.assertEqual(direct.config_dir, root / "custom_cfg")
            self.assertEqual(direct.data_dir, root / "custom_data")

    def test_config_roundtrip_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                data_dir=root / "data",
                cache_dir=root / "cache",
            )
            set_config_value("mods_dir", str(root / "SimsMods"), paths)
            set_config_value("tray_dir", str(root / "SimsTray"), paths)
            set_config_value("deploy_mode", "copy", paths)
            set_config_value("curseforge.api_key", "$2a$10$secretkeyvalue1234", paths)

            loaded = load_config(paths, env={})
            self.assertEqual(loaded.mods_dir, root / "SimsMods")
            self.assertEqual(loaded.tray_dir, root / "SimsTray")
            self.assertEqual(resolve_tray_dir(loaded), root / "SimsTray")
            self.assertEqual(loaded.deploy_mode, "copy")
            self.assertEqual(loaded.curseforge.api_key, "$2a$10$secretkeyvalue1234")
            self.assertIn("len=", mask_secret(loaded.curseforge.api_key) or "")

            overridden = load_config(
                paths,
                env={
                    "CURSEFORGE_API_KEY": "env-override-key-9999",
                    "LLAMAPKG_DEPLOY_MODE": "hardlink",
                    "LLAMAPKG_TRAY_DIR": str(root / "EnvTray"),
                },
            )
            self.assertEqual(overridden.curseforge.api_key, "env-override-key-9999")
            self.assertEqual(overridden.deploy_mode, "hardlink")
            self.assertEqual(overridden.tray_dir, root / "EnvTray")
            self.assertEqual(resolve_tray_dir(overridden), root / "EnvTray")


class TestPrefixDetection(unittest.TestCase):
    def test_parse_library_folders_vdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vdf = Path(tmp) / "libraryfolders.vdf"
            vdf.write_text(
                '"libraryfolders"\n'
                "{\n"
                '    "0"\n'
                "    {\n"
                '        "path" "/home/gamer/.local/share/Steam"\n'
                "    }\n"
                '    "1"\n'
                "    {\n"
                '        "path" "/mnt/nvme/SteamLibrary"\n'
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            libs = parse_library_folders_vdf(vdf)
            self.assertEqual(
                libs,
                [
                    Path("/home/gamer/.local/share/Steam"),
                    Path("/mnt/nvme/SteamLibrary"),
                ],
            )

    def test_detect_steam_flatpak_vdf_and_bottles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            ext_lib = Path(tmp) / "ext_drive" / "SteamLibrary"

            # Native Steam pointing to an external Steam library via libraryfolders.vdf.
            steam_root = home / ".local" / "share" / "Steam"
            (steam_root / "steamapps").mkdir(parents=True)
            (steam_root / "steamapps" / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0" {{ "path" "{ext_lib}" }}\n}}\n',
                encoding="utf-8",
            )
            ext_sims = (
                ext_lib
                / "steamapps"
                / "compatdata"
                / "1222670"
                / "pfx"
                / "drive_c"
                / "users"
                / "steamuser"
                / "Documents"
                / "Electronic Arts"
                / "The Sims 4"
            )
            (ext_sims / "Mods").mkdir(parents=True)
            (ext_sims / "Mods" / "Resource.cfg").write_text("Priority 500\n", encoding="utf-8")
            (ext_sims / "Options.ini").write_text("modsdisabled = 0\n", encoding="utf-8")

            # Flatpak Steam install.
            fp_sims = (
                home
                / ".var"
                / "app"
                / "com.valvesoftware.Steam"
                / ".local"
                / "share"
                / "Steam"
                / "steamapps"
                / "compatdata"
                / "1222670"
                / "pfx"
                / "drive_c"
                / "users"
                / "steamuser"
                / "Documents"
                / "Electronic Arts"
                / "The Sims 4"
            )
            (fp_sims / "Mods").mkdir(parents=True)

            # Bottles prefix.
            bottle_sims = (
                home
                / ".local"
                / "share"
                / "bottles"
                / "bottles"
                / "EAApp"
                / "drive_c"
                / "users"
                / "matt"
                / "Documents"
                / "Electronic Arts"
                / "The Sims 4"
            )
            (bottle_sims / "Mods").mkdir(parents=True)

            found = detect_prefixes(home=home, platform="linux")
            kinds = {p.source_kind for p in found}
            self.assertEqual(len(found), 3)
            self.assertIn("steam-native-library", kinds)
            self.assertIn("steam-flatpak", kinds)
            self.assertIn("bottles", kinds)

            native_rec = next(p for p in found if p.source_kind == "steam-native-library")
            self.assertTrue(native_rec.has_mods_dir)
            self.assertTrue(native_rec.has_resource_cfg)
            self.assertTrue(native_rec.has_options_ini)

            fp_rec = next(p for p in found if p.source_kind == "steam-flatpak")
            self.assertTrue(fp_rec.is_flatpak)
            self.assertIsNotNone(fp_rec.symlink_warning)


if __name__ == "__main__":
    unittest.main()
