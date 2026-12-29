# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Multi-source / alternate mod link helpers (stored in ModRecord.source_meta['alt_links']).

Allows a mod tracked via one primary provider (e.g. CurseForge or local) to keep
secondary links (e.g. Creator Website, Patreon, GitHub, Tumblr, SimFileShare, itch.io)
for one-click access and optional multi-source hotfix update checks.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import urlparse

from llamapkg.config import AppConfig
from llamapkg.models import ModRecord


def _host_matches(host: str, domain: str) -> bool:
    h = host.lower().rstrip(".")
    d = domain.lower()
    return h == d or h.endswith("." + d)


def infer_link_provider(url: str) -> str:
    """Infer a provider/site tag from a validated http(s) URL hostname."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if _host_matches(host, "curseforge.com"):
        return "curseforge"
    if _host_matches(host, "patreon.com"):
        return "patreon"
    if _host_matches(host, "itch.io"):
        return "itch"
    if _host_matches(host, "github.com"):
        return "github"
    if _host_matches(host, "tumblr.com"):
        return "tumblr"
    if _host_matches(host, "simfileshare.net"):
        return "simfileshare"
    if _host_matches(host, "modthesims.info"):
        return "mts"
    if _host_matches(host, "thesimsresource.com"):
        return "tsr"
    return "web"


def default_label_for_url(url: str, provider: str | None = None) -> str:
    """Return a friendly human-readable label for a bare URL."""
    prov = provider or infer_link_provider(url)
    friendly = {
        "curseforge": "CurseForge",
        "patreon": "Patreon",
        "itch": "itch.io",
        "github": "GitHub",
        "tumblr": "Tumblr",
        "simfileshare": "SimFileShare",
        "mts": "Mod The Sims",
        "tsr": "The Sims Resource",
    }
    if prov in friendly:
        return friendly[prov]
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "Creator Site"


def validate_http_url(raw_url: str) -> str:
    """Validate and normalize an http(s) URL, rejecting unsafe schemes."""
    url = raw_url.strip()
    if not url:
        raise ValueError("Alternate link URL cannot be empty.")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(
            f"Invalid alternate link URL {raw_url!r}; must start with http:// or https://."
        )
    return url


def parse_alt_link_spec(raw: str) -> dict[str, str]:
    """Parse either `'Label=https://...'` or a bare `'https://...'` into a normalized link dict."""
    text = raw.strip()
    if not text:
        raise ValueError("Alternate link specification cannot be empty.")

    label: str | None = None
    url_part = text
    # Split on '=' only if there is a non-URL label prefix before 'http://' or 'https://'
    lower = text.lower()
    if not (lower.startswith("http://") or lower.startswith("https://")):
        if "=" in text:
            left, right = text.split("=", 1)
            label = left.strip() or None
            url_part = right.strip()
        elif "|" in text:
            left, right = text.split("|", 1)
            label = left.strip() or None
            url_part = right.strip()

    url = validate_http_url(url_part)
    provider = infer_link_provider(url)
    return {
        "label": label or default_label_for_url(url, provider),
        "provider": provider,
        "url": url,
    }


def normalize_alt_links(raw: Any) -> list[dict[str, str]]:
    """Normalize alt_links from dicts, `Label=URL` strings, or multiline text."""
    if not raw:
        return []

    items: list[Any]
    if isinstance(raw, str):
        items = [line.strip() for line in raw.splitlines() if line.strip()]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []

    result: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in items:
        entry: dict[str, str] | None = None
        if isinstance(item, dict):
            raw_url = str(item.get("url") or "").strip()
            if not raw_url:
                continue
            url = validate_http_url(raw_url)
            provider = str(item.get("provider") or "").strip().lower() or infer_link_provider(url)
            label = str(item.get("label") or "").strip() or default_label_for_url(url, provider)
            entry = {"label": label, "provider": provider, "url": url}
        elif isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            entry = parse_alt_link_spec(text)
        if entry is None:
            continue
        url_key = entry["url"].rstrip("/").lower()
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        result.append(entry)
    return result


def format_alt_links_text(links: list[dict[str, str]]) -> str:
    """Format normalized alt_links as `Label=URL` lines for GUI text editors."""
    return "\n".join(f"{item['label']}={item['url']}" for item in links)


def add_alt_link_to_meta(
    source_meta: dict[str, Any] | None,
    raw_spec: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return a copy of `source_meta` with `raw_spec` added/updated in `alt_links`."""
    meta = dict(source_meta or {})
    existing = normalize_alt_links(meta.get("alt_links"))
    new_entry = parse_alt_link_spec(raw_spec)
    new_key = new_entry["url"].rstrip("/").lower()
    updated_list: list[dict[str, str]] = []
    replaced = False
    for item in existing:
        if item["url"].rstrip("/").lower() == new_key:
            updated_list.append(new_entry)
            replaced = True
        else:
            updated_list.append(item)
    if not replaced:
        updated_list.append(new_entry)
    meta["alt_links"] = updated_list
    return meta, new_entry


