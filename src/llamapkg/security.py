# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""3-Layer Mod Security Scanner for The Sims 4 archives, Mods/, and Tray/ folders.

Zero-dependency core implementation:
  Layer 1 — Executable, Binary & Disguised-File Guard (extensions, double-extensions,
            PE/MZ, ELF, Mach-O, script shebangs/HTA magic bytes).
  Layer 2 — Deep .ts4script Static Python AST & Bytecode (.pyc) Analyzer
            (embedded binaries, process execution, obfuscated exec/eval, credential theft,
            registry persistence, and network/phone-home visibility — NEVER executes code
            and NEVER calls marshal.loads() on untrusted .pyc files).
  Layer 3 — Optional Local ClamAV (clamdscan/clamscan) + Privacy-First VirusTotal
            SHA-256 hash-only lookup (never uploads user files).
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any, Literal
import urllib.error
import urllib.request
import zipfile

from llamapkg.archives import normalize_slug, sha256_file
from llamapkg.config import AppPaths, SecurityConfig, normalize_security_exclusions
from llamapkg.db import Database
from llamapkg.net import validate_http_url
from llamapkg.providers.base import ApiDiagnostic
from llamapkg.trash import TrashItemRecord, trash_unmanaged_mod_file

SecuritySeverity = Literal["critical", "warning", "info"]
SecurityLayer = Literal[
    "layer1_binary",
    "layer2_script",
    "layer3_clamav",
    "layer3_virustotal",
]

# Cap individual member reads inside .ts4script ZIPs to defeat decompression bombs.
MAX_SCRIPT_MEMBER_BYTES = 4 * 1024 * 1024
MAX_SCRIPT_MEMBERS = 2000

# Dangerous executable / installer / script extensions that have NO place in a Sims 4 mod.
DANGEROUS_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".dll",
        ".msi",
        ".msp",
        ".bat",
        ".cmd",
        ".ps1",
        ".psm1",
        ".psd1",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".scr",
        ".pif",
        ".com",
        ".hta",
        ".cpl",
        ".lnk",
        ".reg",
        ".inf",
        ".sct",
        ".sh",
        ".bash",
        ".zsh",
        ".csh",
        ".ksh",
        ".command",
        ".appimage",
        ".run",
        ".bin",
        ".so",
        ".dylib",
        ".dmg",
        ".pkg",
        ".deb",
        ".rpm",
        ".jar",
        ".apk",
    }
)

# Extensions that legitimate Sims 4 mods/CC/Tray archives use — seeing these followed by a
# dangerous extension (e.g. `hair.package.exe` or `readme.txt.bat`) is classic masquerading.
BENIGN_INNER_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".package",
        ".ts4script",
        ".zip",
        ".7z",
        ".rar",
        ".txt",
        ".md",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".trayitem",
        ".blueprint",
        ".bpi",
        ".householdbinary",
        ".hhi",
        ".sgi",
        ".room",
        ".rmi",
    }
)

# Mach-O magic prefixes (32/64-bit LE/BE). Fat binary 0xCAFEBABE is checked separately to avoid
# confusing Mach-O universal binaries with Java class files (still flagged as executable anyway).
_MACHO_MAGICS: tuple[bytes, ...] = (
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
)

# AST detection tables (Layer 2)
_CRITICAL_EXEC_MODULES: frozenset[str] = frozenset({"subprocess", "pty"})
_CRITICAL_OS_FUNCS: frozenset[str] = frozenset(
    {
        "system",
        "popen",
        "startfile",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
    }
)
_OBFUSCATION_FUNCS: frozenset[str] = frozenset(
    {"b64decode", "b85decode", "a85decode", "b32decode", "decompress", "fromhex"}
)
_NETWORK_MODULES: frozenset[str] = frozenset(
    {
        "urllib",
        "urllib.request",
        "http",
        "http.client",
        "socket",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "ssl",
    }
)

# High-confidence infostealer / dropper string patterns (safe linear regexes, no ReDoS)
_CREDENTIAL_THEFT_PATTERNS: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    ("Discord webhook URL", re.compile(rb"discord(?:app)?\.com/api/webhooks/", re.IGNORECASE)),
    ("Telegram Bot API URL", re.compile(rb"api\.telegram\.org/bot", re.IGNORECASE)),
    (
        "Browser credential database path",
        re.compile(
            rb"(?:User Data[/\\]+Default[/\\]+Login Data|Local State|cookies\.sqlite|logins\.json)",
            re.IGNORECASE,
        ),
    ),
    (
        "Windows startup/registry persistence",
        re.compile(rb"CurrentVersion[/\\]+Run", re.IGNORECASE),
    ),
    (
        "Encoded or download-and-execute PowerShell command",
        re.compile(
            rb"(?:powershell(?:\.exe)?\s+.*(?:-enc|-encodedcommand|downloadstring|invoke-expression|\biex\b))",
            re.IGNORECASE,
        ),
    ),
)

# Large contiguous base64-like literal (>= 240 chars) inside Python code
_LONG_BASE64_RE = re.compile(r"^[A-Za-z0-9+/=_-]{240,}$")

# Bytecode (.pyc) safe ASCII token patterns (NEVER calls marshal.loads!)
_PYC_CRITICAL_TOKENS: tuple[tuple[str, str, bytes], ...] = (
    ("script_process_exec", "subprocess module reference in compiled .pyc", b"subprocess"),
    ("script_process_exec", "os.startfile reference in compiled .pyc", b"startfile"),
    ("script_ctypes_native", "ctypes.windll / ShellExecute native call in .pyc", b"ShellExecute"),
    ("script_ctypes_native", "ctypes.windll native Windows API in .pyc", b"windll"),
    ("script_registry", "Windows Registry (winreg) access in compiled .pyc", b"winreg"),
    ("script_process_exec", "PowerShell command reference in compiled .pyc", b"powershell"),
)
_PYC_NETWORK_TOKENS: tuple[tuple[str, bytes], ...] = (
    ("urllib.request", b"urllib.request"),
    ("http.client", b"http.client"),
    ("requests", b"requests"),
    ("socket", b"socket"),
)


