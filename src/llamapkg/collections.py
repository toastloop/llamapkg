# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Shareable creator-friendly Mod Collections (`.llamapack`) — links & metadata only, never mod files."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from llamapkg import __app_name__, __version__
from llamapkg.archives import normalize_slug, parse_categories
from llamapkg.config import AppPaths
from llamapkg.db import Database, utc_now_iso
from llamapkg.installer import LlamaPkgError
from llamapkg.models import DEFAULT_LOAD_PRIORITY, ModRecord
from llamapkg.profiles import load_profile

COLLECTION_SCHEMA_VERSION = 1
COLLECTION_EXTENSION = ".llamapack"
COLLECTION_FORMAT_ID = "llamapkg.collection"


class CollectionError(LlamaPkgError):
    """Raised when reading, exporting, or importing a `.llamapack` collection fails."""


@dataclass(slots=True)
class CollectionModItem:
    """One creator-respecting mod entry inside a `.llamapack` shareable collection."""

    slug: str
    name: str
    version: str = "local"
    source_provider: str = "local"
    source_id: str | None = None
    source_file_id: str | None = None
    source_url: str | None = None
    alt_links: list[dict[str, str]] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    load_priority: int = DEFAULT_LOAD_PRIORITY
    notes: str | None = None
    requires: list[str] = field(default_factory=list)
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mod(cls, mod: ModRecord, *, enabled_override: bool | None = None) -> CollectionModItem:
        return cls(
            slug=mod.slug,
            name=mod.name,
            version=mod.version,
            source_provider=mod.source_provider,
            source_id=mod.source_id,
            source_file_id=mod.source_file_id,
            source_url=mod.source_url,
            alt_links=list(mod.alt_links),
            categories=list(mod.categories),
            load_priority=mod.load_priority,
            notes=mod.notes,
            requires=list(mod.requires),
            enabled=mod.enabled if enabled_override is None else bool(enabled_override),
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CollectionModItem:
        raw_slug = str(raw.get("slug") or "").strip()
        if not raw_slug:
            raise CollectionError("Collection mod entry is missing required 'slug'.")
        raw_cats = raw.get("categories")
        cats = parse_categories(raw_cats if raw_cats is not None else raw.get("category"))
        raw_reqs = raw.get("requires")
        reqs = (
            sorted({normalize_slug(str(r)) for r in raw_reqs if str(r).strip()})
            if isinstance(raw_reqs, list)
            else []
        )
        raw_alts = raw.get("alt_links")
        alts: list[dict[str, str]] = []
        if isinstance(raw_alts, list):
            for entry in raw_alts:
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "").strip()
                if not url:
                    continue
                alts.append(
                    {
                        "label": str(entry.get("label") or url).strip(),
                        "provider": str(entry.get("provider") or "web").strip().lower() or "web",
                        "url": url,
                    }
                )
        try:
            prio = int(raw.get("load_priority", DEFAULT_LOAD_PRIORITY))
        except (TypeError, ValueError):
            prio = DEFAULT_LOAD_PRIORITY
        raw_notes = raw.get("notes")
        return cls(
            slug=normalize_slug(raw_slug),
            name=str(raw.get("name") or raw_slug).strip(),
            version=str(raw.get("version") or "local").strip(),
            source_provider=str(raw.get("source_provider") or "local").strip().lower() or "local",
            source_id=str(raw["source_id"]).strip() if raw.get("source_id") else None,
            source_file_id=str(raw["source_file_id"]).strip() if raw.get("source_file_id") else None,
            source_url=str(raw["source_url"]).strip() if raw.get("source_url") else None,
            alt_links=alts,
            categories=cats,
            load_priority=prio,
            notes=str(raw_notes).strip() or None if raw_notes else None,
            requires=reqs,
            enabled=bool(raw.get("enabled", True)),
        )


