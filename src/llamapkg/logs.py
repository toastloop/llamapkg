# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 lastException / lastUIException parser and mod attribution engine."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from llamapkg.config import AppPaths
from llamapkg.db import Database
from llamapkg.models import ModRecord
from llamapkg.net import safe_xml_fromstring

LOG_GLOBS = (
    "lastException*.txt",
    "lastUIException*.txt",
    "lastCrash*.txt",
)

_FRAME_RE = re.compile(
    r'File\s+"([^"]+)"\s*,\s*line\s+(\d+)(?:\s*,\s*in\s+([^\r\n]+))?',
    re.IGNORECASE,
)
_EXCEPTION_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning|Exit|Interrupt)\b.*)$"
)
_TS4SCRIPT_RE = re.compile(r"([^/\\]+\.ts4script)", re.IGNORECASE)
_EA_FRAME_PREFIXES = (
    "t:\\ingame\\gameplay\\scripts\\",
    "t:/ingame/gameplay/scripts/",
    "e:\\builds\\sims4\\",
    "c:\\builds\\sims4\\",
)


@dataclass(slots=True)
class LogFileEntry:
    """Metadata for a discovered Sims 4 exception/crash log file."""

    path: Path
    kind: str  # "exception" | "ui-exception" | "crash"
    size_bytes: int
    modified_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "name": self.path.name,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at,
        }


@dataclass(slots=True)
class TracebackFrame:
    """A single Python stack frame parsed from a Sims 4 exception report."""

    file_path: str
    line: int
    function: str | None = None
    is_base_game: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ModMatch:
    """Attribution linking a traceback frame or script name to an installed LlamaPkg mod."""

    slug: str
    name: str
    enabled: bool
    matched_by: str  # "ts4script-path" | "mods-path" | "script-module"
    evidence: str
    script_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ExceptionReport:
    """A single `<report>` entry extracted from a Sims 4 lastException file."""

    index: int
    timestamp: str | None
    game_version: str | None
    category_id: str | None
    exception_summary: str
    frames: list[TracebackFrame] = field(default_factory=list)
    mod_frames: list[TracebackFrame] = field(default_factory=list)
    suspected_mods: list[ModMatch] = field(default_factory=list)
    unmatched_scripts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "game_version": self.game_version,
            "category_id": self.category_id,
            "exception_summary": self.exception_summary,
            "frames": [f.to_dict() for f in self.frames],
            "mod_frames": [f.to_dict() for f in self.mod_frames],
            "suspected_mods": [m.to_dict() for m in self.suspected_mods],
            "unmatched_scripts": list(self.unmatched_scripts),
        }


@dataclass(slots=True)
class LogInspectionResult:
    """Aggregated analysis of a single Sims 4 exception log file."""

    log_file: Path
    kind: str
    game_version: str | None
    total_reports: int
    reports: list[ExceptionReport] = field(default_factory=list)
    suspected_mods: list[ModMatch] = field(default_factory=list)
    unmatched_scripts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "log_file": str(self.log_file),
            "kind": self.kind,
            "game_version": self.game_version,
            "total_reports": self.total_reports,
            "suspected_mods": [m.to_dict() for m in self.suspected_mods],
            "unmatched_scripts": list(self.unmatched_scripts),
            "reports": [r.to_dict() for r in self.reports],
        }


def _classify_log_kind(filename: str) -> str:
    lower = filename.lower()
    if "uiexception" in lower:
        return "ui-exception"
    if "crash" in lower:
        return "crash"
    return "exception"


def discover_log_files(game_data_dir: Path) -> list[LogFileEntry]:
    """Return all Sims 4 lastException/lastUIException/lastCrash files, newest first."""
    if not game_data_dir.is_dir():
        return []
    seen: set[Path] = set()
    entries: list[tuple[float, LogFileEntry]] = []
    for pattern in LOG_GLOBS:
        for path in game_data_dir.glob(pattern):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            try:
                st = path.stat()
            except OSError:
                continue
            mtime_iso = (
                datetime.fromtimestamp(st.st_mtime, tz=UTC)
                .replace(microsecond=0)
                .isoformat()
            )
            entries.append(
                (
                    st.st_mtime,
                    LogFileEntry(
                        path=path,
                        kind=_classify_log_kind(path.name),
                        size_bytes=st.st_size,
                        modified_at=mtime_iso,
                    ),
                )
            )
    entries.sort(key=lambda item: (-item[0], item[1].path.name.lower()))
    return [entry for _, entry in entries]


def clear_log_files(game_data_dir: Path) -> list[Path]:
    """Delete Sims 4 lastException / lastUIException / lastCrash files safely."""
    removed: list[Path] = []
    for entry in discover_log_files(game_data_dir):
        try:
            entry.path.unlink()
            removed.append(entry.path)
        except OSError:
            pass
    return removed


def _is_base_game_frame(raw_path: str) -> bool:
    norm = raw_path.strip().lower().replace("\\", "/")
    for prefix in _EA_FRAME_PREFIXES:
        if norm.startswith(prefix.replace("\\", "/")):
            return True
    if "/scripts/core/" in norm or "/scripts/lib/" in norm or "/scripts/server/" in norm:
        if ".ts4script" not in norm and "/mods/" not in norm:
            return True
    return False


