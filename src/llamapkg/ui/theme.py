# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Unified LlamaPkg 'Moodlet Studio' design tokens, Qt6 QSS, and GTK4/libadwaita CSS."""

from __future__ import annotations

from pathlib import Path

CHEVRON_DOWN_SVG = Path(__file__).resolve().parent / "assets" / "chevron-down.svg"

PALETTE: dict[str, str] = {
    # Surfaces (cozy dark studio slate)
    "bg_window": "#0F172A",
    "bg_header": "#131D33",
    "bg_surface": "#1E293B",
    "bg_surface_alt": "#182234",
    "bg_input": "#26354B",
    "bg_hover": "#2D3F59",
    "border": "#334155",
    "border_strong": "#475569",
    # Typography (WCAG 2.1 AA >= 4.5:1 contrast across all dark surfaces)
    "text_primary": "#F1F5F9",
    "text_secondary": "#A5B4C8",
    "text_muted": "#94A3B8",
    "focus_ring": "#38BDF8",
    # Brand & moodlet accents (emerald diamond + warm parcel amber)
    "emerald": "#10B981",
    "emerald_hover": "#059669",
    "emerald_light": "#34D399",
    "emerald_tint": "rgba(16, 185, 129, 0.18)",
    "amber": "#F59E0B",
    "amber_hover": "#D97706",
    "amber_light": "#FBBF24",
    "amber_tint": "rgba(245, 158, 11, 0.18)",
    "coral": "#EF4444",
    "coral_hover": "#DC2626",
    "coral_tint": "rgba(239, 68, 68, 0.18)",
    "sky": "#38BDF8",
    "sky_tint": "rgba(56, 189, 248, 0.16)",
    "lavender": "#A78BFA",
    "lavender_tint": "rgba(167, 139, 250, 0.16)",
}

# Distinct harmonious pill colors for Sims 4 mod categories.
CATEGORY_COLORS: dict[str, tuple[str, str]] = {
    # category -> (foreground_hex, background_rgba)
    "gameplay": ("#34D399", "rgba(16, 185, 129, 0.18)"),
    "bug-fix": ("#FB7185", "rgba(244, 63, 94, 0.18)"),
    "utility": ("#38BDF8", "rgba(56, 189, 248, 0.18)"),
    "library": ("#818CF8", "rgba(129, 140, 248, 0.20)"),
    "ui": ("#2DD4BF", "rgba(45, 212, 191, 0.18)"),
    "cas": ("#C084FC", "rgba(192, 132, 252, 0.20)"),
    "build-buy": ("#FBBF24", "rgba(245, 158, 11, 0.20)"),
    "override": ("#FB923C", "rgba(251, 146, 60, 0.20)"),
    "tuning": ("#60A5FA", "rgba(96, 165, 250, 0.18)"),
    "other": ("#CBD5E1", "rgba(148, 163, 184, 0.18)"),
}


def category_colors(category: str | None) -> tuple[str, str]:
    """Return `(fg_hex, bg_rgba)` for a mod category badge."""
    if not category:
        return ("#94A3B8", "rgba(148, 163, 184, 0.14)")
    return CATEGORY_COLORS.get(category.lower(), ("#A78BFA", "rgba(167, 139, 250, 0.18)"))


