<p align="center">
  <img src="assets/llamapkg-readme-logo.svg" alt="LlamaPkg logo — a friendly llama peeking out of a wooden crate beneath a glowing emerald plumbob" width="200" />
</p>

<h1 align="center">LlamaPkg</h1>

<p align="center">
  <strong>A Linux-native package manager for The Sims 4 mods, Tray items, and saves.</strong><br/>
  Manage <code>compatdata/1222670</code> without touching Wine—from the CLI, curses TUI, or native Qt6 &amp; GTK4/libadwaita GUIs.
</p>

> **Disclaimer:** LlamaPkg is an **unofficial, fan-made** tool for *The Sims 4*. It is not affiliated with, endorsed by, or sponsored by Electronic Arts Inc. or Maxis. *The Sims* and *The Sims 4* are trademarks of Electronic Arts Inc.

---

## Highlights

| Area | What LlamaPkg Does |
| :--- | :--- |
| **Zero-Friction Linux & Proton** | Auto-detects Steam (native, Debian, Flatpak, `libraryfolders.vdf`), **Heroic Games Launcher** (EA App / Epic), **Lutris**, Bottles, and custom Wine prefixes (`AppID 1222670`). Stages mods once and deploys via **symlinks** (with `hardlink` and `copy` fallbacks for NTFS/exFAT/Flatpak). |
| **Safe Staging & Adoption** | Strips archive wrapper folders, enforces `.ts4script` depth ≤ 1 automatically, checks symlink ownership before unlinking, warns on duplicate imports, and lets you preview & **adopt** existing unmanaged mods. |
| **CurseForge, Patreon & Web Updates** | Native CurseForge Core API v1 search/install/update + **MurmurHash2 fingerprint auto-matching**; Patreon URL/RSS/API v2 tracking; custom websites, GitHub Releases, JSON manifests, HTTP ETag, **Update Changelogs before applying**, optional **`systemd --user` desktop notifications**, and one-command `--open` browser handoff with hash-verified `~/Downloads` import. |
| **Visual Library & Tray Manager** | Auto-extracted `.package` & `localthumbcache.package` cover thumbnails, custom cover photos (auto-normalizing WebP/AVIF for GTK4 & Qt6), **Card Grid View**, **Quick Preview Lightbox (`P` + arrow keys)**, **GUI Multi-Select & Batch Actions**, Drag-and-Drop / Add Folder, and full **Tray Manager** (embedded photo previews, `Scan Tray`, plus **Sims 4 Tray Importer-style CC Inspector & ZIP Exporter**). |
| **Deep Diagnostics, Load Order & CC Bundler** | `doctor` (nested scripts, dupes, `Resource.cfg`, stale cache, `Options.ini` auto-fix, missing dependencies, empty folder cleaner), **Deep Broken-File & Wrong-Game CC Scanner** (Sims 2/3, 0-byte, corrupt/HTML/renamed-zip, broken `.ts4script`), **Missing-Mesh & Required-Pack Warnings for CAS CC**, **DBPF 2.1 `.package` conflict scanner + Load-Order Priority Rules (`Resource.cfg` sync)**, **Reversible `.package` Merger (CC Bundler)**, interactive **Duplicate Finder**, **High-Poly CC (`GEOM`/`MLOD`) Mesh Scanner**, and **`lastException.txt` log inspector**. |
| **Patch Day & Rollback Safety** | **Automatic Sims 4 Patch Detection (`GameVersion.txt`)**, **Patch Day Safe Mode** (disables whole mods containing `.ts4script` + transitive library dependents while keeping pure CC active, plus `Options.ini` repair), **Mod Notes & Dependency Guardrails**, **Recoverable Trash / Undo Delete**, **Saves Backup & Rollback**, **50/50 Bisect**, **Profiles, Curated Markdown Collections & Portable Lockfiles**, **Pack Disabler (`-disablepacks:...`)**, and one-click **Play Sims 4**. |
| **Three Frontends + Full Accessibility** | Core library + CLI with **zero third-party Python dependencies**, built-in `curses` **TUI** (with Vim `hjkl` & `Ctrl+L`/`Esc` navigation), and native **Qt6** & **GTK4/libadwaita** desktop GUIs with unified Moodlet Studio theming, WCAG 2.1 AA contrast, visible focus rings, full keyboard shortcuts (`F1` / `?`), and AT-SPI2 / Orca screen-reader support. |

