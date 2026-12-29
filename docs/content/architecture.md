# Architecture & Data Layout

## Identity & Storage Paths

- **CLI / binary:** `llamapkg` (`llamapkg-gui` for direct GUI launch)
- **Reverse-DNS App ID:** `io.github.toastloop.LlamaPkg`
- **Core runtime dependencies:** **None** (Python 3.11+ standard library; automatically uses `7z`/`7zz` when extracting `.7z`/`.rar` archives)

| OS | Config (`config.toml`) | Data (`llamapkg.db`, `staging/`, `trash/`, `bundles/`, `save_backups/`) | Cache (thumbnails) |
| :--- | :--- | :--- | :--- |
| **Linux (XDG)** | `~/.config/llamapkg/` | `~/.local/share/llamapkg/` | `~/.cache/llamapkg/` |
| **macOS** | `~/Library/Application Support/LlamaPkg/` | `~/Library/Application Support/LlamaPkg/` | `~/Library/Caches/LlamaPkg/` |
| **Windows** | `%APPDATA%\LlamaPkg\` | `%LOCALAPPDATA%\LlamaPkg\` | `%LOCALAPPDATA%\LlamaPkg\Cache\` |

Override any directory via environment variables: `LLAMAPKG_CONFIG_DIR`, `LLAMAPKG_DATA_DIR`, `LLAMAPKG_CACHE_DIR`. API keys in `config.toml` are stored with `chmod 600` on POSIX systems.

## Deployment Modes & Filesystem Notes

- **`symlink` (default on Linux & macOS):** Zero extra disk space and instant toggling on `ext4`, `btrfs`, and `APFS`.
- **`hardlink` (default on Windows):** Zero extra disk space on NTFS without requiring Windows Developer Mode or Admin privileges; automatically falls back to `copy` across drives.
- **`copy`:** Recommended for `ntfs`/`exfat`/`vfat` Steam libraries on Linux or restricted sandboxes where Proton cannot follow symlinks:

```bash
llamapkg config set deploy_mode copy
```

## Module Architecture

LlamaPkg cleanly separates its zero-dependency core library from its frontends so every feature stays consistent across CLI, TUI, Qt6, and GTK4:

- **Core Library (`src/llamapkg/`):**
  - Storage & Config: `config.py`, `models.py`, `db.py`, `detect.py`, `archives.py`
  - Mod & Tray Lifecycle: `installer.py`, `adopt.py`, `tray.py`, `tray_cc.py`, `trash.py`, `saves.py`, `profiles.py`, `bisect.py`
  - Deep Inspection & Safety: `dbpf.py`, `doctor.py`, `health.py`, `cas_cc.py`, `priority.py`, `bundler.py`, `duplicates.py`, `logs.py`, `gameversion.py`, `patchday.py`, `packs.py`, `launcher.py`
  - Remote Providers & OS Integration: `providers/{base,curseforge,patreon,web,registry}.py`, `match.py`, `handoff.py`, `notify.py`, `desktop.py`, `completion.py`
- **Frontends (`src/llamapkg/cli.py`, `src/llamapkg/ui/`):**
  - `cli.py` — Scriptable CLI with `--json` output
  - `ui/controller.py` — Shared view-model and action controller
  - `ui/qt_app.py` — Native Qt6 GUI (`PyQt6` / `PySide6`)
  - `ui/gtk_app.py` — Native GTK4 / libadwaita GUI (`PyGObject`)
  - `ui/tui.py` — Zero-dependency `curses` terminal UI
  - `ui/{theme,icons,a11y}.py` — Unified Moodlet Studio palette, bundled SVGs, WCAG 2.1 AA contrast & AT-SPI2/Orca helpers

## Local Development & Testing

```bash
make lint        # Run Ruff linter
make test        # Run full unit test suite under -W error::ResourceWarning
make docs        # Build static GitHub Pages docs site into ./site/
make pkg         # Build available Linux packages into ./dist/
```
