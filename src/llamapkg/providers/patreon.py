# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Patreon provider: URL tracking, RSS/Atom & API v2 update checks, and browser handoff."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import time
from typing import Any
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request
import xml.etree.ElementTree as ET

from llamapkg.archives import normalize_slug
from llamapkg.config import PatreonConfig, mask_secret
from llamapkg.models import ModRecord
from llamapkg.net import safe_xml_fromstring, validate_http_url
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

BODY_SNIPPET_LIMIT = 600
_POST_ID_TAIL_RE = re.compile(r"(\d+)$")
_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)\s*$")
_VERSION_TOKEN_RE = re.compile(
    r"(?:^|[\s._-])(v?\d+(?:[._-]\d+){1,3}(?:[a-z])?|\d{4}[._-]\d{2}[._-]\d{2})(?:$|[\s._-])",
    re.IGNORECASE,
)
_TRAILING_SINGLE_TOKEN_RE = re.compile(
    r"[\s._-]+(?:v?\d+|public|early[\s._-]?access|release|update|hotfix|patch)$",
    re.IGNORECASE,
)


def _strip_trailing_version_tokens(stem: str) -> str:
    """Linear-time removal of trailing version/release tokens (avoids ReDoS backtracking)."""
    cur = stem
    while True:
        nxt = _TRAILING_SINGLE_TOKEN_RE.sub("", cur, count=1)
        if nxt == cur:
            return cur
        cur = nxt


def _is_patreon_url(value: str) -> bool:
    """Return True only when `value` parses to patreon.com or a subdomain of patreon.com."""
    candidate = value.strip()
    if not candidate:
        return False
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    host = (urllib_parse.urlparse(candidate).hostname or "").lower()
    return host == "patreon.com" or host.endswith(".patreon.com")


