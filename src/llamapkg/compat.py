# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Patch Compatibility Status Checker (Community Broken-Mod Feeds).

Zero-dependency implementation supporting user-configured remote ``http(s)://``
JSON compatibility feeds (such as Scarlet's Realm-style community broken-mod
lists) as well as local ``.json`` files for offline or personal lists.

Results are cached in ``paths.cache_dir / "compat_cache.json"`` so Mod cards,
Doctor, and Patch Day Safe Mode stay instant and 100% offline-safe between
explicit feed refreshes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import fnmatch
import json
from pathlib import Path
import re
import time
from typing import Any, Literal
import urllib.error
import urllib.parse
import urllib.request

from llamapkg.archives import normalize_slug
from llamapkg.config import AppPaths, CompatConfig, normalize_compat_feed_urls
from llamapkg.db import Database
from llamapkg.models import ModRecord
from llamapkg.net import validate_http_url
from llamapkg.providers.base import ApiDiagnostic

CompatStatus = Literal["broken", "needs_update", "updated", "compatible", "unknown"]

COMPAT_CACHE_FILENAME = "compat_cache.json"
MAX_FEED_BYTES = 10 * 1024 * 1024  # 10 MiB safety cap per feed

_STATUS_SYNONYMS: dict[str, CompatStatus] = {
    "broken": "broken",
    "obsolete": "broken",
    "incompatible": "broken",
    "unsupported": "broken",
    "removed": "broken",
    "crash": "broken",
    "crashes": "broken",
    "needs_update": "needs_update",
    "needs-update": "needs_update",
    "needs update": "needs_update",
    "outdated": "needs_update",
    "update_required": "needs_update",
    "update required": "needs_update",
    "update_available": "needs_update",
    "update available": "needs_update",
    "minor_issues": "needs_update",
    "minor issues": "needs_update",
    "has_issues": "needs_update",
    "known_issues": "needs_update",
    "known issues": "needs_update",
    "updated": "updated",
    "fixed": "updated",
    "hotfix": "updated",
    "patched": "updated",
    "compatible": "compatible",
    "cleared": "compatible",
    "working": "compatible",
    "ok": "compatible",
    "fine": "compatible",
    "no_issues": "compatible",
    "no issues": "compatible",
    "unknown": "unknown",
    "untested": "unknown",
    "pending": "unknown",
    "investigating": "unknown",
}

_STATUS_RANK: dict[CompatStatus, int] = {
    "broken": 0,
    "needs_update": 1,
    "updated": 2,
    "compatible": 3,
    "unknown": 4,
}

_VER_NUM_RE = re.compile(r"\d+")


def normalize_compat_status(raw: str | None) -> CompatStatus:
    """Map community feed status strings into canonical LlamaPkg compatibility statuses."""
    if not raw:
        return "unknown"
    cleaned = re.sub(r"\s+", " ", str(raw).strip().lower())
    if cleaned in _STATUS_SYNONYMS:
        return _STATUS_SYNONYMS[cleaned]
    if "broken" in cleaned or "obsolete" in cleaned or "incompat" in cleaned:
        return "broken"
    if "issue" in cleaned or "outdated" in cleaned or "needs" in cleaned:
        return "needs_update"
    if "updat" in cleaned or "fix" in cleaned or "hotfix" in cleaned:
        return "updated"
    if "compat" in cleaned or "clear" in cleaned or "work" in cleaned or "fine" in cleaned:
        return "compatible"
    return "unknown"


def _normalize_url_key(raw_url: str | None) -> str | None:
    if not raw_url or not str(raw_url).strip():
        return None
    parsed = urllib.parse.urlsplit(str(raw_url).strip())
    if not parsed.netloc:
        return None
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/").lower()
    return f"{host}{path}"


def _parse_version_tuple(raw: str | None) -> tuple[int, ...] | None:
    if not raw:
        return None
    nums = [int(tok) for tok in _VER_NUM_RE.findall(str(raw))]
    return tuple(nums) if nums else None


def _is_version_older(installed: str | None, fixed: str | None) -> bool | None:
    """Return True if *installed* is strictly older than *fixed*, False if >=, or None if incomparable."""
    inst_t = _parse_version_tuple(installed)
    fix_t = _parse_version_tuple(fixed)
    if inst_t is None or fix_t is None:
        return None
    max_len = max(len(inst_t), len(fix_t))
    a = inst_t + (0,) * (max_len - len(inst_t))
    b = fix_t + (0,) * (max_len - len(fix_t))
    return a < b


