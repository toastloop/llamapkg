# LlamaPkg Roadmap & TODO

Active roadmap and planned features for upcoming LlamaPkg releases (`v0.5.x`+). Shipped work from `v0.1.0`–`v0.4.0` is archived in [`CHANGELOG.md`](CHANGELOG.md).

---

## Up Next (`v0.5.x`+): Deep Sims 4 & CC Tooling

- [ ] **Save File Inspector & Household Browser (`Slot_*.save`):** Parse household names, worlds/lots, played time, and last-saved timestamps directly from Sims 4 `.save` headers so Save-Linked Profiles and Saves Backup show friendly names (e.g., *Goth Legacy — Willow Creek*) instead of raw `Slot_00000002.save` filenames.
- [ ] **CAS & Build/Buy Swatch Gallery & Orphan Recolor Detector:** Browse `.package` swatches (`#RRGGBB` colors, titles, age/gender/category tags) visually and automatically flag orphaned recolors whose base mesh is missing or disabled.
- [ ] **Build/Buy CC Batch Fixer (`OBJD` / `COBJ`):** Extend the pure-Python CAS Batch Fixer pattern to Build/Buy objects (fix catalog categories, room tags, clutter slots, and broken pricing/environment values with automatic rollback backups).
- [ ] **Tuning Override Diff & Deep Conflict Inspector:** Inspect conflicting Sims 4 XML tuning resources inside DBPF conflict pairs with a clean side-by-side diff of changed lines and smarter load-priority recommendations.
- [ ] **Mods Subfolder & Creator Organizer:** Organize deployed `Mods/` cleanly by creator or category (`Mods/<Creator>/...`) while automatically enforcing The Sims 4's strict `.ts4script` depth ≤ 1 and `Resource.cfg` depth ≤ 5 limits.

---

## Automation, Sync & Multi-Device

- [ ] **Full UI `gettext` String Extraction & Community Translations:** Wrap all Qt6, GTK4, TUI, and CLI user-facing strings in `_()` / `ngettext()`, add an automated POT string extractor + coverage checker script, and grow community language catalogs (see [`docs/content/translations.md`](docs/content/translations.md)).
- [ ] **Cross-Device Sync (Desktop ↔ Steam Deck):** Sync profiles, notes, categories, compat feeds, and `.llamapack` collections safely via a user-chosen sync folder (Syncthing, Nextcloud, Dropbox, or Git) without mixing OS-specific paths or locking SQLite.
- [ ] **Smart Auto-Tagging & Creator Detection:** Automatically infer creator handles and categories (`cas`, `build-buy`, `gameplay`, `library`, `ui`) from provider metadata, `.package` resource signatures (`CASP` vs `COBJ` vs `ITUN`), and filename patterns on import or Adopt.
- [ ] **Scheduled Silent Update Digest & Auto-Backup:** Optional background check that pairs with Patch Compatibility feeds and desktop notifications to summarize safe updates vs. patch-broken mods after a Sims 4 patch.

---

## UX & Steam Deck Polish

- [ ] **Steam Deck Game Mode / Controller Layout:** Touch- and gamepad-friendly sizing, quick Profile/Play launcher view, and streamlined focus navigation tuned for `1280×800` handheld screens.
- [ ] **Compound Smart Filters & Saved Views:** Combine filters (e.g., *Enabled + Script Mods + Patch Mismatch* or *CAS CC > 50 MB + Uncategorized*) and save custom filter views for 1-click access.
- [ ] **Mod Dependency Graph Visualizer:** Visual tree/graph of library dependencies (`xml-injector`, `lot51-core-library`, etc.) showing exactly which mods rely on a library before you disable or remove it.

---

## Distribution & Store Channels

> See [`packaging/DISTRIBUTION.md`](packaging/DISTRIBUTION.md) for the one-time external submission checklist. Every versioned tag automatically generates SHA-256-verified Homebrew, AUR (`PKGBUILD` + `.SRCINFO`), and Flathub manifests plus Sigstore provenance attestations.

- [ ] **Flathub Submission:** Open the one-time submission PR on `flathub/flathub` (GNOME 51 manifest, real GTK4 screenshots, AppStream metainfo, and `Flathub Lint` CI are ready).
- [ ] **AUR (`llamapkg`) Submission:** Push the initial AUR-compliant source `PKGBUILD` + `.SRCINFO` to `aur.archlinux.org/llamapkg.git`.
- [ ] **Signed Windows / macOS Releases (Optional):** Add code-signed Windows (`.exe`) and notarized macOS (`.dmg`) certificates if adoption grows.

---

## Recently Shipped (`v0.4.0` & `v0.3.x`)

- **v0.4.0:** Patch Compatibility Status Checker (community feeds), CAS CC Batch Fixer (Sims 4 Studio-lite with auto-backups), Save-Linked Profiles & Launch Presets, Pre-Update Version Rollback, Right-Click Context Menus, Light/Dark/System/High-Contrast Theme Switcher, Live `~/Downloads` Watcher Banner, Library Insights & Storage Breakdown, Shareable `.llamapack` Mod Collections, Opt-In Self-Update Checker, and `gettext` i18n scaffolding.
- **v0.3.0:** Decluttered GTK4 & Qt6 UI with grouped menus, Active Folders & Locations card, VirusTotal API test & trusted-mod security exclusions, auto-loading LastException logs, REUSE 3.3 compliance, and PEP 8 / OSSF Ruff security lint enforcement.
