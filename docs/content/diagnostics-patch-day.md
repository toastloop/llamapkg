# Diagnostics, Conflicts & Patch Day

## Doctor & Auto-Fix

`llamapkg doctor` checks for nested `.ts4script` depth violations, missing dependencies, stale `localthumbcache.package`, broken/missing `Resource.cfg`, empty folders, and disabled mod flags in `Options.ini`:

```bash
llamapkg doctor
llamapkg doctor --fix
llamapkg doctor --fix-cache --fix-resource-cfg --fix-empty-dirs --fix-options
```

> **Safe backups:** Editing `Options.ini` always writes an `Options.ini.llamapkg.bak` backup first.

## 3-Layer Mod Security Scanner

LlamaPkg automatically scans every archive, `.package`, `.ts4script`, and Tray file during install (use `--allow-unsafe` to explicitly override) and integrates findings into `llamapkg doctor`:

- **Layer 1 (Executable & Binary Guard):** Blocks `.exe`, `.dll`, `.msi`, `.bat`, `.ps1`, `.sh`, double-extension tricks (`.package.exe`), and disguised PE/ELF/Mach-O/HTA magic-byte payloads.
- **Layer 2 (Static `.ts4script` Inspector):** Safely parses Python AST (and read-only `.pyc` constants/names without executing code or calling `marshal.loads`) to flag suspicious `subprocess`, `os.system`, `ctypes`, `eval`/`exec`, `base64` obfuscation, or unexpected network exfiltration.
- **Layer 3 (Optional ClamAV & Privacy-First VirusTotal):** Optionally runs local `clamscan`/`clamdscan` and/or SHA-256 hash-only VirusTotal lookups (your files are never uploaded).

```bash
llamapkg security                          # Scan all staged mods & unmanaged Mods/ files
llamapkg security ~/Downloads/NewMod.zip   # Pre-scan an archive before installing
llamapkg security --clamav --virustotal    # Include optional Layer 3 scanners
```

## Broken-File, CAS CC, Duplicate & High-Poly Scanners

```bash
# Deep Broken-File & Wrong-Game CC Scanner (Sims 2/3, 0-byte, corrupt, HTML error pages, broken .ts4script)
llamapkg health
llamapkg health --trash-broken

# Missing-Mesh & Required-Pack Warnings for CAS CC (recolors missing mesh, disabled/unowned packs)
llamapkg cas-check

# Exact SHA-256 content duplicates & same-filename collisions
llamapkg duplicates
llamapkg duplicates --trash-recommended

# High-Poly CC mesh polygon scanner (parses CAS GEOM & Build/Buy MLOD meshes)
llamapkg poly-scan --threshold 15000
```

## DBPF 2.1 Conflict Scanner & Load-Order Priority Rules

Inspect `.package` resource (`Type:Group:Instance`) overrides across mods and control which mod wins by syncing deterministic priority blocks into `Resource.cfg`:

```bash
llamapkg conflicts
llamapkg conflicts --verbose mccc

llamapkg priority resolve winner-mod loser-mod
llamapkg priority set my-override 700
llamapkg priority list
```

## Reversible `.package` Merger (CC Bundler)

Merge pure-`.package` Custom Content into fast-loading combined bundles while preserving every original mod in staging for **1-click lossless unmerge** anytime (mods containing `.ts4script` are automatically excluded):

```bash
llamapkg bundle create "CAS Hair Bundle" --all-category cas
llamapkg bundle list
llamapkg bundle rebuild cas-hair-bundle
llamapkg bundle unmerge cas-hair-bundle
```

## `lastException` Log Inspector

Parse `lastException*.txt` and `lastUIException*.txt` files and map Python tracebacks (including Windows build paths) directly to your tracked `.ts4script` mods:

```bash
llamapkg logs
llamapkg logs --list
llamapkg logs --file /path/to/lastException.txt
llamapkg cache clear --include-logs
```

## Patch Day Safe Mode & `GameVersion.txt` Detection

When EA releases a *The Sims 4* patch, LlamaPkg detects the `GameVersion.txt` change automatically. **Patch Day Safe Mode** disables whole mods containing `.ts4script` **plus** any mods that transitively depend on them while keeping pure CC active:

```bash
llamapkg patch-day --status             # Compare GameVersion.txt vs last seen patch
llamapkg patch-day --dry-run
llamapkg patch-day
llamapkg patch-day --ack                # Acknowledge new patch once mods are updated
llamapkg patch-day --mark-verified mccc # Stamp verified game patch on updated mods
llamapkg patch-day --fix-options-ini    # Re-enable Mods & Script Mods in Options.ini
```

## Saves Backup, Pack Disabler, Launch Sims 4 & 50/50 Bisect

```bash
# Compressed snapshots & reversible rollback of The Sims 4/saves/
llamapkg saves backup --label "Before EA Patch"
llamapkg saves list
llamapkg saves restore <backup_id>      # Auto-creates a safety snapshot first

# Pack Disabler (-disablepacks:... Steam Launch Options helper)
llamapkg packs list
llamapkg packs disable GP09 SP22
llamapkg packs flag

# Clear stale cache & launch The Sims 4 with saved -disablepacks
llamapkg play

# 50/50 binary-search troubleshooting to isolate a broken mod
llamapkg bisect start --keep-category library --keep xml-injector
llamapkg bisect bad
llamapkg bisect good
llamapkg bisect reset --disable-culprit
```
