# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Dedicated itch.io (`itch`) provider for Sims 4 mods & CC hosted on itch.io.

Supports:
  - Zero-auth public tracking via `https://<creator>.itch.io/<project>/data.json` (title,
    author, cover image, game ID) and `/devlog.rss` (new releases & update changelogs).
  - Optional authenticated uploads & direct downloads via itch.io API v1
    (`/api/1/<key>/game/<id>/uploads` and `/api/1/<key>/upload/<id>/download`).
  - Browser handoff (`--open` + `~/Downloads` pattern import) for pay-what-you-want
    and browser-only downloads.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from llamapkg.archives import normalize_slug
from llamapkg.config import ItchConfig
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
    _matches_post_filter,
    parse_feed_xml,
)


@dataclass(slots=True)
class ItchTarget:
    """Normalized itch.io project target parsed from a user URL."""

    creator: str
    project: str
    url: str
    source_id: str
    data_json_url: str
    devlog_rss_url: str
    post_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_itch_hostname(host: str) -> bool:
    h = host.lower().rstrip(".")
    return h == "itch.io" or h.endswith(".itch.io")


def parse_itch_url(raw_url: str) -> ItchTarget:
    """Parse and strictly validate an itch.io project URL (`https://<creator>.itch.io/<project>`)."""
    text = raw_url.strip()
    if not text:
        raise ValueError("itch.io URL cannot be empty.")
    if "://" not in text:
        text = "https://" + text

    parsed = urlparse(text)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"Invalid itch.io URL: {raw_url!r}")

    host = parsed.hostname.lower().rstrip(".")
    if not _is_itch_hostname(host):
        raise ValueError(
            f"URL {raw_url!r} is not an itch.io URL (expected https://<creator>.itch.io/<project>)."
        )

    parts = [p for p in parsed.path.split("/") if p]

    # Standard creator subdomain: https://<creator>.itch.io/<project>[/devlog[/<id>/...]]
    if host != "itch.io" and host != "www.itch.io":
        creator = host[: -len(".itch.io")]
        if not creator or "." in creator:
            raise ValueError(f"Invalid itch.io creator subdomain in URL: {raw_url!r}")
        if not parts:
            raise ValueError(
                f"itch.io URL {raw_url!r} is missing a project slug (expected https://{creator}.itch.io/<project>)."
            )
        project = parts[0]
        post_id: str | None = None
        if len(parts) >= 3 and parts[1].lower() == "devlog" and parts[2].isdigit():
            post_id = parts[2]
    else:
        raise ValueError(
            f"itch.io project URLs must include the creator subdomain, e.g. https://<creator>.itch.io/<project> (got {raw_url!r})."
        )

    canonical_url = f"https://{creator}.itch.io/{project}"
    return ItchTarget(
        creator=creator,
        project=project,
        url=canonical_url,
        source_id=f"{creator}/{project}",
        data_json_url=f"{canonical_url}/data.json",
        devlog_rss_url=f"{canonical_url}/devlog.rss",
        post_id=post_id,
    )


