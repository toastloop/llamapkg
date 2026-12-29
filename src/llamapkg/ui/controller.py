# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Shared toolkit-agnostic UI controller used by LlamaPkg TUI, Qt6, and GTK4 frontends."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import shutil
from typing import Any

from llamapkg.adopt import AdoptReport, adopt_mods
from llamapkg.archives import normalize_slug, parse_categories
from llamapkg.bisect import (
    BisectActionResult,
    BisectState,
    bisect_reset,
    bisect_start,
    bisect_step,
    load_bisect_state,
)
from llamapkg.bundler import (
    BundleCreateResult,
    BundleManifest,
    BundleUnmergeResult,
    create_cc_bundle,
    list_bundle_eligible_mods,
    list_cc_bundles,
    rebuild_cc_bundle,
    unmerge_cc_bundle,
)
from llamapkg.cas_cc import CasCCScanReport, scan_cas_cc_dependencies
from llamapkg.collections import (
    CollectionImportPlan,
    ModCollection,
    apply_collection_metadata,
    build_collection,
    preview_collection_import,
    read_collection,
    write_collection,
)
from llamapkg.config import (
    DEFAULT_CURSEFORGE_BASE_URL,
    DEFAULT_PATREON_BASE_URL,
    VALID_DEPLOY_MODES,
    VALID_GUI_TOOLKITS,
    VALID_UI_LANGUAGES,
    VALID_UI_THEMES,
    VALID_UPDATE_CHANNELS,
    AppConfig,
    AppPaths,
    load_config,
    save_config,
)
from llamapkg.db import STANDARD_CATEGORIES, Database
from llamapkg.dbpf import (
    DEFAULT_HIGH_POLY_THRESHOLD,
    ConflictReport,
    LocalThumbCacheIndex,
    PolyScanReport,
    extract_package_thumbnail,
    inspect_package_polygons,
    scan_high_poly_packages,
    scan_package_conflicts,
)
from llamapkg.desktop import (
    DesktopInstallStatus,
    get_desktop_status,
    install_desktop_entry,
    uninstall_desktop_entry,
)
from llamapkg.detect import detect_prefixes, resolve_mods_dir
from llamapkg.doctor import run_doctor
from llamapkg.duplicates import (
    DuplicateCleanupResult,
    DuplicateEntry,
    DuplicateReport,
    scan_duplicates,
    trash_duplicate_entries,
)
from llamapkg.gameversion import (
    GameVersionStatus,
    acknowledge_game_version,
    check_game_version,
)
from llamapkg.handoff import (
    find_matching_download,
    find_matching_pattern_download,
    open_in_browser,
    open_in_file_manager,
    resolve_browser_downloads_dir,
)
from llamapkg.health import (
    HealthCleanupResult,
    HealthIssue,
    HealthScanReport,
    scan_mod_health,
    trash_health_issues,
)
from llamapkg.insights import LibraryInsightsReport, analyze_library_insights
from llamapkg.installer import ModManager
from llamapkg.launcher import LaunchResult, launch_sims4
from llamapkg.logs import (
    LogFileEntry,
    LogInspectionResult,
    discover_log_files,
    inspect_log_file,
)
from llamapkg.match import CurseForgeAutoMatchReport, auto_match_curseforge_mods
from llamapkg.models import DetectedPrefix, DoctorReport, InstallReport, ModRecord
from llamapkg.packs import (
    Sims4Pack,
    build_disable_packs_flag,
    list_packs_with_state,
    load_disabled_packs,
    parse_pack_codes,
    save_disabled_packs,
)
from llamapkg.patchday import (
    PatchDayReport,
    find_transitive_dependents,
    fix_options_ini_mods,
    run_patch_day_safe_mode,
)
from llamapkg.priority import (
    ConflictResolutionResult,
    PriorityRuleEntry,
    PrioritySyncResult,
    is_resource_cfg_priority_synced,
    list_priority_rules,
    reset_mod_priority,
    resolve_conflict_priority,
    set_mod_priority,
    sync_resource_cfg_priorities,
)
from llamapkg.profiles import (
    ProfileApplyResult,
    ProfileError,
    ProfileLaunchResult,
    ProfileSpec,
    build_lockfile,
    delete_profile,
    launch_with_profile,
    list_profiles,
    load_profile,
    read_lockfile,
    render_lockfile_markdown,
    save_profile,
    update_profile_preset,
    use_profile,
    write_lockfile,
)
from llamapkg.providers import (
    CurseForgeProvider,
    ManualDownloadRequiredError,
    PatreonProvider,
    ProviderError,
    RemoteMod,
    UpdateCheckResult,
    WebProvider,
    build_default_registry,
    derive_file_pattern,
    infer_version_from_filename,
    parse_patreon_url,
    parse_web_url,
)
from llamapkg.rollback import (
    RollbackResult,
    RollbackSnapshot,
    delete_rollback_snapshot,
    list_rollback_snapshots,
    prune_rollback_snapshots,
    rollback_mod,
)
from llamapkg.saves import (
    SaveBackupRecord,
    SaveRestoreResult,
    SaveSlotInfo,
    create_save_backup,
    delete_save_backup,
    list_save_backups,
    list_save_slots,
    restore_save_backup,
)
from llamapkg.selfupdate import AppUpdateInfo, check_for_app_update
from llamapkg.trash import (
    TrashItemRecord,
    empty_trash,
    list_trash_items,
    purge_trash_item,
    restore_trash_item,
)
from llamapkg.tray import (
    CacheClearResult,
    TrayItemRecord,
    TrayScanReport,
    _infer_tray_kind,
    add_tray_item,
    clear_sims4_cache,
    extract_tray_thumbnail,
    list_tray_items,
    read_trayitem_details,
    remove_tray_item,
    scan_tray_folder,
)
from llamapkg.tray_cc import (
    MatchedTrayCC,
    TrayCCReport,
    TrayExportResult,
    export_tray_with_cc,
    inspect_tray_cc,
    trash_matched_tray_cc,
)


@dataclass(slots=True)
class WorkspaceSummary:
    """High-level status snapshot displayed in TUI/GUI headers."""

    mods_dir: Path | None
    game_data_dir: Path | None
    total_mods: int
    enabled_mods: int
    deploy_mode: str
    bisect_active: bool
    bisect_step: int | None = None
    bisect_culprit: str | None = None
    error: str | None = None


@dataclass(slots=True)
class BatchActionResult:
    """Summary returned by multi-select batch operations in the GUI/TUI."""

    action: str
    succeeded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    cascaded: list[str] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def total_changed(self) -> int:
        return len(self.succeeded) + len(self.cascaded)


@dataclass(slots=True)
class RemoteInstallResult:
    """Outcome of installing a remote mod from CurseForge or a URL via the GUI."""

    status: str  # "installed" | "manual-opened" | "manual-required"
    message: str
    mod: ModRecord | None = None
    manual_url: str | None = None


@dataclass(slots=True)
class UpdateApplyItem:
    """Outcome of applying or handing off an update for a single remote-tracked mod."""

    slug: str
    provider: str
    status: str  # "updated" | "updated-from-downloads" | "manual-opened" | "manual-required" | "up-to-date" | "bookmark" | "error"
    old_version: str
    new_version: str | None = None
    message: str = ""
    manual_url: str | None = None


@dataclass(slots=True)
class RestoreItemResult:
    """Outcome of previewing or restoring one entry from a portable lockfile."""

    slug: str
    provider: str
    desired_enabled: bool
    status: str  # "installed" | "enabled" | "disabled" | "already-present" | "would-install" | "would-toggle" | "manual-opened" | "manual-required" | "local-missing" | "error"
    message: str = ""
    manual_url: str | None = None


@dataclass(slots=True)
class RestoreReport:
    """Summary of previewing or restoring a portable LlamaPkg lockfile."""

    lockfile_path: Path
    dry_run: bool
    items: list[RestoreItemResult] = field(default_factory=list)

    @property
    def installed_count(self) -> int:
        return sum(1 for i in self.items if i.status == "installed")

    @property
    def toggled_count(self) -> int:
        return sum(1 for i in self.items if i.status in {"enabled", "disabled"})

    @property
    def manual_count(self) -> int:
        return sum(1 for i in self.items if i.status in {"manual-opened", "manual-required"})

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.items if i.status == "error")


@dataclass(slots=True)
class ModFileEntryInfo:
    """Live inspection snapshot for a single file inside an installed mod."""

    rel_mods_path: str
    rel_stage_path: str
    file_type: str
    size_bytes: int
    sha256: str
    deployed_exists: bool
    is_symlink: bool
    staged_exists: bool

    @property
    def status_label(self) -> str:
        if self.deployed_exists:
            return "Symlink OK" if self.is_symlink else "File OK"
        return "Staged (OFF)" if self.staged_exists else "Missing!"


@dataclass(slots=True)
class ModInspection:
    """Full metadata and live file inspection record for a mod (`info <slug>`)."""

    mod: ModRecord
    staging_dir: Path
    mods_dir: Path | None
    total_size_bytes: int
    files: list[ModFileEntryInfo] = field(default_factory=list)
    max_poly_count: int | None = None
    mesh_summary: str | None = None
    dependents: list[str] = field(default_factory=list)
    missing_requires: list[str] = field(default_factory=list)
    disabled_requires: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TrayFileEntryInfo:
    """Live inspection snapshot for a single file belonging to a Tray item."""

    filename: str
    file_ext: str
    size_bytes: int
    deployed_exists: bool
    is_symlink: bool
    staged_exists: bool

    @property
    def status_label(self) -> str:
        if self.deployed_exists:
            if self.is_symlink:
                return "Symlink OK"
            return "File OK" if self.staged_exists else "In-Game File"
        return "Staged Only" if self.staged_exists else "Missing!"


@dataclass(slots=True)
class TrayInspection:
    """Full metadata, preview photo, and live file inspection record for a Tray item."""

    item: TrayItemRecord
    tray_dir: Path | None
    staging_dir: Path | None
    kind: str
    creator: str | None = None
    description: str | None = None
    total_size_bytes: int = 0
    cover_path: Path | None = None
    files: list[TrayFileEntryInfo] = field(default_factory=list)


def format_size_bytes(size: int) -> str:
    """Format a byte count into a readable string (B, KB, MB, GB)."""
    val = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{size} B"


def _infer_remote_categories(remote_categories: list[str]) -> list[str]:
    """Map CurseForge category labels into LlamaPkg normalized categories."""
    mapped: list[str] = []
    for raw in remote_categories:
        low = raw.lower()
        if any(k in low for k in ("fix", "bug", "patch")):
            mapped.append("bug-fix")
        elif any(k in low for k in ("build", "buy", "lot", "furniture", "decor")):
            mapped.append("build-buy")
        elif any(k in low for k in ("cas", "cloth", "hair", "makeup", "skin", "accessor", "sim")):
            mapped.append("cas")
        elif any(k in low for k in ("ui", "interface", "menu", "camera", "loading")):
            mapped.append("ui")
        elif any(k in low for k in ("library", "core", "injector", "framework")):
            mapped.append("library")
        elif any(k in low for k in ("override", "default")):
            mapped.append("override")
        elif any(k in low for k in ("util", "cheat", "tool", "command")):
            mapped.append("utility")
        elif any(k in low for k in ("game", "career", "trait", "aspiration", "social", "event")):
            mapped.append("gameplay")
    return parse_categories(mapped)


