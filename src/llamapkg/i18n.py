# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Standard Python `gettext` internationalization (i18n) scaffolding for LlamaPkg."""

from __future__ import annotations

from collections.abc import Mapping
import gettext as _gettext
import os
from pathlib import Path
import struct

DOMAIN = "llamapkg"

SUPPORTED_LOCALES: tuple[tuple[str, str], ...] = (
    ("auto", "System Default (Auto)"),
    ("en", "English"),
    ("es", "Español (Spanish)"),
    ("pt_BR", "Português do Brasil (Brazilian Portuguese)"),
    ("fr", "Français (French)"),
    ("de", "Deutsch (German)"),
    ("pl", "Polski (Polish)"),
    ("ko", "한국어 (Korean)"),
    ("ja", "日本語 (Japanese)"),
)

VALID_UI_LANGUAGES: tuple[str, ...] = tuple(code for code, _ in SUPPORTED_LOCALES)

_active_translation: _gettext.NullTranslations = _gettext.NullTranslations()
_active_locale: str = "en"


def default_locales_dir() -> Path:
    """Locate the shipped `locales/` directory in source checkouts or installed packages."""
    pkg_locales = Path(__file__).resolve().parent / "locales"
    if pkg_locales.is_dir():
        return pkg_locales
    repo_locales = Path(__file__).resolve().parents[2] / "locales"
    return repo_locales


def normalize_locale_code(raw: str | None) -> str:
    """Normalize locale codes like 'es_ES.UTF-8' or 'pt-br' into standard gettext codes."""
    if not raw:
        return "en"
    cleaned = str(raw).strip().split(".", 1)[0].split("@", 1)[0].replace("-", "_")
    if not cleaned or cleaned.upper() in {"C", "POSIX"}:
        return "en"
    if cleaned.lower() == "auto":
        return "auto"
    parts = cleaned.split("_")
    if len(parts) >= 2:
        cand = f"{parts[0].lower()}_{parts[1].upper()}"
        if cand in VALID_UI_LANGUAGES:
            return cand
    base = parts[0].lower()
    if base in VALID_UI_LANGUAGES:
        return base
    return cleaned


def resolve_locale(
    preference: str | None = "auto",
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve user preference ('auto' or explicit locale) + environment into a concrete locale."""
    environ = os.environ if env is None else env
    if environ.get("LLAMAPKG_LANG"):
        pref = normalize_locale_code(environ["LLAMAPKG_LANG"])
        if pref != "auto":
            return pref

    norm_pref = normalize_locale_code(preference)
    if norm_pref and norm_pref != "auto":
        return norm_pref

    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        val = (environ.get(var) or "").strip()
        if not val:
            continue
        first = val.split(":", 1)[0]
        resolved = normalize_locale_code(first)
        if resolved != "auto":
            return resolved
    return "en"


def compile_po_file(po_path: Path, mo_path: Path) -> Path:
    """Pure-Python `.po` -> GNU `.mo` binary compiler (zero external `msgfmt` dependency)."""
    entries: dict[str, str] = {}
    cur_msgid: list[str] | None = None
    cur_msgstr: list[str] | None = None
    mode: str | None = None

    def _unescape(quoted: str) -> str:
        s = quoted.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            s = s[1:-1]
        return (
            s.replace(r"\\", "\\")
            .replace(r"\"", '"')
            .replace(r"\n", "\n")
            .replace(r"\t", "\t")
        )

    def _flush() -> None:
        if cur_msgid is not None and cur_msgstr is not None:
            k = "".join(cur_msgid)
            v = "".join(cur_msgstr)
            if v:
                entries[k] = v

    for raw_line in po_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("msgid "):
            _flush()
            cur_msgid = [_unescape(line[6:])]
            cur_msgstr = None
            mode = "id"
        elif line.startswith("msgstr "):
            cur_msgstr = [_unescape(line[7:])]
            mode = "str"
        elif line.startswith('"') and line.endswith('"'):
            if mode == "id" and cur_msgid is not None:
                cur_msgid.append(_unescape(line))
            elif mode == "str" and cur_msgstr is not None:
                cur_msgstr.append(_unescape(line))
    _flush()

    keys = sorted(entries.keys())
    offsets: list[tuple[int, int, int, int]] = []
    ids_blob = b""
    strs_blob = b""
    for k in keys:
        kb = k.encode("utf-8")
        vb = entries[k].encode("utf-8")
        offsets.append((len(kb), len(ids_blob), len(vb), len(strs_blob)))
        ids_blob += kb + b"\x00"
        strs_blob += vb + b"\x00"

    n = len(keys)
    keystart = 7 * 4 + 16 * n
    valstart = keystart + len(ids_blob)
    koffsets: list[int] = []
    voffsets: list[int] = []
    for klen, koff, vlen, voff in offsets:
        koffsets.extend([klen, keystart + koff])
        voffsets.extend([vlen, valstart + voff])

    mo_path.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack(
        "Iiiiiii",
        0x950412DE,  # GNU gettext little-endian magic
        0,  # format revision
        n,
        7 * 4,  # offset of original strings table
        7 * 4 + 8 * n,  # offset of translation strings table
        0,  # hashing table size
        0,  # hashing table offset
    )
    table = struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(f"{len(voffsets)}i", *voffsets)
    mo_path.write_bytes(header + table + ids_blob + strs_blob)
    return mo_path


def set_locale(
    preference: str | None = "auto",
    *,
    locales_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Activate a `gettext` translation catalog for `preference` (falling back safely to English)."""
    global _active_translation, _active_locale

    resolved = resolve_locale(preference, env=env)
    _active_locale = resolved
    ldir = locales_dir or default_locales_dir()

    if resolved == "en":
        _active_translation = _gettext.NullTranslations()
        return resolved

    # Support automatic fallback if a `.po` exists without a precompiled `.mo` in dev checkouts.
    candidates = [resolved]
    if "_" in resolved:
        candidates.append(resolved.split("_", 1)[0])

    for lang in candidates:
        mo_file = ldir / lang / "LC_MESSAGES" / f"{DOMAIN}.mo"
        po_file = ldir / lang / "LC_MESSAGES" / f"{DOMAIN}.po"
        if not mo_file.is_file() and po_file.is_file():
            try:
                compile_po_file(po_file, mo_file)
            except OSError:
                pass
        if mo_file.is_file():
            try:
                with mo_file.open("rb") as fh:
                    _active_translation = _gettext.GNUTranslations(fh)
                return lang
            except OSError:
                continue

    _active_translation = _gettext.translation(
        DOMAIN,
        localedir=str(ldir),
        languages=candidates,
        fallback=True,
    )
    return resolved


def get_active_locale() -> str:
    return _active_locale


def _(message: str) -> str:
    """Translate `message` using the active LlamaPkg `gettext` catalog."""
    return _active_translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    """Plural-aware translation helper using the active LlamaPkg `gettext` catalog."""
    return _active_translation.ngettext(singular, plural, n)
