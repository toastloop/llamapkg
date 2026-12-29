# Flatpak Packaging (`io.github.toastloop.LlamaPkg`)

LlamaPkg ships a Flatpak manifest built on `org.gnome.Platform//47`, which includes Python 3.12, GTK4, libadwaita, and PyGObject out of the box—requiring **zero external Python wheel downloads** during build.

## Prerequisites

```bash
flatpak install flathub org.gnome.Platform//47 org.gnome.Sdk//47
```

## Build & Install Locally

Run from the repository root:

```bash
flatpak-builder --user --install --force-clean build-dir packaging/flatpak/io.github.toastloop.LlamaPkg.yml
```

## Running the Flatpak

```bash
# Launch the GTK4/libadwaita desktop GUI (default)
flatpak run io.github.toastloop.LlamaPkg

# Run CLI commands or the curses TUI inside the Flatpak
flatpak run io.github.toastloop.LlamaPkg doctor
flatpak run io.github.toastloop.LlamaPkg tui
```

## Custom Steam Library Paths & Steam Deck SD Cards

The manifest grants access to standard native Steam, Flatpak Steam, Bottles, and `~/Downloads` directories. If your Sims 4 Proton prefix lives on a secondary drive or Steam Deck microSD card, grant access once with `flatpak override`:

```bash
flatpak override --user --filesystem=/run/media/mmcblk0p1/steamapps/compatdata/1222670:rw io.github.toastloop.LlamaPkg
```

> **Tip:** If your mods live on an NTFS/exFAT drive or cross-sandbox mount where symlinks do not resolve inside Proton, set copy mode once:
> ```bash
> flatpak run io.github.toastloop.LlamaPkg config set deploy_mode copy
> ```

## Export a Single-File `.flatpak` Bundle

```bash
flatpak-builder --repo=repo --force-clean build-dir packaging/flatpak/io.github.toastloop.LlamaPkg.yml
flatpak build-bundle repo LlamaPkg-0.1.0.flatpak io.github.toastloop.LlamaPkg
```
