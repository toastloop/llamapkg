# LlamaPkg Roadmap & TODO

Active roadmap and planned features for upcoming LlamaPkg releases. Completed work is archived in [`CHANGELOG.md`](CHANGELOG.md).

---

## Up Next: Sims 4 Power-User Features

- [x] **Patch Compatibility Status Checker (Community Broken-Mod Feeds):** Cross-reference installed mods against user-configurable remote `https://` or local `.json` community status feeds (`BROKEN` / `UPDATE` / `UPDATED` / `COMPATIBLE` badges on Mod cards, Doctor, Patch Day Safe Mode, Settings, TUI `K`, and `llamapkg compat`).
- [x] **CAS CC Batch Fixer (Sims 4 Studio-lite):** Safe, automatically backed-up pure-Python DBPF 2.1 / CASP inspector & batch fixer (**Disallow/Allow for Random (Townies)**, **Enable Both Genders**, **Enable Teen → Elder**, **Clear Deprecated/ShowInUI**, swatch color & tag inspection, and 1-click rollback via `llamapkg cas-fix`, Qt6, GTK4, and TUI `C`).
- [x] **Save-Linked Profiles & Launch Presets:** Tie a Mod Profile + Pack Disabler preset (`-disablepacks:...`) + optional automatic pre-launch saves backup to a specific Sims 4 Save slot (`Slot_*.save`) so 1 click or `llamapkg play --profile <name>` switches mods, applies pack overrides, clears stale cache, backs up saves, and launches the game.
- [x] **Pre-Update Version Rollback:** Automatically snapshots the previous version of every mod in `data_dir/rollbacks/` when applying updates (up to 3 versions per mod, reversible rollback) with 1-click revert in `Mod Info`, `Updates ▾ → Version Rollback History...`, TUI Inspector `R`, and `llamapkg rollback list|apply|delete|clear`.

---

## UX & Quality-of-Life Polish

- [x] **Right-Click Context Menus (GTK4 & Qt6):** Right-click any Mod or Tray card/row for instant `Toggle`, `Edit / Link`, `Inspect`, `Quick Preview`, `Open Page`, `Open Staging Folder`, `Roll Back` (when available), `Exclude/Include in Security Scan`, or `Move to Trash`.
- [x] **Light / Dark / System / High-Contrast Theme Switcher:** Persistent `ui.theme` preference in Settings (`dark`, `light`, `system`, `high-contrast`) with live theme switching in Qt6 & GTK4, cross-platform OS theme detection, and WCAG 2.1 AA+ verified palettes.
- [x] **Live `~/Downloads` Watcher Banner:** Non-intrusive dismissible banner in Qt6 & GTK4 (*"N new Sims 4 archive(s) detected in Downloads — Review & Import"*) when newly completed browser downloads arrive while LlamaPkg is open.
- [x] **Library Insights / Storage Breakdown:** Overview of total Mods & Tray disk usage, largest `.package`/`.ts4script` files, script vs. CC counts, category breakdown, reclaimable Trash/Rollback/CAS-backup space, and overall Health Score via `llamapkg insights`, Qt6/GTK4 (`More ▾ → Library Insights...`), and TUI `I`.

---

## Sharing & Ecosystem

- [x] **Shareable Mod Collections (`.llamapack`):** Export and import creator-friendly `.llamapack` collections (links, categories, priorities, notes, dependencies, and alternate links — never bundling creators' files) via `llamapkg collection export|inspect|import` and Profiles → `Manage ▾` in Qt6 & GTK4.
- [x] **Opt-In Self-Update Notification:** Strictly opt-in GitHub Releases checker (`[ui] check_updates`, `stable` / `nightly` channels, 12-hour cache) via `llamapkg self-update` and Settings → **App Updates** in Qt6 & GTK4.
- [x] **Internationalization (`gettext` i18n):** Standard Python `gettext` scaffolding (`llamapkg.i18n`, pure-Python `.po` → `.mo` compiler, `locales/llamapkg.pot`, starter Spanish catalog, `locales/README.md`, and `[ui] language` selector in Settings).

---

## Distribution & Store Channels

> See [`packaging/DISTRIBUTION.md`](packaging/DISTRIBUTION.md) for the one-time external submission checklist. Every versioned tag automatically generates SHA-256-verified Homebrew, AUR (`PKGBUILD` + `.SRCINFO`), and Flathub manifests plus Sigstore provenance attestations.

- [ ] **Flathub Submission:** Open the one-time submission PR on `flathub/flathub` (GNOME 51 manifest, real GTK4 screenshots, AppStream metainfo, and `Flathub Lint` CI are ready).
- [ ] **AUR (`llamapkg`) Submission:** Push the initial AUR-compliant source `PKGBUILD` + `.SRCINFO` to `aur.archlinux.org/llamapkg.git`.
- [ ] **Signed Windows / macOS Releases (Optional):** Add code-signed Windows (`.exe`) and notarized macOS (`.dmg`) certificates if adoption grows.

---

## Recently Shipped (v0.2.x)

- Multi-source / alternate mod links, dedicated `itch.io` provider, smart GitHub/WordPress auto-detection, Tumblr, SimFileShare, MTS, TSR, and file-host support.
- 3-Layer Mod Security Scanner (executables/magic bytes, `.ts4script` static AST/bytecode, optional ClamAV & VirusTotal API test/hash checks) with trusted-mod exclusions.
- Decluttered GTK4 & Qt6 UI with grouped dropdown menus, Active Folders & Locations card, contextual 50/50 Bisect controls, and auto-loading LastException logs.
- PyPI (`pipx install llamapkg`), Homebrew Tap (`toastloop/homebrew-tap`), Sigstore build provenance attestations, REUSE 3.3 licensing compliance, automated Docs ↔ GitHub Wiki sync, and PEP 8 / OSSF Ruff security lint enforcement.
