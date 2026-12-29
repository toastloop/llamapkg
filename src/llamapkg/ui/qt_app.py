# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Native Qt6 GUI frontend (`PyQt6` with `PySide6` fallback) styled with LlamaPkg's unified theme."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import sys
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
from llamapkg.ui.a11y import GUI_SHORTCUT_SECTIONS, set_qt_a11y, strip_mnemonic
from llamapkg.ui.controller import LlamaPkgController, format_size_bytes
from llamapkg.ui.icons import make_qt_icon
from llamapkg.ui.theme import (
    PALETTE,
    build_qt_stylesheet,
    category_colors,
    get_palette,
    resolve_theme_mode,
)

try:
    from PyQt6 import QtCore, QtGui, QtWidgets  # type: ignore[import-not-found]

    QT_BINDING = "PyQt6"
    Signal = QtCore.pyqtSignal
except ImportError:
    from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore[import-not-found]

    QT_BINDING = "PySide6"
    Signal = QtCore.Signal


class _NoFocusDelegate(QtWidgets.QStyledItemDelegate):
    """Strip cell focus-rect offset so selecting rows never shifts text."""

    def paint(self, painter: Any, option: Any, index: Any) -> None:
        opt = QtWidgets.QStyleOptionViewItem(option)
        opt.state &= ~QtWidgets.QStyle.StateFlag.State_HasFocus
        super().paint(painter, opt, index)


class _WorkerThread(QtCore.QThread):
    """Background worker to keep network update checks and DBPF scans responsive."""

    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.finished_ok.emit(self._fn())
        except Exception as exc:
            self.failed.emit(str(exc))


def _apply_theme_palette(app: Any, theme: str = "dark") -> str:
    """Apply Fusion style + QPalette matching the resolved LlamaPkg theme."""
    resolved = resolve_theme_mode(theme)
    p = get_palette(resolved)
    fusion = QtWidgets.QStyleFactory.create("Fusion")
    if fusion is not None:
        app.setStyle(fusion)

    pal = QtGui.QPalette()
    pal.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(p["bg_window"]))
    pal.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(p["text_primary"]))
    pal.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor(p["bg_surface"]))
    pal.setColor(QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor(p["bg_surface_alt"]))
    pal.setColor(QtGui.QPalette.ColorRole.ToolTipBase, QtGui.QColor(p["bg_header"]))
    pal.setColor(QtGui.QPalette.ColorRole.ToolTipText, QtGui.QColor(p["text_primary"]))
    pal.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(p["text_primary"]))
    pal.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor(p["bg_input"]))
    pal.setColor(QtGui.QPalette.ColorRole.ButtonText, QtGui.QColor(p["text_primary"]))
    pal.setColor(QtGui.QPalette.ColorRole.Highlight, QtGui.QColor(p["emerald_hover"]))
    pal.setColor(QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor("#FFFFFF"))
    pal.setColor(QtGui.QPalette.ColorRole.PlaceholderText, QtGui.QColor(p["text_muted"]))
    app.setPalette(pal)
    return resolved


def _apply_dark_palette(app: Any) -> None:
    """Apply dark Moodlet Studio QPalette (backwards-compatible helper)."""
    _apply_theme_palette(app, "dark")


def _make_btn(
    label: str,
    icon_name: str,
    *,
    variant: str | None = None,
    description: str | None = None,
    tooltip: str | None = None,
    shortcut: str | None = None,
    accessible_name: str | None = None,
) -> QtWidgets.QPushButton:
    btn = QtWidgets.QPushButton(label)
    btn.setIcon(make_qt_icon(icon_name, QtGui))
    btn.setIconSize(QtCore.QSize(16, 16))
    if variant:
        btn.setProperty("variant", variant)
    clean_name = accessible_name or strip_mnemonic(label) or icon_name.replace("_", " ").title()
    desc = description or tooltip or clean_name
    set_qt_a11y(
        btn,
        name=clean_name,
        description=desc,
        tooltip=tooltip or desc,
        shortcut=shortcut,
    )
    return btn


def _make_plain_btn(
    label: str,
    *,
    description: str,
    tooltip: str | None = None,
    shortcut: str | None = None,
    accessible_name: str | None = None,
) -> QtWidgets.QPushButton:
    btn = QtWidgets.QPushButton(label)
    set_qt_a11y(
        btn,
        name=accessible_name or strip_mnemonic(label),
        description=description,
        tooltip=tooltip or description,
        shortcut=shortcut,
    )
    return btn


def _make_menu_btn(
    label: str,
    icon_name: str,
    parent: QtWidgets.QWidget,
    *,
    variant: str | None = None,
    description: str | None = None,
    accessible_name: str | None = None,
) -> tuple[QtWidgets.QPushButton, QtWidgets.QMenu]:
    btn = _make_btn(
        label,
        icon_name,
        variant=variant,
        description=description,
        accessible_name=accessible_name,
    )
    btn.setProperty("hasMenu", True)
    menu = QtWidgets.QMenu(parent)
    menu.setToolTipsVisible(True)
    btn.setMenu(menu)
    return btn, menu


def _add_menu_action(
    menu: QtWidgets.QMenu,
    label: str,
    icon_name: str,
    slot: Callable[[], Any],
    *,
    tooltip: str | None = None,
    shortcut: str | None = None,
) -> QtGui.QAction:
    act = QtGui.QAction(make_qt_icon(icon_name, QtGui), label, menu)
    if tooltip:
        act.setToolTip(f"{tooltip} ({shortcut})" if shortcut else tooltip)
    elif shortcut:
        act.setToolTip(shortcut)
    act.triggered.connect(lambda _checked=False: slot())
    menu.addAction(act)
    return act


class _ModCardWidget(QtWidgets.QFrame):
    """Visual card representing a single mod in Qt6 Card Grid View."""

    clicked = Signal(str)
    clicked_with_modifiers = Signal(str, object)
    double_clicked = Signal(str)

    def __init__(
        self,
        mod: Any,
        cover_path: Path | None,
        *,
        selected: bool = False,
        compat_match: Any = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.slug = mod.slug
        self.setObjectName("ModCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(238)
        self.setMinimumWidth(220)
        cat_summary = ", ".join(mod.categories) if mod.categories else "uncategorized"
        state_word = "enabled" if mod.enabled else "disabled"
        set_qt_a11y(
            self,
            name=f"{mod.name}, {state_word}",
            description=(
                f"Mod {mod.name} ({mod.slug}), version {mod.version}, {state_word}, "
                f"categories: {cat_summary}, source: {mod.source_provider}, "
                f"{len(mod.files)} file(s). Press Space to select or Enter to toggle."
            ),
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 10)
        layout.setSpacing(6)

        # Cover banner
        cover_lbl = QtWidgets.QLabel()
        cover_lbl.setObjectName("ModCardCover")
        cover_lbl.setFixedHeight(130)
        cover_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pix_loaded = False
        if cover_path is not None and cover_path.is_file():
            pix = QtGui.QPixmap(str(cover_path))
            if not pix.isNull():
                scaled = pix.scaled(
                    240,
                    128,
                    QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation,
                )
                cover_lbl.setPixmap(scaled)
                pix_loaded = True
        if not pix_loaded:
            cover_lbl.setPixmap(make_qt_icon("mods", QtGui).pixmap(48, 48))
        layout.addWidget(cover_lbl)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(10, 0, 10, 0)
        body.setSpacing(3)

        name_lbl = QtWidgets.QLabel(mod.name)
        name_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
        name_lbl.setWordWrap(False)
        body.addWidget(name_lbl)

        sub_lbl = QtWidgets.QLabel(f"{mod.slug} · {mod.version}")
        sub_lbl.setObjectName("BannerSubtitle")
        body.addWidget(sub_lbl)

        cat_txt = ", ".join(mod.categories) if mod.categories else "uncategorized"
        fg_hex, _ = category_colors(mod.categories[0] if mod.categories else None)
        cat_lbl = QtWidgets.QLabel(cat_txt)
        cat_lbl.setStyleSheet(f"color: {fg_hex}; font-size: 11px; font-weight: 600;")
        body.addWidget(cat_lbl)

        meta_row = QtWidgets.QHBoxLayout()
        state_lbl = QtWidgets.QLabel("● ON" if mod.enabled else "○ OFF")
        state_lbl.setStyleSheet(
            f"color: {PALETTE['emerald_light'] if mod.enabled else PALETTE['text_muted']}; font-weight: 700; font-size: 11px;"
        )
        meta_row.addWidget(state_lbl)
        if compat_match is not None and compat_match.status != "unknown":
            c_colors = {
                "broken": (PALETTE["coral"], PALETTE["coral_tint"]),
                "needs_update": (PALETTE["amber_light"], PALETTE["amber_tint"]),
                "updated": (PALETTE["sky"], PALETTE["sky_tint"]),
                "compatible": (PALETTE["emerald_light"], PALETTE["emerald_tint"]),
            }
            fg_c, bg_c = c_colors.get(
                compat_match.status, (PALETTE["text_secondary"], PALETTE["bg_input"])
            )
            compat_pill = QtWidgets.QLabel(compat_match.badge_label)
            compat_pill.setStyleSheet(
                f"color: {fg_c}; background-color: {bg_c}; border: 1px solid {fg_c}; "
                "border-radius: 6px; padding: 1px 6px; font-size: 10px; font-weight: 700;"
            )
            tip_parts = [
                f"Patch status: {compat_match.badge_label}",
                compat_match.version_note or "",
                compat_match.notes or "",
            ]
            compat_pill.setToolTip("\n".join(p for p in tip_parts if p))
            meta_row.addWidget(compat_pill)
        meta_row.addStretch(1)
        src_lbl = QtWidgets.QLabel(f"{mod.source_provider} · {len(mod.files)}f")
        src_lbl.setStyleSheet(f"color: {PALETTE['sky']}; font-size: 11px;")
        meta_row.addWidget(src_lbl)
        body.addLayout(meta_row)

        layout.addLayout(body)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: Any) -> None:
        self.clicked.emit(self.slug)
        self.clicked_with_modifiers.emit(self.slug, event.modifiers())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:
        self.double_clicked.emit(self.slug)
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == QtCore.Qt.Key.Key_Space:
            self.clicked.emit(self.slug)
            self.clicked_with_modifiers.emit(self.slug, event.modifiers())
            return
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            self.double_clicked.emit(self.slug)
            return
        super().keyPressEvent(event)


class _TrayCardWidget(QtWidgets.QFrame):
    """Visual cover card representing a Sims 4 lot, room, or household in Qt6 Tray Grid View."""

    clicked = Signal(str)
    clicked_with_modifiers = Signal(str, object)
    double_clicked = Signal(str)

    def __init__(
        self,
        item: Any,
        cover_path: Path | None,
        *,
        selected: bool = False,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.slug = item.slug
        self.setObjectName("ModCard")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(232)
        self.setMinimumWidth(220)
        cc_note = ", includes companion CC" if item.has_companion_mods else ""
        set_qt_a11y(
            self,
            name=f"Tray item {item.name}",
            description=(
                f"Tray item {item.name} ({item.slug}), {len(item.files)} file(s), "
                f"mode: {item.deploy_mode}{cc_note}. Press Space to select or Enter to inspect."
            ),
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 10)
        layout.setSpacing(6)

        cover_lbl = QtWidgets.QLabel()
        cover_lbl.setObjectName("ModCardCover")
        cover_lbl.setFixedHeight(130)
        cover_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pix_loaded = False
        if cover_path is not None and cover_path.is_file():
            pix = QtGui.QPixmap(str(cover_path))
            if not pix.isNull():
                scaled = pix.scaled(
                    240,
                    128,
                    QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation,
                )
                cover_lbl.setPixmap(scaled)
                pix_loaded = True
        if not pix_loaded:
            cover_lbl.setPixmap(make_qt_icon("tray", QtGui).pixmap(48, 48))
        layout.addWidget(cover_lbl)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(10, 0, 10, 0)
        body.setSpacing(3)

        name_lbl = QtWidgets.QLabel(item.name)
        name_lbl.setStyleSheet("font-weight: 700; font-size: 13px;")
        body.addWidget(name_lbl)

        sub_lbl = QtWidgets.QLabel(f"{item.slug} · {len(item.files)} file(s)")
        sub_lbl.setObjectName("BannerSubtitle")
        body.addWidget(sub_lbl)

        meta_row = QtWidgets.QHBoxLayout()
        mode_lbl = QtWidgets.QLabel(item.deploy_mode)
        mode_lbl.setStyleSheet(
            f"color: {PALETTE['emerald_light'] if item.deploy_mode == 'in-game' else PALETTE['sky']}; font-weight: 700; font-size: 11px;"
        )
        meta_row.addWidget(mode_lbl)
        if item.has_companion_mods:
            cc_lbl = QtWidgets.QLabel("Companion CC")
            cc_lbl.setStyleSheet(
                f"color: {PALETTE['amber_light']}; font-weight: 700; font-size: 11px;"
            )
            meta_row.addWidget(cc_lbl)
        meta_row.addStretch(1)
        dt_txt = item.installed_at.split("T")[0] if item.installed_at else "-"
        dt_lbl = QtWidgets.QLabel(dt_txt)
        dt_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        meta_row.addWidget(dt_lbl)
        body.addLayout(meta_row)

        layout.addLayout(body)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: Any) -> None:
        self.clicked.emit(self.slug)
        self.clicked_with_modifiers.emit(self.slug, event.modifiers())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:
        self.double_clicked.emit(self.slug)
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == QtCore.Qt.Key.Key_Space:
            self.clicked.emit(self.slug)
            self.clicked_with_modifiers.emit(self.slug, event.modifiers())
            return
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            self.double_clicked.emit(self.slug)
            return
        super().keyPressEvent(event)


class BatchCategoriesDialog(QtWidgets.QDialog):
    """Modal dialog to add, replace, or remove categories across multiple selected mods."""

    def __init__(
        self,
        controller: LlamaPkgController,
        slugs: list[str],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.slugs = list(dict.fromkeys(slugs))
        self.result_batch: Any = None

        self.setWindowTitle(f"Batch Edit Categories ({len(self.slugs)} mods) — {__app_name__}")
        self.resize(520, 340)
        set_qt_a11y(
            self,
            name="Batch Edit Categories",
            description=f"Add, replace, or remove categories across {len(self.slugs)} selected mods",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            f"Applying category changes to {len(self.slugs)} selected mod(s): "
            + ", ".join(self.slugs[:6])
            + (f" (+{len(self.slugs) - 6} more)" if len(self.slugs) > 6 else "")
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        mode_row = QtWidgets.QHBoxLayout()
        mode_lbl = QtWidgets.QLabel("Action:")
        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("Add selected tags (keep existing)", "add")
        self.mode_combo.addItem("Replace all tags on selected mods", "replace")
        self.mode_combo.addItem("Remove selected tags from mods", "remove")
        set_qt_a11y(
            self.mode_combo,
            name="Batch category action mode",
            description="Choose whether to add, replace, or remove the checked categories",
            buddy_label=mode_lbl,
        )
        mode_row.addWidget(mode_lbl)
        mode_row.addWidget(self.mode_combo, 1)
        root.addLayout(mode_row)

        cat_box = QtWidgets.QGroupBox("Categories")
        cat_grid = QtWidgets.QGridLayout(cat_box)
        cat_grid.setHorizontalSpacing(12)
        cat_grid.setVerticalSpacing(6)
        self.category_checkboxes: dict[str, QtWidgets.QCheckBox] = {}
        for idx, cat_name in enumerate(controller.category_options()):
            cb = QtWidgets.QCheckBox(cat_name)
            set_qt_a11y(cb, name=f"Category {cat_name}", description=f"Include category {cat_name}")
            self.category_checkboxes[cat_name] = cb
            cat_grid.addWidget(cb, idx // 4, idx % 4)
        root.addWidget(cat_box)

        custom_row = QtWidgets.QHBoxLayout()
        custom_lbl = QtWidgets.QLabel("Custom Tags:")
        self.custom_input = QtWidgets.QLineEdit()
        self.custom_input.setPlaceholderText("Optional comma-separated tags (e.g. occult, historical)")
        set_qt_a11y(
            self.custom_input,
            name="Custom category tags",
            description="Optional comma-separated custom tags to apply alongside checked categories",
            buddy_label=custom_lbl,
        )
        custom_row.addWidget(custom_lbl)
        custom_row.addWidget(self.custom_input, 1)
        root.addLayout(custom_row)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        btn_cancel = _make_plain_btn(
            "Cancel", description="Cancel batch category update", shortcut="Esc"
        )
        btn_cancel.clicked.connect(self.reject)
        bar.addWidget(btn_cancel)

        self.btn_apply = _make_btn(
            "Apply to Selected",
            "tag",
            variant="primary",
            description="Apply the chosen category changes to all selected mods",
            shortcut="Ctrl+Return",
        )
        self.btn_apply.setShortcut(QtGui.QKeySequence("Ctrl+Return"))
        self.btn_apply.clicked.connect(self._on_apply)
        bar.addWidget(self.btn_apply)
        root.addLayout(bar)

    def _on_apply(self) -> None:
        cats = [c for c, cb in self.category_checkboxes.items() if cb.isChecked()]
        cats.extend(parse_categories(self.custom_input.text()))
        mode = str(self.mode_combo.currentData() or "add")
        try:
            self.result_batch = self.controller.batch_update_categories(
                self.slugs, parse_categories(cats), mode=mode
            )
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class BatchProfileDialog(QtWidgets.QDialog):
    """Modal dialog to save or append multiple selected mods into a named profile."""

    def __init__(
        self,
        controller: LlamaPkgController,
        slugs: list[str],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.slugs = list(dict.fromkeys(slugs))
        self.saved_profile: Any = None

        self.setWindowTitle(f"Add {len(self.slugs)} Mod(s) to Profile — {__app_name__}")
        self.resize(480, 230)
        set_qt_a11y(
            self,
            name="Add Selected Mods to Profile",
            description=f"Save or append {len(self.slugs)} selected mods to a named mod profile",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            f"Choose an existing profile or type a new name for {len(self.slugs)} selected mod(s)."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)
        self.profile_combo = QtWidgets.QComboBox()
        self.profile_combo.setEditable(True)
        for prof in controller.list_profiles():
            self.profile_combo.addItem(prof.name)
        if self.profile_combo.lineEdit() is not None:
            self.profile_combo.lineEdit().setPlaceholderText(
                "Pick existing or type a new profile name (e.g. realism, cas-haul)"
            )
        set_qt_a11y(
            self.profile_combo,
            name="Target profile name",
            description="Select an existing profile or enter a new profile name",
        )
        form.addRow("Profile Name:", self.profile_combo)

        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("Add selected mods into profile (merge)", "add")
        self.mode_combo.addItem("Create / replace profile with ONLY selected mods", "replace")
        set_qt_a11y(
            self.mode_combo,
            name="Profile update mode",
            description="Merge selected mods into an existing profile or replace its mod list",
        )
        form.addRow("Mode:", self.mode_combo)
        root.addLayout(form)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        btn_cancel = _make_plain_btn(
            "Cancel", description="Cancel adding selected mods to a profile", shortcut="Esc"
        )
        btn_cancel.clicked.connect(self.reject)
        bar.addWidget(btn_cancel)

        self.btn_save = _make_btn(
            "Save to Profile",
            "save",
            variant="primary",
            description="Save the selected mods to the chosen profile",
            shortcut="Ctrl+Return",
        )
        self.btn_save.setShortcut(QtGui.QKeySequence("Ctrl+Return"))
        self.btn_save.clicked.connect(self._on_save)
        bar.addWidget(self.btn_save)
        root.addLayout(bar)

    def _on_save(self) -> None:
        name = self.profile_combo.currentText().strip()
        mode = str(self.mode_combo.currentData() or "add")
        try:
            self.saved_profile = self.controller.batch_save_to_profile(
                self.slugs, name, mode=mode
            )
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class ProfilePresetDialog(QtWidgets.QDialog):
    """Modal dialog to create a mod profile or edit its Save-Linked Launch Preset."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        edit_profile: ProfileSpec | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.edit_profile = edit_profile
        self.saved_profile: ProfileSpec | None = None
        is_edit = edit_profile is not None

        title = (
            f"Edit Launch Preset — {edit_profile.name}"
            if edit_profile is not None
            else f"Save Mod Profile & Launch Preset — {__app_name__}"
        )
        self.setWindowTitle(title)
        self.resize(540, 390)
        set_qt_a11y(
            self,
            name="Save or Edit Profile Launch Preset",
            description="Configure a profile name, linked Sims 4 save slot, pack disabler preset, and launch options",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro_text = (
            "Tie a Sims 4 Save slot, Pack Disabler override, and launch options to this profile so "
            "one click switches mods, applies -disablepacks, clears stale cache, and launches the game."
            if is_edit
            else "Save your currently enabled mods as a reusable profile, optionally linked to a specific "
            "Sims 4 Save slot and Pack Disabler preset."
        )
        intro = QtWidgets.QLabel(intro_text)
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setPlaceholderText("Profile name (e.g. legacy, medieval, build-mode)")
        if edit_profile is not None:
            self.name_edit.setText(edit_profile.name)
            self.name_edit.setReadOnly(True)
        set_qt_a11y(
            self.name_edit,
            name="Profile name",
            description="Name of the mod profile",
        )
        form.addRow("Profile Name:", self.name_edit)

        self.desc_edit = QtWidgets.QLineEdit()
        self.desc_edit.setPlaceholderText("Optional short description")
        if edit_profile is not None and edit_profile.description:
            self.desc_edit.setText(edit_profile.description)
        set_qt_a11y(
            self.desc_edit,
            name="Profile description",
            description="Optional short description for this profile",
        )
        form.addRow("Description:", self.desc_edit)

        self.save_slot_combo = QtWidgets.QComboBox()
        self.save_slot_combo.addItem("(None — not linked to a save slot)", "")
        discovered_slots = controller.list_save_slots()
        seen_slots: set[str] = set()
        for slot in discovered_slots:
            size_txt = format_size_bytes(slot.size_bytes)
            date_txt = slot.modified_at[:10]
            self.save_slot_combo.addItem(f"{slot.filename}  ({size_txt}, {date_txt})", slot.filename)
            seen_slots.add(slot.filename)
        if (
            edit_profile is not None
            and edit_profile.linked_save_slot
            and edit_profile.linked_save_slot not in seen_slots
        ):
            self.save_slot_combo.addItem(
                f"{edit_profile.linked_save_slot}  (not currently in saves/)",
                edit_profile.linked_save_slot,
            )
        if edit_profile is not None and edit_profile.linked_save_slot:
            idx = self.save_slot_combo.findData(edit_profile.linked_save_slot)
            if idx >= 0:
                self.save_slot_combo.setCurrentIndex(idx)
        set_qt_a11y(
            self.save_slot_combo,
            name="Linked Sims 4 save slot",
            description="Optional Sims 4 save file associated with this mod profile",
        )
        form.addRow("Linked Save Slot:", self.save_slot_combo)

        self.save_label_edit = QtWidgets.QLineEdit()
        self.save_label_edit.setPlaceholderText("Optional save label (e.g. Legacy Save, Medieval World)")
        if edit_profile is not None and edit_profile.linked_save_label:
            self.save_label_edit.setText(edit_profile.linked_save_label)
        set_qt_a11y(
            self.save_label_edit,
            name="Linked save label",
            description="Optional friendly display name for the linked save slot",
        )
        form.addRow("Save Label:", self.save_label_edit)

        current_disabled = controller.get_disabled_packs()
        cur_summary = (
            f" ({len(current_disabled)} disabled: {', '.join(current_disabled[:3])}"
            f"{'…' if len(current_disabled) > 3 else ''})"
            if current_disabled
            else " (currently 0 disabled)"
        )
        self.packs_mode_combo = QtWidgets.QComboBox()
        self.packs_mode_combo.addItem("Inherit Global Pack Disabler", "inherit")
        self.packs_mode_combo.addItem("All Packs Enabled (ignore global)", "all")
        self.packs_mode_combo.addItem(f"Use Current Disabled Packs{cur_summary}", "current")
        self.packs_mode_combo.addItem("Custom Pack Codes...", "custom")
        set_qt_a11y(
            self.packs_mode_combo,
            name="Pack Disabler preset mode",
            description="Choose whether this profile inherits global disabled packs or overrides -disablepacks on launch",
        )
        form.addRow("Pack Disabler Preset:", self.packs_mode_combo)

        self.packs_custom_edit = QtWidgets.QLineEdit()
        self.packs_custom_edit.setPlaceholderText("Comma-separated pack codes (e.g. EP09, GP09, SP18)")
        set_qt_a11y(
            self.packs_custom_edit,
            name="Custom disabled pack codes",
            description="Comma-separated Sims 4 pack codes to disable when launching this profile",
        )
        form.addRow("Custom Pack Codes:", self.packs_custom_edit)

        if edit_profile is not None:
            if edit_profile.disabled_packs is None:
                self.packs_mode_combo.setCurrentIndex(0)
            elif not edit_profile.disabled_packs:
                self.packs_mode_combo.setCurrentIndex(1)
            else:
                self.packs_mode_combo.setCurrentIndex(3)
                self.packs_custom_edit.setText(", ".join(edit_profile.disabled_packs))

        self.packs_mode_combo.currentIndexChanged.connect(self._sync_pack_inputs)
        self._sync_pack_inputs()

        self.chk_clear_cache = QtWidgets.QCheckBox("Clear stale localthumbcache.package on launch")
        self.chk_clear_cache.setChecked(
            edit_profile.clear_cache_on_launch if edit_profile is not None else True
        )
        set_qt_a11y(
            self.chk_clear_cache,
            name="Clear stale cache on launch",
            description="Delete stale localthumbcache.package when launching this profile",
        )
        form.addRow("", self.chk_clear_cache)

        self.chk_backup_save = QtWidgets.QCheckBox("Automatically back up The Sims 4/saves/ before launch")
        self.chk_backup_save.setChecked(
            edit_profile.backup_save_on_launch if edit_profile is not None else False
        )
        set_qt_a11y(
            self.chk_backup_save,
            name="Auto-backup saves before launch",
            description="Create a compressed saves backup snapshot before launching The Sims 4 with this profile",
        )
        form.addRow("", self.chk_backup_save)

        root.addLayout(form)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        btn_cancel = _make_plain_btn(
            "Cancel", description="Cancel and close the profile dialog", shortcut="Esc"
        )
        btn_cancel.clicked.connect(self.reject)
        bar.addWidget(btn_cancel)

        self.btn_save = _make_btn(
            "Save Preset" if is_edit else "Save Profile",
            "save",
            variant="primary",
            description="Save the profile and its Save & Pack launch preset settings",
        )
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_save)
        bar.addWidget(self.btn_save)
        root.addLayout(bar)

    def _sync_pack_inputs(self) -> None:
        mode = str(self.packs_mode_combo.currentData() or "inherit")
        self.packs_custom_edit.setEnabled(mode == "custom")

    def _resolve_disabled_packs(self) -> list[str] | None:
        mode = str(self.packs_mode_combo.currentData() or "inherit")
        if mode == "inherit":
            return None
        if mode == "all":
            return []
        if mode == "current":
            return self.controller.get_disabled_packs()
        raw = self.packs_custom_edit.text().strip()
        if not raw:
            return []
        return parse_pack_codes(raw)

    def _on_save(self) -> None:
        raw_name = self.name_edit.text().strip()
        if not raw_name:
            QtWidgets.QMessageBox.warning(self, __app_name__, "Enter a profile name.")
            return
        try:
            packs = self._resolve_disabled_packs()
            desc = self.desc_edit.text().strip() or None
            save_slot = str(self.save_slot_combo.currentData() or "").strip() or None
            save_label = self.save_label_edit.text().strip() or None
            clear_cache = self.chk_clear_cache.isChecked()
            backup_save = self.chk_backup_save.isChecked()

            if self.edit_profile is not None:
                self.saved_profile = self.controller.update_profile_preset(
                    self.edit_profile.name,
                    description=desc,
                    linked_save_slot=save_slot,
                    linked_save_label=save_label,
                    disabled_packs=packs,
                    clear_cache_on_launch=clear_cache,
                    backup_save_on_launch=backup_save,
                )
            else:
                self.saved_profile = self.controller.save_profile(
                    raw_name,
                    description=desc,
                    linked_save_slot=save_slot,
                    linked_save_label=save_label,
                    disabled_packs=packs,
                    clear_cache_on_launch=clear_cache,
                    backup_save_on_launch=backup_save,
                )
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class ShortcutsHelpDialog(QtWidgets.QDialog):
    """Accessible Keyboard Shortcuts & Accessibility Reference dialog (F1 / Ctrl+?)."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Keyboard Shortcuts & Accessibility — {__app_name__}")
        self.resize(940, 580)
        set_qt_a11y(
            self,
            name="Keyboard Shortcuts and Accessibility Help",
            description="Reference list of keyboard shortcuts and navigation keys for LlamaPkg.",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Use Tab and Shift+Tab to move focus between controls, Space or Enter to activate "
            "buttons and checkboxes, and Esc to close dialogs. All interactive controls expose "
            "screen-reader names and descriptions via AT-SPI2."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setHorizontalHeaderLabels(["Section", "Shortcut", "Action"])
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        set_qt_a11y(
            self.table,
            name="Keyboard shortcuts reference table",
            description="List of all LlamaPkg keyboard shortcuts grouped by section.",
        )

        rows: list[tuple[str, str, str]] = []
        for sec_name, pairs in GUI_SHORTCUT_SECTIONS:
            for sc, desc in pairs:
                rows.append((sec_name, sc, desc))
        self.table.setRowCount(len(rows))
        for r, (sec_name, sc, desc) in enumerate(rows):
            sec_item = QtWidgets.QTableWidgetItem(sec_name)
            sec_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            sc_item = QtWidgets.QTableWidgetItem(sc)
            sc_item.setForeground(QtGui.QColor(PALETTE["emerald_light"]))
            desc_item = QtWidgets.QTableWidgetItem(desc)
            for c, cell in enumerate((sec_item, sc_item, desc_item)):
                self.table.setItem(r, c, cell)

        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the keyboard shortcuts reference dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)


class EditModDialog(QtWidgets.QDialog):
    """Modal dialog for editing a mod's name/slug/category/version and remote source link."""

    def __init__(
        self,
        controller: LlamaPkgController,
        slug: str,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        mod = controller.db.get_mod(slug)
        if mod is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        self.mod = mod
        self.saved_mod: Any = None

        self.setWindowTitle(f"Edit & Link — {mod.name}")
        self.setMinimumWidth(640)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(12)

        # Section 1: Mod Details
        details_box = QtWidgets.QGroupBox("Mod Details")
        details_form = QtWidgets.QFormLayout(details_box)
        details_form.setSpacing(8)

        self.name_input = QtWidgets.QLineEdit(mod.name)
        self.name_input.setPlaceholderText("Friendly display name (e.g. MC Command Center)")
        details_form.addRow("Display Name:", self.name_input)

        self.slug_input = QtWidgets.QLineEdit(mod.slug)
        self.slug_input.setPlaceholderText("Folder / package slug (lowercase)")
        details_form.addRow("Package Slug:", self.slug_input)

        self.version_input = QtWidgets.QLineEdit(mod.version)
        details_form.addRow("Version:", self.version_input)

        cat_container = QtWidgets.QWidget()
        cat_grid = QtWidgets.QGridLayout(cat_container)
        cat_grid.setContentsMargins(0, 2, 0, 2)
        cat_grid.setHorizontalSpacing(12)
        cat_grid.setVerticalSpacing(6)
        self.category_checkboxes: dict[str, QtWidgets.QCheckBox] = {}
        existing_cats = set(mod.categories)
        for idx, cat_name in enumerate(controller.category_options()):
            cb = QtWidgets.QCheckBox(cat_name)
            cb.setChecked(cat_name in existing_cats)
            self.category_checkboxes[cat_name] = cb
            cat_grid.addWidget(cb, idx // 4, idx % 4)
        details_form.addRow("Categories:", cat_container)

        self.custom_categories_input = QtWidgets.QLineEdit()
        self.custom_categories_input.setPlaceholderText(
            "Add custom tags (comma-separated, e.g. occult, historical)"
        )
        details_form.addRow("Custom Tags:", self.custom_categories_input)

        self.requires_input = QtWidgets.QLineEdit(", ".join(mod.requires))
        self.requires_input.setPlaceholderText(
            "Required library slugs (comma-separated, e.g. xml-injector, lot51-core-library)"
        )
        details_form.addRow("Requires (Libs):", self.requires_input)

        self.notes_input = QtWidgets.QLineEdit(mod.notes or "")
        self.notes_input.setPlaceholderText(
            "Optional personal notes, load-order reminders, or patch notes"
        )
        details_form.addRow("Notes:", self.notes_input)

        # Cover photo picker
        cover_row = QtWidgets.QHBoxLayout()
        cover_row.setSpacing(6)
        self._pending_cover_path: Path | None = None
        self._clear_cover_requested = False
        self.cover_status_label = QtWidgets.QLabel(self._describe_cover())
        self.cover_status_label.setObjectName("BannerSubtitle")
        self.cover_status_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        cover_row.addWidget(self.cover_status_label, 1)
        btn_pick_cover = _make_btn(
            "Choose Image...",
            "image",
            description="Select a custom PNG, JPEG, or WebP cover image for this mod",
        )
        btn_pick_cover.setAutoDefault(False)
        btn_pick_cover.clicked.connect(self._on_pick_cover)
        cover_row.addWidget(btn_pick_cover)
        self.btn_clear_cover = _make_plain_btn(
            "Clear",
            accessible_name="Clear Custom Cover Photo",
            description="Remove custom cover image and revert to automatic .package thumbnail",
        )
        self.btn_clear_cover.setAutoDefault(False)
        self.btn_clear_cover.setEnabled(self.controller.has_custom_cover(self.mod.slug))
        self.btn_clear_cover.clicked.connect(self._on_clear_cover)
        cover_row.addWidget(self.btn_clear_cover)
        details_form.addRow("Cover Photo:", cover_row)
        root.addWidget(details_box)

        # Section 2: Remote Source Link
        link_box = QtWidgets.QGroupBox("Remote Source && Update Tracking")
        link_form = QtWidgets.QFormLayout(link_box)
        link_form.setSpacing(8)

        self.provider_combo = QtWidgets.QComboBox()
        self.provider_combo.addItems(["local", "curseforge", "patreon", "itch", "web"])
        cur_prov = (
            mod.source_provider
            if mod.source_provider in {"local", "curseforge", "patreon", "itch", "web"}
            else "local"
        )
        self.provider_combo.setCurrentText(cur_prov)
        self.provider_combo.currentTextChanged.connect(self._update_provider_fields)
        link_form.addRow("Provider:", self.provider_combo)

        meta = mod.source_meta or {}

        self.cf_id_input = QtWidgets.QLineEdit(
            mod.source_id if mod.source_provider == "curseforge" and mod.source_id else ""
        )
        self.cf_id_input.setPlaceholderText("Numeric CurseForge Mod ID (e.g. 123456)")

        self.file_id_input = QtWidgets.QLineEdit(mod.source_file_id or "")
        self.file_id_input.setPlaceholderText("Optional file ID or post ID")

        self.url_input = QtWidgets.QLineEdit(mod.source_url or "")
        self.url_input.setPlaceholderText("https://www.patreon.com/... or https://creator-site.com/...")

        self.download_url_input = QtWidgets.QLineEdit(str(meta.get("download_url") or ""))
        self.download_url_input.setPlaceholderText("Optional direct archive URL (.zip/.7z)")

        self.manifest_url_input = QtWidgets.QLineEdit(str(meta.get("manifest_url") or ""))
        self.manifest_url_input.setPlaceholderText("Optional JSON or GitHub Releases API URL")

        self.feed_url_input = QtWidgets.QLineEdit(str(meta.get("feed_url") or ""))
        self.feed_url_input.setPlaceholderText("Optional RSS/Atom feed URL")

        self.pattern_input = QtWidgets.QLineEdit(str(meta.get("file_pattern") or ""))
        self.pattern_input.setPlaceholderText("Downloads filename glob (e.g. *McCmdCenter*)")

        self.post_filter_input = QtWidgets.QLineEdit(str(meta.get("post_filter") or ""))
        self.post_filter_input.setPlaceholderText("Optional keywords to match feed posts")

        self._provider_rows: dict[str, tuple[QtWidgets.QLabel, QtWidgets.QWidget]] = {}
        for key, label_text, widget in (
            ("cf_id", "CurseForge Mod ID:", self.cf_id_input),
            ("file_id", "File / Post ID:", self.file_id_input),
            ("url", "Source URL:", self.url_input),
            ("download_url", "Direct Download URL:", self.download_url_input),
            ("manifest_url", "Manifest / GitHub URL:", self.manifest_url_input),
            ("feed_url", "RSS / Atom Feed URL:", self.feed_url_input),
            ("pattern", "Downloads Pattern:", self.pattern_input),
            ("post_filter", "Post Filter:", self.post_filter_input),
        ):
            lbl = QtWidgets.QLabel(label_text)
            link_form.addRow(lbl, widget)
            self._provider_rows[key] = (lbl, widget)

        from llamapkg.alt_links import format_alt_links_text

        self.alt_links_input = QtWidgets.QPlainTextEdit(format_alt_links_text(mod.alt_links))
        self.alt_links_input.setProperty("inputStyle", True)
        self.alt_links_input.setFixedHeight(68)
        self.alt_links_input.setPlaceholderText(
            "Optional secondary links (one per line): Creator Site=https://... or https://www.patreon.com/..."
        )
        set_qt_a11y(
            self.alt_links_input,
            name="Alternate Mod Links",
            description="Secondary URLs for this mod (such as a creator website or Patreon alongside CurseForge), one per line in Label=URL or URL format",
        )
        link_form.addRow("Alternate Links:", self.alt_links_input)

        root.addWidget(link_box)

        # Buttons
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = _make_plain_btn(
            "Cancel",
            description="Discard unsaved changes and close this dialog",
            shortcut="Esc",
        )
        btn_cancel.setAutoDefault(False)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        btn_save = _make_btn(
            "Save Changes",
            "save",
            variant="primary",
            description="Save mod name, slug, categories, dependencies, notes, cover photo, and source link",
            shortcut="Ctrl+Return",
        )
        btn_save.setDefault(True)
        btn_save.setAutoDefault(True)
        btn_save.setShortcut(QtGui.QKeySequence("Ctrl+Return"))
        btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

        self._update_provider_fields(cur_prov)

    def _update_provider_fields(self, provider: str) -> None:
        visible_by_provider: dict[str, set[str]] = {
            "local": set(),
            "curseforge": {"cf_id", "file_id", "url"},
            "patreon": {"url", "feed_url", "pattern", "post_filter", "file_id"},
            "itch": {"url", "feed_url", "pattern", "post_filter", "file_id"},
            "web": {"url", "download_url", "manifest_url", "feed_url", "pattern", "post_filter"},
        }
        visible = visible_by_provider.get(provider, set())
        for key, (lbl, widget) in self._provider_rows.items():
            show = key in visible
            lbl.setVisible(show)
            widget.setVisible(show)

    def _describe_cover(self) -> str:
        if self._pending_cover_path is not None:
            return f"New: {self._pending_cover_path.name}"
        if self._clear_cover_requested:
            return "Will clear custom photo (use auto-thumbnail)"
        if self.controller.has_custom_cover(self.mod.slug):
            return "Custom cover photo set"
        if self.controller.get_mod_cover_path(self.mod.slug) is not None:
            return "Auto-extracted from .package"
        return "None (default emblem)"

    def _on_pick_cover(self) -> None:
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Choose Cover Photo",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.webp);;All Files (*)",
        )
        if chosen:
            self._pending_cover_path = Path(chosen)
            self._clear_cover_requested = False
            self.btn_clear_cover.setEnabled(True)
            self.cover_status_label.setText(self._describe_cover())

    def _on_clear_cover(self) -> None:
        self._pending_cover_path = None
        self._clear_cover_requested = True
        self.btn_clear_cover.setEnabled(False)
        self.cover_status_label.setText(self._describe_cover())

    def _on_save(self) -> None:
        selected_cats = [
            cat for cat, cb in self.category_checkboxes.items() if cb.isChecked()
        ]
        selected_cats.extend(parse_categories(self.custom_categories_input.text()))
        selected_cats = parse_categories(selected_cats)
        try:
            self.saved_mod = self.controller.update_and_link_mod(
                self.mod.slug,
                name=self.name_input.text(),
                new_slug=self.slug_input.text(),
                version=self.version_input.text(),
                categories=selected_cats,
                provider=self.provider_combo.currentText(),
                curseforge_id=self.cf_id_input.text(),
                file_id=self.file_id_input.text(),
                source_url=self.url_input.text(),
                download_url=self.download_url_input.text(),
                manifest_url=self.manifest_url_input.text(),
                feed_url=self.feed_url_input.text(),
                file_pattern=self.pattern_input.text(),
                post_filter=self.post_filter_input.text(),
                notes=self.notes_input.text(),
                requires=self.requires_input.text(),
                alt_links=self.alt_links_input.toPlainText(),
            )
            if self._pending_cover_path is not None:
                self.controller.set_mod_cover(self.saved_mod.slug, self._pending_cover_path)
            elif self._clear_cover_requested:
                self.controller.clear_mod_cover(self.saved_mod.slug)
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class RemoteInstallDialog(QtWidgets.QDialog):
    """Modal dialog for searching CurseForge or installing directly by Mod ID / archive URL."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_installed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_installed = on_installed
        self._workers: list[_WorkerThread] = []
        self._results: list[Any] = []

        self.setWindowTitle(f"Search & Install Remote Mod — {__app_name__}")
        self.resize(760, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(12)

        # Section 1: CurseForge Search
        search_box = QtWidgets.QGroupBox("Search CurseForge (The Sims 4)")
        search_layout = QtWidgets.QVBoxLayout(search_box)
        search_layout.setSpacing(8)

        sbar = QtWidgets.QHBoxLayout()
        sbar.setSpacing(8)
        self.query_input = QtWidgets.QLineEdit()
        self.query_input.setPlaceholderText("Search CurseForge mods (e.g. Better BuildBuy, MCCC)...")
        self.query_input.returnPressed.connect(self._on_search)
        sbar.addWidget(self.query_input, 1)

        self.btn_search = _make_btn(
            "Search",
            "search",
            variant="primary",
            description="Search CurseForge for Sims 4 mods matching the query",
            shortcut="Return",
        )
        self.btn_search.clicked.connect(self._on_search)
        sbar.addWidget(self.btn_search)
        search_layout.addLayout(sbar)

        self.results_table = QtWidgets.QTableWidget(0, 6)
        self.results_table.setItemDelegate(_NoFocusDelegate(self.results_table))
        self.results_table.setAlternatingRowColors(True)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.verticalHeader().setDefaultSectionSize(32)
        self.results_table.setHorizontalHeaderLabels(
            ["Name", "Author", "Categories", "Downloads", "Mode", "Mod ID"]
        )
        self.results_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.results_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.results_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.results_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.itemDoubleClicked.connect(lambda _: self._on_install_selected())
        search_layout.addWidget(self.results_table, 1)

        sel_bar = QtWidgets.QHBoxLayout()
        sel_bar.addStretch(1)
        self.btn_install_selected = _make_btn(
            "Install Selected",
            "downloads",
            variant="primary",
            description="Download and install the selected CurseForge mod (or open manual download page if restricted)",
        )
        self.btn_install_selected.clicked.connect(self._on_install_selected)
        sel_bar.addWidget(self.btn_install_selected)
        search_layout.addLayout(sel_bar)
        root.addWidget(search_box, 1)

        # Section 2: Direct ID or URL Install
        direct_box = QtWidgets.QGroupBox("Direct Install by CurseForge ID or Archive URL")
        direct_form = QtWidgets.QFormLayout(direct_box)
        direct_form.setSpacing(8)

        self.direct_target_input = QtWidgets.QLineEdit()
        self.direct_target_input.setPlaceholderText(
            "Numeric CurseForge Mod ID (e.g. 8080) or https://creator.example/MyMod_v1.zip"
        )
        set_qt_a11y(
            self.direct_target_input,
            name="Direct Mod ID or Archive URL",
            description="Enter a numeric CurseForge Mod ID or a direct https archive URL to install.",
        )
        direct_form.addRow("Mod ID or URL:", self.direct_target_input)

        slug_row = QtWidgets.QHBoxLayout()
        slug_row.setSpacing(8)
        self.direct_slug_input = QtWidgets.QLineEdit()
        self.direct_slug_input.setPlaceholderText("Optional local package slug override")
        set_qt_a11y(
            self.direct_slug_input,
            name="Optional Local Slug",
            description="Optional custom slug identifier for the installed mod package.",
        )
        slug_row.addWidget(self.direct_slug_input, 1)
        self.btn_install_direct = _make_btn(
            "Install",
            "add",
            variant="primary",
            accessible_name="Install Direct Mod ID or URL",
            description="Install directly from the entered CurseForge Mod ID or archive URL",
        )
        self.btn_install_direct.clicked.connect(self._on_install_direct)
        slug_row.addWidget(self.btn_install_direct)
        direct_form.addRow("Slug (optional):", slug_row)
        root.addWidget(direct_box)

        # Footer feedback + Close
        foot = QtWidgets.QHBoxLayout()
        self.feedback_label = QtWidgets.QLabel(
            "Enter a search term above or paste a CurseForge Mod ID / direct archive URL."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        foot.addWidget(self.feedback_label, 1)

        btn_close = _make_plain_btn(
            "Close",
            description="Close the remote search and install dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        root.addLayout(foot)

    def _run_bg(
        self,
        busy_msg: str,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None],
    ) -> None:
        self.feedback_label.setText(busy_msg)
        self._set_busy(True)
        worker = _WorkerThread(fn, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self._set_busy(False)

        def _ok(result: Any) -> None:
            _cleanup()
            on_done(result)

        def _err(message: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {message}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def _set_busy(self, busy: bool) -> None:
        self.btn_search.setEnabled(not busy)
        self.btn_install_selected.setEnabled(not busy)
        self.btn_install_direct.setEnabled(not busy)

    def populate_results(self, mods: list[Any]) -> None:
        self._results = list(mods)
        self.results_table.setRowCount(len(mods))
        for r, mod in enumerate(mods):
            name_item = QtWidgets.QTableWidgetItem(mod.name)
            author_item = QtWidgets.QTableWidgetItem(", ".join(mod.authors[:2]) or "-")
            author_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            cats_item = QtWidgets.QTableWidgetItem(", ".join(mod.categories[:3]) or "-")
            dl_txt = f"{mod.download_count:,}" if mod.download_count is not None else "-"
            dl_item = QtWidgets.QTableWidgetItem(dl_txt)
            mode_txt = "Direct" if mod.allow_distribution else "Browser"
            mode_item = QtWidgets.QTableWidgetItem(mode_txt)
            mode_item.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if mod.allow_distribution else PALETTE["amber_light"])
            )
            id_item = QtWidgets.QTableWidgetItem(str(mod.mod_id))
            id_item.setForeground(QtGui.QColor(PALETTE["sky"]))
            for c, item in enumerate((name_item, author_item, cats_item, dl_item, mode_item, id_item)):
                self.results_table.setItem(r, c, item)

    def _on_search(self) -> None:
        query = self.query_input.text().strip()
        if not query:
            self.feedback_label.setText("Enter a search query first.")
            return

        def _done(mods: list[Any]) -> None:
            self.populate_results(mods)
            if mods:
                self.feedback_label.setText(
                    f"Found {len(mods)} CurseForge result(s). Select a row and click 'Install Selected'."
                )
            else:
                self.feedback_label.setText(f"No CurseForge mods found matching {query!r}.")

        self._run_bg(
            f"Searching CurseForge for {query!r}...",
            lambda: self.controller.search_remote(query, limit=15),
            _done,
        )

    def _install_target(self, target: str, *, slug: str | None = None) -> None:
        def _done(res: Any) -> None:
            self.feedback_label.setText(res.message)
            if res.status == "installed" and self._on_installed is not None:
                self._on_installed()

        self._run_bg(
            f"Installing {target}...",
            lambda: self.controller.install_remote(target, slug=slug, open_manual=True, replace=True),
            _done,
        )

    def _on_install_selected(self) -> None:
        row = self.results_table.currentRow()
        if row < 0 or row >= len(self._results):
            self.feedback_label.setText("Select a search result first.")
            return
        mod = self._results[row]
        self._install_target(str(mod.mod_id))

    def _on_install_direct(self) -> None:
        target = self.direct_target_input.text().strip()
        if not target:
            self.feedback_label.setText("Enter a CurseForge Mod ID or direct http(s):// archive URL.")
            return
        slug = self.direct_slug_input.text().strip() or None
        self._install_target(target, slug=slug)


class UpdatesDialog(QtWidgets.QDialog):
    """Interactive dialog for checking, applying, and handing off remote mod updates."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_check: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._last_checks: list[tuple[Any, Any, str | None]] = []

        self.setWindowTitle(f"Remote Updates & Changelogs — {__app_name__}")
        self.resize(880, 620)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)

        self.updates_table = QtWidgets.QTableWidget(0, 5)
        self.updates_table.setItemDelegate(_NoFocusDelegate(self.updates_table))
        self.updates_table.setAlternatingRowColors(True)
        self.updates_table.verticalHeader().setVisible(False)
        self.updates_table.verticalHeader().setDefaultSectionSize(32)
        self.updates_table.setHorizontalHeaderLabels(
            ["Mod", "Provider", "Installed", "Latest / Details", "Status"]
        )
        self.updates_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.updates_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.updates_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.updates_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.updates_table.itemSelectionChanged.connect(self._on_selection_changed)
        splitter.addWidget(self.updates_table)

        # Release Notes / Changelog preview pane before applying updates
        notes_box = QtWidgets.QGroupBox("Release Notes / Changelog (Preview Before Applying)")
        notes_layout = QtWidgets.QVBoxLayout(notes_box)
        notes_layout.setSpacing(6)

        notes_hdr_row = QtWidgets.QHBoxLayout()
        self.changelog_header = QtWidgets.QLabel(
            "Select an update row above to preview its changelog before applying."
        )
        self.changelog_header.setObjectName("BannerSubtitle")
        self.changelog_header.setWordWrap(True)
        notes_hdr_row.addWidget(self.changelog_header, 1)

        self.btn_load_changelog = _make_btn(
            "Load Changelog",
            "info",
            description="Fetch the release notes / changelog for the currently selected update",
        )
        self.btn_load_changelog.clicked.connect(self._on_load_selected_changelog)
        notes_hdr_row.addWidget(self.btn_load_changelog)
        notes_layout.addLayout(notes_hdr_row)

        self.changelog_view = QtWidgets.QPlainTextEdit()
        self.changelog_view.setReadOnly(True)
        self.changelog_view.setPlaceholderText(
            "Release notes for CurseForge files, GitHub Releases, JSON manifests, and Patreon/RSS feeds appear here..."
        )
        set_qt_a11y(
            self.changelog_view,
            name="Update Changelog Viewer",
            description="Read-only preview of release notes and changelog for the selected mod update before applying",
        )
        notes_layout.addWidget(self.changelog_view, 1)
        splitter.addWidget(notes_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self.feedback_label = QtWidgets.QLabel("Ready to check remote-tracked mods.")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)

        fb_row = QtWidgets.QHBoxLayout()
        fb_row.setSpacing(10)
        fb_row.addWidget(self.feedback_label, 1)
        self.check_alt_cb = QtWidgets.QCheckBox("Also check alternate links (hotfixes)")
        set_qt_a11y(
            self.check_alt_cb,
            name="Also check alternate links for hotfixes",
            description="Probe secondary creator website or Patreon links alongside the primary source during update checks",
        )
        fb_row.addWidget(self.check_alt_cb)
        root.addLayout(fb_row)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_refresh = _make_btn(
            "Refresh Check",
            "update",
            description="Re-check all linked CurseForge, Patreon, and website mods for newer releases and changelogs",
            shortcut="F5",
        )
        self.btn_refresh.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_refresh.clicked.connect(self._on_refresh)
        bar.addWidget(self.btn_refresh)

        self.btn_apply_selected = _make_btn(
            "Apply Selected",
            "downloads",
            description="Apply only the currently selected mod update after reviewing its changelog",
        )
        self.btn_apply_selected.clicked.connect(self._on_apply_selected)
        bar.addWidget(self.btn_apply_selected)

        self.btn_apply = _make_btn(
            "Apply Auto-Updates",
            "downloads",
            variant="primary",
            description="Automatically download and install all updates that allow direct distribution",
        )
        self.btn_apply.clicked.connect(lambda: self._on_apply(open_manual=False))
        bar.addWidget(self.btn_apply)

        self.btn_open_manual = _make_btn(
            "Open Manual Pages",
            "open",
            variant="amber",
            description="Open browser download pages for updates that require manual download",
        )
        self.btn_open_manual.clicked.connect(lambda: self._on_apply(open_manual=True))
        bar.addWidget(self.btn_open_manual)

        self.btn_import = _make_btn(
            "Import Downloads",
            "adopt",
            description="Scan your browser Downloads folder and import verified mod updates",
        )
        self.btn_import.clicked.connect(self._on_import_downloads)
        bar.addWidget(self.btn_import)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the mod updates dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_check:
            self._on_refresh()

    def _set_busy(self, busy: bool) -> None:
        self.btn_refresh.setEnabled(not busy)
        self.btn_apply_selected.setEnabled(not busy)
        self.btn_apply.setEnabled(not busy)
        self.btn_open_manual.setEnabled(not busy)
        self.btn_import.setEnabled(not busy)
        self.btn_load_changelog.setEnabled(not busy)

    def _selected_check_entry(self) -> tuple[Any, Any, str | None] | None:
        row = self.updates_table.currentRow()
        if 0 <= row < len(self._last_checks):
            return self._last_checks[row]
        return None

    def _on_selection_changed(self) -> None:
        entry = self._selected_check_entry()
        if entry is None:
            self.changelog_header.setText(
                "Select an update row above to preview its changelog before applying."
            )
            self.changelog_view.setPlainText("")
            return
        mod, chk, err = entry
        latest = chk.latest_file.display_name if (chk and chk.latest_file) else mod.version
        self.changelog_header.setText(
            f"{mod.name} ({mod.slug}) · {mod.source_provider} · {mod.version} → {latest}"
        )
        if err:
            self.changelog_view.setPlainText(f"Update check error:\n{err}")
            return
        if chk and chk.changelog:
            self.changelog_view.setPlainText(chk.changelog)
            return
        if chk and chk.update_available:
            hint = f"{chk.note}\n\n" if chk.note else ""
            self.changelog_view.setPlainText(
                f"{hint}No release notes cached for this release yet. Click 'Load Changelog' to check the provider."
            )
            return
        self.changelog_view.setPlainText(
            chk.note if (chk and chk.note) else "Up to date — no newer release notes."
        )

    def _on_load_selected_changelog(self) -> None:
        entry = self._selected_check_entry()
        if entry is None:
            self.feedback_label.setText("Select an update row first to load its changelog.")
            return
        mod, chk, _ = entry

        def _done(text: str | None) -> None:
            if text:
                self.changelog_view.setPlainText(text)
                self.feedback_label.setText(f"Loaded changelog for {mod.slug}.")
            else:
                self.changelog_view.setPlainText(
                    f"No changelog or release notes published for {mod.name} on {mod.source_provider}."
                )
                self.feedback_label.setText(f"No changelog available for {mod.slug}.")

        self._run_bg(
            f"Fetching changelog for {mod.slug}...",
            lambda: self.controller.fetch_update_changelog(mod, chk),
            _done,
        )

    def _on_apply_selected(self) -> None:
        entry = self._selected_check_entry()
        if entry is None:
            self.feedback_label.setText("Select a mod update row first.")
            return
        mod, chk, _ = entry
        open_manual = bool(chk and chk.requires_manual_download)

        def _done(items: list[Any]) -> None:
            self.populate_apply_results(items)
            if self._on_changed is not None:
                self._on_changed()

        self._run_bg(
            f"Applying update for {mod.slug}...",
            lambda: self.controller.apply_updates(slugs=[mod.slug], open_manual=open_manual),
            _done,
        )

    def _run_bg(
        self,
        busy_msg: str,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None],
    ) -> None:
        self.feedback_label.setText(busy_msg)
        self._set_busy(True)
        worker = _WorkerThread(fn, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self._set_busy(False)

        def _ok(result: Any) -> None:
            _cleanup()
            on_done(result)

        def _err(message: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {message}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def populate_checks(self, results: list[tuple[Any, Any, str | None]]) -> None:
        self._last_checks = list(results)
        self.updates_table.setRowCount(len(results))
        updates = 0
        manuals = 0
        for r, (mod, chk, err) in enumerate(results):
            mod_item = QtWidgets.QTableWidgetItem(f"{mod.name} ({mod.slug})")
            prov_item = QtWidgets.QTableWidgetItem(mod.source_provider)
            prov_item.setForeground(QtGui.QColor(PALETTE["sky"]))
            cur_item = QtWidgets.QTableWidgetItem(mod.version)

            if err:
                detail_txt = err
                status_txt = "Error"
                status_color = PALETTE["coral"]
            elif chk and chk.update_available:
                updates += 1
                latest = chk.latest_file.display_name if chk.latest_file else "newer release"
                detail_txt = latest
                if chk.requires_manual_download:
                    manuals += 1
                    status_txt = "Manual Update"
                    status_color = PALETTE["amber_light"]
                else:
                    status_txt = "Auto-Update"
                    status_color = PALETTE["emerald_light"]
            elif chk and chk.requires_manual_download and mod.source_provider in {"patreon", "web"}:
                detail_txt = chk.note or (mod.source_url or "Bookmark")
                status_txt = "Bookmark"
                status_color = PALETTE["text_secondary"]
            else:
                detail_txt = "Up to date"
                status_txt = "Up to date"
                status_color = PALETTE["text_secondary"]

            det_item = QtWidgets.QTableWidgetItem(detail_txt)
            st_item = QtWidgets.QTableWidgetItem(status_txt)
            st_item.setForeground(QtGui.QColor(status_color))
            for c, item in enumerate((mod_item, prov_item, cur_item, det_item, st_item)):
                self.updates_table.setItem(r, c, item)

        if not results:
            self.feedback_label.setText("No remote-tracked mods installed. Link a mod or use Search / Install.")
            self.changelog_header.setText("No remote-tracked mods installed.")
            self.changelog_view.setPlainText("")
        else:
            self.feedback_label.setText(
                f"Checked {len(results)} remote mod(s): {updates} update(s) available ({manuals} manual). Select a row to read its changelog before applying."
            )
            # Auto-select the first available update (or row 0) so its changelog is immediately visible.
            first_upd = next(
                (idx for idx, (_, c, e) in enumerate(results) if not e and c and c.update_available),
                0,
            )
            self.updates_table.selectRow(first_upd)
            self._on_selection_changed()

    def populate_apply_results(self, items: list[Any]) -> None:
        self.updates_table.setRowCount(len(items))
        color_map = {
            "updated": PALETTE["emerald_light"],
            "updated-from-downloads": PALETTE["emerald_light"],
            "manual-opened": PALETTE["amber_light"],
            "manual-required": PALETTE["amber_light"],
            "error": PALETTE["coral"],
        }
        updated_cnt = 0
        opened_cnt = 0
        for r, item in enumerate(items):
            if item.status in {"updated", "updated-from-downloads"}:
                updated_cnt += 1
            elif item.status == "manual-opened":
                opened_cnt += 1
            mod_item = QtWidgets.QTableWidgetItem(item.slug)
            prov_item = QtWidgets.QTableWidgetItem(item.provider)
            prov_item.setForeground(QtGui.QColor(PALETTE["sky"]))
            cur_item = QtWidgets.QTableWidgetItem(item.old_version)
            det_item = QtWidgets.QTableWidgetItem(item.message or (item.new_version or "-"))
            st_item = QtWidgets.QTableWidgetItem(item.status)
            st_item.setForeground(QtGui.QColor(color_map.get(item.status, PALETTE["text_secondary"])))
            for c, cell in enumerate((mod_item, prov_item, cur_item, det_item, st_item)):
                self.updates_table.setItem(r, c, cell)
        self.feedback_label.setText(
            f"Applied {updated_cnt} update(s); opened {opened_cnt} manual page(s) in browser."
        )

    def _on_refresh(self) -> None:
        check_alt = self.check_alt_cb.isChecked()
        self._run_bg(
            "Checking remote mods for updates & changelogs...",
            lambda: self.controller.check_updates(
                include_changelogs=True, check_alt_links=check_alt
            ),
            self.populate_checks,
        )

    def _on_apply(self, *, open_manual: bool) -> None:
        def _done(items: list[Any]) -> None:
            self.populate_apply_results(items)
            if self._on_changed is not None:
                self._on_changed()

        label = (
            "Applying updates & opening manual download pages..."
            if open_manual
            else "Downloading & applying available updates..."
        )
        self._run_bg(
            label,
            lambda: self.controller.apply_updates(open_manual=open_manual),
            _done,
        )

    def _on_import_downloads(self) -> None:
        def _done(imported: list[dict[str, Any]]) -> None:
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(
                f"Imported {len(imported)} update(s) from ~/Downloads."
            )
            if imported:
                self._on_refresh()

        self._run_bg(
            "Scanning ~/Downloads for verified updates...",
            self.controller.import_downloads,
            _done,
        )


class RestoreLockfileDialog(QtWidgets.QDialog):
    """Modal dialog for previewing and restoring a portable LlamaPkg JSON lockfile."""

    def __init__(
        self,
        controller: LlamaPkgController,
        lockfile_path: Path,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_preview: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.lockfile_path = lockfile_path
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []

        self.setWindowTitle(f"Restore Lockfile — {lockfile_path.name}")
        self.resize(800, 480)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        hdr_lbl = QtWidgets.QLabel(f"Lockfile: {lockfile_path}")
        hdr_lbl.setObjectName("BannerSubtitle")
        root.addWidget(hdr_lbl)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Mod Slug", "Provider", "Target State", "Status", "Details"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("Previewing lockfile...")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_preview = _make_btn(
            "Preview (Dry Run)",
            "search",
            description="Preview which mods would be installed or toggled without making changes",
        )
        self.btn_preview.clicked.connect(lambda: self._run_restore(dry_run=True, open_manual=False))
        bar.addWidget(self.btn_preview)

        self.btn_restore = _make_btn(
            "Restore Now",
            "downloads",
            variant="primary",
            description="Install missing auto-downloadable mods and restore enabled states from this lockfile",
        )
        self.btn_restore.clicked.connect(lambda: self._run_restore(dry_run=False, open_manual=False))
        bar.addWidget(self.btn_restore)

        self.btn_restore_open = _make_btn(
            "Restore + Open Manual Pages",
            "open",
            variant="amber",
            description="Restore lockfile mods and open browser download pages for manual mods",
        )
        self.btn_restore_open.clicked.connect(lambda: self._run_restore(dry_run=False, open_manual=True))
        bar.addWidget(self.btn_restore_open)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the lockfile restore dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_preview:
            self._run_restore(dry_run=True, open_manual=False)

    def _set_busy(self, busy: bool) -> None:
        self.btn_preview.setEnabled(not busy)
        self.btn_restore.setEnabled(not busy)
        self.btn_restore_open.setEnabled(not busy)

    def populate_report(self, report: Any) -> None:
        self.table.setRowCount(len(report.items))
        color_map = {
            "installed": PALETTE["emerald_light"],
            "enabled": PALETTE["emerald_light"],
            "disabled": PALETTE["sky"],
            "would-install": PALETTE["emerald_light"],
            "would-toggle": PALETTE["sky"],
            "manual-opened": PALETTE["amber_light"],
            "manual-required": PALETTE["amber_light"],
            "local-missing": PALETTE["amber_light"],
            "error": PALETTE["coral"],
        }
        for r, item in enumerate(report.items):
            slug_cell = QtWidgets.QTableWidgetItem(item.slug)
            prov_cell = QtWidgets.QTableWidgetItem(item.provider)
            prov_cell.setForeground(QtGui.QColor(PALETTE["sky"]))
            state_cell = QtWidgets.QTableWidgetItem("ON" if item.desired_enabled else "OFF")
            st_cell = QtWidgets.QTableWidgetItem(item.status)
            st_cell.setForeground(QtGui.QColor(color_map.get(item.status, PALETTE["text_secondary"])))
            det_cell = QtWidgets.QTableWidgetItem(item.message)
            for c, cell in enumerate((slug_cell, prov_cell, state_cell, st_cell, det_cell)):
                self.table.setItem(r, c, cell)

        if report.dry_run:
            self.feedback_label.setText(
                f"Dry-run preview: {len(report.items)} mod(s) in lockfile. Click 'Restore Now' to apply."
            )
        else:
            self.feedback_label.setText(
                f"Restore complete: {report.installed_count} installed, "
                f"{report.toggled_count} toggled, {report.manual_count} manual, {report.error_count} error(s)."
            )

    def _run_restore(self, *, dry_run: bool, open_manual: bool) -> None:
        self._set_busy(True)
        self.feedback_label.setText(
            "Previewing lockfile..." if dry_run else "Restoring mods from lockfile..."
        )
        worker = _WorkerThread(
            lambda: self.controller.restore_lockfile(
                self.lockfile_path, dry_run=dry_run, open_manual=open_manual
            ),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self._set_busy(False)

        def _ok(report: Any) -> None:
            _cleanup()
            self.populate_report(report)
            if not dry_run and self._on_changed is not None:
                self._on_changed()

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()


class ModInfoDialog(QtWidgets.QDialog):
    """Modal Mod File Inspector showing metadata, SHA-256, staging path, and live file status."""

    def __init__(
        self,
        controller: LlamaPkgController,
        slug: str,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self.inspection = controller.inspect_mod(slug)
        mod = self.inspection.mod

        self.setWindowTitle(f"Mod Info — {mod.name}")
        self.resize(820, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        # Metadata summary card
        meta_box = QtWidgets.QGroupBox("Package Metadata")
        meta_form = QtWidgets.QFormLayout(meta_box)
        meta_form.setSpacing(6)

        def _sel_label(text: str, *, color: str | None = None) -> QtWidgets.QLabel:
            lbl = QtWidgets.QLabel(text)
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            if color:
                lbl.setStyleSheet(f"color: {color};")
            return lbl

        state_txt = "● Enabled" if mod.enabled else "○ Disabled"
        state_col = PALETTE["emerald_light"] if mod.enabled else PALETTE["text_muted"]
        cats_txt = ", ".join(mod.categories) if mod.categories else "(none)"
        size_txt = format_size_bytes(self.inspection.total_size_bytes)

        meta_form.addRow("Name / Slug:", _sel_label(f"{mod.name}  ({mod.slug})"))
        meta_form.addRow("Version / State:", _sel_label(f"{mod.version}  ·  {state_txt}", color=state_col))
        if mod.game_version:
            meta_form.addRow("Game Patch:", _sel_label(f"The Sims 4 {mod.game_version}", color=PALETTE["sky"]))
        meta_form.addRow("Categories:", _sel_label(cats_txt))
        meta_form.addRow("Deploy / Size:", _sel_label(f"{mod.deploy_mode}  ·  {len(self.inspection.files)} file(s) ({size_txt})"))
        if self.inspection.mesh_summary:
            poly_col = (
                PALETTE["coral"]
                if (self.inspection.max_poly_count or 0) >= 30000
                else (
                    PALETTE["amber_light"]
                    if (self.inspection.max_poly_count or 0) >= 15000
                    else PALETTE["emerald_light"]
                )
            )
            meta_form.addRow("Mesh Polygons:", _sel_label(self.inspection.mesh_summary, color=poly_col))

        if mod.requires:
            miss_set = set(self.inspection.missing_requires)
            dis_set = set(self.inspection.disabled_requires)
            req_labels = [
                f"{r} [MISSING]" if r in miss_set else (f"{r} [DISABLED]" if r in dis_set else f"{r} [OK]")
                for r in mod.requires
            ]
            req_col = (
                PALETTE["coral"]
                if self.inspection.missing_requires
                else (PALETTE["amber_light"] if self.inspection.disabled_requires else PALETTE["emerald_light"])
            )
            meta_form.addRow("Requires:", _sel_label(", ".join(req_labels), color=req_col))
        if self.inspection.dependents:
            meta_form.addRow(
                "Required By:",
                _sel_label(", ".join(self.inspection.dependents), color=PALETTE["sky"]),
            )
        if mod.notes:
            meta_form.addRow("Notes:", _sel_label(mod.notes, color=PALETTE["text_secondary"]))

        src_parts = [mod.source_provider]
        if mod.source_id:
            src_parts.append(f"id={mod.source_id}")
        if mod.source_file_id:
            src_parts.append(f"file={mod.source_file_id}")
        if mod.source_url:
            src_parts.append(mod.source_url)
        meta_form.addRow("Source:", _sel_label("  ·  ".join(src_parts), color=PALETTE["sky"]))

        if mod.alt_links:
            alt_wrap = QtWidgets.QWidget()
            alt_lay = QtWidgets.QHBoxLayout(alt_wrap)
            alt_lay.setContentsMargins(0, 0, 0, 0)
            alt_lay.setSpacing(6)
            for al in mod.alt_links:
                lbl_txt = f"{al['label']} ({al['provider']})"
                safe_txt = lbl_txt.replace("&", "&&")
                abtn = _make_btn(
                    safe_txt,
                    "open",
                    description=f"Open alternate link {al['label']}: {al['url']}",
                )
                abtn.setToolTip(al["url"])
                abtn.clicked.connect(
                    lambda _checked=False, u=al["url"]: self.controller.open_url(u)
                )
                alt_lay.addWidget(abtn)
            alt_lay.addStretch(1)
            meta_form.addRow("Alternate Links:", alt_wrap)

        if mod.source_meta:
            extras = [
                f"{k}={v}"
                for k, v in sorted(mod.source_meta.items())
                if k != "alt_links" and v not in (None, "", [])
            ]
            if extras:
                meta_form.addRow("Tracking Meta:", _sel_label("  |  ".join(extras), color=PALETTE["text_secondary"]))

        meta_form.addRow(
            "Archive SHA-256:",
            _sel_label(mod.archive_sha256 or "-", color=PALETTE["text_secondary"]),
        )
        meta_form.addRow(
            "Staging Folder:",
            _sel_label(str(self.inspection.staging_dir), color=PALETTE["text_secondary"]),
        )
        meta_form.addRow(
            "Installed / Updated:",
            _sel_label(
                f"{mod.installed_at[:19].replace('T', ' ')} UTC  /  {mod.updated_at[:19].replace('T', ' ')} UTC",
                color=PALETTE["text_secondary"],
            ),
        )
        rollbacks = self.controller.list_rollback_snapshots(mod.slug)
        if rollbacks:
            rb_summary = ", ".join(f"{r.version} ({r.captured_at[:10]})" for r in rollbacks[:3])
            meta_form.addRow(
                "Rollback History:",
                _sel_label(f"{len(rollbacks)} snapshot(s): {rb_summary}", color=PALETTE["amber_light"]),
            )
        root.addWidget(meta_box)

        # Deployed & staged files table
        files_box = QtWidgets.QGroupBox(f"Files ({len(self.inspection.files)})")
        files_layout = QtWidgets.QVBoxLayout(files_box)

        self.files_table = QtWidgets.QTableWidget(len(self.inspection.files), 5)
        self.files_table.setItemDelegate(_NoFocusDelegate(self.files_table))
        self.files_table.setAlternatingRowColors(True)
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.verticalHeader().setDefaultSectionSize(30)
        self.files_table.setHorizontalHeaderLabels(
            ["Type", "Mods/ Path", "Size", "Status", "SHA-256"]
        )
        self.files_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.files_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.files_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.files_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        for r, entry in enumerate(self.inspection.files):
            type_item = QtWidgets.QTableWidgetItem(entry.file_type)
            type_item.setForeground(
                QtGui.QColor(
                    PALETTE["amber_light"] if entry.file_type == "ts4script" else PALETTE["sky"]
                )
            )
            path_item = QtWidgets.QTableWidgetItem(entry.rel_mods_path)
            path_item.setToolTip(f"Staged: {entry.rel_stage_path}")
            size_item = QtWidgets.QTableWidgetItem(format_size_bytes(entry.size_bytes))
            st_lbl = entry.status_label
            st_item = QtWidgets.QTableWidgetItem(st_lbl)
            st_color = (
                PALETTE["emerald_light"]
                if entry.deployed_exists
                else (PALETTE["text_secondary"] if entry.staged_exists else PALETTE["coral"])
            )
            st_item.setForeground(QtGui.QColor(st_color))
            sha_short = entry.sha256[:12] + "..." if len(entry.sha256) > 12 else (entry.sha256 or "-")
            sha_item = QtWidgets.QTableWidgetItem(sha_short)
            sha_item.setToolTip(entry.sha256)
            sha_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            for c, cell in enumerate((type_item, path_item, size_item, st_item, sha_item)):
                self.files_table.setItem(r, c, cell)

        files_layout.addWidget(self.files_table, 1)
        root.addWidget(files_box, 1)

        # Action footer
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        btn_stage = _make_btn(
            "Open Staging Folder",
            "folder",
            description="Open this mod's staged files directory in your default file manager",
        )
        btn_stage.clicked.connect(self._on_open_staging)
        bar.addWidget(btn_stage)

        if mod.source_url:
            btn_url = _make_btn(
                "Open Remote Page",
                "open",
                description="Open this mod's linked CurseForge, Patreon, or creator web page in your browser",
            )
            btn_url.clicked.connect(lambda: self.controller.open_mod_page(mod.slug))
            bar.addWidget(btn_url)

        if rollbacks:
            latest_rb = rollbacks[0]
            btn_rb = _make_btn(
                f"Roll Back ({latest_rb.version})...",
                "update",
                variant="amber",
                description=f"Open pre-update version rollback history for {mod.name} (latest snapshot: {latest_rb.version})",
            )
            btn_rb.clicked.connect(self._on_open_rollbacks)
            bar.addWidget(btn_rb)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Mod File Inspector dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

    def _on_open_staging(self) -> None:
        ok, msg = self.controller.open_mod_staging_folder(self.inspection.mod.slug)
        if not ok:
            QtWidgets.QMessageBox.warning(self, __app_name__, msg)

    def _on_open_rollbacks(self) -> None:
        dlg = RollbackDialog(
            self.controller,
            self,
            slug=self.inspection.mod.slug,
            on_changed=self._on_changed,
        )
        dlg.exec()
        if dlg.did_rollback:
            self.accept()


class RollbackDialog(QtWidgets.QDialog):
    """Modal dialog to inspect and restore automatic pre-update mod version snapshots."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        slug: str | None = None,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.slug = slug
        self._on_changed = on_changed
        self.did_rollback = False
        self._snapshots: list[Any] = []

        scope = f" — {slug}" if slug else ""
        self.setWindowTitle(f"Pre-Update Version Rollback{scope} — {__app_name__}")
        self.resize(840, 460)
        set_qt_a11y(
            self,
            name="Pre-Update Version Rollback History",
            description="Restore a mod to a previously installed version captured automatically before an update",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "LlamaPkg automatically snapshots the previous version of every mod when you apply an update. "
            "Select a snapshot below to roll back in one click (your current version is also saved so rollback is reversible)."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.summary_label = QtWidgets.QLabel("")
        self.summary_label.setObjectName("BannerSubtitle")
        root.addWidget(self.summary_label)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Mod", "Saved Version", "Replaced By", "Files / Size", "Captured (UTC)", "Snapshot ID"]
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        set_qt_a11y(
            self.table,
            name="Pre-update rollback snapshots table",
            description="List of previous mod versions available for one-click rollback",
        )
        root.addWidget(self.table, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_rollback = _make_btn(
            "Roll Back Selected",
            "update",
            variant="primary",
            description="Restore the selected mod back to this captured pre-update version",
        )
        self.btn_rollback.clicked.connect(self._on_rollback_selected)
        bar.addWidget(self.btn_rollback)

        self.btn_delete = _make_btn(
            "Delete Snapshot",
            "trash",
            variant="danger",
            description="Permanently delete the selected rollback snapshot to reclaim disk space",
        )
        self.btn_delete.clicked.connect(self._on_delete_selected)
        bar.addWidget(self.btn_delete)

        self.btn_clear = _make_plain_btn(
            "Clear All History",
            description="Permanently delete all stored rollback snapshots in this view",
        )
        self.btn_clear.clicked.connect(self._on_clear_all)
        bar.addWidget(self.btn_clear)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Pre-Update Version Rollback dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self._populate()

    def _populate(self) -> None:
        self._snapshots = self.controller.list_rollback_snapshots(slug=self.slug)
        total_bytes = sum(s.size_bytes for s in self._snapshots)
        self.table.setRowCount(len(self._snapshots))
        for r, snap in enumerate(self._snapshots):
            vals = [
                f"{snap.name} ({snap.slug})",
                snap.version,
                snap.replaced_by_version or "-",
                f"{snap.file_count}f · {format_size_bytes(snap.size_bytes)}",
                snap.captured_at[:19].replace("T", " "),
                snap.snapshot_id,
            ]
            for c, val in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(val)
                if c == 1:
                    item.setForeground(QtGui.QColor(PALETTE["emerald_light"]))
                elif c == 2:
                    item.setForeground(QtGui.QColor(PALETTE["amber_light"]))
                elif c in (4, 5):
                    item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
                self.table.setItem(r, c, item)
        if self._snapshots:
            self.table.selectRow(0)
            self.summary_label.setText(
                f"{len(self._snapshots)} rollback snapshot(s) stored ({format_size_bytes(total_bytes)})."
            )
        else:
            self.summary_label.setText(
                "No pre-update rollback snapshots stored yet. Updating any mod automatically saves its previous version here."
            )
        has_any = bool(self._snapshots)
        self.btn_rollback.setEnabled(has_any)
        self.btn_delete.setEnabled(has_any)
        self.btn_clear.setEnabled(has_any)

    def _selected_snapshot(self) -> Any | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._snapshots):
            return self._snapshots[row]
        return None

    def _on_rollback_selected(self) -> None:
        snap = self._selected_snapshot()
        if snap is None:
            return
        try:
            res = self.controller.rollback_mod(snap.slug, snap.snapshot_id)
            self.did_rollback = True
            self._populate()
            if self._on_changed is not None:
                self._on_changed()
            self.summary_label.setText(
                f"Rolled back {res.mod.slug!r} ({res.previous_version or '-'} -> {res.mod.version})."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def _on_delete_selected(self) -> None:
        snap = self._selected_snapshot()
        if snap is None:
            return
        try:
            self.controller.delete_rollback_snapshot(snap.slug, snap.snapshot_id)
            self._populate()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def _on_clear_all(self) -> None:
        try:
            removed, freed = self.controller.clear_rollback_snapshots(slug=self.slug, keep=0)
            self._populate()
            self.summary_label.setText(
                f"Cleared {removed} rollback snapshot(s) ({format_size_bytes(freed)} freed)."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class LibraryInsightsDialog(QtWidgets.QDialog):
    """Modal Library Insights & Storage Breakdown dialog with Health Score and largest files."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.report: Any = None

        self.setWindowTitle(f"Library Insights & Storage Breakdown — {__app_name__}")
        self.resize(860, 580)
        set_qt_a11y(
            self,
            name="Library Insights and Storage Breakdown",
            description="Overview of Mods and Tray disk usage, largest files, script versus CC counts, reclaimable space, and health score",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        self.summary_box = QtWidgets.QGroupBox("Overview && Health Score")
        sum_layout = QtWidgets.QVBoxLayout(self.summary_box)
        self.headline_label = QtWidgets.QLabel("")
        self.headline_label.setObjectName("BannerTitle")
        self.headline_label.setWordWrap(True)
        sum_layout.addWidget(self.headline_label)

        self.stats_label = QtWidgets.QLabel("")
        self.stats_label.setObjectName("BannerSubtitle")
        self.stats_label.setWordWrap(True)
        self.stats_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        sum_layout.addWidget(self.stats_label)

        self.notes_label = QtWidgets.QLabel("")
        self.notes_label.setWordWrap(True)
        sum_layout.addWidget(self.notes_label)
        root.addWidget(self.summary_box)

        tables_row = QtWidgets.QHBoxLayout()
        tables_row.setSpacing(10)

        # Largest files table
        files_box = QtWidgets.QGroupBox("Largest Files")
        files_lay = QtWidgets.QVBoxLayout(files_box)
        self.files_table = QtWidgets.QTableWidget(0, 4)
        self.files_table.setItemDelegate(_NoFocusDelegate(self.files_table))
        self.files_table.setAlternatingRowColors(True)
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.verticalHeader().setDefaultSectionSize(30)
        self.files_table.setHorizontalHeaderLabels(["File", "Mod", "Type", "Size"])
        self.files_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.files_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        fhdr = self.files_table.horizontalHeader()
        fhdr.setHighlightSections(False)
        fhdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        fhdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        fhdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        fhdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        set_qt_a11y(
            self.files_table,
            name="Largest mod files table",
            description="Largest staged .package and .ts4script files ranked by disk size",
        )
        files_lay.addWidget(self.files_table, 1)
        tables_row.addWidget(files_box, 3)

        # Categories breakdown table
        cats_box = QtWidgets.QGroupBox("By Category")
        cats_lay = QtWidgets.QVBoxLayout(cats_box)
        self.cats_table = QtWidgets.QTableWidget(0, 3)
        self.cats_table.setItemDelegate(_NoFocusDelegate(self.cats_table))
        self.cats_table.setAlternatingRowColors(True)
        self.cats_table.verticalHeader().setVisible(False)
        self.cats_table.verticalHeader().setDefaultSectionSize(30)
        self.cats_table.setHorizontalHeaderLabels(["Category", "Mods", "Size"])
        self.cats_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        chdr = self.cats_table.horizontalHeader()
        chdr.setHighlightSections(False)
        chdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        chdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        chdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        set_qt_a11y(
            self.cats_table,
            name="Storage by category table",
            description="Mod counts and disk usage grouped by primary category",
        )
        cats_lay.addWidget(self.cats_table, 1)
        tables_row.addWidget(cats_box, 2)
        root.addLayout(tables_row, 1)

        bar = QtWidgets.QHBoxLayout()
        btn_refresh = _make_btn(
            "Refresh",
            "update",
            description="Re-calculate disk usage, reclaimable space, and library health score",
        )
        btn_refresh.clicked.connect(self._populate)
        bar.addWidget(btn_refresh)
        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Library Insights dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self._populate()

    def _populate(self) -> None:
        rep = self.controller.get_library_insights(top_n=15, include_doctor=True)
        self.report = rep
        score_col = (
            PALETTE["emerald_light"]
            if rep.health_score >= 90
            else (PALETTE["amber_light"] if rep.health_score >= 70 else PALETTE["coral"])
        )
        self.headline_label.setText(
            f"Health Score: {rep.health_score}/100 ({rep.health_grade})  ·  "
            f"Total Storage: {format_size_bytes(rep.total_storage_bytes)}"
        )
        self.headline_label.setStyleSheet(f"color: {score_col};")
        self.stats_label.setText(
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
        self.notes_label.setText(
            "\n".join(f"• {n}" for n in rep.health_notes) if rep.health_notes else ""
        )

        self.files_table.setRowCount(len(rep.largest_files))
        for r, entry in enumerate(rep.largest_files):
            vals = [
                entry.rel_mods_path,
                entry.mod_name,
                entry.file_type,
                format_size_bytes(entry.size_bytes),
            ]
            for c, val in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(val)
                if not entry.enabled:
                    item.setForeground(QtGui.QColor(PALETTE["text_muted"]))
                elif c == 2 and entry.file_type == "ts4script":
                    item.setForeground(QtGui.QColor(PALETTE["amber_light"]))
                self.files_table.setItem(r, c, item)

        self.cats_table.setRowCount(len(rep.categories))
        for r, cat in enumerate(rep.categories):
            for c, val in enumerate(
                (cat.category, str(cat.mod_count), format_size_bytes(cat.size_bytes))
            ):
                self.cats_table.setItem(r, c, QtWidgets.QTableWidgetItem(val))


class CollectionImportDialog(QtWidgets.QDialog):
    """Modal dialog to preview and import a shareable `.llamapack` mod collection."""

    def __init__(
        self,
        controller: LlamaPkgController,
        src_path: Path,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.src_path = src_path
        self._on_changed = on_changed
        self.plan = controller.preview_collection_import(src_path)
        coll = self.plan.collection

        self.setWindowTitle(f"Mod Collection: {coll.title} — {__app_name__}")
        self.resize(840, 520)
        set_qt_a11y(
            self,
            name="Import Shareable Mod Collection",
            description="Preview a creator-friendly .llamapack mod collection, apply curated metadata, and open missing creator links",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        meta_bits = [f"{coll.title} ({len(self.plan.items)} mod(s))"]
        if coll.author:
            meta_bits.append(f"by {coll.author}")
        if coll.game_version:
            meta_bits.append(f"Patch {coll.game_version}")
        if coll.tags:
            meta_bits.append(f"Tags: {', '.join(coll.tags)}")
        hdr_lbl = QtWidgets.QLabel("  ·  ".join(meta_bits))
        hdr_lbl.setObjectName("BannerTitle")
        hdr_lbl.setWordWrap(True)
        root.addWidget(hdr_lbl)

        self.summary_label = QtWidgets.QLabel(
            f"{self.plan.installed_count} already installed  ·  "
            f"{self.plan.auto_installable_count} CurseForge  ·  "
            f"{self.plan.manual_link_count} creator download link(s)  ·  "
            f"{self.plan.local_only_count} local-only"
        )
        self.summary_label.setObjectName("BannerSubtitle")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        self.table = QtWidgets.QTableWidget(len(self.plan.items), 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(["Status", "Mod", "Categories", "Provider", "Detail"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        thdr = self.table.horizontalHeader()
        thdr.setHighlightSections(False)
        thdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Stretch)
        set_qt_a11y(
            self.table,
            name="Mod collection items table",
            description="Mods included in this .llamapack collection with installation status and creator links",
        )
        for r, entry in enumerate(self.plan.items):
            status_lbl = {
                "installed": "Installed",
                "auto_installable": "CurseForge",
                "manual_link": "Creator Link",
                "local_only": "Local Only",
            }.get(entry.status, entry.status)
            vals = [
                status_lbl,
                f"{entry.item.name} ({entry.item.slug})",
                ", ".join(entry.item.categories) or "-",
                entry.item.source_provider,
                entry.detail,
            ]
            for c, val in enumerate(vals):
                cell = QtWidgets.QTableWidgetItem(val)
                if c == 0:
                    col = (
                        PALETTE["emerald_light"]
                        if entry.status == "installed"
                        else (PALETTE["sky"] if entry.open_url else PALETTE["text_muted"])
                    )
                    cell.setForeground(QtGui.QColor(col))
                self.table.setItem(r, c, cell)
        root.addWidget(self.table, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_apply_meta = _make_btn(
            "Apply Curated Metadata",
            "check",
            variant="primary",
            description="Apply collection categories, priorities, notes, dependencies, and alternate links to matching installed mods",
        )
        self.btn_apply_meta.clicked.connect(self._on_apply_metadata)
        self.btn_apply_meta.setEnabled(self.plan.installed_count > 0)
        bar.addWidget(self.btn_apply_meta)

        self.btn_open_links = _make_btn(
            "Open Missing Creator Links",
            "open",
            description="Open browser tabs for missing mods in this collection so you can download directly from creators",
        )
        self.btn_open_links.clicked.connect(self._on_open_links)
        self.btn_open_links.setEnabled(
            any(e.status in {"auto_installable", "manual_link"} and e.open_url for e in self.plan.items)
        )
        bar.addWidget(self.btn_open_links)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Mod Collection import dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

    def _on_apply_metadata(self) -> None:
        updated = self.controller.apply_collection_metadata(self.plan.collection)
        if self._on_changed is not None:
            self._on_changed()
        self.summary_label.setText(
            f"Applied curated metadata to {len(updated)} installed mod(s)."
            if updated
            else "All matching installed mods already have this collection's metadata."
        )

    def _on_open_links(self) -> None:
        opened = 0
        for entry in self.plan.items:
            if entry.status in {"auto_installable", "manual_link"} and entry.open_url:
                ok, _ = self.controller.open_url(entry.open_url)
                if ok:
                    opened += 1
        self.summary_label.setText(f"Opened {opened} creator download link(s) in your browser.")


class AdoptModsDialog(QtWidgets.QDialog):
    """Interactive dry-run preview & grouping dialog for adopting unmanaged Mods/ items."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_adopted: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_adopted = on_adopted
        self.last_report: Any = None

        self.setWindowTitle(f"Adopt Existing Mods — {__app_name__}")
        self.resize(820, 540)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        # Options card
        opts_box = QtWidgets.QGroupBox("Adoption Options")
        opts_form = QtWidgets.QFormLayout(opts_box)
        opts_form.setSpacing(8)

        self.group_loose_input = QtWidgets.QLineEdit()
        self.group_loose_input.setPlaceholderText(
            "Optional slug to bundle loose top-level CC (e.g. loose-cc); blank keeps separate"
        )
        opts_form.addRow("Group Loose CC As:", self.group_loose_input)

        self.categories_input = QtWidgets.QLineEdit()
        self.categories_input.setPlaceholderText(
            "Optional default categories (comma-separated, e.g. cas, build-buy)"
        )
        opts_form.addRow("Default Categories:", self.categories_input)

        flat_row = QtWidgets.QHBoxLayout()
        self.flat_checkbox = QtWidgets.QCheckBox(
            "Keep files flat directly inside Mods/ (--flat)"
        )
        flat_row.addWidget(self.flat_checkbox, 1)
        btn_preview = _make_btn(
            "Refresh Preview",
            "search",
            description="Re-scan Mods/ and preview how unmanaged files will be grouped and adopted",
            shortcut="F5",
        )
        btn_preview.setShortcut(QtGui.QKeySequence("F5"))
        btn_preview.clicked.connect(self.run_preview)
        flat_row.addWidget(btn_preview)
        opts_form.addRow("", flat_row)
        root.addWidget(opts_box)

        # Preview table
        self.preview_table = QtWidgets.QTableWidget(0, 4)
        self.preview_table.setItemDelegate(_NoFocusDelegate(self.preview_table))
        self.preview_table.setAlternatingRowColors(True)
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.verticalHeader().setDefaultSectionSize(32)
        self.preview_table.setHorizontalHeaderLabels(
            ["Action", "Package / Path", "Files", "Details / Warnings"]
        )
        self.preview_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.preview_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.preview_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.preview_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.preview_table, 1)

        self.feedback_label = QtWidgets.QLabel("")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Adopt Existing Mods dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)

        self.btn_adopt = _make_btn(
            "Adopt Mod(s)",
            "adopt",
            variant="primary",
            description="Move previewed unmanaged files into LlamaPkg staging and manage them via symlinks",
        )
        self.btn_adopt.clicked.connect(self.run_adopt)
        bar.addWidget(self.btn_adopt)
        root.addLayout(bar)

        self.run_preview()

    def _populate_report(self, rep: Any) -> None:
        self.last_report = rep
        total_rows = len(rep.adopted) + len(rep.skipped)
        self.preview_table.setRowCount(total_rows)

        row_idx = 0
        for cand in rep.adopted:
            act = "Adopted" if not rep.dry_run else "Adopt"
            act_item = QtWidgets.QTableWidgetItem(act)
            act_item.setForeground(QtGui.QColor(PALETTE["emerald_light"]))
            name_item = QtWidgets.QTableWidgetItem(f"{cand.display_name} ({cand.slug})")
            files_item = QtWidgets.QTableWidgetItem(
                f"{cand.file_count} ({cand.package_count}p/{cand.script_count}s)"
            )
            notes: list[str] = []
            if cand.hoisted_scripts:
                notes.append(f"hoists {len(cand.hoisted_scripts)} deep .ts4script(s)")
            notes.extend(cand.warnings)
            if not notes:
                notes.append(", ".join(cand.source_paths[:3]))
            det_item = QtWidgets.QTableWidgetItem("; ".join(notes))
            det_item.setForeground(
                QtGui.QColor(PALETTE["amber_light"] if cand.warnings else PALETTE["text_secondary"])
            )
            for c, cell in enumerate((act_item, name_item, files_item, det_item)):
                self.preview_table.setItem(row_idx, c, cell)
            row_idx += 1

        for sk in rep.skipped:
            act_item = QtWidgets.QTableWidgetItem("Skipped")
            act_item.setForeground(QtGui.QColor(PALETTE["amber_light"]))
            name_item = QtWidgets.QTableWidgetItem(sk.rel_path)
            files_item = QtWidgets.QTableWidgetItem("-")
            det_item = QtWidgets.QTableWidgetItem(sk.reason)
            det_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            for c, cell in enumerate((act_item, name_item, files_item, det_item)):
                self.preview_table.setItem(row_idx, c, cell)
            row_idx += 1

        total_files = sum(c.file_count for c in rep.adopted)
        if rep.dry_run:
            self.btn_adopt.setEnabled(bool(rep.adopted))
            self.btn_adopt.setText(f"Adopt {len(rep.adopted)} Mod(s)")
            if not rep.adopted and not rep.skipped:
                self.feedback_label.setText(
                    "Everything in Mods/ is already managed by LlamaPkg (no unmanaged mods found)."
                )
            else:
                self.feedback_label.setText(
                    f"Dry-run preview: {len(rep.adopted)} mod(s) ({total_files} file(s)) ready to adopt, "
                    f"{len(rep.skipped)} skipped."
                )
        else:
            self.btn_adopt.setEnabled(False)
            self.btn_adopt.setText("Adopted")
            err_note = f", {len(rep.errors)} error(s)" if rep.errors else ""
            self.feedback_label.setText(
                f"Adopted {len(rep.adopted)} mod(s) ({total_files} file(s)), "
                f"{len(rep.skipped)} skipped{err_note}."
            )

    def run_preview(self) -> None:
        try:
            rep = self.controller.adopt(
                dry_run=True,
                group_loose=self.group_loose_input.text(),
                categories=self.categories_input.text(),
                flat=self.flat_checkbox.isChecked(),
            )
            self._populate_report(rep)
        except Exception as exc:
            self.feedback_label.setText(f"Error: {exc}")
            self.btn_adopt.setEnabled(False)

    def run_adopt(self) -> None:
        try:
            rep = self.controller.adopt(
                dry_run=False,
                group_loose=self.group_loose_input.text(),
                categories=self.categories_input.text(),
                flat=self.flat_checkbox.isChecked(),
            )
            self._populate_report(rep)
            if self._on_adopted is not None:
                self._on_adopted()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class BisectStartDialog(QtWidgets.QDialog):
    """Modal dialog to choose keep categories and pinned mods before starting a 50/50 bisect."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.result_action: Any = None
        self._enabled_mods = controller.db.list_mods(enabled=True)

        self.setWindowTitle(f"Start 50/50 Bisect — {__app_name__}")
        self.resize(620, 520)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        # Keep categories section
        cat_box = QtWidgets.QGroupBox("Keep Categories Enabled (--keep-category)")
        cat_grid = QtWidgets.QGridLayout(cat_box)
        cat_grid.setHorizontalSpacing(12)
        cat_grid.setVerticalSpacing(6)
        self.category_checkboxes: dict[str, QtWidgets.QCheckBox] = {}
        for idx, cat_name in enumerate(controller.category_options()):
            cb = QtWidgets.QCheckBox(cat_name)
            cb.setChecked(cat_name == "library")
            cb.toggled.connect(self._update_summary)
            self.category_checkboxes[cat_name] = cb
            cat_grid.addWidget(cb, idx // 4, idx % 4)
        root.addWidget(cat_box)

        # Pin specific mods section
        mods_box = QtWidgets.QGroupBox(
            f"Pin Specific Enabled Mods (--keep) — {len(self._enabled_mods)} enabled"
        )
        mods_layout = QtWidgets.QVBoxLayout(mods_box)
        self.mods_list = QtWidgets.QListWidget()
        self.mods_list.setItemDelegate(_NoFocusDelegate(self.mods_list))
        for mod in self._enabled_mods:
            cats = f" [{', '.join(mod.categories)}]" if mod.categories else ""
            item = QtWidgets.QListWidgetItem(f"{mod.name} ({mod.slug}){cats}")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, mod.slug)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.CheckState.Unchecked)
            self.mods_list.addItem(item)
        self.mods_list.itemChanged.connect(self._update_summary)
        mods_layout.addWidget(self.mods_list, 1)
        root.addWidget(mods_box, 1)

        self.clear_cache_checkbox = QtWidgets.QCheckBox(
            "Automatically clear localthumbcache.package between bisect steps"
        )
        self.clear_cache_checkbox.setChecked(True)
        root.addWidget(self.clear_cache_checkbox)

        self.summary_label = QtWidgets.QLabel("")
        self.summary_label.setObjectName("BannerSubtitle")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        bar = QtWidgets.QHBoxLayout()
        bar.addStretch(1)
        btn_cancel = _make_plain_btn(
            "Cancel",
            description="Cancel and close the 50/50 bisect setup dialog",
            shortcut="Esc",
        )
        btn_cancel.clicked.connect(self.reject)
        bar.addWidget(btn_cancel)

        self.btn_start = _make_btn(
            "Start 50/50 Bisect",
            "bisect",
            variant="primary",
            description="Begin binary-search troubleshooting by disabling half of your non-pinned mods",
        )
        self.btn_start.clicked.connect(self._on_start)
        bar.addWidget(self.btn_start)
        root.addLayout(bar)

        self._update_summary()

    def selected_keep_categories(self) -> list[str]:
        return [c for c, cb in self.category_checkboxes.items() if cb.isChecked()]

    def selected_keep_slugs(self) -> list[str]:
        slugs: list[str] = []
        for idx in range(self.mods_list.count()):
            item = self.mods_list.item(idx)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                slugs.append(str(item.data(QtCore.Qt.ItemDataRole.UserRole)))
        return slugs

    def _update_summary(self) -> None:
        keep_cats = set(self.selected_keep_categories())
        keep_slugs = set(self.selected_keep_slugs())
        kept = [
            m.slug
            for m in self._enabled_mods
            if m.slug in keep_slugs or any(c in keep_cats for c in m.categories)
        ]
        suspects = len(self._enabled_mods) - len(kept)
        self.btn_start.setEnabled(suspects >= 2)
        if suspects < 2:
            self.summary_label.setText(
                f"Keeping {len(kept)} mod(s) enabled leaves {suspects} suspect(s) — need at least 2 suspects to bisect."
            )
        else:
            self.summary_label.setText(
                f"Will keep {len(kept)} mod(s) enabled and bisect across {suspects} suspect mod(s)."
            )

    def _on_start(self) -> None:
        try:
            self.result_action = self.controller.bisect_start(
                keep=self.selected_keep_slugs() or None,
                keep_categories=self.selected_keep_categories() or None,
                clear_cache=self.clear_cache_checkbox.isChecked(),
            )
            self.accept()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class TrashDialog(QtWidgets.QDialog):
    """Modal Trash & Recovery dialog for restoring or permanently deleting trashed mods/Tray items."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._items: list[Any] = []

        self.setWindowTitle(f"Trash & Recovery — {__app_name__}")
        self.resize(820, 480)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Kind", "Name (Slug)", "Version / Mode", "Files / Size", "Deleted"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_restore = _make_btn(
            "Restore Selected",
            "adopt",
            variant="primary",
            description="Restore the selected mod, Tray item, or file back out of Trash",
        )
        self.btn_restore.clicked.connect(self.restore_selected)
        bar.addWidget(self.btn_restore)

        self.btn_purge = _make_btn(
            "Delete Permanently",
            "trash",
            variant="danger",
            description="Permanently delete the selected Trash item from disk (cannot be undone)",
        )
        self.btn_purge.clicked.connect(self.purge_selected)
        bar.addWidget(self.btn_purge)

        self.btn_empty = _make_btn(
            "Empty Trash",
            "warning",
            variant="danger",
            description="Permanently delete all items currently in Trash to reclaim disk space",
        )
        self.btn_empty.clicked.connect(self._on_empty_trash)
        bar.addWidget(self.btn_empty)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Trash and Recovery dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self.refresh()

    def refresh(self) -> None:
        items = self.controller.list_trash_items()
        self._items = items
        self.table.setRowCount(len(items))
        total_bytes = 0
        for r, item in enumerate(items):
            total_bytes += item.size_bytes
            kind_cell = QtWidgets.QTableWidgetItem(item.kind.upper())
            kind_cell.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if item.kind == "mod" else PALETTE["amber_light"])
            )
            name_cell = QtWidgets.QTableWidgetItem(f"{item.name} ({item.slug})")
            name_cell.setData(QtCore.Qt.ItemDataRole.UserRole, item.trash_id)
            ver_cell = QtWidgets.QTableWidgetItem(item.version)
            ver_cell.setForeground(QtGui.QColor(PALETTE["sky"]))
            sz_cell = QtWidgets.QTableWidgetItem(
                f"{item.file_count} file(s) · {format_size_bytes(item.size_bytes)}"
            )
            dt_cell = QtWidgets.QTableWidgetItem(item.deleted_at[:19].replace("T", " "))
            dt_cell.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            for c, cell in enumerate((kind_cell, name_cell, ver_cell, sz_cell, dt_cell)):
                self.table.setItem(r, c, cell)

        has_items = bool(items)
        self.btn_restore.setEnabled(has_items)
        self.btn_purge.setEnabled(has_items)
        self.btn_empty.setEnabled(has_items)
        if not items:
            self.feedback_label.setText("Trash is empty.")
        else:
            self.feedback_label.setText(
                f"{len(items)} recoverable item(s) in Trash ({format_size_bytes(total_bytes)} total)."
            )

    def _selected_trash_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 1)
        return str(cell.data(QtCore.Qt.ItemDataRole.UserRole)) if cell else None

    def restore_selected(self) -> None:
        tid = self._selected_trash_id()
        if not tid:
            self.feedback_label.setText("Select an item to restore first.")
            return
        try:
            rec = self.controller.restore_trash_item(tid)
            self.refresh()
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(f"Restored {rec.kind} '{rec.slug}' ({rec.file_count} file(s)).")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def purge_selected(self) -> None:
        tid = self._selected_trash_id()
        if not tid:
            self.feedback_label.setText("Select an item to permanently delete first.")
            return
        try:
            rec = self.controller.purge_trash_item(tid)
            self.refresh()
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(f"Permanently deleted '{rec.slug}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def _on_empty_trash(self) -> None:
        if not self._items:
            return
        ans = QtWidgets.QMessageBox.question(
            self,
            "Empty Trash",
            f"Permanently delete all {len(self._items)} item(s) in Trash? This cannot be undone.",
        )
        if ans != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        cnt, freed = self.controller.empty_trash()
        self.refresh()
        if self._on_changed is not None:
            self._on_changed()
        self.feedback_label.setText(
            f"Emptied Trash: permanently deleted {cnt} item(s) ({format_size_bytes(freed)} freed)."
        )


class TrayInfoDialog(QtWidgets.QDialog):
    """Modal Tray Item Inspector showing preview photo, metadata, and live Tray/ file status."""

    def __init__(
        self,
        controller: LlamaPkgController,
        slug: str,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.inspection = controller.inspect_tray_item(slug)
        item = self.inspection.item

        self.setWindowTitle(f"Tray Info — {item.name}")
        self.resize(800, 540)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        # Top banner: preview photo + metadata card
        meta_box = QtWidgets.QGroupBox("Tray Item Details")
        meta_outer = QtWidgets.QHBoxLayout(meta_box)
        meta_outer.setSpacing(14)

        preview_lbl = QtWidgets.QLabel()
        preview_lbl.setObjectName("ModCardCover")
        preview_lbl.setFixedSize(190, 140)
        preview_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pix_ok = False
        if self.inspection.cover_path is not None and self.inspection.cover_path.is_file():
            pix = QtGui.QPixmap(str(self.inspection.cover_path))
            if not pix.isNull():
                preview_lbl.setPixmap(
                    pix.scaled(
                        186,
                        136,
                        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation,
                    )
                )
                pix_ok = True
        if not pix_ok:
            preview_lbl.setPixmap(make_qt_icon("tray", QtGui).pixmap(54, 54))
        meta_outer.addWidget(preview_lbl, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        meta_form = QtWidgets.QFormLayout()
        meta_form.setSpacing(6)

        def _sel(text: str, *, color: str | None = None) -> QtWidgets.QLabel:
            lbl = QtWidgets.QLabel(text)
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            if color:
                lbl.setStyleSheet(f"color: {color};")
            return lbl

        size_txt = format_size_bytes(self.inspection.total_size_bytes)
        meta_form.addRow("Name / Slug:", _sel(f"{item.name}  ({item.slug})"))
        meta_form.addRow(
            "Type / Mode:",
            _sel(
                f"{self.inspection.kind}  ·  {item.deploy_mode}  ·  {len(self.inspection.files)} file(s) ({size_txt})",
                color=PALETTE["emerald_light"] if item.deploy_mode == "in-game" else PALETTE["sky"],
            ),
        )
        if self.inspection.creator:
            meta_form.addRow("Creator:", _sel(self.inspection.creator, color=PALETTE["sky"]))
        if self.inspection.description:
            meta_form.addRow("Description:", _sel(self.inspection.description, color=PALETTE["text_secondary"]))
        if item.has_companion_mods:
            meta_form.addRow(
                "Companion CC:",
                _sel("Archive also includes .package/.ts4script custom content", color=PALETTE["amber_light"]),
            )
        meta_form.addRow(
            "Tray Folder:",
            _sel(str(self.inspection.tray_dir or "(not detected)"), color=PALETTE["text_secondary"]),
        )
        if self.inspection.staging_dir is not None:
            meta_form.addRow(
                "Staging Folder:",
                _sel(str(self.inspection.staging_dir), color=PALETTE["text_secondary"]),
            )
        meta_form.addRow(
            "Installed:",
            _sel(item.installed_at[:19].replace("T", " ") + " UTC", color=PALETTE["text_secondary"]),
        )
        meta_outer.addLayout(meta_form, 1)
        root.addWidget(meta_box)

        # Files table
        files_box = QtWidgets.QGroupBox(f"Tray Files ({len(self.inspection.files)})")
        files_layout = QtWidgets.QVBoxLayout(files_box)

        self.files_table = QtWidgets.QTableWidget(len(self.inspection.files), 4)
        self.files_table.setItemDelegate(_NoFocusDelegate(self.files_table))
        self.files_table.setAlternatingRowColors(True)
        self.files_table.setWordWrap(False)
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.verticalHeader().setDefaultSectionSize(30)
        self.files_table.setHorizontalHeaderLabels(["Type", "Filename", "Size", "Status"])
        self.files_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.files_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.files_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.files_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)

        for r, entry in enumerate(self.inspection.files):
            ext_cell = QtWidgets.QTableWidgetItem(entry.file_ext)
            ext_cell.setForeground(
                QtGui.QColor(
                    PALETTE["amber_light"]
                    if entry.file_ext in {"bpi", "hhi", "sgi", "rmi"}
                    else PALETTE["sky"]
                )
            )
            name_cell = QtWidgets.QTableWidgetItem(entry.filename)
            sz_cell = QtWidgets.QTableWidgetItem(format_size_bytes(entry.size_bytes))
            st_cell = QtWidgets.QTableWidgetItem(entry.status_label)
            st_col = (
                PALETTE["emerald_light"]
                if entry.deployed_exists
                else (PALETTE["text_secondary"] if entry.staged_exists else PALETTE["coral"])
            )
            st_cell.setForeground(QtGui.QColor(st_col))
            for c, cell in enumerate((ext_cell, name_cell, sz_cell, st_cell)):
                self.files_table.setItem(r, c, cell)

        files_layout.addWidget(self.files_table, 1)
        root.addWidget(files_box, 1)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        btn_open_dir = _make_btn(
            "Open Tray Folder",
            "folder",
            description="Open The Sims 4 Tray folder in your default file manager",
        )
        btn_open_dir.clicked.connect(self._on_open_tray)
        bar.addWidget(btn_open_dir)

        btn_cc_exp = _make_btn(
            "Inspect CC && Export...",
            "conflicts",
            variant="primary",
            description="Scan Mods/ for Custom Content .package files used by this Tray item and export a shareable ZIP",
        )
        btn_cc_exp.clicked.connect(self._on_inspect_cc)
        bar.addWidget(btn_cc_exp)
        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Tray Item Inspector dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

    def _on_open_tray(self) -> None:
        ok, msg = self.controller.open_tray_folder()
        if not ok:
            QtWidgets.QMessageBox.warning(self, __app_name__, msg)

    def _on_inspect_cc(self) -> None:
        dlg = TrayCCInspectorDialog(
            self.controller,
            self.inspection.item.slug,
            self,
            auto_scan=True,
        )
        dlg.exec()


class TrayCCInspectorDialog(QtWidgets.QDialog):
    """Sims 4 Tray Importer-style dialog: inspect CC used by a Tray item, export ZIP, or trash broken CC."""

    def __init__(
        self,
        controller: LlamaPkgController,
        tray_slug: str,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.tray_slug = tray_slug
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._matched_cc: list[Any] = []
        self.last_report: Any = None

        self.setWindowTitle(f"Tray CC Inspector & Exporter — {tray_slug} — {__app_name__}")
        self.resize(900, 580)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(10)
        self.include_disabled_cb = QtWidgets.QCheckBox("Also match disabled staged mods")
        opts.addWidget(self.include_disabled_cb)
        opts.addStretch(1)

        self.btn_scan = _make_btn(
            "Scan Used CC",
            "search",
            variant="primary",
            description="Cross-reference this Tray item's resource IDs against all installed .package files in Mods/",
        )
        self.btn_scan.clicked.connect(self._on_scan)
        opts.addWidget(self.btn_scan)
        root.addLayout(opts)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setHorizontalHeaderLabels(
            ["Select", "CC .package File", "Owning Mod", "Matched Resources", "Size"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Scan to discover all Custom Content .package files used by this Household, Lot, or Room."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_export_zip = _make_btn(
            "Export Tray + Selected CC (.zip)...",
            "downloads",
            variant="primary",
            description="Export the Tray files and all checked Custom Content .package files into a shareable ZIP archive",
        )
        self.btn_export_zip.clicked.connect(self._on_export_prompt)
        bar.addWidget(self.btn_export_zip)

        self.btn_trash_cc = _make_btn(
            "Trash Selected CC",
            "trash",
            variant="danger",
            description="Move checked Custom Content mod(s) or file(s) to recoverable Trash (great for removing broken CAS CC)",
        )
        self.btn_trash_cc.clicked.connect(self.trash_selected_cc)
        bar.addWidget(self.btn_trash_cc)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Tray CC Inspector & Exporter dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_scan:
            self._on_scan()

    def selected_cc_items(self) -> list[Any]:
        chosen: list[Any] = []
        for r, item in enumerate(self._matched_cc):
            chk = self.table.item(r, 0)
            if chk is not None and chk.checkState() == QtCore.Qt.CheckState.Checked:
                chosen.append(item)
        return chosen

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self._matched_cc = list(report.matched_cc)
        self.table.setRowCount(len(self._matched_cc))
        for r, cc in enumerate(self._matched_cc):
            chk = QtWidgets.QTableWidgetItem()
            chk.setFlags(
                QtCore.Qt.ItemFlag.ItemIsEnabled
                | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                | QtCore.Qt.ItemFlag.ItemIsSelectable
            )
            chk.setCheckState(QtCore.Qt.CheckState.Checked)
            p_item = QtWidgets.QTableWidgetItem(cc.rel_path)
            o_item = QtWidgets.QTableWidgetItem(cc.owner_slug or "(unmanaged)")
            bd = ", ".join(f"{cnt}x {t}" for t, cnt in cc.type_breakdown.items())
            r_item = QtWidgets.QTableWidgetItem(bd or str(cc.matched_resource_count))
            s_item = QtWidgets.QTableWidgetItem(format_size_bytes(cc.size_bytes))
            for c, cell in enumerate((chk, p_item, o_item, r_item, s_item)):
                self.table.setItem(r, c, cell)
        self.feedback_label.setText(
            f"{report.item.name} ({report.kind}): matched {len(self._matched_cc)} CC .package file(s) "
            f"({format_size_bytes(report.total_cc_bytes)}) across {report.scanned_mod_packages} scanned package(s)."
        )

    def _on_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.feedback_label.setText("Scanning Tray files and cross-referencing Mods/ DBPF indexes...")
        inc = self.include_disabled_cb.isChecked()
        worker = _WorkerThread(
            lambda: self.controller.inspect_tray_cc(self.tray_slug, include_disabled=inc),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_report(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def export_to_path(self, dest_zip: Path) -> Any:
        chosen = self.selected_cc_items()
        res = self.controller.export_tray_with_cc(
            self.tray_slug,
            dest_zip,
            include_cc=bool(chosen),
            selected_cc_paths=[c.rel_path for c in chosen],
            include_disabled=self.include_disabled_cb.isChecked(),
        )
        self.feedback_label.setText(
            f"Exported {len(res.tray_files_exported)} Tray file(s) & "
            f"{len(res.cc_files_exported)} CC .package(s) -> {res.output_zip} "
            f"({format_size_bytes(res.total_size_bytes)})."
        )
        return res

    def _on_export_prompt(self) -> None:
        default_path = str(Path.home() / f"{self.tray_slug}-tray-export.zip")
        chosen_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Tray + Custom Content (.zip)",
            default_path,
            "ZIP Archives (*.zip);;All Files (*)",
        )
        if not chosen_path:
            return
        try:
            self.export_to_path(Path(chosen_path))
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def trash_selected_cc(self) -> None:
        chosen = self.selected_cc_items()
        if not chosen:
            self.feedback_label.setText("Check at least one CC .package row to move to Trash.")
            return
        try:
            mods_tr, files_tr = self.controller.trash_matched_tray_cc(chosen)
            if self._on_changed is not None:
                self._on_changed()
            fresh = self.controller.inspect_tray_cc(
                self.tray_slug, include_disabled=self.include_disabled_cb.isChecked()
            )
            self.populate_report(fresh)
            self.feedback_label.setText(
                f"Moved {len(mods_tr)} mod(s) & {len(files_tr)} unmanaged file(s) to recoverable Trash."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class CurseForgeMatchDialog(QtWidgets.QDialog):
    """Modal fingerprint scanner to auto-match local/adopted mods against CurseForge."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_matched: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_matched = on_matched
        self._workers: list[_WorkerThread] = []
        self.last_report: Any = None

        self.setWindowTitle(f"Auto-Match CurseForge — {__app_name__}")
        self.resize(860, 520)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(10)
        self.include_linked_cb = QtWidgets.QCheckBox(
            "Also re-scan mods already linked to a remote provider"
        )
        opts.addWidget(self.include_linked_cb)
        self.apply_cats_cb = QtWidgets.QCheckBox("Auto-fill empty categories")
        self.apply_cats_cb.setChecked(True)
        opts.addWidget(self.apply_cats_cb)
        opts.addStretch(1)
        self.btn_scan = _make_btn(
            "Scan && Preview",
            "search",
            description="Fingerprint local mod files and preview matching CurseForge projects",
            shortcut="F5",
        )
        self.btn_scan.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan.clicked.connect(lambda: self._run_scan(dry_run=True))
        opts.addWidget(self.btn_scan)
        root.addLayout(opts)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Local Mod", "CurseForge Match", "Matched Version", "Latest Status", "Action"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Click 'Scan & Preview' to hash local/adopted mods and look up exact CurseForge matches."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Auto-Match CurseForge dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)

        self.btn_apply = _make_btn(
            "Link Matched Mod(s)",
            "check",
            variant="primary",
            description="Link all matched local mods to their CurseForge project IDs for update tracking",
        )
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(lambda: self._run_scan(dry_run=False))
        bar.addWidget(self.btn_apply)
        root.addLayout(bar)

        if auto_scan:
            self._run_scan(dry_run=True)

    def _set_busy(self, busy: bool) -> None:
        self.btn_scan.setEnabled(not busy)
        if busy:
            self.btn_apply.setEnabled(False)

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self.table.setRowCount(len(report.matched))
        for r, item in enumerate(report.matched):
            loc_cell = QtWidgets.QTableWidgetItem(f"{item.local_name} ({item.slug})")
            cf_cell = QtWidgets.QTableWidgetItem(f"{item.remote_name} (ID {item.remote_mod_id})")
            cf_cell.setForeground(QtGui.QColor(PALETTE["sky"]))
            ver_cell = QtWidgets.QTableWidgetItem(item.matched_version)
            if item.update_available and item.latest_version:
                upd_cell = QtWidgets.QTableWidgetItem(f"Update: {item.latest_version}")
                upd_cell.setForeground(QtGui.QColor(PALETTE["amber_light"]))
            else:
                upd_cell = QtWidgets.QTableWidgetItem("Up to date")
                upd_cell.setForeground(QtGui.QColor(PALETTE["emerald_light"]))
            act_text = "Linked" if item.applied else "Will Link"
            act_cell = QtWidgets.QTableWidgetItem(act_text)
            act_cell.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if item.applied else PALETTE["sky"])
            )
            for c, cell in enumerate((loc_cell, cf_cell, ver_cell, upd_cell, act_cell)):
                self.table.setItem(r, c, cell)

        if report.dry_run:
            self.btn_apply.setEnabled(bool(report.matched))
            self.feedback_label.setText(
                f"Dry-run preview: scanned {report.scanned_mods} mod(s) ({report.scanned_files} file(s)) — "
                f"{len(report.matched)} CurseForge match(es), {len(report.unmatched_slugs)} unmatched, "
                f"{report.skipped_already_linked} already linked."
            )
        else:
            self.btn_apply.setEnabled(False)
            self.feedback_label.setText(
                f"Linked {len(report.matched)} mod(s) to CurseForge "
                f"({len(report.unmatched_slugs)} unmatched). You can now check Updates!"
            )

    def _run_scan(self, *, dry_run: bool) -> None:
        self._set_busy(True)
        self.feedback_label.setText(
            "Fingerprinting local mods and querying CurseForge..."
            if dry_run
            else "Linking matched mods to CurseForge..."
        )
        include_linked = self.include_linked_cb.isChecked()
        apply_cats = self.apply_cats_cb.isChecked()
        worker = _WorkerThread(
            lambda: self.controller.auto_match_curseforge(
                include_linked=include_linked,
                dry_run=dry_run,
                apply_categories=apply_cats,
            ),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self._set_busy(False)

        def _ok(report: Any) -> None:
            _cleanup()
            self.populate_report(report)
            if not dry_run and self._on_matched is not None:
                self._on_matched()

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()


class DuplicatesDialog(QtWidgets.QDialog):
    """Interactive Duplicate Finder (exact SHA-256 + same filename) with safe Trash cleanup."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self.last_report: Any = None
        self._row_entries: list[Any] = []

        self.setWindowTitle(f"Duplicate Finder — {__app_name__}")
        self.resize(900, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(10)
        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItems(["All Duplicates", "Exact Content Only", "Same Filename Only"])
        self.mode_combo.currentIndexChanged.connect(lambda _: self._rerender_current())
        opts.addWidget(self.mode_combo)

        self.include_disabled_cb = QtWidgets.QCheckBox("Include disabled staged mods")
        opts.addWidget(self.include_disabled_cb)
        opts.addStretch(1)

        self.btn_scan = _make_btn(
            "Rescan Duplicates",
            "search",
            description="Re-scan Mods/ for exact SHA-256 content duplicates and same-filename collisions",
            shortcut="F5",
        )
        self.btn_scan.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan.clicked.connect(self.run_scan)
        opts.addWidget(self.btn_scan)
        root.addLayout(opts)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Trash?", "Group", "Owner", "Relative Path", "Size", "Recommendation"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("Scanning Mods/ for duplicate files...")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_select_rec = _make_btn(
            "Select Recommended Exact Duplicates",
            "check",
            description="Check redundant exact duplicate copies while keeping one primary copy per group",
        )
        self.btn_select_rec.clicked.connect(self._select_recommended)
        bar.addWidget(self.btn_select_rec)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Duplicate Finder dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)

        self.btn_trash = _make_btn(
            "Move Selected to Trash",
            "trash",
            variant="danger",
            description="Safely move checked duplicate mods and files into recoverable Trash",
        )
        self.btn_trash.setEnabled(False)
        self.btn_trash.clicked.connect(self.trash_selected)
        bar.addWidget(self.btn_trash)
        root.addLayout(bar)

        if auto_scan:
            self.run_scan()

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self._rerender_current()

    def _rerender_current(self) -> None:
        report = self.last_report
        if report is None:
            return
        mode = self.mode_combo.currentText()
        if mode == "Exact Content Only":
            groups = list(report.exact_groups)
        elif mode == "Same Filename Only":
            groups = list(report.filename_groups)
        else:
            groups = report.all_groups()

        flat_rows: list[tuple[Any, Any]] = []
        for grp in groups:
            for entry in grp.entries:
                flat_rows.append((grp, entry))

        self._row_entries = [e for _, e in flat_rows]
        self.table.setRowCount(len(flat_rows))

        for r, (grp, entry) in enumerate(flat_rows):
            chk_item = QtWidgets.QTableWidgetItem()
            chk_item.setFlags(
                QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsEnabled
            )
            auto_check = grp.kind == "exact" and not entry.recommended_keep
            chk_item.setCheckState(
                QtCore.Qt.CheckState.Checked if auto_check else QtCore.Qt.CheckState.Unchecked
            )
            grp_lbl = f"EXACT #{grp.group_id.split('-')[-1]}" if grp.kind == "exact" else f"NAME #{grp.group_id.split('-')[-1]}"
            grp_item = QtWidgets.QTableWidgetItem(grp_lbl)
            grp_item.setForeground(
                QtGui.QColor(PALETTE["coral"] if grp.kind == "exact" else PALETTE["amber_light"])
            )
            owner_item = QtWidgets.QTableWidgetItem(entry.owner_slug or "(unmanaged)")
            owner_item.setForeground(
                QtGui.QColor(PALETTE["sky"] if entry.owner_slug else PALETTE["text_muted"])
            )
            path_item = QtWidgets.QTableWidgetItem(entry.rel_path)
            sz_item = QtWidgets.QTableWidgetItem(format_size_bytes(entry.size_bytes))
            rec_text = "Keep (primary)" if entry.recommended_keep else (
                "Trash duplicate" if grp.kind == "exact" else "Review version"
            )
            rec_item = QtWidgets.QTableWidgetItem(rec_text)
            rec_item.setForeground(
                QtGui.QColor(
                    PALETTE["emerald_light"]
                    if entry.recommended_keep
                    else (PALETTE["coral"] if grp.kind == "exact" else PALETTE["amber_light"])
                )
            )
            for c, cell in enumerate((chk_item, grp_item, owner_item, path_item, sz_item, rec_item)):
                self.table.setItem(r, c, cell)

        self.btn_trash.setEnabled(bool(flat_rows))
        self.feedback_label.setText(
            f"Scanned {report.scanned_files} mod file(s): "
            f"{len(report.exact_groups)} exact duplicate group(s) "
            f"({format_size_bytes(report.total_reclaimable_bytes)} reclaimable), "
            f"{len(report.filename_groups)} same-filename collision(s)."
        )

    def _select_recommended(self) -> None:
        if self.last_report is None:
            return
        for r in range(self.table.rowCount()):
            chk = self.table.item(r, 0)
            grp_cell = self.table.item(r, 1)
            entry = self._row_entries[r]
            if chk is not None and grp_cell is not None:
                is_exact = grp_cell.text().startswith("EXACT")
                chk.setCheckState(
                    QtCore.Qt.CheckState.Checked
                    if (is_exact and not entry.recommended_keep)
                    else QtCore.Qt.CheckState.Unchecked
                )

    def selected_entries(self) -> list[Any]:
        chosen: list[Any] = []
        for r in range(self.table.rowCount()):
            chk = self.table.item(r, 0)
            if chk is not None and chk.checkState() == QtCore.Qt.CheckState.Checked:
                chosen.append(self._row_entries[r])
        return chosen

    def run_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.btn_trash.setEnabled(False)
        self.feedback_label.setText("Scanning Mods/ for exact and same-filename duplicates...")
        inc_dis = self.include_disabled_cb.isChecked()
        worker = _WorkerThread(
            lambda: self.controller.scan_duplicates(include_disabled=inc_dis),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_report(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def trash_selected(self) -> None:
        chosen = self.selected_entries()
        if not chosen:
            self.feedback_label.setText("Check one or more duplicate rows to move to Trash first.")
            return
        try:
            res = self.controller.trash_duplicate_entries(chosen, permanent=False)
            if self._on_changed is not None:
                self._on_changed()
            # Re-scan synchronously so table immediately reflects remaining items.
            fresh = self.controller.scan_duplicates(
                include_disabled=self.include_disabled_cb.isChecked()
            )
            self.populate_report(fresh)
            skip_note = f" ({len(res.skipped)} skipped)" if res.skipped else ""
            self.feedback_label.setText(
                f"Moved {len(res.removed_mods)} mod(s) and {len(res.removed_unmanaged_files)} "
                f"unmanaged file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed){skip_note}."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class CasBatchFixerDialog(QtWidgets.QDialog):
    """Sims 4 Studio-lite CAS CC Batch Fixer & Swatch Inspector with automatic backups."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._report: Any = None
        self._fix_cbs: dict[str, QtWidgets.QCheckBox] = {}

        self.setWindowTitle(f"CAS CC Batch Fixer (Sims 4 Studio-lite) — {__app_name__}")
        self.resize(1000, 640)
        set_qt_a11y(
            self,
            name="CAS CC Batch Fixer",
            description="Inspect CAS CC flags, body types, ages, genders, and swatch colors, and apply safe backed-up batch fixes",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Pure-Python DBPF 2.1 / CASP batch fixer. Every fix patches fixed-size CASP flags losslessly "
            "and saves an automatic rollback backup before modifying any .package file."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        from llamapkg.cas_fixer import CAS_BATCH_FIXES

        fixes_box = QtWidgets.QGroupBox("Batch Fixes to Apply")
        fixes_grid = QtWidgets.QGridLayout(fixes_box)
        fixes_grid.setSpacing(6)
        for idx, spec in enumerate(CAS_BATCH_FIXES):
            cb = QtWidgets.QCheckBox(spec.title)
            cb.setToolTip(spec.description)
            cb.setChecked(spec.fix_id == "disallow_random")
            set_qt_a11y(cb, name=spec.title, description=spec.description)
            self._fix_cbs[spec.fix_id] = cb
            fixes_grid.addWidget(cb, idx // 2, idx % 2)
        root.addWidget(fixes_box)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.summary_label = QtWidgets.QLabel("Click 'Scan CAS CC' to inspect packages in Mods/.")
        self.summary_label.setObjectName("BannerSubtitle")
        top.addWidget(self.summary_label, 1)

        self.btn_scan = _make_btn(
            "Scan CAS CC",
            "search",
            description="Inspect all CAS .package files in Mods/ for flags, ages, genders, and swatch colors",
            shortcut="F5",
        )
        self.btn_scan.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan.clicked.connect(lambda: self.start_inspect())
        top.addWidget(self.btn_scan)
        root.addLayout(top)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setHorizontalHeaderLabels(
            ["Package", "Owner", "Body Type(s)", "CASPs / Random", "Ages & Genders", "Swatches"]
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 230)
        set_qt_a11y(
            self.table,
            name="CAS CC packages table",
            description="Detected CAS CC packages with body types, random-townie counts, ages, genders, and swatch hex colors",
        )
        root.addWidget(self.table, 1)

        # Backup rollback bar
        bak_row = QtWidgets.QHBoxLayout()
        bak_row.setSpacing(8)
        bak_lbl = QtWidgets.QLabel("Rollback Backup:")
        bak_lbl.setObjectName("BannerSubtitle")
        bak_row.addWidget(bak_lbl)

        self.backup_combo = QtWidgets.QComboBox()
        set_qt_a11y(
            self.backup_combo,
            name="Select CAS batch-fix backup to restore",
            description="Choose a saved timestamped backup created before a previous CAS batch fix",
        )
        bak_row.addWidget(self.backup_combo, 1)

        self.btn_restore = _make_btn(
            "Restore Backup",
            "update",
            description="Restore original .package files from the selected CAS batch-fix backup",
        )
        self.btn_restore.clicked.connect(self.restore_selected_backup)
        bak_row.addWidget(self.btn_restore)
        root.addLayout(bak_row)

        self.feedback_label = QtWidgets.QLabel("")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_preview = _make_btn(
            "Preview (Dry Run)",
            "search",
            description="Count how many CASP resources and .package files would be modified without changing any files",
        )
        self.btn_preview.clicked.connect(lambda: self.run_fixes(dry_run=True))
        bar.addWidget(self.btn_preview)

        self.btn_apply = _make_btn(
            "Apply Fixes (Auto-Backup)",
            "check",
            variant="primary",
            description="Save an automatic rollback backup and apply all checked CAS batch fixes to Mods/",
        )
        self.btn_apply.clicked.connect(lambda: self.run_fixes(dry_run=False))
        bar.addWidget(self.btn_apply)
        bar.addStretch(1)

        btn_close = _make_plain_btn(
            "Close",
            description="Close the CAS CC Batch Fixer dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self._refresh_backups()
        if auto_scan:
            self.start_inspect()

    def selected_fix_ids(self) -> list[str]:
        return [fid for fid, cb in self._fix_cbs.items() if cb.isChecked()]

    def _refresh_backups(self) -> None:
        backups = self.controller.list_cas_backups()
        self.backup_combo.clear()
        if not backups:
            self.backup_combo.addItem("(No CAS batch-fix backups yet)", None)
            self.btn_restore.setEnabled(False)
        else:
            for b in backups:
                fixes = ", ".join(b.fix_ids)
                label = f"{b.backup_id} ({b.file_count} file(s), {format_size_bytes(b.total_bytes)}) [{fixes}]"
                self.backup_combo.addItem(label, b.backup_id)
            self.btn_restore.setEnabled(True)

    def start_inspect(self, *, sync: bool = False) -> None:
        if sync:
            self._populate(self.controller.inspect_cas_cc())
            return
        self.btn_scan.setEnabled(False)
        self.summary_label.setText("Inspecting CAS .package files in Mods/...")
        worker = _WorkerThread(self.controller.inspect_cas_cc, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        worker.finished_ok.connect(lambda rep: (_cleanup(), self._populate(rep)))
        worker.failed.connect(lambda msg: (_cleanup(), self.feedback_label.setText(f"Error: {msg}")))
        worker.start()

    def _populate(self, rep: Any) -> None:
        self._report = rep
        self.table.setRowCount(len(rep.cas_packages))
        for r, pkg in enumerate(rep.cas_packages):
            pkg_item = QtWidgets.QTableWidgetItem(pkg.rel_path)
            pkg_item.setToolTip(str(pkg.abs_path))
            owner_item = QtWidgets.QTableWidgetItem(pkg.owner_slug or "unmanaged")
            bt_item = QtWidgets.QTableWidgetItem(", ".join(pkg.body_types[:3]) or "-")
            rand_item = QtWidgets.QTableWidgetItem(
                f"{pkg.casp_count} ({pkg.random_enabled_count} random)"
            )
            if pkg.random_enabled_count > 0:
                rand_item.setForeground(QtGui.QColor(PALETTE["amber_light"]))
            ag_txt = f"{'/'.join(pkg.genders) or '-'} · {', '.join(pkg.ages[:4]) or '-'}"
            ag_item = QtWidgets.QTableWidgetItem(ag_txt)
            sw_txt = " ".join(pkg.swatch_colors[:8]) if pkg.swatch_colors else "-"
            sw_item = QtWidgets.QTableWidgetItem(sw_txt)
            sw_item.setToolTip(sw_txt)
            for c, cell in enumerate((pkg_item, owner_item, bt_item, rand_item, ag_item, sw_item)):
                self.table.setItem(r, c, cell)
        self.summary_label.setText(
            f"Found {len(rep.cas_packages)} CAS .package file(s) ({rep.total_casps} CASP entries, "
            f"{rep.total_random_enabled} enabled for random townies) out of {rep.scanned_packages} scanned."
        )

    def run_fixes(self, *, dry_run: bool, sync: bool = False) -> Any:
        fix_ids = self.selected_fix_ids()
        if not fix_ids:
            self.feedback_label.setText("Check at least one batch fix above first.")
            return None

        def _work() -> Any:
            return self.controller.apply_cas_batch_fix(
                fix_ids, dry_run=dry_run, create_backup=not dry_run
            )

        def _done(rep: Any) -> Any:
            verb = "Dry run: would patch" if rep.dry_run else "Patched"
            bak_note = f" (backup: {rep.backup_id})" if rep.backup_id else ""
            msg = (
                f"{verb} {rep.total_modified_casps} CASP(s) across {len(rep.modified_packages)} "
                f".package file(s) ({rep.unchanged_packages} unchanged).{bak_note}"
            )
            self.feedback_label.setText(msg)
            parent = self.parent()
            if parent is not None and hasattr(parent, "statusBar"):
                parent.statusBar().showMessage(msg)
            if not rep.dry_run:
                self._refresh_backups()
                if self.on_changed is not None:
                    self.on_changed()
                self.start_inspect(sync=sync)
            return rep

        if sync:
            return _done(_work())

        self.btn_preview.setEnabled(False)
        self.btn_apply.setEnabled(False)
        self.feedback_label.setText(
            "Running dry-run preview..." if dry_run else "Backing up & applying CAS batch fixes..."
        )
        worker = _WorkerThread(_work, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_preview.setEnabled(True)
            self.btn_apply.setEnabled(True)

        worker.finished_ok.connect(lambda rep: (_cleanup(), _done(rep)))
        worker.failed.connect(lambda msg: (_cleanup(), self.feedback_label.setText(f"Error: {msg}")))
        worker.start()
        return None

    def restore_selected_backup(self, *, sync: bool = False) -> Any:
        bid = self.backup_combo.currentData()
        if not bid:
            return None
        try:
            res = self.controller.restore_cas_backup(str(bid))
            msg = f"Restored {len(res.restored_files)} .package file(s) from backup {res.backup_id}."
            self.feedback_label.setText(msg)
            parent = self.parent()
            if parent is not None and hasattr(parent, "statusBar"):
                parent.statusBar().showMessage(msg)
            if self.on_changed is not None:
                self.on_changed()
            self.start_inspect(sync=sync)
            return res
        except Exception as exc:
            self.feedback_label.setText(f"Restore error: {exc}")
            return None


class CompatCheckDialog(QtWidgets.QDialog):
    """Patch Compatibility Status Checker dialog (Community Broken-Mod JSON Feeds)."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_check: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._report: Any = None
        self._shown_matches: list[Any] = []

        self.setWindowTitle(f"Patch Compatibility Status Checker — {__app_name__}")
        self.resize(980, 600)
        set_qt_a11y(
            self,
            name="Patch Compatibility Status Checker",
            description="Cross-reference installed mods against community broken-mod compatibility JSON feeds",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Cross-reference your installed mods against a community compatibility JSON feed URL "
            "(such as a Scarlet's Realm-style broken-mod list) or a local .json file. "
            "Results are cached locally for instant badges on Mod cards, Doctor, and Patch Day Safe Mode."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.feed_input = QtWidgets.QLineEdit(", ".join(self.controller.config.compat.feed_urls))
        self.feed_input.setPlaceholderText(
            "https://.../compat-feed.json or local path (comma-separated for multiple feeds)"
        )
        set_qt_a11y(
            self.feed_input,
            name="Compatibility Feed URL or File",
            description="One or more http(s):// JSON feed URLs or local .json file paths",
        )
        top.addWidget(self.feed_input, 1)

        btn_browse = _make_btn(
            "Browse JSON...",
            "folder",
            description="Select a local community compatibility JSON file from disk",
        )
        btn_browse.clicked.connect(self._on_browse_json)
        top.addWidget(btn_browse)

        self.only_issues_cb = QtWidgets.QCheckBox("Only broken / needs update")
        set_qt_a11y(
            self.only_issues_cb,
            name="Show only compatibility issues",
            description="Filter the table to show only mods flagged BROKEN or UPDATE",
        )
        self.only_issues_cb.toggled.connect(lambda _: self._render_table())
        top.addWidget(self.only_issues_cb)

        self.btn_check = _make_btn(
            "Check Feed",
            "update",
            variant="primary",
            description="Fetch the compatibility feed(s), update the local cache, and refresh mod badges",
            shortcut="F5",
        )
        self.btn_check.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_check.clicked.connect(lambda: self.start_check(refresh=True))
        top.addWidget(self.btn_check)
        root.addLayout(top)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setHorizontalHeaderLabels(
            ["Status", "Mod", "State", "Installed / Fix", "Creator", "Notes"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 210)
        set_qt_a11y(
            self.table,
            name="Patch compatibility results table",
            description="Matched mods and their compatibility verdicts from the configured community feed",
        )
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Enter a compatibility JSON feed URL or browse a local .json file, then click 'Check Feed'."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_disable_broken = _make_btn(
            "Disable Broken Mods",
            "warning",
            variant="danger",
            description="Safely disable all enabled mods flagged BROKEN (plus transitive dependents)",
        )
        self.btn_disable_broken.setEnabled(False)
        self.btn_disable_broken.clicked.connect(self.disable_broken)
        bar.addWidget(self.btn_disable_broken)

        self.btn_open_link = _make_btn(
            "Open Feed / Mod Link",
            "open",
            description="Open the selected mod's creator or feed link in your browser",
        )
        self.btn_open_link.setEnabled(False)
        self.btn_open_link.clicked.connect(self._on_open_selected_link)
        bar.addWidget(self.btn_open_link)
        bar.addStretch(1)

        btn_close = _make_plain_btn(
            "Close",
            description="Close the Patch Compatibility Status Checker dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_check:
            has_feeds = bool(self.feed_input.text().strip())
            self.start_check(refresh=has_feeds)

    def _on_browse_json(self) -> None:
        path_str, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Community Compatibility JSON Feed",
            str(Path.home()),
            "JSON Feeds (*.json);;All Files (*)",
        )
        if path_str:
            self.feed_input.setText(path_str)
            self.start_check(refresh=True)

    def start_check(self, *, refresh: bool = True, sync: bool = False) -> None:
        raw_feeds = self.feed_input.text().strip()

        def _work() -> Any:
            return self.controller.check_compat(
                feed_urls=raw_feeds if (refresh and raw_feeds) else None,
                refresh=refresh,
            )

        if sync:
            self._populate(_work())
            return

        self.btn_check.setEnabled(False)
        self.btn_disable_broken.setEnabled(False)
        self.feedback_label.setText(
            "Fetching Patch Compatibility feed(s)..." if refresh else "Loading cached compatibility statuses..."
        )
        worker = _WorkerThread(_work, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_check.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self._populate(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def _populate(self, rep: Any) -> None:
        self._report = rep
        self._render_table()
        if self.on_changed is not None:
            self.on_changed()
        mode_lbl = "cached" if rep.from_cache else "live"
        gv_lbl = f" · patch {rep.feed_game_version}" if rep.feed_game_version else ""
        if rep.errors and rep.total_feed_entries == 0:
            msg = f"Error: {rep.errors[0]}"
        elif rep.total_feed_entries == 0:
            msg = "No compatibility feed loaded yet. Enter a feed URL or browse a local .json file."
        else:
            msg = (
                f"Checked ({mode_lbl}{gv_lbl}): {len(rep.matches)} matched of {rep.total_installed_mods} mod(s) — "
                f"{rep.broken_count} broken, {rep.needs_update_count} needs update, "
                f"{rep.updated_count} updated, {rep.compatible_count} compatible."
            )
            if rep.errors:
                msg += f" ({len(rep.errors)} feed error(s))"
        self.feedback_label.setText(msg)
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(msg)

    def _render_table(self) -> None:
        rep = self._report
        if rep is None:
            self._shown_matches = []
            self.table.setRowCount(0)
            self._sync_buttons()
            return
        only_issues = self.only_issues_cb.isChecked()
        shown = [
            m
            for m in rep.matches
            if (not only_issues or m.status in {"broken", "needs_update"})
        ]
        self._shown_matches = shown
        self.table.setRowCount(len(shown))
        color_map = {
            "broken": PALETTE["coral"],
            "needs_update": PALETTE["amber_light"],
            "updated": PALETTE["sky"],
            "compatible": PALETTE["emerald_light"],
            "unknown": PALETTE["text_muted"],
        }
        for r, m in enumerate(shown):
            st_item = QtWidgets.QTableWidgetItem(m.badge_label)
            st_item.setForeground(QtGui.QColor(color_map.get(m.status, PALETTE["text_secondary"])))
            mod_item = QtWidgets.QTableWidgetItem(f"{m.mod_name} ({m.mod_slug})")
            en_item = QtWidgets.QTableWidgetItem("ON" if m.mod_enabled else "OFF")
            en_item.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if m.mod_enabled else PALETTE["text_muted"])
            )
            ver_txt = f"{m.installed_version or '?'} → {m.fixed_version}" if m.fixed_version else (m.installed_version or "-")
            ver_item = QtWidgets.QTableWidgetItem(ver_txt)
            cr_item = QtWidgets.QTableWidgetItem(m.creator or "-")
            note_bits = [b for b in (m.version_note, m.notes) if b]
            note_txt = " · ".join(note_bits) or f"Matched by {m.matched_by}"
            note_item = QtWidgets.QTableWidgetItem(note_txt)
            note_item.setToolTip(note_txt)
            for c, cell in enumerate((st_item, mod_item, en_item, ver_item, cr_item, note_item)):
                self.table.setItem(r, c, cell)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_broken = self._report is not None and bool(self._report.enabled_broken_slugs)
        self.btn_disable_broken.setEnabled(has_broken)
        row = self.table.currentRow()
        has_link = 0 <= row < len(self._shown_matches) and bool(self._shown_matches[row].url)
        self.btn_open_link.setEnabled(has_link)

    def _on_open_selected_link(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._shown_matches) and self._shown_matches[row].url:
            _, msg = self.controller.open_url(self._shown_matches[row].url)
            self.feedback_label.setText(msg)

    def disable_broken(self, *, skip_confirm: bool = False) -> int:
        if self._report is None or not self._report.enabled_broken_slugs:
            return 0
        slugs = list(self._report.enabled_broken_slugs)
        if not skip_confirm:
            ans = QtWidgets.QMessageBox.question(
                self,
                "Disable Broken Mods",
                f"Safely disable {len(slugs)} enabled mod(s) flagged BROKEN "
                f"({', '.join(slugs[:6])}) plus any dependent mods?",
            )
            if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                return 0
        res = self.controller.disable_broken_compat_mods(slugs=slugs)
        if self.on_changed is not None:
            self.on_changed()
        self.start_check(refresh=False, sync=skip_confirm)
        msg = f"Disabled {len(res.succeeded)} broken mod(s)"
        if res.cascaded:
            msg += f" (+ {len(res.cascaded)} dependent(s))"
        msg += "."
        self.feedback_label.setText(msg)
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(msg)
        return len(res.succeeded)


class SecurityScanDialog(QtWidgets.QDialog):
    """3-Layer Mod Security Scanner dialog (Executables/Magic, .ts4script AST/Bytecode, ClamAV & VirusTotal)."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._report: Any = None
        self._target_path: Path | None = None

        self.setWindowTitle(f"3-Layer Mod Security Scanner — {__app_name__}")
        self.resize(960, 600)
        set_qt_a11y(
            self,
            name="3-Layer Mod Security Scanner",
            description="Scan Mods/ or any archive for executables, disguised binaries, malicious .ts4script code, ClamAV signatures, and VirusTotal hashes.",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Layer 1 detects executables, double-extensions & disguised PE/ELF/Mach-O headers. "
            "Layer 2 statically analyzes .ts4script Python AST & .pyc bytecode without executing code. "
            "Layer 3 optionally checks local ClamAV and VirusTotal SHA-256 hashes (never uploads files)."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        from llamapkg.security import detect_clamav_binary

        clamav_ok = detect_clamav_binary() is not None
        vt_ok = bool((self.controller.config.security.virustotal_api_key or "").strip())

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(10)
        self.include_disabled_cb = QtWidgets.QCheckBox("Include disabled staged mods")
        set_qt_a11y(
            self.include_disabled_cb,
            name="Include disabled staged mods",
            description="Also scan staged files belonging to currently disabled mods",
        )
        top.addWidget(self.include_disabled_cb)

        self.clamav_cb = QtWidgets.QCheckBox(
            "Layer 3A: ClamAV" if clamav_ok else "Layer 3A: ClamAV (not installed)"
        )
        self.clamav_cb.setEnabled(clamav_ok)
        set_qt_a11y(
            self.clamav_cb,
            name="Enable local ClamAV antivirus scan",
            description="Run local clamdscan or clamscan read-only over scanned files",
        )
        top.addWidget(self.clamav_cb)

        self.vt_cb = QtWidgets.QCheckBox(
            "Layer 3B: VirusTotal Hash" if vt_ok else "Layer 3B: VirusTotal (no API key)"
        )
        self.vt_cb.setEnabled(vt_ok)
        set_qt_a11y(
            self.vt_cb,
            name="Enable VirusTotal SHA-256 hash lookup",
            description="Query VirusTotal v3 by SHA-256 hash only without uploading user files",
        )
        top.addWidget(self.vt_cb)
        top.addStretch(1)

        self.btn_scan_file = _make_btn(
            "Scan File / Archive...",
            "folder",
            description="Run the 3-Layer Security Scanner on a single downloaded .zip, .7z, .package, or .ts4script before installing",
        )
        self.btn_scan_file.clicked.connect(self._on_scan_file)
        top.addWidget(self.btn_scan_file)

        self.btn_scan_mods = _make_btn(
            "Scan Mods/",
            "doctor",
            variant="primary",
            description="Run the 3-Layer Security Scanner across The Sims 4 Mods folder",
            shortcut="F5",
        )
        self.btn_scan_mods.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan_mods.clicked.connect(lambda: self.start_scan(target=None))
        top.addWidget(self.btn_scan_mods)
        root.addLayout(top)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setHorizontalHeaderLabels(
            ["Severity", "Layer", "Threat / Finding", "File / Member", "Owner", "Details"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._sync_exclude_button)
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(2, 230)
        self.table.setColumnWidth(3, 190)
        set_qt_a11y(
            self.table,
            name="Security scan findings table",
            description="List of security findings detected across Layers 1, 2, and 3",
        )
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("Click 'Scan Mods/' or 'Scan File / Archive...' to begin.")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_quarantine = _make_btn(
            "Quarantine Critical (Disable / Trash)",
            "trash",
            variant="danger",
            description="Disable managed mods with critical security findings and move unmanaged flagged files to recoverable Trash",
        )
        self.btn_quarantine.setEnabled(False)
        self.btn_quarantine.clicked.connect(self.quarantine_critical)
        bar.addWidget(self.btn_quarantine)

        self.btn_exclude = _make_btn(
            "Trust / Exclude Selected",
            "check",
            description="Add the selected mod or file to the trusted security exclusion list so known-good mods (like Better Exceptions) are skipped",
        )
        self.btn_exclude.setEnabled(False)
        self.btn_exclude.clicked.connect(self.exclude_selected)
        bar.addWidget(self.btn_exclude)
        bar.addStretch(1)

        btn_close = _make_plain_btn(
            "Close",
            description="Close the 3-Layer Mod Security Scanner dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_scan:
            self.start_scan(target=None)

    def _on_scan_file(self) -> None:
        path_str, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Mod Archive or File to Scan",
            str(Path.home() / "Downloads"),
            "Sims 4 Mods & Archives (*.zip *.7z *.rar *.package *.ts4script);;All Files (*)",
        )
        if path_str:
            self.start_scan(target=Path(path_str))

    def start_scan(self, *, target: Path | None = None, sync: bool = False) -> None:
        self._target_path = target
        inc_dis = self.include_disabled_cb.isChecked()
        use_clam = self.clamav_cb.isChecked()
        use_vt = self.vt_cb.isChecked()

        def _work() -> Any:
            return self.controller.scan_security(
                target=target,
                include_disabled=inc_dis,
                use_clamav=use_clam,
                use_virustotal=use_vt,
            )

        if sync:
            self._populate(_work())
            return

        self.btn_scan_mods.setEnabled(False)
        self.btn_scan_file.setEnabled(False)
        self.btn_quarantine.setEnabled(False)
        self.feedback_label.setText(
            f"Scanning {target.name if target else 'Mods/'} across active security layers..."
        )
        worker = _WorkerThread(_work, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan_mods.setEnabled(True)
            self.btn_scan_file.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self._populate(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def _populate(self, rep: Any) -> None:
        self._report = rep
        layer_labels = {
            "layer1_binary": "L1 Binary",
            "layer2_script": "L2 Script",
            "layer3_clamav": "L3 ClamAV",
            "layer3_virustotal": "L3 VirusTotal",
        }
        self.table.setRowCount(len(rep.findings))
        for r, f in enumerate(rep.findings):
            sev_item = QtWidgets.QTableWidgetItem(f.severity.upper())
            sev_col = (
                PALETTE["coral"]
                if f.severity == "critical"
                else (PALETTE["amber_light"] if f.severity == "warning" else PALETTE["sky"])
            )
            sev_item.setForeground(QtGui.QColor(sev_col))
            layer_item = QtWidgets.QTableWidgetItem(layer_labels.get(f.layer, f.layer))
            layer_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            title_item = QtWidgets.QTableWidgetItem(f.title)
            loc = f"{f.relative_path}::{f.member_path}" if f.member_path else f.relative_path
            loc_item = QtWidgets.QTableWidgetItem(loc)
            loc_item.setToolTip(loc)
            owner_item = QtWidgets.QTableWidgetItem(f.owner_slug or "unmanaged")
            owner_item.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if f.owner_slug else PALETTE["text_muted"])
            )
            det_item = QtWidgets.QTableWidgetItem(f.details)
            det_item.setToolTip(f.details)
            for c, cell in enumerate(
                (sev_item, layer_item, title_item, loc_item, owner_item, det_item)
            ):
                self.table.setItem(r, c, cell)

        can_quarantine = (self._target_path is None) and (rep.critical_count > 0)
        self.btn_quarantine.setEnabled(can_quarantine)
        self._sync_exclude_button()
        excl_note = (
            f" · {rep.excluded_files} excluded file(s) skipped ({', '.join(rep.excluded_mods)})"
            if getattr(rep, "excluded_files", 0)
            else ""
        )
        notes = f"  ({' · '.join(rep.layer3_notes)})" if rep.layer3_notes else ""
        if rep.is_clean:
            msg = (
                f"Clean! Scanned {rep.scanned_files} file(s) and {rep.scanned_scripts} .ts4script archive(s) "
                f"in {rep.target_label} — 0 threats detected.{excl_note}{notes}"
            )
        else:
            msg = (
                f"Scanned {rep.scanned_files} file(s) & {rep.scanned_scripts} script(s): "
                f"{rep.critical_count} critical, {rep.warning_count} warning(s), {rep.info_count} info.{excl_note}{notes}"
            )
        self.feedback_label.setText(msg)
        parent = self.parent()
        if parent is not None and hasattr(parent, "statusBar"):
            parent.statusBar().showMessage(msg)

    def _sync_exclude_button(self) -> None:
        if not hasattr(self, "btn_exclude"):
            return
        row = self.table.currentRow()
        has_sel = self._report is not None and 0 <= row < len(self._report.findings)
        self.btn_exclude.setEnabled(has_sel)

    def exclude_selected(self, *, sync: bool = False) -> str | None:
        if self._report is None:
            return None
        row = self.table.currentRow()
        if row < 0 or row >= len(self._report.findings):
            return None
        finding = self._report.findings[row]
        target_slug = finding.owner_slug or Path(finding.relative_path).stem
        try:
            excl_list = self.controller.exclude_security_mod(target_slug)
            if self.on_changed is not None:
                self.on_changed()
            parent = self.parent()
            if parent is not None and hasattr(parent, "_load_settings_fields"):
                parent._load_settings_fields()
            msg = f"Excluded '{target_slug}' from security scans ({len(excl_list)} trusted total)."
            self.start_scan(target=self._target_path, sync=sync)
            self.feedback_label.setText(msg)
            if parent is not None and hasattr(parent, "statusBar"):
                parent.statusBar().showMessage(msg)
            return target_slug
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, __app_name__, str(exc))
            return None

    def quarantine_critical(self, *, skip_confirm: bool = False) -> None:
        if self._report is None or self._target_path is not None:
            return
        crit = [f for f in self._report.findings if f.severity == "critical"]
        if not crit:
            return
        if not skip_confirm:
            ans = QtWidgets.QMessageBox.question(
                self,
                "Quarantine Critical Findings",
                f"Disable managed mods and move unmanaged files for {len(crit)} critical finding(s) "
                "safely into recoverable Trash?",
            )
            if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        try:
            disabled_mods, trashed = self.controller.quarantine_security_findings(crit)
            if self.on_changed is not None:
                self.on_changed()
            self.start_scan(target=None, sync=skip_confirm)
            self.feedback_label.setText(
                f"Quarantined: disabled {len(disabled_mods)} mod(s) and moved {trashed} unmanaged file(s) to Trash."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, __app_name__, str(exc))


class HealthScanDialog(QtWidgets.QDialog):
    """Modal Deep Broken-File & Wrong-Game CC Scanner (Sims 2/3 DBPF, corrupt zips, 0-byte, stray archives)."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self.last_report: Any = None
        self._row_issues: list[Any] = []

        self.setWindowTitle(f"Broken CC & Wrong-Game Scanner — {__app_name__}")
        self.resize(920, 540)
        set_qt_a11y(
            self,
            name="Broken CC and Wrong-Game Scanner",
            description="Scan Mods/ for Sims 2/3 packages, 0-byte or corrupt .package files, broken .ts4script zips, and stray archives",
        )

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(10)
        self.include_disabled_cb = QtWidgets.QCheckBox("Include disabled staged mods")
        set_qt_a11y(
            self.include_disabled_cb,
            name="Include disabled staged mods",
            description="Also inspect staged files belonging to currently disabled mods",
        )
        opts.addWidget(self.include_disabled_cb)
        opts.addStretch(1)

        self.btn_scan = _make_btn(
            "Rescan Files",
            "search",
            variant="primary",
            description="Scan all .package, .ts4script, and archive files in Mods/ for corruption or wrong-game DBPF headers",
            shortcut="F5",
        )
        self.btn_scan.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan.clicked.connect(self.run_scan)
        opts.addWidget(self.btn_scan)
        root.addLayout(opts)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Trash?", "Issue", "Owner", "Relative Path", "Size", "Diagnosis"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        set_qt_a11y(
            self.table,
            name="Broken and wrong-game files table",
            description="Check rows to move broken, wrong-game, or stray archive files safely into recoverable Trash",
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Scanning Mods/ for Sims 2/3 packages, 0-byte/corrupt files, broken .ts4script zips, and stray archives..."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_select_broken = _make_btn(
            "Select All Broken Errors",
            "check",
            description="Check all wrong-game and corrupt error items while leaving warnings unchecked",
        )
        self.btn_select_broken.clicked.connect(self._select_broken_errors)
        bar.addWidget(self.btn_select_broken)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close", description="Close the Broken CC Scanner dialog", shortcut="Esc"
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)

        self.btn_trash = _make_btn(
            "Move Selected to Trash",
            "trash",
            variant="danger",
            description="Safely move checked broken, wrong-game, or stray archive files into recoverable Trash",
        )
        self.btn_trash.setEnabled(False)
        self.btn_trash.clicked.connect(self.trash_selected)
        bar.addWidget(self.btn_trash)
        root.addLayout(bar)

        if auto_scan:
            self.run_scan()

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self._row_issues = list(report.issues)
        self.table.setRowCount(len(report.issues))
        for r, issue in enumerate(report.issues):
            chk_item = QtWidgets.QTableWidgetItem()
            chk_item.setFlags(
                QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsEnabled
            )
            chk_item.setCheckState(
                QtCore.Qt.CheckState.Checked
                if issue.severity == "error"
                else QtCore.Qt.CheckState.Unchecked
            )
            badge_item = QtWidgets.QTableWidgetItem(issue.badge_label)
            badge_item.setForeground(
                QtGui.QColor(PALETTE["coral"] if issue.severity == "error" else PALETTE["amber_light"])
            )
            owner_item = QtWidgets.QTableWidgetItem(issue.owner_slug or "(unmanaged)")
            owner_item.setForeground(
                QtGui.QColor(PALETTE["sky"] if issue.owner_slug else PALETTE["text_muted"])
            )
            path_item = QtWidgets.QTableWidgetItem(issue.rel_path)
            sz_item = QtWidgets.QTableWidgetItem(format_size_bytes(issue.size_bytes))
            diag_item = QtWidgets.QTableWidgetItem(issue.detail)
            for c, cell in enumerate((chk_item, badge_item, owner_item, path_item, sz_item, diag_item)):
                self.table.setItem(r, c, cell)

        self.btn_trash.setEnabled(bool(report.issues))
        if not report.issues:
            self.feedback_label.setText(
                f"All clean! Scanned {report.scanned_packages} .package and {report.scanned_scripts} .ts4script file(s) with 0 broken or wrong-game files."
            )
        else:
            self.feedback_label.setText(
                f"Scanned {report.scanned_packages} .package & {report.scanned_scripts} .ts4script file(s): "
                f"{report.error_count} error(s) ({report.wrong_game_count} wrong-game, {report.corrupt_count} corrupt/empty), "
                f"{report.warning_count} warning(s) ({report.stray_archive_count} stray archive(s))."
            )

    def _select_broken_errors(self) -> None:
        for r, issue in enumerate(self._row_issues):
            chk = self.table.item(r, 0)
            if chk is not None:
                chk.setCheckState(
                    QtCore.Qt.CheckState.Checked
                    if issue.severity == "error"
                    else QtCore.Qt.CheckState.Unchecked
                )

    def selected_issues(self) -> list[Any]:
        chosen: list[Any] = []
        for r, issue in enumerate(self._row_issues):
            chk = self.table.item(r, 0)
            if chk is not None and chk.checkState() == QtCore.Qt.CheckState.Checked:
                chosen.append(issue)
        return chosen

    def run_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.btn_trash.setEnabled(False)
        self.feedback_label.setText("Scanning Mods/ for wrong-game, corrupt, 0-byte, and stray files...")
        inc_dis = self.include_disabled_cb.isChecked()
        worker = _WorkerThread(
            lambda: self.controller.scan_mod_health(include_disabled=inc_dis),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_report(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def trash_selected(self) -> None:
        chosen = self.selected_issues()
        if not chosen:
            self.feedback_label.setText("Check one or more rows to move to Trash first.")
            return
        try:
            res = self.controller.trash_health_issues(chosen, permanent=False)
            if self._on_changed is not None:
                self._on_changed()
            fresh = self.controller.scan_mod_health(
                include_disabled=self.include_disabled_cb.isChecked()
            )
            self.populate_report(fresh)
            self.feedback_label.setText(
                f"Moved {len(res.removed_mods)} mod(s) and {len(res.removed_unmanaged_files)} "
                f"unmanaged file(s) to Trash ({format_size_bytes(res.reclaimed_bytes)} reclaimed)."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class PriorityRulesDialog(QtWidgets.QDialog):
    """Modal Load-Order / Override Priority Rules & DBPF Conflict Resolution dialog."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._conflicts: list[Any] = []
        self._rules: list[Any] = []

        self.setWindowTitle(f"Load-Order Priorities & Conflict Resolution — {__app_name__}")
        self.resize(920, 620)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "In The Sims 4, Mods/Resource.cfg assigns numeric Priority tiers (default 500). "
            "Higher Priority numbers override lower Priority numbers for conflicting .package resources "
            "without moving or renaming mod files."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)

        # Top pane: Active DBPF Conflicts with 1-click Make A Win / Make B Win
        conf_box = QtWidgets.QGroupBox("Detected .package Conflicts (One-Click Override Resolution)")
        conf_layout = QtWidgets.QVBoxLayout(conf_box)
        conf_layout.setSpacing(6)

        self.conflicts_table = QtWidgets.QTableWidget(0, 5)
        self.conflicts_table.setItemDelegate(_NoFocusDelegate(self.conflicts_table))
        self.conflicts_table.setAlternatingRowColors(True)
        self.conflicts_table.verticalHeader().setVisible(False)
        self.conflicts_table.verticalHeader().setDefaultSectionSize(32)
        self.conflicts_table.setHorizontalHeaderLabels(
            ["Status", "Mod A (Priority)", "Mod B (Priority)", "Shared", "Effective Winner"]
        )
        self.conflicts_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.conflicts_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.conflicts_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        chdr = self.conflicts_table.horizontalHeader()
        chdr.setHighlightSections(False)
        chdr.setStretchLastSection(False)
        chdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        chdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        chdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        chdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        chdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Stretch)
        conf_layout.addWidget(self.conflicts_table, 1)

        conf_bar = QtWidgets.QHBoxLayout()
        conf_bar.setSpacing(8)
        self.btn_scan_conflicts = _make_btn(
            "Rescan Conflicts",
            "conflicts",
            description="Rescan Mods/ .package DBPF indexes for overlapping TGI resources",
        )
        self.btn_scan_conflicts.clicked.connect(self._on_rescan_conflicts)
        conf_bar.addWidget(self.btn_scan_conflicts)

        self.btn_make_a_win = _make_btn(
            "Make Mod A Win",
            "toggle",
            variant="primary",
            description="Raise Mod A's Resource.cfg Priority above Mod B so Mod A overrides conflicting resources",
        )
        self.btn_make_a_win.clicked.connect(lambda: self.resolve_selected("a"))
        conf_bar.addWidget(self.btn_make_a_win)

        self.btn_make_b_win = _make_btn(
            "Make Mod B Win",
            "toggle",
            variant="primary",
            description="Raise Mod B's Resource.cfg Priority above Mod A so Mod B overrides conflicting resources",
        )
        self.btn_make_b_win.clicked.connect(lambda: self.resolve_selected("b"))
        conf_bar.addWidget(self.btn_make_b_win)
        conf_bar.addStretch(1)
        conf_layout.addLayout(conf_bar)
        splitter.addWidget(conf_box)

        # Bottom pane: Per-mod numeric Load-Order Priorities
        prio_box = QtWidgets.QGroupBox("Per-Mod Load-Order Priorities (Higher Number Overrides Lower)")
        prio_layout = QtWidgets.QVBoxLayout(prio_box)
        prio_layout.setSpacing(6)

        self.priority_table = QtWidgets.QTableWidget(0, 4)
        self.priority_table.setItemDelegate(_NoFocusDelegate(self.priority_table))
        self.priority_table.setAlternatingRowColors(True)
        self.priority_table.verticalHeader().setVisible(False)
        self.priority_table.verticalHeader().setDefaultSectionSize(30)
        self.priority_table.setHorizontalHeaderLabels(
            ["Priority", "Mod", "State", ".package Files"]
        )
        self.priority_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.priority_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.priority_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        phdr = self.priority_table.horizontalHeader()
        phdr.setHighlightSections(False)
        phdr.setStretchLastSection(False)
        phdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        phdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        phdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        phdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        prio_layout.addWidget(self.priority_table, 1)

        prio_bar = QtWidgets.QHBoxLayout()
        prio_bar.setSpacing(8)
        self.btn_raise = _make_btn(
            "Raise +100",
            "add",
            description="Increase the selected mod's Resource.cfg Priority by 100",
        )
        self.btn_raise.clicked.connect(lambda: self.adjust_selected_priority(100))
        prio_bar.addWidget(self.btn_raise)

        self.btn_lower = _make_btn(
            "Lower -100",
            "warning",
            description="Decrease the selected mod's Resource.cfg Priority by 100",
        )
        self.btn_lower.clicked.connect(lambda: self.adjust_selected_priority(-100))
        prio_bar.addWidget(self.btn_lower)

        self.btn_reset_prio = _make_btn(
            "Reset to 500",
            "refresh",
            description="Reset the selected mod back to Sims 4's default Priority 500",
        )
        self.btn_reset_prio.clicked.connect(self.reset_selected_priority)
        prio_bar.addWidget(self.btn_reset_prio)

        self.btn_sync_cfg = _make_btn(
            "Sync Resource.cfg",
            "doctor",
            variant="amber",
            description="Write LlamaPkg's managed load-order priority block into Mods/Resource.cfg",
        )
        self.btn_sync_cfg.clicked.connect(self._on_sync_cfg)
        prio_bar.addWidget(self.btn_sync_cfg)
        prio_bar.addStretch(1)
        prio_layout.addLayout(prio_bar)
        splitter.addWidget(prio_box)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        self.feedback_label = QtWidgets.QLabel("Ready.")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        foot = QtWidgets.QHBoxLayout()
        foot.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Load-Order Priorities & Conflict Resolution dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        root.addLayout(foot)

        self.refresh_priority_table()
        if auto_scan:
            self._on_rescan_conflicts()

    def refresh_priority_table(self) -> None:
        self._rules = self.controller.list_priority_rules(include_default=True)
        self.priority_table.setRowCount(len(self._rules))
        for r, entry in enumerate(self._rules):
            p_item = QtWidgets.QTableWidgetItem(f"P{entry.priority}")
            if entry.priority > 500:
                p_item.setForeground(QtGui.QColor(PALETTE["emerald_light"]))
            elif entry.priority < 500:
                p_item.setForeground(QtGui.QColor(PALETTE["amber_light"]))
            m_item = QtWidgets.QTableWidgetItem(f"{entry.name} ({entry.slug})")
            s_item = QtWidgets.QTableWidgetItem("Enabled" if entry.enabled else "Disabled")
            f_item = QtWidgets.QTableWidgetItem(f"{len(entry.package_files)} .package")
            for c, cell in enumerate((p_item, m_item, s_item, f_item)):
                self.priority_table.setItem(r, c, cell)
        synced = self.controller.is_priority_synced()
        if not synced:
            self.feedback_label.setText(
                "Mods/Resource.cfg is out of sync — click 'Sync Resource.cfg' to apply."
            )

    def populate_conflicts(self, report: Any) -> None:
        self._conflicts = list(report.conflicts)
        self.conflicts_table.setRowCount(len(self._conflicts))
        for r, pair in enumerate(self._conflicts):
            if pair.resolved_by_priority:
                st_txt, st_col = "Resolved", PALETTE["emerald_light"]
            elif pair.severity == "high":
                st_txt, st_col = "High (Unresolved)", PALETTE["coral"]
            else:
                st_txt, st_col = "Med (Unresolved)", PALETTE["amber_light"]

            st_item = QtWidgets.QTableWidgetItem(st_txt)
            st_item.setForeground(QtGui.QColor(st_col))
            a_item = QtWidgets.QTableWidgetItem(
                f"{pair.owner_a or pair.file_a} (P{pair.priority_a})"
            )
            b_item = QtWidgets.QTableWidgetItem(
                f"{pair.owner_b or pair.file_b} (P{pair.priority_b})"
            )
            cnt_item = QtWidgets.QTableWidgetItem(f"{pair.shared_count} res")
            win_item = QtWidgets.QTableWidgetItem(pair.resolution_reason)
            for c, cell in enumerate((st_item, a_item, b_item, cnt_item, win_item)):
                self.conflicts_table.setItem(r, c, cell)
        if self._conflicts:
            self.conflicts_table.selectRow(0)
        self.feedback_label.setText(
            f"Scanned {report.scanned_packages} .package file(s): {len(self._conflicts)} conflict(s) "
            f"({report.resolved_count} resolved by priority, {report.unresolved_count} unresolved)."
        )

    def _on_rescan_conflicts(self) -> None:
        self.btn_scan_conflicts.setEnabled(False)
        self.feedback_label.setText("Scanning DBPF .package indexes for conflicts...")
        worker = _WorkerThread(self.controller.scan_conflicts, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan_conflicts.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_conflicts(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def resolve_selected(self, winner_side: str) -> None:
        row = self.conflicts_table.currentRow()
        if not (0 <= row < len(self._conflicts)):
            self.feedback_label.setText("Select a conflict pair above first.")
            return
        pair = self._conflicts[row]
        if not pair.owner_a or not pair.owner_b:
            self.feedback_label.setText(
                "Both conflicting files must be managed by LlamaPkg (adopt unmanaged mods first)."
            )
            return
        winner = pair.owner_a if winner_side == "a" else pair.owner_b
        loser = pair.owner_b if winner_side == "a" else pair.owner_a
        try:
            res = self.controller.resolve_conflict(winner, loser)
            self.refresh_priority_table()
            fresh = self.controller.scan_conflicts()
            self.populate_conflicts(fresh)
            self.feedback_label.setText(
                f"Resolved: {res.winner_slug} (P{res.winner_priority}) now overrides "
                f"{res.loser_slug} (P{res.loser_priority}). Synced Mods/Resource.cfg."
            )
            if self._on_changed is not None:
                self._on_changed()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def adjust_selected_priority(self, delta: int) -> None:
        row = self.priority_table.currentRow()
        if not (0 <= row < len(self._rules)):
            self.feedback_label.setText("Select a mod in the priority list first.")
            return
        entry = self._rules[row]
        new_val = max(100, min(9999, entry.priority + delta))
        try:
            mod, _ = self.controller.set_mod_priority(entry.slug, new_val)
            self.refresh_priority_table()
            if self._conflicts:
                self.populate_conflicts(self.controller.scan_conflicts())
            self.feedback_label.setText(
                f"Set {mod.slug} -> Priority {mod.load_priority} and synced Mods/Resource.cfg."
            )
            if self._on_changed is not None:
                self._on_changed()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def reset_selected_priority(self) -> None:
        row = self.priority_table.currentRow()
        if not (0 <= row < len(self._rules)):
            self.feedback_label.setText("Select a mod in the priority list first.")
            return
        entry = self._rules[row]
        try:
            mod, _ = self.controller.reset_mod_priority(entry.slug)
            self.refresh_priority_table()
            if self._conflicts:
                self.populate_conflicts(self.controller.scan_conflicts())
            self.feedback_label.setText(
                f"Reset {mod.slug} -> default Priority {mod.load_priority} and synced Mods/Resource.cfg."
            )
            if self._on_changed is not None:
                self._on_changed()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def _on_sync_cfg(self) -> None:
        try:
            sync = self.controller.sync_priority_rules()
            self.refresh_priority_table()
            self.feedback_label.setText(
                f"Synced {len(sync.active_rules)} active priority rule(s) to {sync.resource_cfg_path}."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class CCBundlerDialog(QtWidgets.QDialog):
    """Modal Reversible .package Merger (CC Bundler) for pure-.package custom content."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        initial_slugs: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._bundles: list[Any] = []
        self._eligible: list[Any] = []
        self._initial_slugs = {s.lower() for s in (initial_slugs or [])}

        self.setWindowTitle(f"Reversible CC Bundler (.package Merger) — {__app_name__}")
        self.resize(900, 640)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Merge multiple pure-.package CC mods into a single fast-loading DBPF 2.1 .package. "
            "Script mods (.ts4script) are automatically excluded for safety, and all original staged "
            "mods stay intact so any bundle can be rebuilt or unmerged in one click."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)

        # Top pane: Active Reversible CC Bundles
        b_box = QtWidgets.QGroupBox("Active Reversible CC Bundles")
        b_layout = QtWidgets.QVBoxLayout(b_box)
        b_layout.setSpacing(6)

        self.bundles_table = QtWidgets.QTableWidget(0, 5)
        self.bundles_table.setItemDelegate(_NoFocusDelegate(self.bundles_table))
        self.bundles_table.setAlternatingRowColors(True)
        self.bundles_table.verticalHeader().setVisible(False)
        self.bundles_table.verticalHeader().setDefaultSectionSize(30)
        self.bundles_table.setHorizontalHeaderLabels(
            ["Bundle", "Members", "Packages", "Resources", "Merged Size"]
        )
        self.bundles_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.bundles_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.bundles_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        bhdr = self.bundles_table.horizontalHeader()
        bhdr.setHighlightSections(False)
        bhdr.setStretchLastSection(False)
        bhdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            bhdr.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        b_layout.addWidget(self.bundles_table, 1)

        b_bar = QtWidgets.QHBoxLayout()
        b_bar.setSpacing(8)
        self.btn_rebuild = _make_btn(
            "Rebuild Selected",
            "refresh",
            description="Re-merge the selected CC bundle from its members' latest staged .package files",
        )
        self.btn_rebuild.clicked.connect(self.rebuild_selected)
        b_bar.addWidget(self.btn_rebuild)

        self.btn_unmerge = _make_btn(
            "Unmerge Selected",
            "trash",
            variant="amber",
            description="Remove the merged CC bundle and restore its original individual mods in Mods/",
        )
        self.btn_unmerge.clicked.connect(self.unmerge_selected)
        b_bar.addWidget(self.btn_unmerge)
        b_bar.addStretch(1)
        b_layout.addLayout(b_bar)
        splitter.addWidget(b_box)

        # Bottom pane: Create New Bundle from Eligible Pure-.package CC Mods
        c_box = QtWidgets.QGroupBox("Create New Reversible CC Bundle (Pure .package CC Only)")
        c_layout = QtWidgets.QVBoxLayout(c_box)
        c_layout.setSpacing(8)

        name_row = QtWidgets.QHBoxLayout()
        name_row.setSpacing(8)
        lbl_name = QtWidgets.QLabel("Bundle Name:")
        self.bundle_name_input = QtWidgets.QLineEdit()
        self.bundle_name_input.setPlaceholderText("e.g. CAS Hair Bundle or Living Room CC")
        set_qt_a11y(
            self.bundle_name_input,
            name="New CC Bundle Name",
            description="Name for the newly merged reversible CC bundle",
            buddy_label=lbl_name,
        )
        name_row.addWidget(lbl_name)
        name_row.addWidget(self.bundle_name_input, 1)

        btn_sel_all = _make_plain_btn(
            "Select All",
            description="Check all eligible pure-.package CC mods below",
        )
        btn_sel_all.clicked.connect(lambda: self._set_all_checked(True))
        name_row.addWidget(btn_sel_all)

        btn_sel_none = _make_plain_btn(
            "Clear",
            description="Uncheck all mods below",
        )
        btn_sel_none.clicked.connect(lambda: self._set_all_checked(False))
        name_row.addWidget(btn_sel_none)
        c_layout.addLayout(name_row)

        self.eligible_table = QtWidgets.QTableWidget(0, 4)
        self.eligible_table.setItemDelegate(_NoFocusDelegate(self.eligible_table))
        self.eligible_table.setAlternatingRowColors(True)
        self.eligible_table.verticalHeader().setVisible(False)
        self.eligible_table.verticalHeader().setDefaultSectionSize(28)
        self.eligible_table.setHorizontalHeaderLabels(
            ["Merge", "Mod", "Categories", ".package Files"]
        )
        self.eligible_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.eligible_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        ehdr = self.eligible_table.horizontalHeader()
        ehdr.setHighlightSections(False)
        ehdr.setStretchLastSection(False)
        ehdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        ehdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        ehdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        ehdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        c_layout.addWidget(self.eligible_table, 1)

        c_bar = QtWidgets.QHBoxLayout()
        self.btn_create = _make_btn(
            "Merge Selected into Bundle",
            "add",
            variant="primary",
            description="Merge checked pure-.package CC mods into a reversible DBPF 2.1 bundle",
        )
        self.btn_create.clicked.connect(self.create_bundle)
        c_bar.addWidget(self.btn_create)
        c_bar.addStretch(1)
        c_layout.addLayout(c_bar)
        splitter.addWidget(c_box)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)

        self.feedback_label = QtWidgets.QLabel("Ready.")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        foot = QtWidgets.QHBoxLayout()
        foot.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Reversible CC Bundler dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        root.addLayout(foot)

        self.refresh_tables()

    def _set_all_checked(self, checked: bool) -> None:
        state = QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked
        for r in range(self.eligible_table.rowCount()):
            item = self.eligible_table.item(r, 0)
            if item is not None:
                item.setCheckState(state)

    def selected_member_slugs(self) -> list[str]:
        slugs: list[str] = []
        for r, mod in enumerate(self._eligible):
            item = self.eligible_table.item(r, 0)
            if item is not None and item.checkState() == QtCore.Qt.CheckState.Checked:
                slugs.append(mod.slug)
        return slugs

    def refresh_tables(self) -> None:
        self._bundles = self.controller.list_cc_bundles()
        self.bundles_table.setRowCount(len(self._bundles))
        for r, bm in enumerate(self._bundles):
            n_item = QtWidgets.QTableWidgetItem(f"{bm.name} ({bm.bundle_slug})")
            m_item = QtWidgets.QTableWidgetItem(
                f"{len(bm.member_slugs)}: {', '.join(bm.member_slugs[:3])}"
                + ("..." if len(bm.member_slugs) > 3 else "")
            )
            p_item = QtWidgets.QTableWidgetItem(f"{bm.source_package_count} -> 1")
            res_item = QtWidgets.QTableWidgetItem(f"{bm.resource_count:,}")
            sz_item = QtWidgets.QTableWidgetItem(format_size_bytes(bm.merged_size_bytes))
            for c, cell in enumerate((n_item, m_item, p_item, res_item, sz_item)):
                self.bundles_table.setItem(r, c, cell)
        if self._bundles:
            self.bundles_table.selectRow(0)

        self._eligible = self.controller.list_bundle_eligible_mods()
        self.eligible_table.setRowCount(len(self._eligible))
        for r, mod in enumerate(self._eligible):
            chk = QtWidgets.QTableWidgetItem()
            chk.setFlags(
                QtCore.Qt.ItemFlag.ItemIsEnabled
                | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                | QtCore.Qt.ItemFlag.ItemIsSelectable
            )
            chk.setCheckState(
                QtCore.Qt.CheckState.Checked
                if mod.slug.lower() in self._initial_slugs
                else QtCore.Qt.CheckState.Unchecked
            )
            n_item = QtWidgets.QTableWidgetItem(f"{mod.name} ({mod.slug})")
            cat_item = QtWidgets.QTableWidgetItem(", ".join(mod.categories) if mod.categories else "-")
            pkg_cnt = sum(1 for f in mod.files if f.file_type == "package")
            f_item = QtWidgets.QTableWidgetItem(f"{pkg_cnt} .package")
            for c, cell in enumerate((chk, n_item, cat_item, f_item)):
                self.eligible_table.setItem(r, c, cell)

        self.feedback_label.setText(
            f"{len(self._bundles)} active bundle(s); {len(self._eligible)} pure-.package CC mod(s) eligible to bundle."
        )

    def create_bundle(self) -> None:
        name = self.bundle_name_input.text().strip()
        slugs = self.selected_member_slugs()
        if not name:
            self.feedback_label.setText("Enter a Bundle Name first.")
            return
        if len(slugs) < 2:
            self.feedback_label.setText("Check at least 2 pure-.package CC mods to merge.")
            return
        try:
            res = self.controller.create_cc_bundle(name, slugs)
            self.bundle_name_input.clear()
            self._initial_slugs.clear()
            self.refresh_tables()
            if self._on_changed is not None:
                self._on_changed()
            bm = res.manifest
            self.feedback_label.setText(
                f"Merged {len(bm.member_slugs)} mod(s) ({bm.source_package_count} .package, "
                f"{bm.resource_count:,} resources) into '{bm.name}' ({format_size_bytes(bm.merged_size_bytes)})."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def rebuild_selected(self) -> None:
        row = self.bundles_table.currentRow()
        if not (0 <= row < len(self._bundles)):
            self.feedback_label.setText("Select an active CC bundle first.")
            return
        bm = self._bundles[row]
        try:
            res = self.controller.rebuild_cc_bundle(bm.bundle_slug)
            self.refresh_tables()
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(
                f"Rebuilt '{res.manifest.name}' ({res.manifest.resource_count:,} resources, "
                f"{format_size_bytes(res.manifest.merged_size_bytes)})."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def unmerge_selected(self) -> None:
        row = self.bundles_table.currentRow()
        if not (0 <= row < len(self._bundles)):
            self.feedback_label.setText("Select an active CC bundle first.")
            return
        bm = self._bundles[row]
        try:
            res = self.controller.unmerge_cc_bundle(bm.bundle_slug)
            self.refresh_tables()
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(
                f"Unmerged '{res.bundle_slug}': restored {len(res.restored_enabled_members)} mod(s) in Mods/."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class CasCCCheckDialog(QtWidgets.QDialog):
    """Modal CAS CC Scanner detecting missing custom GEOM meshes and disabled/missing required packs."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self._issues: list[Any] = []
        self.last_report: Any = None

        self.setWindowTitle(f"CAS CC Missing-Mesh & Required-Pack Checker — {__app_name__}")
        self.resize(920, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Scans CASP (.package) resources in Mods/ to catch recolors missing their required custom GEOM "
            "mesh (invisible Sims) and CAS CC requiring disabled or unowned Sims 4 packs."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setHorizontalHeaderLabels(["Severity", "Issue", "Mod / File", "Details & Fix Hint"])
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("Ready to scan CASP resources in Mods/.")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_scan = _make_btn(
            "Rescan CAS CC",
            "search",
            variant="primary",
            description="Rescan all CASP resources in Mods/ for missing custom meshes and required packs",
        )
        self.btn_scan.clicked.connect(self._on_scan)
        bar.addWidget(self.btn_scan)

        self.btn_quick_fix = _make_btn(
            "Quick Fix Selected",
            "toggle",
            variant="amber",
            description="Re-enable the disabled mesh mod or disabled Sims 4 pack referenced by the selected warning",
        )
        self.btn_quick_fix.clicked.connect(self.quick_fix_selected)
        bar.addWidget(self.btn_quick_fix)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the CAS CC Missing-Mesh & Required-Pack Checker dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_scan:
            self._on_scan()

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self._issues = list(report.issues)
        self.table.setRowCount(len(self._issues))
        for r, issue in enumerate(self._issues):
            sev_item = QtWidgets.QTableWidgetItem("ERROR" if issue.severity == "error" else "WARN")
            sev_item.setForeground(
                QtGui.QColor(PALETTE["coral"] if issue.severity == "error" else PALETTE["amber_light"])
            )
            code_label = {
                "MISSING_CAS_MESH": "Missing Mesh",
                "REQUIRED_PACK_DISABLED": "Disabled Pack",
                "REQUIRED_PACK_MISSING": "Missing Pack",
            }.get(issue.code, issue.code)
            type_item = QtWidgets.QTableWidgetItem(code_label)
            who_item = QtWidgets.QTableWidgetItem(
                f"{issue.owner_slug or 'unmanaged'} · {issue.rel_path}"
            )
            det_txt = issue.detail + (f" — {issue.hint}" if issue.hint else "")
            det_item = QtWidgets.QTableWidgetItem(det_txt)
            for c, cell in enumerate((sev_item, type_item, who_item, det_item)):
                self.table.setItem(r, c, cell)
        if self._issues:
            self.table.selectRow(0)
        self.feedback_label.setText(
            f"Scanned {report.scanned_packages} .package(s), {report.scanned_casps} CASP part(s), "
            f"{report.indexed_geoms} GEOM mesh(es): {report.missing_mesh_count} missing-mesh error(s), "
            f"{report.pack_warning_count} required-pack warning(s)."
        )

    def _on_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.feedback_label.setText("Scanning CASP .package files for meshes & required packs...")
        worker = _WorkerThread(self.controller.scan_cas_cc, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_report(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def quick_fix_selected(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self._issues)):
            self.feedback_label.setText("Select a CAS CC issue row first.")
            return
        issue = self._issues[row]
        try:
            if issue.code == "MISSING_CAS_MESH" and issue.found_in_disabled_mods:
                enabled_names: list[str] = []
                for slug in issue.found_in_disabled_mods:
                    self.controller.set_mod_enabled(slug, True)
                    enabled_names.append(slug)
                if self._on_changed is not None:
                    self._on_changed()
                self.populate_report(self.controller.scan_cas_cc())
                self.feedback_label.setText(
                    f"Re-enabled mesh mod(s): {', '.join(enabled_names)}."
                )
            elif issue.code == "REQUIRED_PACK_DISABLED" and issue.required_packs:
                current = set(self.controller.get_disabled_packs())
                remaining = sorted(current - set(issue.required_packs))
                self.controller.set_disabled_packs(remaining)
                if self._on_changed is not None:
                    self._on_changed()
                self.populate_report(self.controller.scan_cas_cc())
                self.feedback_label.setText(
                    f"Re-enabled pack(s) in Pack Disabler: {', '.join(issue.required_packs)}."
                )
            else:
                self.feedback_label.setText(
                    issue.hint or "No automatic quick fix available — download the required mesh or pack."
                )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class PolyScanDialog(QtWidgets.QDialog):
    """Modal High-Poly CC / Mesh Polygon Scanner inspecting GEOM & MLOD .package resources."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
        auto_scan: bool = True,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self._workers: list[_WorkerThread] = []
        self.last_report: Any = None

        self.setWindowTitle(f"High-Poly Mesh Scanner — {__app_name__}")
        self.resize(900, 540)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(10)
        opts.addWidget(QtWidgets.QLabel("Poly Threshold:"))
        self.threshold_spin = QtWidgets.QSpinBox()
        self.threshold_spin.setRange(500, 500000)
        self.threshold_spin.setSingleStep(1000)
        self.threshold_spin.setValue(15000)
        opts.addWidget(self.threshold_spin)

        self.include_all_cb = QtWidgets.QCheckBox("Show all mesh packages (including below threshold)")
        opts.addWidget(self.include_all_cb)
        opts.addStretch(1)

        self.btn_scan = _make_btn(
            "Scan Meshes",
            "search",
            variant="primary",
            description="Scan GEOM and MLOD meshes inside .package files above the selected polygon threshold",
            shortcut="F5",
        )
        self.btn_scan.setShortcut(QtGui.QKeySequence("F5"))
        self.btn_scan.clicked.connect(self.run_scan)
        opts.addWidget(self.btn_scan)
        root.addLayout(opts)

        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Severity", "Peak Polys (LOD0)", "Vertices", "Mesh Kind", "Owner", "Package Path"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Scanning GEOM (CAS) & MLOD (Build/Buy) meshes for high polygon counts..."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_disable_mod = _make_btn(
            "Disable Selected Mod",
            "warning",
            variant="amber",
            description="Disable the managed mod that owns the selected high-polygon mesh package",
        )
        self.btn_disable_mod.setEnabled(False)
        self.btn_disable_mod.clicked.connect(self.disable_selected_mod)
        bar.addWidget(self.btn_disable_mod)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the High-Poly Mesh Scanner dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        if auto_scan:
            self.run_scan()

    def populate_report(self, report: Any) -> None:
        self.last_report = report
        self.table.setRowCount(len(report.items))
        for r, item in enumerate(report.items):
            sev_txt = {"high": "HIGH", "warning": "WARN", "ok": "OK"}[item.severity]
            sev_col = {
                "high": PALETTE["coral"],
                "warning": PALETTE["amber_light"],
                "ok": PALETTE["emerald_light"],
            }[item.severity]
            sev_cell = QtWidgets.QTableWidgetItem(sev_txt)
            sev_cell.setForeground(QtGui.QColor(sev_col))
            poly_cell = QtWidgets.QTableWidgetItem(f"{item.max_lod_polys:,}")
            poly_cell.setForeground(QtGui.QColor(sev_col))
            vert_cell = QtWidgets.QTableWidgetItem(f"{item.max_lod_vertices:,}")
            kind_cell = QtWidgets.QTableWidgetItem(f"{item.mesh_kind} ({item.mesh_count})")
            owner_cell = QtWidgets.QTableWidgetItem(item.owner or "(unmanaged)")
            owner_cell.setData(QtCore.Qt.ItemDataRole.UserRole, item.owner)
            owner_cell.setForeground(
                QtGui.QColor(PALETTE["sky"] if item.owner else PALETTE["text_muted"])
            )
            path_cell = QtWidgets.QTableWidgetItem(item.rel_path)
            for c, cell in enumerate((sev_cell, poly_cell, vert_cell, kind_cell, owner_cell, path_cell)):
                self.table.setItem(r, c, cell)

        self.btn_disable_mod.setEnabled(any(i.owner for i in report.items))
        flagged = report.high_count + report.warning_count
        self.feedback_label.setText(
            f"Scanned {report.scanned_packages} .package file(s): {report.mesh_packages} with meshes, "
            f"{flagged} above {report.threshold:,} polys ({report.high_count} high, {report.warning_count} warning)."
        )

    def run_scan(self) -> None:
        self.btn_scan.setEnabled(False)
        self.btn_disable_mod.setEnabled(False)
        self.feedback_label.setText("Scanning GEOM & MLOD meshes inside Mods/...")
        threshold = int(self.threshold_spin.value())
        inc_all = self.include_all_cb.isChecked()
        worker = _WorkerThread(
            lambda: self.controller.scan_high_poly(threshold=threshold, include_all=inc_all),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_scan.setEnabled(True)

        def _ok(rep: Any) -> None:
            _cleanup()
            self.populate_report(rep)

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def disable_selected_mod(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            self.feedback_label.setText("Select a managed mod row first.")
            return
        owner_cell = self.table.item(row, 4)
        slug = owner_cell.data(QtCore.Qt.ItemDataRole.UserRole) if owner_cell else None
        if not slug:
            self.feedback_label.setText("Selected package is unmanaged; adopt it first to toggle.")
            return
        try:
            mod = self.controller.db.get_mod(str(slug))
            if mod is not None and mod.enabled:
                self.controller.toggle_mod(str(slug))
            if self._on_changed is not None:
                self._on_changed()
            self.feedback_label.setText(f"Disabled high-poly mod '{slug}'.")
            self.populate_report(
                self.controller.scan_high_poly(
                    threshold=int(self.threshold_spin.value()),
                    include_all=self.include_all_cb.isChecked(),
                )
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class PackDisablerDialog(QtWidgets.QDialog):
    """Modal Sims 4 Pack Disabler generating the exact `-disablepacks:...` Steam Launch Options flag."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._disabled_codes: set[str] = set(controller.get_disabled_packs())
        self._all_packs = [p for p, _ in controller.list_packs()]

        self.setWindowTitle(f"Pack Disabler (-disablepacks) — {__app_name__}")
        self.resize(740, 560)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        hint = QtWidgets.QLabel(
            "Check any Sims 4 pack(s) you want to disable, then copy the generated flag into "
            "Steam → The Sims 4 → Properties → General → Launch Options."
        )
        hint.setObjectName("BannerSubtitle")
        hint.setWordWrap(True)
        root.addWidget(hint)

        flt = QtWidgets.QHBoxLayout()
        flt.setSpacing(8)
        self.search_input = QtWidgets.QLineEdit()
        self.search_input.setPlaceholderText("Filter packs by code or name (e.g. EP09, Batuu, Dust)...")
        self.search_input.textChanged.connect(self._populate_list)
        flt.addWidget(self.search_input, 1)

        self.kind_combo = QtWidgets.QComboBox()
        self.kind_combo.addItems(["All", "Expansion", "Game Pack", "Stuff Pack", "Kit", "Free Pack"])
        self.kind_combo.currentTextChanged.connect(lambda _: self._populate_list())
        flt.addWidget(self.kind_combo)
        root.addLayout(flt)

        self.packs_list = QtWidgets.QListWidget()
        self.packs_list.setItemDelegate(_NoFocusDelegate(self.packs_list))
        self.packs_list.itemChanged.connect(self._on_item_changed)
        root.addWidget(self.packs_list, 1)

        custom_row = QtWidgets.QHBoxLayout()
        custom_row.setSpacing(8)
        custom_row.addWidget(QtWidgets.QLabel("Extra Pack Code(s):"))
        self.custom_input = QtWidgets.QLineEdit()
        self.custom_input.setPlaceholderText("Optional future codes, e.g. EP20, SP65")
        self.custom_input.textChanged.connect(lambda _: self._refresh_flag_preview())
        custom_row.addWidget(self.custom_input, 1)
        root.addLayout(custom_row)

        flag_box = QtWidgets.QGroupBox("Steam Launch Options Flag")
        flag_layout = QtWidgets.QHBoxLayout(flag_box)
        self.flag_output = QtWidgets.QLineEdit()
        self.flag_output.setReadOnly(True)
        self.flag_output.setPlaceholderText("(no packs disabled — all installed packs will load)")
        flag_layout.addWidget(self.flag_output, 1)

        self.btn_copy = _make_btn(
            "Copy Flag",
            "save",
            description="Copy the generated -disablepacks Steam Launch Options flag to your clipboard",
        )
        self.btn_copy.clicked.connect(self._on_copy)
        flag_layout.addWidget(self.btn_copy)
        root.addWidget(flag_box)

        self.feedback_label = QtWidgets.QLabel("")
        self.feedback_label.setObjectName("BannerSubtitle")
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        btn_clear = _make_btn(
            "Enable All Packs",
            "update",
            description="Uncheck all packs so every installed Sims 4 pack loads normally",
        )
        btn_clear.clicked.connect(self._on_clear_all)
        bar.addWidget(btn_clear)
        bar.addStretch(1)

        btn_cancel = _make_plain_btn(
            "Close",
            description="Close the Pack Disabler dialog",
            shortcut="Esc",
        )
        btn_cancel.clicked.connect(self.accept)
        bar.addWidget(btn_cancel)

        self.btn_save = _make_btn(
            "Save Selection",
            "check",
            variant="primary",
            description="Persist your disabled pack list so Play Sims 4 applies it automatically",
            shortcut="Ctrl+S",
        )
        self.btn_save.setShortcut(QtGui.QKeySequence("Ctrl+S"))
        self.btn_save.clicked.connect(self._on_save)
        bar.addWidget(self.btn_save)
        root.addLayout(bar)

        self._populate_list()
        self._refresh_flag_preview()

    def _populate_list(self) -> None:
        self.packs_list.blockSignals(True)
        self.packs_list.clear()
        needle = self.search_input.text().strip().lower()
        kind = self.kind_combo.currentText()
        for pack in self._all_packs:
            if kind != "All" and pack.kind != kind:
                continue
            if needle and needle not in pack.code.lower() and needle not in pack.name.lower():
                continue
            item = QtWidgets.QListWidgetItem(f"{pack.code}  —  {pack.name}  [{pack.kind}]")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, pack.code)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                QtCore.Qt.CheckState.Checked
                if pack.code in self._disabled_codes
                else QtCore.Qt.CheckState.Unchecked
            )
            self.packs_list.addItem(item)
        self.packs_list.blockSignals(False)

    def _on_item_changed(self, item: QtWidgets.QListWidgetItem) -> None:
        code = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
        if not code:
            return
        if item.checkState() == QtCore.Qt.CheckState.Checked:
            self._disabled_codes.add(code)
        else:
            self._disabled_codes.discard(code)
        self._refresh_flag_preview()

    def _combined_codes(self) -> list[str]:
        from llamapkg.packs import parse_pack_codes

        codes = list(self._disabled_codes)
        extra = self.custom_input.text().strip()
        if extra:
            codes.extend(parse_pack_codes(extra))
        return parse_pack_codes(codes)

    def _refresh_flag_preview(self) -> None:
        from llamapkg.packs import build_disable_packs_flag

        try:
            codes = self._combined_codes()
            flag = build_disable_packs_flag(codes)
            self.flag_output.setText(flag)
            self.btn_copy.setEnabled(bool(flag))
            self.feedback_label.setText(
                f"{len(codes)} pack(s) disabled." if codes else "All packs enabled."
            )
        except ValueError as exc:
            self.feedback_label.setText(f"Invalid custom code: {exc}")
            self.btn_copy.setEnabled(False)

    def _on_clear_all(self) -> None:
        self._disabled_codes.clear()
        self.custom_input.clear()
        self._populate_list()
        self._refresh_flag_preview()

    def _on_copy(self) -> None:
        flag = self.flag_output.text().strip()
        if not flag:
            return
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(flag)
        self.feedback_label.setText(f"Copied to clipboard: {flag}")

    def _on_save(self) -> None:
        try:
            codes = self._combined_codes()
            saved, flag = self.controller.set_disabled_packs(codes)
            self._disabled_codes = set(saved)
            self.custom_input.clear()
            self._all_packs = [p for p, _ in self.controller.list_packs()]
            self._populate_list()
            self.flag_output.setText(flag)
            self.feedback_label.setText(
                f"Saved {len(saved)} disabled pack(s)." if saved else "Saved: all packs enabled."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class QuickPreviewDialog(QtWidgets.QDialog):
    """Keyboard-driven Quick Preview Lightbox (`P`, ←/→, Space, D, I, Esc) for Mods & Tray items."""

    def __init__(
        self,
        controller: LlamaPkgController,
        *,
        kind: str,  # "mod" | "tray"
        slugs: list[str],
        start_slug: str | None = None,
        parent: QtWidgets.QWidget | None = None,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.kind = kind
        self.slugs = list(slugs)
        self._on_changed = on_changed
        self.index = 0
        if start_slug and start_slug in self.slugs:
            self.index = self.slugs.index(start_slug)

        self.setWindowTitle(
            f"Quick Preview ({'Mods' if kind == 'mod' else 'Tray'}) — {__app_name__}"
        )
        self.resize(740, 600)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(10)
        self.counter_label = QtWidgets.QLabel("")
        self.counter_label.setObjectName("BannerSubtitle")
        hdr.addWidget(self.counter_label)

        self.title_label = QtWidgets.QLabel("")
        self.title_label.setStyleSheet("font-weight: 700; font-size: 16px;")
        self.title_label.setWordWrap(True)
        hdr.addWidget(self.title_label, 1)

        self.state_pill = QtWidgets.QLabel("")
        self.state_pill.setObjectName("StatusPill")
        hdr.addWidget(self.state_pill)
        root.addLayout(hdr)

        self.image_label = QtWidgets.QLabel()
        self.image_label.setObjectName("ModCardCover")
        self.image_label.setMinimumSize(560, 360)
        self.image_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.image_label, 1)

        self.meta_label = QtWidgets.QLabel("")
        self.meta_label.setObjectName("BannerSubtitle")
        self.meta_label.setWordWrap(True)
        self.meta_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        root.addWidget(self.meta_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_prev = _make_plain_btn(
            "◀ Previous (←)",
            accessible_name="Previous Item",
            description="Preview the previous item in the list",
            shortcut="Left",
        )
        self.btn_prev.clicked.connect(self.prev_item)
        bar.addWidget(self.btn_prev)

        self.btn_next = _make_plain_btn(
            "Next (→) ▶",
            accessible_name="Next Item",
            description="Preview the next item in the list",
            shortcut="Right",
        )
        self.btn_next.clicked.connect(self.next_item)
        bar.addWidget(self.btn_next)

        bar.addStretch(1)

        self.btn_toggle: QtWidgets.QPushButton | None = None
        if self.kind == "mod":
            self.btn_toggle = _make_btn(
                "Toggle (Space)",
                "mods",
                variant="primary",
                accessible_name="Toggle Mod Enabled State",
                description="Enable or disable the currently previewed mod",
                shortcut="Space",
            )
            self.btn_toggle.clicked.connect(self.toggle_current)
            bar.addWidget(self.btn_toggle)

        self.btn_info = _make_btn(
            "Info (I)",
            "info",
            accessible_name="Inspect Item Details",
            description="Open the full File and Metadata Inspector for this item",
            shortcut="I",
        )
        self.btn_info.clicked.connect(self.open_info_current)
        bar.addWidget(self.btn_info)

        self.btn_trash = _make_btn(
            "Trash (D)",
            "trash",
            variant="danger",
            accessible_name="Move to Trash",
            description="Move the currently previewed item to recoverable Trash",
            shortcut="D",
        )
        self.btn_trash.clicked.connect(self.trash_current)
        bar.addWidget(self.btn_trash)

        btn_close = _make_plain_btn(
            "Close (Esc)",
            accessible_name="Close Quick Preview",
            description="Close the Quick Preview Lightbox",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self.refresh_view()

    @property
    def current_slug(self) -> str | None:
        if not self.slugs or not (0 <= self.index < len(self.slugs)):
            return None
        return self.slugs[self.index]

    def refresh_view(self) -> None:
        slug = self.current_slug
        has_items = slug is not None
        multi = len(self.slugs) > 1
        self.btn_prev.setEnabled(multi)
        self.btn_next.setEnabled(multi)
        self.btn_info.setEnabled(has_items)
        self.btn_trash.setEnabled(has_items)
        if self.btn_toggle is not None:
            self.btn_toggle.setEnabled(has_items)

        if slug is None:
            self.counter_label.setText("[0 / 0]")
            self.title_label.setText("No items left to preview")
            self.state_pill.setText("Empty")
            self.image_label.setPixmap(
                make_qt_icon("mods" if self.kind == "mod" else "tray", QtGui).pixmap(72, 72)
            )
            self.meta_label.setText("Press Esc to close.")
            return

        self.counter_label.setText(f"[{self.index + 1} / {len(self.slugs)}]")

        if self.kind == "mod":
            mod = self.controller.db.get_mod(slug)
            if mod is None:
                self.slugs.pop(self.index)
                if self.index >= len(self.slugs):
                    self.index = max(0, len(self.slugs) - 1)
                self.refresh_view()
                return
            self.title_label.setText(f"{mod.name}  ({mod.slug})")
            self.state_pill.setText("● ON" if mod.enabled else "○ OFF")
            cover_path = self.controller.get_mod_cover_path(mod.slug)
            self._set_cover_pixmap(cover_path, fallback="mods")
            cats = ", ".join(mod.categories) if mod.categories else "uncategorized"
            self.meta_label.setText(
                f"Version: {mod.version}  ·  Categories: {cats}  ·  "
                f"Source: {mod.source_provider}  ·  {len(mod.files)} file(s)"
            )
        else:
            try:
                info = self.controller.inspect_tray_item(slug)
            except ValueError:
                self.slugs.pop(self.index)
                if self.index >= len(self.slugs):
                    self.index = max(0, len(self.slugs) - 1)
                self.refresh_view()
                return
            it = info.item
            self.title_label.setText(f"{it.name}  ({it.slug})")
            self.state_pill.setText(f"{info.kind} · {it.deploy_mode}")
            self._set_cover_pixmap(info.cover_path, fallback="tray")
            parts = [
                f"{len(info.files)} file(s) ({format_size_bytes(info.total_size_bytes)})",
            ]
            if info.creator:
                parts.append(f"Creator: {info.creator}")
            if info.description:
                parts.append(info.description[:140])
            self.meta_label.setText("  ·  ".join(parts))

    def _set_cover_pixmap(self, cover_path: Path | None, *, fallback: str) -> None:
        if cover_path is not None and cover_path.is_file():
            pix = QtGui.QPixmap(str(cover_path))
            if not pix.isNull():
                self.image_label.setPixmap(
                    pix.scaled(
                        620,
                        380,
                        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        self.image_label.setPixmap(make_qt_icon(fallback, QtGui).pixmap(84, 84))

    def next_item(self) -> None:
        if len(self.slugs) <= 1:
            return
        self.index = (self.index + 1) % len(self.slugs)
        self.refresh_view()

    def prev_item(self) -> None:
        if len(self.slugs) <= 1:
            return
        self.index = (self.index - 1) % len(self.slugs)
        self.refresh_view()

    def toggle_current(self) -> None:
        slug = self.current_slug
        if self.kind != "mod" or slug is None:
            return
        try:
            self.controller.toggle_mod(slug)
            if self._on_changed is not None:
                self._on_changed()
            self.refresh_view()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def trash_current(self) -> None:
        slug = self.current_slug
        if slug is None:
            return
        try:
            if self.kind == "mod":
                self.controller.remove_mod(slug)
            else:
                self.controller.remove_tray_item(slug)
            self.slugs.pop(self.index)
            if self.index >= len(self.slugs):
                self.index = max(0, len(self.slugs) - 1)
            if self._on_changed is not None:
                self._on_changed()
            self.refresh_view()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def open_info_current(self) -> None:
        slug = self.current_slug
        if slug is None:
            return
        try:
            if self.kind == "mod":
                ModInfoDialog(self.controller, slug, self, on_changed=self.refresh_all).exec()
            else:
                TrayInfoDialog(self.controller, slug, self).exec()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def keyPressEvent(self, event: Any) -> None:
        key = event.key()
        if key in (QtCore.Qt.Key.Key_Right, QtCore.Qt.Key.Key_Down):
            self.next_item()
            return
        if key in (QtCore.Qt.Key.Key_Left, QtCore.Qt.Key.Key_Up):
            self.prev_item()
            return
        if key == QtCore.Qt.Key.Key_Space and self.kind == "mod":
            self.toggle_current()
            return
        if key in (QtCore.Qt.Key.Key_D, QtCore.Qt.Key.Key_Delete):
            self.trash_current()
            return
        if key == QtCore.Qt.Key.Key_I:
            self.open_info_current()
            return
        if key in (QtCore.Qt.Key.Key_P, QtCore.Qt.Key.Key_Escape):
            self.accept()
            return
        super().keyPressEvent(event)


class SavesBackupDialog(QtWidgets.QDialog):
    """Modal Sims 4 Saves Backup & Rollback dialog (`The Sims 4/saves/`)."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._workers: list[_WorkerThread] = []

        self.setWindowTitle(f"Saves Backup & Rollback — {__app_name__}")
        self.resize(840, 540)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        # Live saves header card
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.live_summary_label = QtWidgets.QLabel("")
        self.live_summary_label.setObjectName("BannerSubtitle")
        self.live_summary_label.setWordWrap(True)
        top.addWidget(self.live_summary_label, 1)

        btn_open_saves = _make_btn(
            "Open Saves Folder",
            "folder",
            description="Open The Sims 4/saves/ folder in your default file manager",
        )
        btn_open_saves.clicked.connect(self._on_open_saves)
        top.addWidget(btn_open_saves)
        root.addLayout(top)

        # New backup creation bar
        create_row = QtWidgets.QHBoxLayout()
        create_row.setSpacing(8)
        self.label_input = QtWidgets.QLineEdit()
        self.label_input.setPlaceholderText("Optional backup label (e.g. Before Patch, Legacy Gen 3)...")
        set_qt_a11y(
            self.label_input,
            name="Save Backup Label",
            description="Optional descriptive label for the new saves backup snapshot.",
        )
        create_row.addWidget(self.label_input, 1)

        self.include_ver_cb = QtWidgets.QCheckBox("Include .ver0–.ver4")
        self.include_ver_cb.setChecked(True)
        set_qt_a11y(
            self.include_ver_cb,
            name="Include versioned .ver0 through .ver4 save files",
            description="Include Sims 4 automatic rollback version files alongside primary .save slots.",
        )
        create_row.addWidget(self.include_ver_cb)

        self.btn_backup = _make_btn(
            "Create Backup Now",
            "save",
            variant="primary",
            description="Create a timestamped compressed backup snapshot of The Sims 4/saves/",
        )
        self.btn_backup.clicked.connect(self.create_backup_now)
        create_row.addWidget(self.btn_backup)
        root.addLayout(create_row)

        # Stored backups table
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(
            ["Label", "Created (UTC)", "Slots / Files", "Zip Size", "Backup ID"]
        )
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel(
            "Restoring a backup automatically snapshots your current saves first so rollbacks are always reversible."
        )
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.btn_restore = _make_btn(
            "Restore Selected",
            "adopt",
            variant="amber",
            description="Restore the selected save backup after creating an automatic safety snapshot",
        )
        self.btn_restore.clicked.connect(self.restore_selected)
        bar.addWidget(self.btn_restore)

        self.btn_delete = _make_btn(
            "Delete Backup",
            "trash",
            variant="danger",
            description="Permanently delete the selected save backup archive",
        )
        self.btn_delete.clicked.connect(self.delete_selected)
        bar.addWidget(self.btn_delete)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Saves Backup and Rollback dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)
        root.addLayout(bar)

        self.refresh()

    def refresh(self) -> None:
        sdir = self.controller.saves_dir
        slots = self.controller.list_save_slots()
        total_live = sum(s.size_bytes for s in slots)
        self.live_summary_label.setText(
            f"Saves folder: {sdir or '(not detected)'} — {len(slots)} primary slot(s) "
            f"({format_size_bytes(total_live)})"
        )

        backups = self.controller.list_save_backups()
        self.table.setRowCount(len(backups))
        for r, b in enumerate(backups):
            lbl_cell = QtWidgets.QTableWidgetItem(b.label)
            lbl_cell.setData(QtCore.Qt.ItemDataRole.UserRole, b.backup_id)
            dt_cell = QtWidgets.QTableWidgetItem(b.created_at[:19].replace("T", " "))
            dt_cell.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            cnt_cell = QtWidgets.QTableWidgetItem(f"{b.slot_count} slot(s) · {b.file_count}f")
            sz_cell = QtWidgets.QTableWidgetItem(format_size_bytes(b.archive_size_bytes))
            sz_cell.setForeground(QtGui.QColor(PALETTE["sky"]))
            id_cell = QtWidgets.QTableWidgetItem(b.backup_id)
            id_cell.setForeground(QtGui.QColor(PALETTE["text_muted"]))
            for c, cell in enumerate((lbl_cell, dt_cell, cnt_cell, sz_cell, id_cell)):
                self.table.setItem(r, c, cell)

        has_items = bool(backups)
        self.btn_restore.setEnabled(has_items)
        self.btn_delete.setEnabled(has_items)

    def _selected_backup_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        return str(cell.data(QtCore.Qt.ItemDataRole.UserRole)) if cell else None

    def _on_open_saves(self) -> None:
        ok, msg = self.controller.open_saves_folder()
        self.feedback_label.setText(msg)
        if not ok:
            QtWidgets.QMessageBox.warning(self, __app_name__, msg)

    def create_backup_now(self, *, sync: bool = False) -> None:
        label = self.label_input.text().strip() or None
        inc_ver = self.include_ver_cb.isChecked()
        if sync:
            rec = self.controller.create_save_backup(label=label, include_versions=inc_ver)
            self.label_input.clear()
            self.refresh()
            self.feedback_label.setText(
                f"Created backup '{rec.label}' ({rec.slot_count} slot(s), {format_size_bytes(rec.archive_size_bytes)})."
            )
            return

        self.btn_backup.setEnabled(False)
        self.feedback_label.setText("Creating compressed backup of The Sims 4/saves/...")
        worker = _WorkerThread(
            lambda: self.controller.create_save_backup(label=label, include_versions=inc_ver),
            self,
        )
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.btn_backup.setEnabled(True)

        def _ok(rec: Any) -> None:
            _cleanup()
            self.label_input.clear()
            self.refresh()
            self.feedback_label.setText(
                f"Created backup '{rec.label}' ({rec.slot_count} slot(s), {rec.file_count}f, "
                f"{format_size_bytes(rec.archive_size_bytes)})."
            )

        def _err(msg: str) -> None:
            _cleanup()
            self.feedback_label.setText(f"Error: {msg}")

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def restore_selected(self, *, skip_confirm: bool = False) -> None:
        bid = self._selected_backup_id()
        if not bid:
            self.feedback_label.setText("Select a save backup to restore first.")
            return
        if not skip_confirm:
            ans = QtWidgets.QMessageBox.question(
                self,
                "Restore Sims 4 Saves",
                f"Restore save backup {bid!r} into The Sims 4/saves/?\n\n"
                "LlamaPkg will automatically create a safety backup of your current saves first.",
            )
            if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        try:
            res = self.controller.restore_save_backup(bid, create_safety_backup=True)
            self.refresh()
            safety_note = (
                f" Safety backup created: {res.safety_backup.backup_id}."
                if res.safety_backup is not None
                else ""
            )
            self.feedback_label.setText(
                f"Restored {res.restored_files} save file(s) from '{res.backup.label}'.{safety_note}"
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def delete_selected(self) -> None:
        bid = self._selected_backup_id()
        if not bid:
            self.feedback_label.setText("Select a save backup to delete first.")
            return
        try:
            rec = self.controller.delete_save_backup(bid)
            self.refresh()
            self.feedback_label.setText(f"Deleted save backup '{rec.label}'.")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))


class PatchDayDialog(QtWidgets.QDialog):
    """Modal Patch Day Safe Mode preview & executor (whole script mods + transitive dependency cascade)."""

    def __init__(
        self,
        controller: LlamaPkgController,
        parent: QtWidgets.QWidget | None = None,
        *,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._on_changed = on_changed
        self.last_report: Any = None

        self.setWindowTitle(f"Patch Day Safe Mode — {__app_name__}")
        self.resize(840, 540)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Safely disable every whole mod containing a .ts4script file (including its companion .package files) "
            "plus any mod that transitively requires them, while keeping pure CAS / Build-Buy CC active."
        )
        intro.setObjectName("BannerSubtitle")
        intro.setWordWrap(True)
        root.addWidget(intro)

        # Safety checkboxes
        opts = QtWidgets.QHBoxLayout()
        opts.setSpacing(12)
        self.save_profile_cb = QtWidgets.QCheckBox("Save 'pre-patch-day' restore profile")
        self.save_profile_cb.setChecked(True)
        opts.addWidget(self.save_profile_cb)

        self.backup_saves_cb = QtWidgets.QCheckBox("Backup The Sims 4/saves/ first")
        self.backup_saves_cb.setChecked(True)
        opts.addWidget(self.backup_saves_cb)

        self.clear_cache_cb = QtWidgets.QCheckBox("Clear localthumbcache.package")
        self.clear_cache_cb.setChecked(True)
        opts.addWidget(self.clear_cache_cb)
        opts.addStretch(1)
        root.addLayout(opts)

        # Preview table
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setItemDelegate(_NoFocusDelegate(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setHorizontalHeaderLabels(["Type", "Mod (Slug)", "Files", "Reason"])
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.feedback_label = QtWidgets.QLabel("")
        self.feedback_label.setObjectName("BannerSubtitle")
        self.feedback_label.setWordWrap(True)
        root.addWidget(self.feedback_label)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        btn_opt = _make_btn(
            "Re-Enable Mods in Options.ini",
            "settings",
            description=(
                "After a Sims 4 patch resets Game Options, set modsdisabled=0 and "
                "scriptmodsenabled=1 in Options.ini"
            ),
        )
        btn_opt.clicked.connect(self._on_fix_options_ini)
        bar.addWidget(btn_opt)

        bar.addStretch(1)
        btn_close = _make_plain_btn(
            "Close",
            description="Close the Patch Day Safe Mode dialog",
            shortcut="Esc",
        )
        btn_close.clicked.connect(self.accept)
        bar.addWidget(btn_close)

        self.btn_apply = _make_btn(
            "Enter Patch Day Safe Mode",
            "warning",
            variant="amber",
            description=(
                "Disable all whole script mods and transitively dependent mods while "
                "keeping pure CC active and saving a restore point"
            ),
        )
        self.btn_apply.clicked.connect(self.apply_safe_mode)
        bar.addWidget(self.btn_apply)
        root.addLayout(bar)

        self.refresh_preview()

    def refresh_preview(self) -> None:
        rep = self.controller.run_patch_day(dry_run=True)
        self.last_report = rep
        targets = rep.all_targets()
        self.table.setRowCount(len(targets))
        for r, item in enumerate(targets):
            kind_txt = "SCRIPT MOD" if item.is_script_mod else "CASCADE DEP"
            kind_col = PALETTE["coral"] if item.is_script_mod else PALETTE["amber_light"]
            k_cell = QtWidgets.QTableWidgetItem(kind_txt)
            k_cell.setForeground(QtGui.QColor(kind_col))
            name_cell = QtWidgets.QTableWidgetItem(f"{item.name} ({item.slug})")
            f_txt = (
                f"{len(item.script_files)} script, {item.package_count} pkg"
                if item.is_script_mod
                else f"{item.package_count} pkg"
            )
            f_cell = QtWidgets.QTableWidgetItem(f_txt)
            r_cell = QtWidgets.QTableWidgetItem(item.reason)
            r_cell.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            for c, cell in enumerate((k_cell, name_cell, f_cell, r_cell)):
                self.table.setItem(r, c, cell)

        self.btn_apply.setEnabled(bool(targets))
        if not targets:
            self.feedback_label.setText(
                f"Already in Patch Day Safe Mode: 0 enabled script mods ({rep.kept_cc_count} pure .package CC active)."
            )
        else:
            self.feedback_label.setText(
                f"Preview: will disable {len(rep.script_mods)} script mod(s) + "
                f"{len(rep.cascade_dependents)} dependent mod(s) via dependency graph; "
                f"{rep.kept_cc_count} pure .package CC mod(s) remain enabled."
            )

    def apply_safe_mode(self) -> None:
        try:
            rep = self.controller.run_patch_day(
                dry_run=False,
                save_restore_profile=self.save_profile_cb.isChecked(),
                backup_saves=self.backup_saves_cb.isChecked(),
                clear_cache=self.clear_cache_cb.isChecked(),
            )
            self.last_report = rep
            if self._on_changed is not None:
                self._on_changed()
            self.refresh_preview()
            notes = []
            if rep.saved_profile_name:
                notes.append(f"saved profile '{rep.saved_profile_name}'")
            if rep.save_backup_id:
                notes.append(f"backed up saves ({rep.save_backup_id})")
            if rep.cache_cleared:
                notes.append("cleared cache")
            extra = f" ({', '.join(notes)})" if notes else ""
            self.feedback_label.setText(
                f"Patch Day Safe Mode active: disabled {rep.total_to_disable} mod(s){extra}."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, __app_name__, str(exc))

    def _on_fix_options_ini(self) -> None:
        ok, msg = self.controller.fix_options_ini()
        self.feedback_label.setText(msg)
        if not ok:
            QtWidgets.QMessageBox.warning(self, __app_name__, msg)


class LlamaPkgQtWindow(QtWidgets.QMainWindow):
    """Main Qt6 window wrapping LlamaPkgController with the unified Moodlet Studio theme."""

    def __init__(self, controller: LlamaPkgController) -> None:
        super().__init__()
        self.controller = controller
        self._workers: list[_WorkerThread] = []

        self.setWindowTitle(f"{__app_name__} {__version__} (Qt6)")
        self.resize(1100, 720)
        self.setWindowIcon(make_qt_icon("app", QtGui))
        set_locale(self.controller.config.ui.language)
        self.apply_theme(self.controller.config.ui.theme)
        self.setAcceptDrops(True)

        central = QtWidgets.QWidget()
        root_layout = QtWidgets.QVBoxLayout(central)
        root_layout.setContentsMargins(14, 12, 14, 10)
        root_layout.setSpacing(10)

        # Unified brand header banner
        banner = QtWidgets.QFrame()
        banner.setObjectName("BrandBanner")
        banner_layout = QtWidgets.QHBoxLayout(banner)
        banner_layout.setContentsMargins(14, 10, 14, 10)
        banner_layout.setSpacing(12)

        emblem = QtWidgets.QLabel()
        emblem.setPixmap(make_qt_icon("app", QtGui).pixmap(34, 34))
        banner_layout.addWidget(emblem)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QtWidgets.QLabel(f"{__app_name__}")
        title_lbl.setObjectName("BannerTitle")
        self.header_label = QtWidgets.QLabel()
        self.header_label.setObjectName("BannerSubtitle")
        self.header_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.header_label)
        banner_layout.addLayout(title_col, 1)

        self.status_pill = QtWidgets.QLabel("0 / 0 active")
        self.status_pill.setObjectName("StatusPill")
        set_qt_a11y(
            self.status_pill,
            name="Active mods count",
            description="Number of enabled mods out of total installed mods",
        )
        banner_layout.addWidget(self.status_pill)

        self.game_ver_pill = QtWidgets.QLabel("")
        self.game_ver_pill.setObjectName("StatusPill")
        self.game_ver_pill.setVisible(False)
        set_qt_a11y(
            self.game_ver_pill,
            name="Detected Sims 4 game version",
            description="Installed Sims 4 patch version read from GameVersion.txt",
        )
        banner_layout.addWidget(self.game_ver_pill)

        self.bisect_pill = QtWidgets.QLabel("50/50 BISECT")
        self.bisect_pill.setObjectName("BisectPill")
        self.bisect_pill.setVisible(False)
        set_qt_a11y(
            self.bisect_pill,
            name="50/50 Bisect active",
            description="Indicates an active 50/50 mod troubleshooting session",
        )
        banner_layout.addWidget(self.bisect_pill)

        self.btn_shortcuts = _make_btn(
            "Shortcuts",
            "info",
            description="View all keyboard shortcuts and screen-reader accessibility tips",
            shortcut="F1",
        )
        self.btn_shortcuts.clicked.connect(self._on_show_shortcuts)
        banner_layout.addWidget(self.btn_shortcuts)

        self.btn_play_game = _make_btn(
            "Play Sims 4",
            "play",
            variant="primary",
            description="Launch The Sims 4 via Steam (clears stale cache & applies saved -disablepacks:... automatically)",
            shortcut="Ctrl+Return",
        )
        self.btn_play_game.clicked.connect(self._on_play_game)
        banner_layout.addWidget(self.btn_play_game)
        root_layout.addWidget(banner)

        # Automatic Sims 4 Patch Detected alert banner (shown when GameVersion.txt changed)
        self.patch_banner = QtWidgets.QFrame()
        self.patch_banner.setObjectName("BrandBanner")
        p_layout = QtWidgets.QHBoxLayout(self.patch_banner)
        p_layout.setContentsMargins(12, 8, 12, 8)
        p_layout.setSpacing(10)
        p_icon = QtWidgets.QLabel()
        p_icon.setPixmap(make_qt_icon("warning", QtGui).pixmap(20, 20))
        p_layout.addWidget(p_icon)
        self.patch_banner_label = QtWidgets.QLabel("")
        self.patch_banner_label.setWordWrap(True)
        self.patch_banner_label.setStyleSheet(f"color: {PALETTE['amber_light']}; font-weight: 600;")
        p_layout.addWidget(self.patch_banner_label, 1)

        btn_p_safe = _make_btn(
            "Enter Patch Day Safe Mode...",
            "warning",
            variant="amber",
            description="Open Patch Day Safe Mode to safely disable script mods and dependent mods after this Sims 4 update",
            shortcut="Ctrl+Shift+P",
        )
        btn_p_safe.clicked.connect(self._on_patch_day)
        p_layout.addWidget(btn_p_safe)

        btn_p_ack = _make_plain_btn(
            "Acknowledge Patch",
            description="Record the new Sims 4 GameVersion.txt patch as acknowledged and dismiss this alert",
        )
        btn_p_ack.clicked.connect(self._on_acknowledge_patch)
        p_layout.addWidget(btn_p_ack)

        self.patch_banner.setVisible(False)
        root_layout.addWidget(self.patch_banner)

        # Live ~/Downloads Watcher banner (shown when new Sims 4 archives finish downloading)
        self.downloads_banner = QtWidgets.QFrame()
        self.downloads_banner.setObjectName("BrandBanner")
        dl_layout = QtWidgets.QHBoxLayout(self.downloads_banner)
        dl_layout.setContentsMargins(12, 8, 12, 8)
        dl_layout.setSpacing(10)
        dl_icon = QtWidgets.QLabel()
        dl_icon.setPixmap(make_qt_icon("downloads", QtGui).pixmap(20, 20))
        dl_layout.addWidget(dl_icon)
        self.downloads_banner_label = QtWidgets.QLabel("")
        self.downloads_banner_label.setWordWrap(True)
        self.downloads_banner_label.setStyleSheet(f"color: {PALETTE['sky']}; font-weight: 600;")
        dl_layout.addWidget(self.downloads_banner_label, 1)

        btn_dl_import = _make_btn(
            "Review && Import",
            "downloads",
            variant="primary",
            description="Match newly downloaded archives against linked mods or select one to install",
        )
        btn_dl_import.clicked.connect(self._on_downloads_banner_review)
        dl_layout.addWidget(btn_dl_import)

        btn_dl_dismiss = _make_plain_btn(
            "Dismiss",
            description="Dismiss this newly downloaded archives notification",
        )
        btn_dl_dismiss.clicked.connect(self._on_dismiss_downloads_banner)
        dl_layout.addWidget(btn_dl_dismiss)

        self.downloads_banner.setVisible(False)
        root_layout.addWidget(self.downloads_banner)

        self._known_download_sigs: set[tuple[str, int, int]] = set()
        self._pending_download_files: list[Path] = []
        self._pending_download_sigs: set[tuple[str, int, int]] = set()
        self._seed_downloads_watcher()
        self._downloads_timer = QtCore.QTimer(self)
        self._downloads_timer.setInterval(5000)
        self._downloads_timer.timeout.connect(self.poll_downloads_watcher)
        self._downloads_timer.start()

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setIconSize(QtCore.QSize(18, 18))
        set_qt_a11y(
            self.tabs,
            name="Main navigation tabs",
            description="Switch between Mods, Tray, Doctor and Conflicts, LastException Logs, Profiles and Bisect, and Settings using Ctrl+1 through Ctrl+6",
        )
        root_layout.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_mods_tab(), make_qt_icon("mods", QtGui), "Mods")
        self.tabs.addTab(self._build_tray_tab(), make_qt_icon("tray", QtGui), "Tray")
        self.tabs.addTab(
            self._build_diagnostics_tab(), make_qt_icon("doctor", QtGui), "Doctor && Conflicts"
        )
        self.tabs.addTab(
            self._build_logs_tab(), make_qt_icon("logs", QtGui), "LastException Logs"
        )
        self.tabs.addTab(
            self._build_profiles_bisect_tab(),
            make_qt_icon("profiles", QtGui),
            "Profiles && 50/50 Bisect",
        )
        self.tabs.addTab(
            self._build_settings_tab(),
            make_qt_icon("settings", QtGui),
            "Settings",
        )
        tab_tips = [
            "Manage installed Sims 4 mods (Ctrl+1)",
            "Manage Tray lots, rooms, and households (Ctrl+2)",
            "Run Doctor checks, DBPF conflict scans, duplicate finder, and high-poly scanner (Ctrl+3)",
            "Inspect The Sims 4 LastException and crash logs (Ctrl+4)",
            "Manage mod profiles, lockfiles, pack disabler, saves backups, Patch Day Safe Mode, and 50/50 bisect (Ctrl+5)",
            "Configure folders, deployment mode, toolkit preference, API credentials, and desktop launcher (Ctrl+6)",
        ]
        for idx, tip in enumerate(tab_tips):
            self.tabs.setTabToolTip(idx, tip)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.setCentralWidget(central)
        set_qt_a11y(
            self.statusBar(),
            name="Application status bar",
            description="Live status notifications and operation feedback",
        )
        self.statusBar().showMessage(
            f"{__app_name__} {__version__} ({QT_BINDING}) — Ready (press F1 for keyboard shortcuts)"
        )
        self._shortcuts: list[QtGui.QShortcut] = []
        self._setup_shortcuts()
        self.refresh_all()
        self._load_settings_fields()

    def _on_show_shortcuts(self) -> None:
        dialog = ShortcutsHelpDialog(self)
        dialog.exec()

    def _on_tab_changed(self, index: int) -> None:
        tab_label = strip_mnemonic(self.tabs.tabText(index))
        self.statusBar().showMessage(
            f"Switched to {tab_label} tab (Tab {index + 1} of {self.tabs.count()})."
        )
        if index == 3:
            self._on_inspect_logs()

    def _bind_shortcut(self, seq: str, handler: Callable[[], None]) -> None:
        sc = QtGui.QShortcut(QtGui.QKeySequence(seq), self)
        sc.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)
        sc.activated.connect(handler)
        self._shortcuts.append(sc)

    def _setup_shortcuts(self) -> None:
        for i in range(6):
            self._bind_shortcut(f"Ctrl+{i + 1}", lambda idx=i: self.tabs.setCurrentIndex(idx))
        self._bind_shortcut("F1", self._on_show_shortcuts)
        self._bind_shortcut("Ctrl+?", self._on_show_shortcuts)
        self._bind_shortcut("Ctrl+Shift+/", self._on_show_shortcuts)
        self._bind_shortcut("Ctrl+Q", self.close)
        self._bind_shortcut("Ctrl+Return", self._on_play_game)
        self._bind_shortcut("F9", self._on_play_game)
        self._bind_shortcut("Ctrl+F", self._shortcut_focus_search)
        self._bind_shortcut("F5", self._shortcut_refresh)
        self._bind_shortcut("Ctrl+R", self._shortcut_refresh)
        self._bind_shortcut("Ctrl+O", self._shortcut_add_archive)
        self._bind_shortcut("Ctrl+Shift+O", self._shortcut_add_folder)
        self._bind_shortcut("Ctrl+I", self._shortcut_install_or_scan)
        self._bind_shortcut("Ctrl+U", self._on_check_updates)
        self._bind_shortcut("Ctrl+D", self._on_import_downloads)
        self._bind_shortcut("Ctrl+Shift+A", self._on_adopt)
        self._bind_shortcut("Ctrl+M", self._on_match_curseforge)
        self._bind_shortcut("Ctrl+L", self._shortcut_open_folder)
        self._bind_shortcut("Ctrl+Shift+T", self._on_open_trash)
        self._bind_shortcut("Ctrl+E", self._on_edit_selected)
        self._bind_shortcut("Ctrl+Shift+I", self._shortcut_inspect)
        self._bind_shortcut("Ctrl+G", self._shortcut_toggle_view_mode)
        self._bind_shortcut("Ctrl+Shift+D", self._shortcut_run_doctor)
        self._bind_shortcut("Ctrl+Shift+P", self._on_patch_day)
        self._bind_shortcut("Ctrl+Shift+B", self._on_saves_backup)
        self._bind_shortcut("Ctrl+S", self._shortcut_save)
        self._bind_shortcut("Ctrl+A", self._shortcut_select_all)

    def _shortcut_focus_search(self) -> None:
        idx = self.tabs.currentIndex()
        if idx == 1:
            self.tray_search_input.setFocus()
            self.tray_search_input.selectAll()
        else:
            if idx != 0:
                self.tabs.setCurrentIndex(0)
            self.search_input.setFocus()
            self.search_input.selectAll()

    def _shortcut_refresh(self) -> None:
        idx = self.tabs.currentIndex()
        if idx == 2:
            self._on_run_doctor(False)
        elif idx == 3:
            self._on_inspect_logs()
        elif idx == 5:
            self._load_settings_fields()
        else:
            self.refresh_all()
            self.statusBar().showMessage("Refreshed current view.")

    def _shortcut_add_archive(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._on_add_tray_archive()
        else:
            self._on_add_mod()

    def _shortcut_add_folder(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._on_add_tray_folder()
        else:
            self._on_add_mod_folder()

    def _shortcut_install_or_scan(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._on_scan_tray()
        else:
            self._on_remote_install()

    def _shortcut_open_folder(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._on_open_tray_folder()
        else:
            self._on_open_mods_folder()

    def _shortcut_inspect(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._on_inspect_tray_selected()
        else:
            self._on_inspect_selected()

    def _shortcut_toggle_view_mode(self) -> None:
        idx = self.tabs.currentIndex()
        if idx == 1:
            next_mode = "list" if self._tray_view_mode == "grid" else "grid"
            self.set_tray_view_mode(next_mode)
            self.statusBar().showMessage(f"Tray view switched to {next_mode} view.")
        else:
            if idx != 0:
                self.tabs.setCurrentIndex(0)
            next_mode = "list" if self._view_mode == "grid" else "grid"
            self.set_mods_view_mode(next_mode)
            self.statusBar().showMessage(f"Mods view switched to {next_mode} view.")

    def _shortcut_run_doctor(self) -> None:
        self.tabs.setCurrentIndex(2)
        self._on_run_doctor(False)

    def _shortcut_save(self) -> None:
        idx = self.tabs.currentIndex()
        if idx == 5:
            self._on_save_settings()
        elif idx == 4:
            self._on_save_profile()

    def _shortcut_select_all(self) -> None:
        focus = QtWidgets.QApplication.focusWidget()
        if isinstance(focus, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            focus.selectAll()
            return
        idx = self.tabs.currentIndex()
        if idx == 0:
            self.select_all_visible_mods()
        elif idx == 1:
            self.select_all_visible_tray()

    def _run_async(
        self,
        busy_message: str,
        fn: Callable[[], Any],
        on_done: Callable[[Any], None],
    ) -> None:
        self.statusBar().showMessage(busy_message)
        worker = _WorkerThread(fn, self)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)

        def _ok(result: Any) -> None:
            _cleanup()
            on_done(result)

        def _err(message: str) -> None:
            _cleanup()
            self._show_error(message)

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def _show_error(self, message: str) -> None:
        self.statusBar().showMessage(f"Error: {message}")
        QtWidgets.QMessageBox.warning(self, __app_name__, message)

    # ── Tab 1: Mods ──────────────────────────────────────────────────────────

    def _build_mods_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.search_input = QtWidgets.QLineEdit()
        self.search_input.setPlaceholderText(
            "Filter mods by name, slug, filename, category, or source..."
        )
        set_qt_a11y(
            self.search_input,
            name="Search mods",
            description="Filter installed mods by name, slug, inner filename, category, notes, dependencies, or source provider",
            shortcut="Ctrl+F",
        )
        self.search_input.textChanged.connect(self.refresh_mods_table)
        top.addWidget(self.search_input, 2)

        self.cat_filter = QtWidgets.QComboBox()
        set_qt_a11y(
            self.cat_filter,
            name="Filter by category",
            description="Filter the mods list to a specific category or show all categories",
        )
        self.cat_filter.currentTextChanged.connect(self.refresh_mods_table)
        top.addWidget(self.cat_filter)

        self.state_filter = QtWidgets.QComboBox()
        self.state_filter.addItems(["all", "enabled", "disabled"])
        set_qt_a11y(
            self.state_filter,
            name="Filter by enabled state",
            description="Show all mods, only enabled mods, or only disabled mods",
        )
        self.state_filter.currentTextChanged.connect(self.refresh_mods_table)
        top.addWidget(self.state_filter)

        # List / Card Grid view switcher (Card Grid is default)
        self._view_mode = "grid"
        self._selected_grid_slug: str | None = None
        self._selected_grid_slugs: set[str] = set()
        self._grid_order: list[str] = []
        self._grid_cards: dict[str, _ModCardWidget] = {}

        self.btn_view_list = _make_btn(
            "",
            "view_list",
            accessible_name="Compact Table View",
            description="Switch Mods view to compact table list layout",
            shortcut="Ctrl+G",
        )
        self.btn_view_list.setProperty("viewToggle", "true")
        self.btn_view_list.setCheckable(True)
        self.btn_view_list.setChecked(False)
        self.btn_view_list.clicked.connect(lambda: self.set_mods_view_mode("list"))
        top.addWidget(self.btn_view_list)

        self.btn_view_grid = _make_btn(
            "",
            "view_grid",
            accessible_name="Visual Cover Card Grid View",
            description="Switch Mods view to visual cover photo card grid layout",
            shortcut="Ctrl+G",
        )
        self.btn_view_grid.setProperty("viewToggle", "true")
        self.btn_view_grid.setCheckable(True)
        self.btn_view_grid.setChecked(True)
        self.btn_view_grid.clicked.connect(lambda: self.set_mods_view_mode("grid"))
        top.addWidget(self.btn_view_grid)

        btn_add_menu, add_menu = _make_menu_btn(
            "Add",
            "add",
            page,
            variant="primary",
            accessible_name="Add or Import Mods",
            description="Add a mod archive or folder, search online, adopt unmanaged mods, or auto-match CurseForge",
        )
        _add_menu_action(
            add_menu,
            "Add Mod Archive...",
            "add",
            self._on_add_mod,
            tooltip="Add a mod archive (.zip/.7z/.rar) or .package/.ts4script file",
            shortcut="Ctrl+O",
        )
        _add_menu_action(
            add_menu,
            "Add Mod Folder...",
            "folder",
            self._on_add_mod_folder,
            tooltip="Add an unzipped mod folder into Mods/",
            shortcut="Ctrl+Shift+O",
        )
        add_menu.addSeparator()
        _add_menu_action(
            add_menu,
            "Search / Install Online...",
            "search",
            self._on_remote_install,
            tooltip="Search CurseForge or install a mod directly by Mod ID or URL",
            shortcut="Ctrl+I",
        )
        _add_menu_action(
            add_menu,
            "Adopt Existing Mods...",
            "adopt",
            self._on_adopt,
            tooltip="Preview and adopt existing unmanaged mods already sitting in The Sims 4/Mods/",
            shortcut="Ctrl+Shift+A",
        )
        _add_menu_action(
            add_menu,
            "Auto-Match CurseForge...",
            "check",
            self._on_match_curseforge,
            tooltip="Auto-match local & adopted mods against CurseForge by MurmurHash2 fingerprint",
            shortcut="Ctrl+M",
        )
        top.addWidget(btn_add_menu)

        btn_updates_menu, updates_menu = _make_menu_btn(
            "Updates",
            "update",
            page,
            accessible_name="Mod Updates and Downloads",
            description="Check linked mods for updates or import downloaded archives from ~/Downloads",
        )
        _add_menu_action(
            updates_menu,
            "Check for Updates...",
            "update",
            self._on_check_updates,
            tooltip="Check linked CurseForge, Patreon, itch.io, and creator website mods for newer updates",
            shortcut="Ctrl+U",
        )
        _add_menu_action(
            updates_menu,
            "Import from Downloads",
            "downloads",
            self._on_import_downloads,
            tooltip="Scan your browser Downloads folder and import verified mod updates",
            shortcut="Ctrl+D",
        )
        updates_menu.addSeparator()
        _add_menu_action(
            updates_menu,
            "Version Rollback History...",
            "update",
            self._on_rollbacks,
            tooltip="Inspect and roll back mods to their previous pre-update version in one click",
        )
        top.addWidget(btn_updates_menu)
        layout.addLayout(top)

        self.mods_table = QtWidgets.QTableWidget(0, 7)
        set_qt_a11y(
            self.mods_table,
            name="Installed mods list",
            description="Table of installed Sims 4 mods. Use Up and Down arrows to select, Space to toggle, Ctrl+E to edit, Ctrl+Shift+I to inspect, P for Quick Preview, or Delete to move to Trash.",
        )
        self.mods_table.setItemDelegate(_NoFocusDelegate(self.mods_table))
        self.mods_table.setAlternatingRowColors(True)
        self.mods_table.verticalHeader().setVisible(False)
        self.mods_table.verticalHeader().setDefaultSectionSize(34)
        self.mods_table.setHorizontalHeaderLabels(
            ["State", "Name", "Slug", "Categories", "Source", "Version", "Files"]
        )
        self.mods_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.mods_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.mods_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        header = self.mods_table.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.mods_table.itemDoubleClicked.connect(lambda _: self._on_toggle_selected())
        self.mods_table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.mods_table.customContextMenuRequested.connect(self._on_mods_table_context_menu)
        self.mods_table.itemSelectionChanged.connect(self._update_mods_batch_bar)

        # Card Grid view page inside a stacked widget
        self.mods_grid_scroll = QtWidgets.QScrollArea()
        self.mods_grid_scroll.setWidgetResizable(True)
        self.mods_grid_container = QtWidgets.QWidget()
        self.mods_grid_layout = QtWidgets.QGridLayout(self.mods_grid_container)
        self.mods_grid_layout.setContentsMargins(4, 4, 4, 4)
        self.mods_grid_layout.setSpacing(12)
        self.mods_grid_scroll.setWidget(self.mods_grid_container)

        self.mods_view_stack = QtWidgets.QStackedWidget()
        self.mods_view_stack.addWidget(self.mods_table)
        self.mods_view_stack.addWidget(self.mods_grid_scroll)
        self.mods_view_stack.setCurrentIndex(1)
        layout.addWidget(self.mods_view_stack, 1)

        # Contextual multi-select batch action bar (shown whenever 2+ mods are selected)
        self.mods_batch_bar = QtWidgets.QFrame()
        self.mods_batch_bar.setObjectName("BrandBanner")
        batch_layout = QtWidgets.QHBoxLayout(self.mods_batch_bar)
        batch_layout.setContentsMargins(10, 6, 10, 6)
        batch_layout.setSpacing(8)

        self.mods_batch_label = QtWidgets.QLabel("0 selected")
        self.mods_batch_label.setObjectName("StatusPill")
        batch_layout.addWidget(self.mods_batch_label)

        btn_b_en = _make_btn(
            "Enable Selected",
            "check",
            variant="primary",
            description="Enable all currently selected mods at once",
        )
        btn_b_en.clicked.connect(lambda: self._on_batch_set_enabled(True))
        batch_layout.addWidget(btn_b_en)

        btn_b_dis = _make_btn(
            "Disable Selected",
            "warning",
            description="Disable all currently selected mods (with dependency cascade)",
        )
        btn_b_dis.clicked.connect(lambda: self._on_batch_set_enabled(False))
        batch_layout.addWidget(btn_b_dis)

        btn_b_cat = _make_btn(
            "Tag Categories...",
            "tag",
            description="Add, replace, or remove categories across all selected mods",
        )
        btn_b_cat.clicked.connect(self._on_batch_categories)
        batch_layout.addWidget(btn_b_cat)

        btn_b_prof = _make_btn(
            "Add to Profile...",
            "profiles",
            description="Save or merge the selected mods into a named mod profile",
        )
        btn_b_prof.clicked.connect(self._on_batch_add_to_profile)
        batch_layout.addWidget(btn_b_prof)

        btn_b_trash = _make_btn(
            "Trash Selected",
            "trash",
            variant="danger",
            description="Move all currently selected mods to recoverable Trash",
            shortcut="Delete",
        )
        btn_b_trash.clicked.connect(self._on_remove_selected)
        batch_layout.addWidget(btn_b_trash)

        batch_layout.addStretch(1)

        btn_b_clear = _make_plain_btn(
            "Clear Selection",
            description="Clear the current multi-selection",
            shortcut="Esc",
        )
        btn_b_clear.clicked.connect(self.clear_mods_selection)
        batch_layout.addWidget(btn_b_clear)

        self.mods_batch_bar.setVisible(False)
        layout.addWidget(self.mods_batch_bar)

        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(8)
        btn_toggle = _make_btn(
            "Toggle",
            "mods",
            variant="primary",
            description="Enable or disable the selected mod (automatically cascades dependent mods)",
            shortcut="Space",
        )
        btn_toggle.clicked.connect(self._on_toggle_selected)
        actions.addWidget(btn_toggle)

        btn_edit = _make_btn(
            "Edit / Link...",
            "edit",
            description="Edit display name, slug, categories, dependencies, notes, cover photo, or remote update link",
            shortcut="Ctrl+E",
        )
        btn_edit.clicked.connect(self._on_edit_selected)
        actions.addWidget(btn_edit)

        btn_info = _make_btn(
            "Info",
            "info",
            description="Inspect deployed files, SHA-256 hashes, mesh polygons, dependencies, and metadata",
            shortcut="Ctrl+Shift+I",
        )
        btn_info.clicked.connect(self._on_inspect_selected)
        actions.addWidget(btn_info)

        btn_remove = _make_btn(
            "Remove",
            "trash",
            variant="danger",
            description="Move the selected mod to recoverable Trash",
            shortcut="Delete",
        )
        btn_remove.clicked.connect(self._on_remove_selected)
        actions.addWidget(btn_remove)

        actions.addStretch(1)

        self.btn_trash = _make_btn(
            "Trash",
            "trash",
            description="Open recoverable Trash to restore or permanently delete removed items",
            shortcut="Ctrl+Shift+T",
        )
        self.btn_trash.clicked.connect(self._on_open_trash)
        actions.addWidget(self.btn_trash)

        btn_more, more_menu = _make_menu_btn(
            "More",
            "settings",
            page,
            accessible_name="More Mod Actions",
            description="Quick Preview, Open Mod Page, Open Mods Folder, bulk enable/disable, and Clear Game Cache",
        )
        _add_menu_action(
            more_menu,
            "Quick Preview",
            "image",
            self._on_quick_preview_mods,
            tooltip="Open Quick Preview Lightbox to flip through mods with arrow keys",
            shortcut="P",
        )
        _add_menu_action(
            more_menu,
            "Library Insights...",
            "info",
            self._on_library_insights,
            tooltip="View Mods & Tray disk usage, largest files, script vs. CC breakdown, reclaimable space, and health score",
        )
        _add_menu_action(
            more_menu,
            "Open Mod Page",
            "open",
            self._on_open_url,
            tooltip="Open the selected mod's linked CurseForge, Patreon, or creator web page in your browser",
        )
        _add_menu_action(
            more_menu,
            "Open Mods Folder",
            "folder",
            self._on_open_mods_folder,
            tooltip="Open The Sims 4 Mods folder in your default file manager",
            shortcut="Ctrl+L",
        )
        more_menu.addSeparator()
        self.btn_en_all = _add_menu_action(
            more_menu,
            "Enable All",
            "check",
            lambda: self._on_set_all(True),
            tooltip="Enable all mods currently matching the active category filter",
        )
        self.btn_dis_all = _add_menu_action(
            more_menu,
            "Disable All",
            "warning",
            lambda: self._on_set_all(False),
            tooltip="Disable all mods currently matching the active category filter",
        )
        more_menu.addSeparator()
        _add_menu_action(
            more_menu,
            "Clear Game Cache",
            "cache",
            lambda: self._on_clear_cache(False),
            tooltip="Clear stale localthumbcache.package and cache folders in The Sims 4 user data directory",
        )
        actions.addWidget(btn_more)
        layout.addLayout(actions)
        return page

    def set_mods_view_mode(self, mode: str) -> None:
        self._view_mode = "grid" if mode == "grid" else "list"
        self.btn_view_list.setChecked(self._view_mode == "list")
        self.btn_view_grid.setChecked(self._view_mode == "grid")
        self.mods_view_stack.setCurrentIndex(1 if self._view_mode == "grid" else 0)
        self.refresh_mods_table()

    def _on_select_grid_card(self, slug: str, modifiers: Any = None) -> None:
        mods_flag = modifiers if modifiers is not None else QtCore.Qt.KeyboardModifier.NoModifier
        ctrl = bool(mods_flag & QtCore.Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods_flag & QtCore.Qt.KeyboardModifier.ShiftModifier)
        if shift and self._selected_grid_slug in self._grid_order and slug in self._grid_order:
            i1 = self._grid_order.index(self._selected_grid_slug)
            i2 = self._grid_order.index(slug)
            lo, hi = min(i1, i2), max(i1, i2)
            self._selected_grid_slugs.update(self._grid_order[lo : hi + 1])
            self._selected_grid_slug = slug
        elif ctrl:
            if slug in self._selected_grid_slugs:
                self._selected_grid_slugs.discard(slug)
            else:
                self._selected_grid_slugs.add(slug)
            self._selected_grid_slug = slug if slug in self._selected_grid_slugs else (
                next(iter(self._selected_grid_slugs), None)
            )
        else:
            self._selected_grid_slug = slug
            self._selected_grid_slugs = {slug}
        for card_slug, card in self._grid_cards.items():
            card.set_selected(card_slug in self._selected_grid_slugs)
        self._update_mods_batch_bar()

    def _on_toggle_grid_card(self, slug: str) -> None:
        self._selected_grid_slug = slug
        self._selected_grid_slugs = {slug}
        self._on_toggle_selected()

    def _selected_mod_slugs(self) -> list[str]:
        if self._view_mode == "grid":
            if self._selected_grid_slugs:
                return [s for s in self._grid_order if s in self._selected_grid_slugs]
            return [self._selected_grid_slug] if self._selected_grid_slug else []
        slugs: list[str] = []
        sel_model = self.mods_table.selectionModel()
        if sel_model is not None:
            rows = sorted({idx.row() for idx in sel_model.selectedRows()})
            for r in rows:
                item = self.mods_table.item(r, 2)
                if item and item.text():
                    slugs.append(item.text())
        if not slugs:
            row = self.mods_table.currentRow()
            if row >= 0:
                item = self.mods_table.item(row, 2)
                if item and item.text():
                    slugs.append(item.text())
        return slugs

    def _selected_mod_slug(self) -> str | None:
        slugs = self._selected_mod_slugs()
        return slugs[0] if slugs else None

    def _update_mods_batch_bar(self) -> None:
        slugs = self._selected_mod_slugs()
        multi = len(slugs) >= 2
        self.mods_batch_bar.setVisible(multi)
        if multi:
            self.mods_batch_label.setText(f"{len(slugs)} selected")

    def select_all_visible_mods(self) -> None:
        if self._view_mode == "grid":
            self._selected_grid_slugs = set(self._grid_order)
            self._selected_grid_slug = self._grid_order[0] if self._grid_order else None
            for card_slug, card in self._grid_cards.items():
                card.set_selected(card_slug in self._selected_grid_slugs)
        else:
            self.mods_table.selectAll()
        self._update_mods_batch_bar()
        cnt = len(self._selected_mod_slugs())
        self.statusBar().showMessage(f"Selected {cnt} visible mod(s).")

    def clear_mods_selection(self) -> None:
        self.mods_table.clearSelection()
        self._selected_grid_slugs.clear()
        self._selected_grid_slug = None
        for card in self._grid_cards.values():
            card.set_selected(False)
        self._update_mods_batch_bar()
        self.statusBar().showMessage("Cleared mod selection.")

    def _on_batch_set_enabled(self, enabled: bool) -> None:
        slugs = self._selected_mod_slugs()
        if not slugs:
            return
        try:
            res = self.controller.batch_set_enabled(slugs, enabled, cascade_dependents=True)
            self.refresh_all()
            verb = "Enabled" if enabled else "Disabled"
            msg = f"{verb} {len(res.succeeded)} mod(s)."
            if res.warnings:
                msg += "  " + "; ".join(res.warnings)
            if res.errors:
                msg += f"  ({len(res.errors)} error(s))"
            self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_batch_categories(self) -> None:
        slugs = self._selected_mod_slugs()
        if not slugs:
            return
        dialog = BatchCategoriesDialog(self.controller, slugs, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.result_batch is not None:
            self.refresh_all()
            res = dialog.result_batch
            self.statusBar().showMessage(
                f"Updated categories on {len(res.succeeded)} mod(s) ({len(res.skipped)} unchanged)."
            )

    def _on_batch_add_to_profile(self) -> None:
        slugs = self._selected_mod_slugs()
        if not slugs:
            return
        dialog = BatchProfileDialog(self.controller, slugs, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.saved_profile is not None:
            self.refresh_all()
            prof = dialog.saved_profile
            self.statusBar().showMessage(
                f"Saved profile {prof.name!r} with {len(prof.enabled_mods)} mod(s)."
            )

    def _populate_category_combos(self) -> None:
        options = self.controller.category_options()

        cur_filter = self.cat_filter.currentText() or "all"
        self.cat_filter.blockSignals(True)
        self.cat_filter.clear()
        self.cat_filter.addItems(["all", "uncategorized", *options])
        idx = self.cat_filter.findText(cur_filter)
        self.cat_filter.setCurrentIndex(max(0, idx))
        self.cat_filter.blockSignals(False)

    def _update_bulk_toggle_labels(self) -> None:
        cat = self.cat_filter.currentText() or "all"
        if cat == "all":
            self.btn_en_all.setText("Enable All")
            self.btn_dis_all.setText("Disable All")
            self.btn_en_all.setToolTip("Enable all currently disabled mods")
            self.btn_dis_all.setToolTip("Disable all currently enabled mods")
        else:
            self.btn_en_all.setText(f"Enable {cat}")
            self.btn_dis_all.setText(f"Disable {cat}")
            self.btn_en_all.setToolTip(f"Enable all disabled mods in category '{cat}'")
            self.btn_dis_all.setToolTip(f"Disable all enabled mods in category '{cat}'")

    def refresh_mods_table(self) -> None:
        self._update_bulk_toggle_labels()
        mods = self.controller.list_mods(
            search=self.search_input.text(),
            category=self.cat_filter.currentText() or "all",
            state=self.state_filter.currentText() or "all",
        )
        self.mods_table.setRowCount(len(mods))
        for row_idx, mod in enumerate(mods):
            state_item = QtWidgets.QTableWidgetItem("● ON" if mod.enabled else "○ OFF")
            state_item.setForeground(
                QtGui.QColor(PALETTE["emerald_light"] if mod.enabled else PALETTE["text_muted"])
            )

            name_item = QtWidgets.QTableWidgetItem(mod.name)
            slug_item = QtWidgets.QTableWidgetItem(mod.slug)
            slug_item.setForeground(QtGui.QColor(PALETTE["text_secondary"]))

            cat_text = ", ".join(mod.categories) if mod.categories else "-"
            cat_item = QtWidgets.QTableWidgetItem(cat_text)
            fg_hex, _ = category_colors(mod.categories[0] if mod.categories else None)
            cat_item.setForeground(QtGui.QColor(fg_hex))

            src_item = QtWidgets.QTableWidgetItem(mod.source_provider)
            src_item.setForeground(QtGui.QColor(PALETTE["sky"]))

            ver_item = QtWidgets.QTableWidgetItem(mod.version)
            files_item = QtWidgets.QTableWidgetItem(str(len(mod.files)))

            for col_idx, item in enumerate(
                (state_item, name_item, slug_item, cat_item, src_item, ver_item, files_item)
            ):
                self.mods_table.setItem(row_idx, col_idx, item)

        # Populate Card Grid view when active
        if self._view_mode == "grid":
            self._rebuild_mods_grid(mods)
        self._update_mods_batch_bar()

    def _rebuild_mods_grid(self, mods: list[Any]) -> None:
        prev_rows = self.mods_grid_layout.rowCount()
        prev_cols = self.mods_grid_layout.columnCount()
        while self.mods_grid_layout.count():
            child = self.mods_grid_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for r in range(prev_rows + 2):
            self.mods_grid_layout.setRowStretch(r, 0)
        for c in range(max(prev_cols, 4)):
            self.mods_grid_layout.setColumnStretch(c, 0)
        self._grid_cards.clear()
        self._grid_order = [m.slug for m in mods]

        if not mods:
            empty = QtWidgets.QLabel(
                "No mods match the current filter — click 'Add Mod', 'Search / Install', or 'Adopt'."
            )
            empty.setObjectName("BannerSubtitle")
            empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.mods_grid_layout.addWidget(empty, 0, 0, 1, 4)
            self._selected_grid_slug = None
            self._selected_grid_slugs.clear()
            return

        valid_slugs = set(self._grid_order)
        self._selected_grid_slugs &= valid_slugs
        if self._selected_grid_slug not in valid_slugs:
            self._selected_grid_slug = mods[0].slug
        if not self._selected_grid_slugs and self._selected_grid_slug:
            self._selected_grid_slugs = {self._selected_grid_slug}

        cols = max(2, min(4, max(1, (self.width() - 80) // 250)))
        for c in range(cols):
            self.mods_grid_layout.setColumnStretch(c, 1)
        compat_map = self.controller.get_cached_compat_map()
        for idx, mod in enumerate(mods):
            cover_path = self.controller.get_mod_cover_path(mod.slug)
            card = _ModCardWidget(
                mod,
                cover_path,
                selected=(mod.slug in self._selected_grid_slugs),
                compat_match=compat_map.get(mod.slug.lower()),
                parent=self.mods_grid_container,
            )
            card.clicked_with_modifiers.connect(self._on_select_grid_card)
            card.double_clicked.connect(self._on_toggle_grid_card)
            card.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            card.customContextMenuRequested.connect(
                lambda pos, s=mod.slug, c=card: self._show_mod_context_menu(s, c.mapToGlobal(pos))
            )
            self._grid_cards[mod.slug] = card
            self.mods_grid_layout.addWidget(card, idx // cols, idx % cols)
        self.mods_grid_layout.setRowStretch((len(mods) // cols) + 1, 1)

    def _on_edit_selected(self) -> None:
        slug = self._selected_mod_slug()
        if not slug:
            self.statusBar().showMessage("Select a mod first to edit or link it.")
            return
        try:
            dialog = EditModDialog(self.controller, slug, self)
            if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.saved_mod:
                m = dialog.saved_mod
                self._selected_grid_slug = m.slug
                self.refresh_all()
                self.statusBar().showMessage(
                    f"Updated {m.name} ({m.slug}) — source: {m.source_provider}."
                )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_inspect_selected(self) -> None:
        slug = self._selected_mod_slug()
        if not slug:
            self.statusBar().showMessage("Select a mod first to inspect its files and metadata.")
            return
        try:
            dialog = ModInfoDialog(self.controller, slug, self, on_changed=self.refresh_all)
            dialog.exec()
        except Exception as exc:
            self._show_error(str(exc))

    def _on_quick_preview_mods(self) -> None:
        cat = self.cat_filter.currentText() or "all"
        state = self.state_filter.currentText() or "all"
        mods = self.controller.list_mods(
            search=self.search_input.text(),
            category=cat,
            state=state,
        )
        if not mods:
            self.statusBar().showMessage("No mods match the current filter to preview.")
            return
        dialog = QuickPreviewDialog(
            self.controller,
            kind="mod",
            slugs=[m.slug for m in mods],
            start_slug=self._selected_mod_slug(),
            parent=self,
            on_changed=self.refresh_all,
        )
        dialog.exec()

    def _on_quick_preview_tray(self) -> None:
        items = self.controller.list_tray_items(search=self.tray_search_input.text())
        if not items:
            self.statusBar().showMessage("No Tray items to preview.")
            return
        dialog = QuickPreviewDialog(
            self.controller,
            kind="tray",
            slugs=[i.slug for i in items],
            start_slug=self._selected_tray_slug(),
            parent=self,
            on_changed=self.refresh_all,
        )
        dialog.exec()

    def keyPressEvent(self, event: Any) -> None:
        focus = QtWidgets.QApplication.focusWidget()
        in_text = isinstance(
            focus, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)
        )
        if not in_text and event.modifiers() == QtCore.Qt.KeyboardModifier.NoModifier:
            if event.key() == QtCore.Qt.Key.Key_P:
                idx = self.tabs.currentIndex()
                if idx == 0:
                    self._on_quick_preview_mods()
                    return
                if idx == 1:
                    self._on_quick_preview_tray()
                    return
            elif event.key() == QtCore.Qt.Key.Key_Delete:
                idx = self.tabs.currentIndex()
                if idx == 0 and self._selected_mod_slug():
                    self._on_remove_selected()
                    return
                if idx == 1 and self._selected_tray_slug():
                    self._on_remove_tray_selected()
                    return
            elif event.key() == QtCore.Qt.Key.Key_Space and focus is self.mods_table:
                if self._selected_mod_slugs():
                    self._on_toggle_selected()
                    return
            elif event.key() == QtCore.Qt.Key.Key_Escape:
                idx = self.tabs.currentIndex()
                if idx == 0 and len(self._selected_mod_slugs()) >= 2:
                    self.clear_mods_selection()
                    return
                if idx == 1 and len(self._selected_tray_slugs()) >= 2:
                    self.clear_tray_selection()
                    return
        super().keyPressEvent(event)

    def _on_toggle_selected(self) -> None:
        slugs = self._selected_mod_slugs()
        if not slugs:
            return
        try:
            if len(slugs) == 1:
                mod, _ = self.controller.toggle_mod(slugs[0], cascade_dependents=True)
                self.refresh_all()
                msg = f"{'Enabled' if mod.enabled else 'Disabled'} {mod.slug}."
                if self.controller.last_dependency_warning:
                    msg += f"  {self.controller.last_dependency_warning}"
                self.statusBar().showMessage(msg)
            else:
                res = self.controller.batch_toggle_mods(slugs, cascade_dependents=True)
                self.refresh_all()
                verb = "Enabled" if res.action == "enable" else "Disabled"
                msg = f"{verb} {len(res.succeeded)} selected mod(s)."
                if res.warnings:
                    msg += "  " + "; ".join(res.warnings)
                self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _install_mod_with_security_guard(self, path: Path, *, is_folder: bool = False) -> None:
        from llamapkg.security import SecurityThreatError

        try:
            rep = self.controller.add_mod(path)
            self.refresh_all()
            kind = "mod folder " if is_folder else ""
            self.statusBar().showMessage(
                f"Added {kind}{rep.mod.slug} ({len(rep.mod.files)} file(s))."
            )
        except SecurityThreatError as sec_exc:
            lines = [
                f"LlamaPkg's 3-Layer Security Scanner blocked '{path.name}' "
                f"({sec_exc.report.critical_count} critical finding(s)):\n"
            ]
            for f in sec_exc.report.findings[:6]:
                if f.severity == "critical":
                    loc = f"{f.relative_path}::{f.member_path}" if f.member_path else f.relative_path
                    lines.append(f"• [{f.layer}] {f.title} ({loc})")
            lines.append(
                "\nInstall anyway? Only override if you are 100% certain this mod is safe."
            )
            ans = QtWidgets.QMessageBox.warning(
                self,
                "Security Warning — Unsafe Mod Blocked",
                "\n".join(lines),
                QtWidgets.QMessageBox.StandardButton.Cancel
                | QtWidgets.QMessageBox.StandardButton.Yes,
                QtWidgets.QMessageBox.StandardButton.Cancel,
            )
            if ans == QtWidgets.QMessageBox.StandardButton.Yes:
                try:
                    rep = self.controller.add_mod(path, allow_unsafe=True)
                    self.refresh_all()
                    self.statusBar().showMessage(
                        f"Installed {rep.mod.slug} with security override ({len(rep.mod.files)} file(s))."
                    )
                except Exception as exc:
                    self._show_error(str(exc))
        except Exception as exc:
            self._show_error(str(exc))

    def _on_add_mod(self) -> None:
        path_str, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Sims 4 Mod Archive or File",
            str(Path.home() / "Downloads"),
            "Sims 4 Mods (*.zip *.7z *.rar *.package *.ts4script);;All Files (*)",
        )
        if not path_str:
            return
        self._install_mod_with_security_guard(Path(path_str), is_folder=False)

    def _on_add_mod_folder(self) -> None:
        chosen = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Unzipped Sims 4 Mod Folder",
            str(Path.home() / "Downloads"),
        )
        if not chosen:
            return
        self._install_mod_with_security_guard(Path(chosen), is_folder=True)

    def dragEnterEvent(self, event: Any) -> None:
        mime = event.mimeData()
        if mime is not None and mime.hasUrls():
            if any(u.isLocalFile() for u in mime.urls()):
                event.acceptProposedAction()
                return
        event.ignore()

    def dropEvent(self, event: Any) -> None:
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            event.ignore()
            return
        local_paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        if not local_paths:
            event.ignore()
            return
        event.acceptProposedAction()
        target = "tray" if self.tabs.currentIndex() == 1 else "mods"
        self._import_dropped_paths(local_paths, target=target)

    def _import_dropped_paths(self, paths: list[Path], *, target: str = "mods") -> None:
        imported, errors = self.controller.import_local_paths(paths, target=target)
        if imported:
            self.refresh_all()
        label = "Tray item(s)" if target == "tray" else "mod(s)"
        if imported and not errors:
            self.statusBar().showMessage(
                f"Imported {len(imported)} dropped {label}: {', '.join(imported[:4])}"
            )
        elif imported and errors:
            self.statusBar().showMessage(
                f"Imported {len(imported)} {label}; {len(errors)} failed."
            )
            self._show_error(
                f"Imported {len(imported)} {label}, but some items failed:\n" + "\n".join(errors)
            )
        elif errors:
            self._show_error("Failed to import dropped item(s):\n" + "\n".join(errors))

    def _on_adopt(self) -> None:
        dialog = AdoptModsDialog(
            self.controller,
            self,
            on_adopted=self.refresh_all,
        )
        dialog.exec()

    def _on_remove_selected(self) -> None:
        slugs = self._selected_mod_slugs()
        if not slugs:
            return
        if len(slugs) == 1:
            prompt = f"Move {slugs[0]!r} to Trash?\n\nYou can restore it anytime from Trash."
            title = "Move Mod to Trash"
        else:
            preview = ", ".join(slugs[:6]) + (f" (+{len(slugs) - 6} more)" if len(slugs) > 6 else "")
            prompt = f"Move {len(slugs)} selected mod(s) to Trash?\n\n{preview}\n\nYou can restore them anytime from Trash."
            title = f"Move {len(slugs)} Mods to Trash"
        ans = QtWidgets.QMessageBox.question(self, title, prompt)
        if ans != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.controller.batch_remove_mods(slugs, permanent=False)
            self.clear_mods_selection()
            self.refresh_all()
            self.statusBar().showMessage(
                f"Moved {len(res.succeeded)} mod(s) to Trash (recoverable)."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_open_trash(self) -> None:
        dialog = TrashDialog(self.controller, self, on_changed=self.refresh_all)
        dialog.exec()

    def _on_open_url(self) -> None:
        slug = self._selected_mod_slug()
        if not slug:
            return
        _, msg = self.controller.open_mod_page(slug)
        self.statusBar().showMessage(msg)

    def _on_open_mods_folder(self) -> None:
        ok, msg = self.controller.open_mods_folder()
        if not ok:
            self._show_error(msg)
        else:
            self.statusBar().showMessage(msg)

    def _on_set_all(self, enabled: bool) -> None:
        cat = self.cat_filter.currentText() or "all"
        try:
            count = self.controller.set_all_enabled(enabled, category=cat)
            self.refresh_all()
            scope = f" in category '{cat}'" if cat != "all" else ""
            self.statusBar().showMessage(
                f"{'Enabled' if enabled else 'Disabled'} {count} mod(s){scope}."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_clear_cache(self, include_logs: bool) -> None:
        try:
            res = self.controller.clear_cache(include_logs=include_logs)
            if res.removed_files:
                self.statusBar().showMessage(
                    f"Cleared {len(res.removed_files)} cache file(s)."
                )
            else:
                self.statusBar().showMessage(
                    "Cache is already clean (0 stale cache files found)."
                )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_remote_install(self) -> None:
        dialog = RemoteInstallDialog(
            self.controller,
            self,
            on_installed=self.refresh_all,
        )
        dialog.exec()

    def _on_check_updates(self) -> None:
        dialog = UpdatesDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_check=True,
        )
        dialog.exec()

    def _on_rollbacks(self) -> None:
        dialog = RollbackDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
        )
        dialog.exec()

    def _on_library_insights(self) -> None:
        dialog = LibraryInsightsDialog(self.controller, self)
        dialog.exec()

    # ── Right-Click Context Menus (Mods & Tray) ──────────────────────────────

    def _build_mod_context_menu(self, slug: str) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)
        mod = self.controller.db.get_mod(slug)
        if mod is None:
            return menu

        def _select_and(fn: Callable[[], None]) -> None:
            self._selected_grid_slug = slug
            self._selected_grid_slugs = {slug}
            for row in range(self.mods_table.rowCount()):
                item = self.mods_table.item(row, 1)
                if item is not None and item.data(QtCore.Qt.ItemDataRole.UserRole) == slug:
                    self.mods_table.selectRow(row)
                    break
            fn()

        toggle_label = "Disable Mod" if mod.enabled else "Enable Mod"
        _add_menu_action(
            menu,
            toggle_label,
            "warning" if mod.enabled else "check",
            lambda: _select_and(self._on_toggle_selected),
            tooltip=f"{toggle_label} ({mod.slug})",
        )
        _add_menu_action(
            menu,
            "Edit / Link...",
            "edit",
            lambda: _select_and(self._on_edit_selected),
            tooltip=f"Edit metadata, categories, cover photo, or source links for {mod.name}",
        )
        _add_menu_action(
            menu,
            "Inspect Files && Info...",
            "info",
            lambda: _select_and(self._on_inspect_selected),
            tooltip=f"Inspect staged & deployed files for {mod.name}",
        )
        _add_menu_action(
            menu,
            "Quick Preview",
            "image",
            lambda: _select_and(self._on_quick_preview_mods),
            tooltip=f"Preview {mod.name} in Quick Preview Lightbox",
        )
        menu.addSeparator()
        if mod.source_url:
            _add_menu_action(
                menu,
                "Open Remote Page",
                "open",
                lambda: self.controller.open_mod_page(slug),
                tooltip=f"Open {mod.source_url}",
            )
        _add_menu_action(
            menu,
            "Open Staging Folder",
            "folder",
            lambda: self.statusBar().showMessage(self.controller.open_mod_staging_folder(slug)[1]),
            tooltip=f"Open staging folder for {mod.slug}",
        )
        rollbacks = self.controller.list_rollback_snapshots(slug)
        if rollbacks:
            latest_ver = rollbacks[0].version
            _add_menu_action(
                menu,
                f"Roll Back ({latest_ver})...",
                "update",
                lambda: RollbackDialog(
                    self.controller, self, slug=slug, on_changed=self.refresh_all
                ).exec(),
                tooltip=f"Open pre-update version rollback history for {mod.name}",
            )

        excluded = {s.lower() for s in self.controller.list_security_exclusions()}
        if slug.lower() in excluded:
            _add_menu_action(
                menu,
                "Include in Security Scan",
                "doctor",
                lambda: (
                    self.controller.unexclude_security_mod(slug),
                    self.statusBar().showMessage(
                        f"Removed {slug!r} from Security Scanner allowlist."
                    ),
                ),
                tooltip=f"Re-enable security scanning for {mod.slug}",
            )
        else:
            _add_menu_action(
                menu,
                "Exclude from Security Scan",
                "check",
                lambda: (
                    self.controller.exclude_security_mod(slug),
                    self.statusBar().showMessage(
                        f"Excluded trusted mod {slug!r} from Security Scanner."
                    ),
                ),
                tooltip=f"Mark {mod.slug} as trusted in the 3-Layer Security Scanner",
            )
        menu.addSeparator()
        _add_menu_action(
            menu,
            "Move to Trash",
            "trash",
            lambda: _select_and(self._on_remove_selected),
            tooltip=f"Move {mod.name} to recoverable Trash",
        )
        return menu

    def _show_mod_context_menu(self, slug: str, global_pos: Any) -> None:
        self._selected_grid_slug = slug
        self._selected_grid_slugs = {slug}
        menu = self._build_mod_context_menu(slug)
        if menu.actions():
            menu.exec(global_pos)

    def _on_mods_table_context_menu(self, pos: Any) -> None:
        row = self.mods_table.rowAt(pos.y())
        if row < 0:
            return
        self.mods_table.selectRow(row)
        item = self.mods_table.item(row, 1)
        if item is None:
            return
        slug = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
        if slug:
            self._show_mod_context_menu(slug, self.mods_table.viewport().mapToGlobal(pos))

    def _build_tray_context_menu(self, slug: str) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)

        def _select_and(fn: Callable[[], None]) -> None:
            self._selected_tray_grid_slug = slug
            self._selected_tray_grid_slugs = {slug}
            for row in range(self.tray_table.rowCount()):
                item = self.tray_table.item(row, 0)
                if item is not None and item.data(QtCore.Qt.ItemDataRole.UserRole) == slug:
                    self.tray_table.selectRow(row)
                    break
            fn()

        _add_menu_action(
            menu,
            "Inspect Tray Item...",
            "info",
            lambda: self._on_inspect_tray_slug(slug),
            tooltip=f"Inspect Tray files and metadata for {slug}",
        )
        _add_menu_action(
            menu,
            "Inspect Used CC && Export...",
            "doctor",
            lambda: _select_and(self._on_inspect_tray_cc_selected),
            tooltip=f"Scan CC used by {slug} and export a zip bundle",
        )
        _add_menu_action(
            menu,
            "Quick Preview",
            "image",
            lambda: _select_and(self._on_quick_preview_tray),
            tooltip=f"Preview {slug} in Quick Preview Lightbox",
        )
        _add_menu_action(
            menu,
            "Open Tray Folder",
            "folder",
            self._on_open_tray_folder,
            tooltip="Open The Sims 4 Tray folder in your file manager",
        )
        menu.addSeparator()
        _add_menu_action(
            menu,
            "Move to Trash",
            "trash",
            lambda: _select_and(self._on_remove_tray_selected),
            tooltip=f"Move Tray item {slug} to recoverable Trash",
        )
        return menu

    def _show_tray_context_menu(self, slug: str, global_pos: Any) -> None:
        self._selected_tray_grid_slug = slug
        self._selected_tray_grid_slugs = {slug}
        menu = self._build_tray_context_menu(slug)
        if menu.actions():
            menu.exec(global_pos)

    def _on_tray_table_context_menu(self, pos: Any) -> None:
        row = self.tray_table.rowAt(pos.y())
        if row < 0:
            return
        self.tray_table.selectRow(row)
        item = self.tray_table.item(row, 0)
        if item is None:
            return
        slug = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
        if slug:
            self._show_tray_context_menu(slug, self.tray_table.viewport().mapToGlobal(pos))

    # ── Live ~/Downloads Watcher Banner ──────────────────────────────────────

    def _seed_downloads_watcher(self) -> None:
        _, entries = self.controller.list_downloads_archives()
        self._known_download_sigs = {(p.name, sz, int(mt)) for p, mt, sz in entries}
        self._pending_download_files = []
        self._pending_download_sigs = set()

    def poll_downloads_watcher(self) -> list[Path]:
        """Check ~/Downloads for newly completed Sims 4 archives and update the banner."""
        dl_dir, entries = self.controller.list_downloads_archives()
        if dl_dir is None:
            return []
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
            self.downloads_banner_label.setText(
                f"{len(new_files)} new Sims 4 archive(s) detected in {dl_dir.name}: {preview}{more}"
            )
            self.downloads_banner.setVisible(True)
        else:
            self.downloads_banner.setVisible(False)
        return new_files

    def _on_dismiss_downloads_banner(self) -> None:
        self._known_download_sigs |= self._pending_download_sigs
        self._pending_download_files = []
        self._pending_download_sigs = set()
        self.downloads_banner.setVisible(False)

    def _on_downloads_banner_review(self) -> None:
        pending = list(self._pending_download_files)
        try:
            imported = self.controller.import_downloads()
        except Exception as exc:
            self._show_error(str(exc))
            return
        if imported:
            self._on_dismiss_downloads_banner()
            self.refresh_all()
            self.statusBar().showMessage(
                f"Imported {len(imported)} tracked mod update(s) from Downloads."
            )
            return
        # If none matched an already-tracked mod, let the user install a new archive right from Downloads!
        start_dir = str(pending[0].parent) if pending else str(Path.home())
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Install New Mod Archive from Downloads",
            start_dir,
            "Sims 4 Mods (*.zip *.7z *.rar *.package *.ts4script);;All Files (*)",
        )
        self._on_dismiss_downloads_banner()
        if file_path:
            try:
                rep = self.controller.add_mod(Path(file_path))
                self.refresh_all()
                self.statusBar().showMessage(
                    f"Installed {rep.mod.name} ({len(rep.mod.files)} file(s)) from Downloads."
                )
            except Exception as exc:
                self._show_error(str(exc))

    def closeEvent(self, event: Any) -> None:
        if hasattr(self, "_downloads_timer"):
            self._downloads_timer.stop()
        super().closeEvent(event)

    def _on_match_curseforge(self) -> None:
        dialog = CurseForgeMatchDialog(
            self.controller,
            self,
            on_matched=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_import_downloads(self) -> None:
        try:
            imported = self.controller.import_downloads()
            self.refresh_all()
            self.statusBar().showMessage(
                f"Imported {len(imported)} update(s) from ~/Downloads."
            )
        except Exception as exc:
            self._show_error(str(exc))

    # ── Tab 2: Tray (Lots, Rooms & Households) ───────────────────────────────

    def _build_tray_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.tray_search_input = QtWidgets.QLineEdit()
        self.tray_search_input.setPlaceholderText(
            "Filter Tray items (lots, rooms, households) by name, slug, or filename..."
        )
        set_qt_a11y(
            self.tray_search_input,
            name="Search Tray items",
            description="Filter Tray lots, rooms, and households by name, slug, or inner filename",
            shortcut="Ctrl+F",
        )
        self.tray_search_input.textChanged.connect(self.refresh_tray_table)
        top.addWidget(self.tray_search_input, 1)

        # Tray List / Card Grid view switcher
        self._tray_view_mode = "grid"
        self._selected_tray_grid_slug: str | None = None
        self._selected_tray_grid_slugs: set[str] = set()
        self._tray_grid_order: list[str] = []
        self._tray_grid_cards: dict[str, _TrayCardWidget] = {}

        self.btn_tray_view_list = _make_btn(
            "",
            "view_list",
            accessible_name="Tray Compact Table View",
            description="Switch Tray view to compact table list layout",
            shortcut="Ctrl+G",
        )
        self.btn_tray_view_list.setProperty("viewToggle", "true")
        self.btn_tray_view_list.setCheckable(True)
        self.btn_tray_view_list.setChecked(False)
        self.btn_tray_view_list.clicked.connect(lambda: self.set_tray_view_mode("list"))
        top.addWidget(self.btn_tray_view_list)

        self.btn_tray_view_grid = _make_btn(
            "",
            "view_grid",
            accessible_name="Tray Photo Card Grid View",
            description="Switch Tray view to visual photo card grid layout",
            shortcut="Ctrl+G",
        )
        self.btn_tray_view_grid.setProperty("viewToggle", "true")
        self.btn_tray_view_grid.setCheckable(True)
        self.btn_tray_view_grid.setChecked(True)
        self.btn_tray_view_grid.clicked.connect(lambda: self.set_tray_view_mode("grid"))
        top.addWidget(self.btn_tray_view_grid)

        btn_tray_add, tray_add_menu = _make_menu_btn(
            "Add",
            "add",
            page,
            variant="primary",
            accessible_name="Add or Scan Tray Items",
            description="Install a Tray archive or folder, or scan The Sims 4/Tray/ for existing items",
        )
        _add_menu_action(
            tray_add_menu,
            "Add Tray Archive...",
            "add",
            self._on_add_tray_archive,
            tooltip="Install a Tray archive (.zip/.7z/.rar) containing lots, rooms, or households",
            shortcut="Ctrl+O",
        )
        _add_menu_action(
            tray_add_menu,
            "Add Tray Folder...",
            "folder",
            self._on_add_tray_folder,
            tooltip="Install an unpacked folder of Tray files into The Sims 4/Tray/",
            shortcut="Ctrl+Shift+O",
        )
        tray_add_menu.addSeparator()
        _add_menu_action(
            tray_add_menu,
            "Scan Tray Folder",
            "search",
            self._on_scan_tray,
            tooltip="Scan The Sims 4/Tray/ for existing or in-game created lots, rooms, and households",
            shortcut="Ctrl+I",
        )
        top.addWidget(btn_tray_add)

        btn_tray_more, tray_more_menu = _make_menu_btn(
            "More",
            "settings",
            page,
            accessible_name="More Tray Actions",
            description="Quick Preview, Open Tray Folder, and Trash & Recovery",
        )
        _add_menu_action(
            tray_more_menu,
            "Quick Preview",
            "image",
            self._on_quick_preview_tray,
            tooltip="Open Quick Preview Lightbox to flip through Tray items with arrow keys",
            shortcut="P",
        )
        _add_menu_action(
            tray_more_menu,
            "Open Tray Folder",
            "folder",
            self._on_open_tray_folder,
            tooltip="Open The Sims 4 Tray folder in your default file manager",
            shortcut="Ctrl+L",
        )
        tray_more_menu.addSeparator()
        self.btn_tray_trash = _add_menu_action(
            tray_more_menu,
            "Trash",
            "trash",
            self._on_open_trash,
            tooltip="Open recoverable Trash to restore or permanently delete removed items",
            shortcut="Ctrl+Shift+T",
        )
        top.addWidget(btn_tray_more)
        layout.addLayout(top)

        self.tray_table = QtWidgets.QTableWidget(0, 6)
        set_qt_a11y(
            self.tray_table,
            name="Tray items list",
            description="Table of installed Tray lots, rooms, and households. Press Ctrl+Shift+I to inspect, P for Quick Preview, or Delete to move to Trash.",
        )
        self.tray_table.setItemDelegate(_NoFocusDelegate(self.tray_table))
        self.tray_table.setAlternatingRowColors(True)
        self.tray_table.verticalHeader().setVisible(False)
        self.tray_table.verticalHeader().setDefaultSectionSize(34)
        self.tray_table.setHorizontalHeaderLabels(
            ["Name", "Slug", "Files", "Mode", "Companion CC", "Installed"]
        )
        self.tray_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.tray_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tray_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        hdr = self.tray_table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.tray_table.itemSelectionChanged.connect(self._update_tray_detail)
        self.tray_table.itemDoubleClicked.connect(lambda _: self._on_inspect_tray_selected())
        self.tray_table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tray_table.customContextMenuRequested.connect(self._on_tray_table_context_menu)

        # Card Grid view page inside stacked widget
        self.tray_grid_scroll = QtWidgets.QScrollArea()
        self.tray_grid_scroll.setWidgetResizable(True)
        self.tray_grid_container = QtWidgets.QWidget()
        self.tray_grid_layout = QtWidgets.QGridLayout(self.tray_grid_container)
        self.tray_grid_layout.setContentsMargins(4, 4, 4, 4)
        self.tray_grid_layout.setSpacing(12)
        self.tray_grid_scroll.setWidget(self.tray_grid_container)

        self.tray_view_stack = QtWidgets.QStackedWidget()
        self.tray_view_stack.addWidget(self.tray_table)
        self.tray_view_stack.addWidget(self.tray_grid_scroll)
        self.tray_view_stack.setCurrentIndex(1)
        layout.addWidget(self.tray_view_stack, 1)

        # Contextual Tray multi-select batch bar (shown whenever 2+ Tray items are selected)
        self.tray_batch_bar = QtWidgets.QFrame()
        self.tray_batch_bar.setObjectName("BrandBanner")
        tbatch = QtWidgets.QHBoxLayout(self.tray_batch_bar)
        tbatch.setContentsMargins(10, 6, 10, 6)
        tbatch.setSpacing(8)
        self.tray_batch_label = QtWidgets.QLabel("0 selected")
        self.tray_batch_label.setObjectName("StatusPill")
        tbatch.addWidget(self.tray_batch_label)
        btn_tb_trash = _make_btn(
            "Trash Selected Tray Items",
            "trash",
            variant="danger",
            description="Move all selected Tray items to recoverable Trash",
            shortcut="Delete",
        )
        btn_tb_trash.clicked.connect(self._on_remove_tray_selected)
        tbatch.addWidget(btn_tb_trash)
        tbatch.addStretch(1)
        btn_tb_clear = _make_plain_btn(
            "Clear Selection",
            accessible_name="Clear Tray Selection",
            description="Clear the current Tray multi-selection",
            shortcut="Esc",
        )
        btn_tb_clear.clicked.connect(self.clear_tray_selection)
        tbatch.addWidget(btn_tb_clear)
        self.tray_batch_bar.setVisible(False)
        layout.addWidget(self.tray_batch_bar)

        tray_actions = QtWidgets.QHBoxLayout()
        tray_actions.setSpacing(8)
        btn_tray_info = _make_btn(
            "Info",
            "info",
            accessible_name="Inspect Tray Item",
            description="Inspect Tray item preview photo, metadata, and files",
            shortcut="Ctrl+Shift+I",
        )
        btn_tray_info.clicked.connect(self._on_inspect_tray_selected)
        tray_actions.addWidget(btn_tray_info)

        btn_tray_cc = _make_btn(
            "Inspect CC && Export...",
            "conflicts",
            accessible_name="Inspect Tray Custom Content and Export",
            description="Find all Custom Content .package files used by the selected Household, Lot, or Room and export a shareable ZIP",
        )
        btn_tray_cc.clicked.connect(self._on_inspect_tray_cc_selected)
        tray_actions.addWidget(btn_tray_cc)

        btn_rm_tray = _make_btn(
            "Remove",
            "trash",
            variant="danger",
            accessible_name="Remove Tray Item",
            description="Move the selected Tray item to recoverable Trash",
            shortcut="Delete",
        )
        btn_rm_tray.clicked.connect(self._on_remove_tray_selected)
        tray_actions.addWidget(btn_rm_tray)
        tray_actions.addStretch(1)

        self.tray_detail_label = QtWidgets.QLabel("")
        self.tray_detail_label.setObjectName("BannerSubtitle")
        self.tray_detail_label.setWordWrap(True)
        tray_actions.addWidget(self.tray_detail_label, 1)
        layout.addLayout(tray_actions)
        self._tray_items_cache: list[Any] = []
        return page

    def refresh_tray_table(self) -> None:
        items = self.controller.list_tray_items(search=self.tray_search_input.text())
        self._tray_items_cache = items
        self.tray_table.setRowCount(len(items))
        for r, item in enumerate(items):
            name_cell = QtWidgets.QTableWidgetItem(item.name)
            slug_cell = QtWidgets.QTableWidgetItem(item.slug)
            slug_cell.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            files_cell = QtWidgets.QTableWidgetItem(str(len(item.files)))
            mode_cell = QtWidgets.QTableWidgetItem(item.deploy_mode)
            mode_cell.setForeground(QtGui.QColor(PALETTE["sky"]))
            cc_cell = QtWidgets.QTableWidgetItem("Yes" if item.has_companion_mods else "-")
            cc_cell.setForeground(
                QtGui.QColor(
                    PALETTE["amber_light"] if item.has_companion_mods else PALETTE["text_muted"]
                )
            )
            inst_date = item.installed_at.split("T")[0] if item.installed_at else "-"
            inst_cell = QtWidgets.QTableWidgetItem(inst_date)
            inst_cell.setForeground(QtGui.QColor(PALETTE["text_secondary"]))
            for c, cell in enumerate((name_cell, slug_cell, files_cell, mode_cell, cc_cell, inst_cell)):
                self.tray_table.setItem(r, c, cell)
        if self._tray_view_mode == "grid":
            self._rebuild_tray_grid(items)
        self._update_tray_detail()

    def set_tray_view_mode(self, mode: str) -> None:
        self._tray_view_mode = "grid" if mode == "grid" else "list"
        self.btn_tray_view_list.setChecked(self._tray_view_mode == "list")
        self.btn_tray_view_grid.setChecked(self._tray_view_mode == "grid")
        self.tray_view_stack.setCurrentIndex(1 if self._tray_view_mode == "grid" else 0)
        self.refresh_tray_table()

    def _on_select_tray_card(self, slug: str, modifiers: Any = None) -> None:
        mods_flag = modifiers if modifiers is not None else QtCore.Qt.KeyboardModifier.NoModifier
        ctrl = bool(mods_flag & QtCore.Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods_flag & QtCore.Qt.KeyboardModifier.ShiftModifier)
        if shift and self._selected_tray_grid_slug in self._tray_grid_order and slug in self._tray_grid_order:
            i1 = self._tray_grid_order.index(self._selected_tray_grid_slug)
            i2 = self._tray_grid_order.index(slug)
            lo, hi = min(i1, i2), max(i1, i2)
            self._selected_tray_grid_slugs.update(self._tray_grid_order[lo : hi + 1])
            self._selected_tray_grid_slug = slug
        elif ctrl:
            if slug in self._selected_tray_grid_slugs:
                self._selected_tray_grid_slugs.discard(slug)
            else:
                self._selected_tray_grid_slugs.add(slug)
            self._selected_tray_grid_slug = slug if slug in self._selected_tray_grid_slugs else (
                next(iter(self._selected_tray_grid_slugs), None)
            )
        else:
            self._selected_tray_grid_slug = slug
            self._selected_tray_grid_slugs = {slug}
        for card_slug, card in self._tray_grid_cards.items():
            card.set_selected(card_slug in self._selected_tray_grid_slugs)
        self._update_tray_detail()

    def _rebuild_tray_grid(self, items: list[Any]) -> None:
        prev_rows = self.tray_grid_layout.rowCount()
        prev_cols = self.tray_grid_layout.columnCount()
        while self.tray_grid_layout.count():
            child = self.tray_grid_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for r in range(prev_rows + 2):
            self.tray_grid_layout.setRowStretch(r, 0)
        for c in range(max(prev_cols, 4)):
            self.tray_grid_layout.setColumnStretch(c, 0)
        self._tray_grid_cards.clear()
        self._tray_grid_order = [i.slug for i in items]

        if not items:
            empty = QtWidgets.QLabel(
                "No Tray items tracked yet — click 'Scan Tray' to discover in-game houses & families, or 'Add Tray Archive...'."
            )
            empty.setObjectName("BannerSubtitle")
            empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.tray_grid_layout.addWidget(empty, 0, 0, 1, 4)
            self._selected_tray_grid_slug = None
            self._selected_tray_grid_slugs.clear()
            return

        valid_slugs = set(self._tray_grid_order)
        self._selected_tray_grid_slugs &= valid_slugs
        if self._selected_tray_grid_slug not in valid_slugs:
            self._selected_tray_grid_slug = items[0].slug
        if not self._selected_tray_grid_slugs and self._selected_tray_grid_slug:
            self._selected_tray_grid_slugs = {self._selected_tray_grid_slug}

        cols = max(2, min(4, max(1, (self.width() - 80) // 250)))
        for c in range(cols):
            self.tray_grid_layout.setColumnStretch(c, 1)
        for idx, item in enumerate(items):
            cover_path = self.controller.get_tray_cover_path(item.slug)
            card = _TrayCardWidget(
                item,
                cover_path,
                selected=(item.slug in self._selected_tray_grid_slugs),
                parent=self.tray_grid_container,
            )
            card.clicked_with_modifiers.connect(self._on_select_tray_card)
            card.double_clicked.connect(self._on_inspect_tray_slug)
            card.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            card.customContextMenuRequested.connect(
                lambda pos, s=item.slug, c=card: self._show_tray_context_menu(s, c.mapToGlobal(pos))
            )
            self._tray_grid_cards[item.slug] = card
            self.tray_grid_layout.addWidget(card, idx // cols, idx % cols)
        self.tray_grid_layout.setRowStretch((len(items) // cols) + 1, 1)

    def _update_tray_detail(self) -> None:
        selected_slugs = self._selected_tray_slugs()
        multi = len(selected_slugs) >= 2
        self.tray_batch_bar.setVisible(multi)
        if multi:
            self.tray_batch_label.setText(f"{len(selected_slugs)} selected")
        selected_slug = selected_slugs[0] if selected_slugs else None
        item = next((i for i in self._tray_items_cache if i.slug == selected_slug), None)
        if item is not None:
            preview = ", ".join(item.files[:8])
            if len(item.files) > 8:
                preview += f", ... (+{len(item.files) - 8} more)"
            self.tray_detail_label.setText(f"Files in {item.slug}: {preview}")
        else:
            self.tray_detail_label.setText(
                f"{len(self._tray_items_cache)} tracked Tray item(s) — "
                "deployed flat into Tray/ as required by The Sims 4."
            )

    def _selected_tray_slugs(self) -> list[str]:
        if self._tray_view_mode == "grid":
            if self._selected_tray_grid_slugs:
                return [s for s in self._tray_grid_order if s in self._selected_tray_grid_slugs]
            return [self._selected_tray_grid_slug] if self._selected_tray_grid_slug else []
        slugs: list[str] = []
        sel_model = self.tray_table.selectionModel()
        if sel_model is not None:
            rows = sorted({idx.row() for idx in sel_model.selectedRows()})
            for r in rows:
                cell = self.tray_table.item(r, 1)
                if cell and cell.text():
                    slugs.append(cell.text())
        if not slugs:
            row = self.tray_table.currentRow()
            if row >= 0:
                cell = self.tray_table.item(row, 1)
                if cell and cell.text():
                    slugs.append(cell.text())
        return slugs

    def _selected_tray_slug(self) -> str | None:
        slugs = self._selected_tray_slugs()
        return slugs[0] if slugs else None

    def select_all_visible_tray(self) -> None:
        if self._tray_view_mode == "grid":
            self._selected_tray_grid_slugs = set(self._tray_grid_order)
            self._selected_tray_grid_slug = self._tray_grid_order[0] if self._tray_grid_order else None
            for card_slug, card in self._tray_grid_cards.items():
                card.set_selected(card_slug in self._selected_tray_grid_slugs)
        else:
            self.tray_table.selectAll()
        self._update_tray_detail()
        self.statusBar().showMessage(f"Selected {len(self._selected_tray_slugs())} Tray item(s).")

    def clear_tray_selection(self) -> None:
        self.tray_table.clearSelection()
        self._selected_tray_grid_slugs.clear()
        self._selected_tray_grid_slug = None
        for card in self._tray_grid_cards.values():
            card.set_selected(False)
        self._update_tray_detail()
        self.statusBar().showMessage("Cleared Tray selection.")

    def _install_tray_path(self, source_path: Path) -> None:
        try:
            rec, warnings = self.controller.add_tray_item(source_path)
            self.refresh_all()
            self.statusBar().showMessage(
                f"Installed Tray item {rec.slug} ({len(rec.files)} file(s))."
            )
            if rec.has_companion_mods:
                ans = QtWidgets.QMessageBox.question(
                    self,
                    "Companion CC Found",
                    (
                        f"{rec.name} also includes .package/.ts4script custom content.\n\n"
                        "Would you like to install those companion mod files into Mods/ too?"
                    ),
                )
                if ans == QtWidgets.QMessageBox.StandardButton.Yes:
                    rep = self.controller.add_mod(source_path, slug=rec.slug, replace=True)
                    self.refresh_all()
                    self.statusBar().showMessage(
                        f"Installed Tray item {rec.slug} + {len(rep.mod.files)} companion mod file(s)."
                    )
            elif warnings:
                self.tray_detail_label.setText(" | ".join(warnings))
        except Exception as exc:
            self._show_error(str(exc))

    def _on_add_tray_archive(self) -> None:
        path_str, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Sims 4 Tray Archive or File",
            str(Path.home() / "Downloads"),
            "Sims 4 Tray (*.zip *.7z *.rar *.trayitem *.blueprint *.bpi *.householdbinary *.hhi *.sgi *.room *.rmi);;All Files (*)",
        )
        if path_str:
            self._install_tray_path(Path(path_str))

    def _on_add_tray_folder(self) -> None:
        chosen = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select Folder Containing Sims 4 Tray Files",
            str(Path.home() / "Downloads"),
        )
        if chosen:
            self._install_tray_path(Path(chosen))

    def _on_scan_tray(self) -> None:
        try:
            rep = self.controller.scan_tray()
            self.refresh_all()
            pruned_note = f", {len(rep.pruned)} pruned" if rep.pruned else ""
            msg = (
                f"Scanned Tray/: discovered {len(rep.discovered)} new item(s), "
                f"{rep.already_tracked} already tracked{pruned_note} ({rep.total_items} total)."
            )
            self.tray_detail_label.setText(msg)
            self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_open_tray_folder(self) -> None:
        ok, msg = self.controller.open_tray_folder()
        if not ok:
            self._show_error(msg)
        else:
            self.statusBar().showMessage(msg)

    def _on_inspect_tray_slug(self, slug: str) -> None:
        try:
            dialog = TrayInfoDialog(self.controller, slug, self)
            dialog.exec()
        except Exception as exc:
            self._show_error(str(exc))

    def _on_inspect_tray_selected(self) -> None:
        slug = self._selected_tray_slug()
        if not slug:
            self.statusBar().showMessage("Select a Tray item first to inspect it.")
            return
        self._on_inspect_tray_slug(slug)

    def _on_inspect_tray_cc_selected(self) -> None:
        slug = self._selected_tray_slug()
        if not slug:
            self.statusBar().showMessage("Select a Tray item first to inspect its Custom Content.")
            return
        dlg = TrayCCInspectorDialog(
            self.controller,
            slug,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dlg.exec()

    def _on_remove_tray_selected(self) -> None:
        slugs = self._selected_tray_slugs()
        if not slugs:
            self.statusBar().showMessage("Select a Tray item first.")
            return
        if len(slugs) == 1:
            prompt = f"Move Tray item {slugs[0]!r} to Trash?\n\nYou can restore it anytime from Trash."
            title = "Move Tray Item to Trash"
        else:
            preview = ", ".join(slugs[:6]) + (f" (+{len(slugs) - 6} more)" if len(slugs) > 6 else "")
            prompt = f"Move {len(slugs)} selected Tray item(s) to Trash?\n\n{preview}\n\nYou can restore them anytime from Trash."
            title = f"Move {len(slugs)} Tray Items to Trash"
        ans = QtWidgets.QMessageBox.question(self, title, prompt)
        if ans != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.controller.batch_remove_tray_items(slugs, permanent=False)
            self.clear_tray_selection()
            self.refresh_all()
            self.statusBar().showMessage(
                f"Moved {len(res.succeeded)} Tray item(s) to Trash (recoverable)."
            )
        except Exception as exc:
            self._show_error(str(exc))

    # ── Tab 2: Doctor & DBPF Conflicts ───────────────────────────────────────

    def _build_diagnostics_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        toolbar_card = QtWidgets.QFrame()
        toolbar_card.setObjectName("ToolbarCard")
        bar = QtWidgets.QHBoxLayout(toolbar_card)
        bar.setContentsMargins(12, 10, 12, 10)
        bar.setSpacing(8)

        btn_doc = _make_btn(
            "Run Doctor",
            "doctor",
            variant="primary",
            description="Check Mods/ for nested .ts4script files, broken symlinks, missing dependencies, Resource.cfg issues, and stale cache",
            shortcut="Ctrl+Shift+D",
        )
        btn_doc.clicked.connect(lambda: self._on_run_doctor(False))
        bar.addWidget(btn_doc)

        btn_fix = _make_btn(
            "Auto-Fix Issues",
            "doctor",
            variant="amber",
            accessible_name="Auto-Fix Doctor Issues",
            description="Run Doctor and automatically clear stale cache, repair Resource.cfg, enable mods in Options.ini, and remove empty directories",
        )
        btn_fix.clicked.connect(lambda: self._on_run_doctor(True))
        bar.addWidget(btn_fix)

        btn_conf = _make_btn(
            "DBPF Conflicts",
            "conflicts",
            description="Inspect DBPF 2.1 resource indexes across .package files to detect overlapping resource overrides",
        )
        btn_conf.clicked.connect(self._on_scan_conflicts)
        bar.addWidget(btn_conf)

        btn_scanners, scan_menu = _make_menu_btn(
            "Scanners",
            "search",
            page,
            accessible_name="Health and Security Scanners",
            description="Open Security Scan, Broken CC Scanner, CAS Mesh & Packs, Duplicate Finder, or Poly Scanner",
        )
        _add_menu_action(
            scan_menu,
            "Patch Compatibility Check...",
            "update",
            self._on_compat_check,
            tooltip="Cross-reference installed mods against community broken-mod / patch compatibility JSON feeds",
        )
        _add_menu_action(
            scan_menu,
            "3-Layer Security Scan...",
            "doctor",
            self._on_security_scan,
            tooltip="Scan for executables/magic bytes, suspicious .ts4script code, and optional ClamAV/VirusTotal hashes",
        )
        _add_menu_action(
            scan_menu,
            "Broken CC Scanner...",
            "warning",
            self._on_health_scan,
            tooltip="Scan Mods/ for Sims 2/3 packages, 0-byte/corrupt .package files, broken .ts4script zips, and stray archives",
        )
        _add_menu_action(
            scan_menu,
            "CAS Mesh & Packs...",
            "warning",
            self._on_cas_cc_check,
            tooltip="Scan CASP .package files for recolors missing their custom GEOM mesh and disabled/missing required packs",
        )
        scan_menu.addSeparator()
        _add_menu_action(
            scan_menu,
            "Find Duplicates...",
            "search",
            self._on_find_duplicates,
            tooltip="Find exact SHA-256 content duplicates and same-filename collisions, and move extras to Trash",
        )
        _add_menu_action(
            scan_menu,
            "High-Poly Mesh Scanner...",
            "conflicts",
            self._on_poly_scan,
            tooltip="Scan CAS (GEOM) & Build/Buy (MLOD) .package files for laggy high-polygon CC meshes",
        )
        bar.addWidget(btn_scanners)

        btn_cc_tools, cc_menu = _make_menu_btn(
            "CC Tools",
            "conflicts",
            page,
            accessible_name="Load Order and CC Optimization Tools",
            description="Manage Resource.cfg override priorities or reversibly merge CC packages",
        )
        _add_menu_action(
            cc_menu,
            "Load Order / Priorities...",
            "conflicts",
            self._on_priority_rules,
            tooltip="Manage Sims 4 Resource.cfg override priorities and resolve .package conflicts with one click",
        )
        _add_menu_action(
            cc_menu,
            "CAS CC Batch Fixer...",
            "edit",
            self._on_cas_batch_fixer,
            tooltip="Inspect CAS CC flags & swatches and apply backed-up batch fixes (Disallow for Random, Gender/Age flags)",
        )
        _add_menu_action(
            cc_menu,
            "CC Bundler (Merge / Unmerge)...",
            "add",
            self._on_cc_bundler,
            tooltip="Reversibly merge pure-.package CC mods into one fast-loading DBPF 2.1 .package (or unmerge back anytime)",
        )
        bar.addWidget(btn_cc_tools)
        bar.addStretch(1)
        layout.addWidget(toolbar_card)

        self.diag_output = QtWidgets.QPlainTextEdit()
        self.diag_output.setReadOnly(True)
        self.diag_output.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        set_qt_a11y(
            self.diag_output,
            name="Doctor and conflict scan results",
            description="Read-only report output from LlamaPkg Doctor and DBPF conflict scans",
        )
        layout.addWidget(self.diag_output, 1)
        return page

    def _on_run_doctor(self, apply_fixes: bool) -> None:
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
            self.diag_output.setPlainText("\n".join(lines))
            mode_lbl = "Doctor auto-fix" if apply_fixes else "Doctor scan"
            self.statusBar().showMessage(
                f"{mode_lbl} complete: {rep.ok_count} ok, {rep.warning_count} warning(s), {rep.error_count} error(s)."
            )

        self._run_async(
            "Running Doctor...",
            lambda: self.controller.run_doctor(
                fix_cache=apply_fixes,
                fix_resource_cfg=apply_fixes,
                fix_empty_dirs=apply_fixes,
                fix_options_ini=apply_fixes,
            ),
            _done,
        )

    def _on_scan_conflicts(self) -> None:
        def _done(rep: Any) -> None:
            lines = [
                f"DBPF 2.1 Conflicts — {rep.mods_dir}",
                f"Scanned {rep.scanned_packages} .package file(s), {rep.total_resources_indexed} resource(s)",
                "",
            ]
            if not rep.conflicts and not rep.corrupt_packages:
                lines.append("[OK] No cross-mod DBPF resource overrides detected.")
            for pair in rep.conflicts:
                tag = "RES " if pair.resolved_by_priority else ("HIGH" if pair.severity == "high" else "MED ")
                oa = pair.owner_a or "unmanaged"
                ob = pair.owner_b or "unmanaged"
                bd = ", ".join(f"{cnt}x {t}" for t, cnt in pair.type_breakdown.items())
                lines.append(
                    f"[{tag}] {pair.file_a} [{oa}, P{pair.priority_a}] <-> {pair.file_b} [{ob}, P{pair.priority_b}]"
                )
                lines.append(f"       {pair.shared_count} shared: {bd}")
                if pair.resolution_reason:
                    lines.append(f"       load order: {pair.resolution_reason}")
                for rk in pair.sample_resources[:5]:
                    lines.append(f"         - {rk.tgi} ({rk.type_name})")
            for cp in rep.corrupt_packages:
                lines.append(f"[ERR ] Corrupt .package: {cp.rel_path} — {cp.error}")
            self.diag_output.setPlainText("\n".join(lines))
            self.statusBar().showMessage(
                f"Conflict scan complete: {len(rep.conflicts)} pair(s)."
            )

        self._run_async("Scanning DBPF .package indexes...", self.controller.scan_conflicts, _done)

    def _on_find_duplicates(self) -> None:
        dialog = DuplicatesDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_poly_scan(self) -> None:
        dialog = PolyScanDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_security_scan(self) -> None:
        dialog = SecurityScanDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_compat_check(self) -> None:
        dialog = CompatCheckDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_check=True,
        )
        dialog.exec()

    def _on_health_scan(self) -> None:
        dialog = HealthScanDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_priority_rules(self) -> None:
        dialog = PriorityRulesDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_cc_bundler(self) -> None:
        dialog = CCBundlerDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
        )
        dialog.exec()

    def _on_cas_batch_fixer(self) -> None:
        dialog = CasBatchFixerDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    def _on_cas_cc_check(self) -> None:
        dialog = CasCCCheckDialog(
            self.controller,
            self,
            on_changed=self.refresh_all,
            auto_scan=True,
        )
        dialog.exec()

    # ── Tab 3: LastException Logs ────────────────────────────────────────────

    def _build_logs_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.log_file_combo = QtWidgets.QComboBox()
        self.log_file_combo.setMinimumWidth(300)
        set_qt_a11y(
            self.log_file_combo,
            name="Select exception or crash log",
            description="Choose which lastException or crash log file to inspect",
        )
        self.log_file_combo.currentIndexChanged.connect(lambda _: self._on_inspect_selected_log())
        bar.addWidget(self.log_file_combo, 1)

        btn_refresh = _make_btn(
            "Refresh Logs",
            "logs",
            variant="primary",
            description="Re-scan The Sims 4 user data folder for exception and crash logs",
            shortcut="F5",
        )
        btn_refresh.clicked.connect(self._on_inspect_logs)
        bar.addWidget(btn_refresh)

        btn_browse_log = _make_btn(
            "Browse File...",
            "folder",
            description="Choose any external lastException or crash log file from disk to inspect",
        )
        btn_browse_log.clicked.connect(self._on_browse_log_file)
        bar.addWidget(btn_browse_log)

        btn_clear = _make_btn(
            "Clear Logs && Cache",
            "cache",
            variant="amber",
            description="Delete old lastException logs and clear stale game cache files",
        )
        btn_clear.clicked.connect(self._on_clear_logs)
        bar.addWidget(btn_clear)
        layout.addLayout(bar)

        self.logs_output = QtWidgets.QPlainTextEdit()
        self.logs_output.setReadOnly(True)
        self.logs_output.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        set_qt_a11y(
            self.logs_output,
            name="Parsed exception log report",
            description="Read-only parsed traceback and suspected mod matches from the selected log file",
        )
        layout.addWidget(self.logs_output, 1)
        self._log_entries_cache: list[Any] = []
        return page

    def _refresh_log_file_combo(self) -> None:
        entries = self.controller.list_log_files()
        self._log_entries_cache = entries
        prev_path = self.log_file_combo.currentData()
        self.log_file_combo.blockSignals(True)
        self.log_file_combo.clear()
        if not entries:
            self.log_file_combo.addItem("(No exception or crash logs found)", None)
        else:
            for e in entries:
                label = (
                    f"{e.path.name} ({e.kind} · {format_size_bytes(e.size_bytes)} · "
                    f"{e.modified_at[:16].replace('T', ' ')})"
                )
                self.log_file_combo.addItem(label, str(e.path))
            if prev_path:
                idx = self.log_file_combo.findData(prev_path)
                if idx >= 0:
                    self.log_file_combo.setCurrentIndex(idx)
        self.log_file_combo.blockSignals(False)

    def _display_log_result(self, res: Any) -> None:
        if res is None:
            self.logs_output.setPlainText("No lastException/lastUIException logs found.")
            return
        lines = [
            f"Log: {res.log_file} ({res.total_reports} report(s))",
            "",
        ]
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
        self.logs_output.setPlainText("\n".join(lines))
        self.statusBar().showMessage(f"Inspected {res.log_file.name}.")

    def _on_inspect_selected_log(self) -> None:
        raw_path = self.log_file_combo.currentData()
        try:
            res = (
                self.controller.inspect_log(Path(str(raw_path)))
                if raw_path
                else self.controller.inspect_latest_log()
            )
            self._display_log_result(res)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_browse_log_file(self) -> None:
        start = str(self.controller.game_data_dir or Path.home())
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Sims 4 Exception or Crash Log",
            start,
            "Log Files (*.txt *.xml);;All Files (*)",
        )
        if not chosen:
            return
        try:
            res = self.controller.inspect_log(Path(chosen))
            self._display_log_result(res)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_inspect_logs(self) -> None:
        self._refresh_log_file_combo()
        self._on_inspect_selected_log()

    def _on_clear_logs(self) -> None:
        self._on_clear_cache(True)
        self._on_inspect_logs()

    # ── Tab 4: Profiles & 50/50 Bisect ───────────────────────────────────────

    def _build_profiles_bisect_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        prof_box = QtWidgets.QGroupBox("Mod Profiles && Portable Lockfile")
        prof_layout = QtWidgets.QVBoxLayout(prof_box)

        self.profiles_list = QtWidgets.QListWidget()
        self.profiles_list.setItemDelegate(_NoFocusDelegate(self.profiles_list))
        set_qt_a11y(
            self.profiles_list,
            name="Saved mod profiles list",
            description="List of saved mod profiles you can switch between or delete",
        )
        prof_layout.addWidget(self.profiles_list, 1)

        pbar = QtWidgets.QHBoxLayout()
        pbar.setSpacing(8)
        btn_save = _make_btn(
            "Save Profile...",
            "save",
            variant="primary",
            description="Save the currently enabled set of mods and optional Save & Pack launch preset as a named profile",
            shortcut="Ctrl+S",
        )
        btn_save.clicked.connect(self._on_save_profile)
        pbar.addWidget(btn_save)

        btn_play_prof = _make_btn(
            "Play Selected",
            "play",
            description="Switch to the selected profile, apply its Save & Pack preset, and launch The Sims 4",
        )
        btn_play_prof.clicked.connect(self._on_play_profile)
        pbar.addWidget(btn_play_prof)

        btn_use = _make_btn(
            "Switch to Selected",
            "check",
            description="Apply the selected profile by enabling its mods and disabling all others without launching",
        )
        btn_use.clicked.connect(self._on_use_profile)
        pbar.addWidget(btn_use)

        btn_prof_manage, prof_menu = _make_menu_btn(
            "Manage",
            "profiles",
            page,
            accessible_name="Manage Profiles and Lockfiles",
            description="Edit launch preset, save Empty Vanilla profile, delete selected profile, or export/restore a portable lockfile",
        )
        _add_menu_action(
            prof_menu,
            "Edit Launch Preset...",
            "edit",
            self._on_edit_profile_preset,
            tooltip="Link a Sims 4 Save slot, Pack Disabler override, or auto-backup option to the selected profile",
        )
        _add_menu_action(
            prof_menu,
            "Save Empty Vanilla",
            "profiles",
            self._on_save_vanilla,
            tooltip="Save a zero-mods 'vanilla' profile for quick clean testing",
        )
        _add_menu_action(
            prof_menu,
            "Delete Selected Profile",
            "trash",
            self._on_delete_profile,
            tooltip="Delete the selected saved profile (does not remove any mod files)",
        )
        prof_menu.addSeparator()
        _add_menu_action(
            prof_menu,
            "Export Lockfile...",
            "downloads",
            self._on_export_lockfile,
            tooltip="Export your mod list, sources, and enabled states to a portable JSON lockfile",
        )
        _add_menu_action(
            prof_menu,
            "Restore Lockfile...",
            "adopt",
            self._on_restore_lockfile,
            tooltip="Preview and restore mods and enabled states from a portable JSON lockfile",
        )
        prof_menu.addSeparator()
        _add_menu_action(
            prof_menu,
            "Export Mod Collection (.llamapack)...",
            "downloads",
            self._on_export_collection,
            tooltip="Export a shareable creator-friendly .llamapack collection (links & metadata only, never mod files)",
        )
        _add_menu_action(
            prof_menu,
            "Import Mod Collection (.llamapack)...",
            "adopt",
            self._on_import_collection,
            tooltip="Preview a .llamapack collection, apply curated metadata, and open missing creator links",
        )
        pbar.addWidget(btn_prof_manage)
        pbar.addStretch(1)
        prof_layout.addLayout(pbar)
        layout.addWidget(prof_box, 1)

        tools_box = QtWidgets.QGroupBox("Sims 4 Tools")
        tools_bar = QtWidgets.QHBoxLayout(tools_box)
        tools_bar.setSpacing(8)
        btn_saves = _make_btn(
            "Saves Backup...",
            "save",
            description="Snapshot, list, and roll back The Sims 4/saves/ backups",
            shortcut="Ctrl+Shift+B",
        )
        btn_saves.clicked.connect(self._on_saves_backup)
        tools_bar.addWidget(btn_saves)

        btn_patch = _make_btn(
            "Patch Day Safe Mode...",
            "warning",
            variant="amber",
            description="Disable all whole script mods (.ts4script) plus transitively dependent mods while keeping pure CC active",
            shortcut="Ctrl+Shift+P",
        )
        btn_patch.clicked.connect(self._on_patch_day)
        tools_bar.addWidget(btn_patch)

        btn_packs = _make_btn(
            "Pack Disabler...",
            "settings",
            description="Select Sims 4 Expansion/Game/Stuff Packs & Kits to generate the -disablepacks:... Steam Launch Options flag",
        )
        btn_packs.clicked.connect(self._on_pack_disabler)
        tools_bar.addWidget(btn_packs)
        tools_bar.addStretch(1)
        layout.addWidget(tools_box)

        bisect_box = QtWidgets.QGroupBox("50/50 Bisect Troubleshooting")
        bisect_layout = QtWidgets.QVBoxLayout(bisect_box)
        self.bisect_label = QtWidgets.QLabel()
        self.bisect_label.setWordWrap(True)
        bisect_layout.addWidget(self.bisect_label)

        bbar = QtWidgets.QHBoxLayout()
        bbar.setSpacing(8)
        self.btn_bisect_start = _make_btn(
            "Start 50/50 Bisect...",
            "bisect",
            variant="primary",
            description="Choose categories or pinned mods to keep enabled and start a 50/50 binary search",
        )
        self.btn_bisect_start.clicked.connect(self._on_bisect_start)
        bbar.addWidget(self.btn_bisect_start)

        self.btn_bisect_good = _make_btn(
            "Mark Good (No Bug)",
            "check",
            description="Report that the bug did NOT reproduce with the currently active half of mods",
        )
        self.btn_bisect_good.clicked.connect(lambda: self._on_bisect_verdict("good"))
        bbar.addWidget(self.btn_bisect_good)

        self.btn_bisect_bad = _make_btn(
            "Mark Bad (Bug Reproduces)",
            "warning",
            variant="amber",
            description="Report that the bug DID reproduce with the currently active half of mods",
        )
        self.btn_bisect_bad.clicked.connect(lambda: self._on_bisect_verdict("bad"))
        bbar.addWidget(self.btn_bisect_bad)

        self.btn_bisect_reset_dis = _make_btn(
            "Reset && Disable Culprit",
            "trash",
            variant="danger",
            description="End the bisect session, restore all other mods, and keep the isolated culprit disabled",
        )
        self.btn_bisect_reset_dis.clicked.connect(lambda: self._on_bisect_reset(True))
        bbar.addWidget(self.btn_bisect_reset_dis)

        self.btn_bisect_reset = _make_btn(
            "Reset All",
            "update",
            description="End the bisect session and restore all mods to their original pre-bisect state",
        )
        self.btn_bisect_reset.clicked.connect(lambda: self._on_bisect_reset(False))
        bbar.addWidget(self.btn_bisect_reset)
        bbar.addStretch(1)
        bisect_layout.addLayout(bbar)
        layout.addWidget(bisect_box)
        return page

    def _refresh_profiles_and_bisect(self) -> None:
        self.profiles_list.clear()
        for prof in self.controller.list_profiles():
            badges = prof.preset_badges()
            badge_str = f" · {' · '.join(badges)}" if badges else ""
            desc = f" — {prof.description}" if prof.description else ""
            item = QtWidgets.QListWidgetItem(
                make_qt_icon("profiles", QtGui),
                f"{prof.name} ({len(prof.enabled_mods)} mods){badge_str}{desc}",
            )
            item.setData(QtCore.Qt.ItemDataRole.UserRole, prof.name)
            tip_parts = [f"{prof.name} ({len(prof.enabled_mods)} enabled mod(s))"]
            if badges:
                tip_parts.extend(badges)
            if prof.description:
                tip_parts.append(prof.description)
            item.setToolTip("\n".join(tip_parts))
            self.profiles_list.addItem(item)

        state = self.controller.bisect_status()
        active = state is not None
        isolated = active and bool(state.culprit)
        self.btn_bisect_start.setVisible(not active)
        self.btn_bisect_good.setVisible(active and not isolated)
        self.btn_bisect_bad.setVisible(active and not isolated)
        self.btn_bisect_reset_dis.setVisible(isolated)
        self.btn_bisect_reset.setVisible(active)
        if state is None:
            self.bisect_label.setText(
                "No active 50/50 bisect session. Click 'Start 50/50 Bisect...' to isolate a broken mod."
            )
        elif state.culprit:
            self.bisect_label.setText(
                f"CULPRIT ISOLATED: {state.culprit} (found in {len(state.history)} step(s)). "
                "Click 'Reset & Disable Culprit' to restore all other mods."
            )
        else:
            self.bisect_label.setText(
                f"Step {state.step} — {len(state.suspects)} suspect(s) left "
                f"(~{state.estimated_steps_remaining} step(s) remaining). "
                f"Testing {len(state.active_half)} enabled mod(s); {len(state.inactive_half)} sidelined."
            )

    def _on_save_profile(self) -> None:
        dlg = ProfilePresetDialog(self.controller, self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted and dlg.saved_profile is not None:
            spec = dlg.saved_profile
            self.refresh_all()
            self.statusBar().showMessage(
                f"Saved profile {spec.name!r} ({len(spec.enabled_mods)} mod(s))."
            )

    def _on_edit_profile_preset(self) -> None:
        name = self._selected_profile_name()
        if not name:
            self.statusBar().showMessage("Select a profile first to edit its launch preset.")
            return
        try:
            prof = self.controller.get_profile(name)
        except Exception as exc:
            self._show_error(str(exc))
            return
        dlg = ProfilePresetDialog(self.controller, self, edit_profile=prof)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted and dlg.saved_profile is not None:
            spec = dlg.saved_profile
            self.refresh_all()
            self.statusBar().showMessage(f"Updated launch preset for profile {spec.name!r}.")

    def _on_play_profile(self) -> None:
        name = self._selected_profile_name()
        if not name:
            self.statusBar().showMessage("Select a profile first to launch.")
            return
        try:
            res = self.controller.launch_profile(name)
            self.refresh_all()
            self.statusBar().showMessage(res.message)
            if not res.launch.launched:
                QtWidgets.QMessageBox.warning(self, __app_name__, res.message)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_save_vanilla(self) -> None:
        try:
            spec = self.controller.save_profile("vanilla", description="Zero mods", empty=True)
            self.refresh_all()
            self.statusBar().showMessage(f"Saved empty profile {spec.name!r}.")
        except Exception as exc:
            self._show_error(str(exc))

    def _selected_profile_name(self) -> str | None:
        item = self.profiles_list.currentItem()
        if item is None:
            return None
        return str(item.data(QtCore.Qt.ItemDataRole.UserRole))

    def _on_use_profile(self) -> None:
        name = self._selected_profile_name()
        if not name:
            return
        try:
            res = self.controller.use_profile(name)
            self.refresh_all()
            self.statusBar().showMessage(
                f"Switched to {res.profile.name!r} (+{len(res.enabled_now)} / -{len(res.disabled_now)})."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_delete_profile(self) -> None:
        name = self._selected_profile_name()
        if not name:
            return
        try:
            self.controller.delete_profile(name)
            self.refresh_all()
            self.statusBar().showMessage(f"Deleted profile {name!r}.")
        except Exception as exc:
            self._show_error(str(exc))

    def _on_export_lockfile(self) -> None:
        dest, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Portable LlamaPkg Lockfile",
            str(Path.home() / "llamapkg-lock.json"),
            "JSON Files (*.json)",
        )
        if not dest:
            return
        try:
            written = self.controller.export_lockfile(Path(dest))
            self.statusBar().showMessage(f"Exported lockfile to {written}.")
        except Exception as exc:
            self._show_error(str(exc))

    def _on_restore_lockfile(self) -> None:
        src, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select LlamaPkg Lockfile to Restore",
            str(Path.home()),
            "JSON Files (*.json);;All Files (*)",
        )
        if not src:
            return
        dialog = RestoreLockfileDialog(
            self.controller,
            Path(src),
            self,
            on_changed=self.refresh_all,
            auto_preview=True,
        )
        dialog.exec()

    def _on_export_collection(self) -> None:
        title, ok = QtWidgets.QInputDialog.getText(
            self,
            "Export Shareable Mod Collection (.llamapack)",
            "Collection Title:",
            text="My Sims 4 Mod Collection",
        )
        if not ok or not title.strip():
            return
        dest, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Shareable Mod Collection (.llamapack)",
            str(Path.home() / "sims4-collection.llamapack"),
            "LlamaPkg Collections (*.llamapack);;JSON Files (*.json)",
        )
        if not dest:
            return
        try:
            written, coll = self.controller.export_collection(
                Path(dest),
                title=title.strip(),
            )
            self.statusBar().showMessage(
                f"Exported Mod Collection {coll.title!r} ({len(coll.mods)} mod link(s)) -> {written}."
            )
        except Exception as exc:
            self._show_error(str(exc))

    def _on_import_collection(self) -> None:
        src, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Shareable Mod Collection (.llamapack)",
            str(Path.home()),
            "LlamaPkg Collections (*.llamapack *.json);;All Files (*)",
        )
        if not src:
            return
        try:
            dialog = CollectionImportDialog(
                self.controller,
                Path(src),
                self,
                on_changed=self.refresh_all,
            )
            dialog.exec()
        except Exception as exc:
            self._show_error(str(exc))

    def _on_pack_disabler(self) -> None:
        dialog = PackDisablerDialog(self.controller, self)
        dialog.exec()
        flag = self.controller.get_disable_packs_flag()
        self.statusBar().showMessage(
            f"Disabled packs flag: {flag}" if flag else "All Sims 4 packs enabled."
        )

    def _on_saves_backup(self) -> None:
        dialog = SavesBackupDialog(self.controller, self)
        dialog.exec()

    def _on_patch_day(self) -> None:
        dialog = PatchDayDialog(self.controller, self, on_changed=self.refresh_all)
        dialog.exec()

    def _on_play_game(self) -> None:
        try:
            res = self.controller.launch_game(clear_stale_cache=True, apply_disabled_packs=True)
            self.statusBar().showMessage(res.message)
            if not res.launched:
                QtWidgets.QMessageBox.warning(self, __app_name__, res.message)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_bisect_start(self) -> None:
        dialog = BisectStartDialog(self.controller, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.result_action:
            self.refresh_all()
            state = dialog.result_action.state
            if state is not None:
                self.statusBar().showMessage(
                    f"Bisect started: {len(state.suspects)} suspects ({len(state.keep_enabled)} kept enabled)."
                )

    def _on_bisect_verdict(self, verdict: str) -> None:
        try:
            res = self.controller.bisect_verdict(verdict)
            self.refresh_all()
            if res.state is not None:
                msg = (
                    f"Culprit isolated: {res.state.culprit}!"
                    if res.state.culprit
                    else f"Bisect step {res.state.step}: {len(res.state.suspects)} suspects left."
                )
                self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_bisect_reset(self, disable_culprit: bool) -> None:
        try:
            self.controller.bisect_reset(disable_culprit=disable_culprit)
            self.refresh_all()
            self.statusBar().showMessage("Bisect session reset.")
        except Exception as exc:
            self._show_error(str(exc))

    # ── Tab 5: Settings ──────────────────────────────────────────────────────

    def _build_settings_tab(self) -> QtWidgets.QWidget:
        outer = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(outer)
        outer_layout.setContentsMargins(12, 12, 12, 12)
        outer_layout.setSpacing(10)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 6, 2)
        layout.setSpacing(12)

        # Group 1: Paths & Deployment
        paths_box = QtWidgets.QGroupBox("Paths && Deployment")
        paths_form = QtWidgets.QFormLayout(paths_box)
        paths_form.setSpacing(8)

        mods_row = QtWidgets.QHBoxLayout()
        mods_row.setSpacing(6)
        self.set_mods_dir_input = QtWidgets.QLineEdit()
        self.set_mods_dir_input.setPlaceholderText(
            "Leave blank to auto-detect Steam / Flatpak / Bottles Mods folder"
        )
        set_qt_a11y(
            self.set_mods_dir_input,
            name="Mods Directory",
            description="Path to The Sims 4 Mods folder, or leave blank to auto-detect",
        )
        mods_row.addWidget(self.set_mods_dir_input, 1)
        btn_browse_mods = _make_btn(
            "Browse...",
            "folder",
            accessible_name="Browse Mods Directory",
            description="Choose The Sims 4 Mods directory from a folder picker",
        )
        btn_browse_mods.clicked.connect(
            lambda: self._browse_folder(self.set_mods_dir_input, "Select The Sims 4 Mods Directory")
        )
        mods_row.addWidget(btn_browse_mods)
        btn_detect_mods = _make_btn(
            "Auto-Detect",
            "check",
            accessible_name="Auto-Detect Mods Directory",
            description="Scan Steam, Flatpak, and Bottles prefixes to detect The Sims 4 Mods folder automatically",
        )
        btn_detect_mods.clicked.connect(self._on_detect_mods_dir)
        mods_row.addWidget(btn_detect_mods)
        paths_form.addRow("Mods Directory:", mods_row)

        tray_row = QtWidgets.QHBoxLayout()
        tray_row.setSpacing(6)
        self.set_tray_dir_input = QtWidgets.QLineEdit()
        self.set_tray_dir_input.setPlaceholderText(
            "Leave blank to auto-detect sibling The Sims 4/Tray folder"
        )
        set_qt_a11y(
            self.set_tray_dir_input,
            name="Tray Directory",
            description="Path to The Sims 4 Tray folder, or leave blank to auto-detect sibling Tray folder",
        )
        tray_row.addWidget(self.set_tray_dir_input, 1)
        btn_browse_tray = _make_btn(
            "Browse...",
            "folder",
            accessible_name="Browse Tray Directory",
            description="Choose The Sims 4 Tray directory from a folder picker",
        )
        btn_browse_tray.clicked.connect(
            lambda: self._browse_folder(self.set_tray_dir_input, "Select The Sims 4 Tray Directory")
        )
        tray_row.addWidget(btn_browse_tray)
        btn_detect_tray = _make_btn(
            "Auto-Detect",
            "check",
            accessible_name="Auto-Detect Tray Directory",
            description="Automatically detect The Sims 4 Tray directory alongside your Mods folder",
        )
        btn_detect_tray.clicked.connect(self._on_detect_tray_dir)
        tray_row.addWidget(btn_detect_tray)
        paths_form.addRow("Tray Directory:", tray_row)

        dl_row = QtWidgets.QHBoxLayout()
        dl_row.setSpacing(6)
        self.set_downloads_dir_input = QtWidgets.QLineEdit()
        self.set_downloads_dir_input.setPlaceholderText(
            "Leave blank to auto-detect browser ~/Downloads folder"
        )
        set_qt_a11y(
            self.set_downloads_dir_input,
            name="Browser Downloads Directory",
            description="Folder watched when importing manual CurseForge, Patreon, or website downloads",
        )
        dl_row.addWidget(self.set_downloads_dir_input, 1)
        btn_browse_dl = _make_btn(
            "Browse...",
            "folder",
            accessible_name="Browse Browser Downloads Directory",
            description="Choose the folder where your web browser saves downloaded mod archives",
        )
        btn_browse_dl.clicked.connect(
            lambda: self._browse_folder(
                self.set_downloads_dir_input, "Select Browser Downloads Directory"
            )
        )
        dl_row.addWidget(btn_browse_dl)
        paths_form.addRow("Browser Downloads:", dl_row)

        self.set_deploy_mode_combo = QtWidgets.QComboBox()
        self.set_deploy_mode_combo.addItems(list(VALID_DEPLOY_MODES))
        set_qt_a11y(
            self.set_deploy_mode_combo,
            name="Deploy Mode",
            description="Choose symlink (recommended on Linux ext4/btrfs), hardlink, or copy (for NTFS/exFAT/Flatpak)",
        )
        paths_form.addRow("Deploy Mode:", self.set_deploy_mode_combo)

        tk_row = QtWidgets.QHBoxLayout()
        tk_row.setSpacing(10)
        self.set_toolkit_combo = QtWidgets.QComboBox()
        self.set_toolkit_combo.addItems(list(VALID_GUI_TOOLKITS))
        set_qt_a11y(
            self.set_toolkit_combo,
            name="Preferred GUI Toolkit",
            description="Choose auto, Qt6, or GTK4/libadwaita for the next GUI launch",
        )
        tk_row.addWidget(self.set_toolkit_combo)
        probe = probe_gui_toolkits()
        installed = []
        if probe.qt_available:
            installed.append(f"Qt6 ({probe.qt_binding})")
        if probe.gtk4_available:
            installed.append("GTK4/libadwaita" if probe.adwaita_available else "GTK4")
        tk_hint = QtWidgets.QLabel(
            f"Installed: {', '.join(installed) or 'none'} — applies on next launch"
        )
        tk_hint.setObjectName("BannerSubtitle")
        tk_row.addWidget(tk_hint, 1)
        paths_form.addRow("Preferred GUI Toolkit:", tk_row)

        theme_row = QtWidgets.QHBoxLayout()
        theme_row.setSpacing(10)
        self.set_theme_combo = QtWidgets.QComboBox()
        self.set_theme_combo.addItems(list(VALID_UI_THEMES))
        set_qt_a11y(
            self.set_theme_combo,
            name="Appearance Theme",
            description="Choose dark, light, system (follows OS), or high-contrast accessibility theme",
        )
        theme_row.addWidget(self.set_theme_combo)
        theme_hint = QtWidgets.QLabel(
            "Applies immediately on save (high-contrast maximizes WCAG AAA readability)"
        )
        theme_hint.setObjectName("BannerSubtitle")
        theme_row.addWidget(theme_hint, 1)
        paths_form.addRow("Appearance Theme:", theme_row)

        lang_row = QtWidgets.QHBoxLayout()
        lang_row.setSpacing(10)
        self.set_lang_combo = QtWidgets.QComboBox()
        self.set_lang_combo.addItems(list(VALID_UI_LANGUAGES))
        set_qt_a11y(
            self.set_lang_combo,
            name="Language",
            description="Choose interface language (gettext i18n locale, or auto to follow system locale)",
        )
        lang_row.addWidget(self.set_lang_combo)
        lang_hint = QtWidgets.QLabel("gettext i18n catalog (locales/<lang>/LC_MESSAGES/llamapkg.po)")
        lang_hint.setObjectName("BannerSubtitle")
        lang_row.addWidget(lang_hint, 1)
        paths_form.addRow("Language (i18n):", lang_row)

        upd_row = QtWidgets.QHBoxLayout()
        upd_row.setSpacing(10)
        self.set_update_channel_combo = QtWidgets.QComboBox()
        self.set_update_channel_combo.addItems(list(VALID_UPDATE_CHANNELS))
        set_qt_a11y(
            self.set_update_channel_combo,
            name="App update channel",
            description="Choose stable or nightly channel for optional LlamaPkg self-update notifications",
        )
        upd_row.addWidget(self.set_update_channel_combo)
        self.set_check_updates_cb = QtWidgets.QCheckBox("Notify on newer releases (opt-in)")
        set_qt_a11y(
            self.set_check_updates_cb,
            name="Opt-in app update notification",
            description="When enabled, checks GitHub Releases on your chosen channel for newer LlamaPkg versions",
        )
        upd_row.addWidget(self.set_check_updates_cb)
        btn_check_app = _make_btn(
            "Check for App Updates",
            "update",
            description="Check GitHub Releases right now for a newer version of LlamaPkg",
        )
        btn_check_app.clicked.connect(self._on_check_app_update)
        upd_row.addWidget(btn_check_app)
        upd_row.addStretch(1)
        paths_form.addRow("App Updates:", upd_row)
        layout.addWidget(paths_box)

        # Group 1b: Active Folders & Locations
        loc_box = QtWidgets.QGroupBox("Active Folders && Locations")
        loc_form = QtWidgets.QFormLayout(loc_box)
        loc_form.setSpacing(6)

        def _loc_row(
            label_text: str, open_cb: Callable[[], None] | None = None
        ) -> QtWidgets.QLabel:
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(8)
            val_lbl = QtWidgets.QLabel("")
            val_lbl.setObjectName("BannerSubtitle")
            val_lbl.setWordWrap(True)
            val_lbl.setTextInteractionFlags(
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
            )
            row.addWidget(val_lbl, 1)
            if open_cb is not None:
                btn_open = _make_btn(
                    "Open",
                    "folder",
                    accessible_name=f"Open {label_text.rstrip(':')}",
                    description=f"Open {label_text.rstrip(':')} in your default file manager",
                )
                btn_open.clicked.connect(open_cb)
                row.addWidget(btn_open)
            loc_form.addRow(label_text, row)
            return val_lbl

        self.loc_mods_label = _loc_row("Mods Folder:", self._on_open_mods_folder)
        self.loc_tray_label = _loc_row("Tray Folder:", self._on_open_tray_folder)
        self.loc_saves_label = _loc_row(
            "Saves Folder:",
            lambda: self.statusBar().showMessage(self.controller.open_saves_folder()[1]),
        )
        self.loc_staging_label = _loc_row("Staging Directory:")
        self.loc_config_label = _loc_row("Config File:")
        self.loc_db_label = _loc_row("Database File:")
        layout.addWidget(loc_box)

        # Group 2: CurseForge API
        cf_box = QtWidgets.QGroupBox("CurseForge Core API v1")
        cf_form = QtWidgets.QFormLayout(cf_box)
        cf_form.setSpacing(8)

        cf_key_row = QtWidgets.QHBoxLayout()
        cf_key_row.setSpacing(6)
        self.set_cf_key_input = QtWidgets.QLineEdit()
        self.set_cf_key_input.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.set_cf_key_input.setPlaceholderText("$2a$10$... (stored with chmod 600 in config.toml)")
        set_qt_a11y(
            self.set_cf_key_input,
            name="CurseForge API Key",
            description="CurseForge Core API v1 key stored locally with owner-only permissions",
        )
        cf_key_row.addWidget(self.set_cf_key_input, 1)
        btn_cf_show = _make_plain_btn(
            "Show",
            accessible_name="Show or Hide CurseForge API Key",
            description="Toggle visibility of the CurseForge API key field",
        )
        btn_cf_show.setCheckable(True)
        btn_cf_show.toggled.connect(
            lambda checked: (
                self.set_cf_key_input.setEchoMode(
                    QtWidgets.QLineEdit.EchoMode.Normal
                    if checked
                    else QtWidgets.QLineEdit.EchoMode.Password
                ),
                btn_cf_show.setText("Hide" if checked else "Show"),
            )
        )
        cf_key_row.addWidget(btn_cf_show)
        btn_cf_test = _make_btn(
            "Test API",
            "doctor",
            accessible_name="Test CurseForge API",
            description="Verify CurseForge API connectivity, HTTP status, and key validity",
        )
        btn_cf_test.clicked.connect(lambda: self._on_test_api("curseforge"))
        cf_key_row.addWidget(btn_cf_test)
        cf_form.addRow("API Key:", cf_key_row)

        self.set_cf_url_input = QtWidgets.QLineEdit()
        set_qt_a11y(self.set_cf_url_input, name="CurseForge Base URL", description="Base endpoint URL for CurseForge API requests")
        cf_form.addRow("Base URL:", self.set_cf_url_input)

        self.set_cf_timeout_input = QtWidgets.QLineEdit()
        self.set_cf_timeout_input.setPlaceholderText("20")
        set_qt_a11y(self.set_cf_timeout_input, name="CurseForge Timeout", description="HTTP timeout in seconds for CurseForge API calls")
        cf_form.addRow("Timeout (seconds):", self.set_cf_timeout_input)
        layout.addWidget(cf_box)

        # Group 3: Patreon
        pt_box = QtWidgets.QGroupBox("Patreon Integration")
        pt_form = QtWidgets.QFormLayout(pt_box)
        pt_form.setSpacing(8)

        pt_tok_row = QtWidgets.QHBoxLayout()
        pt_tok_row.setSpacing(6)
        self.set_pt_token_input = QtWidgets.QLineEdit()
        self.set_pt_token_input.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.set_pt_token_input.setPlaceholderText(
            "Optional OAuth2 v2 token (URL/RSS & browser handoff work without one)"
        )
        set_qt_a11y(
            self.set_pt_token_input,
            name="Patreon Access Token",
            description="Optional Patreon OAuth2 v2 access token",
        )
        pt_tok_row.addWidget(self.set_pt_token_input, 1)
        btn_pt_show = _make_plain_btn(
            "Show",
            accessible_name="Show or Hide Patreon Access Token",
            description="Toggle visibility of the Patreon access token field",
        )
        btn_pt_show.setCheckable(True)
        btn_pt_show.toggled.connect(
            lambda checked: (
                self.set_pt_token_input.setEchoMode(
                    QtWidgets.QLineEdit.EchoMode.Normal
                    if checked
                    else QtWidgets.QLineEdit.EchoMode.Password
                ),
                btn_pt_show.setText("Hide" if checked else "Show"),
            )
        )
        pt_tok_row.addWidget(btn_pt_show)
        btn_pt_test = _make_btn(
            "Test Patreon",
            "doctor",
            description="Verify Patreon API token and connectivity",
        )
        btn_pt_test.clicked.connect(lambda: self._on_test_api("patreon"))
        pt_tok_row.addWidget(btn_pt_test)
        pt_form.addRow("Access Token:", pt_tok_row)

        self.set_pt_url_input = QtWidgets.QLineEdit()
        set_qt_a11y(self.set_pt_url_input, name="Patreon Base URL", description="Base endpoint URL for Patreon API requests")
        pt_form.addRow("Base URL:", self.set_pt_url_input)

        self.set_pt_timeout_input = QtWidgets.QLineEdit()
        self.set_pt_timeout_input.setPlaceholderText("20")
        set_qt_a11y(self.set_pt_timeout_input, name="Patreon Timeout", description="HTTP timeout in seconds for Patreon API calls")
        pt_form.addRow("Timeout (seconds):", self.set_pt_timeout_input)
        layout.addWidget(pt_box)

        # Group 3b: itch.io Integration
        itch_box = QtWidgets.QGroupBox("itch.io Integration")
        itch_form = QtWidgets.QFormLayout(itch_box)
        itch_form.setSpacing(8)

        itch_key_row = QtWidgets.QHBoxLayout()
        itch_key_row.setSpacing(6)
        self.set_itch_key_input = QtWidgets.QLineEdit()
        self.set_itch_key_input.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.set_itch_key_input.setPlaceholderText(
            "Optional API key (public data.json, devlog.rss & browser handoff work without one)"
        )
        set_qt_a11y(
            self.set_itch_key_input,
            name="itch.io API Key",
            description="Optional itch.io API key for direct upload listings and downloads (stored chmod 600)",
        )
        itch_key_row.addWidget(self.set_itch_key_input, 1)
        btn_itch_show = _make_plain_btn(
            "Show",
            accessible_name="Show or Hide itch.io API Key",
            description="Toggle visibility of the itch.io API key field",
        )
        btn_itch_show.setCheckable(True)
        btn_itch_show.toggled.connect(
            lambda checked: (
                self.set_itch_key_input.setEchoMode(
                    QtWidgets.QLineEdit.EchoMode.Normal
                    if checked
                    else QtWidgets.QLineEdit.EchoMode.Password
                ),
                btn_itch_show.setText("Hide" if checked else "Show"),
            )
        )
        itch_key_row.addWidget(btn_itch_show)
        btn_itch_test = _make_btn(
            "Test itch.io",
            "doctor",
            description="Verify itch.io API key or confirm zero-auth public tracking mode",
        )
        btn_itch_test.clicked.connect(lambda: self._on_test_api("itch"))
        itch_key_row.addWidget(btn_itch_test)
        itch_form.addRow("API Key:", itch_key_row)

        self.set_itch_url_input = QtWidgets.QLineEdit()
        set_qt_a11y(
            self.set_itch_url_input,
            name="itch.io API Base URL",
            description="Base endpoint URL for itch.io API v1 requests",
        )
        itch_form.addRow("API Base URL:", self.set_itch_url_input)

        self.set_itch_timeout_input = QtWidgets.QLineEdit()
        self.set_itch_timeout_input.setPlaceholderText("20")
        set_qt_a11y(
            self.set_itch_timeout_input,
            name="itch.io Timeout",
            description="HTTP timeout in seconds for itch.io requests",
        )
        itch_form.addRow("Timeout (seconds):", self.set_itch_timeout_input)
        layout.addWidget(itch_box)

        # Group 4: Custom Website / Feed / Manifest Probe
        web_box = QtWidgets.QGroupBox("Custom Website / Feed / Manifest Probe")
        web_form = QtWidgets.QFormLayout(web_box)
        web_form.setSpacing(8)

        web_row = QtWidgets.QHBoxLayout()
        web_row.setSpacing(6)
        self.set_web_probe_input = QtWidgets.QLineEdit()
        self.set_web_probe_input.setPlaceholderText(
            "https://creator-site.com/... (webpage, RSS/Atom feed, GitHub/JSON manifest, or .zip)"
        )
        set_qt_a11y(
            self.set_web_probe_input,
            name="Website URL to Probe",
            description="Enter a creator webpage, RSS/Atom feed, JSON manifest, or archive URL to test update compatibility",
        )
        self.set_web_probe_input.returnPressed.connect(self._on_probe_web_url)
        web_row.addWidget(self.set_web_probe_input, 1)
        btn_web_probe = _make_btn(
            "Probe URL",
            "doctor",
            description="Check whether the entered website, feed, or manifest URL supports automated update tracking",
        )
        btn_web_probe.clicked.connect(self._on_probe_web_url)
        web_row.addWidget(btn_web_probe)
        web_form.addRow("URL to Probe:", web_row)
        layout.addWidget(web_box)

        # Group 5: 3-Layer Mod Security Scanner
        sec_box = QtWidgets.QGroupBox("3-Layer Mod Security Scanner")
        sec_form = QtWidgets.QFormLayout(sec_box)
        sec_form.setSpacing(8)

        self.set_sec_scan_install_cb = QtWidgets.QCheckBox(
            "Automatically scan archives & folders before installing (Layer 1 & Layer 2)"
        )
        set_qt_a11y(
            self.set_sec_scan_install_cb,
            name="Scan archives on install",
            description="Block archives containing executables, disguised binaries, or malicious .ts4script payloads on install",
        )
        sec_form.addRow("Install Guard:", self.set_sec_scan_install_cb)

        vt_row = QtWidgets.QHBoxLayout()
        vt_row.setSpacing(6)
        self.set_vt_key_input = QtWidgets.QLineEdit()
        self.set_vt_key_input.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.set_vt_key_input.setPlaceholderText(
            "Optional VirusTotal v3 API key for SHA-256 hash-only checks (stored chmod 600)"
        )
        set_qt_a11y(
            self.set_vt_key_input,
            name="VirusTotal API Key",
            description="Optional VirusTotal API key for privacy-first SHA-256 hash lookups without uploading files",
        )
        vt_row.addWidget(self.set_vt_key_input, 1)
        btn_vt_show = _make_plain_btn(
            "Show",
            accessible_name="Show or Hide VirusTotal API Key",
            description="Toggle visibility of the VirusTotal API key field",
        )
        btn_vt_show.setCheckable(True)
        btn_vt_show.toggled.connect(
            lambda checked: (
                self.set_vt_key_input.setEchoMode(
                    QtWidgets.QLineEdit.EchoMode.Normal
                    if checked
                    else QtWidgets.QLineEdit.EchoMode.Password
                ),
                btn_vt_show.setText("Hide" if checked else "Show"),
            )
        )
        vt_row.addWidget(btn_vt_show)
        btn_vt_test = _make_btn(
            "Test VirusTotal",
            "doctor",
            description="Verify VirusTotal v3 API key and connectivity via a hash-only lookup",
        )
        btn_vt_test.clicked.connect(lambda: self._on_test_api("virustotal"))
        vt_row.addWidget(btn_vt_test)
        sec_form.addRow("VirusTotal API Key:", vt_row)

        self.set_vt_url_input = QtWidgets.QLineEdit()
        set_qt_a11y(
            self.set_vt_url_input,
            name="VirusTotal API Base URL",
            description="Base endpoint URL for VirusTotal v3 API requests",
        )
        sec_form.addRow("VirusTotal Base URL:", self.set_vt_url_input)

        self.set_vt_timeout_input = QtWidgets.QLineEdit()
        self.set_vt_timeout_input.setPlaceholderText("20")
        set_qt_a11y(
            self.set_vt_timeout_input,
            name="VirusTotal Timeout",
            description="HTTP timeout in seconds for VirusTotal requests",
        )
        sec_form.addRow("Timeout (seconds):", self.set_vt_timeout_input)

        self.set_sec_excl_input = QtWidgets.QLineEdit()
        self.set_sec_excl_input.setPlaceholderText(
            "Comma-separated trusted mod slugs/names (e.g. better-exceptions)"
        )
        set_qt_a11y(
            self.set_sec_excl_input,
            name="Security Scanner Excluded Mods",
            description="Comma-separated slugs or names of trusted mods (such as Better Exceptions) to skip during security scans",
        )
        sec_form.addRow("Excluded Mods:", self.set_sec_excl_input)
        layout.addWidget(sec_box)

        # Group 6: Patch Compatibility Feeds
        compat_box = QtWidgets.QGroupBox("Patch Compatibility Feeds (Broken-Mod Status)")
        compat_form = QtWidgets.QFormLayout(compat_box)
        compat_form.setSpacing(8)

        cmp_row = QtWidgets.QHBoxLayout()
        cmp_row.setSpacing(6)
        self.set_compat_feeds_input = QtWidgets.QLineEdit()
        self.set_compat_feeds_input.setPlaceholderText(
            "https://.../compat-feed.json or local .json path (comma-separated)"
        )
        set_qt_a11y(
            self.set_compat_feeds_input,
            name="Patch Compatibility Feed URLs",
            description="Comma-separated http(s):// JSON feed URLs or local .json file paths for community broken-mod tracking",
        )
        cmp_row.addWidget(self.set_compat_feeds_input, 1)
        btn_cmp_browse = _make_btn(
            "Browse...",
            "folder",
            accessible_name="Browse Local Compatibility JSON Feed",
            description="Choose a local community compatibility JSON file from disk",
        )
        btn_cmp_browse.clicked.connect(self._on_browse_compat_feed)
        cmp_row.addWidget(btn_cmp_browse)
        btn_cmp_test = _make_btn(
            "Test Feed",
            "doctor",
            accessible_name="Test Compatibility Feed",
            description="Fetch and validate the configured Patch Compatibility JSON feed(s)",
        )
        btn_cmp_test.clicked.connect(lambda: self._on_test_api("compat"))
        cmp_row.addWidget(btn_cmp_test)
        compat_form.addRow("Feed URL(s) / JSON:", cmp_row)

        self.set_compat_timeout_input = QtWidgets.QLineEdit()
        self.set_compat_timeout_input.setPlaceholderText("15")
        set_qt_a11y(
            self.set_compat_timeout_input,
            name="Compatibility Feed Timeout",
            description="HTTP timeout in seconds when fetching remote Patch Compatibility feeds",
        )
        compat_form.addRow("Timeout (seconds):", self.set_compat_timeout_input)

        self.set_compat_auto_cb = QtWidgets.QCheckBox(
            "Highlight broken mods in Doctor and Patch Day Safe Mode"
        )
        set_qt_a11y(
            self.set_compat_auto_cb,
            name="Highlight broken mods on Patch Day",
            description="Include feed-flagged broken mods in Doctor diagnostics and Patch Day Safe Mode",
        )
        compat_form.addRow("Patch Day Integration:", self.set_compat_auto_cb)
        layout.addWidget(compat_box)

        self.settings_feedback_label = QtWidgets.QLabel("")
        self.settings_feedback_label.setObjectName("BannerSubtitle")
        self.settings_feedback_label.setWordWrap(True)
        layout.addWidget(self.settings_feedback_label)
        layout.addStretch(1)

        scroll.setWidget(content)
        outer_layout.addWidget(scroll, 1)

        # Bottom save/reload bar
        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)

        btn_desktop = _make_btn(
            "Install App Launcher",
            "app",
            description="Install LlamaPkg's .desktop launcher and stylized Llama SVG icon into ~/.local/share/",
        )
        btn_desktop.clicked.connect(self._on_install_desktop_launcher)
        footer.addWidget(btn_desktop)

        btn_reload = _make_btn(
            "Reload",
            "update",
            accessible_name="Reload Saved Settings",
            description="Discard unsaved edits and reload settings from config.toml",
            shortcut="F5",
        )
        btn_reload.clicked.connect(lambda: self._load_settings_fields(notify=True))
        footer.addWidget(btn_reload)

        btn_save = _make_btn(
            "Save Settings",
            "save",
            variant="primary",
            description="Persist all configuration changes to ~/.config/llamapkg/config.toml",
            shortcut="Ctrl+S",
        )
        btn_save.clicked.connect(self._on_save_settings)
        footer.addWidget(btn_save)
        outer_layout.addLayout(footer)
        return outer

    def _browse_folder(self, target_input: QtWidgets.QLineEdit, title: str) -> None:
        start = target_input.text().strip() or str(Path.home())
        chosen = QtWidgets.QFileDialog.getExistingDirectory(self, title, start)
        if chosen:
            target_input.setText(chosen)

    def _on_browse_compat_feed(self) -> None:
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Community Compatibility JSON Feed",
            str(Path.home()),
            "JSON Feeds (*.json);;All Files (*)",
        )
        if chosen:
            self.set_compat_feeds_input.setText(chosen)

    def _on_detect_mods_dir(self) -> None:
        installs = self.controller.detect_installations()
        if not installs:
            self.settings_feedback_label.setText(
                "No Steam, Flatpak, or Bottles Sims 4 installation auto-detected. Use Browse to pick Mods/ manually."
            )
            self.statusBar().showMessage("No Sims 4 Mods folder auto-detected.")
            return
        best = installs[0]
        self.set_mods_dir_input.setText(str(best.mods_dir))
        self.settings_feedback_label.setText(
            f"Detected ({best.source_kind}): {best.mods_dir} — click 'Save Settings' to persist."
        )
        self.statusBar().showMessage(f"Auto-detected Sims 4 Mods folder ({best.source_kind}).")

    def _on_detect_tray_dir(self) -> None:
        installs = self.controller.detect_installations()
        if installs:
            best = installs[0]
            tray_path = best.game_data_dir / "Tray"
            self.set_tray_dir_input.setText(str(tray_path))
            self.settings_feedback_label.setText(
                f"Detected ({best.source_kind}): {tray_path} — click 'Save Settings' to persist."
            )
            self.statusBar().showMessage(f"Auto-detected Sims 4 Tray folder ({best.source_kind}).")
            return
        raw_mods = self.set_mods_dir_input.text().strip()
        base_mods = Path(raw_mods).expanduser() if raw_mods else self.controller.mods_dir
        if base_mods is not None:
            gdir = base_mods.parent if base_mods.name.lower() == "mods" else base_mods
            tray_path = gdir / "Tray"
            self.set_tray_dir_input.setText(str(tray_path))
            self.settings_feedback_label.setText(
                f"Derived from Mods folder: {tray_path} — click 'Save Settings' to persist."
            )
            self.statusBar().showMessage("Derived Sims 4 Tray folder from Mods directory.")
            return
        self.settings_feedback_label.setText(
            "No Sims 4 Tray folder auto-detected. Use Browse to pick Tray/ manually."
        )
        self.statusBar().showMessage("No Sims 4 Tray folder auto-detected.")

    def _load_settings_fields(self, *, notify: bool = False) -> None:
        cfg = self.controller.load_persisted_config()
        self.set_mods_dir_input.setText(str(cfg.mods_dir) if cfg.mods_dir else "")
        self.set_tray_dir_input.setText(str(cfg.tray_dir) if cfg.tray_dir else "")
        self.set_downloads_dir_input.setText(
            str(cfg.browser_downloads_dir) if cfg.browser_downloads_dir else ""
        )
        self.set_deploy_mode_combo.setCurrentText(cfg.deploy_mode)
        self.set_toolkit_combo.setCurrentText(cfg.ui.toolkit)
        self.set_theme_combo.setCurrentText(cfg.ui.theme)
        self.set_lang_combo.setCurrentText(cfg.ui.language)
        self.set_update_channel_combo.setCurrentText(cfg.ui.update_channel)
        self.set_check_updates_cb.setChecked(bool(cfg.ui.check_updates))
        self.set_cf_key_input.setText(cfg.curseforge.api_key or "")
        self.set_cf_url_input.setText(cfg.curseforge.base_url)
        self.set_cf_timeout_input.setText(f"{cfg.curseforge.timeout_seconds:g}")
        self.set_pt_token_input.setText(cfg.patreon.access_token or "")
        self.set_pt_url_input.setText(cfg.patreon.base_url)
        self.set_pt_timeout_input.setText(f"{cfg.patreon.timeout_seconds:g}")
        self.set_itch_key_input.setText(cfg.itch.api_key or "")
        self.set_itch_url_input.setText(cfg.itch.api_base_url)
        self.set_itch_timeout_input.setText(f"{cfg.itch.timeout_seconds:g}")
        self.set_sec_scan_install_cb.setChecked(bool(cfg.security.scan_on_install))
        self.set_vt_key_input.setText(cfg.security.virustotal_api_key or "")
        self.set_vt_url_input.setText(cfg.security.virustotal_base_url)
        self.set_vt_timeout_input.setText(f"{cfg.security.virustotal_timeout_seconds:g}")
        self.set_sec_excl_input.setText(", ".join(cfg.security.excluded_slugs))
        self.set_compat_feeds_input.setText(", ".join(cfg.compat.feed_urls))
        self.set_compat_timeout_input.setText(f"{cfg.compat.timeout_seconds:g}")
        self.set_compat_auto_cb.setChecked(bool(cfg.compat.auto_check_on_patch))
        if notify:
            msg = "Reloaded saved settings from config.toml."
            self.settings_feedback_label.setText(msg)
            self.statusBar().showMessage(msg)
        else:
            self.settings_feedback_label.setText("")

    def apply_theme(self, theme: str) -> str:
        """Apply Light / Dark / System / High-Contrast theme live to the Qt6 application."""
        resolved = resolve_theme_mode(theme)
        app = QtWidgets.QApplication.instance()
        qss = build_qt_stylesheet(resolved)
        if app is not None:
            _apply_theme_palette(app, resolved)
            app.setStyleSheet(qss)
        self.setStyleSheet(qss)
        return resolved

    def _on_save_settings(self) -> None:
        try:
            saved = self.controller.save_settings(
                mods_dir=self.set_mods_dir_input.text(),
                tray_dir=self.set_tray_dir_input.text(),
                browser_downloads_dir=self.set_downloads_dir_input.text(),
                deploy_mode=self.set_deploy_mode_combo.currentText(),
                ui_toolkit=self.set_toolkit_combo.currentText(),
                ui_theme=self.set_theme_combo.currentText(),
                ui_language=self.set_lang_combo.currentText(),
                ui_check_updates=self.set_check_updates_cb.isChecked(),
                ui_update_channel=self.set_update_channel_combo.currentText(),
                curseforge_api_key=self.set_cf_key_input.text(),
                curseforge_base_url=self.set_cf_url_input.text(),
                curseforge_timeout=self.set_cf_timeout_input.text(),
                patreon_access_token=self.set_pt_token_input.text(),
                patreon_base_url=self.set_pt_url_input.text(),
                patreon_timeout=self.set_pt_timeout_input.text(),
                itch_api_key=self.set_itch_key_input.text(),
                itch_api_base_url=self.set_itch_url_input.text(),
                itch_timeout=self.set_itch_timeout_input.text(),
                scan_on_install=self.set_sec_scan_install_cb.isChecked(),
                virustotal_api_key=self.set_vt_key_input.text(),
                virustotal_base_url=self.set_vt_url_input.text(),
                virustotal_timeout=self.set_vt_timeout_input.text(),
                security_excluded_slugs=self.set_sec_excl_input.text(),
                compat_feed_urls=self.set_compat_feeds_input.text(),
                compat_timeout=self.set_compat_timeout_input.text(),
                compat_auto_check=self.set_compat_auto_cb.isChecked(),
            )
            self.apply_theme(saved.ui.theme)
            set_locale(saved.ui.language)
            self.refresh_all()
            msg = (
                f"Saved settings (deploy: {saved.deploy_mode}, toolkit: {saved.ui.toolkit}, "
                f"theme: {saved.ui.theme}, lang: {saved.ui.language}, "
                f"excluded mods: {len(saved.security.excluded_slugs)})."
            )
            self.settings_feedback_label.setText(msg)
            self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_check_app_update(self) -> None:
        channel = self.set_update_channel_combo.currentText()
        self.settings_feedback_label.setText(
            f"Checking GitHub Releases ({channel} channel) for LlamaPkg updates..."
        )
        self.statusBar().showMessage(f"Checking LlamaPkg updates ({channel})...")
        worker = _WorkerThread(
            lambda: self.controller.check_app_update(channel=channel, refresh=True),
            self,
        )

        def _done(info: Any) -> None:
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
            self.settings_feedback_label.setText(msg)
            self.statusBar().showMessage(msg)

        worker.finished_ok.connect(_done)
        worker.failed.connect(
            lambda err: (
                self.settings_feedback_label.setText(f"Update check failed: {err}"),
                self.statusBar().showMessage(f"Update check failed: {err}"),
            )
        )
        self._workers.append(worker)
        worker.start()

    def _on_test_api(self, provider: str) -> None:
        cf_key = self.set_cf_key_input.text()
        cf_url = self.set_cf_url_input.text()
        pt_tok = self.set_pt_token_input.text()
        pt_url = self.set_pt_url_input.text()
        itch_key = self.set_itch_key_input.text()
        itch_url = self.set_itch_url_input.text()
        vt_key = self.set_vt_key_input.text()
        vt_url = self.set_vt_url_input.text()
        vt_timeout = self.set_vt_timeout_input.text()
        cmp_feeds = self.set_compat_feeds_input.text()
        cmp_timeout = self.set_compat_timeout_input.text()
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
            self.settings_feedback_label.setText(text)
            self.statusBar().showMessage(text)

        self._run_async(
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
        url = self.set_web_probe_input.text().strip()
        if not url:
            msg = "Enter an http(s):// URL to probe first."
            self.settings_feedback_label.setText(msg)
            self.statusBar().showMessage(msg)
            return

        def _done(diag: Any) -> None:
            status = f"HTTP {diag.status_code}" if diag.status_code else "no HTTP response"
            prefix = "[OK]" if diag.ok else "[ERR]"
            text = f"{prefix} Web ({status}): {diag.diagnosis}"
            if diag.hint:
                text += f" — {diag.hint}"
            self.settings_feedback_label.setText(text)
            self.statusBar().showMessage(text)

        self._run_async(
            f"Probing {url}...",
            lambda: self.controller.probe_web_url(url),
            _done,
        )

    def _on_install_desktop_launcher(self) -> None:
        try:
            st = self.controller.install_desktop_launcher()
            msg = f"Installed desktop launcher ({st.desktop_file}) & SVG icon ({st.icon_file})."
            self.settings_feedback_label.setText(msg)
            self.statusBar().showMessage(msg)
        except Exception as exc:
            self._show_error(str(exc))

    def _on_acknowledge_patch(self) -> None:
        gv = self.controller.acknowledge_game_version()
        self.refresh_all()
        if gv.current_version:
            self.statusBar().showMessage(
                f"Acknowledged The Sims 4 patch {gv.current_version}."
            )

    def refresh_all(self) -> None:
        summary = self.controller.summary()
        mods_txt = (
            f"{summary.mods_dir}  ({summary.deploy_mode})"
            if summary.mods_dir
            else (summary.error or "(not detected)")
        )
        self.header_label.setText(f"The Sims 4 Mod & Tray Manager  ·  Deploy: {summary.deploy_mode}")
        self.loc_mods_label.setText(mods_txt)
        self.loc_tray_label.setText(
            str(self.controller.tray_dir) if self.controller.tray_dir else "(not detected)"
        )
        self.loc_saves_label.setText(
            str(self.controller.saves_dir) if self.controller.saves_dir else "(not detected)"
        )
        self.loc_staging_label.setText(str(self.controller.paths.staging_dir))
        self.loc_config_label.setText(str(self.controller.paths.config_file))
        self.loc_db_label.setText(str(self.controller.paths.db_file))
        self.status_pill.setText(f"{summary.enabled_mods} / {summary.total_mods} active")
        self.bisect_pill.setVisible(summary.bisect_active)
        gv = self.controller.check_game_version()
        if gv.current_version:
            self.game_ver_pill.setText(f"Sims 4 {gv.current_version}")
            self.game_ver_pill.setVisible(True)
        else:
            self.game_ver_pill.setVisible(False)
        if gv.updated_since_last_seen and gv.current_version:
            stale_note = (
                f" — {len(gv.stale_script_mods)} enabled script mod(s) predate this patch."
                if gv.stale_script_mods
                else " — review script mods before loading saves."
            )
            self.patch_banner_label.setText(
                f"Sims 4 patch detected: {gv.last_seen_version} → {gv.current_version}{stale_note}"
            )
            self.patch_banner.setVisible(True)
        else:
            self.patch_banner.setVisible(False)
        self._populate_category_combos()
        self.refresh_mods_table()
        self.refresh_tray_table()
        self._refresh_log_file_combo()
        self._refresh_profiles_and_bisect()
        trash_cnt = len(self.controller.list_trash_items())
        trash_txt = f"Trash ({trash_cnt})" if trash_cnt else "Trash"
        self.btn_trash.setText(trash_txt)
        self.btn_tray_trash.setText(trash_txt)


def run_qt_gui(controller: LlamaPkgController) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    resolved_theme = _apply_theme_palette(app, controller.config.ui.theme)
    app.setApplicationName(__app_name__)
    app.setDesktopFileName(__app_id__)
    app.setWindowIcon(make_qt_icon("app", QtGui))
    app.setStyleSheet(build_qt_stylesheet(resolved_theme))
    window = LlamaPkgQtWindow(controller)
    window.show()
    return int(app.exec())
