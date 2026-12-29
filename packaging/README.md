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
