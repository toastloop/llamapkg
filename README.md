<p align="center">
  <img src="assets/llamapkg-readme-logo.svg" alt="LlamaPkg logo — a friendly llama peeking out of a wooden crate beneath a glowing emerald plumbob" width="180" />
</p>

<h1 align="center">LlamaPkg</h1>

<p align="center">
  <strong>A cross-platform, Linux-first package manager for The Sims 4 mods, Tray items, and saves.</strong><br/>
  Zero core dependencies. Manage mods cleanly from the CLI, curses TUI, or native Qt6 &amp; GTK4/libadwaita GUIs.
</p>

<p align="center">
  <a href="https://github.com/toastloop/llamapkg/releases/latest"><strong>Download Latest Stable</strong></a> ·
  <a href="https://github.com/toastloop/llamapkg/releases/tag/nightly">Nightly Builds</a> ·
  <a href="https://toastloop.github.io/llamapkg/">Documentation Site</a> ·
  <a href="https://github.com/toastloop/llamapkg/wiki">Wiki</a> ·
  <a href="https://github.com/toastloop/llamapkg/issues">Report a Bug</a>
</p>

> **Disclaimer:** LlamaPkg is an **unofficial, fan-made** tool for *The Sims 4*. It is not affiliated with, endorsed by, or sponsored by Electronic Arts Inc. or Maxis. *The Sims* and *The Sims 4* are trademarks of Electronic Arts Inc.

---

## Key Features

- **Zero-Friction Setup (Linux, Windows & macOS):** Auto-detects Steam/Proton (`compatdata/1222670`), Flatpak Steam, Heroic, Lutris, Bottles, and native Windows/macOS *The Sims 4* folders. Stages mods once and deploys safely via symlinks (with `hardlink`/`copy` fallbacks), enforcing `.ts4script` depth rules automatically.
- **Visual Library & Tray Manager:** Card Grid View with auto-extracted `.package` & Tray thumbnails, Quick Preview Lightbox (`P`), multi-select batch actions, Drag-and-Drop, Recoverable Trash, and a Sims 4 Tray Importer-style CC Inspector & ZIP Exporter.
- **Update Tracking (CurseForge, Patreon, itch.io & Web):** CurseForge Core API v1 + MurmurHash2 fingerprint auto-matching, Patreon URL/RSS/API v2, itch.io (`data.json` / `devlog.rss` / API v1), smart GitHub Releases & WordPress/Tumblr RSS auto-detection, SimFileShare/MTS/TSR/Dropbox & file-host support, multi-source alternate links (`--add-link`, `--check-alt`), pre-install changelogs, browser handoff (`--open`), and optional desktop update notifications.
- **Security, Diagnostics, Conflicts & CC Bundler:** 3-Layer Mod Security Scanner (blocks executables/disguised binaries & statically inspects `.ts4script` payloads with optional ClamAV/VirusTotal), DBPF 2.1 `.package` conflict scanner, Load-Order Priority Rules (`Resource.cfg`), Reversible `.package` Merger, Broken/Wrong-Game CC scanner, CAS Missing-Mesh & Required-Pack checker, Duplicate Finder, High-Poly mesh scanner, and `lastException.txt` log attribution.
- **Patch Day & Rollback Safety:** Automatic `GameVersion.txt` patch detection, Patch Day Safe Mode (disables whole script mods + transitive dependents & repairs `Options.ini`), Saves Backup & Rollback, 50/50 Bisect, Profiles & Lockfiles, Pack Disabler (`-disablepacks`), and one-click Launch Sims 4.
- **Three Accessible Frontends:** Core library + CLI + `curses` TUI with zero third-party Python dependencies, plus native **Qt6** and **GTK4/libadwaita** GUIs with WCAG 2.1 AA contrast, full keyboard shortcuts (`F1` / `?`), and AT-SPI2 / Orca screen-reader support.

---

## Download & Install

### Prebuilt Packages (Recommended)

