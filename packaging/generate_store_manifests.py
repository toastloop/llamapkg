#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
"""Generate SHA-256-verified store manifests (Homebrew, AUR PKGBUILD/.SRCINFO, Flathub) for a release.

Zero third-party dependencies. Used automatically by `.github/workflows/release.yml`
and runnable locally against any `SHA256SUMS.txt` + source archive checksum.

Usage:
  python3 packaging/generate_store_manifests.py \
    --version 0.2.0 \
    --sha256sums release-assets/SHA256SUMS.txt \
    --source-sha256 <sha256_of_v0.2.0.tar.gz> \
    --out-dir store-manifests
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import tomllib

REPO_ROOT = Path(__file__).resolve().parent.parent
REPO_SLUG = "toastloop/llamapkg"
REPO_URL = f"https://github.com/{REPO_SLUG}"
APP_ID = "io.github.toastloop.LlamaPkg"


def _detect_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def parse_sha256sums(path: Path) -> dict[str, str]:
    """Parse standard GNU `sha256sum` output (`<hex>  <filename>`) into `{filename: hex}`."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip().lower(), parts[1].strip().lstrip("*")
        if re.fullmatch(r"[0-9a-f]{64}", digest):
            out[Path(fname).name] = digest
    return out


def render_homebrew_formula(version: str, tarball_sha256: str) -> str:
    """Render `Formula/llamapkg.rb` with exact release URL, version, and sha256."""
    template = (REPO_ROOT / "packaging" / "homebrew" / "llamapkg.rb").read_text(encoding="utf-8")
    rendered = re.sub(
        r"/releases/download/v[^/]+/llamapkg-[^-]+-linux-any\.tar\.gz",
        f"/releases/download/v{version}/llamapkg-{version}-linux-any.tar.gz",
        template,
        count=1,
    )
    rendered = re.sub(r'(?m)^(\s*version\s+)"[^"]+"', rf'\1"{version}"', rendered, count=1)
    # Replace commented sha256 placeholder or existing sha256 line
    if re.search(r'(?m)^\s*sha256\s+"[^"]+"', rendered):
        rendered = re.sub(
            r'(?m)^(\s*)sha256\s+"[^"]+"',
            rf'\1sha256 "{tarball_sha256}"',
            rendered,
            count=1,
        )
    else:
        rendered = re.sub(
            r'(?m)^\s*# Update sha256.*\n\s*#\s*sha256\s+"[^"]+"',
            f'  sha256 "{tarball_sha256}"',
            rendered,
            count=1,
        )
    return rendered


def render_aur_pkgbuild_bin(version: str, tarball_sha256: str) -> tuple[str, str]:
    """Render AUR `llamapkg-bin` (`PKGBUILD` and `.SRCINFO`) with verified release checksum."""
    template = (REPO_ROOT / "packaging" / "arch" / "PKGBUILD-bin").read_text(encoding="utf-8")
    pkgbuild = re.sub(r"(?m)^pkgver=.*$", f"pkgver={version}", template, count=1)
    pkgbuild = re.sub(r"(?m)^pkgrel=.*$", "pkgrel=1", pkgbuild, count=1)
    pkgbuild = re.sub(
        r"(?m)^# Replace 'SKIP'.*\nsha256sums=\('[^']*'\)",
        f"sha256sums=('{tarball_sha256}')",
        pkgbuild,
        count=1,
    )
    if f"sha256sums=('{tarball_sha256}')" not in pkgbuild:
        pkgbuild = re.sub(
            r"(?m)^sha256sums=\('[^']*'\)",
            f"sha256sums=('{tarball_sha256}')",
            pkgbuild,
            count=1,
        )

    tar_url = f"{REPO_URL}/releases/download/v{version}/llamapkg-{version}-linux-any.tar.gz"
    srcinfo = "\n".join(
        [
            "pkgbase = llamapkg-bin",
            "\tpkgdesc = Package manager for The Sims 4 mods, Tray items, and saves",
            f"\tpkgver = {version}",
            "\tpkgrel = 1",
            f"\turl = {REPO_URL}",
            "\tarch = any",
            "\tlicense = MIT",
            "\tdepends = python",
            "\tdepends = hicolor-icon-theme",
            "\toptdepends = python-pyqt6: native Qt6 desktop GUI (KDE/LXQt)",
            "\toptdepends = qt6-svg: SVG icon rendering for Qt6 GUI",
            "\toptdepends = pyside6: alternative Qt6 desktop GUI",
            "\toptdepends = python-gobject: native GTK4/libadwaita desktop GUI (GNOME)",
            "\toptdepends = gtk4: GTK4 GUI toolkit",
            "\toptdepends = libadwaita: libadwaita theme integration for GTK4 GUI",
            "\toptdepends = 7zip: extract .7z and .rar mod archives",
            "\toptdepends = ffmpeg: WebP/AVIF cover photo conversion for GTK4",
            "\toptdepends = libnotify: desktop notifications for mod updates and EA patches",
            "\toptdepends = clamav: optional Layer 3 antivirus scanning",
            "\tprovides = llamapkg",
            "\tconflicts = llamapkg",
            f"\tsource = {tar_url}",
            f"\tsha256sums = {tarball_sha256}",
            "",
            "pkgname = llamapkg-bin",
            "",
        ]
    )
    return pkgbuild, srcinfo


