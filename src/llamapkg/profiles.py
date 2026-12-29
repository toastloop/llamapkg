# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Mod profiles (named enabled loadouts) and portable lockfile export/parsing."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from llamapkg import __app_name__, __version__
from llamapkg.archives import normalize_slug, parse_categories
from llamapkg.bisect import load_bisect_state
from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.installer import LlamaPkgError, ModManager
from llamapkg.models import DEFAULT_LOAD_PRIORITY, ModRecord

PROFILE_SCHEMA_VERSION = 1
LOCKFILE_SCHEMA_VERSION = 1


class ProfileError(LlamaPkgError):
    """Raised when a profile or lockfile operation fails."""


@dataclass(slots=True)
class ProfileSpec:
    """A named loadout recording which installed mod slugs should be enabled."""

    name: str
    enabled_mods: list[str]
    created_at: str
    updated_at: str
    description: str | None = None
    schema_version: int = PROFILE_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "name": self.name,
            "description": self.description,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "enabled_mods": list(self.enabled_mods),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ProfileSpec":
        return cls(
            schema_version=int(raw.get("schema_version", PROFILE_SCHEMA_VERSION)),
            name=str(raw["name"]),
            description=raw.get("description") or None,
            created_at=str(raw.get("created_at") or utc_now_iso()),
            updated_at=str(raw.get("updated_at") or utc_now_iso()),
            enabled_mods=sorted({str(s) for s in (raw.get("enabled_mods") or [])}),
        )


@dataclass(slots=True)
class ProfileApplyResult:
    """Summary of switching active Mods/ symlinks to a saved profile."""

    profile: ProfileSpec
    enabled_now: list[str] = field(default_factory=list)
    disabled_now: list[str] = field(default_factory=list)
    missing_mods: list[str] = field(default_factory=list)
    cache_cleared: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile.to_dict(),
            "enabled_now": list(self.enabled_now),
            "disabled_now": list(self.disabled_now),
            "missing_mods": list(self.missing_mods),
            "cache_cleared": self.cache_cleared,
        }


@dataclass(slots=True)
class LockfileModEntry:
    """Portable, path-free mod specification stored inside a LlamaPkg lockfile."""

    slug: str
    name: str
    version: str
    enabled: bool
    source_provider: str = "local"
    source_id: str | None = None
    source_file_id: str | None = None
    source_url: str | None = None
    source_meta: dict[str, Any] = field(default_factory=dict)
    category: str | None = None
    categories: list[str] = field(default_factory=list)
    archive_sha256: str | None = None
    load_priority: int = DEFAULT_LOAD_PRIORITY
    notes: str | None = None
    requires: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mod(cls, mod: ModRecord, *, enabled_override: bool | None = None) -> "LockfileModEntry":
        # Strip transient machine-local fields if any, keeping portable tracking metadata.
        portable_meta = dict(mod.source_meta or {})
        cats = list(mod.categories)
        return cls(
            slug=mod.slug,
            name=mod.name,
            version=mod.version,
            enabled=mod.enabled if enabled_override is None else enabled_override,
            source_provider=mod.source_provider,
            source_id=mod.source_id,
            source_file_id=mod.source_file_id,
            source_url=mod.source_url,
            source_meta=portable_meta,
            category=cats[0] if cats else None,
            categories=cats,
            archive_sha256=mod.archive_sha256,
            load_priority=mod.load_priority,
            notes=mod.notes,
            requires=list(mod.requires),
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "LockfileModEntry":
        meta = raw.get("source_meta")
        raw_cats = raw.get("categories")
        cats = parse_categories(raw_cats if raw_cats is not None else raw.get("category"))
        raw_prio = raw.get("load_priority", DEFAULT_LOAD_PRIORITY)
        try:
            prio = int(raw_prio)
        except (TypeError, ValueError):
            prio = DEFAULT_LOAD_PRIORITY
        raw_reqs = raw.get("requires")
        reqs = [str(r) for r in raw_reqs if str(r).strip()] if isinstance(raw_reqs, list) else []
        return cls(
            slug=normalize_slug(str(raw["slug"])),
            name=str(raw.get("name") or raw["slug"]),
            version=str(raw.get("version") or "local"),
            enabled=bool(raw.get("enabled", True)),
            source_provider=str(raw.get("source_provider") or "local"),
            source_id=raw.get("source_id") or None,
            source_file_id=raw.get("source_file_id") or None,
            source_url=raw.get("source_url") or None,
            source_meta=dict(meta) if isinstance(meta, dict) else {},
            category=cats[0] if cats else None,
            categories=cats,
            archive_sha256=raw.get("archive_sha256") or None,
            load_priority=prio,
            notes=str(raw["notes"]).strip() or None if raw.get("notes") else None,
            requires=reqs,
        )


@dataclass(slots=True)
class Lockfile:
    """Portable JSON lockfile or curated mod collection representing a Sims 4 mod setup."""

    exported_at: str
    mods: list[LockfileModEntry]
    profile: str | None = None
    title: str | None = None
    description: str | None = None
    schema_version: int = LOCKFILE_SCHEMA_VERSION
    app: str = __app_name__
    app_version: str = __version__

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "app": self.app,
            "app_version": self.app_version,
            "exported_at": self.exported_at,
            "profile": self.profile,
            "mods": [m.to_dict() for m in self.mods],
        }
        if self.title:
            payload["title"] = self.title
        if self.description:
            payload["description"] = self.description
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Lockfile":
        if not isinstance(raw, dict) or not isinstance(raw.get("mods"), list):
            raise ProfileError("Invalid LlamaPkg lockfile: expected a JSON object with a 'mods' list.")
        entries = [
            LockfileModEntry.from_dict(item)
            for item in raw["mods"]
            if isinstance(item, dict) and item.get("slug")
        ]
        return cls(
            schema_version=int(raw.get("schema_version", LOCKFILE_SCHEMA_VERSION)),
            app=str(raw.get("app") or __app_name__),
            app_version=str(raw.get("app_version") or "unknown"),
            exported_at=str(raw.get("exported_at") or utc_now_iso()),
            profile=raw.get("profile") or None,
            title=raw.get("title") or None,
            description=raw.get("description") or None,
            mods=entries,
        )