def _as_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [s.strip() for s in val.split(",") if s.strip()]
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    return []


@dataclass(slots=True)
class CompatFeedEntry:
    """A single mod compatibility record parsed from a community status feed."""

    name: str
    status: CompatStatus
    creator: str | None = None
    slugs: list[str] = field(default_factory=list)
    filenames: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    curseforge_ids: list[str] = field(default_factory=list)
    fixed_version: str | None = None
    game_version: str | None = None
    notes: str | None = None
    url: str | None = None
    feed_name: str | None = None
    feed_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "creator": self.creator,
            "slugs": list(self.slugs),
            "filenames": list(self.filenames),
            "urls": list(self.urls),
            "curseforge_ids": list(self.curseforge_ids),
            "fixed_version": self.fixed_version,
            "game_version": self.game_version,
            "notes": self.notes,
            "url": self.url,
            "feed_name": self.feed_name,
            "feed_source": self.feed_source,
        }

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        *,
        feed_name: str | None = None,
        feed_source: str | None = None,
        default_game_version: str | None = None,
    ) -> CompatFeedEntry | None:
        name = str(raw.get("name") or raw.get("mod_name") or raw.get("title") or "").strip()
        slugs = [normalize_slug(s) for s in _as_str_list(raw.get("slugs") or raw.get("slug"))]
        if not name and slugs:
            name = slugs[0]
        if not name:
            return None
        status = normalize_compat_status(
            raw.get("status") or raw.get("compat_status") or raw.get("state")
        )
        creator_raw = raw.get("creator") or raw.get("author")
        creator = str(creator_raw).strip() if creator_raw else None
        filenames = _as_str_list(raw.get("filenames") or raw.get("files") or raw.get("file_patterns"))
        urls = _as_str_list(raw.get("urls"))
        primary_url_raw = raw.get("url") or raw.get("download_url") or raw.get("homepage")
        primary_url = str(primary_url_raw).strip() if primary_url_raw else None
        if primary_url and primary_url not in urls:
            urls.insert(0, primary_url)
        cf_ids = _as_str_list(
            raw.get("curseforge_ids") or raw.get("curseforge_id") or raw.get("cf_id")
        )
        fixed_raw = raw.get("fixed_version") or raw.get("latest_version") or raw.get("version")
        fixed_version = str(fixed_raw).strip() if fixed_raw else None
        gv_raw = raw.get("game_version") or raw.get("patch_version") or default_game_version
        game_version = str(gv_raw).strip() if gv_raw else None
        notes_raw = raw.get("notes") or raw.get("note") or raw.get("details") or raw.get("reason")
        notes = str(notes_raw).strip() if notes_raw else None
        return cls(
            name=name,
            status=status,
            creator=creator,
            slugs=slugs,
            filenames=filenames,
            urls=urls,
            curseforge_ids=cf_ids,
            fixed_version=fixed_version,
            game_version=game_version,
            notes=notes,
            url=primary_url or (urls[0] if urls else None),
            feed_name=str(raw.get("feed_name") or feed_name or "").strip() or None,
            feed_source=str(raw.get("feed_source") or feed_source or "").strip() or None,
        )


@dataclass(slots=True)
class CompatFeedPayload:
    """Parsed compatibility feed bundle containing metadata and mod entries."""

    name: str
    source: str
    game_version: str | None = None
    updated_at: str | None = None
    entries: list[CompatFeedEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "game_version": self.game_version,
            "updated_at": self.updated_at,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass(slots=True)
class CompatMatch:
    """Compatibility verdict matching an installed LlamaPkg mod to a feed entry."""

    mod_slug: str
    mod_name: str
    mod_enabled: bool
    installed_version: str | None
    status: CompatStatus
    feed_status: CompatStatus
    matched_by: str  # "curseforge_id" | "url" | "slug" | "filename" | "name"
    entry_name: str
    creator: str | None = None
    fixed_version: str | None = None
    game_version: str | None = None
    notes: str | None = None
    url: str | None = None
    feed_name: str | None = None
    version_note: str | None = None

    @property
    def badge_label(self) -> str:
        return {
            "broken": "BROKEN",
            "needs_update": "UPDATE",
            "updated": "UPDATED",
            "compatible": "COMPATIBLE",
            "unknown": "UNKNOWN",
        }[self.status]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mod_slug": self.mod_slug,
            "mod_name": self.mod_name,
            "mod_enabled": self.mod_enabled,
            "installed_version": self.installed_version,
            "status": self.status,
            "feed_status": self.feed_status,
            "badge_label": self.badge_label,
            "matched_by": self.matched_by,
            "entry_name": self.entry_name,
            "creator": self.creator,
            "fixed_version": self.fixed_version,
            "game_version": self.game_version,
            "notes": self.notes,
            "url": self.url,
            "feed_name": self.feed_name,
            "version_note": self.version_note,
        }