@dataclass(slots=True)
class SecurityFinding:
    """A single security finding emitted by Layer 1, Layer 2, or Layer 3."""

    layer: SecurityLayer
    severity: SecuritySeverity
    code: str
    owner_slug: str | None
    relative_path: str
    title: str
    details: str
    member_path: str | None = None
    file_path: Path | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "severity": self.severity,
            "code": self.code,
            "owner_slug": self.owner_slug,
            "relative_path": self.relative_path,
            "member_path": self.member_path,
            "file_path": str(self.file_path) if self.file_path else None,
            "sha256": self.sha256,
            "title": self.title,
            "details": self.details,
        }


@dataclass(slots=True)
class SecurityScanReport:
    """Aggregated 3-Layer Mod Security Scan report."""

    target_label: str
    scanned_files: int = 0
    scanned_scripts: int = 0
    excluded_files: int = 0
    excluded_mods: list[str] = field(default_factory=list)
    clamav_available: bool = False
    clamav_used: bool = False
    virustotal_configured: bool = False
    virustotal_used: bool = False
    layer3_notes: list[str] = field(default_factory=list)
    findings: list[SecurityFinding] = field(default_factory=list)

    @property
    def critical_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "critical")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "info")

    @property
    def is_clean(self) -> bool:
        return len(self.findings) == 0

    @property
    def has_blocking_threats(self) -> bool:
        return self.critical_count > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_label": self.target_label,
            "scanned_files": self.scanned_files,
            "scanned_scripts": self.scanned_scripts,
            "excluded_files": self.excluded_files,
            "excluded_mods": list(self.excluded_mods),
            "critical_count": self.critical_count,
            "warning_count": self.warning_count,
            "info_count": self.info_count,
            "is_clean": self.is_clean,
            "has_blocking_threats": self.has_blocking_threats,
            "clamav_available": self.clamav_available,
            "clamav_used": self.clamav_used,
            "virustotal_configured": self.virustotal_configured,
            "virustotal_used": self.virustotal_used,
            "layer3_notes": list(self.layer3_notes),
            "findings": [f.to_dict() for f in self.findings],
        }


class SecurityThreatError(RuntimeError):
    """Raised when install-time security scanning detects one or more critical threats."""

    def __init__(self, report: SecurityScanReport, message: str | None = None) -> None:
        self.report = report
        if message is None:
            top = [f for f in report.findings if f.severity == "critical"][:3]
            bullet = "; ".join(
                f"{f.title} ({f.relative_path}{f'::{f.member_path}' if f.member_path else ''})"
                for f in top
            )
            message = (
                f"Blocked unsafe mod/archive ({report.critical_count} critical security finding(s)): "
                f"{bullet}. Re-run with --allow-unsafe only if you fully trust this file."
            )
        super().__init__(message)


def detect_clamav_binary() -> str | None:
    """Return path to clamdscan or clamscan if installed locally."""
    return shutil.which("clamdscan") or shutil.which("clamscan")


def _detect_executable_magic(head: bytes) -> str | None:
    """Identify native executable or shell/HTA magic bytes from a file header."""
    if len(head) >= 2 and head[:2] == b"MZ":
        # Verify PE signature when header is long enough, or flag DOS stub executables cleanly.
        if len(head) >= 64:
            pe_off = int.from_bytes(head[60:64], "little")
            if 0 < pe_off <= len(head) - 4 and head[pe_off : pe_off + 4] == b"PE\x00\x00":
                return "Windows PE/MZ executable (PE header)"
        # Check common DOS stub text as well to avoid false positives on random 2-byte data.
        if b"This program" in head[:256] or b"PE\x00\x00" in head[:512]:
            return "Windows MZ/PE executable"
    if head.startswith(b"\x7fELF"):
        return "Linux ELF executable / shared library"
    if any(head.startswith(magic) for magic in _MACHO_MAGICS):
        return "macOS Mach-O executable / dynamic library"
    if head.startswith(b"\xca\xfe\xba\xbe") and len(head) >= 8:
        nfat_arch = int.from_bytes(head[4:8], "big")
        if 1 <= nfat_arch <= 16:
            return "macOS Universal Mach-O binary"
        return "Java class bytecode binary"
    if head.startswith(b"#!"):
        first_line = head.splitlines()[0][:80].decode("latin1", errors="replace").strip()
        return f"Executable script shebang ({first_line})"
    lower_head = head[:256].lstrip().lower()
    if lower_head.startswith(b"@echo off") or lower_head.startswith(b"<hta:application"):
        return "Windows Batch / HTA script payload"
    return None


def _is_double_extension(filename: str) -> bool:
    """Return True for masqueraded names like `Hair.package.exe` or `Readme.txt.bat`."""
    suffixes = [s.lower() for s in Path(filename).suffixes]
    return (
        len(suffixes) >= 2
        and suffixes[-1] in DANGEROUS_EXTENSIONS
        and suffixes[-2] in BENIGN_INNER_EXTENSIONS
    )


