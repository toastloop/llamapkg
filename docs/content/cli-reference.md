# CLI Reference

Every inspection command supports `--json` for scripting and automation.

## Setup, Adopting & Managing Mods

```bash
# Auto-locate Steam/Proton, Flatpak Steam, Heroic, Lutris, Bottles, or native Windows/macOS Mods/
llamapkg detect

# Preview and adopt existing unmanaged mods already sitting in Mods/
llamapkg adopt --dry-run
llamapkg adopt
llamapkg adopt --group-loose loose-cc

# Add local archives (.zip, .7z, .rar), unpacked folders, .package, or .ts4script
llamapkg add ./MCCC.zip --name MCCC -c utility,gameplay
llamapkg add ~/Downloads/UnpackedCCFolder --no-duplicates

# Toggle mods cleanly (use --cascade to disable dependent mods automatically)
llamapkg disable mccc --cascade
llamapkg enable mccc
llamapkg disable --category gameplay
llamapkg enable --all

# Rename, categorize, add personal notes, declare dependencies, and manage alternate links
llamapkg rename mccc --name "MC Command Center" --slug mc-command-center
llamapkg category set utility,ui ui-cheats
llamapkg category add gameplay ui-cheats
llamapkg category remove ui ui-cheats
llamapkg meta rpo --require xml-injector --note "Update after major EA patches"
llamapkg meta mccc --add-link "Creator Site=https://deaderpool-mccc.com/"
llamapkg open-page mccc --alt "Creator Site"

# Scan installed mods or an archive for executables & suspicious .ts4script payloads
llamapkg security
llamapkg security ~/Downloads/NewMod.zip --virustotal

# List, search (including inner filenames), and inspect mod files/hashes/poly counts
llamapkg list -c utility
llamapkg list --search "tuning_name.package"
llamapkg info mccc
```

## Opening Folders in Your File Manager

```bash
llamapkg open              # Mods/ (default)
llamapkg open tray         # Tray/
llamapkg open saves        # saves/
llamapkg open game         # The Sims 4/ user data folder
llamapkg open staging      # LlamaPkg staging directory
llamapkg open config       # LlamaPkg config directory
```

## Tray Manager & CC Exporter

```bash
# Install lots, rooms, or households flat into The Sims 4/Tray/
llamapkg tray add ~/Downloads/CozyCottage.zip --name cozy-cottage
llamapkg tray scan                                # Discover creations saved in-game in Tray/
llamapkg tray list
llamapkg tray cc cozy-cottage                     # List all CC .package files used by a Lot/Sim
llamapkg tray export cozy-cottage share.zip       # Export Tray files + used CC into one ZIP
llamapkg tray remove cozy-cottage
```

## Recoverable Trash (Undo Delete)

Deleted mods, Tray items, and trashed duplicate/broken files go to Recoverable Trash first so accidental deletions are reversible:

```bash
llamapkg trash list
llamapkg trash restore <trash_id>
llamapkg trash purge <trash_id>
llamapkg trash empty --yes
```

## Profiles, Curated Modlists & Portable Lockfiles

```bash
# Save & switch named mod profiles
llamapkg profile save pre-patch --description "Full modlist before EA patch"
llamapkg profile save vanilla --empty
llamapkg profile list
llamapkg profile use pre-patch
llamapkg profile delete vanilla

# Export secret-free JSON lockfiles or shareable Markdown modlists
llamapkg export -o sims4-mods-lock.json
llamapkg export --category gameplay --format markdown --title "My Gameplay Setup" -o modlist.md

# Restore a lockfile on another machine
llamapkg restore sims4-mods-lock.json --dry-run
llamapkg restore sims4-mods-lock.json --open
```

## Configuration & Shell Completion

```bash
llamapkg config show
llamapkg config set mods_dir "/path/to/The Sims 4/Mods"
llamapkg config set tray_dir "/path/to/The Sims 4/Tray"
llamapkg config set deploy_mode copy     # symlink | hardlink | copy
llamapkg config set ui.toolkit qt        # auto | qt | gtk

# Enable shell tab-completion (bash, zsh, or fish)
eval "$(llamapkg completion bash)"
```
