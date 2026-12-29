# CurseForge, Patreon & Web Tracking

LlamaPkg tracks updates across **CurseForge Core API v1**, **Patreon**, and **custom creator websites / GitHub Releases**, respecting creator distribution flags (`allowModDistribution=false`) and anti-bot protections via a one-command browser handoff (`--open` + hash-verified `~/Downloads` import).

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

## Custom Websites, GitHub Releases & Manifests

Track direct archive URLs (with HTTP ETag/Last-Modified update detection), GitHub Releases, RSS/Atom feeds, JSON manifests, or creator download pages:

```bash
# Direct archive URL or GitHub Release
llamapkg install "https://creator.example/downloads/MyMod_v1.0.zip" --name my-mod

# Creator website bookmark with ~/Downloads filename glob matching
llamapkg add ~/Downloads/McCmdCenter.zip --name mccc \
  --url "https://deaderpool-mccc.com/downloads.html" \
  --file-pattern "*McCmdCenter*"

# Probe any URL transparently (shows ETag, content type, Cloudflare status)
llamapkg api check web --url "https://deaderpool-mccc.com/downloads.html"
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
