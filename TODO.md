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
- [x] **Mod The Sims (`modthesims.info/d/<id>`):** URL parser, public last-updated/changelog metadata tracking, and `--open` browser handoff + `~/Downloads` auto-import (respects Cloudflare & session downloads).
- [x] **The Sims Resource (`thesimsresource.com/downloads/<id>`):** URL bookmarking, item metadata/thumbnail preview, and `--open` browser handoff + `~/Downloads` auto-import (respects wait timers & VIP gates).
- [x] **LoversLab, Google Drive, Dropbox, Mega & MediaFire:** Clean URL bookmarking, filename-pattern `~/Downloads` auto-import, optional direct `?dl=1` for public Dropbox links, and `--open` browser handoff.

---

## Distribution & Store Channels

> See [`packaging/DISTRIBUTION.md`](packaging/DISTRIBUTION.md) for the 1-time external setup checklist. Every versioned tag now automatically generates SHA-256-verified Homebrew, AUR (`PKGBUILD` + `.SRCINFO`), and Flathub manifests plus Sigstore build provenance attestations.

- [x] **PyPI (`pipx install llamapkg`):** Live on [pypi.org/project/llamapkg](https://pypi.org/project/llamapkg/) with automated Trusted Publishing (`ENABLE_PYPI_PUBLISH=true`) + PEP 740 attestations.
- [ ] **Flathub:** AppStream metainfo (`<branding>`, `<screenshots>`) & automated Flathub manifest generator ready — open the 1-time submission PR on `flathub/flathub`.
- [ ] **AUR (`llamapkg`):** AUR-compliant source `PKGBUILD` (with `check()`, `7zip`, `hicolor-icon-theme`) + `.SRCINFO` generator ready — push initial commit to `aur.archlinux.org/llamapkg.git`.
- [x] **Homebrew Tap:** Live at [`toastloop/homebrew-tap`](https://github.com/toastloop/homebrew-tap) (`brew install toastloop/tap/llamapkg`); optionally add `HOMEBREW_TAP_TOKEN` + `ENABLE_HOMEBREW_TAP_PUBLISH=true` for zero-touch release updates.

---

## Ideas & Polish

- [x] **Automated Docs → GitHub Wiki Sync via CI:** `docs/sync_wiki.py` + `sync-wiki` job in `.github/workflows/pages.yml` automatically keep the GitHub Wiki in sync with `docs/content/`.
- [x] **Cryptographic Release Provenance (Free):** Sigstore build provenance attestations (`actions/attest-build-provenance`) signed automatically on every GitHub Release.
- [x] **REUSE Software Compliance (`reuse.software`):** Added `REUSE.toml` (v1), `LICENSES/MIT.txt` + `LICENSES/CC0-1.0.txt`, SPDX copyright/license headers across all Python & shell files, and `fsfe/reuse-action@v6` in CI.
- [ ] Optional paid code-signing certificates for Windows (`.exe`) and macOS (`.dmg` notarization) if user adoption grows.
