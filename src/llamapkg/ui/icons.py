# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Self-contained custom SVG icon set shared across LlamaPkg Qt6 and GTK4 frontends.

Playfully inspired by life-sim mood diamonds and parcel packaging without using
any third-party trademarks or relying on system icon themes.
"""

from __future__ import annotations

from typing import Any

# All icons are crisp 24x24 flat vector SVGs with explicit colors from the Moodlet Studio palette.
ICON_SVGS: dict[str, str] = {
    "app": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
      <defs>
        <linearGradient id="app-bg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#1E293B"/><stop offset="100%" stop-color="#0B1220"/>
        </linearGradient>
        <linearGradient id="app-gem-l" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#A7F3D0"/><stop offset="55%" stop-color="#34D399"/><stop offset="100%" stop-color="#10B981"/>
        </linearGradient>
        <linearGradient id="app-gem-r" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#10B981"/><stop offset="100%" stop-color="#047857"/>
        </linearGradient>
        <linearGradient id="app-llama" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#FFFFFF"/><stop offset="100%" stop-color="#CBD5E1"/>
        </linearGradient>
      </defs>
      <rect x="6" y="6" width="116" height="116" rx="28" fill="url(#app-bg)" stroke="#334155" stroke-width="3"/>
      <polygon points="86,14 70,35 86,56" fill="url(#app-gem-l)"/>
      <polygon points="86,14 102,35 86,56" fill="url(#app-gem-r)"/>
      <polygon points="86,14 79,35 86,56 93,35" fill="#ECFDF5" opacity="0.4"/>
      <path d="M52,50 C54,36 59,25 65,20 C69,18 71,22 69,28 C66,37 64,45 63,53 Z" fill="#CBD5E1"/>
      <path d="M35,53 C31,39 30,27 33,20 C36,15 41,17 44,23 C48,32 50,41 51,50 Z" fill="url(#app-llama)"/>
      <path d="M39,47 C36,38 35,30 37,25 C39,24 41,27 43,33 C44,39 45,44 45,48 Z" fill="#FDBA74"/>
      <path d="M27,108 C28,85 30,68 35,55 C37,49 41,45 47,44 C52,42 60,43 65,47 C70,50 74,54 78,57 L97,60 C105,61.5 108,69 105,77 C102,84 94,87 84,86 L72,85 C71,93 71,101 72,108 C60,113 39,113 27,108 Z" fill="url(#app-llama)"/>
      <circle cx="66" cy="65" r="5.2" fill="#0F172A"/>
      <circle cx="67.8" cy="63.1" r="1.9" fill="#FFFFFF"/>
      <ellipse cx="99" cy="69.5" rx="4.2" ry="3.1" fill="#334155"/>
    </svg>""",
    "mods": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <polygon points="12,2 5,12 12,22" fill="#34D399"/>
      <polygon points="12,2 19,12 12,22" fill="#10B981"/>
      <polygon points="12,2 9,12 12,22 15,12" fill="#A7F3D0" opacity="0.45"/>
    </svg>""",
    "doctor": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M12 2L4 5.5V11c0 5.2 3.4 9.7 8 11 4.6-1.3 8-5.8 8-11V5.5L12 2z" fill="#064E3B" stroke="#10B981" stroke-width="1.8"/>
      <path d="M12 7v8M8 11h8" stroke="#34D399" stroke-width="2.4" stroke-linecap="round"/>
    </svg>""",
    "conflicts": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <polygon points="9,3 3,12 9,21 15,12" fill="#10B981" opacity="0.8"/>
      <polygon points="15,3 9,12 15,21 21,12" fill="#F59E0B" opacity="0.85"/>
      <polygon points="12,7.5 9,12 12,16.5 15,12" fill="#EF4444"/>
    </svg>""",
    "logs": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <rect x="4" y="3" width="16" height="18" rx="3" fill="#1E293B" stroke="#38BDF8" stroke-width="1.8"/>
      <line x1="8" y1="8" x2="16" y2="8" stroke="#94A3B8" stroke-width="1.8" stroke-linecap="round"/>
      <line x1="8" y1="12" x2="14" y2="12" stroke="#94A3B8" stroke-width="1.8" stroke-linecap="round"/>
      <circle cx="15.5" cy="16.5" r="2.5" fill="#F59E0B"/>
    </svg>""",
    "profiles": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <rect x="3" y="6" width="14" height="14" rx="2.5" fill="#1E293B" stroke="#A78BFA" stroke-width="1.8"/>
      <rect x="7" y="3" width="14" height="14" rx="2.5" fill="#26354B" stroke="#34D399" stroke-width="1.8"/>
      <polygon points="14,6 11,10 14,14 17,10" fill="#10B981"/>
    </svg>""",
    "bisect": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <polygon points="11,2 4,12 11,22" fill="#10B981"/>
      <polygon points="13,2 20,12 13,22" fill="#F59E0B"/>
      <line x1="12" y1="1" x2="12" y2="23" stroke="#F1F5F9" stroke-width="1.5" stroke-dasharray="2,2"/>
    </svg>""",
    "add": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <rect x="3" y="3" width="18" height="18" rx="4" fill="#059669"/>
      <path d="M12 7v10M7 12h10" stroke="#ECFDF5" stroke-width="2.4" stroke-linecap="round"/>
    </svg>""",
    "adopt": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M4 13v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5" fill="none" stroke="#F59E0B" stroke-width="2" stroke-linecap="round"/>
      <path d="M12 3v11m0 0l-4-4m4 4l4-4" fill="none" stroke="#34D399" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>""",
    "update": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M20 12a8 8 0 0 1-13.7 5.6M4 12a8 8 0 0 1 13.7-5.6" fill="none" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round"/>
      <polyline points="17 3 18 7 14 7" fill="none" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <polyline points="7 21 6 17 10 17" fill="none" stroke="#34D399" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>""",
    "downloads": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M12 4v10m0 0l-3.5-3.5M12 14l3.5-3.5" fill="none" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" fill="none" stroke="#94A3B8" stroke-width="2" stroke-linecap="round"/>
    </svg>""",
    "cache": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M12 3l1.8 4.6L18.5 9l-4.7 1.4L12 15l-1.8-4.6L5.5 9l4.7-1.4z" fill="#FBBF24"/>
      <path d="M18 14l1 2.2 2.2.8-2.2.8-1 2.2-1-2.2-2.2-.8 2.2-.8z" fill="#34D399"/>
    </svg>""",
    "open": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M14 4h6v6M10 14L20 4" fill="none" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M18 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h5" fill="none" stroke="#94A3B8" stroke-width="2" stroke-linecap="round"/>
    </svg>""",
    "trash": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2m-9 0l1 13a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-13" fill="none" stroke="#FCA5A5" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>""",
    "tag": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M20.5 11.5L12.5 3.5H5v7.5l8 8a2 2 0 0 0 2.8 0l4.7-4.7a2 2 0 0 0 0-2.8z" fill="#26354B" stroke="#A78BFA" stroke-width="2" stroke-linejoin="round"/>
      <circle cx="8.5" cy="8.5" r="1.5" fill="#34D399"/>
    </svg>""",
    "check": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <circle cx="12" cy="12" r="9" fill="#064E3B" stroke="#10B981" stroke-width="2"/>
      <polyline points="8,12.5 11,15.5 16.5,9.5" fill="none" stroke="#34D399" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>""",
    "warning": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <polygon points="12,3 22,20 2,20" fill="#451A03" stroke="#F59E0B" stroke-width="2" stroke-linejoin="round"/>
      <line x1="12" y1="9" x2="12" y2="14" stroke="#FBBF24" stroke-width="2.2" stroke-linecap="round"/>
      <circle cx="12" cy="17.2" r="1.2" fill="#FBBF24"/>
    </svg>""",
    "save": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M5 4h11l3 3v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z" fill="#1E293B" stroke="#34D399" stroke-width="2" stroke-linejoin="round"/>
      <rect x="8" y="4" width="7" height="5" fill="#10B981"/>
      <rect x="7" y="13" width="10" height="6" rx="1" fill="#334155"/>
    </svg>""",
    "edit": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4L16.5 3.5z" fill="#26354B" stroke="#38BDF8" stroke-width="2" stroke-linejoin="round"/>
      <line x1="14" y1="6" x2="18" y2="10" stroke="#34D399" stroke-width="2" stroke-linecap="round"/>
    </svg>""",
    "settings": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <circle cx="12" cy="12" r="8.2" fill="none" stroke="#94A3B8" stroke-width="2" stroke-dasharray="3.2 2.4"/>
      <circle cx="12" cy="12" r="5.5" fill="#1E293B" stroke="#38BDF8" stroke-width="1.8"/>
      <polygon points="12,8.5 9.5,12 12,15.5 14.5,12" fill="#34D399"/>
    </svg>""",
    "folder": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M3 6.5A2 2 0 0 1 5 4.5h4.2l2 2H19a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-11z" fill="#26354B" stroke="#F59E0B" stroke-width="1.9" stroke-linejoin="round"/>
    </svg>""",
    "search": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <circle cx="10.5" cy="10.5" r="6.5" fill="#1E293B" stroke="#38BDF8" stroke-width="2.1"/>
      <line x1="15.5" y1="15.5" x2="20.5" y2="20.5" stroke="#34D399" stroke-width="2.4" stroke-linecap="round"/>
    </svg>""",
    "tray": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <path d="M3.5 11.2L12 4l8.5 7.2" fill="none" stroke="#F59E0B" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="M6 10.5V19a1.5 1.5 0 0 0 1.5 1.5h9A1.5 1.5 0 0 0 18 19v-8.5" fill="#1E293B" stroke="#94A3B8" stroke-width="1.8" stroke-linejoin="round"/>
      <polygon points="12,11.2 9.6,14.8 12,18.4 14.4,14.8" fill="#34D399"/>
    </svg>""",
    "info": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <circle cx="12" cy="12" r="9" fill="#1E293B" stroke="#38BDF8" stroke-width="2"/>
      <circle cx="12" cy="8" r="1.3" fill="#34D399"/>
      <line x1="12" y1="11.2" x2="12" y2="16.8" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round"/>
    </svg>""",
    "view_list": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <line x1="4" y1="6.5" x2="20" y2="6.5" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round"/>
      <line x1="4" y1="12" x2="20" y2="12" stroke="#34D399" stroke-width="2.2" stroke-linecap="round"/>
      <line x1="4" y1="17.5" x2="20" y2="17.5" stroke="#94A3B8" stroke-width="2.2" stroke-linecap="round"/>
    </svg>""",
    "view_grid": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <rect x="3.5" y="3.5" width="7" height="7" rx="1.6" fill="#10B981"/>
      <rect x="13.5" y="3.5" width="7" height="7" rx="1.6" fill="#38BDF8"/>
      <rect x="3.5" y="13.5" width="7" height="7" rx="1.6" fill="#A78BFA"/>
      <rect x="13.5" y="13.5" width="7" height="7" rx="1.6" fill="#F59E0B"/>
    </svg>""",
    "image": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <rect x="3" y="4.5" width="18" height="15" rx="2.5" fill="#1E293B" stroke="#38BDF8" stroke-width="1.9"/>
      <circle cx="8.5" cy="9.5" r="1.7" fill="#FBBF24"/>
      <path d="M5 17l4.5-4.8 3.2 3.2 2.3-2.4L19 17z" fill="#10B981"/>
    </svg>""",
    "play": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
      <polygon points="7,4.5 20,12 7,19.5" fill="#F8FAFC" stroke="#059669" stroke-width="1.4" stroke-linejoin="round"/>
    </svg>""",
}