@dataclass(slots=True)
class CompatReport:
    """Complete compatibility check report across all installed mods."""

    checked_at: str | None
    from_cache: bool
    feed_sources: list[str] = field(default_factory=list)
    feed_game_version: str | None = None
    total_feed_entries: int = 0
    total_installed_mods: int = 0
    matches: list[CompatMatch] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def broken_count(self) -> int:
        return sum(1 for m in self.matches if m.status == "broken")

    @property
    def needs_update_count(self) -> int:
        return sum(1 for m in self.matches if m.status == "needs_update")

    @property
    def updated_count(self) -> int:
        return sum(1 for m in self.matches if m.status == "updated")

    @property
    def compatible_count(self) -> int:
        return sum(1 for m in self.matches if m.status == "compatible")

    @property
    def enabled_broken_slugs(self) -> list[str]:
        return [m.mod_slug for m in self.matches if m.status == "broken" and m.mod_enabled]

    def by_slug(self) -> dict[str, CompatMatch]:
        return {m.mod_slug.lower(): m for m in self.matches}

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked_at": self.checked_at,
            "from_cache": self.from_cache,
            "feed_sources": list(self.feed_sources),
            "feed_game_version": self.feed_game_version,
            "total_feed_entries": self.total_feed_entries,
            "total_installed_mods": self.total_installed_mods,
            "summary": {
                "matched": len(self.matches),
                "broken": self.broken_count,
                "needs_update": self.needs_update_count,
                "updated": self.updated_count,
                "compatible": self.compatible_count,
            },
            "matches": [m.to_dict() for m in self.matches],
            "errors": list(self.errors),
        }


def parse_compat_feed_json(raw_text: str, *, source: str) -> CompatFeedPayload:
    """Parse JSON text from a remote URL or local file into a ``CompatFeedPayload``."""
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in compatibility feed {source!r}: {exc}") from exc

    feed_name = Path(source).name if not source.lower().startswith(("http://", "https://")) else source
    game_version: str | None = None
    updated_at: str | None = None
    raw_entries: list[Any]

    if isinstance(data, list):
        raw_entries = data
    elif isinstance(data, dict):
        if data.get("name") or data.get("title"):
            feed_name = str(data.get("name") or data.get("title")).strip()
        if data.get("game_version") or data.get("patch_version"):
            game_version = str(data.get("game_version") or data.get("patch_version")).strip()
        if data.get("updated_at") or data.get("generated_at"):
            updated_at = str(data.get("updated_at") or data.get("generated_at")).strip()
        candidate = (
            data.get("mods")
            if isinstance(data.get("mods"), list)
            else data.get("entries")
            if isinstance(data.get("entries"), list)
            else data.get("items")
            if isinstance(data.get("items"), list)
            else data.get("records")
            if isinstance(data.get("records"), list)
            else None
        )
        if candidate is None:
            raise ValueError(
                f"Compatibility feed {source!r} JSON object must contain a 'mods' (or 'entries'/'items') list."
            )
        raw_entries = candidate
    else:
        raise ValueError(f"Compatibility feed {source!r} must be a JSON object or array.")

    entries: list[CompatFeedEntry] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        parsed = CompatFeedEntry.from_dict(
            item,
            feed_name=feed_name,
            feed_source=source,
            default_game_version=game_version,
        )
        if parsed is not None:
            entries.append(parsed)

    return CompatFeedPayload(
        name=feed_name,
        source=source,
        game_version=game_version,
        updated_at=updated_at,
        entries=entries,
    )


