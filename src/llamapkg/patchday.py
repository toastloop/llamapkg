# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Patch Day Safe Mode: disable whole script mods + transitive dependency cascade."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

from llamapkg.config import AppConfig, AppPaths
from llamapkg.db import Database
from llamapkg.installer import ModManager
from llamapkg.models import ModRecord
from llamapkg.profiles import save_profile
from llamapkg.saves import create_save_backup, list_save_slots

_OPT_MODS_RE = re.compile(r"^(\s*modsdisabled\s*=\s*)(\d+)(.*)$", re.IGNORECASE)
_OPT_SCRIPTS_RE = re.compile(r"^(\s*scriptmodsenabled\s*=\s*)(\d+)(.*)$", re.IGNORECASE)


@dataclass(slots=True)
class PatchDayItem:
    """A single enabled mod scheduled to be disabled by Patch Day Safe Mode."""

    slug: str
    name: str
    reason: str  # "contains .ts4script" | "depends on <slug>"
    is_script_mod: bool
    script_files: list[str] = field(default_factory=list)
    package_count: int = 0
    source_provider: str = "local"

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "reason": self.reason,
            "is_script_mod": self.is_script_mod,
            "script_files": list(self.script_files),
            "package_count": self.package_count,
            "source_provider": self.source_provider,
        }


@dataclass(slots=True)
class PatchDayReport:
    """Dry-run preview or execution summary of Patch Day Safe Mode."""

    dry_run: bool
    script_mods: list[PatchDayItem] = field(default_factory=list)
    cascade_dependents: list[PatchDayItem] = field(default_factory=list)
    kept_cc_count: int = 0
    saved_profile_name: str | None = None
    save_backup_id: str | None = None
    cache_cleared: bool = False
    options_ini_message: str | None = None
    acknowledged_game_version: str | None = None

    @property
    def total_to_disable(self) -> int:
        return len(self.script_mods) + len(self.cascade_dependents)

    def all_targets(self) -> list[PatchDayItem]:
        return [*self.script_mods, *self.cascade_dependents]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "summary": {
                "script_mods": len(self.script_mods),
                "cascade_dependents": len(self.cascade_dependents),
                "total_disabled": self.total_to_disable,
                "kept_cc_count": self.kept_cc_count,
            },
            "script_mods": [i.to_dict() for i in self.script_mods],
            "cascade_dependents": [i.to_dict() for i in self.cascade_dependents],
            "saved_profile_name": self.saved_profile_name,
            "save_backup_id": self.save_backup_id,
            "cache_cleared": self.cache_cleared,
            "options_ini_message": self.options_ini_message,
        }


def mod_has_script(mod: ModRecord) -> bool:
    """Return True if a mod contains one or more `.ts4script` files."""
    return any(f.file_type == "ts4script" for f in mod.files)


def find_transitive_dependents(
    db: Database,
    seed_slugs: list[str],
    *,
    enabled_only: bool = True,
) -> list[tuple[ModRecord, str]]:
    """Breadth-first traversal returning `(dependent_mod, required_slug)` for all transitive dependents.

    Cycle-safe: handles diamond graphs and mutual dependencies cleanly without repeating any mod.
    """
    all_mods = db.list_mods(enabled=True if enabled_only else None)
    dependents_of: dict[str, list[ModRecord]] = defaultdict(list)
    for mod in all_mods:
        for req in mod.requires:
            dependents_of[req.lower()].append(mod)

    visited: set[str] = {s.lower() for s in seed_slugs}
    queue: deque[str] = deque(s.lower() for s in seed_slugs)
    ordered: list[tuple[ModRecord, str]] = []

    while queue:
        cur = queue.popleft()
        for dep in sorted(dependents_of.get(cur, []), key=lambda m: m.slug.lower()):
            dep_key = dep.slug.lower()
            if dep_key in visited:
                continue
            visited.add(dep_key)
            ordered.append((dep, cur))
            queue.append(dep_key)

    return ordered


def plan_patch_day(
    db: Database,
    *,
    paths: AppPaths | None = None,
) -> tuple[list[PatchDayItem], list[PatchDayItem], int]:
    """Identify enabled script mods, feed-flagged broken mods, + transitive dependents to disable on Patch Day."""
    enabled_mods = db.list_mods(enabled=True)
    compat_by_slug: dict[str, Any] = {}
    if paths is not None:
        from llamapkg.compat import load_cached_compat_report

        compat_by_slug = load_cached_compat_report(db, paths).by_slug()

    script_items: list[PatchDayItem] = []
    seed_slugs: list[str] = []

    for mod in enabled_mods:
        scripts = [f.rel_mods_path for f in mod.files if f.file_type == "ts4script"]
        cm = compat_by_slug.get(mod.slug.lower())
        is_compat_broken = cm is not None and cm.status == "broken"
        if scripts or is_compat_broken:
            pkg_cnt = sum(1 for f in mod.files if f.file_type == "package")
            if scripts and is_compat_broken:
                reason = "contains .ts4script + flagged broken in compatibility feed"
            elif scripts:
                reason = "contains .ts4script"
            else:
                reason = "flagged broken in compatibility feed"
            script_items.append(
                PatchDayItem(
                    slug=mod.slug,
                    name=mod.name,
                    reason=reason,
                    is_script_mod=bool(scripts),
                    script_files=scripts,
                    package_count=pkg_cnt,
                    source_provider=mod.source_provider,
                )
            )
            seed_slugs.append(mod.slug)

    cascade_pairs = find_transitive_dependents(db, seed_slugs, enabled_only=True)
    cascade_items: list[PatchDayItem] = []
    for dep_mod, via_slug in cascade_pairs:
        pkg_cnt = sum(1 for f in dep_mod.files if f.file_type == "package")
        cascade_items.append(
            PatchDayItem(
                slug=dep_mod.slug,
                name=dep_mod.name,
                reason=f"depends on {via_slug}",
                is_script_mod=False,
                script_files=[],
                package_count=pkg_cnt,
                source_provider=dep_mod.source_provider,
            )
        )

    disabled_total = len(script_items) + len(cascade_items)
    kept_cc = max(0, len(enabled_mods) - disabled_total)
    return script_items, cascade_items, kept_cc