def get_svg_bytes(name: str) -> bytes:
    """Return raw UTF-8 SVG bytes for a named LlamaPkg icon."""
    svg = ICON_SVGS.get(name, ICON_SVGS["mods"])
    return svg.encode("utf-8")


def make_qt_icon(name: str, qt_gui: Any) -> Any:
    """Create a Qt6 QIcon directly from bundled SVG bytes (zero icon-theme dependency)."""
    pixmap = qt_gui.QPixmap()
    pixmap.loadFromData(get_svg_bytes(name), "SVG")
    return qt_gui.QIcon(pixmap)


def make_gtk_image(
    name: str,
    gtk: Any,
    gdk: Any,
    glib: Any,
    *,
    size: int = 18,
    decorative: bool = True,
) -> Any:
    """Create a crisp GTK4 Gtk.Image directly from bundled SVG bytes."""
    texture = gdk.Texture.new_from_bytes(glib.Bytes.new(get_svg_bytes(name)))
    image = gtk.Image.new_from_paintable(texture)
    image.set_pixel_size(size)
    if decorative and hasattr(image, "set_accessible_role") and hasattr(gtk, "AccessibleRole"):
        try:
            image.set_accessible_role(gtk.AccessibleRole.PRESENTATION)
        except Exception:
            pass
    return image


def make_gtk_icon_button(
    icon_name: str,
    label: str,
    gtk: Any,
    gdk: Any,
    glib: Any,
    *,
    css_class: str = "llamapkg-btn",
    icon_size: int = 16,
    tooltip: str | None = None,
    accessible_label: str | None = None,
    accessible_description: str | None = None,
    shortcut: str | None = None,
) -> Any:
    """Create a GTK4 Gtk.Button with a bundled SVG icon + label and full accessibility metadata."""
    from llamapkg.ui.a11y import set_gtk_a11y

    btn = gtk.Button()
    btn.add_css_class(css_class)
    inner = gtk.Box(orientation=gtk.Orientation.HORIZONTAL, spacing=6)
    inner.append(make_gtk_image(icon_name, gtk, gdk, glib, size=icon_size, decorative=True))
    if label:
        lbl = gtk.Label(label=label)
        inner.append(lbl)
    btn.set_child(inner)
    set_gtk_a11y(
        btn,
        gtk,
        label=accessible_label or label or icon_name.replace("_", " ").title(),
        description=accessible_description or tooltip,
        tooltip=tooltip or accessible_description,
        shortcut=shortcut,
    )
    return btn
