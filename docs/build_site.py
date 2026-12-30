#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
"""Zero-dependency Moodlet Studio static documentation site builder for LlamaPkg GitHub Pages."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import shutil
import tomllib

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = Path(__file__).resolve().parent / "content"
SITE_URL = "https://toastloop.github.io/llamapkg"
REPO_URL = "https://github.com/toastloop/llamapkg"


@dataclass(frozen=True, slots=True)
class PageSpec:
    slug: str
    title: str
    nav_label: str
    summary: str
    source_file: str
    accent: str


PAGES: tuple[PageSpec, ...] = (
    PageSpec(
        slug="installation",
        title="Installation & Packaging",
        nav_label="Installation",
        summary="Prebuilt Linux, Windows & macOS releases, NixOS flake, Homebrew, Steam Deck Flatpak, and building locally.",
        source_file="installation.md",
        accent="emerald",
    ),
    PageSpec(
        slug="gui-tui-accessibility",
        title="GUI, TUI & Accessibility",
        nav_label="GUI, TUI & A11y",
        summary="Qt6, GTK4/libadwaita, and curses TUI, Card Grid View, Lightbox, Vim shortcuts, and Orca screen-reader support.",
        source_file="gui-tui-accessibility.md",
        accent="sky",
    ),
    PageSpec(
        slug="cli-reference",
        title="CLI Reference",
        nav_label="CLI Reference",
        summary="Complete commands for adopting, toggling, categories, Tray CC exporting, Recoverable Trash, profiles & lockfiles.",
        source_file="cli-reference.md",
        accent="amber",
    ),
    PageSpec(
        slug="providers",
        title="CurseForge, Patreon, itch.io & Web Tracking",
        nav_label="Providers & Updates",
        summary="CurseForge API v1, Patreon, itch.io, GitHub/WordPress/Tumblr/SimFileShare/MTS/TSR/Dropbox, alternate links & handoff.",
        source_file="providers.md",
        accent="emerald",
    ),
    PageSpec(
        slug="diagnostics-patch-day",
        title="Diagnostics, Security & Patch Day",
        nav_label="Diagnostics & Security",
        summary="3-Layer Security Scanner, Doctor auto-fix, Broken/CAS/Poly scanners, DBPF conflicts, CC Bundler, Patch Day & 50/50 bisect.",
        source_file="diagnostics-patch-day.md",
        accent="sky",
    ),
    PageSpec(
        slug="architecture",
        title="Architecture & Data Layout",
        nav_label="Architecture",
        summary="XDG, macOS Library & Windows AppData paths, symlink/hardlink/copy deploy modes, and core vs. frontend layout.",
        source_file="architecture.md",
        accent="amber",
    ),
    PageSpec(
        slug="roadmap",
        title="Roadmap & Planned Features",
        nav_label="Roadmap",
        summary="Upcoming Sims 4 power-user tools, ecosystem ideas, store channels, and supported mod hosts.",
        source_file="roadmap.md",
        accent="emerald",
    ),
    PageSpec(
        slug="translations",
        title="Translations & Localization",
        nav_label="Translations",
        summary="Language translation status table and step-by-step guide to translating LlamaPkg with gettext.",
        source_file="translations.md",
        accent="sky",
    ),
    PageSpec(
        slug="known-bugs",
        title="Known Bugs & Planned Fixes",
        nav_label="Known Bugs",
        summary="Currently tracked bugs, temporary workarounds, and links to open GitHub issues scheduled to be fixed.",
        source_file="known-bugs.md",
        accent="amber",
    ),
)


def _detect_version() -> str:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _slugify_heading(text: str) -> str:
    clean = re.sub(r"`([^`]+)`", r"\1", text)
    clean = re.sub(r"[^a-zA-Z0-9\s-]", "", clean).strip().lower()
    return re.sub(r"[\s-]+", "-", clean) or "section"


def _render_inline(raw: str) -> str:
    """Render Markdown inline syntax (code, links, bold, italic) safely with HTML escaping."""
    placeholders: list[str] = []

    def _stash(fragment: str) -> str:
        idx = len(placeholders)
        placeholders.append(fragment)
        return f"\x00PH{idx}\x00"

    # Extract inline code spans first so inner characters are escaped literally.
    def _code_repl(m: re.Match[str]) -> str:
        return _stash(f"<code>{html.escape(m.group(1))}</code>")

    text = re.sub(r"`([^`]+)`", _code_repl, raw)

    # Extract Markdown links [label](url).
    def _link_repl(m: re.Match[str]) -> str:
        label_html = _render_inline_text_only(m.group(1))
        href = html.escape(m.group(2), quote=True)
        ext = ' target="_blank" rel="noopener noreferrer"' if href.startswith(("http://", "https://")) else ""
        return _stash(f'<a href="{href}"{ext}>{label_html}</a>')

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link_repl, text)
    text = _render_inline_text_only(text)

    for idx, frag in enumerate(placeholders):
        text = text.replace(f"\x00PH{idx}\x00", frag)
    return text


def _render_inline_text_only(raw: str) -> str:
    escaped = html.escape(raw)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    return escaped


def render_markdown(md_text: str) -> tuple[str, list[tuple[int, str, str]], str]:
    """Convert Markdown subset (headings, fenced code, tables, lists, blockquotes) into HTML.

    Returns (html_body, toc_entries[(level, id, label)], plain_search_text).
    """
    lines = md_text.splitlines()
    out: list[str] = []
    toc: list[tuple[int, str, str]] = []
    plain_chunks: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            lang = stripped[3:].strip() or "text"
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            code_body = html.escape("\n".join(code_lines))
            plain_chunks.append(" ".join(code_lines))
            out.append(
                f'<div class="code-block">'
                f'<div class="code-bar"><span>{html.escape(lang)}</span>'
                f'<button type="button" class="copy-btn" aria-label="Copy code">Copy</button></div>'
                f'<pre><code class="language-{html.escape(lang)}">{code_body}</code></pre>'
                f"</div>"
            )
            continue

        # Headings (#, ##, ###)
        hm = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if hm:
            lvl = len(hm.group(1))
            raw_title = hm.group(2).strip()
            hid = _slugify_heading(raw_title)
            if lvl in (2, 3):
                toc.append((lvl, hid, re.sub(r"`([^`]+)`", r"\1", raw_title)))
            plain_chunks.append(raw_title)
            out.append(f'<h{lvl} id="{hid}">{_render_inline(raw_title)}</h{lvl}>')
            i += 1
            continue

        # Blockquote / callout
        if stripped.startswith(">"):
            bq_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                bq_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            joined = " ".join(bq_lines)
            plain_chunks.append(joined)
            out.append(f'<blockquote class="callout"><p>{_render_inline(joined)}</p></blockquote>')
            continue

        # Markdown pipe table
        if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?$", lines[i + 1].strip()):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            plain_chunks.extend(headers)
            for row in rows:
                plain_chunks.extend(row)
            thead = "".join(f"<th>{_render_inline(h)}</th>" for h in headers)
            tbody = "".join(
                "<tr>" + "".join(f"<td>{_render_inline(c)}</td>" for c in row) + "</tr>"
                for row in rows
            )
            out.append(
                f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead>'
                f"<tbody>{tbody}</tbody></table></div>"
            )
            continue

        # Unordered list (supports one nested sub-list level)
        if re.match(r"^[-*]\s+", stripped):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                cur = lines[i]
                indent = len(cur) - len(cur.lstrip(" "))
                item_txt = re.sub(r"^\s*[-*]\s+", "", cur).strip()
                plain_chunks.append(item_txt)
                if indent >= 2 and items:
                    # Nest inside previous <li>
                    prev = items.pop()
                    sub_html = f"<li>{_render_inline(item_txt)}</li>"
                    if "<ul>" in prev and prev.endswith("</ul></li>"):
                        prev = prev[:-10] + sub_html + "</ul></li>"
                    else:
                        prev = prev[:-5] + f"<ul>{sub_html}</ul></li>"
                    items.append(prev)
                else:
                    items.append(f"<li>{_render_inline(item_txt)}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        # Paragraph
        para_lines: list[str] = []
        while i < n:
            s = lines[i].strip()
            if (
                not s
                or s.startswith("```")
                or s.startswith("#")
                or s.startswith(">")
                or s.startswith("|")
                or re.match(r"^[-*]\s+", s)
            ):
                break
            para_lines.append(s)
            i += 1
        para = " ".join(para_lines)
        plain_chunks.append(para)
        out.append(f"<p>{_render_inline(para)}</p>")

    plain = re.sub(r"\s+", " ", " ".join(plain_chunks)).strip()
    return "\n".join(out), toc, plain


SITE_CSS = """\
:root {
  --bg: #0b1120;
  --surface: #0f172a;
  --surface-2: #162238;
  --border: #1e293b;
  --border-strong: #334155;
  --text: #e2e8f0;
  --text-strong: #f8fafc;
  --muted: #94a3b8;
  --emerald: #10b981;
  --emerald-light: #6ee7b7;
  --emerald-bg: #064e3b;
  --sky: #38bdf8;
  --sky-light: #7dd3fc;
  --amber: #f59e0b;
  --amber-light: #fcd34d;
  --radius: 14px;
  --font-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "DejaVu Sans", sans-serif;
  --font-mono: "JetBrains Mono", "Fira Code", "DejaVu Sans Mono", ui-monospace, monospace;
}

* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: var(--font-sans);
  background: radial-gradient(circle at 12% 0%, rgba(16, 185, 129, 0.12), transparent 38%),
              radial-gradient(circle at 88% 8%, rgba(56, 189, 248, 0.10), transparent 36%),
              var(--bg);
  color: var(--text);
  line-height: 1.65;
  min-height: 100vh;
}

a { color: var(--emerald-light); text-decoration: none; }
a:hover { text-decoration: underline; }
a:focus-visible, button:focus-visible, input:focus-visible {
  outline: 2px solid var(--sky);
  outline-offset: 2px;
}

.skip-link {
  position: absolute;
  left: -999px;
  top: 8px;
  background: var(--emerald);
  color: #04130d;
  font-weight: 700;
  padding: 8px 14px;
  border-radius: 8px;
  z-index: 1000;
}
.skip-link:focus { left: 12px; }

.topbar {
  position: sticky;
  top: 0;
  z-index: 50;
  background: rgba(11, 17, 32, 0.88);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}
.topbar-inner {
  max-width: 1260px;
  margin: 0 auto;
  padding: 12px 20px;
  display: flex;
  align-items: center;
  gap: 16px;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--text-strong);
  font-weight: 800;
  font-size: 1.12rem;
  letter-spacing: -0.02em;
}
.brand:hover { text-decoration: none; }
.brand img { width: 32px; height: 32px; border-radius: 8px; }
.version-pill {
  font-size: 0.75rem;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(16, 185, 129, 0.16);
  color: var(--emerald-light);
  border: 1px solid rgba(16, 185, 129, 0.4);
}
.search-wrap {
  position: relative;
  margin-left: auto;
  width: min(300px, 42vw);
}
.search-input {
  width: 100%;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  color: var(--text-strong);
  border-radius: 10px;
  padding: 7px 12px;
  font-size: 0.9rem;
}
.search-results {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  left: 0;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.45);
  display: none;
  max-height: 360px;
  overflow-y: auto;
  z-index: 60;
}
.search-results.open { display: block; }
.search-hit {
  display: block;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
}
.search-hit:last-child { border-bottom: none; }
.search-hit:hover { background: var(--surface-2); text-decoration: none; }
.search-hit strong { display: block; color: var(--text-strong); font-size: 0.92rem; }
.search-hit span { display: block; color: var(--muted); font-size: 0.8rem; margin-top: 2px; }

