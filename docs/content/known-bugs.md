# Known Bugs & Planned Fixes

This page tracks known bugs in LlamaPkg and recently resolved issues. Found something not listed here? Please open a [Bug Report](https://github.com/toastloop/llamapkg/issues/new/choose).

## Open Known Bugs

No open known bugs are currently tracked here—check [GitHub Issues](https://github.com/toastloop/llamapkg/issues) for the latest live list.

## Recently Fixed

| Issue | Summary | Fix Included In |
| :--- | :--- | :--- |
| [#6](https://github.com/toastloop/llamapkg/issues/6) | **Editing a mod's information removed its uploaded cover photo** — Fixed cover migration & `load_priority` preservation on slug rename, fixed Qt6 `EditModDialog` default-button handling so `Enter` cannot trigger `Clear`, guarded `set_mod_cover` against same-file deletion, and persisted `deploy_mode` on re-enable. | `main` / next Nightly & release |

## Reporting a New Bug

When opening a bug report on [GitHub Issues](https://github.com/toastloop/llamapkg/issues), please include:

- Your operating system / Linux distro and package format (`.deb`, `.rpm`, `.pkg.tar.zst`, Flatpak, AppImage, Snap, Windows `.exe`/`.zip`, macOS `.dmg`, or source)
- Which frontend you used (Qt6 GUI, GTK4 GUI, Curses TUI, or CLI)
- Output from `llamapkg doctor` or any terminal error messages (API keys are automatically masked)
