# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Custom website (`web`) provider: direct URLs, RSS/Atom feeds, JSON/GitHub manifests, and bookmarks."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import time
from typing import Any
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from llamapkg.archives import ARCHIVE_EXTENSIONS, normalize_slug, sha256_file
from llamapkg.config import WebConfig
from llamapkg.models import ModRecord
from llamapkg.net import validate_http_url
from llamapkg.providers.base import (
    ApiDiagnostic,
    DownloadResult,
    ManualDownloadRequiredError,
    ModProvider,
    ProviderError,
    RemoteFile,
    RemoteMod,
    UpdateCheckResult,
    clean_changelog_text,
)
from llamapkg.providers.patreon import (
    PatreonPost,
    _is_cloudflare_block,
    _matches_post_filter,
    infer_version_from_filename,
    parse_feed_xml,
)

BODY_SNIPPET_LIMIT = 600
DIRECT_MOD_EXTENSIONS = ARCHIVE_EXTENSIONS | {".package", ".ts4script"}

_GITHUB_RESERVED_OWNERS: frozenset[str] = frozenset(
    {
        "about",
        "account",
        "apps",
        "collections",
        "contact",
        "customer-stories",
        "enterprise",
        "events",
        "explore",
        "features",
        "issues",
        "login",
        "marketplace",
        "new",
        "notifications",
        "orgs",
        "pricing",
        "pulls",
        "search",
        "security",
        "settings",
        "signup",
        "sponsors",
        "team",
        "topics",
        "trending",
    }
)

_TUMBLR_RESERVED_SUBDOMAINS: frozenset[str] = frozenset(
    {"www", "api", "assets", "media", "static", "tx", "embed", "help", "support"}
)
_TUMBLR_RESERVED_PATHS: frozenset[str] = frozenset(
    {
        "about",
        "blog",
        "communities",
        "dashboard",
        "explore",
        "help",
        "inbox",
        "likes",
        "login",
        "messaging",
        "policy",
        "privacy",
        "register",
        "search",
        "settings",
        "tagged",
        "terms",
    }
)


def derive_tumblr_rss_url(url: str) -> str | None:
    """Derive a public Tumblr RSS feed URL from `*.tumblr.com` or `tumblr.com/<blog>` URLs.

    Examples:
      https://simblreen.tumblr.com/ -> https://simblreen.tumblr.com/rss
      https://simblreen.tumblr.com/tagged/ts4cc -> https://simblreen.tumblr.com/tagged/ts4cc/rss
      https://www.tumblr.com/simblreen/tagged/hair -> https://simblreen.tumblr.com/tagged/hair/rss
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    parts = [p for p in parsed.path.split("/") if p]

    blog: str | None = None
    tag: str | None = None

    if host in {"tumblr.com", "www.tumblr.com"}:
        if not parts:
            return None
        cand_blog = parts[0].strip()
        if not cand_blog or cand_blog.lower() in _TUMBLR_RESERVED_PATHS:
            return None
        blog = cand_blog
        if len(parts) >= 3 and parts[1].lower() == "tagged":
            tag = parts[2].strip() or None
    elif host.endswith(".tumblr.com"):
        sub = host[: -len(".tumblr.com")]
        if not sub or "." in sub or sub in _TUMBLR_RESERVED_SUBDOMAINS:
            return None
        blog = sub
        if len(parts) >= 2 and parts[0].lower() == "tagged":
            tag = parts[1].strip() or None
    else:
        return None

    if tag:
        return f"https://{blog}.tumblr.com/tagged/{tag}/rss"
    return f"https://{blog}.tumblr.com/rss"


class _PageMetaHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser for OpenGraph title/image/description and modified time."""

    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self._in_title = False
        self.time_values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if t == "title":
            self._in_title = True
        elif t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            val = attr_map.get("content", "").strip()
            if key in {
                "og:title",
                "og:description",
                "og:image",
                "article:modified_time",
                "og:updated_time",
                "last-modified",
                "description",
            } and val and key not in self.meta:
                self.meta[key] = val
        elif t == "time":
            dt = attr_map.get("datetime", "").strip()
            if dt:
                self.time_values.append(dt)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and data.strip():
            self.title_parts.append(data.strip())


def extract_html_page_metadata(html_text: str) -> dict[str, str]:
    """Extract safe public page metadata (title, description, thumbnail, updated_at) from HTML."""
    parser = _PageMetaHTMLParser()
    try:
        parser.feed(html_text[:200_000])
    except Exception:
        return {}
    out: dict[str, str] = {}
    title = parser.meta.get("og:title") or " ".join(parser.title_parts).strip()
    if title:
        out["title"] = title[:200]
    desc = parser.meta.get("og:description") or parser.meta.get("description")
    if desc:
        cleaned = clean_changelog_text(desc, max_chars=400)
        if cleaned:
            out["description"] = cleaned
    img = parser.meta.get("og:image")
    if img and img.lower().startswith(("http://", "https://")):
        out["thumbnail_url"] = img
    updated = (
        parser.meta.get("article:modified_time")
        or parser.meta.get("og:updated_time")
        or parser.meta.get("last-modified")
        or (parser.time_values[0] if parser.time_values else None)
    )
    if updated:
        out["updated_at"] = updated[:64]
    return out


