# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Auto-match local and adopted Sims 4 mods against CurseForge via MurmurHash2 fingerprints."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from llamapkg.archives import normalize_slug
from llamapkg.config import AppPaths
from llamapkg.db import Database
from llamapkg.models import ModRecord
from llamapkg.providers.curseforge import (
    CurseForgeProvider,
    compute_curseforge_fingerprint_file,
)


def map_curseforge_categories(cf_categories: list[str]) -> list[str]:
    """Map CurseForge Sims 4 category labels/slugs to LlamaPkg standard categories."""
    mapping = {
        "gameplay": "gameplay",
        "bug-fix": "bug-fix",
        "bug-fixes": "bug-fix",
        "fixes": "bug-fix",
        "utility": "utility",
        "utilities": "utility",
        "library": "library",
        "libraries": "library",
        "ui": "ui",
        "cas": "cas",
        "create-a-sim": "cas",
        "build-buy": "build-buy",
        "build-and-buy": "build-buy",
        "override": "override",
        "overrides": "override",
        "tuning": "tuning",
    }
    found: list[str] = []
    for raw in cf_categories:
        low = raw.lower()
        slug = normalize_slug(raw)
        if slug in mapping:
            mapped = mapping[slug]
        elif any(k in low for k in ("fix", "bug", "patch")):
            mapped = "bug-fix"
        elif any(k in low for k in ("build", "buy", "lot", "furniture", "decor")):
            mapped = "build-buy"
        elif any(k in low for k in ("cas", "cloth", "hair", "makeup", "skin", "accessor", "sim")):
            mapped = "cas"
        elif any(k in low for k in ("ui", "interface", "menu", "camera", "loading")):
            mapped = "ui"
        elif any(k in low for k in ("library", "core", "injector", "framework")):
            mapped = "library"
        elif any(k in low for k in ("util", "tool", "cheat", "command")):
            mapped = "utility"
        elif any(k in low for k in ("override", "default", "replacement")):
            mapped = "override"
        elif any(k in low for k in ("tun", "script", "gameplay", "career", "trait", "aspiration")):
            mapped = "gameplay"
        else:
            continue
        if mapped not in found:
            found.append(mapped)
    return sorted(found)


@dataclass(slots=True)
class CurseForgeAutoMatchItem:
    """A local/adopted mod matched to an official CurseForge mod via file fingerprint."""

    slug: str
    local_name: str
    matched_file_rel: str
    fingerprint: int
    remote_mod_id: str
    remote_name: str
    remote_url: str | None
    matched_file_id: str
    matched_version: str
    latest_file_id: str | None = None
    latest_version: str | None = None
    update_available: bool = False
    categories: list[str] = field(default_factory=list)
    applied: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "local_name": self.local_name,
            "matched_file_rel": self.matched_file_rel,
            "fingerprint": self.fingerprint,
            "remote_mod_id": self.remote_mod_id,
            "remote_name": self.remote_name,
            "remote_url": self.remote_url,
            "matched_file_id": self.matched_file_id,
            "matched_version": self.matched_version,
            "latest_file_id": self.latest_file_id,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "categories": list(self.categories),
            "applied": self.applied,
        }


@dataclass(slots=True)
class CurseForgeAutoMatchReport:
    """Summary of fingerprinting local/adopted mods against CurseForge."""

    dry_run: bool
    scanned_mods: int
    scanned_files: int
    matched: list[CurseForgeAutoMatchItem] = field(default_factory=list)
    unmatched_slugs: list[str] = field(default_factory=list)
    skipped_already_linked: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "scanned_mods": self.scanned_mods,
            "scanned_files": self.scanned_files,
            "matched_count": len(self.matched),
            "matched": [m.to_dict() for m in self.matched],
            "unmatched_slugs": list(self.unmatched_slugs),
            "skipped_already_linked": self.skipped_already_linked,
        }


