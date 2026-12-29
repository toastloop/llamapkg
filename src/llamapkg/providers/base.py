# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Base contracts and data models for pluggable remote mod providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import html
from html.parser import HTMLParser
from pathlib import Path
import re
from typing import Any

from llamapkg.models import ModRecord


class _HtmlChangelogCleaner(HTMLParser):
    """Lightweight stdlib HTML-to-readable-text converter for remote mod changelogs."""

    _BLOCK_BREAK_TAGS = frozenset(
        {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr", "ul", "ol", "blockquote"}
    )
    _SKIP_TAGS = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if low == "li":
            self._parts.append("\n• ")
        elif low in self._BLOCK_BREAK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if low in self._BLOCK_BREAK_TAGS or low == "li":
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


_HTML_TAG_HINT_RE = re.compile(r"<[a-zA-Z!/][^>]*>")


def clean_changelog_text(raw: str | None, *, max_chars: int = 8000) -> str | None:
    """Convert raw HTML or markdown changelog text into clean readable plain text."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if _HTML_TAG_HINT_RE.search(text):
        parser = _HtmlChangelogCleaner()
        try:
            parser.feed(text)
            parser.close()
            text = parser.get_text()
        except Exception:
            text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    else:
        text = html.unescape(text)

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned_lines: list[str] = []
    blank_run = 0
    for raw_line in text.split("\n"):
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            blank_run += 1
            if blank_run <= 1 and cleaned_lines:
                cleaned_lines.append("")
        else:
            blank_run = 0
            cleaned_lines.append(line)
    result = "\n".join(cleaned_lines).strip()
    if not result:
        return None
    if max_chars > 0 and len(result) > max_chars:
        result = result[: max_chars - 3].rstrip() + "..."
    return result


@dataclass(slots=True)
class ApiDiagnostic:
    """Transparent HTTP diagnostic record for `llamapkg api check` and error reporting."""

    provider: str
    ok: bool
    method: str
    endpoint: str
    status_code: int | None = None
    reason: str | None = None
    latency_ms: float | None = None
    request_headers: dict[str, str] = field(default_factory=dict)
    response_headers: dict[str, str] = field(default_factory=dict)
    body_snippet: str | None = None
    diagnosis: str = ""
    hint: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProviderError(RuntimeError):
    """Error raised by a remote provider, optionally carrying raw HTTP diagnostics."""

    def __init__(self, message: str, *, diagnostic: ApiDiagnostic | None = None) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic


class ManualDownloadRequiredError(ProviderError):
    """Raised when a creator requires downloading via their official web page."""

    def __init__(
        self,
        message: str,
        *,
        mod: "RemoteMod",
        file: "RemoteFile",
        file_page_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.mod = mod
        self.file = file
        self.file_page_url = file_page_url or mod.website_url


@dataclass(slots=True)
class RemoteFile:
    """A downloadable release file exposed by a remote provider."""

    file_id: str
    display_name: str
    file_name: str
    file_date: str | None = None
    file_length: int | None = None
    download_url: str | None = None
    sha1: str | None = None
    md5: str | None = None
    game_versions: list[str] = field(default_factory=list)
    is_available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RemoteMod:
    """Metadata for a mod hosted on a remote provider."""

    provider: str
    mod_id: str
    slug: str
    name: str
    summary: str = ""
    authors: list[str] = field(default_factory=list)
    website_url: str | None = None
    download_count: int | None = None
    date_modified: str | None = None
    allow_distribution: bool = True
    categories: list[str] = field(default_factory=list)
    latest_files: list[RemoteFile] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["latest_files"] = [f.to_dict() for f in self.latest_files]
        return data


@dataclass(slots=True)
class UpdateCheckResult:
    """Result of comparing an installed mod against its remote provider."""

    slug: str
    provider: str
    source_id: str
    installed_version: str
    installed_file_id: str | None
    update_available: bool
    latest_file: RemoteFile | None = None
    manual_download_url: str | None = None
    requires_manual_download: bool = False
    note: str | None = None
    changelog: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["latest_file"] = self.latest_file.to_dict() if self.latest_file else None
        return data


@dataclass(slots=True)
class ArchiveMatch:
    """Result of verifying a local archive against a provider's file metadata."""

    mod: RemoteMod
    file: RemoteFile
    verified_by: str
    local_sha1: str | None = None
    local_md5: str | None = None
    file_page_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mod": self.mod.to_dict(),
            "file": self.file.to_dict(),
            "verified_by": self.verified_by,
            "local_sha1": self.local_sha1,
            "local_md5": self.local_md5,
            "file_page_url": self.file_page_url,
        }


@dataclass(slots=True)
class DownloadResult:
    """Local path and metadata for a downloaded remote mod archive."""

    archive_path: Path
    mod: RemoteMod
    file: RemoteFile

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_path": str(self.archive_path),
            "mod": self.mod.to_dict(),
            "file": self.file.to_dict(),
        }


class ModProvider(ABC):
    """Abstract interface implemented by CurseForge and future providers (Patreon, GitHub, etc.)."""

    name: str = "base"
    supports_search: bool = False
    supports_direct_download: bool = False

    @abstractmethod
    def check_api(self) -> ApiDiagnostic:
        """Verify provider connectivity/authentication with transparent HTTP diagnostics."""

    @abstractmethod
    def search(self, query: str, *, limit: int = 10) -> list[RemoteMod]:
        """Search the provider for Sims 4 mods."""

    @abstractmethod
    def get_mod(self, mod_id: str) -> RemoteMod:
        """Fetch full metadata for a single mod by provider ID."""

    @abstractmethod
    def list_files(self, mod_id: str, *, limit: int = 10) -> list[RemoteFile]:
        """List available release files for a mod, newest first."""

    @abstractmethod
    def check_update(self, installed: ModRecord) -> UpdateCheckResult:
        """Check whether a newer release exists for an installed mod."""

    def fetch_changelog(
        self,
        installed: ModRecord,
        *,
        file_id: str | None = None,
    ) -> str | None:
        """Fetch human-readable changelog / release notes for an update, if supported."""
        return None

    @abstractmethod
    def download_file(
        self,
        mod_id: str,
        *,
        file_id: str | None = None,
        dest_dir: Path,
    ) -> DownloadResult:
        """Download a specific or latest file into `dest_dir`."""
