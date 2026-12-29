# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Zero-dependency network and XML safety helpers following OSSF secure coding practices."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET

ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})

# Reject XML DTD / external entity declarations to prevent XXE & Billion Laughs DoS
# without requiring third-party libraries (LlamaPkg core is strictly zero-dependency).
_FORBIDDEN_XML_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def validate_http_url(url: str) -> str:
    """Validate that *url* uses an explicit ``http`` or ``https`` scheme and valid host.

    Prevents ``urllib.request.urlopen`` from ever opening ``file://``, ``ftp://``,
    ``data://``, or other unexpected schemes, and blocks CR/LF/NUL control characters.

    Args:
        url: Candidate URL string.

    Returns:
        The validated URL string.

    Raises:
        ValueError: If the URL is empty, contains control characters, lacks a host,
            or uses a scheme other than ``http`` or ``https``.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL must be a non-empty string.")
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL must not contain control characters.")
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_HTTP_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only http:// and https:// are permitted."
        )
    if not parsed.netloc:
        raise ValueError(f"URL is missing a network host: {url!r}")
    return url


def safe_xml_fromstring(xml_text: str) -> ET.Element:
    """Parse XML text safely without permitting DTD or external entity declarations.

    Raises:
        ValueError: If ``<!DOCTYPE`` or ``<!ENTITY`` declarations are present.
        xml.etree.ElementTree.ParseError: If the XML document is malformed.
    """
    if _FORBIDDEN_XML_DECL_RE.search(xml_text):
        raise ValueError("Disallowed XML DOCTYPE/ENTITY declaration detected.")
    return ET.fromstring(xml_text)  # noqa: S314  # DTD/ENTITY declarations rejected above