def render_aur_pkgbuild_source(version: str, source_sha256: str) -> tuple[str, str]:
    """Render AUR `llamapkg` (source build `PKGBUILD` and `.SRCINFO`) pointing at GitHub tag tarball."""
    template = (REPO_ROOT / "packaging" / "arch" / "PKGBUILD").read_text(encoding="utf-8")
    src_url = f"{REPO_URL}/archive/refs/tags/v${{pkgver}}.tar.gz"
    pkgbuild = re.sub(r"(?m)^pkgver=.*$", f"pkgver={version}", template, count=1)
    pkgbuild = re.sub(r"(?m)^pkgrel=.*$", "pkgrel=1", pkgbuild, count=1)
    pkgbuild = re.sub(
        r'(?m)^source=\(".*?"\)$',
        f'source=("${{pkgname}}-${{pkgver}}.tar.gz::{src_url}")',
        pkgbuild,
        count=1,
    )
    pkgbuild = re.sub(
        r"(?m)^sha256sums=\('[^']*'\)$",
        f"sha256sums=('{source_sha256}')",
        pkgbuild,
        count=1,
    )

    resolved_src = f"llamapkg-{version}.tar.gz::{REPO_URL}/archive/refs/tags/v{version}.tar.gz"
    srcinfo = "\n".join(
        [
            "pkgbase = llamapkg",
            "\tpkgdesc = Package manager for The Sims 4 mods, Tray items, and saves",
            f"\tpkgver = {version}",
            "\tpkgrel = 1",
            f"\turl = {REPO_URL}",
            "\tarch = any",
            "\tlicense = MIT",
            "\tmakedepends = python-build",
            "\tmakedepends = python-installer",
            "\tmakedepends = python-setuptools",
            "\tmakedepends = python-wheel",
            "\tdepends = python",
            "\tdepends = hicolor-icon-theme",
            "\toptdepends = python-pyqt6: native Qt6 desktop GUI (KDE/LXQt)",
            "\toptdepends = qt6-svg: SVG icon rendering for Qt6 GUI",
            "\toptdepends = pyside6: alternative Qt6 desktop GUI",
            "\toptdepends = python-gobject: native GTK4/libadwaita desktop GUI (GNOME)",
            "\toptdepends = gtk4: GTK4 GUI toolkit",
            "\toptdepends = libadwaita: libadwaita theme integration for GTK4 GUI",
            "\toptdepends = 7zip: extract .7z and .rar mod archives",
            "\toptdepends = ffmpeg: WebP/AVIF cover photo conversion for GTK4",
            "\toptdepends = libnotify: desktop notifications for mod updates and EA patches",
            "\toptdepends = clamav: optional Layer 3 antivirus scanning",
            f"\tsource = {resolved_src}",
            f"\tsha256sums = {source_sha256}",
            "",
            "pkgname = llamapkg",
            "",
        ]
    )
    return pkgbuild, srcinfo


def render_flathub_manifest(version: str, source_sha256: str) -> str:
    """Render standalone Flathub manifest referencing the GitHub release source archive + sha256."""
    template = (REPO_ROOT / "packaging" / "flatpak" / f"{APP_ID}.yml").read_text(encoding="utf-8")
    source_block = (
        "    sources:\n"
        "      - type: archive\n"
        f"        url: {REPO_URL}/archive/refs/tags/v{version}.tar.gz\n"
        f"        sha256: {source_sha256}\n"
    )
    rendered = re.sub(
        r"(?ms)    sources:\n      - type: dir\n        path: \.\./\.\.\s*$",
        source_block,
        template,
        count=1,
    )
    return rendered