def fix_options_ini_mods(
    game_data_dir: Path | None,
    *,
    enable_mods: bool = True,
    enable_scripts: bool = True,
) -> tuple[bool, str]:
    """Re-enable Custom Content (`modsdisabled = 0`) and Script Mods (`scriptmodsenabled = 1`) in Options.ini."""
    if game_data_dir is None:
        return False, "Sims 4 game data directory not detected."
    opt_path = game_data_dir / "Options.ini"
    if not opt_path.is_file():
        return False, f"Options.ini not found at {opt_path}."

    lines = opt_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    changed = False
    found_mods = False
    found_scripts = False
    out_lines: list[str] = []

    for line in lines:
        m_mods = _OPT_MODS_RE.match(line.rstrip("\r\n"))
        if m_mods and enable_mods:
            found_mods = True
            ending = line[len(line.rstrip("\r\n")) :] or "\n"
            if m_mods.group(2) != "0":
                out_lines.append(f"{m_mods.group(1)}0{m_mods.group(3)}{ending}")
                changed = True
            else:
                out_lines.append(line)
            continue

        m_scr = _OPT_SCRIPTS_RE.match(line.rstrip("\r\n"))
        if m_scr and enable_scripts:
            found_scripts = True
            ending = line[len(line.rstrip("\r\n")) :] or "\n"
            if m_scr.group(2) != "1":
                out_lines.append(f"{m_scr.group(1)}1{m_scr.group(3)}{ending}")
                changed = True
            else:
                out_lines.append(line)
            continue

        out_lines.append(line)

    if not found_mods and enable_mods:
        out_lines.append("modsdisabled = 0\n")
        changed = True
    if not found_scripts and enable_scripts:
        out_lines.append("scriptmodsenabled = 1\n")
        changed = True

    if changed:
        backup = opt_path.with_name(opt_path.name + ".llamapkg.bak")
        if not backup.exists():
            try:
                backup.write_text("".join(lines), encoding="utf-8")
            except OSError:
                pass
        opt_path.write_text("".join(out_lines), encoding="utf-8")
        return True, f"Updated {opt_path.name}: Custom Content & Script Mods enabled."
    return True, f"{opt_path.name} already has Custom Content & Script Mods enabled."


def run_patch_day_safe_mode(
    *,
    paths: AppPaths,
    config: AppConfig,
    db: Database,
    mods_dir: Path,
    game_data_dir: Path | None = None,
    dry_run: bool = False,
    save_restore_profile: bool = True,
    profile_name: str = "pre-patch-day",
    backup_saves: bool = True,
    clear_cache: bool = True,
    enable_options_ini: bool = False,
) -> PatchDayReport:
    """Disable all whole mods containing `.ts4script` files plus all transitively dependent mods."""
    mods_root = mods_dir.expanduser()
    if game_data_dir is None and mods_root.name.lower() == "mods":
        game_data_dir = mods_root.parent

    script_items, cascade_items, kept_cc = plan_patch_day(db, paths=paths)
    report = PatchDayReport(
        dry_run=dry_run,
        script_mods=script_items,
        cascade_dependents=cascade_items,
        kept_cc_count=kept_cc,
    )

    if dry_run:
        return report

    targets = report.all_targets()

    # 1. Save restore profile BEFORE disabling so the player can switch back in one click
    if save_restore_profile and targets:
        spec = save_profile(
            paths=paths,
            db=db,
            name=profile_name,
            description="Auto-saved before Patch Day Safe Mode",
        )
        report.saved_profile_name = spec.name

    # 2. Snapshot The Sims 4/saves/ before launching on a fresh game patch
    if backup_saves and game_data_dir is not None:
        sdir = game_data_dir / "saves"
        if sdir.is_dir() and list_save_slots(sdir):
            bak = create_save_backup(
                sdir,
                paths=paths,
                label="Pre-Patch Safe Mode",
                include_versions=True,
            )
            report.save_backup_id = bak.backup_id

    # 3. Disable every whole script mod + all transitive dependents
    if targets:
        manager = ModManager(paths=paths, config=config, db=db, mods_dir=mods_root)
        for item in targets:
            mod = db.get_mod(item.slug)
            if mod is not None and mod.enabled:
                manager.disable(item.slug)

    # 4. Clear stale localthumbcache.package
    if clear_cache and game_data_dir is not None:
        tc = game_data_dir / "localthumbcache.package"
        if tc.is_file():
            tc.unlink(missing_ok=True)
            report.cache_cleared = True

    # 5. Optionally re-enable mods/scripts in Options.ini
    if enable_options_ini and game_data_dir is not None:
        _, msg = fix_options_ini_mods(game_data_dir, enable_mods=True, enable_scripts=True)
        report.options_ini_message = msg

    # 6. Acknowledge current GameVersion.txt so the new-patch banner clears cleanly
    if game_data_dir is not None:
        from llamapkg.gameversion import acknowledge_game_version

        gv = acknowledge_game_version(paths, game_data_dir, db=db)
        if gv.current_version:
            report.acknowledged_game_version = gv.current_version

    return report