.top-links {
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: 0.9rem;
  font-weight: 600;
}
.top-links a { color: var(--text); }
.top-links a:hover { color: var(--emerald-light); text-decoration: none; }
.menu-btn {
  display: none;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  color: var(--text-strong);
  border-radius: 8px;
  padding: 6px 10px;
  cursor: pointer;
}

/* Landing Hero */
.hero-wrap {
  max-width: 1140px;
  margin: 0 auto;
  padding: 56px 24px 68px;
}
.hero {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 36px;
  align-items: center;
  background: linear-gradient(145deg, rgba(15, 23, 42, 0.95), rgba(22, 34, 56, 0.9));
  border: 1px solid var(--border-strong);
  border-radius: 24px;
  padding: 40px;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.35);
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 14px;
  border-radius: 999px;
  background: rgba(6, 78, 59, 0.75);
  border: 1px solid var(--emerald);
  color: var(--emerald-light);
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.hero h1 {
  margin: 14px 0 12px;
  font-size: clamp(2.2rem, 4.5vw, 3.4rem);
  line-height: 1.08;
  color: var(--text-strong);
  letter-spacing: -0.03em;
}
.hero p.lead {
  margin: 0 0 24px;
  font-size: 1.12rem;
  color: var(--muted);
  max-width: 60ch;
}
.cta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 22px;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 11px 20px;
  border-radius: 12px;
  font-weight: 700;
  font-size: 0.95rem;
  border: 1px solid transparent;
  transition: transform 0.12s ease, border-color 0.12s ease;
}
.btn:hover { text-decoration: none; transform: translateY(-1px); }
.btn-primary {
  background: var(--emerald);
  color: #032016;
}
.btn-secondary {
  background: var(--surface-2);
  color: var(--text-strong);
  border-color: var(--border-strong);
}
.btn-amber {
  background: rgba(245, 158, 11, 0.14);
  color: var(--amber-light);
  border-color: rgba(245, 158, 11, 0.45);
}
.hero-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pill {
  font-size: 0.82rem;
  font-weight: 600;
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.9);
  border: 1px solid var(--border-strong);
  color: var(--text);
}
.hero-logo {
  width: 210px;
  height: 210px;
  filter: drop-shadow(0 16px 32px rgba(16, 185, 129, 0.22));
}

