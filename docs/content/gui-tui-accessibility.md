# GUI, TUI & Accessibility

LlamaPkg ships three full-featured frontends backed by the same controller (`LlamaPkgController`):

- **Qt6 GUI** (`PyQt6` / `PySide6`) — Default on KDE/LXQt, Windows, and macOS.
- **GTK4 / libadwaita GUI** (`PyGObject`) — Default on GNOME, Fedora, and Flatpak.
- **Curses TUI** — Zero third-party dependencies on Linux & macOS (great over SSH or on Steam Deck; on Windows, install `windows-curses` or use `llamapkg gui`).

## Launching & Switching Toolkits

```bash
# Auto-selects the best GUI toolkit for your OS / desktop environment
llamapkg gui

# Force a toolkit for one run or persist it in config.toml
llamapkg gui --toolkit qt
llamapkg gui --toolkit gtk
llamapkg config set ui.toolkit qt
llamapkg gui --check-toolkits

# Launch the zero-dependency terminal UI
llamapkg tui
```

## Visual Library Features (Qt6 & GTK4)

- **Card Grid View (Default) & Compact Table View (`Ctrl+G`):** Both Mods and Tray pages open in Card Grid View with auto-extracted `.package`, `localthumbcache.package`, and Tray embedded thumbnails, or custom cover photos (WebP/AVIF covers auto-normalize for GTK4).
- **Quick Preview Lightbox (`P`):** Open a large preview of any mod or Tray item and cycle smoothly with `Left` / `Right` arrow keys.
- **Multi-Select & Batch Actions:** Check multiple mods or Tray items across Card Grid or Table view to batch-enable, batch-disable, batch-edit categories, or move to Recoverable Trash in one click.
- **Drag-and-Drop & Add Folder:** Drop `.zip`, `.7z`, `.rar`, `.package`, `.ts4script`, or unpacked folders directly onto the window.
- **Open Folder Shortcuts:** Dedicated buttons open `Mods/` and `Tray/` directly in your system file manager.

## Keyboard Shortcuts & Accessibility

LlamaPkg is built for full keyboard operation, **WCAG 2.1 AA** contrast, visible focus rings, and screen-reader compatibility (**AT-SPI2 / Orca** on Linux, UIA on Windows, VoiceOver on macOS).

### Qt6 & GTK4 Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `F1` or `Ctrl+?` | Open interactive Keyboard Shortcuts reference |
| `Ctrl+1` – `Ctrl+6` | Switch tabs (Mods, Tray, Doctor & Conflicts, Logs, Profiles & Bisect, Settings) |
| `Ctrl+F` | Focus live search bar (searches names, slugs, categories, sources, and inner filenames) |
| `Ctrl+G` | Toggle between Card Grid View and Compact Table/List View |
| `P` | Open Quick Preview Lightbox |
| `Ctrl+Return` / `F9` | Clear stale cache and launch *The Sims 4* |
| `Esc` | Close active dialog or overlay |

### Curses TUI (`llamapkg tui`)

- Press **`?`** or **`F1`** for the full TUI shortcuts overlay.
- **Tabs:** `1`–`8`, `Tab` / `Shift+Tab`, or Vim **`h`** / **`l`** (`Left` / `Right`).
- **List navigation:** Vim **`j`** / **`k`** (`Down` / `Up`), `Home` / `End`, `PageUp` / `PageDown`.
- **Search & Filter:** Press **`/`** to filter; press **`Ctrl+L`**, **`Esc`**, or **`Ctrl+U`** to clear the active filter.
- **Screen-reader mode:** Set `LLAMAPKG_SCREEN_READER=1` to keep the hardware cursor on the focused row for Orca, Speakup, or BRLTTY.
