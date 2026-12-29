# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Shared accessibility helpers, ARIA/AT-SPI metadata utilities, and keyboard shortcut catalog.

Used across Qt6, GTK4/libadwaita, and the curses TUI so screen readers (Orca/AT-SPI2),
keyboard-only users, and low-vision users get consistent labels, descriptions, focus
navigation, live announcements, and shortcut documentation everywhere.
"""

from __future__ import annotations

import re
from typing import Any

# Categorized GUI keyboard shortcuts displayed in the F1 / Ctrl+? Shortcuts Help dialog
# across both Qt6 and GTK4. Each entry is `(shortcut_display, description)`.
GUI_SHORTCUT_SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Global Navigation",
        (
            ("Ctrl+1", "Switch to Mods tab"),
            ("Ctrl+2", "Switch to Tray (Lots / Households) tab"),
            ("Ctrl+3", "Switch to Doctor & Conflicts tab"),
            ("Ctrl+4", "Switch to LastException Logs tab"),
            ("Ctrl+5", "Switch to Profiles & 50/50 Bisect tab"),
            ("Ctrl+6", "Switch to Settings tab"),
            ("Ctrl+F", "Focus search box on Mods or Tray tab"),
            ("F5 / Ctrl+R", "Refresh current view (or reload logs / run doctor)"),
            ("Ctrl+Return / F9", "Launch The Sims 4 via Steam"),
            ("F1 / Ctrl+?", "Open Keyboard Shortcuts & Accessibility Help"),
            ("Ctrl+Q", "Quit LlamaPkg"),
        ),
    ),
    (
        "Mods Tab",
        (
            ("Ctrl+O", "Add Mod archive (.zip, .package, .ts4script)"),
            ("Ctrl+Shift+O", "Add Mod from an unpacked folder"),
            ("Ctrl+I", "Search & Install remote mod (CurseForge / URL)"),
            ("Ctrl+U", "Check for remote mod updates"),
            ("Ctrl+D", "Import watched browser downloads"),
            ("Ctrl+Shift+A", "Adopt existing unmanaged mods in Mods/"),
            ("Ctrl+M", "Auto-match adopted mods to CurseForge"),
            ("Ctrl+L", "Open Mods/ folder in file manager"),
            ("Ctrl+Shift+T", "Open Recoverable Trash & Undo Delete"),
            ("P", "Open Quick Preview Lightbox (outside text inputs)"),
            ("Ctrl+A / Esc", "Select all visible mods (Ctrl+A) or clear multi-selection (Esc)"),
            ("Space / Enter", "Toggle selected mod(s) or inspect card"),
            ("Ctrl+E", "Edit name, categories, dependencies, notes, or remote link"),
            ("Ctrl+Shift+I", "Inspect selected mod files, symlinks, and mesh polygons"),
            ("Delete", "Move selected mod(s) to recoverable Trash"),
            ("Ctrl+G", "Toggle between Table List view and Cover Card Grid view"),
        ),
    ),
    (
        "Tray Tab",
        (
            ("Ctrl+O", "Add Tray archive (.zip containing lots/households)"),
            ("Ctrl+Shift+O", "Add Tray item from a folder"),
            ("Ctrl+I", "Scan Tray/ folder for in-game creations"),
            ("Ctrl+L", "Open Tray/ folder in file manager"),
            ("Ctrl+Shift+T", "Open Recoverable Trash & Undo Delete"),
            ("P", "Open Quick Preview Lightbox (outside text inputs)"),
            ("Ctrl+Shift+I", "Inspect selected Tray item files and metadata"),
            ("Delete", "Move selected Tray item to recoverable Trash"),
            ("Ctrl+G", "Toggle between Table List view and Cover Card Grid view"),
        ),
    ),
    (
        "Doctor, Logs, Profiles & Safety",
        (
            ("Ctrl+Shift+D", "Run Doctor health check (on Doctor tab) / Find Duplicates"),
            ("Ctrl+Shift+P", "Open Patch Day Safe Mode (disable script mods + dependents)"),
            ("Ctrl+Shift+B", "Open Saves Backup & Rollback manager"),
            ("Ctrl+S", "Save Settings (Settings tab) or Save Current Profile (Profiles tab)"),
        ),
    ),
    (
        "Quick Preview Lightbox & Dialogs",
        (
            ("Left / Right / Up / Down", "Cycle previous or next item in Quick Preview"),
            ("Space", "Toggle selected mod enabled/disabled in Quick Preview"),
            ("I", "Open full File & Metadata Inspector from Quick Preview"),
            ("D / Delete", "Move previewed item to recoverable Trash"),
            ("P / Esc", "Close Quick Preview Lightbox or active dialog"),
            ("Tab / Shift+Tab", "Move keyboard focus forward or backward through controls"),
        ),
    ),
)

# Categorized TUI shortcuts shown when pressing `?` or `F1` in `llamapkg tui`.
TUI_SHORTCUT_SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Global Navigation",
        (
            ("1 - 8", "Jump directly to tab 1 (Mods) through 8 (Trash)"),
            ("h / l or Left / Right", "Switch to previous or next tab (Vim hjkl navigation)"),
            ("Tab / Shift+Tab", "Cycle to next or previous tab"),
            ("j / k or Down / Up", "Move selection down or up in the active list"),
            ("Home / End", "Jump to first or last item in the active list"),
            ("PageUp / PageDown", "Scroll up or down by one page"),
            ("G", "Launch The Sims 4 via Steam (with saved pack flags & cache clear)"),
            ("O / T", "Open Mods/ or Tray/ folder in the default file manager"),
            ("? / F1", "Toggle this Keyboard Shortcuts & Accessibility Help overlay"),
            ("Ctrl+L / Esc", "Clear active search/category filter (like Vim <C-l> / :noh) or close overlay"),
            ("q", "Quit LlamaPkg TUI"),
        ),
    ),
    (
        "Tab 1: Mods",
        (
            ("Space / Enter", "Toggle selected mod(s) enabled / disabled (cascades dependents)"),
            ("m / *", "Mark/unmark mod (m) or mark/clear all visible mods (*) for batch actions"),
            ("v", "Inspect selected mod files, symlinks, dependencies, and mesh polys"),
            ("e / c", "Edit mod details (e); edit categories on selected or marked batch (c)"),
            ("p / B / d", "Save marked to profile (p); CC Bundler / merge marked pure CC (B); Trash (d)"),
            ("f / / / Ctrl+L", "Cycle category filter (f), search (/), or clear filter (Ctrl+L / Esc)"),
            ("A / a / S", "Add archive/folder (A), adopt unmanaged mods (a), or search/install remote (S)"),
            ("M / u / U / i", "Match CurseForge (M), view updates & changelogs (u), apply updates (U), import downloads (i)"),
            ("E / D", "Enable all (E) or Disable all (D) mods in the current category filter"),
            ("d / o / x", "Move mod to Trash (d), open source URL (o), or clear game cache (x)"),
        ),
    ),
    (
        "Tab 2: Tray",
        (
            ("Enter / v / c / e", "Tray: Inspect (v), inspect used CC (c), export Tray+CC ZIP (e)"),
            ("a / s / / / Ctrl+L", "Add Tray archive/folder (a), scan Tray/ (s), search (/), or clear filter (Ctrl+L/Esc)"),
            ("d / T", "Move Tray item to Trash (d) or open Tray/ folder (T)"),
        ),
    ),
    (
        "Tabs 3 - 5: Doctor, Conflicts & Logs",
        (
            ("r / F", "Doctor tab: Re-run Doctor (r) or auto-fix cache, Resource.cfg & empty dirs (F)"),
            ("d / p / b / c", "Doctor: Duplicates (d), Poly (p), Broken CC (b), CAS Mesh & Packs (c)"),
            ("a / b / P / r", "Conflicts tab: Make Mod A win (a), Mod B win (b), Priority rules (P), rescan (r)"),
            ("n / p / f / r / C", "Logs tab: Next/Prev log (n/p), open file (f), refresh (r), clear logs & cache (C)"),
        ),
    ),
    (
        "Tabs 6 - 8: Profiles, Settings & Trash",
        (
            ("Enter / s / v / d", "Profiles: Switch (Enter), save current (s), save vanilla (v), delete (d)"),
            ("P / S / X", "Profiles: Pack Disabler (P), Saves Backup (S), Patch Day Safe Mode (X)"),
            ("E / L / B / g / b / R", "Profiles: Export/Restore lockfile (E/L), 50/50 Bisect (B/g/b/R)"),
            ("Enter / D / t / w", "Settings: Edit/cycle setting (Enter), auto-detect (D), test API (t), probe URL (w)"),
            ("Enter / R / d / E", "Trash: Restore item (Enter/R), delete permanently (d), empty Trash (E)"),
        ),
    ),
)

_MNEMONIC_SINGLE_AMP_RE = re.compile(r"(?<!&)&(?!&)")


def strip_mnemonic(text: str) -> str:
    """Remove Qt/GTK mnemonic ampersands/underscores for clean screen-reader speech."""
    cleaned = _MNEMONIC_SINGLE_AMP_RE.sub("", text)
    return cleaned.replace("&&", "&").strip()


def format_tooltip(description: str, shortcut: str | None = None) -> str:
    """Format a descriptive tooltip with an optional keyboard shortcut suffix."""
    desc = description.strip()
    if not shortcut:
        return desc
    sc = shortcut.strip()
    if not sc or f"({sc})" in desc:
        return desc
    return f"{desc} ({sc})"


def qt_shortcut_to_aria(shortcut: str) -> str:
    """Convert a Qt shortcut string (e.g. 'Ctrl+Shift+P') into ARIA keyshortcuts syntax."""
    return (
        shortcut.replace("Ctrl", "Control")
        .replace("Return", "Enter")
        .replace("Esc", "Escape")
        .strip()
    )


def set_qt_a11y(
    widget: Any,
    *,
    name: str | None = None,
    description: str | None = None,
    tooltip: str | None = None,
    shortcut: str | None = None,
    buddy_label: Any | None = None,
) -> None:
    """Apply accessible name, description, tooltip, and optional label buddy on a Qt6 widget."""
    if name is not None:
        clean_name = strip_mnemonic(name)
        if clean_name:
            widget.setAccessibleName(clean_name)
    elif hasattr(widget, "text"):
        try:
            raw = str(widget.text() or "").strip()
            if raw and not widget.accessibleName():
                widget.setAccessibleName(strip_mnemonic(raw))
        except Exception:
            pass

    final_desc = description
    if final_desc is None and tooltip is not None:
        final_desc = tooltip
    if final_desc:
        widget.setAccessibleDescription(format_tooltip(final_desc, shortcut))

    final_tip = tooltip if tooltip is not None else description
    if final_tip:
        widget.setToolTip(format_tooltip(final_tip, shortcut))

    if buddy_label is not None and hasattr(buddy_label, "setBuddy"):
        try:
            buddy_label.setBuddy(widget)
        except Exception:
            pass


def set_gtk_a11y(
    widget: Any,
    gtk: Any,
    *,
    label: str | None = None,
    description: str | None = None,
    tooltip: str | None = None,
    shortcut: str | None = None,
    labelled_by: Any | None = None,
    described_by: Any | None = None,
) -> None:
    """Apply AT-SPI2 / Orca accessible properties, relations, and tooltip on a GTK4 widget."""
    final_tip = tooltip if tooltip is not None else description
    if final_tip and hasattr(widget, "set_tooltip_text"):
        try:
            widget.set_tooltip_text(format_tooltip(final_tip, shortcut))
        except Exception:
            pass

    props: list[Any] = []
    vals: list[Any] = []
    if label:
        props.append(gtk.AccessibleProperty.LABEL)
        vals.append(strip_mnemonic(label))
    final_desc = description if description is not None else tooltip
    if final_desc:
        props.append(gtk.AccessibleProperty.DESCRIPTION)
        vals.append(format_tooltip(final_desc, shortcut))
    if shortcut and hasattr(gtk.AccessibleProperty, "KEY_SHORTCUTS"):
        props.append(gtk.AccessibleProperty.KEY_SHORTCUTS)
        vals.append(qt_shortcut_to_aria(shortcut))

    if props and hasattr(widget, "update_property"):
        try:
            widget.update_property(props, vals)
        except Exception:
            pass

    if labelled_by is not None and hasattr(widget, "update_relation"):
        try:
            if hasattr(gtk, "AccessibleList"):
                alist = gtk.AccessibleList.new_from_list([labelled_by])
                widget.update_relation([gtk.AccessibleRelation.LABELLED_BY], [alist])
        except Exception:
            pass

    if described_by is not None and hasattr(widget, "update_relation"):
        try:
            if hasattr(gtk, "AccessibleList"):
                dlist = gtk.AccessibleList.new_from_list([described_by])
                widget.update_relation([gtk.AccessibleRelation.DESCRIBED_BY], [dlist])
        except Exception:
            pass


def announce_gtk(widget: Any, gtk: Any, message: str, *, urgent: bool = False) -> None:
    """Politely (or assertively) announce a status change to GTK 4.14+ screen readers."""
    if not message or widget is None or not hasattr(widget, "announce"):
        return
    try:
        prio_enum = getattr(gtk, "AccessibleAnnouncementPriority", None)
        if prio_enum is None:
            return
        prio = prio_enum.ASSERTIVE if urgent else prio_enum.POLITE
        widget.announce(message, prio)
    except Exception:
        pass