class LlamaPkgController:
    """Facade wrapping all core LlamaPkg operations for GUI and TUI frontends."""

    def __init__(
        self,
        *,
        paths: AppPaths,
        config: AppConfig,
        explicit_mods_dir: Path | None = None,
    ) -> None:
        self.paths = paths
        self.config = config
        self.explicit_mods_dir = explicit_mods_dir
        self.db = Database(paths.db_file)
        self.mods_dir: Path | None = None
        self.game_data_dir: Path | None = None
        self.detect_error: str | None = None
        self._thumbcache_index: LocalThumbCacheIndex | None = None
        self.last_dependency_warning: str | None = None
        self._resolve_workspace()

    def _resolve_workspace(self) -> None:
        try:
            mods_dir, game_data_dir, _ = resolve_mods_dir(
                self.config, explicit_mods_dir=self.explicit_mods_dir
            )
            self.mods_dir = mods_dir
            self.game_data_dir = game_data_dir or (
                mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir
            )
            self.detect_error = None
        except FileNotFoundError as exc:
            self.mods_dir = None
            self.game_data_dir = None
            self.detect_error = str(exc)

    def _require_mods_dir(self) -> Path:
        return self._require_manager().mods_dir

    def _require_manager(self) -> ModManager:
        if self.mods_dir is None:
            self._resolve_workspace()
        if self.mods_dir is None:
            raise FileNotFoundError(
                self.detect_error
                or "No Sims 4 Mods directory configured. Set mods_dir with `llamapkg config set mods_dir ...`."
            )
        return ModManager(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
        )

    def summary(self) -> WorkspaceSummary:
        mods = self.db.list_mods()
        bisect = load_bisect_state(self.paths)
        return WorkspaceSummary(
            mods_dir=self.mods_dir,
            game_data_dir=self.game_data_dir,
            total_mods=len(mods),
            enabled_mods=sum(1 for m in mods if m.enabled),
            deploy_mode=self.config.deploy_mode,
            bisect_active=bisect is not None,
            bisect_step=bisect.step if bisect else None,
            bisect_culprit=bisect.culprit if bisect else None,
            error=self.detect_error,
        )

    def list_mods(
        self,
        *,
        search: str = "",
        category: str | None = None,
        state: str | None = None,  # "all" | "enabled" | "disabled"
    ) -> list[ModRecord]:
        enabled_filter: bool | None = None
        if state == "enabled":
            enabled_filter = True
        elif state == "disabled":
            enabled_filter = False
        cat = None if (not category or category == "all") else category
        mods = self.db.list_mods(enabled=enabled_filter, category=cat)
        needle = search.strip().lower()
        if needle:
            mods = [
                m
                for m in mods
                if needle in m.slug.lower()
                or needle in m.name.lower()
                or any(needle in c.lower() for c in m.categories)
                or needle in m.source_provider.lower()
                or (m.notes is not None and needle in m.notes.lower())
                or any(needle in r.lower() for r in m.requires)
                or any(
                    needle in f.rel_mods_path.lower() or needle in f.rel_stage_path.lower()
                    for f in m.files
                )
            ]
        return mods

    def category_options(self) -> list[str]:
        counts = self.db.category_counts()
        seen = list(STANDARD_CATEGORIES)
        for cat in sorted(counts.keys()):
            if cat != "uncategorized" and cat not in seen:
                seen.append(cat)
        return seen

    def find_enabled_dependents(self, slug: str) -> list[tuple[ModRecord, str]]:
        """Return all enabled mods transitively requiring `slug` as `(mod, via_slug)`."""
        return find_transitive_dependents(self.db, [slug], enabled_only=True)

    def set_mod_enabled(self, slug: str, enabled: bool) -> ModRecord:
        """Explicitly enable or disable a single mod by slug."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        if mod.enabled == enabled:
            return mod
        updated, _ = self.toggle_mod(mod.slug, cascade_dependents=False)
        return updated

    def toggle_mod(self, slug: str, *, cascade_dependents: bool = False) -> tuple[ModRecord, int]:
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        manager = self._require_manager()
        self.last_dependency_warning = None
        if mod.enabled:
            cascaded = (
                find_transitive_dependents(self.db, [mod.slug], enabled_only=True)
                if cascade_dependents
                else []
            )
            updated, count = manager.disable(mod.slug)
            if cascade_dependents and cascaded:
                disabled_names: list[str] = []
                for dep_mod, _ in cascaded:
                    cur = self.db.get_mod(dep_mod.slug)
                    if cur is not None and cur.enabled:
                        _, c2 = manager.disable(dep_mod.slug)
                        count += c2
                        disabled_names.append(dep_mod.slug)
                if disabled_names:
                    self.last_dependency_warning = (
                        f"Also disabled {len(disabled_names)} dependent mod(s): "
                        + ", ".join(disabled_names[:5])
                        + (f" (+{len(disabled_names) - 5} more)" if len(disabled_names) > 5 else "")
                    )
            else:
                enabled_deps = find_transitive_dependents(self.db, [mod.slug], enabled_only=True)
                if enabled_deps:
                    names = ", ".join(d.slug for d, _ in enabled_deps[:5])
                    more = f" (+{len(enabled_deps) - 5} more)" if len(enabled_deps) > 5 else ""
                    self.last_dependency_warning = (
                        f"Warning: {len(enabled_deps)} enabled mod(s) require {mod.slug!r}: {names}{more}"
                    )
            return updated, count

        updated, count = manager.enable(mod.slug)
        missing, disabled = self.db.check_dependency_issues(mod.slug)
        if missing or disabled:
            parts = []
            if missing:
                parts.append("missing: " + ", ".join(missing))
            if disabled:
                parts.append("disabled: " + ", ".join(disabled))
            self.last_dependency_warning = (
                f"Warning: {mod.slug!r} has unmet library dependency ({'; '.join(parts)})"
            )
        return updated, count

    def set_all_enabled(self, enabled: bool, *, category: str | None = None) -> int:
        manager = self._require_manager()
        cat = None if (not category or category == "all") else category
        targets = self.db.list_mods(enabled=not enabled, category=cat)
        for mod in targets:
            if enabled:
                manager.enable(mod.slug)
            else:
                manager.disable(mod.slug)
        return len(targets)

    def set_category(self, slug: str, category: str | list[str] | None) -> ModRecord:
        updated = self.db.set_categories(slug, category)
        if updated is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        return updated

    def set_categories(self, slug: str, categories: list[str] | str | None) -> ModRecord:
        updated = self.db.set_categories(slug, categories)
        if updated is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        return updated

    # ── Multi-Select Batch Actions ───────────────────────────────────────────

    def batch_set_enabled(
        self,
        slugs: list[str],
        enabled: bool,
        *,
        cascade_dependents: bool = True,
    ) -> BatchActionResult:
        """Enable or disable multiple mods at once with dependency guardrails & cascade."""
        manager = self._require_manager()
        ordered = list(dict.fromkeys(s for s in slugs if s))
        res = BatchActionResult(action="enable" if enabled else "disable")
        if not ordered:
            return res

        if not enabled and cascade_dependents:
            selected_set = set(ordered)
            enabled_seeds = [
                m.slug
                for s in ordered
                if (m := self.db.get_mod(s)) is not None and m.enabled
            ]
            cascaded_set: set[str] = {
                dep_mod.slug
                for dep_mod, _ in find_transitive_dependents(
                    self.db, enabled_seeds, enabled_only=True
                )
                if dep_mod.slug not in selected_set
            }
            for slug in ordered:
                mod = self.db.get_mod(slug)
                if mod is None:
                    res.errors.append((slug, "Not installed"))
                    continue
                if not mod.enabled:
                    res.skipped.append(mod.slug)
                    continue
                try:
                    manager.disable(mod.slug)
                    res.succeeded.append(mod.slug)
                except Exception as exc:
                    res.errors.append((mod.slug, str(exc)))
            for dep_slug in sorted(cascaded_set):
                dep_mod = self.db.get_mod(dep_slug)
                if dep_mod is not None and dep_mod.enabled:
                    try:
                        manager.disable(dep_slug)
                        res.cascaded.append(dep_slug)
                    except Exception as exc:
                        res.errors.append((dep_slug, str(exc)))
            if res.cascaded:
                res.warnings.append(
                    f"Also disabled {len(res.cascaded)} dependent mod(s): {', '.join(res.cascaded[:5])}"
                )
            return res

        for slug in ordered:
            mod = self.db.get_mod(slug)
            if mod is None:
                res.errors.append((slug, "Not installed"))
                continue
            if mod.enabled == enabled:
                res.skipped.append(mod.slug)
                continue
            try:
                if enabled:
                    manager.enable(mod.slug)
                    missing, disabled = self.db.check_dependency_issues(mod.slug)
                    if missing or disabled:
                        parts = []
                        if missing:
                            parts.append("missing: " + ", ".join(missing))
                        if disabled:
                            parts.append("disabled: " + ", ".join(disabled))
                        res.warnings.append(f"{mod.slug} unmet deps ({'; '.join(parts)})")
                else:
                    manager.disable(mod.slug)
                res.succeeded.append(mod.slug)
            except Exception as exc:
                res.errors.append((mod.slug, str(exc)))
        return res

    def batch_toggle_mods(
        self,
        slugs: list[str],
        *,
        cascade_dependents: bool = True,
    ) -> BatchActionResult:
        """Toggle a batch: disable all if any selected mod is enabled, else enable all."""
        ordered = list(dict.fromkeys(s for s in slugs if s))
        mods = [m for s in ordered if (m := self.db.get_mod(s)) is not None]
        any_enabled = any(m.enabled for m in mods)
        return self.batch_set_enabled(
            ordered, not any_enabled, cascade_dependents=cascade_dependents
        )

    def batch_update_categories(
        self,
        slugs: list[str],
        categories: list[str] | str | None,
        *,
        mode: str = "add",  # "add" | "replace" | "remove"
    ) -> BatchActionResult:
        """Add, replace, or remove categories across multiple selected mods."""
        ordered = list(dict.fromkeys(s for s in slugs if s))
        norm = parse_categories(categories)
        res = BatchActionResult(action=f"categories:{mode}")
        for slug in ordered:
            mod = self.db.get_mod(slug)
            if mod is None:
                res.errors.append((slug, "Not installed"))
                continue
            existing = list(mod.categories)
            if mode == "replace":
                new_cats = list(norm)
            elif mode == "remove":
                drop = set(norm)
                new_cats = [c for c in existing if c not in drop]
            else:  # "add"
                new_cats = parse_categories([*existing, *norm])
            if new_cats == existing:
                res.skipped.append(mod.slug)
                continue
            self.db.set_categories(mod.slug, new_cats)
            res.succeeded.append(mod.slug)
        return res

    def batch_remove_mods(
        self,
        slugs: list[str],
        *,
        permanent: bool = False,
    ) -> BatchActionResult:
        """Move multiple selected mods to recoverable Trash (or delete permanently)."""
        manager = self._require_manager()
        ordered = list(dict.fromkeys(s for s in slugs if s))
        res = BatchActionResult(action="purge" if permanent else "trash")
        for slug in ordered:
            try:
                manager.remove(slug, permanent=permanent)
                res.succeeded.append(slug)
            except Exception as exc:
                res.errors.append((slug, str(exc)))
        return res

    def batch_save_to_profile(
        self,
        slugs: list[str],
        profile_name: str,
        *,
        mode: str = "add",  # "add" | "replace"
        description: str | None = None,
    ) -> ProfileSpec:
        """Create or update a named profile with the selected mod slugs."""
        clean_name = profile_name.strip()
        if not clean_name:
            raise ValueError("Profile name cannot be empty.")
        ordered = [s for s in dict.fromkeys(slugs) if self.db.get_mod(s) is not None]
        if not ordered:
            raise ValueError("Select at least one installed mod first.")

        combined = list(ordered)
        if mode == "add":
            try:
                prev = load_profile(self.paths, clean_name)
                combined = sorted({*prev.enabled_mods, *ordered})
            except ProfileError:
                pass
        return save_profile(
            paths=self.paths,
            db=self.db,
            name=clean_name,
            description=description,
            enabled_mods=combined,
        )

    def batch_remove_tray_items(
        self,
        slugs: list[str],
        *,
        permanent: bool = False,
    ) -> BatchActionResult:
        """Move multiple selected Tray items to recoverable Trash (or delete permanently)."""
        ordered = list(dict.fromkeys(s for s in slugs if s))
        res = BatchActionResult(action="tray-purge" if permanent else "tray-trash")
        for slug in ordered:
            try:
                self.remove_tray_item(slug, permanent=permanent)
                res.succeeded.append(slug)
            except Exception as exc:
                res.errors.append((slug, str(exc)))
        return res

    def update_and_link_mod(
        self,
        slug: str,
        *,
        name: str | None = None,
        new_slug: str | None = None,
        version: str | None = None,
        category: str | None = None,
        categories: list[str] | None = None,
        provider: str = "local",
        curseforge_id: str | None = None,
        file_id: str | None = None,
        source_url: str | None = None,
        download_url: str | None = None,
        manifest_url: str | None = None,
        feed_url: str | None = None,
        file_pattern: str | None = None,
        post_filter: str | None = None,
        notes: str | None = ...,  # type: ignore[assignment]
        requires: list[str] | str | None = ...,  # type: ignore[assignment]
        alt_links: list[dict[str, str]] | str | None = ...,  # type: ignore[assignment]
    ) -> ModRecord:
        """Edit a mod's name/slug/version/categories and link or unlink its remote source."""
        existing = self.db.get_mod(slug)
        if existing is None:
            raise ValueError(f"Mod {slug!r} is not installed.")

        active_slug = existing.slug
        target_slug = normalize_slug(new_slug) if (new_slug and new_slug.strip()) else existing.slug
        target_name = name.strip() if (name and name.strip()) else existing.name

        if target_slug != existing.slug:
            manager = self._require_manager()
            renamed = manager.rename(existing.slug, new_slug=target_slug, new_name=target_name)
            active_slug = renamed.slug
        elif target_name != existing.name:
            self.db.update_mod_details(active_slug, name=target_name)

        if categories is not None:
            norm_cats = parse_categories(categories)
        elif category is not None:
            norm_cats = parse_categories(category)
        else:
            norm_cats = list(existing.categories)
        self.db.update_mod_details(
            active_slug,
            name=target_name,
            version=version.strip() if (version and version.strip()) else None,
            categories=norm_cats,
            notes=notes,
            requires=requires,
        )

        prov = provider.strip().lower()
        current = self.db.get_mod(active_slug)
        if current is None:
            raise ValueError(f"Mod {active_slug!r} is not installed.")

        from llamapkg.alt_links import normalize_alt_links

        preserved_alt = (
            list(current.alt_links)
            if alt_links is ...
            else normalize_alt_links(alt_links)
        )

        def _with_alt(base_meta: dict[str, Any]) -> dict[str, Any]:
            merged = dict(base_meta)
            if preserved_alt:
                merged["alt_links"] = preserved_alt
            else:
                merged.pop("alt_links", None)
            return merged

        if prov == "local":
            updated = self.db.update_source_link(
                active_slug,
                source_provider="local",
                source_id=None,
                source_file_id=None,
                source_url=None,
                source_meta=_with_alt({}),
            )
        elif prov == "curseforge":
            cf_id = (curseforge_id or "").strip()
            if not cf_id:
                raise ValueError("CurseForge Mod ID is required when linking to CurseForge.")
            cf_url = (source_url or "").strip() or None
            if not cf_url and self.config.curseforge.api_key:
                try:
                    remote = CurseForgeProvider(self.config.curseforge).get_mod(cf_id)
                    cf_url = remote.website_url
                except Exception:
                    pass
            updated = self.db.update_source_link(
                active_slug,
                source_provider="curseforge",
                source_id=cf_id,
                source_file_id=(file_id or "").strip() or current.source_file_id,
                source_url=cf_url,
                source_meta=_with_alt({}),
            )
        elif prov == "patreon":
            raw_url = (source_url or "").strip()
            if not raw_url:
                raise ValueError("Patreon creator or post URL is required.")
            target = parse_patreon_url(raw_url)
            meta: dict[str, Any] = {
                "kind": target.kind,
                "creator": target.creator,
                "file_pattern": (file_pattern or "").strip()
                or derive_file_pattern(active_slug, active_slug),
            }
            if feed_url and feed_url.strip():
                meta["feed_url"] = feed_url.strip()
            if post_filter and post_filter.strip():
                meta["post_filter"] = post_filter.strip()
            updated = self.db.update_source_link(
                active_slug,
                source_provider="patreon",
                source_id=target.source_id,
                source_file_id=(file_id or "").strip() or target.post_id or current.source_file_id,
                source_url=target.url,
                source_meta=_with_alt(meta),
            )
        elif prov == "itch":
            from llamapkg.providers.itch import parse_itch_url

            raw_url = (source_url or "").strip()
            if not raw_url:
                raise ValueError(
                    "itch.io project URL is required (e.g. https://<creator>.itch.io/<project>)."
                )
            itch_target = parse_itch_url(raw_url)
            meta = {
                "creator": itch_target.creator,
                "project": itch_target.project,
                "file_pattern": (file_pattern or "").strip()
                or derive_file_pattern(active_slug, active_slug),
            }
            if feed_url and feed_url.strip():
                meta["feed_url"] = feed_url.strip()
            if post_filter and post_filter.strip():
                meta["post_filter"] = post_filter.strip()
            updated = self.db.update_source_link(
                active_slug,
                source_provider="itch",
                source_id=itch_target.source_id,
                source_file_id=(file_id or "").strip()
                or itch_target.post_id
                or current.source_file_id,
                source_url=itch_target.url,
                source_meta=_with_alt(meta),
            )
        elif prov == "web":
            primary = (source_url or download_url or manifest_url or "").strip()
            if not primary:
                raise ValueError("A website URL, download URL, or manifest URL is required.")
            target = parse_web_url(primary)
            meta = {
                "host": target.host,
                "file_pattern": (file_pattern or "").strip()
                or derive_file_pattern(active_slug, active_slug),
            }
            if download_url and download_url.strip():
                meta["download_url"] = parse_web_url(download_url.strip()).url
            elif target.auto_download_url and not (
                (manifest_url and manifest_url.strip()) or target.auto_manifest_url
            ):
                meta["download_url"] = target.auto_download_url
            elif target.is_direct_download and not (
                (manifest_url and manifest_url.strip()) or target.auto_manifest_url
            ):
                meta["download_url"] = target.url
            if manifest_url and manifest_url.strip():
                meta["manifest_url"] = parse_web_url(manifest_url.strip()).url
            elif target.auto_manifest_url:
                meta["manifest_url"] = target.auto_manifest_url
            if feed_url and feed_url.strip():
                meta["feed_url"] = feed_url.strip()
            elif target.auto_feed_url:
                meta["feed_url"] = target.auto_feed_url
            elif not meta.get("download_url") and not meta.get("manifest_url"):
                web_prov = WebProvider(self.config.web)
                if target.site_kind in {"mts", "tsr"}:
                    pmeta = web_prov.fetch_page_metadata(target.url)
                    if pmeta.get("updated_at"):
                        meta["page_updated_at"] = pmeta["updated_at"]
                    if pmeta.get("title"):
                        meta["page_title"] = pmeta["title"]
                    if pmeta.get("thumbnail_url"):
                        meta["thumbnail_url"] = pmeta["thumbnail_url"]
                else:
                    discovered_feed = web_prov.discover_feed_url(target.url)
                    if discovered_feed:
                        meta["feed_url"] = discovered_feed
            if post_filter and post_filter.strip():
                meta["post_filter"] = post_filter.strip()
            updated = self.db.update_source_link(
                active_slug,
                source_provider="web",
                source_id=target.source_id,
                source_file_id=(
                    (file_id or "").strip()
                    or meta.get("page_updated_at")
                    or current.source_file_id
                ),
                source_url=target.url,
                source_meta=_with_alt(meta),
            )
        else:
            raise ValueError(f"Unsupported provider {provider!r}.")

        if updated is None:
            raise RuntimeError(f"Mod {active_slug!r} disappeared during update.")
        return updated

    def add_mod(
        self,
        source_path: Path,
        *,
        slug: str | None = None,
        category: str | None = None,
        replace: bool = False,
        allow_unsafe: bool = False,
    ) -> InstallReport:
        manager = self._require_manager()
        return manager.add(
            source_path,
            slug=slug,
            display_name=slug,
            category=category,
            replace=replace,
            allow_unsafe=allow_unsafe,
        )

    def import_local_paths(
        self,
        source_paths: list[Path],
        *,
        target: str = "mods",  # "mods" | "tray"
    ) -> tuple[list[str], list[str]]:
        """Batch-import dropped or picked local archives, files, or folders into Mods/ or Tray/."""
        imported: list[str] = []
        errors: list[str] = []
        for raw_path in source_paths:
            path = raw_path.expanduser()
            if not path.exists():
                errors.append(f"{path.name}: path does not exist")
                continue
            try:
                if target == "tray":
                    rec, _ = self.add_tray_item(path)
                    imported.append(f"{rec.slug} ({len(rec.files)}f)")
                else:
                    rep = self.add_mod(path)
                    dup_notes = [w for w in rep.warnings if w.startswith(("Duplicate ", "Same filename:"))]
                    suffix = " [duplicate warning!]" if dup_notes else ""
                    imported.append(f"{rep.mod.slug} ({len(rep.mod.files)}f){suffix}")
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        return imported, errors

    def remove_mod(self, slug: str, *, permanent: bool = False) -> tuple[ModRecord, int]:
        manager = self._require_manager()
        return manager.remove(slug, permanent=permanent)

    def adopt(
        self,
        *,
        dry_run: bool = False,
        group_loose: str | None = None,
        category: str | list[str] | None = None,
        categories: str | list[str] | None = None,
        flat: bool = False,
        targets: list[str] | None = None,
    ) -> AdoptReport:
        mods_dir = self._require_mods_dir()
        chosen_cats = categories if categories is not None else category
        cleaned_group = group_loose.strip() if (group_loose and group_loose.strip()) else None
        return adopt_mods(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            targets=targets,
            group_loose=cleaned_group,
            category=chosen_cats,
            flat=flat,
            dry_run=dry_run,
        )

    def run_doctor(
        self,
        *,
        fix_cache: bool = False,
        fix_resource_cfg: bool = False,
        fix_empty_dirs: bool = False,
        fix_options_ini: bool = False,
    ) -> DoctorReport:
        mods_dir = self._require_mods_dir()
        return run_doctor(
            mods_dir=mods_dir,
            db=self.db,
            paths=self.paths,
            game_data_dir=self.game_data_dir,
            fix_cache=fix_cache,
            fix_resource_cfg=fix_resource_cfg,
            fix_empty_dirs=fix_empty_dirs,
            fix_options_ini=fix_options_ini,
        )

    def fix_options_ini_mods(
        self, *, enable_mods: bool = True, enable_scripts: bool = True
    ) -> tuple[bool, str]:
        """Safely enable Custom Content & Script Mods in The Sims 4/Options.ini."""
        self._require_manager()
        return fix_options_ini_mods(
            self.game_data_dir,
            enable_mods=enable_mods,
            enable_scripts=enable_scripts,
        )

    def scan_conflicts(self, *, include_metadata: bool = False) -> ConflictReport:
        mods_dir = self._require_mods_dir()
        return scan_package_conflicts(
            mods_dir=mods_dir,
            db=self.db,
            include_metadata=include_metadata,
            sample_limit=25,
        )

    def list_priority_rules(self, *, include_default: bool = True) -> list[PriorityRuleEntry]:
        return list_priority_rules(self.db, include_default=include_default)

    def is_priority_synced(self) -> bool:
        if self.mods_dir is None:
            return True
        return is_resource_cfg_priority_synced(self.mods_dir, self.db)

    def set_mod_priority(self, slug: str, priority: int) -> tuple[ModRecord, PrioritySyncResult]:
        mods_dir = self._require_mods_dir()
        return set_mod_priority(slug, priority, db=self.db, mods_dir=mods_dir)

    def reset_mod_priority(self, slug: str) -> tuple[ModRecord, PrioritySyncResult]:
        mods_dir = self._require_mods_dir()
        return reset_mod_priority(slug, db=self.db, mods_dir=mods_dir)

    def resolve_conflict(
        self,
        winner_slug: str,
        loser_slug: str,
    ) -> ConflictResolutionResult:
        mods_dir = self._require_mods_dir()
        return resolve_conflict_priority(
            winner_slug, loser_slug, db=self.db, mods_dir=mods_dir
        )

    def sync_priority_rules(self) -> PrioritySyncResult:
        mods_dir = self._require_mods_dir()
        return sync_resource_cfg_priorities(
            mods_dir, self.db, create_if_missing=True
        )

    def list_cc_bundles(self) -> list[BundleManifest]:
        return list_cc_bundles(self.paths)

    def list_bundle_eligible_mods(self) -> list[ModRecord]:
        return list_bundle_eligible_mods(self.db, self.paths)

    def create_cc_bundle(
        self,
        name: str,
        member_slugs: list[str],
        *,
        categories: list[str] | str | None = None,
        replace: bool = False,
    ) -> BundleCreateResult:
        mods_dir = self._require_mods_dir()
        return create_cc_bundle(
            name,
            member_slugs,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            categories=categories,
            replace=replace,
        )

    def rebuild_cc_bundle(self, bundle_slug: str) -> BundleCreateResult:
        mods_dir = self._require_mods_dir()
        return rebuild_cc_bundle(
            bundle_slug,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
        )

    def unmerge_cc_bundle(self, bundle_slug: str) -> BundleUnmergeResult:
        mods_dir = self._require_mods_dir()
        return unmerge_cc_bundle(
            bundle_slug,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
        )

    def scan_duplicates(self, *, include_disabled: bool = False) -> DuplicateReport:
        mods_dir = self._require_mods_dir()
        return scan_duplicates(
            mods_dir=mods_dir,
            db=self.db,
            paths=self.paths,
            include_disabled=include_disabled,
        )

    def scan_high_poly(
        self,
        *,
        threshold: int = DEFAULT_HIGH_POLY_THRESHOLD,
        include_all: bool = False,
    ) -> PolyScanReport:
        mods_dir = self._require_mods_dir()
        return scan_high_poly_packages(
            mods_dir=mods_dir,
            db=self.db,
            threshold=threshold,
            include_all=include_all,
        )

    def scan_mod_health(self, *, include_disabled: bool = False) -> HealthScanReport:
        """Scan Mods/ (and optionally disabled staged mods) for wrong-game, corrupt, or stray files."""
        mods_dir = self._require_mods_dir()
        return scan_mod_health(
            mods_dir,
            db=self.db,
            paths=self.paths,
            include_disabled=include_disabled,
        )

    def scan_cas_cc(
        self,
        *,
        installed_packs: set[str] | None = None,
        game_install_dir: Path | None = None,
    ) -> CasCCScanReport:
        """Scan CASP .package resources in Mods/ for missing custom meshes and disabled/missing required packs."""
        mods_dir = self._require_mods_dir()
        return scan_cas_cc_dependencies(
            mods_dir,
            db=self.db,
            paths=self.paths,
            installed_packs=installed_packs,
            game_install_dir=game_install_dir,
        )

    def inspect_cas_cc(self, target: Path | None = None) -> Any:
        """Inspect CASP flags, ages, genders, body types, and swatch colors across Mods/ or a package."""
        from llamapkg.cas_fixer import inspect_cas_packages

        resolved = target.expanduser() if target is not None else self._require_mods_dir()
        return inspect_cas_packages(resolved, db=self.db)

    def apply_cas_batch_fix(
        self,
        fix_ids: list[str],
        *,
        target_paths: list[Path] | None = None,
        dry_run: bool = False,
        create_backup: bool = True,
    ) -> Any:
        """Preview or apply safe CAS CC batch fixes with automatic backup."""
        from llamapkg.cas_fixer import apply_cas_batch_fix

        mods_dir = self._require_mods_dir()
        return apply_cas_batch_fix(
            fix_ids,
            mods_dir=mods_dir,
            paths=self.paths,
            db=self.db,
            target_paths=target_paths,
            dry_run=dry_run,
            create_backup=create_backup,
        )

    def list_cas_backups(self) -> list[Any]:
        """List saved CAS batch-fix rollback backups."""
        from llamapkg.cas_fixer import list_cas_backups

        return list_cas_backups(self.paths)

    def restore_cas_backup(self, backup_id: str) -> Any:
        """Restore original `.package` files from a CAS batch-fix backup."""
        from llamapkg.cas_fixer import restore_cas_backup

        return restore_cas_backup(backup_id, paths=self.paths)

    def trash_health_issues(
        self,
        issues: list[HealthIssue],
        *,
        permanent: bool = False,
    ) -> HealthCleanupResult:
        """Move selected broken/wrong-game/stray items safely into recoverable Trash."""
        mods_dir = self._require_mods_dir()
        return trash_health_issues(
            issues,
            mods_dir=mods_dir,
            paths=self.paths,
            config=self.config,
            db=self.db,
            permanent=permanent,
        )

    def trash_duplicate_entries(
        self,
        entries: list[DuplicateEntry],
        *,
        permanent: bool = False,
    ) -> DuplicateCleanupResult:
        mods_dir = self._require_mods_dir()
        return trash_duplicate_entries(
            entries,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            permanent=permanent,
        )

    def list_log_files(self) -> list[LogFileEntry]:
        if self.game_data_dir is None:
            return []
        return discover_log_files(self.game_data_dir)

    def inspect_log(self, log_path: Path | None = None) -> LogInspectionResult | None:
        if log_path is not None:
            return inspect_log_file(log_path.expanduser(), db=self.db, paths=self.paths)
        return self.inspect_latest_log()

    def inspect_latest_log(self) -> LogInspectionResult | None:
        if self.game_data_dir is None:
            return None
        entries = discover_log_files(self.game_data_dir)
        if not entries:
            return None
        preferred = next((e for e in entries if e.kind != "crash"), entries[0])
        return inspect_log_file(preferred.path, db=self.db, paths=self.paths)

    def clear_cache(self, *, include_logs: bool = False) -> CacheClearResult:
        if self.game_data_dir is None:
            raise FileNotFoundError("Sims 4 game data directory not detected.")
        self._thumbcache_index = None
        return clear_sims4_cache(self.game_data_dir, include_logs=include_logs)

    @property
    def tray_dir(self) -> Path | None:
        if self.config.tray_dir is not None:
            return self.config.tray_dir.expanduser()
        if self.game_data_dir is None:
            return None
        return self.game_data_dir / "Tray"

    def list_tray_items(self, *, search: str = "") -> list[TrayItemRecord]:
        items = list_tray_items(self.paths)
        needle = search.strip().lower()
        if not needle:
            return items
        return [
            item
            for item in items
            if needle in item.slug.lower()
            or needle in item.name.lower()
            or any(needle in f.lower() for f in item.files)
        ]

    def add_tray_item(
        self,
        source_path: Path,
        *,
        slug: str | None = None,
        force: bool = False,
        allow_unsafe: bool = False,
    ) -> tuple[TrayItemRecord, list[str]]:
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None:
            raise FileNotFoundError(
                self.detect_error
                or "Sims 4 user data directory not detected. Configure Mods Directory in Settings first."
            )
        return add_tray_item(
            source_path,
            paths=self.paths,
            config=self.config,
            tray_dir=self.tray_dir,
            slug=slug,
            force=force,
            allow_unsafe=allow_unsafe,
        )

    def scan_security(
        self,
        target: Path | None = None,
        *,
        include_disabled: bool = False,
        use_clamav: bool = False,
        use_virustotal: bool = False,
    ) -> Any:
        """Run the 3-Layer Mod Security Scanner on Mods/ or a specific archive/file/folder."""
        import tempfile

        from llamapkg.archives import extract_source, unwrap_single_root
        from llamapkg.security import scan_mods_security, scan_path_security

        if target is not None:
            src = target.expanduser()
            if not src.exists():
                raise FileNotFoundError(f"Target path does not exist: {src}")
            if src.is_file() and src.suffix.lower() in {".zip", ".7z", ".rar"}:
                with tempfile.TemporaryDirectory(prefix="llamapkg-secscan-") as tmp_raw:
                    tmp_dir = Path(tmp_raw)
                    extract_source(src, tmp_dir)
                    payload_root = unwrap_single_root(tmp_dir)
                    return scan_path_security(
                        payload_root,
                        target_label=str(src),
                        use_clamav=use_clamav,
                        use_virustotal=use_virustotal,
                        security_config=self.config.security,
                    )
            return scan_path_security(
                src,
                target_label=str(src),
                use_clamav=use_clamav,
                use_virustotal=use_virustotal,
                security_config=self.config.security,
            )

        mods_dir = self._require_manager().mods_dir
        return scan_mods_security(
            mods_dir,
            db=self.db,
            include_disabled=include_disabled,
            use_clamav=use_clamav,
            use_virustotal=use_virustotal,
            security_config=self.config.security,
        )

    def quarantine_security_findings(self, findings: list[Any]) -> tuple[list[str], int]:
        """Safely disable managed mods and trash unmanaged files flagged by the security scanner."""
        from llamapkg.security import trash_security_findings

        manager = self._require_manager()
        mods_dir = manager.mods_dir
        recs = trash_security_findings(findings, paths=self.paths, mods_dir=mods_dir, db=self.db)
        disabled_mods: list[str] = []
        for slug in sorted({f.owner_slug for f in findings if f.owner_slug}):
            mod = self.db.get_mod(slug)
            if mod is not None and mod.enabled:
                manager.disable(slug)
                disabled_mods.append(slug)
        return disabled_mods, len(recs)

    def list_security_exclusions(self) -> list[str]:
        """Return currently excluded/trusted mod slugs for the security scanner."""
        return list(self.config.security.excluded_slugs)

    def exclude_security_mod(self, slug: str) -> list[str]:
        """Add a trusted mod slug/pattern to the security scanner allowlist."""
        from llamapkg.config import add_security_exclusion

        updated = add_security_exclusion(slug, self.paths)
        self.config = load_config(self.paths)
        return updated

    def check_compat(
        self,
        *,
        feed_urls: list[str] | str | None = None,
        refresh: bool = True,
    ) -> Any:
        """Check installed mods against configured (or cached) Patch Compatibility feeds."""
        from llamapkg.compat import check_mod_compatibility
        from llamapkg.config import normalize_compat_feed_urls

        explicit = normalize_compat_feed_urls(feed_urls) if feed_urls is not None else None
        return check_mod_compatibility(
            self.db,
            self.paths,
            self.config.compat,
            feed_urls=explicit,
            refresh=refresh,
        )

    def get_cached_compat_map(self) -> dict[str, Any]:
        """Return offline cached `{slug_lower: CompatMatch}` for instant Mod card/table badges."""
        from llamapkg.compat import load_cached_compat_report

        return load_cached_compat_report(self.db, self.paths).by_slug()

    def disable_broken_compat_mods(
        self,
        *,
        slugs: list[str] | None = None,
    ) -> BatchActionResult:
        """Safely disable enabled mods flagged BROKEN in compatibility feed (with dependency cascade)."""
        if slugs is None:
            from llamapkg.compat import load_cached_compat_report

            slugs = load_cached_compat_report(self.db, self.paths).enabled_broken_slugs
        if not slugs:
            return BatchActionResult(action="disable")
        return self.batch_set_enabled(slugs, False, cascade_dependents=True)

    def unexclude_security_mod(self, slug: str) -> list[str]:
        """Remove a mod slug/pattern from the security scanner allowlist."""
        from llamapkg.config import remove_security_exclusion

        updated = remove_security_exclusion(slug, self.paths)
        self.config = load_config(self.paths)
        return updated

    def remove_tray_item(self, slug: str, *, permanent: bool = False) -> tuple[TrayItemRecord, int]:
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None:
            raise FileNotFoundError("Sims 4 user data directory not detected.")
        return remove_tray_item(
            slug,
            paths=self.paths,
            tray_dir=self.tray_dir,
            permanent=permanent,
        )

    def list_trash_items(self) -> list[TrashItemRecord]:
        return list_trash_items(self.paths)

    def restore_trash_item(self, query: str, *, force: bool = False) -> TrashItemRecord:
        if self.mods_dir is None:
            self._resolve_workspace()
        return restore_trash_item(
            query,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            tray_dir=self.tray_dir,
            force=force,
        )

    def purge_trash_item(self, query: str) -> TrashItemRecord:
        return purge_trash_item(query, paths=self.paths)

    def empty_trash(self) -> tuple[int, int]:
        return empty_trash(paths=self.paths)

    # ── Pre-Update Version Rollback ──────────────────────────────────────────

    def list_rollback_snapshots(self, slug: str | None = None) -> list[RollbackSnapshot]:
        return list_rollback_snapshots(self.paths, slug=slug)

    def rollback_mod(
        self,
        slug: str,
        snapshot_id: str | None = None,
        *,
        clear_cache: bool = True,
        snapshot_current: bool = True,
        force: bool = False,
    ) -> RollbackResult:
        mods_dir = self._require_mods_dir()
        res = rollback_mod(
            slug,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            snapshot_id=snapshot_id,
            game_data_dir=self.game_data_dir,
            clear_cache=clear_cache,
            snapshot_current=snapshot_current,
            force=force,
        )
        if res.cache_cleared:
            self._thumbcache_index = None
        return res

    def delete_rollback_snapshot(self, slug: str, snapshot_id: str) -> RollbackSnapshot:
        return delete_rollback_snapshot(self.paths, slug, snapshot_id)

    def clear_rollback_snapshots(
        self,
        slug: str | None = None,
        *,
        keep: int = 0,
    ) -> tuple[int, int]:
        return prune_rollback_snapshots(self.paths, slug=slug, keep=keep)

    # ── Library Insights & Downloads Watcher ─────────────────────────────────

    def get_library_insights(
        self,
        *,
        top_n: int = 12,
        include_doctor: bool = True,
    ) -> LibraryInsightsReport:
        if self.mods_dir is None:
            self._resolve_workspace()
        return analyze_library_insights(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=self.mods_dir,
            tray_dir=self.tray_dir,
            game_data_dir=self.game_data_dir,
            top_n=top_n,
            include_doctor=include_doctor,
        )

    def list_downloads_archives(self) -> tuple[Path | None, list[tuple[Path, float, int]]]:
        """Return `(downloads_dir, [(path, mtime, size), ...])` for Sims 4 mod archives in ~/Downloads."""
        dl_dir = resolve_browser_downloads_dir(self.config)
        if not dl_dir.is_dir():
            return None, []
        valid_exts = {".zip", ".7z", ".rar", ".package", ".ts4script"}
        found: list[tuple[Path, float, int]] = []
        try:
            with os.scandir(dl_dir) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    low = entry.name.lower()
                    if low.endswith((".part", ".crdownload", ".tmp", ".download")):
                        continue
                    p = Path(entry.path)
                    if p.suffix.lower() not in valid_exts:
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                        if st.st_size <= 0:
                            continue
                        found.append((p, float(st.st_mtime), int(st.st_size)))
                    except OSError:
                        continue
        except OSError:
            return dl_dir, []
        found.sort(key=lambda item: (item[1], item[0].name.lower()), reverse=True)
        return dl_dir, found

    # ── Shareable Mod Collections (.llamapack) & Opt-In Self-Update ──────────

    def export_collection(
        self,
        dest_path: Path,
        *,
        title: str,
        author: str | None = None,
        description: str | None = None,
        tags: list[str] | str | None = None,
        enabled_only: bool = False,
        profile_name: str | None = None,
        slugs: list[str] | None = None,
        category: str | None = None,
    ) -> tuple[Path, ModCollection]:
        from llamapkg.gameversion import read_game_version

        game_ver, _ = read_game_version(self.game_data_dir)
        coll = build_collection(
            paths=self.paths,
            db=self.db,
            title=title,
            author=author,
            description=description,
            tags=tags,
            game_version=game_ver,
            enabled_only=enabled_only,
            profile_name=profile_name,
            slugs=slugs,
            category=category,
        )
        written = write_collection(coll, dest_path)
        return written, coll

    def preview_collection_import(self, src_path: Path) -> CollectionImportPlan:
        coll = read_collection(src_path)
        return preview_collection_import(coll, self.db)

    def apply_collection_metadata(self, collection: ModCollection) -> list[str]:
        return apply_collection_metadata(collection, self.db)

    def check_app_update(
        self,
        *,
        channel: str | None = None,
        refresh: bool = False,
    ) -> AppUpdateInfo:
        return check_for_app_update(
            self.paths,
            channel=channel or self.config.ui.update_channel,
            refresh=refresh,
        )

    def scan_tray(self) -> TrayScanReport:
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None:
            raise FileNotFoundError(
                self.detect_error
                or "Sims 4 user data directory not detected. Configure Mods Directory in Settings first."
            )
        return scan_tray_folder(paths=self.paths, tray_dir=self.tray_dir)

    def inspect_tray_cc(
        self,
        slug: str,
        *,
        include_disabled: bool = False,
    ) -> TrayCCReport:
        self._require_manager()
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None or self.mods_dir is None:
            raise FileNotFoundError("Sims 4 Mods/ and Tray/ folders must be configured first.")
        return inspect_tray_cc(
            slug,
            paths=self.paths,
            db=self.db,
            tray_dir=self.tray_dir,
            mods_dir=self.mods_dir,
            include_disabled=include_disabled,
        )

    def export_tray_with_cc(
        self,
        slug: str,
        output_zip: Path,
        *,
        include_cc: bool = True,
        selected_cc_paths: list[str] | None = None,
        include_disabled: bool = False,
    ) -> TrayExportResult:
        self._require_manager()
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None or self.mods_dir is None:
            raise FileNotFoundError("Sims 4 Mods/ and Tray/ folders must be configured first.")
        return export_tray_with_cc(
            slug,
            output_zip,
            paths=self.paths,
            db=self.db,
            tray_dir=self.tray_dir,
            mods_dir=self.mods_dir,
            include_cc=include_cc,
            selected_cc_paths=selected_cc_paths,
            include_disabled=include_disabled,
        )

    def trash_matched_tray_cc(
        self,
        items: list[MatchedTrayCC],
    ) -> tuple[list[str], list[str]]:
        mods_dir = self._require_mods_dir()
        return trash_matched_tray_cc(
            items,
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
        )

    def inspect_tray_item(self, slug: str) -> TrayInspection:
        """Return full metadata, parsed .trayitem info, cover photo, and live file statuses."""
        norm = normalize_slug(slug)
        item = next((i for i in list_tray_items(self.paths) if i.slug.lower() == norm), None)
        if item is None:
            raise ValueError(f"Tray item {slug!r} is not installed.")

        stage_dir = self.paths.data_dir / "tray_staging" / item.slug
        active_stage = stage_dir if stage_dir.is_dir() else None
        tdir = self.tray_dir

        entries: list[TrayFileEntryInfo] = []
        total_bytes = 0
        parsed_kind: str | None = None
        creator: str | None = None
        description: str | None = None

        for fname in item.files:
            staged_p = (active_stage / fname) if active_stage is not None else None
            dep_p = (tdir / fname) if tdir is not None else None
            staged_exists = bool(staged_p is not None and staged_p.is_file())
            is_symlink = bool(dep_p is not None and dep_p.is_symlink())
            deployed_exists = bool(dep_p is not None and dep_p.exists())

            src_for_read = staged_p if staged_exists else (dep_p if deployed_exists else None)
            size_b = 0
            if src_for_read is not None:
                try:
                    size_b = src_for_read.stat().st_size
                except OSError:
                    size_b = 0
                if Path(fname).suffix.lower() == ".trayitem" and parsed_kind is None:
                    _, parsed_kind, creator, description = read_trayitem_details(src_for_read)

            total_bytes += size_b
            entries.append(
                TrayFileEntryInfo(
                    filename=fname,
                    file_ext=Path(fname).suffix.lower().lstrip(".") or "tray",
                    size_bytes=size_b,
                    deployed_exists=deployed_exists,
                    is_symlink=is_symlink,
                    staged_exists=staged_exists,
                )
            )

        kind = _infer_tray_kind(item.files, parsed_kind)
        cover_path = self.get_tray_cover_path(item.slug)
        return TrayInspection(
            item=item,
            tray_dir=tdir,
            staging_dir=active_stage,
            kind=kind,
            creator=creator,
            description=description,
            total_size_bytes=total_bytes,
            cover_path=cover_path,
            files=entries,
        )

    def list_profiles(self) -> list[ProfileSpec]:
        return list_profiles(self.paths)

    def get_profile(self, name: str) -> ProfileSpec:
        return load_profile(self.paths, name)

    def save_profile(
        self,
        name: str,
        *,
        description: str | None = None,
        empty: bool = False,
        linked_save_slot: Any = ...,
        linked_save_label: Any = ...,
        disabled_packs: Any = ...,
        clear_cache_on_launch: bool | None = None,
        backup_save_on_launch: bool | None = None,
    ) -> ProfileSpec:
        kwargs: dict[str, Any] = {}
        if linked_save_slot is not ...:
            kwargs["linked_save_slot"] = linked_save_slot
        if linked_save_label is not ...:
            kwargs["linked_save_label"] = linked_save_label
        if disabled_packs is not ...:
            kwargs["disabled_packs"] = disabled_packs
        if clear_cache_on_launch is not None:
            kwargs["clear_cache_on_launch"] = clear_cache_on_launch
        if backup_save_on_launch is not None:
            kwargs["backup_save_on_launch"] = backup_save_on_launch
        return save_profile(
            paths=self.paths,
            db=self.db,
            name=name,
            description=description,
            empty=empty,
            **kwargs,
        )

    def update_profile_preset(
        self,
        name: str,
        *,
        description: Any = ...,
        linked_save_slot: Any = ...,
        linked_save_label: Any = ...,
        disabled_packs: Any = ...,
        clear_cache_on_launch: bool | None = None,
        backup_save_on_launch: bool | None = None,
    ) -> ProfileSpec:
        kwargs: dict[str, Any] = {}
        if description is not ...:
            kwargs["description"] = description
        if linked_save_slot is not ...:
            kwargs["linked_save_slot"] = linked_save_slot
        if linked_save_label is not ...:
            kwargs["linked_save_label"] = linked_save_label
        if disabled_packs is not ...:
            kwargs["disabled_packs"] = disabled_packs
        if clear_cache_on_launch is not None:
            kwargs["clear_cache_on_launch"] = clear_cache_on_launch
        if backup_save_on_launch is not None:
            kwargs["backup_save_on_launch"] = backup_save_on_launch
        return update_profile_preset(paths=self.paths, name=name, **kwargs)

    def use_profile(self, name: str) -> ProfileApplyResult:
        mods_dir = self._require_mods_dir()
        return use_profile(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            name=name,
            game_data_dir=self.game_data_dir,
        )

    def launch_profile(
        self,
        name: str,
        *,
        clear_cache: bool | None = None,
        force_clear_cache: bool = False,
        apply_disabled_packs: bool = True,
        backup_save: bool | None = None,
        dry_run: bool = False,
    ) -> ProfileLaunchResult:
        """Switch to a saved profile, apply its Save & Pack launch preset, and launch The Sims 4."""
        mods_dir = self._require_mods_dir()
        res = launch_with_profile(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            name=name,
            game_data_dir=self.game_data_dir,
            clear_cache=clear_cache,
            force_clear_cache=force_clear_cache,
            apply_disabled_packs=apply_disabled_packs,
            backup_save=backup_save,
            dry_run=dry_run,
        )
        if not dry_run and (res.applied.cache_cleared or res.launch.cache_cleared_files):
            self._thumbcache_index = None
        return res

    def delete_profile(self, name: str) -> str:
        return delete_profile(self.paths, name)

    def export_lockfile(
        self,
        dest_path: Path,
        *,
        enabled_only: bool = False,
        profile_name: str | None = None,
        slugs: list[str] | None = None,
        category: str | None = None,
        title: str | None = None,
        description: str | None = None,
    ) -> Path:
        lockfile = build_lockfile(
            paths=self.paths,
            db=self.db,
            enabled_only=enabled_only,
            profile_name=profile_name,
            slugs=slugs,
            category=category,
            title=title,
            description=description,
        )
        return write_lockfile(lockfile, dest_path)

    def export_modlist_markdown(
        self,
        dest_path: Path,
        *,
        enabled_only: bool = False,
        profile_name: str | None = None,
        slugs: list[str] | None = None,
        category: str | None = None,
        title: str | None = None,
        description: str | None = None,
    ) -> Path:
        lockfile = build_lockfile(
            paths=self.paths,
            db=self.db,
            enabled_only=enabled_only,
            profile_name=profile_name,
            slugs=slugs,
            category=category,
            title=title,
            description=description,
        )
        md = render_lockfile_markdown(lockfile)
        dest = dest_path.expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(md, encoding="utf-8")
        return dest

    def restore_lockfile(
        self,
        lockfile_path: Path,
        *,
        dry_run: bool = False,
        open_manual: bool = False,
        force: bool = False,
    ) -> RestoreReport:
        """Preview or restore mods, categories, and enabled states from a portable lockfile."""
        lockfile = read_lockfile(lockfile_path)
        manager = None if dry_run else self._require_manager()
        if not dry_run:
            self.paths.ensure_dirs()
        registry = build_default_registry()
        dl_dir = resolve_browser_downloads_dir(self.config)
        report = RestoreReport(lockfile_path=lockfile_path.expanduser(), dry_run=dry_run)

        for entry in lockfile.mods:
            existing = self.db.get_mod(entry.slug)
            if existing is not None:
                if entry.categories and existing.categories != entry.categories and not dry_run:
                    self.db.set_categories(existing.slug, entry.categories)
                if existing.enabled == entry.enabled:
                    report.items.append(
                        RestoreItemResult(
                            slug=entry.slug,
                            provider=entry.source_provider,
                            desired_enabled=entry.enabled,
                            status="already-present",
                            message=f"Already installed ({'enabled' if existing.enabled else 'disabled'})",
                        )
                    )
                elif dry_run:
                    want = "enable" if entry.enabled else "disable"
                    report.items.append(
                        RestoreItemResult(
                            slug=entry.slug,
                            provider=entry.source_provider,
                            desired_enabled=entry.enabled,
                            status="would-toggle",
                            message=f"Would {want} existing mod",
                        )
                    )
                else:
                    if manager is None:
                        raise RuntimeError("Mod manager is required when not in dry-run mode.")
                    if entry.enabled:
                        manager.enable(existing.slug, force=force)
                        report.items.append(
                            RestoreItemResult(
                                slug=entry.slug,
                                provider=entry.source_provider,
                                desired_enabled=True,
                                status="enabled",
                                message="Enabled existing mod",
                            )
                        )
                    else:
                        manager.disable(existing.slug)
                        report.items.append(
                            RestoreItemResult(
                                slug=entry.slug,
                                provider=entry.source_provider,
                                desired_enabled=False,
                                status="disabled",
                                message="Disabled existing mod",
                            )
                        )
                continue

            # Not installed locally yet.
            if entry.source_provider == "local":
                report.items.append(
                    RestoreItemResult(
                        slug=entry.slug,
                        provider="local",
                        desired_enabled=entry.enabled,
                        status="local-missing",
                        message="Local-only mod (add archive manually via Add Mod)",
                    )
                )
                continue

            if dry_run:
                report.items.append(
                    RestoreItemResult(
                        slug=entry.slug,
                        provider=entry.source_provider,
                        desired_enabled=entry.enabled,
                        status="would-install",
                        message=f"Would install from {entry.source_provider} ({entry.source_url or entry.source_id or 'tracked'})",
                        manual_url=entry.source_url,
                    )
                )
                continue

            if manager is None:
                raise RuntimeError("Mod manager is required to restore missing mods.")
            try:
                archive_path: Path | None = None
                verified_by: str | None = None
                new_meta = dict(entry.source_meta or {})
                installed_file_id = entry.source_file_id

                if entry.source_provider == "curseforge" and entry.source_id:
                    cf_provider = registry.create("curseforge", self.config)
                    try:
                        dl = cf_provider.download_file(
                            entry.source_id,
                            file_id=entry.source_file_id,
                            dest_dir=self.paths.downloads_dir / "curseforge" / entry.source_id,
                        )
                        archive_path = dl.archive_path
                        installed_file_id = dl.file.file_id
                    except ManualDownloadRequiredError as exc:
                        match = find_matching_download(dl_dir, exc.file)
                        if match is not None:
                            archive_path = match.path
                            verified_by = match.verified_by
                            installed_file_id = exc.file.file_id
                        else:
                            page_url = exc.file_page_url or entry.source_url
                            if open_manual and page_url:
                                open_in_browser(page_url)
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="curseforge",
                                        desired_enabled=entry.enabled,
                                        status="manual-opened",
                                        message="Opened CurseForge page — download to ~/Downloads then re-run Restore",
                                        manual_url=page_url,
                                    )
                                )
                            else:
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="curseforge",
                                        desired_enabled=entry.enabled,
                                        status="manual-required",
                                        message=f"Manual download required ({page_url or 'CurseForge'})",
                                        manual_url=page_url,
                                    )
                                )
                            continue

                elif entry.source_provider == "web":
                    web_provider = WebProvider(self.config.web)
                    dl_url = new_meta.get("download_url")
                    expected_sha: str | None = None
                    if not dl_url and new_meta.get("manifest_url"):
                        _, _, dl_url, expected_sha = web_provider.fetch_manifest(
                            str(new_meta["manifest_url"])
                        )
                    if dl_url:
                        try:
                            dl, validators = web_provider.download_direct_url(
                                str(dl_url),
                                dest_dir=self.paths.downloads_dir / "web" / entry.slug,
                                page_url=entry.source_url,
                                expected_sha256=expected_sha,
                                fallback_slug=entry.slug,
                            )
                            archive_path = dl.archive_path
                            new_meta.update(validators)
                        except ManualDownloadRequiredError:
                            archive_path = None

                    if archive_path is None:
                        pattern = str(new_meta.get("file_pattern") or f"*{entry.slug}*")
                        match = find_matching_pattern_download(dl_dir, pattern)
                        if match is not None:
                            archive_path = match.path
                            verified_by = match.verified_by
                        else:
                            page_url = entry.source_url or (str(dl_url) if dl_url else None)
                            if open_manual and page_url:
                                open_in_browser(page_url)
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="web",
                                        desired_enabled=entry.enabled,
                                        status="manual-opened",
                                        message="Opened website in browser — download to ~/Downloads then re-run Restore",
                                        manual_url=page_url,
                                    )
                                )
                            else:
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="web",
                                        desired_enabled=entry.enabled,
                                        status="manual-required",
                                        message=f"Manual download required ({page_url or 'website'})",
                                        manual_url=page_url,
                                    )
                                )
                            continue

                elif entry.source_provider == "itch":
                    from llamapkg.providers.base import RemoteFile
                    from llamapkg.providers.itch import ItchProvider

                    itch_provider = ItchProvider(self.config.itch)
                    if (
                        (self.config.itch.api_key or "").strip()
                        and entry.source_file_id
                        and str(entry.source_file_id).isdigit()
                    ):
                        try:
                            rmod = RemoteMod(
                                provider="itch",
                                mod_id=entry.source_id or entry.slug,
                                slug=entry.slug,
                                name=entry.name,
                                website_url=entry.source_url,
                            )
                            rfile = RemoteFile(
                                file_id=str(entry.source_file_id),
                                display_name=entry.version,
                                file_name=str(new_meta.get("archive_name") or f"{entry.slug}.zip"),
                            )
                            dl = itch_provider.download_file(
                                rmod,
                                rfile,
                                self.paths.downloads_dir / "itch" / entry.slug,
                            )
                            archive_path = dl.archive_path
                        except ManualDownloadRequiredError:
                            archive_path = None

                    if archive_path is None:
                        pattern = str(new_meta.get("file_pattern") or f"*{entry.slug}*")
                        match = find_matching_pattern_download(dl_dir, pattern)
                        if match is not None:
                            archive_path = match.path
                            verified_by = match.verified_by
                        else:
                            if open_manual and entry.source_url:
                                open_in_browser(entry.source_url)
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="itch",
                                        desired_enabled=entry.enabled,
                                        status="manual-opened",
                                        message="Opened itch.io in browser — download to ~/Downloads then re-run Restore",
                                        manual_url=entry.source_url,
                                    )
                                )
                            else:
                                report.items.append(
                                    RestoreItemResult(
                                        slug=entry.slug,
                                        provider="itch",
                                        desired_enabled=entry.enabled,
                                        status="manual-required",
                                        message=f"Manual download required ({entry.source_url or 'itch.io'})",
                                        manual_url=entry.source_url,
                                    )
                                )
                            continue

                elif entry.source_provider == "patreon":
                    pattern = str(new_meta.get("file_pattern") or f"*{entry.slug}*")
                    match = find_matching_pattern_download(dl_dir, pattern)
                    if match is not None:
                        archive_path = match.path
                        verified_by = match.verified_by
                    else:
                        if open_manual and entry.source_url:
                            open_in_browser(entry.source_url)
                            report.items.append(
                                RestoreItemResult(
                                    slug=entry.slug,
                                    provider="patreon",
                                    desired_enabled=entry.enabled,
                                    status="manual-opened",
                                    message="Opened Patreon in browser — download to ~/Downloads then re-run Restore",
                                    manual_url=entry.source_url,
                                )
                            )
                        else:
                            report.items.append(
                                RestoreItemResult(
                                    slug=entry.slug,
                                    provider="patreon",
                                    desired_enabled=entry.enabled,
                                    status="manual-required",
                                    message=f"Manual download required ({entry.source_url or 'Patreon'})",
                                    manual_url=entry.source_url,
                                )
                            )
                        continue
                else:
                    report.items.append(
                        RestoreItemResult(
                            slug=entry.slug,
                            provider=entry.source_provider,
                            desired_enabled=entry.enabled,
                            status="error",
                            message=f"Unsupported provider {entry.source_provider!r}",
                        )
                    )
                    continue

                if archive_path is None:
                    raise RuntimeError(f"Expected downloaded archive for {entry.slug!r}.")
                manager.add(
                    archive_path,
                    slug=entry.slug,
                    display_name=entry.name,
                    version=entry.version,
                    enabled=entry.enabled,
                    force=force,
                    replace=True,
                    source_provider=entry.source_provider,
                    source_id=entry.source_id,
                    source_file_id=installed_file_id,
                    source_url=entry.source_url,
                    source_meta=new_meta,
                    categories=entry.categories or None,
                )
                via = f" (verified by {verified_by})" if verified_by else ""
                report.items.append(
                    RestoreItemResult(
                        slug=entry.slug,
                        provider=entry.source_provider,
                        desired_enabled=entry.enabled,
                        status="installed",
                        message=f"Installed {entry.version}{via}",
                    )
                )
            except Exception as exc:
                report.items.append(
                    RestoreItemResult(
                        slug=entry.slug,
                        provider=entry.source_provider,
                        desired_enabled=entry.enabled,
                        status="error",
                        message=str(exc),
                    )
                )

        return report

    def bisect_status(self) -> BisectState | None:
        return load_bisect_state(self.paths)

    # ── Sims 4 Pack Disabler (`-disablepacks:...`) ───────────────────────────

    def list_packs(self) -> list[tuple[Sims4Pack, bool]]:
        return list_packs_with_state(self.paths)

    def get_disabled_packs(self) -> list[str]:
        return load_disabled_packs(self.paths)

    def get_disable_packs_flag(self) -> str:
        return build_disable_packs_flag(load_disabled_packs(self.paths))

    def set_disabled_packs(self, codes: list[str] | str) -> tuple[list[str], str]:
        saved = save_disabled_packs(self.paths, parse_pack_codes(codes))
        return saved, build_disable_packs_flag(saved)

    def toggle_pack_disabled(self, code: str) -> tuple[bool, str]:
        norm = parse_pack_codes([code])[0]
        current = set(load_disabled_packs(self.paths))
        if norm in current:
            current.remove(norm)
            is_disabled = False
        else:
            current.add(norm)
            is_disabled = True
        saved = save_disabled_packs(self.paths, current)
        return is_disabled, build_disable_packs_flag(saved)

    # ── Sims 4 Saves Backup & Rollback (`The Sims 4/saves/`) ─────────────────

    @property
    def saves_dir(self) -> Path | None:
        if self.game_data_dir is None:
            self._resolve_workspace()
        if self.game_data_dir is None:
            return None
        return self.game_data_dir / "saves"

    def list_save_slots(self) -> list[SaveSlotInfo]:
        sdir = self.saves_dir
        if sdir is None:
            return []
        return list_save_slots(sdir)

    def list_save_backups(self) -> list[SaveBackupRecord]:
        return list_save_backups(self.paths)

    def create_save_backup(
        self,
        *,
        label: str | None = None,
        include_versions: bool = True,
    ) -> SaveBackupRecord:
        sdir = self.saves_dir
        if sdir is None:
            raise FileNotFoundError(
                self.detect_error
                or "Sims 4 user data directory not detected. Configure Mods Directory in Settings first."
            )
        return create_save_backup(
            sdir,
            paths=self.paths,
            label=label,
            include_versions=include_versions,
        )

    def restore_save_backup(
        self,
        query: str,
        *,
        create_safety_backup: bool = True,
    ) -> SaveRestoreResult:
        sdir = self.saves_dir
        if sdir is None:
            raise FileNotFoundError("Sims 4 user data directory not detected.")
        return restore_save_backup(
            query,
            saves_dir=sdir,
            paths=self.paths,
            create_safety_backup=create_safety_backup,
        )

    def delete_save_backup(self, query: str) -> SaveBackupRecord:
        return delete_save_backup(query, paths=self.paths)

    def open_saves_folder(self) -> tuple[bool, str]:
        sdir = self.saves_dir
        if sdir is None:
            return False, "Sims 4 saves directory is not detected yet."
        return open_in_file_manager(sdir)

    def launch_game(
        self,
        *,
        clear_stale_cache: bool = True,
        force_clear_cache: bool = False,
        apply_disabled_packs: bool = True,
        dry_run: bool = False,
    ) -> LaunchResult:
        """Clear stale Sims 4 cache (if needed) and launch The Sims 4 via Steam."""
        if self.mods_dir is None:
            self._resolve_workspace()
        res = launch_sims4(
            paths=self.paths,
            mods_dir=self.mods_dir,
            game_data_dir=self.game_data_dir,
            clear_stale_cache=clear_stale_cache,
            force_clear_cache=force_clear_cache,
            apply_disabled_packs=apply_disabled_packs,
            dry_run=dry_run,
        )
        if res.cache_cleared_files and not dry_run:
            self._thumbcache_index = None
        return res

    # ── Patch Day Safe Mode & GameVersion.txt Patch Detection ────────────────

    def check_game_version(self) -> GameVersionStatus:
        """Read `The Sims 4/GameVersion.txt` and detect newly installed EA patches."""
        if self.game_data_dir is None:
            self._resolve_workspace()
        return check_game_version(self.paths, self.game_data_dir, db=self.db)

    def acknowledge_game_version(
        self,
        *,
        mark_enabled_verified: bool = False,
    ) -> GameVersionStatus:
        """Acknowledge the current `GameVersion.txt` patch version and optionally stamp enabled mods."""
        if self.game_data_dir is None:
            self._resolve_workspace()
        gv = acknowledge_game_version(self.paths, self.game_data_dir, db=self.db)
        if mark_enabled_verified and gv.current_version:
            for mod in self.db.list_mods(enabled=True):
                self.db.update_mod_details(mod.slug, game_version=gv.current_version)
            gv = check_game_version(self.paths, self.game_data_dir, db=self.db)
        return gv

    def run_patch_day(
        self,
        *,
        dry_run: bool = False,
        save_restore_profile: bool = True,
        backup_saves: bool = True,
        clear_cache: bool = True,
        enable_options_ini: bool = False,
    ) -> PatchDayReport:
        mods_dir = self._require_mods_dir()
        rep = run_patch_day_safe_mode(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            game_data_dir=self.game_data_dir,
            dry_run=dry_run,
            save_restore_profile=save_restore_profile,
            backup_saves=backup_saves,
            clear_cache=clear_cache,
            enable_options_ini=enable_options_ini,
        )
        if rep.cache_cleared and not dry_run:
            self._thumbcache_index = None
        return rep

    def fix_options_ini(self) -> tuple[bool, str]:
        if self.game_data_dir is None:
            self._resolve_workspace()
        return fix_options_ini_mods(self.game_data_dir, enable_mods=True, enable_scripts=True)

    # ── Linux Desktop Launcher (`.desktop` + SVG Icon) ───────────────────────

    def desktop_launcher_status(self) -> DesktopInstallStatus:
        return get_desktop_status()

    def install_desktop_launcher(self) -> DesktopInstallStatus:
        return install_desktop_entry()

    def uninstall_desktop_launcher(self) -> DesktopInstallStatus:
        return uninstall_desktop_entry()

    def bisect_start(
        self,
        *,
        keep: list[str] | None = None,
        keep_categories: list[str] | None = None,
        clear_cache: bool = True,
    ) -> BisectActionResult:
        mods_dir = self._require_mods_dir()
        return bisect_start(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            game_data_dir=self.game_data_dir,
            keep=keep,
            keep_categories=keep_categories,
            clear_cache=clear_cache,
        )

    def bisect_verdict(self, verdict: str) -> BisectActionResult:
        mods_dir = self._require_mods_dir()
        return bisect_step(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            verdict=verdict,
            game_data_dir=self.game_data_dir,
        )

    def bisect_reset(self, *, disable_culprit: bool = False) -> BisectActionResult:
        mods_dir = self._require_mods_dir()
        return bisect_reset(
            paths=self.paths,
            config=self.config,
            db=self.db,
            mods_dir=mods_dir,
            game_data_dir=self.game_data_dir,
            disable_culprit=disable_culprit,
        )

    def check_updates(
        self,
        *,
        include_changelogs: bool = False,
        check_alt_links: bool = False,
    ) -> list[tuple[ModRecord, UpdateCheckResult | None, str | None]]:
        """Check all remote-tracked mods for updates without modifying disk."""
        registry = build_default_registry()
        registered = set(registry.available())
        results: list[tuple[ModRecord, UpdateCheckResult | None, str | None]] = []
        for mod in self.db.list_mods():
            if mod.source_provider not in registered:
                if check_alt_links and mod.alt_links:
                    from llamapkg.alt_links import check_alt_links_for_updates

                    alt_hits = check_alt_links_for_updates(mod, self.config)
                    hotfixes = [a for a in alt_hits if a.get("update_available")]
                    if hotfixes:
                        hf = hotfixes[0]
                        results.append(
                            (
                                mod,
                                UpdateCheckResult(
                                    slug=mod.slug,
                                    provider=f"alt:{hf['provider']}",
                                    source_id=hf["url"],
                                    installed_version=mod.version,
                                    installed_file_id=mod.source_file_id,
                                    update_available=True,
                                    manual_download_url=hf["url"],
                                    requires_manual_download=True,
                                    note=f"Alternate link ({hf['label']}): {hf['message']}",
                                ),
                                None,
                            )
                        )
                continue
            provider = registry.create(mod.source_provider, self.config)
            try:
                chk = provider.check_update(mod)
                if include_changelogs and chk.update_available and not chk.changelog:
                    latest_fid = chk.latest_file.file_id if chk.latest_file else None
                    try:
                        chk.changelog = provider.fetch_changelog(mod, file_id=latest_fid)
                    except Exception:
                        pass
                if check_alt_links and mod.alt_links:
                    from llamapkg.alt_links import check_alt_links_for_updates

                    alt_hits = check_alt_links_for_updates(mod, self.config)
                    hotfixes = [a for a in alt_hits if a.get("update_available")]
                    if hotfixes:
                        hf = hotfixes[0]
                        alt_msg = f"Alt hotfix ({hf['label']}): {hf['message']} [{hf['url']}]"
                        chk.note = f"{chk.note} | {alt_msg}" if chk.note else alt_msg
                        if not chk.update_available:
                            chk.update_available = True
                            chk.manual_download_url = hf["url"]
                            chk.requires_manual_download = True
                results.append((mod, chk, None))
            except Exception as exc:
                results.append((mod, None, str(exc)))
        return results

    def fetch_update_changelog(
        self,
        mod: ModRecord,
        check: UpdateCheckResult | None = None,
    ) -> str | None:
        """Fetch (and cache onto `check`) release notes for a tracked remote mod."""
        if check is not None and check.changelog:
            return check.changelog
        registry = build_default_registry()
        if mod.source_provider not in set(registry.available()):
            return None
        provider = registry.create(mod.source_provider, self.config)
        latest_fid = check.latest_file.file_id if (check and check.latest_file) else None
        text = provider.fetch_changelog(mod, file_id=latest_fid)
        if check is not None and text:
            check.changelog = text
        return text

    def search_remote(self, query: str, *, limit: int = 15) -> list[RemoteMod]:
        """Search CurseForge for Sims 4 mods."""
        q = query.strip()
        if not q:
            return []
        return CurseForgeProvider(self.config.curseforge).search(q, limit=limit)

    def install_remote(
        self,
        target: str,
        *,
        slug: str | None = None,
        categories: list[str] | None = None,
        open_manual: bool = True,
        replace: bool = True,
    ) -> RemoteInstallResult:
        """Install a mod by CurseForge numeric ID or direct http(s):// archive URL.

        For manual-download CurseForge mods (`allowModDistribution=false`) or webpage URLs,
        checks ~/Downloads first and otherwise opens the official page in the user's browser.
        """
        raw = target.strip()
        if not raw:
            raise ValueError("Enter a CurseForge Mod ID or an http(s):// URL.")

        manager = self._require_manager()
        self.paths.ensure_dirs()
        dl_dir = resolve_browser_downloads_dir(self.config)
        is_url = raw.lower().startswith(("http://", "https://"))

        if is_url:
            web_provider = WebProvider(self.config.web)
            parsed = parse_web_url(raw)
            if not parsed.is_direct_download:
                if open_manual:
                    _, open_msg = open_in_browser(parsed.url)
                    return RemoteInstallResult(
                        status="manual-opened",
                        manual_url=parsed.url,
                        message=(
                            f"Webpage URL is not a direct archive link. {open_msg} "
                            "Download the mod in your browser, then click 'Add Mod' and link its URL via 'Edit / Link'."
                        ),
                    )
                return RemoteInstallResult(
                    status="manual-required",
                    manual_url=parsed.url,
                    message="Webpage URL requires downloading the archive in your browser first.",
                )

            dl, validators = web_provider.download_direct_url(
                parsed.url,
                dest_dir=self.paths.downloads_dir / "web" / normalize_slug(parsed.host),
                fallback_slug=slug,
            )
            chosen_slug = normalize_slug(slug) if (slug and slug.strip()) else dl.mod.slug
            ver = infer_version_from_filename(dl.archive_path.name) or dl.archive_path.stem
            extra_meta = {
                "host": parsed.host,
                "download_url": parsed.url,
                "file_pattern": derive_file_pattern(dl.archive_path.name, chosen_slug),
                "archive_name": dl.archive_path.name,
                **validators,
            }
            rep = manager.add(
                dl.archive_path,
                slug=chosen_slug,
                display_name=slug.strip() if (slug and slug.strip()) else dl.mod.name,
                version=ver,
                replace=replace,
                source_provider="web",
                source_id=parsed.source_id,
                source_file_id=dl.file.file_id or None,
                source_url=parsed.url,
                source_meta=extra_meta,
                categories=parse_categories(categories) if categories else None,
            )
            return RemoteInstallResult(
                status="installed",
                mod=rep.mod,
                message=f"Installed {rep.mod.name} ({rep.mod.slug} {rep.mod.version}) from {parsed.host}.",
            )

        # CurseForge numeric mod ID
        cf_provider = CurseForgeProvider(self.config.curseforge)
        verified_by: str | None = None
        try:
            dl = cf_provider.download_file(
                raw,
                dest_dir=self.paths.downloads_dir / "curseforge" / raw,
            )
            archive_path = dl.archive_path
            remote_mod = dl.mod
            remote_file = dl.file
        except ManualDownloadRequiredError as exc:
            match = find_matching_download(dl_dir, exc.file)
            if match is None:
                if open_manual and exc.file_page_url:
                    _, open_msg = open_in_browser(exc.file_page_url)
                    return RemoteInstallResult(
                        status="manual-opened",
                        manual_url=exc.file_page_url,
                        message=(
                            f"{exc.mod.name} requires manual download on CurseForge. {open_msg} "
                            f"Once saved to {dl_dir}, click Install again (it will verify by SHA-1/MD5 automatically)."
                        ),
                    )
                return RemoteInstallResult(
                    status="manual-required",
                    manual_url=exc.file_page_url,
                    message=f"{exc.mod.name} requires downloading from {exc.file_page_url or 'CurseForge'}.",
                )
            archive_path = match.path
            remote_mod = exc.mod
            remote_file = exc.file
            verified_by = match.verified_by

        resolved_cats = parse_categories(categories) if categories else _infer_remote_categories(remote_mod.categories)
        rep = manager.add(
            archive_path,
            slug=normalize_slug(slug) if (slug and slug.strip()) else remote_mod.slug,
            display_name=slug.strip() if (slug and slug.strip()) else remote_mod.name,
            version=remote_file.display_name or remote_file.file_name or remote_file.file_id,
            replace=replace,
            source_provider="curseforge",
            source_id=remote_mod.mod_id,
            source_file_id=remote_file.file_id or None,
            source_url=remote_mod.website_url,
            categories=resolved_cats or None,
        )
        via = f" (from ~/Downloads, verified by {verified_by})" if verified_by else ""
        return RemoteInstallResult(
            status="installed",
            mod=rep.mod,
            message=f"Installed {rep.mod.name} ({rep.mod.version}) from CurseForge{via}.",
        )

    def apply_updates(
        self,
        slugs: list[str] | None = None,
        *,
        open_manual: bool = False,
    ) -> list[UpdateApplyItem]:
        """Download and apply available remote updates, or open browser pages for manual ones."""
        manager = self._require_manager()
        self.paths.ensure_dirs()
        registry = build_default_registry()
        registered = set(registry.available())
        dl_dir = resolve_browser_downloads_dir(self.config)

        if slugs:
            targets = [m for s in slugs if (m := self.db.get_mod(s)) is not None]
        else:
            targets = [m for m in self.db.list_mods() if m.source_provider in registered]

        items: list[UpdateApplyItem] = []
        for mod in targets:
            if mod.source_provider not in registered:
                continue
            provider = registry.create(mod.source_provider, self.config)
            try:
                chk = provider.check_update(mod)
            except Exception as exc:
                items.append(
                    UpdateApplyItem(
                        slug=mod.slug,
                        provider=mod.source_provider,
                        status="error",
                        old_version=mod.version,
                        message=str(exc),
                    )
                )
                continue

            is_patreon = mod.source_provider == "patreon"
            is_itch = mod.source_provider == "itch"
            is_web = mod.source_provider == "web"
            is_bookmark = (
                (
                    is_patreon
                    and not chk.update_available
                    and not mod.source_meta.get("feed_url")
                    and not (mod.source_meta.get("campaign_id") and self.config.patreon.access_token)
                )
                or (
                    is_itch
                    and not chk.update_available
                    and chk.latest_file is None
                )
                or (
                    is_web
                    and not chk.update_available
                    and not mod.source_meta.get("download_url")
                    and not mod.source_meta.get("feed_url")
                    and not mod.source_meta.get("manifest_url")
                )
            )

            if not chk.update_available and not (is_bookmark and open_manual):
                items.append(
                    UpdateApplyItem(
                        slug=mod.slug,
                        provider=mod.source_provider,
                        status="bookmark" if is_bookmark else "up-to-date",
                        old_version=mod.version,
                        manual_url=chk.manual_download_url or mod.source_url,
                        message="Bookmark (open page manually)" if is_bookmark else "Up to date",
                    )
                )
                continue

            try:
                if is_patreon or is_itch or is_web:
                    direct_dl_url = (
                        chk.latest_file.download_url
                        if (is_web and chk.update_available and chk.latest_file and chk.latest_file.download_url)
                        else None
                    )
                    archive_path: Path | None = None
                    verified_by: str | None = None
                    extra_validators: dict[str, str] = {}

                    if is_itch and chk.update_available and chk.latest_file and not chk.requires_manual_download:
                        from llamapkg.providers.itch import ItchProvider

                        if isinstance(provider, ItchProvider):
                            try:
                                rmod = RemoteMod(
                                    provider=provider.name,
                                    mod_id=mod.source_id or mod.slug,
                                    slug=mod.slug,
                                    name=mod.name,
                                    website_url=mod.source_url,
                                )
                                dl = provider.download_file(
                                    rmod,
                                    chk.latest_file,
                                    self.paths.downloads_dir / provider.name / mod.slug,
                                )
                                archive_path = dl.archive_path
                            except ManualDownloadRequiredError as exc:
                                chk.requires_manual_download = True
                                chk.manual_download_url = exc.file_page_url or chk.manual_download_url
                    elif direct_dl_url and isinstance(provider, WebProvider):
                        expected_sha256: str | None = None
                        if mod.source_meta.get("manifest_url"):
                            try:
                                _, _, _, expected_sha256 = provider.fetch_manifest(
                                    str(mod.source_meta["manifest_url"])
                                )
                            except ProviderError:
                                expected_sha256 = None
                        try:
                            dl, extra_validators = provider.download_direct_url(
                                direct_dl_url,
                                dest_dir=self.paths.downloads_dir / provider.name / mod.slug,
                                page_url=chk.manual_download_url or mod.source_url,
                                expected_sha256=expected_sha256,
                                fallback_slug=mod.slug,
                            )
                            archive_path = dl.archive_path
                        except ManualDownloadRequiredError as exc:
                            chk.requires_manual_download = True
                            chk.manual_download_url = exc.file_page_url or chk.manual_download_url

                    if archive_path is None:
                        pattern = str(
                            (mod.source_meta or {}).get("file_pattern")
                            or (chk.latest_file.file_name if chk.latest_file else None)
                            or f"*{mod.slug}*"
                        )
                        match = find_matching_pattern_download(
                            dl_dir, pattern, exclude_sha256=mod.archive_sha256
                        )
                        if match is not None:
                            archive_path = match.path
                            verified_by = match.verified_by
                        else:
                            page_url = chk.manual_download_url or mod.source_url
                            if open_manual and page_url:
                                open_in_browser(page_url)
                                items.append(
                                    UpdateApplyItem(
                                        slug=mod.slug,
                                        provider=mod.source_provider,
                                        status="manual-opened",
                                        old_version=mod.version,
                                        new_version=chk.latest_file.display_name if chk.latest_file else None,
                                        manual_url=page_url,
                                        message="Opened page in browser — save to ~/Downloads then click Import Downloads.",
                                    )
                                )
                            else:
                                items.append(
                                    UpdateApplyItem(
                                        slug=mod.slug,
                                        provider=mod.source_provider,
                                        status="manual-required",
                                        old_version=mod.version,
                                        new_version=chk.latest_file.display_name if chk.latest_file else None,
                                        manual_url=page_url,
                                        message="Manual download required.",
                                    )
                                )
                            continue

                    new_ver = (
                        (
                            chk.latest_file.display_name
                            if (
                                is_web
                                and mod.source_meta.get("manifest_url")
                                and chk.latest_file
                                and chk.latest_file.display_name
                            )
                            else None
                        )
                        or infer_version_from_filename(archive_path.name)
                        or (
                            chk.latest_file.display_name
                            if (chk.update_available and chk.latest_file and chk.latest_file.display_name)
                            else archive_path.stem
                        )
                    )
                    updated_meta = dict(mod.source_meta or {})
                    updated_meta["archive_name"] = archive_path.name
                    updated_meta.update(extra_validators)
                    if is_web and chk.latest_file and chk.latest_file.file_date and mod.source_url:
                        if parse_web_url(mod.source_url).site_kind in {"mts", "tsr"}:
                            updated_meta["page_updated_at"] = chk.latest_file.file_date
                    manager.add(
                        archive_path,
                        slug=mod.slug,
                        display_name=mod.name,
                        version=new_ver,
                        enabled=mod.enabled,
                        replace=True,
                        source_provider=provider.name,
                        source_id=mod.source_id,
                        source_file_id=(
                            chk.latest_file.file_id
                            if (chk.latest_file and chk.latest_file.file_id)
                            else mod.source_file_id
                        ),
                        source_url=mod.source_url,
                        source_meta=updated_meta,
                    )
                    items.append(
                        UpdateApplyItem(
                            slug=mod.slug,
                            provider=mod.source_provider,
                            status="updated-from-downloads" if verified_by else "updated",
                            old_version=mod.version,
                            new_version=new_ver,
                            message=f"Updated {mod.version} -> {new_ver}",
                        )
                    )
                else:
                    # CurseForge
                    if chk.latest_file is None:
                        raise RuntimeError(f"CurseForge update for {mod.slug!r} missing file metadata.")
                    archive_path = None
                    remote_name = mod.name
                    remote_url = mod.source_url
                    verified_by = None

                    if not chk.requires_manual_download:
                        try:
                            dl = provider.download_file(
                                chk.source_id,
                                file_id=chk.latest_file.file_id,
                                dest_dir=self.paths.downloads_dir / provider.name / chk.source_id,
                            )
                            archive_path = dl.archive_path
                            remote_name = dl.mod.name
                            remote_url = dl.mod.website_url
                        except ManualDownloadRequiredError as exc:
                            chk.requires_manual_download = True
                            chk.manual_download_url = exc.file_page_url or chk.manual_download_url

                    if archive_path is None:
                        match = find_matching_download(dl_dir, chk.latest_file)
                        if match is not None:
                            archive_path = match.path
                            verified_by = match.verified_by
                        else:
                            page_url = chk.manual_download_url or mod.source_url
                            if open_manual and page_url:
                                open_in_browser(page_url)
                                items.append(
                                    UpdateApplyItem(
                                        slug=mod.slug,
                                        provider=mod.source_provider,
                                        status="manual-opened",
                                        old_version=mod.version,
                                        new_version=chk.latest_file.display_name,
                                        manual_url=page_url,
                                        message="Opened CurseForge file page — save to ~/Downloads then click Import Downloads.",
                                    )
                                )
                            else:
                                items.append(
                                    UpdateApplyItem(
                                        slug=mod.slug,
                                        provider=mod.source_provider,
                                        status="manual-required",
                                        old_version=mod.version,
                                        new_version=chk.latest_file.display_name,
                                        manual_url=page_url,
                                        message="Manual download required on CurseForge.",
                                    )
                                )
                            continue

                    new_ver = (
                        chk.latest_file.display_name
                        or chk.latest_file.file_name
                        or chk.latest_file.file_id
                    )
                    manager.add(
                        archive_path,
                        slug=mod.slug,
                        display_name=remote_name,
                        version=new_ver,
                        enabled=mod.enabled,
                        replace=True,
                        source_provider=provider.name,
                        source_id=chk.source_id,
                        source_file_id=chk.latest_file.file_id,
                        source_url=remote_url,
                    )
                    items.append(
                        UpdateApplyItem(
                            slug=mod.slug,
                            provider=mod.source_provider,
                            status="updated-from-downloads" if verified_by else "updated",
                            old_version=mod.version,
                            new_version=new_ver,
                            message=f"Updated {mod.version} -> {new_ver}",
                        )
                    )
            except Exception as exc:
                items.append(
                    UpdateApplyItem(
                        slug=mod.slug,
                        provider=mod.source_provider,
                        status="error",
                        old_version=mod.version,
                        message=str(exc),
                    )
                )

        return items

    def open_url(self, url: str) -> tuple[bool, str]:
        from llamapkg.alt_links import validate_http_url

        clean = validate_http_url(url)
        return open_in_browser(clean)

    def open_mod_page(self, slug: str, *, alt: str | int | None = None) -> tuple[bool, str]:
        from llamapkg.alt_links import resolve_alt_link

        mod = self.db.get_mod(slug)
        if mod is None:
            return False, f"Mod {slug!r} is not installed."
        if alt is not None:
            chosen = resolve_alt_link(mod.alt_links, alt if alt != "__FIRST__" else None)
            if chosen is None:
                return False, f"Mod {slug!r} does not have a matching alternate link."
            return open_in_browser(chosen["url"])
        if mod.source_url:
            return open_in_browser(mod.source_url)
        if mod.alt_links:
            return open_in_browser(mod.alt_links[0]["url"])
        return False, f"Mod {slug!r} does not have a tracked URL or alternate link."

    def open_mods_folder(self) -> tuple[bool, str]:
        if self.mods_dir is None:
            self._resolve_workspace()
        if self.mods_dir is None:
            return False, "Mods directory is not configured or detected yet."
        return open_in_file_manager(self.mods_dir)

    def open_tray_folder(self) -> tuple[bool, str]:
        if self.tray_dir is None:
            self._resolve_workspace()
        if self.tray_dir is None:
            return False, "Tray directory is not configured or detected yet."
        return open_in_file_manager(self.tray_dir)

    def inspect_mod(self, slug: str) -> ModInspection:
        """Return full metadata and live deployed/staged file status for a mod."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        staging_dir = self.paths.staging_dir / mod.staging_path
        entries: list[ModFileEntryInfo] = []
        total_bytes = 0
        peak_poly_rec = None
        for rec in mod.files:
            total_bytes += max(0, int(rec.size_bytes))
            staged_path = staging_dir / rec.rel_stage_path
            staged_exists = staged_path.is_file()
            deployed_exists = False
            is_symlink = False
            if self.mods_dir is not None:
                dep_path = self.mods_dir / rec.rel_mods_path
                is_symlink = dep_path.is_symlink()
                deployed_exists = dep_path.exists()
            if rec.file_type == "package" and staged_exists:
                poly_rec = inspect_package_polygons(staged_path, rel_path=rec.rel_mods_path, owner=mod.slug)
                if poly_rec is not None and (
                    peak_poly_rec is None or poly_rec.max_lod_polys > peak_poly_rec.max_lod_polys
                ):
                    peak_poly_rec = poly_rec
            entries.append(
                ModFileEntryInfo(
                    rel_mods_path=rec.rel_mods_path,
                    rel_stage_path=rec.rel_stage_path,
                    file_type=rec.file_type,
                    size_bytes=rec.size_bytes,
                    sha256=rec.sha256,
                    deployed_exists=deployed_exists,
                    is_symlink=is_symlink,
                    staged_exists=staged_exists,
                )
            )
        mesh_summary: str | None = None
        max_poly: int | None = None
        if peak_poly_rec is not None:
            max_poly = peak_poly_rec.max_lod_polys
            sev_note = (
                " — High Poly!"
                if peak_poly_rec.severity == "high"
                else (" — Elevated Poly" if peak_poly_rec.severity == "warning" else "")
            )
            mesh_summary = (
                f"{peak_poly_rec.max_lod_polys:,} tris (peak LOD0, {peak_poly_rec.max_lod_vertices:,} verts, "
                f"{peak_poly_rec.mesh_kind}, {peak_poly_rec.mesh_count} mesh(es)){sev_note}"
            )
        missing_reqs, disabled_reqs = self.db.check_dependency_issues(mod.slug)
        dependents = [d.slug for d in self.db.get_dependents(mod.slug)]
        return ModInspection(
            mod=mod,
            staging_dir=staging_dir,
            mods_dir=self.mods_dir,
            total_size_bytes=total_bytes,
            files=entries,
            max_poly_count=max_poly,
            mesh_summary=mesh_summary,
            dependents=dependents,
            missing_requires=missing_reqs,
            disabled_requires=disabled_reqs,
        )

    def open_mod_staging_folder(self, slug: str) -> tuple[bool, str]:
        mod = self.db.get_mod(slug)
        if mod is None:
            return False, f"Mod {slug!r} is not installed."
        return open_in_file_manager(self.paths.staging_dir / mod.staging_path)

    # ── Cover Photos & Auto-Extracted .package Thumbnails ────────────────────

    @property
    def custom_covers_dir(self) -> Path:
        return self.paths.data_dir / "covers"

    @property
    def cached_covers_dir(self) -> Path:
        return self.paths.cache_dir / "covers"

    @property
    def cached_tray_covers_dir(self) -> Path:
        return self.paths.cache_dir / "tray_covers"

    def _find_existing_cover(self, directory: Path, slug: str) -> Path | None:
        if not directory.is_dir():
            return None
        norm = normalize_slug(slug)
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            cand = directory / f"{norm}{ext}"
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def _sniff_image_format(data: bytes) -> str | None:
        """Detect actual image format from file magic bytes (ignores wrong filename extensions)."""
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "png"
        if data.startswith(b"\xff\xd8\xff"):
            return "jpg"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "webp"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "gif"
        if data.startswith(b"BM"):
            return "bmp"
        if len(data) >= 12 and data[4:8] == b"ftyp" and any(
            brand in data[8:20] for brand in (b"avif", b"avis", b"heic", b"heif", b"mif1")
        ):
            return "avif"
        return None

    @staticmethod
    def transcode_image_to_png_bytes(image_path: Path) -> bytes | None:
        """Convert WebP/AVIF/exotic images to standard PNG bytes for universal GTK4 + Qt6 support."""
        import shutil as _shutil
        import subprocess as _subprocess

        src = str(image_path)
        commands: list[list[str]] = []
        if _shutil.which("dwebp"):
            commands.append(["dwebp", src, "-o", "-"])
        if _shutil.which("ffmpeg"):
            commands.append(
                ["ffmpeg", "-v", "error", "-i", src, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]
            )
        if _shutil.which("magick"):
            commands.append(["magick", src, "png:-"])
        elif _shutil.which("convert"):
            commands.append(["convert", src, "png:-"])

        for cmd in commands:
            try:
                proc = _subprocess.run(cmd, capture_output=True, timeout=15)
                if proc.returncode == 0 and proc.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
                    return proc.stdout
            except (OSError, _subprocess.SubprocessError):
                continue

        # Optional Pillow fallback if installed in the user's Python environment.
        try:
            import io as _io

            from PIL import Image  # type: ignore[import-not-found]

            with Image.open(image_path) as img:
                buf = _io.BytesIO()
                img.save(buf, format="PNG")
                out = buf.getvalue()
                if out.startswith(b"\x89PNG\r\n\x1a\n"):
                    return out
        except Exception:
            pass
        return None

    def get_gtk_compatible_cover_bytes(
        self,
        image_path: Path,
        *,
        force_transcode: bool = False,
    ) -> bytes | None:
        """Return GTK4-decodable image bytes (transcoding & caching WebP/exotic formats to PNG)."""
        try:
            st = image_path.stat()
            raw = image_path.read_bytes()
        except OSError:
            return None
        if not raw:
            return None

        fmt = self._sniff_image_format(raw)
        if not force_transcode and fmt in {"png", "jpg", "gif", "bmp"}:
            return raw

        cache_dir = self.paths.cache_dir / "covers_gtk"
        key_src = f"{image_path.resolve()}|{st.st_mtime_ns}|{st.st_size}".encode()
        cache_key = hashlib.sha256(key_src).hexdigest()[:24]
        cached_png = cache_dir / f"{cache_key}.png"
        if cached_png.is_file():
            try:
                return cached_png.read_bytes()
            except OSError:
                pass

        png_bytes = self.transcode_image_to_png_bytes(image_path)
        if png_bytes:
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                cached_png.write_bytes(png_bytes)
            except OSError:
                pass
            return png_bytes
        return raw if not force_transcode else None

    def set_mod_cover(self, slug: str, image_path: Path) -> Path:
        """Store a custom cover photo (PNG/JPEG/WebP/AVIF) for a mod, normalizing WebP to PNG."""
        mod = self.db.get_mod(slug)
        if mod is None:
            raise ValueError(f"Mod {slug!r} is not installed.")
        src = image_path.expanduser()
        if not src.is_file():
            raise FileNotFoundError(f"Cover image not found: {src}")
        ext = src.suffix.lower()
        raw_bytes = src.read_bytes()
        sniffed = self._sniff_image_format(raw_bytes[:32])
        if ext not in {".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".bmp"} and sniffed is None:
            raise ValueError(f"Unsupported cover image format {ext!r}; use PNG, JPG, or WebP.")

        norm = normalize_slug(mod.slug)
        # Normalize WebP/AVIF (including WebP files saved with a .jpg/.png extension!) to PNG BEFORE
        # clearing existing cover files so re-picking an already-stored file can never delete itself.
        png_bytes: bytes | None = None
        if sniffed in {"webp", "avif"} or ext in {".webp", ".avif"}:
            png_bytes = self.transcode_image_to_png_bytes(src)

        self.clear_mod_cover(norm, clear_cache=True)
        self.custom_covers_dir.mkdir(parents=True, exist_ok=True)

        if png_bytes:
            dest = self.custom_covers_dir / f"{norm}.png"
            dest.write_bytes(png_bytes)
            return dest

        true_ext = f".{sniffed}" if sniffed in {"png", "jpg"} else (ext if ext in {".png", ".jpg", ".jpeg", ".webp"} else ".png")
        dest = self.custom_covers_dir / f"{norm}{true_ext}"
        dest.write_bytes(raw_bytes)
        return dest

    def clear_mod_cover(self, slug: str, *, clear_cache: bool = False) -> None:
        """Remove a mod's custom cover photo (and optionally its cached auto-thumbnail)."""
        norm = normalize_slug(slug)
        for directory in (
            (self.custom_covers_dir, self.cached_covers_dir)
            if clear_cache
            else (self.custom_covers_dir,)
        ):
            if not directory.is_dir():
                continue
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".none"):
                (directory / f"{norm}{ext}").unlink(missing_ok=True)

    def has_custom_cover(self, slug: str) -> bool:
        return self._find_existing_cover(self.custom_covers_dir, slug) is not None

    def _get_thumbcache_index(self) -> LocalThumbCacheIndex | None:
        if self.game_data_dir is None:
            return None
        cache_pkg = self.game_data_dir / "localthumbcache.package"
        if not cache_pkg.is_file():
            self._thumbcache_index = None
            return None
        if (
            self._thumbcache_index is not None
            and self._thumbcache_index.path == cache_pkg
            and self._thumbcache_index.is_fresh()
        ):
            return self._thumbcache_index
        self._thumbcache_index = LocalThumbCacheIndex.open(cache_pkg)
        return self._thumbcache_index

    def get_mod_cover_path(self, slug: str, *, auto_extract: bool = True) -> Path | None:
        """Return the cover photo path for a mod (custom > cached > embedded DBPF > localthumbcache)."""
        mod = self.db.get_mod(slug)
        if mod is None:
            return None

        # 1. Custom cover image set by the user
        custom = self._find_existing_cover(self.custom_covers_dir, mod.slug)
        if custom is not None:
            return custom

        # 2. Cached auto-extracted thumbnail
        cached = self._find_existing_cover(self.cached_covers_dir, mod.slug)
        if cached is not None:
            return cached

        if not auto_extract:
            return None

        # Negative cache marker avoids re-scanning thumbnail-less packages every refresh,
        # but auto-invalidates if staging OR localthumbcache.package has been updated.
        marker = self.cached_covers_dir / f"{mod.slug}.none"
        stage_dir = self.paths.staging_dir / mod.staging_path
        thumbcache_path = (
            (self.game_data_dir / "localthumbcache.package")
            if self.game_data_dir is not None
            else None
        )
        if marker.is_file():
            try:
                marker_mtime = marker.stat().st_mtime
                stage_stale = stage_dir.exists() and stage_dir.stat().st_mtime > marker_mtime
                tc_stale = bool(
                    thumbcache_path is not None
                    and thumbcache_path.is_file()
                    and thumbcache_path.stat().st_mtime > marker_mtime
                )
                if not stage_stale and not tc_stale:
                    return None
            except OSError:
                return None

        # 3. Check for bundled preview image inside staged folder, then DBPF .package thumbnails
        pkg_paths: list[Path] = []
        if stage_dir.is_dir():
            for mf in mod.files:
                if Path(mf.rel_stage_path).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                    img = stage_dir / mf.rel_stage_path
                    if img.is_file():
                        self.cached_covers_dir.mkdir(parents=True, exist_ok=True)
                        dest = self.cached_covers_dir / f"{mod.slug}{img.suffix.lower()}"
                        shutil.copy2(img, dest)
                        marker.unlink(missing_ok=True)
                        return dest

            for mf in mod.files:
                if mf.file_type != "package":
                    continue
                pkg_path = stage_dir / mf.rel_stage_path
                if not pkg_path.is_file():
                    continue
                pkg_paths.append(pkg_path)
                extracted = extract_package_thumbnail(pkg_path)
                if extracted is not None:
                    img_bytes, ext = extracted
                    self.cached_covers_dir.mkdir(parents=True, exist_ok=True)
                    dest = self.cached_covers_dir / f"{mod.slug}{ext}"
                    dest.write_bytes(img_bytes)
                    marker.unlink(missing_ok=True)
                    return dest

        # 4. Fallback: look up CASP/OBJD instance IDs inside The Sims 4/localthumbcache.package
        if pkg_paths:
            thumb_idx = self._get_thumbcache_index()
            if thumb_idx is not None:
                for pkg_path in pkg_paths:
                    fallback = thumb_idx.extract_for_package(pkg_path)
                    if fallback is not None:
                        img_bytes, ext = fallback
                        self.cached_covers_dir.mkdir(parents=True, exist_ok=True)
                        dest = self.cached_covers_dir / f"{mod.slug}{ext}"
                        dest.write_bytes(img_bytes)
                        marker.unlink(missing_ok=True)
                        return dest

        try:
            self.cached_covers_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text("none\n", encoding="utf-8")
        except OSError:
            pass
        return None

    def get_tray_cover_path(self, slug: str, *, auto_extract: bool = True) -> Path | None:
        """Return the cached/auto-extracted preview photo path for a Tray item."""
        norm = normalize_slug(slug)
        cached = self._find_existing_cover(self.cached_tray_covers_dir, norm)
        if cached is not None:
            return cached
        if not auto_extract:
            return None

        marker = self.cached_tray_covers_dir / f"{norm}.none"
        item = next((i for i in list_tray_items(self.paths) if i.slug.lower() == norm), None)
        if item is None:
            return None

        stage_dir = self.paths.data_dir / "tray_staging" / item.slug
        source_dir = stage_dir if stage_dir.is_dir() else self.tray_dir
        if source_dir is None or not source_dir.is_dir():
            return None

        if marker.is_file():
            try:
                if marker.stat().st_mtime >= source_dir.stat().st_mtime:
                    return None
            except OSError:
                return None

        file_paths = [source_dir / fname for fname in item.files if (source_dir / fname).is_file()]
        extracted = extract_tray_thumbnail(file_paths)
        if extracted is not None:
            img_bytes, ext = extracted
            self.cached_tray_covers_dir.mkdir(parents=True, exist_ok=True)
            dest = self.cached_tray_covers_dir / f"{norm}{ext}"
            dest.write_bytes(img_bytes)
            marker.unlink(missing_ok=True)
            return dest

        try:
            self.cached_tray_covers_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text("none\n", encoding="utf-8")
        except OSError:
            pass
        return None

    # ── Settings & Diagnostics ───────────────────────────────────────────────

    def load_persisted_config(self) -> AppConfig:
        """Load the on-disk config.toml without transient environment overrides."""
        return load_config(self.paths, env={})

    def detect_installations(self) -> list[DetectedPrefix]:
        """Scan for Steam, Flatpak, Bottles, or custom Sims 4 Mods prefixes."""
        return detect_prefixes()

    def save_settings(
        self,
        *,
        mods_dir: str | None = None,
        tray_dir: str | None = None,
        browser_downloads_dir: str | None = None,
        deploy_mode: str = "symlink",
        ui_toolkit: str = "auto",
        ui_theme: str | None = None,
        ui_language: str | None = None,
        ui_check_updates: bool | None = None,
        ui_update_channel: str | None = None,
        curseforge_api_key: str | None = None,
        curseforge_base_url: str | None = None,
        curseforge_timeout: str | float | None = None,
        patreon_access_token: str | None = None,
        patreon_base_url: str | None = None,
        patreon_timeout: str | float | None = None,
        itch_api_key: str | None = None,
        itch_api_base_url: str | None = None,
        itch_timeout: str | float | None = None,
        scan_on_install: bool | None = None,
        virustotal_api_key: str | None = None,
        virustotal_base_url: str | None = None,
        virustotal_timeout: str | float | None = None,
        security_excluded_slugs: list[str] | str | None = None,
        compat_feed_urls: list[str] | str | None = None,
        compat_timeout: str | float | None = None,
        compat_auto_check: bool | None = None,
    ) -> AppConfig:
        """Validate and persist GUI settings to config.toml and refresh workspace paths."""
        cfg = load_config(self.paths, env={})

        mode = deploy_mode.strip().lower()
        if mode not in VALID_DEPLOY_MODES:
            raise ValueError(
                f"Invalid deploy mode {mode!r}; expected one of {', '.join(VALID_DEPLOY_MODES)}."
            )
        tk = ui_toolkit.strip().lower()
        if tk not in VALID_GUI_TOOLKITS:
            raise ValueError(
                f"Invalid GUI toolkit {tk!r}; expected one of {', '.join(VALID_GUI_TOOLKITS)}."
            )

        cfg.deploy_mode = mode
        cfg.ui.toolkit = tk
        if ui_theme is not None:
            th = ui_theme.strip().lower()
            if th not in VALID_UI_THEMES:
                raise ValueError(
                    f"Invalid UI theme {th!r}; expected one of {', '.join(VALID_UI_THEMES)}."
                )
            cfg.ui.theme = th
        if ui_language is not None:
            lang = ui_language.strip()
            if lang not in VALID_UI_LANGUAGES:
                raise ValueError(
                    f"Invalid UI language {lang!r}; expected one of {', '.join(VALID_UI_LANGUAGES)}."
                )
            cfg.ui.language = lang
        if ui_check_updates is not None:
            cfg.ui.check_updates = bool(ui_check_updates)
        if ui_update_channel is not None:
            ch = ui_update_channel.strip().lower()
            if ch not in VALID_UPDATE_CHANNELS:
                raise ValueError(
                    f"Invalid update channel {ch!r}; expected one of {', '.join(VALID_UPDATE_CHANNELS)}."
                )
            cfg.ui.update_channel = ch
        cfg.mods_dir = Path(mods_dir.strip()).expanduser() if (mods_dir and mods_dir.strip()) else None
        cfg.tray_dir = Path(tray_dir.strip()).expanduser() if (tray_dir and tray_dir.strip()) else None
        cfg.browser_downloads_dir = (
            Path(browser_downloads_dir.strip()).expanduser()
            if (browser_downloads_dir and browser_downloads_dir.strip())
            else None
        )

        cfg.curseforge.api_key = (
            curseforge_api_key.strip() if (curseforge_api_key and curseforge_api_key.strip()) else None
        )
        cfg.curseforge.base_url = (
            curseforge_base_url.strip().rstrip("/")
            if (curseforge_base_url and curseforge_base_url.strip())
            else DEFAULT_CURSEFORGE_BASE_URL
        )
        if curseforge_timeout is not None and str(curseforge_timeout).strip():
            val = float(str(curseforge_timeout).strip())
            if val <= 0:
                raise ValueError("CurseForge timeout must be greater than 0.")
            cfg.curseforge.timeout_seconds = val

        cfg.patreon.access_token = (
            patreon_access_token.strip()
            if (patreon_access_token and patreon_access_token.strip())
            else None
        )
        cfg.patreon.base_url = (
            patreon_base_url.strip().rstrip("/")
            if (patreon_base_url and patreon_base_url.strip())
            else DEFAULT_PATREON_BASE_URL
        )
        if patreon_timeout is not None and str(patreon_timeout).strip():
            val = float(str(patreon_timeout).strip())
            if val <= 0:
                raise ValueError("Patreon timeout must be greater than 0.")
            cfg.patreon.timeout_seconds = val

        if itch_api_key is not None:
            cfg.itch.api_key = itch_api_key.strip() if itch_api_key.strip() else None
        if itch_api_base_url is not None and itch_api_base_url.strip():
            cfg.itch.api_base_url = itch_api_base_url.strip().rstrip("/")
        if itch_timeout is not None and str(itch_timeout).strip():
            val = float(str(itch_timeout).strip())
            if val <= 0:
                raise ValueError("itch.io timeout must be greater than 0.")
            cfg.itch.timeout_seconds = val

        if scan_on_install is not None:
            cfg.security.scan_on_install = bool(scan_on_install)
        if virustotal_api_key is not None:
            cfg.security.virustotal_api_key = (
                virustotal_api_key.strip() if virustotal_api_key.strip() else None
            )
        if virustotal_base_url is not None and virustotal_base_url.strip():
            cfg.security.virustotal_base_url = virustotal_base_url.strip().rstrip("/")
        if virustotal_timeout is not None and str(virustotal_timeout).strip():
            val = float(str(virustotal_timeout).strip())
            if val <= 0:
                raise ValueError("VirusTotal timeout must be greater than 0.")
            cfg.security.virustotal_timeout_seconds = val
        if security_excluded_slugs is not None:
            from llamapkg.config import normalize_security_exclusions

            cfg.security.excluded_slugs = normalize_security_exclusions(security_excluded_slugs)
        if compat_feed_urls is not None:
            from llamapkg.config import normalize_compat_feed_urls

            cfg.compat.feed_urls = normalize_compat_feed_urls(compat_feed_urls)
        if compat_timeout is not None and str(compat_timeout).strip():
            val = float(str(compat_timeout).strip())
            if val <= 0:
                raise ValueError("Compatibility feed timeout must be greater than 0.")
            cfg.compat.timeout_seconds = val
        if compat_auto_check is not None:
            cfg.compat.auto_check_on_patch = bool(compat_auto_check)

        save_config(cfg, self.paths)
        # Apply saved settings to active session immediately (respecting explicit CLI mods_dir only if unchanged).
        self.config = load_config(self.paths)
        if cfg.mods_dir is not None:
            self.explicit_mods_dir = None
        self._resolve_workspace()
        return cfg

    def test_provider_api(
        self,
        provider: str,
        *,
        curseforge_api_key: str | None = None,
        curseforge_base_url: str | None = None,
        patreon_access_token: str | None = None,
        patreon_base_url: str | None = None,
        itch_api_key: str | None = None,
        itch_api_base_url: str | None = None,
        virustotal_api_key: str | None = None,
        virustotal_base_url: str | None = None,
        virustotal_timeout: str | float | None = None,
        compat_feed_urls: list[str] | str | None = None,
        compat_timeout: str | float | None = None,
    ) -> Any:
        """Run transparent API check for 'curseforge', 'patreon', 'itch', 'virustotal', or 'compat'."""
        from llamapkg.compat import test_compat_feeds
        from llamapkg.config import (
            DEFAULT_ITCH_API_BASE_URL,
            DEFAULT_VIRUSTOTAL_BASE_URL,
            CompatConfig,
            CurseForgeConfig,
            ItchConfig,
            PatreonConfig,
            SecurityConfig,
            normalize_compat_feed_urls,
        )
        from llamapkg.providers.itch import ItchProvider
        from llamapkg.security import test_virustotal_api

        key = provider.strip().lower()
        if key == "curseforge":
            cf_cfg = CurseForgeConfig(
                api_key=(
                    curseforge_api_key.strip() or None
                    if curseforge_api_key is not None
                    else self.config.curseforge.api_key
                ),
                base_url=(
                    curseforge_base_url.strip().rstrip("/") or DEFAULT_CURSEFORGE_BASE_URL
                    if curseforge_base_url is not None
                    else self.config.curseforge.base_url
                ),
                game_id=self.config.curseforge.game_id,
                user_agent=self.config.curseforge.user_agent,
                timeout_seconds=self.config.curseforge.timeout_seconds,
            )
            return CurseForgeProvider(cf_cfg).check_api()
        if key == "patreon":
            pt_cfg = PatreonConfig(
                access_token=(
                    patreon_access_token.strip() or None
                    if patreon_access_token is not None
                    else self.config.patreon.access_token
                ),
                base_url=(
                    patreon_base_url.strip().rstrip("/") or DEFAULT_PATREON_BASE_URL
                    if patreon_base_url is not None
                    else self.config.patreon.base_url
                ),
                user_agent=self.config.patreon.user_agent,
                timeout_seconds=self.config.patreon.timeout_seconds,
            )
            return PatreonProvider(pt_cfg).check_api()
        if key == "itch":
            itch_cfg = ItchConfig(
                api_key=(
                    itch_api_key.strip() or None
                    if itch_api_key is not None
                    else self.config.itch.api_key
                ),
                api_base_url=(
                    itch_api_base_url.strip().rstrip("/") or DEFAULT_ITCH_API_BASE_URL
                    if itch_api_base_url is not None
                    else self.config.itch.api_base_url
                ),
                user_agent=self.config.itch.user_agent,
                timeout_seconds=self.config.itch.timeout_seconds,
            )
            return ItchProvider(itch_cfg).check_api()
        if key == "virustotal":
            timeout_val = self.config.security.virustotal_timeout_seconds
            if virustotal_timeout is not None and str(virustotal_timeout).strip():
                timeout_val = float(str(virustotal_timeout).strip())
            vt_cfg = SecurityConfig(
                scan_on_install=self.config.security.scan_on_install,
                virustotal_api_key=(
                    virustotal_api_key.strip() or None
                    if virustotal_api_key is not None
                    else self.config.security.virustotal_api_key
                ),
                virustotal_base_url=(
                    virustotal_base_url.strip().rstrip("/") or DEFAULT_VIRUSTOTAL_BASE_URL
                    if virustotal_base_url is not None
                    else self.config.security.virustotal_base_url
                ),
                virustotal_timeout_seconds=timeout_val,
                excluded_slugs=list(self.config.security.excluded_slugs),
            )
            return test_virustotal_api(vt_cfg)
        if key == "compat":
            timeout_val = self.config.compat.timeout_seconds
            if compat_timeout is not None and str(compat_timeout).strip():
                timeout_val = float(str(compat_timeout).strip())
            urls = (
                normalize_compat_feed_urls(compat_feed_urls)
                if compat_feed_urls is not None
                else list(self.config.compat.feed_urls)
            )
            cmp_cfg = CompatConfig(
                feed_urls=urls,
                timeout_seconds=timeout_val,
                auto_check_on_patch=self.config.compat.auto_check_on_patch,
            )
            return test_compat_feeds(cmp_cfg)
        raise ValueError(f"Unsupported provider {provider!r} for API check.")

    def probe_web_url(self, url: str) -> Any:
        """Probe any custom website, RSS/Atom feed, JSON manifest, or direct archive URL."""
        cleaned = url.strip()
        if not cleaned:
            raise ValueError("Enter an http(s):// URL to probe.")
        return WebProvider(self.config.web).probe_url(cleaned)

    def auto_match_curseforge(
        self,
        slugs: list[str] | None = None,
        *,
        include_linked: bool = False,
        dry_run: bool = False,
        apply_categories: bool = True,
    ) -> CurseForgeAutoMatchReport:
        """Fingerprint local/adopted mods and auto-link exact CurseForge matches."""
        provider = CurseForgeProvider(self.config.curseforge)
        return auto_match_curseforge_mods(
            paths=self.paths,
            db=self.db,
            provider=provider,
            slugs=slugs,
            include_linked=include_linked,
            dry_run=dry_run,
            apply_categories=apply_categories,
        )

    def import_downloads(self) -> list[dict[str, Any]]:
        """One-shot scan of ~/Downloads for hash- or pattern-verified mod updates."""
        manager = self._require_manager()
        registry = build_default_registry()
        registered = set(registry.available())
        dl_dir = resolve_browser_downloads_dir(self.config)
        imported: list[dict[str, Any]] = []

        for mod in self.db.list_mods():
            if mod.source_provider not in registered:
                continue
            provider = registry.create(mod.source_provider, self.config)
            try:
                chk = provider.check_update(mod)
            except Exception:
                continue

            if mod.source_provider in {"patreon", "web"}:
                pattern = str((mod.source_meta or {}).get("file_pattern") or f"*{mod.slug}*")
                match = find_matching_pattern_download(
                    dl_dir, pattern, exclude_sha256=mod.archive_sha256
                )
                if match is None:
                    continue
                new_ver = infer_version_from_filename(match.path.name) or match.path.stem
                meta = dict(mod.source_meta or {})
                meta["archive_name"] = match.path.name
                manager.add(
                    match.path,
                    slug=mod.slug,
                    display_name=mod.name,
                    version=new_ver,
                    enabled=mod.enabled,
                    replace=True,
                    source_provider=mod.source_provider,
                    source_id=mod.source_id,
                    source_file_id=(
                        chk.latest_file.file_id if (chk.latest_file and chk.latest_file.file_id) else mod.source_file_id
                    ),
                    source_url=mod.source_url,
                    source_meta=meta,
                )
                imported.append({"slug": mod.slug, "version": new_ver, "file": match.path.name})
            elif chk.update_available and chk.latest_file is not None:
                match = find_matching_download(dl_dir, chk.latest_file)
                if match is None:
                    continue
                new_ver = chk.latest_file.display_name or chk.latest_file.file_name or chk.latest_file.file_id
                manager.add(
                    match.path,
                    slug=mod.slug,
                    display_name=mod.name,
                    version=new_ver,
                    enabled=mod.enabled,
                    replace=True,
                    source_provider=mod.source_provider,
                    source_id=mod.source_id,
                    source_file_id=chk.latest_file.file_id,
                    source_url=mod.source_url,
                )
                imported.append({"slug": mod.slug, "version": new_ver, "file": match.path.name})
        return imported
