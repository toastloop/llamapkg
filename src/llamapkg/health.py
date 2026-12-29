# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Deep broken-file and wrong-game CC scanner for The Sims 4 `Mods/`."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import struct
from typing import Any
import zipfile

from llamapkg.archives import classify_file
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import DBPF_HEADER_SIZE, DbpfFormatError, read_dbpf_index
from llamapkg.installer import ModManager
from llamapkg.trash import trash_unmanaged_mod_file

_CODE_LABELS: dict[str, str] = {
    "WRONG_GAME_SIMS2": "Sims 2 Package",
    "WRONG_GAME_SIMS3": "Sims 3 Package",
    "WRONG_GAME_UNKNOWN": "Wrong DBPF Version",
    "EMPTY_MOD_FILE": "0-Byte File",
    "CORRUPT_PACKAGE": "Corrupt .package",
    "CORRUPT_SCRIPT": "Corrupt .ts4script",
    "EMPTY_SCRIPT": "Empty .ts4script",
    "STRAY_ARCHIVE": "Stray Archive",
}


@dataclass(slots=True)
class HealthIssue:
    """A single broken, corrupt, wrong-game, or stray file detected in `Mods/`."""

    code: str
    severity: str  # "error" | "warn"
    rel_path: str
    abs_path: Path
    size_bytes: int
    title: str
    detail: str
    hint: str | None = None
    owner_slug: str | None = None
    owner_enabled: bool = True

    @property
    def badge_label(self) -> str:
        return _CODE_LABELS.get(self.code, self.code)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["abs_path"] = str(self.abs_path)
        data["badge_label"] = self.badge_label
        return data


@dataclass(slots=True)
class HealthScanReport:
    """Result of a deep broken-file and wrong-game CC scan."""

    mods_dir: Path
    scanned_packages: int = 0
    scanned_scripts: int = 0
    issues: list[HealthIssue] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warn")

    @property
    def wrong_game_count(self) -> int:
        return sum(1 for i in self.issues if i.code.startswith("WRONG_GAME_"))

    @property
    def corrupt_count(self) -> int:
        return sum(
            1
            for i in self.issues
            if i.code in {"EMPTY_MOD_FILE", "CORRUPT_PACKAGE", "CORRUPT_SCRIPT", "EMPTY_SCRIPT"}
        )

    @property
    def stray_archive_count(self) -> int:
        return sum(1 for i in self.issues if i.code == "STRAY_ARCHIVE")

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "scanned_packages": self.scanned_packages,
            "scanned_scripts": self.scanned_scripts,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "wrong_game_count": self.wrong_game_count,
            "corrupt_count": self.corrupt_count,
            "stray_archive_count": self.stray_archive_count,
            "issues": [i.to_dict() for i in self.issues],
        }


@dataclass(slots=True)
class HealthCleanupResult:
    """Outcome of moving selected broken/wrong-game items to Trash."""

    removed_mods: list[str] = field(default_factory=list)
    removed_unmanaged_files: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    reclaimed_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _diagnose_non_dbpf_magic(head: bytes) -> str:
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "This file is actually a ZIP archive renamed to .package — extract it instead."
    if head.startswith(b"Rar!"):
        return "This file is actually a RAR archive renamed to .package — extract it instead."
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "This file is actually a 7-Zip archive renamed to .package — extract it instead."
    low = head.lstrip().lower()
    if low.startswith((b"<!doctype", b"<html", b"<?xml", b"<head")):
        return "File contains HTML/XML text (likely a broken web download or 404 page saved as .package)."
    return f"Invalid DBPF magic header ({head[:4]!r}); file is corrupt or not a Sims 4 .package."


