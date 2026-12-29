# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Safe archive extraction, file classification, and hashing utilities."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from llamapkg.models import FileType

TRAY_EXTENSIONS = frozenset(
    {
        ".trayitem",
        ".blueprint",
        ".bpi",
        ".householdbinary",
        ".sgi",
        ".hhi",
        ".room",
        ".rmi",
    }
)
ARCHIVE_EXTENSIONS = frozenset({".zip", ".7z", ".rar"})
JUNK_FILENAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})

_SLUG_UNSAFE_RE = re.compile(r"[^a-z0-9._-]+")
_SLUG_DASH_RE = re.compile(r"-{2,}")


class ArchiveError(RuntimeError):
    """Raised when extracting or validating a mod archive fails."""


def _hash_file(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file using streaming reads."""
    return _hash_file(path, "sha256")


def sha1_file(path: Path) -> str:
    """Compute hex SHA-1 digest of a file using streaming reads."""
    return _hash_file(path, "sha1")


def md5_file(path: Path) -> str:
    """Compute hex MD5 digest of a file using streaming reads."""
    return _hash_file(path, "md5")


def normalize_slug(raw: str) -> str:
    """Normalize a mod name or filename into a clean lowercase package slug."""
    name = raw.strip()
    lower = name.lower()
    for ext in (".ts4script", ".package", ".zip", ".7z", ".rar"):
        if lower.endswith(ext):
            name = name[: -len(ext)]
            break
    slug = name.lower().replace(" ", "-").replace("_", "-")
    slug = _SLUG_UNSAFE_RE.sub("-", slug)
    slug = _SLUG_DASH_RE.sub("-", slug).strip("-.")
    if not slug:
        raise ValueError(f"Cannot derive a valid package slug from {raw!r}")
    return slug


def parse_categories(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Normalize, deduplicate, and sort category names from a string or iterable."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        for piece in raw.split(","):
            piece = piece.strip()
            if piece and piece.lower() not in {"(none)", "none", "-"}:
                tokens.append(piece)
    else:
        for item in raw:
            if not item:
                continue
            for piece in str(item).split(","):
                piece = piece.strip()
                if piece and piece.lower() not in {"(none)", "none", "-"}:
                    tokens.append(piece)
    seen: set[str] = set()
    result: list[str] = []
    for tok in tokens:
        slug = normalize_slug(tok)
        if slug not in seen:
            seen.add(slug)
            result.append(slug)
    return sorted(result)


def classify_file(path: Path) -> FileType:
    """Classify a file path inside a mod archive or Sims 4 Mods folder."""
    parts_lower = [p.lower() for p in path.parts]
    name_lower = path.name.lower()

    if "__macosx" in parts_lower or name_lower in JUNK_FILENAMES or name_lower.startswith("._"):
        return "junk"

    suffix = path.suffix.lower()
    if suffix == ".ts4script":
        return "ts4script"
    if suffix == ".package":
        return "package"
    if suffix in TRAY_EXTENSIONS:
        return "tray"
    if suffix in ARCHIVE_EXTENSIONS:
        return "archive"
    return "other"


def _ensure_within(base: Path, target: Path) -> Path:
    base_resolved = base.resolve()
    target_resolved = target.resolve()
    try:
        target_resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ArchiveError(
            f"Refusing to extract unsafe archive path escaping destination: {target}"
        ) from exc
    return target_resolved


def _extract_zip(archive_path: Path, dest_dir: Path) -> None:
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                # Reject Unix symlinks embedded in zip files.
                unix_mode = info.external_attr >> 16
                if (unix_mode & 0o170000) == 0o120000:
                    raise ArchiveError(
                        f"Refusing to extract symlink entry from archive: {info.filename}"
                    )
                if info.is_dir():
                    target = _ensure_within(dest_dir, dest_dir / info.filename)
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target = _ensure_within(dest_dir, dest_dir / info.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"Invalid or corrupted ZIP archive: {archive_path}") from exc


def _extract_with_7z(archive_path: Path, dest_dir: Path) -> None:
    binary = shutil.which("7z") or shutil.which("7zz")
    if not binary:
        if archive_path.suffix.lower() == ".rar" and shutil.which("unrar"):
            cmd = [shutil.which("unrar") or "unrar", "x", "-o+", str(archive_path), str(dest_dir)]
        else:
            raise ArchiveError(
                f"Cannot extract {archive_path.suffix} archive: neither `7z` nor `7zz` is installed."
            )
    else:
        cmd = [binary, "x", "-y", f"-o{dest_dir}", str(archive_path)]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        stderr = (proc.stderr or proc.stdout).strip()
        raise ArchiveError(
            f"Archive extraction failed ({Path(cmd[0]).name} exit {proc.returncode}): {stderr}"
        )

    # Post-extraction safety verification: reject symlinks or anything outside dest_dir.
    base_resolved = dest_dir.resolve()
    for path in dest_dir.rglob("*"):
        if path.is_symlink():
            raise ArchiveError(f"Refusing extracted symlink from untrusted archive: {path.name}")
        _ensure_within(base_resolved, path)


def extract_source(source_path: Path, dest_dir: Path) -> Path:
    """Extract an archive, copy a directory, or copy a single mod file into `dest_dir`."""
    if not source_path.exists():
        raise FileNotFoundError(f"Source path does not exist: {source_path}")

    dest_dir.mkdir(parents=True, exist_ok=True)

    if source_path.is_dir():
        for item in source_path.rglob("*"):
            rel = item.relative_to(source_path)
            target = _ensure_within(dest_dir, dest_dir / rel)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif item.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
        return dest_dir

    suffix = source_path.suffix.lower()
    if suffix == ".zip":
        _extract_zip(source_path, dest_dir)
    elif suffix in {".7z", ".rar"}:
        _extract_with_7z(source_path, dest_dir)
    elif suffix in {".package", ".ts4script"}:
        shutil.copy2(source_path, dest_dir / source_path.name)
    else:
        raise ArchiveError(
            f"Unsupported mod input {source_path.name!r}. "
            "Supported inputs: .zip, .7z, .rar, .package, .ts4script, or a folder."
        )
    return dest_dir


def unwrap_single_root(extract_dir: Path) -> Path:
    """Descend through redundant single-folder wrappers (ignoring junk like __MACOSX)."""
    current = extract_dir
    while True:
        children = [
            p
            for p in current.iterdir()
            if not (p.name == "__MACOSX" or p.name.lower() in JUNK_FILENAMES or p.name.startswith("._"))
        ]
        if len(children) == 1 and children[0].is_dir():
            current = children[0]
        else:
            break
    return current
