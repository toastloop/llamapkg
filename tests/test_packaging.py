# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Tests validating pyproject.toml, AppStream metainfo, desktop entry, Flatpak manifest, and README."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ET

from llamapkg import __app_id__, __cli_name__, __version__

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPackagingAndMetadata(unittest.TestCase):
    def test_pyproject_toml_metadata_and_zero_core_dependencies(self) -> None:
        pyproject_path = REPO_ROOT / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

        project = data["project"]
        self.assertEqual(project["name"], __cli_name__)
        self.assertEqual(project["version"], __version__)
        self.assertEqual(project["dependencies"], [])
        self.assertIn("qt", project["optional-dependencies"])
        self.assertIn("gtk", project["optional-dependencies"])
        self.assertEqual(project["scripts"]["llamapkg"], "llamapkg.cli:main")
        self.assertEqual(project["gui-scripts"]["llamapkg-gui"], "llamapkg.ui:main_gui")

    def test_appstream_metainfo_xml_is_valid_and_consistent(self) -> None:
        metainfo_path = REPO_ROOT / "assets" / f"{__app_id__}.metainfo.xml"
        self.assertTrue(metainfo_path.is_file())

        root = ET.fromstring(metainfo_path.read_text(encoding="utf-8"))
        self.assertEqual(root.tag, "component")
        self.assertEqual(root.attrib.get("type"), "desktop-application")
        self.assertEqual(root.findtext("id"), __app_id__)
        self.assertEqual(root.findtext("project_license"), "MIT")
        self.assertEqual(root.findtext("launchable"), f"{__app_id__}.desktop")
        self.assertIsNotNone(root.find("content_rating"))
        self.assertIsNotNone(root.find("branding"))
        self.assertIsNotNone(root.find("screenshots/screenshot/image"))
        self.assertTrue(any(u.attrib.get("type") == "help" for u in root.findall("url")))

        releases = root.findall("releases/release")
        self.assertTrue(any(r.attrib.get("version") == __version__ for r in releases))

    def test_desktop_file_passes_desktop_file_validate_when_available(self) -> None:
        desktop_path = REPO_ROOT / "assets" / f"{__app_id__}.desktop"
        self.assertTrue(desktop_path.is_file())
        validator = shutil.which("desktop-file-validate")
        if validator:
            proc = subprocess.run(
                [validator, str(desktop_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"desktop-file-validate failed:\n{proc.stdout}\n{proc.stderr}",
            )

    def test_flatpak_manifest_and_readme_assets_are_consistent(self) -> None:
        manifest_path = REPO_ROOT / "packaging" / "flatpak" / f"{__app_id__}.yml"
        self.assertTrue(manifest_path.is_file())
        text = manifest_path.read_text(encoding="utf-8")
        self.assertIn(f"app-id: {__app_id__}", text)
        self.assertIn("runtime: org.gnome.Platform", text)
        self.assertIn("--talk-name=org.a11y.Bus", text)
        self.assertIn("compatdata/1222670", text)
        self.assertIn(f"assets/{__app_id__}.desktop", text)
        self.assertIn(f"assets/{__app_id__}.svg", text)
        self.assertIn(f"assets/{__app_id__}.metainfo.xml", text)

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("assets/llamapkg-readme-logo.svg", readme)
        self.assertIn("unofficial, fan-made", readme.lower())
        self.assertTrue((REPO_ROOT / "assets" / "llamapkg-readme-logo.svg").is_file())
        self.assertTrue((REPO_ROOT / "assets" / f"{__app_id__}.svg").is_file())

        # Both SVG assets must parse cleanly as valid XML.
        for svg_name in ("llamapkg-readme-logo.svg", f"{__app_id__}.svg"):
            ET.fromstring((REPO_ROOT / "assets" / svg_name).read_text(encoding="utf-8"))

    def test_multi_format_packaging_metadata_and_script(self) -> None:
        script = REPO_ROOT / "packaging" / "build-packages.sh"
        self.assertTrue(script.is_file())
        if os.name != "nt":
            self.assertTrue(bool(script.stat().st_mode & 0o111), "build-packages.sh must be executable")
            syntax = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(syntax.returncode, 0, msg=syntax.stderr)

            mac_script = REPO_ROOT / "packaging" / "macos" / "build-macos.sh"
            self.assertTrue(mac_script.is_file())
            mac_syntax = subprocess.run(
                ["bash", "-n", str(mac_script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mac_syntax.returncode, 0, msg=mac_syntax.stderr)

        # Verify Windows & macOS packaging scripts and frozen entry point exist.
        self.assertTrue((REPO_ROOT / "packaging" / "pyinstaller" / "llamapkg_entry.py").is_file())
        self.assertTrue((REPO_ROOT / "packaging" / "pyinstaller" / "render_icons.py").is_file())
        self.assertTrue((REPO_ROOT / "packaging" / "windows" / "build-windows.ps1").is_file())
        iss_text = (REPO_ROOT / "packaging" / "windows" / "llamapkg.iss").read_text(encoding="utf-8")
        self.assertIn("io.github.toastloop.LlamaPkg", iss_text)

        # Verify packaging metadata files exist and track the current version.
        pkgbuild = (REPO_ROOT / "packaging" / "arch" / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn(f"pkgver={__version__}", pkgbuild)
        self.assertIn(__app_id__, pkgbuild)

        spec = (REPO_ROOT / "packaging" / "rpm" / "llamapkg.spec").read_text(encoding="utf-8")
        self.assertIn(__version__, spec)
        self.assertIn("BuildArch:      noarch", spec)
        self.assertIn(__app_id__, spec)

        snap = (REPO_ROOT / "packaging" / "snap" / "snapcraft.yaml").read_text(encoding="utf-8")
        self.assertIn(f"version: '{__version__}'", snap)
        self.assertIn("base: core24", snap)
        self.assertIn("plugin: nil", snap)

        pkgbuild_bin = (REPO_ROOT / "packaging" / "arch" / "PKGBUILD-bin").read_text(encoding="utf-8")
        self.assertIn(f"pkgver={__version__}", pkgbuild_bin)
        self.assertIn("pkgname=llamapkg-bin", pkgbuild_bin)

        flake = (REPO_ROOT / "flake.nix").read_text(encoding="utf-8")
        self.assertIn(f'version = "{__version__}"', flake)
        self.assertIn("llamapkg-qt", flake)
        self.assertIn("llamapkg-cli", flake)

        brew = (REPO_ROOT / "packaging" / "homebrew" / "llamapkg.rb").read_text(encoding="utf-8")
        self.assertIn(f'version "{__version__}"', brew)
        self.assertIn("class Llamapkg < Formula", brew)

        dependabot = (REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        self.assertIn("github-actions", dependabot)

        # Verify developer pipeline and community files exist.
        for rel in (
            "Makefile",
            "REUSE.toml",
            "LICENSES/MIT.txt",
            "LICENSES/CC0-1.0.txt",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            ".github/pull_request_template.md",
            ".github/ISSUE_TEMPLATE/bug_report.yml",
            ".github/ISSUE_TEMPLATE/feature_request.yml",
            "packaging/bump-version.sh",
            "packaging/generate_store_manifests.py",
            "packaging/DISTRIBUTION.md",
            "docs/build_site.py",
            "docs/sync_wiki.py",
            ".github/workflows/pages.yml",
        ):
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing expected repo file: {rel}")

        # Verify static GitHub Pages docs site builds cleanly with all guides & search index.
        with tempfile.TemporaryDirectory(prefix="llamapkg-docs-ut-") as docs_tmp:
            site_out = Path(docs_tmp) / "site"
            docs_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "docs" / "build_site.py"), "--out", str(site_out)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(docs_proc.returncode, 0, msg=docs_proc.stdout + docs_proc.stderr)
            self.assertTrue((site_out / "index.html").is_file())
            self.assertTrue((site_out / ".nojekyll").is_file())
            self.assertTrue((site_out / "search-index.json").is_file())
            self.assertTrue((site_out / "cli-reference" / "index.html").is_file())

        if os.name != "nt":
            bump = REPO_ROOT / "packaging" / "bump-version.sh"
            self.assertTrue(bool(bump.stat().st_mode & 0o111), "bump-version.sh must be executable")
            bump_syntax = subprocess.run(["bash", "-n", str(bump)], capture_output=True, text=True, check=False)
            self.assertEqual(bump_syntax.returncode, 0, msg=bump_syntax.stderr)
            bump_dry = subprocess.run(
                [str(bump), "9.9.9", "--dry-run"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bump_dry.returncode, 0, msg=bump_dry.stdout + bump_dry.stderr)
            self.assertIn("DRY-RUN", bump_dry.stdout)
            self.assertIn("10 file(s)", bump_dry.stdout)

        if os.name != "nt":
            tools_check = subprocess.run(
                [str(script), "--check-tools"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(tools_check.returncode, 0, msg=tools_check.stderr)
            for fmt in ("tar.gz", "deb", "rpm", "pkg.tar.zst", "appimage", "flatpak", "snap"):
                self.assertIn(fmt, tools_check.stdout)

        # Verify GitHub Actions CI, shared builder, Stable Release, and Nightly workflows.
        wf_dir = REPO_ROOT / ".github" / "workflows"
        ci_yml = (wf_dir / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("fsfe/reuse-action", ci_yml)
        self.assertIn("unittest discover", ci_yml)
        self.assertIn("test-macos:", ci_yml)
        self.assertIn("test-windows:", ci_yml)

        builder_yml = (wf_dir / "build-release-packages.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_call:", builder_yml)
        self.assertIn("tar.gz,deb,rpm,pkg.tar.zst,appimage", builder_yml)
        self.assertIn("--formats flatpak", builder_yml)
        self.assertIn("snapcore/action-build", builder_yml)
        self.assertIn("librsvg2-bin", builder_yml)
        self.assertIn("build-windows:", builder_yml)
        self.assertIn("build-macos:", builder_yml)
        self.assertIn("--target-arch universal2", builder_yml)

        release_yml = (wf_dir / "release.yml").read_text(encoding="utf-8")
        self.assertIn("tags:", release_yml)
        self.assertIn("build-release-packages.yml", release_yml)
        self.assertIn("SHA256SUMS.txt", release_yml)
        self.assertIn("actions/attest-build-provenance", release_yml)
        self.assertIn("generate_store_manifests.py", release_yml)
        self.assertIn("publish-homebrew-tap:", release_yml)
        self.assertIn("softprops/action-gh-release", release_yml)
        self.assertIn("make_latest:", release_yml)

        pages_yml = (wf_dir / "pages.yml").read_text(encoding="utf-8")
        self.assertIn("sync-wiki:", pages_yml)
        self.assertIn("docs/sync_wiki.py", pages_yml)

        nightly_yml = (wf_dir / "nightly.yml").read_text(encoding="utf-8")
        self.assertIn("schedule:", nightly_yml)
        self.assertIn("build-release-packages.yml", nightly_yml)
        self.assertIn("prerelease: true", nightly_yml)
        self.assertIn("make_latest: false", nightly_yml)
        self.assertIn("tag_name: nightly", nightly_yml)

    def test_wiki_sync_and_store_manifest_generators(self) -> None:
        with tempfile.TemporaryDirectory(prefix="llamapkg-dist-ut-") as tmp:
            root = Path(tmp)

            # 1. Docs -> GitHub Wiki sync generator
            wiki_dir = root / "wiki"
            w_proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "docs" / "sync_wiki.py"), "--out", str(wiki_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(w_proc.returncode, 0, msg=w_proc.stdout + w_proc.stderr)
            self.assertTrue((wiki_dir / "Home.md").is_file())
            self.assertTrue((wiki_dir / "_Sidebar.md").is_file())
            self.assertTrue((wiki_dir / "CurseForge-Patreon-and-Web-Tracking.md").is_file())
            self.assertIn("itch.io", (wiki_dir / "CurseForge-Patreon-and-Web-Tracking.md").read_text(encoding="utf-8"))

            # 2. Release Store-Manifest generator (Homebrew, AUR bin+source, Flathub)
            tar_sha = "a" * 64
            src_sha = "b" * 64
            sums_file = root / "SHA256SUMS.txt"
            sums_file.write_text(
                f"{tar_sha}  llamapkg-0.2.0-linux-any.tar.gz\n",
                encoding="utf-8",
            )
            manifests_dir = root / "store-manifests"
            m_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "packaging" / "generate_store_manifests.py"),
                    "--version",
                    "0.2.0",
                    "--sha256sums",
                    str(sums_file),
                    "--source-sha256",
                    src_sha,
                    "--out-dir",
                    str(manifests_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(m_proc.returncode, 0, msg=m_proc.stdout + m_proc.stderr)

            brew_rb = (manifests_dir / "homebrew" / "Formula" / "llamapkg.rb").read_text(encoding="utf-8")
            self.assertIn('version "0.2.0"', brew_rb)
            self.assertIn(f'sha256 "{tar_sha}"', brew_rb)
            self.assertIn("v0.2.0/llamapkg-0.2.0-linux-any.tar.gz", brew_rb)

            aur_bin_pb = (manifests_dir / "aur" / "llamapkg-bin" / "PKGBUILD").read_text(encoding="utf-8")
            aur_bin_si = (manifests_dir / "aur" / "llamapkg-bin" / ".SRCINFO").read_text(encoding="utf-8")
            self.assertIn("pkgver=0.2.0", aur_bin_pb)
            self.assertIn(f"sha256sums=('{tar_sha}')", aur_bin_pb)
            self.assertNotIn("SKIP", aur_bin_pb)
            self.assertIn(f"\tsha256sums = {tar_sha}", aur_bin_si)

            aur_src_pb = (manifests_dir / "aur" / "llamapkg" / "PKGBUILD").read_text(encoding="utf-8")
            aur_src_si = (manifests_dir / "aur" / "llamapkg" / ".SRCINFO").read_text(encoding="utf-8")
            self.assertIn(f"sha256sums=('{src_sha}')", aur_src_pb)
            self.assertIn(f"\tsha256sums = {src_sha}", aur_src_si)

            fh_yml = (manifests_dir / "flathub" / f"{__app_id__}.yml").read_text(encoding="utf-8")
            self.assertIn("type: archive", fh_yml)
            self.assertIn("archive/refs/tags/v0.2.0.tar.gz", fh_yml)
            self.assertIn(f"sha256: {src_sha}", fh_yml)
            self.assertNotIn("type: dir", fh_yml)

        reuse_data = tomllib.loads((REPO_ROOT / "REUSE.toml").read_text(encoding="utf-8"))
        self.assertEqual(reuse_data["version"], 1)
        self.assertTrue(reuse_data.get("annotations"))
        # REUSE-IgnoreStart
        for py_file in (REPO_ROOT / "src" / "llamapkg").rglob("*.py"):
            head = py_file.read_text(encoding="utf-8")[:300]
            self.assertIn("SPDX-FileCopyrightText:", head, msg=f"Missing SPDX copyright header in {py_file}")
            self.assertIn("SPDX-License-Identifier:", head, msg=f"Missing SPDX license header in {py_file}")
        # REUSE-IgnoreEnd

    def test_build_packages_script_produces_tarball_deb_and_arch_when_tools_exist(self) -> None:
        if not sys.platform.startswith("linux"):
            self.skipTest("Linux multi-format packager runs on Linux hosts")

        script = REPO_ROOT / "packaging" / "build-packages.sh"
        requested: list[str] = ["tar.gz"]
        if shutil.which("dpkg-deb"):
            requested.append("deb")
        if shutil.which("makepkg") or (shutil.which("bsdtar") and shutil.which("zstd")):
            requested.append("pkg.tar.zst")

        with tempfile.TemporaryDirectory(prefix="llamapkg-pkg-ut-") as tmpdir:
            out_dir = Path(tmpdir) / "out"
            proc = subprocess.run(
                [
                    str(script),
                    "--formats",
                    ",".join(requested),
                    "--out-dir",
                    str(out_dir),
                    "--strict",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                msg=f"build-packages.sh failed:\n{proc.stdout}\n{proc.stderr}",
            )

            sums = out_dir / "SHA256SUMS.txt"
            self.assertTrue(sums.is_file())
            tarball = out_dir / f"{__cli_name__}-{__version__}-linux-any.tar.gz"
            self.assertTrue(tarball.is_file())

            if "deb" in requested:
                deb = out_dir / f"{__cli_name__}_{__version__}-1_all.deb"
                self.assertTrue(deb.is_file())
            if "pkg.tar.zst" in requested:
                arch_pkg = out_dir / f"{__cli_name__}-{__version__}-1-any.pkg.tar.zst"
                self.assertTrue(arch_pkg.is_file())

            if shutil.which("sha256sum"):
                chk = subprocess.run(
                    ["sha256sum", "-c", "SHA256SUMS.txt"],
                    cwd=str(out_dir),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(chk.returncode, 0, msg=chk.stdout + chk.stderr)


if __name__ == "__main__":
    unittest.main()