def remove_alt_link_from_meta(
    source_meta: dict[str, Any] | None,
    query: str,
) -> tuple[dict[str, Any], dict[str, str] | None]:
    """Remove an alternate link matching 1-based index, label, or URL from `source_meta`."""
    meta = dict(source_meta or {})
    existing = normalize_alt_links(meta.get("alt_links"))
    if not existing:
        return meta, None

    q = query.strip()
    q_low = q.lower()
    removed: dict[str, str] | None = None
    remaining: list[dict[str, str]] = []

    if q.isdigit():
        idx = int(q) - 1
        if 0 <= idx < len(existing):
            removed = existing[idx]
            remaining = [it for i, it in enumerate(existing) if i != idx]
        else:
            remaining = existing
    else:
        for item in existing:
            if removed is None and (
                item["label"].lower() == q_low
                or item["url"].lower() == q_low
                or item["url"].rstrip("/").lower() == q_low.rstrip("/")
                or q_low in item["label"].lower()
                or q_low in item["url"].lower()
            ):
                removed = item
                continue
            remaining.append(item)

    if remaining:
        meta["alt_links"] = remaining
    else:
        meta.pop("alt_links", None)
    return meta, removed


def resolve_alt_link(
    links: list[dict[str, str]],
    query: str | int | None = None,
) -> dict[str, str] | None:
    """Resolve an alternate link by 1-based index, label/URL query, or first link when query is None."""
    if not links:
        return None
    if query is None or (isinstance(query, str) and not query.strip()):
        return links[0]
    if isinstance(query, int):
        idx = query - 1 if query >= 1 else query
        return links[idx] if 0 <= idx < len(links) else None
    q = query.strip()
    if q.isdigit():
        idx = int(q) - 1
        return links[idx] if 0 <= idx < len(links) else None
    q_low = q.lower()
    for item in links:
        if item["label"].lower() == q_low or item["url"].rstrip("/").lower() == q_low.rstrip("/"):
            return item
    for item in links:
        if q_low in item["label"].lower() or q_low in item["url"].lower():
            return item
    return None


def check_alt_links_for_updates(
    mod: ModRecord,
    config: AppConfig,
) -> list[dict[str, Any]]:
    """Optionally probe a mod's alternate links (Patreon/Web) to spot early hotfixes."""
    links = mod.alt_links
    if not links:
        return []

    from llamapkg.providers.itch import ItchProvider, parse_itch_url
    from llamapkg.providers.patreon import PatreonProvider, parse_patreon_url
    from llamapkg.providers.web import WebProvider, parse_web_url

    findings: list[dict[str, Any]] = []
    for link in links:
        url = link["url"]
        prov = link["provider"]
        label = link["label"]
        try:
            if prov == "itch":
                target = parse_itch_url(url)
                virt_mod = replace(
                    mod,
                    source_provider="itch",
                    source_id=target.source_id,
                    source_file_id=target.post_id,
                    source_url=target.url,
                    source_meta={"creator": target.creator, "project": target.project},
                )
                chk = ItchProvider(config.itch).check_update(virt_mod)
                latest_ver = (
                    chk.latest_file.display_name or chk.latest_file.file_name
                    if chk.latest_file
                    else None
                )
                findings.append(
                    {
                        "label": label,
                        "provider": prov,
                        "url": url,
                        "update_available": bool(chk.update_available),
                        "latest_version": latest_ver,
                        "message": chk.note or (latest_ver or "Up to date"),
                    }
                )
            elif prov == "patreon":
                target = parse_patreon_url(url)
                virt_mod = replace(
                    mod,
                    source_provider="patreon",
                    source_id=target.source_id,
                    source_file_id=target.post_id,
                    source_url=target.url,
                    source_meta={"kind": target.kind, "creator": target.creator},
                )
                chk = PatreonProvider(config.patreon).check_update(virt_mod)
                latest_ver = (
                    chk.latest_file.display_name or chk.latest_file.file_name
                    if chk.latest_file
                    else None
                )
                findings.append(
                    {
                        "label": label,
                        "provider": prov,
                        "url": url,
                        "update_available": bool(chk.update_available),
                        "latest_version": latest_ver,
                        "message": chk.note or (latest_ver or "Up to date"),
                    }
                )
            elif prov in {"web", "github", "tumblr", "simfileshare", "mts", "tsr"}:
                target = parse_web_url(url)
                meta: dict[str, Any] = {"host": target.host}
                if target.auto_download_url or target.is_direct_download:
                    meta["download_url"] = target.auto_download_url or target.url
                elif target.auto_manifest_url:
                    meta["manifest_url"] = target.auto_manifest_url
                elif target.auto_feed_url:
                    meta["feed_url"] = target.auto_feed_url
                elif "api.github.com" in target.url.lower() or target.url.lower().endswith(".json"):
                    meta["manifest_url"] = target.url
                elif target.url.lower().endswith((".xml", ".rss", ".atom", "/feed", "/feed/")):
                    meta["feed_url"] = target.url
                virt_mod = replace(
                    mod,
                    source_provider="web",
                    source_id=target.source_id,
                    source_file_id=None,
                    source_url=target.url,
                    source_meta=meta,
                )
                chk = WebProvider(config.web).check_update(virt_mod)
                latest_ver = (
                    chk.latest_file.display_name or chk.latest_file.file_name
                    if chk.latest_file
                    else None
                )
                findings.append(
                    {
                        "label": label,
                        "provider": prov,
                        "url": url,
                        "update_available": bool(chk.update_available),
                        "latest_version": latest_ver,
                        "message": chk.note or (latest_ver or "Up to date"),
                    }
                )
            else:
                findings.append(
                    {
                        "label": label,
                        "provider": prov,
                        "url": url,
                        "update_available": False,
                        "latest_version": None,
                        "message": "Bookmark link (open in browser to inspect).",
                    }
                )
        except Exception as exc:
            findings.append(
                {
                    "label": label,
                    "provider": prov,
                    "url": url,
                    "update_available": False,
                    "latest_version": None,
                    "message": f"Alt-link check note: {exc}",
                }
            )
    return findings