def generate_all(
    *,
    version: str,
    tarball_sha256: str,
    source_sha256: str | None,
    out_dir: Path,
) -> list[Path]:
    """Generate all store manifests into `out_dir` and return written paths."""
    written: list[Path] = []

    # 1. Homebrew Tap formula
    brew_dir = out_dir / "homebrew" / "Formula"
    brew_dir.mkdir(parents=True, exist_ok=True)
    brew_path = brew_dir / "llamapkg.rb"
    brew_path.write_text(render_homebrew_formula(version, tarball_sha256), encoding="utf-8")
    written.append(brew_path)

    # 2. AUR llamapkg-bin
    aur_bin_dir = out_dir / "aur" / "llamapkg-bin"
    aur_bin_dir.mkdir(parents=True, exist_ok=True)
    pb_bin, si_bin = render_aur_pkgbuild_bin(version, tarball_sha256)
    (aur_bin_dir / "PKGBUILD").write_text(pb_bin, encoding="utf-8")
    (aur_bin_dir / ".SRCINFO").write_text(si_bin, encoding="utf-8")
    written.extend([aur_bin_dir / "PKGBUILD", aur_bin_dir / ".SRCINFO"])

    # 3. AUR llamapkg (source) + Flathub manifest (when source archive sha256 is provided)
    if source_sha256:
        aur_src_dir = out_dir / "aur" / "llamapkg"
        aur_src_dir.mkdir(parents=True, exist_ok=True)
        pb_src, si_src = render_aur_pkgbuild_source(version, source_sha256)
        (aur_src_dir / "PKGBUILD").write_text(pb_src, encoding="utf-8")
        (aur_src_dir / ".SRCINFO").write_text(si_src, encoding="utf-8")
        written.extend([aur_src_dir / "PKGBUILD", aur_src_dir / ".SRCINFO"])

        flathub_dir = out_dir / "flathub"
        flathub_dir.mkdir(parents=True, exist_ok=True)
        fh_path = flathub_dir / f"{APP_ID}.yml"
        fh_path.write_text(render_flathub_manifest(version, source_sha256), encoding="utf-8")
        written.append(fh_path)

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate SHA-256-verified Homebrew, AUR, and Flathub manifests for a release."
    )
    parser.add_argument("--version", default="", help="Release version (defaults to pyproject.toml).")
    parser.add_argument(
        "--sha256sums",
        type=Path,
        default=None,
        help="Path to SHA256SUMS.txt containing llamapkg-<ver>-linux-any.tar.gz.",
    )
    parser.add_argument(
        "--tarball-sha256",
        default="",
        help="Explicit SHA-256 of llamapkg-<ver>-linux-any.tar.gz (overrides --sha256sums).",
    )
    parser.add_argument(
        "--source-sha256",
        default="",
        help="Optional SHA-256 of GitHub source archive v<ver>.tar.gz (enables AUR source + Flathub).",
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to write manifests.")
    args = parser.parse_args(argv)

    version = (args.version or _detect_version()).lstrip("v").strip()
    tar_sha = args.tarball_sha256.strip().lower()
    if not tar_sha and args.sha256sums:
        sums = parse_sha256sums(args.sha256sums)
        tar_name = f"llamapkg-{version}-linux-any.tar.gz"
        tar_sha = sums.get(tar_name, "")
        if not tar_sha:
            raise SystemExit(f"Error: {tar_name} not found in {args.sha256sums}")
    if not re.fullmatch(r"[0-9a-f]{64}", tar_sha):
        raise SystemExit(f"Error: invalid or missing --tarball-sha256: {tar_sha!r}")

    src_sha = args.source_sha256.strip().lower() or None
    if src_sha and not re.fullmatch(r"[0-9a-f]{64}", src_sha):
        raise SystemExit(f"Error: invalid --source-sha256: {src_sha!r}")

    written = generate_all(
        version=version,
        tarball_sha256=tar_sha,
        source_sha256=src_sha,
        out_dir=args.out_dir,
    )
    print(f"Generated {len(written)} store manifest file(s) for v{version} -> {args.out_dir}")
    for p in written:
        print(f"  - {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
