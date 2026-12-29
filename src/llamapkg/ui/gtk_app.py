# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Native GTK4 / libadwaita GUI frontend styled with LlamaPkg's unified Moodlet Studio theme."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading
from typing import Any

from llamapkg import __app_id__, __app_name__, __version__
from llamapkg.archives import parse_categories
from llamapkg.config import (
    VALID_DEPLOY_MODES,
    VALID_GUI_TOOLKITS,
    VALID_UI_LANGUAGES,
    VALID_UI_THEMES,
    VALID_UPDATE_CHANNELS,
)
from llamapkg.i18n import set_locale
from llamapkg.packs import parse_pack_codes
from llamapkg.profiles import ProfileSpec
from llamapkg.ui import probe_gui_toolkits
from llamapkg.ui.a11y import GUI_SHORTCUT_SECTIONS, announce_gtk, set_gtk_a11y
from llamapkg.ui.controller import LlamaPkgController, format_size_bytes
from llamapkg.ui.icons import make_gtk_icon_button, make_gtk_image
from llamapkg.ui.theme import CATEGORY_COLORS, build_gtk_css, resolve_theme_mode


def _import_gtk() -> tuple[Any, Any, Any, Any, Any | None]:
    import gi  # type: ignore[import-not-found]

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gio, GLib, Gtk  # type: ignore[import-not-found]

    adw: Any | None = None
    try:
        gi.require_version("Adw", "1")
        from gi.repository import Adw  # type: ignore[import-not-found]

        adw = Adw
    except Exception:
        adw = None
    return Gtk, Gdk, Gio, GLib, adw


def _apply_theme_css(
    gtk: Any,
    gdk: Any,
    adw: Any | None,
    theme: str = "dark",
    old_provider: Any | None = None,
) -> Any | None:
    resolved = resolve_theme_mode(theme)
    if adw is not None:
        try:
            sm = adw.StyleManager.get_default()
            if resolved == "light":
                sm.set_color_scheme(adw.ColorScheme.FORCE_LIGHT)
            else:
                sm.set_color_scheme(adw.ColorScheme.FORCE_DARK)
        except Exception:
            pass
    display = gdk.Display.get_default()
    if display is None:
        return None
    if old_provider is not None:
        try:
            gtk.StyleContext.remove_provider_for_display(display, old_provider)
        except Exception:
            pass
    provider = gtk.CssProvider()
    provider.load_from_string(build_gtk_css(resolved))
    gtk.StyleContext.add_provider_for_display(
        display,
        provider,
        gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )
    return provider