def parse_mts_url(url: str) -> tuple[str, str] | None:
    """Recognize Mod The Sims (`modthesims.info/d/<id>` or `download.php?t=<id>`) URLs.

    Returns `(download_id, canonical_url)` or `None`.
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"modthesims.info", "www.modthesims.info"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "d" and parts[1].isdigit():
        return parts[1], f"https://modthesims.info/d/{parts[1]}/"
    qs = urllib_parse.parse_qs(parsed.query)
    if parts and parts[0].lower() in {"download.php", "showthread.php"}:
        tid = (qs.get("t") or [""])[0].strip()
        if tid.isdigit():
            return tid, f"https://modthesims.info/d/{tid}/"
    return None


def parse_tsr_url(url: str) -> tuple[str, str] | None:
    """Recognize The Sims Resource (`thesimsresource.com/downloads/<id>` or `/id/<id>/`) URLs.

    Returns `(item_id, canonical_url)` or `None`.
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"thesimsresource.com", "www.thesimsresource.com"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    # /downloads/<id>
    if len(parts) >= 2 and parts[0].lower() == "downloads" and parts[1].isdigit():
        return parts[1], f"https://www.thesimsresource.com/downloads/{parts[1]}"
    # /downloads/details/.../id/<id>/ or /artists/.../id/<id>/
    for i, seg in enumerate(parts):
        if seg.lower() == "id" and i + 1 < len(parts) and parts[i + 1].isdigit():
            return parts[i + 1], f"https://www.thesimsresource.com/downloads/{parts[i + 1]}"
    return None


def derive_dropbox_direct_url(url: str) -> tuple[str, str] | None:
    """Recognize Dropbox shared links; convert public file links (`/s/`, `/scl/fi/`) to `dl=1`.

    Returns `("file", direct_dl_url)` or `("folder", clean_url)`, or `None`.
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"dropbox.com", "www.dropbox.com"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if not parts:
        return None
    is_folder = (parts[0].lower() == "sh") or (
        len(parts) >= 2 and parts[0].lower() == "scl" and parts[1].lower() == "fo"
    )
    if is_folder:
        clean = urllib_parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
        return "folder", clean
    is_file = (parts[0].lower() == "s") or (
        len(parts) >= 2 and parts[0].lower() == "scl" and parts[1].lower() == "fi"
    )
    if not is_file:
        return None
    q_pairs = urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [(k, v) for k, v in q_pairs if k.lower() not in {"dl", "raw"}]
    filtered.append(("dl", "1"))
    new_query = urllib_parse.urlencode(filtered)
    direct = urllib_parse.urlunsplit(("https", "www.dropbox.com", parsed.path, new_query, ""))
    return "file", direct


def detect_known_file_host(url: str) -> str | None:
    """Identify known browser-handoff Sims 4 mod/file hosts strictly by parsed hostname."""
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "loverslab.com" or host.endswith(".loverslab.com"):
        return "loverslab"
    if host == "drive.google.com":
        return "google-drive"
    if host in {"mega.nz", "www.mega.nz", "mega.co.nz"}:
        return "mega"
    if host == "mediafire.com" or host.endswith(".mediafire.com"):
        return "mediafire"
    return None


def parse_simfileshare_url(url: str) -> tuple[str, str] | None:
    """Recognize SimFileShare `/download/<id>` and `/folder/<id>` URLs.

    Returns `("download", canonical_url)` or `("folder", canonical_url)`, or `None`.
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"simfileshare.net", "www.simfileshare.net"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() in {"download", "d"} and parts[1].isdigit():
        return "download", f"https://simfileshare.net/download/{parts[1]}/"
    if len(parts) >= 2 and parts[0].lower() == "folder" and parts[1].isdigit():
        return "folder", f"https://simfileshare.net/folder/{parts[1]}/"
    return None