def _extract_exception_summary(desync_text: str) -> str:
    lines = [line.strip() for line in desync_text.splitlines() if line.strip()]
    for line in reversed(lines):
        m = _EXCEPTION_LINE_RE.match(line)
        if m:
            return m.group(1)
    return lines[-1] if lines else "(no exception summary)"


def _parse_frames(text: str) -> list[TracebackFrame]:
    frames: list[TracebackFrame] = []
    for match in _FRAME_RE.finditer(text):
        raw_path = match.group(1).strip()
        line_no = int(match.group(2))
        func = match.group(3).strip() if match.group(3) else None
        frames.append(
            TracebackFrame(
                file_path=raw_path,
                line=line_no,
                function=func,
                is_base_game=_is_base_game_frame(raw_path),
            )
        )
    return frames


class _ModScriptIndex:
    """Lookup index mapping .ts4script names, Mods paths, and inner Python modules to mods."""

    def __init__(self, mods: list[ModRecord], staging_dir: Path) -> None:
        self.mods_by_slug: dict[str, ModRecord] = {m.slug: m for m in mods}
        self.by_script_name: dict[str, list[tuple[ModRecord, str]]] = defaultdict(list)
        self.by_mods_rel: dict[str, list[tuple[ModRecord, str]]] = defaultdict(list)
        self.by_module_rel: dict[str, list[tuple[ModRecord, str]]] = defaultdict(list)
        self.by_module_basename: dict[str, list[tuple[ModRecord, str]]] = defaultdict(list)
        self._build(mods, staging_dir)

    def _build(self, mods: list[ModRecord], staging_dir: Path) -> None:
        for mod in mods:
            stage_root = staging_dir / mod.staging_path
            for mf in mod.files:
                rel_lower = mf.rel_mods_path.lower().replace("\\", "/")
                self.by_mods_rel[rel_lower].append((mod, mf.rel_mods_path))
                if mf.file_type != "ts4script":
                    continue
                script_name = Path(mf.rel_mods_path).name.lower()
                self.by_script_name[script_name].append((mod, mf.rel_mods_path))

                # Inspect the staged .ts4script (which is a ZIP archive) for inner .py/.pyc modules.
                staged_file = stage_root / mf.rel_stage_path
                if staged_file.is_file():
                    self._index_ts4script_zip(staged_file, mod, mf.rel_mods_path)

    def _index_ts4script_zip(self, zip_path: Path, mod: ModRecord, script_rel: str) -> None:
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for name in zf.namelist():
                    norm = name.replace("\\", "/").lstrip("/")
                    lower = norm.lower()
                    if lower.endswith(".pyc"):
                        py_equiv = lower[:-1]  # .pyc -> .py
                    elif lower.endswith(".py"):
                        py_equiv = lower
                    else:
                        continue
                    self.by_module_rel[py_equiv].append((mod, script_rel))
                    base = Path(py_equiv).name
                    if base != "__init__.py":
                        self.by_module_basename[base].append((mod, script_rel))
        except (OSError, zipfile.BadZipFile):
            pass

    def attribute_frames(
        self,
        frames: list[TracebackFrame],
        category_id: str | None = None,
    ) -> tuple[list[ModMatch], list[str]]:
        matches_by_slug: dict[str, ModMatch] = {}
        unmatched_scripts: list[str] = []
        seen_unmatched: set[str] = set()

        def _record(mod: ModRecord, matched_by: str, evidence: str, script_file: str | None) -> None:
            if mod.slug not in matches_by_slug:
                matches_by_slug[mod.slug] = ModMatch(
                    slug=mod.slug,
                    name=mod.name,
                    enabled=mod.enabled,
                    matched_by=matched_by,
                    evidence=evidence,
                    script_file=script_file,
                )

        # Inspect non-base-game frames (preferring innermost / last frames first).
        candidate_frames = [f for f in reversed(frames) if not f.is_base_game]

        for frame in candidate_frames:
            norm = frame.file_path.replace("\\", "/")
            lower = norm.lower()

            # 1. Explicit `.ts4script` filename in the frame path.
            ts4_match = _TS4SCRIPT_RE.search(norm)
            if ts4_match:
                script_name = ts4_match.group(1)
                owners = self.by_script_name.get(script_name.lower())
                if owners:
                    for mod, script_rel in owners:
                        _record(mod, "ts4script-path", script_name, script_rel)
                    continue
                if script_name.lower() not in seen_unmatched:
                    seen_unmatched.add(script_name.lower())
                    unmatched_scripts.append(script_name)

            # 2. Explicit `Mods/<rel_path>` reference.
            mods_idx = lower.find("/mods/")
            if mods_idx != -1:
                after_mods = lower[mods_idx + len("/mods/") :]
                # Strip inner .py path after `.ts4script/` if present.
                if ".ts4script/" in after_mods:
                    after_mods = after_mods.split(".ts4script/", 1)[0] + ".ts4script"
                owners = self.by_mods_rel.get(after_mods)
                if owners:
                    for mod, rel_path in owners:
                        _record(mod, "mods-path", after_mods, rel_path)
                    continue

            # 3. Inner Python module path/basename matched against staged `.ts4script` ZIP contents!
            if lower.endswith(".py") or lower.endswith(".pyc"):
                py_lower = lower[:-1] if lower.endswith(".pyc") else lower
                # Try matching suffix path segments first (more specific than basename alone).
                parts = [p for p in py_lower.split("/") if p]
                matched_module = False
                for start in range(len(parts)):
                    suffix = "/".join(parts[start:])
                    owners = self.by_module_rel.get(suffix)
                    if owners:
                        for mod, script_rel in owners:
                            _record(mod, "script-module", suffix, script_rel)
                        matched_module = True
                        break
                if matched_module:
                    continue

                base = Path(py_lower).name
                if base != "__init__.py":
                    owners = self.by_module_basename.get(base)
                    if owners:
                        for mod, script_rel in owners:
                            _record(mod, "script-module", base, script_rel)

        # Fallback: also check `<categoryid>` (e.g. `mc_injections.py:142`) if nothing matched yet.
        if not matches_by_slug and category_id:
            cat_file = category_id.split(":", 1)[0].strip().lower()
            if cat_file.endswith(".py"):
                owners = self.by_module_basename.get(cat_file)
                if owners:
                    for mod, script_rel in owners:
                        _record(mod, "script-module", cat_file, script_rel)

        return list(matches_by_slug.values()), unmatched_scripts


