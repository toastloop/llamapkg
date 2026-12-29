# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Browser handoff and hash-verified ~/Downloads scanner for manual-download mods."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any
import webbrowser

from llamapkg.archives import md5_file, sha1_file, sha256_file
from llamapkg.config import AppConfig
from llamapkg.providers.base import RemoteFile

PARTIAL_DOWNLOAD_SUFFIXES = frozenset({".crdownload", ".part", ".tmp", ".download", ".partial"})
CANDIDATE_EXTENSIONS = frozenset({".zip", ".7z", ".rar", ".package", ".ts4script"})
_XDG_DOWNLOAD_RE = re.compile(r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"([^"]+)"\s*$')


@dataclass(slots=True)
class DownloadMatch:
    """A locally downloaded archive verified against remote file metadata."""

    path: Path
    verified_by: str  # "sha1" | "md5" | "filename" | "pattern+new-sha256"
    sha1: str | None = None
    md5: str | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data


def resolve_browser_downloads_dir(
    config: AppConfig,
    *,
    explicit: Path | None = None,
    env: dict[str, str] | None = None,
    platform: str | None = None,
) -> Path:
    """Resolve the user's browser downloads directory across Linux, macOS, and Windows."""
    if explicit is not None:
        return explicit.expanduser()
    if config.browser_downloads_dir is not None:
        return config.browser_downloads_dir.expanduser()

    environ = os.environ if env is None else env
    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        home = Path(
            environ.get("USERPROFILE") or environ.get("HOME") or str(Path.home())
        ).expanduser()
        return home / "Downloads"

    home = Path(environ.get("HOME", str(Path.home()))).expanduser()

    if environ.get("XDG_DOWNLOAD_DIR"):
        return Path(environ["XDG_DOWNLOAD_DIR"]).expanduser()

    xdg_config = Path(environ.get("XDG_CONFIG_HOME") or (home / ".config")).expanduser()
    user_dirs = xdg_config / "user-dirs.dirs"
    if user_dirs.is_file():
        try:
            for line in user_dirs.read_text(encoding="utf-8", errors="replace").splitlines():
                m = _XDG_DOWNLOAD_RE.match(line)
                if m:
                    raw = m.group(1).replace("$HOME", str(home))
                    return Path(raw).expanduser()
        except OSError:
            pass

    return home / "Downloads"