def build_qt_stylesheet() -> str:
    """Return the unified Qt6 QSS stylesheet for LlamaPkg."""
    p = PALETTE
    chevron_url = CHEVRON_DOWN_SVG.as_posix()
    return f"""
QMainWindow, QDialog {{
    background-color: {p['bg_window']};
    color: {p['text_primary']};
    font-size: 13px;
}}

QWidget {{
    color: {p['text_primary']};
}}

QFrame#BrandBanner {{
    background-color: {p['bg_header']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}

QLabel#BannerTitle {{
    font-size: 16px;
    font-weight: 700;
    color: {p['text_primary']};
}}

QLabel#BannerSubtitle {{
    font-size: 12px;
    color: {p['text_secondary']};
}}

QLabel#StatusPill {{
    background-color: {p['emerald_tint']};
    color: {p['emerald_light']};
    border: 1px solid {p['emerald']};
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 12px;
}}

QLabel#BisectPill {{
    background-color: {p['amber_tint']};
    color: {p['amber_light']};
    border: 1px solid {p['amber']};
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 12px;
}}

QTabWidget::pane {{
    border: 1px solid {p['border']};
    border-radius: 10px;
    background-color: {p['bg_surface']};
    margin-top: 4px;
}}

QTabBar::tab {{
    background-color: {p['bg_surface_alt']};
    color: {p['text_secondary']};
    border: 1px solid {p['border']};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 8px 16px;
    margin-right: 4px;
    font-weight: 600;
}}

QTabBar::tab:hover {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}

QTabBar::tab:selected {{
    background-color: {p['bg_surface']};
    color: {p['emerald_light']};
    border-color: {p['emerald']};
}}

QTabBar::tab:focus {{
    border: 2px solid {p['focus_ring']};
    color: {p['text_primary']};
}}

QLineEdit, QComboBox, QSpinBox {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 7px;
    padding: 6px 10px;
    min-height: 20px;
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 2px solid {p['focus_ring']};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    border-left: 1px solid {p['border']};
    border-top-right-radius: 7px;
    border-bottom-right-radius: 7px;
    background-color: {p['bg_surface_alt']};
}}

QComboBox::down-arrow {{
    image: url({chevron_url});
    width: 12px;
    height: 12px;
}}

QComboBox QFrame, QComboBoxPrivateContainer {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border_strong']};
    border-radius: 7px;
    padding: 2px;
}}

QComboBox QAbstractItemView {{
    background-color: {p['bg_surface']};
    color: {p['text_primary']};
    selection-background-color: {p['emerald_hover']};
    selection-color: #FFFFFF;
    border: none;
    outline: none;
    padding: 2px;
}}

QComboBox QAbstractItemView::item {{
    min-height: 24px;
    padding: 4px 10px;
    border-radius: 4px;
}}

QComboBox QAbstractItemView::item:hover {{
    background-color: {p['bg_hover']};
}}

QPushButton {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: {p['bg_hover']};
    border-color: {p['border_strong']};
}}

QPushButton:pressed {{
    background-color: {p['bg_surface_alt']};
}}

QPushButton:focus {{
    border: 2px solid {p['focus_ring']};
}}

QPushButton[variant="primary"] {{
    background-color: {p['emerald']};
    color: #052E16;
    border-color: {p['emerald']};
}}

QPushButton[variant="primary"]:hover {{
    background-color: {p['emerald_light']};
    border-color: {p['emerald_light']};
}}

QPushButton[variant="primary"]:focus {{
    border: 2px solid #FFFFFF;
}}

QPushButton[variant="amber"] {{
    background-color: {p['amber_tint']};
    color: {p['amber_light']};
    border-color: {p['amber']};
}}

QPushButton[variant="amber"]:hover {{
    background-color: {p['amber']};
    color: #1C1917;
}}

QPushButton[variant="amber"]:focus {{
    border: 2px solid {p['focus_ring']};
}}

QPushButton[variant="danger"] {{
    background-color: {p['coral_tint']};
    color: #FCA5A5;
    border-color: {p['coral']};
}}

QPushButton[variant="danger"]:hover {{
    background-color: {p['coral']};
    color: #FFFFFF;
}}

QPushButton[variant="danger"]:focus {{
    border: 2px solid {p['focus_ring']};
}}

QTableWidget, QListWidget, QPlainTextEdit {{
    background-color: {p['bg_window']};
    alternate-background-color: {p['bg_surface_alt']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    gridline-color: {p['border']};
    selection-background-color: {p['emerald_tint']};
    selection-color: {p['text_primary']};
    outline: 0;
}}

QTableWidget:focus, QListWidget:focus, QPlainTextEdit:focus {{
    border: 2px solid {p['focus_ring']};
}}

QPlainTextEdit[inputStyle="true"] {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 7px;
    padding: 4px 6px;
}}

QPlainTextEdit[inputStyle="true"]:focus {{
    border: 2px solid {p['focus_ring']};
}}

#ToolbarCard {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}

QTableWidget::item {{
    padding: 0px 10px;
    border: none;
    outline: none;
    background-color: transparent;
}}

QTableWidget::item:alternate {{
    background-color: {p['bg_surface_alt']};
}}

QTableWidget::item:selected, QTableWidget::item:selected:active, QTableWidget::item:selected:!active {{
    padding: 0px 10px;
    border: none;
    outline: none;
    background-color: {p['emerald_tint']};
    color: {p['text_primary']};
}}

QListWidget::item {{
    padding: 6px 10px;
    border: none;
    outline: none;
    background-color: transparent;
}}

QListWidget::item:selected, QListWidget::item:selected:active, QListWidget::item:selected:!active {{
    padding: 6px 10px;
    border: none;
    outline: none;
    background-color: {p['emerald_tint']};
    color: {p['text_primary']};
}}

QAbstractItemView::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p['border_strong']};
    background-color: {p['bg_input']};
}}

QAbstractItemView::indicator:hover {{
    border-color: {p['emerald_light']};
}}

QAbstractItemView::indicator:checked {{
    background-color: {p['emerald']};
    border-color: {p['emerald_light']};
}}

QAbstractItemView::indicator:disabled {{
    background-color: {p['bg_window']};
    border-color: {p['border']};
}}

QHeaderView {{
    background-color: {p['bg_header']};
    border: none;
    border-bottom: 1px solid {p['border']};
}}

QHeaderView::section {{
    background-color: {p['bg_header']};
    color: {p['text_secondary']};
    border: none;
    border-right: 1px solid {p['border']};
    border-bottom: 1px solid {p['border']};
    padding: 7px 10px;
    font-weight: 700;
}}

QHeaderView::section:last {{
    border-right: none;
}}

QTableCornerButton::section {{
    background-color: {p['bg_header']};
    border: none;
    border-bottom: 1px solid {p['border']};
}}

QScrollBar:vertical {{
    background-color: {p['bg_window']};
    width: 10px;
    margin: 2px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical {{
    background-color: {p['border_strong']};
    min-height: 24px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {p['emerald']};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    border: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background-color: {p['bg_window']};
    height: 10px;
    margin: 2px;
    border-radius: 5px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p['border_strong']};
    min-width: 24px;
    border-radius: 5px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {p['emerald']};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    border: none;
    width: 0px;
}}

QGroupBox {{
    background-color: {p['bg_surface_alt']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    margin-top: 14px;
    padding-top: 14px;
    font-weight: 700;
    color: {p['emerald_light']};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}}

QCheckBox {{
    spacing: 6px;
    color: {p['text_primary']};
    padding: 2px 4px;
    border: 1px solid transparent;
    border-radius: 5px;
}}

QCheckBox:focus {{
    border: 1px solid {p['focus_ring']};
    border-radius: 5px;
}}

QPushButton::menu-indicator {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    right: 7px;
    width: 10px;
    height: 10px;
}}

QPushButton[hasMenu="true"] {{
    padding-right: 22px;
}}

QMenu {{
    background-color: {p['bg_surface']};
    color: {p['text_primary']};
    border: 1px solid {p['border_strong']};
    border-radius: 9px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 14px 6px 10px;
    border-radius: 6px;
    background-color: transparent;
}}

QMenu::item:selected {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}

QMenu::item:disabled {{
    color: {p['text_muted']};
}}

QMenu::separator {{
    height: 1px;
    background-color: {p['border']};
    margin: 5px 8px;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p['border_strong']};
    background-color: {p['bg_input']};
}}

QCheckBox::indicator:hover {{
    border-color: {p['emerald_light']};
}}

QCheckBox::indicator:focus {{
    border: 2px solid {p['focus_ring']};
}}

QCheckBox::indicator:checked {{
    background-color: {p['emerald']};
    border-color: {p['emerald_light']};
}}

QScrollArea {{
    background-color: transparent;
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}

QFrame#ModCard {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}

QFrame#ModCard:hover {{
    background-color: {p['bg_hover']};
    border-color: {p['border_strong']};
}}

QFrame#ModCard[selected="true"] {{
    background-color: {p['bg_hover']};
    border: 2px solid {p['emerald']};
}}

QFrame#ModCard:focus {{
    border: 2px solid {p['focus_ring']};
}}

QLabel#ModCardCover {{
    background-color: {p['bg_header']};
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    border-bottom: 1px solid {p['border']};
}}

QPushButton[viewToggle="true"] {{
    padding: 6px 9px;
}}

QPushButton[viewToggle="true"]:checked {{
    background-color: {p['emerald_tint']};
    color: {p['emerald_light']};
    border-color: {p['emerald']};
}}

QStatusBar {{
    background-color: {p['bg_header']};
    color: {p['text_secondary']};
    border-top: 1px solid {p['border']};
}}
"""


