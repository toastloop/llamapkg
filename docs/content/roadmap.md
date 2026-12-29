# Roadmap & Planned Features

LlamaPkg is actively developed. Here is what's planned next—contributions, translations, and ideas via [GitHub Issues](https://github.com/toastloop/llamapkg/issues) or [Discussions](https://github.com/toastloop/llamapkg/discussions) are always welcome!

## Planned Features

### Sims 4 Power-User Tools

- **Patch Compatibility Status Checker (Available):** Cross-reference installed mods against user-configurable community status JSON feeds or local `.json` files (`BROKEN`, `UPDATE`, `UPDATED`, and `COMPATIBLE` badges on Mod cards, Doctor, Patch Day Safe Mode, TUI `K`, and `llamapkg compat`).
- **CAS CC Batch Fixer (Available — Sims 4 Studio-lite):** Pure-Python DBPF 2.1 / CASP inspector & lossless batch fixer with automatic rollback backups (**Disallow for Random (Townies)**, **Enable Both Genders**, **Enable Teen → Elder**, **Clear Deprecated**, and `#RRGGBB` swatch/flag inspection via CLI, Qt6, GTK4, and TUI).
- **Save-Linked Profiles & Launch Presets (Available):** Tie a Mod Profile, Pack Disabler override (`-disablepacks:...`), and optional pre-launch saves backup to a specific Sims 4 Save slot (`Slot_*.save`) so one click (or `llamapkg play --profile <name>`) switches mods, applies pack overrides, clears stale cache, backs up saves, and launches the game.
- **Pre-Update Version Rollback (Available):** Automatically snapshots the prior version of every mod when applying updates (keeping up to 3 versions per mod) so you can roll back in one click via `Mod Info`, `Updates ▾ → Version Rollback History...`, TUI Inspector `R`, or `llamapkg rollback apply <slug>`.

### Everyday UX & Polish

- **Right-Click Context Menus (Available — GTK4 & Qt6):** Right-click any Mod or Tray card/row for instant `Toggle`, `Edit / Link`, `Inspect`, `Quick Preview`, `Open Page`, `Open Staging Folder`, `Roll Back`, `Exclude from Security Scan`, or `Move to Trash`.
- **Theme Switcher (Available — Light / Dark / System / High-Contrast):** Live appearance switching in Settings respecting GNOME, KDE, macOS, and Windows system preferences alongside a dedicated WCAG AAA high-contrast accessibility theme.
- **Live `~/Downloads` Watcher Banner (Available):** Gently prompts (*"N new Sims 4 archive(s) detected in Downloads — Review & Import"*) when newly completed browser downloads arrive while LlamaPkg is open.
- **Library Insights & Storage Breakdown (Available):** At-a-glance summary of total Mods & Tray disk usage, largest `.package`/`.ts4script` files, script vs. CC counts, reclaimable Trash/Rollback/CAS-backup space, and overall Health Score via `llamapkg insights`, Qt6/GTK4, and TUI `I`.

### Sharing & Ecosystem

- **Shareable Mod Collections (Available — `.llamapack`):** Export and import lightweight creator-friendly `.llamapack` collections (mod links, categories, priorities, notes, dependencies, and alternate links — never redistributing creators' files) via `llamapkg collection` and Qt6/GTK4 (`Profiles → Manage ▾`).
- **Opt-In Self-Update Checker (Available):** Strictly opt-in GitHub Releases checker respecting Stable vs. Nightly channels via `llamapkg self-update` and Settings → **App Updates** in Qt6 & GTK4.
- **Internationalization (Available — `gettext` i18n):** Standard Python `gettext` scaffolding with built-in `.po` → `.mo` compiler, `locales/llamapkg.pot` template, starter Spanish catalog, `locales/README.md`, and Settings Language selector ready for community translations (ES, PT-BR, FR, DE, PL, KO, JA, and more).

## Distribution & Store Channels

Every versioned release automatically builds SHA-256-verified manifests (`store-manifests` artifact) and signs free **Sigstore build provenance attestations** (`gh attestation verify`).

| Channel | Status | Notes |
| :--- | :--- | :--- |
| **PyPI** | Available | `pipx install llamapkg` / `pip install "llamapkg[qt]"` (Trusted Publishing + PEP 740 attestations) |
| **Homebrew Tap** | Available | `brew install toastloop/tap/llamapkg` (`toastloop/homebrew-tap`) for macOS, Bazzite & Linuxbrew |
| **GitHub Releases** | Available | `.deb`, `.rpm`, Arch `.pkg.tar.zst`, AppImage, Flatpak, Snap, tarball, Windows `.exe`/`.zip`, macOS Universal `.dmg`, plus rolling Nightly builds |
| **Flathub** | Ready for Submission | GNOME 51 manifest, real GTK4 screenshots, AppStream metainfo, and `Flathub Lint` CI ready for SteamOS / Discover / GNOME Software |
| **AUR (`llamapkg`)** | Ready for Submission | AUR-compliant source `PKGBUILD` (with `check()`) & `.SRCINFO` generator ready |
| **Signed Windows / macOS** | Future / Optional | Code-signed Windows `.exe` and notarized macOS `.dmg` releases if adoption grows |

## Supported Mod & CC Sources (Available Now)

All remote integrations respect creator paywalls, login walls, distribution flags, and anti-bot protections—using transparent browser handoff (`--open` + hash/pattern `~/Downloads` import) whenever direct downloads aren't permitted.

| Platform | Capabilities |
| :--- | :--- |
| **CurseForge** | Official Core API v1 search/install/updates, MurmurHash2 fingerprint auto-matching, changelogs, browser handoff |
| **Patreon** | Creator/post URLs, RSS/Atom & optional OAuth2 v2 token, post filters, changelogs, browser handoff |
| **itch.io** | Zero-auth `/data.json` & `/devlog.rss` updates/changelogs, optional `ITCH_API_KEY` uploads API, browser handoff |
| **GitHub & Creator Sites** | Auto-converts `github.com/<owner>/<repo>` to Releases API; auto-discovers HTML & WordPress `/feed/` RSS endpoints |
| **Tumblr & SimFileShare** | Auto-derived Tumblr blog/tag RSS feeds; SimFileShare `/download/<id>` ETag / `Content-Disposition` tracking + handoff |
| **MTS, TSR & File Hosts** | Mod The Sims & TSR metadata/previews, Dropbox `?dl=1`, LoversLab/Drive/MEGA/MediaFire bookmarks + `~/Downloads` import |
| **Multi-Source Alt Links** | Attach secondary creator website, Patreon, or documentation links alongside any primary tracked source |

> **Have another idea?** Check [TODO.md](https://github.com/toastloop/llamapkg/blob/main/TODO.md) or open a [Feature Request](https://github.com/toastloop/llamapkg/issues/new/choose) on GitHub!
