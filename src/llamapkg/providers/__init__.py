# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Pluggable remote mod providers (CurseForge in v1; extensible to Patreon/GitHub/URLs)."""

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
)
from llamapkg.providers.curseforge import (
    CurseForgeProvider,
    FingerprintMatch,
    compute_curseforge_fingerprint_bytes,
    compute_curseforge_fingerprint_file,
)
from llamapkg.providers.itch import ItchProvider, ItchTarget, parse_itch_url
from llamapkg.providers.patreon import (
    PatreonPost,
    PatreonProvider,
    PatreonTarget,
    derive_file_pattern,
    infer_version_from_filename,
    parse_feed_xml,
    parse_patreon_url,
)
from llamapkg.providers.registry import ProviderRegistry, build_default_registry
from llamapkg.providers.web import (
    WebProvider,
    WebTarget,
    candidate_wordpress_feed_urls,
    derive_dropbox_direct_url,
    derive_github_releases_manifest,
    derive_tumblr_rss_url,
    detect_known_file_host,
    extract_html_feed_links,
    extract_html_page_metadata,
    parse_mts_url,
    parse_simfileshare_url,
    parse_tsr_url,
    parse_web_url,
)

__all__ = [
    "ApiDiagnostic",
    "ArchiveMatch",
    "CurseForgeProvider",
    "DownloadResult",
    "FingerprintMatch",
    "ItchProvider",
    "ItchTarget",
    "ManualDownloadRequiredError",
    "ModProvider",
    "PatreonPost",
    "PatreonProvider",
    "PatreonTarget",
    "ProviderError",
    "ProviderRegistry",
    "RemoteFile",
    "RemoteMod",
    "UpdateCheckResult",
    "WebProvider",
    "WebTarget",
    "build_default_registry",
    "candidate_wordpress_feed_urls",
    "compute_curseforge_fingerprint_bytes",
    "compute_curseforge_fingerprint_file",
    "derive_dropbox_direct_url",
    "derive_file_pattern",
    "derive_github_releases_manifest",
    "derive_tumblr_rss_url",
    "detect_known_file_host",
    "extract_html_feed_links",
    "extract_html_page_metadata",
    "infer_version_from_filename",
    "parse_feed_xml",
    "parse_itch_url",
    "parse_mts_url",
    "parse_patreon_url",
    "parse_simfileshare_url",
    "parse_tsr_url",
    "parse_web_url",
]
