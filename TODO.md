# LlamaPkg Roadmap & Ideas

Tracking known bugs, planned features, Sims 4 mod hosting integrations, and distribution milestones.

---

## Known Bugs to Fix

- [x] **Editing a mod removes its uploaded cover photo** ([Issue #6](https://github.com/toastloop/llamapkg/issues/6)) — Fixed: cover photos & `load_priority` migrate across slug renames, Qt6 `EditModDialog` no longer triggers `Clear` on `Enter`, `set_mod_cover` pre-reads bytes safely, and `enable()` persists updated `deploy_mode`.

---

## Up Next: New Mod & CC Providers

### 0. Multi-Source / Alternate Mod Links (e.g., CurseForge + Creator Website / Patreon)
- [x] Store optional secondary links (`alt_links`: list of `{label, provider, url}`) in `source_meta` (no SQLite migration required) alongside the primary tracked source.
- [x] CLI support: `llamapkg meta <slug> --add-link "Creator Site=https://..."` / `--remove-link` and `llamapkg open-page <slug> --alt`.
- [x] GUI & TUI support: add/edit/open alternate links in Edit Mod & Mod Info dialogs (e.g., track updates via CurseForge while keeping a 1-click button to the creator's own website or Patreon for hotfixes/docs).
- [x] Optional multi-source update check fallback (e.g., check CurseForge primary + creator site/Patreon secondary to spot early hotfixes).

### 1. Dedicated `itch.io` (`itch`) Provider
- [x] Add `ItchConfig` (`itch.api_key` / `ITCH_API_KEY`, `chmod 600`) to `config.py` and `ItchProvider` to `src/llamapkg/providers/itch.py` + `registry.py`.
- [x] Parse `https://<creator>.itch.io/<project>` URLs with strict hostname validation (`itch.io` / `*.itch.io`).
- [x] Zero-auth public tracking via `/data.json` (title, author, cover image, game ID) + `/devlog.rss` (new releases & update changelogs).
- [x] Optional authenticated uploads & direct downloads via itch.io API (`/api/1/<key>/game/<id>/uploads`) with transparent `llamapkg api check itch` diagnostics.
- [x] Browser handoff (`--open` + `~/Downloads` pattern import) for pay-what-you-want / browser-only Sims 4 downloads.
- [x] Full frontend support: CLI (`--itch-url`, `api check itch`), Qt6 & GTK4 (Edit/Link dialog, Settings tab, Updates changelog preview), TUI, docs/Wiki, and unit tests (`tests/test_itch.py`).

### 2. Smart `web` Provider Auto-Detection (GitHub Repos & Creator WordPress Feeds)
- [x] Auto-convert bare `https://github.com/<owner>/<repo>` URLs into the GitHub Releases API automatically (no manual `api.github.com/...` URL needed), pulling release changelogs and direct `.zip`/`.ts4script` assets.
- [x] Auto-probe standard WordPress `/feed/` RSS endpoints on standalone creator sites (Deaderpool, LittleMsSam, TwistedMexi, Lot51, etc.) when adding a `--url` without an explicit `--feed-url`.

### 3. Tumblr & SimFileShare Support (Indie CC Creators)
- [x] **Tumblr (`*.tumblr.com`):** Auto-derive built-in public RSS feeds (`<blog>.tumblr.com/rss` and `/tagged/<tag>/rss`) for creator update alerts & previews + `--open` browser handoff.
- [x] **SimFileShare (`simfileshare.net`):** Recognize `/download/<id>` and `/folder/<id>` URLs, inspect `Content-Disposition` & ETag headers for updates and direct downloads where allowed, with automatic `--open` browser handoff fallback.

### 4. Mod The Sims (MTS), The Sims Resource (TSR) & File Hosts
- [ ] **Mod The Sims (`modthesims.info/d/<id>`):** URL parser, public last-updated/changelog metadata tracking, and `--open` browser handoff + `~/Downloads` auto-import (respects Cloudflare & session downloads).
- [ ] **The Sims Resource (`thesimsresource.com/downloads/<id>`):** URL bookmarking, item metadata/thumbnail preview, and `--open` browser handoff + `~/Downloads` auto-import (respects wait timers & VIP gates).
- [ ] **LoversLab, Google Drive, Dropbox, Mega & MediaFire:** Clean URL bookmarking, filename-pattern `~/Downloads` auto-import, optional direct `?dl=1` for public Dropbox links, and `--open` browser handoff.

---

## Distribution & Store Channels

- [ ] **PyPI (`pipx install llamapkg`):** Register `toastloop/llamapkg` under Trusted Publishing on `pypi.org` and set GitHub Actions variable `ENABLE_PYPI_PUBLISH=true`.
- [ ] **Flathub:** Submit `packaging/flatpak/io.github.toastloop.LlamaPkg.yml` (pointing to a release tarball + SHA-256) so LlamaPkg appears in Steam Deck Discover and GNOME Software.
- [ ] **AUR (`llamapkg` / `llamapkg-bin`):** Publish `packaging/arch/PKGBUILD` and/or `packaging/arch/PKGBUILD-bin` with updated `sha256sums` and `.SRCINFO`.
- [ ] **Homebrew Tap:** Publish `packaging/homebrew/llamapkg.rb` into a `toastloop/homebrew-tap` repo for Bazzite / Universal Blue / Linuxbrew users.

---

## Ideas & Polish

- [ ] Optional paid code-signing certificates for Windows (`.exe`) and macOS (`.dmg` notarization) if user adoption grows.
- [ ] Keep `docs/content/` and the GitHub Wiki in sync automatically via CI.