.section-title {
  margin: 44px 0 18px;
  font-size: 1.55rem;
  color: var(--text-strong);
}
.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 18px;
}
.guide-card {
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  border-radius: 16px;
  padding: 22px;
  transition: border-color 0.15s ease, transform 0.15s ease;
}
.guide-card:hover {
  border-color: var(--emerald);
  transform: translateY(-2px);
  text-decoration: none;
}
.guide-card h3 {
  margin: 0 0 8px;
  color: var(--text-strong);
  font-size: 1.1rem;
}
.guide-card p {
  margin: 0;
  color: var(--muted);
  font-size: 0.92rem;
}
.guide-card .arrow {
  margin-top: 14px;
  font-weight: 700;
  font-size: 0.86rem;
  color: var(--emerald-light);
}

/* Docs Layout */
.docs-shell {
  max-width: 1260px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 250px minmax(0, 1fr) 210px;
  gap: 28px;
  padding: 28px 20px 64px;
}
.sidebar {
  position: sticky;
  top: 74px;
  align-self: start;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 16px;
}
.sidebar h2 {
  margin: 0 0 10px;
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
}
.sidebar nav { display: flex; flex-direction: column; gap: 4px; }
.sidebar a {
  padding: 8px 12px;
  border-radius: 9px;
  color: var(--text);
  font-weight: 500;
  font-size: 0.93rem;
}
.sidebar a:hover { background: var(--surface-2); text-decoration: none; }
.sidebar a.active {
  background: rgba(16, 185, 129, 0.15);
  color: var(--emerald-light);
  font-weight: 700;
  border: 1px solid rgba(16, 185, 129, 0.35);
}