def _profile_path(paths: AppPaths, name: str) -> Path:
    slug = normalize_slug(name)
    return paths.profiles_dir / f"{slug}.json"


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".profile-", suffix=".json", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_profile(paths: AppPaths, name: str) -> ProfileSpec:
    path = _profile_path(paths, name)
    if not path.is_file():
        raise ProfileError(f"Profile {name!r} does not exist.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return ProfileSpec.from_dict(raw)
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        raise ProfileError(f"Failed to read profile {path}: {exc}") from exc


def list_profiles(paths: AppPaths) -> list[ProfileSpec]:
    if not paths.profiles_dir.is_dir():
        return []
    profiles: list[ProfileSpec] = []
    for path in sorted(paths.profiles_dir.glob("*.json"), key=lambda p: p.name.lower()):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            profiles.append(ProfileSpec.from_dict(raw))
        except (OSError, KeyError, ValueError, json.JSONDecodeError):
            continue
    return profiles


def save_profile(
    *,
    paths: AppPaths,
    db: Database,
    name: str,
    description: str | None = None,
    empty: bool = False,
    enabled_mods: list[str] | None = None,
) -> ProfileSpec:
    """Save the currently enabled mod set (or an explicit/empty set) as a named profile."""
    slug = normalize_slug(name)
    target = _profile_path(paths, slug)
    now = utc_now_iso()
    created_at = now
    existing_desc: str | None = None
    if target.is_file():
        try:
            prev = load_profile(paths, slug)
            created_at = prev.created_at
            existing_desc = prev.description
        except ProfileError:
            pass

    if enabled_mods is not None:
        resolved_mods = sorted({normalize_slug(s) for s in enabled_mods if str(s).strip()})
    elif empty:
        resolved_mods = []
    else:
        resolved_mods = sorted(m.slug for m in db.list_mods(enabled=True))
    spec = ProfileSpec(
        name=slug,
        enabled_mods=resolved_mods,
        created_at=created_at,
        updated_at=now,
        description=description if description is not None else existing_desc,
    )
    _atomic_write_json(target, spec.to_dict())
    return spec


def delete_profile(paths: AppPaths, name: str) -> str:
    slug = normalize_slug(name)
    path = _profile_path(paths, slug)
    if not path.is_file():
        raise ProfileError(f"Profile {name!r} does not exist.")
    path.unlink()
    return slug


def use_profile(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    name: str,
    game_data_dir: Path | None = None,
    clear_cache: bool = True,
    force: bool = False,
) -> ProfileApplyResult:
    """Apply a saved profile by enabling/disabling symlinks to match its mod list."""
    if load_bisect_state(paths) is not None:
        raise ProfileError(
            "Cannot switch profiles while a 50/50 bisect session is active. "
            "Run `llamapkg bisect reset` first."
        )

    spec = load_profile(paths, name)
    desired = {s.lower() for s in spec.enabled_mods}
    installed = db.list_mods()
    installed_by_lower = {m.slug.lower(): m for m in installed}

    missing = [s for s in spec.enabled_mods if s.lower() not in installed_by_lower]
    manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir)

    enabled_now: list[str] = []
    disabled_now: list[str] = []

    # Disable mods not in the profile first (frees any conflicting paths cleanly).
    for mod in installed:
        want_on = mod.slug.lower() in desired
        if not want_on and mod.enabled:
            manager.disable(mod.slug)
            disabled_now.append(mod.slug)

    for mod in installed:
        want_on = mod.slug.lower() in desired
        if want_on and not mod.enabled:
            manager.enable(mod.slug, force=force)
            enabled_now.append(mod.slug)

    cache_cleared = False
    if clear_cache and (enabled_now or disabled_now):
        gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else None)
        if gdir is not None:
            thumb = gdir / "localthumbcache.package"
            if thumb.is_file():
                try:
                    thumb.unlink()
                    cache_cleared = True
                except OSError:
                    pass

    return ProfileApplyResult(
        profile=spec,
        enabled_now=enabled_now,
        disabled_now=disabled_now,
        missing_mods=missing,
        cache_cleared=cache_cleared,
    )


