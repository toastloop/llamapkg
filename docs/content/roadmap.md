# Roadmap & Planned Features

LlamaPkg is actively developed. Everything from our `v0.4.0` milestone has shipped! Here is what is planned next for `v0.5.x` and beyond—ideas, pull requests, and [translations](translations.md) via [GitHub Issues](https://github.com/toastloop/llamapkg/issues) or [Discussions](https://github.com/toastloop/llamapkg/discussions) are always welcome!

## Planned Features (`v0.5.x`+)

### Deep Sims 4 & CC Tooling

- **Save File Inspector & Household Browser (`Slot_*.save`):** Read household names, worlds/lots, played time, and last-saved timestamps directly from Sims 4 `.save` headers so Save-Linked Profiles and Saves Backup show friendly names (e.g., *Goth Legacy — Willow Creek*) instead of raw `Slot_00000002.save` filenames.
- **CAS & Build/Buy Swatch Gallery & Orphan Recolor Detector:** Visually browse `.package` swatches (`#RRGGBB` colors, names, age/gender tags) and automatically flag orphaned recolors whose base mesh is missing or disabled.
- **Build/Buy CC Batch Fixer (`OBJD` / `COBJ`):** Extend the pure-Python CAS Batch Fixer pattern to Build/Buy objects (fix catalog categories, room tags, clutter slots, and broken pricing/environment stats with automatic rollback backups).
- **Tuning Override Diff & Deep Conflict Inspector:** Inspect conflicting Sims 4 XML tuning resources inside DBPF conflict pairs with a clean side-by-side diff and smarter load-priority recommendations.
- **Mods Subfolder & Creator Organizer:** Organize deployed `Mods/` cleanly by creator or category (`Mods/<Creator>/...`) while automatically enforcing `.ts4script` depth ≤ 1 and `Resource.cfg` depth ≤ 5.

### Automation, Sync & Multi-Device

- **Full UI `gettext` Localization & Community Translations:** Wrap every Qt6, GTK4, TUI, and CLI string in `gettext`, automate `.pot` extraction & coverage reporting, and grow community translations—see the [Translations & Localization Guide](translations.md) to help!
- **Cross-Device Sync (Desktop ↔ Steam Deck):** Sync profiles, notes, categories, compat feeds, and `.llamapack` collections safely across Linux desktops and Steam Deck via Syncthing, Nextcloud, Dropbox, or Git without mixing OS paths or locking SQLite.
- **Smart Auto-Tagging & Creator Detection:** Automatically infer creator names and categories (`cas`, `build-buy`, `gameplay`, `library`, `ui`) from provider metadata and `.package` resource types (`CASP`, `COBJ`, `ITUN`) on import or Adopt.
- **Scheduled Patch-Aware Update Digest:** Pair background update checks with Patch Compatibility feeds to notify which updates are safe vs. broken after a Sims 4 patch.

### UX & Steam Deck Polish

- **Steam Deck Game Mode / Controller Layout:** Touch- and gamepad-friendly sizing and quick Profile/Play launcher view tuned for `1280×800` handheld screens.
- **Compound Smart Filters & Saved Views:** Combine multi-condition filters (e.g., *Enabled + Script Mods + Patch Mismatch* or *CAS CC > 50 MB + Uncategorized*) and save custom views for 1-click access.
- **Mod Dependency Graph Visualizer:** Visual tree/graph of library dependencies (`xml-injector`, `lot51-core-library`, etc.) showing exactly which mods depend on a library before disabling or removing it.

---

## Recently Shipped (`v0.4.0`)

- **Patch Compatibility Status Checker:** Cross-reference installed mods against community status JSON feeds or local `.json` files (`BROKEN` / `UPDATE` / `UPDATED` / `COMPATIBLE` badges, Doctor, Patch Day Safe Mode, TUI `K`, `llamapkg compat`).
- **CAS CC Batch Fixer (Sims 4 Studio-lite):** Pure-Python DBPF 2.1 / CASP inspector & lossless batch fixer with automatic rollback backups (`disallow_random`, `allow_random`, `enable_all_genders`, `enable_teen_to_elder`, `strip_deprecated`).
- **Save-Linked Profiles & Launch Presets:** Tie a Mod Profile, Pack Disabler override (`-disablepacks:...`), and optional pre-launch saves backup to a Sims 4 Save slot for 1-click launching (`llamapkg play --profile <name>`).
- **Pre-Update Version Rollback:** Automatically snapshots the prior version of every mod during updates (keeping up to 3 versions per mod) for reversible 1-click rollback (`llamapkg rollback`, Mod Info, `Updates ▾`).
- **Everyday UX & Sharing:** Right-Click Context Menus (Qt6 & GTK4), Light/Dark/System/High-Contrast Theme Switcher, Live `~/Downloads` Watcher Banner, Library Insights & Storage Breakdown (`llamapkg insights`), Shareable `.llamapack` Mod Collections (`llamapkg collection`), Opt-In Self-Update Checker (`llamapkg self-update`), and `gettext` i18n scaffolding.

---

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

> **Have another idea or want to translate LlamaPkg?** Check [TODO.md](https://github.com/toastloop/llamapkg/blob/main/TODO.md), read the [Translations Guide](translations.md), or open a [Feature Request](https://github.com/toastloop/llamapkg/issues/new/choose) on GitHub!