def _is_remote_source(source: str) -> bool:
    low = source.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def fetch_compat_feed(
    source: str,
    *,
    timeout_seconds: float = 15.0,
    user_agent: str = "LlamaPkg/0.3 (+https://github.com/toastloop/llamapkg)",
) -> CompatFeedPayload:
    """Load a compatibility feed from an ``http(s)://`` URL or a local ``.json`` file."""
    cleaned = source.strip()
    if not cleaned:
        raise ValueError("Compatibility feed URL/path cannot be empty.")

    if _is_remote_source(cleaned):
        validate_http_url(cleaned)
        req = urllib.request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            cleaned,
            headers={
                "Accept": "application/json, text/plain;q=0.8, */*;q=0.1",
                "User-Agent": user_agent,
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=timeout_seconds
            ) as resp:
                raw_bytes = resp.read(MAX_FEED_BYTES + 1)
                if len(raw_bytes) > MAX_FEED_BYTES:
                    raise ValueError(f"Compatibility feed {cleaned!r} exceeds 10 MiB limit.")
                raw_text = raw_bytes.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            reason = exc.reason
            exc.close()
            raise RuntimeError(
                f"Failed to fetch compatibility feed {cleaned!r}: HTTP {status} {reason}"
            ) from None
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Network error fetching compatibility feed {cleaned!r}: {exc.reason}"
            ) from None
        return parse_compat_feed_json(raw_text, source=cleaned)

    path = Path(cleaned).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Local compatibility feed file not found: {path}")
    if path.stat().st_size > MAX_FEED_BYTES:
        raise ValueError(f"Local compatibility feed {path} exceeds 10 MiB limit.")
    raw_text = path.read_text(encoding="utf-8")
    return parse_compat_feed_json(raw_text, source=str(path))


def test_compat_feeds(compat_config: CompatConfig) -> ApiDiagnostic:
    """Validate and fetch configured compatibility feed URL(s) / local JSON path(s)."""
    urls = normalize_compat_feed_urls(compat_config.feed_urls)
    if not urls:
        return ApiDiagnostic(
            provider="compat",
            ok=False,
            method="GET",
            endpoint="(not configured)",
            diagnosis="No Patch Compatibility feed URL or local JSON file is configured.",
            hint="Enter an https://... JSON feed URL or local .json path in Settings → Patch Compatibility Feeds.",
        )

    started = time.monotonic()
    total_entries = 0
    ok_feeds: list[str] = []
    errors: list[str] = []
    for src in urls:
        try:
            payload = fetch_compat_feed(src, timeout_seconds=compat_config.timeout_seconds)
            total_entries += len(payload.entries)
            ok_feeds.append(f"{payload.name} ({len(payload.entries)})")
        except Exception as exc:
            errors.append(str(exc))

    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
    endpoint = urls[0] if len(urls) == 1 else f"{urls[0]} (+{len(urls) - 1} more)"
    if errors and not ok_feeds:
        return ApiDiagnostic(
            provider="compat",
            ok=False,
            method="GET",
            endpoint=endpoint,
            latency_ms=elapsed_ms,
            diagnosis=errors[0],
            hint="Verify the URL returns valid LlamaPkg/community JSON or point to a local .json file.",
        )
    if errors:
        return ApiDiagnostic(
            provider="compat",
            ok=False,
            method="GET",
            endpoint=endpoint,
            status_code=200,
            latency_ms=elapsed_ms,
            diagnosis=f"Loaded {len(ok_feeds)}/{len(urls)} feed(s) ({total_entries} entries); {len(errors)} failed: {errors[0]}",
            hint="Remove or fix failing feed URLs in Settings.",
        )
    return ApiDiagnostic(
        provider="compat",
        ok=True,
        method="GET",
        endpoint=endpoint,
        status_code=200,
        latency_ms=elapsed_ms,
        diagnosis=f"Loaded {len(ok_feeds)} feed(s) with {total_entries} mod entry/entries ({', '.join(ok_feeds)}).",
    )


def compat_cache_path(paths: AppPaths) -> Path:
    return paths.cache_dir / COMPAT_CACHE_FILENAME


def save_compat_cache(
    paths: AppPaths,
    payloads: list[CompatFeedPayload],
    *,
    checked_at: str | None = None,
) -> Path:
    """Persist fetched compatibility feed payloads to ``cache_dir / compat_cache.json``."""
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    stamp = checked_at or datetime.now(UTC).replace(microsecond=0).isoformat()
    doc = {
        "schema_version": 1,
        "checked_at": stamp,
        "feeds": [p.to_dict() for p in payloads],
    }
    target = compat_cache_path(paths)
    target.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return target