def _scan_layer1_bytes(
    *,
    filename: str,
    head: bytes,
    owner_slug: str | None,
    relative_path: str,
    member_path: str | None = None,
    file_path: Path | None = None,
    sha256: str | None = None,
) -> list[SecurityFinding]:
    """Layer 1: Check extension, double-extension masquerading, and executable magic bytes."""
    findings: list[SecurityFinding] = []
    ext = Path(filename).suffix.lower()
    magic_desc = _detect_executable_magic(head)

    if _is_double_extension(filename):
        findings.append(
            SecurityFinding(
                layer="layer1_binary",
                severity="critical",
                code="double_extension",
                owner_slug=owner_slug,
                relative_path=relative_path,
                member_path=member_path,
                file_path=file_path,
                sha256=sha256,
                title=f"Double-extension executable masquerade ({filename})",
                details=(
                    f"{filename} hides an executable extension ({ext}) behind a benign-looking "
                    f"Sims 4/document extension. Sims 4 mods never ship executables."
                ),
            )
        )
        return findings

    if ext in DANGEROUS_EXTENSIONS:
        extra = f" (confirmed {magic_desc})" if magic_desc else ""
        findings.append(
            SecurityFinding(
                layer="layer1_binary",
                severity="critical",
                code="executable_file",
                owner_slug=owner_slug,
                relative_path=relative_path,
                member_path=member_path,
                file_path=file_path,
                sha256=sha256,
                title=f"Executable or OS script file ({ext}){extra}",
                details=(
                    f"Found disallowed executable/script file '{filename}'{extra}. "
                    "The Sims 4 only loads .package, .ts4script, and Tray files — never OS executables."
                ),
            )
        )
        return findings

    # Even if the extension looks harmless (.package, .ts4script, .pyc, .txt), inspect magic bytes!
    # Note: legitimate .py files may start with `#!/usr/bin/env python3`, so ignore `#!` inside `.py`.
    if magic_desc is not None and not (ext == ".py" and head.startswith(b"#!")):
        findings.append(
            SecurityFinding(
                layer="layer1_binary",
                severity="critical",
                code="disguised_executable",
                owner_slug=owner_slug,
                relative_path=relative_path,
                member_path=member_path,
                file_path=file_path,
                sha256=sha256,
                title=f"Disguised binary inside {ext or 'file'}: {magic_desc}",
                details=(
                    f"'{filename}' carries a harmless extension ({ext or 'none'}) but its binary header "
                    f"matches a {magic_desc}. Do not run or load this file."
                ),
            )
        )
    return findings


def _get_call_name(node: ast.Call) -> str:
    """Resolve a dotted call target like `os.system` or `subprocess.Popen`."""
    func = node.func
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    parts.reverse()
    return ".".join(parts)