def _parse_xml_reports(raw_text: str) -> list[dict[str, str | None]]:
    """Parse Sims 4 XML `<report>` elements, falling back gracefully on malformed XML."""
    try:
        root = safe_xml_fromstring(raw_text)
    except (ET.ParseError, ValueError):
        # Sims 4 occasionally omits closing tags on crashes; try wrapping or fallback.
        try:
            root = safe_xml_fromstring(f"<root>{raw_text}</root>")
        except (ET.ParseError, ValueError):
            return [
                {
                    "timestamp": None,
                    "game_version": None,
                    "category_id": None,
                    "desyncdata": raw_text,
                }
            ]

    parsed: list[dict[str, str | None]] = []
    report_elems = [elem for elem in root.iter() if elem.tag.lower() == "report"]
    if not report_elems:
        return [
            {
                "timestamp": None,
                "game_version": None,
                "category_id": None,
                "desyncdata": raw_text,
            }
        ]

    for rep in report_elems:
        fields: dict[str, str | None] = {
            "timestamp": None,
            "game_version": None,
            "category_id": None,
            "desyncdata": "",
        }
        for child in rep:
            tag = child.tag.lower()
            text = (child.text or "").strip()
            if tag == "datetime" and text:
                fields["timestamp"] = text
            elif tag == "gameversion" and text:
                fields["game_version"] = text
            elif tag == "categoryid" and text:
                fields["category_id"] = text
            elif tag == "desyncdata" and text:
                fields["desyncdata"] = text
        parsed.append(fields)
    return parsed


def inspect_log_file(
    log_path: Path,
    *,
    db: Database,
    paths: AppPaths,
    all_reports: bool = False,
) -> LogInspectionResult:
    """Parse a Sims 4 lastException/lastUIException log and attribute frames to installed mods."""
    log_path = log_path.expanduser()
    if not log_path.is_file():
        raise FileNotFoundError(f"Log file does not exist: {log_path}")

    raw_text = log_path.read_text(encoding="utf-8", errors="replace")
    raw_reports = _parse_xml_reports(raw_text)

    index = _ModScriptIndex(db.list_mods(), paths.staging_dir)

    built_reports: list[ExceptionReport] = []
    agg_mods: dict[str, ModMatch] = {}
    agg_unmatched: list[str] = []
    seen_unmatched: set[str] = set()
    game_version: str | None = None

    for idx, raw in enumerate(raw_reports, start=1):
        desync = raw.get("desyncdata") or ""
        gver = raw.get("game_version")
        if gver and not game_version:
            game_version = gver
        frames = _parse_frames(desync)
        mod_frames = [f for f in frames if not f.is_base_game]
        suspected, unmatched = index.attribute_frames(frames, category_id=raw.get("category_id"))

        for m in suspected:
            agg_mods.setdefault(m.slug, m)
        for u in unmatched:
            if u.lower() not in seen_unmatched:
                seen_unmatched.add(u.lower())
                agg_unmatched.append(u)

        built_reports.append(
            ExceptionReport(
                index=idx,
                timestamp=raw.get("timestamp"),
                game_version=gver,
                category_id=raw.get("category_id"),
                exception_summary=_extract_exception_summary(desync),
                frames=frames,
                mod_frames=mod_frames,
                suspected_mods=suspected,
                unmatched_scripts=unmatched,
            )
        )

    selected = built_reports if all_reports else built_reports[-3:]
    return LogInspectionResult(
        log_file=log_path,
        kind=_classify_log_kind(log_path.name),
        game_version=game_version,
        total_reports=len(built_reports),
        reports=selected,
        suspected_mods=list(agg_mods.values()),
        unmatched_scripts=agg_unmatched,
    )