def build_lockfile(
    *,
    paths: AppPaths,
    db: Database,
    enabled_only: bool = False,
    profile_name: str | None = None,
    slugs: list[str] | None = None,
    category: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> Lockfile:
    """Build a portable JSON lockfile or curated collection from installed mods."""
    profile_enabled_set: set[str] | None = None
    resolved_profile: str | None = None
    if profile_name:
        spec = load_profile(paths, profile_name)
        resolved_profile = spec.name
        profile_enabled_set = {s.lower() for s in spec.enabled_mods}

    wanted_slugs = {normalize_slug(s).lower() for s in slugs} if slugs else None
    wanted_cats = set(parse_categories(category)) if category else None

    mods = db.list_mods()
    entries: list[LockfileModEntry] = []
    for mod in mods:
        if wanted_slugs is not None and mod.slug.lower() not in wanted_slugs:
            continue
        if wanted_cats is not None and not any(c in wanted_cats for c in mod.categories):
            continue
        if profile_enabled_set is not None:
            is_enabled = mod.slug.lower() in profile_enabled_set
            if enabled_only and not is_enabled:
                continue
            entries.append(LockfileModEntry.from_mod(mod, enabled_override=is_enabled))
        else:
            if enabled_only and not mod.enabled:
                continue
            entries.append(LockfileModEntry.from_mod(mod))

    return Lockfile(
        exported_at=utc_now_iso(),
        profile=resolved_profile,
        title=title.strip() if (title and title.strip()) else None,
        description=description.strip() if (description and description.strip()) else None,
        mods=entries,
    )


def render_lockfile_markdown(
    lockfile: Lockfile,
    *,
    title: str | None = None,
    description: str | None = None,
) -> str:
    """Render a shareable Markdown modlist grouped by category (for Reddit, Discord, GitHub)."""
    heading = (
        title
        or lockfile.title
        or (f"The Sims 4 Modlist — {lockfile.profile}" if lockfile.profile else "The Sims 4 Modlist")
    )
    desc = description or lockfile.description
    lines: list[str] = [f"# {heading}", ""]
    if desc:
        lines.extend([desc, ""])
    lines.append(
        f"_Exported with {lockfile.app} {lockfile.app_version} · {len(lockfile.mods)} mod(s)_"
    )
    lines.append("")

    if not lockfile.mods:
        lines.append("_(No mods in this collection.)_")
        return "\n".join(lines) + "\n"

    grouped: dict[str, list[LockfileModEntry]] = {}
    for entry in lockfile.mods:
        cat_key = entry.categories[0] if entry.categories else "uncategorized"
        grouped.setdefault(cat_key, []).append(entry)

    for cat in sorted(grouped.keys(), key=lambda c: (1 if c == "uncategorized" else 0, c)):
        lines.append(f"## {cat.replace('-', ' ').title()}")
        lines.append("")
        for entry in sorted(grouped[cat], key=lambda m: m.name.lower()):
            label = f"[{entry.name}]({entry.source_url})" if entry.source_url else f"**{entry.name}**"
            meta_parts: list[str] = [f"`{entry.version}`", entry.source_provider]
            if entry.load_priority != DEFAULT_LOAD_PRIORITY:
                meta_parts.append(f"Priority {entry.load_priority}")
            if not entry.enabled:
                meta_parts.append("disabled")
            bullet = f"- {label} ({', '.join(meta_parts)})"
            if entry.requires:
                bullet += f" — requires: {', '.join(f'`{r}`' for r in entry.requires)}"
            if entry.notes:
                bullet += f" — {entry.notes}"
            lines.append(bullet)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_lockfile(lockfile: Lockfile, dest_path: Path) -> Path:
    dest_path = dest_path.expanduser()
    _atomic_write_json(dest_path, lockfile.to_dict())
    return dest_path


def read_lockfile(src_path: Path) -> Lockfile:
    src_path = src_path.expanduser()
    if not src_path.is_file():
        raise FileNotFoundError(f"Lockfile does not exist: {src_path}")
    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileError(f"Failed to parse lockfile {src_path}: {exc}") from exc
    return Lockfile.from_dict(raw)