def _scan_python_source(
    source_bytes: bytes,
    *,
    owner_slug: str | None,
    relative_path: str,
    member_path: str,
    file_path: Path | None,
    sha256: str | None,
) -> list[SecurityFinding]:
    """Layer 2A: Zero-execution Python AST + credential/payload pattern analyzer."""
    findings: list[SecurityFinding] = []
    seen_codes: set[tuple[str, str]] = set()

    def _add(severity: SecuritySeverity, code: str, title: str, details: str) -> None:
        key = (code, title)
        if key in seen_codes:
            return
        seen_codes.add(key)
        findings.append(
            SecurityFinding(
                layer="layer2_script",
                severity=severity,
                code=code,
                owner_slug=owner_slug,
                relative_path=relative_path,
                member_path=member_path,
                file_path=file_path,
                sha256=sha256,
                title=title,
                details=details,
            )
        )

    # Check raw bytes for high-confidence infostealer / dropper patterns first
    for label, pattern in _CREDENTIAL_THEFT_PATTERNS:
        if pattern.search(source_bytes):
            _add(
                "critical",
                "script_credential_theft",
                f"Suspicious infostealer/persistence indicator: {label}",
                f"Matched '{label}' inside {member_path}. Legitimate Sims 4 mods should never "
                "exfiltrate data to webhooks, read browser logins, or modify startup registry keys.",
            )

    try:
        text = source_bytes.decode("utf-8", errors="replace")
        tree = ast.parse(text, filename=member_path)
    except SyntaxError:
        return findings

    imported_modules: set[str] = set()
    imported_aliases: dict[str, str] = {}
    has_obfuscation_decode = False
    has_dynamic_exec = False
    has_large_b64 = False
    network_modules_used: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                imported_modules.add(mod)
                top = mod.split(".")[0]
                imported_modules.add(top)
                imported_aliases[alias.asname or top] = mod
                if mod in _NETWORK_MODULES or top in _NETWORK_MODULES:
                    network_modules_used.add(mod)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod:
                imported_modules.add(mod)
                top = mod.split(".")[0]
                imported_modules.add(top)
                if mod in _NETWORK_MODULES or top in _NETWORK_MODULES:
                    network_modules_used.add(mod)
            for alias in node.names:
                full = f"{mod}.{alias.name}" if mod else alias.name
                imported_aliases[alias.asname or alias.name] = full

        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value.strip()
            if len(val) >= 240 and _LONG_BASE64_RE.match(val):
                has_large_b64 = True

        elif isinstance(node, ast.Call):
            raw_call = _get_call_name(node)
            root_name = raw_call.split(".")[0] if raw_call else ""
            resolved = raw_call
            if root_name in imported_aliases:
                rest = raw_call[len(root_name) :]
                resolved = imported_aliases[root_name] + rest
            leaf = resolved.split(".")[-1] if resolved else ""

            if (
                resolved.startswith("subprocess.")
                or resolved in _CRITICAL_EXEC_MODULES
                or (resolved.startswith("os.") and leaf in _CRITICAL_OS_FUNCS)
            ):
                _add(
                    "critical",
                    "script_process_exec",
                    f"OS command / process execution ({resolved})",
                    f"{member_path} invokes '{resolved}()'. Sims 4 script mods should not launch "
                    "external OS processes or shell commands.",
                )
            elif resolved in {"ctypes.windll", "ctypes.WinDLL", "ctypes.CDLL"} or (
                "ctypes" in resolved and any(k in resolved for k in ("windll", "WinDLL", "CDLL", "ShellExecute"))
            ):
                _add(
                    "critical",
                    "script_ctypes_native",
                    f"Native OS library call ({resolved})",
                    f"{member_path} loads native OS DLLs/shared libraries via '{resolved}'. "
                    "This technique is commonly abused by malware droppers.",
                )
            elif leaf in _OBFUSCATION_FUNCS or resolved == "marshal.loads":
                has_obfuscation_decode = True
                if resolved == "marshal.loads":
                    _add(
                        "critical",
                        "script_obfuscated_exec",
                        "Dynamic bytecode loading via marshal.loads()",
                        f"{member_path} deserializes raw Python bytecode with marshal.loads(), "
                        "often used to hide malicious payloads.",
                    )
            elif resolved in {"exec", "eval", "compile", "builtins.exec", "builtins.eval"}:
                has_dynamic_exec = True
            elif resolved == "__import__" or resolved == "importlib.import_module":
                # Dynamic import of subprocess/ctypes/winreg via string literal
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    target_mod = node.args[0].value
                    if target_mod in {"subprocess", "winreg", "ctypes"}:
                        _add(
                            "critical",
                            "script_process_exec",
                            f"Dynamic import of dangerous module ({target_mod})",
                            f"{member_path} dynamically imports '{target_mod}' via {resolved}().",
                        )

    if "subprocess" in imported_modules:
        _add(
            "critical",
            "script_process_exec",
            "Imports subprocess module",
            f"{member_path} imports 'subprocess', allowing arbitrary external command execution.",
        )
    if "winreg" in imported_modules or "_winreg" in imported_modules:
        _add(
            "critical",
            "script_registry",
            "Imports Windows Registry module (winreg)",
            f"{member_path} imports 'winreg'. Sims 4 mods do not need Windows Registry access.",
        )

    if has_dynamic_exec and (has_obfuscation_decode or has_large_b64):
        _add(
            "critical",
            "script_obfuscated_exec",
            "Obfuscated dynamic code execution (exec/eval + decode/base64)",
            f"{member_path} combines exec()/eval() with base64/zlib/hex decoding — a primary "
            "signature of obfuscated Sims 4 script malware.",
        )
    elif has_dynamic_exec:
        _add(
            "warning",
            "script_dynamic_exec",
            "Dynamic exec()/eval() call in script mod",
            f"{member_path} calls exec()/eval(). Some legitimate Sims 4 libraries use dynamic "
            "helpers, so review only if from an untrusted source.",
        )
    elif has_large_b64 and has_obfuscation_decode:
        _add(
            "warning",
            "script_obfuscated_payload",
            "Large encoded Base64 blob decoded at runtime",
            f"{member_path} contains a long Base64 string alongside decoding routines.",
        )

    if network_modules_used:
        mods_str = ", ".join(sorted(network_modules_used)[:4])
        _add(
            "warning",
            "script_network_access",
            f"Script mod uses network library ({mods_str})",
            f"{member_path} imports {mods_str}. Many legitimate mods check for updates, "
            "but verify you trust the creator whenever a script mod makes network requests.",
        )

    return findings


def _scan_pyc_bytes(
    pyc_bytes: bytes,
    *,
    owner_slug: str | None,
    relative_path: str,
    member_path: str,
    file_path: Path | None,
    sha256: str | None,
) -> list[SecurityFinding]:
    """Layer 2B: Safe read-only string/symbol scan of compiled .pyc bytecode (no marshal.loads)."""
    findings: list[SecurityFinding] = []
    seen_codes: set[tuple[str, str]] = set()

    def _add(severity: SecuritySeverity, code: str, title: str, details: str) -> None:
        key = (code, title)
        if key in seen_codes:
            return
        seen_codes.add(key)
        findings.append(
            SecurityFinding(
                layer="layer2_script",
                severity=severity,
                code=code,
                owner_slug=owner_slug,
                relative_path=relative_path,
                member_path=member_path,
                file_path=file_path,
                sha256=sha256,
                title=title,
                details=details,
            )
        )

    # 1. Credential theft / persistence URLs & paths
    for label, pattern in _CREDENTIAL_THEFT_PATTERNS:
        if pattern.search(pyc_bytes):
            _add(
                "critical",
                "script_credential_theft",
                f"Suspicious infostealer/persistence indicator in .pyc: {label}",
                f"Matched '{label}' in compiled bytecode {member_path}.",
            )

    # 2. High-risk native/OS execution symbols (word-boundary matched to avoid benign substrings)
    for code, title, token in _PYC_CRITICAL_TOKENS:
        if re.search(rb"(?<![A-Za-z0-9_])" + re.escape(token) + rb"(?![A-Za-z0-9_])", pyc_bytes):
            _add(
                "critical",
                code,
                title,
                f"Compiled bytecode {member_path} references '{token.decode('ascii')}'. "
                "Sims 4 script mods should not execute external processes or touch Windows Registry.",
            )

    # 3. Obfuscated exec + base64/zlib combo inside .pyc
    has_exec = bool(re.search(rb"(?<![A-Za-z0-9_])exec(?![A-Za-z0-9_])", pyc_bytes))
    has_b64 = b"b64decode" in pyc_bytes or b"b85decode" in pyc_bytes
    if has_exec and has_b64:
        _add(
            "critical",
            "script_obfuscated_exec",
            "Obfuscated exec + base64 decode in compiled .pyc",
            f"Compiled bytecode {member_path} contains both 'exec' and base64 decoding symbols.",
        )

    # 4. Network module visibility (warning only)
    net_hits = [
        label
        for label, tok in _PYC_NETWORK_TOKENS
        if re.search(rb"(?<![A-Za-z0-9_])" + re.escape(tok) + rb"(?![A-Za-z0-9_])", pyc_bytes)
    ]
    if net_hits:
        _add(
            "warning",
            "script_network_access",
            f"Compiled .pyc references network library ({', '.join(net_hits[:4])})",
            f"{member_path} appears to reference {', '.join(net_hits[:4])}. "
            "Verify you trust the creator if this mod checks the internet.",
        )

    return findings


