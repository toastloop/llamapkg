# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""CurseForge Core API v1 provider for The Sims 4 with transparent HTTP diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import struct
import time
from typing import Any
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from llamapkg.archives import md5_file, sha1_file
from llamapkg.config import CurseForgeConfig, mask_secret
from llamapkg.models import ModRecord
from llamapkg.net import validate_http_url
from llamapkg.providers.base import (
    ApiDiagnostic,
    ArchiveMatch,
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
_CF_WHITESPACE_BYTES = b"\x09\x0a\x0d\x20"
_MURMUR2_M = 0x5BD1E995
_MURMUR2_R = 24
_MURMUR2_SEED = 1
_MURMUR2_MASK = 0xFFFFFFFF


def compute_curseforge_fingerprint_bytes(data: bytes) -> int:
    """Compute CurseForge's canonical 32-bit MurmurHash2 fingerprint (seed=1, whitespace stripped).

    Matches the exact fingerprint algorithm used by CurseForge's `/v1/fingerprints/{gameId}` API:
    strips ASCII whitespace bytes (`0x09`, `0x0A`, `0x0D`, `0x20`) and hashes the remaining bytes
    with 32-bit MurmurHash2 (`m = 0x5bd1e995`, `r = 24`, `seed = 1`).
    """
    filtered = data.translate(None, _CF_WHITESPACE_BYTES)
    length = len(filtered)
    h = (_MURMUR2_SEED ^ length) & _MURMUR2_MASK

    n4 = length & ~3
    view = memoryview(filtered)
    for (k,) in struct.iter_unpack("<I", view[:n4]):
        k = (k * _MURMUR2_M) & _MURMUR2_MASK
        k ^= k >> _MURMUR2_R
        k = (k * _MURMUR2_M) & _MURMUR2_MASK
        h = (h * _MURMUR2_M) & _MURMUR2_MASK
        h ^= k

    rem = length - n4
    if rem == 3:
        h ^= filtered[n4 + 2] << 16
    if rem >= 2:
        h ^= filtered[n4 + 1] << 8
    if rem >= 1:
        h ^= filtered[n4]
        h = (h * _MURMUR2_M) & _MURMUR2_MASK

    h ^= h >> 13
    h = (h * _MURMUR2_M) & _MURMUR2_MASK
    h ^= h >> 15
    return h


def compute_curseforge_fingerprint_file(path: Path) -> int:
    """Compute the CurseForge MurmurHash2 fingerprint of a local file."""
    size = path.stat().st_size
    if size <= 64 * 1024 * 1024:
        return compute_curseforge_fingerprint_bytes(path.read_bytes())

    # Two-pass streaming fallback for very large files (>64 MiB) to keep RAM bounded.
    total_len = 0
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            total_len += len(chunk.translate(None, _CF_WHITESPACE_BYTES))

    h = (_MURMUR2_SEED ^ total_len) & _MURMUR2_MASK
    carry = bytearray()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            filtered = chunk.translate(None, _CF_WHITESPACE_BYTES)
            if not filtered:
                continue
            buf = bytes(carry) + filtered if carry else filtered
            carry.clear()
            n4 = len(buf) & ~3
            view = memoryview(buf)
            for (k,) in struct.iter_unpack("<I", view[:n4]):
                k = (k * _MURMUR2_M) & _MURMUR2_MASK
                k ^= k >> _MURMUR2_R
                k = (k * _MURMUR2_M) & _MURMUR2_MASK
                h = (h * _MURMUR2_M) & _MURMUR2_MASK
                h ^= k
            if n4 < len(buf):
                carry.extend(buf[n4:])

    rem = len(carry)
    if rem == 3:
        h ^= carry[2] << 16
    if rem >= 2:
        h ^= carry[1] << 8
    if rem >= 1:
        h ^= carry[0]
        h = (h * _MURMUR2_M) & _MURMUR2_MASK

    h ^= h >> 13
    h = (h * _MURMUR2_M) & _MURMUR2_MASK
    h ^= h >> 15
    return h


@dataclass(slots=True)
class FingerprintMatch:
    """Exact file fingerprint match returned by CurseForge `/v1/fingerprints/{gameId}`."""

    fingerprint: int
    mod_id: str
    matched_file: RemoteFile
    latest_file: RemoteFile | None = None
    remote_mod: RemoteMod | None = None


def _sanitize_request_headers(headers: dict[str, str]) -> dict[str, str]:
    sanitized: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in {"x-api-key", "authorization"}:
            sanitized[k] = mask_secret(v) or "<empty>"
        else:
            sanitized[k] = v
    return sanitized


def _diagnose_http_failure(
    status_code: int,
    response_headers: dict[str, str],
    body_snippet: str,
    *,
    has_api_key: bool,
) -> tuple[str, str]:
    headers_lower = {k.lower(): v for k, v in response_headers.items()}
    server = headers_lower.get("server", "").lower()
    cf_mitigated = headers_lower.get("cf-mitigated", "")
    cf_ray = headers_lower.get("cf-ray", "")
    content_type = headers_lower.get("content-type", "").lower()
    body_lower = body_snippet.lower()

    if status_code == 403:
        is_cloudflare = (
            "cloudflare" in server
            or bool(cf_mitigated)
            or ("html" in content_type and ("cloudflare" in body_lower or "attention required" in body_lower))
        )
        if not has_api_key:
            return (
                "HTTP 403 Forbidden: no CurseForge API key was sent.",
                "Set CURSEFORGE_API_KEY or run `llamapkg config set curseforge.api_key <KEY>`.",
            )
        if is_cloudflare:
            ray_note = f" (cf-ray: {cf_ray})" if cf_ray else ""
            return (
                f"HTTP 403 Forbidden intercepted by Cloudflare/WAF{ray_note}, not necessarily an invalid API key.",
                "Inspect User-Agent, proxy/VPN IP reputation, or cf-mitigated header in the output above.",
            )
        return (
            "HTTP 403 Forbidden from CurseForge API (rejected key, unauthorized endpoint, or disabled mod distribution).",
            "Verify your CurseForge Eternal API key (watch for shell `$` expansion in bcrypt-style `$2a$10$...` keys — wrap them in single quotes!).",
        )
    if status_code == 401:
        return (
            "HTTP 401 Unauthorized: CurseForge rejected the x-api-key header.",
            "Check that your API key is complete and not mangled by double-quote `$` expansion in bash/zsh.",
        )
    if status_code == 404:
        return (
            "HTTP 404 Not Found: requested game, mod, or file ID does not exist.",
            "Confirm game_id (78062 for The Sims 4) and the target mod/file ID.",
        )
    if status_code == 429:
        retry_after = headers_lower.get("retry-after")
        retry_note = f" Retry-After: {retry_after}s." if retry_after else ""
        return (
            f"HTTP 429 Too Many Requests: CurseForge rate limit reached.{retry_note}",
            "Wait briefly before retrying.",
        )
    if status_code >= 500:
        return (
            f"HTTP {status_code}: CurseForge upstream server error.",
            "This is a server-side failure; retry later.",
        )
    return (
        f"HTTP {status_code}: unexpected API error.",
        "Inspect the exact endpoint, headers, and response snippet above.",
    )


def _parse_remote_file(raw: dict[str, Any]) -> RemoteFile:
    hashes = raw.get("hashes") or []
    sha1: str | None = None
    md5: str | None = None
    for entry in hashes:
        if not isinstance(entry, dict):
            continue
        algo = entry.get("algo")
        val = entry.get("value")
        if algo == 1 and val:
            sha1 = str(val)
        elif algo == 2 and val:
            md5 = str(val)

    return RemoteFile(
        file_id=str(raw.get("id", "")),
        display_name=str(raw.get("displayName") or raw.get("fileName") or ""),
        file_name=str(raw.get("fileName") or ""),
        file_date=raw.get("fileDate"),
        file_length=int(raw["fileLength"]) if raw.get("fileLength") is not None else None,
        download_url=raw.get("downloadUrl") or None,
        sha1=sha1,
        md5=md5,
        game_versions=[str(v) for v in (raw.get("gameVersions") or [])],
        is_available=bool(raw.get("isAvailable", True)),
    )


def _parse_remote_mod(raw: dict[str, Any]) -> RemoteMod:
    authors = [
        str(a.get("name"))
        for a in (raw.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    links = raw.get("links") if isinstance(raw.get("links"), dict) else {}
    latest_files = [
        _parse_remote_file(f)
        for f in (raw.get("latestFiles") or [])
        if isinstance(f, dict)
    ]
    latest_files.sort(key=lambda f: f.file_date or "", reverse=True)
    categories = [
        str(c.get("slug") or c.get("name"))
        for c in (raw.get("categories") or [])
        if isinstance(c, dict) and (c.get("slug") or c.get("name"))
    ]

    return RemoteMod(
        provider="curseforge",
        mod_id=str(raw.get("id", "")),
        slug=str(raw.get("slug") or f"cf-{raw.get('id', '')}"),
        name=str(raw.get("name") or ""),
        summary=str(raw.get("summary") or ""),
        authors=authors,
        website_url=links.get("websiteUrl") or None,
        download_count=(
            int(raw["downloadCount"]) if raw.get("downloadCount") is not None else None
        ),
        date_modified=raw.get("dateModified") or raw.get("dateReleased") or None,
        allow_distribution=bool(raw.get("allowModDistribution", True)),
        categories=categories,
        latest_files=latest_files,
    )


class CurseForgeProvider(ModProvider):
    """CurseForge Core API v1 client for The Sims 4 (game ID 78062)."""

    name = "curseforge"
    supports_search = True
    supports_direct_download = True

    def __init__(self, config: CurseForgeConfig) -> None:
        self.config = config

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": self.config.user_agent,
        }
        if self.config.api_key:
            headers["x-api-key"] = self.config.api_key
        return headers

    def _request_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        method: str = "GET",
        json_body: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], ApiDiagnostic]:
        base = self.config.base_url.rstrip("/")
        url = f"{base}{path}"
        if params:
            query = urllib_parse.urlencode(
                {k: v for k, v in params.items() if v is not None}
            )
            if query:
                url = f"{url}?{query}"

        req_headers = self._build_headers()
        data_bytes: bytes | None = None
        if json_body is not None:
            data_bytes = json.dumps(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        validate_http_url(url)
        safe_req_headers = _sanitize_request_headers(req_headers)
        req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            url, data=data_bytes, headers=req_headers, method=method
        )

        started = time.monotonic()
        try:
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=self.config.timeout_seconds
            ) as resp:
                elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                raw_bytes = resp.read()
                body_text = raw_bytes.decode("utf-8", errors="replace")
                resp_headers = dict(resp.headers.items())
                status = int(getattr(resp, "status", resp.getcode()))
                reason = getattr(resp, "reason", "OK")

                try:
                    payload = json.loads(body_text) if body_text else {}
                except json.JSONDecodeError as exc:
                    diag = ApiDiagnostic(
                        provider=self.name,
                        ok=False,
                        method=method,
                        endpoint=url,
                        status_code=status,
                        reason=reason,
                        latency_ms=elapsed_ms,
                        request_headers=safe_req_headers,
                        response_headers=resp_headers,
                        body_snippet=body_text[:BODY_SNIPPET_LIMIT],
                        diagnosis=f"HTTP {status} returned non-JSON payload ({exc}).",
                        hint="Check base_url or proxy/captive-portal interception.",
                    )
                    raise ProviderError(diag.diagnosis, diagnostic=diag) from exc

                diag = ApiDiagnostic(
                    provider=self.name,
                    ok=True,
                    method=method,
                    endpoint=url,
                    status_code=status,
                    reason=reason,
                    latency_ms=elapsed_ms,
                    request_headers=safe_req_headers,
                    response_headers=resp_headers,
                    body_snippet=body_text[:BODY_SNIPPET_LIMIT],
                    diagnosis=f"HTTP {status} {reason}",
                )
                return payload, diag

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
            diagnosis, hint = _diagnose_http_failure(
                exc.code,
                resp_headers,
                snippet,
                has_api_key=bool(self.config.api_key),
            )
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method=method,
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
                method=method,
                endpoint=url,
                latency_ms=elapsed_ms,
                request_headers=safe_req_headers,
                diagnosis=f"Network error contacting {url}: {exc.reason}",
                hint="Check internet connectivity, DNS, TLS certificates, or curseforge.base_url.",
                error=str(exc.reason),
            )
            raise ProviderError(diag.diagnosis, diagnostic=diag) from exc

    def check_api(self) -> ApiDiagnostic:
        """Probe `/v1/games/{game_id}` and return complete HTTP status, headers, and diagnosis."""
        endpoint_path = f"/v1/games/{self.config.game_id}"
        if not self.config.api_key:
            full_url = f"{self.config.base_url.rstrip('/')}{endpoint_path}"
            return ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=full_url,
                request_headers=_sanitize_request_headers(self._build_headers()),
                diagnosis="CurseForge API key is not configured.",
                hint=(
                    "Export CURSEFORGE_API_KEY='$2a$10$...' (use single quotes!) or run "
                    "`llamapkg config set curseforge.api_key '<KEY>'`."
                ),
            )

        try:
            payload, diag = self._request_json(endpoint_path)
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, dict) and data.get("name"):
                diag.diagnosis = (
                    f"HTTP {diag.status_code} {diag.reason} — authenticated for "
                    f"{data.get('name')} (gameId={data.get('id')}, slug={data.get('slug')})."
                )
            return diag
        except ProviderError as exc:
            if exc.diagnostic is not None:
                return exc.diagnostic
            raise

    def search(self, query: str, *, limit: int = 10) -> list[RemoteMod]:
        payload, _ = self._request_json(
            "/v1/mods/search",
            params={
                "gameId": self.config.game_id,
                "searchFilter": query,
                "pageSize": max(1, min(limit, 50)),
                "sortField": 2,  # Popularity
                "sortOrder": "desc",
            },
        )
        items = payload.get("data") or []
        return [_parse_remote_mod(item) for item in items if isinstance(item, dict)]

    def get_mod(self, mod_id: str) -> RemoteMod:
        payload, _ = self._request_json(f"/v1/mods/{urllib_parse.quote(str(mod_id))}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderError(f"CurseForge returned empty mod payload for ID {mod_id!r}.")
        return _parse_remote_mod(data)

    def get_mods_by_ids(self, mod_ids: list[str]) -> dict[str, RemoteMod]:
        """Batch-fetch CurseForge mod metadata via `POST /v1/mods`."""
        unique_ints: list[int] = []
        seen: set[int] = set()
        for raw_id in mod_ids:
            try:
                val = int(str(raw_id).strip())
            except ValueError:
                continue
            if val > 0 and val not in seen:
                seen.add(val)
                unique_ints.append(val)

        result: dict[str, RemoteMod] = {}
        batch_size = 200
        for i in range(0, len(unique_ints), batch_size):
            batch = unique_ints[i : i + batch_size]
            payload, _ = self._request_json(
                "/v1/mods",
                method="POST",
                json_body={"modIds": batch},
            )
            items = payload.get("data") or []
            for raw in items:
                if isinstance(raw, dict):
                    mod = _parse_remote_mod(raw)
                    if mod.mod_id:
                        result[mod.mod_id] = mod
        return result

    def match_fingerprints(
        self,
        fingerprints: list[int],
        *,
        fetch_mods: bool = True,
    ) -> dict[int, FingerprintMatch]:
        """Look up MurmurHash2 file fingerprints via `POST /v1/fingerprints/{gameId}`."""
        if not self.config.api_key:
            raise ProviderError(
                "CurseForge API key is required for fingerprint auto-matching. "
                "Set CURSEFORGE_API_KEY or configure it in Settings."
            )

        unique_fps: list[int] = []
        seen: set[int] = set()
        for fp in fingerprints:
            ival = int(fp) & _MURMUR2_MASK
            if ival > 0 and ival not in seen:
                seen.add(ival)
                unique_fps.append(ival)

        if not unique_fps:
            return {}

        matches: dict[int, FingerprintMatch] = {}
        batch_size = 500
        for i in range(0, len(unique_fps), batch_size):
            batch = unique_fps[i : i + batch_size]
            payload, _ = self._request_json(
                f"/v1/fingerprints/{self.config.game_id}",
                method="POST",
                json_body={"fingerprints": batch},
            )
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                continue
            for entry in data.get("exactMatches") or []:
                if not isinstance(entry, dict):
                    continue
                raw_file = entry.get("file")
                if not isinstance(raw_file, dict):
                    continue
                fp_raw = raw_file.get("fileFingerprint")
                if fp_raw is None:
                    continue
                fp_int = int(fp_raw) & _MURMUR2_MASK
                mod_id = str(entry.get("id") or raw_file.get("modId") or "")
                if not mod_id:
                    continue
                matched_file = _parse_remote_file(raw_file)
                latest_files = [
                    _parse_remote_file(lf)
                    for lf in (entry.get("latestFiles") or [])
                    if isinstance(lf, dict)
                ]
                latest_files.sort(key=lambda f: f.file_date or "", reverse=True)
                avail = [f for f in latest_files if f.is_available]
                latest = avail[0] if avail else (latest_files[0] if latest_files else None)
                matches[fp_int] = FingerprintMatch(
                    fingerprint=fp_int,
                    mod_id=mod_id,
                    matched_file=matched_file,
                    latest_file=latest,
                )

        if fetch_mods and matches:
            mod_ids = sorted({m.mod_id for m in matches.values()})
            remote_mods = self.get_mods_by_ids(mod_ids)
            for m in matches.values():
                m.remote_mod = remote_mods.get(m.mod_id)

        return matches

    def list_files(self, mod_id: str, *, limit: int = 10) -> list[RemoteFile]:
        payload, _ = self._request_json(
            f"/v1/mods/{urllib_parse.quote(str(mod_id))}/files",
            params={"pageSize": max(1, min(limit, 50))},
        )
        items = payload.get("data") or []
        files = [_parse_remote_file(item) for item in items if isinstance(item, dict)]
        files.sort(key=lambda f: f.file_date or "", reverse=True)
        return files

    def file_page_url(self, mod: RemoteMod, target_file: RemoteFile | None = None) -> str | None:
        """Return the official CurseForge file webpage URL for browser handoff."""
        if not mod.website_url:
            return None
        base = mod.website_url.rstrip("/")
        if target_file is not None and target_file.file_id:
            return f"{base}/files/{target_file.file_id}"
        return base

    def resolve_mod_and_file(
        self,
        mod_id: str,
        *,
        file_id: str | None = None,
        limit: int = 25,
    ) -> tuple[RemoteMod, RemoteFile]:
        """Fetch mod metadata and pick the requested (or latest available) file."""
        mod = self.get_mod(mod_id)
        files = self.list_files(mod_id, limit=limit)
        if not files:
            raise ProviderError(
                f"No files available on CurseForge for mod {mod.name!r} ({mod_id})."
            )
        if file_id is not None:
            for item in files:
                if item.file_id == str(file_id):
                    return mod, item
            raise ProviderError(
                f"File ID {file_id!r} not found in recent files for mod {mod.name!r} ({mod_id})."
            )
        available = [f for f in files if f.is_available]
        return mod, (available[0] if available else files[0])

    def match_local_archive(
        self,
        mod_id: str,
        archive_path: Path,
        *,
        file_id: str | None = None,
        limit: int = 50,
    ) -> ArchiveMatch:
        """Match and verify a locally downloaded archive against CurseForge file hashes."""
        archive_path = archive_path.expanduser()
        if not archive_path.is_file():
            raise ProviderError(
                f"Cannot hash-verify CurseForge link for non-file path: {archive_path}"
            )

        mod = self.get_mod(mod_id)
        files = self.list_files(mod_id, limit=limit)
        if not files:
            raise ProviderError(
                f"No files found on CurseForge for mod {mod.name!r} ({mod_id})."
            )

        local_sha1 = sha1_file(archive_path).lower()
        local_md5 = md5_file(archive_path).lower()
        local_name = archive_path.name.lower()

        if file_id is not None:
            target = next((f for f in files if f.file_id == str(file_id)), None)
            if target is None:
                raise ProviderError(
                    f"File ID {file_id!r} not found on CurseForge for mod {mod.name!r} ({mod_id})."
                )
            if target.sha1 and target.sha1.lower() != local_sha1:
                raise ProviderError(
                    f"SHA-1 mismatch for {archive_path.name} against CurseForge file {target.file_id} "
                    f"(expected {target.sha1.lower()}, got {local_sha1})."
                )
            if target.md5 and target.md5.lower() != local_md5:
                raise ProviderError(
                    f"MD5 mismatch for {archive_path.name} against CurseForge file {target.file_id} "
                    f"(expected {target.md5.lower()}, got {local_md5})."
                )
            verified_by = (
                "sha1"
                if target.sha1
                else ("md5" if target.md5 else "file-id")
            )
            return ArchiveMatch(
                mod=mod,
                file=target,
                verified_by=verified_by,
                local_sha1=local_sha1,
                local_md5=local_md5,
                file_page_url=self.file_page_url(mod, target),
            )

        # 1. Exact SHA-1 match (strongest).
        for item in files:
            if item.sha1 and item.sha1.lower() == local_sha1:
                return ArchiveMatch(
                    mod=mod,
                    file=item,
                    verified_by="sha1",
                    local_sha1=local_sha1,
                    local_md5=local_md5,
                    file_page_url=self.file_page_url(mod, item),
                )

        # 2. Exact MD5 match.
        for item in files:
            if item.md5 and item.md5.lower() == local_md5:
                return ArchiveMatch(
                    mod=mod,
                    file=item,
                    verified_by="md5",
                    local_sha1=local_sha1,
                    local_md5=local_md5,
                    file_page_url=self.file_page_url(mod, item),
                )

        # 3. Filename match, ONLY if remote file does not advertise a contradicting hash.
        for item in files:
            if item.file_name and item.file_name.lower() == local_name:
                if item.sha1 and item.sha1.lower() != local_sha1:
                    raise ProviderError(
                        f"Archive {archive_path.name} matches CurseForge filename {item.file_name!r} "
                        f"but failed SHA-1 verification (expected {item.sha1.lower()}, got {local_sha1})."
                    )
                if item.md5 and item.md5.lower() != local_md5:
                    raise ProviderError(
                        f"Archive {archive_path.name} matches CurseForge filename {item.file_name!r} "
                        f"but failed MD5 verification (expected {item.md5.lower()}, got {local_md5})."
                    )
                return ArchiveMatch(
                    mod=mod,
                    file=item,
                    verified_by="filename",
                    local_sha1=local_sha1,
                    local_md5=local_md5,
                    file_page_url=self.file_page_url(mod, item),
                )

        raise ProviderError(
            f"Could not match {archive_path.name} (sha1={local_sha1[:12]}...) to any recent "
            f"CurseForge release of {mod.name!r} ({mod.mod_id}). "
            "Confirm the mod ID or pass --file-id explicitly if it is an older release."
        )

    def _resolve_download_url(self, mod: RemoteMod, target_file: RemoteFile) -> str:
        if target_file.download_url:
            return target_file.download_url
        page_url = self.file_page_url(mod, target_file)
        if not mod.allow_distribution:
            page_hint = f" Download manually from: {page_url}" if page_url else ""
            raise ManualDownloadRequiredError(
                f"Creator disabled third-party API distribution for {mod.name!r} "
                f"(allowModDistribution=false).{page_hint}",
                mod=mod,
                file=target_file,
                file_page_url=page_url,
            )
        payload, _ = self._request_json(
            f"/v1/mods/{urllib_parse.quote(mod.mod_id)}/files/{urllib_parse.quote(target_file.file_id)}/download-url"
        )
        url = payload.get("data")
        if not url:
            page_hint = f" Download manually from: {page_url}" if page_url else ""
            raise ManualDownloadRequiredError(
                f"CurseForge did not provide a direct API download URL for file {target_file.file_id}.{page_hint}",
                mod=mod,
                file=target_file,
                file_page_url=page_url,
            )
        return str(url)

    def get_file_changelog(self, mod_id: str, file_id: str) -> str | None:
        """Fetch and clean the release changelog for a CurseForge file via Core API v1."""
        payload, _ = self._request_json(
            f"/v1/mods/{urllib_parse.quote(str(mod_id))}/files/{urllib_parse.quote(str(file_id))}/changelog"
        )
        raw = payload.get("data")
        if not isinstance(raw, str):
            return None
        return clean_changelog_text(raw)

    def fetch_changelog(
        self,
        installed: ModRecord,
        *,
        file_id: str | None = None,
    ) -> str | None:
        if not installed.source_id:
            return None
        target_fid = file_id
        if not target_fid:
            try:
                files = self.list_files(installed.source_id, limit=5)
                available = [f for f in files if f.is_available] or files
                target_fid = available[0].file_id if available else None
            except ProviderError:
                return None
        if not target_fid:
            return None
        try:
            return self.get_file_changelog(installed.source_id, target_fid)
        except ProviderError:
            return None

    def check_update(self, installed: ModRecord) -> UpdateCheckResult:
        if not installed.source_id:
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id="",
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=False,
                note="Installed mod is missing a CurseForge mod ID.",
            )

        mod = self.get_mod(installed.source_id)
        files = self.list_files(installed.source_id, limit=5)
        available_files = [f for f in files if f.is_available] or files
        latest = available_files[0] if available_files else None

        if latest is None:
            return UpdateCheckResult(
                slug=installed.slug,
                provider=self.name,
                source_id=installed.source_id,
                installed_version=installed.version,
                installed_file_id=installed.source_file_id,
                update_available=False,
                manual_download_url=mod.website_url,
                note="No downloadable files found on CurseForge.",
            )

        update_available = str(installed.source_file_id or "") != str(latest.file_id)
        requires_manual = (not mod.allow_distribution) and (not latest.download_url)
        page_url = self.file_page_url(mod, latest)
        note: str | None = None
        if update_available and requires_manual:
            note = (
                "Creator disabled third-party API downloads; use `llamapkg update --open` "
                "or download in your browser and run `llamapkg import-downloads`."
            )

        return UpdateCheckResult(
            slug=installed.slug,
            provider=self.name,
            source_id=installed.source_id,
            installed_version=installed.version,
            installed_file_id=installed.source_file_id,
            update_available=update_available,
            latest_file=latest,
            manual_download_url=page_url,
            requires_manual_download=requires_manual,
            note=note,
        )

    def download_file(
        self,
        mod_id: str,
        *,
        file_id: str | None = None,
        dest_dir: Path,
    ) -> DownloadResult:
        mod, target_file = self.resolve_mod_and_file(mod_id, file_id=file_id)

        download_url = self._resolve_download_url(mod, target_file)
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(target_file.file_name or f"curseforge-{mod.mod_id}-{target_file.file_id}.zip").name
        dest_path = dest_dir / safe_name

        # CDN downloads do not need the CurseForge API key header, just User-Agent.
        validate_http_url(download_url)
        req = urllib_request.Request(  # noqa: S310  # validated http(s) via validate_http_url
            download_url,
            headers={"User-Agent": self.config.user_agent},
            method="GET",
        )
        started = time.monotonic()
        try:
            with urllib_request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
                req, timeout=max(self.config.timeout_seconds, 60.0)
            ) as resp:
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
            diag = ApiDiagnostic(
                provider=self.name,
                ok=False,
                method="GET",
                endpoint=download_url,
                status_code=int(exc.code),
                reason=str(exc.reason),
                latency_ms=elapsed_ms,
                response_headers=resp_headers,
                body_snippet=snippet or None,
                diagnosis=f"Download failed with HTTP {exc.code} {exc.reason}.",
                hint=f"Try downloading manually from {mod.website_url}" if mod.website_url else None,
            )
            raise ProviderError(diag.diagnosis, diagnostic=diag) from exc
        except urllib_error.URLError as exc:
            raise ProviderError(
                f"Network error downloading {download_url}: {exc.reason}"
            ) from exc

        return DownloadResult(archive_path=dest_path, mod=mod, file=target_file)