def auto_match_curseforge_mods(
    *,
    paths: AppPaths,
    db: Database,
    provider: CurseForgeProvider,
    slugs: list[str] | None = None,
    include_linked: bool = False,
    dry_run: bool = False,
    apply_categories: bool = True,
) -> CurseForgeAutoMatchReport:
    """Scan installed mods by MurmurHash2 fingerprint and link exact CurseForge matches."""
    all_mods = db.list_mods()
    if slugs:
        wanted = {s.lower() for s in slugs}
        selected = [m for m in all_mods if m.slug.lower() in wanted]
        found_lower = {m.slug.lower() for m in selected}
        missing = [s for s in slugs if s.lower() not in found_lower]
        if missing:
            raise ValueError(f"Installed mod(s) not found: {', '.join(missing)}")
    else:
        selected = all_mods

    candidates: list[ModRecord] = []
    skipped_linked = 0
    for mod in selected:
        if not include_linked and mod.source_provider != "local":
            skipped_linked += 1
            continue
        candidates.append(mod)

    if not candidates:
        return CurseForgeAutoMatchReport(
            dry_run=dry_run,
            scanned_mods=0,
            scanned_files=0,
            matched=[],
            unmatched_slugs=[],
            skipped_already_linked=skipped_linked,
        )

    # Compute CurseForge MurmurHash2 fingerprints for every staged file of each candidate mod.
    mod_file_fps: dict[str, list[tuple[str, int]]] = {}
    all_fps: list[int] = []
    scanned_files = 0
    for mod in candidates:
        sp = Path(mod.staging_path)
        stage_root = sp if sp.is_absolute() else (paths.staging_dir / sp)
        entries: list[tuple[str, int]] = []
        for mf in mod.files:
            staged_path = stage_root / mf.rel_stage_path
            if not staged_path.is_file():
                continue
            try:
                fp = compute_curseforge_fingerprint_file(staged_path)
            except OSError:
                continue
            scanned_files += 1
            entries.append((mf.rel_stage_path, fp))
            all_fps.append(fp)
        mod_file_fps[mod.slug] = entries

    fp_matches = provider.match_fingerprints(all_fps, fetch_mods=True) if all_fps else {}

    matched_items: list[CurseForgeAutoMatchItem] = []
    unmatched_slugs: list[str] = []

    for mod in candidates:
        hit_rel: str | None = None
        hit_fp: int | None = None
        for rel_path, fp in mod_file_fps.get(mod.slug, []):
            if fp in fp_matches:
                hit_rel = rel_path
                hit_fp = fp
                break

        if hit_rel is None or hit_fp is None:
            unmatched_slugs.append(mod.slug)
            continue

        fm = fp_matches[hit_fp]
        rmod = fm.remote_mod
        remote_name = (rmod.name if rmod and rmod.name else None) or fm.matched_file.display_name or mod.name
        remote_url = rmod.website_url if rmod else None
        matched_version = fm.matched_file.display_name or fm.matched_file.file_name or mod.version
        latest_file_id = fm.latest_file.file_id if fm.latest_file else None
        latest_version = (
            (fm.latest_file.display_name or fm.latest_file.file_name)
            if fm.latest_file
            else None
        )
        update_available = bool(
            latest_file_id and latest_file_id != fm.matched_file.file_id
        )
        inferred_cats = map_curseforge_categories(rmod.categories) if rmod else []

        item = CurseForgeAutoMatchItem(
            slug=mod.slug,
            local_name=mod.name,
            matched_file_rel=hit_rel,
            fingerprint=hit_fp,
            remote_mod_id=fm.mod_id,
            remote_name=remote_name,
            remote_url=remote_url,
            matched_file_id=fm.matched_file.file_id,
            matched_version=matched_version,
            latest_file_id=latest_file_id,
            latest_version=latest_version,
            update_available=update_available,
            categories=inferred_cats,
            applied=False,
        )

        if not dry_run:
            db.update_source_link(
                mod.slug,
                source_provider="curseforge",
                source_id=fm.mod_id,
                source_file_id=fm.matched_file.file_id,
                source_url=remote_url,
                version=matched_version,
            )
            if apply_categories and not mod.categories and inferred_cats:
                db.set_categories(mod.slug, inferred_cats)
            item.applied = True

        matched_items.append(item)

    return CurseForgeAutoMatchReport(
        dry_run=dry_run,
        scanned_mods=len(candidates),
        scanned_files=scanned_files,
        matched=matched_items,
        unmatched_slugs=unmatched_slugs,
        skipped_already_linked=skipped_linked,
    )