class ItchProvider(ModProvider):
    """itch.io provider supporting public data.json + devlog.rss and optional API v1 uploads."""

    name = "itch"

    def __init__(self, config: ItchConfig) -> None:
        self.config = config

    def _mask_endpoint(self, url: str) -> str:
        key = (self.config.api_key or "").strip()
        if key and key in url:
            return url.replace(key, "<api_key>")
        return url

    def _fetch_raw(
        self,
        url: str,
        *,
        accept: str = "application/json, application/rss+xml, application/xml, */*",
    ) -> tuple[bytes, ApiDiagnostic]:
        validate_http_url(url)
        safe_url = self._mask_endpoint(url)
        req_headers = {
            "Accept": accept,
            "User-Agent": self.config.user_agent,
        }
        req = Request(  # noqa: S310  # validated http(s) via validate_http_url
            url, headers=req_headers, method="GET"
        )
        t0 = time.monotonic()
        try:
            with urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=self.config.timeout_seconds
            ) as resp:
                status = getattr(resp, "status", 200)
                reason = getattr(resp, "reason", "OK")
                raw = resp.read()
                elapsed = round((time.monotonic() - t0) * 1000.0, 1)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                diag = ApiDiagnostic(
                    provider=self.name,
                    ok=200 <= int(status) < 300,
                    method="GET",
                    endpoint=safe_url,
                    status_code=int(status),
                    reason=str(reason),
                    latency_ms=elapsed,
                    request_headers=dict(req_headers),
                    response_headers=resp_headers,
                    body_snippet=raw[:300].decode("utf-8", errors="replace"),
                    diagnosis=f"HTTP {status} {reason}",
                )
                return raw, diag
        except HTTPError as exc:
            elapsed = round((time.monotonic() - t0) * 1000.0, 1)
            body = ""
            try:
                body = exc.read(512).decode("utf-8", errors="replace")
            except Exception:
                pass
            finally:
                exc.close()
            resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            hint = None
            if exc.code in (401, 403):
                hint = (
                    "Check your itch.io API key (`ITCH_API_KEY` or Settings -> itch.io), "
                    "or use zero-auth public tracking + browser handoff."
                )
            elif exc.code == 404:
                hint = "Verify the itch.io project URL exists and is public."
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=safe_url,
                status_code=int(exc.code),
                reason=str(exc.reason),
                latency_ms=elapsed,
                request_headers=dict(req_headers),
                response_headers=resp_headers,
                body_snippet=body[:300],
                diagnosis=f"itch.io returned HTTP {exc.code} {exc.reason}",
                hint=hint,
                error=f"HTTP {exc.code}: {exc.reason}",
            )
            raise ProviderError(
                f"itch.io request failed ({exc.code} {exc.reason}) for {safe_url}",
                diagnostic=diag,
            ) from None
        except URLError as exc:
            elapsed = round((time.monotonic() - t0) * 1000.0, 1)
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=safe_url,
                latency_ms=elapsed,
                request_headers=dict(req_headers),
                diagnosis=f"Network error contacting itch.io: {exc.reason}",
                error=str(exc.reason),
            )
            raise ProviderError(
                f"Network error contacting itch.io ({safe_url}): {exc.reason}",
                diagnostic=diag,
            ) from None

    def check_api(self) -> ApiDiagnostic:
        """Verify optional itch.io API key, or report ready zero-auth public mode."""
        key = (self.config.api_key or "").strip()
        if not key:
            return ApiDiagnostic(
                provider=self.name,
                ok=True,
                method="NONE",
                endpoint=f"{self.config.api_base_url}/<api_key>/me",
                diagnosis=(
                    "itch.io is ready in zero-auth public mode (project data.json, devlog.rss "
                    "changelogs, and browser handoff work without an API key)."
                ),
                hint="Optionally set ITCH_API_KEY (or Settings -> itch.io) to enable direct API upload listings & downloads.",
            )

        url = f"{self.config.api_base_url.rstrip('/')}/{key}/me"
        try:
            raw, diag = self._fetch_raw(url, accept="application/json")
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(payload, dict) and payload.get("errors"):
                errs = ", ".join(str(e) for e in payload["errors"])
                diag.ok = False
                diag.diagnosis = f"itch.io API rejected credentials: {errs}"
                diag.error = errs
                diag.hint = "Generate an itch.io API key at https://itch.io/user/settings/api-keys."
                return diag
            user = payload.get("user") if isinstance(payload, dict) else None
            uname = user.get("username") if isinstance(user, dict) else None
            diag.ok = True
            diag.diagnosis = (
                f"itch.io API key authenticated as @{uname}."
                if uname
                else "itch.io API key authenticated successfully."
            )
            return diag
        except ProviderError as exc:
            if exc.diagnostic is not None:
                return exc.diagnostic
            return ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=self._mask_endpoint(url),
                diagnosis=str(exc),
                error=str(exc),
            )

    def fetch_project_data(self, target: ItchTarget) -> dict[str, Any]:
        """Fetch zero-auth public `<project>/data.json` metadata."""
        raw, _ = self._fetch_raw(target.data_json_url, accept="application/json")
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ProviderError(f"Unexpected non-object JSON from {target.data_json_url}")
        return data

    def fetch_devlog_posts(self, target: ItchTarget, *, feed_url: str | None = None) -> list[PatreonPost]:
        """Fetch and parse the project's public `/devlog.rss` release notes feed."""
        url = (feed_url or "").strip() or target.devlog_rss_url
        raw, _ = self._fetch_raw(url, accept="application/rss+xml, application/xml, text/xml")
        return parse_feed_xml(raw.decode("utf-8", errors="replace"))

    def fetch_game_uploads(self, game_id: str) -> list[RemoteFile]:
        """Fetch uploads for an itch.io game ID using the configured API key."""
        key = (self.config.api_key or "").strip()
        if not key:
            return []
        url = f"{self.config.api_base_url.rstrip('/')}/{key}/game/{game_id}/uploads"
        raw, _ = self._fetch_raw(url, accept="application/json")
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(payload, dict) and payload.get("errors"):
            errs = ", ".join(str(e) for e in payload["errors"])
            raise ProviderError(f"itch.io uploads API error for game {game_id}: {errs}")
        uploads = payload.get("uploads") if isinstance(payload, dict) else []
        if not isinstance(uploads, list):
            return []
        files: list[RemoteFile] = []
        for item in uploads:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("id") or "").strip()
            fname = str(item.get("filename") or "").strip()
            if not uid or not fname:
                continue
            dname = str(item.get("display_name") or "").strip() or fname
            files.append(
                RemoteFile(
                    file_id=uid,
                    display_name=dname,
                    file_name=fname,
                    file_date=str(item.get("updated_at") or item.get("created_at") or "") or None,
                    file_length=int(item["size"]) if item.get("size") is not None else None,
                    download_url=None,
                    md5=str(item.get("md5_hash") or "").strip() or None,
                    is_available=True,
                )
            )
        return files

    def search(self, query: str, *, limit: int = 10) -> list[RemoteMod]:
        del query, limit
        return []

    def get_mod(self, mod_id: str) -> RemoteMod:
        target = parse_itch_url(mod_id if "://" in mod_id else f"https://{mod_id.split('/')[0]}.itch.io/{mod_id.split('/', 1)[1]}")
        data = self.fetch_project_data(target)
        title = str(data.get("title") or target.project)
        authors_raw = data.get("authors") or []
        authors = [
            str(a.get("name") or "").strip()
            for a in authors_raw
            if isinstance(a, dict) and str(a.get("name") or "").strip()
        ] or [target.creator]
        tags = [str(t).strip().lower() for t in (data.get("tags") or []) if str(t).strip()]
        game_id = str(data.get("id") or "")
        files = self.fetch_game_uploads(game_id) if (game_id and self.config.api_key) else []
        return RemoteMod(
            provider=self.name,
            mod_id=target.source_id,
            slug=normalize_slug(target.project),
            name=title,
            summary=f"itch.io project by {', '.join(authors)}",
            authors=authors,
            website_url=target.url,
            allow_distribution=bool(self.config.api_key and files),
            categories=tags,
            latest_files=files,
        )

    def list_files(self, mod_id: str, *, limit: int = 10) -> list[RemoteFile]:
        mod = self.get_mod(mod_id)
        return mod.latest_files[:limit]

    def _target_for_installed(self, installed: ModRecord) -> ItchTarget:
        raw_url = installed.source_url or ""
        if not raw_url and installed.source_id and "/" in installed.source_id:
            creator, project = installed.source_id.split("/", 1)
            raw_url = f"https://{creator}.itch.io/{project}"
        return parse_itch_url(raw_url)

    def check_update(self, installed: ModRecord) -> UpdateCheckResult:
        target = self._target_for_installed(installed)
        meta = dict(installed.source_meta or {})
        post_filter = str(meta.get("post_filter") or "").strip() or None
        custom_feed = str(meta.get("feed_url") or "").strip() or None
        game_id = str(meta.get("game_id") or "").strip() or None

        # Fetch public data.json opportunistically to discover game_id / title / cover
        project_title = installed.name
        if not game_id:
            try:
                pdata = self.fetch_project_data(target)
                if pdata.get("id"):
                    game_id = str(pdata["id"])
                if pdata.get("title"):
                    project_title = str(pdata["title"])
            except Exception:
                pass

        # Fetch public devlog.rss for release notes & zero-auth update detection
        devlog_posts: list[PatreonPost] = []
        try:
            all_posts = self.fetch_devlog_posts(target, feed_url=custom_feed)
            devlog_posts = [p for p in all_posts if _matches_post_filter(p, post_filter)]
        except Exception:
            devlog_posts = []

        latest_changelog: str | None = None
        if devlog_posts:
            top = devlog_posts[0]
            body = clean_changelog_text(top.summary or "")
            header = f"{top.title} ({top.published_at})" if top.published_at else top.title
            latest_changelog = f"{header}\n\n{body}" if body else header

        # Mode 1: Authenticated API uploads check when ITCH_API_KEY + game_id are available
        if (self.config.api_key or "").strip() and game_id:
            try:
                uploads = self.fetch_game_uploads(game_id)
                if uploads:
                    # Prefer Sims 4 archives/packages if multiple uploads exist
                    preferred = [
                        u
                        for u in uploads
                        if u.file_name.lower().endswith((".zip", ".7z", ".rar", ".package", ".ts4script"))
                    ]
                    newest = preferred[0] if preferred else uploads[0]
                    is_newer = (
                        installed.source_file_id is not None
                        and newest.file_id != installed.source_file_id
                    ) or (installed.source_file_id is None)
                    return UpdateCheckResult(
                        slug=installed.slug,
                        provider=self.name,
                        source_id=installed.source_id or target.source_id,
                        installed_version=installed.version,
                        installed_file_id=installed.source_file_id,
                        update_available=is_newer,
                        latest_file=newest,
                        manual_download_url=target.url,
                        requires_manual_download=False,
                        note=f"itch.io API upload: {newest.display_name} (game_id={game_id})",
                        changelog=latest_changelog,
                    )
            except ProviderError:
                # Fall back cleanly to zero-auth devlog.rss check below
                pass

        # Mode 2: Zero-auth public devlog.rss check
        if devlog_posts:
            newest_post = devlog_posts[0]
            rfile = RemoteFile(
                file_id=newest_post.post_id,
                display_name=newest_post.title,
                file_name=newest_post.title,
                file_date=newest_post.published_at,
                download_url=None,
                is_available=True,
            )
            is_newer = (
                installed.source_file_id is None
                or newest_post.post_id != installed.source_file_id
            )
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id or target.source_id,
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=is_newer,
                latest_file=rfile,
                manual_download_url=newest_post.url or target.url,
                requires_manual_download=True,
                note=f"itch.io devlog: {newest_post.title}",
                changelog=latest_changelog,
            )

        # Mode 3: Bookmark-only (no devlog posts and no API key/uploads)
        return UpdateCheckResult(
            slug=installed.slug,
            provider=self.name,
            source_id=installed.source_id or target.source_id,
            installed_version=installed.version,
            installed_file_id=installed.source_file_id,
            update_available=False,
            latest_file=None,
            manual_download_url=target.url,
            requires_manual_download=True,
            note=f"itch.io project '{project_title}' (no devlog RSS entries yet — open page in browser to check files).",
            changelog=None,
        )

    def fetch_changelog(
        self,
        installed: ModRecord,
        *,
        file_id: str | None = None,
    ) -> str | None:
        del file_id
        target = self._target_for_installed(installed)
        meta = dict(installed.source_meta or {})
        post_filter = str(meta.get("post_filter") or "").strip() or None
        custom_feed = str(meta.get("feed_url") or "").strip() or None
        try:
            posts = self.fetch_devlog_posts(target, feed_url=custom_feed)
        except Exception:
            return None
        posts = [p for p in posts if _matches_post_filter(p, post_filter)]
        if not posts:
            return None
        top = posts[0]
        body = clean_changelog_text(top.summary or "")
        header = f"{top.title} ({top.published_at})" if top.published_at else top.title
        return f"{header}\n\n{body}" if body else header

    def download_file(
        self,
        mod: RemoteMod,
        file: RemoteFile,
        dest_dir: Path,
    ) -> DownloadResult:
        """Download via itch.io API v1 upload endpoint when authenticated, else hand off to browser."""
        key = (self.config.api_key or "").strip()
        if not key or not file.file_id.isdigit():
            raise ManualDownloadRequiredError(
                f"itch.io download for '{mod.name}' requires opening the creator's page in your browser "
                "(or configuring ITCH_API_KEY for API-accessible uploads).",
                mod=mod,
                file=file,
                file_page_url=mod.website_url,
            )

        meta_url = f"{self.config.api_base_url.rstrip('/')}/{key}/upload/{file.file_id}/download"
        raw, _ = self._fetch_raw(meta_url, accept="application/json")
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        dl_url = str(payload.get("url") or "").strip() if isinstance(payload, dict) else ""
        if not dl_url:
            raise ManualDownloadRequiredError(
                f"itch.io did not provide a direct download URL for upload {file.file_id}; open the project page in your browser.",
                mod=mod,
                file=file,
                file_page_url=mod.website_url,
            )

        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(file.file_name or f"itch_{file.file_id}.zip").name
        out_path = dest_dir / safe_name

        validate_http_url(dl_url)
        req = Request(  # noqa: S310  # validated http(s) via validate_http_url
            dl_url, headers={"User-Agent": self.config.user_agent}, method="GET"
        )
        try:
            with urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=self.config.timeout_seconds
            ) as resp:
                data = resp.read()
        except HTTPError as exc:
            code = exc.code
            reason = exc.reason
            exc.close()
            raise ProviderError(f"Failed downloading itch.io upload {file.file_id} (HTTP {code} {reason})") from None
        except URLError as exc:
            raise ProviderError(f"Network error downloading itch.io upload {file.file_id}: {exc.reason}") from None

        out_path.write_bytes(data)
        return DownloadResult(
            archive_path=out_path,
            mod=mod,
            file=file,
        )
