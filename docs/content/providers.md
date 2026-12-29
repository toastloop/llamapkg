# CurseForge, Patreon, itch.io & Web Tracking

LlamaPkg tracks updates across **CurseForge Core API v1**, **Patreon**, **itch.io**, **GitHub Releases**, **Tumblr**, **SimFileShare**, **Mod The Sims (MTS)**, **The Sims Resource (TSR)**, **Dropbox / File Hosts**, and **standalone creator websites**. Every integration respects creator distribution flags (`allowModDistribution=false`), wait timers, paywalls, and anti-bot protections via transparent browser handoff (`--open` + hash/pattern `~/Downloads` import).

## CurseForge Core API v1

> **Single-quote bcrypt keys:** CurseForge API keys start with `$2a$10$...`. Always wrap your key in **single quotes** in Bash/Zsh so the shell doesn't expand `$2a` or `$10`!

```bash
export CURSEFORGE_API_KEY='$2a$10$...'
# Or persist securely (stored chmod 600 on POSIX):
llamapkg config set curseforge.api_key '$2a$10$...'

# Verify connectivity and inspect full HTTP diagnostics
llamapkg api check
```

### Auto-Match Existing Mods (MurmurHash2)

Compute CurseForge's whitespace-stripped MurmurHash2 fingerprints on existing local or adopted mods and link them automatically:

```bash
llamapkg match-curseforge --dry-run
llamapkg match-curseforge
```

### Search, Install, Preview Changelogs & Update

```bash
llamapkg search "Better BuildBuy"
llamapkg install <mod_id> --open          # Auto-downloads if allowed, or opens browser + watches ~/Downloads
llamapkg update --check-only --changelog  # Preview release notes before updating
llamapkg update --open                    # Apply direct updates & hand off manual downloads
llamapkg import-downloads                 # One-shot hash-verified import from ~/Downloads
```

## Patreon Tracking

Track Patreon mods by creator URL, optional RSS/Atom feed, or optional Patreon OAuth2 v2 token:

```bash
llamapkg add ~/Downloads/Lumpinou_RPO_v2.95.zip --name rpo \
  --patreon-url "https://www.patreon.com/c/lumpinou" \
  --post-filter "RPO"

llamapkg api check patreon
```

## itch.io Tracking

Track Sims 4 mods and CC hosted on itch.io with **zero authentication** via public `/data.json` (title, author, cover, game ID) and `/devlog.rss` (new releases & changelogs), or optionally configure `ITCH_API_KEY` (`chmod 600`) for direct API upload listings and downloads:

```bash
# Zero-auth public tracking + browser handoff
llamapkg add ~/Downloads/CozyMod_v1.2.zip --name cozy-mod \
  --itch-url "https://creator.itch.io/cozy-mod"

# Optional authenticated API key for direct uploads/downloads
export ITCH_API_KEY='your-itch-api-key'
llamapkg config set itch.api_key 'your-itch-api-key'
llamapkg api check itch
```

## Multi-Source / Alternate Links

Attach secondary URLs (such as a creator's own website, Patreon, or docs page) alongside a mod's primary CurseForge or provider link for 1-click access and optional early-hotfix checks:

```bash
llamapkg meta mccc --add-link "Creator Site=https://deaderpool-mccc.com/"
llamapkg meta mccc --add-link "Patreon=https://www.patreon.com/mccc_deaderpool"
llamapkg open-page mccc --alt "Creator Site"
llamapkg update --check-only --check-alt
```

## Custom Websites, GitHub Releases, Tumblr, SimFileShare, MTS, TSR & File Hosts

LlamaPkg's `web` provider automatically recognizes popular Sims 4 hosting sites—no manual API URLs needed:

- **GitHub Repos (`github.com/<owner>/<repo>`):** Automatically tracks the GitHub Releases API, pulling release changelogs and direct `.zip`/`.ts4script` assets.
- **WordPress & Creator Blogs:** Automatically probes `<link rel="alternate">` and `/feed/` RSS endpoints (Deaderpool, LittleMsSam, TwistedMexi, Lot51, etc.).
- **Tumblr (`*.tumblr.com`):** Automatically derives public blog & tag RSS feeds (`/rss`, `/tagged/<tag>/rss`) + `--open` browser handoff.
- **SimFileShare (`simfileshare.net/download/<id>` & `/folder/<id>`):** Inspects `ETag` & `Content-Disposition` for direct updates where allowed, with automatic `--open` browser fallback.
- **Mod The Sims (`modthesims.info/d/<id>`) & The Sims Resource (`thesimsresource.com/downloads/<id>`):** Extracts public page metadata (title, last-updated date, thumbnail preview) and uses respectful `--open` browser handoff + `~/Downloads` auto-import.
- **Dropbox, LoversLab, Google Drive, MEGA & MediaFire:** Rewrites public Dropbox file links to direct `?dl=1` downloads; bookmarks folders and other file hosts with filename-pattern `~/Downloads` auto-import and `--open` browser handoff.

```bash
# Direct archive URL or bare GitHub repo
llamapkg install "https://creator.example/downloads/MyMod_v1.0.zip" --name my-mod
llamapkg add ~/Downloads/MyMod.zip --name my-mod --url "https://github.com/owner/repo"

# Creator website, Tumblr, SimFileShare, MTS, TSR, or Dropbox link
llamapkg add ~/Downloads/McCmdCenter.zip --name mccc \
  --url "https://deaderpool-mccc.com/downloads.html" \
  --file-pattern "*McCmdCenter*"
llamapkg add ~/Downloads/HairCC.package --name hair-cc \
  --url "https://simblreen.tumblr.com/tagged/ts4cc"

# Probe any URL transparently (shows detected feed/API/host, ETag, Cloudflare status)
llamapkg api check web --url "https://modthesims.info/d/654321/"
```

## Transparent API Diagnostics

When a remote request fails, `llamapkg api check` reports the exact HTTP method and endpoint, status code and latency, masked request headers, full response headers (`server`, `cf-ray`, `cf-mitigated`, `retry-after`), body snippet, and a targeted diagnosis (distinguishing Cloudflare/WAF `403` challenges from shell-expanded API keys).

## Desktop Notifications & Background Timers

```bash
# Send native desktop notifications (Linux notify-send, macOS osascript, Windows PowerShell)
llamapkg update --check-only --notify

# Optional Linux systemd --user background timer for daily update & EA patch checks
llamapkg notify install --on-calendar daily
llamapkg notify status
llamapkg notify test
llamapkg notify uninstall
```