def scan_ts4script_file(
    script_path: Path,
    *,
    owner_slug: str | None = None,
    relative_path: str | None = None,
    sha256: str | None = None,
) -> list[SecurityFinding]:
    """Layer 2: Deep static scan of a .ts4script ZIP archive (.py AST + .pyc + embedded binaries)."""
    rel = relative_path or script_path.name
    findings: list[SecurityFinding] = []
    if not script_path.is_file():
        return findings

    try:
        with zipfile.ZipFile(script_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_SCRIPT_MEMBERS:
                findings.append(
                    SecurityFinding(
                        layer="layer2_script",
                        severity="warning",
                        code="script_excessive_members",
                        owner_slug=owner_slug,
                        relative_path=rel,
                        file_path=script_path,
                        sha256=sha256,
                        title=f"Unusually large .ts4script ({len(infos)} entries)",
                        details=(
                            f"Only the first {MAX_SCRIPT_MEMBERS} entries were scanned to guard "
                            "against archive bombs."
                        ),
                    )
                )
            for info in infos[:MAX_SCRIPT_MEMBERS]:
                if info.is_dir():
                    continue
                member_name = info.filename
                # Zip-slip check inside .ts4script
                norm_parts = Path(member_name).parts
                if Path(member_name).is_absolute() or ".." in norm_parts:
                    findings.append(
                        SecurityFinding(
                            layer="layer2_script",
                            severity="critical",
                            code="script_zip_slip",
                            owner_slug=owner_slug,
                            relative_path=rel,
                            member_path=member_name,
                            file_path=script_path,
                            sha256=sha256,
                            title=f"Path traversal entry inside .ts4script ({member_name})",
                            details="Archive member escapes extraction directory via '..' or absolute path.",
                        )
                    )
                    continue

                try:
                    with zf.open(info, "r") as member_fp:
                        data = member_fp.read(MAX_SCRIPT_MEMBER_BYTES + 1)
                except (zipfile.BadZipFile, RuntimeError, OSError):
                    continue

                if len(data) > MAX_SCRIPT_MEMBER_BYTES:
                    data = data[:MAX_SCRIPT_MEMBER_BYTES]

                # Layer 1 inside .ts4script (catches embedded .exe/.dll/.bat or disguised PE/ELF!)
                l1 = _scan_layer1_bytes(
                    filename=Path(member_name).name,
                    head=data[:512],
                    owner_slug=owner_slug,
                    relative_path=rel,
                    member_path=member_name,
                    file_path=script_path,
                    sha256=sha256,
                )
                if l1:
                    for item in l1:
                        item.layer = "layer2_script"
                        if item.code == "executable_file":
                            item.code = "script_embedded_binary"
                    findings.extend(l1)
                    continue

                m_ext = Path(member_name).suffix.lower()
                if m_ext == ".py":
                    findings.extend(
                        _scan_python_source(
                            data,
                            owner_slug=owner_slug,
                            relative_path=rel,
                            member_path=member_name,
                            file_path=script_path,
                            sha256=sha256,
                        )
                    )
                elif m_ext in {".pyc", ".pyo"}:
                    findings.extend(
                        _scan_pyc_bytes(
                            data,
                            owner_slug=owner_slug,
                            relative_path=rel,
                            member_path=member_name,
                            file_path=script_path,
                            sha256=sha256,
                        )
                    )
    except (zipfile.BadZipFile, OSError):
        # Corrupt non-ZIP .ts4script is already diagnosed by health.py; Layer 1 handles binary headers.
        pass

    return findings


def _run_clamav_scan(
    target_paths: list[Path],
    *,
    path_meta: dict[Path, tuple[str | None, str, str | None]],
    clamav_bin: str,
) -> tuple[list[SecurityFinding], list[str]]:
    """Layer 3A: Run local ClamAV (clamdscan/clamscan) read-only on target files."""
    if not target_paths:
        return [], []
    findings: list[SecurityFinding] = []
    notes: list[str] = []
    cmd = [clamav_bin, "--no-summary", "--infected", *[str(p) for p in target_paths]]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], [f"ClamAV scan could not complete: {exc}"]

    # ClamAV exit codes: 0 = clean, 1 = virus found, 2 = error
    if proc.returncode == 2 and proc.stderr.strip():
        notes.append(f"ClamAV reported an error: {proc.stderr.strip().splitlines()[0]}")
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line or not line.endswith("FOUND"):
            continue
        # Format: `/path/to/file: Win.Trojan.Example FOUND`
        if ":" not in line:
            continue
        raw_path, sig_part = line.rsplit(":", 1)
        sig = sig_part.strip()
        if sig.endswith(" FOUND"):
            sig = sig[:-6].strip()
        fpath = Path(raw_path.strip())
        owner, rel, digest = path_meta.get(fpath, (None, fpath.name, None))
        findings.append(
            SecurityFinding(
                layer="layer3_clamav",
                severity="critical",
                code="clamav_infected",
                owner_slug=owner,
                relative_path=rel,
                file_path=fpath,
                sha256=digest,
                title=f"ClamAV malware signature detected: {sig}",
                details=(
                    f"Local antivirus ({Path(clamav_bin).name}) flagged '{rel}' as '{sig}'. "
                    "Trash or delete this file immediately."
                ),
            )
        )
    return findings, notes


