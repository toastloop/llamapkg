# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Core data models shared across LlamaPkg library, providers, and CLI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

DeployMode = Literal["symlink", "hardlink", "copy"]
Severity = Literal["ok", "warn", "error"]
FileType = Literal["package", "ts4script", "tray", "archive", "junk", "other"]

DEFAULT_LOAD_PRIORITY = 500
MIN_LOAD_PRIORITY = 100
MAX_LOAD_PRIORITY = 9999


@dataclass(slots=True)
class DetectedPrefix:
    """A discovered Sims 4 Wine/Proton prefix or Mods directory."""

    source_kind: str
    mods_dir: Path
    game_data_dir: Path
    prefix_root: Path | None = None
    has_mods_dir: bool = False
    has_resource_cfg: bool = False
    has_options_ini: bool = False
    has_thumbcache: bool = False
    is_flatpak: bool = False
    filesystem_type: str | None = None
    symlink_warning: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_kind": self.source_kind,
            "mods_dir": str(self.mods_dir),
            "game_data_dir": str(self.game_data_dir),
            "prefix_root": str(self.prefix_root) if self.prefix_root else None,
            "has_mods_dir": self.has_mods_dir,
            "has_resource_cfg": self.has_resource_cfg,
            "has_options_ini": self.has_options_ini,
            "has_thumbcache": self.has_thumbcache,
            "is_flatpak": self.is_flatpak,
            "filesystem_type": self.filesystem_type,
            "symlink_warning": self.symlink_warning,
        }


@dataclass(slots=True)
class ModFileRecord:
    """A single file belonging to a staged mod."""

    rel_stage_path: str
    rel_mods_path: str
    file_type: str
    sha256: str
    size_bytes: int
    id: int | None = None
    mod_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ModRecord:
    """A mod package tracked in the LlamaPkg SQLite store."""

    slug: str
    name: str
    version: str
    enabled: bool
    source_provider: str
    staging_path: str
    deploy_mode: str
    installed_at: str
    updated_at: str
    id: int | None = None
    source_id: str | None = None
    source_file_id: str | None = None
    source_url: str | None = None
    source_meta: dict[str, Any] = field(default_factory=dict)
    category: str | None = None
    categories: list[str] = field(default_factory=list)
    archive_sha256: str | None = None
    notes: str | None = None
    requires: list[str] = field(default_factory=list)
    game_version: str | None = None
    load_priority: int = DEFAULT_LOAD_PRIORITY
    files: list[ModFileRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        try:
            prio = int(self.load_priority)
        except (TypeError, ValueError):
            prio = DEFAULT_LOAD_PRIORITY
        self.load_priority = max(MIN_LOAD_PRIORITY, min(MAX_LOAD_PRIORITY, prio))
        if self.categories:
            cleaned = sorted({str(c).strip().lower() for c in self.categories if str(c).strip()})
            self.categories = cleaned
            self.category = cleaned[0] if cleaned else None
        elif self.category:
            cat = str(self.category).strip().lower()
            self.category = cat or None
            self.categories = [cat] if cat else []
        if self.requires:
            own = self.slug.lower()
            self.requires = sorted(
                {str(r).strip().lower() for r in self.requires if str(r).strip() and str(r).strip().lower() != own}
            )

    @property
    def alt_links(self) -> list[dict[str, str]]:
        """Secondary mod links (`[{label, provider, url}]`) stored inside `source_meta`."""
        raw = self.source_meta.get("alt_links") if isinstance(self.source_meta, dict) else None
        if not isinstance(raw, list):
            return []
        cleaned: list[dict[str, str]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            label = str(item.get("label") or "").strip() or url
            provider = str(item.get("provider") or "web").strip().lower() or "web"
            cleaned.append({"label": label, "provider": provider, "url": url})
        return cleaned

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["files"] = [f.to_dict() for f in self.files]
        data["alt_links"] = self.alt_links
        return data


@dataclass(slots=True)
class InstallReport:
    """Summary of staging and deploying a mod."""

    mod: ModRecord
    deployed_count: int = 0
    hoisted_scripts: list[tuple[str, str]] = field(default_factory=list)
    skipped_tray_files: list[str] = field(default_factory=list)
    ignored_junk_count: int = 0
    warnings: list[str] = field(default_factory=list)
    rollback_snapshot_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "mod": self.mod.to_dict(),
            "deployed_count": self.deployed_count,
            "hoisted_scripts": [
                {"original": orig, "deployed": dep} for orig, dep in self.hoisted_scripts
            ],
            "skipped_tray_files": list(self.skipped_tray_files),
            "ignored_junk_count": self.ignored_junk_count,
            "warnings": list(self.warnings),
        }
        if self.rollback_snapshot_id:
            payload["rollback_snapshot_id"] = self.rollback_snapshot_id
        return payload


@dataclass(slots=True)
class DoctorFinding:
    """A single diagnostic check result from `llamapkg doctor`."""

    severity: Severity
    code: str
    title: str
    detail: str
    path: str | None = None
    hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DoctorReport:
    """Aggregated diagnostic report for a Sims 4 Mods setup."""

    mods_dir: Path
    game_data_dir: Path | None
    findings: list[DoctorFinding] = field(default_factory=list)
    fixed_actions: list[str] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warn")

    @property
    def ok_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "ok")

    def to_dict(self) -> dict[str, Any]:
        return {
            "mods_dir": str(self.mods_dir),
            "game_data_dir": str(self.game_data_dir) if self.game_data_dir else None,
            "summary": {
                "errors": self.error_count,
                "warnings": self.warning_count,
                "ok": self.ok_count,
            },
            "findings": [f.to_dict() for f in self.findings],
            "fixed_actions": list(self.fixed_actions),
        }
