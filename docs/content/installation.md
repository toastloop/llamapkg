# Installation & Packaging

Download prebuilt packages from GitHub Releases or run directly from source with zero core dependencies.

## Prebuilt Releases (Recommended)

- **Stable Release (most users):** Download from the [Latest Stable Release](https://github.com/toastloop/llamapkg/releases/latest).
- **Nightly Build (testers / bleeding edge):** Automated rolling builds from `main` are published at the [Nightly Pre-release](https://github.com/toastloop/llamapkg/releases/tag/nightly).
- Verify any download with `sha256sum -c SHA256SUMS.txt`.

| Platform / Distro | Artifact | Install Command |
| :--- | :--- | :--- |
| Debian / Ubuntu / Mint / Pop!_OS | `llamapkg_<ver>-1_all.deb` | `sudo apt install ./llamapkg_<ver>-1_all.deb` |
| Fedora / Nobara / RHEL / openSUSE | `llamapkg-<ver>-1.noarch.rpm` | `sudo dnf install ./llamapkg-<ver>-1.noarch.rpm` |
| Arch / EndeavourOS / CachyOS / Manjaro | `llamapkg-<ver>-1-any.pkg.tar.zst` | `sudo pacman -U ./llamapkg-<ver>-1-any.pkg.tar.zst` |
| Steam Deck (SteamOS) / Bazzite / Flatpak | `LlamaPkg-<ver>-x86_64.flatpak` | `flatpak install --user ./LlamaPkg-<ver>-x86_64.flatpak` |
| Universal Linux (AppImage) | `LlamaPkg-<ver>-x86_64.AppImage` | `chmod +x LlamaPkg-*.AppImage && ./LlamaPkg-*.AppImage` |
| Ubuntu Snap | `llamapkg_<ver>_amd64.snap` | `sudo snap install --dangerous ./llamapkg_<ver>_amd64.snap` |
| Portable Linux Tarball | `llamapkg-<ver>-linux-any.tar.gz` | Extract & run `./install.sh --user` (or `sudo ./install.sh`) |
| Windows 10 / 11 (x64) | `LlamaPkg-<ver>-windows-x64-setup.exe` / `.zip` | Run installer or unzip & run `LlamaPkg.exe` |
| macOS (Apple Silicon & Intel) | `LlamaPkg-<ver>-macos-universal.dmg` | Open `.dmg` and drag `LlamaPkg.app` to `Applications` |

> **Unsigned Windows & macOS builds:** Community releases are currently unsigned. On Windows SmartScreen click **More info → Run anyway**; on macOS right-click `LlamaPkg.app` → **Open** (or run `xattr -cr /Applications/LlamaPkg.app`) on first launch.

## PyPI, Nix / NixOS & Homebrew

### PyPI (`pipx` / `pip`)

```bash
pipx install llamapkg                 # Zero-dependency CLI + curses TUI
pip install "llamapkg[qt]"            # With Qt6 GUI (KDE / Windows / macOS)
pip install "llamapkg[gtk]"           # With GTK4 / libadwaita GUI (GNOME / Fedora / Arch)
```

### Nix / NixOS Flake

```bash
nix run github:toastloop/llamapkg                # Default (GTK4/libadwaita GUI + CLI/TUI)
nix run github:toastloop/llamapkg#llamapkg-qt    # Qt6 GUI + CLI/TUI
nix run github:toastloop/llamapkg#llamapkg-cli   # Minimal CLI + TUI only
nix develop github:toastloop/llamapkg            # Full test & packaging dev shell
```

### Homebrew / Linuxbrew (Bazzite / Universal Blue)

```bash
brew install toastloop/tap/llamapkg
```

## Run From Source (Zero Core Dependencies)

```bash
git clone https://github.com/toastloop/llamapkg.git
cd llamapkg

# Run directly from checkout
./bin/llamapkg --help

# Editable install (CLI + zero-dependency TUI)
pip install -e .

# Optional Qt6 GUI (KDE / LXQt / Windows / macOS)
pip install -e ".[qt]"
# Debian/Ubuntu: sudo apt install python3-pyqt6 qt6-svg-plugins

# Optional GTK4 / libadwaita GUI (GNOME / Fedora / Arch)
pip install -e ".[gtk]"
# Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
```

## Linux Desktop App Launcher & Steam Deck Flatpak

Register LlamaPkg in your desktop application menu with its stylized Llama + Plumbob SVG icon:

```bash
llamapkg desktop install
llamapkg desktop status
```

If your Steam library lives on a **Steam Deck microSD card** when using Flatpak, grant access once:

```bash
flatpak override --user --filesystem=/run/media/mmcblk0p1 io.github.toastloop.LlamaPkg
```

## Building Packages Locally

```bash
# Linux multi-format packager (tar.gz, deb, rpm, pkg.tar.zst, appimage, flatpak, snap)
./packaging/build-packages.sh --check-tools
./packaging/build-packages.sh

# Windows x64 (.exe + .zip)
.\packaging\windows\build-windows.ps1

# macOS universal2 (.dmg)
./packaging/macos/build-macos.sh --target-arch universal2
```
