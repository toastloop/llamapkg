# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Zero-dependency curses terminal UI (`llamapkg tui`) with full GUI feature parity."""

from __future__ import annotations

try:
    import curses  # type: ignore[import-not-found]
    _CURSES_AVAILABLE = True
except ImportError:  # pragma: no cover - Windows without windows-curses
    _CURSES_AVAILABLE = False

    class _FallbackCurses:
        error = Exception
        A_BOLD = 0
        A_DIM = 0
        A_REVERSE = 0
        KEY_BACKSPACE = 263
        KEY_BTAB = 353
        KEY_DOWN = 258
        KEY_END = 360
        KEY_ENTER = 343
        KEY_F1 = 265
        KEY_HOME = 262
        KEY_LEFT = 260
        KEY_NPAGE = 338
        KEY_PPAGE = 339
        KEY_RIGHT = 261
        KEY_UP = 259

    curses = _FallbackCurses()  # type: ignore[assignment]
import os
from pathlib import Path
from typing import Any

from llamapkg import __app_name__, __version__
from llamapkg.archives import parse_categories
from llamapkg.config import VALID_DEPLOY_MODES, VALID_GUI_TOOLKITS, mask_secret
from llamapkg.ui.a11y import TUI_SHORTCUT_SECTIONS
from llamapkg.ui.controller import LlamaPkgController, format_size_bytes

TABS = (
    "1:Mods",
    "2:Tray",
    "3:Doctor",
    "4:Conflicts",
    "5:Logs",
    "6:Profiles",
    "7:Settings",
    "8:Trash",
)

SETTINGS_FIELDS: tuple[tuple[str, str], ...] = (
    ("mods_dir", "Mods Directory"),
    ("tray_dir", "Tray Directory"),
    ("browser_downloads_dir", "Browser Downloads Directory"),
    ("deploy_mode", "Deploy Mode"),
    ("ui_toolkit", "Preferred GUI Toolkit"),
    ("curseforge_api_key", "CurseForge API Key"),
    ("curseforge_base_url", "CurseForge Base URL"),
    ("curseforge_timeout", "CurseForge Timeout (s)"),
    ("patreon_access_token", "Patreon Access Token"),
    ("patreon_base_url", "Patreon Base URL"),
    ("patreon_timeout", "Patreon Timeout (s)"),
)


def _safe_addstr(win: Any, y: int, x: int, text: str, attr: int = 0) -> None:
    max_y, max_x = win.getmaxyx()
    if y < 0 or y >= max_y or x < 0 or x >= max_x:
        return
    avail = max_x - x - (1 if y == max_y - 1 else 0)
    if avail <= 0:
        return
    try:
        win.addnstr(y, x, text, avail, attr)
    except Exception:
        pass