_VT_TEST_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_virustotal_api(security_config: SecurityConfig) -> ApiDiagnostic:
    """Verify VirusTotal v3 API key & connectivity using a harmless empty-file SHA-256 hash lookup."""
    api_key = (security_config.virustotal_api_key or "").strip()
    base = security_config.virustotal_base_url.rstrip("/")
    endpoint = f"{base}/files/{_VT_TEST_SHA256}"
    if not api_key:
        return ApiDiagnostic(
            provider="virustotal",
            ok=False,
            method="GET",
            endpoint=endpoint,
            diagnosis="VirusTotal API key is not configured.",
            hint="Set VIRUSTOTAL_API_KEY or paste your free VirusTotal v3 key in Settings -> Security.",
        )

    req_headers = {
        "x-apikey": api_key,
        "Accept": "application/json",
        "User-Agent": "LlamaPkg-SecurityScanner/1.0",
    }
    safe_headers = {
        "x-apikey": f"<configured, len={len(api_key)}>",
        "Accept": "application/json",
        "User-Agent": "LlamaPkg-SecurityScanner/1.0",
    }
    validate_http_url(endpoint)
    req = urllib.request.Request(  # noqa: S310  # validated http(s) via validate_http_url
        endpoint, headers=req_headers, method="GET"
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
            req, timeout=security_config.virustotal_timeout_seconds
        ) as resp:
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            status = int(getattr(resp, "status", resp.getcode()))
            reason = str(getattr(resp, "reason", "OK"))
            resp_headers = dict(resp.headers.items())
            _ = resp.read(512)
            return ApiDiagnostic(
                provider="virustotal",
                ok=True,
                method="GET",
                endpoint=endpoint,
                status_code=status,
                reason=reason,
                latency_ms=elapsed_ms,
                request_headers=safe_headers,
                response_headers=resp_headers,
                diagnosis=f"VirusTotal API v3 authenticated ({elapsed_ms:.0f} ms).",
                hint="Hash-only SHA-256 lookups ready (files are never uploaded).",
            )
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        status = int(exc.code)
        reason = str(exc.reason)
        resp_headers = dict(exc.headers.items()) if exc.headers else {}
        try:
            snippet = exc.read(300).decode("utf-8", errors="replace")
        except Exception:
            snippet = ""
        finally:
            try:
                exc.close()
            except Exception:
                pass
        if status == 404:
            return ApiDiagnostic(
                provider="virustotal",
                ok=True,
                method="GET",
                endpoint=endpoint,
                status_code=status,
                reason=reason,
                latency_ms=elapsed_ms,
                request_headers=safe_headers,
                response_headers=resp_headers,
                diagnosis=f"VirusTotal API v3 authenticated ({elapsed_ms:.0f} ms).",
                hint="Hash-only SHA-256 lookups ready (files are never uploaded).",
            )
        if status in (401, 403):
            diag_msg = f"VirusTotal API key rejected (HTTP {status} {reason})."
            hint = "Double-check your API key from virustotal.com -> Profile -> API Key."
        elif status == 429:
            diag_msg = "VirusTotal API key valid, but public rate limit (4 req/min) was reached."
            hint = "Wait ~60 seconds before running another VirusTotal lookup."
        else:
            diag_msg = f"VirusTotal returned HTTP {status} {reason}."
            hint = "Verify the VirusTotal API Base URL or try again shortly."
        return ApiDiagnostic(
            provider="virustotal",
            ok=False,
            method="GET",
            endpoint=endpoint,
            status_code=status,
            reason=reason,
            latency_ms=elapsed_ms,
            request_headers=safe_headers,
            response_headers=resp_headers,
            body_snippet=snippet or None,
            diagnosis=diag_msg,
            hint=hint,
        )
    except urllib.error.URLError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return ApiDiagnostic(
            provider="virustotal",
            ok=False,
            method="GET",
            endpoint=endpoint,
            latency_ms=elapsed_ms,
            request_headers=safe_headers,
            diagnosis=f"Network error contacting VirusTotal: {exc.reason}",
            hint="Check internet connectivity, DNS, or VirusTotal Base URL.",
            error=str(exc.reason),
        )


def _match_security_exclusion(
    *,
    owner_slug: str | None,
    rel_path: str,
    exclusions: set[str],
) -> str | None:
    """Return matching exclusion key if a mod slug or filename/folder matches the user's allowlist."""
    if not exclusions:
        return None
    if owner_slug:
        low_owner = owner_slug.strip().lower()
        if low_owner in exclusions or normalize_slug(low_owner) in exclusions:
            return owner_slug
    parts = [p for p in Path(rel_path).parts if p]
    for seg in parts:
        stem = Path(seg).stem
        for candidate in (seg.lower(), stem.lower(), normalize_slug(stem)):
            if candidate in exclusions:
                return candidate
        norm_stem = normalize_slug(stem)
        for ex in exclusions:
            if len(ex) >= 4 and ex in norm_stem:
                return ex
    return None


