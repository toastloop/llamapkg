# LlamaPkg Multi-Format Linux Packaging

The reusable script [build-packages.sh](build-packages.sh) packages LlamaPkg from a clean git checkout into up to **7 Linux distribution formats** in a single command, generating `dist/SHA256SUMS.txt` automatically:

| Format | Target Distros | Output File | Host Tool Required |
| :--- | :--- | :--- | :--- |
| `tar.gz` | Universal Linux tarball (with `install.sh`) | `llamapkg-<ver>-linux-any.tar.gz` | `tar` |
| `deb` | Debian, Ubuntu, Linux Mint, Pop!_OS | `llamapkg_<ver>-1_all.deb` | `dpkg-deb` |
| `rpm` | Fedora, RHEL, CentOS Stream, Rocky, openSUSE | `llamapkg-<ver>-1.noarch.rpm` | `rpmbuild` (`rpm-build` / `rpm`) |
| `pkg.tar.zst` | Arch Linux, EndeavourOS, CachyOS, SteamOS | `llamapkg-<ver>-1-any.pkg.tar.zst` | `makepkg` **or** `bsdtar` + `zstd` |
| `appimage` | Universal single-file AppImage | `LlamaPkg-<ver>-<arch>.AppImage` | `appimagetool` |
| `flatpak` | Flathub / Universal Flatpak bundle | `LlamaPkg-<ver>-<arch>.flatpak` | `flatpak-builder` + `flatpak` |
| `snap` | Ubuntu / Snapcraft Store | `llamapkg_<ver>_<arch>.snap` | `snapcraft` |
| Windows | Windows 10/11 (x64) | `LlamaPkg-<ver>-windows-x64-setup.exe` & `.zip` | PyInstaller + Inno Setup (`packaging/windows/build-windows.ps1`) |
| macOS | macOS Universal (Apple Silicon + Intel) | `LlamaPkg-<ver>-macos-universal.dmg` | Universal2 Python + PyInstaller + `hdiutil` (`packaging/macos/build-macos.sh`) |

## Usage

```bash
# Check which packaging tools are available on this machine
./packaging/build-packages.sh --check-tools

# Build all formats whose tools are installed on the current host
./packaging/build-packages.sh

# Build specific formats only
./packaging/build-packages.sh --formats tar.gz,deb,arch

# Build in strict mode (fail with non-zero exit if any requested tool is missing)
./packaging/build-packages.sh --formats deb,rpm,arch,tar.gz --strict

# Custom version and output directory
./packaging/build-packages.sh --version 0.2.0 --out-dir ./release --clean
```

## Installing Packaging Tools

- **Debian / Ubuntu:**
  - `.deb`, `.tar.gz`, `.pkg.tar.zst`: `sudo apt install dpkg-dev libarchive-tools zstd`
  - `.rpm`: `sudo apt install rpm`
  - `.flatpak`: `sudo apt install flatpak flatpak-builder`
  - `.snap`: `sudo snap install snapcraft --classic`
  - `.AppImage`: download `appimagetool-x86_64.AppImage` from [AppImage/appimagetool](https://github.com/AppImage/appimagetool/releases) and place it on `$PATH` (or pass `APPIMAGETOOL=/path/to/appimagetool`).
- **Fedora / RHEL:** `sudo dnf install rpm-build dpkg-dev bsdtar zstd flatpak-builder`
- **Arch Linux:** `sudo pacman -S base-devel dpkg rpm-tools flatpak-builder`

## Automated GitHub Releases (Stable & Nightly)

All 7 package formats are built by the shared reusable workflow [`.github/workflows/build-release-packages.yml`](../.github/workflows/build-release-packages.yml):

- **Stable Versioned Releases ([`release.yml`](../.github/workflows/release.yml)):** Triggered by pushing a SemVer tag matching `pyproject.toml`. Always marked **Latest** (unless the tag includes a prerelease suffix like `-rc1`):
  ```bash
  git tag v0.1.0
  git push origin main --tags
  ```
- **Rolling Nightly Pre-release ([`nightly.yml`](../.github/workflows/nightly.yml)):** Runs daily at `04:00 UTC` (only if `main` has new commits since the last `nightly` tag) or via manual **Actions → Nightly Build → Run workflow**. Publishes `<ver>.dev<YYYYMMDD>` packages to the rolling `nightly` tag with `prerelease: true` and `make_latest: false`, removing stale assets automatically so it never steals the **Latest** badge from stable releases.

## Additional Distribution Channels

- **Nix / NixOS ([`flake.nix`](../flake.nix)):**
  - `nix run github:toastloop/llamapkg` (GTK4/libadwaita GUI + CLI/TUI)
  - `nix run github:toastloop/llamapkg#llamapkg-qt` (Qt6 GUI + CLI/TUI)
  - `nix run github:toastloop/llamapkg#llamapkg-cli` (minimal CLI/TUI)
  - `nix develop github:toastloop/llamapkg` (full test & packaging dev shell)
- **PyPI Trusted Publishing (`pipx install llamapkg`):**
  1. Register `toastloop/llamapkg` as a Trusted Publisher on `pypi.org` with workflow `release.yml` and environment `pypi`.
  2. In GitHub **Settings → Secrets and variables → Actions → Variables**, add `ENABLE_PYPI_PUBLISH` = `true`.
  3. Every subsequent `v*` tag automatically builds and publishes wheel + sdist to PyPI.
- **AUR (`llamapkg` / `llamapkg-bin`):** Ready-to-publish PKGBUILDs live in [arch/PKGBUILD](arch/PKGBUILD) (source) and [arch/PKGBUILD-bin](arch/PKGBUILD-bin) (GitHub Release tarball). Update `sha256sums` from `SHA256SUMS.txt`, run `makepkg --printsrcinfo > .SRCINFO`, and push to AUR.
- **Homebrew / Linuxbrew ([`homebrew/llamapkg.rb`](homebrew/llamapkg.rb)):** Works directly via `brew install --HEAD --formula packaging/homebrew/llamapkg.rb` or in a dedicated `toastloop/homebrew-tap` repo (fill in `sha256` from `SHA256SUMS.txt`).
- **Flathub:** Submit [flatpak/io.github.toastloop.LlamaPkg.yml](flatpak/io.github.toastloop.LlamaPkg.yml) (switching `sources:` from `type: dir` to the release tarball + `sha256`) to `flathub/flathub` so LlamaPkg appears in Steam Deck Discover and GNOME Software.