def run_gtk_gui(controller: LlamaPkgController) -> int:
    """Launch the native GTK4 / libadwaita LlamaPkg window."""
    Gtk, Gdk, Gio, GLib, Adw = _import_gtk()
    base_app_cls = Adw.Application if Adw is not None else Gtk.Application

    class LlamaPkgGtkApp(base_app_cls):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            super().__init__(
                application_id=__app_id__,
                flags=Gio.ApplicationFlags.FLAGS_NONE,
            )
            self.controller = controller
            self.window: Any = None
            self.stack: Any = None
            self.status_label: Any = None
            self.count_pill: Any = None
            self.game_ver_pill: Any = None
            self.bisect_pill: Any = None
            self.patch_banner: Any = None
            self.patch_banner_label: Any = None
            self.downloads_banner: Any = None
            self.downloads_banner_label: Any = None
            self._known_download_sigs: set[tuple[str, int, int]] = set()
            self._pending_download_files: list[Path] = []
            self._pending_download_sigs: set[tuple[str, int, int]] = set()
            self.mods_listbox: Any = None
            self.mods_grid_flow: Any = None
            self.mods_view_stack: Any = None
            self._mods_view_mode: str = "grid"
            self.search_entry: Any = None
            self.cat_dropdown: Any = None
            self.state_dropdown: Any = None
            self.btn_en_all_label: Any = None
            self.btn_dis_all_label: Any = None
            self.btn_trash_label: Any = None
            self.btn_tray_trash_label: Any = None
            self.tray_listbox: Any = None
            self.tray_grid_flow: Any = None
            self.tray_view_stack: Any = None
            self._tray_view_mode: str = "grid"
            self.tray_search_entry: Any = None
            self.diag_buffer: Any = None
            self.logs_buffer: Any = None
            self.log_dropdown: Any = None
            self._log_entries: list[Any] = []
            self.profiles_listbox: Any = None
            self.bisect_label: Any = None
            self.bisect_btns: dict[str, Any] = {}
            self.set_mods_entry: Any = None
            self.set_tray_entry: Any = None
            self.set_dl_entry: Any = None
            self.set_deploy_dd: Any = None
            self.set_toolkit_dd: Any = None
            self.set_theme_dd: Any = None
            self.set_lang_dd: Any = None
            self.set_update_channel_dd: Any = None
            self.set_check_updates_cb: Any = None
            self._css_provider: Any = None
            self.set_cf_key_entry: Any = None
            self.set_cf_url_entry: Any = None
            self.set_cf_timeout_entry: Any = None
            self.set_pt_tok_entry: Any = None
            self.set_pt_url_entry: Any = None
            self.set_pt_timeout_entry: Any = None
            self.set_web_probe_entry: Any = None
            self.set_vt_key_entry: Any = None
            self.set_vt_url_entry: Any = None
            self.set_vt_timeout_entry: Any = None
            self.set_sec_excl_entry: Any = None
            self.set_compat_feeds_entry: Any = None
            self.set_compat_timeout_entry: Any = None
            self.set_compat_auto_cb: Any = None
            self.loc_mods_label: Any = None
            self.loc_tray_label: Any = None
            self.loc_saves_label: Any = None
            self.loc_staging_label: Any = None
            self.loc_config_label: Any = None
            self.loc_db_label: Any = None
            self.settings_feedback_label: Any = None
            self._cat_choices: list[str] = ["all"]
            self._state_choices: list[str] = ["all", "enabled", "disabled"]
            self._nav_buttons: dict[str, Any] = {}
            self._selected_mod_slugs: set[str] = set()
            self._visible_mod_slugs: list[str] = []
            self.mods_batch_bar: Any = None
            self.mods_batch_label: Any = None
            self._selected_tray_slugs: set[str] = set()
            self._visible_tray_slugs: list[str] = []
            self.set_itch_key_entry: Any = None
            self.set_itch_url_entry: Any = None
            self.set_itch_timeout_entry: Any = None
            self.set_sec_scan_install_cb: Any = None
            self.set_vt_key_entry: Any = None
            self.tray_batch_bar: Any = None
            self.tray_batch_label: Any = None

        def _set_status(self, text: str, *, urgent: bool = False) -> None:
            if self.status_label is not None:
                self.status_label.set_label(text)
            if self.window is not None:
                announce_gtk(self.window, Gtk, text, urgent=urgent)

        def _make_plain_btn(
            self,
            label: str,
            *,
            description: str,
            accessible_label: str | None = None,
            shortcut: str | None = None,
        ) -> Any:
            btn = Gtk.Button(label=label)
            btn.add_css_class("llamapkg-btn")
            set_gtk_a11y(
                btn,
                Gtk,
                label=accessible_label or label,
                description=description,
                tooltip=description,
                shortcut=shortcut,
            )
            return btn

        def _make_menu_button(
            self,
            icon_name: str,
            label: str,
            items: list[tuple[str, str, Callable[[], Any], str] | None],
            *,
            css_class: str = "llamapkg-btn",
            accessible_label: str | None = None,
            tooltip: str | None = None,
        ) -> tuple[Any, dict[str, Any]]:
            mb = Gtk.MenuButton()
            mb.add_css_class(css_class)
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            btn_box.append(make_gtk_image(icon_name, Gtk, Gdk, GLib, size=16))
            btn_box.append(Gtk.Label(label=label))
            mb.set_child(btn_box)
            set_gtk_a11y(
                mb,
                Gtk,
                label=accessible_label or label,
                description=tooltip or label,
                tooltip=tooltip or label,
            )

            pop = Gtk.Popover()
            pop.add_css_class("llamapkg-menu")
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            labels_map: dict[str, Any] = {}
            for entry in items:
                if entry is None:
                    sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                    sep.set_margin_top(4)
                    sep.set_margin_bottom(4)
                    vbox.append(sep)
                    continue
                item_icon, item_label, callback, item_tip = entry
                ibtn = Gtk.Button()
                ibtn.add_css_class("llamapkg-menu-item")
                ibtn.set_hexpand(True)
                inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                inner.append(make_gtk_image(item_icon, Gtk, Gdk, GLib, size=16))
                lbl = Gtk.Label(label=item_label, xalign=0.0)
                lbl.set_hexpand(True)
                inner.append(lbl)
                ibtn.set_child(inner)
                set_gtk_a11y(
                    ibtn,
                    Gtk,
                    label=item_label,
                    description=item_tip,
                    tooltip=item_tip,
                )
                ibtn.connect(
                    "clicked",
                    lambda _, cb=callback, p=pop: (p.popdown(), cb()),
                )
                vbox.append(ibtn)
                labels_map[item_label] = lbl
            pop.set_child(vbox)
            mb.set_popover(pop)
            return mb, labels_map

        def _attach_esc_close(self, dlg: Any) -> None:
            kctrl = Gtk.EventControllerKey.new()

            def _on_key(_c: Any, keyval: int, _kc: int, _st: Any) -> bool:
                if keyval == Gdk.KEY_Escape:
                    dlg.close()
                    return True
                return False

            kctrl.connect("key-pressed", _on_key)
            dlg.add_controller(kctrl)

        def _on_show_shortcuts(self) -> None:
            dlg = Gtk.Window(
                title=f"Keyboard Shortcuts & Accessibility — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(740, 560)
            set_gtk_a11y(
                dlg,
                Gtk,
                label="Keyboard Shortcuts and Accessibility Help",
                description="Reference list of keyboard shortcuts and screen-reader navigation keys for LlamaPkg",
            )
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label=(
                    "Use Tab and Shift+Tab to move focus between controls, Space or Enter to activate "
                    "buttons and switches, and Esc to close dialogs. Status updates are announced to "
                    "screen readers via AT-SPI2."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            slist = Gtk.ListBox()
            slist.add_css_class("llamapkg-list")
            slist.set_selection_mode(Gtk.SelectionMode.NONE)
            set_gtk_a11y(
                slist,
                Gtk,
                label="Keyboard shortcuts list",
                description="All keyboard shortcuts grouped by section",
            )

            for sec_name, pairs in GUI_SHORTCUT_SECTIONS:
                hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                hdr_box.set_margin_start(10)
                hdr_box.set_margin_end(10)
                hdr_box.set_margin_top(8)
                hdr_box.set_margin_bottom(4)
                hlbl = Gtk.Label(label=sec_name, xalign=0.0)
                hlbl.add_css_class("llamapkg-brand-title")
                hdr_box.append(hlbl)
                slist.append(hdr_box)

                for sc, desc in pairs:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                    rbox.set_margin_start(14)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(4)
                    rbox.set_margin_bottom(4)
                    pill = Gtk.Label(label=sc)
                    pill.add_css_class("llamapkg-pill")
                    pill.add_css_class("status-emerald")
                    pill.set_size_request(140, -1)
                    dlbl = Gtk.Label(label=desc, xalign=0.0, wrap=True)
                    dlbl.set_hexpand(True)
                    rbox.append(pill)
                    rbox.append(dlbl)
                    slist.append(rbox)

            scrolled.set_child(slist)
            outer.append(scrolled)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.set_halign(Gtk.Align.END)
            btn_close = self._make_plain_btn(
                "Close",
                description="Close the keyboard shortcuts help dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            dlg.set_child(outer)
            dlg.present()

        def _register_accels(self) -> None:
            def _add_action(name: str, accels: list[str], cb: Callable[[], None]) -> None:
                act = Gio.SimpleAction.new(name, None)
                act.connect("activate", lambda *_: cb())
                self.add_action(act)
                self.set_accels_for_action(f"app.{name}", accels)

            pages = ("mods", "tray", "doctor", "logs", "profiles", "settings")
            for idx, page_key in enumerate(pages, start=1):
                _add_action(
                    f"nav-{page_key}",
                    [f"<Primary>{idx}"],
                    lambda k=page_key: self._select_nav_page(k),
                )

            _add_action("shortcuts", ["F1", "<Primary>question"], self._on_show_shortcuts)
            _add_action("quit", ["<Primary>q"], lambda: self.quit())
            _add_action("play-game", ["<Primary>Return", "F9"], self._on_play_game)
            _add_action("focus-search", ["<Primary>f"], self._shortcut_focus_search)
            _add_action("refresh-view", ["F5", "<Primary>r"], self._shortcut_refresh)
            _add_action("add-archive", ["<Primary>o"], self._shortcut_add_archive)
            _add_action("add-folder", ["<Primary><Shift>o"], self._shortcut_add_folder)
            _add_action("install-or-scan", ["<Primary>i"], self._shortcut_install_or_scan)
            _add_action("check-updates", ["<Primary>u"], self._on_check_updates)
            _add_action("import-downloads", ["<Primary>d"], self._on_import_downloads)
            _add_action("adopt-mods", ["<Primary><Shift>a"], self._on_adopt)
            _add_action("match-cf", ["<Primary>m"], self._on_match_curseforge)
            _add_action("open-folder", ["<Primary>l"], self._shortcut_open_folder)
            _add_action("open-trash", ["<Primary><Shift>t"], self._on_open_trash)
            _add_action("toggle-view", ["<Primary>g"], self._shortcut_toggle_view_mode)
            _add_action("run-doctor", ["<Primary><Shift>d"], self._shortcut_run_doctor)
            _add_action("patch-day", ["<Primary><Shift>p"], self._on_patch_day)
            _add_action("saves-backup", ["<Primary><Shift>b"], self._on_saves_backup)
            _add_action("save-active", ["<Primary>s"], self._shortcut_save)
            _add_action("select-all", ["<Primary>a"], self._shortcut_select_all)

        def _select_nav_page(self, page_key: str) -> None:
            btn = self._nav_buttons.get(page_key)
            if btn is not None:
                btn.set_active(True)
            elif self.stack is not None:
                self.stack.set_visible_child_name(page_key)
                if page_key == "logs":
                    self._on_load_logs()

        def _shortcut_focus_search(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray" and self.tray_search_entry is not None:
                self.tray_search_entry.grab_focus()
            else:
                if cur != "mods":
                    self._select_nav_page("mods")
                if self.search_entry is not None:
                    self.search_entry.grab_focus()

        def _shortcut_refresh(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "doctor":
                self._on_doctor(False)
            elif cur == "logs":
                self._on_load_logs()
            elif cur == "settings":
                self._load_settings_fields()
            else:
                self._refresh_all()
                self._set_status("Refreshed current view.")

        def _shortcut_add_archive(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray":
                self._on_add_tray_archive()
            else:
                self._on_add_mod()

        def _shortcut_add_folder(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray":
                self._on_add_tray_folder()
            else:
                self._on_add_mod_folder()

        def _shortcut_install_or_scan(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray":
                self._on_scan_tray()
            else:
                self._on_remote_install()

        def _shortcut_open_folder(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray":
                self._on_open_tray_folder()
            else:
                self._on_open_mods_folder()

        def _shortcut_toggle_view_mode(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "tray":
                next_mode = "list" if self._tray_view_mode == "grid" else "grid"
                self._tray_view_mode = next_mode
                if self.tray_view_stack is not None:
                    self.tray_view_stack.set_visible_child_name(next_mode)
                self._refresh_tray()
                self._set_status(f"Tray view switched to {next_mode} view.")
            else:
                if cur != "mods":
                    self._select_nav_page("mods")
                next_mode = "list" if self._mods_view_mode == "grid" else "grid"
                self._mods_view_mode = next_mode
                if self.mods_view_stack is not None:
                    self.mods_view_stack.set_visible_child_name(next_mode)
                self._refresh_mods()
                self._set_status(f"Mods view switched to {next_mode} view.")

        def _shortcut_run_doctor(self) -> None:
            self._select_nav_page("doctor")
            self._on_doctor(False)

        def _shortcut_save(self) -> None:
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "settings":
                self._on_save_settings()
            elif cur == "profiles":
                self._on_save_profile_dialog()

        def _shortcut_select_all(self) -> None:
            focus = self.window.get_focus() if self.window is not None else None
            if focus is not None and isinstance(focus, (Gtk.Editable, Gtk.TextView)):
                if hasattr(focus, "select_region"):
                    focus.select_region(0, -1)
                return
            cur = self.stack.get_visible_child_name() if self.stack else "mods"
            if cur == "mods":
                self._selected_mod_slugs = set(self._visible_mod_slugs)
                self._refresh_mods()
                self._set_status(f"Selected {len(self._selected_mod_slugs)} visible mod(s).")
            elif cur == "tray":
                self._selected_tray_slugs = set(self._visible_tray_slugs)
                self._refresh_tray()
                self._set_status(f"Selected {len(self._selected_tray_slugs)} visible Tray item(s).")

        def _run_bg(
            self,
            busy_msg: str,
            fn: Callable[[], Any],
            on_done: Callable[[Any], None],
        ) -> None:
            self._set_status(busy_msg)

            def _worker() -> None:
                try:
                    result = fn()
                    GLib.idle_add(lambda: (on_done(result), False)[1])
                except Exception as exc:
                    err = str(exc)
                    GLib.idle_add(lambda: (self._set_status(f"Error: {err}"), False)[1])

            threading.Thread(target=_worker, daemon=True).start()

        def _make_nav_bar(self) -> Any:
            nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            nav_specs = [
                ("mods", "mods", "Mods", "Manage installed Sims 4 mods", "Ctrl+1"),
                ("tray", "tray", "Tray", "Manage Tray lots, rooms, and households", "Ctrl+2"),
                ("doctor", "doctor", "Doctor & Conflicts", "Run Doctor checks, DBPF conflicts, duplicates, and high-poly scans", "Ctrl+3"),
                ("logs", "logs", "Logs", "Inspect The Sims 4 LastException and crash logs", "Ctrl+4"),
                ("profiles", "profiles", "Profiles & Bisect", "Manage profiles, lockfiles, pack disabler, saves backups, Patch Day, and 50/50 bisect", "Ctrl+5"),
                ("settings", "settings", "Settings", "Configure folders, deployment mode, toolkit preference, API credentials, and launcher", "Ctrl+6"),
            ]
            first_btn: Any = None
            for page_key, icon_name, label_text, desc, shortcut in nav_specs:
                btn = Gtk.ToggleButton()
                btn.add_css_class("llamapkg-nav-btn")
                if first_btn is None:
                    first_btn = btn
                    btn.set_active(True)
                else:
                    btn.set_group(first_btn)

                inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                inner.append(make_gtk_image(icon_name, Gtk, Gdk, GLib, size=17))
                inner.append(Gtk.Label(label=label_text))
                btn.set_child(inner)
                set_gtk_a11y(
                    btn,
                    Gtk,
                    label=label_text,
                    description=desc,
                    tooltip=desc,
                    shortcut=shortcut,
                )
                btn.connect("toggled", self._make_nav_cb(page_key, label_text))
                self._nav_buttons[page_key] = btn
                nav_box.append(btn)
            return nav_box

        def _make_nav_cb(self, page_key: str, label_text: str) -> Callable[[Any], None]:
            def _cb(btn: Any) -> None:
                if btn.get_active() and self.stack is not None:
                    self.stack.set_visible_child_name(page_key)
                    self._set_status(f"Switched to {label_text} view.")
                    if page_key == "logs":
                        self._on_load_logs()

            return _cb

        def do_activate(self) -> None:
            if self.window is not None:
                self.window.present()
                return

            set_locale(self.controller.config.ui.language)
            self._css_provider = _apply_theme_css(
                Gtk, Gdk, Adw, self.controller.config.ui.theme, self._css_provider
            )

            if Adw is not None:
                win = Adw.ApplicationWindow(application=self)
                header = Adw.HeaderBar()
            else:
                win = Gtk.ApplicationWindow(application=self)
                header = Gtk.HeaderBar()

            header.add_css_class("llamapkg-header")
            win.set_title(f"{__app_name__} {__version__}")
            win.set_default_size(1100, 720)
            self.window = win

            # Left brand emblem + title in header bar
            brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            brand.append(make_gtk_image("app", Gtk, Gdk, GLib, size=24))
            brand_lbl = Gtk.Label(label=__app_name__)
            brand_lbl.add_css_class("llamapkg-brand-title")
            brand.append(brand_lbl)
            header.pack_start(brand)

            # Center custom icon-backed nav pills (never relies on system icon theme!)
            header.set_title_widget(self._make_nav_bar())

            # Right live status pills
            pills = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.count_pill = Gtk.Label(label="0 / 0 active")
            self.count_pill.add_css_class("llamapkg-pill")
            self.count_pill.add_css_class("status-emerald")
            pills.append(self.count_pill)

            self.game_ver_pill = Gtk.Label(label="")
            self.game_ver_pill.add_css_class("llamapkg-pill")
            self.game_ver_pill.add_css_class("source-pill")
            self.game_ver_pill.set_visible(False)
            pills.append(self.game_ver_pill)

            self.bisect_pill = Gtk.Label(label="50/50 BISECT")
            self.bisect_pill.add_css_class("llamapkg-pill")
            self.bisect_pill.add_css_class("status-amber")
            self.bisect_pill.set_visible(False)
            pills.append(self.bisect_pill)

            btn_shortcuts = make_gtk_icon_button(
                "info",
                "Shortcuts",
                Gtk,
                Gdk,
                GLib,
                icon_size=14,
                tooltip="View all keyboard shortcuts and screen-reader accessibility tips",
                shortcut="F1",
            )
            btn_shortcuts.connect("clicked", lambda _: self._on_show_shortcuts())
            pills.append(btn_shortcuts)

            btn_play = make_gtk_icon_button(
                "play",
                "Play",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                icon_size=14,
                accessible_label="Play The Sims 4",
                tooltip="Launch The Sims 4 via Steam (clears stale cache & applies saved -disablepacks:... automatically)",
                shortcut="Ctrl+Return",
            )
            btn_play.connect("clicked", lambda _: self._on_play_game())
            pills.append(btn_play)
            header.pack_end(pills)

            self.stack = Gtk.Stack()
            self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self.stack.set_vexpand(True)
            self.stack.add_named(self._build_mods_page(), "mods")
            self.stack.add_named(self._build_tray_page(), "tray")
            self.stack.add_named(self._build_diagnostics_page(), "doctor")
            self.stack.add_named(self._build_logs_page(), "logs")
            self.stack.add_named(self._build_profiles_page(), "profiles")
            self.stack.add_named(self._build_settings_page(), "settings")

            # Bottom status bar
            self.status_label = Gtk.Label(xalign=0.0)
            self.status_label.add_css_class("llamapkg-statusbar")

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

            # Automatic Sims 4 Patch Detected alert banner (shown when GameVersion.txt changed)
            self.patch_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.patch_banner.add_css_class("llamapkg-card")
            self.patch_banner.set_margin_start(14)
            self.patch_banner.set_margin_end(14)
            self.patch_banner.set_margin_top(6)
            self.patch_banner.append(make_gtk_image("warning", Gtk, Gdk, GLib, size=18))
            self.patch_banner_label = Gtk.Label(label="", xalign=0.0, wrap=True)
            self.patch_banner_label.set_hexpand(True)
            self.patch_banner.append(self.patch_banner_label)

            btn_p_safe = make_gtk_icon_button(
                "warning",
                "Patch Day Safe Mode...",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Open Patch Day Safe Mode to safely disable script mods and dependents after this Sims 4 update",
                shortcut="Ctrl+Shift+P",
            )
            btn_p_safe.connect("clicked", lambda _: self._on_patch_day())
            self.patch_banner.append(btn_p_safe)

            btn_p_ack = self._make_plain_btn(
                "Acknowledge Patch",
                description="Record the new Sims 4 GameVersion.txt patch as acknowledged and dismiss this alert",
            )
            btn_p_ack.connect("clicked", lambda _: self._on_acknowledge_patch())
            self.patch_banner.append(btn_p_ack)

            self.patch_banner.set_visible(False)
            outer.append(self.patch_banner)

            # Live ~/Downloads Watcher banner (shown when new Sims 4 archives finish downloading)
            self.downloads_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.downloads_banner.add_css_class("llamapkg-card")
            self.downloads_banner.set_margin_start(14)
            self.downloads_banner.set_margin_end(14)
            self.downloads_banner.set_margin_top(6)
            self.downloads_banner.append(make_gtk_image("downloads", Gtk, Gdk, GLib, size=18))
            self.downloads_banner_label = Gtk.Label(label="", xalign=0.0, wrap=True)
            self.downloads_banner_label.set_hexpand(True)
            self.downloads_banner.append(self.downloads_banner_label)

            btn_dl_rev = make_gtk_icon_button(
                "downloads",
                "Review & Import",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Match newly downloaded archives against linked mods or pick an archive to install",
            )
            btn_dl_rev.connect("clicked", lambda _: self._on_downloads_banner_review())
            self.downloads_banner.append(btn_dl_rev)

            btn_dl_dis = self._make_plain_btn(
                "Dismiss",
                description="Dismiss this newly downloaded archives notification",
            )
            btn_dl_dis.connect("clicked", lambda _: self._on_dismiss_downloads_banner())
            self.downloads_banner.append(btn_dl_dis)

            self.downloads_banner.set_visible(False)
            outer.append(self.downloads_banner)

            self._seed_downloads_watcher()
            GLib.timeout_add_seconds(5, self._poll_downloads_watcher_timer)

            outer.append(self.stack)
            outer.append(self.status_label)

            if Adw is not None:
                toolbar_view = Adw.ToolbarView()
                toolbar_view.add_top_bar(header)
                toolbar_view.set_content(outer)
                win.set_content(toolbar_view)
            else:
                win.set_titlebar(header)
                win.set_child(outer)

            self._register_accels()
            self._refresh_all()
            self._load_settings_fields()
            self._set_status(f"{__app_name__} {__version__} — Ready (press F1 for keyboard shortcuts)")

            # Keyboard shortcut `P` opens Quick Preview Lightbox on Mods or Tray page
            key_ctrl = Gtk.EventControllerKey.new()

            def _on_win_key(_ctrl: Any, keyval: int, _keycode: int, state: Any) -> bool:
                if keyval in (Gdk.KEY_p, Gdk.KEY_P):
                    focus = win.get_focus()
                    if focus is not None and isinstance(focus, (Gtk.Editable, Gtk.TextView)):
                        return False
                    page_name = self.stack.get_visible_child_name()
                    if page_name == "mods":
                        self._open_quick_preview("mod")
                        return True
                    if page_name == "tray":
                        self._open_quick_preview("tray")
                        return True
                return False

            key_ctrl.connect("key-pressed", _on_win_key)
            win.add_controller(key_ctrl)
            win.present()

        # ── Page 1: Mods ─────────────────────────────────────────────────────

        def _build_mods_page(self) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_start(14)
            box.set_margin_end(14)
            box.set_margin_top(10)
            box.set_margin_bottom(10)

            toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            toolbar.add_css_class("llamapkg-card")

            self.search_entry = Gtk.SearchEntry()
            self.search_entry.set_hexpand(True)
            self.search_entry.set_placeholder_text(
                "Search mods by name, slug, filename, category, or source..."
            )
            set_gtk_a11y(
                self.search_entry,
                Gtk,
                label="Search mods",
                description="Filter installed mods by name, slug, inner filename, category, notes, dependencies, or source",
                shortcut="Ctrl+F",
            )
            self.search_entry.connect("search-changed", lambda _: self._refresh_mods())
            toolbar.append(self.search_entry)

            self._cat_choices = ["all", "uncategorized", *self.controller.category_options()]
            self.cat_dropdown = Gtk.DropDown.new_from_strings(self._cat_choices)
            set_gtk_a11y(
                self.cat_dropdown,
                Gtk,
                label="Filter by category",
                description="Filter the mods list by category or show all categories",
            )
            self.cat_dropdown.connect("notify::selected", lambda *_: self._refresh_mods())
            toolbar.append(self.cat_dropdown)

            self.state_dropdown = Gtk.DropDown.new_from_strings(self._state_choices)
            set_gtk_a11y(
                self.state_dropdown,
                Gtk,
                label="Filter by enabled state",
                description="Show all mods, only enabled mods, or only disabled mods",
            )
            self.state_dropdown.connect("notify::selected", lambda *_: self._refresh_mods())
            toolbar.append(self.state_dropdown)

            btn_vlist = Gtk.ToggleButton()
            btn_vlist.add_css_class("llamapkg-nav-btn")
            btn_vlist.set_child(make_gtk_image("view_list", Gtk, Gdk, GLib, size=16))
            set_gtk_a11y(
                btn_vlist,
                Gtk,
                label="Compact List View",
                description="Switch Mods view to compact list layout",
                shortcut="Ctrl+G",
            )

            btn_vgrid = Gtk.ToggleButton()
            btn_vgrid.add_css_class("llamapkg-nav-btn")
            btn_vgrid.set_group(btn_vlist)
            btn_vgrid.set_active(True)
            btn_vgrid.set_child(make_gtk_image("view_grid", Gtk, Gdk, GLib, size=16))
            set_gtk_a11y(
                btn_vgrid,
                Gtk,
                label="Visual Cover Card Grid View",
                description="Switch Mods view to visual cover photo card grid layout",
                shortcut="Ctrl+G",
            )

            def _switch_view(mode: str, btn: Any) -> None:
                if btn.get_active():
                    self._mods_view_mode = mode
                    if self.mods_view_stack is not None:
                        self.mods_view_stack.set_visible_child_name(mode)
                    self._refresh_mods()

            btn_vlist.connect("toggled", lambda b: _switch_view("list", b))
            btn_vgrid.connect("toggled", lambda b: _switch_view("grid", b))
            toolbar.append(btn_vlist)
            toolbar.append(btn_vgrid)

            mb_add, _ = self._make_menu_button(
                "add",
                "Add",
                [
                    (
                        "add",
                        "Add Mod Archive...",
                        self._on_add_mod,
                        "Add a mod archive or file (Ctrl+O) — or drag & drop files here",
                    ),
                    (
                        "folder",
                        "Add Mod Folder...",
                        self._on_add_mod_folder,
                        "Add an unzipped mod folder into Mods/ (Ctrl+Shift+O)",
                    ),
                    None,
                    (
                        "search",
                        "Search / Install Online...",
                        self._on_remote_install,
                        "Search CurseForge or install a mod directly by Mod ID or URL (Ctrl+I)",
                    ),
                    (
                        "adopt",
                        "Adopt Existing Mods...",
                        self._on_adopt,
                        "Preview and adopt existing unmanaged mods already sitting in The Sims 4/Mods/ (Ctrl+Shift+A)",
                    ),
                    (
                        "check",
                        "Auto-Match CurseForge...",
                        self._on_match_curseforge,
                        "Auto-match local & adopted mods against CurseForge by MurmurHash2 fingerprint (Ctrl+M)",
                    ),
                ],
                css_class="llamapkg-primary",
                accessible_label="Add or Import Mods",
                tooltip="Add a mod archive or folder, search online, adopt unmanaged mods, or auto-match CurseForge",
            )
            toolbar.append(mb_add)

            mb_updates, _ = self._make_menu_button(
                "update",
                "Updates",
                [
                    (
                        "update",
                        "Check for Updates...",
                        self._on_check_updates,
                        "Check linked CurseForge, Patreon, itch.io, and website mods for newer releases (Ctrl+U)",
                    ),
                    (
                        "downloads",
                        "Import from Downloads",
                        self._on_import_downloads,
                        "Scan your browser Downloads folder and import verified mod updates (Ctrl+D)",
                    ),
                    None,
                    (
                        "update",
                        "Version Rollback History...",
                        self._on_rollbacks_dialog,
                        "Inspect and roll back mods to their previous pre-update version in one click",
                    ),
                ],
                accessible_label="Mod Updates and Downloads",
                tooltip="Check linked mods for updates or import downloaded archives from ~/Downloads",
            )
            toolbar.append(mb_updates)
            box.append(toolbar)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            self.mods_listbox = Gtk.ListBox()
            self.mods_listbox.add_css_class("llamapkg-list")
            self.mods_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(self.mods_listbox)

            grid_scroll = Gtk.ScrolledWindow()
            grid_scroll.set_vexpand(True)
            self.mods_grid_flow = Gtk.FlowBox()
            self.mods_grid_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            self.mods_grid_flow.set_max_children_per_line(4)
            self.mods_grid_flow.set_min_children_per_line(2)
            self.mods_grid_flow.set_row_spacing(12)
            self.mods_grid_flow.set_column_spacing(12)
            self.mods_grid_flow.set_homogeneous(True)
            self.mods_grid_flow.set_valign(Gtk.Align.START)
            grid_scroll.set_child(self.mods_grid_flow)

            self.mods_view_stack = Gtk.Stack()
            self.mods_view_stack.set_vexpand(True)
            self.mods_view_stack.add_named(scrolled, "list")
            self.mods_view_stack.add_named(grid_scroll, "grid")
            self.mods_view_stack.set_visible_child_name("grid")
            box.append(self.mods_view_stack)

            # Contextual multi-select batch action bar (shown when 1+ mods are checked)
            self.mods_batch_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.mods_batch_bar.add_css_class("llamapkg-card")
            self.mods_batch_label = Gtk.Label(label="0 selected")
            self.mods_batch_label.add_css_class("llamapkg-pill")
            self.mods_batch_label.add_css_class("status-emerald")
            self.mods_batch_bar.append(self.mods_batch_label)

            btn_b_en = make_gtk_icon_button(
                "check",
                "Enable Selected",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Enable all checked mods at once",
            )
            btn_b_en.connect("clicked", lambda _: self._on_batch_set_enabled(True))
            self.mods_batch_bar.append(btn_b_en)

            btn_b_dis = make_gtk_icon_button(
                "warning",
                "Disable Selected",
                Gtk,
                Gdk,
                GLib,
                tooltip="Disable all checked mods at once (with dependency cascade)",
            )
            btn_b_dis.connect("clicked", lambda _: self._on_batch_set_enabled(False))
            self.mods_batch_bar.append(btn_b_dis)

            btn_b_cat = make_gtk_icon_button(
                "tag",
                "Tag Categories...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Add, replace, or remove categories across all checked mods",
            )
            btn_b_cat.connect("clicked", lambda _: self._on_batch_categories_dialog())
            self.mods_batch_bar.append(btn_b_cat)

            btn_b_prof = make_gtk_icon_button(
                "profiles",
                "Add to Profile...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Save or merge checked mods into a named mod profile",
            )
            btn_b_prof.connect("clicked", lambda _: self._on_batch_profile_dialog())
            self.mods_batch_bar.append(btn_b_prof)

            btn_b_trash = make_gtk_icon_button(
                "trash",
                "Trash Selected",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Move all checked mods to recoverable Trash",
            )
            btn_b_trash.connect("clicked", lambda _: self._on_batch_trash_mods())
            self.mods_batch_bar.append(btn_b_trash)

            bsp = Gtk.Box()
            bsp.set_hexpand(True)
            self.mods_batch_bar.append(bsp)

            btn_b_all = self._make_plain_btn(
                "Select All",
                description="Check all currently visible mods",
                shortcut="Ctrl+A",
            )
            btn_b_all.connect("clicked", lambda _: self._shortcut_select_all())
            self.mods_batch_bar.append(btn_b_all)

            btn_b_clr = self._make_plain_btn(
                "Clear",
                accessible_label="Clear Mod Selection",
                description="Uncheck all selected mods",
                shortcut="Esc",
            )
            btn_b_clr.connect("clicked", lambda _: self._clear_mods_selection())
            self.mods_batch_bar.append(btn_b_clr)

            self.mods_batch_bar.set_visible(False)
            box.append(self.mods_batch_bar)

            # Compact bottom bar: Trash + More actions menu
            bulk = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bulk_sp = Gtk.Box()
            bulk_sp.set_hexpand(True)
            bulk.append(bulk_sp)

            btn_trash = Gtk.Button()
            btn_trash.add_css_class("llamapkg-btn")
            tr_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tr_inner.append(make_gtk_image("trash", Gtk, Gdk, GLib, size=16))
            self.btn_trash_label = Gtk.Label(label="Trash")
            tr_inner.append(self.btn_trash_label)
            btn_trash.set_child(tr_inner)
            set_gtk_a11y(
                btn_trash,
                Gtk,
                label="Open Trash and Recovery",
                description="Open recoverable Trash to restore or permanently delete removed items",
                shortcut="Ctrl+Shift+T",
            )
            btn_trash.connect("clicked", lambda _: self._on_open_trash())
            bulk.append(btn_trash)

            mb_more, more_lbls = self._make_menu_button(
                "settings",
                "More",
                [
                    (
                        "image",
                        "Quick Preview",
                        lambda: self._open_quick_preview("mod"),
                        "Open Quick Preview Lightbox to flip through mods with arrow keys (P)",
                    ),
                    (
                        "info",
                        "Library Insights...",
                        self._on_library_insights_dialog,
                        "View Mods & Tray disk usage, largest files, script vs. CC counts, reclaimable space, and health score",
                    ),
                    (
                        "folder",
                        "Open Mods Folder",
                        self._on_open_mods_folder,
                        "Open The Sims 4 Mods folder in your file manager (Ctrl+L)",
                    ),
                    None,
                    (
                        "check",
                        "Enable All",
                        lambda: self._on_set_all(True),
                        "Enable all mods currently matching the active category filter",
                    ),
                    (
                        "warning",
                        "Disable All",
                        lambda: self._on_set_all(False),
                        "Disable all mods currently matching the active category filter",
                    ),
                    None,
                    (
                        "cache",
                        "Clear Game Cache",
                        lambda: self._on_clear_cache(False),
                        "Clear stale localthumbcache.package and cache folders in The Sims 4 user data directory",
                    ),
                ],
                accessible_label="More Mod Actions",
                tooltip="Quick Preview, Open Mods Folder, bulk Enable/Disable, and Clear Game Cache",
            )
            self.btn_en_all_label = more_lbls["Enable All"]
            self.btn_dis_all_label = more_lbls["Disable All"]
            bulk.append(mb_more)
            box.append(bulk)
            self._attach_drop_target(box, target="mods")
            return box

        def _attach_drop_target(self, widget: Any, *, target: str) -> None:
            """Enable drag-and-drop import of local archives, files, or folders onto a GTK4 page."""
            try:
                drop_type = getattr(Gdk, "FileList", Gio.File)
                dt = Gtk.DropTarget.new(drop_type, Gdk.DragAction.COPY)

                def _on_drop(_target: Any, value: Any, _x: float, _y: float) -> bool:
                    gfiles = value.get_files() if hasattr(value, "get_files") else [value]
                    local_paths = [
                        Path(gf.get_path())
                        for gf in gfiles
                        if gf is not None and gf.get_path()
                    ]
                    if not local_paths:
                        return False
                    imported, errors = self.controller.import_local_paths(
                        local_paths, target=target
                    )
                    if imported:
                        self._refresh_all()
                    label = "Tray item(s)" if target == "tray" else "mod(s)"
                    if imported and not errors:
                        self._set_status(
                            f"Imported {len(imported)} dropped {label}: {', '.join(imported[:4])}"
                        )
                    elif imported and errors:
                        self._set_status(
                            f"Imported {len(imported)} {label}; {len(errors)} failed: {errors[0]}"
                        )
                    elif errors:
                        self._set_status(f"Drop import error: {errors[0]}")
                    return bool(imported)

                dt.connect("drop", _on_drop)
                widget.add_controller(dt)
            except Exception:
                pass

        def _selected_dropdown_str(
            self, dropdown: Any, choices: list[str], default: str = "all"
        ) -> str:
            if dropdown is None:
                return default
            idx = dropdown.get_selected()
            return choices[idx] if 0 <= idx < len(choices) else default

        def _refresh_mods(self) -> None:
            while True:
                row = self.mods_listbox.get_row_at_index(0)
                if row is None:
                    break
                self.mods_listbox.remove(row)

            cat = self._selected_dropdown_str(self.cat_dropdown, self._cat_choices, "all")
            if self.btn_en_all_label is not None and self.btn_dis_all_label is not None:
                if cat == "all":
                    self.btn_en_all_label.set_label("Enable All")
                    self.btn_dis_all_label.set_label("Disable All")
                else:
                    self.btn_en_all_label.set_label(f"Enable {cat}")
                    self.btn_dis_all_label.set_label(f"Disable {cat}")
            state = self._selected_dropdown_str(self.state_dropdown, self._state_choices, "all")

            mods = self.controller.list_mods(
                search=self.search_entry.get_text(),
                category=cat,
                state=state,
            )
            self._visible_mod_slugs = [m.slug for m in mods]
            self._selected_mod_slugs &= set(self._visible_mod_slugs)
            self._sync_mods_batch_bar()
            if not mods:
                empty = Gtk.Label(
                    label="No mods match the current filter — click 'Add Mod' or 'Adopt' to get started."
                )
                empty.add_css_class("llamapkg-subtitle")
                empty.set_margin_top(24)
                empty.set_margin_bottom(24)
                self.mods_listbox.append(empty)
                if self._mods_view_mode == "grid" and self.mods_grid_flow is not None:
                    self._refresh_mods_grid(mods)
                return

            for mod in mods:
                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                row_box.set_margin_start(10)
                row_box.set_margin_end(10)
                row_box.set_margin_top(6)
                row_box.set_margin_bottom(6)

                chk_sel = Gtk.CheckButton()
                chk_sel.set_active(mod.slug in self._selected_mod_slugs)
                chk_sel.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    chk_sel,
                    Gtk,
                    label=f"Select {mod.name} for batch actions",
                    description=f"Include {mod.name} ({mod.slug}) in multi-select batch operations",
                )
                chk_sel.connect("toggled", self._make_mod_select_cb(mod.slug))
                row_box.append(chk_sel)

                switch = Gtk.Switch()
                switch.set_active(mod.enabled)
                switch.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    switch,
                    Gtk,
                    label=f"Enable or disable {mod.name}",
                    description=f"Toggle mod {mod.name} ({mod.slug}) enabled or disabled in The Sims 4 Mods folder",
                )
                switch.connect("state-set", self._make_toggle_cb(mod.slug))
                row_box.append(switch)

                text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                text_col.set_hexpand(True)
                title_lbl = Gtk.Label(label=f"{mod.name}", xalign=0.0)
                title_lbl.add_css_class("llamapkg-brand-title")
                sub_lbl = Gtk.Label(
                    label=f"{mod.slug} · v{mod.version} · {len(mod.files)} file(s)",
                    xalign=0.0,
                )
                sub_lbl.add_css_class("llamapkg-subtitle")
                text_col.append(title_lbl)
                text_col.append(sub_lbl)
                row_box.append(text_col)

                # Colored category pills (supports multiple categories per mod)
                if mod.categories:
                    cat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                    cat_box.set_valign(Gtk.Align.CENTER)
                    for cat_name in mod.categories:
                        cat_pill = Gtk.Label(label=cat_name)
                        cat_pill.add_css_class("llamapkg-pill")
                        if cat_name in CATEGORY_COLORS:
                            cat_pill.add_css_class(f"cat-{cat_name}")
                        cat_box.append(cat_pill)
                    row_box.append(cat_box)

                # Source pill
                src_pill = Gtk.Label(label=mod.source_provider)
                src_pill.add_css_class("llamapkg-pill")
                src_pill.add_css_class("source-pill")
                src_pill.set_valign(Gtk.Align.CENTER)
                row_box.append(src_pill)

                btn_info = make_gtk_icon_button(
                    "info",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=15,
                    accessible_label=f"Inspect {mod.name}",
                    tooltip=f"Inspect files, SHA-256 hashes, mesh polygons, and metadata for {mod.slug}",
                )
                btn_info.connect("clicked", lambda _, s=mod.slug: self._on_inspect_mod(s))
                row_box.append(btn_info)

                btn_edit = make_gtk_icon_button(
                    "edit",
                    "Edit",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=15,
                    accessible_label=f"Edit {mod.name}",
                    tooltip=f"Edit name, slug, categories, dependencies, notes, or remote source link for {mod.slug}",
                )
                btn_edit.connect("clicked", lambda _, s=mod.slug: self._on_edit_mod(s))
                row_box.append(btn_edit)

                if mod.source_url:
                    btn_open = make_gtk_icon_button(
                        "open",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=15,
                        accessible_label=f"Open web page for {mod.name}",
                        tooltip=f"Open {mod.source_url} in your web browser",
                    )
                    btn_open.connect("clicked", lambda _, s=mod.slug: self._on_open_url(s))
                    row_box.append(btn_open)

                btn_rm = make_gtk_icon_button(
                    "trash",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-danger",
                    icon_size=15,
                    accessible_label=f"Move {mod.name} to Trash",
                    tooltip=f"Move {mod.slug} to recoverable Trash",
                )
                btn_rm.connect("clicked", lambda _, s=mod.slug: self._on_remove_mod(s))
                row_box.append(btn_rm)

                self._attach_mod_context_menu(row_box, mod.slug)
                self.mods_listbox.append(row_box)

            if self._mods_view_mode == "grid" and self.mods_grid_flow is not None:
                self._refresh_mods_grid(mods)

        def _load_gtk_texture(self, cover_path: Path) -> Any | None:
            """Decode a cover image into a Gdk.Texture, transcoding WebP/exotic formats if needed."""
            data = self.controller.get_gtk_compatible_cover_bytes(cover_path, force_transcode=False)
            if data:
                try:
                    tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
                    if tex.get_width() > 0 and tex.get_height() > 0:
                        return tex
                except Exception:
                    pass
            # Retry with forced PNG transcode (handles CMYK JPEGs, AVIF, misnamed WebP, etc.).
            fallback_png = self.controller.get_gtk_compatible_cover_bytes(
                cover_path, force_transcode=True
            )
            if fallback_png:
                try:
                    tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(fallback_png))
                    if tex.get_width() > 0 and tex.get_height() > 0:
                        return tex
                except Exception:
                    pass
            return None

        def _make_cover_widget(
            self,
            cover_path: Path | None,
            *,
            width: int,
            height: int,
            fallback_icon: str = "mods",
        ) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.add_css_class("llamapkg-card-cover")
            box.set_size_request(width, height)
            box.set_halign(Gtk.Align.FILL)
            box.set_valign(Gtk.Align.CENTER)
            if cover_path is not None and cover_path.is_file():
                tex = self._load_gtk_texture(cover_path)
                if tex is not None:
                    pic = Gtk.Picture.new_for_paintable(tex)
                    pic.set_size_request(width, height)
                    pic.set_hexpand(True)
                    pic.set_vexpand(True)
                    pic.set_can_shrink(True)
                    if hasattr(Gtk, "ContentFit"):
                        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                    box.append(pic)
                    return box
            placeholder = make_gtk_image(fallback_icon, Gtk, Gdk, GLib, size=min(48, height - 16))
            placeholder.set_vexpand(True)
            placeholder.set_halign(Gtk.Align.CENTER)
            placeholder.set_valign(Gtk.Align.CENTER)
            box.append(placeholder)
            return box

        def _refresh_mods_grid(self, mods: list[Any]) -> None:
            while True:
                child = self.mods_grid_flow.get_child_at_index(0)
                if child is None:
                    break
                self.mods_grid_flow.remove(child)

            if not mods:
                empty = Gtk.Label(
                    label="No mods match the current filter — click 'Add Mod', 'Search / Install', or 'Adopt'."
                )
                empty.add_css_class("llamapkg-subtitle")
                empty.set_margin_top(24)
                self.mods_grid_flow.append(empty)
                return

            compat_map = self.controller.get_cached_compat_map()
            for mod in mods:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.add_css_class("llamapkg-mod-card")
                card.set_size_request(220, 240)

                cover_path = self.controller.get_mod_cover_path(mod.slug)
                card.append(self._make_cover_widget(cover_path, width=210, height=120))

                title_lbl = Gtk.Label(label=mod.name, xalign=0.0, ellipsize=3)
                title_lbl.add_css_class("llamapkg-brand-title")
                card.append(title_lbl)

                sub_lbl = Gtk.Label(
                    label=f"{mod.slug} · {mod.version} · {len(mod.files)}f",
                    xalign=0.0,
                    ellipsize=3,
                )
                sub_lbl.add_css_class("llamapkg-subtitle")
                card.append(sub_lbl)

                pills_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                for cat_name in mod.categories[:2]:
                    cp = Gtk.Label(label=cat_name)
                    cp.add_css_class("llamapkg-pill")
                    if cat_name in CATEGORY_COLORS:
                        cp.add_css_class(f"cat-{cat_name}")
                    pills_row.append(cp)
                sp = Gtk.Label(label=mod.source_provider)
                sp.add_css_class("llamapkg-pill")
                sp.add_css_class("source-pill")
                pills_row.append(sp)
                cm = compat_map.get(mod.slug.lower())
                if cm is not None and cm.status != "unknown":
                    cmp_lbl = Gtk.Label(label=cm.badge_label)
                    cmp_lbl.add_css_class("llamapkg-pill")
                    cmp_css = {
                        "broken": "status-coral",
                        "needs_update": "status-amber",
                        "updated": "source-pill",
                        "compatible": "status-emerald",
                    }.get(cm.status, "")
                    if cmp_css:
                        cmp_lbl.add_css_class(cmp_css)
                    tip_bits = [
                        f"Patch status: {cm.badge_label}",
                        cm.version_note or "",
                        cm.notes or "",
                    ]
                    cmp_lbl.set_tooltip_text("\n".join(b for b in tip_bits if b))
                    pills_row.append(cmp_lbl)
                card.append(pills_row)

                foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                chk_card = Gtk.CheckButton()
                chk_card.set_active(mod.slug in self._selected_mod_slugs)
                chk_card.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    chk_card,
                    Gtk,
                    label=f"Select {mod.name} for batch actions",
                    description=f"Include {mod.name} ({mod.slug}) in multi-select batch operations",
                )
                chk_card.connect("toggled", self._make_mod_select_cb(mod.slug))
                foot.append(chk_card)

                sw = Gtk.Switch()
                sw.set_active(mod.enabled)
                sw.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    sw,
                    Gtk,
                    label=f"Enable or disable {mod.name}",
                    description=f"Toggle mod {mod.name} ({mod.slug}) enabled or disabled",
                )
                sw.connect("state-set", self._make_toggle_cb(mod.slug))
                foot.append(sw)

                spacer = Gtk.Box()
                spacer.set_hexpand(True)
                foot.append(spacer)

                b_info = make_gtk_icon_button(
                    "info",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=14,
                    accessible_label=f"Inspect {mod.name}",
                    tooltip=f"Inspect files and metadata for {mod.slug}",
                )
                b_info.connect("clicked", lambda _, s=mod.slug: self._on_inspect_mod(s))
                foot.append(b_info)

                b_edit = make_gtk_icon_button(
                    "edit",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=14,
                    accessible_label=f"Edit {mod.name}",
                    tooltip=f"Edit name, categories, dependencies, notes, and remote link for {mod.slug}",
                )
                b_edit.connect("clicked", lambda _, s=mod.slug: self._on_edit_mod(s))
                foot.append(b_edit)

                b_rm = make_gtk_icon_button(
                    "trash",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-danger",
                    icon_size=14,
                    accessible_label=f"Move {mod.name} to Trash",
                    tooltip=f"Move {mod.slug} to recoverable Trash",
                )
                b_rm.connect("clicked", lambda _, s=mod.slug: self._on_remove_mod(s))
                foot.append(b_rm)

                card.append(foot)
                self._attach_mod_context_menu(card, mod.slug)
                self.mods_grid_flow.append(card)

        def _make_mod_select_cb(self, slug: str) -> Callable[[Any], None]:
            def _cb(btn: Any) -> None:
                if btn.get_active():
                    self._selected_mod_slugs.add(slug)
                else:
                    self._selected_mod_slugs.discard(slug)
                self._sync_mods_batch_bar()

            return _cb

        def _sync_mods_batch_bar(self) -> None:
            if self.mods_batch_bar is None or self.mods_batch_label is None:
                return
            cnt = len(self._selected_mod_slugs)
            self.mods_batch_bar.set_visible(cnt > 0)
            if cnt > 0:
                self.mods_batch_label.set_label(f"{cnt} selected")

        def _clear_mods_selection(self) -> None:
            self._selected_mod_slugs.clear()
            self._refresh_mods()
            self._set_status("Cleared mod selection.")

        def _on_batch_set_enabled(self, enabled: bool) -> None:
            slugs = [s for s in self._visible_mod_slugs if s in self._selected_mod_slugs]
            if not slugs:
                return
            try:
                res = self.controller.batch_set_enabled(slugs, enabled, cascade_dependents=True)
                self._refresh_all()
                verb = "Enabled" if enabled else "Disabled"
                msg = f"{verb} {len(res.succeeded)} selected mod(s)."
                if res.warnings:
                    msg += " " + "; ".join(res.warnings)
                self._set_status(msg)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_batch_trash_mods(self) -> None:
            slugs = [s for s in self._visible_mod_slugs if s in self._selected_mod_slugs]
            if not slugs:
                return
            try:
                res = self.controller.batch_remove_mods(slugs, permanent=False)
                self._selected_mod_slugs.clear()
                self._refresh_all()
                self._set_status(
                    f"Moved {len(res.succeeded)} selected mod(s) to Trash (recoverable)."
                )
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_batch_categories_dialog(self) -> None:
            slugs = [s for s in self._visible_mod_slugs if s in self._selected_mod_slugs]
            if not slugs:
                return
            dlg = Gtk.Window(
                title=f"Batch Edit Categories ({len(slugs)} mods) — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(520, 340)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label=f"Update categories on {len(slugs)} selected mod(s).", xalign=0.0, wrap=True
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            modes = [
                ("add", "Add selected tags (keep existing)"),
                ("replace", "Replace all tags on selected mods"),
                ("remove", "Remove selected tags from mods"),
            ]
            mode_dd = Gtk.DropDown.new_from_strings([m[1] for m in modes])
            set_gtk_a11y(
                mode_dd,
                Gtk,
                label="Batch category action mode",
                description="Choose whether to add, replace, or remove selected category tags",
            )
            outer.append(mode_dd)

            cat_flow = Gtk.FlowBox()
            cat_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            cat_flow.set_max_children_per_line(4)
            cat_flow.set_row_spacing(6)
            cat_flow.set_column_spacing(6)
            cat_toggles: dict[str, Any] = {}
            for cname in self.controller.category_options():
                tbtn = Gtk.ToggleButton(label=cname)
                tbtn.add_css_class("llamapkg-cat-toggle")
                cat_toggles[cname] = tbtn
                cat_flow.append(tbtn)
            outer.append(cat_flow)

            e_custom = Gtk.Entry()
            e_custom.set_placeholder_text("Optional comma-separated custom tags")
            set_gtk_a11y(
                e_custom,
                Gtk,
                label="Custom category tags",
                description="Optional comma-separated custom tags to apply",
            )
            outer.append(e_custom)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.set_halign(Gtk.Align.END)
            btn_cancel = self._make_plain_btn(
                "Cancel", description="Cancel batch category update", shortcut="Esc"
            )
            btn_cancel.connect("clicked", lambda _: dlg.close())
            bar.append(btn_cancel)

            btn_apply = make_gtk_icon_button(
                "tag",
                "Apply to Selected",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Apply chosen category changes to all checked mods",
            )

            def _do_apply(_: Any) -> None:
                cats = [c for c, b in cat_toggles.items() if b.get_active()]
                cats.extend(parse_categories(e_custom.get_text()))
                mode = modes[mode_dd.get_selected()][0]
                res = self.controller.batch_update_categories(
                    slugs, parse_categories(cats), mode=mode
                )
                dlg.close()
                self._refresh_all()
                self._set_status(
                    f"Updated categories on {len(res.succeeded)} mod(s) ({len(res.skipped)} unchanged)."
                )

            btn_apply.connect("clicked", _do_apply)
            bar.append(btn_apply)
            outer.append(bar)
            dlg.set_child(outer)
            dlg.present()

        def _on_batch_profile_dialog(self) -> None:
            slugs = [s for s in self._visible_mod_slugs if s in self._selected_mod_slugs]
            if not slugs:
                return
            dlg = Gtk.Window(
                title=f"Add {len(slugs)} Mod(s) to Profile — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(460, 220)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            lbl = Gtk.Label(label="Profile Name (existing or new):", xalign=0.0)
            e_name = Gtk.Entry()
            e_name.set_placeholder_text("e.g. realism, cas-haul, pre-patch")
            existing_names = [p.name for p in self.controller.list_profiles()]
            if existing_names:
                e_name.set_text(existing_names[0])
            set_gtk_a11y(
                e_name,
                Gtk,
                label="Target profile name",
                description="Enter an existing profile name to merge into, or a new profile name",
                labelled_by=lbl,
            )
            outer.append(lbl)
            outer.append(e_name)

            modes = [
                ("add", "Add selected mods into profile (merge)"),
                ("replace", "Create / replace profile with ONLY selected mods"),
            ]
            mode_dd = Gtk.DropDown.new_from_strings([m[1] for m in modes])
            set_gtk_a11y(
                mode_dd,
                Gtk,
                label="Profile update mode",
                description="Choose whether to merge into or replace the target profile",
            )
            outer.append(mode_dd)

            err_lbl = Gtk.Label(xalign=0.0)
            err_lbl.add_css_class("llamapkg-subtitle")
            outer.append(err_lbl)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.set_halign(Gtk.Align.END)
            btn_cancel = self._make_plain_btn(
                "Cancel", description="Cancel adding mods to a profile", shortcut="Esc"
            )
            btn_cancel.connect("clicked", lambda _: dlg.close())
            bar.append(btn_cancel)

            btn_save = make_gtk_icon_button(
                "save",
                "Save to Profile",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Save the selected mods to the chosen profile",
            )

            def _do_save(*_: Any) -> None:
                try:
                    mode = modes[mode_dd.get_selected()][0]
                    prof = self.controller.batch_save_to_profile(
                        slugs, e_name.get_text(), mode=mode
                    )
                    dlg.close()
                    self._refresh_all()
                    self._set_status(
                        f"Saved profile {prof.name!r} with {len(prof.enabled_mods)} mod(s)."
                    )
                except Exception as exc:
                    err_lbl.set_label(f"Error: {exc}")

            btn_save.connect("clicked", _do_save)
            e_name.connect("activate", _do_save)
            bar.append(btn_save)
            outer.append(bar)
            dlg.set_child(outer)
            dlg.present()

        def _make_toggle_cb(self, slug: str) -> Callable[[Any, bool], bool]:
            def _cb(_switch: Any, desired: bool) -> bool:
                try:
                    mod = self.controller.db.get_mod(slug)
                    if mod is not None and mod.enabled != desired:
                        self.controller.toggle_mod(slug, cascade_dependents=True)
                        self._refresh_all()
                        msg = f"{'Enabled' if desired else 'Disabled'} {slug}."
                        if self.controller.last_dependency_warning:
                            msg += f" {self.controller.last_dependency_warning}"
                        self._set_status(msg)
                    return False
                except Exception as exc:
                    self._set_status(f"Error: {exc}")
                    return True

            return _cb

        def _install_mod_with_security_guard(self, path: Path, *, is_folder: bool = False) -> None:
            from llamapkg.security import SecurityThreatError

            try:
                rep = self.controller.add_mod(path)
                self._refresh_all()
                kind = "mod folder " if is_folder else ""
                self._set_status(f"Added {kind}{rep.mod.slug} ({len(rep.mod.files)} file(s)).")
            except SecurityThreatError as sec_exc:
                dlg = Gtk.Window(
                    title=f"Security Warning — Unsafe Mod Blocked — {__app_name__}",
                    transient_for=self.window,
                    modal=True,
                )
                dlg.set_default_size(580, 320)
                outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
                outer.set_margin_start(14)
                outer.set_margin_end(14)
                outer.set_margin_top(14)
                outer.set_margin_bottom(14)

                lines = [
                    f"LlamaPkg's 3-Layer Security Scanner blocked '{path.name}' "
                    f"({sec_exc.report.critical_count} critical finding(s)):"
                ]
                for f in sec_exc.report.findings[:6]:
                    if f.severity == "critical":
                        loc = (
                            f"{f.relative_path}::{f.member_path}"
                            if f.member_path
                            else f.relative_path
                        )
                        lines.append(f"• [{f.layer}] {f.title} ({loc})")
                lines.append("\nOnly override if you are 100% certain this mod is safe.")
                msg_lbl = Gtk.Label(label="\n".join(lines), xalign=0.0, wrap=True)
                outer.append(msg_lbl)

                btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                btn_bar.set_halign(Gtk.Align.END)
                btn_cancel = self._make_plain_btn(
                    "Keep Blocked (Recommended)",
                    description="Cancel installing this flagged mod archive",
                    shortcut="Esc",
                )
                btn_cancel.connect("clicked", lambda _: dlg.close())
                btn_bar.append(btn_cancel)

                btn_override = make_gtk_icon_button(
                    "warning",
                    "Install Anyway (Override)",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-danger",
                    tooltip="Override the security scanner and install this flagged mod anyway",
                )

                def _override(_: Any) -> None:
                    dlg.close()
                    try:
                        rep = self.controller.add_mod(path, allow_unsafe=True)
                        self._refresh_all()
                        self._set_status(
                            f"Installed {rep.mod.slug} with security override ({len(rep.mod.files)} file(s))."
                        )
                    except Exception as exc:
                        self._set_status(f"Override install failed: {exc}")

                btn_override.connect("clicked", _override)
                btn_bar.append(btn_override)
                outer.append(btn_bar)
                self._attach_esc_close(dlg)
                dlg.set_child(outer)
                dlg.present()
                self._set_status(
                    f"Blocked unsafe mod '{path.name}' ({sec_exc.report.critical_count} critical finding(s)).",
                    urgent=True,
                )
            except Exception as exc:
                self._set_status(f"Add error: {exc}")

        def _on_add_mod(self) -> None:
            dialog = Gtk.FileDialog(title="Select Sims 4 Mod Archive or File")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is None:
                        return
                    local = gfile.get_path()
                    if local:
                        self._install_mod_with_security_guard(Path(local), is_folder=False)
                except Exception as exc:
                    self._set_status(f"Add cancelled/error: {exc}")

            dialog.open(self.window, None, _done)

        def _on_add_mod_folder(self) -> None:
            dialog = Gtk.FileDialog(title="Select Unzipped Sims 4 Mod Folder")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.select_folder_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._install_mod_with_security_guard(
                            Path(gfile.get_path()), is_folder=True
                        )
                except Exception as exc:
                    self._set_status(f"Add folder cancelled/error: {exc}")

            dialog.select_folder(self.window, None, _done)

        def _browse_file(self, target_entry: Any, title: str) -> None:
            dialog = Gtk.FileDialog(title=title)

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        target_entry.set_text(gfile.get_path())
                except Exception:
                    pass

            dialog.open(self.window, None, _done)

        def _on_adopt(self) -> None:
            dlg = Gtk.Window(
                title=f"Adopt Existing Mods — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(800, 540)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            opts_card.add_css_class("llamapkg-card")
            o_hdr = Gtk.Label(label="Adoption Options", xalign=0.0)
            o_hdr.add_css_class("llamapkg-brand-title")
            opts_card.append(o_hdr)

            def _opt_row(lbl_text: str, widget: Any) -> Any:
                r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                lbl = Gtk.Label(label=lbl_text, xalign=0.0)
                lbl.set_size_request(155, -1)
                widget.set_hexpand(True)
                r.append(lbl)
                r.append(widget)
                return r

            e_group = Gtk.Entry()
            e_group.set_placeholder_text(
                "Optional slug to bundle loose top-level CC (e.g. loose-cc); blank keeps separate"
            )
            e_cats = Gtk.Entry()
            e_cats.set_placeholder_text("Optional default categories (comma-separated, e.g. cas, build-buy)")
            opts_card.append(_opt_row("Group Loose CC As:", e_group))
            opts_card.append(_opt_row("Default Categories:", e_cats))

            flat_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            chk_flat = Gtk.CheckButton(label="Keep files flat directly inside Mods/ (--flat)")
            chk_flat.set_hexpand(True)
            btn_prev = make_gtk_icon_button(
                "search",
                "Refresh Preview",
                Gtk,
                Gdk,
                GLib,
                tooltip="Re-scan Mods/ and refresh the dry-run adoption preview",
            )
            flat_bar.append(chk_flat)
            flat_bar.append(btn_prev)
            opts_card.append(flat_bar)
            outer.append(opts_card)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            prev_list = Gtk.ListBox()
            prev_list.add_css_class("llamapkg-list")
            prev_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(prev_list)
            outer.append(scrolled)

            feedback = Gtk.Label(label="", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Adopt Existing Mods dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)

            btn_adopt = make_gtk_icon_button(
                "adopt",
                "Adopt Mods",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Move previewed unmanaged files into LlamaPkg staging and manage them via symlinks",
            )
            bar.append(btn_adopt)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _render(rep: Any) -> None:
                while True:
                    row = prev_list.get_row_at_index(0)
                    if row is None:
                        break
                    prev_list.remove(row)

                if not rep.adopted and not rep.skipped:
                    empty = Gtk.Label(
                        label="Everything in Mods/ is already managed by LlamaPkg (no unmanaged mods found)."
                    )
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(20)
                    empty.set_margin_bottom(20)
                    prev_list.append(empty)

                for cand in rep.adopted:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(5)
                    rbox.set_margin_bottom(5)
                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(
                        label=f"{cand.display_name} ({cand.slug}) · {cand.file_count} file(s)",
                        xalign=0.0,
                    )
                    t_lbl.add_css_class("llamapkg-brand-title")
                    notes = []
                    if cand.hoisted_scripts:
                        notes.append(f"hoists {len(cand.hoisted_scripts)} deep .ts4script(s)")
                    notes.extend(cand.warnings)
                    if not notes:
                        notes.append(", ".join(cand.source_paths[:3]))
                    s_lbl = Gtk.Label(label="; ".join(notes), xalign=0.0, wrap=True)
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    pill = Gtk.Label(label="Adopted" if not rep.dry_run else "Adopt")
                    pill.add_css_class("llamapkg-pill")
                    pill.add_css_class("status-emerald")
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)
                    prev_list.append(rbox)

                for sk in rep.skipped:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(5)
                    rbox.set_margin_bottom(5)
                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=sk.rel_path, xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(label=sk.reason, xalign=0.0, wrap=True)
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    pill = Gtk.Label(label="Skipped")
                    pill.add_css_class("llamapkg-pill")
                    pill.add_css_class("status-amber")
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)
                    prev_list.append(rbox)

                total_files = sum(c.file_count for c in rep.adopted)
                if rep.dry_run:
                    btn_adopt.set_sensitive(bool(rep.adopted))
                    feedback.set_label(
                        f"Dry-run preview: {len(rep.adopted)} mod(s) ({total_files} file(s)) ready, "
                        f"{len(rep.skipped)} skipped."
                    )
                else:
                    btn_adopt.set_sensitive(False)
                    msg = f"Adopted {len(rep.adopted)} mod(s) ({total_files} file(s)), {len(rep.skipped)} skipped."
                    feedback.set_label(msg)
                    self._refresh_all()
                    self._set_status(msg)

            def _run(dry_run: bool) -> None:
                try:
                    rep = self.controller.adopt(
                        dry_run=dry_run,
                        group_loose=e_group.get_text(),
                        categories=e_cats.get_text(),
                        flat=chk_flat.get_active(),
                    )
                    _render(rep)
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")
                    btn_adopt.set_sensitive(False)

            btn_prev.connect("clicked", lambda _: _run(True))
            btn_adopt.connect("clicked", lambda _: _run(False))
            dlg.set_child(outer)
            dlg.present()
            _run(True)

        def _on_open_url(self, slug: str) -> None:
            _, msg = self.controller.open_mod_page(slug)
            self._set_status(msg)

        def _on_open_mods_folder(self) -> None:
            _, msg = self.controller.open_mods_folder()
            self._set_status(msg)

        def _on_inspect_mod(self, slug: str) -> None:
            try:
                info = self.controller.inspect_mod(slug)
            except Exception as exc:
                self._set_status(f"Error: {exc}")
                return

            mod = info.mod
            dlg = Gtk.Window(
                title=f"Mod Info — {mod.name}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(800, 560)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            # Metadata summary card
            meta_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            meta_card.add_css_class("llamapkg-card")

            hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_lbl = Gtk.Label(label=f"{mod.name} ({mod.slug})", xalign=0.0)
            title_lbl.add_css_class("llamapkg-brand-title")
            title_lbl.set_hexpand(True)
            hdr_row.append(title_lbl)

            st_pill = Gtk.Label(label="Enabled" if mod.enabled else "Disabled")
            st_pill.add_css_class("llamapkg-pill")
            st_pill.add_css_class("status-emerald" if mod.enabled else "source-pill")
            hdr_row.append(st_pill)
            meta_card.append(hdr_row)

            cats_txt = ", ".join(mod.categories) if mod.categories else "(none)"
            size_txt = format_size_bytes(info.total_size_bytes)
            src_txt = f"{mod.source_provider}"
            if mod.source_id:
                src_txt += f" · id={mod.source_id}"
            if mod.source_file_id:
                src_txt += f" · file={mod.source_file_id}"
            if mod.source_url:
                src_txt += f" · {mod.source_url}"

            meta_lines = [
                f"Version: {mod.version} · Deploy: {mod.deploy_mode} · {len(info.files)} file(s) ({size_txt})",
                f"Categories: {cats_txt}",
            ]
            if mod.game_version:
                meta_lines.append(f"Game Patch: The Sims 4 {mod.game_version}")
            if info.mesh_summary:
                meta_lines.append(f"Mesh Polygons: {info.mesh_summary}")
            if mod.requires:
                miss_set = set(info.missing_requires)
                dis_set = set(info.disabled_requires)
                req_tags = [
                    f"{r} [MISSING]" if r in miss_set else (f"{r} [DISABLED]" if r in dis_set else f"{r} [OK]")
                    for r in mod.requires
                ]
                meta_lines.append(f"Requires: {', '.join(req_tags)}")
            if info.dependents:
                meta_lines.append(f"Required By: {', '.join(info.dependents)}")
            if mod.notes:
                meta_lines.append(f"Notes: {mod.notes}")
            meta_lines.extend(
                (
                    f"Source: {src_txt}",
                    f"Archive SHA-256: {mod.archive_sha256 or '-'}",
                    f"Staging Folder: {info.staging_dir}",
                    f"Installed: {mod.installed_at[:19].replace('T', ' ')} UTC · Updated: {mod.updated_at[:19].replace('T', ' ')} UTC",
                )
            )
            rollbacks = self.controller.list_rollback_snapshots(mod.slug)
            if rollbacks:
                rb_txt = ", ".join(f"{r.version} ({r.captured_at[:10]})" for r in rollbacks[:3])
                meta_lines.append(f"Rollback History: {len(rollbacks)} snapshot(s) — {rb_txt}")
            for line in meta_lines:
                lbl = Gtk.Label(label=line, xalign=0.0, wrap=True, selectable=True)
                lbl.add_css_class("llamapkg-subtitle")
                meta_card.append(lbl)
            if mod.alt_links:
                alt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                alt_lbl = Gtk.Label(label="Alternate Links:", xalign=0.0)
                alt_lbl.add_css_class("llamapkg-subtitle")
                alt_row.append(alt_lbl)
                for al in mod.alt_links:
                    btn_al = make_gtk_icon_button(
                        "open",
                        f"{al['label']} ({al['provider']})",
                        Gtk,
                        Gdk,
                        GLib,
                        tooltip=f"Open alternate link {al['label']}: {al['url']}",
                    )
                    btn_al.connect(
                        "clicked",
                        lambda _b, u=al["url"]: self._set_status(self.controller.open_url(u)[1]),
                    )
                    alt_row.append(btn_al)
                meta_card.append(alt_row)
            outer.append(meta_card)

            # Files list
            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            files_list = Gtk.ListBox()
            files_list.add_css_class("llamapkg-list")
            files_list.set_selection_mode(Gtk.SelectionMode.NONE)

            for entry in info.files:
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                rbox.set_margin_start(10)
                rbox.set_margin_end(10)
                rbox.set_margin_top(5)
                rbox.set_margin_bottom(5)

                type_pill = Gtk.Label(label=entry.file_type)
                type_pill.add_css_class("llamapkg-pill")
                type_pill.add_css_class(
                    "status-amber" if entry.file_type == "ts4script" else "source-pill"
                )
                type_pill.set_valign(Gtk.Align.CENTER)
                rbox.append(type_pill)

                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                p_lbl = Gtk.Label(label=entry.rel_mods_path, xalign=0.0)
                p_lbl.add_css_class("llamapkg-brand-title")
                sha_short = entry.sha256[:16] + "..." if len(entry.sha256) > 16 else (entry.sha256 or "-")
                sub_lbl = Gtk.Label(
                    label=f"{format_size_bytes(entry.size_bytes)} · sha256: {sha_short}",
                    xalign=0.0,
                )
                sub_lbl.add_css_class("llamapkg-subtitle")
                col.append(p_lbl)
                col.append(sub_lbl)
                rbox.append(col)

                status_pill = Gtk.Label(label=entry.status_label)
                status_pill.add_css_class("llamapkg-pill")
                if entry.deployed_exists:
                    status_pill.add_css_class("status-emerald")
                elif entry.staged_exists:
                    status_pill.add_css_class("source-pill")
                else:
                    status_pill.add_css_class("status-amber")
                status_pill.set_valign(Gtk.Align.CENTER)
                rbox.append(status_pill)
                files_list.append(rbox)

            scrolled.set_child(files_list)
            outer.append(scrolled)

            # Footer buttons
            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_stage = make_gtk_icon_button(
                "folder",
                "Open Staging Folder",
                Gtk,
                Gdk,
                GLib,
                tooltip="Open this mod's staged files directory in your default file manager",
            )
            btn_stage.connect(
                "clicked",
                lambda _: self._set_status(self.controller.open_mod_staging_folder(mod.slug)[1]),
            )
            bar.append(btn_stage)

            if mod.source_url:
                btn_url = make_gtk_icon_button(
                    "open",
                    "Open Remote Page",
                    Gtk,
                    Gdk,
                    GLib,
                    tooltip="Open this mod's linked remote web page in your browser",
                )
                btn_url.connect("clicked", lambda _: self._on_open_url(mod.slug))
                bar.append(btn_url)

            if rollbacks:
                latest_rb = rollbacks[0]
                btn_rb = make_gtk_icon_button(
                    "update",
                    f"Roll Back ({latest_rb.version})...",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-amber",
                    tooltip=f"Open pre-update version rollback history for {mod.name} (latest snapshot: {latest_rb.version})",
                )
                btn_rb.connect(
                    "clicked",
                    lambda _b, s=mod.slug: (dlg.close(), self._on_rollbacks_dialog(slug=s)),
                )
                bar.append(btn_rb)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Mod File Inspector dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            dlg.set_child(outer)
            dlg.present()

        def _on_edit_mod(self, slug: str) -> None:
            mod = self.controller.db.get_mod(slug)
            if mod is None:
                return

            dlg = Gtk.Window(
                title=f"Edit & Link — {mod.name}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(560, 560)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(16)
            outer.set_margin_end(16)
            outer.set_margin_top(14)
            outer.set_margin_bottom(14)

            def _labeled_entry(label_text: str, value: str, placeholder: str = "") -> tuple[Any, Any]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                lbl = Gtk.Label(label=label_text, xalign=0.0)
                lbl.set_size_request(150, -1)
                entry = Gtk.Entry()
                entry.set_text(value)
                if placeholder:
                    entry.set_placeholder_text(placeholder)
                entry.set_hexpand(True)
                set_gtk_a11y(
                    entry,
                    Gtk,
                    label=label_text.rstrip(":"),
                    description=placeholder or label_text.rstrip(":"),
                    labelled_by=lbl,
                )
                row.append(lbl)
                row.append(entry)
                return row, entry

            r_name, e_name = _labeled_entry("Display Name:", mod.name, "Friendly display name")
            r_slug, e_slug = _labeled_entry("Package Slug:", mod.slug, "lowercase-slug")
            r_ver, e_ver = _labeled_entry("Version:", mod.version)
            outer.append(r_name)
            outer.append(r_slug)
            outer.append(r_ver)

            cat_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            cat_lbl = Gtk.Label(label="Categories:", xalign=0.0)
            cat_lbl.set_size_request(150, -1)
            cat_lbl.set_valign(Gtk.Align.START)
            cat_flow = Gtk.FlowBox()
            cat_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            cat_flow.set_max_children_per_line(4)
            cat_flow.set_row_spacing(6)
            cat_flow.set_column_spacing(6)
            cat_flow.set_hexpand(True)
            cat_toggles: dict[str, Any] = {}
            existing_cats = set(mod.categories)
            for cat_name in self.controller.category_options():
                tbtn = Gtk.ToggleButton(label=cat_name)
                tbtn.add_css_class("llamapkg-cat-toggle")
                tbtn.set_active(cat_name in existing_cats)
                cat_toggles[cat_name] = tbtn
                cat_flow.append(tbtn)
            cat_row.append(cat_lbl)
            cat_row.append(cat_flow)
            outer.append(cat_row)

            r_custom_cats, e_custom_cats = _labeled_entry(
                "Custom Tags:",
                "",
                "Comma-separated (e.g. occult, historical)",
            )
            outer.append(r_custom_cats)

            r_reqs, e_reqs = _labeled_entry(
                "Requires (Libs):",
                ", ".join(mod.requires),
                "Comma-separated library slugs (e.g. xml-injector)",
            )
            outer.append(r_reqs)

            r_notes, e_notes = _labeled_entry(
                "Notes:",
                mod.notes or "",
                "Optional personal notes or patch reminders",
            )
            outer.append(r_notes)

            # Cover photo row
            cover_state: dict[str, Any] = {"new_path": None, "clear": False}

            def _cover_text() -> str:
                if cover_state["new_path"] is not None:
                    return f"New: {cover_state['new_path'].name}"
                if cover_state["clear"]:
                    return "Will clear custom photo"
                if self.controller.has_custom_cover(mod.slug):
                    return "Custom cover photo set"
                if self.controller.get_mod_cover_path(mod.slug) is not None:
                    return "Auto-extracted from .package"
                return "None (default emblem)"

            cov_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            cov_lbl = Gtk.Label(label="Cover Photo:", xalign=0.0)
            cov_lbl.set_size_request(150, -1)
            cov_status = Gtk.Label(label=_cover_text(), xalign=0.0)
            cov_status.add_css_class("llamapkg-subtitle")
            cov_status.set_hexpand(True)
            btn_cov_pick = make_gtk_icon_button(
                "image",
                "Choose...",
                Gtk,
                Gdk,
                GLib,
                icon_size=14,
                accessible_label="Choose Cover Photo",
                tooltip="Select a custom PNG, JPEG, or WebP cover photo for this mod",
            )
            btn_cov_clr = self._make_plain_btn(
                "Clear",
                accessible_label="Clear Custom Cover Photo",
                description="Remove custom cover image and revert to automatic .package thumbnail",
            )
            btn_cov_clr.set_sensitive(self.controller.has_custom_cover(mod.slug))

            def _pick_cov(_: Any) -> None:
                fdlg = Gtk.FileDialog(title="Choose Cover Photo (PNG/JPG/WebP)")

                def _picked(d: Any, r: Any) -> None:
                    try:
                        gf = d.open_finish(r)
                        if gf is not None and gf.get_path():
                            cover_state["new_path"] = Path(gf.get_path())
                            cover_state["clear"] = False
                            btn_cov_clr.set_sensitive(True)
                            cov_status.set_label(_cover_text())
                    except Exception:
                        pass

                fdlg.open(dlg, None, _picked)

            def _clr_cov(_: Any) -> None:
                cover_state["new_path"] = None
                cover_state["clear"] = True
                btn_cov_clr.set_sensitive(False)
                cov_status.set_label(_cover_text())

            btn_cov_pick.connect("clicked", _pick_cov)
            btn_cov_clr.connect("clicked", _clr_cov)
            cov_row.append(cov_lbl)
            cov_row.append(cov_status)
            cov_row.append(btn_cov_pick)
            cov_row.append(btn_cov_clr)
            outer.append(cov_row)

            prov_opts = ["local", "curseforge", "patreon", "itch", "web"]
            prov_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            prov_lbl = Gtk.Label(label="Remote Source:", xalign=0.0)
            prov_lbl.set_size_request(150, -1)
            prov_dd = Gtk.DropDown.new_from_strings(prov_opts)
            if mod.source_provider in prov_opts:
                prov_dd.set_selected(prov_opts.index(mod.source_provider))
            prov_dd.set_hexpand(True)
            prov_row.append(prov_lbl)
            prov_row.append(prov_dd)
            outer.append(prov_row)

            meta = mod.source_meta or {}
            r_cf, e_cf = _labeled_entry(
                "CurseForge Mod ID:",
                mod.source_id if mod.source_provider == "curseforge" and mod.source_id else "",
                "Numeric ID (e.g. 123456)",
            )
            r_fid, e_fid = _labeled_entry("File / Post ID:", mod.source_file_id or "", "Optional")
            r_url, e_url = _labeled_entry(
                "Source URL:",
                mod.source_url or "",
                "https://www.patreon.com/... or https://creator.example/...",
            )
            r_dl, e_dl = _labeled_entry(
                "Direct Download URL:", str(meta.get("download_url") or ""), "Optional .zip URL"
            )
            r_man, e_man = _labeled_entry(
                "Manifest / GitHub URL:", str(meta.get("manifest_url") or ""), "Optional JSON/GitHub URL"
            )
            r_feed, e_feed = _labeled_entry(
                "RSS / Atom Feed URL:", str(meta.get("feed_url") or ""), "Optional feed URL"
            )
            r_pat, e_pat = _labeled_entry(
                "Downloads Pattern:", str(meta.get("file_pattern") or ""), "e.g. *McCmdCenter*"
            )
            r_flt, e_flt = _labeled_entry(
                "Post Filter:", str(meta.get("post_filter") or ""), "Optional keywords"
            )

            field_rows = {
                "cf_id": r_cf,
                "file_id": r_fid,
                "url": r_url,
                "download_url": r_dl,
                "manifest_url": r_man,
                "feed_url": r_feed,
                "pattern": r_pat,
                "post_filter": r_flt,
            }
            for row_widget in field_rows.values():
                outer.append(row_widget)

            from llamapkg.alt_links import format_alt_links_text

            alt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            alt_lbl = Gtk.Label(label="Alternate Links:", xalign=0.0)
            alt_lbl.set_size_request(150, -1)
            alt_lbl.set_valign(Gtk.Align.START)
            alt_lbl.set_margin_top(6)
            alt_scroll = Gtk.ScrolledWindow()
            alt_scroll.set_hexpand(True)
            alt_scroll.set_min_content_height(68)
            alt_scroll.add_css_class("llamapkg-text-input")
            alt_tv = Gtk.TextView()
            alt_tv.add_css_class("llamapkg-text-input")
            alt_tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            alt_tv.set_top_margin(6)
            alt_tv.set_bottom_margin(6)
            alt_tv.set_left_margin(8)
            alt_tv.set_right_margin(8)
            alt_buf = alt_tv.get_buffer()
            alt_buf.set_text(format_alt_links_text(mod.alt_links))
            set_gtk_a11y(
                alt_tv,
                Gtk,
                label="Alternate Mod Links",
                description="Secondary mod links (one per line: Label=https://... or bare https://...)",
                labelled_by=alt_lbl,
            )
            alt_scroll.set_child(alt_tv)
            alt_row.append(alt_lbl)
            alt_row.append(alt_scroll)
            outer.append(alt_row)

            err_lbl = Gtk.Label(xalign=0.0, wrap=True)
            err_lbl.add_css_class("llamapkg-subtitle")
            outer.append(err_lbl)

            def _sync_fields(*_: Any) -> None:
                p = prov_opts[prov_dd.get_selected()]
                visible = {
                    "local": set(),
                    "curseforge": {"cf_id", "file_id", "url"},
                    "patreon": {"url", "feed_url", "pattern", "post_filter", "file_id"},
                    "itch": {"url", "feed_url", "pattern", "post_filter", "file_id"},
                    "web": {"url", "download_url", "manifest_url", "feed_url", "pattern", "post_filter"},
                }.get(p, set())
                for k, rw in field_rows.items():
                    rw.set_visible(k in visible)

            prov_dd.connect("notify::selected", _sync_fields)
            _sync_fields()

            btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_bar.set_halign(Gtk.Align.END)
            btn_cancel = self._make_plain_btn(
                "Cancel", description="Discard unsaved changes and close this dialog", shortcut="Esc"
            )
            btn_cancel.connect("clicked", lambda _: dlg.close())
            btn_bar.append(btn_cancel)

            btn_save = make_gtk_icon_button(
                "save",
                "Save Changes",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Save mod name, slug, categories, dependencies, notes, cover photo, and remote link",
            )
            self._attach_esc_close(dlg)

            def _do_save(_: Any) -> None:
                p = prov_opts[prov_dd.get_selected()]
                selected_cats = [
                    cat_name for cat_name, btn in cat_toggles.items() if btn.get_active()
                ]
                selected_cats.extend(parse_categories(e_custom_cats.get_text()))
                selected_cats = parse_categories(selected_cats)
                try:
                    updated = self.controller.update_and_link_mod(
                        mod.slug,
                        name=e_name.get_text(),
                        new_slug=e_slug.get_text(),
                        version=e_ver.get_text(),
                        categories=selected_cats,
                        provider=p,
                        curseforge_id=e_cf.get_text(),
                        file_id=e_fid.get_text(),
                        source_url=e_url.get_text(),
                        download_url=e_dl.get_text(),
                        manifest_url=e_man.get_text(),
                        feed_url=e_feed.get_text(),
                        file_pattern=e_pat.get_text(),
                        post_filter=e_flt.get_text(),
                        notes=e_notes.get_text(),
                        requires=e_reqs.get_text(),
                        alt_links=alt_buf.get_text(
                            alt_buf.get_start_iter(), alt_buf.get_end_iter(), False
                        ),
                    )
                    if cover_state["new_path"] is not None:
                        self.controller.set_mod_cover(updated.slug, cover_state["new_path"])
                    elif cover_state["clear"]:
                        self.controller.clear_mod_cover(updated.slug)
                    dlg.close()
                    self._refresh_all()
                    self._set_status(
                        f"Updated {updated.name} ({updated.slug}) — source: {updated.source_provider}."
                    )
                except Exception as exc:
                    err_lbl.set_label(f"Error: {exc}")

            btn_save.connect("clicked", _do_save)
            btn_bar.append(btn_save)
            outer.append(btn_bar)

            dlg.set_child(outer)
            dlg.present()

        def _on_remove_mod(self, slug: str) -> None:
            try:
                self.controller.remove_mod(slug)
                self._refresh_all()
                self._set_status(f"Moved {slug} to Trash (recoverable).")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_open_trash(self) -> None:
            dlg = Gtk.Window(
                title=f"Trash & Recovery — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(800, 480)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            tlist = Gtk.ListBox()
            tlist.add_css_class("llamapkg-list")
            tlist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(tlist)
            outer.append(scrolled)

            feedback = Gtk.Label(xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_empty = make_gtk_icon_button(
                "warning",
                "Empty Trash",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Permanently delete all items in Trash to reclaim disk space",
            )
            bar.append(btn_empty)
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Trash and Recovery dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _render() -> None:
                while True:
                    row = tlist.get_row_at_index(0)
                    if row is None:
                        break
                    tlist.remove(row)
                items = self.controller.list_trash_items()
                btn_empty.set_sensitive(bool(items))
                if not items:
                    empty = Gtk.Label(label="Trash is empty.")
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(24)
                    empty.set_margin_bottom(24)
                    tlist.append(empty)
                    feedback.set_label("Trash is empty.")
                    return

                total_b = sum(i.size_bytes for i in items)
                feedback.set_label(
                    f"{len(items)} recoverable item(s) in Trash ({format_size_bytes(total_b)} total)."
                )
                for item in items:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)

                    kind_pill = Gtk.Label(label=item.kind.upper())
                    kind_pill.add_css_class("llamapkg-pill")
                    kind_pill.add_css_class(
                        "status-emerald" if item.kind == "mod" else "status-amber"
                    )
                    kind_pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(kind_pill)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=f"{item.name} ({item.slug})", xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(
                        label=f"{item.version} · {item.file_count} file(s) · {format_size_bytes(item.size_bytes)} · deleted {item.deleted_at[:19].replace('T', ' ')}",
                        xalign=0.0,
                    )
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    btn_rest = make_gtk_icon_button(
                        "adopt",
                        "Restore",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-primary",
                        icon_size=14,
                        accessible_label=f"Restore {item.name}",
                        tooltip=f"Restore {item.kind} {item.slug} out of Trash",
                    )

                    def _do_restore(_: Any, tid: str = item.trash_id) -> None:
                        try:
                            rec = self.controller.restore_trash_item(tid)
                            self._refresh_all()
                            _render()
                            msg = f"Restored {rec.kind} '{rec.slug}' from Trash."
                            feedback.set_label(msg)
                            self._set_status(msg)
                        except Exception as exc:
                            feedback.set_label(f"Error: {exc}")

                    btn_rest.connect("clicked", _do_restore)
                    rbox.append(btn_rest)

                    btn_purge = make_gtk_icon_button(
                        "trash",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-danger",
                        icon_size=14,
                        accessible_label=f"Permanently delete {item.name}",
                        tooltip=f"Permanently delete {item.slug} from disk (cannot be undone)",
                    )

                    def _do_purge(_: Any, tid: str = item.trash_id) -> None:
                        try:
                            rec = self.controller.purge_trash_item(tid)
                            self._refresh_all()
                            _render()
                            feedback.set_label(f"Permanently deleted '{rec.slug}'.")
                        except Exception as exc:
                            feedback.set_label(f"Error: {exc}")

                    btn_purge.connect("clicked", _do_purge)
                    rbox.append(btn_purge)
                    tlist.append(rbox)

            def _do_empty(_: Any) -> None:
                cnt, freed = self.controller.empty_trash()
                self._refresh_all()
                _render()
                msg = f"Emptied Trash: permanently deleted {cnt} item(s) ({format_size_bytes(freed)} freed)."
                feedback.set_label(msg)
                self._set_status(msg)

            btn_empty.connect("clicked", _do_empty)
            dlg.set_child(outer)
            _render()
            dlg.present()

        def _on_set_all(self, enabled: bool) -> None:
            cat_idx = self.cat_dropdown.get_selected()
            cat = self._cat_choices[cat_idx] if 0 <= cat_idx < len(self._cat_choices) else "all"
            try:
                count = self.controller.set_all_enabled(enabled, category=cat)
                self._refresh_all()
                scope = f" in category '{cat}'" if cat != "all" else ""
                self._set_status(
                    f"{'Enabled' if enabled else 'Disabled'} {count} mod(s){scope}."
                )
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_remote_install(self) -> None:
            dlg = Gtk.Window(
                title=f"Search & Install Remote Mod — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(760, 560)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            # Section 1: CurseForge search
            search_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            search_card.add_css_class("llamapkg-card")
            s_title = Gtk.Label(label="Search CurseForge (The Sims 4)", xalign=0.0)
            s_title.add_css_class("llamapkg-brand-title")
            search_card.append(s_title)

            sbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            query_entry = Gtk.SearchEntry()
            query_entry.set_hexpand(True)
            query_entry.set_placeholder_text("Search CurseForge mods (e.g. Better BuildBuy, MCCC)...")
            sbar.append(query_entry)
            btn_search = make_gtk_icon_button(
                "search",
                "Search",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Search CurseForge for Sims 4 mods matching your query",
                shortcut="Return",
            )
            sbar.append(btn_search)
            search_card.append(sbar)
            outer.append(search_card)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            results_list = Gtk.ListBox()
            results_list.add_css_class("llamapkg-list")
            results_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(results_list)
            outer.append(scrolled)

            # Section 2: Direct ID or URL install
            direct_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            direct_card.add_css_class("llamapkg-card")
            d_title = Gtk.Label(label="Direct Install by CurseForge ID or Archive URL", xalign=0.0)
            d_title.add_css_class("llamapkg-brand-title")
            direct_card.append(d_title)

            drow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            direct_entry = Gtk.Entry()
            direct_entry.set_hexpand(True)
            direct_entry.set_placeholder_text(
                "CurseForge Mod ID (e.g. 8080) or https://creator.example/MyMod_v1.zip"
            )
            slug_entry = Gtk.Entry()
            slug_entry.set_placeholder_text("Optional slug")
            slug_entry.set_size_request(150, -1)
            btn_direct = make_gtk_icon_button(
                "add",
                "Install",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                accessible_label="Install Direct Mod ID or URL",
                tooltip="Install directly from the entered CurseForge Mod ID or archive URL",
            )
            drow.append(direct_entry)
            drow.append(slug_entry)
            drow.append(btn_direct)
            direct_card.append(drow)
            outer.append(direct_card)

            feedback = Gtk.Label(
                label="Enter a CurseForge search query or paste a Mod ID / direct archive URL.",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _clear_results() -> None:
                while True:
                    row = results_list.get_row_at_index(0)
                    if row is None:
                        break
                    results_list.remove(row)

            def _do_install(target: str, slug_override: str | None = None) -> None:
                feedback.set_label(f"Installing {target}...")

                def _done(res: Any) -> None:
                    feedback.set_label(res.message)
                    if res.status == "installed":
                        self._refresh_all()
                        self._set_status(res.message)

                self._run_bg(
                    f"Installing {target}...",
                    lambda: self.controller.install_remote(
                        target, slug=slug_override, open_manual=True, replace=True
                    ),
                    _done,
                )

            def _do_search(*_: Any) -> None:
                q = query_entry.get_text().strip()
                if not q:
                    feedback.set_label("Enter a search query first.")
                    return
                feedback.set_label(f"Searching CurseForge for {q!r}...")

                def _done(mods: list[Any]) -> None:
                    _clear_results()
                    if not mods:
                        empty = Gtk.Label(label=f"No CurseForge mods found matching {q!r}.")
                        empty.add_css_class("llamapkg-subtitle")
                        empty.set_margin_top(16)
                        empty.set_margin_bottom(16)
                        results_list.append(empty)
                        feedback.set_label(f"No results for {q!r}.")
                        return
                    for rm in mods:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(10)
                        rbox.set_margin_end(10)
                        rbox.set_margin_top(6)
                        rbox.set_margin_bottom(6)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        t_lbl = Gtk.Label(label=rm.name, xalign=0.0)
                        t_lbl.add_css_class("llamapkg-brand-title")
                        authors = ", ".join(rm.authors[:2]) or "unknown"
                        cats = ", ".join(rm.categories[:3]) or "-"
                        sub = Gtk.Label(
                            label=f"ID {rm.mod_id} · by {authors} · {cats}",
                            xalign=0.0,
                        )
                        sub.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(sub)
                        rbox.append(col)

                        mode_pill = Gtk.Label(
                            label="Direct" if rm.allow_distribution else "Browser"
                        )
                        mode_pill.add_css_class("llamapkg-pill")
                        mode_pill.add_css_class(
                            "status-emerald" if rm.allow_distribution else "status-amber"
                        )
                        mode_pill.set_valign(Gtk.Align.CENTER)
                        rbox.append(mode_pill)

                        btn_inst = make_gtk_icon_button(
                            "downloads",
                            "Install",
                            Gtk,
                            Gdk,
                            GLib,
                            css_class="llamapkg-primary",
                            icon_size=14,
                            accessible_label=f"Install {rm.name}",
                            tooltip=f"Download and install {rm.name} (CurseForge ID {rm.mod_id})",
                        )
                        btn_inst.connect("clicked", lambda _, mid=str(rm.mod_id): _do_install(mid))
                        rbox.append(btn_inst)
                        results_list.append(rbox)
                    feedback.set_label(f"Found {len(mods)} CurseForge result(s).")

                self._run_bg(
                    f"Searching CurseForge for {q!r}...",
                    lambda: self.controller.search_remote(q, limit=15),
                    _done,
                )

            btn_search.connect("clicked", _do_search)
            query_entry.connect("activate", _do_search)
            btn_direct.connect(
                "clicked",
                lambda _: _do_install(
                    direct_entry.get_text().strip(),
                    slug_entry.get_text().strip() or None,
                )
                if direct_entry.get_text().strip()
                else feedback.set_label("Enter a CurseForge Mod ID or direct archive URL."),
            )

            close_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            close_bar.set_halign(Gtk.Align.END)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Search and Install dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            close_bar.append(btn_close)
            outer.append(close_bar)
            self._attach_esc_close(dlg)

            dlg.set_child(outer)
            dlg.present()

        def _on_rollbacks_dialog(self, slug: str | None = None) -> None:
            scope = f" — {slug}" if slug else ""
            dlg = Gtk.Window(
                title=f"Pre-Update Version Rollback{scope} — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(820, 480)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label="LlamaPkg automatically snapshots the previous version of every mod when you apply an update. "
                "Click Roll Back to revert in one click (your current version is also saved so rollback is reversible).",
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            summary_lbl = Gtk.Label(label="", xalign=0.0)
            summary_lbl.add_css_class("llamapkg-subtitle")
            outer.append(summary_lbl)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            rb_list = Gtk.ListBox()
            rb_list.add_css_class("llamapkg-list")
            rb_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(rb_list)
            outer.append(scrolled)

            def _refresh_list() -> None:
                while True:
                    row = rb_list.get_row_at_index(0)
                    if row is None:
                        break
                    rb_list.remove(row)
                snaps = self.controller.list_rollback_snapshots(slug=slug)
                total_bytes = sum(s.size_bytes for s in snaps)
                if not snaps:
                    summary_lbl.set_label(
                        "No pre-update rollback snapshots stored yet. Updating any mod automatically saves its previous version here."
                    )
                    empty = Gtk.Label(label="No rollback snapshots available.")
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(16)
                    empty.set_margin_bottom(16)
                    rb_list.append(empty)
                    return

                summary_lbl.set_label(
                    f"{len(snaps)} rollback snapshot(s) stored ({format_size_bytes(total_bytes)})."
                )
                for snap in snaps:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    title = Gtk.Label(
                        label=f"{snap.name} ({snap.slug}) — Saved v{snap.version}",
                        xalign=0.0,
                    )
                    title.add_css_class("llamapkg-brand-title")
                    sub = Gtk.Label(
                        label=(
                            f"Replaced by: {snap.replaced_by_version or '-'} · "
                            f"{snap.file_count} file(s) ({format_size_bytes(snap.size_bytes)}) · "
                            f"{snap.captured_at[:19].replace('T', ' ')} UTC"
                        ),
                        xalign=0.0,
                    )
                    sub.add_css_class("llamapkg-subtitle")
                    col.append(title)
                    col.append(sub)
                    rbox.append(col)

                    def _do_rb(_b: Any, s_slug: str = snap.slug, s_id: str = snap.snapshot_id) -> None:
                        try:
                            res = self.controller.rollback_mod(s_slug, s_id)
                            self._refresh_all()
                            _refresh_list()
                            msg = f"Rolled back {res.mod.slug!r} ({res.previous_version or '-'} -> {res.mod.version})."
                            summary_lbl.set_label(msg)
                            self._set_status(msg)
                        except Exception as exc:
                            summary_lbl.set_label(f"Rollback error: {exc}")
                            self._set_status(f"Error: {exc}")

                    btn_rb = make_gtk_icon_button(
                        "update",
                        "Roll Back",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-primary",
                        icon_size=14,
                        accessible_label=f"Roll back {snap.name} to version {snap.version}",
                        tooltip=f"Restore {snap.name} back to version {snap.version}",
                    )
                    btn_rb.connect("clicked", _do_rb)
                    rbox.append(btn_rb)

                    def _do_del(_b: Any, s_slug: str = snap.slug, s_id: str = snap.snapshot_id) -> None:
                        try:
                            self.controller.delete_rollback_snapshot(s_slug, s_id)
                            _refresh_list()
                        except Exception as exc:
                            summary_lbl.set_label(f"Delete error: {exc}")

                    btn_del = make_gtk_icon_button(
                        "trash",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-danger",
                        icon_size=14,
                        accessible_label=f"Delete rollback snapshot {snap.snapshot_id}",
                        tooltip=f"Permanently delete rollback snapshot {snap.snapshot_id}",
                    )
                    btn_del.connect("clicked", _do_del)
                    rbox.append(btn_del)
                    rb_list.append(rbox)

            _refresh_list()

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_clear = self._make_plain_btn(
                "Clear All History",
                description="Permanently delete all stored rollback snapshots in this view",
            )

            def _do_clear(_b: Any) -> None:
                removed, freed = self.controller.clear_rollback_snapshots(slug=slug, keep=0)
                _refresh_list()
                msg = f"Cleared {removed} rollback snapshot(s) ({format_size_bytes(freed)} freed)."
                summary_lbl.set_label(msg)
                self._set_status(msg)

            btn_clear.connect("clicked", _do_clear)
            bar.append(btn_clear)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Pre-Update Version Rollback dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()

        def _on_library_insights_dialog(self) -> None:
            dlg = Gtk.Window(
                title=f"Library Insights & Storage Breakdown — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(840, 580)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            summary_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            summary_card.add_css_class("llamapkg-card")
            headline_lbl = Gtk.Label(xalign=0.0, wrap=True)
            headline_lbl.add_css_class("llamapkg-brand-title")
            stats_lbl = Gtk.Label(xalign=0.0, wrap=True, selectable=True)
            stats_lbl.add_css_class("llamapkg-subtitle")
            notes_lbl = Gtk.Label(xalign=0.0, wrap=True)
            notes_lbl.add_css_class("llamapkg-subtitle")
            summary_card.append(headline_lbl)
            summary_card.append(stats_lbl)
            summary_card.append(notes_lbl)
            outer.append(summary_card)

            lists_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            lists_row.set_vexpand(True)

            files_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            files_col.set_hexpand(True)
            f_hdr = Gtk.Label(label="Largest Files", xalign=0.0)
            f_hdr.add_css_class("llamapkg-brand-title")
            files_col.append(f_hdr)
            f_scroll = Gtk.ScrolledWindow()
            f_scroll.set_vexpand(True)
            files_lb = Gtk.ListBox()
            files_lb.add_css_class("llamapkg-list")
            files_lb.set_selection_mode(Gtk.SelectionMode.NONE)
            f_scroll.set_child(files_lb)
            files_col.append(f_scroll)
            lists_row.append(files_col)

            cats_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            cats_col.set_size_request(260, -1)
            c_hdr = Gtk.Label(label="By Category", xalign=0.0)
            c_hdr.add_css_class("llamapkg-brand-title")
            cats_col.append(c_hdr)
            c_scroll = Gtk.ScrolledWindow()
            c_scroll.set_vexpand(True)
            cats_lb = Gtk.ListBox()
            cats_lb.add_css_class("llamapkg-list")
            cats_lb.set_selection_mode(Gtk.SelectionMode.NONE)
            c_scroll.set_child(cats_lb)
            cats_col.append(c_scroll)
            lists_row.append(cats_col)
            outer.append(lists_row)

            def _clear_lb(lb: Any) -> None:
                while True:
                    row = lb.get_row_at_index(0)
                    if row is None:
                        break
                    lb.remove(row)

            def _populate(*_: Any) -> None:
                rep = self.controller.get_library_insights(top_n=15, include_doctor=True)
                headline_lbl.set_label(
                    f"Health Score: {rep.health_score}/100 ({rep.health_grade})  ·  "
                    f"Total Storage: {format_size_bytes(rep.total_storage_bytes)}"
                )
                stats_lbl.set_label(
                    f"Mods: {rep.total_mods} ({rep.enabled_mods} enabled, {rep.disabled_mods} disabled) — "
                    f"{rep.script_mod_count} script mod(s), {rep.cc_mod_count} CC mod(s) · "
                    f"{rep.package_file_count} .package, {rep.script_file_count} .ts4script "
                    f"({format_size_bytes(rep.mods_size_bytes)})\n"
                    f"Tray: {rep.tray_item_count} item(s) ({format_size_bytes(rep.tray_size_bytes)})  ·  "
                    f"Reclaimable: {format_size_bytes(rep.reclaimable_bytes)} "
                    f"(Trash {format_size_bytes(rep.trash_size_bytes)}, "
                    f"Rollbacks {format_size_bytes(rep.rollback_size_bytes)}, "
                    f"CAS Backups {format_size_bytes(rep.cas_backup_size_bytes)})  ·  "
                    f"Save Backups: {rep.save_backup_count} ({format_size_bytes(rep.save_backup_size_bytes)})"
                )
                notes_lbl.set_label(
                    "\n".join(f"• {n}" for n in rep.health_notes) if rep.health_notes else ""
                )

                _clear_lb(files_lb)
                for entry in rep.largest_files:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(8)
                    rbox.set_margin_end(8)
                    rbox.set_margin_top(4)
                    rbox.set_margin_bottom(4)
                    lbl = Gtk.Label(
                        label=f"{entry.rel_mods_path} ({entry.mod_name})",
                        xalign=0.0,
                        ellipsize=3,
                    )
                    lbl.set_hexpand(True)
                    rbox.append(lbl)
                    sz = Gtk.Label(label=format_size_bytes(entry.size_bytes), xalign=1.0)
                    sz.add_css_class("llamapkg-subtitle")
                    rbox.append(sz)
                    files_lb.append(rbox)

                _clear_lb(cats_lb)
                for cat in rep.categories:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(8)
                    rbox.set_margin_end(8)
                    rbox.set_margin_top(4)
                    rbox.set_margin_bottom(4)
                    lbl = Gtk.Label(label=f"{cat.category} ({cat.mod_count})", xalign=0.0)
                    lbl.set_hexpand(True)
                    rbox.append(lbl)
                    sz = Gtk.Label(label=format_size_bytes(cat.size_bytes), xalign=1.0)
                    sz.add_css_class("llamapkg-subtitle")
                    rbox.append(sz)
                    cats_lb.append(rbox)

            _populate()

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_ref = make_gtk_icon_button(
                "update",
                "Refresh",
                Gtk,
                Gdk,
                GLib,
                tooltip="Re-calculate disk usage, reclaimable space, and library health score",
            )
            btn_ref.connect("clicked", _populate)
            bar.append(btn_ref)
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Library Insights dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()

        # ── Right-Click Context Menus & Live Downloads Watcher ───────────────

        def _on_toggle_mod(self, slug: str) -> None:
            try:
                updated, _ = self.controller.toggle_mod(slug, cascade_dependents=True)
                self._refresh_all()
                msg = f"{'Enabled' if updated.enabled else 'Disabled'} {updated.name}."
                if self.controller.last_dependency_warning:
                    msg += f" {self.controller.last_dependency_warning}"
                self._set_status(msg)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _attach_context_menu(
            self,
            widget: Any,
            items_fn: Callable[[], list[tuple[str, str, Callable[[], None]] | None]],
        ) -> None:
            gesture = Gtk.GestureClick.new()
            gesture.set_button(3)

            def _on_pressed(_g: Any, _n_press: int, x: float, y: float) -> None:
                items = items_fn()
                if not items:
                    return
                pop = Gtk.Popover()
                pop.set_parent(widget)
                pop.add_css_class("llamapkg-menu")
                pop.set_has_arrow(False)
                rect = Gdk.Rectangle()
                rect.x = int(x)
                rect.y = int(y)
                rect.width = 1
                rect.height = 1
                pop.set_pointing_to(rect)

                vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                for entry in items:
                    if entry is None:
                        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                        sep.set_margin_top(3)
                        sep.set_margin_bottom(3)
                        vbox.append(sep)
                        continue
                    icon_name, label, callback = entry
                    btn = make_gtk_icon_button(
                        icon_name,
                        label,
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        tooltip=label,
                    )
                    btn.set_has_frame(False)
                    btn.add_css_class("llamapkg-menu-item")
                    btn.connect("clicked", lambda _b, cb=callback, p=pop: (p.popdown(), cb()))
                    vbox.append(btn)
                pop.set_child(vbox)
                pop.connect("closed", lambda p: p.unparent())
                pop.popup()

            gesture.connect("pressed", _on_pressed)
            widget.add_controller(gesture)

        def _attach_mod_context_menu(self, widget: Any, slug: str) -> None:
            def _items() -> list[tuple[str, str, Callable[[], None]] | None]:
                mod = self.controller.db.get_mod(slug)
                if mod is None:
                    return []
                out: list[tuple[str, str, Callable[[], None]] | None] = [
                    (
                        "warning" if mod.enabled else "check",
                        "Disable Mod" if mod.enabled else "Enable Mod",
                        lambda: self._on_toggle_mod(slug),
                    ),
                    ("edit", "Edit / Link...", lambda: self._on_edit_mod(slug)),
                    ("info", "Inspect Files & Info...", lambda: self._on_inspect_mod(slug)),
                    ("image", "Quick Preview", lambda: self._open_quick_preview("mod", slug)),
                    None,
                ]
                if mod.source_url:
                    out.append(("open", "Open Remote Page", lambda: self._on_open_url(slug)))
                out.append(
                    (
                        "folder",
                        "Open Staging Folder",
                        lambda: self._set_status(self.controller.open_mod_staging_folder(slug)[1]),
                    )
                )
                rollbacks = self.controller.list_rollback_snapshots(slug)
                if rollbacks:
                    ver = rollbacks[0].version
                    out.append(
                        (
                            "update",
                            f"Roll Back ({ver})...",
                            lambda: self._on_rollbacks_dialog(slug=slug),
                        )
                    )
                excluded = {s.lower() for s in self.controller.list_security_exclusions()}
                if slug.lower() in excluded:
                    out.append(
                        (
                            "doctor",
                            "Include in Security Scan",
                            lambda: (
                                self.controller.unexclude_security_mod(slug),
                                self._set_status(
                                    f"Removed {slug!r} from Security Scanner allowlist."
                                ),
                            ),
                        )
                    )
                else:
                    out.append(
                        (
                            "check",
                            "Exclude from Security Scan",
                            lambda: (
                                self.controller.exclude_security_mod(slug),
                                self._set_status(
                                    f"Excluded trusted mod {slug!r} from Security Scanner."
                                ),
                            ),
                        )
                    )
                out.extend([None, ("trash", "Move to Trash", lambda: self._on_remove_mod(slug))])
                return out

            self._attach_context_menu(widget, _items)

        def _attach_tray_context_menu(self, widget: Any, slug: str) -> None:
            def _items() -> list[tuple[str, str, Callable[[], None]] | None]:
                return [
                    ("info", "Inspect Tray Item...", lambda: self._on_inspect_tray(slug)),
                    ("doctor", "Inspect Used CC & Export...", lambda: self._on_inspect_tray_cc(slug)),
                    ("image", "Quick Preview", lambda: self._open_quick_preview("tray", slug)),
                    ("folder", "Open Tray Folder", self._on_open_tray_folder),
                    None,
                    ("trash", "Move to Trash", lambda: self._on_remove_tray(slug)),
                ]

            self._attach_context_menu(widget, _items)

        def _seed_downloads_watcher(self) -> None:
            _, entries = self.controller.list_downloads_archives()
            self._known_download_sigs = {(p.name, sz, int(mt)) for p, mt, sz in entries}
            self._pending_download_files = []
            self._pending_download_sigs = set()

        def _poll_downloads_watcher_timer(self) -> bool:
            if self.window is None:
                return False
            dl_dir, entries = self.controller.list_downloads_archives()
            if dl_dir is None:
                return True
            new_files: list[Path] = []
            new_sigs: set[tuple[str, int, int]] = set()
            for path, mtime, size in entries:
                sig = (path.name, size, int(mtime))
                if sig not in self._known_download_sigs:
                    new_files.append(path)
                    new_sigs.add(sig)
            self._pending_download_files = new_files
            self._pending_download_sigs = new_sigs
            if new_files:
                preview = ", ".join(p.name for p in new_files[:2])
                more = f" (+{len(new_files) - 2} more)" if len(new_files) > 2 else ""
                self.downloads_banner_label.set_label(
                    f"{len(new_files)} new Sims 4 archive(s) detected in {dl_dir.name}: {preview}{more}"
                )
                self.downloads_banner.set_visible(True)
            else:
                self.downloads_banner.set_visible(False)
            return True

        def _on_dismiss_downloads_banner(self) -> None:
            self._known_download_sigs |= self._pending_download_sigs
            self._pending_download_files = []
            self._pending_download_sigs = set()
            self.downloads_banner.set_visible(False)

        def _on_downloads_banner_review(self) -> None:
            try:
                imported = self.controller.import_downloads()
            except Exception as exc:
                self._set_status(f"Error importing from Downloads: {exc}")
                return
            self._on_dismiss_downloads_banner()
            if imported:
                self._refresh_all()
                self._set_status(f"Imported {len(imported)} tracked mod update(s) from Downloads.")
            else:
                self._on_add_mod()

        def _on_check_updates(self) -> None:
            dlg = Gtk.Window(
                title=f"Remote Updates & Changelogs — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(860, 620)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            scrolled.set_min_content_height(210)
            upd_list = Gtk.ListBox()
            upd_list.add_css_class("llamapkg-list")
            upd_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
            scrolled.set_child(upd_list)
            outer.append(scrolled)

            # Release Notes / Changelog preview pane before applying updates
            notes_hdr = Gtk.Label(
                label="Release Notes / Changelog — select an update above to read before applying",
                xalign=0.0,
                wrap=True,
            )
            notes_hdr.add_css_class("llamapkg-brand-title")
            outer.append(notes_hdr)

            notes_scroll = Gtk.ScrolledWindow()
            notes_scroll.set_min_content_height(150)
            notes_scroll.set_vexpand(True)
            notes_view = Gtk.TextView()
            notes_view.set_editable(False)
            notes_view.set_cursor_visible(False)
            notes_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            notes_view.set_left_margin(8)
            notes_view.set_right_margin(8)
            notes_view.set_top_margin(6)
            notes_view.set_bottom_margin(6)
            set_gtk_a11y(
                notes_view,
                Gtk,
                label="Update Changelog Viewer",
                description="Release notes and changelog for the selected mod update before applying",
            )
            notes_buf = notes_view.get_buffer()
            notes_scroll.set_child(notes_view)
            outer.append(notes_scroll)

            checks_ref: list[Any] = []

            def _show_selected_changelog(_lb: Any, row: Any) -> None:
                if row is None:
                    return
                idx = row.get_index()
                if not (0 <= idx < len(checks_ref)):
                    return
                mod, chk, err = checks_ref[idx]
                latest = chk.latest_file.display_name if (chk and chk.latest_file) else mod.version
                notes_hdr.set_label(
                    f"Changelog: {mod.name} ({mod.slug}) · {mod.source_provider} · {mod.version} → {latest}"
                )
                if err:
                    notes_buf.set_text(f"Update check error:\n{err}")
                elif chk and chk.changelog:
                    notes_buf.set_text(chk.changelog)
                elif chk and chk.update_available:
                    hint = f"{chk.note}\n\n" if chk.note else ""
                    notes_buf.set_text(
                        f"{hint}No changelog or release notes published for this release."
                    )
                else:
                    notes_buf.set_text(
                        chk.note if (chk and chk.note) else "Up to date — no newer release notes."
                    )

            upd_list.connect("row-selected", _show_selected_changelog)

            fb_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            feedback = Gtk.Label(label="Checking remote mods for updates & changelogs...", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            feedback.set_hexpand(True)
            fb_row.append(feedback)
            chk_alt_links = Gtk.CheckButton(label="Also check alternate links (hotfixes)")
            set_gtk_a11y(
                chk_alt_links,
                Gtk,
                label="Also check alternate links for hotfixes",
                description="Probe secondary creator website or Patreon links alongside the primary source",
            )
            fb_row.append(chk_alt_links)
            outer.append(fb_row)

            def _clear_list() -> None:
                while True:
                    row = upd_list.get_row_at_index(0)
                    if row is None:
                        break
                    upd_list.remove(row)

            def _render_checks(results: list[Any]) -> None:
                _clear_list()
                checks_ref.clear()
                checks_ref.extend(results)
                if not results:
                    lbl = Gtk.Label(
                        label="No remote-tracked mods installed. Use 'Search / Install' or 'Edit' to link one."
                    )
                    lbl.add_css_class("llamapkg-subtitle")
                    lbl.set_margin_top(20)
                    lbl.set_margin_bottom(20)
                    upd_list.append(lbl)
                    feedback.set_label("No remote-tracked mods installed.")
                    notes_buf.set_text("")
                    return

                updates = 0
                manuals = 0
                for mod, chk, err in results:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=f"{mod.name} ({mod.slug})", xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    if err:
                        det = f"{mod.source_provider} · v{mod.version} · Error: {err}"
                        st_text, st_cls = "Error", "status-amber"
                    elif chk and chk.update_available:
                        updates += 1
                        latest = chk.latest_file.display_name if chk.latest_file else "newer"
                        det = f"{mod.source_provider} · {mod.version} → {latest}"
                        if chk.requires_manual_download:
                            manuals += 1
                            st_text, st_cls = "Manual Update", "status-amber"
                        else:
                            st_text, st_cls = "Auto-Update", "status-emerald"
                    elif chk and chk.requires_manual_download and mod.source_provider in {"patreon", "web"}:
                        det = f"{mod.source_provider} · v{mod.version} · {chk.note or mod.source_url or 'Bookmark'}"
                        st_text, st_cls = "Bookmark", "source-pill"
                    else:
                        det = f"{mod.source_provider} · v{mod.version} · Up to date"
                        st_text, st_cls = "Up to date", "source-pill"

                    s_lbl = Gtk.Label(label=det, xalign=0.0)
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    pill = Gtk.Label(label=st_text)
                    pill.add_css_class("llamapkg-pill")
                    pill.add_css_class(st_cls)
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)
                    upd_list.append(rbox)

                feedback.set_label(
                    f"Checked {len(results)} remote mod(s): {updates} update(s) available ({manuals} manual). Select a row to read its changelog."
                )
                first_upd = next(
                    (idx for idx, (_, c, e) in enumerate(results) if not e and c and c.update_available),
                    0,
                )
                first_row = upd_list.get_row_at_index(first_upd)
                if first_row is not None:
                    upd_list.select_row(first_row)
                self._set_status(
                    f"Checked {len(results)} remote mod(s): {updates} update(s) available."
                )

            def _render_applied(items: list[Any]) -> None:
                _clear_list()
                updated_cnt = 0
                opened_cnt = 0
                for item in items:
                    if item.status in {"updated", "updated-from-downloads"}:
                        updated_cnt += 1
                    elif item.status == "manual-opened":
                        opened_cnt += 1
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=f"{item.slug} ({item.provider})", xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(label=item.message or item.status, xalign=0.0)
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    pill = Gtk.Label(label=item.status)
                    pill.add_css_class("llamapkg-pill")
                    if item.status in {"updated", "updated-from-downloads"}:
                        pill.add_css_class("status-emerald")
                    elif item.status in {"manual-opened", "manual-required", "error"}:
                        pill.add_css_class("status-amber")
                    else:
                        pill.add_css_class("source-pill")
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)
                    upd_list.append(rbox)

                self._refresh_all()
                msg = f"Applied {updated_cnt} update(s); opened {opened_cnt} manual page(s) in browser."
                feedback.set_label(msg)
                self._set_status(msg)

            def _do_refresh(*_: Any) -> None:
                check_alt = chk_alt_links.get_active()
                feedback.set_label("Checking remote mods for updates & changelogs...")
                self._run_bg(
                    "Checking remote updates & changelogs...",
                    lambda: self.controller.check_updates(
                        include_changelogs=True, check_alt_links=check_alt
                    ),
                    _render_checks,
                )

            def _do_apply(open_manual: bool, *, selected_only: bool = False) -> None:
                slugs: list[str] | None = None
                if selected_only:
                    row = upd_list.get_selected_row()
                    idx = row.get_index() if row is not None else -1
                    if not (0 <= idx < len(checks_ref)):
                        feedback.set_label("Select an update row first.")
                        return
                    mod, chk, _ = checks_ref[idx]
                    slugs = [mod.slug]
                    open_manual = bool(chk and chk.requires_manual_download)
                feedback.set_label(
                    "Applying selected update..."
                    if selected_only
                    else (
                        "Applying updates & opening manual pages..."
                        if open_manual
                        else "Downloading & applying available updates..."
                    )
                )
                self._run_bg(
                    "Applying remote updates...",
                    lambda: self.controller.apply_updates(slugs=slugs, open_manual=open_manual),
                    _render_applied,
                )

            def _do_import(*_: Any) -> None:
                feedback.set_label("Scanning ~/Downloads for verified updates...")

                def _done(imported: list[dict[str, Any]]) -> None:
                    self._refresh_all()
                    feedback.set_label(f"Imported {len(imported)} update(s) from ~/Downloads.")
                    if imported:
                        _do_refresh()

                self._run_bg("Importing ~/Downloads...", self.controller.import_downloads, _done)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_ref = make_gtk_icon_button(
                "update",
                "Refresh Check",
                Gtk,
                Gdk,
                GLib,
                tooltip="Re-check all linked CurseForge, Patreon, and website mods for updates",
            )
            btn_ref.connect("clicked", _do_refresh)
            bar.append(btn_ref)

            btn_apply_sel = make_gtk_icon_button(
                "downloads",
                "Apply Selected",
                Gtk,
                Gdk,
                GLib,
                tooltip="Apply only the currently selected mod update after reading its changelog",
            )
            btn_apply_sel.connect("clicked", lambda _: _do_apply(False, selected_only=True))
            bar.append(btn_apply_sel)

            btn_apply = make_gtk_icon_button(
                "downloads",
                "Apply Auto-Updates",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Automatically download and install all updates that allow direct distribution",
            )
            btn_apply.connect("clicked", lambda _: _do_apply(False))
            bar.append(btn_apply)

            btn_manual = make_gtk_icon_button(
                "open",
                "Open Manual Pages",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Open browser download pages for updates that require manual download",
            )
            btn_manual.connect("clicked", lambda _: _do_apply(True))
            bar.append(btn_manual)

            btn_imp = make_gtk_icon_button(
                "adopt",
                "Import Downloads",
                Gtk,
                Gdk,
                GLib,
                tooltip="Scan your browser Downloads folder and import verified mod updates",
            )
            btn_imp.connect("clicked", _do_import)
            bar.append(btn_imp)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Remote Updates dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            dlg.set_child(outer)
            dlg.present()
            _do_refresh()

        def _on_match_curseforge(self) -> None:
            dlg = Gtk.Window(
                title=f"Auto-Match CurseForge — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(820, 500)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            chk_linked = Gtk.CheckButton(label="Include already-linked mods")
            chk_cats = Gtk.CheckButton(label="Auto-fill empty categories")
            chk_cats.set_active(True)
            opts.append(chk_linked)
            opts.append(chk_cats)
            osp = Gtk.Box()
            osp.set_hexpand(True)
            opts.append(osp)
            btn_scan = make_gtk_icon_button(
                "search",
                "Scan & Preview",
                Gtk,
                Gdk,
                GLib,
                tooltip="Fingerprint local mod files and preview CurseForge matches",
            )
            opts.append(btn_scan)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            res_list = Gtk.ListBox()
            res_list.add_css_class("llamapkg-list")
            res_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(res_list)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Fingerprinting local mods and querying CurseForge...",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Auto-Match CurseForge dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)

            btn_apply = make_gtk_icon_button(
                "check",
                "Link Matched Mod(s)",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Link all matched local mods to their CurseForge project IDs",
            )
            btn_apply.set_sensitive(False)
            bar.append(btn_apply)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _clear_list() -> None:
                while True:
                    row = res_list.get_row_at_index(0)
                    if row is None:
                        break
                    res_list.remove(row)

            def _render(report: Any) -> None:
                _clear_list()
                if not report.matched:
                    lbl = Gtk.Label(
                        label=f"No CurseForge fingerprint matches across {report.scanned_mods} mod(s)."
                    )
                    lbl.add_css_class("llamapkg-subtitle")
                    lbl.set_margin_top(20)
                    lbl.set_margin_bottom(20)
                    res_list.append(lbl)
                else:
                    for item in report.matched:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(10)
                        rbox.set_margin_end(10)
                        rbox.set_margin_top(6)
                        rbox.set_margin_bottom(6)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        t_lbl = Gtk.Label(
                            label=f"{item.local_name} ({item.slug}) → {item.remote_name} (ID {item.remote_mod_id})",
                            xalign=0.0,
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        upd_txt = (
                            f"Update available: {item.latest_version}"
                            if item.update_available and item.latest_version
                            else "Up to date"
                        )
                        s_lbl = Gtk.Label(
                            label=f"Matched {item.matched_file_rel} · {item.matched_version} · {upd_txt}",
                            xalign=0.0,
                        )
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)

                        pill = Gtk.Label(label="Linked" if item.applied else "Will Link")
                        pill.add_css_class("llamapkg-pill")
                        pill.add_css_class("status-emerald" if item.applied else "source-pill")
                        pill.set_valign(Gtk.Align.CENTER)
                        rbox.append(pill)
                        res_list.append(rbox)

                if report.dry_run:
                    btn_apply.set_sensitive(bool(report.matched))
                    feedback.set_label(
                        f"Dry-run preview: scanned {report.scanned_mods} mod(s) ({report.scanned_files} file(s)) — "
                        f"{len(report.matched)} match(es), {len(report.unmatched_slugs)} unmatched, "
                        f"{report.skipped_already_linked} already linked."
                    )
                else:
                    btn_apply.set_sensitive(False)
                    msg = (
                        f"Linked {len(report.matched)} mod(s) to CurseForge "
                        f"({len(report.unmatched_slugs)} unmatched)."
                    )
                    feedback.set_label(msg)
                    self._refresh_all()
                    self._set_status(msg)

            def _run(dry_run: bool) -> None:
                btn_apply.set_sensitive(False)
                feedback.set_label(
                    "Fingerprinting local mods and querying CurseForge..."
                    if dry_run
                    else "Linking matched mods to CurseForge..."
                )
                inc = chk_linked.get_active()
                cats = chk_cats.get_active()
                self._run_bg(
                    "Auto-matching CurseForge fingerprints...",
                    lambda: self.controller.auto_match_curseforge(
                        include_linked=inc,
                        dry_run=dry_run,
                        apply_categories=cats,
                    ),
                    _render,
                )

            btn_scan.connect("clicked", lambda _: _run(True))
            btn_apply.connect("clicked", lambda _: _run(False))
            dlg.set_child(outer)
            dlg.present()
            _run(True)

        def _on_import_downloads(self) -> None:
            try:
                imported = self.controller.import_downloads()
                self._refresh_all()
                self._set_status(f"Imported {len(imported)} update(s) from ~/Downloads.")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_clear_cache(self, include_logs: bool) -> None:
            try:
                res = self.controller.clear_cache(include_logs=include_logs)
                if res.removed_files:
                    self._set_status(f"Cleared {len(res.removed_files)} cache file(s).")
                else:
                    self._set_status("Cache is already clean (0 stale cache files found).")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_play_game(self) -> None:
            try:
                res = self.controller.launch_game(
                    clear_stale_cache=True, apply_disabled_packs=True
                )
                self._set_status(res.message)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        # ── Page 2: Tray (Lots, Rooms & Households) ──────────────────────────

        def _build_tray_page(self) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_start(14)
            box.set_margin_end(14)
            box.set_margin_top(10)
            box.set_margin_bottom(10)

            toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            toolbar.add_css_class("llamapkg-card")

            self.tray_search_entry = Gtk.SearchEntry()
            self.tray_search_entry.set_hexpand(True)
            self.tray_search_entry.set_placeholder_text(
                "Search Tray items (lots, rooms, households) by name, slug, or filename..."
            )
            set_gtk_a11y(
                self.tray_search_entry,
                Gtk,
                label="Search Tray items",
                description="Filter Tray lots, rooms, and households by name, slug, or inner filename",
                shortcut="Ctrl+F",
            )
            self.tray_search_entry.connect("search-changed", lambda _: self._refresh_tray())
            toolbar.append(self.tray_search_entry)

            btn_t_list = Gtk.ToggleButton()
            btn_t_list.add_css_class("llamapkg-nav-btn")
            btn_t_list.set_child(make_gtk_image("view_list", Gtk, Gdk, GLib, size=16))
            set_gtk_a11y(
                btn_t_list,
                Gtk,
                label="Tray Compact List View",
                description="Switch Tray view to compact list layout",
                shortcut="Ctrl+G",
            )

            btn_t_grid = Gtk.ToggleButton()
            btn_t_grid.add_css_class("llamapkg-nav-btn")
            btn_t_grid.set_group(btn_t_list)
            btn_t_grid.set_active(True)
            btn_t_grid.set_child(make_gtk_image("view_grid", Gtk, Gdk, GLib, size=16))
            set_gtk_a11y(
                btn_t_grid,
                Gtk,
                label="Tray Photo Card Grid View",
                description="Switch Tray view to visual photo card grid layout",
                shortcut="Ctrl+G",
            )

            def _switch_tray_view(mode: str, btn: Any) -> None:
                if btn.get_active():
                    self._tray_view_mode = mode
                    if self.tray_view_stack is not None:
                        self.tray_view_stack.set_visible_child_name(mode)
                    self._refresh_tray()

            btn_t_list.connect("toggled", lambda b: _switch_tray_view("list", b))
            btn_t_grid.connect("toggled", lambda b: _switch_tray_view("grid", b))
            toolbar.append(btn_t_list)
            toolbar.append(btn_t_grid)

            mb_tray_add, _ = self._make_menu_button(
                "add",
                "Add",
                [
                    (
                        "add",
                        "Add Tray Archive...",
                        self._on_add_tray_archive,
                        "Install a Tray archive (.zip/.7z/.rar) containing lots, rooms, or households (Ctrl+O)",
                    ),
                    (
                        "folder",
                        "Add Tray Folder...",
                        self._on_add_tray_folder,
                        "Install an unpacked folder of Tray files into The Sims 4/Tray/ (Ctrl+Shift+O)",
                    ),
                    None,
                    (
                        "search",
                        "Scan Tray Folder",
                        self._on_scan_tray,
                        "Scan The Sims 4/Tray/ for existing or in-game created lots, rooms, and households (Ctrl+I)",
                    ),
                ],
                css_class="llamapkg-primary",
                accessible_label="Add or Scan Tray Items",
                tooltip="Install a Tray archive or folder, or scan The Sims 4/Tray/ for existing items",
            )
            toolbar.append(mb_tray_add)

            mb_tray_more, tray_more_lbls = self._make_menu_button(
                "settings",
                "More",
                [
                    (
                        "image",
                        "Quick Preview",
                        lambda: self._open_quick_preview("tray"),
                        "Open Quick Preview Lightbox to flip through Tray items with arrow keys (P)",
                    ),
                    (
                        "folder",
                        "Open Tray Folder",
                        self._on_open_tray_folder,
                        "Open The Sims 4 Tray folder in your file manager (Ctrl+L)",
                    ),
                    None,
                    (
                        "trash",
                        "Trash",
                        self._on_open_trash,
                        "Open recoverable Trash to restore or permanently delete removed items (Ctrl+Shift+T)",
                    ),
                ],
                accessible_label="More Tray Actions",
                tooltip="Quick Preview, Open Tray Folder, and Trash & Recovery",
            )
            self.btn_tray_trash_label = tray_more_lbls["Trash"]
            toolbar.append(mb_tray_more)
            box.append(toolbar)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            self.tray_listbox = Gtk.ListBox()
            self.tray_listbox.add_css_class("llamapkg-list")
            self.tray_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(self.tray_listbox)

            tgrid_scroll = Gtk.ScrolledWindow()
            tgrid_scroll.set_vexpand(True)
            self.tray_grid_flow = Gtk.FlowBox()
            self.tray_grid_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            self.tray_grid_flow.set_max_children_per_line(4)
            self.tray_grid_flow.set_min_children_per_line(2)
            self.tray_grid_flow.set_row_spacing(12)
            self.tray_grid_flow.set_column_spacing(12)
            self.tray_grid_flow.set_homogeneous(True)
            self.tray_grid_flow.set_valign(Gtk.Align.START)
            tgrid_scroll.set_child(self.tray_grid_flow)

            self.tray_view_stack = Gtk.Stack()
            self.tray_view_stack.set_vexpand(True)
            self.tray_view_stack.add_named(scrolled, "list")
            self.tray_view_stack.add_named(tgrid_scroll, "grid")
            self.tray_view_stack.set_visible_child_name("grid")
            box.append(self.tray_view_stack)

            # Contextual Tray multi-select batch bar (shown when 1+ Tray items are checked)
            self.tray_batch_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.tray_batch_bar.add_css_class("llamapkg-card")
            self.tray_batch_label = Gtk.Label(label="0 selected")
            self.tray_batch_label.add_css_class("llamapkg-pill")
            self.tray_batch_label.add_css_class("status-emerald")
            self.tray_batch_bar.append(self.tray_batch_label)

            btn_tb_trash = make_gtk_icon_button(
                "trash",
                "Trash Selected Tray Items",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Move all checked Tray items to recoverable Trash",
            )
            btn_tb_trash.connect("clicked", lambda _: self._on_batch_trash_tray())
            self.tray_batch_bar.append(btn_tb_trash)

            tbsp = Gtk.Box()
            tbsp.set_hexpand(True)
            self.tray_batch_bar.append(tbsp)

            btn_tb_clr = self._make_plain_btn(
                "Clear",
                accessible_label="Clear Tray Selection",
                description="Uncheck all selected Tray items",
                shortcut="Esc",
            )
            btn_tb_clr.connect("clicked", lambda _: self._clear_tray_selection())
            self.tray_batch_bar.append(btn_tb_clr)

            self.tray_batch_bar.set_visible(False)
            box.append(self.tray_batch_bar)
            self._attach_drop_target(box, target="tray")
            return box

        def _refresh_tray(self) -> None:
            while True:
                row = self.tray_listbox.get_row_at_index(0)
                if row is None:
                    break
                self.tray_listbox.remove(row)

            items = self.controller.list_tray_items(search=self.tray_search_entry.get_text())
            self._visible_tray_slugs = [i.slug for i in items]
            self._selected_tray_slugs &= set(self._visible_tray_slugs)
            self._sync_tray_batch_bar()

            if not items:
                empty = Gtk.Label(
                    label="No Tray items installed yet — click 'Add Archive' or 'Add Folder' to install lots, rooms, or households."
                )
                empty.add_css_class("llamapkg-subtitle")
                empty.set_margin_top(24)
                empty.set_margin_bottom(24)
                self.tray_listbox.append(empty)
                if self._tray_view_mode == "grid" and self.tray_grid_flow is not None:
                    self._refresh_tray_grid(items)
                return

            for item in items:
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                rbox.set_margin_start(10)
                rbox.set_margin_end(10)
                rbox.set_margin_top(6)
                rbox.set_margin_bottom(6)

                chk_t = Gtk.CheckButton()
                chk_t.set_active(item.slug in self._selected_tray_slugs)
                chk_t.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    chk_t,
                    Gtk,
                    label=f"Select Tray item {item.name} for batch actions",
                    description=f"Include Tray item {item.name} ({item.slug}) in multi-select batch operations",
                )
                chk_t.connect("toggled", self._make_tray_select_cb(item.slug))
                rbox.append(chk_t)

                rbox.append(make_gtk_image("tray", Gtk, Gdk, GLib, size=20))

                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                t_lbl = Gtk.Label(label=item.name, xalign=0.0)
                t_lbl.add_css_class("llamapkg-brand-title")
                preview = ", ".join(item.files[:4])
                if len(item.files) > 4:
                    preview += f", +{len(item.files) - 4} more"
                sub = Gtk.Label(
                    label=f"{item.slug} · {len(item.files)} file(s) · {preview}",
                    xalign=0.0,
                )
                sub.add_css_class("llamapkg-subtitle")
                col.append(t_lbl)
                col.append(sub)
                rbox.append(col)

                if item.has_companion_mods:
                    cc_pill = Gtk.Label(label="Companion CC")
                    cc_pill.add_css_class("llamapkg-pill")
                    cc_pill.add_css_class("status-amber")
                    cc_pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(cc_pill)

                mode_pill = Gtk.Label(label=item.deploy_mode)
                mode_pill.add_css_class("llamapkg-pill")
                mode_pill.add_css_class("source-pill")
                mode_pill.set_valign(Gtk.Align.CENTER)
                rbox.append(mode_pill)

                btn_info = make_gtk_icon_button(
                    "info",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=15,
                    accessible_label=f"Inspect Tray item {item.name}",
                    tooltip=f"Inspect Tray item {item.slug} files, photo, and metadata",
                )
                btn_info.connect("clicked", lambda _, s=item.slug: self._on_inspect_tray(s))
                rbox.append(btn_info)

                btn_rm = make_gtk_icon_button(
                    "trash",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-danger",
                    icon_size=15,
                    accessible_label=f"Move Tray item {item.name} to Trash",
                    tooltip=f"Move Tray item {item.slug} to recoverable Trash",
                )
                btn_rm.connect("clicked", lambda _, s=item.slug: self._on_remove_tray(s))
                rbox.append(btn_rm)

                self._attach_tray_context_menu(rbox, item.slug)
                self.tray_listbox.append(rbox)

            if self._tray_view_mode == "grid" and self.tray_grid_flow is not None:
                self._refresh_tray_grid(items)

        def _refresh_tray_grid(self, items: list[Any]) -> None:
            while True:
                child = self.tray_grid_flow.get_child_at_index(0)
                if child is None:
                    break
                self.tray_grid_flow.remove(child)

            if not items:
                empty = Gtk.Label(
                    label="No Tray items tracked yet — click 'Scan Tray' or 'Add Archive' to get started."
                )
                empty.add_css_class("llamapkg-subtitle")
                empty.set_margin_top(24)
                self.tray_grid_flow.append(empty)
                return

            for item in items:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.add_css_class("llamapkg-mod-card")
                card.set_size_request(220, 236)

                cover_path = self.controller.get_tray_cover_path(item.slug)
                card.append(
                    self._make_cover_widget(
                        cover_path, width=210, height=120, fallback_icon="tray"
                    )
                )

                t_lbl = Gtk.Label(label=item.name, xalign=0.0, ellipsize=3)
                t_lbl.add_css_class("llamapkg-brand-title")
                card.append(t_lbl)

                s_lbl = Gtk.Label(
                    label=f"{item.slug} · {len(item.files)} file(s)",
                    xalign=0.0,
                    ellipsize=3,
                )
                s_lbl.add_css_class("llamapkg-subtitle")
                card.append(s_lbl)

                foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                chk_tc = Gtk.CheckButton()
                chk_tc.set_active(item.slug in self._selected_tray_slugs)
                chk_tc.set_valign(Gtk.Align.CENTER)
                set_gtk_a11y(
                    chk_tc,
                    Gtk,
                    label=f"Select Tray item {item.name} for batch actions",
                    description=f"Include Tray item {item.name} ({item.slug}) in multi-select batch operations",
                )
                chk_tc.connect("toggled", self._make_tray_select_cb(item.slug))
                foot.append(chk_tc)

                mode_pill = Gtk.Label(label=item.deploy_mode)
                mode_pill.add_css_class("llamapkg-pill")
                mode_pill.add_css_class(
                    "status-emerald" if item.deploy_mode == "in-game" else "source-pill"
                )
                mode_pill.set_valign(Gtk.Align.CENTER)
                foot.append(mode_pill)

                if item.has_companion_mods:
                    cc_pill = Gtk.Label(label="CC")
                    cc_pill.add_css_class("llamapkg-pill")
                    cc_pill.add_css_class("status-amber")
                    cc_pill.set_valign(Gtk.Align.CENTER)
                    foot.append(cc_pill)

                spacer = Gtk.Box()
                spacer.set_hexpand(True)
                foot.append(spacer)

                btn_info = make_gtk_icon_button(
                    "info",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    icon_size=14,
                    accessible_label=f"Inspect Tray item {item.name}",
                    tooltip=f"Inspect Tray item {item.slug} files, photo, and metadata",
                )
                btn_info.connect("clicked", lambda _, s=item.slug: self._on_inspect_tray(s))
                foot.append(btn_info)

                btn_rm = make_gtk_icon_button(
                    "trash",
                    "",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-danger",
                    icon_size=14,
                    accessible_label=f"Move Tray item {item.name} to Trash",
                    tooltip=f"Move Tray item {item.slug} to recoverable Trash",
                )
                btn_rm.connect("clicked", lambda _, s=item.slug: self._on_remove_tray(s))
                foot.append(btn_rm)

                card.append(foot)
                self._attach_tray_context_menu(card, item.slug)
                self.tray_grid_flow.append(card)

        def _make_tray_select_cb(self, slug: str) -> Callable[[Any], None]:
            def _cb(btn: Any) -> None:
                if btn.get_active():
                    self._selected_tray_slugs.add(slug)
                else:
                    self._selected_tray_slugs.discard(slug)
                self._sync_tray_batch_bar()

            return _cb

        def _sync_tray_batch_bar(self) -> None:
            if self.tray_batch_bar is None or self.tray_batch_label is None:
                return
            cnt = len(self._selected_tray_slugs)
            self.tray_batch_bar.set_visible(cnt > 0)
            if cnt > 0:
                self.tray_batch_label.set_label(f"{cnt} selected")

        def _clear_tray_selection(self) -> None:
            self._selected_tray_slugs.clear()
            self._refresh_tray()
            self._set_status("Cleared Tray selection.")

        def _on_batch_trash_tray(self) -> None:
            slugs = [s for s in self._visible_tray_slugs if s in self._selected_tray_slugs]
            if not slugs:
                return
            try:
                res = self.controller.batch_remove_tray_items(slugs, permanent=False)
                self._selected_tray_slugs.clear()
                self._refresh_all()
                self._set_status(
                    f"Moved {len(res.succeeded)} selected Tray item(s) to Trash (recoverable)."
                )
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _install_tray_path(self, source_path: Path) -> None:
            try:
                rec, warnings = self.controller.add_tray_item(source_path)
                self._refresh_all()
                msg = f"Installed Tray item {rec.slug} ({len(rec.files)} file(s))."
                if warnings:
                    msg += f" Note: {warnings[0]}"
                self._set_status(msg)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_add_tray_archive(self) -> None:
            dialog = Gtk.FileDialog(title="Select Sims 4 Tray Archive or File")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._install_tray_path(Path(gfile.get_path()))
                except Exception as exc:
                    self._set_status(f"Add Tray cancelled/error: {exc}")

            dialog.open(self.window, None, _done)

        def _on_add_tray_folder(self) -> None:
            dialog = Gtk.FileDialog(title="Select Folder Containing Sims 4 Tray Files")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.select_folder_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._install_tray_path(Path(gfile.get_path()))
                except Exception as exc:
                    self._set_status(f"Add Tray folder cancelled/error: {exc}")

            dialog.select_folder(self.window, None, _done)

        def _browse_file(self, target_entry: Any, title: str) -> None:
            dialog = Gtk.FileDialog(title=title)

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        target_entry.set_text(gfile.get_path())
                except Exception:
                    pass

            dialog.open(self.window, None, _done)

        def _on_remove_tray(self, slug: str) -> None:
            try:
                _, count = self.controller.remove_tray_item(slug)
                self._refresh_all()
                self._set_status(f"Moved Tray item {slug} ({count} file(s)) to Trash (recoverable).")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_scan_tray(self) -> None:
            try:
                rep = self.controller.scan_tray()
                self._refresh_all()
                pruned_note = f", {len(rep.pruned)} pruned" if rep.pruned else ""
                msg = (
                    f"Scanned Tray/: discovered {len(rep.discovered)} new item(s), "
                    f"{rep.already_tracked} already tracked{pruned_note} ({rep.total_items} total)."
                )
                self._set_status(msg)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_open_tray_folder(self) -> None:
            _, msg = self.controller.open_tray_folder()
            self._set_status(msg)

        def _on_inspect_tray(self, slug: str) -> None:
            try:
                info = self.controller.inspect_tray_item(slug)
            except Exception as exc:
                self._set_status(f"Error: {exc}")
                return

            item = info.item
            dlg = Gtk.Window(
                title=f"Tray Info — {item.name}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(780, 520)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            # Header card with preview photo + parsed metadata
            meta_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            meta_card.add_css_class("llamapkg-card")

            meta_card.append(
                self._make_cover_widget(
                    info.cover_path, width=180, height=130, fallback_icon="tray"
                )
            )

            meta_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            meta_col.set_hexpand(True)

            hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            title_lbl = Gtk.Label(label=f"{item.name} ({item.slug})", xalign=0.0, wrap=True)
            title_lbl.add_css_class("llamapkg-brand-title")
            title_lbl.set_hexpand(True)
            hdr_row.append(title_lbl)

            kind_pill = Gtk.Label(label=info.kind or "Tray Item")
            kind_pill.add_css_class("llamapkg-pill")
            kind_pill.add_css_class("status-emerald")
            hdr_row.append(kind_pill)

            mode_pill = Gtk.Label(label=item.deploy_mode)
            mode_pill.add_css_class("llamapkg-pill")
            mode_pill.add_css_class("source-pill")
            hdr_row.append(mode_pill)
            meta_col.append(hdr_row)

            size_txt = format_size_bytes(info.total_size_bytes)
            lines = [
                f"Files: {len(info.files)} file(s) ({size_txt})"
                + (" · Includes companion CC" if item.has_companion_mods else ""),
            ]
            if info.creator:
                lines.append(f"Creator: {info.creator}")
            if info.description:
                lines.append(f"Description: {info.description}")
            lines.append(f"Tray Folder: {info.tray_dir or '(not detected)'}")
            if info.staging_dir is not None:
                lines.append(f"Staging Folder: {info.staging_dir}")
            lines.append(f"Installed: {item.installed_at[:19].replace('T', ' ')} UTC")

            for line in lines:
                lbl = Gtk.Label(label=line, xalign=0.0, wrap=True, selectable=True)
                lbl.add_css_class("llamapkg-subtitle")
                meta_col.append(lbl)

            meta_card.append(meta_col)
            outer.append(meta_card)

            # Files list
            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            files_list = Gtk.ListBox()
            files_list.add_css_class("llamapkg-list")
            files_list.set_selection_mode(Gtk.SelectionMode.NONE)

            for entry in info.files:
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                rbox.set_margin_start(10)
                rbox.set_margin_end(10)
                rbox.set_margin_top(5)
                rbox.set_margin_bottom(5)

                type_pill = Gtk.Label(label=entry.file_ext)
                type_pill.add_css_class("llamapkg-pill")
                type_pill.add_css_class(
                    "status-amber"
                    if entry.file_ext in {"bpi", "hhi", "sgi", "rmi"}
                    else "source-pill"
                )
                type_pill.set_valign(Gtk.Align.CENTER)
                rbox.append(type_pill)

                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                col.set_hexpand(True)
                p_lbl = Gtk.Label(label=entry.filename, xalign=0.0)
                p_lbl.add_css_class("llamapkg-brand-title")
                sub_lbl = Gtk.Label(label=format_size_bytes(entry.size_bytes), xalign=0.0)
                sub_lbl.add_css_class("llamapkg-subtitle")
                col.append(p_lbl)
                col.append(sub_lbl)
                rbox.append(col)

                status_pill = Gtk.Label(label=entry.status_label)
                status_pill.add_css_class("llamapkg-pill")
                if entry.deployed_exists:
                    status_pill.add_css_class("status-emerald")
                elif entry.staged_exists:
                    status_pill.add_css_class("source-pill")
                else:
                    status_pill.add_css_class("status-amber")
                status_pill.set_valign(Gtk.Align.CENTER)
                rbox.append(status_pill)
                files_list.append(rbox)

            scrolled.set_child(files_list)
            outer.append(scrolled)

            # Footer buttons
            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_open = make_gtk_icon_button(
                "folder",
                "Open Tray Folder",
                Gtk,
                Gdk,
                GLib,
                tooltip="Open The Sims 4 Tray folder in your default file manager",
            )
            btn_open.connect("clicked", lambda _: self._on_open_tray_folder())
            bar.append(btn_open)

            btn_cc = make_gtk_icon_button(
                "conflicts",
                "Inspect CC & Export...",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Find all Custom Content .package files used by this Tray item and export a shareable ZIP",
            )
            btn_cc.connect("clicked", lambda _, s=item.slug: self._on_inspect_tray_cc(s))
            bar.append(btn_cc)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Tray Item Inspector dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            dlg.set_child(outer)
            dlg.present()

        def _on_inspect_tray_cc(self, slug: str) -> None:
            dlg = Gtk.Window(
                title=f"Tray CC Inspector & Exporter — {slug} — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(880, 560)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            chk_dis = Gtk.CheckButton(label="Also match disabled staged mods")
            opts.append(chk_dis)
            osp = Gtk.Box()
            osp.set_hexpand(True)
            opts.append(osp)
            btn_rescan = make_gtk_icon_button(
                "search",
                "Rescan Used CC",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Cross-reference this Tray item's resource IDs against all installed .package files in Mods/",
            )
            opts.append(btn_rescan)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            cclist = Gtk.ListBox()
            cclist.add_css_class("llamapkg-list")
            cclist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(cclist)
            outer.append(scrolled)

            exp_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            exp_entry = Gtk.Entry()
            exp_entry.set_text(str(Path.home() / f"{slug}-tray-export.zip"))
            exp_entry.set_hexpand(True)
            set_gtk_a11y(
                exp_entry,
                Gtk,
                label="Export ZIP Destination Path",
                description="File path where the exported Tray and CC ZIP archive will be written",
            )
            exp_row.append(exp_entry)
            btn_export = make_gtk_icon_button(
                "downloads",
                "Export ZIP",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Export the Tray item and checked Custom Content .package files to the ZIP path",
            )
            exp_row.append(btn_export)
            outer.append(exp_row)

            feedback = Gtk.Label(
                label="Scanning Tray files and cross-referencing Mods/ DBPF indexes...",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            row_checks: list[tuple[Any, Any]] = []

            def _clear() -> None:
                while True:
                    row = cclist.get_row_at_index(0)
                    if row is None:
                        break
                    cclist.remove(row)
                row_checks.clear()

            def _render(rep: Any) -> None:
                _clear()
                if not rep.matched_cc:
                    lbl = Gtk.Label(
                        label="No installed Custom Content .package files matched this Tray item."
                    )
                    lbl.add_css_class("llamapkg-subtitle")
                    lbl.set_margin_top(18)
                    lbl.set_margin_bottom(18)
                    cclist.append(lbl)
                else:
                    for cc in rep.matched_cc:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(8)
                        rbox.set_margin_end(8)
                        rbox.set_margin_top(5)
                        rbox.set_margin_bottom(5)

                        cb = Gtk.CheckButton()
                        cb.set_active(True)
                        set_gtk_a11y(
                            cb,
                            Gtk,
                            label=f"Select {cc.rel_path}",
                            description=f"Include {cc.rel_path} in ZIP export or Trash action",
                        )
                        row_checks.append((cb, cc))
                        rbox.append(cb)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        owner = cc.owner_slug or "(unmanaged)"
                        t_lbl = Gtk.Label(
                            label=f"{cc.rel_path} · {owner} · {format_size_bytes(cc.size_bytes)}",
                            xalign=0.0,
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        bd = ", ".join(f"{cnt}x {t}" for t, cnt in cc.type_breakdown.items())
                        s_lbl = Gtk.Label(
                            label=bd or f"{cc.matched_resource_count} matched resource(s)",
                            xalign=0.0,
                        )
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)
                        cclist.append(rbox)
                feedback.set_label(
                    f"{rep.item.name} ({rep.kind}): matched {len(rep.matched_cc)} CC .package file(s) "
                    f"({format_size_bytes(rep.total_cc_bytes)}) across {rep.scanned_mod_packages} package(s)."
                )

            def _do_scan(*_: Any) -> None:
                inc = chk_dis.get_active()
                self._run_bg(
                    "Scanning Tray CC references...",
                    lambda: self.controller.inspect_tray_cc(slug, include_disabled=inc),
                    _render,
                )

            def _do_export(*_: Any) -> None:
                dest = exp_entry.get_text().strip()
                if not dest:
                    feedback.set_label("Enter an output .zip file path first.")
                    return
                chosen = [cc for cb, cc in row_checks if cb.get_active()]
                try:
                    res = self.controller.export_tray_with_cc(
                        slug,
                        Path(dest).expanduser(),
                        include_cc=bool(chosen),
                        selected_cc_paths=[c.rel_path for c in chosen],
                        include_disabled=chk_dis.get_active(),
                    )
                    feedback.set_label(
                        f"Exported {len(res.tray_files_exported)} Tray file(s) & "
                        f"{len(res.cc_files_exported)} CC .package(s) -> {res.output_zip}."
                    )
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _do_trash(*_: Any) -> None:
                chosen = [cc for cb, cc in row_checks if cb.get_active()]
                if not chosen:
                    feedback.set_label("Check at least one CC row to move to Trash.")
                    return
                try:
                    mods_tr, files_tr = self.controller.trash_matched_tray_cc(chosen)
                    self._refresh_all()
                    feedback.set_label(
                        f"Moved {len(mods_tr)} mod(s) & {len(files_tr)} unmanaged file(s) to recoverable Trash."
                    )
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_trash = make_gtk_icon_button(
                "trash",
                "Trash Selected CC",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Move checked Custom Content mod(s) or file(s) to recoverable Trash",
            )
            btn_trash.connect("clicked", _do_trash)
            bar.append(btn_trash)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the Tray CC Inspector & Exporter dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            btn_rescan.connect("clicked", _do_scan)
            btn_export.connect("clicked", _do_export)
            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _open_quick_preview(self, kind: str, start_slug: str | None = None) -> None:
            if kind == "mod":
                cat = self._selected_dropdown_str(self.cat_dropdown, self._cat_choices, "all")
                state = self._selected_dropdown_str(self.state_dropdown, self._state_choices, "all")
                items_list = self.controller.list_mods(
                    search=self.search_entry.get_text(),
                    category=cat,
                    state=state,
                )
                slugs = [m.slug for m in items_list]
            else:
                items_list = self.controller.list_tray_items(search=self.tray_search_entry.get_text())
                slugs = [i.slug for i in items_list]

            if not slugs:
                self._set_status(
                    "No mods match the current filter to preview."
                    if kind == "mod"
                    else "No Tray items to preview."
                )
                return

            idx_state = [slugs.index(start_slug) if (start_slug and start_slug in slugs) else 0]

            dlg = Gtk.Window(
                title=f"Quick Preview ({'Mods' if kind == 'mod' else 'Tray'}) — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(740, 580)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            counter_lbl = Gtk.Label(label="", xalign=0.0)
            counter_lbl.add_css_class("llamapkg-subtitle")
            hdr.append(counter_lbl)

            title_lbl = Gtk.Label(label="", xalign=0.0, wrap=True)
            title_lbl.add_css_class("llamapkg-brand-title")
            title_lbl.set_hexpand(True)
            hdr.append(title_lbl)

            state_pill = Gtk.Label(label="")
            state_pill.add_css_class("llamapkg-pill")
            state_pill.add_css_class("status-emerald")
            hdr.append(state_pill)
            outer.append(hdr)

            img_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            img_box.set_vexpand(True)
            img_box.set_halign(Gtk.Align.CENTER)
            img_box.set_valign(Gtk.Align.CENTER)
            outer.append(img_box)

            meta_lbl = Gtk.Label(label="", xalign=0.0, wrap=True, selectable=True)
            meta_lbl.add_css_class("llamapkg-subtitle")
            outer.append(meta_lbl)

            def _cur_slug() -> str | None:
                if not slugs or not (0 <= idx_state[0] < len(slugs)):
                    return None
                return slugs[idx_state[0]]

            def _render_current() -> None:
                while True:
                    child = img_box.get_first_child()
                    if child is None:
                        break
                    img_box.remove(child)

                slug = _cur_slug()
                if slug is None:
                    counter_lbl.set_label("[0 / 0]")
                    title_lbl.set_label("No items left to preview")
                    state_pill.set_label("Empty")
                    meta_lbl.set_label("Press Esc to close.")
                    img_box.append(make_gtk_image("mods" if kind == "mod" else "tray", Gtk, Gdk, GLib, size=72))
                    return

                counter_lbl.set_label(f"[{idx_state[0] + 1} / {len(slugs)}]")
                if kind == "mod":
                    mod = self.controller.db.get_mod(slug)
                    if mod is None:
                        slugs.pop(idx_state[0])
                        idx_state[0] = min(idx_state[0], max(0, len(slugs) - 1))
                        _render_current()
                        return
                    title_lbl.set_label(f"{mod.name} ({mod.slug})")
                    state_pill.set_label("● ON" if mod.enabled else "○ OFF")
                    cover = self.controller.get_mod_cover_path(mod.slug)
                    img_box.append(
                        self._make_cover_widget(cover, width=580, height=360, fallback_icon="mods")
                    )
                    cats = ", ".join(mod.categories) if mod.categories else "uncategorized"
                    meta_lbl.set_label(
                        f"Version: {mod.version} · Categories: {cats} · "
                        f"Source: {mod.source_provider} · {len(mod.files)} file(s)"
                    )
                else:
                    try:
                        info = self.controller.inspect_tray_item(slug)
                    except ValueError:
                        slugs.pop(idx_state[0])
                        idx_state[0] = min(idx_state[0], max(0, len(slugs) - 1))
                        _render_current()
                        return
                    it = info.item
                    title_lbl.set_label(f"{it.name} ({it.slug})")
                    state_pill.set_label(f"{info.kind} · {it.deploy_mode}")
                    img_box.append(
                        self._make_cover_widget(info.cover_path, width=580, height=360, fallback_icon="tray")
                    )
                    parts = [f"{len(info.files)} file(s) ({format_size_bytes(info.total_size_bytes)})"]
                    if info.creator:
                        parts.append(f"Creator: {info.creator}")
                    if info.description:
                        parts.append(info.description[:140])
                    meta_lbl.set_label(" · ".join(parts))

            def _prev(*_: Any) -> None:
                if len(slugs) > 1:
                    idx_state[0] = (idx_state[0] - 1) % len(slugs)
                    _render_current()

            def _next(*_: Any) -> None:
                if len(slugs) > 1:
                    idx_state[0] = (idx_state[0] + 1) % len(slugs)
                    _render_current()

            def _toggle(*_: Any) -> None:
                slug = _cur_slug()
                if kind == "mod" and slug is not None:
                    self.controller.toggle_mod(slug)
                    self._refresh_all()
                    _render_current()

            def _trash(*_: Any) -> None:
                slug = _cur_slug()
                if slug is None:
                    return
                if kind == "mod":
                    self.controller.remove_mod(slug)
                else:
                    self.controller.remove_tray_item(slug)
                slugs.pop(idx_state[0])
                idx_state[0] = min(idx_state[0], max(0, len(slugs) - 1))
                self._refresh_all()
                _render_current()

            def _info(*_: Any) -> None:
                slug = _cur_slug()
                if slug is None:
                    return
                if kind == "mod":
                    self._on_inspect_mod(slug)
                else:
                    self._on_inspect_tray(slug)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            b_prev = self._make_plain_btn(
                "◀ Prev (←)",
                accessible_label="Previous Item",
                description="Preview the previous item in the list",
                shortcut="Left",
            )
            b_prev.connect("clicked", _prev)
            bar.append(b_prev)

            b_next = self._make_plain_btn(
                "Next (→) ▶",
                accessible_label="Next Item",
                description="Preview the next item in the list",
                shortcut="Right",
            )
            b_next.connect("clicked", _next)
            bar.append(b_next)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            if kind == "mod":
                b_tog = make_gtk_icon_button(
                    "mods",
                    "Toggle (Space)",
                    Gtk,
                    Gdk,
                    GLib,
                    css_class="llamapkg-primary",
                    accessible_label="Toggle Mod Enabled State",
                    tooltip="Enable or disable the currently previewed mod",
                    shortcut="Space",
                )
                b_tog.connect("clicked", _toggle)
                bar.append(b_tog)

            b_inf = make_gtk_icon_button(
                "info",
                "Info (I)",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Inspect Item Details",
                tooltip="Open the full File and Metadata Inspector for this item",
                shortcut="I",
            )
            b_inf.connect("clicked", _info)
            bar.append(b_inf)

            b_tr = make_gtk_icon_button(
                "trash",
                "Trash (D)",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                accessible_label="Move to Trash",
                tooltip="Move the currently previewed item to recoverable Trash",
                shortcut="D",
            )
            b_tr.connect("clicked", _trash)
            bar.append(b_tr)

            b_cls = self._make_plain_btn(
                "Close (Esc)",
                accessible_label="Close Quick Preview",
                description="Close the Quick Preview Lightbox",
                shortcut="Esc",
            )
            b_cls.connect("clicked", lambda _: dlg.close())
            bar.append(b_cls)
            outer.append(bar)

            kctrl = Gtk.EventControllerKey.new()

            def _on_key(_c: Any, keyval: int, _kc: int, _st: Any) -> bool:
                if keyval in (Gdk.KEY_Right, Gdk.KEY_Down):
                    _next()
                    return True
                if keyval in (Gdk.KEY_Left, Gdk.KEY_Up):
                    _prev()
                    return True
                if keyval == Gdk.KEY_space and kind == "mod":
                    _toggle()
                    return True
                if keyval in (Gdk.KEY_d, Gdk.KEY_D, Gdk.KEY_Delete):
                    _trash()
                    return True
                if keyval in (Gdk.KEY_i, Gdk.KEY_I):
                    _info()
                    return True
                if keyval in (Gdk.KEY_p, Gdk.KEY_P, Gdk.KEY_Escape):
                    dlg.close()
                    return True
                return False

            kctrl.connect("key-pressed", _on_key)
            dlg.add_controller(kctrl)

            _render_current()
            dlg.set_child(outer)
            dlg.present()

        # ── Page 2: Doctor & DBPF Conflicts ──────────────────────────────────

        def _build_diagnostics_page(self) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_start(14)
            box.set_margin_end(14)
            box.set_margin_top(10)
            box.set_margin_bottom(10)

            toolbar_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            toolbar_card.add_css_class("llamapkg-card")

            btn_doc = make_gtk_icon_button(
                "doctor",
                "Run Doctor",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Check Mods/ for nested .ts4script files, broken symlinks, missing dependencies, Resource.cfg issues, and stale cache",
                shortcut="Ctrl+Shift+D",
            )
            btn_doc.connect("clicked", lambda _: self._on_doctor(False))
            toolbar_card.append(btn_doc)

            btn_fix = make_gtk_icon_button(
                "doctor",
                "Auto-Fix Issues",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                accessible_label="Auto-Fix Doctor Issues",
                tooltip="Run Doctor and automatically clear stale cache, repair Resource.cfg, enable mods in Options.ini, and remove empty directories",
            )
            btn_fix.connect("clicked", lambda _: self._on_doctor(True))
            toolbar_card.append(btn_fix)

            btn_conf = make_gtk_icon_button(
                "conflicts",
                "DBPF Conflicts",
                Gtk,
                Gdk,
                GLib,
                tooltip="Inspect DBPF 2.1 resource indexes across .package files to detect overlapping resource overrides",
            )
            btn_conf.connect("clicked", lambda _: self._on_conflicts())
            toolbar_card.append(btn_conf)

            mb_scanners, _ = self._make_menu_button(
                "search",
                "Scanners",
                [
                    (
                        "update",
                        "Patch Compatibility Check...",
                        self._on_compat_check,
                        "Cross-reference installed mods against community broken-mod / patch compatibility JSON feeds",
                    ),
                    (
                        "doctor",
                        "3-Layer Security Scan...",
                        self._on_security_scan,
                        "Scan for executables/magic bytes, suspicious .ts4script code, and optional ClamAV/VirusTotal hashes",
                    ),
                    (
                        "warning",
                        "Broken CC Scanner...",
                        self._on_health_scan,
                        "Scan Mods/ for Sims 2/3 packages, 0-byte/corrupt .package files, broken .ts4script zips, and stray archives",
                    ),
                    (
                        "warning",
                        "CAS Mesh & Packs...",
                        self._on_cas_cc_check,
                        "Scan CASP .package files for recolors missing their custom GEOM mesh and disabled/missing required packs",
                    ),
                    None,
                    (
                        "search",
                        "Find Duplicates...",
                        self._on_find_duplicates,
                        "Find exact SHA-256 duplicates and same-filename collisions, and move extras to Trash",
                    ),
                    (
                        "conflicts",
                        "High-Poly Mesh Scanner...",
                        self._on_poly_scan,
                        "Scan CAS (GEOM) & Build/Buy (MLOD) .package meshes for laggy high polygon counts",
                    ),
                ],
                accessible_label="Health and Security Scanners",
                tooltip="Open Security Scan, Broken CC Scanner, CAS Mesh & Packs, Duplicate Finder, or Poly Scanner",
            )
            toolbar_card.append(mb_scanners)

            mb_cc_tools, _ = self._make_menu_button(
                "conflicts",
                "CC Tools",
                [
                    (
                        "conflicts",
                        "Load Order / Priorities...",
                        self._on_priority_rules,
                        "Manage Sims 4 Resource.cfg override priorities and resolve .package conflicts with one click",
                    ),
                    (
                        "edit",
                        "CAS CC Batch Fixer...",
                        self._on_cas_batch_fixer,
                        "Inspect CAS CC flags & swatches and apply backed-up batch fixes (Disallow for Random, Gender/Age flags)",
                    ),
                    (
                        "add",
                        "CC Bundler (Merge / Unmerge)...",
                        self._on_cc_bundler,
                        "Reversibly merge pure-.package CC mods into one fast-loading DBPF 2.1 .package (or unmerge anytime)",
                    ),
                ],
                accessible_label="Load Order and CC Optimization Tools",
                tooltip="Manage Resource.cfg override priorities or reversibly merge CC packages",
            )
            toolbar_card.append(mb_cc_tools)
            box.append(toolbar_card)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            view = Gtk.TextView(editable=False, monospace=True)
            view.add_css_class("llamapkg-mono")
            self.diag_buffer = view.get_buffer()
            scrolled.set_child(view)
            box.append(scrolled)
            return box

        def _on_doctor(self, fix: bool) -> None:
            def _done(rep: Any) -> None:
                lines = [f"LlamaPkg Doctor — {rep.mods_dir}", ""]
                for f in rep.findings:
                    lines.append(f"[{f.severity.upper():5s}] {f.title}")
                    if f.detail and f.severity != "ok":
                        lines.append(f"        {f.detail}")
                    if f.hint:
                        lines.append(f"        hint: {f.hint}")
                lines.append("")
                lines.append(
                    f"Summary: {rep.ok_count} ok, {rep.warning_count} warning(s), {rep.error_count} error(s)"
                )
                self.diag_buffer.set_text("\n".join(lines))
                mode_lbl = "Doctor auto-fix" if fix else "Doctor scan"
                self._set_status(
                    f"{mode_lbl} complete: {rep.ok_count} ok, {rep.warning_count} warning(s), {rep.error_count} error(s)."
                )

            self._run_bg(
                "Running Doctor...",
                lambda: self.controller.run_doctor(
                    fix_cache=fix,
                    fix_resource_cfg=fix,
                    fix_empty_dirs=fix,
                    fix_options_ini=fix,
                ),
                _done,
            )

        def _on_find_duplicates(self) -> None:
            dlg = Gtk.Window(
                title=f"Duplicate Finder — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(860, 540)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            chk_dis = Gtk.CheckButton(label="Include disabled staged mods")
            opts.append(chk_dis)
            osp = Gtk.Box()
            osp.set_hexpand(True)
            opts.append(osp)
            btn_rescan = make_gtk_icon_button(
                "search",
                "Rescan Duplicates",
                Gtk,
                Gdk,
                GLib,
                tooltip="Re-scan Mods/ for exact SHA-256 duplicates and same-filename collisions",
            )
            opts.append(btn_rescan)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            dup_list = Gtk.ListBox()
            dup_list.add_css_class("llamapkg-list")
            dup_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(dup_list)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Scanning Mods/ for exact and same-filename duplicates...",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Duplicate Finder dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            btn_trash = make_gtk_icon_button(
                "trash",
                "Move Selected to Trash",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Safely move checked duplicate mods and files into recoverable Trash",
            )
            btn_trash.set_sensitive(False)
            bar.append(btn_trash)
            outer.append(bar)
            self._attach_esc_close(dlg)

            row_checks: list[tuple[Any, Any]] = []

            def _clear_list() -> None:
                row_checks.clear()
                while True:
                    row = dup_list.get_row_at_index(0)
                    if row is None:
                        break
                    dup_list.remove(row)

            def _render(rep: Any) -> None:
                _clear_list()
                groups = rep.all_groups()
                if not groups:
                    empty = Gtk.Label(
                        label=f"No duplicate files found across {rep.scanned_files} mod file(s)."
                    )
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(24)
                    empty.set_margin_bottom(24)
                    dup_list.append(empty)
                    btn_trash.set_sensitive(False)
                else:
                    for grp in groups:
                        for entry in grp.entries:
                            rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                            rbox.set_margin_start(10)
                            rbox.set_margin_end(10)
                            rbox.set_margin_top(5)
                            rbox.set_margin_bottom(5)

                            cb = Gtk.CheckButton()
                            cb.set_active(grp.kind == "exact" and not entry.recommended_keep)
                            rbox.append(cb)
                            row_checks.append((cb, entry))

                            gpill = Gtk.Label(
                                label="EXACT" if grp.kind == "exact" else "NAME"
                            )
                            gpill.add_css_class("llamapkg-pill")
                            gpill.add_css_class("status-amber")
                            gpill.set_valign(Gtk.Align.CENTER)
                            rbox.append(gpill)

                            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                            col.set_hexpand(True)
                            t_lbl = Gtk.Label(label=entry.rel_path, xalign=0.0)
                            t_lbl.add_css_class("llamapkg-brand-title")
                            owner = entry.owner_slug or "(unmanaged)"
                            s_lbl = Gtk.Label(
                                label=f"owner: {owner} · {format_size_bytes(entry.size_bytes)} · sha: {entry.sha256[:12]}",
                                xalign=0.0,
                            )
                            s_lbl.add_css_class("llamapkg-subtitle")
                            col.append(t_lbl)
                            col.append(s_lbl)
                            rbox.append(col)

                            rpill = Gtk.Label(
                                label="Keep" if entry.recommended_keep else (
                                    "Duplicate" if grp.kind == "exact" else "Review"
                                )
                            )
                            rpill.add_css_class("llamapkg-pill")
                            rpill.add_css_class(
                                "status-emerald" if entry.recommended_keep else "source-pill"
                            )
                            rpill.set_valign(Gtk.Align.CENTER)
                            rbox.append(rpill)
                            dup_list.append(rbox)
                    btn_trash.set_sensitive(True)

                feedback.set_label(
                    f"Scanned {rep.scanned_files} mod file(s): "
                    f"{len(rep.exact_groups)} exact duplicate group(s) "
                    f"({format_size_bytes(rep.total_reclaimable_bytes)} reclaimable), "
                    f"{len(rep.filename_groups)} same-filename collision(s)."
                )

            def _do_scan(*_: Any) -> None:
                btn_trash.set_sensitive(False)
                feedback.set_label("Scanning Mods/ for duplicate files...")
                inc = chk_dis.get_active()
                self._run_bg(
                    "Scanning for duplicate mod files...",
                    lambda: self.controller.scan_duplicates(include_disabled=inc),
                    _render,
                )

            def _do_trash(*_: Any) -> None:
                chosen = [e for cb, e in row_checks if cb.get_active()]
                if not chosen:
                    feedback.set_label("Check at least one duplicate row to move to Trash.")
                    return
                try:
                    res = self.controller.trash_duplicate_entries(chosen, permanent=False)
                    self._refresh_all()
                    msg = (
                        f"Moved {len(res.removed_mods)} mod(s) and {len(res.removed_unmanaged_files)} "
                        f"unmanaged file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed)."
                    )
                    self._set_status(msg)
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            btn_rescan.connect("clicked", _do_scan)
            btn_trash.connect("clicked", _do_trash)
            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _on_poly_scan(self) -> None:
            dlg = Gtk.Window(
                title=f"High-Poly Mesh Scanner — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(860, 520)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            opts.append(Gtk.Label(label="Threshold (polys):"))
            e_thresh = Gtk.Entry()
            e_thresh.set_text("15000")
            e_thresh.set_width_chars(8)
            opts.append(e_thresh)

            chk_all = Gtk.CheckButton(label="Show all mesh packages")
            opts.append(chk_all)
            osp = Gtk.Box()
            osp.set_hexpand(True)
            opts.append(osp)
            btn_scan = make_gtk_icon_button(
                "search",
                "Scan Meshes",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Scan GEOM and MLOD meshes inside .package files above the polygon threshold",
            )
            opts.append(btn_scan)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            plist = Gtk.ListBox()
            plist.add_css_class("llamapkg-list")
            plist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(plist)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Scanning GEOM & MLOD meshes inside Mods/...", xalign=0.0, wrap=True
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the High-Poly Mesh Scanner dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _clear() -> None:
                while True:
                    row = plist.get_row_at_index(0)
                    if row is None:
                        break
                    plist.remove(row)

            def _render(rep: Any) -> None:
                _clear()
                if not rep.items:
                    lbl = Gtk.Label(
                        label=f"No mesh packages found above {rep.threshold:,} polys ({rep.mesh_packages} mesh pkg(s) scanned)."
                    )
                    lbl.add_css_class("llamapkg-subtitle")
                    lbl.set_margin_top(24)
                    lbl.set_margin_bottom(24)
                    plist.append(lbl)
                else:
                    for item in rep.items:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(10)
                        rbox.set_margin_end(10)
                        rbox.set_margin_top(5)
                        rbox.set_margin_bottom(5)

                        sev_pill = Gtk.Label(label=item.severity.upper())
                        sev_pill.add_css_class("llamapkg-pill")
                        sev_pill.add_css_class(
                            "status-amber" if item.severity != "ok" else "status-emerald"
                        )
                        sev_pill.set_valign(Gtk.Align.CENTER)
                        rbox.append(sev_pill)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        t_lbl = Gtk.Label(
                            label=f"{item.max_lod_polys:,} tris · {item.rel_path}", xalign=0.0
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        owner = item.owner or "(unmanaged)"
                        s_lbl = Gtk.Label(
                            label=f"{item.mesh_kind} ({item.mesh_count} meshes) · {item.max_lod_vertices:,} verts · owner: {owner}",
                            xalign=0.0,
                        )
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)

                        if item.owner:
                            btn_dis = make_gtk_icon_button(
                                "warning",
                                "Disable",
                                Gtk,
                                Gdk,
                                GLib,
                                icon_size=14,
                                accessible_label=f"Disable high-poly mod {item.owner}",
                                tooltip=f"Disable managed mod {item.owner} owning {item.rel_path}",
                            )

                            def _dis_mod(_: Any, slug: str = item.owner) -> None:
                                m = self.controller.db.get_mod(slug)
                                if m is not None and m.enabled:
                                    self.controller.toggle_mod(slug)
                                    self._refresh_all()
                                    self._set_status(f"Disabled high-poly mod '{slug}'.")
                                    _do_scan()

                            btn_dis.connect("clicked", _dis_mod)
                            rbox.append(btn_dis)

                        plist.append(rbox)

                flagged = rep.high_count + rep.warning_count
                feedback.set_label(
                    f"Scanned {rep.scanned_packages} .package file(s): {rep.mesh_packages} with meshes, "
                    f"{flagged} above {rep.threshold:,} polys ({rep.high_count} high, {rep.warning_count} warning)."
                )

            def _do_scan(*_: Any) -> None:
                try:
                    thresh = max(500, int(e_thresh.get_text().strip() or "15000"))
                except ValueError:
                    thresh = 15000
                inc_all = chk_all.get_active()
                feedback.set_label("Scanning GEOM & MLOD meshes inside Mods/...")
                self._run_bg(
                    "Scanning mesh polygon counts...",
                    lambda: self.controller.scan_high_poly(threshold=thresh, include_all=inc_all),
                    _render,
                )

            btn_scan.connect("clicked", _do_scan)
            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _on_compat_check(self) -> None:
            dlg = Gtk.Window(
                title=f"Patch Compatibility Status Checker — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(940, 580)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(14)
            outer.set_margin_bottom(14)

            intro = Gtk.Label(
                label=(
                    "Cross-reference installed mods against community broken-mod JSON feeds "
                    "(or a local .json file). Results are cached locally for Mod card badges, Doctor, and Patch Day Safe Mode."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            feed_entry = Gtk.Entry()
            feed_entry.set_hexpand(True)
            feed_entry.set_text(", ".join(self.controller.config.compat.feed_urls))
            feed_entry.set_placeholder_text(
                "https://.../compat-feed.json or local .json path (comma-separated)"
            )
            set_gtk_a11y(
                feed_entry,
                Gtk,
                label="Compatibility Feed URL or File",
                description="One or more http(s):// JSON feed URLs or local .json paths",
            )
            top.append(feed_entry)

            btn_browse = make_gtk_icon_button(
                "folder",
                "Browse JSON...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Choose a local community compatibility JSON file from disk",
            )
            top.append(btn_browse)

            chk_issues = Gtk.CheckButton(label="Only broken / needs update")
            top.append(chk_issues)

            btn_check = make_gtk_icon_button(
                "update",
                "Check Feed",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Fetch the compatibility feed(s), update local cache, and refresh mod badges",
            )
            top.append(btn_check)
            outer.append(top)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            listbox = Gtk.ListBox()
            listbox.add_css_class("llamapkg-list")
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(listbox)
            outer.append(scrolled)

            status_lbl = Gtk.Label(
                label="Enter a compatibility JSON feed URL or browse a local .json file.",
                xalign=0.0,
                wrap=True,
            )
            status_lbl.add_css_class("llamapkg-subtitle")
            outer.append(status_lbl)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_dis_broken = make_gtk_icon_button(
                "warning",
                "Disable Broken Mods",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Safely disable all enabled mods flagged BROKEN (plus transitive dependents)",
            )
            btn_dis_broken.set_sensitive(False)
            bar.append(btn_dis_broken)

            bspacer = Gtk.Box()
            bspacer.set_hexpand(True)
            bar.append(bspacer)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the Patch Compatibility Status Checker dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            state: dict[str, Any] = {"report": None}

            def _clear_rows() -> None:
                while True:
                    row = listbox.get_row_at_index(0)
                    if row is None:
                        break
                    listbox.remove(row)

            def _render_rows() -> None:
                _clear_rows()
                rep = state.get("report")
                if rep is None:
                    return
                only_issues = chk_issues.get_active()
                shown = [
                    m
                    for m in rep.matches
                    if (not only_issues or m.status in {"broken", "needs_update"})
                ]
                if not shown:
                    msg = (
                        "No compatibility issues matched your installed mods."
                        if rep.total_feed_entries > 0
                        else "No compatibility feed loaded yet — enter a feed URL or browse a .json file."
                    )
                    ok_lbl = Gtk.Label(label=msg, xalign=0.0, wrap=True)
                    ok_lbl.add_css_class("llamapkg-ok" if rep.total_feed_entries > 0 else "llamapkg-subtitle")
                    ok_lbl.set_margin_top(12)
                    ok_lbl.set_margin_bottom(12)
                    ok_lbl.set_margin_start(10)
                    listbox.append(ok_lbl)
                else:
                    for m in shown:
                        row_outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                        row_outer.set_margin_start(10)
                        row_outer.set_margin_end(10)
                        row_outer.set_margin_top(6)
                        row_outer.set_margin_bottom(6)

                        row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        row_box.set_hexpand(True)
                        st_txt = "ON" if m.mod_enabled else "OFF"
                        ver_txt = (
                            f" ({m.installed_version or '?'} → {m.fixed_version})"
                            if m.fixed_version
                            else ""
                        )
                        hdr = Gtk.Label(
                            label=f"[{m.badge_label}] {m.mod_name} [{m.mod_slug}] · {st_txt}{ver_txt}",
                            xalign=0.0,
                            wrap=True,
                        )
                        hdr.add_css_class(
                            "llamapkg-danger-text"
                            if m.status == "broken"
                            else "llamapkg-brand-title"
                        )
                        note_bits = [b for b in (m.version_note, m.notes) if b]
                        det = Gtk.Label(
                            label=" · ".join(note_bits) or f"Matched by {m.matched_by}",
                            xalign=0.0,
                            wrap=True,
                        )
                        det.add_css_class("llamapkg-subtitle")
                        row_box.append(hdr)
                        row_box.append(det)
                        row_outer.append(row_box)

                        if m.url:
                            btn_open = self._make_plain_btn(
                                "Open Link",
                                accessible_label=f"Open link for {m.mod_name}",
                                description=f"Open {m.url} in your browser",
                            )
                            btn_open.set_valign(Gtk.Align.CENTER)
                            btn_open.connect(
                                "clicked",
                                lambda _, u=m.url: self._set_status(self.controller.open_url(u)[1]),
                            )
                            row_outer.append(btn_open)
                        listbox.append(row_outer)
                btn_dis_broken.set_sensitive(bool(rep.enabled_broken_slugs))

            def _do_check(*, refresh: bool = True) -> None:
                raw_feeds = feed_entry.get_text().strip()
                btn_check.set_sensitive(False)
                btn_dis_broken.set_sensitive(False)
                status_lbl.set_label(
                    "Fetching Patch Compatibility feed(s)..." if refresh else "Loading cached compatibility statuses..."
                )

                def _done(rep: Any) -> None:
                    state["report"] = rep
                    btn_check.set_sensitive(True)
                    _render_rows()
                    self._refresh_all()
                    mode_lbl = "cached" if rep.from_cache else "live"
                    gv_lbl = f" · patch {rep.feed_game_version}" if rep.feed_game_version else ""
                    if rep.errors and rep.total_feed_entries == 0:
                        msg = f"Error: {rep.errors[0]}"
                    elif rep.total_feed_entries == 0:
                        msg = "No compatibility feed loaded yet. Enter a feed URL or browse a local .json file."
                    else:
                        msg = (
                            f"Checked ({mode_lbl}{gv_lbl}): {len(rep.matches)} matched — "
                            f"{rep.broken_count} broken, {rep.needs_update_count} needs update, "
                            f"{rep.updated_count} updated, {rep.compatible_count} compatible."
                        )
                    status_lbl.set_label(msg)
                    self._set_status(msg)

                def _err(msg: str) -> None:
                    btn_check.set_sensitive(True)
                    status_lbl.set_label(f"Error: {msg}")
                    self._set_status(f"Error: {msg}")

                def _worker() -> None:
                    try:
                        rep = self.controller.check_compat(
                            feed_urls=raw_feeds if (refresh and raw_feeds) else None,
                            refresh=refresh,
                        )
                        GLib.idle_add(lambda r=rep: (_done(r), False)[1])
                    except Exception as exc:
                        err = str(exc)
                        GLib.idle_add(lambda m=err: (_err(m), False)[1])

                threading.Thread(target=_worker, daemon=True).start()

            def _pick_json(_: Any) -> None:
                fd = Gtk.FileDialog(title="Select Community Compatibility JSON Feed")

                def _chosen(d: Any, res: Any) -> None:
                    try:
                        gfile = d.open_finish(res)
                        if gfile is not None and gfile.get_path():
                            feed_entry.set_text(gfile.get_path())
                            _do_check(refresh=True)
                    except Exception:
                        pass

                fd.open(dlg, None, _chosen)

            def _do_disable_broken(_: Any) -> None:
                rep = state.get("report")
                if rep is None or not rep.enabled_broken_slugs:
                    return
                res = self.controller.disable_broken_compat_mods(
                    slugs=list(rep.enabled_broken_slugs)
                )
                self._refresh_all()
                msg = f"Disabled {len(res.succeeded)} broken mod(s)"
                if res.cascaded:
                    msg += f" (+ {len(res.cascaded)} dependent(s))"
                msg += "."
                status_lbl.set_label(msg)
                self._set_status(msg)
                _do_check(refresh=False)

            btn_check.connect("clicked", lambda _: _do_check(refresh=True))
            btn_browse.connect("clicked", _pick_json)
            chk_issues.connect("toggled", lambda _: _render_rows())
            btn_dis_broken.connect("clicked", _do_disable_broken)
            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()
            _do_check(refresh=bool(feed_entry.get_text().strip()))

        def _on_security_scan(self) -> None:
            from llamapkg.security import detect_clamav_binary

            dlg = Gtk.Window(
                title=f"3-Layer Mod Security Scanner — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(920, 580)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(14)
            outer.set_margin_bottom(14)

            intro = Gtk.Label(
                label=(
                    "Layer 1 detects executables, double-extensions & disguised PE/ELF/Mach-O headers. "
                    "Layer 2 statically inspects .ts4script Python AST & .pyc bytecode without executing code. "
                    "Layer 3 optionally checks local ClamAV and VirusTotal SHA-256 hashes (never uploads files)."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            clamav_ok = detect_clamav_binary() is not None
            vt_ok = bool((self.controller.config.security.virustotal_api_key or "").strip())

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            chk_disabled = Gtk.CheckButton(label="Include disabled staged mods")
            top.append(chk_disabled)
            chk_clamav = Gtk.CheckButton(
                label="Layer 3A: ClamAV" if clamav_ok else "Layer 3A: ClamAV (not installed)"
            )
            chk_clamav.set_sensitive(clamav_ok)
            top.append(chk_clamav)
            chk_vt = Gtk.CheckButton(
                label="Layer 3B: VirusTotal Hash" if vt_ok else "Layer 3B: VirusTotal (no API key)"
            )
            chk_vt.set_sensitive(vt_ok)
            top.append(chk_vt)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            top.append(spacer)

            btn_scan_file = make_gtk_icon_button(
                "folder",
                "Scan File / Archive...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Run the 3-Layer Security Scanner on a downloaded archive or mod file before installing",
            )
            top.append(btn_scan_file)

            btn_scan_mods = make_gtk_icon_button(
                "doctor",
                "Scan Mods/",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Run the 3-Layer Security Scanner across The Sims 4 Mods folder",
            )
            top.append(btn_scan_mods)
            outer.append(top)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            listbox = Gtk.ListBox()
            listbox.add_css_class("llamapkg-list")
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(listbox)
            outer.append(scrolled)

            status_lbl = Gtk.Label(label="Scanning Mods/...", xalign=0.0, wrap=True)
            status_lbl.add_css_class("llamapkg-subtitle")
            outer.append(status_lbl)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_quarantine = make_gtk_icon_button(
                "trash",
                "Quarantine Critical (Disable / Trash)",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Disable managed mods with critical security findings and move unmanaged flagged files to Trash",
            )
            btn_quarantine.set_sensitive(False)
            bar.append(btn_quarantine)

            bspacer = Gtk.Box()
            bspacer.set_hexpand(True)
            bar.append(bspacer)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the 3-Layer Mod Security Scanner dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            state: dict[str, Any] = {"report": None, "target": None}

            def _clear_rows() -> None:
                while True:
                    row = listbox.get_row_at_index(0)
                    if row is None:
                        break
                    listbox.remove(row)

            def _do_scan(target: Path | None = None) -> None:
                state["target"] = target
                btn_scan_mods.set_sensitive(False)
                btn_scan_file.set_sensitive(False)
                btn_quarantine.set_sensitive(False)
                status_lbl.set_label(
                    f"Scanning {target.name if target else 'Mods/'} across active security layers..."
                )
                inc_dis = chk_disabled.get_active()
                use_clam = chk_clamav.get_active()
                use_vt = chk_vt.get_active()

                def _exclude_target(slug_to_exclude: str) -> None:
                    try:
                        excl_list = self.controller.exclude_security_mod(slug_to_exclude)
                        self._load_settings_fields()
                        msg = f"Excluded '{slug_to_exclude}' from security scans ({len(excl_list)} trusted total)."
                        status_lbl.set_label(msg)
                        self._set_status(msg)
                        _do_scan(state.get("target"))
                    except Exception as exc:
                        status_lbl.set_label(f"Exclude error: {exc}")
                        self._set_status(f"Error: {exc}")

                def _done(rep: Any) -> None:
                    state["report"] = rep
                    btn_scan_mods.set_sensitive(True)
                    btn_scan_file.set_sensitive(True)
                    _clear_rows()
                    excl_note = (
                        f" · {rep.excluded_files} excluded file(s) skipped ({', '.join(rep.excluded_mods)})"
                        if getattr(rep, "excluded_files", 0)
                        else ""
                    )
                    if not rep.findings:
                        ok_lbl = Gtk.Label(
                            label=(
                                f"Clean! Scanned {rep.scanned_files} file(s) & {rep.scanned_scripts} .ts4script archive(s) "
                                f"— 0 threats detected.{excl_note}"
                            ),
                            xalign=0.0,
                            wrap=True,
                        )
                        ok_lbl.add_css_class("llamapkg-ok")
                        ok_lbl.set_margin_top(12)
                        ok_lbl.set_margin_bottom(12)
                        ok_lbl.set_margin_start(10)
                        listbox.append(ok_lbl)
                    else:
                        for f in rep.findings:
                            row_outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                            row_outer.set_margin_start(10)
                            row_outer.set_margin_end(10)
                            row_outer.set_margin_top(6)
                            row_outer.set_margin_bottom(6)

                            row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                            row_box.set_hexpand(True)
                            loc = (
                                f"{f.relative_path}::{f.member_path}"
                                if f.member_path
                                else f.relative_path
                            )
                            owner = f.owner_slug or "unmanaged"
                            hdr_lbl = Gtk.Label(
                                label=f"[{f.severity.upper()}] ({f.layer}) {f.title} — {loc} [{owner}]",
                                xalign=0.0,
                                wrap=True,
                            )
                            hdr_lbl.add_css_class(
                                "llamapkg-danger-text"
                                if f.severity == "critical"
                                else "llamapkg-subtitle"
                            )
                            det_lbl = Gtk.Label(label=f.details, xalign=0.0, wrap=True)
                            det_lbl.add_css_class("llamapkg-subtitle")
                            row_box.append(hdr_lbl)
                            row_box.append(det_lbl)
                            row_outer.append(row_box)

                            excl_target = f.owner_slug or Path(f.relative_path).stem
                            btn_excl = self._make_plain_btn(
                                "Trust / Exclude",
                                accessible_label=f"Exclude {excl_target} from Security Scans",
                                description=(
                                    f"Add '{excl_target}' to the trusted security exclusion list so known-good mods are skipped"
                                ),
                            )
                            btn_excl.set_valign(Gtk.Align.CENTER)
                            btn_excl.connect("clicked", lambda _, t=excl_target: _exclude_target(t))
                            row_outer.append(btn_excl)
                            listbox.append(row_outer)
                    btn_quarantine.set_sensitive(target is None and rep.critical_count > 0)
                    notes = f" ({' · '.join(rep.layer3_notes)})" if rep.layer3_notes else ""
                    summary_msg = (
                        f"Scanned {rep.scanned_files} file(s) & {rep.scanned_scripts} script(s): "
                        f"{rep.critical_count} critical, {rep.warning_count} warning(s).{excl_note}{notes}"
                    )
                    status_lbl.set_label(summary_msg)
                    self._set_status(summary_msg)

                def _err(msg: str) -> None:
                    btn_scan_mods.set_sensitive(True)
                    btn_scan_file.set_sensitive(True)
                    status_lbl.set_label(f"Error: {msg}")

                def _worker() -> None:
                    try:
                        rep = self.controller.scan_security(
                            target=target,
                            include_disabled=inc_dis,
                            use_clamav=use_clam,
                            use_virustotal=use_vt,
                        )
                        GLib.idle_add(lambda r=rep: (_done(r), False)[1])
                    except Exception as exc:
                        err = str(exc)
                        GLib.idle_add(lambda m=err: (_err(m), False)[1])

                threading.Thread(target=_worker, daemon=True).start()

            def _pick_file(_: Any) -> None:
                fd = Gtk.FileDialog(title="Select Mod Archive or File to Scan")

                def _chosen(d: Any, res: Any) -> None:
                    try:
                        gfile = d.open_finish(res)
                        if gfile is not None and gfile.get_path():
                            _do_scan(Path(gfile.get_path()))
                    except Exception:
                        pass

                fd.open(dlg, None, _chosen)

            def _do_quarantine(_: Any) -> None:
                rep = state.get("report")
                if rep is None or state.get("target") is not None:
                    return
                crit = [f for f in rep.findings if f.severity == "critical"]
                if not crit:
                    return
                try:
                    disabled_mods, trashed = self.controller.quarantine_security_findings(crit)
                    self._refresh_all()
                    _do_scan(None)
                    self._set_status(
                        f"Quarantined: disabled {len(disabled_mods)} mod(s), moved {trashed} file(s) to Trash."
                    )
                except Exception as exc:
                    status_lbl.set_label(f"Quarantine error: {exc}")

            btn_scan_mods.connect("clicked", lambda _: _do_scan(None))
            btn_scan_file.connect("clicked", _pick_file)
            btn_quarantine.connect("clicked", _do_quarantine)
            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()
            _do_scan(None)

        def _on_health_scan(self) -> None:
            dlg = Gtk.Window(
                title=f"Broken CC & Wrong-Game Scanner — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(880, 540)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            chk_dis = Gtk.CheckButton(label="Include disabled staged mods")
            opts.append(chk_dis)
            osp = Gtk.Box()
            osp.set_hexpand(True)
            opts.append(osp)
            btn_rescan = make_gtk_icon_button(
                "search",
                "Rescan Files",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Scan Mods/ for Sims 2/3 packages, 0-byte/corrupt files, broken .ts4script zips, and stray archives",
            )
            opts.append(btn_rescan)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            hlist = Gtk.ListBox()
            hlist.add_css_class("llamapkg-list")
            hlist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(hlist)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Scanning Mods/ for wrong-game, corrupt, 0-byte, and stray files...",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Broken CC Scanner dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            btn_trash = make_gtk_icon_button(
                "trash",
                "Move Selected to Trash",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-danger",
                tooltip="Safely move checked broken, wrong-game, or stray archive files into recoverable Trash",
            )
            btn_trash.set_sensitive(False)
            bar.append(btn_trash)
            outer.append(bar)

            row_checks: list[tuple[Any, Any]] = []

            def _clear() -> None:
                row_checks.clear()
                while True:
                    row = hlist.get_row_at_index(0)
                    if row is None:
                        break
                    hlist.remove(row)

            def _render(rep: Any) -> None:
                _clear()
                if not rep.issues:
                    empty = Gtk.Label(
                        label=f"All clean! Scanned {rep.scanned_packages} .package & {rep.scanned_scripts} .ts4script file(s)."
                    )
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(24)
                    empty.set_margin_bottom(24)
                    hlist.append(empty)
                    btn_trash.set_sensitive(False)
                else:
                    for issue in rep.issues:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(10)
                        rbox.set_margin_end(10)
                        rbox.set_margin_top(5)
                        rbox.set_margin_bottom(5)

                        cb = Gtk.CheckButton()
                        cb.set_active(issue.severity == "error")
                        set_gtk_a11y(
                            cb,
                            Gtk,
                            label=f"Select {issue.rel_path} ({issue.badge_label})",
                            description=issue.detail,
                        )
                        rbox.append(cb)
                        row_checks.append((cb, issue))

                        pill = Gtk.Label(label=issue.badge_label)
                        pill.add_css_class("llamapkg-pill")
                        pill.add_css_class("status-amber")
                        pill.set_valign(Gtk.Align.CENTER)
                        rbox.append(pill)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        owner = issue.owner_slug or "(unmanaged)"
                        t_lbl = Gtk.Label(
                            label=f"{issue.rel_path} · {owner} · {format_size_bytes(issue.size_bytes)}",
                            xalign=0.0,
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        s_lbl = Gtk.Label(label=issue.detail, xalign=0.0, wrap=True)
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)
                        hlist.append(rbox)
                    btn_trash.set_sensitive(True)

                feedback.set_label(
                    f"Scanned {rep.scanned_packages} .package & {rep.scanned_scripts} .ts4script file(s): "
                    f"{rep.error_count} error(s) ({rep.wrong_game_count} wrong-game, {rep.corrupt_count} corrupt/empty), "
                    f"{rep.warning_count} warning(s) ({rep.stray_archive_count} stray archive(s))."
                )

            def _do_scan(*_: Any) -> None:
                btn_trash.set_sensitive(False)
                feedback.set_label("Scanning Mods/ for wrong-game, corrupt, 0-byte, and stray files...")
                inc = chk_dis.get_active()
                self._run_bg(
                    "Scanning for broken & wrong-game CC...",
                    lambda: self.controller.scan_mod_health(include_disabled=inc),
                    _render,
                )

            def _do_trash(*_: Any) -> None:
                chosen = [i for cb, i in row_checks if cb.get_active()]
                if not chosen:
                    feedback.set_label("Check at least one row to move to Trash.")
                    return
                try:
                    res = self.controller.trash_health_issues(chosen, permanent=False)
                    self._refresh_all()
                    msg = (
                        f"Moved {len(res.removed_mods)} mod(s) and {len(res.removed_unmanaged_files)} "
                        f"unmanaged file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed)."
                    )
                    self._set_status(msg)
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            btn_rescan.connect("clicked", _do_scan)
            btn_trash.connect("clicked", _do_trash)
            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _on_priority_rules(self) -> None:
            dlg = Gtk.Window(
                title=f"Load-Order Priorities & Conflict Resolution — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(900, 620)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label=(
                    "Higher Resource.cfg Priority numbers override lower numbers for conflicting .package "
                    "resources (default 500) without renaming or moving mod files."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            conf_hdr = Gtk.Label(label="Detected .package Conflicts", xalign=0.0)
            conf_hdr.add_css_class("llamapkg-brand-title")
            outer.append(conf_hdr)

            conf_scroll = Gtk.ScrolledWindow()
            conf_scroll.set_vexpand(True)
            conf_scroll.set_min_content_height(180)
            conf_list = Gtk.ListBox()
            conf_list.add_css_class("llamapkg-list")
            conf_list.set_selection_mode(Gtk.SelectionMode.NONE)
            conf_scroll.set_child(conf_list)
            outer.append(conf_scroll)

            prio_hdr = Gtk.Label(label="Per-Mod Load-Order Priorities", xalign=0.0)
            prio_hdr.add_css_class("llamapkg-brand-title")
            outer.append(prio_hdr)

            prio_scroll = Gtk.ScrolledWindow()
            prio_scroll.set_vexpand(True)
            prio_scroll.set_min_content_height(180)
            prio_list = Gtk.ListBox()
            prio_list.add_css_class("llamapkg-list")
            prio_list.set_selection_mode(Gtk.SelectionMode.NONE)
            prio_scroll.set_child(prio_list)
            outer.append(prio_scroll)

            feedback = Gtk.Label(label="Scanning DBPF .package conflicts...", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _clear_lb(lb: Any) -> None:
                while True:
                    row = lb.get_row_at_index(0)
                    if row is None:
                        break
                    lb.remove(row)

            def _render_priorities() -> None:
                _clear_lb(prio_list)
                rules = self.controller.list_priority_rules(include_default=True)
                if not rules:
                    empty = Gtk.Label(label="No mods installed yet.")
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(12)
                    empty.set_margin_bottom(12)
                    prio_list.append(empty)
                    return
                for entry in rules:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(8)
                    rbox.set_margin_end(8)
                    rbox.set_margin_top(4)
                    rbox.set_margin_bottom(4)

                    pill = Gtk.Label(label=f"P{entry.priority}")
                    pill.add_css_class("llamapkg-pill")
                    if entry.priority > 500:
                        pill.add_css_class("status-emerald")
                    elif entry.priority < 500:
                        pill.add_css_class("status-amber")
                    else:
                        pill.add_css_class("source-pill")
                    rbox.append(pill)

                    lbl = Gtk.Label(
                        label=f"{entry.name} ({entry.slug}) · {len(entry.package_files)} .package",
                        xalign=0.0,
                    )
                    lbl.set_hexpand(True)
                    rbox.append(lbl)

                    b_up = make_gtk_icon_button(
                        "add",
                        "+100",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        tooltip=f"Raise {entry.slug} priority by +100",
                    )
                    b_up.connect(
                        "clicked",
                        lambda _, s=entry.slug, p=entry.priority: _set_prio(s, min(9999, p + 100)),
                    )
                    rbox.append(b_up)

                    b_dn = make_gtk_icon_button(
                        "warning",
                        "-100",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        tooltip=f"Lower {entry.slug} priority by -100",
                    )
                    b_dn.connect(
                        "clicked",
                        lambda _, s=entry.slug, p=entry.priority: _set_prio(s, max(100, p - 100)),
                    )
                    rbox.append(b_dn)

                    if entry.priority != 500:
                        b_rst = make_gtk_icon_button(
                            "refresh",
                            "Reset",
                            Gtk,
                            Gdk,
                            GLib,
                            icon_size=14,
                            tooltip=f"Reset {entry.slug} back to default Priority 500",
                        )
                        b_rst.connect("clicked", lambda _, s=entry.slug: _set_prio(s, 500))
                        rbox.append(b_rst)

                    prio_list.append(rbox)

            def _render_conflicts(rep: Any) -> None:
                _clear_lb(conf_list)
                if not rep.conflicts:
                    ok = Gtk.Label(
                        label=f"No cross-mod DBPF .package conflicts detected across {rep.scanned_packages} package(s)."
                    )
                    ok.add_css_class("llamapkg-subtitle")
                    ok.set_margin_top(12)
                    ok.set_margin_bottom(12)
                    conf_list.append(ok)
                else:
                    for pair in rep.conflicts:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(8)
                        rbox.set_margin_end(8)
                        rbox.set_margin_top(5)
                        rbox.set_margin_bottom(5)

                        st = Gtk.Label(
                            label="Resolved" if pair.resolved_by_priority else pair.severity.upper()
                        )
                        st.add_css_class("llamapkg-pill")
                        st.add_css_class(
                            "status-emerald" if pair.resolved_by_priority else "status-amber"
                        )
                        rbox.append(st)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        t_lbl = Gtk.Label(
                            label=(
                                f"{pair.owner_a or pair.file_a} (P{pair.priority_a})  ↔  "
                                f"{pair.owner_b or pair.file_b} (P{pair.priority_b}) · {pair.shared_count} shared"
                            ),
                            xalign=0.0,
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        s_lbl = Gtk.Label(label=pair.resolution_reason, xalign=0.0, wrap=True)
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)

                        if pair.owner_a and pair.owner_b:
                            ba = make_gtk_icon_button(
                                "toggle",
                                f"{pair.owner_a} Wins",
                                Gtk,
                                Gdk,
                                GLib,
                                css_class="llamapkg-primary",
                                icon_size=14,
                                tooltip=f"Raise {pair.owner_a} priority above {pair.owner_b}",
                            )
                            ba.connect(
                                "clicked",
                                lambda _, w=pair.owner_a, lo=pair.owner_b: _resolve(w, lo),
                            )
                            rbox.append(ba)

                            bb = make_gtk_icon_button(
                                "toggle",
                                f"{pair.owner_b} Wins",
                                Gtk,
                                Gdk,
                                GLib,
                                icon_size=14,
                                tooltip=f"Raise {pair.owner_b} priority above {pair.owner_a}",
                            )
                            bb.connect(
                                "clicked",
                                lambda _, w=pair.owner_b, lo=pair.owner_a: _resolve(w, lo),
                            )
                            rbox.append(bb)

                        conf_list.append(rbox)
                feedback.set_label(
                    f"Scanned {rep.scanned_packages} .package file(s): {len(rep.conflicts)} conflict(s) "
                    f"({rep.resolved_count} resolved, {rep.unresolved_count} unresolved)."
                )

            def _do_scan(*_: Any) -> None:
                _render_priorities()
                self._run_bg("Scanning DBPF conflicts...", self.controller.scan_conflicts, _render_conflicts)

            def _resolve(winner: str, loser: str) -> None:
                try:
                    res = self.controller.resolve_conflict(winner, loser)
                    self._refresh_all()
                    feedback.set_label(
                        f"Resolved: {res.winner_slug} (P{res.winner_priority}) overrides "
                        f"{res.loser_slug} (P{res.loser_priority}). Synced Mods/Resource.cfg."
                    )
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _set_prio(slug: str, prio: int) -> None:
                try:
                    mod, _ = self.controller.set_mod_priority(slug, prio)
                    self._refresh_all()
                    feedback.set_label(
                        f"Set {mod.slug} -> Priority {mod.load_priority} and synced Mods/Resource.cfg."
                    )
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_rescan = make_gtk_icon_button(
                "conflicts",
                "Rescan Conflicts",
                Gtk,
                Gdk,
                GLib,
                tooltip="Rescan DBPF .package indexes for overlapping resources",
            )
            btn_rescan.connect("clicked", _do_scan)
            bar.append(btn_rescan)

            btn_sync = make_gtk_icon_button(
                "doctor",
                "Sync Resource.cfg",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Write LlamaPkg's managed load-order priority rules into Mods/Resource.cfg",
            )
            btn_sync.connect(
                "clicked",
                lambda _: (
                    self.controller.sync_priority_rules(),
                    feedback.set_label("Synced load-order priority rules into Mods/Resource.cfg."),
                    _render_priorities(),
                ),
            )
            bar.append(btn_sync)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the Load-Order Priorities & Conflict Resolution dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _on_cas_batch_fixer(self) -> None:
            from llamapkg.cas_fixer import CAS_BATCH_FIXES

            dlg = Gtk.Window(
                title=f"CAS CC Batch Fixer (Sims 4 Studio-lite) — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(960, 620)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(14)
            outer.set_margin_bottom(14)

            intro = Gtk.Label(
                label=(
                    "Pure-Python DBPF 2.1 / CASP batch fixer. Patches fixed-size CASP flags losslessly "
                    "and saves an automatic rollback backup before modifying any .package file."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            fixes_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            fixes_card.add_css_class("llamapkg-card")
            fix_cbs: dict[str, Any] = {}
            for spec in CAS_BATCH_FIXES:
                cb = Gtk.CheckButton(label=f"{spec.title} — {spec.description}")
                cb.set_active(spec.fix_id == "disallow_random")
                set_gtk_a11y(cb, Gtk, label=spec.title, description=spec.description)
                fix_cbs[spec.fix_id] = cb
                fixes_card.append(cb)
            outer.append(fixes_card)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sum_lbl = Gtk.Label(label="Inspecting CAS .package files in Mods/...", xalign=0.0, wrap=True)
            sum_lbl.add_css_class("llamapkg-subtitle")
            sum_lbl.set_hexpand(True)
            top.append(sum_lbl)

            btn_scan = make_gtk_icon_button(
                "search",
                "Rescan CAS CC",
                Gtk,
                Gdk,
                GLib,
                tooltip="Re-scan Mods/ for CAS .package flags, ages, genders, and swatch colors",
            )
            top.append(btn_scan)
            outer.append(top)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            listbox = Gtk.ListBox()
            listbox.add_css_class("llamapkg-list")
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(listbox)
            outer.append(scrolled)

            bak_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bak_lbl = Gtk.Label(label="Rollback Backup:", xalign=0.0)
            bak_lbl.add_css_class("llamapkg-subtitle")
            bak_row.append(bak_lbl)
            bak_dd = Gtk.DropDown.new_from_strings(["(No CAS batch-fix backups yet)"])
            bak_dd.set_hexpand(True)
            bak_row.append(bak_dd)
            btn_restore = make_gtk_icon_button(
                "update",
                "Restore Backup",
                Gtk,
                Gdk,
                GLib,
                tooltip="Restore original .package files from the selected CAS batch-fix backup",
            )
            btn_restore.set_sensitive(False)
            bak_row.append(btn_restore)
            outer.append(bak_row)

            status_lbl = Gtk.Label(label="", xalign=0.0, wrap=True)
            status_lbl.add_css_class("llamapkg-subtitle")
            outer.append(status_lbl)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_prev = make_gtk_icon_button(
                "search",
                "Preview (Dry Run)",
                Gtk,
                Gdk,
                GLib,
                tooltip="Preview how many CASP resources and .package files would change without mutating files",
            )
            bar.append(btn_prev)

            btn_apply = make_gtk_icon_button(
                "check",
                "Apply Fixes (Auto-Backup)",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Save an automatic rollback backup and apply checked CAS batch fixes to Mods/",
            )
            bar.append(btn_apply)

            bsp = Gtk.Box()
            bsp.set_hexpand(True)
            bar.append(bsp)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the CAS CC Batch Fixer dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            bak_ids: list[str] = []

            def _refresh_backups() -> None:
                nonlocal bak_ids
                recs = self.controller.list_cas_backups()
                bak_ids = [b.backup_id for b in recs]
                if not recs:
                    bak_dd.set_model(Gtk.StringList.new(["(No CAS batch-fix backups yet)"]))
                    btn_restore.set_sensitive(False)
                else:
                    labels = [
                        f"{b.backup_id} ({b.file_count} file(s), {format_size_bytes(b.total_bytes)}) [{', '.join(b.fix_ids)}]"
                        for b in recs
                    ]
                    bak_dd.set_model(Gtk.StringList.new(labels))
                    btn_restore.set_sensitive(True)

            def _clear_rows() -> None:
                while True:
                    row = listbox.get_row_at_index(0)
                    if row is None:
                        break
                    listbox.remove(row)

            def _do_scan() -> None:
                btn_scan.set_sensitive(False)
                sum_lbl.set_label("Inspecting CAS .package files in Mods/...")

                def _done(rep: Any) -> None:
                    btn_scan.set_sensitive(True)
                    _clear_rows()
                    if not rep.cas_packages:
                        empty = Gtk.Label(
                            label=f"No CASP .package files found across {rep.scanned_packages} scanned package(s).",
                            xalign=0.0,
                        )
                        empty.add_css_class("llamapkg-subtitle")
                        empty.set_margin_top(12)
                        empty.set_margin_bottom(12)
                        empty.set_margin_start(10)
                        listbox.append(empty)
                    else:
                        for pkg in rep.cas_packages:
                            rbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                            rbox.set_margin_start(10)
                            rbox.set_margin_end(10)
                            rbox.set_margin_top(6)
                            rbox.set_margin_bottom(6)
                            owner = pkg.owner_slug or "unmanaged"
                            bt = ", ".join(pkg.body_types[:3]) or "-"
                            hdr = Gtk.Label(
                                label=f"{pkg.rel_path} [{owner}] — {pkg.casp_count} CASP(s), {pkg.random_enabled_count} random-enabled · {bt}",
                                xalign=0.0,
                                wrap=True,
                            )
                            hdr.add_css_class("llamapkg-brand-title")
                            ag = f"{'/'.join(pkg.genders) or '-'} · {', '.join(pkg.ages[:4]) or '-'}"
                            sw = f" · Swatches: {' '.join(pkg.swatch_colors[:8])}" if pkg.swatch_colors else ""
                            det = Gtk.Label(label=f"{ag}{sw}", xalign=0.0, wrap=True)
                            det.add_css_class("llamapkg-subtitle")
                            rbox.append(hdr)
                            rbox.append(det)
                            listbox.append(rbox)
                    sum_lbl.set_label(
                        f"Found {len(rep.cas_packages)} CAS .package(s) ({rep.total_casps} CASP entries, "
                        f"{rep.total_random_enabled} enabled for random townies)."
                    )

                def _worker() -> None:
                    try:
                        rep = self.controller.inspect_cas_cc()
                        GLib.idle_add(lambda r=rep: (_done(r), False)[1])
                    except Exception as exc:
                        err = str(exc)
                        GLib.idle_add(
                            lambda m=err: (
                                btn_scan.set_sensitive(True),
                                status_lbl.set_label(f"Error: {m}"),
                                False,
                            )[2]
                        )

                threading.Thread(target=_worker, daemon=True).start()

            def _do_fix(*, dry_run: bool) -> None:
                chosen = [fid for fid, cb in fix_cbs.items() if cb.get_active()]
                if not chosen:
                    status_lbl.set_label("Select at least one batch fix above first.")
                    return
                btn_prev.set_sensitive(False)
                btn_apply.set_sensitive(False)
                status_lbl.set_label(
                    "Running dry-run preview..." if dry_run else "Backing up & applying CAS batch fixes..."
                )

                def _done(rep: Any) -> None:
                    btn_prev.set_sensitive(True)
                    btn_apply.set_sensitive(True)
                    verb = "Dry run: would patch" if rep.dry_run else "Patched"
                    bak_note = f" (backup: {rep.backup_id})" if rep.backup_id else ""
                    msg = (
                        f"{verb} {rep.total_modified_casps} CASP(s) across {len(rep.modified_packages)} "
                        f".package file(s) ({rep.unchanged_packages} unchanged).{bak_note}"
                    )
                    status_lbl.set_label(msg)
                    self._set_status(msg)
                    if not rep.dry_run:
                        _refresh_backups()
                        self._refresh_all()
                        _do_scan()

                def _worker() -> None:
                    try:
                        rep = self.controller.apply_cas_batch_fix(
                            chosen, dry_run=dry_run, create_backup=not dry_run
                        )
                        GLib.idle_add(lambda r=rep: (_done(r), False)[1])
                    except Exception as exc:
                        err = str(exc)
                        GLib.idle_add(
                            lambda m=err: (
                                btn_prev.set_sensitive(True),
                                btn_apply.set_sensitive(True),
                                status_lbl.set_label(f"Error: {m}"),
                                False,
                            )[3]
                        )

                threading.Thread(target=_worker, daemon=True).start()

            def _do_restore(_: Any) -> None:
                idx = bak_dd.get_selected()
                if not (0 <= idx < len(bak_ids)):
                    return
                try:
                    res = self.controller.restore_cas_backup(bak_ids[idx])
                    msg = f"Restored {len(res.restored_files)} .package file(s) from backup {res.backup_id}."
                    status_lbl.set_label(msg)
                    self._set_status(msg)
                    self._refresh_all()
                    _do_scan()
                except Exception as exc:
                    status_lbl.set_label(f"Restore error: {exc}")

            btn_scan.connect("clicked", lambda _: _do_scan())
            btn_prev.connect("clicked", lambda _: _do_fix(dry_run=True))
            btn_apply.connect("clicked", lambda _: _do_fix(dry_run=False))
            btn_restore.connect("clicked", _do_restore)
            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()
            _refresh_backups()
            _do_scan()

        def _on_cc_bundler(self) -> None:
            dlg = Gtk.Window(
                title=f"Reversible CC Bundler (.package Merger) — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(880, 620)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label=(
                    "Merge pure-.package CC mods into one fast-loading Sims 4 DBPF 2.1 .package. "
                    "Script mods (.ts4script) are excluded for safety, and originals stay staged for one-click unmerging."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            b_hdr = Gtk.Label(label="Active Reversible CC Bundles", xalign=0.0)
            b_hdr.add_css_class("llamapkg-brand-title")
            outer.append(b_hdr)

            b_scroll = Gtk.ScrolledWindow()
            b_scroll.set_vexpand(True)
            b_scroll.set_min_content_height(150)
            b_list = Gtk.ListBox()
            b_list.add_css_class("llamapkg-list")
            b_list.set_selection_mode(Gtk.SelectionMode.NONE)
            b_scroll.set_child(b_list)
            outer.append(b_scroll)

            c_hdr = Gtk.Label(label="Create New CC Bundle (Pure .package Mods Only)", xalign=0.0)
            c_hdr.add_css_class("llamapkg-brand-title")
            outer.append(c_hdr)

            name_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            name_entry = Gtk.Entry()
            name_entry.set_placeholder_text("Bundle Name (e.g. CAS Hair Bundle)...")
            name_entry.set_hexpand(True)
            set_gtk_a11y(
                name_entry,
                Gtk,
                label="New CC Bundle Name",
                description="Enter a name for the new merged CC bundle",
            )
            name_box.append(name_entry)
            outer.append(name_box)

            e_scroll = Gtk.ScrolledWindow()
            e_scroll.set_vexpand(True)
            e_scroll.set_min_content_height(180)
            e_list = Gtk.ListBox()
            e_list.add_css_class("llamapkg-list")
            e_list.set_selection_mode(Gtk.SelectionMode.NONE)
            e_scroll.set_child(e_list)
            outer.append(e_scroll)

            feedback = Gtk.Label(label="Ready.", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            checks: list[tuple[Any, str]] = []

            def _clear_lb(lb: Any) -> None:
                while True:
                    row = lb.get_row_at_index(0)
                    if row is None:
                        break
                    lb.remove(row)

            def _refresh() -> None:
                _clear_lb(b_list)
                _clear_lb(e_list)
                checks.clear()

                bundles = self.controller.list_cc_bundles()
                if not bundles:
                    empty = Gtk.Label(label="No CC bundles yet. Select 2+ pure-.package mods below to merge.")
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(12)
                    empty.set_margin_bottom(12)
                    b_list.append(empty)
                for bm in bundles:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(8)
                    rbox.set_margin_end(8)
                    rbox.set_margin_top(5)
                    rbox.set_margin_bottom(5)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(
                        label=f"{bm.name} ({bm.bundle_slug}) · {format_size_bytes(bm.merged_size_bytes)}",
                        xalign=0.0,
                    )
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(
                        label=(
                            f"{len(bm.member_slugs)} mod(s) ({bm.source_package_count} .package, "
                            f"{bm.resource_count:,} res): {', '.join(bm.member_slugs[:6])}"
                        ),
                        xalign=0.0,
                        wrap=True,
                    )
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    b_reb = make_gtk_icon_button(
                        "refresh",
                        "Rebuild",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        tooltip=f"Rebuild bundle {bm.bundle_slug} from updated staged member files",
                    )
                    b_reb.connect("clicked", lambda _, s=bm.bundle_slug: _do_rebuild(s))
                    rbox.append(b_reb)

                    b_unm = make_gtk_icon_button(
                        "trash",
                        "Unmerge",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-amber",
                        icon_size=14,
                        tooltip=f"Remove merged bundle {bm.bundle_slug} and restore original individual mods",
                    )
                    b_unm.connect("clicked", lambda _, s=bm.bundle_slug: _do_unmerge(s))
                    rbox.append(b_unm)
                    b_list.append(rbox)

                eligible = self.controller.list_bundle_eligible_mods()
                if not eligible:
                    empty_e = Gtk.Label(label="No unbundled pure-.package CC mods available.")
                    empty_e.add_css_class("llamapkg-subtitle")
                    empty_e.set_margin_top(12)
                    empty_e.set_margin_bottom(12)
                    e_list.append(empty_e)
                for mod in eligible:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(8)
                    rbox.set_margin_end(8)
                    rbox.set_margin_top(3)
                    rbox.set_margin_bottom(3)

                    cb = Gtk.CheckButton()
                    set_gtk_a11y(
                        cb,
                        Gtk,
                        label=f"Include {mod.name} in CC bundle",
                        description=f"Select pure-.package mod {mod.slug} to merge into the new bundle",
                    )
                    checks.append((cb, mod.slug))
                    rbox.append(cb)

                    cats = ", ".join(mod.categories) if mod.categories else "-"
                    pkg_cnt = sum(1 for f in mod.files if f.file_type == "package")
                    lbl = Gtk.Label(
                        label=f"{mod.name} ({mod.slug}) · {cats} · {pkg_cnt} .package",
                        xalign=0.0,
                    )
                    lbl.set_hexpand(True)
                    rbox.append(lbl)
                    e_list.append(rbox)

                feedback.set_label(
                    f"{len(bundles)} active bundle(s); {len(eligible)} pure-.package CC mod(s) eligible."
                )

            def _do_create(*_: Any) -> None:
                name = name_entry.get_text().strip()
                slugs = [s for cb, s in checks if cb.get_active()]
                if not name:
                    feedback.set_label("Enter a Bundle Name first.")
                    return
                if len(slugs) < 2:
                    feedback.set_label("Check at least 2 pure-.package CC mods to merge.")
                    return
                try:
                    res = self.controller.create_cc_bundle(name, slugs)
                    name_entry.set_text("")
                    self._refresh_all()
                    _refresh()
                    feedback.set_label(
                        f"Merged {len(res.manifest.member_slugs)} mod(s) into '{res.manifest.name}' "
                        f"({res.manifest.resource_count:,} resources, {format_size_bytes(res.manifest.merged_size_bytes)})."
                    )
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _do_rebuild(slug: str) -> None:
                try:
                    res = self.controller.rebuild_cc_bundle(slug)
                    self._refresh_all()
                    _refresh()
                    feedback.set_label(
                        f"Rebuilt '{res.manifest.name}' ({res.manifest.resource_count:,} resources)."
                    )
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _do_unmerge(slug: str) -> None:
                try:
                    res = self.controller.unmerge_cc_bundle(slug)
                    self._refresh_all()
                    _refresh()
                    feedback.set_label(
                        f"Unmerged '{res.bundle_slug}': restored {len(res.restored_enabled_members)} mod(s) in Mods/."
                    )
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_merge = make_gtk_icon_button(
                "add",
                "Merge Selected into Bundle",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Merge checked pure-.package CC mods into a reversible DBPF 2.1 bundle",
            )
            btn_merge.connect("clicked", _do_create)
            bar.append(btn_merge)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the Reversible CC Bundler dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            dlg.set_child(outer)
            dlg.present()
            _refresh()

        def _on_cas_cc_check(self) -> None:
            dlg = Gtk.Window(
                title=f"CAS CC Missing-Mesh & Required-Pack Checker — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(900, 560)
            self._attach_esc_close(dlg)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label=(
                    "Scans CASP .package resources in Mods/ to flag recolors missing their required custom GEOM "
                    "mesh and CAS CC requiring disabled or unowned Sims 4 packs."
                ),
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            clist = Gtk.ListBox()
            clist.add_css_class("llamapkg-list")
            clist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(clist)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Scanning CASP .package resources in Mods/...", xalign=0.0, wrap=True
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _clear() -> None:
                while True:
                    row = clist.get_row_at_index(0)
                    if row is None:
                        break
                    clist.remove(row)

            def _enable_mods(slugs: list[str]) -> None:
                try:
                    for s in slugs:
                        self.controller.set_mod_enabled(s, True)
                    self._refresh_all()
                    feedback.set_label(f"Re-enabled mesh mod(s): {', '.join(slugs)}.")
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _enable_packs(packs: list[str]) -> None:
                try:
                    cur = set(self.controller.get_disabled_packs())
                    self.controller.set_disabled_packs(sorted(cur - set(packs)))
                    self._refresh_all()
                    feedback.set_label(f"Re-enabled pack(s) in Pack Disabler: {', '.join(packs)}.")
                    _do_scan()
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            def _render(rep: Any) -> None:
                _clear()
                if not rep.issues:
                    ok = Gtk.Label(
                        label=(
                            f"All clear! Scanned {rep.scanned_packages} .package(s) and {rep.scanned_casps} CASP part(s): "
                            "0 missing meshes or pack warnings."
                        )
                    )
                    ok.add_css_class("llamapkg-subtitle")
                    ok.set_margin_top(20)
                    ok.set_margin_bottom(20)
                    clist.append(ok)
                else:
                    for issue in rep.issues:
                        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                        rbox.set_margin_start(8)
                        rbox.set_margin_end(8)
                        rbox.set_margin_top(5)
                        rbox.set_margin_bottom(5)

                        pill = Gtk.Label(
                            label="Missing Mesh"
                            if issue.code == "MISSING_CAS_MESH"
                            else ("Disabled Pack" if issue.code == "REQUIRED_PACK_DISABLED" else "Missing Pack")
                        )
                        pill.add_css_class("llamapkg-pill")
                        pill.add_css_class("status-amber")
                        pill.set_valign(Gtk.Align.CENTER)
                        rbox.append(pill)

                        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                        col.set_hexpand(True)
                        t_lbl = Gtk.Label(
                            label=f"{issue.owner_slug or 'unmanaged'} · {issue.rel_path}",
                            xalign=0.0,
                        )
                        t_lbl.add_css_class("llamapkg-brand-title")
                        s_lbl = Gtk.Label(
                            label=issue.detail + (f" — {issue.hint}" if issue.hint else ""),
                            xalign=0.0,
                            wrap=True,
                        )
                        s_lbl.add_css_class("llamapkg-subtitle")
                        col.append(t_lbl)
                        col.append(s_lbl)
                        rbox.append(col)

                        if issue.code == "MISSING_CAS_MESH" and issue.found_in_disabled_mods:
                            b_fix = make_gtk_icon_button(
                                "toggle",
                                "Enable Mesh Mod",
                                Gtk,
                                Gdk,
                                GLib,
                                css_class="llamapkg-primary",
                                icon_size=14,
                                tooltip=f"Re-enable {', '.join(issue.found_in_disabled_mods)} to restore the missing mesh",
                            )
                            b_fix.connect(
                                "clicked",
                                lambda _, sl=list(issue.found_in_disabled_mods): _enable_mods(sl),
                            )
                            rbox.append(b_fix)
                        elif issue.code == "REQUIRED_PACK_DISABLED" and issue.required_packs:
                            b_fix = make_gtk_icon_button(
                                "toggle",
                                "Enable Pack",
                                Gtk,
                                Gdk,
                                GLib,
                                css_class="llamapkg-primary",
                                icon_size=14,
                                tooltip=f"Re-enable {', '.join(issue.required_packs)} in Pack Disabler",
                            )
                            b_fix.connect(
                                "clicked",
                                lambda _, pk=list(issue.required_packs): _enable_packs(pk),
                            )
                            rbox.append(b_fix)
                        clist.append(rbox)

                feedback.set_label(
                    f"Scanned {rep.scanned_packages} .package(s), {rep.scanned_casps} CASP part(s), "
                    f"{rep.indexed_geoms} GEOM mesh(es): {rep.missing_mesh_count} missing-mesh error(s), "
                    f"{rep.pack_warning_count} required-pack warning(s)."
                )

            def _do_scan(*_: Any) -> None:
                self._run_bg("Scanning CAS CC meshes & packs...", self.controller.scan_cas_cc, _render)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_rescan = make_gtk_icon_button(
                "search",
                "Rescan CAS CC",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Rescan all CASP resources in Mods/ for missing custom meshes and required packs",
            )
            btn_rescan.connect("clicked", _do_scan)
            bar.append(btn_rescan)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            btn_close = self._make_plain_btn(
                "Close",
                description="Close the CAS CC Missing-Mesh & Required-Pack Checker dialog",
                shortcut="Esc",
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)

            dlg.set_child(outer)
            dlg.present()
            _do_scan()

        def _on_conflicts(self) -> None:
            def _done(rep: Any) -> None:
                lines = [
                    f"DBPF 2.1 Conflicts — {rep.scanned_packages} .package file(s), "
                    f"{rep.total_resources_indexed} resource(s) indexed",
                    "",
                ]
                if not rep.conflicts and not rep.corrupt_packages:
                    lines.append("[OK] No cross-mod DBPF resource conflicts detected.")
                for pair in rep.conflicts:
                    tag = "RES " if pair.resolved_by_priority else pair.severity.upper()
                    oa = pair.owner_a or "unmanaged"
                    ob = pair.owner_b or "unmanaged"
                    bd = ", ".join(f"{cnt}x {t}" for t, cnt in pair.type_breakdown.items())
                    lines.append(
                        f"[{tag:4s}] {pair.file_a} [{oa}, P{pair.priority_a}] <-> {pair.file_b} [{ob}, P{pair.priority_b}]"
                    )
                    lines.append(f"       {pair.shared_count} shared: {bd}")
                    if pair.resolution_reason:
                        lines.append(f"       load order: {pair.resolution_reason}")
                    for rk in pair.sample_resources[:5]:
                        lines.append(f"         - {rk.tgi} ({rk.type_name})")
                for cp in rep.corrupt_packages:
                    lines.append(f"[ERR ] Corrupt .package: {cp.rel_path} — {cp.error}")
                self.diag_buffer.set_text("\n".join(lines))
                self._set_status(f"Conflict scan complete: {len(rep.conflicts)} pair(s).")

            self._run_bg("Scanning DBPF .package indexes...", self.controller.scan_conflicts, _done)

        # ── Page 3: LastException Logs ───────────────────────────────────────

        def _build_logs_page(self) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_margin_start(14)
            box.set_margin_end(14)
            box.set_margin_top(10)
            box.set_margin_bottom(10)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.add_css_class("llamapkg-card")

            self.log_dropdown = Gtk.DropDown.new_from_strings(["(No logs found)"])
            self.log_dropdown.set_hexpand(True)
            set_gtk_a11y(
                self.log_dropdown,
                Gtk,
                label="Select exception or crash log",
                description="Choose which lastException or crash log file to inspect",
            )
            self.log_dropdown.connect("notify::selected", lambda *_: self._on_select_log_dropdown())
            bar.append(self.log_dropdown)

            btn_load = make_gtk_icon_button(
                "logs",
                "Refresh Logs",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Re-scan The Sims 4 user data folder for exception and crash logs",
                shortcut="F5",
            )
            btn_load.connect("clicked", lambda _: self._on_load_logs())
            bar.append(btn_load)

            btn_browse = make_gtk_icon_button(
                "folder",
                "Browse File...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Choose any external lastException or crash log file from disk to inspect",
            )
            btn_browse.connect("clicked", lambda _: self._on_browse_log_file())
            bar.append(btn_browse)

            btn_clr = make_gtk_icon_button(
                "cache",
                "Clear Logs & Cache",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Delete old lastException logs and clear stale game cache files",
            )
            btn_clr.connect("clicked", lambda _: (self._on_clear_cache(True), self._on_load_logs()))
            bar.append(btn_clr)
            box.append(bar)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            view = Gtk.TextView(editable=False, monospace=True)
            view.add_css_class("llamapkg-mono")
            self.logs_buffer = view.get_buffer()
            scrolled.set_child(view)
            box.append(scrolled)
            return box

        def _refresh_log_dropdown(self) -> None:
            entries = self.controller.list_log_files()
            self._log_entries = entries
            if not entries:
                model = Gtk.StringList.new(["(No exception or crash logs found)"])
            else:
                labels = [
                    f"{e.path.name} ({e.kind} · {format_size_bytes(e.size_bytes)} · "
                    f"{e.modified_at[:16].replace('T', ' ')})"
                    for e in entries
                ]
                model = Gtk.StringList.new(labels)
            self.log_dropdown.set_model(model)

        def _render_log_result(self, res: Any) -> None:
            if res is None:
                self.logs_buffer.set_text("No lastException/lastUIException logs found.")
                return
            lines = [f"Log: {res.log_file} ({res.total_reports} report(s))", ""]
            if res.suspected_mods:
                lines.append("Suspected installed mod(s):")
                for m in res.suspected_mods:
                    lines.append(f"  - {m.slug} ({m.matched_by}: {m.evidence})")
            else:
                lines.append("No tracked script mod directly matched in traceback.")
            for rep in res.reports:
                lines.append(f"\nReport #{rep.index}: {rep.exception_summary}")
                for fr in rep.mod_frames[-5:]:
                    lines.append(f"  {fr.file_path}:{fr.line}")
            self.logs_buffer.set_text("\n".join(lines))
            self._set_status(f"Inspected {res.log_file.name}.")

        def _on_select_log_dropdown(self) -> None:
            idx = self.log_dropdown.get_selected()
            if 0 <= idx < len(self._log_entries):
                try:
                    self._render_log_result(self.controller.inspect_log(self._log_entries[idx].path))
                except Exception as exc:
                    self._set_status(f"Error: {exc}")
            elif not self._log_entries:
                self._render_log_result(None)

        def _on_browse_log_file(self) -> None:
            dialog = Gtk.FileDialog(title="Select Sims 4 Exception or Crash Log")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._render_log_result(self.controller.inspect_log(Path(gfile.get_path())))
                except Exception as exc:
                    self._set_status(f"Log open cancelled/error: {exc}")

            dialog.open(self.window, None, _done)

        def _on_load_logs(self) -> None:
            self._refresh_log_dropdown()
            if self._log_entries:
                self._on_select_log_dropdown()
            else:
                self._render_log_result(None)

        # ── Page 4: Profiles & 50/50 Bisect ──────────────────────────────────

        def _build_profiles_page(self) -> Any:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_margin_start(14)
            box.set_margin_end(14)
            box.set_margin_top(10)
            box.set_margin_bottom(10)

            pbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            pbar.add_css_class("llamapkg-card")

            p_title = Gtk.Label(label="Mod Profiles", xalign=0.0)
            p_title.add_css_class("llamapkg-brand-title")
            p_title.set_hexpand(True)
            pbar.append(p_title)

            btn_snap = make_gtk_icon_button(
                "save",
                "Save Profile...",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Save the currently enabled set of mods as a named reusable profile",
                shortcut="Ctrl+S",
            )
            btn_snap.connect("clicked", lambda _: self._on_save_profile_dialog())
            pbar.append(btn_snap)

            mb_prof, _ = self._make_menu_button(
                "profiles",
                "Manage",
                [
                    (
                        "profiles",
                        "Save Empty Vanilla",
                        lambda: (
                            self.controller.save_profile(
                                "vanilla", description="Zero mods", empty=True
                            ),
                            self._refresh_all(),
                            self._set_status("Saved empty profile 'vanilla'."),
                        ),
                        "Save a zero-mods 'vanilla' profile for clean testing",
                    ),
                    None,
                    (
                        "downloads",
                        "Export Lockfile...",
                        self._on_export_lockfile,
                        "Export your mod list, sources, and enabled states to a portable JSON lockfile",
                    ),
                    (
                        "adopt",
                        "Restore Lockfile...",
                        self._on_restore_lockfile,
                        "Preview and restore mods and enabled states from a portable JSON lockfile",
                    ),
                    None,
                    (
                        "downloads",
                        "Export Mod Collection (.llamapack)...",
                        self._on_export_collection,
                        "Export a shareable creator-friendly .llamapack collection (links & metadata only)",
                    ),
                    (
                        "adopt",
                        "Import Mod Collection (.llamapack)...",
                        self._on_import_collection,
                        "Preview a .llamapack collection, apply curated metadata, and open missing creator links",
                    ),
                ],
                accessible_label="Manage Profiles and Lockfiles",
                tooltip="Save Empty Vanilla profile or export/restore a portable lockfile",
            )
            pbar.append(mb_prof)
            box.append(pbar)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            self.profiles_listbox = Gtk.ListBox()
            self.profiles_listbox.add_css_class("llamapkg-list")
            self.profiles_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(self.profiles_listbox)
            box.append(scrolled)

            # Dedicated Sims 4 Tools card
            tools_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            tools_card.add_css_class("llamapkg-card")
            t_lbl = Gtk.Label(label="Sims 4 Tools:", xalign=0.0)
            t_lbl.add_css_class("llamapkg-brand-title")
            t_lbl.set_margin_end(6)
            tools_card.append(t_lbl)

            btn_saves = make_gtk_icon_button(
                "save",
                "Saves Backup...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Snapshot, list, and roll back The Sims 4/saves/ backups",
                shortcut="Ctrl+Shift+B",
            )
            btn_saves.connect("clicked", lambda _: self._on_saves_backup())
            tools_card.append(btn_saves)

            btn_patch = make_gtk_icon_button(
                "warning",
                "Patch Day Safe Mode...",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Disable all whole script mods (.ts4script) plus transitively dependent mods while keeping pure CC active",
                shortcut="Ctrl+Shift+P",
            )
            btn_patch.connect("clicked", lambda _: self._on_patch_day())
            tools_card.append(btn_patch)

            btn_packs = make_gtk_icon_button(
                "settings",
                "Pack Disabler...",
                Gtk,
                Gdk,
                GLib,
                tooltip="Generate Steam Launch Options -disablepacks:... flag for Expansion/Game/Stuff Packs & Kits",
            )
            btn_packs.connect("clicked", lambda _: self._on_pack_disabler())
            tools_card.append(btn_packs)
            box.append(tools_card)

            bisect_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            bisect_card.add_css_class("llamapkg-card")
            b_title = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            b_title.append(make_gtk_image("bisect", Gtk, Gdk, GLib, size=20))
            bt_lbl = Gtk.Label(label="50/50 Bisect Troubleshooting", xalign=0.0)
            bt_lbl.add_css_class("llamapkg-brand-title")
            b_title.append(bt_lbl)
            bisect_card.append(b_title)

            self.bisect_label = Gtk.Label(xalign=0.0, wrap=True)
            self.bisect_label.add_css_class("llamapkg-subtitle")
            bisect_card.append(self.bisect_label)

            self.bisect_btns = {}
            bbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            for icon_name, label, css, action, tip in (
                ("bisect", "Start 50/50 Bisect...", "llamapkg-primary", "start", "Choose categories or pinned mods to keep enabled and start a 50/50 binary search"),
                ("check", "Mark Good", "llamapkg-btn", "good", "Report that the bug did NOT reproduce with the currently active half of mods"),
                ("warning", "Mark Bad", "llamapkg-amber", "bad", "Report that the bug DID reproduce with the currently active half of mods"),
                ("trash", "Reset & Disable Culprit", "llamapkg-danger", "reset_dis", "End the bisect session, restore all other mods, and keep the isolated culprit disabled"),
                ("update", "Reset All", "llamapkg-btn", "reset", "End the bisect session and restore all mods to their original pre-bisect state"),
            ):
                btn = make_gtk_icon_button(
                    icon_name, label, Gtk, Gdk, GLib, css_class=css, tooltip=tip
                )
                btn.connect("clicked", lambda _, a=action: self._on_bisect(a))
                self.bisect_btns[action] = btn
                bbar.append(btn)
            bisect_card.append(bbar)
            box.append(bisect_card)
            return box

        def _on_pack_disabler(self) -> None:
            from llamapkg.packs import build_disable_packs_flag, parse_pack_codes

            disabled_set = set(self.controller.get_disabled_packs())
            all_packs = [p for p, _ in self.controller.list_packs()]

            dlg = Gtk.Window(
                title=f"Pack Disabler (-disablepacks) — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(740, 560)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            hint = Gtk.Label(
                label="Check Sims 4 packs to disable, then paste the generated flag into Steam → The Sims 4 → Properties → Launch Options.",
                xalign=0.0,
                wrap=True,
            )
            hint.add_css_class("llamapkg-subtitle")
            outer.append(hint)

            search_entry = Gtk.SearchEntry()
            search_entry.set_placeholder_text("Filter packs by code or name (e.g. EP09, Batuu, Dust)...")
            outer.append(search_entry)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            plist = Gtk.ListBox()
            plist.add_css_class("llamapkg-list")
            plist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(plist)
            outer.append(scrolled)

            custom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            custom_row.append(Gtk.Label(label="Extra Code(s):"))
            e_custom = Gtk.Entry()
            e_custom.set_placeholder_text("Optional future codes, e.g. EP20, SP65")
            e_custom.set_hexpand(True)
            custom_row.append(e_custom)
            outer.append(custom_row)

            flag_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            flag_entry = Gtk.Entry()
            flag_entry.set_editable(False)
            flag_entry.set_hexpand(True)
            flag_entry.set_placeholder_text("(no packs disabled)")
            flag_row.append(flag_entry)
            btn_copy = make_gtk_icon_button(
                "save",
                "Copy Flag",
                Gtk,
                Gdk,
                GLib,
                tooltip="Copy the generated -disablepacks Steam Launch Options flag to your clipboard",
            )
            flag_row.append(btn_copy)
            outer.append(flag_row)

            feedback = Gtk.Label(label="", xalign=0.0)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _combined() -> list[str]:
                codes = list(disabled_set)
                extra = e_custom.get_text().strip()
                if extra:
                    codes.extend(parse_pack_codes(extra))
                return parse_pack_codes(codes)

            def _refresh_flag(*_: Any) -> None:
                try:
                    codes = _combined()
                    flag = build_disable_packs_flag(codes)
                    flag_entry.set_text(flag)
                    btn_copy.set_sensitive(bool(flag))
                    feedback.set_label(
                        f"{len(codes)} pack(s) disabled." if codes else "All packs enabled."
                    )
                except ValueError as exc:
                    feedback.set_label(f"Invalid code: {exc}")
                    btn_copy.set_sensitive(False)

            def _populate(*_: Any) -> None:
                while True:
                    row = plist.get_row_at_index(0)
                    if row is None:
                        break
                    plist.remove(row)
                needle = search_entry.get_text().strip().lower()
                for pack in all_packs:
                    if needle and needle not in pack.code.lower() and needle not in pack.name.lower():
                        continue
                    chk = Gtk.CheckButton(label=f"{pack.code} — {pack.name} [{pack.kind}]")
                    chk.set_active(pack.code in disabled_set)
                    chk.set_margin_start(8)
                    chk.set_margin_top(4)
                    chk.set_margin_bottom(4)

                    def _toggled(btn: Any, code: str = pack.code) -> None:
                        if btn.get_active():
                            disabled_set.add(code)
                        else:
                            disabled_set.discard(code)
                        _refresh_flag()

                    chk.connect("toggled", _toggled)
                    plist.append(chk)

            def _do_copy(*_: Any) -> None:
                flag = flag_entry.get_text().strip()
                if not flag:
                    return
                disp = Gdk.Display.get_default()
                if disp is not None:
                    disp.get_clipboard().set(flag)
                feedback.set_label(f"Copied to clipboard: {flag}")

            def _do_clear(*_: Any) -> None:
                disabled_set.clear()
                e_custom.set_text("")
                _populate()
                _refresh_flag()

            def _do_save(*_: Any) -> None:
                try:
                    saved, flag = self.controller.set_disabled_packs(_combined())
                    disabled_set.clear()
                    disabled_set.update(saved)
                    e_custom.set_text("")
                    flag_entry.set_text(flag)
                    msg = (
                        f"Saved {len(saved)} disabled pack(s): {flag}"
                        if saved
                        else "Saved: all Sims 4 packs enabled."
                    )
                    feedback.set_label(msg)
                    self._set_status(msg)
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            search_entry.connect("search-changed", _populate)
            e_custom.connect("changed", _refresh_flag)
            btn_copy.connect("clicked", _do_copy)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_clear = make_gtk_icon_button(
                "update",
                "Enable All",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Enable All Packs",
                tooltip="Uncheck all packs so every installed Sims 4 pack loads normally",
            )
            btn_clear.connect("clicked", _do_clear)
            bar.append(btn_clear)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Pack Disabler dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            btn_save = make_gtk_icon_button(
                "check",
                "Save Selection",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Persist your disabled pack list so Play Sims 4 applies it automatically",
            )
            btn_save.connect("clicked", _do_save)
            bar.append(btn_save)
            outer.append(bar)
            self._attach_esc_close(dlg)

            _populate()
            _refresh_flag()
            dlg.set_child(outer)
            dlg.present()

        def _on_saves_backup(self) -> None:
            dlg = Gtk.Window(
                title=f"Saves Backup & Rollback — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(820, 520)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            live_lbl = Gtk.Label(label="", xalign=0.0, wrap=True)
            live_lbl.add_css_class("llamapkg-subtitle")
            live_lbl.set_hexpand(True)
            top.append(live_lbl)

            btn_open = make_gtk_icon_button(
                "folder",
                "Open Saves Folder",
                Gtk,
                Gdk,
                GLib,
                tooltip="Open The Sims 4/saves/ folder in your default file manager",
            )
            btn_open.connect("clicked", lambda _: self._set_status(self.controller.open_saves_folder()[1]))
            top.append(btn_open)
            outer.append(top)

            crow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            e_label = Gtk.Entry()
            e_label.set_placeholder_text("Optional label (e.g. Before Patch, Legacy Gen 3)...")
            e_label.set_hexpand(True)
            set_gtk_a11y(
                e_label,
                Gtk,
                label="Save Backup Label",
                description="Optional descriptive label for the new saves backup snapshot",
            )
            crow.append(e_label)

            chk_ver = Gtk.CheckButton(label="Include .ver0–.ver4")
            chk_ver.set_active(True)
            crow.append(chk_ver)

            btn_bak = make_gtk_icon_button(
                "save",
                "Create Backup Now",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Create a timestamped compressed backup snapshot of The Sims 4/saves/",
            )
            crow.append(btn_bak)
            outer.append(crow)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            blist = Gtk.ListBox()
            blist.add_css_class("llamapkg-list")
            blist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(blist)
            outer.append(scrolled)

            feedback = Gtk.Label(
                label="Restoring a backup automatically creates a safety snapshot of current saves first.",
                xalign=0.0,
                wrap=True,
            )
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _refresh_list() -> None:
                sdir = self.controller.saves_dir
                slots = self.controller.list_save_slots()
                total_live = sum(s.size_bytes for s in slots)
                live_lbl.set_label(
                    f"Saves folder: {sdir or '(not detected)'} — {len(slots)} primary slot(s) "
                    f"({format_size_bytes(total_live)})"
                )
                while True:
                    row = blist.get_row_at_index(0)
                    if row is None:
                        break
                    blist.remove(row)
                backups = self.controller.list_save_backups()
                if not backups:
                    empty = Gtk.Label(
                        label="No save backups yet — click 'Create Backup Now' before a game update or mod haul."
                    )
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(24)
                    empty.set_margin_bottom(24)
                    blist.append(empty)
                    return

                for b in backups:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=b.label, xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(
                        label=(
                            f"{b.created_at[:19].replace('T', ' ')} UTC · {b.slot_count} slot(s) "
                            f"({b.file_count}f) · {format_size_bytes(b.archive_size_bytes)} · {b.backup_id}"
                        ),
                        xalign=0.0,
                    )
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    btn_rest = make_gtk_icon_button(
                        "adopt",
                        "Restore",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-amber",
                        icon_size=14,
                        accessible_label=f"Restore save backup {b.label}",
                        tooltip=f"Restore save backup '{b.label}' (creates an automatic safety backup first)",
                    )

                    def _do_restore(_: Any, bid: str = b.backup_id) -> None:
                        try:
                            res = self.controller.restore_save_backup(bid, create_safety_backup=True)
                            _refresh_list()
                            msg = f"Restored {res.restored_files} save file(s) from '{res.backup.label}'."
                            feedback.set_label(msg)
                            self._set_status(msg)
                        except Exception as exc:
                            feedback.set_label(f"Error: {exc}")

                    btn_rest.connect("clicked", _do_restore)
                    rbox.append(btn_rest)

                    btn_del = make_gtk_icon_button(
                        "trash",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-danger",
                        icon_size=14,
                        accessible_label=f"Delete save backup {b.label}",
                        tooltip=f"Permanently delete save backup '{b.label}'",
                    )

                    def _do_del(_: Any, bid: str = b.backup_id) -> None:
                        try:
                            rec = self.controller.delete_save_backup(bid)
                            _refresh_list()
                            feedback.set_label(f"Deleted save backup '{rec.label}'.")
                        except Exception as exc:
                            feedback.set_label(f"Error: {exc}")

                    btn_del.connect("clicked", _do_del)
                    rbox.append(btn_del)
                    blist.append(rbox)

            def _do_backup(*_: Any) -> None:
                lbl = e_label.get_text().strip() or None
                inc_ver = chk_ver.get_active()
                feedback.set_label("Creating compressed backup of The Sims 4/saves/...")

                def _done(rec: Any) -> None:
                    e_label.set_text("")
                    _refresh_list()
                    msg = (
                        f"Created backup '{rec.label}' ({rec.slot_count} slot(s), "
                        f"{format_size_bytes(rec.archive_size_bytes)})."
                    )
                    feedback.set_label(msg)
                    self._set_status(msg)

                self._run_bg(
                    "Creating Sims 4 saves backup...",
                    lambda: self.controller.create_save_backup(label=lbl, include_versions=inc_ver),
                    _done,
                )

            btn_bak.connect("clicked", _do_backup)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Saves Backup and Rollback dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)

            _refresh_list()
            dlg.set_child(outer)
            dlg.present()

        def _on_patch_day(self) -> None:
            dlg = Gtk.Window(
                title=f"Patch Day Safe Mode — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(820, 520)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            intro = Gtk.Label(
                label="Safely disable every whole mod containing a .ts4script file plus any mod that transitively requires them, while keeping pure CAS / Build-Buy CC active.",
                xalign=0.0,
                wrap=True,
            )
            intro.add_css_class("llamapkg-subtitle")
            outer.append(intro)

            opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            chk_prof = Gtk.CheckButton(label="Save 'pre-patch-day' restore profile")
            chk_prof.set_active(True)
            chk_saves = Gtk.CheckButton(label="Backup saves/ first")
            chk_saves.set_active(True)
            chk_cache = Gtk.CheckButton(label="Clear cache")
            chk_cache.set_active(True)
            opts.append(chk_prof)
            opts.append(chk_saves)
            opts.append(chk_cache)
            outer.append(opts)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            plist = Gtk.ListBox()
            plist.add_css_class("llamapkg-list")
            plist.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(plist)
            outer.append(scrolled)

            feedback = Gtk.Label(label="", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_opt = make_gtk_icon_button(
                "settings",
                "Re-Enable Options.ini",
                Gtk,
                Gdk,
                GLib,
                tooltip="Set modsdisabled=0 and scriptmodsenabled=1 in Options.ini after a Sims 4 patch",
            )
            btn_opt.connect("clicked", lambda _: feedback.set_label(self.controller.fix_options_ini()[1]))
            bar.append(btn_opt)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bar.append(sp)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Patch Day Safe Mode dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)

            btn_apply = make_gtk_icon_button(
                "warning",
                "Enter Patch Day Safe Mode",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Disable all whole script mods and transitively dependent mods while keeping pure CC active",
            )
            bar.append(btn_apply)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _refresh_preview() -> None:
                while True:
                    row = plist.get_row_at_index(0)
                    if row is None:
                        break
                    plist.remove(row)
                rep = self.controller.run_patch_day(dry_run=True)
                targets = rep.all_targets()
                btn_apply.set_sensitive(bool(targets))
                if not targets:
                    empty = Gtk.Label(
                        label=f"Already in Patch Day Safe Mode: 0 enabled script mods ({rep.kept_cc_count} pure CC active)."
                    )
                    empty.add_css_class("llamapkg-subtitle")
                    empty.set_margin_top(24)
                    empty.set_margin_bottom(24)
                    plist.append(empty)
                    feedback.set_label("Nothing to disable.")
                    return

                for item in targets:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(5)
                    rbox.set_margin_bottom(5)

                    pill = Gtk.Label(label="SCRIPT" if item.is_script_mod else "CASCADE")
                    pill.add_css_class("llamapkg-pill")
                    pill.add_css_class("status-amber")
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)

                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(label=f"{item.name} ({item.slug})", xalign=0.0)
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(
                        label=f"{item.reason} · {len(item.script_files)} script, {item.package_count} pkg",
                        xalign=0.0,
                    )
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)
                    plist.append(rbox)

                feedback.set_label(
                    f"Preview: will disable {len(rep.script_mods)} script mod(s) + "
                    f"{len(rep.cascade_dependents)} dependent mod(s); {rep.kept_cc_count} pure CC mod(s) stay enabled."
                )

            def _do_apply(*_: Any) -> None:
                try:
                    rep = self.controller.run_patch_day(
                        dry_run=False,
                        save_restore_profile=chk_prof.get_active(),
                        backup_saves=chk_saves.get_active(),
                        clear_cache=chk_cache.get_active(),
                    )
                    self._refresh_all()
                    _refresh_preview()
                    msg = f"Patch Day Safe Mode active: disabled {rep.total_to_disable} mod(s)."
                    feedback.set_label(msg)
                    self._set_status(msg)
                except Exception as exc:
                    feedback.set_label(f"Error: {exc}")

            btn_apply.connect("clicked", _do_apply)
            _refresh_preview()
            dlg.set_child(outer)
            dlg.present()

        def _on_bisect_start_dialog(self) -> None:
            enabled_mods = self.controller.db.list_mods(enabled=True)
            dlg = Gtk.Window(
                title=f"Start 50/50 Bisect — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(600, 520)

            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            # Categories card
            cat_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            cat_card.add_css_class("llamapkg-card")
            c_lbl = Gtk.Label(label="Keep Categories Enabled (--keep-category)", xalign=0.0)
            c_lbl.add_css_class("llamapkg-brand-title")
            cat_card.append(c_lbl)
            cat_flow = Gtk.FlowBox()
            cat_flow.set_selection_mode(Gtk.SelectionMode.NONE)
            cat_flow.set_max_children_per_line(4)
            cat_flow.set_row_spacing(6)
            cat_flow.set_column_spacing(6)
            cat_toggles: dict[str, Any] = {}
            for cname in self.controller.category_options():
                tbtn = Gtk.ToggleButton(label=cname)
                tbtn.add_css_class("llamapkg-cat-toggle")
                tbtn.set_active(cname == "library")
                cat_toggles[cname] = tbtn
                cat_flow.append(tbtn)
            cat_card.append(cat_flow)
            outer.append(cat_card)

            # Pin specific mods list
            m_lbl = Gtk.Label(
                label=f"Pin Specific Enabled Mods (--keep) — {len(enabled_mods)} enabled",
                xalign=0.0,
            )
            m_lbl.add_css_class("llamapkg-brand-title")
            outer.append(m_lbl)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            mlist = Gtk.ListBox()
            mlist.add_css_class("llamapkg-list")
            mlist.set_selection_mode(Gtk.SelectionMode.NONE)
            mod_checks: dict[str, Any] = {}
            for mod in enabled_mods:
                cats = f" [{', '.join(mod.categories)}]" if mod.categories else ""
                chk = Gtk.CheckButton(label=f"{mod.name} ({mod.slug}){cats}")
                chk.set_margin_start(8)
                chk.set_margin_top(4)
                chk.set_margin_bottom(4)
                mod_checks[mod.slug] = chk
                mlist.append(chk)
            scrolled.set_child(mlist)
            outer.append(scrolled)

            chk_cache = Gtk.CheckButton(
                label="Automatically clear localthumbcache.package between bisect steps"
            )
            chk_cache.set_active(True)
            outer.append(chk_cache)

            summary = Gtk.Label(xalign=0.0, wrap=True)
            summary.add_css_class("llamapkg-subtitle")
            outer.append(summary)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.set_halign(Gtk.Align.END)
            btn_cancel = self._make_plain_btn(
                "Cancel", description="Cancel and close the 50/50 bisect setup dialog", shortcut="Esc"
            )
            btn_cancel.connect("clicked", lambda _: dlg.close())
            bar.append(btn_cancel)

            btn_go = make_gtk_icon_button(
                "bisect",
                "Start 50/50 Bisect",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Begin binary-search troubleshooting by disabling half of your non-pinned mods",
            )
            bar.append(btn_go)
            outer.append(bar)
            self._attach_esc_close(dlg)

            def _sync_summary(*_: Any) -> None:
                kcats = {c for c, b in cat_toggles.items() if b.get_active()}
                kslugs = {s for s, cb in mod_checks.items() if cb.get_active()}
                kept = [
                    m.slug
                    for m in enabled_mods
                    if m.slug in kslugs or any(c in kcats for c in m.categories)
                ]
                suspects = len(enabled_mods) - len(kept)
                btn_go.set_sensitive(suspects >= 2)
                if suspects < 2:
                    summary.set_label(
                        f"Keeping {len(kept)} mod(s) leaves {suspects} suspect(s) — need at least 2."
                    )
                else:
                    summary.set_label(
                        f"Will keep {len(kept)} mod(s) enabled and bisect across {suspects} suspect(s)."
                    )

            for b in cat_toggles.values():
                b.connect("toggled", _sync_summary)
            for cb in mod_checks.values():
                cb.connect("toggled", _sync_summary)
            _sync_summary()

            def _do_start(_: Any) -> None:
                kcats = [c for c, b in cat_toggles.items() if b.get_active()]
                kslugs = [s for s, cb in mod_checks.items() if cb.get_active()]
                try:
                    res = self.controller.bisect_start(
                        keep=kslugs or None,
                        keep_categories=kcats or None,
                        clear_cache=chk_cache.get_active(),
                    )
                    dlg.close()
                    self._refresh_all()
                    if res.state is not None:
                        self._set_status(
                            f"Bisect started: {len(res.state.suspects)} suspects ({len(res.state.keep_enabled)} kept)."
                        )
                except Exception as exc:
                    summary.set_label(f"Error: {exc}")

            btn_go.connect("clicked", _do_start)
            dlg.set_child(outer)
            dlg.present()

        def _on_bisect(self, action: str) -> None:
            try:
                if action == "start":
                    self._on_bisect_start_dialog()
                    return
                if action in {"good", "bad"}:
                    self.controller.bisect_verdict(action)
                elif action == "reset_dis":
                    self.controller.bisect_reset(disable_culprit=True)
                elif action == "reset":
                    self.controller.bisect_reset(disable_culprit=False)
                self._refresh_all()
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _refresh_profiles(self) -> None:
            while True:
                row = self.profiles_listbox.get_row_at_index(0)
                if row is None:
                    break
                self.profiles_listbox.remove(row)

            profiles = self.controller.list_profiles()
            if not profiles:
                lbl = Gtk.Label(label="No saved profiles yet — click 'Save current Snapshot' or 'Save Empty Vanilla'.")
                lbl.add_css_class("llamapkg-subtitle")
                lbl.set_margin_top(16)
                lbl.set_margin_bottom(16)
                self.profiles_listbox.append(lbl)
            else:
                for prof in profiles:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)
                    rbox.append(make_gtk_image("profiles", Gtk, Gdk, GLib, size=18))

                    info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    info_box.set_hexpand(True)
                    lbl = Gtk.Label(
                        label=f"{prof.name}  ({len(prof.enabled_mods)} mods)",
                        xalign=0.0,
                    )
                    info_box.append(lbl)
                    sub_parts = prof.preset_badges()
                    if prof.description:
                        sub_parts.append(prof.description)
                    if sub_parts:
                        sub_lbl = Gtk.Label(label=" · ".join(sub_parts), xalign=0.0)
                        sub_lbl.add_css_class("llamapkg-subtitle")
                        sub_lbl.set_wrap(True)
                        info_box.append(sub_lbl)
                    rbox.append(info_box)

                    btn_play = make_gtk_icon_button(
                        "play",
                        "Play",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-primary",
                        icon_size=14,
                        accessible_label=f"Launch Sims 4 with profile {prof.name}",
                        tooltip=f"Switch to '{prof.name}', apply its Save & Pack preset, and launch The Sims 4",
                    )
                    btn_play.connect("clicked", lambda _, n=prof.name: self._on_play_profile(n))
                    rbox.append(btn_play)

                    btn_use = make_gtk_icon_button(
                        "check",
                        "Use",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        accessible_label=f"Switch to profile {prof.name}",
                        tooltip=f"Apply profile '{prof.name}' ({len(prof.enabled_mods)} mods) without launching",
                    )
                    btn_use.connect("clicked", lambda _, n=prof.name: self._on_use_profile(n))
                    rbox.append(btn_use)

                    btn_edit = make_gtk_icon_button(
                        "edit",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        icon_size=14,
                        accessible_label=f"Edit launch preset for {prof.name}",
                        tooltip=f"Edit linked Save slot, Pack Disabler preset, and launch options for '{prof.name}'",
                    )
                    btn_edit.connect(
                        "clicked",
                        lambda _, p=prof: self._on_save_profile_dialog(edit_profile=p),
                    )
                    rbox.append(btn_edit)

                    btn_del = make_gtk_icon_button(
                        "trash",
                        "",
                        Gtk,
                        Gdk,
                        GLib,
                        css_class="llamapkg-danger",
                        icon_size=14,
                        accessible_label=f"Delete profile {prof.name}",
                        tooltip=f"Delete saved profile '{prof.name}'",
                    )
                    btn_del.connect("clicked", lambda _, n=prof.name: self._on_del_profile(n))
                    rbox.append(btn_del)
                    self.profiles_listbox.append(rbox)

            state = self.controller.bisect_status()
            active = state is not None
            isolated = active and bool(state.culprit)
            if self.bisect_btns:
                self.bisect_btns["start"].set_visible(not active)
                self.bisect_btns["good"].set_visible(active and not isolated)
                self.bisect_btns["bad"].set_visible(active and not isolated)
                self.bisect_btns["reset_dis"].set_visible(isolated)
                self.bisect_btns["reset"].set_visible(active)
            if state is None:
                self.bisect_label.set_label(
                    "Idle — start a 50/50 bisect to isolate broken mods after a Sims 4 patch."
                )
            elif state.culprit:
                self.bisect_label.set_label(
                    f"CULPRIT ISOLATED: {state.culprit} — click 'Reset & Disable Culprit' to restore all other mods."
                )
            else:
                self.bisect_label.set_label(
                    f"Step {state.step} — {len(state.suspects)} suspects left "
                    f"(~{state.estimated_steps_remaining} step(s) remaining; {len(state.active_half)} active)."
                )

        def _on_use_profile(self, name: str) -> None:
            try:
                res = self.controller.use_profile(name)
                self._refresh_all()
                self._set_status(f"Switched to profile {res.profile.name!r}.")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_play_profile(self, name: str) -> None:
            try:
                res = self.controller.launch_profile(name)
                self._refresh_all()
                self._set_status(res.message)
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_del_profile(self, name: str) -> None:
            try:
                self.controller.delete_profile(name)
                self._refresh_all()
                self._set_status(f"Deleted profile {name!r}.")
            except Exception as exc:
                self._set_status(f"Error: {exc}")

        def _on_save_profile_dialog(self, edit_profile: ProfileSpec | None = None) -> None:
            is_edit = edit_profile is not None
            dlg = Gtk.Window(
                title=(
                    f"Edit Launch Preset — {edit_profile.name}"
                    if edit_profile is not None
                    else f"Save Mod Profile & Launch Preset — {__app_name__}"
                ),
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(500, 420)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            outer.set_margin_start(16)
            outer.set_margin_end(16)
            outer.set_margin_top(14)
            outer.set_margin_bottom(14)

            name_entry = Gtk.Entry()
            name_entry.set_placeholder_text("Profile name (e.g. legacy, medieval, build-mode)")
            if edit_profile is not None:
                name_entry.set_text(edit_profile.name)
                name_entry.set_editable(False)
                name_entry.set_sensitive(False)
            desc_entry = Gtk.Entry()
            desc_entry.set_placeholder_text("Optional short description")
            if edit_profile is not None and edit_profile.description:
                desc_entry.set_text(edit_profile.description)
            outer.append(Gtk.Label(label="Profile Name:", xalign=0.0))
            outer.append(name_entry)
            outer.append(Gtk.Label(label="Description (optional):", xalign=0.0))
            outer.append(desc_entry)

            # Linked Save Slot dropdown
            slot_values: list[str] = [""]
            slot_labels: list[str] = ["(None — not linked to a save slot)"]
            seen_slots: set[str] = set()
            for slot in self.controller.list_save_slots():
                slot_values.append(slot.filename)
                slot_labels.append(
                    f"{slot.filename} ({format_size_bytes(slot.size_bytes)}, {slot.modified_at[:10]})"
                )
                seen_slots.add(slot.filename)
            if (
                edit_profile is not None
                and edit_profile.linked_save_slot
                and edit_profile.linked_save_slot not in seen_slots
            ):
                slot_values.append(edit_profile.linked_save_slot)
                slot_labels.append(f"{edit_profile.linked_save_slot} (not currently in saves/)")

            save_dd = Gtk.DropDown.new_from_strings(slot_labels)
            if edit_profile is not None and edit_profile.linked_save_slot in slot_values:
                save_dd.set_selected(slot_values.index(edit_profile.linked_save_slot))
            outer.append(Gtk.Label(label="Linked Sims 4 Save Slot:", xalign=0.0))
            outer.append(save_dd)

            save_label_entry = Gtk.Entry()
            save_label_entry.set_placeholder_text("Optional save label (e.g. Legacy Save, Medieval World)")
            if edit_profile is not None and edit_profile.linked_save_label:
                save_label_entry.set_text(edit_profile.linked_save_label)
            outer.append(Gtk.Label(label="Save Label (optional):", xalign=0.0))
            outer.append(save_label_entry)

            # Pack Disabler Preset
            cur_disabled = self.controller.get_disabled_packs()
            cur_hint = (
                f" ({len(cur_disabled)} disabled)"
                if cur_disabled
                else " (0 disabled)"
            )
            pack_modes = ["inherit", "all", "current", "custom"]
            pack_labels = [
                "Inherit Global Pack Disabler",
                "All Packs Enabled (ignore global)",
                f"Use Current Disabled Packs{cur_hint}",
                "Custom Pack Codes...",
            ]
            pack_dd = Gtk.DropDown.new_from_strings(pack_labels)
            packs_entry = Gtk.Entry()
            packs_entry.set_placeholder_text("Comma-separated pack codes (e.g. EP09, GP09, SP18)")
            if edit_profile is not None:
                if edit_profile.disabled_packs is None:
                    pack_dd.set_selected(0)
                elif not edit_profile.disabled_packs:
                    pack_dd.set_selected(1)
                else:
                    pack_dd.set_selected(3)
                    packs_entry.set_text(", ".join(edit_profile.disabled_packs))

            def _sync_packs(*_: Any) -> None:
                idx = pack_dd.get_selected()
                mode = pack_modes[idx] if 0 <= idx < len(pack_modes) else "inherit"
                packs_entry.set_sensitive(mode == "custom")

            pack_dd.connect("notify::selected", _sync_packs)
            _sync_packs()
            outer.append(Gtk.Label(label="Pack Disabler Preset:", xalign=0.0))
            outer.append(pack_dd)
            outer.append(packs_entry)

            chk_cache = Gtk.CheckButton(label="Clear stale localthumbcache.package on launch")
            chk_cache.set_active(
                edit_profile.clear_cache_on_launch if edit_profile is not None else True
            )
            outer.append(chk_cache)

            chk_backup = Gtk.CheckButton(label="Automatically back up The Sims 4/saves/ before launch")
            chk_backup.set_active(
                edit_profile.backup_save_on_launch if edit_profile is not None else False
            )
            outer.append(chk_backup)

            err_lbl = Gtk.Label(xalign=0.0)
            err_lbl.add_css_class("llamapkg-subtitle")
            outer.append(err_lbl)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            bar.set_halign(Gtk.Align.END)
            btn_cancel = self._make_plain_btn(
                "Cancel", description="Cancel and close the Save Profile dialog", shortcut="Esc"
            )
            btn_cancel.connect("clicked", lambda _: dlg.close())
            bar.append(btn_cancel)

            btn_ok = make_gtk_icon_button(
                "save",
                "Save Preset" if is_edit else "Save Profile",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Save the profile and its Save & Pack launch preset settings",
            )
            self._attach_esc_close(dlg)

            def _do_save(*_: Any) -> None:
                raw_name = name_entry.get_text().strip()
                if not raw_name:
                    err_lbl.set_label("Enter a profile name.")
                    return
                try:
                    slot_idx = save_dd.get_selected()
                    save_slot = (
                        slot_values[slot_idx]
                        if 0 <= slot_idx < len(slot_values) and slot_values[slot_idx]
                        else None
                    )
                    save_label = save_label_entry.get_text().strip() or None
                    p_idx = pack_dd.get_selected()
                    p_mode = pack_modes[p_idx] if 0 <= p_idx < len(pack_modes) else "inherit"
                    if p_mode == "inherit":
                        packs: list[str] | None = None
                    elif p_mode == "all":
                        packs = []
                    elif p_mode == "current":
                        packs = self.controller.get_disabled_packs()
                    else:
                        raw_codes = packs_entry.get_text().strip()
                        packs = parse_pack_codes(raw_codes) if raw_codes else []

                    desc = desc_entry.get_text().strip() or None
                    clear_cache = bool(chk_cache.get_active())
                    backup_save = bool(chk_backup.get_active())

                    if edit_profile is not None:
                        spec = self.controller.update_profile_preset(
                            edit_profile.name,
                            description=desc,
                            linked_save_slot=save_slot,
                            linked_save_label=save_label,
                            disabled_packs=packs,
                            clear_cache_on_launch=clear_cache,
                            backup_save_on_launch=backup_save,
                        )
                        status_msg = f"Updated launch preset for profile {spec.name!r}."
                    else:
                        spec = self.controller.save_profile(
                            raw_name,
                            description=desc,
                            linked_save_slot=save_slot,
                            linked_save_label=save_label,
                            disabled_packs=packs,
                            clear_cache_on_launch=clear_cache,
                            backup_save_on_launch=backup_save,
                        )
                        status_msg = f"Saved profile {spec.name!r} ({len(spec.enabled_mods)} mods)."
                    dlg.close()
                    self._refresh_all()
                    self._set_status(status_msg)
                except Exception as exc:
                    err_lbl.set_label(f"Error: {exc}")

            btn_ok.connect("clicked", _do_save)
            name_entry.connect("activate", _do_save)
            bar.append(btn_ok)
            outer.append(bar)
            dlg.set_child(outer)
            dlg.present()

        def _on_export_lockfile(self) -> None:
            dialog = Gtk.FileDialog(title="Export Portable LlamaPkg Lockfile")
            dialog.set_initial_name("llamapkg-lock.json")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.save_finish(res)
                    if gfile is not None and gfile.get_path():
                        written = self.controller.export_lockfile(Path(gfile.get_path()))
                        self._set_status(f"Exported lockfile to {written}.")
                except Exception as exc:
                    self._set_status(f"Export cancelled/error: {exc}")

            dialog.save(self.window, None, _done)

        def _on_export_collection(self) -> None:
            dialog = Gtk.FileDialog(title="Export Shareable Mod Collection (.llamapack)")
            dialog.set_initial_name("sims4-collection.llamapack")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.save_finish(res)
                    if gfile is not None and gfile.get_path():
                        dest = Path(gfile.get_path())
                        written, coll = self.controller.export_collection(
                            dest,
                            title=dest.stem.replace("-", " ").replace("_", " ").title(),
                        )
                        self._set_status(
                            f"Exported Mod Collection {coll.title!r} ({len(coll.mods)} mod link(s)) -> {written}."
                        )
                except Exception as exc:
                    self._set_status(f"Collection export cancelled/error: {exc}")

            dialog.save(self.window, None, _done)

        def _on_import_collection(self) -> None:
            dialog = Gtk.FileDialog(title="Select Shareable Mod Collection (.llamapack)")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._open_collection_import_window(Path(gfile.get_path()))
                except Exception as exc:
                    self._set_status(f"Collection import cancelled/error: {exc}")

            dialog.open(self.window, None, _done)

        def _open_collection_import_window(self, src_path: Path) -> None:
            try:
                plan = self.controller.preview_collection_import(src_path)
            except Exception as exc:
                self._set_status(f"Collection error: {exc}")
                return
            coll = plan.collection
            dlg = Gtk.Window(
                title=f"Mod Collection: {coll.title} — {__app_name__}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(800, 500)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            title_lbl = Gtk.Label(label=f"{coll.title} ({len(plan.items)} mod(s))", xalign=0.0)
            title_lbl.add_css_class("llamapkg-brand-title")
            outer.append(title_lbl)

            summary_lbl = Gtk.Label(
                label=(
                    f"{plan.installed_count} installed · {plan.auto_installable_count} CurseForge · "
                    f"{plan.manual_link_count} creator link(s) · {plan.local_only_count} local-only"
                ),
                xalign=0.0,
                wrap=True,
            )
            summary_lbl.add_css_class("llamapkg-subtitle")
            outer.append(summary_lbl)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            lb = Gtk.ListBox()
            lb.add_css_class("llamapkg-list")
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            for entry in plan.items:
                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                rbox.set_margin_start(10)
                rbox.set_margin_end(10)
                rbox.set_margin_top(5)
                rbox.set_margin_bottom(5)
                pill = Gtk.Label(label=entry.status.replace("_", " ").title())
                pill.add_css_class("llamapkg-pill")
                pill.add_css_class("status-emerald" if entry.status == "installed" else "source-pill")
                rbox.append(pill)
                lbl = Gtk.Label(
                    label=f"{entry.item.name} ({entry.item.slug}) — {entry.detail}",
                    xalign=0.0,
                    wrap=True,
                )
                lbl.set_hexpand(True)
                rbox.append(lbl)
                lb.append(rbox)
            scrolled.set_child(lb)
            outer.append(scrolled)

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_meta = make_gtk_icon_button(
                "check",
                "Apply Curated Metadata",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Apply collection categories, priorities, notes, dependencies, and alternate links to installed mods",
            )

            def _apply_meta(_b: Any) -> None:
                updated = self.controller.apply_collection_metadata(coll)
                self._refresh_all()
                msg = (
                    f"Applied curated metadata to {len(updated)} installed mod(s)."
                    if updated
                    else "All matching installed mods already have this collection's metadata."
                )
                summary_lbl.set_label(msg)
                self._set_status(msg)

            btn_meta.connect("clicked", _apply_meta)
            bar.append(btn_meta)

            btn_links = make_gtk_icon_button(
                "open",
                "Open Missing Creator Links",
                Gtk,
                Gdk,
                GLib,
                tooltip="Open browser tabs for missing mods in this collection so you can download directly from creators",
            )

            def _open_missing(_b: Any) -> None:
                opened = 0
                for entry in plan.items:
                    if entry.status in {"auto_installable", "manual_link"} and entry.open_url:
                        ok, _ = self.controller.open_url(entry.open_url)
                        if ok:
                            opened += 1
                msg = f"Opened {opened} creator download link(s) in your browser."
                summary_lbl.set_label(msg)
                self._set_status(msg)

            btn_links.connect("clicked", _open_missing)
            bar.append(btn_links)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)
            btn_close = self._make_plain_btn(
                "Close", description="Close the Mod Collection import dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()

        def _on_restore_lockfile(self) -> None:
            dialog = Gtk.FileDialog(title="Select LlamaPkg Lockfile to Restore")

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        self._open_restore_window(Path(gfile.get_path()))
                except Exception as exc:
                    self._set_status(f"Restore cancelled/error: {exc}")

            dialog.open(self.window, None, _done)

        def _open_restore_window(self, lockfile_path: Path) -> None:
            dlg = Gtk.Window(
                title=f"Restore Lockfile — {lockfile_path.name}",
                transient_for=self.window,
                modal=True,
            )
            dlg.set_default_size(780, 480)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(12)
            outer.set_margin_bottom(12)

            path_lbl = Gtk.Label(label=f"Lockfile: {lockfile_path}", xalign=0.0)
            path_lbl.add_css_class("llamapkg-subtitle")
            outer.append(path_lbl)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            res_list = Gtk.ListBox()
            res_list.add_css_class("llamapkg-list")
            res_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scrolled.set_child(res_list)
            outer.append(scrolled)

            feedback = Gtk.Label(label="Previewing lockfile...", xalign=0.0, wrap=True)
            feedback.add_css_class("llamapkg-subtitle")
            outer.append(feedback)

            def _render(report: Any) -> None:
                while True:
                    row = res_list.get_row_at_index(0)
                    if row is None:
                        break
                    res_list.remove(row)
                for item in report.items:
                    rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    rbox.set_margin_start(10)
                    rbox.set_margin_end(10)
                    rbox.set_margin_top(6)
                    rbox.set_margin_bottom(6)
                    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                    col.set_hexpand(True)
                    t_lbl = Gtk.Label(
                        label=f"{item.slug} ({item.provider} · target {'ON' if item.desired_enabled else 'OFF'})",
                        xalign=0.0,
                    )
                    t_lbl.add_css_class("llamapkg-brand-title")
                    s_lbl = Gtk.Label(label=item.message, xalign=0.0)
                    s_lbl.add_css_class("llamapkg-subtitle")
                    col.append(t_lbl)
                    col.append(s_lbl)
                    rbox.append(col)

                    pill = Gtk.Label(label=item.status)
                    pill.add_css_class("llamapkg-pill")
                    if item.status in {"installed", "enabled", "would-install"}:
                        pill.add_css_class("status-emerald")
                    elif item.status in {"manual-opened", "manual-required", "local-missing", "error"}:
                        pill.add_css_class("status-amber")
                    else:
                        pill.add_css_class("source-pill")
                    pill.set_valign(Gtk.Align.CENTER)
                    rbox.append(pill)
                    res_list.append(rbox)

                if report.dry_run:
                    feedback.set_label(
                        f"Dry-run preview: {len(report.items)} mod(s) in lockfile. Click 'Restore Now' to apply."
                    )
                else:
                    self._refresh_all()
                    msg = (
                        f"Restore complete: {report.installed_count} installed, "
                        f"{report.toggled_count} toggled, {report.manual_count} manual, {report.error_count} error(s)."
                    )
                    feedback.set_label(msg)
                    self._set_status(msg)

            def _run(dry_run: bool, open_manual: bool) -> None:
                feedback.set_label("Previewing lockfile..." if dry_run else "Restoring mods...")
                self._run_bg(
                    "Restoring lockfile...",
                    lambda: self.controller.restore_lockfile(
                        lockfile_path, dry_run=dry_run, open_manual=open_manual
                    ),
                    _render,
                )

            bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_prev = make_gtk_icon_button(
                "search",
                "Preview",
                Gtk,
                Gdk,
                GLib,
                tooltip="Preview which mods would be installed or toggled without making changes",
            )
            btn_prev.connect("clicked", lambda _: _run(True, False))
            bar.append(btn_prev)

            btn_go = make_gtk_icon_button(
                "downloads",
                "Restore Now",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Install missing auto-downloadable mods and restore enabled states from this lockfile",
            )
            btn_go.connect("clicked", lambda _: _run(False, False))
            bar.append(btn_go)

            btn_open = make_gtk_icon_button(
                "open",
                "Restore + Open Manual Pages",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-amber",
                tooltip="Restore lockfile mods and open browser download pages for manual mods",
            )
            btn_open.connect("clicked", lambda _: _run(False, True))
            bar.append(btn_open)

            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            bar.append(spacer)

            btn_close = self._make_plain_btn(
                "Close", description="Close the Restore Lockfile dialog", shortcut="Esc"
            )
            btn_close.connect("clicked", lambda _: dlg.close())
            bar.append(btn_close)
            outer.append(bar)
            self._attach_esc_close(dlg)
            dlg.set_child(outer)
            dlg.present()
            _run(True, False)

        # ── Page 5: Settings ─────────────────────────────────────────────────

        def _build_settings_page(self) -> Any:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            outer.set_margin_start(14)
            outer.set_margin_end(14)
            outer.set_margin_top(10)
            outer.set_margin_bottom(10)

            scrolled = Gtk.ScrolledWindow()
            scrolled.set_vexpand(True)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

            def _section(title: str) -> Any:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
                card.add_css_class("llamapkg-card")
                hdr = Gtk.Label(label=title, xalign=0.0)
                hdr.add_css_class("llamapkg-brand-title")
                card.append(hdr)
                return card

            def _row(label_text: str, widget: Any, extras: list[Any] | None = None) -> Any:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                lbl = Gtk.Label(label=label_text, xalign=0.0)
                lbl.set_size_request(165, -1)
                widget.set_hexpand(True)
                set_gtk_a11y(
                    widget,
                    Gtk,
                    label=label_text.rstrip(":"),
                    labelled_by=lbl,
                )
                row.append(lbl)
                row.append(widget)
                for ex in extras or []:
                    row.append(ex)
                return row

            # Card 1: Paths & Deployment
            paths_card = _section("Paths & Deployment")

            self.set_mods_entry = Gtk.Entry()
            self.set_mods_entry.set_placeholder_text(
                "Leave blank to auto-detect Steam / Flatpak / Bottles Mods folder"
            )
            btn_browse_mods = make_gtk_icon_button(
                "folder",
                "Browse...",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Browse Mods Directory",
                tooltip="Choose The Sims 4 Mods directory from a folder picker",
            )
            btn_browse_mods.connect(
                "clicked",
                lambda _: self._browse_folder(self.set_mods_entry, "Select The Sims 4 Mods Directory"),
            )
            btn_detect = make_gtk_icon_button(
                "check",
                "Auto-Detect",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Auto-Detect Mods Directory",
                tooltip="Scan Steam, Flatpak, and Bottles prefixes to detect The Sims 4 Mods folder",
            )
            btn_detect.connect("clicked", lambda _: self._on_detect_mods_dir())
            paths_card.append(_row("Mods Directory:", self.set_mods_entry, [btn_browse_mods, btn_detect]))

            self.set_tray_entry = Gtk.Entry()
            self.set_tray_entry.set_placeholder_text(
                "Leave blank to auto-detect sibling The Sims 4/Tray folder"
            )
            btn_browse_tray = make_gtk_icon_button(
                "folder",
                "Browse...",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Browse Tray Directory",
                tooltip="Choose The Sims 4 Tray directory from a folder picker",
            )
            btn_browse_tray.connect(
                "clicked",
                lambda _: self._browse_folder(self.set_tray_entry, "Select The Sims 4 Tray Directory"),
            )
            btn_detect_tray = make_gtk_icon_button(
                "check",
                "Auto-Detect",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Auto-Detect Tray Directory",
                tooltip="Automatically detect The Sims 4 Tray directory alongside your Mods folder",
            )
            btn_detect_tray.connect("clicked", lambda _: self._on_detect_tray_dir())
            paths_card.append(_row("Tray Directory:", self.set_tray_entry, [btn_browse_tray, btn_detect_tray]))

            self.set_dl_entry = Gtk.Entry()
            self.set_dl_entry.set_placeholder_text("Leave blank to auto-detect ~/Downloads")
            btn_browse_dl = make_gtk_icon_button(
                "folder",
                "Browse...",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Browse Browser Downloads Directory",
                tooltip="Choose the folder where your web browser saves downloaded mod archives",
            )
            btn_browse_dl.connect(
                "clicked",
                lambda _: self._browse_folder(self.set_dl_entry, "Select Browser Downloads Directory"),
            )
            paths_card.append(_row("Browser Downloads:", self.set_dl_entry, [btn_browse_dl]))

            self.set_deploy_dd = Gtk.DropDown.new_from_strings(list(VALID_DEPLOY_MODES))
            paths_card.append(_row("Deploy Mode:", self.set_deploy_dd))

            self.set_toolkit_dd = Gtk.DropDown.new_from_strings(list(VALID_GUI_TOOLKITS))
            probe = probe_gui_toolkits()
            installed = []
            if probe.qt_available:
                installed.append(f"Qt6 ({probe.qt_binding})")
            if probe.gtk4_available:
                installed.append("GTK4/libadwaita" if probe.adwaita_available else "GTK4")
            tk_hint = Gtk.Label(
                label=f"Installed: {', '.join(installed) or 'none'} (applies on next launch)",
                xalign=0.0,
            )
            tk_hint.add_css_class("llamapkg-subtitle")
            paths_card.append(_row("Preferred GUI Toolkit:", self.set_toolkit_dd, [tk_hint]))

            self.set_theme_dd = Gtk.DropDown.new_from_strings(list(VALID_UI_THEMES))
            theme_hint = Gtk.Label(
                label="dark, light, system (follows OS), or high-contrast (applies immediately on save)",
                xalign=0.0,
            )
            theme_hint.add_css_class("llamapkg-subtitle")
            paths_card.append(_row("Appearance Theme:", self.set_theme_dd, [theme_hint]))

            self.set_lang_dd = Gtk.DropDown.new_from_strings(list(VALID_UI_LANGUAGES))
            lang_hint = Gtk.Label(
                label="gettext i18n catalog (locales/<lang>/LC_MESSAGES/llamapkg.po)",
                xalign=0.0,
            )
            lang_hint.add_css_class("llamapkg-subtitle")
            paths_card.append(_row("Language (i18n):", self.set_lang_dd, [lang_hint]))

            self.set_update_channel_dd = Gtk.DropDown.new_from_strings(list(VALID_UPDATE_CHANNELS))
            self.set_check_updates_cb = Gtk.CheckButton(label="Notify on newer releases (opt-in)")
            btn_check_app = make_gtk_icon_button(
                "update",
                "Check for App Updates",
                Gtk,
                Gdk,
                GLib,
                tooltip="Check GitHub Releases right now for a newer version of LlamaPkg",
            )
            btn_check_app.connect("clicked", lambda _: self._on_check_app_update())
            paths_card.append(
                _row(
                    "App Updates:",
                    self.set_update_channel_dd,
                    [self.set_check_updates_cb, btn_check_app],
                )
            )
            content.append(paths_card)

            # Card 1b: Active Folders & File Locations
            loc_card = _section("Active Folders & Locations")

            def _loc_row(
                label_text: str, open_cb: Callable[[], None] | None = None
            ) -> tuple[Any, Any]:
                val_lbl = Gtk.Label(xalign=0.0, wrap=True, selectable=True)
                val_lbl.add_css_class("llamapkg-subtitle")
                extras: list[Any] = []
                if open_cb is not None:
                    btn_open = make_gtk_icon_button(
                        "folder",
                        "Open",
                        Gtk,
                        Gdk,
                        GLib,
                        accessible_label=f"Open {label_text.rstrip(':')}",
                        tooltip=f"Open {label_text.rstrip(':')} in your file manager",
                    )
                    btn_open.connect("clicked", lambda _: open_cb())
                    extras.append(btn_open)
                return val_lbl, _row(label_text, val_lbl, extras)

            self.loc_mods_label, r_loc_mods = _loc_row("Mods Folder:", self._on_open_mods_folder)
            loc_card.append(r_loc_mods)
            self.loc_tray_label, r_loc_tray = _loc_row("Tray Folder:", self._on_open_tray_folder)
            loc_card.append(r_loc_tray)
            self.loc_saves_label, r_loc_saves = _loc_row(
                "Saves Folder:",
                lambda: self._set_status(self.controller.open_saves_folder()[1]),
            )
            loc_card.append(r_loc_saves)
            self.loc_staging_label, r_loc_staging = _loc_row("Staging Directory:")
            loc_card.append(r_loc_staging)
            self.loc_config_label, r_loc_cfg = _loc_row("Config File:")
            loc_card.append(r_loc_cfg)
            self.loc_db_label, r_loc_db = _loc_row("Database File:")
            loc_card.append(r_loc_db)
            content.append(loc_card)

            # Card 2: CurseForge API
            cf_card = _section("CurseForge Core API v1")
            self.set_cf_key_entry = Gtk.PasswordEntry()
            self.set_cf_key_entry.set_show_peek_icon(True)
            self.set_cf_key_entry.set_property(
                "placeholder-text", "$2a$10$... (stored with chmod 600 in config.toml)"
            )
            btn_cf_test = make_gtk_icon_button(
                "doctor",
                "Test API",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Test CurseForge API",
                tooltip="Verify CurseForge API connectivity, HTTP status, and key validity",
            )
            btn_cf_test.connect("clicked", lambda _: self._on_test_api("curseforge"))
            cf_card.append(_row("API Key:", self.set_cf_key_entry, [btn_cf_test]))

            self.set_cf_url_entry = Gtk.Entry()
            cf_card.append(_row("Base URL:", self.set_cf_url_entry))

            self.set_cf_timeout_entry = Gtk.Entry()
            self.set_cf_timeout_entry.set_placeholder_text("20")
            cf_card.append(_row("Timeout (seconds):", self.set_cf_timeout_entry))
            content.append(cf_card)

            # Card 3: Patreon Integration
            pt_card = _section("Patreon Integration")
            self.set_pt_tok_entry = Gtk.PasswordEntry()
            self.set_pt_tok_entry.set_show_peek_icon(True)
            self.set_pt_tok_entry.set_property(
                "placeholder-text", "Optional OAuth2 v2 token (URL/RSS works without one)"
            )
            btn_pt_test = make_gtk_icon_button(
                "doctor",
                "Test Patreon",
                Gtk,
                Gdk,
                GLib,
                tooltip="Verify Patreon API token and connectivity",
            )
            btn_pt_test.connect("clicked", lambda _: self._on_test_api("patreon"))
            pt_card.append(_row("Access Token:", self.set_pt_tok_entry, [btn_pt_test]))

            self.set_pt_url_entry = Gtk.Entry()
            pt_card.append(_row("Base URL:", self.set_pt_url_entry))

            self.set_pt_timeout_entry = Gtk.Entry()
            self.set_pt_timeout_entry.set_placeholder_text("20")
            pt_card.append(_row("Timeout (seconds):", self.set_pt_timeout_entry))
            content.append(pt_card)

            # Card 4: Custom Website / Feed / Manifest Probe
            web_card = _section("Custom Website / Feed / Manifest Probe")
            self.set_web_probe_entry = Gtk.Entry()
            self.set_web_probe_entry.set_placeholder_text(
                "https://creator-site.com/... (webpage, RSS/Atom feed, GitHub/JSON manifest, or .zip)"
            )
            self.set_web_probe_entry.connect("activate", lambda _: self._on_probe_web_url())
            btn_web_probe = make_gtk_icon_button(
                "doctor",
                "Probe URL",
                Gtk,
                Gdk,
                GLib,
                tooltip="Check whether the entered website, feed, or manifest URL supports automated update tracking",
            )
            btn_web_probe.connect("clicked", lambda _: self._on_probe_web_url())
            web_card.append(_row("URL to Probe:", self.set_web_probe_entry, [btn_web_probe]))
            content.append(web_card)

            # Card 4b: itch.io Integration
            itch_card = _section("itch.io Integration")
            self.set_itch_key_entry = Gtk.PasswordEntry()
            self.set_itch_key_entry.set_property("show-peek-icon", True)
            self.set_itch_key_entry.set_property(
                "placeholder-text",
                "Optional API key (public data.json, devlog.rss & browser handoff work without one)",
            )
            set_gtk_a11y(
                self.set_itch_key_entry,
                Gtk,
                label="itch.io API Key",
                description="Optional itch.io API key for direct upload listings and downloads",
            )
            btn_itch_test = make_gtk_icon_button(
                "doctor",
                "Test itch.io",
                Gtk,
                Gdk,
                GLib,
                tooltip="Verify itch.io API key or confirm zero-auth public tracking mode",
            )
            btn_itch_test.connect("clicked", lambda _: self._on_test_api("itch"))
            itch_card.append(_row("API Key:", self.set_itch_key_entry, [btn_itch_test]))
            self.set_itch_url_entry = Gtk.Entry()
            itch_card.append(_row("API Base URL:", self.set_itch_url_entry))
            self.set_itch_timeout_entry = Gtk.Entry()
            self.set_itch_timeout_entry.set_placeholder_text("20")
            itch_card.append(_row("Timeout (seconds):", self.set_itch_timeout_entry))
            content.append(itch_card)

            # Card 5: 3-Layer Mod Security Scanner
            sec_card = _section("3-Layer Mod Security Scanner")
            self.set_sec_scan_install_cb = Gtk.CheckButton(
                label="Automatically scan archives & folders before installing (Layer 1 & Layer 2)"
            )
            set_gtk_a11y(
                self.set_sec_scan_install_cb,
                Gtk,
                label="Scan archives on install",
                description="Block archives containing executables, disguised binaries, or malicious .ts4script payloads on install",
            )
            sec_card.append(self.set_sec_scan_install_cb)

            self.set_vt_key_entry = Gtk.PasswordEntry()
            self.set_vt_key_entry.set_property("show-peek-icon", True)
            self.set_vt_key_entry.set_property(
                "placeholder-text",
                "Optional VirusTotal v3 API key for SHA-256 hash-only checks (stored chmod 600)",
            )
            set_gtk_a11y(
                self.set_vt_key_entry,
                Gtk,
                label="VirusTotal API Key",
                description="Optional VirusTotal API key for privacy-first SHA-256 hash lookups without uploading files",
            )
            btn_vt_test = make_gtk_icon_button(
                "doctor",
                "Test VirusTotal",
                Gtk,
                Gdk,
                GLib,
                tooltip="Verify VirusTotal v3 API key and connectivity via a hash-only lookup",
            )
            btn_vt_test.connect("clicked", lambda _: self._on_test_api("virustotal"))
            sec_card.append(_row("VirusTotal API Key:", self.set_vt_key_entry, [btn_vt_test]))

            self.set_vt_url_entry = Gtk.Entry()
            sec_card.append(_row("VirusTotal Base URL:", self.set_vt_url_entry))

            self.set_vt_timeout_entry = Gtk.Entry()
            self.set_vt_timeout_entry.set_placeholder_text("20")
            sec_card.append(_row("Timeout (seconds):", self.set_vt_timeout_entry))

            self.set_sec_excl_entry = Gtk.Entry()
            self.set_sec_excl_entry.set_placeholder_text(
                "Comma-separated trusted mod slugs/names (e.g. better-exceptions)"
            )
            sec_card.append(_row("Excluded Mods:", self.set_sec_excl_entry))
            content.append(sec_card)

            # Card 6: Patch Compatibility Feeds
            compat_card = _section("Patch Compatibility Feeds (Broken-Mod Status)")
            self.set_compat_feeds_entry = Gtk.Entry()
            self.set_compat_feeds_entry.set_placeholder_text(
                "https://.../compat-feed.json or local .json path (comma-separated)"
            )
            btn_cmp_browse = make_gtk_icon_button(
                "folder",
                "Browse...",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Browse Local Compatibility JSON Feed",
                tooltip="Choose a local community compatibility JSON file from disk",
            )
            btn_cmp_browse.connect(
                "clicked",
                lambda _: self._browse_file(
                    self.set_compat_feeds_entry, "Select Community Compatibility JSON Feed"
                ),
            )
            btn_cmp_test = make_gtk_icon_button(
                "doctor",
                "Test Feed",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Test Compatibility Feed",
                tooltip="Fetch and validate the configured Patch Compatibility JSON feed(s)",
            )
            btn_cmp_test.connect("clicked", lambda _: self._on_test_api("compat"))
            compat_card.append(
                _row(
                    "Feed URL(s) / JSON:",
                    self.set_compat_feeds_entry,
                    [btn_cmp_browse, btn_cmp_test],
                )
            )
            self.set_compat_timeout_entry = Gtk.Entry()
            self.set_compat_timeout_entry.set_placeholder_text("15")
            compat_card.append(_row("Timeout (seconds):", self.set_compat_timeout_entry))

            self.set_compat_auto_cb = Gtk.CheckButton(
                label="Highlight broken mods in Doctor and Patch Day Safe Mode"
            )
            set_gtk_a11y(
                self.set_compat_auto_cb,
                Gtk,
                label="Highlight broken mods on Patch Day",
                description="Include feed-flagged broken mods in Doctor diagnostics and Patch Day Safe Mode",
            )
            compat_card.append(self.set_compat_auto_cb)
            content.append(compat_card)

            self.settings_feedback_label = Gtk.Label(xalign=0.0, wrap=True)
            self.settings_feedback_label.add_css_class("llamapkg-subtitle")
            content.append(self.settings_feedback_label)

            scrolled.set_child(content)
            outer.append(scrolled)

            # Bottom save/reload bar
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            fspacer = Gtk.Box()
            fspacer.set_hexpand(True)
            footer.append(fspacer)

            btn_reload = make_gtk_icon_button(
                "update",
                "Reload",
                Gtk,
                Gdk,
                GLib,
                accessible_label="Reload Saved Settings",
                tooltip="Discard unsaved edits and reload settings from config.toml",
                shortcut="F5",
            )
            btn_reload.connect("clicked", lambda _: self._load_settings_fields(notify=True))
            footer.append(btn_reload)

            btn_desktop = make_gtk_icon_button(
                "app",
                "Install App Launcher",
                Gtk,
                Gdk,
                GLib,
                tooltip="Install LlamaPkg's .desktop launcher and stylized Llama SVG icon into ~/.local/share/",
            )
            btn_desktop.connect("clicked", lambda _: self._on_install_desktop_launcher())
            footer.append(btn_desktop)

            btn_save = make_gtk_icon_button(
                "save",
                "Save Settings",
                Gtk,
                Gdk,
                GLib,
                css_class="llamapkg-primary",
                tooltip="Persist all configuration changes to ~/.config/llamapkg/config.toml",
                shortcut="Ctrl+S",
            )
            btn_save.connect("clicked", lambda _: self._on_save_settings())
            footer.append(btn_save)
            outer.append(footer)
            return outer

        def _on_install_desktop_launcher(self) -> None:
            try:
                st = self.controller.install_desktop_launcher()
                msg = f"Installed desktop launcher ({st.desktop_file}) & SVG icon ({st.icon_file})."
                self.settings_feedback_label.set_label(msg)
                self._set_status(msg)
            except Exception as exc:
                msg = f"Error: {exc}"
                self.settings_feedback_label.set_label(msg)
                self._set_status(msg)

        def _browse_folder(self, target_entry: Any, title: str) -> None:
            dialog = Gtk.FileDialog(title=title)

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.select_folder_finish(res)
                    if gfile is not None and gfile.get_path():
                        target_entry.set_text(gfile.get_path())
                except Exception:
                    pass

            dialog.select_folder(self.window, None, _done)

        def _browse_file(self, target_entry: Any, title: str) -> None:
            dialog = Gtk.FileDialog(title=title)

            def _done(dlg: Any, res: Any) -> None:
                try:
                    gfile = dlg.open_finish(res)
                    if gfile is not None and gfile.get_path():
                        target_entry.set_text(gfile.get_path())
                except Exception:
                    pass

            dialog.open(self.window, None, _done)

        def _on_detect_mods_dir(self) -> None:
            installs = self.controller.detect_installations()
            if not installs:
                msg = (
                    "No Steam, Flatpak, or Bottles Sims 4 installation auto-detected. "
                    "Use Browse to pick Mods/ manually."
                )
                self.settings_feedback_label.set_label(msg)
                self._set_status("No Sims 4 Mods folder auto-detected.")
                return
            best = installs[0]
            self.set_mods_entry.set_text(str(best.mods_dir))
            self.settings_feedback_label.set_label(
                f"Detected ({best.source_kind}): {best.mods_dir} — click 'Save Settings' to persist."
            )
            self._set_status(f"Auto-detected Sims 4 Mods folder ({best.source_kind}).")

        def _on_detect_tray_dir(self) -> None:
            installs = self.controller.detect_installations()
            if installs:
                best = installs[0]
                tray_path = best.game_data_dir / "Tray"
                self.set_tray_entry.set_text(str(tray_path))
                self.settings_feedback_label.set_label(
                    f"Detected ({best.source_kind}): {tray_path} — click 'Save Settings' to persist."
                )
                self._set_status(f"Auto-detected Sims 4 Tray folder ({best.source_kind}).")
                return
            raw_mods = self.set_mods_entry.get_text().strip()
            base_mods = Path(raw_mods).expanduser() if raw_mods else self.controller.mods_dir
            if base_mods is not None:
                gdir = base_mods.parent if base_mods.name.lower() == "mods" else base_mods
                tray_path = gdir / "Tray"
                self.set_tray_entry.set_text(str(tray_path))
                self.settings_feedback_label.set_label(
                    f"Derived from Mods folder: {tray_path} — click 'Save Settings' to persist."
                )
                self._set_status("Derived Sims 4 Tray folder from Mods directory.")
                return
            self.settings_feedback_label.set_label(
                "No Sims 4 Tray folder auto-detected. Use Browse to pick Tray/ manually."
            )
            self._set_status("No Sims 4 Tray folder auto-detected.")

        def _load_settings_fields(self, *, notify: bool = False) -> None:
            cfg = self.controller.load_persisted_config()
            self.set_mods_entry.set_text(str(cfg.mods_dir) if cfg.mods_dir else "")
            self.set_tray_entry.set_text(str(cfg.tray_dir) if cfg.tray_dir else "")
            self.set_dl_entry.set_text(
                str(cfg.browser_downloads_dir) if cfg.browser_downloads_dir else ""
            )
            if cfg.deploy_mode in VALID_DEPLOY_MODES:
                self.set_deploy_dd.set_selected(VALID_DEPLOY_MODES.index(cfg.deploy_mode))
            if cfg.ui.toolkit in VALID_GUI_TOOLKITS:
                self.set_toolkit_dd.set_selected(VALID_GUI_TOOLKITS.index(cfg.ui.toolkit))
            if cfg.ui.theme in VALID_UI_THEMES:
                self.set_theme_dd.set_selected(VALID_UI_THEMES.index(cfg.ui.theme))
            if cfg.ui.language in VALID_UI_LANGUAGES:
                self.set_lang_dd.set_selected(VALID_UI_LANGUAGES.index(cfg.ui.language))
            if cfg.ui.update_channel in VALID_UPDATE_CHANNELS:
                self.set_update_channel_dd.set_selected(
                    VALID_UPDATE_CHANNELS.index(cfg.ui.update_channel)
                )
            self.set_check_updates_cb.set_active(bool(cfg.ui.check_updates))
            self.set_cf_key_entry.set_text(cfg.curseforge.api_key or "")
            self.set_cf_url_entry.set_text(cfg.curseforge.base_url)
            self.set_cf_timeout_entry.set_text(f"{cfg.curseforge.timeout_seconds:g}")
            self.set_pt_tok_entry.set_text(cfg.patreon.access_token or "")
            self.set_pt_url_entry.set_text(cfg.patreon.base_url)
            self.set_pt_timeout_entry.set_text(f"{cfg.patreon.timeout_seconds:g}")
            self.set_itch_key_entry.set_text(cfg.itch.api_key or "")
            self.set_itch_url_entry.set_text(cfg.itch.api_base_url)
            self.set_itch_timeout_entry.set_text(f"{cfg.itch.timeout_seconds:g}")
            self.set_sec_scan_install_cb.set_active(bool(cfg.security.scan_on_install))
            self.set_vt_key_entry.set_text(cfg.security.virustotal_api_key or "")
            self.set_vt_url_entry.set_text(cfg.security.virustotal_base_url)
            self.set_vt_timeout_entry.set_text(f"{cfg.security.virustotal_timeout_seconds:g}")
            self.set_sec_excl_entry.set_text(", ".join(cfg.security.excluded_slugs))
            self.set_compat_feeds_entry.set_text(", ".join(cfg.compat.feed_urls))
            self.set_compat_timeout_entry.set_text(f"{cfg.compat.timeout_seconds:g}")
            self.set_compat_auto_cb.set_active(bool(cfg.compat.auto_check_on_patch))
            if notify:
                msg = "Reloaded saved settings from config.toml."
                self.settings_feedback_label.set_label(msg)
                self._set_status(msg)
            else:
                self.settings_feedback_label.set_label("")

        def _on_save_settings(self) -> None:
            try:
                deploy_mode = VALID_DEPLOY_MODES[self.set_deploy_dd.get_selected()]
                ui_toolkit = VALID_GUI_TOOLKITS[self.set_toolkit_dd.get_selected()]
                ui_theme = VALID_UI_THEMES[self.set_theme_dd.get_selected()]
                ui_language = VALID_UI_LANGUAGES[self.set_lang_dd.get_selected()]
                ui_update_channel = VALID_UPDATE_CHANNELS[self.set_update_channel_dd.get_selected()]
                ui_check_updates = bool(self.set_check_updates_cb.get_active())
                saved = self.controller.save_settings(
                    mods_dir=self.set_mods_entry.get_text(),
                    tray_dir=self.set_tray_entry.get_text(),
                    browser_downloads_dir=self.set_dl_entry.get_text(),
                    deploy_mode=deploy_mode,
                    ui_toolkit=ui_toolkit,
                    ui_theme=ui_theme,
                    ui_language=ui_language,
                    ui_check_updates=ui_check_updates,
                    ui_update_channel=ui_update_channel,
                    curseforge_api_key=self.set_cf_key_entry.get_text(),
                    curseforge_base_url=self.set_cf_url_entry.get_text(),
                    curseforge_timeout=self.set_cf_timeout_entry.get_text(),
                    patreon_access_token=self.set_pt_tok_entry.get_text(),
                    patreon_base_url=self.set_pt_url_entry.get_text(),
                    patreon_timeout=self.set_pt_timeout_entry.get_text(),
                    itch_api_key=self.set_itch_key_entry.get_text(),
                    itch_api_base_url=self.set_itch_url_entry.get_text(),
                    itch_timeout=self.set_itch_timeout_entry.get_text(),
                    scan_on_install=self.set_sec_scan_install_cb.get_active(),
                    virustotal_api_key=self.set_vt_key_entry.get_text(),
                    virustotal_base_url=self.set_vt_url_entry.get_text(),
                    virustotal_timeout=self.set_vt_timeout_entry.get_text(),
                    security_excluded_slugs=self.set_sec_excl_entry.get_text(),
                    compat_feed_urls=self.set_compat_feeds_entry.get_text(),
                    compat_timeout=self.set_compat_timeout_entry.get_text(),
                    compat_auto_check=self.set_compat_auto_cb.get_active(),
                )
                self._css_provider = _apply_theme_css(
                    Gtk, Gdk, Adw, saved.ui.theme, self._css_provider
                )
                set_locale(saved.ui.language)
                self._refresh_all()
                msg = (
                    f"Saved settings (deploy: {saved.deploy_mode}, toolkit: {saved.ui.toolkit}, "
                    f"theme: {saved.ui.theme}, lang: {saved.ui.language}, "
                    f"excluded mods: {len(saved.security.excluded_slugs)})."
                )
                self.settings_feedback_label.set_label(msg)
                self._set_status(msg)
            except Exception as exc:
                self.settings_feedback_label.set_label(f"Error: {exc}")
                self._set_status(f"Error: {exc}")

        def _on_check_app_update(self) -> None:
            channel = VALID_UPDATE_CHANNELS[self.set_update_channel_dd.get_selected()]
            self.settings_feedback_label.set_label(
                f"Checking GitHub Releases ({channel} channel) for LlamaPkg updates..."
            )
            self._set_status(f"Checking LlamaPkg updates ({channel})...")

            def _worker() -> None:
                info = self.controller.check_app_update(channel=channel, refresh=True)
                if info.error:
                    msg = f"App update check ({info.channel}): {info.error}"
                elif info.update_available:
                    msg = (
                        f"Newer LlamaPkg available ({info.channel}): "
                        f"{info.current_version} -> {info.latest_version or info.tag_name} "
                        f"({info.release_url or 'GitHub Releases'})"
                    )
                else:
                    msg = (
                        f"LlamaPkg {info.current_version} is up to date on the {info.channel} channel "
                        f"(latest: {info.latest_version or info.tag_name or info.current_version})."
                    )
                GLib.idle_add(lambda: (self.settings_feedback_label.set_label(msg), self._set_status(msg), False)[-1])

            threading.Thread(target=_worker, daemon=True).start()

        def _on_test_api(self, provider: str) -> None:
            cf_key = self.set_cf_key_entry.get_text()
            cf_url = self.set_cf_url_entry.get_text()
            pt_tok = self.set_pt_tok_entry.get_text()
            pt_url = self.set_pt_url_entry.get_text()
            itch_key = self.set_itch_key_entry.get_text()
            itch_url = self.set_itch_url_entry.get_text()
            vt_key = self.set_vt_key_entry.get_text()
            vt_url = self.set_vt_url_entry.get_text()
            vt_timeout = self.set_vt_timeout_entry.get_text()
            cmp_feeds = self.set_compat_feeds_entry.get_text()
            cmp_timeout = self.set_compat_timeout_entry.get_text()
            label_map = {
                "curseforge": "CurseForge",
                "patreon": "Patreon",
                "itch": "itch.io",
                "virustotal": "VirusTotal",
                "compat": "Compatibility Feed",
            }
            prov_label = label_map.get(provider, provider.title())

            def _done(diag: Any) -> None:
                status = f"HTTP {diag.status_code}" if diag.status_code else "no HTTP response"
                prefix = "[OK]" if diag.ok else "[ERR]"
                text = f"{prefix} {prov_label} ({status}): {diag.diagnosis}"
                if diag.hint:
                    text += f" — {diag.hint}"
                self.settings_feedback_label.set_label(text)
                self._set_status(text)

            self._run_bg(
                f"Testing {prov_label}...",
                lambda: self.controller.test_provider_api(
                    provider,
                    curseforge_api_key=cf_key,
                    curseforge_base_url=cf_url,
                    patreon_access_token=pt_tok,
                    patreon_base_url=pt_url,
                    itch_api_key=itch_key,
                    itch_api_base_url=itch_url,
                    virustotal_api_key=vt_key,
                    virustotal_base_url=vt_url,
                    virustotal_timeout=vt_timeout,
                    compat_feed_urls=cmp_feeds,
                    compat_timeout=cmp_timeout,
                ),
                _done,
            )

        def _on_probe_web_url(self) -> None:
            url = self.set_web_probe_entry.get_text().strip()
            if not url:
                msg = "Enter an http(s):// URL to probe first."
                self.settings_feedback_label.set_label(msg)
                self._set_status(msg)
                return

            def _done(diag: Any) -> None:
                status = f"HTTP {diag.status_code}" if diag.status_code else "no HTTP response"
                prefix = "[OK]" if diag.ok else "[ERR]"
                text = f"{prefix} Web ({status}): {diag.diagnosis}"
                if diag.hint:
                    text += f" — {diag.hint}"
                self.settings_feedback_label.set_label(text)
                self._set_status(text)

            self._run_bg(
                f"Probing {url}...",
                lambda: self.controller.probe_web_url(url),
                _done,
            )

        def _on_acknowledge_patch(self) -> None:
            gv = self.controller.acknowledge_game_version()
            self._refresh_all()
            if gv.current_version:
                self._set_status(f"Acknowledged The Sims 4 patch {gv.current_version}.")

        def _refresh_locations_card(self, summary: Any) -> None:
            mods_txt = (
                f"{summary.mods_dir}  ({summary.deploy_mode})"
                if summary.mods_dir
                else (summary.error or "(not detected)")
            )
            tray_txt = str(self.controller.tray_dir) if self.controller.tray_dir else "(not detected)"
            saves_txt = str(self.controller.saves_dir) if self.controller.saves_dir else "(not detected)"
            if self.loc_mods_label is not None:
                self.loc_mods_label.set_label(mods_txt)
            if self.loc_tray_label is not None:
                self.loc_tray_label.set_label(tray_txt)
            if self.loc_saves_label is not None:
                self.loc_saves_label.set_label(saves_txt)
            if self.loc_staging_label is not None:
                self.loc_staging_label.set_label(str(self.controller.paths.staging_dir))
            if self.loc_config_label is not None:
                self.loc_config_label.set_label(str(self.controller.paths.config_file))
            if self.loc_db_label is not None:
                self.loc_db_label.set_label(str(self.controller.paths.db_file))

        def _refresh_header(self) -> None:
            s = self.controller.summary()
            tk = "GTK4 + libadwaita" if Adw is not None else "GTK4"
            self.count_pill.set_label(f"{s.enabled_mods} / {s.total_mods} active")
            self.bisect_pill.set_visible(s.bisect_active)
            gv = self.controller.check_game_version()
            if self.game_ver_pill is not None:
                if gv.current_version:
                    self.game_ver_pill.set_label(f"Sims 4 {gv.current_version}")
                    self.game_ver_pill.set_visible(True)
                else:
                    self.game_ver_pill.set_visible(False)
            if self.patch_banner is not None and self.patch_banner_label is not None:
                if gv.updated_since_last_seen and gv.current_version:
                    stale_note = (
                        f" — {len(gv.stale_script_mods)} enabled script mod(s) predate this patch."
                        if gv.stale_script_mods
                        else " — review script mods before loading saves."
                    )
                    self.patch_banner_label.set_label(
                        f"Sims 4 patch detected: {gv.last_seen_version} → {gv.current_version}{stale_note}"
                    )
                    self.patch_banner.set_visible(True)
                else:
                    self.patch_banner.set_visible(False)
            self._refresh_locations_card(s)
            self._set_status(f"{__app_name__} {__version__} ({tk}) — Ready")

        def _refresh_all(self) -> None:
            self._refresh_mods()
            self._refresh_tray()
            self._refresh_log_dropdown()
            self._refresh_profiles()
            self._refresh_header()
            trash_cnt = len(self.controller.list_trash_items())
            trash_txt = f"Trash ({trash_cnt})" if trash_cnt else "Trash"
            if self.btn_trash_label is not None:
                self.btn_trash_label.set_label(trash_txt)
            if self.btn_tray_trash_label is not None:
                self.btn_tray_trash_label.set_label(trash_txt)

    app = LlamaPkgGtkApp()
    return int(app.run([]))