@dataclass(slots=True)
class PatreonTarget:
    """Parsed Patreon creator or post URL."""

    kind: str  # "creator" | "post" | "user"
    source_id: str
    url: str
    creator: str | None = None
    post_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PatreonPost:
    """A release post parsed from a Patreon RSS/Atom feed or API v2 campaign."""

    post_id: str
    title: str
    url: str
    published_at: str | None = None
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_patreon_url(raw_url: str) -> PatreonTarget:
    """Validate and parse a Patreon creator, user, or post URL."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("Patreon URL cannot be empty.")
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urllib_parse.urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Invalid Patreon URL scheme in {raw_url!r}; expected http or https.")

    host = (parsed.hostname or "").lower()
    if not (host == "patreon.com" or host.endswith(".patreon.com")):
        raise ValueError(
            f"URL {raw_url!r} does not point to patreon.com. "
            "Use a Patreon creator or post URL (e.g. https://www.patreon.com/<creator>)."
        )

    parts = [p for p in parsed.path.split("/") if p]
    query = urllib_parse.parse_qs(parsed.query)

    # https://www.patreon.com/posts/<slug>-<id> or /posts/<id>
    if len(parts) >= 2 and parts[0].lower() == "posts":
        slug_part = parts[1]
        m = _POST_ID_TAIL_RE.search(slug_part)
        post_id = m.group(1) if m else slug_part
        canonical = f"https://www.patreon.com/posts/{slug_part}"
        return PatreonTarget(
            kind="post",
            source_id=f"post:{post_id}",
            url=canonical,
            post_id=post_id,
        )

    # https://www.patreon.com/c/<creator>[/posts] or /cw/<creator>
    if len(parts) >= 2 and parts[0].lower() in {"c", "cw"}:
        creator = parts[1]
        canonical = f"https://www.patreon.com/c/{creator}"
        return PatreonTarget(
            kind="creator",
            source_id=creator.lower(),
            url=canonical,
            creator=creator,
        )

    # https://www.patreon.com/user?u=12345
    if parts and parts[0].lower() == "user" and query.get("u"):
        uid = query["u"][0]
        canonical = f"https://www.patreon.com/user?u={uid}"
        return PatreonTarget(
            kind="user",
            source_id=f"user:{uid}",
            url=canonical,
            creator=f"user-{uid}",
        )

    # https://www.patreon.com/<creator>[/posts|/home|/collections]
    if parts:
        creator = parts[0]
        canonical = f"https://www.patreon.com/{creator}"
        return PatreonTarget(
            kind="creator",
            source_id=creator.lower(),
            url=canonical,
            creator=creator,
        )

    raise ValueError(f"Could not extract a Patreon creator or post from URL: {raw_url!r}")


def derive_file_pattern(archive_name: str, slug: str) -> str:
    """Derive a default case-insensitive Downloads glob from a mod archive filename."""
    stem = archive_name
    for ext in (".ts4script", ".package", ".zip", ".7z", ".rar"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    stem = _COPY_SUFFIX_RE.sub("", stem).strip()
    base = _strip_trailing_version_tokens(stem).strip(" ._-")
    if len(base) < 3:
        base = slug.replace("-", "*")
    # Collapse separators to wildcards so minor creator naming changes still match.
    tokens = [t for t in re.split(r"[\s._-]+", base.lower()) if t]
    if not tokens:
        return f"*{slug.lower()}*"
    return "*" + "*".join(tokens) + "*"


def infer_version_from_filename(filename: str) -> str | None:
    """Extract a clean version token from a Patreon archive filename when present."""
    stem = Path(filename).stem
    stem = _COPY_SUFFIX_RE.sub("", stem)
    matches = _VERSION_TOKEN_RE.findall(stem)
    if not matches:
        return None
    return matches[-1].replace("_", ".")


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _strip_ns(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def parse_feed_xml(xml_text: str) -> list[PatreonPost]:
    """Parse an RSS 2.0 or Atom XML feed into normalized PatreonPost entries."""
    try:
        root = safe_xml_fromstring(xml_text)
    except (ET.ParseError, ValueError) as exc:
        raise ProviderError(f"Invalid RSS/Atom feed XML: {exc}") from exc

    posts: list[PatreonPost] = []
    root_name = _strip_ns(root.tag)

    if root_name == "rss" or root_name == "rdf":
        for item in root.iter():
            if _strip_ns(item.tag) != "item":
                continue
            title = _child_text(item, "title")
            link = _child_text(item, "link")
            guid = _child_text(item, "guid") or link or title
            pub = _child_text(item, "pubdate", "date") or None
            desc = _child_text(item, "description", "encoded")
            if not (title or link):
                continue
            post_id = _extract_post_id(guid, link)
            posts.append(
                PatreonPost(
                    post_id=post_id,
                    title=title or post_id,
                    url=link or guid,
                    published_at=pub,
                    summary=desc[:4000],
                )
            )
    elif root_name == "feed":
        for entry in root:
            if _strip_ns(entry.tag) != "entry":
                continue
            title = _child_text(entry, "title")
            entry_id = _child_text(entry, "id")
            pub = _child_text(entry, "updated", "published") or None
            summary = _child_text(entry, "summary", "content")
            link = ""
            for child in entry:
                if _strip_ns(child.tag) == "link":
                    href = child.attrib.get("href", "").strip()
                    rel = child.attrib.get("rel", "alternate").lower()
                    if href and (not link or rel == "alternate"):
                        link = href
            if not (title or link):
                continue
            post_id = _extract_post_id(entry_id or link, link)
            posts.append(
                PatreonPost(
                    post_id=post_id,
                    title=title or post_id,
                    url=link or entry_id,
                    published_at=pub,
                    summary=summary[:4000],
                )
            )
    else:
        raise ProviderError(f"Unrecognized XML feed root element: <{root.tag}>")

    return posts


def _extract_post_id(guid: str, link: str) -> str:
    for candidate in (link, guid):
        if "/posts/" in candidate:
            tail = candidate.rstrip("/").split("/")[-1]
            m = _POST_ID_TAIL_RE.search(tail)
            if m:
                return m.group(1)
    return guid.strip() or link.strip()


def _matches_post_filter(post: PatreonPost, post_filter: str | None) -> bool:
    if not post_filter or not post_filter.strip():
        return True
    haystack = f"{post.title} {post.summary}".lower()
    tokens = [tok for tok in post_filter.lower().split() if tok]
    return all(tok in haystack for tok in tokens)


def _is_cloudflare_block(status_code: int, headers: dict[str, str], body_snippet: str) -> bool:
    if status_code not in {403, 503}:
        return False
    lower_headers = {k.lower(): v for k, v in headers.items()}
    server = lower_headers.get("server", "").lower()
    cf_mitigated = lower_headers.get("cf-mitigated", "")
    content_type = lower_headers.get("content-type", "").lower()
    body_lower = body_snippet.lower()
    return (
        "cloudflare" in server
        or bool(cf_mitigated)
        or ("html" in content_type and ("cloudflare" in body_lower or "just a moment" in body_lower))
    )


class PatreonProvider(ModProvider):
    """Patreon mod tracking provider (URL bookmarks, RSS/Atom feeds, optional API v2, browser handoff)."""

    name = "patreon"
    supports_search = False
    supports_direct_download = False

    def __init__(self, config: PatreonConfig) -> None:
        self.config = config

    def _build_api_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": self.config.user_agent,
        }
        if self.config.access_token:
            headers["Authorization"] = f"Bearer {self.config.access_token}"
        return headers

    def _sanitize_headers(self, headers: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in headers.items():
            if k.lower() == "authorization":
                token = v.removeprefix("Bearer ").strip()
                out[k] = f"Bearer {mask_secret(token) or '<empty>'}"
            else:
                out[k] = v
        return out

    def _fetch_raw(
        self,
        url: str,
        *,
        headers: dict[str, str],
    ) -> tuple[str, ApiDiagnostic]:
        validate_http_url(url)
        safe_req_headers = self._sanitize_headers(headers)
        req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            url, headers=headers, method="GET"
        )
        started = time.monotonic()
        try:
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=self.config.timeout_seconds
            ) as resp:
                elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                body = resp.read().decode("utf-8", errors="replace")
                resp_headers = dict(resp.headers.items())
                status = int(getattr(resp, "status", resp.getcode()))
                reason = getattr(resp, "reason", "OK")
                diag = ApiDiagnostic(
                    provider=self.name,
                    ok=True,
                    method="GET",
                    endpoint=url,
                    status_code=status,
                    reason=reason,
                    latency_ms=elapsed_ms,
                    request_headers=safe_req_headers,
                    response_headers=resp_headers,
                    body_snippet=body[:BODY_SNIPPET_LIMIT],
                    diagnosis=f"HTTP {status} {reason}",
                )
                return body, diag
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
                diagnosis = (
                    f"HTTP {exc.code} blocked by Cloudflare/anti-bot protection on {url}."
                )
                hint = (
                    "LlamaPkg does not bypass anti-bot challenges; use `llamapkg update --open` "
                    "to check/download directly in your browser."
                )
            elif exc.code == 401:
                diagnosis = "HTTP 401 Unauthorized: Patreon rejected the OAuth2 access token."
                hint = "Check PATREON_ACCESS_TOKEN or `llamapkg config set patreon.access_token <TOKEN>`."
            elif exc.code == 403:
                diagnosis = "HTTP 403 Forbidden from Patreon (missing scope or unauthorized campaign)."
                hint = "Verify token scopes or open the creator's Patreon page directly with `--open`."
            elif exc.code == 404:
                diagnosis = "HTTP 404 Not Found: feed or Patreon endpoint does not exist."
                hint = "Verify the feed_url or campaign_id stored on this mod."
            else:
                diagnosis = f"HTTP {exc.code} {exc.reason} from {url}."
                hint = "Inspect response headers and body snippet above."

            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=url,
                status_code=int(exc.code),
                reason=str(exc.reason),
                latency_ms=elapsed_ms,
                request_headers=safe_req_headers,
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
                method="GET",
                endpoint=url,
                latency_ms=elapsed_ms,
                request_headers=safe_req_headers,
                diagnosis=f"Network error contacting {url}: {exc.reason}",
                hint="Check internet connectivity, DNS, or feed/base URL.",
                error=str(exc.reason),
            )
            raise ProviderError(diag.diagnosis, diagnostic=diag) from exc

    def check_api(self) -> ApiDiagnostic:
        """Check Patreon OAuth2 API v2 if a token is set, or report browser-handoff/RSS readiness."""
        endpoint = f"{self.config.base_url.rstrip('/')}/api/oauth2/v2/identity?fields%5Buser%5D=full_name,vanity"
        if not self.config.access_token:
            return ApiDiagnostic(
                provider=self.name,
                ok=True,
                method="GET",
                endpoint=endpoint,
                diagnosis=(
                    "Patreon provider ready in browser-handoff + RSS mode "
                    "(no OAuth2 access token configured)."
                ),
                hint=(
                    "Track Patreon mods with `llamapkg add <zip> --patreon-url <URL> [--feed-url <RSS>]`, "
                    "or optionally configure PATREON_ACCESS_TOKEN for official API v2 campaign checks."
                ),
            )

        try:
            body, diag = self._fetch_raw(endpoint, headers=self._build_api_headers())
            payload = json.loads(body) if body else {}
            attrs = (
                payload.get("data", {}).get("attributes", {})
                if isinstance(payload, dict)
                else {}
            )
            who = attrs.get("full_name") or attrs.get("vanity")
            if who:
                diag.diagnosis = f"HTTP {diag.status_code} {diag.reason} — authenticated as {who}."
            return diag
        except json.JSONDecodeError as exc:
            return ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=endpoint,
                diagnosis=f"Patreon API returned non-JSON response: {exc}",
                hint="Check patreon.base_url or proxy interception.",
            )
        except ProviderError as exc:
            if exc.diagnostic is not None:
                return exc.diagnostic
            raise

    def fetch_feed_posts(self, feed_url: str) -> list[PatreonPost]:
        """Fetch and parse an RSS/Atom feed for creator release updates."""
        headers = {
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
            "User-Agent": self.config.user_agent,
        }
        xml_body, _ = self._fetch_raw(feed_url, headers=headers)
        return parse_feed_xml(xml_body)

    def fetch_campaign_posts(self, campaign_id: str, *, limit: int = 20) -> list[PatreonPost]:
        """Fetch posts from a Patreon campaign using official Patreon API v2."""
        if not self.config.access_token:
            raise ProviderError(
                "Patreon API v2 campaign check requires PATREON_ACCESS_TOKEN "
                "or `llamapkg config set patreon.access_token <TOKEN>`."
            )
        url = (
            f"{self.config.base_url.rstrip('/')}/api/oauth2/v2/campaigns/"
            f"{urllib_parse.quote(str(campaign_id))}/posts"
            f"?fields%5Bpost%5D=title,published_at,url,is_public&page%5Bcount%5D={max(1, min(limit, 50))}"
        )
        body, diag = self._fetch_raw(url, headers=self._build_api_headers())
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Invalid JSON from Patreon API: {exc}", diagnostic=diag) from exc

        posts: list[PatreonPost] = []
        for item in payload.get("data") or []:
            if not isinstance(item, dict):
                continue
            attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            post_id = str(item.get("id") or "")
            raw_url = str(attrs.get("url") or "")
            if raw_url.startswith("/"):
                raw_url = f"{self.config.base_url.rstrip('/')}{raw_url}"
            posts.append(
                PatreonPost(
                    post_id=post_id,
                    title=str(attrs.get("title") or f"Post {post_id}"),
                    url=raw_url or f"https://www.patreon.com/posts/{post_id}",
                    published_at=attrs.get("published_at"),
                    summary=str(attrs.get("content") or attrs.get("teaser_text") or "")[:4000],
                )
            )
        posts.sort(key=lambda p: p.published_at or "", reverse=True)
        return posts

    def search(self, query: str, *, limit: int = 10) -> list[RemoteMod]:
        raise ProviderError(
            "Patreon does not offer a public third-party mod search API. "
            "Track a Patreon mod by URL using `llamapkg add <archive> --patreon-url <URL>`."
        )

    def get_mod(self, mod_id: str) -> RemoteMod:
        target = parse_patreon_url(mod_id) if _is_patreon_url(mod_id) else PatreonTarget(
            kind="creator",
            source_id=normalize_slug(mod_id),
            url=f"https://www.patreon.com/{mod_id.lstrip('@')}",
            creator=mod_id.lstrip("@"),
        )
        return RemoteMod(
            provider=self.name,
            mod_id=target.source_id,
            slug=normalize_slug(target.creator or target.source_id),
            name=target.creator or target.source_id,
            website_url=target.url,
            allow_distribution=False,
        )

    def list_files(self, mod_id: str, *, limit: int = 10) -> list[RemoteFile]:
        return []

    def check_update(self, installed: ModRecord) -> UpdateCheckResult:
        meta = installed.source_meta or {}
        feed_url = meta.get("feed_url")
        campaign_id = meta.get("campaign_id")
        post_filter = meta.get("post_filter")
        file_pattern = meta.get("file_pattern") or f"*{installed.slug}*"
        page_url = installed.source_url or (
            f"https://www.patreon.com/{installed.source_id}" if installed.source_id else None
        )

        posts: list[PatreonPost] = []
        source_used: str | None = None
        if isinstance(feed_url, str) and feed_url.strip():
            posts = self.fetch_feed_posts(feed_url.strip())
            source_used = "RSS/Atom feed"
        elif isinstance(campaign_id, str) and campaign_id.strip() and self.config.access_token:
            posts = self.fetch_campaign_posts(campaign_id.strip())
            source_used = "Patreon API v2"

        if source_used is not None:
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
                    note=f"No posts found in {source_used}{filter_note}.",
                )
            latest_post = matching[0]
            update_available = str(installed.source_file_id or "") != str(latest_post.post_id)
            latest_remote = RemoteFile(
                file_id=latest_post.post_id,
                display_name=latest_post.title,
                file_name=str(file_pattern),
                file_date=latest_post.published_at,
                download_url=None,
                is_available=True,
            )
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id or "",
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=update_available,
                latest_file=latest_remote,
                manual_download_url=latest_post.url or page_url,
                requires_manual_download=True,
                note=(
                    f"Newer Patreon post via {source_used}: {latest_post.title!r}. "
                    "Use `llamapkg update --open` to open in your browser and import from ~/Downloads."
                    if update_available
                    else f"Up to date with {source_used}."
                ),
                changelog=clean_changelog_text(latest_post.summary),
            )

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
                "Tracked by Patreon URL (no --feed-url configured). "
                f"Run `llamapkg update {installed.slug} --open` to open Patreon and watch ~/Downloads."
            ),
        )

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

    def download_file(
        self,
        mod_id: str,
        *,
        file_id: str | None = None,
        dest_dir: Path,
    ) -> DownloadResult:
        mod = self.get_mod(mod_id)
        remote_file = RemoteFile(
            file_id=file_id or "",
            display_name=mod.name,
            file_name=f"*{mod.slug}*",
        )
        raise ManualDownloadRequiredError(
            f"Patreon downloads require your browser ({mod.website_url}). "
            "Use `--open` to launch the creator page and auto-import from ~/Downloads.",
            mod=mod,
            file=remote_file,
            file_page_url=mod.website_url,
        )
