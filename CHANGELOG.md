# Changelog

All notable changes to LlamaPkg are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-29

### Added
- **Sharing & Ecosystem (3 Features):**
  - **Shareable Mod Collections (`.llamapack` — `llamapkg.collections`):** Export, inspect, and import lightweight creator-friendly `.llamapack` collections containing links, categories, load priorities, notes, dependencies, and alternate links (never redistributing creators' mod files) via `llamapkg collection export|inspect|import`, Qt6 `CollectionImportDialog`, and GTK4 dialog under `Profiles → Manage ▾`.
  - **Opt-In Self-Update Checker (`llamapkg.selfupdate`):** Strictly opt-in GitHub Releases checker respecting Stable vs. Nightly channels with 12-hour disk caching (`[ui] check_updates = false` by default, `update_channel = "stable"`), `llamapkg self-update`, and **Check for App Updates** in Qt6 & GTK4 Settings.
  - **Internationalization (`gettext` i18n — `llamapkg.i18n` & `locales/`):** Zero-dependency Python `gettext` scaffolding with a built-in pure-Python `.po` → `.mo` compiler, `locales/llamapkg.pot` template, starter Spanish catalog (`locales/es/LC_MESSAGES/llamapkg.po`), translator guide (`locales/README.md`), and persistent `[ui] language` selector in Settings & `LLAMAPKG_LANG`.
- **Everyday UX & Quality-of-Life Polish (4 Features):**
  - **Right-Click Context Menus (Qt6 & GTK4):** Right-click any Mod or Tray card/row for instant Toggle, Edit/Link, Inspect, Quick Preview, Open Remote Page, Open Staging/Tray Folder, Roll Back (when snapshots exist), Exclude/Include in Security Scan, and Move to Trash.
  - **Light / Dark / System / High-Contrast Theme Switcher:** Added persistent `[ui] theme` (`dark`, `light`, `system`, `high-contrast`, plus `LLAMAPKG_UI_THEME`) with cross-platform OS dark/light detection, WCAG 2.1 AA+ verified palettes across all themes, and instant live theme switching in Qt6 & GTK4 Settings.
  - **Live `~/Downloads` Watcher Banner (Qt6 & GTK4):** Subtle, dismissible banner automatically surfaces newly completed Sims 4 mod archives in `~/Downloads` with one-click **Review & Import** while LlamaPkg is open.
  - **Library Insights & Storage Breakdown (`llamapkg.insights`):** Full disk usage breakdown (Mods, Tray, reclaimable Trash/Rollbacks/CAS backups, Save backups), largest `.package`/`.ts4script` files, script vs. CC counts, category sizes, and overall Health Score (`0–100`, `A+`–`F`) via `llamapkg insights`, Qt6 `LibraryInsightsDialog` & GTK4 dialog (`More ▾ → Library Insights...`), and TUI `I` overlay.
- **Pre-Update Version Rollback:** Automatically archives the previous staged files and full metadata of every mod in `data_dir/rollbacks/<slug>/` (auto-pruned to the 3 most recent versions per mod) whenever a mod is updated or replaced (`llamapkg.rollback`), supporting reversible 1-click rollback (saving the broken version too) + cache clearing via `llamapkg rollback list|apply|delete|clear`, Qt6 `RollbackDialog` & GTK4 dialog (under `Updates ▾ → Version Rollback History...`), 1-click **Roll Back** inside Mod Info, and TUI Inspector `[R]`.
- **Save-Linked Profiles & Launch Presets:** Extended `ProfileSpec` (backward-compatible schema v2) with optional `linked_save_slot`, `linked_save_label`, per-profile `disabled_packs` override (inherit global, all packs enabled, copy current, or custom codes — never clobbering global `disabled_packs.json`), `clear_cache_on_launch`, and `backup_save_on_launch`; added `update_profile_preset` and one-shot `launch_with_profile` (`llamapkg profile save/link/play`, `llamapkg play --profile <name>`), Qt6 `ProfilePresetDialog` + **Play Selected** / **Edit Launch Preset...**, GTK4 inline **Play** & **Edit** row actions + upgraded preset dialog, and TUI `p`/`e` shortcuts on Tab 6.
- **CAS CC Batch Fixer (Sims 4 Studio-lite):** Added pure-Python DBPF 2.1 / `CASP (0x034AEECB)` inspector & lossless batch fixer (`llamapkg.cas_fixer`) with strict structural validation, automatic timestamped rollback backups (`data_dir/cas_backups/`), swatch `#RRGGBB` & flag inspection, 5 safe fixes (`disallow_random`, `allow_random`, `enable_all_genders`, `enable_teen_to_elder`, `strip_deprecated`), CLI `llamapkg cas-fix inspect|apply|backups|restore`, Qt6 `CasBatchFixerDialog` & GTK4 dialog under `Doctor & Conflicts → CC Tools ▾`, and TUI `C` overlay.
- **Patch Compatibility Status Checker (Community Broken-Mod Feeds):** Added zero-dependency `llamapkg.compat` supporting user-configured remote `http(s)://` JSON feeds or local `.json` files with multi-signal matching (CurseForge ID, URL/alt-links, slug, filename glob, name), smart `fixed_version` comparison (auto-elevating `UPDATED` to `UPDATE` when the installed version is older), offline disk caching (`compat_cache.json`), `BROKEN` / `UPDATE` / `UPDATED` / `COMPATIBLE` badges on Qt6 & GTK4 Mod cards, `CompatCheckDialog` / GTK4 dialog (under `Scanners ▾`), Settings **Patch Compatibility Feeds** card with **Test Feed** button, Doctor (`COMPAT_BROKEN`/`COMPAT_NEEDS_UPDATE`/`COMPAT_OK`), Patch Day Safe Mode auto-inclusion of feed-flagged broken mods, TUI `K` overlay, and `llamapkg compat check|feeds|disable-broken` + `llamapkg api check compat`.

## [0.3.0] - 2026-12-29

### Added
- **VirusTotal API Settings & Connection Test:** Added **Test VirusTotal** button, **VirusTotal Base URL**, and **Timeout (seconds)** settings in Qt6, GTK4, and `llamapkg api check virustotal` (matching CurseForge, Patreon, and itch.io blocks).
- **Security Scanner Exclusions (Allowlist):** Exclude trusted known-good mods (such as Better Exceptions) from the 3-Layer Mod Security Scanner via `llamapkg security --exclude <slug>` / `--unexclude` / `--list-excluded`, Settings (`Excluded Mods`), or 1-click **Trust / Exclude** directly inside the Qt6 & GTK4 Security Scan dialogs (respected by Doctor and the install guard).
- **Active Folders & Locations Card (Settings):** Grouped active Mods (with deploy mode), Tray, Saves, Staging, Config, and Database locations (with quick **Open** buttons) into one clean card in Settings across Qt6 and GTK4.
- **REUSE 3.3 Licensing Compliance (`reuse.software`):** Added `LICENSES/MIT.txt` and `LICENSES/CC0-1.0.txt`, root `REUSE.toml`, explicit `SPDX-FileCopyrightText` and `SPDX-License-Identifier` headers across all Python and shell files, and automated `fsfe/reuse-action@v6` verification in CI.
- **OSSF Secure Coding & PEP 8 Enforcement:** Added `llamapkg.net` (`validate_http_url` strict `http`/`https` enforcement before all `urlopen` calls and `safe_xml_fromstring` DTD/ENTITY rejection), replaced all production `assert` checks with explicit runtime checks, and expanded Ruff CI lint rules to enforce PEP 8 (`E`/`W`/`F`), import sorting (`I`), Bugbear (`B`), Pyupgrade (`UP`), and Bandit/OSSF security checks (`S`).

### Changed & Fixed
- **Streamlined Toolbars & Grouped Action Menus (GTK4 & Qt6):** Decluttered every page by grouping secondary actions into native dropdown menus (`Add`, `Updates`, `More` on Mods; `Add`, `More` on Tray; `Scanners` and `CC Tools` on Doctor & Conflicts in a single compact row; `Manage` on Profiles), moving **Saves Backup**, **Patch Day Safe Mode**, and **Pack Disabler** into a dedicated **Sims 4 Tools** card, and making **50/50 Bisect** controls contextual (showing only **Start 50/50 Bisect...** when idle).
- **Auto-Load LastException Log on Tab Switch:** Switching to the **LastException Logs** page now automatically refreshes the log list and displays the latest selected log in both Qt6 and GTK4.
- **Doctor & Conflicts Toolbar:** Renamed `"Fix Cache, Resource.cfg & Empty Dirs"` (with `"doctor"` icon) to **"Auto-Fix Issues"** so it is distinct from Mods Cache clearing.
- **Cleaner Main Window & Tray Layout:** Removed repetitive raw filesystem path bars from the top of the main window, Tray page, and Settings footer in favor of the grouped **Active Folders & Locations** Settings card.
- **Status Bar Feedback:** Surfaced real diagnostic and action outcomes directly in the main window status bar for all API test buttons, URL probe, Save/Reload Settings, Doctor scans, Cache clear, and Security Scanner actions in both GTK4 and Qt6.
- **Alternate Links Input Styling:** Styled the multi-line Alternate Links editor on the Edit & Link Mod dialog to match standard text inputs seamlessly in both GTK4 (`llamapkg-text-input`) and Qt6 (`inputStyle="true"`).
- Fixed `llamapkg config show` referencing legacy `[security]` attributes.

## [0.2.2] - 2026-12-29

### Added
- Real GTK4/libadwaita application window screenshots (`assets/screenshots/mods-grid.png` and `assets/screenshots/doctor-diagnostics.png`) for Flathub and software centers.
- Automated `Flathub Lint` CI workflow (`.github/workflows/flathub-lint.yml`) running Flathub's official `flatpak-builder-lint` (`manifest`, `appstream`, and `repo`).
- Zero-dependency `check()` test suite in Arch `PKGBUILD` plus `hicolor-icon-theme`, `7zip`, `qt6-svg`, and `clamav` metadata.

### Changed
- Upgraded Flatpak runtime/SDK from EOL `org.gnome.Platform//47` to active `org.gnome.Platform//51`, removed redundant `--talk-name=org.freedesktop.portal.Desktop`, and switched standard XDG paths to `xdg-data`/`xdg-config`.
- Polished AppStream MetaInfo (`<summary>`, copyright header, deduplicated `<recommends>`/`<supports>`) and Arch `PKGBUILD`/`.SRCINFO` metadata for full Flathub and AUR guideline compliance.
- Enabled `include-hidden-files: true` on `store-manifests` release artifact uploads so `.SRCINFO` is bundled automatically, and added `publish_pypi` manual dispatch support to `release.yml`.

## [0.2.1] - 2026-12-29

### Fixed
- Fixed PyInstaller `--add-data` / `--paths` resolution on Windows and macOS universal2 release builds (using absolute repository paths relative to `$REPO_ROOT` instead of `--specpath`), added explicit PyInstaller exit-code check in `build-windows.ps1`, and upgraded `actions/setup-python` to `v6`.

## [0.2.0] - 2026-12-29

### Added
- **Distribution & Release Automation:**
  - **Automated Docs → GitHub Wiki CI Sync:** Added `docs/sync_wiki.py` and a `sync-wiki` job in `.github/workflows/pages.yml` to keep `Home.md`, `_Sidebar.md`, and all 8 guide pages automatically synchronized with `docs/content/`.
  - **Release Store-Manifest Generator:** Added `packaging/generate_store_manifests.py` and wired `.github/workflows/release.yml` to generate SHA-256-verified Homebrew (`Formula/llamapkg.rb`), AUR (`llamapkg-bin` & `llamapkg` `PKGBUILD` + `.SRCINFO`), and standalone Flathub manifests on every tag, plus an optional `publish-homebrew-tap` CI job and `packaging/DISTRIBUTION.md` setup playbook.
  - **Cryptographic Build Provenance & Flathub AppStream Polish:** Added free Sigstore build provenance attestations (`actions/attest-build-provenance`) to releases and added `<branding>`, `<screenshots>`, and `<url type="help">` to `assets/io.github.toastloop.LlamaPkg.metainfo.xml`.
- Native Windows (x64 `.exe` installer + portable `.zip`) and macOS (`universal2` Apple Silicon + Intel `.dmg`) OS abstractions, CI test suites, and automated release builds.
- Rolling `nightly` GitHub Pre-release workflow (`04:00 UTC` daily when `main` changes) sharing a reusable build pipeline with versioned Stable Releases.
- NixOS / Nix flake (`flake.nix`), Homebrew formula (`packaging/homebrew/llamapkg.rb`), AUR binary `PKGBUILD-bin`, opt-in PyPI Trusted Publishing, and Dependabot config.
- Developer pipeline tooling: `packaging/bump-version.sh`, `Makefile`, `ruff` CI linting, `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md`, GitHub issue/PR templates, and a GitHub Pages documentation site (`gh-pages`).
- Defaulted Mods and Tray views to Card Grid View across Qt6 and GTK4 GUIs.
- **Mod The Sims (MTS), The Sims Resource (TSR) & File Hosts Support:** Recognizes `modthesims.info/d/<id>` (public OpenGraph/last-updated metadata & respectful Cloudflare browser handoff), `thesimsresource.com/downloads/<id>` (metadata/thumbnail preview & respectful wait-timer/VIP browser handoff), Dropbox public links (auto-converting `?dl=0` → `?dl=1` for optional direct downloads & ETag tracking), and LoversLab, Google Drive, MEGA & MediaFire bookmarks with `~/Downloads` pattern auto-import.
- **Tumblr & SimFileShare Support:** Auto-derives public Tumblr RSS feeds (`<blog>.tumblr.com/rss` and `/tagged/<tag>/rss`, including modern `tumblr.com/<blog>` URLs) for indie CC creator update alerts & previews, and recognizes SimFileShare `/download/<id>` (inspecting `Content-Disposition` & ETag for direct downloads with HTML browser-handoff fallback) and `/folder/<id>` URLs.
- **Smart `web` Provider Auto-Detection:** Automatically converts bare `https://github.com/<owner>/<repo>` URLs into the GitHub Releases API (pulling release changelogs and direct `.zip`/`.ts4script` assets without manual `--manifest-url`), and auto-discovers HTML `<link rel="alternate">` and WordPress `/feed/` RSS endpoints on standalone creator websites (`probe_url`, `add --url`, `link --url`, and GUI Edit/Link).
- **Dedicated `itch.io` (`itch`) Provider:** Zero-auth public project tracking via `<project>/data.json` + `/devlog.rss` changelogs, optional authenticated itch.io API v1 upload listings & direct downloads (`ITCH_API_KEY` / `[itch] api_key` stored `chmod 600`), browser handoff + `~/Downloads` pattern import, `llamapkg add/link --itch-url`, `llamapkg api check itch`, and full Qt6, GTK4, and TUI Edit/Settings/Updates integration.
- **Multi-Source / Alternate Mod Links:** Store secondary creator website, Patreon, GitHub, or mirror links (`alt_links` in `source_meta`, no DB migration needed) alongside any primary source, with `llamapkg meta --add-link/--remove-link`, `llamapkg open-page <slug> --alt/--all`, optional `llamapkg update --check-alt` hotfix checking, and 1-click Edit/Info/Updates integration across Qt6, GTK4, and TUI.
- **3-Layer Mod Security Scanner** (`llamapkg security`, Doctor integration, install-time guard with `--allow-unsafe`, TUI `s` overlay, Qt6 `SecurityScanDialog`, GTK4 Security Scan dialog, and Settings tab):
  - **Layer 1:** Detects executable extensions, double-extension masquerades (`*.package.exe`), and disguised PE/MZ, ELF, Mach-O, and shell/HTA magic bytes.
  - **Layer 2:** Statically inspects `.ts4script` ZIPs (`.py` AST + safe read-only `.pyc` bytecode scan without `marshal.loads`) for embedded binaries, process execution (`subprocess`, `os.system`, `ctypes.windll`), obfuscated `exec`/`base64`, registry persistence, infostealer webhooks/paths, and non-blocking network warnings.
  - **Layer 3:** Optional local ClamAV (`clamdscan`/`clamscan`) and privacy-first VirusTotal v3 SHA-256 hash-only lookup (never uploads user files; API key stored `chmod 600`).

### Fixed
- Fixed uploaded cover photos being lost when editing or renaming a mod (#6), preserved `load_priority` across slug renames, prevented Qt6 `EditModDialog` from triggering `Clear` on `Enter`, and persisted updated `deploy_mode` on `enable()`.
- Fixed multiple Qt6 & GTK4 GUI bugs found during automated headless audit: GTK4 Quick Preview Lightbox crash on Mods (`_selected_dropdown_str`), `update_and_link_mod()` wiping existing categories when omitted, invalid Qt6 `QCheckBox:focus::indicator` QSS drawing focus borders on all unfocused checkboxes, invisible checkboxes inside Qt6 `QTableWidget`/`QListWidget` dialogs (`PackDisablerDialog`, `BisectStartDialog`, `CCBundlerDialog`, `DuplicatesDialog`, `HealthScanDialog`, `TrayCCInspectorDialog`), lingering empty-state labels and stretched cards in Qt6 Mods/Tray Card Grids, unescaped `&` button mnemonics (`CAS Mesh & Packs...`, `Inspect CC & Export...`, `Scan & Preview`), and cramped layouts in `EditModDialog`, `ShortcutsHelpDialog`, and `TrayInfoDialog`.
- Fixed all 6 GitHub CodeQL alerts (Patreon ReDoS regex, strict hostname check, non-leaking secret masking, and CI workflow permissions).

## [0.1.0] - 2026-12-28

### Added
- Core zero-dependency Python library, CLI (`llamapkg`), curses TUI (`llamapkg tui`), and native Qt6 & GTK4/libadwaita GUIs (`llamapkg gui`) with full AT-SPI2 / Orca accessibility and keyboard shortcuts.
- Auto-detection for Steam (native, Debian, Flatpak, `libraryfolders.vdf`), Heroic Games Launcher, Lutris, and Bottles prefixes (`AppID 1222670`).
- Safe staging with `.ts4script` depth enforcement, symlink ownership checks, duplicate import guards, Recoverable Trash / Undo Delete, and Adopt Preview & Grouping.
- CurseForge Core API v1 (plus MurmurHash2 auto-matching), Patreon (URL/RSS/API v2), and custom creator website / GitHub Releases tracking with update changelogs, browser handoff, and `notify-send` + `systemd --user` timers.
- Visual Cover Card Grid View (`.package`, `localthumbcache.package`, and Tray embedded thumbnails), Quick Preview Lightbox, GUI Multi-Select & Batch Actions, and Tray Manager with Sims 4 Tray Importer-style CC Inspector & ZIP Exporter.
- Deep DBPF 2.1 `.package` conflict scanner, Load-Order Priority Rules (`Resource.cfg` sync), Reversible `.package` Merger (CC Bundler), Deep Broken-File & Wrong-Game CC Scanner, Missing-Mesh & Required-Pack CAS CC Checker, High-Poly CC Mesh Scanner, Duplicate Finder, and `lastException.txt` inspector.
- Patch Day Safe Mode (whole script mods + transitive dependency cascade + `Options.ini` repair), Automatic Patch Detection (`GameVersion.txt`), Mod Notes & Dependencies, Saves Backup & Rollback, 50/50 Bisect, Profiles & Portable Lockfiles, Pack Disabler (`-disablepacks:...`), and one-click Launch The Sims 4.
- Multi-format Linux packaging (`.deb`, `.rpm`, `.pkg.tar.zst`, `.tar.gz`, `.AppImage`, `.flatpak`, `.snap`) with `SHA256SUMS.txt`.

[Unreleased]: https://github.com/toastloop/llamapkg/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/toastloop/llamapkg/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/toastloop/llamapkg/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/toastloop/llamapkg/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/toastloop/llamapkg/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/toastloop/llamapkg/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/toastloop/llamapkg/releases/tag/v0.1.0