class LlamaPkgTUI:
    """Interactive curses TUI backed by LlamaPkgController with full GUI parity."""

    def __init__(self, controller: LlamaPkgController) -> None:
        self.controller = controller
        self.tab = 0
        self.selected = 0
        self.scroll = 0
        self.search_query = ""
        self.tray_search_query = ""
        self.category_filter: str = "all"
        self.status_message = (
            "Ready — press 1-8, h/l, or Tab to switch tabs, j/k to move, Space to toggle, ? for Help, q to quit."
        )
        self.cached_doctor: Any = None
        self.cached_duplicates: Any = None
        self.showing_duplicates: bool = False
        self.cached_poly_scan: Any = None
        self.showing_poly_scan: bool = False
        self.cached_health_scan: Any = None
        self.showing_health_scan: bool = False
        self.cached_cas_check: Any = None
        self.showing_cas_check: bool = False
        self.cached_security_scan: Any = None
        self.showing_security_scan: bool = False
        self.cached_compat: Any = None
        self.showing_compat: bool = False
        self.cached_cas_fix: Any = None
        self.showing_cas_fix: bool = False
        self.showing_priorities: bool = False
        self.showing_packs: bool = False
        self.showing_saves: bool = False
        self.showing_help: bool = False
        self.screen_reader_mode: bool = os.environ.get("LLAMAPKG_SCREEN_READER", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        self.cached_conflicts: Any = None
        self.cached_log: Any = None
        self.log_entries: list[Any] = []
        self.active_log_index: int = 0
        self.cached_updates: list[str] = []
        self.cached_update_checks: list[tuple[Any, Any, str | None]] = []
        self.showing_updates: bool = False
        self.showing_bundles: bool = False
        self.showing_insights: bool = False
        self.cached_insights: Any = None
        self.cached_api_diag: str = ""
        self.inspecting_slug: str | None = None
        self.inspecting_tray_slug: str | None = None
        self.inspecting_tray_cc_slug: str | None = None
        self.cached_tray_cc: Any = None
        self.marked_mod_slugs: set[str] = set()

    def _prompt_line(self, stdscr: Any, prompt: str, initial: str = "") -> str | None:
        max_y, max_x = stdscr.getmaxyx()
        buf = list(initial)
        curses.curs_set(1)
        try:
            while True:
                _safe_addstr(stdscr, max_y - 1, 0, " " * (max_x - 1), curses.A_REVERSE)
                _safe_addstr(stdscr, max_y - 1, 0, f"{prompt}{''.join(buf)}", curses.A_REVERSE)
                stdscr.refresh()
                ch = stdscr.getch()
                if ch in (10, 13, curses.KEY_ENTER):
                    return "".join(buf)
                if ch == 27:  # Escape
                    return None
                if ch in (curses.KEY_BACKSPACE, 127, 8):
                    if buf:
                        buf.pop()
                elif ch == 21:  # Ctrl+U (Vim/readline clear line)
                    buf.clear()
                elif 32 <= ch <= 126:
                    buf.append(chr(ch))
        finally:
            curses.curs_set(0)

    def _cycle_category_filter(self) -> None:
        options = ["all", "uncategorized", *self.controller.category_options()]
        try:
            idx = options.index(self.category_filter)
            self.category_filter = options[(idx + 1) % len(options)]
        except ValueError:
            self.category_filter = "all"
        self.selected = 0
        self.scroll = 0
        self.status_message = f"Category filter: {self.category_filter}"

    def _cycle_selected_mod_category(self, mods: list[Any]) -> None:
        if not mods or self.selected >= len(mods):
            return
        mod = mods[self.selected]
        options: list[str | None] = [None, *self.controller.category_options()]
        try:
            idx = options.index(mod.category)
            next_cat = options[(idx + 1) % len(options)]
        except ValueError:
            next_cat = options[1] if len(options) > 1 else None
        updated = self.controller.set_categories(mod.slug, [next_cat] if next_cat else [])
        cats = ", ".join(updated.categories) if updated.categories else "(none)"
        self.status_message = f"Categories for {updated.slug} -> {cats}"

    def _edit_selected_mod_categories(self, stdscr: Any, mods: list[Any]) -> None:
        if not mods or self.selected >= len(mods):
            return
        mod = mods[self.selected]
        raw = self._prompt_line(
            stdscr,
            f"Categories for {mod.slug} (comma-separated, blank to clear): ",
            ", ".join(mod.categories),
        )
        if raw is None:
            return
        cats = parse_categories(raw)
        updated = self.controller.set_categories(mod.slug, cats)
        label = ", ".join(updated.categories) if updated.categories else "(none)"
        self.status_message = f"Categories for {updated.slug} -> {label}"

    def _edit_selected_mod(self, stdscr: Any, mods: list[Any]) -> None:
        if not mods or self.selected >= len(mods):
            return
        mod = mods[self.selected]
        new_name = self._prompt_line(stdscr, "Display Name: ", mod.name)
        if new_name is None:
            return
        new_slug = self._prompt_line(stdscr, "Package Slug: ", mod.slug)
        if new_slug is None:
            return
        raw_cats = self._prompt_line(
            stdscr, "Categories (comma-separated): ", ", ".join(mod.categories)
        )
        if raw_cats is None:
            return
        raw_reqs = self._prompt_line(
            stdscr, "Requires library slugs (comma-separated, optional): ", ", ".join(mod.requires)
        )
        if raw_reqs is None:
            return
        raw_notes = self._prompt_line(stdscr, "Personal Notes (optional): ", mod.notes or "")
        if raw_notes is None:
            return
        prov = self._prompt_line(
            stdscr, "Provider (local/curseforge/patreon/itch/web): ", mod.source_provider
        )
        if prov is None:
            return
        prov = prov.strip().lower() or "local"

        cf_id = mod.source_id if mod.source_provider == "curseforge" else ""
        src_url = mod.source_url or ""
        pattern = str((mod.source_meta or {}).get("file_pattern") or "")
        feed_url = str((mod.source_meta or {}).get("feed_url") or "")
        dl_url = str((mod.source_meta or {}).get("download_url") or "")
        manifest_url = str((mod.source_meta or {}).get("manifest_url") or "")

        if prov == "curseforge":
            ans = self._prompt_line(stdscr, "CurseForge Mod ID: ", cf_id or "")
            if ans is None:
                return
            cf_id = ans
        elif prov == "patreon":
            ans = self._prompt_line(stdscr, "Patreon URL: ", src_url)
            if ans is None:
                return
            src_url = ans
            pat = self._prompt_line(stdscr, "Downloads Pattern (optional): ", pattern)
            if pat is None:
                return
            pattern = pat
        elif prov == "itch":
            ans = self._prompt_line(
                stdscr, "itch.io Project URL (https://<creator>.itch.io/<project>): ", src_url
            )
            if ans is None:
                return
            src_url = ans
            pat = self._prompt_line(stdscr, "Downloads Pattern (optional): ", pattern)
            if pat is None:
                return
            pattern = pat
        elif prov == "web":
            ans = self._prompt_line(stdscr, "Website / Direct URL: ", src_url)
            if ans is None:
                return
            src_url = ans
            pat = self._prompt_line(stdscr, "Downloads Pattern (optional): ", pattern)
            if pat is None:
                return
            pattern = pat

        updated = self.controller.update_and_link_mod(
            mod.slug,
            name=new_name,
            new_slug=new_slug,
            categories=parse_categories(raw_cats),
            provider=prov,
            curseforge_id=cf_id,
            source_url=src_url,
            download_url=dl_url,
            manifest_url=manifest_url,
            feed_url=feed_url,
            file_pattern=pattern,
            notes=raw_notes,
            requires=raw_reqs,
        )
        self.status_message = (
            f"Updated {updated.name} ({updated.slug}) — source: {updated.source_provider}."
        )

    def _search_and_install_remote(self, stdscr: Any) -> None:
        raw = self._prompt_line(
            stdscr,
            "CurseForge search query, Mod ID, or https:// archive URL: ",
        )
        if not raw or not raw.strip():
            return
        target = raw.strip()
        if target.isdigit() or target.lower().startswith(("http://", "https://")):
            res = self.controller.install_remote(target, open_manual=True, replace=True)
            self.status_message = res.message
            return

        results = self.controller.search_remote(target, limit=8)
        if not results:
            self.status_message = f"No CurseForge mods found matching {target!r}."
            return
        preview = " | ".join(
            f"{i + 1}:{m.name[:16]}({m.mod_id})" for i, m in enumerate(results[:5])
        )
        pick = self._prompt_line(stdscr, f"Pick 1-{len(results[:5])} ({preview}): ")
        if not pick or not pick.strip():
            return
        choice = pick.strip()
        if choice.isdigit() and 1 <= int(choice) <= len(results):
            chosen = results[int(choice) - 1]
            res = self.controller.install_remote(str(chosen.mod_id), open_manual=True, replace=True)
            self.status_message = res.message
        else:
            res = self.controller.install_remote(choice, open_manual=True, replace=True)
            self.status_message = res.message

    def _settings_values_map(self) -> dict[str, str]:
        cfg = self.controller.load_persisted_config()
        return {
            "mods_dir": str(cfg.mods_dir) if cfg.mods_dir else "(auto-detect)",
            "tray_dir": str(cfg.tray_dir) if cfg.tray_dir else "(auto-detect sibling Tray/)",
            "browser_downloads_dir": (
                str(cfg.browser_downloads_dir) if cfg.browser_downloads_dir else "(auto-detect ~/Downloads)"
            ),
            "deploy_mode": cfg.deploy_mode,
            "ui_toolkit": cfg.ui.toolkit,
            "curseforge_api_key": mask_secret(cfg.curseforge.api_key) or "(not set)",
            "curseforge_base_url": cfg.curseforge.base_url,
            "curseforge_timeout": f"{cfg.curseforge.timeout_seconds:g}",
            "patreon_access_token": mask_secret(cfg.patreon.access_token) or "(not set)",
            "patreon_base_url": cfg.patreon.base_url,
            "patreon_timeout": f"{cfg.patreon.timeout_seconds:g}",
        }

    def _save_single_setting(self, field_key: str, new_val: str) -> None:
        cfg = self.controller.load_persisted_config()
        kwargs: dict[str, Any] = {
            "mods_dir": str(cfg.mods_dir) if cfg.mods_dir else "",
            "tray_dir": str(cfg.tray_dir) if cfg.tray_dir else "",
            "browser_downloads_dir": (
                str(cfg.browser_downloads_dir) if cfg.browser_downloads_dir else ""
            ),
            "deploy_mode": cfg.deploy_mode,
            "ui_toolkit": cfg.ui.toolkit,
            "curseforge_api_key": cfg.curseforge.api_key or "",
            "curseforge_base_url": cfg.curseforge.base_url,
            "curseforge_timeout": cfg.curseforge.timeout_seconds,
            "patreon_access_token": cfg.patreon.access_token or "",
            "patreon_base_url": cfg.patreon.base_url,
            "patreon_timeout": cfg.patreon.timeout_seconds,
        }
        kwargs[field_key] = new_val
        self.controller.save_settings(**kwargs)

    def _edit_selected_setting(self, stdscr: Any) -> None:
        if self.selected < 0 or self.selected >= len(SETTINGS_FIELDS):
            return
        field_key, label = SETTINGS_FIELDS[self.selected]
        cfg = self.controller.load_persisted_config()

        if field_key == "deploy_mode":
            idx = VALID_DEPLOY_MODES.index(cfg.deploy_mode) if cfg.deploy_mode in VALID_DEPLOY_MODES else 0
            nxt = VALID_DEPLOY_MODES[(idx + 1) % len(VALID_DEPLOY_MODES)]
            self._save_single_setting("deploy_mode", nxt)
            self.status_message = f"Saved deploy_mode -> {nxt}"
            return

        if field_key == "ui_toolkit":
            idx = VALID_GUI_TOOLKITS.index(cfg.ui.toolkit) if cfg.ui.toolkit in VALID_GUI_TOOLKITS else 0
            nxt = VALID_GUI_TOOLKITS[(idx + 1) % len(VALID_GUI_TOOLKITS)]
            self._save_single_setting("ui_toolkit", nxt)
            self.status_message = f"Saved ui.toolkit -> {nxt} (applies to next GUI launch)"
            return

        current_raw = {
            "mods_dir": str(cfg.mods_dir) if cfg.mods_dir else "",
            "tray_dir": str(cfg.tray_dir) if cfg.tray_dir else "",
            "browser_downloads_dir": (
                str(cfg.browser_downloads_dir) if cfg.browser_downloads_dir else ""
            ),
            "curseforge_api_key": "",
            "curseforge_base_url": cfg.curseforge.base_url,
            "curseforge_timeout": f"{cfg.curseforge.timeout_seconds:g}",
            "patreon_access_token": "",
            "patreon_base_url": cfg.patreon.base_url,
            "patreon_timeout": f"{cfg.patreon.timeout_seconds:g}",
        }.get(field_key, "")

        val = self._prompt_line(stdscr, f"{label} (blank to clear/default): ", current_raw)
        if val is None:
            return
        self._save_single_setting(field_key, val.strip())
        self.status_message = f"Saved {label} to {self.controller.paths.config_file}."

    def _tab_hints(self) -> str:
        if self.showing_help:
            return " [Up/Down/PgUp/PgDn]Scroll [?/F1/Esc]CloseHelp [q]Quit"
        if self.tab == 0 and self.inspecting_slug:
            return " [j/k]Scroll [s]OpenStagingDir [o]OpenPage [v/Esc/Enter]BackToMods [?]Help [q]Quit"
        if self.tab == 0 and self.showing_updates:
            return " [j/k]Scroll [U]ApplyAllUpdates [r]Recheck [u/Esc]BackToMods [?]Help [q]Quit"
        if self.tab == 0 and self.showing_bundles:
            return " [n]NewBundle [R]Rebuild [u/d]Unmerge [B/Esc]BackToMods [?]Help [q]Quit"
        if self.tab == 0 and self.showing_insights:
            return " [r]Refresh [I/Esc]BackToMods [?]Help [q]Quit"
        if self.tab == 0:
            if self.marked_mod_slugs:
                return f" [{len(self.marked_mod_slugs)} marked] [Space]ToggleBatch [c]BatchCats [p]BatchProfile [B]BundleCC [d]TrashBatch [Esc]Clear"
            if self.search_query or self.category_filter != "all":
                return " [Ctrl+L/Esc]ClearFilter [/]Search [f]Cat [Space]Toggle [v]Info [e]Edit [d]Trash [?]Help"
            return " [Space]Toggle [m/*]Mark [v]Info [A]Add [S]Search [e]Edit [c]Cats [d]Trash [u/U]Upd [M]MatchCF [?]Help"
        if self.tab == 1 and self.inspecting_tray_slug:
            return " [j/k]Scroll [c]InspectUsedCC [e]ExportZIP [T]OpenTray [v/Esc/Enter]BackToTray [?]Help"
        if self.tab == 1 and self.inspecting_tray_cc_slug:
            return " [e]ExportTray+CC(.zip) [D]TrashSelectedCC [r]Rescan [c/Esc]BackToTray [?]Help [q]Quit"
        if self.tab == 1:
            if self.tray_search_query:
                return " [Ctrl+L/Esc]ClearFilter [/]Search [v/Enter]Info [c]UsedCC [e]ExportZIP [d]Trash [?]Help"
            return " [v/Enter]Info [c]UsedCC [e]ExportZIP [a]AddTray [s]ScanTray [d]Trash [/]Search [?]Help"
        if self.tab == 2 and self.showing_duplicates:
            return " [r]RescanDups [D]TrashRecommendedExactDups [d/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2 and self.showing_poly_scan:
            return " [r]RescanPolys [p/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2 and self.showing_health_scan:
            return " [r]RescanBrokenCC [D]TrashBrokenErrors [b/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2 and self.showing_cas_check:
            return " [f/Enter]QuickFix [r]RescanCASCC [c/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2 and self.showing_cas_fix:
            return " [F]DisallowRandom(Backup) [R]RestoreLatestBackup [r]Rescan [C/Esc]BackToDoctor [?]Help"
        if self.tab == 2 and self.showing_compat:
            return " [r]RefreshFeed [D]DisableBroken [K/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2 and self.showing_security_scan:
            return " [r]RescanSecurity [D]QuarantineCritical [s/Esc]BackToDoctor [?]Help [q]Quit"
        if self.tab == 2:
            return " [r]RunDoctor [K]Compat [C]CASFixer [s]Security [d]Dups [p]Poly [b]BrokenCC [c]CASMeshes [F]FixAll"
        if self.tab == 3 and self.showing_priorities:
            return " [+]/[-]Priority±100 [0]Reset500 [S]SyncResourceCfg [P/Esc]BackToConflicts [?]Help [q]Quit"
        if self.tab == 3:
            return " [a]MakeModAWin [b]MakeModBWin [P]Priorities [r]Rescan [h/l]Tabs [?]Help [q]Quit"
        if self.tab == 4:
            return " [n/p]Next/PrevLog [f]OpenFile [r]RefreshLog [C]ClearLogs&Cache [1-8]Tabs [?]Help [q]Quit"
        if self.tab == 5 and self.showing_packs:
            return " [Space/Enter]TogglePack [c]EnableAllPacks [P/Esc]BackToProfiles [?]Help [q]Quit"
        if self.tab == 5 and self.showing_saves:
            return " [b]BackupNow [Enter/R]Restore [d]Delete [o]OpenSaves [S/Esc]BackToProfiles [?]Help [q]Quit"
        if self.tab == 5:
            return " [Enter]Use [p]PlayPreset [e]EditPreset [s]Save [v]Vanilla [d]Del [P]Packs [S]Saves [X]PatchDay [?]Help"
        if self.tab == 6:
            return " [Enter/Space]Edit/Cycle [D]Auto-Detect [t]TestAPI [w]ProbeURL [O]ModsDir [T]TrayDir [?]Help"
        return " [Enter/R]Restore [d]PurgePermanently [E]EmptyTrash [1-8]Tabs [?]Help [q]Quit"

    def _build_rows_for_current_tab(self) -> tuple[list[tuple[str, int]], list[str]]:
        """Return `(selectable_rows, detail_lines)` for the active tab."""
        rows: list[tuple[str, int]] = []
        details: list[str] = []

        if self.showing_help:
            rows.append(("=== Keyboard Shortcuts & Accessibility Help ===", curses.A_BOLD))
            rows.append(
                (
                    "  Tip: Set LLAMAPKG_SCREEN_READER=1 to keep the terminal cursor visible on the focused row.",
                    curses.A_DIM,
                )
            )
            for sec_name, pairs in TUI_SHORTCUT_SECTIONS:
                rows.append((f"--- {sec_name} ---", curses.A_BOLD))
                for key_txt, desc in pairs:
                    rows.append((f"  {key_txt:18.18s}  {desc}", 0))
            details = [
                "Use Up/Down, PageUp/PageDown, or Home/End to scroll through all shortcuts.",
                "Press [?], [F1], or [Esc] to return to the active tab.",
            ]
            return rows, details

        if self.tab == 0:  # Mods (or Mod File Inspector overlay)
            if self.inspecting_slug:
                try:
                    info = self.controller.inspect_mod(self.inspecting_slug)
                except ValueError:
                    self.inspecting_slug = None
                else:
                    m = info.mod
                    cats_str = ", ".join(m.categories) if m.categories else "(none)"
                    rows.append((f"=== Mod File Inspector: {m.name} ({m.slug}) ===", curses.A_BOLD))
                    rows.append((f"  Version:    {m.version} | State: {'ENABLED' if m.enabled else 'DISABLED'} | Mode: {m.deploy_mode}", 0))
                    if m.game_version:
                        rows.append((f"  GamePatch:  The Sims 4 {m.game_version}", 0))
                    rows.append((f"  Categories: {cats_str}", 0))
                    if info.mesh_summary:
                        rows.append((f"  Polygons:   {info.mesh_summary}", curses.A_BOLD))
                    if m.requires:
                        miss_s = set(info.missing_requires)
                        dis_s = set(info.disabled_requires)
                        rtags = [
                            f"{r}[MISSING]" if r in miss_s else (f"{r}[OFF]" if r in dis_s else f"{r}[OK]")
                            for r in m.requires
                        ]
                        rows.append((f"  Requires:   {', '.join(rtags)}", curses.A_BOLD if (miss_s or dis_s) else 0))
                    if info.dependents:
                        rows.append((f"  RequiredBy: {', '.join(info.dependents)}", 0))
                    if m.notes:
                        rows.append((f"  Notes:      {m.notes}", 0))
                    rows.append((f"  Source:     {m.source_provider} (id={m.source_id or '-'}, file={m.source_file_id or '-'})", 0))
                    rows.append((f"  URL:        {m.source_url or '-'}", 0))
                    if m.alt_links:
                        for idx, al in enumerate(m.alt_links, 1):
                            rows.append(
                                (f"  AltLink[{idx}]: {al['label']} ({al['provider']}) — {al['url']}", 0)
                            )
                    rows.append((f"  ArchiveSHA: {m.archive_sha256 or '-'}", curses.A_DIM))
                    rows.append((f"  Staging:    {info.staging_dir}", curses.A_DIM))
                    rows.append((f"  Timestamps: installed {m.installed_at[:19]} | updated {m.updated_at[:19]}", curses.A_DIM))
                    rollbacks = self.controller.list_rollback_snapshots(m.slug)
                    if rollbacks:
                        rows.append(
                            (f"  Rollback History ({len(rollbacks)} pre-update snapshot(s)):", curses.A_BOLD)
                        )
                        for idx, rb in enumerate(rollbacks[:3], 1):
                            rows.append(
                                (
                                    f"    [{idx}] v{rb.version} (replaced by {rb.replaced_by_version or '-'}, "
                                    f"{rb.file_count}f, {format_size_bytes(rb.size_bytes)}, {rb.captured_at[:19]})",
                                    0,
                                )
                            )
                    rows.append((f"  Files ({len(info.files)}, {format_size_bytes(info.total_size_bytes)}):", curses.A_BOLD))
                    for f in info.files:
                        sha_s = f.sha256[:10] if f.sha256 else "-"
                        rows.append(
                            (
                                f"    [{f.file_type:9.9s}] {f.rel_mods_path} ({format_size_bytes(f.size_bytes)}) "
                                f"[{f.status_label}] sha:{sha_s}",
                                0 if f.deployed_exists else curses.A_DIM,
                            )
                        )
                    rb_hint = "  [R] roll back to previous version" if rollbacks else ""
                    details = [
                        f"Inspecting {m.slug} — press [v], [Esc], or [Enter] to return to Mods list.",
                        f"Keys: [s] open staging folder  [o] open primary URL  [a] open alternate link{rb_hint}",
                    ]
                    return rows, details

            if self.showing_insights:
                rep = self.cached_insights
                if rep is None:
                    rep = self.controller.get_library_insights(top_n=12, include_doctor=True)
                    self.cached_insights = rep
                rows.append(
                    (
                        f"=== Library Insights — Health Score: {rep.health_score}/100 ({rep.health_grade}) ===",
                        curses.A_BOLD,
                    )
                )
                rows.append(
                    (
                        f"  Mods:        {rep.total_mods} ({rep.enabled_mods} ON, {rep.disabled_mods} OFF) · "
                        f"{rep.script_mod_count} script, {rep.cc_mod_count} CC · {format_size_bytes(rep.mods_size_bytes)}",
                        0,
                    )
                )
                rows.append(
                    (
                        f"  Tray:        {rep.tray_item_count} item(s) · {format_size_bytes(rep.tray_size_bytes)}",
                        0,
                    )
                )
                rows.append(
                    (
                        f"  Reclaimable: {format_size_bytes(rep.reclaimable_bytes)} "
                        f"(Trash {format_size_bytes(rep.trash_size_bytes)}, "
                        f"Rollbacks {format_size_bytes(rep.rollback_size_bytes)}, "
                        f"CAS Backups {format_size_bytes(rep.cas_backup_size_bytes)})",
                        0,
                    )
                )
                rows.append((f"  Total Disk:  {format_size_bytes(rep.total_storage_bytes)}", curses.A_BOLD))
                if rep.largest_files:
                    rows.append(("  Largest Files:", curses.A_BOLD))
                    for entry in rep.largest_files[:10]:
                        rows.append(
                            (
                                f"    {format_size_bytes(entry.size_bytes):>9s}  {entry.rel_mods_path} ({entry.slug})",
                                0 if entry.enabled else curses.A_DIM,
                            )
                        )
                if rep.health_notes:
                    rows.append(("  Health Notes:", curses.A_BOLD))
                    for note in rep.health_notes:
                        rows.append((f"    - {note}", 0))
                details = ["Library Insights & Storage Breakdown — [r] refresh  [I/Esc] back to Mods"]
                return rows, details

            if self.showing_updates:
                checks = self.cached_update_checks
                rows.append(("=== Remote Updates & Changelogs (Preview Before Applying) ===", curses.A_BOLD))
                upd_cnt = 0
                if not checks:
                    rows.append(("(No remote-tracked mods installed to check for updates.)", curses.A_DIM))
                for mod, chk, err in checks:
                    if err:
                        rows.append((f"[ERR ] {mod.slug} ({mod.source_provider}): {err}", curses.A_BOLD))
                    elif chk and chk.update_available:
                        upd_cnt += 1
                        latest = chk.latest_file.display_name if chk.latest_file else "newer"
                        tag = "[MAN ]" if chk.requires_manual_download else "[AUTO]"
                        rows.append(
                            (
                                f"{tag} {mod.name} ({mod.slug}): {mod.version} -> {latest} [{mod.source_provider}]",
                                curses.A_BOLD,
                            )
                        )
                        if chk.changelog:
                            for cl_line in chk.changelog.splitlines()[:25]:
                                rows.append((f"       {cl_line}", 0))
                        elif chk.note:
                            rows.append((f"       {chk.note}", curses.A_DIM))
                        else:
                            rows.append(("       (No changelog published for this release.)", curses.A_DIM))
                    else:
                        rows.append(
                            (f"[ OK ] {mod.slug} ({mod.source_provider}): up to date ({mod.version})", curses.A_DIM)
                        )
                details = [
                    f"Checked {len(checks)} remote mod(s): {upd_cnt} update(s) available.",
                    "Keys: [U] apply available updates  [r] re-check & reload changelogs  [u/Esc] back to Mods",
                ]
                return rows, details

            if self.showing_bundles:
                bundles = self.controller.list_cc_bundles()
                for bm in bundles:
                    rows.append(
                        (
                            f"[BUNDLE] {bm.bundle_slug:22.22s} | {len(bm.member_slugs):3d}m "
                            f"({bm.source_package_count}p, {bm.resource_count:,}r, "
                            f"{format_size_bytes(bm.merged_size_bytes)})  {bm.name}",
                            curses.A_BOLD,
                        )
                    )
                if not rows:
                    rows.append(
                        (
                            "(No reversible CC bundles — press 'n' here or mark 2+ mods with 'm' and press 'B')",
                            curses.A_DIM,
                        )
                    )
                elif self.selected < len(bundles):
                    cur = bundles[self.selected]
                    details = [
                        f"Members ({len(cur.member_slugs)}): {', '.join(cur.member_slugs[:10])}",
                        "Keys: [n] create new bundle  [R] rebuild  [u/d] unmerge back to individual mods  [B/Esc] back",
                    ]
                if not details:
                    details = [
                        "Reversible CC Bundler merges pure-.package CC mods while keeping originals staged.",
                        "Keys: [n] create new bundle  [B/Esc] back to Mods",
                    ]
                return rows, details

            mods = self.controller.list_mods(
                search=self.search_query,
                category=self.category_filter,
            )
            valid_slugs = {m.slug for m in mods}
            self.marked_mod_slugs &= valid_slugs
            for mod in mods:
                mark = "*" if mod.slug in self.marked_mod_slugs else " "
                badge = "[ON ]" if mod.enabled else "[OFF]"
                cat = ",".join(mod.categories) if mod.categories else "-"
                line = (
                    f"{mark}{badge} {mod.slug:22.22s} {cat:16.16s} "
                    f"{mod.source_provider:10.10s} {mod.version:14.14s} ({len(mod.files)}f)"
                )
                rows.append((line, curses.A_BOLD if (mod.enabled or mark == "*") else curses.A_DIM))
            if not rows:
                rows.append(
                    (
                        "(No mods match filter — press 'A' to add local, 'S' to search/install, or 'a' to adopt)",
                        curses.A_DIM,
                    )
                )
            elif self.selected < len(mods):
                m = mods[self.selected]
                cats_str = ", ".join(m.categories) if m.categories else "(none)"
                details = [
                    f"Mod: {m.name} ({m.slug}) | State: {'enabled' if m.enabled else 'disabled'} | Mode: {m.deploy_mode}",
                    f"Categories: {cats_str} | Source: {m.source_provider} | URL: {m.source_url or '-'}",
                ]
                if self.cached_updates:
                    details.append("Updates: " + " | ".join(self.cached_updates[:3]))

        elif self.tab == 1:  # Tray (or Tray Item Inspector / Tray CC Inspector overlay)
            if self.inspecting_tray_cc_slug:
                if self.cached_tray_cc is None:
                    self.cached_tray_cc = self.controller.inspect_tray_cc(self.inspecting_tray_cc_slug)
                rep = self.cached_tray_cc
                for cc in rep.matched_cc:
                    owner = cc.owner_slug or "unmanaged"
                    bd = ", ".join(f"{cnt}x {t}" for t, cnt in cc.type_breakdown.items())
                    rows.append(
                        (
                            f"[CC] {owner:18.18s} | {format_size_bytes(cc.size_bytes):>8s} | {cc.rel_path} ({bd})",
                            curses.A_BOLD,
                        )
                    )
                if not rows:
                    rows.append(
                        (
                            f"(No installed Custom Content .package files matched {rep.item.name})",
                            curses.A_DIM,
                        )
                    )
                details = [
                    f"Tray CC Inspector: {rep.item.name} ({rep.kind}) — matched {len(rep.matched_cc)} CC .package(s) ({format_size_bytes(rep.total_cc_bytes)}).",
                    "Keys: [e] export Tray + CC .zip  [D] move selected CC to Trash  [r] rescan  [c/Esc] back",
                ]
                return rows, details

            if self.inspecting_tray_slug:
                try:
                    info = self.controller.inspect_tray_item(self.inspecting_tray_slug)
                except ValueError:
                    self.inspecting_tray_slug = None
                else:
                    it = info.item
                    rows.append((f"=== Tray Item Inspector: {it.name} ({it.slug}) ===", curses.A_BOLD))
                    rows.append(
                        (
                            f"  Type:       {info.kind or 'Tray Item'} | Mode: {it.deploy_mode}"
                            + (" | Companion CC" if it.has_companion_mods else ""),
                            0,
                        )
                    )
                    if info.creator:
                        rows.append((f"  Creator:    {info.creator}", 0))
                    if info.description:
                        rows.append((f"  Desc:       {info.description}", 0))
                    rows.append((f"  Tray Dir:   {info.tray_dir or '(not detected)'}", curses.A_DIM))
                    if info.staging_dir is not None:
                        rows.append((f"  Staging:    {info.staging_dir}", curses.A_DIM))
                    rows.append((f"  Installed:  {it.installed_at[:19].replace('T', ' ')} UTC", curses.A_DIM))
                    rows.append(
                        (
                            f"  Files ({len(info.files)}, {format_size_bytes(info.total_size_bytes)}):",
                            curses.A_BOLD,
                        )
                    )
                    for f in info.files:
                        rows.append(
                            (
                                f"    [{f.file_ext:10.10s}] {f.filename} ({format_size_bytes(f.size_bytes)}) "
                                f"[{f.status_label}]",
                                0 if f.deployed_exists else curses.A_DIM,
                            )
                        )
                    details = [
                        f"Inspecting Tray item {it.slug} — press [v], [Esc], or [Enter] to return to Tray list.",
                        "Keys: [T] open Tray folder in file manager",
                    ]
                    return rows, details

            items = self.controller.list_tray_items(search=self.tray_search_query)
            tray_path = str(self.controller.tray_dir) if self.controller.tray_dir else "(not detected)"
            for item in items:
                cc_tag = " [CC]" if item.has_companion_mods else ""
                line = (
                    f"{item.slug:24.24s} {item.deploy_mode:9.9s} "
                    f"{len(item.files):3d}f  {item.name}{cc_tag}"
                )
                rows.append((line, 0))
            if not rows:
                rows.append(
                    (
                        "(No Tray items tracked — press 's' to scan existing Tray/ or 'a' to add archive/folder)",
                        curses.A_DIM,
                    )
                )
            elif self.selected < len(items):
                cur = items[self.selected]
                preview = ", ".join(cur.files[:5])
                if len(cur.files) > 5:
                    preview += f", +{len(cur.files) - 5} more"
                details = [
                    f"Tray Item: {cur.name} ({cur.slug}) | Mode: {cur.deploy_mode} | Files: {preview}",
                    f"Tray folder: {tray_path}",
                ]
            if not details:
                details = [f"Tray folder: {tray_path}"]

        elif self.tab == 2:  # Doctor (or Duplicate Finder overlay)
            if self.showing_duplicates:
                if self.cached_duplicates is None:
                    self.cached_duplicates = self.controller.scan_duplicates()
                dup = self.cached_duplicates
                for grp in dup.exact_groups:
                    rows.append(
                        (
                            f"[EXACT] sha:{grp.key[:10]} ({len(grp.entries)} copies, "
                            f"{format_size_bytes(grp.reclaimable_bytes)} reclaimable)",
                            curses.A_BOLD,
                        )
                    )
                    for e in grp.entries:
                        tag = "KEEP" if e.recommended_keep else "DUP "
                        rows.append(
                            (
                                f"  [{tag}] {e.rel_path} ({format_size_bytes(e.size_bytes)}, "
                                f"{e.owner_slug or 'unmanaged'})",
                                0 if e.recommended_keep else curses.A_DIM,
                            )
                        )
                for grp in dup.filename_groups:
                    rows.append((f"[NAME ] {grp.key} ({len(grp.entries)} versions)", curses.A_BOLD))
                    for e in grp.entries:
                        tag = "KEEP" if e.recommended_keep else "ALT "
                        rows.append(
                            (
                                f"  [{tag}] {e.rel_path} ({format_size_bytes(e.size_bytes)}, "
                                f"{e.owner_slug or 'unmanaged'})",
                                0,
                            )
                        )
                if not rows:
                    rows.append(
                        (f"[OK] No duplicate files found across {dup.scanned_files} mod file(s).", 0)
                    )
                details = [
                    f"Duplicate Finder: {len(dup.exact_groups)} exact group(s) "
                    f"({format_size_bytes(dup.total_reclaimable_bytes)} reclaimable), "
                    f"{len(dup.filename_groups)} same-filename collision(s).",
                    "Keys: [D] move recommended exact duplicates to Trash  [r] rescan  [d/Esc] back to Doctor",
                ]
                return rows, details

            if self.showing_health_scan:
                if self.cached_health_scan is None:
                    self.cached_health_scan = self.controller.scan_mod_health()
                hs = self.cached_health_scan
                for issue in hs.issues:
                    tag = "[ERR ]" if issue.severity == "error" else "[WARN]"
                    owner = issue.owner_slug or "unmanaged"
                    rows.append(
                        (
                            f"{tag} {issue.badge_label:18.18s} | {owner:15.15s} | {issue.rel_path}",
                            curses.A_BOLD if issue.severity == "error" else 0,
                        )
                    )
                if not rows:
                    rows.append(
                        (
                            f"[OK] Scanned {hs.scanned_packages} .package & {hs.scanned_scripts} .ts4script: 0 broken/wrong-game files.",
                            0,
                        )
                    )
                cur_detail = (
                    hs.issues[self.selected].detail
                    if hs.issues and 0 <= self.selected < len(hs.issues)
                    else f"{hs.error_count} error(s), {hs.warning_count} warning(s)."
                )
                details = [
                    f"Broken CC & Wrong-Game Scanner: {cur_detail}",
                    "Keys: [D] move broken error files to Trash  [r] rescan  [b/Esc] back to Doctor",
                ]
                return rows, details

            if self.showing_cas_fix:
                if self.cached_cas_fix is None:
                    self.cached_cas_fix = self.controller.inspect_cas_cc()
                cf = self.cached_cas_fix
                for pkg in cf.cas_packages:
                    bt = ", ".join(pkg.body_types[:2]) or "-"
                    rows.append(
                        (
                            f"[CAS] {pkg.rel_path:28.28s} | {pkg.casp_count} CASP ({pkg.random_enabled_count} random) | {bt}",
                            curses.A_BOLD if pkg.random_enabled_count > 0 else 0,
                        )
                    )
                if not rows:
                    rows.append((f"[OK] No CASP .package files found in {cf.scanned_packages} scanned.", 0))
                cur_det = (
                    f"Swatches: {' '.join(cf.cas_packages[self.selected].swatch_colors[:6]) or '-'}"
                    if cf.cas_packages and 0 <= self.selected < len(cf.cas_packages)
                    else f"{len(cf.cas_packages)} CAS packages, {cf.total_random_enabled} random-enabled CASPs."
                )
                details = [
                    f"CAS CC Batch Fixer (Sims 4 Studio-lite): {cur_det}",
                    "Keys: [F] Disallow for Random (auto-backup)  [R] Restore latest backup  [r] rescan  [C/Esc] back",
                ]
                return rows, details

            if self.showing_compat:
                if self.cached_compat is None:
                    self.cached_compat = self.controller.check_compat(refresh=False)
                cre = self.cached_compat
                for cm in cre.matches:
                    state = "ON " if cm.mod_enabled else "OFF"
                    ver = f" ({cm.installed_version or '?'} -> {cm.fixed_version})" if cm.fixed_version else ""
                    rows.append(
                        (
                            f"[{cm.badge_label:10.10s}] {state} {cm.mod_slug:18.18s} | {cm.mod_name}{ver}",
                            curses.A_BOLD if cm.status == "broken" else 0,
                        )
                    )
                if not rows:
                    msg = (
                        "No cached compatibility feed yet. Configure a feed URL in Settings or press [r] to refresh."
                        if cre.total_feed_entries == 0
                        else f"[OK] {cre.total_feed_entries} feed entries checked: 0 mod matches."
                    )
                    rows.append((msg, 0))
                cur_det = (
                    (cre.matches[self.selected].notes or cre.matches[self.selected].version_note or "")
                    if cre.matches and 0 <= self.selected < len(cre.matches)
                    else f"{cre.broken_count} broken, {cre.needs_update_count} needs update, {cre.compatible_count} compatible."
                )
                details = [
                    f"Patch Compatibility Checker: {cur_det}",
                    "Keys: [D] disable broken mods  [r] refresh feed  [K/Esc] back to Doctor",
                ]
                return rows, details

            if self.showing_security_scan:
                if self.cached_security_scan is None:
                    self.cached_security_scan = self.controller.scan_security()
                sec = self.cached_security_scan
                for sf in sec.findings:
                    tag = (
                        "[CRIT]"
                        if sf.severity == "critical"
                        else ("[WARN]" if sf.severity == "warning" else "[INFO]")
                    )
                    owner = sf.owner_slug or "unmanaged"
                    loc = f"{sf.relative_path}::{sf.member_path}" if sf.member_path else sf.relative_path
                    rows.append(
                        (
                            f"{tag} {owner:15.15s} | {sf.title} ({loc})",
                            curses.A_BOLD if sf.severity == "critical" else 0,
                        )
                    )
                if not rows:
                    rows.append(
                        (
                            f"[OK] Scanned {sec.scanned_files} file(s) & {sec.scanned_scripts} .ts4script(s): 0 security threats detected.",
                            0,
                        )
                    )
                cur_det = (
                    sec.findings[self.selected].details
                    if sec.findings and 0 <= self.selected < len(sec.findings)
                    else f"{sec.critical_count} critical, {sec.warning_count} warning(s)."
                )
                details = [
                    f"3-Layer Security Scanner: {cur_det}",
                    "Keys: [D] quarantine critical (disable/Trash)  [r] rescan  [s/Esc] back to Doctor",
                ]
                return rows, details

            if self.showing_cas_check:
                if self.cached_cas_check is None:
                    self.cached_cas_check = self.controller.scan_cas_cc()
                cc_rep = self.cached_cas_check
                for issue in cc_rep.issues:
                    tag = "[MESH]" if issue.code == "MISSING_CAS_MESH" else "[PACK]"
                    owner = issue.owner_slug or "unmanaged"
                    rows.append(
                        (
                            f"{tag} {owner:18.18s} | {issue.rel_path} — {issue.title}",
                            curses.A_BOLD if issue.severity == "error" else 0,
                        )
                    )
                if not rows:
                    rows.append(
                        (
                            f"[OK] Scanned {cc_rep.scanned_casps} CASP part(s) across {cc_rep.scanned_packages} .package(s): 0 missing meshes or pack warnings.",
                            0,
                        )
                    )
                cur_det = (
                    cc_rep.issues[self.selected].detail
                    if cc_rep.issues and 0 <= self.selected < len(cc_rep.issues)
                    else f"{cc_rep.missing_mesh_count} missing mesh(es), {cc_rep.pack_warning_count} pack warning(s)."
                )
                details = [
                    f"CAS CC Check: {cur_det}",
                    "Keys: [f/Enter] quick-fix disabled mesh mod / pack  [r] rescan  [c/Esc] back to Doctor",
                ]
                return rows, details

            if self.showing_poly_scan:
                if self.cached_poly_scan is None:
                    self.cached_poly_scan = self.controller.scan_high_poly(include_all=True)
                ps = self.cached_poly_scan
                for item in ps.items:
                    tag = {"high": "[HIGH]", "warning": "[WARN]", "ok": "[ OK ]"}[item.severity]
                    owner = item.owner or "unmanaged"
                    rows.append(
                        (
                            f"{tag} {item.max_lod_polys:>8,} tris | {item.mesh_kind:13s} | "
                            f"{owner:16.16s} | {item.rel_path}",
                            curses.A_BOLD if item.severity != "ok" else 0,
                        )
                    )
                if not rows:
                    rows.append(
                        (f"[OK] No GEOM/MLOD mesh packages found across {ps.scanned_packages} .package file(s).", 0)
                    )
                details = [
                    f"Poly Scanner (threshold {ps.threshold:,}): {ps.mesh_packages} mesh pkg(s), "
                    f"{ps.high_count} high, {ps.warning_count} warning.",
                    "Keys: [r] rescan meshes  [p/Esc] back to Doctor",
                ]
                return rows, details

            if self.cached_doctor is None:
                self.cached_doctor = self.controller.run_doctor()
            doc = self.cached_doctor
            for f in doc.findings:
                tag = f"[{f.severity.upper():5s}]"
                rows.append((f"{tag} {f.title}", curses.A_BOLD if f.severity == "error" else 0))
            if doc.findings and self.selected < len(doc.findings):
                cur = doc.findings[self.selected]
                details = [cur.detail or "", f"Hint: {cur.hint}" if cur.hint else ""]
            details.append("Keys: [r] re-run doctor  [F] fix cache & Resource.cfg")

        elif self.tab == 3:  # DBPF Conflicts (or Load-Order Priorities overlay)
            if self.showing_priorities:
                rules = self.controller.list_priority_rules(include_default=True)
                synced = self.controller.is_priority_synced()
                for entry in rules:
                    st = "ON " if entry.enabled else "OFF"
                    rows.append(
                        (
                            f"P{entry.priority:<4d} [{st}] {entry.slug:24.24s} ({len(entry.package_files)} .package)  {entry.name}",
                            curses.A_BOLD if entry.priority != 500 else 0,
                        )
                    )
                if not rows:
                    rows.append(("(No mods installed yet.)", curses.A_DIM))
                details = [
                    f"Load-Order Priorities (higher overrides lower; default 500) — Resource.cfg: {'SYNCED' if synced else 'OUT OF SYNC'}",
                    "Keys: [+] raise +100  [-] lower -100  [0] reset to 500  [S] sync Resource.cfg  [P/Esc] back",
                ]
                return rows, details

            if self.cached_conflicts is None:
                self.cached_conflicts = self.controller.scan_conflicts()
            rep = self.cached_conflicts
            for pair in rep.conflicts:
                tag = "[RES ]" if pair.resolved_by_priority else ("[HIGH]" if pair.severity == "high" else "[MED ]")
                oa = pair.owner_a or "unmanaged"
                ob = pair.owner_b or "unmanaged"
                rows.append(
                    (
                        f"{tag} {oa}(P{pair.priority_a}) <-> {ob}(P{pair.priority_b}): {pair.shared_count} shared",
                        curses.A_BOLD if (not pair.resolved_by_priority and pair.severity == "high") else 0,
                    )
                )
            for cp in rep.corrupt_packages:
                rows.append((f"[ERR ] Corrupt .package: {cp.rel_path} ({cp.error})", curses.A_BOLD))
            if not rows:
                rows.append((f"[OK] No DBPF conflicts across {rep.scanned_packages} .package file(s).", 0))
            elif self.selected < len(rep.conflicts):
                p = rep.conflicts[self.selected]
                types = ", ".join(f"{cnt}x {t}" for t, cnt in p.type_breakdown.items())
                details = [
                    f"Files: {p.file_a}  <->  {p.file_b}",
                    f"Load Order: {p.resolution_reason} | Types: {types}",
                ]
            details.append("Keys: [a] make Mod A win  [b] make Mod B win  [P] priority rules  [r] rescan")

        elif self.tab == 4:  # Logs
            if not self.log_entries:
                self.log_entries = self.controller.list_log_files()
                self.active_log_index = 0
            if self.cached_log is None:
                if self.log_entries and 0 <= self.active_log_index < len(self.log_entries):
                    self.cached_log = self.controller.inspect_log(
                        self.log_entries[self.active_log_index].path
                    )
                else:
                    self.cached_log = self.controller.inspect_latest_log()
            log_res = self.cached_log
            if log_res is None:
                rows.append(("[OK] No lastException/lastUIException logs found.", 0))
            else:
                idx_tag = (
                    f"[{self.active_log_index + 1}/{len(self.log_entries)}] "
                    if self.log_entries
                    else ""
                )
                rows.append(
                    (
                        f"{idx_tag}Log: {log_res.log_file.name} ({log_res.total_reports} report(s))",
                        curses.A_BOLD,
                    )
                )
                for m in log_res.suspected_mods:
                    rows.append((f"  [SUSPECT] {m.slug} via {m.evidence} ({m.matched_by})", curses.A_BOLD))
                for rep in log_res.reports:
                    rows.append((f"  Report #{rep.index}: {rep.exception_summary}", 0))
                    for fr in rep.mod_frames[-3:]:
                        rows.append((f"    -> {fr.file_path}:{fr.line}", curses.A_DIM))
            details = [
                f"Discovered {len(self.log_entries)} log file(s) — [n]/[p] switch log  [f] open custom file  [r] refresh  [C] clear"
            ]

        elif self.tab == 5:  # Profiles & Bisect & Lockfile (or Pack Disabler overlay)
            if self.showing_packs:
                pack_items = self.controller.list_packs()
                for pack, is_dis in pack_items:
                    badge = "[OFF]" if is_dis else "[ON ]"
                    rows.append(
                        (
                            f"{badge} {pack.code:5s}  {pack.kind:11s}  {pack.name}",
                            curses.A_BOLD if is_dis else 0,
                        )
                    )
                flag = self.controller.get_disable_packs_flag()
                details = [
                    f"Steam Launch Options: {flag or '(no packs disabled)'}",
                    "Keys: [Space/Enter] toggle pack disabled  [c] enable all packs  [P/Esc] back to Profiles",
                ]
                return rows, details

            if self.showing_saves:
                slots = self.controller.list_save_slots()
                backups = self.controller.list_save_backups()
                for b in backups:
                    rows.append(
                        (
                            f"{b.created_at[:19].replace('T', ' ')}  {b.slot_count:2d}sl ({b.file_count:3d}f) "
                            f"{format_size_bytes(b.archive_size_bytes):>8s}  {b.label}",
                            0,
                        )
                    )
                if not rows:
                    rows.append(("(No save backups yet — press 'b' to create a snapshot of The Sims 4/saves/)", curses.A_DIM))
                details = [
                    f"Live Saves ({self.controller.saves_dir or 'not detected'}): {len(slots)} slot(s)",
                    "Keys: [b] backup now  [Enter/R] restore (auto safety backup)  [d] delete  [o] open folder  [S/Esc] back",
                ]
                return rows, details

            profiles = self.controller.list_profiles()
            bisect = self.controller.bisect_status()
            if bisect is not None:
                if bisect.culprit:
                    details.append(
                        f"BISECT CULPRIT FOUND: {bisect.culprit} — press [R] to reset & disable culprit"
                    )
                else:
                    details.append(
                        f"BISECT ACTIVE: step {bisect.step}, {len(bisect.suspects)} suspects left — "
                        "[g] good  [b] bad  [R] reset"
                    )
            else:
                details.append("Bisect idle — press [B] to start 50/50 bisect (keeps 'library' mods enabled)")
            details.append(
                "Profiles/Presets: [Enter] use  [p] play preset  [e] edit save/packs  [s] save  [v] vanilla  [d] delete  [E] export  [L] restore"
            )

            for prof in profiles:
                badges = prof.preset_badges()
                meta = " · ".join(badges)
                tail = f"  [{meta}]" if meta else ""
                desc = f"  {prof.description}" if prof.description else ""
                rows.append(
                    (
                        f"Profile: {prof.name:18.18s} ({len(prof.enabled_mods)} mods){tail}{desc}",
                        0,
                    )
                )
            if not rows:
                rows.append(("(No saved profiles — press 's' to save current loadout or 'L' to restore lockfile)", curses.A_DIM))

        elif self.tab == 6:  # Settings
            vals = self._settings_values_map()
            for key, label in SETTINGS_FIELDS:
                rows.append((f"{label:28.28s} : {vals[key]}", 0))
            details = [
                f"Config file: {self.controller.paths.config_file}",
                "Keys: [Enter/Space] edit or cycle  [D] auto-detect Mods & Tray  [t] test API  [w] probe website URL",
            ]
            if self.cached_api_diag:
                details.append(self.cached_api_diag)

        elif self.tab == 7:  # Trash & Recovery
            items = self.controller.list_trash_items()
            total_bytes = sum(i.size_bytes for i in items)
            for item in items:
                line = (
                    f"[{item.kind.upper():4s}] {item.slug:22.22s} {item.version:12.12s} "
                    f"{item.file_count:3d}f {format_size_bytes(item.size_bytes):>8s}  {item.deleted_at[:19]}"
                )
                rows.append((line, 0))
            if not rows:
                rows.append(("(Trash is empty — removed mods & Tray items appear here for recovery)", curses.A_DIM))
            elif self.selected < len(items):
                cur = items[self.selected]
                details = [
                    f"Trash ID: {cur.trash_id} | Name: {cur.name} | Was enabled: {cur.was_enabled}",
                    f"Total in Trash: {len(items)} item(s) ({format_size_bytes(total_bytes)}) — [Enter/R] restore  [d] purge  [E] empty",
                ]
            if not details:
                details = [f"Trash folder: {self.controller.paths.trash_dir}"]

        return rows, [d for d in details if d]

    def _switch_tab(self, new_tab: int) -> None:
        self.tab = new_tab % len(TABS)
        self.showing_help = False
        self.showing_updates = False
        self.showing_bundles = False
        self.showing_insights = False
        self.inspecting_slug = None
        self.inspecting_tray_slug = None
        self.inspecting_tray_cc_slug = None
        self.cached_tray_cc = None
        self.selected = 0
        self.scroll = 0
        self.status_message = (
            f"Tab {self.tab + 1} of {len(TABS)}: {TABS[self.tab].split(':', 1)[-1]}"
        )

    def _handle_navigation_key(
        self, ch: int, *, list_len: int, list_height: int
    ) -> bool:
        """Handle global tab-switching (1-8, Tab/Shift+Tab, h/l, Left/Right) and list navigation."""
        if ord("1") <= ch <= ord(str(len(TABS))):
            self._switch_tab(ch - ord("1"))
            return True
        if ch in (9, ord("l"), curses.KEY_RIGHT):
            self._switch_tab(self.tab + 1)
            return True
        if ch in (curses.KEY_BTAB, ord("h"), curses.KEY_LEFT):
            self._switch_tab(self.tab - 1)
            return True
        if ch in (curses.KEY_UP, ord("k")):
            self.selected = max(0, self.selected - 1)
            return True
        if ch in (curses.KEY_DOWN, ord("j")):
            self.selected = min(max(0, list_len - 1), self.selected + 1)
            return True
        if ch == curses.KEY_HOME:
            self.selected = 0
            return True
        if ch == curses.KEY_END:
            self.selected = max(0, list_len - 1)
            return True
        if ch == curses.KEY_PPAGE:
            self.selected = max(0, self.selected - list_height)
            return True
        if ch == curses.KEY_NPAGE:
            self.selected = min(max(0, list_len - 1), self.selected + list_height)
            return True
        return False

    def run(self, stdscr: Any) -> int:
        try:
            curses.curs_set(1 if self.screen_reader_mode else 0)
        except curses.error:
            pass
        stdscr.keypad(True)
        if curses.has_colors():
            curses.use_default_colors()

        while True:
            stdscr.erase()
            max_y, max_x = stdscr.getmaxyx()
            summary = self.controller.summary()

            # Header
            mods_label = str(summary.mods_dir) if summary.mods_dir else "(no Mods/ detected)"
            gv = self.controller.check_game_version()
            gv_tag = ""
            if gv.updated_since_last_seen and gv.current_version:
                gv_tag = f" | [PATCH {gv.last_seen_version}->{gv.current_version}! Tab6:X]"
            elif gv.current_version:
                gv_tag = f" | Sims4 {gv.current_version}"
            header = f" {__app_name__} {__version__} | {summary.enabled_mods}/{summary.total_mods} enabled{gv_tag} | {mods_label}"
            _safe_addstr(stdscr, 0, 0, header.ljust(max_x), curses.A_REVERSE)

            # Tab bar
            x = 1
            for idx, title in enumerate(TABS):
                attr = curses.A_REVERSE | curses.A_BOLD if idx == self.tab else curses.A_DIM
                _safe_addstr(stdscr, 1, x, f" {title} ", attr)
                x += len(title) + 3
            if self.tab == 0 and (self.search_query or self.category_filter != "all"):
                filt = (
                    f" [cat:{self.category_filter}"
                    + (f" search:{self.search_query}" if self.search_query else "")
                    + "]"
                )
                _safe_addstr(stdscr, 1, x, filt, curses.A_BOLD)
            elif self.tab == 1 and self.tray_search_query:
                _safe_addstr(stdscr, 1, x, f" [search:{self.tray_search_query}]", curses.A_BOLD)

            try:
                rows, details = self._build_rows_for_current_tab()
            except Exception as exc:
                rows = [(f"Error: {exc}", curses.A_BOLD)]
                details = []

            if rows:
                self.selected = max(0, min(self.selected, len(rows) - 1))
            else:
                self.selected = 0

            detail_height = min(4, len(details) + 1)
            list_top = 3
            list_height = max(1, max_y - list_top - detail_height - 2)

            if self.selected < self.scroll:
                self.scroll = self.selected
            elif self.selected >= self.scroll + list_height:
                self.scroll = self.selected - list_height + 1

            cursor_y = list_top
            for row_idx in range(list_height):
                item_idx = self.scroll + row_idx
                if item_idx >= len(rows):
                    break
                text, base_attr = rows[item_idx]
                attr = curses.A_REVERSE if item_idx == self.selected else base_attr
                _safe_addstr(stdscr, list_top + row_idx, 1, text, attr)
                if item_idx == self.selected:
                    cursor_y = list_top + row_idx

            # Detail footer box
            sep_y = max_y - detail_height - 2
            if sep_y > list_top:
                _safe_addstr(stdscr, sep_y, 0, "-" * max(0, max_x - 1), curses.A_DIM)
                for idx, line in enumerate(details[: max(0, detail_height - 1)]):
                    _safe_addstr(stdscr, sep_y + 1 + idx, 1, line)

            # Key hints & status bar
            _safe_addstr(stdscr, max_y - 2, 0, self._tab_hints(), curses.A_DIM)
            _safe_addstr(
                stdscr,
                max_y - 1,
                0,
                f" {self.status_message}".ljust(max(1, max_x - 1)),
                curses.A_REVERSE,
            )
            # Park physical cursor on the focused row so Orca/Speakup/BRLTTY follow selection.
            try:
                stdscr.move(max(0, min(cursor_y, max_y - 1)), 1 if max_x > 1 else 0)
            except curses.error:
                pass
            stdscr.refresh()

            ch = stdscr.getch()
            if ch in (ord("q"), ord("Q")):
                return 0
            if ch in (ord("?"), curses.KEY_F1):
                self.showing_help = not self.showing_help
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    "Opened Keyboard Shortcuts & Accessibility Help (press ? or Esc to close)."
                    if self.showing_help
                    else f"Closed help — returned to {TABS[self.tab]}."
                )
                continue
            if self.showing_help and ch == 27:
                self.showing_help = False
                self.selected = 0
                self.scroll = 0
                self.status_message = f"Closed help — returned to {TABS[self.tab]}."
                continue
            if self._handle_navigation_key(ch, list_len=len(rows), list_height=list_height):
                continue
            if self.showing_help:
                continue

            try:
                self._handle_action(stdscr, ch)
            except Exception as exc:
                self.status_message = f"Error: {exc}"

    def _handle_action(self, stdscr: Any, ch: int) -> None:
        if ch in (ord("?"), curses.KEY_F1):
            self.showing_help = not self.showing_help
            self.selected = 0
            self.scroll = 0
            self.status_message = (
                "Opened Keyboard Shortcuts & Accessibility Help."
                if self.showing_help
                else f"Closed help — returned to {TABS[self.tab]}."
            )
            return
        if self.showing_help:
            if ch == 27:
                self.showing_help = False
                self.selected = 0
                self.scroll = 0
                self.status_message = f"Closed help — returned to {TABS[self.tab]}."
            return
        if ch == 12:  # Ctrl+L (Vim <C-l>: clear search filter & redraw screen)
            cleared = False
            if self.tab == 0 and (self.search_query or self.category_filter != "all"):
                self.search_query = ""
                self.category_filter = "all"
                self.selected = 0
                self.scroll = 0
                cleared = True
            elif self.tab == 1 and self.tray_search_query:
                self.tray_search_query = ""
                self.selected = 0
                self.scroll = 0
                cleared = True
            if stdscr is not None:
                try:
                    stdscr.clear()
                except curses.error:
                    pass
            self.status_message = "Cleared filter." if cleared else "Redrew screen."
            return
        if ch == ord("r"):
            self.cached_doctor = None
            self.cached_duplicates = None
            self.cached_poly_scan = None
            self.cached_health_scan = None
            self.cached_cas_check = None
            self.cached_conflicts = None
            self.cached_log = None
            self.cached_tray_cc = None
            self.log_entries = []
            if self.tab == 0 and self.showing_updates:
                self.cached_update_checks = self.controller.check_updates(include_changelogs=True)
                self.status_message = "Re-checked remote updates & changelogs."
            else:
                self.status_message = "Refreshed."
            return
        if ch == ord("x"):
            res = self.controller.clear_cache(include_logs=False)
            self.status_message = f"Cleared {len(res.removed_files)} cache file(s)."
            return
        if ch == ord("O"):
            _, msg = self.controller.open_mods_folder()
            self.status_message = msg
            return
        if ch == ord("T"):
            _, msg = self.controller.open_tray_folder()
            self.status_message = msg
            return
        if ch == ord("G"):
            flag = self.controller.get_disable_packs_flag()
            flag_note = f" with {flag}" if flag else ""
            confirm = self._prompt_line(
                stdscr, f"Launch The Sims 4 via Steam{flag_note} (auto-clears stale cache)? [y/N]: "
            )
            if confirm and confirm.strip().lower() in {"y", "yes"}:
                res = self.controller.launch_game(clear_stale_cache=True, apply_disabled_packs=True)
                self.status_message = res.message
            return

        if self.tab == 0:  # Mods
            if self.inspecting_slug:
                if ch in (ord("v"), 27, 10, 13, curses.KEY_ENTER, curses.KEY_BACKSPACE, 127, 8):
                    self.inspecting_slug = None
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Mod File Inspector."
                elif ch == ord("s"):
                    _, msg = self.controller.open_mod_staging_folder(self.inspecting_slug)
                    self.status_message = msg
                elif ch == ord("o"):
                    _, msg = self.controller.open_mod_page(self.inspecting_slug)
                    self.status_message = msg
                elif ch == ord("a"):
                    _, msg = self.controller.open_mod_page(self.inspecting_slug, alt="__FIRST__")
                    self.status_message = msg
                elif ch == ord("R"):
                    res = self.controller.rollback_mod(self.inspecting_slug)
                    self.status_message = (
                        f"Rolled back {res.mod.slug!r} "
                        f"({res.previous_version or '-'} -> {res.mod.version})."
                    )
                return

            if self.showing_insights:
                if ch in (ord("I"), 27):
                    self.showing_insights = False
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Library Insights."
                elif ch == ord("r"):
                    self.cached_insights = self.controller.get_library_insights(
                        top_n=12, include_doctor=True
                    )
                    self.status_message = (
                        f"Refreshed Library Insights: {self.cached_insights.health_score}/100 "
                        f"({self.cached_insights.health_grade})."
                    )
                return

            if self.showing_updates:
                if ch in (ord("u"), 27):
                    self.showing_updates = False
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Updates & Changelogs view."
                    return
                if ch == ord("U"):
                    ans = self._prompt_line(stdscr, "Open browser for manual updates too? [y/N]: ")
                    if ans is None:
                        return
                    open_manual = ans.strip().lower() in {"y", "yes"}
                    items = self.controller.apply_updates(open_manual=open_manual)
                    upd = sum(1 for i in items if i.status in {"updated", "updated-from-downloads"})
                    opened = sum(1 for i in items if i.status == "manual-opened")
                    self.showing_updates = False
                    self.cached_update_checks = []
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = (
                        f"Applied {upd} update(s); opened {opened} manual page(s) in browser."
                    )
                    return
                return

            if self.showing_bundles:
                bundles = self.controller.list_cc_bundles()
                if ch in (ord("B"), 27):
                    self.showing_bundles = False
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Reversible CC Bundler."
                    return
                if ch == ord("n"):
                    bname = self._prompt_line(stdscr, "New CC Bundle name: ")
                    if not bname or not bname.strip():
                        return
                    raw_members = self._prompt_line(
                        stdscr, "Member slugs (comma-separated) or 'cat:<category>': "
                    )
                    if not raw_members or not raw_members.strip():
                        return
                    tok = raw_members.strip()
                    if tok.lower().startswith("cat:"):
                        cat = tok.split(":", 1)[1].strip().lower()
                        slugs = [
                            m.slug
                            for m in self.controller.list_bundle_eligible_mods()
                            if cat in m.categories
                        ]
                    else:
                        slugs = [s.strip() for s in tok.split(",") if s.strip()]
                    res = self.controller.create_cc_bundle(bname.strip(), slugs)
                    self.status_message = (
                        f"Created CC bundle '{res.manifest.name}' ({len(res.manifest.member_slugs)} mods, "
                        f"{res.manifest.resource_count:,} resources)."
                    )
                    return
                if ch == ord("R") and bundles and self.selected < len(bundles):
                    bm = bundles[self.selected]
                    res = self.controller.rebuild_cc_bundle(bm.bundle_slug)
                    self.status_message = (
                        f"Rebuilt CC bundle '{res.manifest.name}' ({res.manifest.resource_count:,} resources)."
                    )
                    return
                if ch in (ord("u"), ord("d")) and bundles and self.selected < len(bundles):
                    bm = bundles[self.selected]
                    confirm = self._prompt_line(
                        stdscr, f"Unmerge CC bundle '{bm.bundle_slug}' and restore individual mods? [y/N]: "
                    )
                    if confirm and confirm.strip().lower() in {"y", "yes"}:
                        res = self.controller.unmerge_cc_bundle(bm.bundle_slug)
                        self.status_message = (
                            f"Unmerged '{res.bundle_slug}': restored {len(res.restored_enabled_members)} mod(s)."
                        )
                    return
                return

            mods = self.controller.list_mods(
                search=self.search_query,
                category=self.category_filter,
            )
            visible_slugs = [m.slug for m in mods]
            self.marked_mod_slugs &= set(visible_slugs)
            if ch == ord("m") and mods and self.selected < len(mods):
                s = mods[self.selected].slug
                if s in self.marked_mod_slugs:
                    self.marked_mod_slugs.discard(s)
                    self.status_message = f"Unmarked {s} ({len(self.marked_mod_slugs)} marked)."
                else:
                    self.marked_mod_slugs.add(s)
                    self.status_message = f"Marked {s} ({len(self.marked_mod_slugs)} marked)."
                return
            if ch == ord("*") and mods:
                if len(self.marked_mod_slugs) == len(visible_slugs):
                    self.marked_mod_slugs.clear()
                    self.status_message = "Cleared all marked mods."
                else:
                    self.marked_mod_slugs = set(visible_slugs)
                    self.status_message = f"Marked all {len(self.marked_mod_slugs)} visible mod(s)."
                return
            if ch == 27:
                if self.marked_mod_slugs:
                    self.marked_mod_slugs.clear()
                    self.status_message = "Cleared marked mods."
                    return
                if self.search_query:
                    self.search_query = ""
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Cleared search filter."
                    return
                if self.category_filter != "all":
                    self.category_filter = "all"
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Reset category filter to all."
                    return
            if ch in (ord(" "), 10, 13, curses.KEY_ENTER) and mods and self.selected < len(mods):
                if self.marked_mod_slugs:
                    batch_slugs = [s for s in visible_slugs if s in self.marked_mod_slugs]
                    res = self.controller.batch_toggle_mods(batch_slugs, cascade_dependents=True)
                    verb = "Enabled" if res.action == "enable" else "Disabled"
                    msg = f"{verb} {len(res.succeeded)} marked mod(s)."
                    if res.warnings:
                        msg += " " + "; ".join(res.warnings)
                    self.status_message = msg
                else:
                    mod, _ = self.controller.toggle_mod(
                        mods[self.selected].slug, cascade_dependents=True
                    )
                    msg = f"{'Enabled' if mod.enabled else 'Disabled'} {mod.slug}."
                    if self.controller.last_dependency_warning:
                        msg += f" {self.controller.last_dependency_warning}"
                    self.status_message = msg
            elif ch == ord("v") and mods and self.selected < len(mods):
                self.inspecting_slug = mods[self.selected].slug
                self.selected = 0
                self.scroll = 0
                self.status_message = f"Inspecting {self.inspecting_slug}..."
            elif ch == ord("I"):
                self.cached_insights = self.controller.get_library_insights(
                    top_n=12, include_doctor=True
                )
                self.showing_insights = True
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    f"Library Insights: {self.cached_insights.health_score}/100 "
                    f"({self.cached_insights.health_grade}), "
                    f"{format_size_bytes(self.cached_insights.total_storage_bytes)} total."
                )
            elif ch == ord("A"):
                raw = self._prompt_line(stdscr, "Path to mod archive/file/folder: ")
                if raw and raw.strip():
                    rep = self.controller.add_mod(Path(raw.strip()).expanduser())
                    self.status_message = f"Added {rep.mod.slug} ({len(rep.mod.files)} file(s))."
            elif ch == ord("S"):
                self._search_and_install_remote(stdscr)
            elif ch == ord("e"):
                self._edit_selected_mod(stdscr, mods)
            elif ch == ord("c"):
                if self.marked_mod_slugs:
                    batch_slugs = [s for s in visible_slugs if s in self.marked_mod_slugs]
                    mode_raw = self._prompt_line(
                        stdscr,
                        f"Batch categories for {len(batch_slugs)} marked mod(s) — mode [add/replace/remove]: ",
                        "add",
                    )
                    if mode_raw is None:
                        return
                    mode = mode_raw.strip().lower()
                    if mode not in {"add", "replace", "remove"}:
                        mode = "add"
                    raw_cats = self._prompt_line(stdscr, "Categories (comma-separated): ")
                    if raw_cats is None:
                        return
                    res = self.controller.batch_update_categories(
                        batch_slugs, parse_categories(raw_cats), mode=mode
                    )
                    self.status_message = (
                        f"Updated categories ({mode}) on {len(res.succeeded)} marked mod(s)."
                    )
                else:
                    self._edit_selected_mod_categories(stdscr, mods)
            elif ch == ord("B"):
                if len(self.marked_mod_slugs) >= 2:
                    batch_slugs = [s for s in visible_slugs if s in self.marked_mod_slugs]
                    bname = self._prompt_line(
                        stdscr,
                        f"Bundle {len(batch_slugs)} marked pure-.package CC mod(s) as name: ",
                    )
                    if bname and bname.strip():
                        res = self.controller.create_cc_bundle(bname.strip(), batch_slugs)
                        self.marked_mod_slugs.clear()
                        self.status_message = (
                            f"Created reversible CC bundle '{res.manifest.name}' "
                            f"({res.manifest.source_package_count} .package -> 1, "
                            f"{res.manifest.resource_count:,} resources)."
                        )
                else:
                    self.showing_bundles = True
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Opened Reversible CC Bundler (n=new, R=rebuild, u=unmerge, B/Esc=back)."
            elif ch == ord("p") and self.marked_mod_slugs:
                batch_slugs = [s for s in visible_slugs if s in self.marked_mod_slugs]
                pname = self._prompt_line(
                    stdscr, f"Save {len(batch_slugs)} marked mod(s) into profile name: "
                )
                if pname and pname.strip():
                    prof = self.controller.batch_save_to_profile(
                        batch_slugs, pname.strip(), mode="add"
                    )
                    self.status_message = (
                        f"Saved profile {prof.name!r} ({len(prof.enabled_mods)} mods)."
                    )
            elif ch == ord("d") and mods and self.selected < len(mods):
                if self.marked_mod_slugs:
                    batch_slugs = [s for s in visible_slugs if s in self.marked_mod_slugs]
                    confirm = self._prompt_line(
                        stdscr, f"Move {len(batch_slugs)} marked mod(s) to Trash? [y/N]: "
                    )
                    if confirm and confirm.strip().lower() in {"y", "yes"}:
                        res = self.controller.batch_remove_mods(batch_slugs, permanent=False)
                        self.marked_mod_slugs.clear()
                        self.status_message = (
                            f"Moved {len(res.succeeded)} marked mod(s) to Trash (press 8 to restore)."
                        )
                else:
                    target = mods[self.selected].slug
                    confirm = self._prompt_line(stdscr, f"Move mod {target!r} to Trash? [y/N]: ")
                    if confirm and confirm.strip().lower() in {"y", "yes"}:
                        self.controller.remove_mod(target)
                        self.status_message = f"Moved {target} to Trash (press 8 to restore)."
            elif ch == ord("E"):
                cnt = self.controller.set_all_enabled(True, category=self.category_filter)
                scope = f" in category '{self.category_filter}'" if self.category_filter != "all" else ""
                self.status_message = f"Enabled {cnt} mod(s){scope}."
            elif ch == ord("D"):
                cnt = self.controller.set_all_enabled(False, category=self.category_filter)
                scope = f" in category '{self.category_filter}'" if self.category_filter != "all" else ""
                self.status_message = f"Disabled {cnt} mod(s){scope}."
            elif ch == ord("f"):
                self._cycle_category_filter()
            elif ch == ord("/"):
                q = self._prompt_line(stdscr, "Search mods (name/slug/filename/cat): ", self.search_query)
                if q is not None:
                    self.search_query = q.strip()
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = f"Filter search: {self.search_query or '(cleared)'}"
            elif ch == ord("a"):
                group_loose = self._prompt_line(
                    stdscr,
                    "Group loose CC into one slug (blank = keep separate): ",
                )
                if group_loose is None:
                    return
                raw_cats = self._prompt_line(
                    stdscr,
                    "Default categories for adopted mods (comma-separated, blank = none): ",
                )
                if raw_cats is None:
                    return
                preview = self.controller.adopt(
                    dry_run=True,
                    group_loose=group_loose,
                    categories=raw_cats,
                )
                if not preview.adopted:
                    self.status_message = (
                        f"Adopt preview: 0 new mod(s) found ({len(preview.skipped)} skipped)."
                    )
                    return
                files_cnt = sum(c.file_count for c in preview.adopted)
                confirm = self._prompt_line(
                    stdscr,
                    f"Preview: {len(preview.adopted)} mod(s) ({files_cnt} files), "
                    f"{len(preview.skipped)} skipped. Adopt now? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    rep = self.controller.adopt(
                        dry_run=False,
                        group_loose=group_loose,
                        categories=raw_cats,
                    )
                    self.status_message = (
                        f"Adopted {len(rep.adopted)} mod(s), {len(rep.skipped)} skipped."
                    )
                else:
                    self.status_message = "Adopt cancelled after dry-run preview."
            elif ch == ord("o") and mods and self.selected < len(mods):
                _, msg = self.controller.open_mod_page(mods[self.selected].slug)
                self.status_message = msg
            elif ch == ord("i"):
                imported = self.controller.import_downloads()
                self.status_message = f"Imported {len(imported)} update(s) from ~/Downloads."
            elif ch == ord("M"):
                preview = self.controller.auto_match_curseforge(dry_run=True)
                if not preview.matched:
                    self.status_message = (
                        f"CurseForge fingerprint scan: 0 matches across {preview.scanned_mods} local mod(s) "
                        f"({preview.scanned_files} file(s))."
                    )
                    return
                upd_cnt = sum(1 for m in preview.matched if m.update_available)
                confirm = self._prompt_line(
                    stdscr,
                    f"Matched {len(preview.matched)} mod(s) on CurseForge ({upd_cnt} update(s)). "
                    "Save CurseForge links now? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    live = self.controller.auto_match_curseforge(dry_run=False)
                    self.status_message = (
                        f"Auto-linked {len(live.matched)} mod(s) to CurseForge "
                        f"({len(live.unmatched_slugs)} unmatched)."
                    )
                else:
                    self.status_message = "CurseForge auto-match cancelled after preview."
            elif ch == ord("u"):
                checks = self.controller.check_updates(include_changelogs=True)
                self.cached_update_checks = checks
                updates = [
                    f"{m.slug}->{c.latest_file.display_name}"
                    for m, c, err in checks
                    if c and c.update_available and c.latest_file
                ]
                self.cached_updates = updates
                self.showing_updates = True
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    f"{len(updates)} update(s) available — review changelogs, then press 'U' to apply (u/Esc to close)."
                    if updates
                    else f"Checked {len(checks)} remote mod(s): all up to date (u/Esc to close)."
                )
            elif ch == ord("U"):
                ans = self._prompt_line(stdscr, "Open browser for manual updates too? [y/N]: ")
                if ans is None:
                    return
                open_manual = ans.strip().lower() in {"y", "yes"}
                items = self.controller.apply_updates(open_manual=open_manual)
                upd = sum(1 for i in items if i.status in {"updated", "updated-from-downloads"})
                opened = sum(1 for i in items if i.status == "manual-opened")
                self.status_message = (
                    f"Applied {upd} update(s); opened {opened} manual page(s) in browser."
                )

        elif self.tab == 1:  # Tray
            if self.inspecting_tray_cc_slug:
                if ch in (ord("c"), 27):
                    self.inspecting_tray_cc_slug = None
                    self.cached_tray_cc = None
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Tray CC Inspector."
                    return
                if ch == ord("e"):
                    default_zip = str(Path.home() / f"{self.inspecting_tray_cc_slug}-tray-export.zip")
                    dest = self._prompt_line(stdscr, "Export Tray + CC ZIP path: ", default_zip)
                    if dest and dest.strip():
                        res = self.controller.export_tray_with_cc(
                            self.inspecting_tray_cc_slug,
                            Path(dest.strip()).expanduser(),
                            include_cc=True,
                        )
                        self.status_message = (
                            f"Exported {len(res.tray_files_exported)} Tray + "
                            f"{len(res.cc_files_exported)} CC file(s) -> {res.output_zip}."
                        )
                    return
                if ch == ord("D"):
                    rep = self.cached_tray_cc or self.controller.inspect_tray_cc(self.inspecting_tray_cc_slug)
                    if rep.matched_cc and 0 <= self.selected < len(rep.matched_cc):
                        target_cc = rep.matched_cc[self.selected]
                        confirm = self._prompt_line(
                            stdscr, f"Move CC {target_cc.owner_slug or target_cc.rel_path!r} to Trash? [y/N]: "
                        )
                        if confirm and confirm.strip().lower() in {"y", "yes"}:
                            m_tr, f_tr = self.controller.trash_matched_tray_cc([target_cc])
                            self.cached_tray_cc = self.controller.inspect_tray_cc(self.inspecting_tray_cc_slug)
                            self.status_message = (
                                f"Moved {len(m_tr)} mod(s) & {len(f_tr)} file(s) to recoverable Trash."
                            )
                    return
                return

            if self.inspecting_tray_slug:
                if ch in (ord("v"), 27, 10, 13, curses.KEY_ENTER, curses.KEY_BACKSPACE, 127, 8):
                    self.inspecting_tray_slug = None
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = "Closed Tray Item Inspector."
                elif ch == ord("c"):
                    self.inspecting_tray_cc_slug = self.inspecting_tray_slug
                    self.inspecting_tray_slug = None
                    self.cached_tray_cc = self.controller.inspect_tray_cc(self.inspecting_tray_cc_slug)
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = f"Inspecting CC used by {self.inspecting_tray_cc_slug}..."
                elif ch == ord("e"):
                    slug_exp = self.inspecting_tray_slug
                    default_zip = str(Path.home() / f"{slug_exp}-tray-export.zip")
                    dest = self._prompt_line(stdscr, "Export Tray + CC ZIP path: ", default_zip)
                    if dest and dest.strip():
                        res = self.controller.export_tray_with_cc(
                            slug_exp, Path(dest.strip()).expanduser(), include_cc=True
                        )
                        self.status_message = (
                            f"Exported {len(res.tray_files_exported)} Tray + "
                            f"{len(res.cc_files_exported)} CC file(s) -> {res.output_zip}."
                        )
                return

            items = self.controller.list_tray_items(search=self.tray_search_query)
            if ch == 27 and self.tray_search_query:
                self.tray_search_query = ""
                self.selected = 0
                self.scroll = 0
                self.status_message = "Cleared Tray search filter."
                return
            if ch in (ord("v"), 10, 13, curses.KEY_ENTER) and items and self.selected < len(items):
                self.inspecting_tray_slug = items[self.selected].slug
                self.selected = 0
                self.scroll = 0
                self.status_message = f"Inspecting Tray item {self.inspecting_tray_slug}..."
            elif ch == ord("c") and items and self.selected < len(items):
                self.inspecting_tray_cc_slug = items[self.selected].slug
                self.cached_tray_cc = self.controller.inspect_tray_cc(self.inspecting_tray_cc_slug)
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    f"Tray CC Inspector: {len(self.cached_tray_cc.matched_cc)} matched CC .package(s)."
                )
            elif ch == ord("e") and items and self.selected < len(items):
                slug_exp = items[self.selected].slug
                default_zip = str(Path.home() / f"{slug_exp}-tray-export.zip")
                dest = self._prompt_line(stdscr, "Export Tray + CC ZIP path: ", default_zip)
                if dest and dest.strip():
                    res = self.controller.export_tray_with_cc(
                        slug_exp, Path(dest.strip()).expanduser(), include_cc=True
                    )
                    self.status_message = (
                        f"Exported {len(res.tray_files_exported)} Tray + "
                        f"{len(res.cc_files_exported)} CC file(s) -> {res.output_zip}."
                    )
            elif ch == ord("a"):
                raw = self._prompt_line(stdscr, "Path to Tray archive/file/folder: ")
                if raw and raw.strip():
                    rec, warnings = self.controller.add_tray_item(Path(raw.strip()).expanduser())
                    msg = f"Added Tray item {rec.slug} ({len(rec.files)} file(s))."
                    if warnings:
                        msg += f" {warnings[0]}"
                    self.status_message = msg
            elif ch == ord("s"):
                rep = self.controller.scan_tray()
                pruned_note = f", {len(rep.pruned)} pruned" if rep.pruned else ""
                self.status_message = (
                    f"Scanned Tray/: discovered {len(rep.discovered)} new item(s), "
                    f"{rep.already_tracked} tracked{pruned_note} ({rep.total_items} total)."
                )
            elif ch == ord("d") and items and self.selected < len(items):
                target = items[self.selected].slug
                confirm = self._prompt_line(stdscr, f"Move Tray item {target!r} to Trash? [y/N]: ")
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    _, cnt = self.controller.remove_tray_item(target)
                    self.status_message = f"Moved Tray item {target} ({cnt} file(s)) to Trash (press 8 to restore)."
            elif ch == ord("/"):
                q = self._prompt_line(stdscr, "Search Tray items: ", self.tray_search_query)
                if q is not None:
                    self.tray_search_query = q.strip()
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = f"Tray filter: {self.tray_search_query or '(cleared)'}"

        elif self.tab == 2:  # Doctor / Duplicate Finder / Poly Scanner / Broken CC Scanner
            if ch == ord("d") or (self.showing_duplicates and ch == 27):
                self.showing_duplicates = not self.showing_duplicates
                if self.showing_duplicates:
                    self.showing_poly_scan = False
                    self.showing_health_scan = False
                    self.showing_cas_check = False
                    self.showing_security_scan = False
                self.selected = 0
                self.scroll = 0
                if self.showing_duplicates:
                    self.cached_duplicates = self.controller.scan_duplicates()
                    self.status_message = "Opened Duplicate Finder."
                else:
                    self.status_message = "Returned to Doctor."
            elif ch == ord("C") or (self.showing_cas_fix and ch == 27):
                self.showing_cas_fix = not self.showing_cas_fix
                if self.showing_cas_fix:
                    self.showing_duplicates = False
                    self.showing_poly_scan = False
                    self.showing_health_scan = False
                    self.showing_cas_check = False
                    self.showing_security_scan = False
                    self.showing_compat = False
                self.selected = 0
                self.scroll = 0
                if self.showing_cas_fix:
                    self.cached_cas_fix = self.controller.inspect_cas_cc()
                    self.status_message = (
                        f"CAS CC Fixer: {len(self.cached_cas_fix.cas_packages)} CAS package(s), "
                        f"{self.cached_cas_fix.total_random_enabled} random-enabled CASP(s)."
                    )
                else:
                    self.status_message = "Returned to Doctor."
            elif self.showing_cas_fix and ch == ord("r"):
                self.cached_cas_fix = self.controller.inspect_cas_cc()
                self.selected = 0
                self.scroll = 0
                self.status_message = f"Rescanned CAS CC: {len(self.cached_cas_fix.cas_packages)} package(s)."
            elif self.showing_cas_fix and ch == ord("F"):
                rep = self.controller.apply_cas_batch_fix(["disallow_random"], dry_run=False, create_backup=True)
                self.cached_cas_fix = self.controller.inspect_cas_cc()
                self.status_message = (
                    f"Disallowed random on {rep.total_modified_casps} CASP(s) in "
                    f"{len(rep.modified_packages)} file(s)"
                    + (f" (backup: {rep.backup_id})." if rep.backup_id else ".")
                )
            elif self.showing_cas_fix and ch == ord("R"):
                baks = self.controller.list_cas_backups()
                if not baks:
                    self.status_message = "No CAS batch-fix backups to restore."
                    return
                res = self.controller.restore_cas_backup(baks[0].backup_id)
                self.cached_cas_fix = self.controller.inspect_cas_cc()
                self.status_message = (
                    f"Restored {len(res.restored_files)} file(s) from CAS backup {res.backup_id}."
                )
            elif ch == ord("K") or (self.showing_compat and ch == 27):
                self.showing_compat = not self.showing_compat
                if self.showing_compat:
                    self.showing_duplicates = False
                    self.showing_poly_scan = False
                    self.showing_health_scan = False
                    self.showing_cas_check = False
                    self.showing_security_scan = False
                    self.showing_cas_fix = False
                self.selected = 0
                self.scroll = 0
                if self.showing_compat:
                    has_feeds = bool(self.controller.config.compat.feed_urls)
                    self.cached_compat = self.controller.check_compat(refresh=has_feeds)
                    self.status_message = (
                        f"Patch Compatibility: {self.cached_compat.broken_count} broken, "
                        f"{self.cached_compat.needs_update_count} needs update, "
                        f"{len(self.cached_compat.matches)} matched."
                    )
                else:
                    self.status_message = "Returned to Doctor."
            elif self.showing_compat and ch == ord("r"):
                self.cached_compat = self.controller.check_compat(refresh=True)
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    f"Refreshed Compatibility: {self.cached_compat.broken_count} broken, "
                    f"{self.cached_compat.needs_update_count} needs update."
                )
            elif self.showing_compat and ch == ord("D"):
                cre = self.cached_compat or self.controller.check_compat(refresh=False)
                if not cre.enabled_broken_slugs:
                    self.status_message = "No enabled broken mods to disable."
                    return
                res = self.controller.disable_broken_compat_mods(slugs=list(cre.enabled_broken_slugs))
                self.cached_compat = self.controller.check_compat(refresh=False)
                self.status_message = (
                    f"Disabled {len(res.succeeded)} broken mod(s)"
                    + (f" (+ {len(res.cascaded)} dependent(s))" if res.cascaded else "")
                    + "."
                )
            elif ch == ord("s") or (self.showing_security_scan and ch == 27):
                self.showing_security_scan = not self.showing_security_scan
                if self.showing_security_scan:
                    self.showing_duplicates = False
                    self.showing_poly_scan = False
                    self.showing_health_scan = False
                    self.showing_cas_check = False
                    self.showing_compat = False
                self.selected = 0
                self.scroll = 0
                if self.showing_security_scan:
                    self.cached_security_scan = self.controller.scan_security()
                    self.status_message = (
                        f"3-Layer Security Scan: {self.cached_security_scan.critical_count} critical, "
                        f"{self.cached_security_scan.warning_count} warning(s)."
                    )
                else:
                    self.status_message = "Returned to Doctor."
            elif self.showing_security_scan and ch == ord("r"):
                self.cached_security_scan = self.controller.scan_security()
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    f"Rescanned Security: {self.cached_security_scan.critical_count} critical, "
                    f"{self.cached_security_scan.warning_count} warning(s)."
                )
            elif self.showing_security_scan and ch == ord("D"):
                sec = self.cached_security_scan or self.controller.scan_security()
                crit = [f for f in sec.findings if f.severity == "critical"]
                if not crit:
                    self.status_message = "No critical security findings to quarantine."
                    return
                confirm = self._prompt_line(
                    stdscr,
                    f"Quarantine {len(crit)} critical finding(s) (disable mods / Trash unmanaged)? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    disabled_mods, trashed = self.controller.quarantine_security_findings(crit)
                    self.cached_security_scan = self.controller.scan_security()
                    self.status_message = (
                        f"Quarantined: disabled {len(disabled_mods)} mod(s), moved {trashed} file(s) to Trash."
                    )
            elif ch == ord("p") or (self.showing_poly_scan and ch == 27):
                self.showing_poly_scan = not self.showing_poly_scan
                if self.showing_poly_scan:
                    self.showing_duplicates = False
                    self.showing_health_scan = False
                    self.showing_cas_check = False
                self.selected = 0
                self.scroll = 0
                if self.showing_poly_scan:
                    self.cached_poly_scan = self.controller.scan_high_poly(include_all=True)
                    self.status_message = "Opened High-Poly Mesh Scanner."
                else:
                    self.status_message = "Returned to Doctor."
            elif ch == ord("b") or (self.showing_health_scan and ch == 27):
                self.showing_health_scan = not self.showing_health_scan
                if self.showing_health_scan:
                    self.showing_duplicates = False
                    self.showing_poly_scan = False
                    self.showing_cas_check = False
                self.selected = 0
                self.scroll = 0
                if self.showing_health_scan:
                    self.cached_health_scan = self.controller.scan_mod_health()
                    self.status_message = "Opened Broken CC & Wrong-Game Scanner."
                else:
                    self.status_message = "Returned to Doctor."
            elif ch == ord("c") or (self.showing_cas_check and ch == 27):
                self.showing_cas_check = not self.showing_cas_check
                if self.showing_cas_check:
                    self.showing_duplicates = False
                    self.showing_poly_scan = False
                    self.showing_health_scan = False
                self.selected = 0
                self.scroll = 0
                if self.showing_cas_check:
                    self.cached_cas_check = self.controller.scan_cas_cc()
                    self.status_message = "Opened CAS CC Missing-Mesh & Required-Pack Checker."
                else:
                    self.status_message = "Returned to Doctor."
            elif self.showing_cas_check and ch in (ord("f"), 10, 13, curses.KEY_ENTER):
                cc_rep = self.cached_cas_check or self.controller.scan_cas_cc()
                if cc_rep.issues and 0 <= self.selected < len(cc_rep.issues):
                    issue = cc_rep.issues[self.selected]
                    if issue.code == "MISSING_CAS_MESH" and issue.found_in_disabled_mods:
                        for slug in issue.found_in_disabled_mods:
                            self.controller.set_mod_enabled(slug, True)
                        self.cached_cas_check = self.controller.scan_cas_cc()
                        self.status_message = f"Re-enabled mesh mod(s): {', '.join(issue.found_in_disabled_mods)}."
                    elif issue.code == "REQUIRED_PACK_DISABLED" and issue.required_packs:
                        cur = set(self.controller.get_disabled_packs())
                        self.controller.set_disabled_packs(sorted(cur - set(issue.required_packs)))
                        self.cached_cas_check = self.controller.scan_cas_cc()
                        self.status_message = f"Re-enabled pack(s): {', '.join(issue.required_packs)}."
                    else:
                        self.status_message = issue.hint or "No automatic fix available for this item."
            elif self.showing_health_scan and ch == ord("D"):
                hs = self.cached_health_scan or self.controller.scan_mod_health()
                targets = [i for i in hs.issues if i.severity == "error"]
                if not targets:
                    self.status_message = "No broken/wrong-game error files to move to Trash."
                    return
                confirm = self._prompt_line(
                    stdscr,
                    f"Move {len(targets)} broken/wrong-game file(s) to recoverable Trash? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    res = self.controller.trash_health_issues(targets, permanent=False)
                    self.cached_health_scan = self.controller.scan_mod_health()
                    self.status_message = (
                        f"Moved {len(res.removed_mods)} mod(s) & {len(res.removed_unmanaged_files)} "
                        f"file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed)."
                    )
            elif self.showing_duplicates and ch == ord("D"):
                dup = self.cached_duplicates or self.controller.scan_duplicates()
                targets = dup.recommended_removals(include_filename_collisions=False)
                if not targets:
                    self.status_message = "No recommended exact duplicates to move to Trash."
                    return
                confirm = self._prompt_line(
                    stdscr,
                    f"Move {len(targets)} recommended exact duplicate(s) to Trash? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    res = self.controller.trash_duplicate_entries(targets, permanent=False)
                    self.cached_duplicates = self.controller.scan_duplicates()
                    self.status_message = (
                        f"Moved {len(res.removed_mods)} mod(s) & {len(res.removed_unmanaged_files)} "
                        f"unmanaged file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed)."
                    )
            elif ch == ord("F"):
                self.cached_doctor = self.controller.run_doctor(
                    fix_cache=True,
                    fix_resource_cfg=True,
                    fix_empty_dirs=True,
                    fix_options_ini=True,
                )
                self.status_message = (
                    f"Doctor fixes applied: {len(self.cached_doctor.fixed_actions)}."
                )

        elif self.tab == 3:  # DBPF Conflicts & Load-Order Priority Resolution
            if ch == ord("P") or (self.showing_priorities and ch == 27):
                self.showing_priorities = not self.showing_priorities
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    "Opened Load-Order Priorities." if self.showing_priorities else "Returned to DBPF Conflicts."
                )
                return
            if self.showing_priorities:
                rules = self.controller.list_priority_rules(include_default=True)
                if ch in (ord("+"), ord("=")) and rules and self.selected < len(rules):
                    entry = rules[self.selected]
                    mod, _ = self.controller.set_mod_priority(entry.slug, min(9999, entry.priority + 100))
                    self.cached_conflicts = None
                    self.status_message = f"Raised {mod.slug} -> Priority {mod.load_priority} (Resource.cfg synced)."
                elif ch == ord("-") and rules and self.selected < len(rules):
                    entry = rules[self.selected]
                    mod, _ = self.controller.set_mod_priority(entry.slug, max(100, entry.priority - 100))
                    self.cached_conflicts = None
                    self.status_message = f"Lowered {mod.slug} -> Priority {mod.load_priority} (Resource.cfg synced)."
                elif ch == ord("0") and rules and self.selected < len(rules):
                    entry = rules[self.selected]
                    mod, _ = self.controller.reset_mod_priority(entry.slug)
                    self.cached_conflicts = None
                    self.status_message = f"Reset {mod.slug} -> default Priority {mod.load_priority}."
                elif ch == ord("S"):
                    sync = self.controller.sync_priority_rules()
                    self.status_message = f"Synced {len(sync.active_rules)} priority rule(s) to Resource.cfg."
                return

            if self.cached_conflicts is None:
                self.cached_conflicts = self.controller.scan_conflicts()
            rep = self.cached_conflicts
            if ch in (ord("a"), ord("b")) and rep.conflicts and self.selected < len(rep.conflicts):
                pair = rep.conflicts[self.selected]
                if not pair.owner_a or not pair.owner_b:
                    self.status_message = "Adopt unmanaged files first to assign LlamaPkg priority rules."
                    return
                winner = pair.owner_a if ch == ord("a") else pair.owner_b
                loser = pair.owner_b if ch == ord("a") else pair.owner_a
                res = self.controller.resolve_conflict(winner, loser)
                self.cached_conflicts = self.controller.scan_conflicts()
                self.status_message = (
                    f"Resolved: {res.winner_slug} (P{res.winner_priority}) now overrides "
                    f"{res.loser_slug} (P{res.loser_priority})."
                )

        elif self.tab == 4:  # Logs
            if ch == ord("C"):
                res = self.controller.clear_cache(include_logs=True)
                self.cached_log = None
                self.log_entries = []
                self.active_log_index = 0
                self.status_message = (
                    f"Cleared logs & caches ({len(res.removed_files)} file(s))."
                )
            elif ch in (ord("n"), ord("]")):
                if not self.log_entries:
                    self.log_entries = self.controller.list_log_files()
                if self.log_entries:
                    self.active_log_index = (self.active_log_index + 1) % len(self.log_entries)
                    self.cached_log = self.controller.inspect_log(
                        self.log_entries[self.active_log_index].path
                    )
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = (
                        f"Log [{self.active_log_index + 1}/{len(self.log_entries)}]: "
                        f"{self.log_entries[self.active_log_index].path.name}"
                    )
            elif ch in (ord("p"), ord("[")):
                if not self.log_entries:
                    self.log_entries = self.controller.list_log_files()
                if self.log_entries:
                    self.active_log_index = (self.active_log_index - 1) % len(self.log_entries)
                    self.cached_log = self.controller.inspect_log(
                        self.log_entries[self.active_log_index].path
                    )
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = (
                        f"Log [{self.active_log_index + 1}/{len(self.log_entries)}]: "
                        f"{self.log_entries[self.active_log_index].path.name}"
                    )
            elif ch == ord("f"):
                raw = self._prompt_line(stdscr, "Path to lastException/crash log file: ")
                if raw and raw.strip():
                    self.cached_log = self.controller.inspect_log(Path(raw.strip()).expanduser())
                    self.selected = 0
                    self.scroll = 0
                    self.status_message = f"Inspected {Path(raw.strip()).name}."

        elif self.tab == 5:  # Profiles & Bisect & Lockfile / Pack Disabler / Saves Backup
            if ch == ord("P") or (self.showing_packs and ch == 27):
                self.showing_packs = not self.showing_packs
                if self.showing_packs:
                    self.showing_saves = False
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    "Opened Sims 4 Pack Disabler." if self.showing_packs else "Returned to Profiles."
                )
                return
            if ch == ord("S") or (self.showing_saves and ch == 27):
                self.showing_saves = not self.showing_saves
                if self.showing_saves:
                    self.showing_packs = False
                self.selected = 0
                self.scroll = 0
                self.status_message = (
                    "Opened Saves Backup & Rollback." if self.showing_saves else "Returned to Profiles."
                )
                return
            if self.showing_saves:
                backups = self.controller.list_save_backups()
                if ch == ord("b"):
                    lbl = self._prompt_line(stdscr, "Save backup label (optional): ")
                    if lbl is None:
                        return
                    rec = self.controller.create_save_backup(label=lbl.strip() or None)
                    self.status_message = (
                        f"Created save backup '{rec.label}' ({rec.slot_count} slot(s), "
                        f"{format_size_bytes(rec.archive_size_bytes)})."
                    )
                elif ch in (10, 13, curses.KEY_ENTER, ord("R")) and backups and self.selected < len(backups):
                    target = backups[self.selected]
                    confirm = self._prompt_line(
                        stdscr, f"Restore save backup '{target.label}' (auto safety backup first)? [y/N]: "
                    )
                    if confirm and confirm.strip().lower() in {"y", "yes"}:
                        res = self.controller.restore_save_backup(target.backup_id, create_safety_backup=True)
                        self.status_message = (
                            f"Restored {res.restored_files} save file(s) from '{res.backup.label}'."
                        )
                elif ch == ord("d") and backups and self.selected < len(backups):
                    target = backups[self.selected]
                    confirm = self._prompt_line(stdscr, f"Delete save backup '{target.label}'? [y/N]: ")
                    if confirm and confirm.strip().lower() in {"y", "yes"}:
                        self.controller.delete_save_backup(target.backup_id)
                        self.status_message = f"Deleted save backup '{target.label}'."
                elif ch == ord("o"):
                    _, msg = self.controller.open_saves_folder()
                    self.status_message = msg
                return
            if self.showing_packs:
                pack_items = self.controller.list_packs()
                if ch in (ord(" "), 10, 13, curses.KEY_ENTER) and pack_items and self.selected < len(pack_items):
                    code = pack_items[self.selected][0].code
                    is_dis, flag = self.controller.toggle_pack_disabled(code)
                    self.status_message = (
                        f"{'Disabled' if is_dis else 'Enabled'} {code} — {flag or 'all packs enabled'}"
                    )
                elif ch == ord("c"):
                    self.controller.set_disabled_packs([])
                    self.status_message = "Enabled all Sims 4 packs."
                return

            profiles = self.controller.list_profiles()
            if ch in (10, 13, curses.KEY_ENTER, ord(" ")) and profiles and self.selected < len(profiles):
                res = self.controller.use_profile(profiles[self.selected].name)
                self.status_message = (
                    f"Switched to profile {res.profile.name!r} "
                    f"(+{len(res.enabled_now)} / -{len(res.disabled_now)})."
                )
            elif ch == ord("p") and profiles and self.selected < len(profiles):
                launch_res = self.controller.launch_profile(profiles[self.selected].name)
                self.status_message = launch_res.message
            elif ch == ord("e") and profiles and self.selected < len(profiles):
                prof = profiles[self.selected]
                slot_in = self._prompt_line(
                    stdscr,
                    f"Linked save slot for {prof.name} (blank=keep, '-'=clear): ",
                    prof.linked_save_slot or "",
                )
                packs_in = self._prompt_line(
                    stdscr,
                    "Disabled packs (blank=keep, 'inherit', 'all', or EP09,GP09): ",
                    ", ".join(prof.disabled_packs) if prof.disabled_packs else "",
                )
                kwargs: dict[str, Any] = {}
                if slot_in is not None:
                    val = slot_in.strip()
                    if val == "-":
                        kwargs["linked_save_slot"] = None
                    elif val:
                        kwargs["linked_save_slot"] = val
                if packs_in is not None:
                    pval = packs_in.strip()
                    low = pval.lower()
                    if low == "inherit":
                        kwargs["disabled_packs"] = None
                    elif low == "all":
                        kwargs["disabled_packs"] = []
                    elif pval:
                        kwargs["disabled_packs"] = pval
                if kwargs:
                    updated = self.controller.update_profile_preset(prof.name, **kwargs)
                    summary = ", ".join(updated.preset_badges()) or "default launch preset"
                    self.status_message = f"Updated preset for {updated.name!r}: {summary}."
            elif ch == ord("s"):
                name = self._prompt_line(stdscr, "Save current enabled mods as profile: ")
                if name and name.strip():
                    spec = self.controller.save_profile(name.strip())
                    self.status_message = (
                        f"Saved profile {spec.name!r} ({len(spec.enabled_mods)} mods)."
                    )
            elif ch == ord("v"):
                spec = self.controller.save_profile("vanilla", description="Zero mods", empty=True)
                self.status_message = f"Saved empty profile {spec.name!r}."
            elif ch == ord("X"):
                preview = self.controller.run_patch_day(dry_run=True)
                if preview.total_to_disable == 0:
                    self.status_message = (
                        f"Already in Patch Day Safe Mode (0 enabled script mods; {preview.kept_cc_count} pure CC active)."
                    )
                    return
                confirm = self._prompt_line(
                    stdscr,
                    f"Patch Day Safe Mode: disable {len(preview.script_mods)} script mod(s) + "
                    f"{len(preview.cascade_dependents)} dependent(s) (keeps {preview.kept_cc_count} CC)? [y/N]: ",
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    rep = self.controller.run_patch_day(dry_run=False)
                    self.status_message = (
                        f"Patch Day Safe Mode: disabled {rep.total_to_disable} mod(s); "
                        f"saved profile '{rep.saved_profile_name}'."
                    )
                else:
                    self.status_message = "Patch Day Safe Mode cancelled."
            elif ch == ord("d") and profiles and self.selected < len(profiles):
                target = profiles[self.selected].name
                self.controller.delete_profile(target)
                self.status_message = f"Deleted profile {target!r}."
            elif ch == ord("E"):
                dest = self._prompt_line(
                    stdscr,
                    "Export lockfile path: ",
                    str(Path.home() / "llamapkg-lock.json"),
                )
                if dest and dest.strip():
                    written = self.controller.export_lockfile(Path(dest.strip()).expanduser())
                    self.status_message = f"Exported lockfile to {written}."
            elif ch == ord("L"):
                src = self._prompt_line(
                    stdscr,
                    "Restore lockfile path: ",
                    str(Path.home() / "llamapkg-lock.json"),
                )
                if not src or not src.strip():
                    return
                lock_path = Path(src.strip()).expanduser()
                preview = self.controller.restore_lockfile(lock_path, dry_run=True)
                ans = self._prompt_line(
                    stdscr,
                    f"Lockfile has {len(preview.items)} mod(s). Restore? [y=auto / o=open manual / N=cancel]: ",
                )
                if not ans:
                    return
                choice = ans.strip().lower()
                if choice in {"y", "yes", "o", "open"}:
                    rep = self.controller.restore_lockfile(
                        lock_path, dry_run=False, open_manual=(choice in {"o", "open"})
                    )
                    self.status_message = (
                        f"Restore complete: {rep.installed_count} installed, "
                        f"{rep.toggled_count} toggled, {rep.manual_count} manual, {rep.error_count} error(s)."
                    )
            elif ch == ord("B"):
                raw_cats = self._prompt_line(
                    stdscr, "Keep categories enabled (comma-separated, blank = none): ", "library"
                )
                if raw_cats is None:
                    return
                raw_keep = self._prompt_line(
                    stdscr, "Pin specific mod slugs (--keep, comma-separated, optional): "
                )
                if raw_keep is None:
                    return
                kcats = parse_categories(raw_cats)
                kslugs = [s.strip() for s in raw_keep.split(",") if s.strip()]
                res = self.controller.bisect_start(
                    keep=kslugs or None,
                    keep_categories=kcats or None,
                )
                if res.state is not None:
                    self.status_message = (
                        f"Started 50/50 bisect: {len(res.state.suspects)} suspects "
                        f"({len(res.state.keep_enabled)} kept)."
                    )
            elif ch == ord("g"):
                res = self.controller.bisect_verdict("good")
                if res.state is not None:
                    self.status_message = (
                        f"Culprit found: {res.state.culprit}!"
                        if res.state.culprit
                        else f"Bisect step {res.state.step}: {len(res.state.suspects)} suspects left."
                    )
            elif ch == ord("b"):
                res = self.controller.bisect_verdict("bad")
                if res.state is not None:
                    self.status_message = (
                        f"Culprit found: {res.state.culprit}!"
                        if res.state.culprit
                        else f"Bisect step {res.state.step}: {len(res.state.suspects)} suspects left."
                    )
            elif ch == ord("R"):
                res = self.controller.bisect_reset(disable_culprit=True)
                self.status_message = (
                    "Bisect reset (culprit disabled)."
                    if res.culprit_disabled
                    else "Bisect reset; restored original mods."
                )

        elif self.tab == 6:  # Settings
            if ch in (10, 13, curses.KEY_ENTER, ord(" ")):
                self._edit_selected_setting(stdscr)
            elif ch == ord("D"):
                installs = self.controller.detect_installations()
                if not installs:
                    self.status_message = "No Steam/Flatpak/Bottles Sims 4 prefix auto-detected."
                else:
                    best = installs[0]
                    self._save_single_setting("mods_dir", str(best.mods_dir))
                    self._save_single_setting("tray_dir", str(best.game_data_dir / "Tray"))
                    self.status_message = (
                        f"Auto-detected ({best.source_kind}) Mods & Tray folders and saved."
                    )
            elif ch == ord("t"):
                key = SETTINGS_FIELDS[self.selected][0] if 0 <= self.selected < len(SETTINGS_FIELDS) else ""
                provider = "patreon" if key.startswith("patreon") else "curseforge"
                diag = self.controller.test_provider_api(provider)
                status = f"HTTP {diag.status_code}" if diag.status_code else "no HTTP"
                tag = "[OK]" if diag.ok else "[ERR]"
                self.cached_api_diag = f"{tag} {provider.title()} ({status}): {diag.diagnosis}"
                self.status_message = self.cached_api_diag
            elif ch == ord("w"):
                url = self._prompt_line(stdscr, "Probe website / feed / manifest URL: ")
                if url and url.strip():
                    diag = self.controller.probe_web_url(url.strip())
                    status = f"HTTP {diag.status_code}" if diag.status_code else "no HTTP"
                    tag = "[OK]" if diag.ok else "[ERR]"
                    self.cached_api_diag = f"{tag} Web ({status}): {diag.diagnosis}"
                    self.status_message = self.cached_api_diag

        elif self.tab == 7:  # Trash & Recovery
            items = self.controller.list_trash_items()
            if ch in (10, 13, curses.KEY_ENTER, ord("R")) and items and self.selected < len(items):
                rec = self.controller.restore_trash_item(items[self.selected].trash_id)
                self.status_message = f"Restored {rec.kind} '{rec.slug}' ({rec.file_count} file(s)) from Trash."
            elif ch == ord("d") and items and self.selected < len(items):
                cur = items[self.selected]
                confirm = self._prompt_line(
                    stdscr, f"Permanently delete {cur.kind} {cur.slug!r}? [y/N]: "
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    self.controller.purge_trash_item(cur.trash_id)
                    self.status_message = f"Permanently deleted '{cur.slug}'."
            elif ch == ord("E") and items:
                confirm = self._prompt_line(
                    stdscr, f"Empty Trash ({len(items)} item(s)) permanently? [y/N]: "
                )
                if confirm and confirm.strip().lower() in {"y", "yes"}:
                    cnt, freed = self.controller.empty_trash()
                    self.status_message = (
                        f"Emptied Trash: {cnt} item(s) permanently deleted ({format_size_bytes(freed)} freed)."
                    )


def run_tui(controller: LlamaPkgController) -> int:
    if not _CURSES_AVAILABLE:
        raise RuntimeError(
            "Python's `curses` module is not available on this platform. "
            "On Windows, install `windows-curses` (`pip install windows-curses`) "
            "or launch the desktop GUI with `llamapkg gui`."
        )
    app = LlamaPkgTUI(controller)
    return int(curses.wrapper(app.run))
