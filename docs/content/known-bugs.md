# Known Bugs & Planned Fixes

This page tracks known bugs in LlamaPkg that are scheduled to be fixed in upcoming updates. Found something not listed here? Please open a [Bug Report](https://github.com/toastloop/llamapkg/issues/new/choose).

## Open Known Bugs

| Issue | Summary | Workaround | Status |
| :--- | :--- | :--- | :--- |
| [#6](https://github.com/toastloop/llamapkg/issues/6) | **Editing a mod's information removes its uploaded cover photo** — Saving changes in the Edit Mod dialog clears a previously uploaded custom cover photo (or loses track of it if the slug changes). | Re-select the cover photo after editing the mod's info until the fix ships. | Tracked / Planned fix |

## Reporting a New Bug

When opening a bug report on [GitHub Issues](https://github.com/toastloop/llamapkg/issues), please include:

- Your operating system / Linux distro and package format (`.deb`, `.rpm`, `.pkg.tar.zst`, Flatpak, AppImage, Snap, Windows `.exe`/`.zip`, macOS `.dmg`, or source)
- Which frontend you used (Qt6 GUI, GTK4 GUI, Curses TUI, or CLI)
- Output from `llamapkg doctor` or any terminal error messages (API keys are automatically masked)