def load_compat_cache(paths: AppPaths) -> tuple[str | None, list[CompatFeedPayload]]:
    """Load previously cached compatibility feeds from disk (never raises on missing/corrupt cache)."""
    target = compat_cache_path(paths)
    if not target.is_file():
        return None, []
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, []
    if not isinstance(doc, dict):
        return None, []
    checked_at = str(doc.get("checked_at") or "").strip() or None
    feeds_raw = doc.get("feeds")
    if not isinstance(feeds_raw, list):
        return checked_at, []

    payloads: list[CompatFeedPayload] = []
    for fobj in feeds_raw:
        if not isinstance(fobj, dict):
            continue
        fname = str(fobj.get("name") or fobj.get("source") or "Feed")
        fsrc = str(fobj.get("source") or fname)
        fgv = str(fobj.get("game_version") or "").strip() or None
        fupd = str(fobj.get("updated_at") or "").strip() or None
        entries: list[CompatFeedEntry] = []
        for raw_e in fobj.get("entries") or []:
            if isinstance(raw_e, dict):
                e = CompatFeedEntry.from_dict(
                    raw_e,
                    feed_name=fname,
                    feed_source=fsrc,
                    default_game_version=fgv,
                )
                if e is not None:
                    entries.append(e)
        payloads.append(
            CompatFeedPayload(
                name=fname,
                source=fsrc,
                game_version=fgv,
                updated_at=fupd,
                entries=entries,
            )
        )
    return checked_at, payloads


def _match_mod_to_entry(mod: ModRecord, entry: CompatFeedEntry) -> str | None:
    """Return match strategy name if *mod* corresponds to *entry*, else ``None``."""
    # 1. CurseForge Mod ID (highest confidence)
    cf_id = str(mod.source_meta.get("mod_id") or "").strip()
    if mod.source_provider == "curseforge" and cf_id and cf_id in entry.curseforge_ids:
        return "curseforge_id"

    # 2. Primary URL or Alternate Link URL
    if entry.urls:
        entry_url_keys = {k for u in entry.urls if (k := _normalize_url_key(u))}
        mod_urls: list[str] = []
        for key in ("url", "website_url", "download_url", "manifest_url"):
            val = mod.source_meta.get(key)
            if isinstance(val, str) and val.strip():
                mod_urls.append(val.strip())
        for al in mod.alt_links:
            if al.get("url"):
                mod_urls.append(al["url"])
        for mu in mod_urls:
            mk = _normalize_url_key(mu)
            if mk and mk in entry_url_keys:
                return "url"

    # 3. Exact slug match
    mod_slug_norm = normalize_slug(mod.slug)
    entry_slug_set = set(entry.slugs)
    entry_name_slug = normalize_slug(entry.name)
    if mod_slug_norm and (mod_slug_norm in entry_slug_set or mod_slug_norm == entry_name_slug):
        return "slug"

    # 4. Filename glob match against installed mod files
    if entry.filenames and mod.files:
        mod_basenames = [Path(mf.rel_mods_path).name.lower() for mf in mod.files]
        for pat in entry.filenames:
            pat_low = pat.strip().lower()
            if not pat_low:
                continue
            for bname in mod_basenames:
                if fnmatch.fnmatchcase(bname, pat_low):
                    return "filename"

    # 5. Normalized display name match
    mod_name_slug = normalize_slug(mod.name)
    if mod_name_slug and (mod_name_slug == entry_name_slug or mod_name_slug in entry_slug_set):
        return "name"

    return None