@dataclass(slots=True)
class ModCollection:
    """Portable `.llamapack` collection (links, categories, priorities, notes, dependencies)."""

    title: str
    mods: list[CollectionModItem]
    exported_at: str
    author: str | None = None
    description: str | None = None
    tags: list[str] = field(default_factory=list)
    game_version: str | None = None
    profile: str | None = None
    format: str = COLLECTION_FORMAT_ID
    schema_version: int = COLLECTION_SCHEMA_VERSION
    app: str = __app_name__
    app_version: str = __version__

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "schema_version": self.schema_version,
            "app": self.app,
            "app_version": self.app_version,
            "exported_at": self.exported_at,
            "title": self.title,
            "author": self.author,
            "description": self.description,
            "tags": list(self.tags),
            "game_version": self.game_version,
            "profile": self.profile,
            "mods": [m.to_dict() for m in self.mods],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ModCollection:
        if not isinstance(raw, dict) or not isinstance(raw.get("mods"), list):
            raise CollectionError(
                "Invalid .llamapack collection: expected a JSON object containing a 'mods' list."
            )
        items = [
            CollectionModItem.from_dict(entry)
            for entry in raw["mods"]
            if isinstance(entry, dict) and entry.get("slug")
        ]
        raw_tags = raw.get("tags")
        tags = (
            sorted({str(t).strip().lower() for t in raw_tags if str(t).strip()})
            if isinstance(raw_tags, list)
            else []
        )
        return cls(
            format=str(raw.get("format") or COLLECTION_FORMAT_ID),
            schema_version=int(raw.get("schema_version", COLLECTION_SCHEMA_VERSION)),
            app=str(raw.get("app") or __app_name__),
            app_version=str(raw.get("app_version") or "unknown"),
            exported_at=str(raw.get("exported_at") or utc_now_iso()),
            title=str(raw.get("title") or "Untitled Sims 4 Mod Collection").strip(),
            author=str(raw["author"]).strip() or None if raw.get("author") else None,
            description=str(raw["description"]).strip() or None if raw.get("description") else None,
            tags=tags,
            game_version=str(raw["game_version"]).strip() or None if raw.get("game_version") else None,
            profile=str(raw["profile"]).strip() or None if raw.get("profile") else None,
            mods=items,
        )


@dataclass(slots=True)
class CollectionPlanItem:
    """Import preview status for one mod in a `.llamapack` collection."""

    item: CollectionModItem
    status: str  # "installed" | "auto_installable" | "manual_link" | "local_only"
    matched_slug: str | None = None
    open_url: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "item": self.item.to_dict(),
            "status": self.status,
            "matched_slug": self.matched_slug,
            "open_url": self.open_url,
            "detail": self.detail,
        }


@dataclass(slots=True)
class CollectionImportPlan:
    """Non-destructive preview of importing a `.llamapack` collection into the current library."""

    collection: ModCollection
    items: list[CollectionPlanItem] = field(default_factory=list)

    @property
    def installed_count(self) -> int:
        return sum(1 for i in self.items if i.status == "installed")

    @property
    def auto_installable_count(self) -> int:
        return sum(1 for i in self.items if i.status == "auto_installable")

    @property
    def manual_link_count(self) -> int:
        return sum(1 for i in self.items if i.status == "manual_link")

    @property
    def local_only_count(self) -> int:
        return sum(1 for i in self.items if i.status == "local_only")

    def to_dict(self) -> dict[str, Any]:
        return {
            "collection": self.collection.to_dict(),
            "summary": {
                "total": len(self.items),
                "installed": self.installed_count,
                "auto_installable": self.auto_installable_count,
                "manual_link": self.manual_link_count,
                "local_only": self.local_only_count,
            },
            "items": [i.to_dict() for i in self.items],
        }


def build_collection(
    *,
    paths: AppPaths,
    db: Database,
    title: str,
    author: str | None = None,
    description: str | None = None,
    tags: list[str] | str | None = None,
    game_version: str | None = None,
    enabled_only: bool = False,
    profile_name: str | None = None,
    slugs: list[str] | None = None,
    category: str | None = None,
) -> ModCollection:
    """Build a creator-friendly `.llamapack` collection from installed mods (never bundles mod files)."""
    profile_enabled_set: set[str] | None = None
    resolved_profile: str | None = None
    if profile_name:
        spec = load_profile(paths, profile_name)
        resolved_profile = spec.name
        profile_enabled_set = {s.lower() for s in spec.enabled_mods}

    wanted_slugs = {normalize_slug(s).lower() for s in slugs} if slugs else None
    wanted_cats = set(parse_categories(category)) if category else None

    mods = db.list_mods()
    entries: list[CollectionModItem] = []
    for mod in mods:
        if wanted_slugs is not None and mod.slug.lower() not in wanted_slugs:
            continue
        if wanted_cats is not None and not any(c in wanted_cats for c in mod.categories):
            continue
        if profile_enabled_set is not None:
            is_enabled = mod.slug.lower() in profile_enabled_set
            if enabled_only and not is_enabled:
                continue
            entries.append(CollectionModItem.from_mod(mod, enabled_override=is_enabled))
        else:
            if enabled_only and not mod.enabled:
                continue
            entries.append(CollectionModItem.from_mod(mod))

    norm_tags: list[str] = []
    if isinstance(tags, str):
        norm_tags = sorted({t.strip().lower() for t in tags.split(",") if t.strip()})
    elif isinstance(tags, list):
        norm_tags = sorted({str(t).strip().lower() for t in tags if str(t).strip()})

    return ModCollection(
        title=title.strip() or "Sims 4 Mod Collection",
        author=author.strip() or None if author else None,
        description=description.strip() or None if description else None,
        tags=norm_tags,
        game_version=game_version.strip() or None if game_version else None,
        profile=resolved_profile,
        exported_at=utc_now_iso(),
        mods=entries,
    )