class _FeedLinkHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser to extract <link rel='alternate' type='application/rss+xml'>."""

    def __init__(self) -> None:
        super().__init__()
        self.feed_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        rel_tokens = {tok.lower() for tok in attr_map.get("rel", "").split()}
        ltype = attr_map.get("type", "").lower()
        href = attr_map.get("href", "").strip()
        if (
            "alternate" in rel_tokens
            and href
            and any(t in ltype for t in ("application/rss+xml", "application/atom+xml", "application/xml"))
        ):
            # Ignore WordPress comment feeds when main post feeds exist
            if "/comments/feed" not in href.lower():
                self.feed_hrefs.append(href)


def derive_github_releases_manifest(url: str) -> str | None:
    """Convert a bare GitHub repo or releases URL into the GitHub Releases Latest API URL.

    Examples:
      https://github.com/owner/repo -> https://api.github.com/repos/owner/repo/releases/latest
      https://github.com/owner/repo/releases -> https://api.github.com/repos/owner/repo/releases/latest
    Direct asset downloads (/releases/download/...) and /blob/ or /raw/ URLs return None.
    """
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"github.com", "www.github.com"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1]
    if owner.lower() in _GITHUB_RESERVED_OWNERS:
        return None
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        return None
    # Allow bare repo URLs or /releases, /releases/latest, /releases/tag/<tag>
    if len(parts) == 2:
        return f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    if parts[2].lower() == "releases":
        if len(parts) == 3 or (len(parts) == 4 and parts[3].lower() == "latest"):
            return f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
        if len(parts) >= 4 and parts[3].lower() == "tag":
            return f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    return None


def extract_html_feed_links(html_text: str, base_url: str) -> list[str]:
    """Extract normalized http(s) RSS/Atom feed URLs from HTML <link rel='alternate'> tags."""
    parser = _FeedLinkHTMLParser()
    try:
        parser.feed(html_text[:200_000])
    except Exception:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw_href in parser.feed_hrefs:
        resolved = urllib_parse.urljoin(base_url, raw_href)
        parsed = urllib_parse.urlsplit(resolved)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            continue
        norm = urllib_parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def candidate_wordpress_feed_urls(page_url: str) -> list[str]:
    """Build standard WordPress `/feed/` candidate URLs for a creator webpage."""
    parsed = urllib_parse.urlsplit(page_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return []
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    candidates: list[str] = []
    # Don't append /feed/ onto obvious static files or already-feed URLs
    if path and not path.lower().endswith((".html", ".htm", ".php", ".xml", ".rss", ".atom", ".json")):
        if not path.lower().endswith("/feed"):
            candidates.append(f"{origin}{path}/feed/")
    root_feed = f"{origin}/feed/"
    if root_feed not in candidates:
        candidates.append(root_feed)
    return candidates


@dataclass(slots=True)
class WebTarget:
    """Normalized custom website target."""

    url: str
    host: str
    source_id: str
    is_direct_download: bool = False
    suggested_filename: str | None = None
    auto_manifest_url: str | None = None
    auto_feed_url: str | None = None
    auto_download_url: str | None = None
    site_kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_web_url(raw_url: str) -> WebTarget:
    """Validate and normalize any http(s) custom website or direct download URL."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("Website URL cannot be empty.")
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urllib_parse.urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Invalid URL scheme in {raw_url!r}; expected http or https.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"Invalid URL (missing hostname): {raw_url!r}")

    path_name = Path(urllib_parse.unquote(parsed.path)).name
    is_direct = Path(path_name).suffix.lower() in DIRECT_MOD_EXTENSIONS if path_name else False

    normalized = urllib_parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
    )
    source_id = normalized
    auto_manifest = None if is_direct else derive_github_releases_manifest(normalized)
    auto_feed = None if (is_direct or auto_manifest) else derive_tumblr_rss_url(normalized)
    auto_download: str | None = None
    site_kind: str | None = None

    if auto_manifest:
        site_kind = "github"
    elif auto_feed:
        site_kind = "tumblr"
    else:
        sfs = parse_simfileshare_url(normalized)
        if sfs is not None:
            sfs_kind, sfs_canon = sfs
            if sfs_kind == "download":
                site_kind = "simfileshare-download"
                is_direct = True
                auto_download = sfs_canon
                normalized = sfs_canon
                source_id = sfs_canon
            else:
                site_kind = "simfileshare-folder"
                normalized = sfs_canon
                source_id = sfs_canon
        else:
            mts = parse_mts_url(normalized)
            if mts is not None:
                site_kind = "mts"
                normalized = mts[1]
                source_id = mts[1]
            else:
                tsr = parse_tsr_url(normalized)
                if tsr is not None:
                    site_kind = "tsr"
                    normalized = tsr[1]
                    source_id = tsr[1]
                else:
                    dbx = derive_dropbox_direct_url(normalized)
                    if dbx is not None:
                        dbx_kind, dbx_url = dbx
                        if dbx_kind == "file":
                            site_kind = "dropbox-file"
                            is_direct = True
                            auto_download = dbx_url
                            normalized = dbx_url
                            source_id = dbx_url
                        else:
                            site_kind = "dropbox-folder"
                    else:
                        fh = detect_known_file_host(normalized)
                        if fh is not None:
                            site_kind = fh

    return WebTarget(
        url=normalized,
        host=host,
        source_id=source_id,
        is_direct_download=is_direct,
        suggested_filename=path_name or None,
        auto_manifest_url=auto_manifest,
        auto_feed_url=auto_feed,
        auto_download_url=auto_download,
        site_kind=site_kind,
    )


def _extract_filename_from_cd(header_val: str | None) -> str | None:
    if not header_val:
        return None
    for part in header_val.split(";"):
        piece = part.strip()
        lower = piece.lower()
        if lower.startswith("filename*="):
            val = piece.split("=", 1)[1].strip().strip('"')
            if "''" in val:
                val = val.split("''", 1)[1]
            name = Path(urllib_parse.unquote(val)).name
            if name:
                return name
        elif lower.startswith("filename="):
            val = piece.split("=", 1)[1].strip().strip('"')
            name = Path(val).name
            if name:
                return name
    return None