def inspect_package_file(
    abs_path: Path,
    *,
    rel_path: str,
    owner_slug: str | None = None,
    owner_enabled: bool = True,
) -> HealthIssue | None:
    """Inspect a single `.package` file for wrong-game DBPF versions or corruption."""
    try:
        size = abs_path.stat().st_size
    except OSError as exc:
        return HealthIssue(
            code="CORRUPT_PACKAGE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=0,
            title="Unreadable .package file",
            detail=f"Could not stat file: {exc}",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    if size == 0:
        return HealthIssue(
            code="EMPTY_MOD_FILE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=0,
            title="Empty (0-byte) .package file",
            detail="0-byte .package files usually indicate an interrupted download and can stall game startup.",
            hint="Move to Trash and re-download the mod.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    try:
        with abs_path.open("rb") as fh:
            head = fh.read(min(64, size))
    except OSError as exc:
        return HealthIssue(
            code="CORRUPT_PACKAGE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="Unreadable .package file",
            detail=str(exc),
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    if len(head) < 12 or head[:4] != b"DBPF":
        return HealthIssue(
            code="CORRUPT_PACKAGE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="Corrupt or misnamed .package file",
            detail=_diagnose_non_dbpf_magic(head),
            hint="Move to Trash and re-download or extract the original archive.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    major, minor = struct.unpack_from("<II", head, 4)
    if major == 1:
        return HealthIssue(
            code="WRONG_GAME_SIMS2",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title=f"The Sims 2 .package (DBPF {major}.{minor}) in Sims 4 Mods/",
            detail="Sims 2 DBPF 1.x packages are incompatible with The Sims 4 and cause crashes or infinite loading.",
            hint="Move this Sims 2 file to Trash immediately.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )
    if major == 2 and minor == 0:
        return HealthIssue(
            code="WRONG_GAME_SIMS3",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="The Sims 3 .package (DBPF 2.0) in Sims 4 Mods/",
            detail="Sims 3 DBPF 2.0 packages are incompatible with The Sims 4 and cause crashes or infinite loading.",
            hint="Move this Sims 3 file to Trash immediately.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )
    if (major, minor) != (2, 1):
        return HealthIssue(
            code="WRONG_GAME_UNKNOWN",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title=f"Unsupported DBPF {major}.{minor} .package file",
            detail="The Sims 4 requires DBPF 2.1 packages.",
            hint="Move to Trash or replace with a Sims 4 version.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    if size < DBPF_HEADER_SIZE:
        return HealthIssue(
            code="CORRUPT_PACKAGE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="Truncated DBPF 2.1 .package file",
            detail=f"File is only {size} bytes (smaller than the 96-byte DBPF 2.1 header).",
            hint="Move to Trash and re-download the mod.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    try:
        read_dbpf_index(abs_path)
    except (DbpfFormatError, OSError) as exc:
        return HealthIssue(
            code="CORRUPT_PACKAGE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="Corrupt DBPF 2.1 index",
            detail=str(exc),
            hint="Move to Trash and re-download the mod.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    return None


def inspect_script_file(
    abs_path: Path,
    *,
    rel_path: str,
    owner_slug: str | None = None,
    owner_enabled: bool = True,
) -> HealthIssue | None:
    """Inspect a `.ts4script` archive for truncation, bad CRC32, or missing Python modules."""
    try:
        size = abs_path.stat().st_size
    except OSError as exc:
        return HealthIssue(
            code="CORRUPT_SCRIPT",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=0,
            title="Unreadable .ts4script file",
            detail=str(exc),
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    if size == 0:
        return HealthIssue(
            code="EMPTY_MOD_FILE",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=0,
            title="Empty (0-byte) .ts4script file",
            detail="0-byte .ts4script files are broken downloads and cannot load.",
            hint="Move to Trash and re-download the script mod.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    try:
        with zipfile.ZipFile(abs_path, "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                return HealthIssue(
                    code="CORRUPT_SCRIPT",
                    severity="error",
                    rel_path=rel_path,
                    abs_path=abs_path,
                    size_bytes=size,
                    title="Corrupt .ts4script archive (CRC mismatch)",
                    detail=f"ZIP integrity check failed on inner file {bad_member!r}.",
                    hint="Move to Trash and re-download the script mod.",
                    owner_slug=owner_slug,
                    owner_enabled=owner_enabled,
                )
            names = zf.namelist()
            has_python = any(n.lower().endswith((".py", ".pyc")) for n in names)
            if not has_python:
                return HealthIssue(
                    code="EMPTY_SCRIPT",
                    severity="warn",
                    rel_path=rel_path,
                    abs_path=abs_path,
                    size_bytes=size,
                    title=".ts4script contains no Python modules",
                    detail=f"Archive has {len(names)} entry/entries but no .py or .pyc files.",
                    hint="Verify whether this file was misnamed or incomplete.",
                    owner_slug=owner_slug,
                    owner_enabled=owner_enabled,
                )
    except (zipfile.BadZipFile, OSError, EOFError, struct.error, ValueError) as exc:
        return HealthIssue(
            code="CORRUPT_SCRIPT",
            severity="error",
            rel_path=rel_path,
            abs_path=abs_path,
            size_bytes=size,
            title="Invalid or corrupt .ts4script ZIP archive",
            detail=f"The Sims 4 requires .ts4script files to be valid ZIP archives: {exc}",
            hint="Move to Trash and re-download the script mod.",
            owner_slug=owner_slug,
            owner_enabled=owner_enabled,
        )

    return None


def scan_mod_health(
    mods_dir: Path,
    *,
    db: Database | None = None,
    paths: AppPaths | None = None,
    include_disabled: bool = False,
) -> HealthScanReport:
    """Scan `Mods/` (and optionally disabled staged mods) for wrong-game, corrupt, or stray files."""
    mods_root = mods_dir.expanduser()
    report = HealthScanReport(mods_dir=mods_root)

    # Map relative deployed Mods/ paths to owning mod slug when DB is provided.
    owner_by_rel: dict[str, tuple[str, bool]] = {}
    all_mods = db.list_mods() if db is not None else []
    for mod in all_mods:
        for mf in mod.files:
            owner_by_rel[mf.rel_mods_path.lower()] = (mod.slug, mod.enabled)

    if mods_root.is_dir():
        for root_str, _dirnames, filenames in os.walk(mods_root, followlinks=False):
            root_path = Path(root_str)
            for fname in sorted(filenames):
                fpath = root_path / fname
                if fpath.is_symlink() and not fpath.exists():
                    continue
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(mods_root)
                rel_str = rel.as_posix()
                if fname.lower() == "resource.cfg" and rel.parent == Path("."):
                    continue

                owner_slug, owner_enabled = owner_by_rel.get(rel_str.lower(), (None, True))
                ftype = classify_file(rel)

                if ftype == "package":
                    report.scanned_packages += 1
                    issue = inspect_package_file(
                        fpath,
                        rel_path=rel_str,
                        owner_slug=owner_slug,
                        owner_enabled=owner_enabled,
                    )
                    if issue is not None:
                        report.issues.append(issue)
                elif ftype == "ts4script":
                    report.scanned_scripts += 1
                    issue = inspect_script_file(
                        fpath,
                        rel_path=rel_str,
                        owner_slug=owner_slug,
                        owner_enabled=owner_enabled,
                    )
                    if issue is not None:
                        report.issues.append(issue)
                elif ftype == "archive":
                    try:
                        sz = fpath.stat().st_size
                    except OSError:
                        sz = 0
                    report.issues.append(
                        HealthIssue(
                            code="STRAY_ARCHIVE",
                            severity="warn",
                            rel_path=rel_str,
                            abs_path=fpath,
                            size_bytes=sz,
                            title="Unextracted archive inside Mods/",
                            detail=f"The Sims 4 ignores archive files ({fpath.suffix}) inside Mods/.",
                            hint="Extract it or install with `llamapkg add`, then move the stray archive to Trash.",
                            owner_slug=owner_slug,
                            owner_enabled=owner_enabled,
                        )
                    )

    if include_disabled and db is not None and paths is not None:
        for mod in all_mods:
            if mod.enabled:
                continue
            stage_dir = paths.staging_dir / mod.staging_path
            for mf in mod.files:
                sp = stage_dir / mf.rel_stage_path
                if not sp.is_file():
                    continue
                rel_label = f"[disabled] {mf.rel_mods_path}"
                if mf.file_type == "package":
                    report.scanned_packages += 1
                    issue = inspect_package_file(
                        sp,
                        rel_path=rel_label,
                        owner_slug=mod.slug,
                        owner_enabled=False,
                    )
                    if issue is not None:
                        report.issues.append(issue)
                elif mf.file_type == "ts4script":
                    report.scanned_scripts += 1
                    issue = inspect_script_file(
                        sp,
                        rel_path=rel_label,
                        owner_slug=mod.slug,
                        owner_enabled=False,
                    )
                    if issue is not None:
                        report.issues.append(issue)

    # Sort errors first, then by code & path for clean readability.
    report.issues.sort(key=lambda i: (0 if i.severity == "error" else 1, i.code, i.rel_path.lower()))
    return report


def trash_health_issues(
    issues: list[HealthIssue],
    *,
    mods_dir: Path,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    permanent: bool = False,
) -> HealthCleanupResult:
    """Safely move selected broken/wrong-game/stray items to recoverable Trash."""
    res = HealthCleanupResult()
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)
    seen_mods: set[str] = set()
    seen_paths: set[Path] = set()

    for issue in issues:
        if issue.owner_slug:
            if issue.owner_slug in seen_mods:
                continue
            seen_mods.add(issue.owner_slug)
            mod = db.get_mod(issue.owner_slug)
            if mod is None:
                res.skipped.append(issue.rel_path)
                continue
            mod_bytes = sum(f.size_bytes for f in mod.files) or issue.size_bytes
            manager.remove(mod.slug, permanent=permanent)
            res.removed_mods.append(mod.slug)
            res.reclaimed_bytes += mod_bytes
        else:
            target = issue.abs_path
            if target in seen_paths or not target.exists():
                res.skipped.append(issue.rel_path)
                continue
            seen_paths.add(target)
            sz = issue.size_bytes
            if permanent:
                target.unlink(missing_ok=True)
            else:
                trash_unmanaged_mod_file(target, mods_dir=mods_dir, paths=paths)
            res.removed_unmanaged_files.append(issue.rel_path)
            res.reclaimed_bytes += sz

    return res