def write_collection(collection: ModCollection, dest_path: Path) -> Path:
    """Atomically write a `.llamapack` collection file (appends `.llamapack` if missing)."""
    target = dest_path.expanduser()
    if not target.suffix:
        target = target.with_suffix(COLLECTION_EXTENSION)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".collection-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(collection.to_dict(), fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def read_collection(src_path: Path) -> ModCollection:
    """Parse and validate a `.llamapack` collection file."""
    path = src_path.expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Collection file does not exist: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CollectionError(f"Failed to parse collection {path}: {exc}") from exc
    return ModCollection.from_dict(raw)


def preview_collection_import(
    collection: ModCollection,
    db: Database,
) -> CollectionImportPlan:
    """Compare a `.llamapack` collection against currently installed mods."""
    installed = db.list_mods()
    by_slug = {m.slug.lower(): m for m in installed}
    by_source: dict[tuple[str, str], ModRecord] = {}
    by_url: dict[str, ModRecord] = {}
    for m in installed:
        if m.source_provider and m.source_id:
            by_source[(m.source_provider.lower(), m.source_id.lower())] = m
        if m.source_url:
            by_url[m.source_url.strip().rstrip("/").lower()] = m

    plan_items: list[CollectionPlanItem] = []
    for item in collection.mods:
        matched = by_slug.get(item.slug.lower())
        if matched is None and item.source_provider and item.source_id:
            matched = by_source.get((item.source_provider.lower(), item.source_id.lower()))
        if matched is None and item.source_url:
            matched = by_url.get(item.source_url.strip().rstrip("/").lower())

        primary_url = item.source_url or (item.alt_links[0]["url"] if item.alt_links else None)

        if matched is not None:
            plan_items.append(
                CollectionPlanItem(
                    item=item,
                    status="installed",
                    matched_slug=matched.slug,
                    open_url=primary_url,
                    detail=f"Already installed as '{matched.slug}' (v{matched.version})",
                )
            )
            continue

        if item.source_provider == "curseforge" and item.source_id:
            plan_items.append(
                CollectionPlanItem(
                    item=item,
                    status="auto_installable",
                    open_url=primary_url,
                    detail=f"CurseForge mod ID {item.source_id} (can install via CurseForge API or browser)",
                )
            )
        elif primary_url:
            plan_items.append(
                CollectionPlanItem(
                    item=item,
                    status="manual_link",
                    open_url=primary_url,
                    detail=f"Download from creator page ({item.source_provider}): {primary_url}",
                )
            )
        else:
            plan_items.append(
                CollectionPlanItem(
                    item=item,
                    status="local_only",
                    detail="No remote URL recorded — obtain manually from the creator.",
                )
            )

    return CollectionImportPlan(collection=collection, items=plan_items)


def apply_collection_metadata(
    collection: ModCollection,
    db: Database,
) -> list[str]:
    """Apply curated categories, priorities, notes, dependencies, and alt-links to already-installed mods."""
    plan = preview_collection_import(collection, db)
    updated_slugs: list[str] = []
    for entry in plan.items:
        if entry.status != "installed" or not entry.matched_slug:
            continue
        mod = db.get_mod(entry.matched_slug)
        if mod is None:
            continue
        item = entry.item
        changed = False
        if item.categories and not mod.categories:
            db.set_categories(mod.slug, item.categories)
            changed = True
        if item.notes and not mod.notes:
            db.update_mod_details(mod.slug, notes=item.notes)
            changed = True
        if item.requires:
            merged_reqs = sorted(set(mod.requires) | set(item.requires))
            if merged_reqs != mod.requires:
                db.update_mod_details(mod.slug, requires=merged_reqs)
                changed = True
        if item.load_priority != DEFAULT_LOAD_PRIORITY and mod.load_priority == DEFAULT_LOAD_PRIORITY:
            db.set_load_priority(mod.slug, item.load_priority)
            changed = True
        if item.alt_links:
            existing_urls = {a["url"].strip().rstrip("/").lower() for a in mod.alt_links}
            new_alts = list(mod.alt_links)
            for alt in item.alt_links:
                if alt["url"].strip().rstrip("/").lower() not in existing_urls:
                    new_alts.append(alt)
                    existing_urls.add(alt["url"].strip().rstrip("/").lower())
                    changed = True
            if len(new_alts) != len(mod.alt_links):
                meta = dict(mod.source_meta or {})
                meta["alt_links"] = new_alts
                db.update_source_link(
                    mod.slug,
                    source_provider=mod.source_provider,
                    source_id=mod.source_id,
                    source_file_id=mod.source_file_id,
                    source_url=mod.source_url,
                    source_meta=meta,
                )
        if changed:
            updated_slugs.append(mod.slug)
    return updated_slugs
