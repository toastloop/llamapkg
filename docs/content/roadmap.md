# Roadmap & Planned Features

LlamaPkg is actively developed. Here is what's planned next—contributions and feedback via [GitHub Issues](https://github.com/toastloop/llamapkg/issues) or [Discussions](https://github.com/toastloop/llamapkg/discussions) are always welcome!

## Mod & CC Hosting Integrations

- **Multi-Source / Alternate Links (Available):** Attach secondary URLs (such as a creator's own website, Patreon, or documentation page) alongside a mod's primary CurseForge/provider link for 1-click access and optional early-hotfix update checks.
- **3-Layer Mod Security Scanner (Available):** Automatically blocks executables, disguised PE/ELF/Mach-O binaries, and malicious `.ts4script` Python AST/bytecode payloads on install, with optional local ClamAV and privacy-first VirusTotal SHA-256 hash lookups.

All remote integrations respect creator paywalls, login walls, distribution flags, and anti-bot protections—using transparent browser handoff (`--open` + hash/pattern `~/Downloads` import) whenever direct downloads aren't permitted.

| Platform | Status | Capabilities |
| :--- | :--- | :--- |
| **CurseForge** | Available | Official Core API v1 search/install/updates, MurmurHash2 fingerprint auto-matching, changelogs, browser handoff |
| **Patreon** | Available | Creator/post URLs, RSS/Atom & optional OAuth2 v2 token, post filters, changelogs, browser handoff |
| **itch.io** | Available | Zero-auth `/data.json` (metadata + cover) & `/devlog.rss` (updates + changelogs), optional `ITCH_API_KEY` official uploads API, pay-what-you-want browser handoff |
| **GitHub Releases & Creator Blogs** | Available | Auto-converts bare `github.com/<owner>/<repo>` URLs into the GitHub Releases API and auto-probes HTML/WordPress `/feed/` RSS endpoints on standalone creator websites |
| **Tumblr (`*.tumblr.com`)** | Available | Auto-derives public blog & tag RSS feeds (`/rss`, `/tagged/<tag>/rss`) for indie CC creator alerts + browser handoff |
| **SimFileShare** | Available | Recognizes `/download/<id>` & `/folder/<id>`, ETag / `Content-Disposition` update detection, direct fetch where allowed + browser handoff fallback |
| **Mod The Sims (MTS)** | Available | `modthesims.info/d/<id>` URL parsing, public last-updated/changelog metadata tracking, and browser handoff + `~/Downloads` auto-import |
| **The Sims Resource (TSR)** | Available | `thesimsresource.com/downloads/<id>` bookmarking, metadata/thumbnail previews, and respectful browser handoff |
| **LoversLab, Google Drive, Dropbox, Mega, MediaFire** | Available | Clean URL bookmarking, filename-pattern `~/Downloads` import, optional direct `?dl=1` for public Dropbox links, and browser handoff |

## Upcoming Distribution & Store Channels

- **Flathub:** Publish LlamaPkg directly to Flathub so Steam Deck (SteamOS) and Bazzite users can install and auto-update from **Discover / GNOME Software**.
- **PyPI (`pipx install llamapkg`):** Automated Trusted Publishing for Python wheels and sdists on every versioned tag.
- **AUR (`llamapkg` & `llamapkg-bin`):** One-command installs for Arch, CachyOS, EndeavourOS, and Manjaro users.
- **Homebrew Tap:** Dedicated `toastloop/homebrew-tap` formula for Bazzite / Universal Blue / Linuxbrew users.

## Ongoing Polish

- Automated synchronization between this documentation site and the GitHub Wiki.
- Code-signed Windows (`.exe`) and notarized macOS (`.dmg`) releases as adoption grows.

> **Have an idea?** Check [TODO.md](https://github.com/toastloop/llamapkg/blob/main/TODO.md) or open a [Feature Request](https://github.com/toastloop/llamapkg/issues/new/choose) on GitHub!