.doc-article {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 18px;
  padding: 34px 38px;
  min-width: 0;
}
.doc-article h1 {
  margin-top: 0;
  font-size: 2.1rem;
  color: var(--text-strong);
  border-bottom: 1px solid var(--border);
  padding-bottom: 14px;
}
.doc-article h2 {
  margin-top: 34px;
  font-size: 1.42rem;
  color: var(--text-strong);
  scroll-margin-top: 84px;
}
.doc-article h3 {
  margin-top: 24px;
  font-size: 1.12rem;
  color: var(--sky-light);
  scroll-margin-top: 84px;
}
.doc-article code {
  font-family: var(--font-mono);
  font-size: 0.88em;
  background: rgba(148, 163, 184, 0.14);
  color: var(--emerald-light);
  padding: 2px 6px;
  border-radius: 6px;
}
.code-block {
  margin: 16px 0;
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  overflow: hidden;
  background: #070d19;
}
.code-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: #0d1628;
  border-bottom: 1px solid var(--border);
  font-size: 0.78rem;
  color: var(--muted);
  font-family: var(--font-mono);
}
.copy-btn {
  background: var(--surface-2);
  border: 1px solid var(--border-strong);
  color: var(--text);
  border-radius: 6px;
  padding: 3px 9px;
  font-size: 0.75rem;
  cursor: pointer;
}
.copy-btn:hover { border-color: var(--emerald); color: var(--emerald-light); }
.code-block pre {
  margin: 0;
  padding: 14px 16px;
  overflow-x: auto;
}
.code-block pre code {
  background: none;
  color: #e2e8f0;
  padding: 0;
  font-size: 0.86rem;
  line-height: 1.55;
}
.callout {
  margin: 18px 0;
  padding: 14px 18px;
  background: rgba(245, 158, 11, 0.10);
  border-left: 4px solid var(--amber);
  border-radius: 0 12px 12px 0;
}
.callout p { margin: 0; }