def build_gtk_css() -> str:
    """Return the unified GTK4 / libadwaita CSS matching the Qt6 palette."""
    p = PALETTE
    cat_rules = "\n".join(
        f".llamapkg-pill.cat-{cat} {{ color: {fg}; background-color: {bg}; border: 1px solid {fg}; }}"
        for cat, (fg, bg) in CATEGORY_COLORS.items()
    )
    return f"""
window, window.background {{
    background-color: {p['bg_window']};
    color: {p['text_primary']};
}}

headerbar, .llamapkg-header {{
    background-color: {p['bg_header']};
    color: {p['text_primary']};
    border-bottom: 1px solid {p['border']};
    box-shadow: none;
    padding: 4px 8px;
}}

.llamapkg-brand-title {{
    font-weight: 800;
    font-size: 15px;
    color: {p['text_primary']};
}}

.llamapkg-subtitle {{
    color: {p['text_secondary']};
    font-size: 12px;
}}

.llamapkg-nav-btn {{
    background-color: transparent;
    color: {p['text_secondary']};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}}

.llamapkg-nav-btn:hover {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}

.llamapkg-nav-btn:checked {{
    background-color: {p['emerald_tint']};
    color: {p['emerald_light']};
    border-color: {p['emerald']};
}}

.llamapkg-card {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 10px 12px;
}}

.llamapkg-list {{
    background-color: {p['bg_window']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}

.llamapkg-list row {{
    background-color: {p['bg_surface']};
    border-bottom: 1px solid {p['border']};
    padding: 4px 6px;
}}

.llamapkg-list row:hover {{
    background-color: {p['bg_hover']};
}}

button.llamapkg-btn {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}}

button.llamapkg-btn:hover {{
    background-color: {p['bg_hover']};
    border-color: {p['border_strong']};
}}

button.llamapkg-primary {{
    background-color: {p['emerald']};
    color: #052E16;
    border: 1px solid {p['emerald']};
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 700;
}}

button.llamapkg-primary:hover {{
    background-color: {p['emerald_light']};
}}

button.llamapkg-amber {{
    background-color: {p['amber_tint']};
    color: {p['amber_light']};
    border: 1px solid {p['amber']};
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}}

button.llamapkg-amber:hover {{
    background-color: {p['amber']};
    color: #1C1917;
}}

button.llamapkg-danger {{
    background-color: {p['coral_tint']};
    color: #FCA5A5;
    border: 1px solid {p['coral']};
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}}

button.llamapkg-danger:hover {{
    background-color: {p['coral']};
    color: #FFFFFF;
}}

entry, passwordentry, searchentry, dropdown > button {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 8px;
}}

entry:focus-within, passwordentry:focus-within, searchentry:focus-within {{
    border-color: {p['emerald']};
}}

scrolledwindow.llamapkg-text-input {{
    background-color: {p['bg_input']};
    border: 1px solid {p['border']};
    border-radius: 8px;
}}

scrolledwindow.llamapkg-text-input:focus-within {{
    border-color: {p['emerald']};
}}

textview.llamapkg-text-input, textview.llamapkg-text-input text {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    font-size: 13px;
}}

.llamapkg-row-label {{
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 700;
}}

switch {{
    background-color: {p['bg_input']};
    border: 1px solid {p['border_strong']};
    border-radius: 14px;
}}

switch:checked {{
    background-color: {p['emerald']};
    border-color: {p['emerald']};
}}

.llamapkg-pill {{
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 11px;
    font-weight: 700;
    color: {p['text_secondary']};
    background-color: rgba(148, 163, 184, 0.14);
    border: 1px solid {p['border']};
}}

.llamapkg-pill.source-pill {{
    color: {p['sky']};
    background-color: {p['sky_tint']};
    border: 1px solid {p['sky']};
}}

.llamapkg-pill.status-emerald {{
    color: {p['emerald_light']};
    background-color: {p['emerald_tint']};
    border: 1px solid {p['emerald']};
}}

.llamapkg-pill.status-amber {{
    color: {p['amber_light']};
    background-color: {p['amber_tint']};
    border: 1px solid {p['amber']};
}}

.llamapkg-pill.status-coral {{
    color: #FCA5A5;
    background-color: {p['coral_tint']};
    border: 1px solid {p['coral']};
}}

togglebutton.llamapkg-cat-toggle {{
    background-color: {p['bg_input']};
    color: {p['text_secondary']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

togglebutton.llamapkg-cat-toggle:hover {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}

togglebutton.llamapkg-cat-toggle:checked {{
    background-color: {p['emerald_tint']};
    color: {p['emerald_light']};
    border-color: {p['emerald']};
}}

{cat_rules}

textview.llamapkg-mono, textview.llamapkg-mono text {{
    background-color: {p['bg_window']};
    color: {p['text_primary']};
    font-family: monospace;
    font-size: 12px;
    padding: 8px;
}}

.llamapkg-statusbar {{
    background-color: {p['bg_header']};
    color: {p['text_secondary']};
    border-top: 1px solid {p['border']};
    padding: 6px 12px;
    font-size: 12px;
}}

.llamapkg-mod-card {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 8px;
}}

.llamapkg-mod-card:hover {{
    background-color: {p['bg_hover']};
    border-color: {p['border_strong']};
}}

.llamapkg-card-cover {{
    background-color: {p['bg_header']};
    border-radius: 7px;
    border: 1px solid {p['border']};
}}

menubutton.llamapkg-btn > button {{
    background-color: {p['bg_input']};
    color: {p['text_primary']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
}}

menubutton.llamapkg-btn > button:hover {{
    background-color: {p['bg_hover']};
    border-color: {p['border_strong']};
}}

menubutton.llamapkg-primary > button {{
    background-color: {p['emerald']};
    color: #052E16;
    border: 1px solid {p['emerald']};
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 700;
}}

menubutton.llamapkg-primary > button:hover {{
    background-color: {p['emerald_light']};
    border-color: {p['emerald_light']};
}}

popover.llamapkg-menu > contents {{
    background-color: {p['bg_surface']};
    color: {p['text_primary']};
    border: 1px solid {p['border_strong']};
    border-radius: 10px;
    padding: 6px;
}}

button.llamapkg-menu-item {{
    background-color: transparent;
    color: {p['text_primary']};
    border: none;
    border-radius: 7px;
    padding: 6px 10px;
    font-weight: 500;
}}

button.llamapkg-menu-item:hover {{
    background-color: {p['bg_hover']};
}}

button.llamapkg-menu-item.llamapkg-danger-item {{
    color: #FCA5A5;
}}

button.llamapkg-menu-item.llamapkg-danger-item:hover {{
    background-color: {p['coral_tint']};
}}

button:focus-visible,
menubutton > button:focus-visible,
togglebutton:focus-visible,
switch:focus-visible,
checkbutton:focus-visible,
dropdown > button:focus-visible,
entry:focus-visible,
searchentry:focus-visible,
passwordentry:focus-visible,
.llamapkg-nav-btn:focus-visible,
.llamapkg-list row:focus-visible,
.llamapkg-mod-card:focus-visible,
flowboxchild:focus-visible {{
    outline: 2px solid {p['focus_ring']};
    outline-offset: 2px;
}}
"""
