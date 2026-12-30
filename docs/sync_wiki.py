#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
"""Render LlamaPkg `docs/content/*.md` guides into GitHub Wiki Markdown pages.

Usage:
  python3 docs/sync_wiki.py --out /tmp/llamapkg-wiki
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = Path(__file__).resolve().parent / "content"
SITE_URL = "https://toastloop.github.io/llamapkg"
REPO_URL = "https://github.com/toastloop/llamapkg"


@dataclass(frozen=True, slots=True)
class WikiPageSpec:
    source_file: str
    wiki_name: str
    nav_title: str
    summary: str


WIKI_PAGES: tuple[WikiPageSpec, ...] = (
    WikiPageSpec(
        source_file="installation.md",
        wiki_name="Installation-and-Packaging",
        nav_title="Installation & Packaging",
        summary="Distro packages, Steam Deck / Flatpak overrides, Windows/macOS builds, Nix & Homebrew.",
    ),
    WikiPageSpec(
        source_file="gui-tui-accessibility.md",
        wiki_name="GUI-TUI-and-Accessibility",
        nav_title="GUI, TUI & Accessibility",
        summary="Qt6, GTK4/libadwaita, curses TUI, Card Grid View, Lightbox, Vim shortcuts & Orca a11y.",
    ),
    WikiPageSpec(
        source_file="cli-reference.md",
        wiki_name="CLI-Reference",
        nav_title="CLI Reference",
        summary="Complete CLI commands for mods, categories, dependencies, alternate links, security, Tray & Trash.",
    ),
    WikiPageSpec(
        source_file="providers.md",
        wiki_name="CurseForge-Patreon-and-Web-Tracking",
        nav_title="CurseForge, Patreon, itch.io & Web Tracking",
        summary="CurseForge, Patreon, itch.io, GitHub/WordPress/Tumblr/SimFileShare/MTS/TSR/Dropbox & handoff.",
    ),
    WikiPageSpec(
        source_file="diagnostics-patch-day.md",
        wiki_name="Diagnostics-Conflicts-and-Patch-Day",
        nav_title="Diagnostics, Security & Patch Day",
        summary="3-Layer Security Scanner, Doctor, Health/CAS/Poly scanners, DBPF conflicts, Bundler & Patch Day.",
    ),
    WikiPageSpec(
        source_file="architecture.md",
        wiki_name="Architecture-and-XDG-Layout",
        nav_title="Architecture & Data Layout",
        summary="XDG, Windows & macOS paths, deploy modes (symlink/hardlink/copy), and module layout.",
    ),
    WikiPageSpec(
        source_file="roadmap.md",
        wiki_name="Roadmap-and-Planned-Features",
        nav_title="Roadmap & Planned Features",
        summary="Upcoming Sims 4 power-user features, store channels, and supported mod hosts.",
    ),
    WikiPageSpec(
        source_file="translations.md",
        wiki_name="Translations-and-Localization",
        nav_title="Translations & Localization",
        summary="Supported languages, live translation status, and step-by-step translator contribution guide.",
    ),
    WikiPageSpec(
        source_file="known-bugs.md",
        wiki_name="Known-Bugs",
        nav_title="Known Bugs & Planned Fixes",
        summary="Currently tracked bugs, workarounds, and recently resolved GitHub issues.",
    ),
)

_SYNC_BANNER = (
    "> _This page is automatically synchronized from "
    "[`docs/content/{source_file}`]({repo_url}/blob/main/docs/content/{source_file}) "
    "and also published on the [LlamaPkg Documentation Site]({site_url}/)._\n\n"
)


def _detect_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _rewrite_internal_links(markdown_text: str) -> str:
    """Rewrite relative `.md` links between docs pages to GitHub Wiki page names."""
    mapping = {spec.source_file: spec.wiki_name for spec in WIKI_PAGES}

    def _repl(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        base, sep, frag = target.partition("#")
        fname = Path(base).name
        if fname in mapping and not target.startswith(("http://", "https://", "/")):
            return f"[{label}]({mapping[fname]}{sep}{frag})"
        return match.group(0)

    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _repl, markdown_text)


def build_wiki(out_dir: Path) -> list[Path]:
    """Generate GitHub Wiki markdown files (`Home.md`, `_Sidebar.md`, and all guide pages)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    version = _detect_version()
    written: list[Path] = []

    for spec in WIKI_PAGES:
        src = CONTENT_DIR / spec.source_file
        if not src.is_file():
            raise FileNotFoundError(f"Missing docs source page: {src}")
        body = _rewrite_internal_links(src.read_text(encoding="utf-8").strip())
        banner = _SYNC_BANNER.format(
            source_file=spec.source_file,
            repo_url=REPO_URL,
            site_url=SITE_URL,
        )
        dest = out_dir / f"{spec.wiki_name}.md"
        dest.write_text(f"{banner}{body}\n", encoding="utf-8")
        written.append(dest)

    # Home.md
    home_lines = [
        "# LlamaPkg Wiki",
        "",
        f"Welcome to the **LlamaPkg** (`v{version}`) documentation wiki — an unofficial, cross-platform, Linux-first package manager for *The Sims 4* mods, Tray items, and saves.",
        "",
        f"- **Web Documentation:** [{SITE_URL}]({SITE_URL}/)",
        f"- **Latest Stable Release:** [GitHub Releases]({REPO_URL}/releases/latest)",
        f"- **Nightly Builds:** [Nightly Pre-release]({REPO_URL}/releases/tag/nightly)",
        f"- **Source Repository:** [toastloop/llamapkg]({REPO_URL})",
        "",
        "## Guides",
        "",
        "| Guide | Description |",
        "| :--- | :--- |",
    ]
    for spec in WIKI_PAGES:
        home_lines.append(f"| **[{spec.nav_title}]({spec.wiki_name})** | {spec.summary} |")
    home_lines.extend(
        [
            "",
            "> _Disclaimer: LlamaPkg is an unofficial, fan-made tool and is not affiliated with, endorsed by, or sponsored by Electronic Arts Inc. or Maxis._",
            "",
        ]
    )
    home_path = out_dir / "Home.md"
    home_path.write_text("\n".join(home_lines), encoding="utf-8")
    written.append(home_path)

    # _Sidebar.md
    sidebar_lines = [
        "### LlamaPkg Docs",
        "",
        "- [Home](Home)",
    ]
    for spec in WIKI_PAGES:
        sidebar_lines.append(f"- [{spec.nav_title}]({spec.wiki_name})")
    sidebar_lines.extend(
        [
            "",
            "---",
            f"- [Docs Website]({SITE_URL}/)",
            f"- [Releases]({REPO_URL}/releases/latest)",
            f"- [Issues]({REPO_URL}/issues)",
            "",
        ]
    )
    sidebar_path = out_dir / "_Sidebar.md"
    sidebar_path.write_text("\n".join(sidebar_lines), encoding="utf-8")
    written.append(sidebar_path)

    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build LlamaPkg GitHub Wiki pages from docs/content/.")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for generated Wiki Markdown files.")
    args = parser.parse_args(argv)
    pages = build_wiki(args.out)
    print(f"Generated {len(pages)} GitHub Wiki files -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
