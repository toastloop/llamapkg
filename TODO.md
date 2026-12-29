# LlamaPkg Roadmap & Ideas

Tracking planned features, provider integrations, and distribution milestones.

---

## Up Next

### Dedicated `itch.io` (`itch`) Provider
- [ ] Add `ItchConfig` (`itch.api_key` / `ITCH_API_KEY`, `chmod 600`) to `config.py` and `ItchProvider` to `src/llamapkg/providers/itch.py` + `registry.py`.
- [ ] Parse `https://<creator>.itch.io/<project>` URLs cleanly (strict hostname validation for `itch.io` / `*.itch.io`).
- [ ] Zero-auth public tracking via `/data.json` (title, author, cover image, game ID) + `/devlog.rss` (new releases & update changelogs).
- [ ] Optional authenticated uploads & direct downloads via itch.io API (`/api/1/<key>/game/<id>/uploads`) with transparent `llamapkg api check itch` diagnostics.
- [ ] Browser handoff (`--open` + `~/Downloads` pattern import) for pay-what-you-want / browser-only Sims 4 downloads.
- [ ] Full frontend support: CLI (`--itch-url`, `api check itch`), Qt6 & GTK4 (Edit/Link dialog, Settings tab, Updates changelog preview), TUI, docs/Wiki, and unit tests (`tests/test_itch.py`).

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