def _extract_manifest_changelog(payload: Any) -> str | None:
    """Extract optional release notes / changelog text from a GitHub Release or JSON manifest."""
    if not isinstance(payload, dict):
        return None
    for key in ("changelog", "release_notes", "releaseNotes", "body", "notes", "description"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return clean_changelog_text(val)
    return None


def _parse_manifest_payload(payload: Any, fallback_url: str) -> tuple[str, str | None, str | None, str | None]:
    """Parse a creator JSON manifest or GitHub Releases API JSON payload.

    Returns `(version_id, page_url, download_url, expected_sha256)`.
    """
    if not isinstance(payload, dict):
        raise ProviderError("Custom JSON manifest must be a JSON object.")

    # GitHub Releases API shape: {"tag_name": "...", "html_url": "...", "assets": [...]}
    if "tag_name" in payload and ("assets" in payload or "html_url" in payload):
        version = str(payload.get("tag_name") or payload.get("name") or "").strip()
        page_url = str(payload.get("html_url") or fallback_url)
        download_url: str | None = None
        assets = payload.get("assets") or []
        if isinstance(assets, list):
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name") or "")
                dl = asset.get("browser_download_url")
                if dl and Path(name).suffix.lower() in DIRECT_MOD_EXTENSIONS:
                    download_url = str(dl)
                    break
        if not version:
            raise ProviderError("GitHub release JSON did not include a tag_name or name.")
        return version, page_url, download_url, None

    # Generic creator manifest shape:
    # {"version": "2.4.0", "url": "https://...", "download_url": "https://...", "sha256": "..."}
    version = str(
        payload.get("version")
        or payload.get("latest_version")
        or payload.get("tag")
        or payload.get("id")
        or ""
    ).strip()
    if not version:
        raise ProviderError(
            "Custom JSON manifest is missing a 'version' (or 'latest_version'/'tag_name') field."
        )
    page_url = (
        payload.get("page_url")
        or payload.get("url")
        or payload.get("website_url")
        or fallback_url
    )
    download_url = payload.get("download_url") or payload.get("downloadUrl") or None
    expected_sha256 = payload.get("sha256") or None
    return (
        version,
        str(page_url) if page_url else None,
        str(download_url) if download_url else None,
        str(expected_sha256).lower() if expected_sha256 else None,
    )


class WebProvider(ModProvider):
    """Custom website provider supporting direct downloads, RSS/Atom, JSON manifests, and bookmarks."""

    name = "web"
    supports_search = False
    supports_direct_download = True

    def __init__(self, config: WebConfig) -> None:
        self.config = config

    def _headers(self, accept: str = "*/*") -> dict[str, str]:
        return {
            "Accept": accept,
            "User-Agent": self.config.user_agent,
        }

    def _http_request(
        self,
        url: str,
        *,
        method: str = "GET",
        accept: str = "*/*",
        read_body: bool = True,
    ) -> tuple[bytes, dict[str, str], ApiDiagnostic]:
        validate_http_url(url)
        req_headers = self._headers(accept=accept)
        req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            url, headers=req_headers, method=method
        )
        started = time.monotonic()
        try:
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=self.config.timeout_seconds
            ) as resp:
                elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                raw = resp.read() if read_body else b""
                resp_headers = dict(resp.headers.items())
                status = int(getattr(resp, "status", resp.getcode()))
                reason = getattr(resp, "reason", "OK")
                snippet = raw[:BODY_SNIPPET_LIMIT].decode("utf-8", errors="replace") if read_body else None
                diag = ApiDiagnostic(
                    provider=self.name,
                    ok=True,
                    method=method,
                    endpoint=url,
                    status_code=status,
                    reason=reason,
                    latency_ms=elapsed_ms,
                    request_headers=req_headers,
                    response_headers=resp_headers,
                    body_snippet=snippet,
                    diagnosis=f"HTTP {status} {reason}",
                )
                return raw, resp_headers, diag
        except urllib_error.HTTPError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            snippet = err_body[:BODY_SNIPPET_LIMIT]

            if _is_cloudflare_block(exc.code, resp_headers, snippet):
                diagnosis = f"HTTP {exc.code} blocked by Cloudflare/anti-bot protection on {url}."
                hint = (
                    "LlamaPkg does not bypass anti-bot challenges; use `llamapkg update --open` "
                    "to download directly in your browser and import from ~/Downloads."
                )
            else:
                diagnosis = f"HTTP {exc.code} {exc.reason} from {url}."
                hint = "Check the website URL or use `--open` for browser handoff."

            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method=method,
                endpoint=url,
                status_code=int(exc.code),
                reason=str(exc.reason),
                latency_ms=elapsed_ms,
                request_headers=req_headers,
                response_headers=resp_headers,
                body_snippet=snippet or None,
                diagnosis=diagnosis,
                hint=hint,
            )
            raise ProviderError(diagnosis, diagnostic=diag) from exc
        except urllib_error.URLError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method=method,
                endpoint=url,
                latency_ms=elapsed_ms,
                request_headers=req_headers,
                diagnosis=f"Network error contacting {url}: {exc.reason}",
                hint="Check internet connectivity, DNS, TLS certificates, or the target URL.",
                error=str(exc.reason),
            )
            raise ProviderError(diag.diagnosis, diagnostic=diag) from exc

    def discover_feed_url(
        self,
        page_url: str,
        *,
        html_body: str | None = None,
        timeout_seconds: float = 5.0,
    ) -> str | None:
        """Best-effort auto-discovery of an RSS/Atom or WordPress `/feed/` URL on a creator site.

        Never raises on network errors; returns the first validated RSS/Atom feed URL or None.
        """
        target = parse_web_url(page_url)
        if target.auto_feed_url:
            return target.auto_feed_url
        if (
            target.is_direct_download
            or target.auto_manifest_url
            or target.site_kind
            in {
                "simfileshare-folder",
                "mts",
                "tsr",
                "dropbox-folder",
                "loverslab",
                "google-drive",
                "mega",
                "mediafire",
            }
        ):
            return None

        candidates: list[str] = []
        if html_body:
            candidates.extend(extract_html_feed_links(html_body, target.url))
        else:
            # Fetch the page lightly to inspect <link rel="alternate" type="application/rss+xml">
            try:
                validate_http_url(target.url)
                req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
                    target.url,
                    headers=self._headers(accept="text/html, application/xhtml+xml;q=0.9, */*;q=0.1"),
                    method="GET",
                )
                with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                    req, timeout=min(self.config.timeout_seconds, timeout_seconds)
                ) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    body = resp.read(200_000).decode("utf-8", errors="replace")
                    if "xml" in ctype or "rss" in ctype or "atom" in ctype:
                        try:
                            if parse_feed_xml(body):
                                return target.url
                        except Exception:
                            pass
                    if "html" in ctype or "<link" in body.lower():
                        candidates.extend(extract_html_feed_links(body, target.url))
            except Exception:
                pass

        for wp_url in candidate_wordpress_feed_urls(target.url):
            if wp_url not in candidates:
                candidates.append(wp_url)

        for cand in candidates[:3]:
            try:
                validate_http_url(cand)
                req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
                    cand,
                    headers=self._headers(
                        accept="application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9"
                    ),
                    method="GET",
                )
                with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                    req, timeout=min(self.config.timeout_seconds, timeout_seconds)
                ) as resp:
                    raw = resp.read(250_000).decode("utf-8", errors="replace")
                    posts = parse_feed_xml(raw)
                    if posts:
                        return cand
            except Exception:
                continue
        return None

    def fetch_page_metadata(
        self,
        page_url: str,
        *,
        timeout_seconds: float = 5.0,
    ) -> dict[str, str]:
        """Best-effort public HTML metadata fetch for MTS / TSR items.

        Never raises on Cloudflare, wait-timer, or network errors; returns `{}` on failure.
        """
        target = parse_web_url(page_url)
        if target.site_kind not in {"mts", "tsr"}:
            return {}
        try:
            validate_http_url(target.url)
            req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
                target.url,
                headers=self._headers(accept="text/html, application/xhtml+xml;q=0.9, */*;q=0.1"),
                method="GET",
            )
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=min(self.config.timeout_seconds, timeout_seconds)
            ) as resp:
                raw = resp.read(200_000).decode("utf-8", errors="replace")
            return extract_html_page_metadata(raw)
        except Exception:
            return {}

    def probe_url(self, url: str) -> ApiDiagnostic:
        """Probe a custom website, feed, manifest, or direct download URL transparently."""
        target = parse_web_url(url)
        if target.auto_manifest_url:
            try:
                payload = self._fetch_manifest_json(target.auto_manifest_url)
                version, _, m_dl, _ = _parse_manifest_payload(payload, target.auto_manifest_url)
                return ApiDiagnostic(
                    provider=self.name,
                    ok=True,
                    method="GET",
                    endpoint=target.auto_manifest_url,
                    status_code=200,
                    reason="OK",
                    diagnosis=(
                        f"Auto-detected GitHub Releases API: latest release {version}"
                        + (" (direct asset found)" if m_dl else " (release page)")
                    ),
                    hint=f"Linking {target.url} automatically tracks {target.auto_manifest_url}.",
                )
            except ProviderError as exc:
                if exc.diagnostic is not None:
                    return exc.diagnostic
                raise
        try:
            raw, resp_headers, diag = self._http_request(
                target.url,
                method="HEAD" if target.is_direct_download else "GET",
                read_body=not target.is_direct_download,
            )
            lower_h = {k.lower(): v for k, v in resp_headers.items()}
            extras = []
            if lower_h.get("etag"):
                extras.append(f"etag={lower_h['etag']}")
            if lower_h.get("last-modified"):
                extras.append(f"last-modified={lower_h['last-modified']}")
            if lower_h.get("content-type"):
                extras.append(f"content-type={lower_h['content-type'].split(';')[0]}")
            cd_name = _extract_filename_from_cd(lower_h.get("content-disposition"))
            if cd_name:
                extras.append(f"filename={cd_name}")
            if extras:
                diag.diagnosis = f"HTTP {diag.status_code} {diag.reason} ({', '.join(extras)})"
            if target.site_kind == "tumblr" and target.auto_feed_url:
                diag.hint = f"Auto-detected Tumblr RSS feed: {target.auto_feed_url}"
            elif target.site_kind == "simfileshare-download":
                if "text/html" in lower_h.get("content-type", "").lower():
                    diag.hint = (
                        "SimFileShare download returned HTML — use `--open` for browser handoff "
                        "and `import-downloads`."
                    )
                else:
                    diag.hint = (
                        f"SimFileShare direct download ready{f' ({cd_name})' if cd_name else ''} "
                        "(tracks ETag/Content-Disposition with automatic browser fallback)."
                    )
            elif target.site_kind == "simfileshare-folder":
                diag.hint = (
                    "SimFileShare folder detected — use `llamapkg update --open` for browser "
                    "handoff and `import-downloads`."
                )
            elif target.site_kind == "mts":
                html_text = raw.decode("utf-8", errors="replace") if raw else ""
                pmeta = extract_html_page_metadata(html_text)
                title = pmeta.get("title")
                upd = pmeta.get("updated_at")
                extra_info = " · ".join(x for x in (title, f"updated {upd}" if upd else None) if x)
                diag.hint = (
                    f"Mod The Sims download{f' ({extra_info})' if extra_info else ''} — "
                    "tracks public metadata with `--open` browser handoff & `import-downloads`."
                )
            elif target.site_kind == "tsr":
                html_text = raw.decode("utf-8", errors="replace") if raw else ""
                pmeta = extract_html_page_metadata(html_text)
                title = pmeta.get("title")
                thumb = pmeta.get("thumbnail_url")
                diag.hint = (
                    f"The Sims Resource item{f' ({title})' if title else ''}"
                    f"{' [thumbnail available]' if thumb else ''} — respects wait timers & VIP gates via `--open` browser handoff."
                )
            elif target.site_kind == "dropbox-file":
                diag.hint = (
                    f"Dropbox direct file link (`dl=1`){f' ({cd_name})' if cd_name else ''} — "
                    "supports direct download & ETag tracking with browser fallback."
                )
            elif target.site_kind in {"dropbox-folder", "loverslab", "google-drive", "mega", "mediafire"}:
                pretty = {
                    "dropbox-folder": "Dropbox folder",
                    "loverslab": "LoversLab",
                    "google-drive": "Google Drive",
                    "mega": "MEGA",
                    "mediafire": "MediaFire",
                }[target.site_kind]
                diag.hint = (
                    f"{pretty} link recognized — tracked as bookmark with `--open` browser handoff "
                    "and `~/Downloads` pattern auto-import."
                )
            elif not target.is_direct_download:
                html_text = raw.decode("utf-8", errors="replace") if raw else ""
                discovered = self.discover_feed_url(target.url, html_body=html_text)
                if discovered:
                    diag.hint = f"Auto-detected WordPress/RSS feed: {discovered}"
            return diag
        except ProviderError as exc:
            if exc.diagnostic is not None:
                return exc.diagnostic
            raise

    def check_api(self) -> ApiDiagnostic:
        return ApiDiagnostic(
            provider=self.name,
            ok=True,
            method="GET",
            endpoint="(per-mod URL)",
            diagnosis=(
                "Custom website provider ready (supports webpage bookmarks, direct download URLs, "
                "RSS/Atom feeds, and JSON/GitHub manifests)."
            ),
            hint=(
                "Test a specific site with `llamapkg api check web --url https://...`, "
                "or track a mod with `llamapkg add <zip> --url https://...`."
            ),
        )

    def search(self, query: str, *, limit: int = 10) -> list[RemoteMod]:
        raise ProviderError(
            "Custom websites do not have a unified search API. "
            "Use `llamapkg add <archive> --url <URL>` or `llamapkg install <direct_zip_url> --provider web`."
        )

    def get_mod(self, mod_id: str) -> RemoteMod:
        target = parse_web_url(mod_id)
        raw_name = target.suggested_filename or target.host
        return RemoteMod(
            provider=self.name,
            mod_id=target.url,
            slug=normalize_slug(raw_name),
            name=Path(raw_name).stem if target.suggested_filename else target.host,
            website_url=target.url,
            allow_distribution=target.is_direct_download,
        )

    def list_files(self, mod_id: str, *, limit: int = 10) -> list[RemoteFile]:
        return []

    def _head_direct_url(self, download_url: str) -> dict[str, str]:
        try:
            _, headers, _ = self._http_request(download_url, method="HEAD", read_body=False)
            return headers
        except ProviderError as exc:
            if exc.diagnostic and exc.diagnostic.status_code in {405, 501}:
                # Server disallows HEAD; do a lightweight GET headers probe without reading full file.
                validate_http_url(download_url)
                req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
                    download_url,
                    headers={**self._headers(), "Range": "bytes=0-0"},
                    method="GET",
                )
                try:
                    with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                        req, timeout=self.config.timeout_seconds
                    ) as resp:
                        return dict(resp.headers.items())
                except Exception:
                    return {}
            raise

    def fetch_feed_posts(self, feed_url: str) -> list[PatreonPost]:
        raw, _, _ = self._http_request(
            feed_url,
            method="GET",
            accept="application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
            read_body=True,
        )
        return parse_feed_xml(raw.decode("utf-8", errors="replace"))

    def _fetch_manifest_json(self, manifest_url: str) -> Any:
        raw, _, diag = self._http_request(
            manifest_url,
            method="GET",
            accept="application/json, application/vnd.github+json;q=0.9, */*;q=0.1",
            read_body=True,
        )
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"Invalid JSON from manifest URL {manifest_url}: {exc}",
                diagnostic=diag,
            ) from exc

    def fetch_manifest(self, manifest_url: str) -> tuple[str, str | None, str | None, str | None]:
        payload = self._fetch_manifest_json(manifest_url)
        return _parse_manifest_payload(payload, manifest_url)

    def fetch_changelog(
        self,
        installed: ModRecord,
        *,
        file_id: str | None = None,
    ) -> str | None:
        try:
            return self.check_update(installed).changelog
        except ProviderError:
            return None

    def check_update(self, installed: ModRecord) -> UpdateCheckResult:
        meta = installed.source_meta or {}
        manifest_url = meta.get("manifest_url")
        feed_url = meta.get("feed_url")
        download_url = meta.get("download_url")
        post_filter = meta.get("post_filter")
        file_pattern = meta.get("file_pattern") or f"*{installed.slug}*"
        page_url = installed.source_url or installed.source_id

        # Auto-convert bare https://github.com/<owner>/<repo> URLs into GitHub Releases API!
        if not (isinstance(manifest_url, str) and manifest_url.strip()) and page_url:
            auto_gh = derive_github_releases_manifest(page_url)
            if auto_gh:
                manifest_url = auto_gh

        # Auto-derive Tumblr RSS feed or SimFileShare direct download URL for already-linked URLs!
        if not (isinstance(feed_url, str) and feed_url.strip()) and page_url:
            auto_tumblr = derive_tumblr_rss_url(page_url)
            if auto_tumblr:
                feed_url = auto_tumblr
        if not (isinstance(download_url, str) and download_url.strip()) and page_url:
            sfs = parse_simfileshare_url(page_url)
            if sfs is not None and sfs[0] == "download":
                download_url = sfs[1]
            else:
                dbx = derive_dropbox_direct_url(page_url)
                if dbx is not None and dbx[0] == "file":
                    download_url = dbx[1]

        # 1. JSON / GitHub Releases manifest check (strongest structured metadata).
        if isinstance(manifest_url, str) and manifest_url.strip():
            payload = self._fetch_manifest_json(manifest_url.strip())
            version, m_page, m_dl, expected_sha256 = _parse_manifest_payload(
                payload, manifest_url.strip()
            )
            changelog = _extract_manifest_changelog(payload)
            current_marker = installed.source_file_id or installed.version
            update_available = str(current_marker) != str(version)
            remote_file = RemoteFile(
                file_id=version,
                display_name=version,
                file_name=Path(urllib_parse.urlsplit(m_dl).path).name if m_dl else str(file_pattern),
                download_url=m_dl,
                is_available=True,
            )
            note = (
                f"Manifest reports {version}"
                + (f" (expected sha256={expected_sha256[:12]}...)" if expected_sha256 else "")
                if update_available
                else f"Up to date with manifest ({version})."
            )
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id or "",
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=update_available,
                latest_file=remote_file,
                manual_download_url=m_page or page_url,
                requires_manual_download=not bool(m_dl),
                note=note,
                changelog=changelog,
            )

        # 2. RSS / Atom feed check (works for blogs, Tumblr, itch.io, GitHub releases.atom).
        if isinstance(feed_url, str) and feed_url.strip():
            posts = self.fetch_feed_posts(feed_url.strip())
            matching = [p for p in posts if _matches_post_filter(p, post_filter)]
            if not matching:
                filter_note = f" matching filter {post_filter!r}" if post_filter else ""
                return UpdateCheckResult(
                    slug=installed.slug,
                    provider=self.name,
                    source_id=installed.source_id or "",
                    installed_version=installed.version,
                    installed_file_id=installed.source_file_id,
                    update_available=False,
                    manual_download_url=page_url,
                    requires_manual_download=True,
                    note=f"No feed entries found{filter_note}.",
                )
            latest = matching[0]
            update_available = str(installed.source_file_id or "") != str(latest.post_id)
            remote_file = RemoteFile(
                file_id=latest.post_id,
                display_name=latest.title,
                file_name=str(file_pattern),
                file_date=latest.published_at,
                download_url=download_url if isinstance(download_url, str) else None,
            )
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id or "",
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=update_available,
                latest_file=remote_file,
                manual_download_url=latest.url or page_url,
                requires_manual_download=not bool(download_url),
                note=(
                    f"Newer feed post: {latest.title!r}."
                    if update_available
                    else "Up to date with RSS/Atom feed."
                ),
                changelog=clean_changelog_text(latest.summary),
            )

        # 3. Direct archive URL check via HTTP ETag / Last-Modified.
        if isinstance(download_url, str) and download_url.strip():
            headers = self._head_direct_url(download_url.strip())
            lower_h = {k.lower(): v for k, v in headers.items()}
            content_type = lower_h.get("content-type", "").lower()
            if "text/html" in content_type:
                return UpdateCheckResult(
                    slug=installed.slug,
                    provider=self.name,
                    source_id=installed.source_id or "",
                    installed_version=installed.version,
                    installed_file_id=installed.source_file_id,
                    update_available=False,
                    latest_file=RemoteFile(
                        file_id=installed.source_file_id or "",
                        display_name=installed.name,
                        file_name=str(file_pattern),
                        download_url=None,
                    ),
                    manual_download_url=page_url or download_url.strip(),
                    requires_manual_download=True,
                    note=(
                        "Download URL returned an HTML page (browser handoff required). "
                        f"Run `llamapkg update {installed.slug} --open` to download in your browser."
                    ),
                )
            etag = lower_h.get("etag", "").strip()
            last_mod = lower_h.get("last-modified", "").strip()
            content_len = lower_h.get("content-length", "").strip()
            validator = etag or last_mod or (f"len:{content_len}" if content_len else "")
            prev_validator = str(
                meta.get("etag")
                or meta.get("last_modified")
                or installed.source_file_id
                or ""
            )

            update_available = bool(validator) and validator != prev_validator
            fname = (
                _extract_filename_from_cd(lower_h.get("content-disposition"))
                or Path(urllib_parse.urlsplit(download_url).path).name
                or f"{installed.slug}.zip"
            )
            remote_file = RemoteFile(
                file_id=validator or "direct",
                display_name=infer_version_from_filename(fname) or (last_mod or "latest"),
                file_name=fname,
                file_date=last_mod or None,
                file_length=int(content_len) if content_len.isdigit() else None,
                download_url=download_url.strip(),
            )
            note = (
                f"Remote file validator changed ({validator})."
                if update_available
                else (
                    "Direct URL ETag/Last-Modified unchanged."
                    if validator
                    else "Server did not return ETag or Last-Modified; cannot verify changes via HEAD."
                )
            )
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id or "",
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=update_available,
                latest_file=remote_file,
                manual_download_url=page_url or download_url.strip(),
                requires_manual_download=False,
                note=note,
            )

        # 4. MTS / TSR public page metadata check (respects Cloudflare, sessions & wait timers)
        if page_url:
            page_target = parse_web_url(page_url)
            if page_target.site_kind in {"mts", "tsr"}:
                try:
                    raw_html, _, _ = self._http_request(
                        page_target.url,
                        method="GET",
                        accept="text/html, application/xhtml+xml;q=0.9, */*;q=0.1",
                        read_body=True,
                    )
                    pmeta = extract_html_page_metadata(raw_html.decode("utf-8", errors="replace"))
                    upd_marker = pmeta.get("updated_at")
                    title = pmeta.get("title") or installed.name
                    prev_marker = str(meta.get("page_updated_at") or installed.source_file_id or "")
                    update_avail = bool(upd_marker and prev_marker and upd_marker != prev_marker)
                    site_label = "Mod The Sims" if page_target.site_kind == "mts" else "The Sims Resource"
                    note_parts = [f"{site_label}: {title}"]
                    if upd_marker:
                        note_parts.append(f"last updated {upd_marker}")
                    if pmeta.get("thumbnail_url"):
                        note_parts.append(f"thumb={pmeta['thumbnail_url']}")
                    note_parts.append("use --open for browser handoff & import-downloads")
                    return UpdateCheckResult(
                        slug=installed.slug,
                        provider=self.name,
                        source_id=installed.source_id or "",
                        installed_version=installed.version,
                        installed_file_id=installed.source_file_id,
                        update_available=update_avail,
                        latest_file=RemoteFile(
                            file_id=upd_marker or (installed.source_file_id or ""),
                            display_name=title,
                            file_name=str(file_pattern),
                            file_date=upd_marker,
                            download_url=None,
                        ),
                        manual_download_url=page_target.url,
                        requires_manual_download=True,
                        note=" · ".join(note_parts),
                        changelog=pmeta.get("description"),
                    )
                except ProviderError as exc:
                    # Respect Cloudflare / anti-bot / network failures transparently as browser handoff
                    return UpdateCheckResult(
                        slug=installed.slug,
                        provider=self.name,
                        source_id=installed.source_id or "",
                        installed_version=installed.version,
                        installed_file_id=installed.source_file_id,
                        update_available=False,
                        latest_file=RemoteFile(
                            file_id=installed.source_file_id or "",
                            display_name=installed.name,
                            file_name=str(file_pattern),
                            download_url=None,
                        ),
                        manual_download_url=page_target.url,
                        requires_manual_download=True,
                        note=f"{exc} — use `llamapkg update {installed.slug} --open` for browser handoff.",
                    )

        # 5. Webpage bookmark-only tracking.
        return UpdateCheckResult(
            slug=installed.slug,
            provider=self.name,
            source_id=installed.source_id or "",
            installed_version=installed.version,
            installed_file_id=installed.source_file_id,
            update_available=False,
            latest_file=RemoteFile(
                file_id=installed.source_file_id or "",
                display_name=installed.name,
                file_name=str(file_pattern),
                download_url=None,
            ),
            manual_download_url=page_url,
            requires_manual_download=True,
            note=(
                "Tracked by website URL (no --download-url, --feed-url, or --manifest-url). "
                f"Run `llamapkg update {installed.slug} --open` to open the site and watch ~/Downloads."
            ),
        )

    def download_direct_url(
        self,
        download_url: str,
        *,
        dest_dir: Path,
        page_url: str | None = None,
        expected_sha256: str | None = None,
        fallback_slug: str | None = None,
    ) -> tuple[DownloadResult, dict[str, str]]:
        """Download an archive directly from a custom website URL and return HTTP validators."""
        target = parse_web_url(download_url)
        validate_http_url(target.url)
        dest_dir.mkdir(parents=True, exist_ok=True)
        req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            target.url,
            headers=self._headers(),
            method="GET",
        )
        started = time.monotonic()
        try:
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=max(self.config.timeout_seconds, 60.0)
            ) as resp:
                resp_headers = dict(resp.headers.items())
                lower_h = {k.lower(): v for k, v in resp_headers.items()}
                content_type = lower_h.get("content-type", "").lower()
                if "text/html" in content_type:
                    mod = self.get_mod(page_url or target.url)
                    rf = RemoteFile(
                        file_id="",
                        display_name=mod.name,
                        file_name=f"*{mod.slug}*",
                    )
                    raise ManualDownloadRequiredError(
                        f"URL {target.url} returned an HTML webpage instead of a direct archive.",
                        mod=mod,
                        file=rf,
                        file_page_url=page_url or target.url,
                    )

                fname = (
                    _extract_filename_from_cd(lower_h.get("content-disposition"))
                    or target.suggested_filename
                    or f"{fallback_slug or normalize_slug(target.host)}.zip"
                )
                safe_name = Path(fname).name
                dest_path = dest_dir / safe_name
                with dest_path.open("wb") as out:
                    shutil.copyfileobj(resp, out)
        except urllib_error.HTTPError as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
            try:
                snippet = exc.read().decode("utf-8", errors="replace")[:BODY_SNIPPET_LIMIT]
            except Exception:
                snippet = ""
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            if _is_cloudflare_block(exc.code, resp_headers, snippet):
                mod = self.get_mod(page_url or target.url)
                rf = RemoteFile(
                    file_id="",
                    display_name=mod.name,
                    file_name=target.suggested_filename or f"*{mod.slug}*",
                )
                raise ManualDownloadRequiredError(
                    f"Download blocked by Cloudflare/anti-bot protection on {target.url}. "
                    "Use `--open` to download in your browser and import from ~/Downloads.",
                    mod=mod,
                    file=rf,
                    file_page_url=page_url or target.url,
                ) from exc
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=target.url,
                status_code=int(exc.code),
                reason=str(exc.reason),
                latency_ms=elapsed_ms,
                response_headers=resp_headers,
                body_snippet=snippet or None,
                diagnosis=f"Download failed with HTTP {exc.code} {exc.reason}.",
                hint="Verify the download URL or use `--open` for browser handoff.",
            )
            raise ProviderError(diag.diagnosis, diagnostic=diag) from exc
        except urllib_error.URLError as exc:
            raise ProviderError(f"Network error downloading {target.url}: {exc.reason}") from exc

        if expected_sha256:
            actual = sha256_file(dest_path).lower()
            if actual != expected_sha256.lower():
                dest_path.unlink(missing_ok=True)
                raise ProviderError(
                    f"SHA-256 verification failed for {dest_path.name} "
                    f"(expected {expected_sha256.lower()}, got {actual})."
                )

        etag = lower_h.get("etag", "").strip()
        last_mod = lower_h.get("last-modified", "").strip()
        validator = etag or last_mod or sha256_file(dest_path)[:16]
        mod_slug = normalize_slug(fallback_slug or Path(safe_name).stem)
        inferred = infer_version_from_filename(safe_name) or "web"
        mod = RemoteMod(
            provider=self.name,
            mod_id=page_url or target.url,
            slug=mod_slug,
            name=Path(safe_name).stem,
            website_url=page_url or target.url,
            allow_distribution=True,
        )
        remote_file = RemoteFile(
            file_id=validator,
            display_name=inferred,
            file_name=safe_name,
            file_date=last_mod or None,
            file_length=dest_path.stat().st_size,
            download_url=target.url,
        )
        validators: dict[str, str] = {}
        if etag:
            validators["etag"] = etag
        if last_mod:
            validators["last_modified"] = last_mod
        return DownloadResult(archive_path=dest_path, mod=mod, file=remote_file), validators

    def download_file(
        self,
        mod_id: str,
        *,
        file_id: str | None = None,
        dest_dir: Path,
    ) -> DownloadResult:
        target = parse_web_url(mod_id)
        if not target.is_direct_download:
            mod = self.get_mod(target.url)
            rf = RemoteFile(
                file_id=file_id or "",
                display_name=mod.name,
                file_name=f"*{mod.slug}*",
            )
            raise ManualDownloadRequiredError(
                f"{target.url} is a webpage rather than a direct archive URL. "
                "Use `--open` to launch it in your browser and watch ~/Downloads.",
                mod=mod,
                file=rf,
                file_page_url=target.url,
            )
        result, _ = self.download_direct_url(target.url, dest_dir=dest_dir)
        return result