.table-wrap { overflow-x: auto; margin: 18px 0; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}
th, td {
  text-align: left;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
th {
  background: var(--surface-2);
  color: var(--text-strong);
  font-weight: 700;
}
tr:hover td { background: rgba(22, 34, 56, 0.45); }

.toc {
  position: sticky;
  top: 74px;
  align-self: start;
  font-size: 0.84rem;
}
.toc h2 {
  margin: 0 0 10px;
  font-size: 0.76rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
}
.toc ul { list-style: none; padding: 0; margin: 0; border-left: 2px solid var(--border); }
.toc li { margin: 4px 0; }
.toc a {
  display: block;
  padding: 3px 0 3px 12px;
  color: var(--muted);
}
.toc a:hover { color: var(--emerald-light); text-decoration: none; }
.toc li.toc-h3 a { padding-left: 22px; font-size: 0.8rem; }

.pager {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  margin-top: 38px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
}
.pager a {
  background: var(--surface-2);
  border: 1px solid var(--border-strong);
  border-radius: 12px;
  padding: 12px 16px;
  font-weight: 600;
  color: var(--text-strong);
}
.pager a:hover { border-color: var(--emerald); text-decoration: none; }

footer {
  border-top: 1px solid var(--border);
  padding: 24px 20px;
  text-align: center;
  color: var(--muted);
  font-size: 0.85rem;
}

@media (max-width: 1080px) {
  .docs-shell { grid-template-columns: 230px minmax(0, 1fr); }
  .toc { display: none; }
}
@media (max-width: 820px) {
  .hero { grid-template-columns: 1fr; text-align: center; padding: 28px; }
  .hero-logo { margin: 0 auto; width: 160px; height: 160px; }
  .cta-row, .hero-pills { justify-content: center; }
  .docs-shell { grid-template-columns: 1fr; }
  .menu-btn { display: inline-flex; }
  .top-links { display: none; }
  .sidebar { display: none; position: static; }
  .sidebar.open { display: block; }
  .doc-article { padding: 22px 18px; }
}
"""

SITE_JS = """\
(function () {
  // Copy-to-clipboard buttons for code blocks
  document.querySelectorAll('.copy-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var code = btn.closest('.code-block').querySelector('pre code');
      if (!code || !navigator.clipboard) return;
      navigator.clipboard.writeText(code.innerText).then(function () {
        var orig = btn.textContent;
        btn.textContent = 'Copied!';
        setTimeout(function () { btn.textContent = orig; }, 1400);
      });
    });
  });

  // Mobile sidebar toggle
  var menuBtn = document.getElementById('menu-btn');
  var sidebar = document.getElementById('docs-sidebar');
  if (menuBtn && sidebar) {
    menuBtn.addEventListener('click', function () {
      var open = sidebar.classList.toggle('open');
      menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // Client-side documentation search
  var input = document.getElementById('doc-search');
  var results = document.getElementById('search-results');
  if (!input || !results) return;
  var rootPrefix = input.getAttribute('data-root') || './';
  var indexData = null;

  function loadIndex() {
    if (indexData) return Promise.resolve(indexData);
    return fetch(rootPrefix + 'search-index.json')
      .then(function (r) { return r.json(); })
      .then(function (d) { indexData = d; return d; })
      .catch(function () { return []; });
  }

  function renderHits(query) {
    var q = query.trim().toLowerCase();
    if (!q) {
      results.classList.remove('open');
      results.innerHTML = '';
      return;
    }
    loadIndex().then(function (items) {
      var hits = items.filter(function (item) {
        return (item.title + ' ' + item.summary + ' ' + item.text).toLowerCase().indexOf(q) !== -1;
      }).slice(0, 6);
      if (!hits.length) {
        results.innerHTML = '<div class="search-hit"><span>No matching documentation found.</span></div>';
      } else {
        results.innerHTML = hits.map(function (h) {
          return '<a class="search-hit" href="' + rootPrefix + h.url + '">' +
            '<strong>' + h.title + '</strong>' +
            '<span>' + h.summary + '</span></a>';
        }).join('');
      }
      results.classList.add('open');
    });
  }

  input.addEventListener('input', function () { renderHits(input.value); });
  document.addEventListener('click', function (ev) {
    if (!results.contains(ev.target) && ev.target !== input) {
      results.classList.remove('open');
    }
  });
})();
"""


def _render_shell(
    *,
    title: str,
    description: str,
    version: str,
    root_prefix: str,
    body_html: str,
    has_sidebar: bool,
) -> str:
    menu_btn = (
        '<button type="button" id="menu-btn" class="menu-btn" '
        'aria-expanded="false" aria-controls="docs-sidebar">Menu</button>'
        if has_sidebar
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(description)}" />
  <meta property="og:title" content="{html.escape(title)}" />
  <meta property="og:description" content="{html.escape(description)}" />
  <meta property="og:type" content="website" />
  <meta property="og:image" content="{SITE_URL}/assets/social-preview.png" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:image" content="{SITE_URL}/assets/social-preview.png" />
  <link rel="icon" type="image/svg+xml" href="{root_prefix}assets/io.github.toastloop.LlamaPkg.svg" />
  <link rel="stylesheet" href="{root_prefix}style.css" />
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <header class="topbar">
    <div class="topbar-inner">
      {menu_btn}
      <a class="brand" href="{root_prefix}">
        <img src="{root_prefix}assets/io.github.toastloop.LlamaPkg.svg" alt="" />
        <span>LlamaPkg</span>
      </a>
      <span class="version-pill">v{html.escape(version)}</span>
      <div class="search-wrap">
        <input id="doc-search" class="search-input" type="search"
               placeholder="Search docs..." aria-label="Search documentation"
               data-root="{root_prefix}" autocomplete="off" />
        <div id="search-results" class="search-results" role="region" aria-label="Search results"></div>
      </div>
      <nav class="top-links" aria-label="Primary links">
        <a href="{root_prefix}installation/">Docs</a>
        <a href="{REPO_URL}/releases/latest" target="_blank" rel="noopener noreferrer">Releases</a>
        <a href="{REPO_URL}" target="_blank" rel="noopener noreferrer">GitHub</a>
      </nav>
    </div>
  </header>
  <main id="main-content">
    {body_html}
  </main>
  <footer>
    LlamaPkg v{html.escape(version)} · MIT License ·
    <a href="{REPO_URL}" target="_blank" rel="noopener noreferrer">github.com/toastloop/llamapkg</a> ·
    Unofficial, fan-made tool for <em>The Sims 4</em> (not affiliated with Electronic Arts or Maxis).
  </footer>
  <script src="{root_prefix}site.js"></script>
</body>
</html>
"""


def _render_landing_body(version: str) -> str:
    cards = []
    for page in PAGES:
        cards.append(
            f'<a class="guide-card" href="./{page.slug}/">'
            f"<h3>{html.escape(page.title)}</h3>"
            f"<p>{html.escape(page.summary)}</p>"
            f'<span class="arrow">Read guide &rarr;</span>'
            f"</a>"
        )
    return f"""
<div class="hero-wrap">
  <section class="hero" aria-label="Introduction">
    <div>
      <span class="eyebrow">The Sims 4 Mod Manager</span>
      <h1>LlamaPkg</h1>
      <p class="lead">
        A fast, cross-platform, Linux-first package manager for <em>The Sims 4</em> mods,
        Tray lots &amp; households, and saves. Zero core dependencies—run from the CLI,
        curses TUI, or native Qt6 &amp; GTK4/libadwaita GUIs.
      </p>
      <div class="cta-row">
        <a class="btn btn-primary" href="{REPO_URL}/releases/latest" target="_blank" rel="noopener noreferrer">
          Download Latest Stable (v{html.escape(version)})
        </a>
        <a class="btn btn-secondary" href="./installation/">Read the Docs</a>
        <a class="btn btn-amber" href="{REPO_URL}/releases/tag/nightly" target="_blank" rel="noopener noreferrer">
          Nightly Builds
        </a>
      </div>
      <div class="hero-pills">
        <span class="pill">Linux · Windows · macOS</span>
        <span class="pill">Qt6 · GTK4 · TUI · CLI</span>
        <span class="pill">Card Grid View &amp; Tray CC Exporter</span>
        <span class="pill">DBPF Conflicts &amp; Patch Day Safe Mode</span>
      </div>
    </div>
    <img class="hero-logo" src="./assets/llamapkg-readme-logo.svg"
         alt="LlamaPkg logo — a friendly llama peeking out of a wooden crate beneath a glowing emerald plumbob" />
  </section>

  <h2 class="section-title">Documentation Guides</h2>
  <div class="card-grid">
    {"".join(cards)}
  </div>

  <h2 class="section-title">Quick Start</h2>
  <div class="code-block">
    <div class="code-bar"><span>bash</span><button type="button" class="copy-btn" aria-label="Copy code">Copy</button></div>
    <pre><code># Launch the desktop GUI (opens Mods &amp; Tray in Card Grid View) or terminal UI
llamapkg gui
llamapkg tui

# Common CLI commands
llamapkg detect                           # Auto-locate your Sims 4 Mods/ folder
llamapkg adopt --dry-run                  # Preview adopting existing unmanaged mods
llamapkg add ./MyMod.zip -c gameplay      # Stage &amp; enable a local mod archive
llamapkg doctor --fix                     # Check health &amp; fix cache/Resource.cfg/Options.ini
llamapkg update --check-only --changelog  # Preview remote updates &amp; changelogs
llamapkg play                             # Clear stale cache &amp; launch The Sims 4</code></pre>
  </div>
</div>
"""


def build_site(out_dir: Path) -> None:
    version = _detect_version()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy visual assets
    assets_out = out_dir / "assets"
    assets_out.mkdir(parents=True, exist_ok=True)
    for asset_name in (
        "io.github.toastloop.LlamaPkg.svg",
        "llamapkg-readme-logo.svg",
        "social-preview.png",
    ):
        src = REPO_ROOT / "assets" / asset_name
        if src.is_file():
            shutil.copy2(src, assets_out / asset_name)

    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "style.css").write_text(SITE_CSS, encoding="utf-8")
    (out_dir / "site.js").write_text(SITE_JS, encoding="utf-8")

    # Landing page
    landing_html = _render_shell(
        title=f"LlamaPkg v{version} — The Sims 4 Package Manager",
        description="Unofficial cross-platform package manager for The Sims 4 mods, Tray items, and saves.",
        version=version,
        root_prefix="./",
        body_html=_render_landing_body(version),
        has_sidebar=False,
    )
    (out_dir / "index.html").write_text(landing_html, encoding="utf-8")

    search_index: list[dict[str, str]] = []

    for idx, page in enumerate(PAGES):
        md_path = CONTENT_DIR / page.source_file
        md_text = md_path.read_text(encoding="utf-8")
        content_html, toc, plain_text = render_markdown(md_text)

        search_index.append(
            {
                "title": page.title,
                "summary": page.summary,
                "url": f"{page.slug}/",
                "text": plain_text[:2500],
            }
        )

        nav_links = [
            '<a href="../">Overview</a>',
            *[
                f'<a href="../{p.slug}/" class="{"active" if p.slug == page.slug else ""}">'
                f"{html.escape(p.nav_label)}</a>"
                for p in PAGES
            ],
        ]
        toc_items = "".join(
            f'<li class="toc-h{lvl}"><a href="#{hid}">{html.escape(label)}</a></li>'
            for lvl, hid, label in toc
        )
        prev_link = (
            f'<a href="../{PAGES[idx - 1].slug}/">&larr; {html.escape(PAGES[idx - 1].nav_label)}</a>'
            if idx > 0
            else '<a href="../">&larr; Overview</a>'
        )
        next_link = (
            f'<a href="../{PAGES[idx + 1].slug}/">{html.escape(PAGES[idx + 1].nav_label)} &rarr;</a>'
            if idx + 1 < len(PAGES)
            else "<span></span>"
        )

        body_html = f"""
<div class="docs-shell">
  <aside id="docs-sidebar" class="sidebar" aria-label="Documentation navigation">
    <h2>Documentation</h2>
    <nav>{"".join(nav_links)}</nav>
  </aside>
  <article class="doc-article">
    {content_html}
    <nav class="pager" aria-label="Page navigation">
      {prev_link}
      {next_link}
    </nav>
  </article>
  <aside class="toc" aria-label="On this page">
    <h2>On this page</h2>
    <ul>{toc_items}</ul>
  </aside>
</div>
"""
        page_html = _render_shell(
            title=f"{page.title} — LlamaPkg Docs",
            description=page.summary,
            version=version,
            root_prefix="../",
            body_html=body_html,
            has_sidebar=True,
        )
        page_dir = out_dir / page.slug
        page_dir.mkdir(parents=True, exist_ok=True)
        (page_dir / "index.html").write_text(page_html, encoding="utf-8")

    (out_dir / "search-index.json").write_text(
        json.dumps(search_index, indent=2), encoding="utf-8"
    )
    print(f"Built LlamaPkg docs site ({len(PAGES) + 1} pages) -> {out_dir}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the LlamaPkg GitHub Pages static site.")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "site", help="Output directory")
    args = parser.parse_args(argv)
    build_site(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