def open_in_browser(url: str, *, platform: str | None = None) -> tuple[bool, str]:
    """Open an official download page in the user's desktop browser."""
    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        startfile = getattr(os, "startfile", None)
        if startfile is not None:
            try:
                startfile(url)
                return True, f"Opened {url} via Windows shell"
            except OSError:
                pass
    elif plat == "darwin":
        mac_open = shutil.which("open")
        if mac_open:
            try:
                subprocess.Popen(
                    [mac_open, url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Opened {url} via open"
            except OSError as exc:
                return False, f"Failed to launch open: {exc}"
    else:
        xdg_open = shutil.which("xdg-open")
        if xdg_open:
            try:
                subprocess.Popen(
                    [xdg_open, url],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Opened {url} via xdg-open"
            except OSError as exc:
                return False, f"Failed to launch xdg-open: {exc}"

    try:
        opened = webbrowser.open(url, new=2)
        if opened:
            return True, f"Opened {url} in default browser"
        return False, f"Could not open browser automatically; visit {url}"
    except Exception as exc:
        return False, f"Failed to open browser: {exc}"


def open_in_file_manager(path: Path, *, platform: str | None = None) -> tuple[bool, str]:
    """Open a local directory in the desktop's default file manager."""
    target = path.expanduser()
    if not target.exists():
        return False, f"Folder does not exist yet: {target}"

    plat = (platform or sys.platform).lower()
    if plat.startswith("win"):
        startfile = getattr(os, "startfile", None)
        if startfile is not None:
            try:
                startfile(str(target))
                return True, f"Opened {target} in File Explorer"
            except OSError as exc:
                return False, f"Failed to open File Explorer: {exc}"
        explorer = shutil.which("explorer")
        if explorer:
            try:
                subprocess.Popen([explorer, str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True, f"Opened {target} via explorer"
            except OSError as exc:
                return False, f"Failed to launch explorer: {exc}"
    elif plat == "darwin":
        mac_open = shutil.which("open")
        if mac_open:
            try:
                subprocess.Popen(
                    [mac_open, str(target)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Opened {target} in Finder"
            except OSError as exc:
                return False, f"Failed to launch Finder (open): {exc}"
    else:
        for launcher in ("xdg-open", "gio"):
            exe = shutil.which(launcher)
            if not exe:
                continue
            cmd = [exe, "open", str(target)] if launcher == "gio" else [exe, str(target)]
            try:
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True, f"Opened {target} via {launcher}"
            except OSError as exc:
                return False, f"Failed to launch {launcher}: {exc}"

    try:
        if webbrowser.open(target.as_uri()):
            return True, f"Opened {target}"
    except Exception as exc:
        return False, f"Failed to open folder: {exc}"
    return False, f"Could not find a system file manager launcher to open {target}"


def _is_partial_download(path: Path) -> bool:
    name_lower = path.name.lower()
    return any(name_lower.endswith(sfx) for sfx in PARTIAL_DOWNLOAD_SUFFIXES)


def verify_file_against_remote(path: Path, target_file: RemoteFile) -> DownloadMatch | None:
    """Verify whether `path` matches `target_file` by hash (preferred) or safe filename."""
    if not path.is_file() or _is_partial_download(path):
        return None

    try:
        size = path.stat().st_size
    except OSError:
        return None

    if size == 0:
        return None

    # Fast-reject when remote file length is known and disagrees.
    if target_file.file_length is not None and size != target_file.file_length:
        return None

    has_remote_hash = bool(target_file.sha1 or target_file.md5)

    if has_remote_hash:
        local_sha1: str | None = None
        local_md5: str | None = None
        if target_file.sha1:
            local_sha1 = sha1_file(path).lower()
            if local_sha1 == target_file.sha1.lower():
                return DownloadMatch(path=path, verified_by="sha1", sha1=local_sha1)
            return None
        if target_file.md5:
            local_md5 = md5_file(path).lower()
            if local_md5 == target_file.md5.lower():
                return DownloadMatch(path=path, verified_by="md5", md5=local_md5)
            return None

    # Fallback ONLY when the remote provider did not publish any hash for this file.
    if target_file.file_name and path.name.lower() == target_file.file_name.lower():
        return DownloadMatch(path=path, verified_by="filename")

    return None


def find_matching_download(
    downloads_dir: Path,
    target_file: RemoteFile,
) -> DownloadMatch | None:
    """Scan `downloads_dir` (newest files first) for a hash-verified match to `target_file`."""
    if not downloads_dir.is_dir():
        return None

    candidates: list[tuple[float, Path]] = []
    try:
        for entry in downloads_dir.iterdir():
            if not entry.is_file() or _is_partial_download(entry):
                continue
            if (
                entry.suffix.lower() not in CANDIDATE_EXTENSIONS
                and (not target_file.file_name or entry.name.lower() != target_file.file_name.lower())
            ):
                continue
            try:
                mtime = entry.stat().st_mtime
            except OSError:
                continue
            candidates.append((mtime, entry))
    except OSError:
        return None

    # Prefer exact filename match first (if present), then newest files first.
    target_name_lower = (target_file.file_name or "").lower()
    candidates.sort(
        key=lambda item: (0 if item[1].name.lower() == target_name_lower else 1, -item[0])
    )

    for _, candidate in candidates:
        match = verify_file_against_remote(candidate, target_file)
        if match is not None:
            return match
    return None


def wait_for_matching_download(
    downloads_dir: Path,
    target_file: RemoteFile,
    *,
    timeout_seconds: float = 180.0,
    poll_interval: float = 1.0,
    stability_delay: float = 0.25,
) -> DownloadMatch | None:
    """Wait until a completed, verified download matching `target_file` appears in `downloads_dir`."""
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        match = find_matching_download(downloads_dir, target_file)
        if match is not None:
            # Ensure the browser has finished flushing the file.
            try:
                size_before = match.path.stat().st_size
                if stability_delay > 0:
                    time.sleep(stability_delay)
                size_after = match.path.stat().st_size
                if size_before == size_after:
                    reverified = verify_file_against_remote(match.path, target_file)
                    if reverified is not None:
                        return reverified
            except OSError:
                pass

        if time.monotonic() >= deadline:
            return None
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, max(0.0, remaining)))


def find_matching_pattern_download(
    downloads_dir: Path,
    file_pattern: str,
    *,
    exclude_sha256: str | None = None,
    min_mtime: float | None = None,
) -> DownloadMatch | None:
    """Find the newest completed mod archive in `downloads_dir` matching `file_pattern`.

    Skips partial browser downloads and any file whose SHA-256 matches `exclude_sha256`
    (preventing accidental re-import of the currently installed version).
    """
    if not downloads_dir.is_dir():
        return None

    pat_lower = file_pattern.strip().lower() or "*"
    candidates: list[tuple[float, Path]] = []
    try:
        for entry in downloads_dir.iterdir():
            if not entry.is_file() or _is_partial_download(entry):
                continue
            if entry.suffix.lower() not in CANDIDATE_EXTENSIONS:
                continue
            if not fnmatch.fnmatch(entry.name.lower(), pat_lower):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size == 0:
                continue
            if min_mtime is not None and st.st_mtime < min_mtime:
                continue
            candidates.append((st.st_mtime, entry))
    except OSError:
        return None

    candidates.sort(key=lambda item: -item[0])
    exclude_norm = exclude_sha256.lower() if exclude_sha256 else None

    for _, candidate in candidates:
        try:
            digest = sha256_file(candidate).lower()
        except OSError:
            continue
        if exclude_norm and digest == exclude_norm:
            continue
        return DownloadMatch(
            path=candidate,
            verified_by="pattern+new-sha256" if exclude_norm else "pattern",
            sha256=digest,
        )
    return None


def wait_for_matching_pattern_download(
    downloads_dir: Path,
    file_pattern: str,
    *,
    exclude_sha256: str | None = None,
    min_mtime: float | None = None,
    timeout_seconds: float = 180.0,
    poll_interval: float = 1.0,
    stability_delay: float = 0.25,
) -> DownloadMatch | None:
    """Wait for a newly downloaded archive matching `file_pattern` to finish saving."""
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        match = find_matching_pattern_download(
            downloads_dir,
            file_pattern,
            exclude_sha256=exclude_sha256,
            min_mtime=min_mtime,
        )
        if match is not None:
            try:
                size_before = match.path.stat().st_size
                if stability_delay > 0:
                    time.sleep(stability_delay)
                size_after = match.path.stat().st_size
                if size_before == size_after:
                    final_sha = sha256_file(match.path).lower()
                    if not (exclude_sha256 and final_sha == exclude_sha256.lower()):
                        return DownloadMatch(
                            path=match.path,
                            verified_by=match.verified_by,
                            sha256=final_sha,
                        )
            except OSError:
                pass

        if time.monotonic() >= deadline:
            return None
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, max(0.0, remaining)))