---

## Identity & XDG Layout

- **CLI / binary:** `llamapkg` (`llamapkg-gui` for direct GUI launch)
- **Reverse-DNS App ID:** `io.github.toastloop.LlamaPkg`
- **Config:** `~/.config/llamapkg/config.toml` (API secrets stored `chmod 600`)
- **Data & staging:** `~/.local/share/llamapkg/` (`llamapkg.db`, `staging/`, `tray_staging/`, `bundles/`, `trash/`, `save_backups/`, `downloads/`)
- **Cache:** `~/.cache/llamapkg/` (extracted mod & Tray cover thumbnails)
- **Core runtime dependencies:** **None** (Python 3.11+ stdlib; uses system `7z`/`7zz` automatically when extracting `.7z`/`.rar` archives)

---

## Installation

### Download Prebuilt Packages (Recommended)

- **Stable Release (recommended for most users):** Download from the **[Latest Stable Release](https://github.com/toastloop/llamapkg/releases/latest)**:
  - **Linux:** `.deb`, `.rpm`, `.pkg.tar.zst` (Arch), `.AppImage`, `.flatpak`, `.snap`, and portable `.tar.gz`
  - **Windows (x64):** `.exe` installer and portable `.zip`
  - **macOS (Universal — Apple Silicon & Intel):** `.dmg` (`LlamaPkg.app`)
  - Verify any download with `sha256sum -c SHA256SUMS.txt`
- **Nightly Build (bleeding edge / testers):** Automated rolling pre-release built from `main` whenever new commits land is available at the **[Nightly Pre-release](https://github.com/toastloop/llamapkg/releases/tag/nightly)**.
- **Nix / NixOS:** Run directly via flake: `nix run github:toastloop/llamapkg` (GTK4 default), `nix run github:toastloop/llamapkg#llamapkg-qt` (Qt6), or `nix run github:toastloop/llamapkg#llamapkg-cli`.
- **Homebrew / Linuxbrew (Bazzite / Universal Blue):** Formula available at [packaging/homebrew/llamapkg.rb](packaging/homebrew/llamapkg.rb).

> **Note for Windows & macOS users:** Releases are currently unsigned community builds. On Windows, click **More info → Run anyway** on the SmartScreen prompt; on macOS, right-click `LlamaPkg.app` → **Open** (or run `xattr -cr /Applications/LlamaPkg.app`) on first launch.

### 1. Run Directly from a Git Checkout (Zero Dependencies)

```bash
./bin/llamapkg --help
# or
PYTHONPATH=src python3 -m llamapkg --help
```

### 2. Install with `pip` or `pipx`

```bash
# Core CLI + zero-dependency TUI
pip install -e .

# With native Qt6 GUI (KDE / LXQt / general Linux)
pip install -e ".[qt]"
# or Debian/Ubuntu system package: sudo apt install python3-pyqt6

# With native GTK4 / libadwaita GUI (GNOME / Fedora / Arch)
pip install -e ".[gtk]"
# or Debian/Ubuntu system packages: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
```

### 3. Install Linux Desktop App Launcher & Icon

Once installed, register LlamaPkg in your desktop application launcher (GNOME, KDE, XFCE, Steam Deck Desktop Mode) with its stylized Llama + Plumbob SVG icon:

```bash
llamapkg desktop install
llamapkg desktop status
```

*(You can also click **Install App Launcher** in the GUI Settings tab.)*

### 4. Flatpak (`io.github.toastloop.LlamaPkg`)

A ready-to-build Flatpak manifest targeting `org.gnome.Platform//47` (GTK4 + libadwaita + PyGObject + Python 3.12 bundled) lives in [packaging/flatpak/io.github.toastloop.LlamaPkg.yml](packaging/flatpak/io.github.toastloop.LlamaPkg.yml):

```bash
flatpak install flathub org.gnome.Platform//47 org.gnome.Sdk//47
flatpak-builder --user --install --force-clean build-dir packaging/flatpak/io.github.toastloop.LlamaPkg.yml
flatpak run io.github.toastloop.LlamaPkg
```

See [packaging/flatpak/README.md](packaging/flatpak/README.md) for Steam Deck microSD `flatpak override` tips and `.flatpak` bundle export commands.

### 5. Build Native Linux Packages (`.deb`, `.rpm`, `.pkg.tar.zst`, `.tar.gz`, AppImage, Flatpak, Snap)

A reusable multi-format packager lives at [packaging/build-packages.sh](packaging/build-packages.sh) along with distro specs in [packaging/](packaging/README.md):

```bash
# Check which packaging tools are installed on this machine
./packaging/build-packages.sh --check-tools

# Build every format supported by the host into ./dist/ (+ SHA256SUMS.txt)
./packaging/build-packages.sh

# Build specific formats (supported: tar.gz, deb, rpm, pkg.tar.zst, appimage, flatpak, snap)
./packaging/build-packages.sh --formats tar.gz,deb,rpm,pkg.tar.zst --out-dir ./dist
```

See [packaging/README.md](packaging/README.md) for per-distro build tool setup and release examples.

---

## Frontends (GUI & TUI)

```bash
# Native desktop GUI — auto-selects Qt6 on KDE/LXQt or GTK4/libadwaita on GNOME
llamapkg gui

# Force a specific toolkit per-run or persist it in config.toml
llamapkg gui --toolkit qt
llamapkg gui --toolkit gtk
llamapkg config set ui.toolkit qt
llamapkg gui --check-toolkits

# Zero-dependency terminal UI (great over SSH or on Steam Deck)
llamapkg tui
```

### Accessibility & Keyboard Shortcuts

- **Qt6 & GTK4 GUIs:** Press **`F1`** or **`Ctrl+?`** (or click **Shortcuts** in the header bar) for the complete interactive shortcut reference. Every button, input, toggle, card, and dialog exposes AT-SPI2 / Orca accessible names, descriptions, and shortcut hints, with WCAG 2.1 AA contrast and clear keyboard focus outlines (`Ctrl+1`–`6` switch tabs, `Ctrl+F` focuses search, `P` opens Quick Preview Lightbox, `Ctrl+Return` / `F9` launches *The Sims 4*).
- **Curses TUI:** Press **`?`** or **`F1`** for the full shortcuts overlay; use `1`–`8`, `Tab`/`Shift+Tab`, or Vim **`h`/`l`** (`Left`/`Right`) to switch tabs, **`j`/`k`** (`Down`/`Up`), `Home`/`End`, and `PageUp`/`PageDown` to navigate lists, and **`Ctrl+L`** / **`Esc`** to clear `/` search filters. Set `LLAMAPKG_SCREEN_READER=1` to keep the terminal cursor visible on the focused row for Orca, Speakup, or BRLTTY.

---

## Everyday CLI Reference

Every inspection command supports `--json` for scripting and automation.

### Setup, Adopting & Managing Mods

```bash
# Locate Steam (native, Debian, Flatpak, libraryfolders.vdf) or Bottles prefixes
llamapkg detect

# Preview and adopt existing unmanaged mods already sitting in Mods/
llamapkg adopt --dry-run
llamapkg adopt
llamapkg adopt --group-loose loose-cc

# Add local archives (.zip, .7z, .rar), unpacked folders, .package, or .ts4script
llamapkg add ./MCCC.zip --name MCCC -c utility,gameplay
llamapkg add ~/Downloads/UnpackedCCFolder --no-duplicates

# Toggle mods cleanly (cascades dependent mods automatically when --cascade is used)
llamapkg disable mccc --cascade
llamapkg enable mccc
llamapkg disable --category gameplay
llamapkg enable --all

# Rename, categorize, add personal notes, and declare library dependencies
llamapkg rename mccc --name "MC Command Center" --slug mc-command-center
llamapkg category set utility,ui ui-cheats
llamapkg meta rpo --require xml-injector --note "Update after major EA patches"

# Inspect deployed files, SHA-256 hashes, mesh poly counts, and dependencies
llamapkg list -c utility
llamapkg list --search "tuning_name.package"
llamapkg info mccc

# Open folders directly in your default file manager
llamapkg open              # Mods/
llamapkg open tray         # Tray/
llamapkg open saves        # saves/
llamapkg open game         # The Sims 4/
llamapkg open staging      # ~/.local/share/llamapkg/staging/
llamapkg open config       # ~/.config/llamapkg/
```

### Tray Manager & Recoverable Trash

```bash
# Install lots, rooms, or households flat into The Sims 4/Tray/
llamapkg tray add ~/Downloads/CozyCottage.zip --name cozy-cottage
llamapkg tray scan          # Discover creations saved in-game in Tray/
llamapkg tray list
llamapkg tray cc cozy-cottage                  # Inspect all CC .package files used by a Lot/Sim
llamapkg tray export cozy-cottage share.zip    # Export Tray + used CC into a shareable ZIP
llamapkg tray remove cozy-cottage

# Undo accidental deletions (both mods, Tray items, and trashed duplicate files)
llamapkg trash list
llamapkg trash restore <trash_id>
llamapkg trash empty --yes
```

### Diagnostics, Conflicts, Load Order, CC Bundler & Logs

```bash
# Health check + auto-fix stale cache, Resource.cfg, empty folders, and Options.ini
llamapkg doctor
llamapkg doctor --fix
llamapkg doctor --fix-cache --fix-resource-cfg --fix-empty-dirs --fix-options

# Deep Broken-File & Wrong-Game CC Scanner (Sims 2/3, 0-byte, corrupt, broken .ts4script)
llamapkg health
llamapkg health --trash-broken

# Missing-Mesh & Required-Pack Warnings for CAS CC (recolors missing mesh, disabled/unowned packs)
llamapkg cas-check

# Deep DBPF 2.1 (.package) resource conflict scanner + Load-Order Priority Rules (Resource.cfg)
llamapkg conflicts
llamapkg conflicts --verbose mccc
llamapkg priority resolve winner-mod loser-mod
llamapkg priority set my-override 700
llamapkg priority list

# Reversible .package Merger (CC Bundler — pure-.package CC only, 1-click unmerge anytime)
llamapkg bundle create "CAS Hair Bundle" --all-category cas
llamapkg bundle list
llamapkg bundle rebuild cas-hair-bundle
llamapkg bundle unmerge cas-hair-bundle

# Exact SHA-256 content duplicates & same-filename collisions (trash extras safely)
llamapkg duplicates
llamapkg duplicates --trash-recommended

# High-Poly CC mesh polygon scanner (parses CAS GEOM & Build/Buy MLOD meshes)
llamapkg poly-scan --threshold 15000

# Inspect lastException / lastUIException logs and map tracebacks to tracked mods
llamapkg logs
llamapkg logs --list
llamapkg logs --file /path/to/lastException.txt
llamapkg cache clear --include-logs
```

### Patch Day Safe Mode, Saves Backup, Pack Disabler, Profiles, Bisect & Play

```bash
# Patch Day Safe Mode + Automatic GameVersion.txt patch tracking
llamapkg patch-day --status             # Check GameVersion.txt vs last seen patch
llamapkg patch-day --dry-run
llamapkg patch-day
llamapkg patch-day --ack                # Acknowledge new patch once mods are updated
llamapkg patch-day --mark-verified mccc # Stamp verified game patch on updated mods
llamapkg patch-day --fix-options-ini    # Re-enable Mods & Script Mods in Options.ini

# Compressed snapshots & reversible rollback of The Sims 4/saves/
llamapkg saves backup --label "Before EA Patch"
llamapkg saves list
llamapkg saves restore <backup_id>      # Automatically creates a safety backup first

# Pack Disabler (-disablepacks:... Steam Launch Options helper)
llamapkg packs list
llamapkg packs disable GP09 SP22
llamapkg packs flag

# Launch The Sims 4 via Steam (auto-clears stale cache & applies saved -disablepacks)
llamapkg play

# Named profiles, curated Markdown modlists & portable secret-free JSON lockfiles
llamapkg profile save pre-patch --description "Full modlist before EA patch"
llamapkg profile save vanilla --empty
llamapkg profile use pre-patch
llamapkg export -o sims4-mods-lock.json
llamapkg export --category gameplay --format markdown --title "My Gameplay Setup" -o modlist.md
llamapkg restore sims4-mods-lock.json --dry-run
llamapkg restore sims4-mods-lock.json --open

# 50/50 binary-search troubleshooting
llamapkg bisect start --keep-category library --keep xml-injector
llamapkg bisect bad
llamapkg bisect good
llamapkg bisect reset --disable-culprit
```

### CurseForge, Patreon & Custom Website Tracking

```bash
# Configure & transparently verify CurseForge Core API v1 (single-quote bcrypt keys!)
export CURSEFORGE_API_KEY='$2a$10$...'
llamapkg api check

# Auto-match existing local/adopted mods to CurseForge by MurmurHash2 fingerprint
llamapkg match-curseforge --dry-run
llamapkg match-curseforge

# Search, install, preview changelogs, and update from CurseForge (gameId = 78062)
llamapkg search "Better BuildBuy"
llamapkg install <mod_id> --open
llamapkg update --check-only --changelog
llamapkg update --check-only --notify   # Send native Linux desktop notification
llamapkg update --open
llamapkg import-downloads

# Optional background update & EA patch notifications via systemd --user timer
llamapkg notify install --on-calendar daily
llamapkg notify status
llamapkg notify uninstall

# Patreon tracking (URL bookmark, optional RSS/Atom or OAuth2 v2 token, browser handoff)
llamapkg add ~/Downloads/Lumpinou_RPO_v2.95.zip --name rpo \
  --patreon-url "https://www.patreon.com/c/lumpinou" \
  --post-filter "RPO"
llamapkg api check patreon

# Custom websites, GitHub Releases, JSON manifests, RSS/Atom feeds, or direct archives
llamapkg install "https://creator.example/downloads/MyMod_v1.0.zip" --name my-mod
llamapkg add ~/Downloads/McCmdCenter.zip --name mccc \
  --url "https://deaderpool-mccc.com/downloads.html" \
  --file-pattern "*McCmdCenter*"
llamapkg api check web --url "https://deaderpool-mccc.com/downloads.html"

# Shell tab-completion (bash, zsh, or fish)
eval "$(llamapkg completion bash)"
```

---

## Transparent API Diagnostics (`llamapkg api check`)

When a remote request fails, LlamaPkg never hides it behind a generic `"rejected key"` string. `llamapkg api check` reports the exact HTTP method and endpoint, HTTP status and latency, masked request headers, full response headers (including `server`, `cf-ray`, `cf-mitigated`, `retry-after`), body snippet, and a targeted diagnosis (such as distinguishing a Cloudflare/WAF `403` from a shell-expanded `$2a$10$...` bcrypt API key).

---

## Linux / Proton / Steam Deck Notes

- **Symlinks vs. Hardlink / Copy:** `deploy_mode = "symlink"` is the default on Linux (`ext4`/`btrfs`). If your Steam library lives on `ntfs`/`exfat`/`vfat` or inside a sandboxed mount where Proton cannot follow symlinks, switch cleanly:
  ```bash
  llamapkg config set deploy_mode copy
  ```
- **Custom Paths:** Override auto-detection permanently in `~/.config/llamapkg/config.toml` or via CLI:
  ```bash
  llamapkg config set mods_dir "/path/to/The Sims 4/Mods"
  llamapkg config set tray_dir "/path/to/The Sims 4/Tray"
  ```

---

## Architecture

LlamaPkg separates its zero-dependency core library (`llamapkg.installer`, `llamapkg.detect`, `llamapkg.db`, `llamapkg.dbpf`, `llamapkg.doctor`, `llamapkg.health`, `llamapkg.cas_cc`, `llamapkg.priority`, `llamapkg.bundler`, `llamapkg.duplicates`, `llamapkg.match`, `llamapkg.tray`, `llamapkg.tray_cc`, `llamapkg.trash`, `llamapkg.saves`, `llamapkg.packs`, `llamapkg.gameversion`, `llamapkg.patchday`, `llamapkg.notify`, `llamapkg.launcher`, `llamapkg.bisect`, `llamapkg.profiles`, `llamapkg.logs`, `llamapkg.desktop`, `llamapkg.providers.*`) from its frontends (`llamapkg.cli` and `llamapkg.ui.{controller,qt_app,gtk_app,tui,theme,icons,a11y}`), keeping every feature consistent across CLI, TUI, Qt6, and GTK4.

---

## Running Tests

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=src python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