- **Stable Release (most users):** Download from **[Latest Stable Release](https://github.com/toastloop/llamapkg/releases/latest)**
  - **Linux:** `.deb`, `.rpm`, `.pkg.tar.zst` (Arch), `.AppImage`, `.flatpak`, `.snap`, and portable `.tar.gz`
  - **Windows (x64):** `.exe` installer and portable `.zip`
  - **macOS (Universal — Apple Silicon & Intel):** `.dmg` (`LlamaPkg.app`)
  - Verify downloads with `sha256sum -c SHA256SUMS.txt`
- **Nightly Builds (testers):** Automated rolling pre-release from `main` at **[Nightly Pre-release](https://github.com/toastloop/llamapkg/releases/tag/nightly)**
- **PyPI:** `pipx install llamapkg` (or `pip install "llamapkg[qt]"` / `"llamapkg[gtk]"`) on [pypi.org/project/llamapkg](https://pypi.org/project/llamapkg/)
- **Nix / NixOS:** `nix run github:toastloop/llamapkg` (GTK4) · `#llamapkg-qt` (Qt6) · `#llamapkg-cli`
- **Homebrew / Linuxbrew:** `brew install toastloop/tap/llamapkg` ([`toastloop/homebrew-tap`](https://github.com/toastloop/homebrew-tap))

> **Windows & macOS note:** Releases are unsigned community builds. On Windows, click **More info → Run anyway** on SmartScreen; on macOS, right-click `LlamaPkg.app` → **Open** (or run `xattr -cr /Applications/LlamaPkg.app`) on first launch.

### Run From Source (Zero Dependencies)

```bash
git clone https://github.com/toastloop/llamapkg.git
cd llamapkg
./bin/llamapkg --help

# Optional desktop GUI toolkits:
pip install -e ".[qt]"    # Qt6 (KDE, Windows, macOS)
pip install -e ".[gtk]"   # GTK4 / libadwaita (GNOME, Fedora, Arch)
```

---

## Quick Start

```bash
# Launch the desktop GUI (auto-picks Qt6 or GTK4) or terminal UI
llamapkg gui
llamapkg tui

# Common CLI commands
llamapkg detect                           # Auto-locate your Sims 4 Mods/ folder
llamapkg adopt --dry-run                  # Preview adopting existing unmanaged mods
llamapkg add ./MyMod.zip -c gameplay      # Stage and enable a local mod archive
llamapkg doctor --fix                     # Check health & fix cache/Resource.cfg/Options.ini
llamapkg update --check-only --changelog  # Preview remote updates & changelogs
llamapkg play                             # Clear stale cache & launch The Sims 4
```

---

## Documentation

Full guides, CLI commands, and troubleshooting are available on the **[LlamaPkg Documentation Site](https://toastloop.github.io/llamapkg/)** (and mirrored in the **[GitHub Wiki](https://github.com/toastloop/llamapkg/wiki)**):

| Guide | What's Inside |
| :--- | :--- |
| **[Installation & Packaging](https://github.com/toastloop/llamapkg/wiki/Installation-and-Packaging)** | Distro packages, Steam Deck / Flatpak microSD overrides, desktop launcher, building from source |
| **[GUI, TUI & Accessibility](https://github.com/toastloop/llamapkg/wiki/GUI-TUI-and-Accessibility)** | Qt6 vs. GTK4, Card Grid & Lightbox, Vim TUI navigation, keyboard shortcuts & Orca screen-reader support |
| **[CLI Reference](https://github.com/toastloop/llamapkg/wiki/CLI-Reference)** | Complete CLI commands for mods, categories, dependencies, Tray Manager, Trash, profiles & lockfiles |
| **[CurseForge, Patreon & Web Tracking](https://github.com/toastloop/llamapkg/wiki/CurseForge-Patreon-and-Web-Tracking)** | API setup, `api check` diagnostics, MurmurHash2 auto-matching, browser handoff & update timers |
| **[Diagnostics, Conflicts & Patch Day](https://github.com/toastloop/llamapkg/wiki/Diagnostics-Conflicts-and-Patch-Day)** | `doctor`, `health`, `cas-check`, DBPF conflicts & priority rules, CC Bundler, Patch Day Safe Mode & 50/50 Bisect |
| **[Architecture & Data Layout](https://github.com/toastloop/llamapkg/wiki/Architecture-and-XDG-Layout)** | XDG / Windows / macOS directories, `deploy_mode` (`symlink`/`hardlink`/`copy`), and module layout |

---

## Contributing, Security & License

- **Contributing & Development:** See [CONTRIBUTING.md](CONTRIBUTING.md) (`make test`, `make lint`, `make pkg`).
- **Changelog:** See [CHANGELOG.md](CHANGELOG.md).
- **Security:** Report vulnerabilities privately via [SECURITY.md](SECURITY.md).
- **License:** [MIT](LICENSE) ([REUSE 3.3 compliant](REUSE.toml), `LICENSES/`).