def lookup_virustotal_hash(
    sha256_hex: str,
    *,
    security_config: SecurityConfig,
) -> dict[str, Any] | None:
    """Layer 3B: Privacy-first VirusTotal v3 SHA-256 hash-only lookup (never uploads files).

    Returns a dict with `{malicious, suspicious, harmless, undetected, total, permalink}`
    if the hash is known to VirusTotal, or `None` if unknown (HTTP 404).
    """
    api_key = (security_config.virustotal_api_key or "").strip()
    if not api_key:
        raise ValueError("VirusTotal API key is not configured.")
    base = security_config.virustotal_base_url.rstrip("/")
    url = f"{base}/files/{sha256_hex.lower()}"
    validate_http_url(url)
    req = urllib.request.Request(  # noqa: S310  # validated http(s) via validate_http_url
        url,
        headers={
            "x-apikey": api_key,
            "Accept": "application/json",
            "User-Agent": "LlamaPkg-SecurityScanner/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(  # noqa: S310  # validated http(s) via validate_http_url
            req, timeout=security_config.virustotal_timeout_seconds
        ) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        if status == 404:
            return None
        if status == 429:
            raise RuntimeError("VirusTotal API rate limit reached (HTTP 429).") from None
        if status in (401, 403):
            raise RuntimeError(f"VirusTotal API key rejected (HTTP {status}).") from None
        raise RuntimeError(f"VirusTotal lookup failed (HTTP {status}).") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"VirusTotal network error: {exc.reason}") from None

    attrs = (payload.get("data") or {}).get("attributes") or {}
    stats = attrs.get("last_analysis_stats") or {}
    malicious = int(stats.get("malicious") or 0)
    suspicious = int(stats.get("suspicious") or 0)
    harmless = int(stats.get("harmless") or 0)
    undetected = int(stats.get("undetected") or 0)
    total = malicious + suspicious + harmless + undetected
    return {
        "malicious": malicious,
        "suspicious": suspicious,
        "harmless": harmless,
        "undetected": undetected,
        "total": total,
        "permalink": f"https://www.virustotal.com/gui/file/{sha256_hex.lower()}",
    }


def _iter_files_under(target: Path) -> Iterable[tuple[Path, str]]:
    """Yield (file_path, relative_posix_path) safely without following symlink loops."""
    if target.is_file():
        yield target, target.name
        return
    if not target.is_dir():
        return
    for root_str, dirnames, filenames in os.walk(target, followlinks=False):
        dirnames.sort()
        filenames.sort()
        root_p = Path(root_str)
        for fname in filenames:
            fpath = root_p / fname
            if fpath.is_symlink() and not fpath.exists():
                continue
            try:
                rel = fpath.relative_to(target).as_posix()
            except ValueError:
                rel = fname
            yield fpath, rel


def scan_path_security(
    target: Path,
    *,
    owner_map: dict[str, str] | None = None,
    owner_slug_default: str | None = None,
    target_label: str | None = None,
    use_clamav: bool = False,
    use_virustotal: bool = False,
    security_config: SecurityConfig | None = None,
    max_vt_lookups: int = 12,
) -> SecurityScanReport:
    """Run the 3-Layer Mod Security Scanner on a file or directory (archive payload, Mods/, or Tray/)."""
    target = target.expanduser()
    sec_cfg = security_config or SecurityConfig()
    clamav_bin = detect_clamav_binary()
    vt_configured = bool((sec_cfg.virustotal_api_key or "").strip())
    exclusions = set(normalize_security_exclusions(sec_cfg.excluded_slugs))
    matched_exclusions: set[str] = set()

    report = SecurityScanReport(
        target_label=target_label or str(target),
        clamav_available=clamav_bin is not None,
        clamav_used=False,
        virustotal_configured=vt_configured,
        virustotal_used=False,
    )

    scanned_paths: list[Path] = []
    path_meta: dict[Path, tuple[str | None, str, str | None]] = {}
    vt_candidates: list[tuple[Path, str | None, str, str]] = []

    for fpath, rel in _iter_files_under(target):
        if rel.lower() == "resource.cfg":
            continue
        owner = (owner_map.get(rel) if owner_map else None) or owner_slug_default
        excl_hit = _match_security_exclusion(
            owner_slug=owner, rel_path=rel, exclusions=exclusions
        )
        if excl_hit is not None:
            report.excluded_files += 1
            matched_exclusions.add(excl_hit)
            continue
        try:
            with fpath.open("rb") as fp:
                head = fp.read(512)
        except OSError:
            continue

        report.scanned_files += 1
        ext = fpath.suffix.lower()
        need_hash = use_virustotal or ext in DANGEROUS_EXTENSIONS or ext == ".ts4script"
        digest = sha256_file(fpath) if need_hash else None

        scanned_paths.append(fpath)
        path_meta[fpath] = (owner, rel, digest)

        # Layer 1: Executable / binary / disguised-file check
        l1_findings = _scan_layer1_bytes(
            filename=fpath.name,
            head=head,
            owner_slug=owner,
            relative_path=rel,
            file_path=fpath,
            sha256=digest,
        )
        if l1_findings:
            if digest is None:
                digest = sha256_file(fpath)
                for item in l1_findings:
                    item.sha256 = digest
            report.findings.extend(l1_findings)

        # Layer 2: Deep .ts4script static analyzer
        if ext == ".ts4script":
            report.scanned_scripts += 1
            l2_findings = scan_ts4script_file(
                fpath,
                owner_slug=owner,
                relative_path=rel,
                sha256=digest,
            )
            report.findings.extend(l2_findings)

        # Collect candidates for optional Layer 3B VirusTotal hash-only lookup
        if use_virustotal and vt_configured and digest is not None:
            if ext in {".ts4script", *DANGEROUS_EXTENSIONS} or bool(l1_findings):
                vt_candidates.append((fpath, owner, rel, digest))

    # Layer 3A: Optional local ClamAV scan
    if use_clamav:
        if clamav_bin is None:
            report.layer3_notes.append(
                "ClamAV not installed (install `clamav` to enable local antivirus scanning)."
            )
        elif scanned_paths:
            report.clamav_used = True
            clam_findings, clam_notes = _run_clamav_scan(
                scanned_paths, path_meta=path_meta, clamav_bin=clamav_bin
            )
            report.findings.extend(clam_findings)
            report.layer3_notes.extend(clam_notes)

    # Layer 3B: Optional VirusTotal SHA-256 hash-only lookup
    if use_virustotal:
        if not vt_configured:
            report.layer3_notes.append(
                "VirusTotal API key not configured (set VIRUSTOTAL_API_KEY or Settings -> Security)."
            )
        else:
            report.virustotal_used = True
            seen_hashes: set[str] = set()
            looked_up = 0
            for fpath, owner, rel, digest in vt_candidates:
                if digest in seen_hashes or looked_up >= max_vt_lookups:
                    continue
                seen_hashes.add(digest)
                looked_up += 1
                try:
                    vt = lookup_virustotal_hash(digest, security_config=sec_cfg)
                except RuntimeError as exc:
                    report.layer3_notes.append(str(exc))
                    break
                if vt is None:
                    continue
                mal = vt["malicious"]
                susp = vt["suspicious"]
                total = vt["total"]
                if mal > 0:
                    report.findings.append(
                        SecurityFinding(
                            layer="layer3_virustotal",
                            severity="critical",
                            code="virustotal_malicious",
                            owner_slug=owner,
                            relative_path=rel,
                            file_path=fpath,
                            sha256=digest,
                            title=f"VirusTotal flagged malicious ({mal}/{total} engines)",
                            details=(
                                f"SHA-256 {digest[:16]}... matched {mal} malicious and {susp} "
                                f"suspicious AV engines on VirusTotal ({vt['permalink']})."
                            ),
                        )
                    )
                elif susp > 0:
                    report.findings.append(
                        SecurityFinding(
                            layer="layer3_virustotal",
                            severity="warning",
                            code="virustotal_suspicious",
                            owner_slug=owner,
                            relative_path=rel,
                            file_path=fpath,
                            sha256=digest,
                            title=f"VirusTotal flagged suspicious ({susp}/{total} engines)",
                            details=(
                                f"SHA-256 {digest[:16]}... had {susp} suspicious engine flags "
                                f"on VirusTotal ({vt['permalink']})."
                            ),
                        )
                    )

    # Sort critical -> warning -> info, then path
    report.excluded_mods = sorted(matched_exclusions)
    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    report.findings.sort(
        key=lambda f: (sev_rank.get(f.severity, 9), f.relative_path.lower(), f.member_path or "")
    )
    return report


