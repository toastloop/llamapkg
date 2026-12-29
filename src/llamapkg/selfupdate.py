# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Opt-in GitHub Releases self-update checker for LlamaPkg (Stable and Nightly channels)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request

from llamapkg import __version__
from llamapkg.config import DEFAULT_USER_AGENT, AppPaths
from llamapkg.net import validate_http_url

DEFAULT_RELEASES_API_URL = "https://api.github.com/repos/toastloop/llamapkg/releases"
DEFAULT_CACHE_TTL_SECONDS = 12 * 3600
VALID_UPDATE_CHANNELS = ("stable", "nightly")

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-.+].*)?$")


@dataclass(slots=True)
class AppUpdateInfo:
    """Result of checking GitHub Releases for a newer version of LlamaPkg."""

    current_version: str
    channel: str  # "stable" | "nightly"
    update_available: bool
    latest_version: str | None = None
    tag_name: str | None = None
    release_url: str | None = None
    published_at: str | None = None
    release_notes: str | None = None
    checked_at: str | None = None
    from_cache: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_semver_tuple(raw: str | None) -> tuple[int, int, int] | None:
    """Parse a SemVer string like 'v0.3.1' or '0.4.0' into `(major, minor, patch)`."""
    if not raw:
        return None
    m = _SEMVER_RE.match(raw.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: str | None, current: str = __version__) -> bool:
    """Return True if `latest` represents a strictly newer SemVer than `current`."""
    lat_t = parse_semver_tuple(latest)
    cur_t = parse_semver_tuple(current)
    if lat_t is None or cur_t is None:
        return False
    return lat_t > cur_t


def self_update_cache_file(paths: AppPaths) -> Path:
    return paths.cache_dir / "self_update_cache.json"


def _load_cache(paths: AppPaths, channel: str, max_age_seconds: int) -> AppUpdateInfo | None:
    target = self_update_cache_file(paths)
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("channel") != channel:
            return None
        checked_at = str(raw.get("checked_at") or "")
        if not checked_at:
            return None
        dt = datetime.fromisoformat(checked_at)
        age = (datetime.now(UTC) - dt).total_seconds()
        if age > max_age_seconds:
            return None
        return AppUpdateInfo(
            current_version=__version__,
            channel=channel,
            update_available=is_newer_version(raw.get("latest_version"), __version__)
            if channel == "stable"
            else bool(raw.get("update_available", False)),
            latest_version=raw.get("latest_version"),
            tag_name=raw.get("tag_name"),
            release_url=raw.get("release_url"),
            published_at=raw.get("published_at"),
            release_notes=raw.get("release_notes"),
            checked_at=checked_at,
            from_cache=True,
            error=None,
        )
    except Exception:
        return None


def _save_cache(paths: AppPaths, info: AppUpdateInfo) -> None:
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    target = self_update_cache_file(paths)
    fd, tmp_name = tempfile.mkstemp(prefix=".selfupdate-", suffix=".json", dir=paths.cache_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(info.to_dict(), fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _select_release_for_channel(
    releases: list[dict[str, Any]],
    channel: str,
) -> dict[str, Any] | None:
    non_draft = [r for r in releases if isinstance(r, dict) and not r.get("draft")]
    if channel == "nightly":
        # Prefer rolling 'nightly' tag or newest prerelease, falling back to latest release.
        for rel in non_draft:
            if str(rel.get("tag_name") or "").lower() == "nightly":
                return rel
        for rel in non_draft:
            if rel.get("prerelease"):
                return rel
        return non_draft[0] if non_draft else None

    # Stable channel: skip prereleases and rolling 'nightly' tag, choose highest SemVer.
    best: tuple[tuple[int, int, int], dict[str, Any]] | None = None
    for rel in non_draft:
        tag = str(rel.get("tag_name") or "").strip()
        if rel.get("prerelease") or tag.lower() == "nightly":
            continue
        parsed = parse_semver_tuple(tag)
        if parsed is None:
            continue
        if best is None or parsed > best[0]:
            best = (parsed, rel)
    return best[1] if best is not None else None


def check_for_app_update(
    paths: AppPaths,
    *,
    channel: str = "stable",
    current_version: str = __version__,
    api_url: str = DEFAULT_RELEASES_API_URL,
    timeout_seconds: float = 10.0,
    refresh: bool = False,
    cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
) -> AppUpdateInfo:
    """Check GitHub Releases for a newer LlamaPkg release (strictly opt-in / user-triggered)."""
    chan = (channel or "stable").strip().lower()
    if chan not in VALID_UPDATE_CHANNELS:
        chan = "stable"

    if not refresh:
        cached = _load_cache(paths, chan, cache_ttl_seconds)
        if cached is not None:
            return cached

    checked_at = datetime.now(UTC).isoformat()
    try:
        safe_url = validate_http_url(api_url)
    except ValueError as exc:
        return AppUpdateInfo(
            current_version=current_version,
            channel=chan,
            update_available=False,
            checked_at=checked_at,
            error=str(exc),
        )

    req = urllib_request.Request(  # noqa: S310
        safe_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": DEFAULT_USER_AGENT,
        },
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout_seconds) as resp:  # noqa: S310
            raw_bytes = resp.read(2 * 1024 * 1024)
        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (urllib_error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return AppUpdateInfo(
            current_version=current_version,
            channel=chan,
            update_available=False,
            checked_at=checked_at,
            error=f"Could not check GitHub Releases: {exc}",
        )

    releases = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    chosen = _select_release_for_channel(releases, chan)
    if chosen is None:
        return AppUpdateInfo(
            current_version=current_version,
            channel=chan,
            update_available=False,
            checked_at=checked_at,
            error=f"No published {chan} release found.",
        )

    tag = str(chosen.get("tag_name") or "").strip()
    latest_ver = tag.lstrip("vV") if parse_semver_tuple(tag) else tag
    body = str(chosen.get("body") or "").strip()
    snippet = body[:600] + ("..." if len(body) > 600 else "") if body else None
    rel_url = str(chosen.get("html_url") or "").strip() or None
    published_at = str(chosen.get("published_at") or "").strip() or None

    if chan == "nightly":
        # Nightly is newer whenever a nightly prerelease exists with a different tag or version.
        avail = bool(tag and tag.lower() != f"v{current_version}".lower())
    else:
        avail = is_newer_version(latest_ver, current_version)

    info = AppUpdateInfo(
        current_version=current_version,
        channel=chan,
        update_available=avail,
        latest_version=latest_ver or None,
        tag_name=tag or None,
        release_url=rel_url,
        published_at=published_at,
        release_notes=snippet,
        checked_at=checked_at,
        from_cache=False,
        error=None,
    )
    _save_cache(paths, info)
    return info