def _evaluate_match(mod: ModRecord, entry: CompatFeedEntry, matched_by: str) -> CompatMatch:
    """Compute effective status (elevating ``updated`` -> ``needs_update`` if installed version is older)."""
    effective: CompatStatus = entry.status
    version_note: str | None = None

    if entry.status == "updated" and entry.fixed_version:
        older = _is_version_older(mod.version, entry.fixed_version)
        if older is True:
            effective = "needs_update"
            version_note = (
                f"Feed reports patch fix v{entry.fixed_version}; installed version is {mod.version}."
            )
        elif older is False:
            effective = "updated"
            version_note = (
                f"Installed version ({mod.version}) meets patch fix v{entry.fixed_version}."
            )
        elif not mod.version:
            effective = "needs_update"
            version_note = (
                f"Feed reports patch fix v{entry.fixed_version}; installed version is unknown — verify you updated."
            )

    return CompatMatch(
        mod_slug=mod.slug,
        mod_name=mod.name,
        mod_enabled=mod.enabled,
        installed_version=mod.version,
        status=effective,
        feed_status=entry.status,
        matched_by=matched_by,
        entry_name=entry.name,
        creator=entry.creator,
        fixed_version=entry.fixed_version,
        game_version=entry.game_version,
        notes=entry.notes,
        url=entry.url,
        feed_name=entry.feed_name,
        version_note=version_note,
    )


def match_mods_against_feeds(
    mods: list[ModRecord],
    payloads: list[CompatFeedPayload],
    *,
    checked_at: str | None = None,
    from_cache: bool = False,
    errors: list[str] | None = None,
) -> CompatReport:
    """Match installed mods against parsed compatibility feeds, keeping the highest-severity verdict per mod."""
    all_entries: list[CompatFeedEntry] = []
    feed_sources: list[str] = []
    feed_gv: str | None = None
    for p in payloads:
        feed_sources.append(p.source)
        if p.game_version and feed_gv is None:
            feed_gv = p.game_version
        all_entries.extend(p.entries)

    matches: list[CompatMatch] = []
    for mod in mods:
        best: CompatMatch | None = None
        for entry in all_entries:
            matched_by = _match_mod_to_entry(mod, entry)
            if matched_by is None:
                continue
            cand = _evaluate_match(mod, entry, matched_by)
            if best is None or _STATUS_RANK[cand.status] < _STATUS_RANK[best.status]:
                best = cand
        if best is not None:
            matches.append(best)

    matches.sort(key=lambda m: (_STATUS_RANK[m.status], not m.mod_enabled, m.mod_slug.lower()))
    return CompatReport(
        checked_at=checked_at,
        from_cache=from_cache,
        feed_sources=feed_sources,
        feed_game_version=feed_gv,
        total_feed_entries=len(all_entries),
        total_installed_mods=len(mods),
        matches=matches,
        errors=list(errors or []),
    )


def check_mod_compatibility(
    db: Database,
    paths: AppPaths,
    compat_config: CompatConfig,
    *,
    feed_urls: list[str] | None = None,
    refresh: bool = True,
) -> CompatReport:
    """Check installed mods against configured (or cached) community compatibility feeds.

    When *refresh* is ``True``, fetches every configured feed URL/path and saves
    successful payloads to ``paths.cache_dir / "compat_cache.json"``.
    When *refresh* is ``False``, evaluates strictly offline against the local cache.
    """
    mods = db.list_mods()
    if not refresh:
        checked_at, cached_payloads = load_compat_cache(paths)
        return match_mods_against_feeds(
            mods,
            cached_payloads,
            checked_at=checked_at,
            from_cache=True,
        )

    sources = normalize_compat_feed_urls(
        feed_urls if feed_urls is not None else compat_config.feed_urls
    )
    if not sources:
        return CompatReport(
            checked_at=None,
            from_cache=False,
            total_installed_mods=len(mods),
            errors=[
                "No compatibility feed configured. Add a feed URL or local JSON path in Settings "
                "or via `llamapkg compat feeds --add <url-or-file>`."
            ],
        )

    payloads: list[CompatFeedPayload] = []
    errors: list[str] = []
    for src in sources:
        try:
            payloads.append(
                fetch_compat_feed(src, timeout_seconds=compat_config.timeout_seconds)
            )
        except Exception as exc:
            errors.append(str(exc))

    stamp = datetime.now(UTC).replace(microsecond=0).isoformat()
    if payloads:
        save_compat_cache(paths, payloads, checked_at=stamp)

    return match_mods_against_feeds(
        mods,
        payloads,
        checked_at=stamp if payloads else None,
        from_cache=False,
        errors=errors,
    )


def load_cached_compat_report(db: Database, paths: AppPaths) -> CompatReport:
    """Fast offline lookup of cached compatibility statuses for all installed mods."""
    checked_at, payloads = load_compat_cache(paths)
    return match_mods_against_feeds(
        db.list_mods(),
        payloads,
        checked_at=checked_at,
        from_cache=True,
    )