def scan_mods_security(
    mods_dir: Path,
    *,
    db: Database | None = None,
    include_disabled: bool = False,
    use_clamav: bool = False,
    use_virustotal: bool = False,
    security_config: SecurityConfig | None = None,
) -> SecurityScanReport:
    """Scan The Sims 4/Mods/ (and optionally disabled staged mods) with the 3-Layer Scanner."""
    owner_map: dict[str, str] = {}
    disabled_mods = []
    if db is not None:
        for mod in db.list_mods():
            if mod.enabled:
                for mf in mod.files:
                    owner_map[mf.rel_mods_path] = mod.slug
            elif include_disabled:
                disabled_mods.append(mod)

    report = scan_path_security(
        mods_dir,
        owner_map=owner_map,
        target_label=str(mods_dir),
        use_clamav=use_clamav,
        use_virustotal=use_virustotal,
        security_config=security_config,
    )

    if include_disabled and disabled_mods:
        for mod in disabled_mods:
            if not mod.staging_path.is_dir():
                continue
            sub = scan_path_security(
                mod.staging_path,
                owner_map={mf.rel_stage_path: mod.slug for mf in mod.files},
                target_label=f"staged:{mod.slug}",
                use_clamav=use_clamav,
                use_virustotal=use_virustotal,
                security_config=security_config,
            )
            report.scanned_files += sub.scanned_files
            report.scanned_scripts += sub.scanned_scripts
            report.excluded_files += sub.excluded_files
            for em in sub.excluded_mods:
                if em not in report.excluded_mods:
                    report.excluded_mods.append(em)
            report.excluded_mods.sort()
            for f in sub.findings:
                f.owner_slug = mod.slug
                f.relative_path = f"[disabled:{mod.slug}] {f.relative_path}"
                report.findings.append(f)
            for note in sub.layer3_notes:
                if note not in report.layer3_notes:
                    report.layer3_notes.append(note)

        sev_rank = {"critical": 0, "warning": 1, "info": 2}
        report.findings.sort(
            key=lambda f: (sev_rank.get(f.severity, 9), f.relative_path.lower(), f.member_path or "")
        )

    return report


def trash_security_findings(
    findings: list[SecurityFinding],
    *,
    paths: AppPaths,
    mods_dir: Path,
    db: Database | None = None,
) -> list[TrashItemRecord]:
    """Safely quarantine unmanaged flagged files into LlamaPkg's recoverable Trash."""
    records: list[TrashItemRecord] = []
    seen_paths: set[Path] = set()
    mods_root = mods_dir.resolve()
    for f in findings:
        if f.file_path is None or f.file_path in seen_paths or not f.file_path.exists():
            continue
        seen_paths.add(f.file_path)
        # Only trash files directly inside Mods/ (for managed mods, caller disables/trashes mod)
        try:
            f.file_path.resolve().relative_to(mods_root)
        except ValueError:
            continue
        if f.owner_slug and db is not None and db.get_mod(f.owner_slug) is not None:
            continue
        records.append(
            trash_unmanaged_mod_file(
                f.file_path,
                mods_dir=mods_dir,
                paths=paths,
            )
        )
    return records
