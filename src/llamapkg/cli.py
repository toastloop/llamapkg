# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Command-line interface for LlamaPkg (`llamapkg`)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import sys
from typing import Any

from llamapkg import __app_id__, __app_name__, __cli_name__, __version__
from llamapkg.adopt import adopt_mods
from llamapkg.archives import ArchiveError, normalize_slug, parse_categories
from llamapkg.bisect import (
    BisectState,
    bisect_reset,
    bisect_start,
    bisect_step,
    load_bisect_state,
)
from llamapkg.bundler import (
    create_cc_bundle,
    list_bundle_eligible_mods,
    list_cc_bundles,
    load_cc_bundle,
    rebuild_cc_bundle,
    unmerge_cc_bundle,
)
from llamapkg.cas_cc import scan_cas_cc_dependencies
from llamapkg.collections import (
    apply_collection_metadata,
    build_collection,
    preview_collection_import,
    read_collection,
    write_collection,
)
from llamapkg.completion import SUPPORTED_SHELLS, generate_completion
from llamapkg.config import (
    VALID_GUI_TOOLKITS,
    AppConfig,
    AppPaths,
    load_config,
    set_config_value,
)
from llamapkg.db import STANDARD_CATEGORIES, Database
from llamapkg.dbpf import (
    DEFAULT_HIGH_POLY_THRESHOLD,
    scan_high_poly_packages,
    scan_package_conflicts,
)
from llamapkg.desktop import (
    get_desktop_status,
    install_desktop_entry,
    uninstall_desktop_entry,
)
from llamapkg.detect import detect_prefixes, resolve_mods_dir, resolve_tray_dir
from llamapkg.doctor import run_doctor
from llamapkg.duplicates import scan_duplicates, trash_duplicate_entries
from llamapkg.handoff import (
    DownloadMatch,
    find_matching_download,
    find_matching_pattern_download,
    open_in_browser,
    open_in_file_manager,
    resolve_browser_downloads_dir,
    wait_for_matching_download,
    wait_for_matching_pattern_download,
)
from llamapkg.insights import analyze_library_insights
from llamapkg.installer import LlamaPkgError, ModManager
from llamapkg.launcher import launch_sims4
from llamapkg.logs import clear_log_files, discover_log_files, inspect_log_file
from llamapkg.match import auto_match_curseforge_mods
from llamapkg.notify import (
    get_timer_status,
    install_update_timer,
    send_desktop_notification,
    uninstall_update_timer,
)
from llamapkg.packs import (
    build_disable_packs_flag,
    list_packs_with_state,
    load_disabled_packs,
    parse_pack_codes,
    save_disabled_packs,
)
from llamapkg.patchday import (
    find_transitive_dependents,
    run_patch_day_safe_mode,
)
from llamapkg.priority import (
    DEFAULT_LOAD_PRIORITY,
    is_resource_cfg_priority_synced,
    list_priority_rules,
    reset_mod_priority,
    resolve_conflict_priority,
    set_mod_priority,
    sync_resource_cfg_priorities,
)
from llamapkg.profiles import (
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
    ApiDiagnostic,
    CurseForgeProvider,
    ManualDownloadRequiredError,
    ProviderError,
    WebProvider,
    build_default_registry,
    derive_file_pattern,
    infer_version_from_filename,
    parse_patreon_url,
    parse_web_url,
)
from llamapkg.rollback import (
    delete_rollback_snapshot,
    list_rollback_snapshots,
    prune_rollback_snapshots,
    rollback_mod,
)
from llamapkg.saves import (
    create_save_backup,
    delete_save_backup,
    list_save_backups,
    list_save_slots,
    restore_save_backup,
)
from llamapkg.selfupdate import VALID_UPDATE_CHANNELS, check_for_app_update
from llamapkg.trash import (
    empty_trash,
    list_trash_items,
    purge_trash_item,
    restore_trash_item,
)
from llamapkg.tray import (
    add_tray_item,
    clear_sims4_cache,
    list_tray_items,
    remove_tray_item,
    scan_tray_folder,
)
from llamapkg.tray_cc import (
    export_tray_with_cc,
    inspect_tray_cc,
)
from llamapkg.ui import launch_gui, launch_tui, probe_gui_toolkits, resolve_gui_toolkit


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, sort_keys=False))


def _format_size(num_bytes: int | None) -> str:
    if num_bytes is None:
        return "-"
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024.0 or unit == "GiB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def _print_api_diagnostic(diag: ApiDiagnostic, *, stream: Any = None) -> None:
    out = sys.stdout if stream is None else stream
    status_badge = "OK" if diag.ok else "FAIL"
    http_part = (
        f"{diag.status_code} {diag.reason or ''}".strip()
        if diag.status_code is not None
        else "NO HTTP RESPONSE"
    )
    latency_part = f" ({diag.latency_ms:.1f} ms)" if diag.latency_ms is not None else ""
    print(f"[{status_badge}] {diag.provider}: {diag.method} {diag.endpoint}", file=out)
    print(f"  Status:    {http_part}{latency_part}", file=out)
    if diag.diagnosis:
        print(f"  Diagnosis: {diag.diagnosis}", file=out)
    if diag.request_headers:
        print("  Request headers:", file=out)
        for k, v in diag.request_headers.items():
            print(f"    {k}: {v}", file=out)
    if diag.response_headers:
        print("  Response headers:", file=out)
        for k, v in sorted(diag.response_headers.items()):
            print(f"    {k}: {v}", file=out)
    if diag.body_snippet and not diag.ok:
        print("  Response body snippet:", file=out)
        for line in diag.body_snippet.splitlines()[:10]:
            print(f"    {line}", file=out)
    if diag.hint:
        print(f"  Hint:      {diag.hint}", file=out)


def _use_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _explicit_mods_dir(args: argparse.Namespace) -> Path | None:
    raw = getattr(args, "mods_dir", None)
    return Path(raw).expanduser() if raw else None


def _cmd_detect(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    explicit = _explicit_mods_dir(args) or config.mods_dir
    prefixes = detect_prefixes(explicit_mods_dir=explicit)
    if _use_json(args):
        _print_json({"prefixes": [p.to_dict() for p in prefixes]})
        return 0 if prefixes else 1

    if not prefixes:
        print("No Sims 4 prefixes or Mods directories detected.")
        print("Hint: launch The Sims 4 once via Steam/Proton, or run:")
        print("  llamapkg config set mods_dir /path/to/The\\ Sims\\ 4/Mods")
        return 1

    print(f"Detected {len(prefixes)} Sims 4 location(s):")
    for idx, p in enumerate(prefixes, start=1):
        flags = []
        flags.append("Mods:ok" if p.has_mods_dir else "Mods:missing")
        flags.append("Resource.cfg:ok" if p.has_resource_cfg else "Resource.cfg:missing")
        if p.filesystem_type:
            flags.append(f"fs:{p.filesystem_type}")
        if p.is_flatpak:
            flags.append("flatpak")
        print(f"  {idx}. [{p.source_kind}] {p.mods_dir}")
        print(f"     status: {', '.join(flags)}")
        if p.prefix_root:
            print(f"     prefix: {p.prefix_root}")
        if p.symlink_warning:
            print(f"     note:   {p.symlink_warning}")
    return 0


def _cmd_config(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.config_action
    if action == "paths":
        if _use_json(args):
            _print_json(paths.to_dict())
        else:
            for k, v in paths.to_dict().items():
                print(f"{k:14s} {v}")
        return 0

    if action == "show":
        payload = {
            "app_id": __app_id__,
            "config_file": str(paths.config_file),
            "config": config.to_safe_dict(),
        }
        if _use_json(args):
            _print_json(payload)
        else:
            print(f"Config file: {paths.config_file}")
            print(f"  mods_dir:              {config.mods_dir or '(auto-detect)'}")
            print(f"  deploy_mode:           {config.deploy_mode}")
            print(
                f"  browser_downloads_dir: "
                f"{config.browser_downloads_dir or resolve_browser_downloads_dir(config)}"
            )
            cf_key_status = "<configured>" if config.curseforge.api_key else "(not set)"
            pat_tok_status = (
                "<configured>" if config.patreon.access_token else "(not set — browser/RSS mode)"
            )
            itch_key_status = (
                "<configured>" if config.itch.api_key else "(not set — zero-auth data.json/RSS mode)"
            )
            vt_key_status = "<configured>" if config.security.virustotal_api_key else "(not set)"
            print(f"  curseforge.api_key:    {cf_key_status}")
            print(f"  curseforge.base_url:   {config.curseforge.base_url}")
            print(f"  curseforge.game_id:    {config.curseforge.game_id}")
            print(f"  curseforge.user_agent: {config.curseforge.user_agent}")
            print(f"  patreon.access_token:  {pat_tok_status}")
            print(f"  patreon.base_url:      {config.patreon.base_url}")
            print(f"  itch.api_key:          {itch_key_status}")
            print(f"  itch.api_base_url:     {config.itch.api_base_url}")
            print(f"  security.scan_install: {config.security.scan_on_install}")
            print(f"  security.virustotal:   {vt_key_status}")
            print(f"  security.vt_base_url:  {config.security.virustotal_base_url}")
            print(f"  security.vt_timeout:   {config.security.virustotal_timeout_seconds:g}s")
            excl_str = ", ".join(config.security.excluded_slugs) or "(none)"
            print(f"  security.excluded:     {excl_str}")
            feeds_str = ", ".join(config.compat.feed_urls) or "(none)"
            print(f"  compat.feed_urls:      {feeds_str}")
            print(f"  compat.timeout:        {config.compat.timeout_seconds:g}s")
            print(f"  compat.auto_on_patch:  {config.compat.auto_check_on_patch}")
            print(f"  ui.toolkit:            {config.ui.toolkit}")
        return 0

    if action == "set":
        updated = set_config_value(args.key, args.value, paths)
        if _use_json(args):
            _print_json({"saved": str(paths.config_file), "config": updated.to_safe_dict()})
        else:
            print(f"Updated {args.key} in {paths.config_file}")
        return 0

    return 2


def _make_manager(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> tuple[ModManager, Path | None]:
    mods_dir, game_data_dir, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    return ModManager(paths=paths, config=config, db=db, mods_dir=mods_dir), game_data_dir


def _infer_curseforge_categories(cf_categories: list[str]) -> list[str]:
    """Map common CurseForge Sims 4 category slugs to LlamaPkg standard categories."""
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
        slug = normalize_slug(raw)
        if slug in mapping and mapping[slug] not in found:
            found.append(mapping[slug])
    return sorted(found)


def _cmd_add(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    manager, _ = _make_manager(args, paths, config)
    source_path = Path(args.path)

    slug = args.name
    display_name = args.name
    version = args.mod_version or "local"
    source_provider = "local"
    source_id: str | None = None
    source_file_id: str | None = None
    source_url: str | None = None
    source_meta: dict[str, Any] = {}
    cf_match_dict: dict[str, Any] | None = None
    patreon_meta_summary: dict[str, Any] | None = None
    itch_meta_summary: dict[str, Any] | None = None
    web_meta_summary: dict[str, Any] | None = None

    has_web_flags = bool(args.url or args.download_url or args.manifest_url)
    has_itch_flag = bool(getattr(args, "itch_url", None))
    source_flag_count = sum(
        1
        for flag in (bool(args.curseforge_id), bool(args.patreon_url), has_itch_flag, has_web_flags)
        if flag
    )
    if source_flag_count > 1:
        raise ValueError(
            "Pass only one remote source type: --curseforge-id, --patreon-url, --itch-url, or --url/--download-url/--manifest-url."
        )

    if args.curseforge_id:
        provider = CurseForgeProvider(config.curseforge)
        match = provider.match_local_archive(
            args.curseforge_id,
            source_path,
            file_id=args.file_id,
        )
        slug = slug or match.mod.slug
        display_name = display_name or match.mod.name
        version = args.mod_version or (
            match.file.display_name or match.file.file_name or match.file.file_id
        )
        source_provider = provider.name
        source_id = match.mod.mod_id
        source_file_id = match.file.file_id
        source_url = match.mod.website_url
        cf_match_dict = match.to_dict()
    elif args.patreon_url:
        target = parse_patreon_url(args.patreon_url)
        derived_slug = normalize_slug(slug or source_path.name)
        file_pattern = args.file_pattern or derive_file_pattern(source_path.name, derived_slug)
        inferred_ver = infer_version_from_filename(source_path.name)

        slug = slug or derived_slug
        display_name = display_name or source_path.stem
        version = args.mod_version or inferred_ver or "patreon"
        source_provider = "patreon"
        source_id = target.source_id
        source_file_id = args.post_id or target.post_id
        source_url = target.url
        source_meta = {
            "kind": target.kind,
            "creator": target.creator,
            "file_pattern": file_pattern,
            "archive_name": source_path.name,
        }
        if args.feed_url:
            source_meta["feed_url"] = args.feed_url.strip()
        if args.campaign_id:
            source_meta["campaign_id"] = args.campaign_id.strip()
        if args.post_filter:
            source_meta["post_filter"] = args.post_filter.strip()
        patreon_meta_summary = dict(source_meta)
    elif has_itch_flag:
        from llamapkg.providers.itch import parse_itch_url

        target = parse_itch_url(args.itch_url)
        derived_slug = normalize_slug(slug or target.project or source_path.name)
        file_pattern = args.file_pattern or derive_file_pattern(source_path.name, derived_slug)
        inferred_ver = infer_version_from_filename(source_path.name)

        slug = slug or derived_slug
        display_name = display_name or source_path.stem
        version = args.mod_version or inferred_ver or "itch"
        source_provider = "itch"
        source_id = target.source_id
        source_file_id = args.post_id or target.post_id
        source_url = target.url
        source_meta = {
            "creator": target.creator,
            "project": target.project,
            "file_pattern": file_pattern,
            "archive_name": source_path.name,
        }
        if args.feed_url:
            source_meta["feed_url"] = args.feed_url.strip()
        if getattr(args, "game_id", None):
            source_meta["game_id"] = str(args.game_id).strip()
        if args.post_filter:
            source_meta["post_filter"] = args.post_filter.strip()
        itch_meta_summary = dict(source_meta)
    elif has_web_flags:
        primary_raw = args.url or args.download_url or args.manifest_url
        if primary_raw is None:
            raise ValueError("Web source requires --url, --download-url, or --manifest-url.")
        target = parse_web_url(primary_raw)
        derived_slug = normalize_slug(slug or source_path.name)
        file_pattern = args.file_pattern or derive_file_pattern(source_path.name, derived_slug)
        inferred_ver = infer_version_from_filename(source_path.name)

        slug = slug or derived_slug
        display_name = display_name or source_path.stem
        version = args.mod_version or inferred_ver or "web"
        source_provider = "web"
        source_id = target.source_id
        source_url = target.url
        auto_manifest = target.auto_manifest_url if not args.manifest_url else None
        source_file_id = args.post_id or (
            version if (args.manifest_url or auto_manifest) else None
        )
        source_meta = {
            "host": target.host,
            "file_pattern": file_pattern,
            "archive_name": source_path.name,
        }
        if args.download_url:
            source_meta["download_url"] = parse_web_url(args.download_url).url
        elif target.auto_download_url and not (args.manifest_url or auto_manifest):
            source_meta["download_url"] = target.auto_download_url
        elif target.is_direct_download and not (args.manifest_url or auto_manifest):
            source_meta["download_url"] = target.url
        if args.feed_url:
            source_meta["feed_url"] = args.feed_url.strip()
        elif target.auto_feed_url:
            source_meta["feed_url"] = target.auto_feed_url
        if args.manifest_url:
            source_meta["manifest_url"] = parse_web_url(args.manifest_url).url
        elif auto_manifest:
            source_meta["manifest_url"] = auto_manifest
        elif not source_meta.get("download_url") and not source_meta.get("feed_url"):
            web_prov = WebProvider(config.web)
            if target.site_kind in {"mts", "tsr"}:
                pmeta = web_prov.fetch_page_metadata(target.url)
                if pmeta.get("updated_at"):
                    source_meta["page_updated_at"] = pmeta["updated_at"]
                    if not source_file_id:
                        source_file_id = pmeta["updated_at"]
                if pmeta.get("title"):
                    source_meta["page_title"] = pmeta["title"]
                if pmeta.get("thumbnail_url"):
                    source_meta["thumbnail_url"] = pmeta["thumbnail_url"]
            else:
                discovered_feed = web_prov.discover_feed_url(target.url)
                if discovered_feed:
                    source_meta["feed_url"] = discovered_feed
        if args.post_filter:
            source_meta["post_filter"] = args.post_filter.strip()
        web_meta_summary = dict(source_meta)

    resolved_categories = parse_categories(args.category) if args.category else None
    if not resolved_categories and cf_match_dict is not None:
        cf_cats = cf_match_dict.get("mod", {}).get("categories") or []
        inferred = _infer_curseforge_categories(cf_cats)
        if inferred:
            resolved_categories = inferred

    report = manager.add(
        source_path,
        slug=slug,
        display_name=display_name,
        version=version,
        enabled=not args.disabled,
        flat=args.flat,
        force=args.force,
        replace=args.replace,
        source_provider=source_provider,
        source_id=source_id,
        source_file_id=source_file_id,
        source_url=source_url,
        source_meta=source_meta,
        categories=resolved_categories,
        notes=getattr(args, "notes", None),
        requires=getattr(args, "requires", None),
        reject_duplicates=bool(args.no_duplicates),
        allow_unsafe=bool(getattr(args, "allow_unsafe", False)),
    )
    if _use_json(args):
        payload = report.to_dict()
        if cf_match_dict is not None:
            payload["curseforge_match"] = cf_match_dict
        if patreon_meta_summary is not None:
            payload["patreon_link"] = patreon_meta_summary
        if itch_meta_summary is not None:
            payload["itch_link"] = itch_meta_summary
        if web_meta_summary is not None:
            payload["web_link"] = web_meta_summary
        _print_json(payload)
        return 0

    mod = report.mod
    state = "enabled" if mod.enabled else "staged (disabled)"
    print(f"Added {mod.slug} ({len(mod.files)} file(s), {state}, mode={mod.deploy_mode})")
    if cf_match_dict is not None:
        print(
            f"  [curseforge] linked mod={mod.source_id}, file={mod.source_file_id} "
            f"(verified by {cf_match_dict['verified_by']})"
        )
    if patreon_meta_summary is not None:
        print(
            f"  [patreon] linked {mod.source_url} "
            f"(pattern={patreon_meta_summary['file_pattern']!r})"
        )
        if patreon_meta_summary.get("feed_url"):
            print(f"            feed={patreon_meta_summary['feed_url']}")
    if web_meta_summary is not None:
        print(
            f"  [web] linked {mod.source_url} "
            f"(pattern={web_meta_summary['file_pattern']!r})"
        )
        if web_meta_summary.get("download_url"):
            print(f"        download={web_meta_summary['download_url']}")
        if web_meta_summary.get("manifest_url"):
            print(f"        manifest={web_meta_summary['manifest_url']}")
        if web_meta_summary.get("feed_url"):
            print(f"        feed={web_meta_summary['feed_url']}")
    for orig, deployed in report.hoisted_scripts:
        print(f"  [depth<=1] hoisted {orig} -> {deployed}")
    for warn in report.warnings:
        print(f"  [warn] {warn}")
    return 0


def _cmd_link(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    """Attach or update CurseForge, Patreon, or custom website tracking on an installed mod."""
    db = Database(paths.db_file)
    mod = db.get_mod(args.slug)
    if mod is None:
        print(f"Error: mod {args.slug!r} is not installed.", file=sys.stderr)
        return 1

    has_web_flags = bool(args.url or args.download_url or args.manifest_url)
    has_itch_flag = bool(getattr(args, "itch_url", None))
    chosen_count = sum(
        1
        for flag in (bool(args.curseforge_id), bool(args.patreon_url), has_itch_flag, has_web_flags)
        if flag
    )
    if chosen_count != 1:
        raise ValueError(
            "Specify exactly one source type: --curseforge-id, --patreon-url, --itch-url, or --url/--download-url/--manifest-url."
        )

    if args.curseforge_id:
        provider = CurseForgeProvider(config.curseforge)
        remote_mod = provider.get_mod(args.curseforge_id)
        cf_meta: dict[str, Any] = {}
        if mod.alt_links:
            cf_meta["alt_links"] = mod.alt_links
        updated = db.update_source_link(
            mod.slug,
            source_provider="curseforge",
            source_id=remote_mod.mod_id,
            source_file_id=args.file_id or mod.source_file_id,
            source_url=remote_mod.website_url,
            source_meta=cf_meta,
        )
    elif args.patreon_url:
        target = parse_patreon_url(args.patreon_url)
        existing_meta = dict(mod.source_meta) if mod.source_provider == "patreon" else {}
        archive_hint = existing_meta.get("archive_name") or mod.slug
        file_pattern = (
            args.file_pattern
            or existing_meta.get("file_pattern")
            or derive_file_pattern(str(archive_hint), mod.slug)
        )
        new_meta: dict[str, Any] = {
            **existing_meta,
            "kind": target.kind,
            "creator": target.creator,
            "file_pattern": file_pattern,
        }
        if mod.alt_links and "alt_links" not in new_meta:
            new_meta["alt_links"] = mod.alt_links
        if args.feed_url:
            new_meta["feed_url"] = args.feed_url.strip()
        if args.campaign_id:
            new_meta["campaign_id"] = args.campaign_id.strip()
        if args.post_filter:
            new_meta["post_filter"] = args.post_filter.strip()

        updated = db.update_source_link(
            mod.slug,
            source_provider="patreon",
            source_id=target.source_id,
            source_file_id=args.post_id or target.post_id or mod.source_file_id,
            source_url=target.url,
            source_meta=new_meta,
        )
    elif has_itch_flag:
        from llamapkg.providers.itch import parse_itch_url

        target = parse_itch_url(args.itch_url)
        existing_meta = dict(mod.source_meta) if mod.source_provider == "itch" else {}
        archive_hint = existing_meta.get("archive_name") or mod.slug
        file_pattern = (
            args.file_pattern
            or existing_meta.get("file_pattern")
            or derive_file_pattern(str(archive_hint), mod.slug)
        )
        new_meta = {
            **existing_meta,
            "creator": target.creator,
            "project": target.project,
            "file_pattern": file_pattern,
        }
        if mod.alt_links and "alt_links" not in new_meta:
            new_meta["alt_links"] = mod.alt_links
        if args.feed_url:
            new_meta["feed_url"] = args.feed_url.strip()
        if getattr(args, "game_id", None):
            new_meta["game_id"] = str(args.game_id).strip()
        if args.post_filter:
            new_meta["post_filter"] = args.post_filter.strip()

        updated = db.update_source_link(
            mod.slug,
            source_provider="itch",
            source_id=target.source_id,
            source_file_id=args.post_id or target.post_id or mod.source_file_id,
            source_url=target.url,
            source_meta=new_meta,
        )
    else:
        primary_raw = args.url or args.download_url or args.manifest_url
        if primary_raw is None:
            raise ValueError("Web source requires --url, --download-url, or --manifest-url.")
        target = parse_web_url(primary_raw)
        existing_meta = dict(mod.source_meta) if mod.source_provider == "web" else {}
        archive_hint = existing_meta.get("archive_name") or mod.slug
        file_pattern = (
            args.file_pattern
            or existing_meta.get("file_pattern")
            or derive_file_pattern(str(archive_hint), mod.slug)
        )
        new_meta = {
            **existing_meta,
            "host": target.host,
            "file_pattern": file_pattern,
        }
        if mod.alt_links and "alt_links" not in new_meta:
            new_meta["alt_links"] = mod.alt_links
        if args.download_url:
            new_meta["download_url"] = parse_web_url(args.download_url).url
        elif target.auto_download_url and not (args.manifest_url or target.auto_manifest_url):
            new_meta["download_url"] = target.auto_download_url
        elif target.is_direct_download and not (args.manifest_url or target.auto_manifest_url):
            new_meta["download_url"] = target.url
        if args.feed_url:
            new_meta["feed_url"] = args.feed_url.strip()
        elif target.auto_feed_url and not new_meta.get("feed_url"):
            new_meta["feed_url"] = target.auto_feed_url
        if args.manifest_url:
            new_meta["manifest_url"] = parse_web_url(args.manifest_url).url
        elif target.auto_manifest_url and not new_meta.get("manifest_url"):
            new_meta["manifest_url"] = target.auto_manifest_url
        elif not new_meta.get("download_url") and not new_meta.get("feed_url") and not new_meta.get("manifest_url"):
            web_prov = WebProvider(config.web)
            if target.site_kind in {"mts", "tsr"}:
                pmeta = web_prov.fetch_page_metadata(target.url)
                if pmeta.get("updated_at"):
                    new_meta["page_updated_at"] = pmeta["updated_at"]
                if pmeta.get("title"):
                    new_meta["page_title"] = pmeta["title"]
                if pmeta.get("thumbnail_url"):
                    new_meta["thumbnail_url"] = pmeta["thumbnail_url"]
            else:
                discovered_feed = web_prov.discover_feed_url(target.url)
                if discovered_feed:
                    new_meta["feed_url"] = discovered_feed
        if args.post_filter:
            new_meta["post_filter"] = args.post_filter.strip()

        updated = db.update_source_link(
            mod.slug,
            source_provider="web",
            source_id=target.source_id,
            source_file_id=args.post_id or new_meta.get("page_updated_at") or mod.source_file_id,
            source_url=target.url,
            source_meta=new_meta,
        )

    if updated is None:
        raise RuntimeError(f"Failed to reload updated mod {mod.slug!r}.")
    if _use_json(args):
        _print_json(updated.to_dict())
        return 0

    print(f"Linked {updated.slug} -> {updated.source_provider} ({updated.source_url or updated.source_id})")
    if updated.source_meta.get("file_pattern"):
        print(f"  Downloads pattern: {updated.source_meta['file_pattern']}")
    if updated.source_meta.get("download_url"):
        print(f"  Download URL:      {updated.source_meta['download_url']}")
    if updated.source_meta.get("manifest_url"):
        print(f"  Manifest URL:      {updated.source_meta['manifest_url']}")
    if updated.source_meta.get("feed_url"):
        print(f"  Feed URL:          {updated.source_meta['feed_url']}")
    return 0


def _cmd_rename(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    if not args.name and not args.new_slug:
        raise ValueError("Pass --name and/or --slug to rename a mod.")
    manager, _ = _make_manager(args, paths, config)
    updated = manager.rename(args.slug, new_slug=args.new_slug, new_name=args.name)
    if _use_json(args):
        _print_json(updated.to_dict())
        return 0
    print(f"Renamed mod -> {updated.name} (slug={updated.slug})")
    return 0


def _cmd_adopt(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    report = adopt_mods(
        paths=paths,
        config=config,
        db=db,
        mods_dir=mods_dir,
        targets=args.targets or None,
        group_loose=args.group_loose,
        category=",".join(parse_categories(args.category)) if args.category else None,
        flat=args.flat,
        dry_run=args.dry_run,
    )

    if _use_json(args):
        _print_json(report.to_dict())
        return 1 if report.errors else 0

    verb = "Would adopt" if report.dry_run else "Adopted"
    header_suffix = " (dry run — no files modified)" if report.dry_run else ""
    print(f"LlamaPkg Adopt — {report.mods_dir}{header_suffix}")

    if not report.adopted and not report.errors:
        print("  No unmanaged mods found to adopt.")
    else:
        for cand in report.adopted:
            sources = ", ".join(cand.source_paths)
            print(
                f"  [ok]    {verb} {cand.slug} "
                f"({cand.file_count} file(s): {cand.package_count} .package, {cand.script_count} .ts4script) "
                f"from {sources}"
            )
            for orig, dep in cand.hoisted_scripts:
                print(f"          [depth<=1] hoist {orig} -> {dep}")
            for warn in cand.warnings:
                print(f"          [warn] {warn}")

    if report.skipped:
        print(f"Skipped ({len(report.skipped)}):")
        for skip in report.skipped:
            print(f"  [skip]  {skip.rel_path}: {skip.reason}")

    if report.errors:
        print(f"Errors ({len(report.errors)}):", file=sys.stderr)
        for err in report.errors:
            print(f"  [error] {err['slug']}: {err['error']}", file=sys.stderr)

    total_files = sum(c.file_count for c in report.adopted)
    print(
        f"Summary: {len(report.adopted)} mod(s) ({total_files} file(s)) "
        f"{'planned' if report.dry_run else 'adopted'}, "
        f"{len(report.skipped)} skipped, {len(report.errors)} error(s)"
    )
    if report.adopted and not report.dry_run:
        print(
            "Tip: attach update tracking to adopted mods with "
            "`llamapkg link <slug> --curseforge-id <ID> | --patreon-url <URL> | --url <URL>`."
        )
    return 1 if report.errors else 0


def _print_bisect_state(state: BisectState, *, cache_cleared: bool = False) -> None:
    if state.culprit:
        print(f"CULPRIT ISOLATED: {state.culprit}")
        print(f"  Completed in {len(state.history)} step(s) from {len(state.original_enabled)} mod(s).")
        if state.keep_enabled:
            print(f"  Kept active: {', '.join(state.keep_enabled)}")
        if cache_cleared:
            print("  Cleared localthumbcache.package.")
        print(
            f"  Only {state.culprit!r} is enabled now so you can verify in-game."
        )
        print("  Finish with:")
        print("    llamapkg bisect reset --disable-culprit   # restore all other mods, keep culprit off")
        print("    llamapkg bisect reset                     # restore all original mods")
        return

    print(
        f"Bisect step {state.step} — {len(state.suspects)} suspect(s) left "
        f"(~{state.estimated_steps_remaining} step(s) remaining)"
    )
    active_preview = ", ".join(state.active_half[:10])
    if len(state.active_half) > 10:
        active_preview += f", ... (+{len(state.active_half) - 10} more)"
    print(f"  Testing NOW ({len(state.active_half)} enabled):  {active_preview}")
    print(f"  Sidelined   ({len(state.inactive_half)} disabled)")
    if state.keep_enabled:
        print(f"  Always kept ({len(state.keep_enabled)}):          {', '.join(state.keep_enabled)}")
    if cache_cleared:
        print("  Cleared localthumbcache.package.")
    print("  Next: launch The Sims 4, then run:")
    print("    llamapkg bisect bad    # bug STILL happens")
    print("    llamapkg bisect good   # bug is GONE")


def _cmd_bisect(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.bisect_action
    if action == "status":
        state = load_bisect_state(paths)
        if _use_json(args):
            _print_json({"active": state is not None, "state": state.to_dict() if state else None})
            return 0
        if state is None:
            print("No active bisect session.")
            return 0
        _print_bisect_state(state)
        return 0

    mods_dir, game_data_dir, _ = resolve_mods_dir(
        config, explicit_mods_dir=_explicit_mods_dir(args)
    )
    db = Database(paths.db_file)

    if action == "start":
        result = bisect_start(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            game_data_dir=game_data_dir,
            keep=args.keep,
            keep_categories=args.keep_category,
            clear_cache=not args.no_clear_cache,
        )
    elif action in {"good", "bad"}:
        result = bisect_step(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            verdict=action,
            game_data_dir=game_data_dir,
        )
    elif action == "reset":
        result = bisect_reset(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            game_data_dir=game_data_dir,
            disable_culprit=args.disable_culprit,
        )
    else:
        return 2

    if _use_json(args):
        _print_json(result.to_dict())
        return 0

    for warn in result.warnings:
        print(f"  [warn] {warn}")

    if action == "reset":
        if result.state is None:
            raise RuntimeError("Bisect reset returned no state.")
        print(
            f"Bisect reset: re-enabled {len(result.enabled_now)} mod(s), "
            f"disabled {len(result.disabled_now)} mod(s)."
        )
        if result.culprit_disabled and result.state.culprit:
            print(f"  Left culprit disabled: {result.state.culprit}")
        if result.cache_cleared:
            print("  Cleared localthumbcache.package.")
        return 0

    if result.state is None:
        raise RuntimeError("Bisect action returned no state.")
    _print_bisect_state(result.state, cache_cleared=result.cache_cleared)
    return 0


def _cmd_profile(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.profile_action
    db = Database(paths.db_file)

    if action == "save":
        kwargs: dict[str, Any] = {}
        if getattr(args, "save_slot", None) is not None:
            kwargs["linked_save_slot"] = args.save_slot
        if getattr(args, "save_label", None) is not None:
            kwargs["linked_save_label"] = args.save_label
        if getattr(args, "all_packs", False):
            kwargs["disabled_packs"] = []
        elif getattr(args, "use_current_packs", False):
            kwargs["disabled_packs"] = load_disabled_packs(paths)
        elif getattr(args, "disable_packs", None) is not None:
            kwargs["disabled_packs"] = parse_pack_codes(args.disable_packs)
        if getattr(args, "no_clear_cache", False):
            kwargs["clear_cache_on_launch"] = False
        if getattr(args, "backup_on_launch", False):
            kwargs["backup_save_on_launch"] = True

        spec = save_profile(
            paths=paths,
            db=db,
            name=args.name,
            description=args.description,
            empty=args.empty,
            **kwargs,
        )
        if _use_json(args):
            _print_json(spec.to_dict())
            return 0
        print(f"Saved profile {spec.name!r} ({len(spec.enabled_mods)} enabled mod(s))")
        if spec.description:
            print(f"  description: {spec.description}")
        for badge in spec.preset_badges():
            print(f"  {badge}")
        return 0

    if action == "link":
        kwargs = {}
        if getattr(args, "description", None) is not None:
            kwargs["description"] = args.description
        if getattr(args, "clear_save_slot", False):
            kwargs["linked_save_slot"] = None
            kwargs["linked_save_label"] = None
        elif getattr(args, "save_slot", None) is not None:
            kwargs["linked_save_slot"] = args.save_slot
        if getattr(args, "clear_save_label", False):
            kwargs["linked_save_label"] = None
        elif getattr(args, "save_label", None) is not None:
            kwargs["linked_save_label"] = args.save_label
        if getattr(args, "inherit_packs", False):
            kwargs["disabled_packs"] = None
        elif getattr(args, "all_packs", False):
            kwargs["disabled_packs"] = []
        elif getattr(args, "use_current_packs", False):
            kwargs["disabled_packs"] = load_disabled_packs(paths)
        elif getattr(args, "disable_packs", None) is not None:
            kwargs["disabled_packs"] = parse_pack_codes(args.disable_packs)
        if getattr(args, "no_clear_cache", False):
            kwargs["clear_cache_on_launch"] = False
        elif getattr(args, "clear_cache_on_launch", False):
            kwargs["clear_cache_on_launch"] = True
        if getattr(args, "no_backup_on_launch", False):
            kwargs["backup_save_on_launch"] = False
        elif getattr(args, "backup_on_launch", False):
            kwargs["backup_save_on_launch"] = True

        spec = update_profile_preset(paths=paths, name=args.name, **kwargs)
        if _use_json(args):
            _print_json(spec.to_dict())
            return 0
        print(f"Updated launch preset for profile {spec.name!r} ({len(spec.enabled_mods)} enabled mod(s))")
        badges = spec.preset_badges()
        if badges:
            for badge in badges:
                print(f"  {badge}")
        else:
            print("  (Using default launch settings: no linked save, inherit global Pack Disabler)")
        return 0

    if action == "list":
        profiles = list_profiles(paths)
        current_enabled = sorted(m.slug for m in db.list_mods(enabled=True))
        if _use_json(args):
            _print_json(
                {
                    "profiles": [
                        {
                            **p.to_dict(),
                            "active": p.enabled_mods == current_enabled,
                        }
                        for p in profiles
                    ]
                }
            )
            return 0
        if not profiles:
            print("No saved profiles. Create one with `llamapkg profile save <name>`.")
            return 0
        header = f"{'PROFILE':22s} {'MODS':>5s} {'STATUS':8s} {'UPDATED':20s} PRESET / DESCRIPTION"
        print(header)
        print("-" * len(header))
        for p in profiles:
            active_str = "active" if p.enabled_mods == current_enabled else ""
            parts = p.preset_badges()
            if p.description:
                parts.append(p.description)
            summary = " · ".join(parts)
            print(
                f"{p.name:22s} {len(p.enabled_mods):5d} {active_str:8s} "
                f"{p.updated_at[:19]:20s} {summary}"
            )
        return 0

    if action == "show":
        spec = load_profile(paths, args.name)
        installed_set = {m.slug.lower() for m in db.list_mods()}
        missing = [s for s in spec.enabled_mods if s.lower() not in installed_set]
        if _use_json(args):
            _print_json({**spec.to_dict(), "missing_mods": missing})
            return 0
        print(f"Profile:       {spec.name}")
        if spec.description:
            print(f"Description:   {spec.description}")
        print(f"Updated:       {spec.updated_at}")
        if spec.linked_save_slot:
            print(f"Linked Save:   {spec.save_display_name}")
        if spec.disabled_packs is None:
            print("Pack Disabler: inherit global")
        elif not spec.disabled_packs:
            print("Pack Disabler: all packs enabled")
        else:
            print(f"Pack Disabler: {build_disable_packs_flag(spec.disabled_packs)}")
        print(
            f"Launch Flags:  clear_cache={spec.clear_cache_on_launch}, "
            f"backup_save={spec.backup_save_on_launch}"
        )
        print(f"Enabled mods ({len(spec.enabled_mods)}):")
        for slug in spec.enabled_mods:
            tag = " [missing]" if slug in missing else ""
            print(f"  - {slug}{tag}")
        return 0

    if action == "play":
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        res = launch_with_profile(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            name=args.name,
            game_data_dir=game_data_dir,
            clear_cache=False if getattr(args, "no_clear_cache", False) else None,
            force_clear_cache=bool(getattr(args, "clear_cache", False)),
            apply_disabled_packs=not bool(getattr(args, "no_disable_packs", False)),
            backup_save=False if getattr(args, "no_backup", False) else None,
            extra_args=list(args.extra_arg) if getattr(args, "extra_arg", None) else None,
            force=bool(getattr(args, "force", False)),
            dry_run=bool(getattr(args, "dry_run", False)),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0 if (res.launch.launched or res.launch.dry_run) and res.launch.command else 1
        print(res.message)
        if res.launch.command:
            print(f"  Command: {' '.join(res.launch.command)}")
        if res.applied.missing_mods:
            print(
                f"  [warn] {len(res.applied.missing_mods)} mod(s) in profile are not installed: "
                + ", ".join(res.applied.missing_mods)
            )
        return 0 if (res.launch.launched or res.launch.dry_run) and res.launch.command else 1

    if action == "delete":
        deleted = delete_profile(paths, args.name)
        if _use_json(args):
            _print_json({"deleted": deleted})
            return 0
        print(f"Deleted profile {deleted!r}")
        return 0

    if action == "use":
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        result = use_profile(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            name=args.name,
            game_data_dir=game_data_dir,
            clear_cache=not args.no_clear_cache,
            force=args.force,
        )
        if _use_json(args):
            _print_json(result.to_dict())
            return 0
        print(
            f"Switched to profile {result.profile.name!r}: "
            f"enabled {len(result.enabled_now)}, disabled {len(result.disabled_now)}."
        )
        if result.cache_cleared:
            print("  Cleared localthumbcache.package.")
        if result.missing_mods:
            print(
                f"  [warn] {len(result.missing_mods)} mod(s) in profile are not installed: "
                + ", ".join(result.missing_mods)
            )
        return 0

    return 2


def _cmd_export(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)
    lockfile = build_lockfile(
        paths=paths,
        db=db,
        enabled_only=args.enabled_only,
        profile_name=args.profile,
        slugs=getattr(args, "slugs", None) or None,
        category=getattr(args, "category", None),
        title=getattr(args, "title", None),
        description=getattr(args, "description", None),
    )
    fmt = getattr(args, "format", "json") or "json"
    if fmt == "markdown":
        md = render_lockfile_markdown(lockfile)
        if args.output:
            dest = Path(args.output).expanduser()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(md, encoding="utf-8")
            if _use_json(args):
                _print_json({"output": str(dest), "format": "markdown", "mod_count": len(lockfile.mods)})
            else:
                print(f"Exported Markdown modlist ({len(lockfile.mods)} mod(s)) to {dest}")
            return 0
        print(md, end="")
        return 0

    if args.output:
        written = write_lockfile(lockfile, Path(args.output))
        if _use_json(args):
            _print_json({"output": str(written), "format": "json", "mod_count": len(lockfile.mods)})
        else:
            prof_note = f" (profile={lockfile.profile})" if lockfile.profile else ""
            print(f"Exported {len(lockfile.mods)} mod(s){prof_note} to {written}")
        return 0

    _print_json(lockfile.to_dict())
    return 0


def _cmd_restore(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    lockfile = read_lockfile(Path(args.lockfile))
    db = Database(paths.db_file)
    registry = build_default_registry()
    browser_dl_dir = resolve_browser_downloads_dir(
        config,
        explicit=Path(args.downloads_dir) if args.downloads_dir else None,
    )

    manager: ModManager | None = None
    if not args.dry_run:
        manager, _ = _make_manager(args, paths, config)
        paths.ensure_dirs()

    items_out: list[dict[str, Any]] = []
    errors = 0

    for entry in lockfile.mods:
        existing = db.get_mod(entry.slug)

        # Case 1: Already installed locally — sync enabled state & fill missing source link.
        if existing is not None:
            actions: list[str] = []
            if existing.source_provider == "local" and entry.source_provider != "local":
                actions.append(f"link:{entry.source_provider}")
                if not args.dry_run:
                    db.update_source_link(
                        existing.slug,
                        source_provider=entry.source_provider,
                        source_id=entry.source_id,
                        source_file_id=entry.source_file_id,
                        source_url=entry.source_url,
                        source_meta=entry.source_meta,
                    )
            if entry.categories and existing.categories != entry.categories:
                actions.append(f"categories:{','.join(entry.categories)}")
                if not args.dry_run:
                    db.set_categories(existing.slug, entry.categories)
            if entry.load_priority != existing.load_priority:
                actions.append(f"priority:{entry.load_priority}")
                if not args.dry_run:
                    if manager is None:
                        raise RuntimeError("Mod manager is required when not in dry-run mode.")
                    set_mod_priority(
                        existing.slug,
                        entry.load_priority,
                        db=db,
                        mods_dir=manager.mods_dir,
                    )
            if existing.enabled != entry.enabled:
                actions.append("enable" if entry.enabled else "disable")
                if not args.dry_run:
                    if manager is None:
                        raise RuntimeError("Mod manager is required when not in dry-run mode.")
                    if entry.enabled:
                        manager.enable(existing.slug, force=args.force)
                    else:
                        manager.disable(existing.slug)
            status = (
                ("would-sync" if args.dry_run else "synced")
                if actions
                else "already-ok"
            )
            items_out.append({"slug": entry.slug, "status": status, "actions": actions})
            if not _use_json(args):
                if actions:
                    prefix = "[plan]" if args.dry_run else "[sync]"
                    print(f"  {prefix:8s} {entry.slug}: {', '.join(actions)}")
                else:
                    print(f"  [ok]     {entry.slug}: already installed and matching")
            continue

        # Case 2: Missing mod — preview or install according to provider.
        if entry.source_provider == "local":
            items_out.append(
                {
                    "slug": entry.slug,
                    "status": "manual-local",
                    "note": "Local-only mod with no remote URL; add manually with `llamapkg add`.",
                }
            )
            if not _use_json(args):
                print(
                    f"  [local]  {entry.slug}: no remote source (add manually with `llamapkg add`)"
                )
            continue

        if args.dry_run:
            items_out.append(
                {
                    "slug": entry.slug,
                    "status": "would-install",
                    "provider": entry.source_provider,
                    "source_id": entry.source_id,
                    "source_url": entry.source_url,
                    "enabled": entry.enabled,
                }
            )
            if not _use_json(args):
                print(
                    f"  [plan]   install {entry.slug} from {entry.source_provider} "
                    f"({entry.source_url or entry.source_id})"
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
                cf_provider = registry.create("curseforge", config)
                try:
                    dl = cf_provider.download_file(
                        entry.source_id,
                        file_id=entry.source_file_id,
                        dest_dir=paths.downloads_dir / "curseforge" / entry.source_id,
                    )
                    archive_path = dl.archive_path
                    installed_file_id = dl.file.file_id
                except ManualDownloadRequiredError as exc:
                    match, opened = _handoff_manual_download(
                        downloads_dir=browser_dl_dir,
                        file_page_url=exc.file_page_url,
                        target_file=exc.file,
                        open_browser=args.open,
                        no_wait=args.no_wait,
                        wait_timeout=args.wait_timeout,
                        quiet=_use_json(args),
                    )
                    if match is None:
                        items_out.append(
                            {
                                "slug": entry.slug,
                                "status": "browser-opened" if (args.open and args.no_wait) else "manual-required",
                                "file_page_url": exc.file_page_url,
                                "browser_opened": opened,
                            }
                        )
                        if not _use_json(args):
                            print(f"  [manual] {entry.slug}: download from {exc.file_page_url}")
                        continue
                    archive_path = match.path
                    verified_by = match.verified_by
                    installed_file_id = exc.file.file_id

            elif entry.source_provider == "web":
                web_provider = WebProvider(config.web)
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
                            dest_dir=paths.downloads_dir / "web" / entry.slug,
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
                    match, opened = _handoff_patreon_download(
                        downloads_dir=browser_dl_dir,
                        page_url=entry.source_url,
                        file_pattern=pattern,
                        exclude_sha256=None,
                        open_browser=args.open,
                        no_wait=args.no_wait,
                        wait_timeout=args.wait_timeout,
                        quiet=_use_json(args),
                    )
                    if match is None:
                        items_out.append(
                            {
                                "slug": entry.slug,
                                "status": "browser-opened" if (args.open and args.no_wait) else "manual-required",
                                "file_page_url": entry.source_url,
                                "browser_opened": opened,
                            }
                        )
                        if not _use_json(args):
                            print(f"  [manual] {entry.slug}: download from {entry.source_url}")
                        continue
                    archive_path = match.path
                    verified_by = match.verified_by

            elif entry.source_provider == "itch":
                from llamapkg.providers.base import RemoteFile, RemoteMod
                from llamapkg.providers.itch import ItchProvider

                itch_provider = ItchProvider(config.itch)
                if (
                    (config.itch.api_key or "").strip()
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
                            paths.downloads_dir / "itch" / entry.slug,
                        )
                        archive_path = dl.archive_path
                    except ManualDownloadRequiredError:
                        archive_path = None

                if archive_path is None:
                    pattern = str(new_meta.get("file_pattern") or f"*{entry.slug}*")
                    match, opened = _handoff_patreon_download(
                        downloads_dir=browser_dl_dir,
                        page_url=entry.source_url,
                        file_pattern=pattern,
                        exclude_sha256=None,
                        open_browser=args.open,
                        no_wait=args.no_wait,
                        wait_timeout=args.wait_timeout,
                        quiet=_use_json(args),
                    )
                    if match is None:
                        items_out.append(
                            {
                                "slug": entry.slug,
                                "status": "browser-opened" if (args.open and args.no_wait) else "manual-required",
                                "file_page_url": entry.source_url,
                                "browser_opened": opened,
                            }
                        )
                        if not _use_json(args):
                            print(f"  [manual] {entry.slug}: download from {entry.source_url}")
                        continue
                    archive_path = match.path
                    verified_by = match.verified_by

            elif entry.source_provider == "patreon":
                pattern = str(new_meta.get("file_pattern") or f"*{entry.slug}*")
                match, opened = _handoff_patreon_download(
                    downloads_dir=browser_dl_dir,
                    page_url=entry.source_url,
                    file_pattern=pattern,
                    exclude_sha256=None,
                    open_browser=args.open,
                    no_wait=args.no_wait,
                    wait_timeout=args.wait_timeout,
                    quiet=_use_json(args),
                )
                if match is None:
                    items_out.append(
                        {
                            "slug": entry.slug,
                            "status": "browser-opened" if (args.open and args.no_wait) else "manual-required",
                            "file_page_url": entry.source_url,
                            "browser_opened": opened,
                        }
                    )
                    if not _use_json(args):
                        print(f"  [manual] {entry.slug}: download from {entry.source_url}")
                    continue
                archive_path = match.path
                verified_by = match.verified_by
            else:
                items_out.append(
                    {
                        "slug": entry.slug,
                        "status": "unsupported-provider",
                        "provider": entry.source_provider,
                    }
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
                force=args.force,
                replace=False,
                source_provider=entry.source_provider,
                source_id=entry.source_id,
                source_file_id=installed_file_id,
                source_url=entry.source_url,
                source_meta=new_meta,
                categories=entry.categories or None,
            )
            items_out.append(
                {
                    "slug": entry.slug,
                    "status": "installed",
                    "enabled": entry.enabled,
                    "verified_by": verified_by,
                }
            )
            if not _use_json(args):
                via = f" ({verified_by})" if verified_by else ""
                print(
                    f"  [added]  {entry.slug} ({entry.version}, "
                    f"{'enabled' if entry.enabled else 'disabled'}){via}"
                )
        except Exception as exc:
            errors += 1
            items_out.append({"slug": entry.slug, "status": "error", "error": str(exc)})
            if not _use_json(args):
                print(f"  [error]  {entry.slug}: {exc}", file=sys.stderr)

    if _use_json(args):
        _print_json({"lockfile": str(args.lockfile), "errors": errors, "results": items_out})
    return 1 if errors > 0 else 0


def _cmd_logs(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)

    if args.file:
        target_log = Path(args.file).expanduser()
        result = inspect_log_file(target_log, db=db, paths=paths, all_reports=args.all)
    else:
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir)

        if args.clear:
            removed = clear_log_files(gdir)
            if _use_json(args):
                _print_json({"game_data_dir": str(gdir), "removed": [str(p) for p in removed]})
            elif not removed:
                print(f"No lastException/lastCrash logs found in {gdir}.")
            else:
                print(f"Removed {len(removed)} log file(s) from {gdir}:")
                for p in removed:
                    print(f"  - {p.name}")
            return 0

        entries = discover_log_files(gdir)
        if args.list:
            if _use_json(args):
                _print_json(
                    {
                        "game_data_dir": str(gdir),
                        "logs": [e.to_dict() for e in entries],
                    }
                )
            elif not entries:
                print(f"No lastException/lastUIException/lastCrash logs found in {gdir}.")
            else:
                print(f"Sims 4 logs in {gdir} ({len(entries)} file(s), newest first):")
                for entry in entries:
                    print(
                        f"  - {entry.path.name:36s} [{entry.kind:12s}] "
                        f"{_format_size(entry.size_bytes):>10s}  {entry.modified_at}"
                    )
            return 0

        if not entries:
            if _use_json(args):
                _print_json({"game_data_dir": str(gdir), "log_file": None, "message": "No exception logs found."})
            else:
                print(f"No lastException/lastUIException logs found in {gdir}. Looking clean!")
            return 0

        # Prefer newest exception / UI exception over raw crash dump if present.
        preferred = next((e for e in entries if e.kind != "crash"), entries[0])
        result = inspect_log_file(preferred.path, db=db, paths=paths, all_reports=args.all)

    if _use_json(args):
        _print_json(result.to_dict())
        return 0

    gver = f" (Sims 4 {result.game_version})" if result.game_version else ""
    print(f"LlamaPkg Logs — {result.log_file.name}{gver}")
    print(f"  Path:    {result.log_file}")
    print(f"  Reports: {result.total_reports} total (showing {len(result.reports)})")

    if result.suspected_mods:
        print("Suspected installed mod(s):")
        for match in result.suspected_mods:
            state = "enabled" if match.enabled else "disabled"
            script_note = f" inside {match.script_file}" if match.script_file else ""
            print(
                f"  - {match.slug} [{state}] — matched {match.evidence!r} "
                f"({match.matched_by}{script_note})"
            )
    elif result.unmatched_scripts:
        print("Unmatched script file(s) referenced in traceback:")
        for script in result.unmatched_scripts:
            print(f"  - {script} (not tracked in LlamaPkg; try `llamapkg adopt`)")
    else:
        print("No specific LlamaPkg script mod matched in traceback frames.")
        print("  Tip: tuning/package conflicts don't always name a .ts4script — try `llamapkg bisect start`.")

    for rep in result.reports:
        ts = f" [{rep.timestamp}]" if rep.timestamp else ""
        cat = f" ({rep.category_id})" if rep.category_id else ""
        print(f"\nReport #{rep.index}{ts}{cat}:")
        print(f"  {rep.exception_summary}")
        if rep.mod_frames:
            print("  Mod/non-EA frames:")
            for frame in rep.mod_frames[-5:]:
                fn = f" in {frame.function}" if frame.function else ""
                print(f"    {frame.file_path}:{frame.line}{fn}")

    if result.suspected_mods:
        slugs = " ".join(m.slug for m in result.suspected_mods[:3])
        print(f"\nNext steps: try `llamapkg update {slugs}` or `llamapkg disable {slugs}`.")
    return 0


def _cmd_toggle(args: argparse.Namespace, paths: AppPaths, config: AppConfig, *, enable: bool) -> int:
    manager, _ = _make_manager(args, paths, config)
    target_slugs = list(args.slugs)
    cat_filter = getattr(args, "category", None)

    modes_used = sum(1 for flag in (bool(target_slugs), bool(args.all), bool(cat_filter)) if flag)
    if modes_used > 1:
        raise ValueError("Pass only one of: specific mod slug(s), --all, or --category.")
    if modes_used == 0:
        raise ValueError(
            f"Specify mod slug(s), --all, or --category (e.g. `llamapkg {'enable' if enable else 'disable'} --all`)."
        )

    if args.all or cat_filter:
        db = Database(paths.db_file)
        norm_cat = (
            normalize_slug(cat_filter)
            if (cat_filter and cat_filter.lower() not in {"none", "uncategorized"})
            else cat_filter
        )
        # Enable all currently disabled matching mods, or disable all currently enabled matching mods.
        target_slugs = [
            m.slug for m in db.list_mods(enabled=not enable, category=norm_cat)
        ]
        if not target_slugs:
            if _use_json(args):
                _print_json({"mods": []})
            else:
                state_word = "disabled" if enable else "enabled"
                cat_note = f" in category {norm_cat!r}" if norm_cat else ""
                print(f"No {state_word} mods{cat_note} to {'enable' if enable else 'disable'}.")
            return 0

    results: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    db = Database(paths.db_file)
    cascade = (not enable) and bool(getattr(args, "cascade", False))

    for slug in target_slugs:
        if slug.lower() in seen_slugs:
            continue
        if enable:
            mod, count = manager.enable(slug, force=getattr(args, "force", False))
            verb = "Enabled"
            seen_slugs.add(mod.slug.lower())
            results.append({"slug": mod.slug, "enabled": mod.enabled, "files_affected": count})
            if not _use_json(args):
                print(f"{verb} {mod.slug} ({count} file(s))")
                missing, disabled = db.check_dependency_issues(mod.slug)
                if missing or disabled:
                    parts = []
                    if missing:
                        parts.append("missing: " + ", ".join(missing))
                    if disabled:
                        parts.append("disabled: " + ", ".join(disabled))
                    print(f"  [warn] Unmet dependency for {mod.slug}: {'; '.join(parts)}")
        else:
            cascaded_deps = find_transitive_dependents(db, [slug], enabled_only=True) if cascade else []
            mod, count = manager.disable(slug)
            seen_slugs.add(mod.slug.lower())
            results.append({"slug": mod.slug, "enabled": mod.enabled, "files_affected": count})
            if not _use_json(args):
                print(f"Disabled {mod.slug} ({count} file(s))")
            if cascade:
                for dep_mod, via_slug in cascaded_deps:
                    if dep_mod.slug.lower() in seen_slugs:
                        continue
                    dmod, dcount = manager.disable(dep_mod.slug)
                    seen_slugs.add(dmod.slug.lower())
                    results.append(
                        {
                            "slug": dmod.slug,
                            "enabled": dmod.enabled,
                            "files_affected": dcount,
                            "cascaded_from": via_slug,
                        }
                    )
                    if not _use_json(args):
                        print(f"  [cascade] Disabled {dmod.slug} (depends on {via_slug})")
            elif not _use_json(args):
                rem_deps = find_transitive_dependents(db, [mod.slug], enabled_only=True)
                if rem_deps:
                    names = ", ".join(d.slug for d, _ in rem_deps[:5])
                    print(
                        f"  [warn] {len(rem_deps)} enabled mod(s) require {mod.slug}: {names} "
                        "(pass --cascade to disable dependents automatically)"
                    )
    if _use_json(args):
        _print_json({"mods": results})
    return 0


def _cmd_category(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.category_action
    db = Database(paths.db_file)

    if action == "list":
        counts = db.category_counts()
        if _use_json(args):
            _print_json(
                {
                    "counts": counts,
                    "standard_categories": list(STANDARD_CATEGORIES),
                }
            )
            return 0
        if counts:
            print(f"{'CATEGORY':20s} {'MODS':>5s}")
            print("-" * 26)
            for cat, cnt in counts.items():
                print(f"{cat:20s} {cnt:5d}")
        else:
            print("No mods installed.")
        print(f"\nStandard categories: {', '.join(STANDARD_CATEGORIES)}")
        print("Tip: you can also use any custom category name (e.g. `llamapkg category set occult <slug>`).")
        return 0

    if action == "set":
        cats = parse_categories(args.category)
        updated_items: list[dict[str, Any]] = []
        for slug in args.slugs:
            mod = db.set_categories(slug, cats)
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            updated_items.append({"slug": mod.slug, "category": mod.category, "categories": mod.categories})
            if not _use_json(args):
                print(f"Set categories of {mod.slug} -> {', '.join(mod.categories) or '(none)'}")
        if _use_json(args):
            _print_json({"updated": updated_items})
        return 0

    if action == "add":
        cats = parse_categories(args.category)
        updated_items = []
        for slug in args.slugs:
            mod = db.add_categories(slug, cats)
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            updated_items.append({"slug": mod.slug, "category": mod.category, "categories": mod.categories})
            if not _use_json(args):
                print(f"Categories of {mod.slug} -> {', '.join(mod.categories)}")
        if _use_json(args):
            _print_json({"updated": updated_items})
        return 0

    if action == "remove":
        cats = parse_categories(args.category)
        updated_items = []
        for slug in args.slugs:
            mod = db.remove_categories(slug, cats)
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            updated_items.append({"slug": mod.slug, "category": mod.category, "categories": mod.categories})
            if not _use_json(args):
                print(f"Categories of {mod.slug} -> {', '.join(mod.categories) or '(none)'}")
        if _use_json(args):
            _print_json({"updated": updated_items})
        return 0

    if action == "clear":
        cleared_items: list[dict[str, Any]] = []
        for slug in args.slugs:
            mod = db.set_categories(slug, [])
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            cleared_items.append({"slug": mod.slug, "category": None, "categories": []})
            if not _use_json(args):
                print(f"Cleared categories on {mod.slug}")
        if _use_json(args):
            _print_json({"cleared": cleared_items})
        return 0

    return 2


def _cmd_cache(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    if args.cache_action != "clear":
        return 2
    mods_dir, game_data_dir, _ = resolve_mods_dir(
        config, explicit_mods_dir=_explicit_mods_dir(args)
    )
    gdir = game_data_dir or (mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir)
    result = clear_sims4_cache(
        gdir,
        include_logs=args.include_logs,
        dry_run=args.dry_run,
    )
    if _use_json(args):
        _print_json(result.to_dict())
        return 0

    if not result.removed_files:
        print(f"No Sims 4 cache files found in {result.game_data_dir}.")
        return 0

    verb = "Would remove" if result.dry_run else "Cleared"
    print(
        f"{verb} {len(result.removed_files)} cache file(s) "
        f"({_format_size(result.freed_bytes)}) in {result.game_data_dir}:"
    )
    for rel in result.removed_files[:20]:
        print(f"  - {rel}")
    if len(result.removed_files) > 20:
        print(f"  ... (+{len(result.removed_files) - 20} more)")
    return 0


def _cmd_tray(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.tray_action
    if action == "list":
        items = list_tray_items(paths)
        if _use_json(args):
            _print_json({"tray_items": [i.to_dict() for i in items]})
            return 0
        if not items:
            print("No Tray items installed.")
            return 0
        header = f"{'SLUG':26s} {'MODE':9s} {'FILES':>5s}  INSTALLED"
        print(header)
        print("-" * len(header))
        for item in items:
            print(f"{item.slug:26s} {item.deploy_mode:9s} {len(item.files):5d}  {item.installed_at[:19]}")
        return 0

    tray_dir = resolve_tray_dir(
        config, explicit_mods_dir=_explicit_mods_dir(args)
    )

    if action == "add":
        rec, warnings = add_tray_item(
            Path(args.path),
            paths=paths,
            config=config,
            tray_dir=tray_dir,
            slug=args.name,
            force=args.force,
            allow_unsafe=bool(getattr(args, "allow_unsafe", False)),
        )
        if _use_json(args):
            _print_json({"tray_item": rec.to_dict(), "tray_dir": str(tray_dir), "warnings": warnings})
            return 0
        print(
            f"Added Tray item {rec.slug} ({len(rec.files)} file(s), mode={rec.deploy_mode}) -> {tray_dir}"
        )
        for warn in warnings:
            print(f"  [note] {warn}")
        return 0

    if action == "scan":
        rep = scan_tray_folder(paths=paths, tray_dir=tray_dir)
        if _use_json(args):
            _print_json(rep.to_dict())
            return 0
        print(
            f"Scanned {rep.tray_dir}: discovered {len(rep.discovered)} new item(s), "
            f"{rep.already_tracked} already tracked"
            + (f", {len(rep.pruned)} pruned" if rep.pruned else "")
            + f" ({rep.total_items} total)."
        )
        for item in rep.discovered:
            print(f"  + {item.name} [{item.slug}] ({len(item.files)} file(s))")
        for slug in rep.pruned:
            print(f"  - pruned missing in-game item: {slug}")
        return 0

    if action == "cc":
        mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
        db = Database(paths.db_file)
        rep = inspect_tray_cc(
            args.slug,
            paths=paths,
            db=db,
            tray_dir=tray_dir,
            mods_dir=mods_dir,
            include_disabled=bool(args.include_disabled),
        )
        if _use_json(args):
            _print_json(rep.to_dict())
            return 0
        print(f"Tray CC Inspector — {rep.item.name} ({rep.kind}, slug={rep.item.slug})")
        print(
            f"  Scanned {rep.scanned_tray_files} Tray file(s) ({rep.extracted_reference_count} refs) "
            f"against {rep.scanned_mod_packages} .package file(s) in Mods/"
        )
        if not rep.matched_cc:
            print("  No installed Custom Content .package files matched this Tray item.")
            return 0
        print(
            f"  Matched {len(rep.matched_cc)} CC .package file(s) "
            f"({_format_size(rep.total_cc_bytes)} total):"
        )
        for cc in rep.matched_cc:
            owner = cc.owner_slug or "unmanaged"
            bd = ", ".join(f"{cnt}x {t}" for t, cnt in cc.type_breakdown.items())
            print(f"    - {cc.rel_path} [{owner}] ({_format_size(cc.size_bytes)}) — {bd}")
        print(f"  Tip: export Tray + CC bundle with `llamapkg tray export {rep.item.slug}`.")
        return 0

    if action == "export":
        mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
        db = Database(paths.db_file)
        out_path = (
            Path(args.output)
            if args.output
            else (Path.cwd() / f"{normalize_slug(args.slug)}-tray-export.zip")
        )
        res = export_tray_with_cc(
            args.slug,
            out_path,
            paths=paths,
            db=db,
            tray_dir=tray_dir,
            mods_dir=mods_dir,
            include_cc=not bool(args.no_cc),
            include_disabled=bool(args.include_disabled),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        print(
            f"Exported '{res.item_name}' -> {res.output_zip} "
            f"({len(res.tray_files_exported)} Tray file(s), {len(res.cc_files_exported)} CC .package(s), "
            f"{_format_size(res.total_size_bytes)})."
        )
        return 0

    if action == "remove":
        removed = []
        for slug in args.slugs:
            rec, count = remove_tray_item(
                slug,
                paths=paths,
                tray_dir=tray_dir,
                permanent=getattr(args, "permanent", False),
            )
            removed.append(
                {
                    "slug": rec.slug,
                    "files_removed": count,
                    "trashed": not getattr(args, "permanent", False),
                }
            )
            if not _use_json(args):
                note = (
                    " (permanently deleted)"
                    if getattr(args, "permanent", False)
                    else f" (moved to Trash; restore with `llamapkg trash restore {rec.slug}`)"
                )
                print(f"Removed Tray item {rec.slug} ({count} file(s) removed from Tray/){note}")
        if _use_json(args):
            _print_json({"removed": removed})
        return 0

    return 2


def _cmd_trash(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.trash_action
    if action == "list":
        items = list_trash_items(paths)
        if _use_json(args):
            _print_json({"trash_items": [i.to_dict() for i in items]})
            return 0
        if not items:
            print("Trash is empty.")
            return 0
        header = f"{'TRASH ID':34s} {'KIND':5s} {'SLUG':20s} {'FILES':>5s} {'SIZE':>9s}  DELETED"
        print(header)
        print("-" * len(header))
        for item in items:
            print(
                f"{item.trash_id:34s} {item.kind:5s} {item.slug:20.20s} "
                f"{item.file_count:5d} {_format_size(item.size_bytes):>9s}  {item.deleted_at[:19]}"
            )
        return 0

    if action == "restore":
        db = Database(paths.db_file)
        mods_dir: Path | None = None
        tray_dir: Path | None = None
        try:
            mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
            tray_dir = resolve_tray_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
        except FileNotFoundError:
            pass
        restored = []
        for target in args.targets:
            rec = restore_trash_item(
                target,
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                tray_dir=tray_dir,
                force=args.force,
            )
            restored.append(rec.to_dict())
            if not _use_json(args):
                print(f"Restored {rec.kind} {rec.slug} ({rec.file_count} file(s)) from Trash.")
        if _use_json(args):
            _print_json({"restored": restored})
        return 0

    if action == "purge":
        purged = []
        for target in args.targets:
            rec = purge_trash_item(target, paths=paths)
            purged.append(rec.to_dict())
            if not _use_json(args):
                print(
                    f"Permanently deleted {rec.kind} {rec.slug} ({_format_size(rec.size_bytes)}) from Trash."
                )
        if _use_json(args):
            _print_json({"purged": purged})
        return 0

    if action == "empty":
        count, freed = empty_trash(paths=paths)
        if _use_json(args):
            _print_json({"emptied_count": count, "freed_bytes": freed})
            return 0
        if count == 0:
            print("Trash is already empty.")
        else:
            print(f"Emptied Trash: permanently deleted {count} item(s) ({_format_size(freed)} freed).")
        return 0

    return 2


def _cmd_rollback(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.rollback_action
    if action == "list":
        snaps = list_rollback_snapshots(paths, slug=getattr(args, "slug", None))
        if _use_json(args):
            _print_json({"snapshots": [s.to_dict() for s in snaps]})
            return 0
        if not snaps:
            target = f" for {args.slug!r}" if getattr(args, "slug", None) else ""
            print(f"No pre-update rollback snapshots found{target}.")
            return 0
        header = (
            f"{'SNAPSHOT ID':34s} {'SLUG':18s} {'SAVED VER':12s} {'REPLACED BY':12s} "
            f"{'FILES':>5s} {'SIZE':>9s}  CAPTURED"
        )
        print(header)
        print("-" * len(header))
        for snap in snaps:
            print(
                f"{snap.snapshot_id:34.34s} {snap.slug:18.18s} {snap.version:12.12s} "
                f"{(snap.replaced_by_version or '-'):12.12s} "
                f"{snap.file_count:5d} {_format_size(snap.size_bytes):>9s}  {snap.captured_at[:19]}"
            )
        return 0

    if action == "apply":
        db = Database(paths.db_file)
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        res = rollback_mod(
            args.slug,
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            snapshot_id=getattr(args, "snapshot_id", None),
            game_data_dir=game_data_dir,
            clear_cache=not bool(getattr(args, "no_clear_cache", False)),
            snapshot_current=not bool(getattr(args, "no_snapshot_current", False)),
            force=bool(getattr(args, "force", False)),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        prev_str = f" from {res.previous_version}" if res.previous_version else ""
        print(
            f"Rolled back {res.mod.slug!r}{prev_str} -> {res.mod.version} "
            f"({res.deployed_count} file(s) deployed)."
        )
        if res.saved_replaced_snapshot is not None:
            print(
                f"  Saved replaced version ({res.saved_replaced_snapshot.version}) as rollback "
                f"{res.saved_replaced_snapshot.snapshot_id}."
            )
        if res.cache_cleared:
            print("  Cleared localthumbcache.package.")
        return 0

    if action == "delete":
        snap = delete_rollback_snapshot(paths, args.slug, args.snapshot_id)
        if _use_json(args):
            _print_json({"deleted": snap.to_dict()})
            return 0
        print(
            f"Deleted rollback snapshot {snap.snapshot_id} for {snap.slug!r} "
            f"({snap.version}, {_format_size(snap.size_bytes)})."
        )
        return 0

    if action == "clear":
        removed, freed = prune_rollback_snapshots(
            paths,
            slug=getattr(args, "slug", None),
            keep=int(getattr(args, "keep", 0)),
        )
        if _use_json(args):
            _print_json({"removed_count": removed, "freed_bytes": freed})
            return 0
        if removed == 0:
            print("No rollback snapshots matched for removal.")
        else:
            print(f"Cleared {removed} rollback snapshot(s) ({_format_size(freed)} freed).")
        return 0

    return 2


def _cmd_insights(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)
    mods_dir: Path | None = None
    game_data_dir: Path | None = None
    tray_dir: Path | None = None
    try:
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        tray_dir = resolve_tray_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    except FileNotFoundError:
        pass

    report = analyze_library_insights(
        paths=paths,
        config=config,
        db=db,
        mods_dir=mods_dir,
        tray_dir=tray_dir,
        game_data_dir=game_data_dir,
        top_n=max(1, int(getattr(args, "top", 12))),
        include_doctor=not bool(getattr(args, "no_doctor", False)),
    )
    if _use_json(args):
        _print_json(report.to_dict())
        return 0

    print(
        f"LlamaPkg Library Insights — Health Score: {report.health_score}/100 ({report.health_grade})"
    )
    print(
        f"  Mods:         {report.total_mods} total ({report.enabled_mods} enabled, "
        f"{report.disabled_mods} disabled) — {report.script_mod_count} script mod(s), "
        f"{report.cc_mod_count} CC mod(s)"
    )
    print(
        f"  Mod Files:    {report.total_mod_files} file(s) "
        f"({report.package_file_count} .package, {report.script_file_count} .ts4script) — "
        f"{_format_size(report.mods_size_bytes)} total "
        f"({_format_size(report.enabled_mods_size_bytes)} enabled)"
    )
    print(
        f"  Tray:         {report.tray_item_count} item(s) — {_format_size(report.tray_size_bytes)}"
    )
    print(
        f"  Reclaimable:  {_format_size(report.reclaimable_bytes)} "
        f"(Trash: {_format_size(report.trash_size_bytes)}, "
        f"Rollbacks: {_format_size(report.rollback_size_bytes)}, "
        f"CAS Backups: {_format_size(report.cas_backup_size_bytes)})"
    )
    if report.save_backup_count:
        print(
            f"  Save Backups: {report.save_backup_count} snapshot(s) — "
            f"{_format_size(report.save_backup_size_bytes)}"
        )
    print(f"  Total Disk:   {_format_size(report.total_storage_bytes)}")
    if report.largest_files:
        print(f"\nLargest Files (top {len(report.largest_files)}):")
        for entry in report.largest_files:
            state = "ON " if entry.enabled else "OFF"
            print(
                f"  {_format_size(entry.size_bytes):>9s}  [{state}] {entry.rel_mods_path} ({entry.slug})"
            )
    if report.categories:
        print("\nBy Category:")
        for cat in report.categories:
            print(f"  {cat.category:16s} {cat.mod_count:4d} mod(s)  {_format_size(cat.size_bytes):>9s}")
    if report.health_notes:
        print("\nHealth Notes:")
        for note in report.health_notes:
            print(f"  - {note}")
    return 0


def _cmd_collection(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.collection_action
    db = Database(paths.db_file)

    if action == "export":
        game_ver: str | None = None
        try:
            mods_dir, gdir, _ = resolve_mods_dir(
                config, explicit_mods_dir=_explicit_mods_dir(args)
            )
            from llamapkg.gameversion import read_game_version

            resolved_gdir = gdir or (mods_dir.parent if mods_dir.name.lower() == "mods" else None)
            game_ver, _ = read_game_version(resolved_gdir)
        except FileNotFoundError:
            pass

        coll = build_collection(
            paths=paths,
            db=db,
            title=args.title or (f"Sims 4 Collection — {args.profile}" if args.profile else "Sims 4 Mod Collection"),
            author=getattr(args, "author", None),
            description=getattr(args, "description", None),
            tags=getattr(args, "tags", None),
            game_version=game_ver,
            enabled_only=bool(getattr(args, "enabled_only", False)),
            profile_name=getattr(args, "profile", None),
            slugs=getattr(args, "slugs", None) or None,
            category=getattr(args, "category", None),
        )
        written = write_collection(coll, Path(args.output))
        if _use_json(args):
            _print_json({"path": str(written), "collection": coll.to_dict()})
            return 0
        print(
            f"Exported shareable Mod Collection {coll.title!r} "
            f"({len(coll.mods)} mod link(s), zero mod files bundled) -> {written}"
        )
        return 0

    if action in {"inspect", "import"}:
        coll = read_collection(Path(args.file))
        plan = preview_collection_import(coll, db)
        updated_meta: list[str] = []
        opened_links: list[str] = []

        if action == "import":
            if bool(getattr(args, "apply_metadata", False)):
                updated_meta = apply_collection_metadata(coll, db)
            if bool(getattr(args, "open_links", False)):
                for entry in plan.items:
                    if entry.status in {"auto_installable", "manual_link"} and entry.open_url:
                        ok, _ = open_in_browser(entry.open_url)
                        if ok:
                            opened_links.append(entry.open_url)

        if _use_json(args):
            payload = plan.to_dict()
            if action == "import":
                payload["updated_metadata_slugs"] = updated_meta
                payload["opened_links"] = opened_links
            _print_json(payload)
            return 0

        print(f"Mod Collection: {coll.title}")
        if coll.author:
            print(f"  Author:      {coll.author}")
        if coll.description:
            print(f"  Description: {coll.description}")
        if coll.tags:
            print(f"  Tags:        {', '.join(coll.tags)}")
        if coll.game_version:
            print(f"  Sims 4 Patch:{coll.game_version}")
        print(
            f"  Summary:     {len(plan.items)} total — {plan.installed_count} installed, "
            f"{plan.auto_installable_count} CurseForge, {plan.manual_link_count} creator link(s), "
            f"{plan.local_only_count} local-only"
        )
        for entry in plan.items:
            tag = entry.status.upper()
            print(f"  [{tag:16s}] {entry.item.name} ({entry.item.slug}) — {entry.detail}")
        if updated_meta:
            print(f"Applied curated metadata to {len(updated_meta)} installed mod(s): {', '.join(updated_meta)}")
        if opened_links:
            print(f"Opened {len(opened_links)} creator download link(s) in your browser.")
        return 0

    return 2


def _cmd_self_update(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    channel = getattr(args, "channel", None) or config.ui.update_channel
    info = check_for_app_update(
        paths,
        channel=channel,
        refresh=bool(getattr(args, "refresh", False)),
    )
    if _use_json(args):
        _print_json(info.to_dict())
        return 0 if info.error is None else 1

    if info.error:
        print(f"Self-update check ({info.channel}): {info.error}", file=sys.stderr)
        return 1

    cache_note = " (cached)" if info.from_cache else ""
    if info.update_available:
        print(
            f"Newer LlamaPkg release available on {info.channel} channel{cache_note}: "
            f"{info.current_version} -> {info.latest_version or info.tag_name}"
        )
        if info.release_url:
            print(f"  Release: {info.release_url}")
        print(
            "  Upgrade: pipx upgrade llamapkg  |  brew upgrade llamapkg  |  or download from GitHub Releases"
        )
    else:
        print(
            f"LlamaPkg {info.current_version} is up to date on the {info.channel} channel"
            f" (latest: {info.latest_version or info.tag_name or info.current_version}){cache_note}."
        )
    return 0


def _cmd_open(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    target = args.target
    if target == "mods":
        folder, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    elif target == "tray":
        folder = resolve_tray_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    elif target == "game":
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        folder = game_data_dir or (
            mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir
        )
    elif target == "saves":
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        gdir = game_data_dir or (
            mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir
        )
        folder = gdir / "saves"
    elif target == "staging":
        paths.ensure_dirs()
        folder = paths.staging_dir
    elif target == "config":
        paths.config_dir.mkdir(parents=True, exist_ok=True)
        folder = paths.config_dir
    else:
        raise ValueError(f"Unknown folder target: {target!r}")

    if args.print_only:
        if _use_json(args):
            _print_json({"target": target, "path": str(folder), "opened": False})
        else:
            print(folder)
        return 0

    ok, msg = open_in_file_manager(folder)
    if _use_json(args):
        _print_json({"target": target, "path": str(folder), "opened": ok, "message": msg})
    elif ok:
        print(msg)
    else:
        print(f"Error: {msg}", file=sys.stderr)
    return 0 if ok else 1


def _cmd_completion(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    print(generate_completion(args.shell), end="")
    return 0


def _cmd_tui(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    return launch_tui(
        paths=paths,
        config=config,
        explicit_mods_dir=_explicit_mods_dir(args),
    )


def _cmd_gui(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    if args.check_toolkits:
        probe = probe_gui_toolkits()
        preferred = args.toolkit or config.ui.toolkit
        resolved: str | None = None
        note: str | None = None
        try:
            resolved, note = resolve_gui_toolkit(preferred, probe=probe)
        except Exception as exc:
            note = str(exc)
        payload = {
            "preferred": preferred,
            "resolved": resolved,
            "note": note,
            "qt_available": probe.qt_available,
            "qt_binding": probe.qt_binding,
            "gtk4_available": probe.gtk4_available,
            "adwaita_available": probe.adwaita_available,
            "tui_available": True,
        }
        if _use_json(args):
            _print_json(payload)
        else:
            print(f"Preferred toolkit: {preferred}")
            print(f"  Qt6:  {probe.qt_binding or 'not installed'}")
            gtk_str = (
                "GTK4 + libadwaita"
                if (probe.gtk4_available and probe.adwaita_available)
                else ("GTK4" if probe.gtk4_available else "not installed")
            )
            print(f"  GTK4: {gtk_str}")
            print("  TUI:  curses (built-in)")
            print(f"  Result: {note}")
        return 0 if resolved is not None else 1

    return launch_gui(
        paths=paths,
        config=config,
        toolkit=args.toolkit,
        explicit_mods_dir=_explicit_mods_dir(args),
    )


def _cmd_remove(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    manager, _ = _make_manager(args, paths, config)
    results: list[dict[str, Any]] = []
    for slug in args.slugs:
        mod, unlinked = manager.remove(
            slug,
            keep_staged=args.keep_staged,
            permanent=getattr(args, "permanent", False),
        )
        trashed = not args.keep_staged and not getattr(args, "permanent", False)
        results.append(
            {
                "slug": mod.slug,
                "unlinked_files": unlinked,
                "kept_staged": bool(args.keep_staged),
                "trashed": trashed,
            }
        )
        if not _use_json(args):
            if args.keep_staged:
                extra = " (staged files kept)"
            elif getattr(args, "permanent", False):
                extra = " (permanently deleted)"
            else:
                extra = f" (moved to Trash; restore with `llamapkg trash restore {mod.slug}`)"
            print(f"Removed {mod.slug} ({unlinked} deployed file(s) removed){extra}")
    if _use_json(args):
        _print_json({"removed": results})
    return 0


def _cmd_list(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)
    enabled_filter: bool | None = None
    if args.enabled:
        enabled_filter = True
    elif args.disabled:
        enabled_filter = False
    cat_filter = args.category
    if cat_filter and cat_filter.lower() not in {"none", "uncategorized"}:
        cat_filter = normalize_slug(cat_filter)
    mods = db.list_mods(enabled=enabled_filter, provider=args.provider, category=cat_filter)
    needle = (getattr(args, "search", None) or "").strip().lower()
    if needle:
        mods = [
            m
            for m in mods
            if needle in m.slug.lower()
            or needle in m.name.lower()
            or any(needle in c.lower() for c in m.categories)
            or needle in m.source_provider.lower()
            or any(
                needle in f.rel_mods_path.lower() or needle in f.rel_stage_path.lower()
                for f in m.files
            )
        ]

    if _use_json(args):
        _print_json({"mods": [m.to_dict() for m in mods]})
        return 0

    if not mods:
        print("No mods installed.")
        return 0

    header = f"{'SLUG':22s} {'STATE':8s} {'CATEGORIES':16s} {'SOURCE':10s} {'VERSION':16s} {'FILES':>5s}"
    print(header)
    print("-" * len(header))
    for m in mods:
        state = "enabled" if m.enabled else "disabled"
        cat = ", ".join(m.categories) if m.categories else "-"
        cat_disp = cat if len(cat) <= 16 else (cat[:13] + "...")
        ver = m.version if len(m.version) <= 16 else (m.version[:13] + "...")
        print(
            f"{m.slug:22s} {state:8s} {cat_disp:16s} {m.source_provider:10s} "
            f"{ver:16s} {len(m.files):5d}"
        )
    return 0


def _cmd_info(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)
    mod = db.get_mod(args.slug)
    if mod is None:
        print(f"Error: mod {args.slug!r} is not installed.", file=sys.stderr)
        return 1

    if _use_json(args):
        _print_json(mod.to_dict())
        return 0

    print(f"Slug:     {mod.slug}")
    print(f"Name:     {mod.name}")
    print(f"Version:  {mod.version}")
    print(f"Categories: {', '.join(mod.categories) if mod.categories else '(uncategorized)'}")
    print(f"Status:   {'enabled' if mod.enabled else 'disabled'} (deploy_mode={mod.deploy_mode})")
    print(f"Source:   {mod.source_provider}" + (f" (id={mod.source_id}, file={mod.source_file_id})" if mod.source_id else ""))
    if mod.source_url:
        print(f"URL:      {mod.source_url}")
    if mod.source_meta:
        if mod.source_meta.get("file_pattern"):
            print(f"Pattern:  {mod.source_meta['file_pattern']}")
        if mod.source_meta.get("download_url"):
            print(f"Download: {mod.source_meta['download_url']}")
        if mod.source_meta.get("manifest_url"):
            print(f"Manifest: {mod.source_meta['manifest_url']}")
        if mod.source_meta.get("feed_url"):
            print(f"Feed URL: {mod.source_meta['feed_url']}")
        if mod.source_meta.get("post_filter"):
            print(f"Filter:   {mod.source_meta['post_filter']}")
        if mod.source_meta.get("campaign_id"):
            print(f"Campaign: {mod.source_meta['campaign_id']}")
        if mod.source_meta.get("page_title"):
            print(f"PageTitle:{mod.source_meta['page_title']}")
        if mod.source_meta.get("page_updated_at"):
            print(f"PageUpd:  {mod.source_meta['page_updated_at']}")
        if mod.source_meta.get("thumbnail_url"):
            print(f"ThumbURL: {mod.source_meta['thumbnail_url']}")
    if mod.alt_links:
        print(f"AltLinks ({len(mod.alt_links)}):")
        for idx, al in enumerate(mod.alt_links, 1):
            print(f"  {idx}. [{al.get('provider', 'web')}] {al.get('label', 'Link')}: {al.get('url', '')}")
    print(f"Staging:  {paths.staging_dir / mod.staging_path}")
    print(f"Updated:  {mod.updated_at}")
    if mod.game_version:
        print(f"GameVer:  {mod.game_version}")
    if mod.requires:
        missing, disabled = db.check_dependency_issues(mod.slug)
        miss_set, dis_set = set(missing), set(disabled)
        tags = []
        for req in mod.requires:
            if req in miss_set:
                tags.append(f"{req} [MISSING]")
            elif req in dis_set:
                tags.append(f"{req} [DISABLED]")
            else:
                tags.append(f"{req} [OK]")
        print(f"Requires: {', '.join(tags)}")
    dependents = [d.slug for d in db.get_dependents(mod.slug)]
    if dependents:
        print(f"Required by: {', '.join(dependents)}")
    if mod.notes:
        print(f"Notes:    {mod.notes}")
    print(f"Files ({len(mod.files)}):")
    for mf in mod.files:
        print(f"  - [{mf.file_type:9s}] {mf.rel_mods_path} ({_format_size(mf.size_bytes)})")
    return 0


def _cmd_doctor(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, game_data_dir, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    fix_all = bool(getattr(args, "fix", False))
    report = run_doctor(
        mods_dir=mods_dir,
        db=db,
        paths=paths,
        game_data_dir=game_data_dir,
        fix_cache=fix_all or bool(args.fix_cache),
        fix_resource_cfg=fix_all or bool(args.fix_resource_cfg),
        fix_empty_dirs=fix_all or bool(args.fix_empty_dirs),
        fix_options_ini=fix_all or bool(getattr(args, "fix_options", False)),
    )
    if _use_json(args):
        _print_json(report.to_dict())
        return 1 if report.error_count > 0 else 0

    print(f"LlamaPkg Doctor — {report.mods_dir}")
    for finding in report.findings:
        tag = finding.severity.upper()
        print(f"  [{tag:5s}] {finding.title}")
        if finding.detail and finding.severity != "ok":
            print(f"          {finding.detail}")
        if finding.hint:
            print(f"          hint: {finding.hint}")
    print(
        f"Summary: {report.ok_count} ok, {report.warning_count} warning(s), {report.error_count} error(s)"
    )
    return 1 if report.error_count > 0 else 0


def _cmd_conflicts(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    report = scan_package_conflicts(
        mods_dir=mods_dir,
        db=db,
        include_metadata=args.include_metadata,
        include_internal=args.include_internal,
        filter_slugs=args.slugs or None,
        sample_limit=50 if args.verbose else 10,
    )

    if _use_json(args):
        _print_json(report.to_dict())
        return 1 if (report.high_severity_count > 0 or report.corrupt_packages) else 0

    print(f"LlamaPkg DBPF Conflicts — {report.mods_dir}")
    print(
        f"  Scanned: {report.scanned_packages} .package file(s), "
        f"{report.total_resources_indexed} resource(s) indexed"
    )

    if not report.conflicts and not report.corrupt_packages:
        print("  [OK] No cross-mod DBPF resource conflicts detected.")
        return 0

    for pair in report.conflicts:
        tag = "RES " if pair.resolved_by_priority else ("HIGH" if pair.severity == "high" else "MED ")
        owner_a = f" [{pair.owner_a}, P{pair.priority_a}]" if pair.owner_a else f" [unmanaged, P{pair.priority_a}]"
        owner_b = f" [{pair.owner_b}, P{pair.priority_b}]" if pair.owner_b else f" [unmanaged, P{pair.priority_b}]"
        breakdown = ", ".join(f"{cnt}x {tname}" for tname, cnt in pair.type_breakdown.items())
        print(f"  [{tag}] {pair.file_a}{owner_a}  <->  {pair.file_b}{owner_b}")
        print(f"         {pair.shared_count} shared resource(s): {breakdown}")
        if pair.resolution_reason:
            print(f"         load order: {pair.resolution_reason}")
        if args.verbose:
            for rk in pair.sample_resources:
                print(f"           - {rk.tgi} ({rk.type_name})")
            if pair.shared_count > len(pair.sample_resources):
                extra = pair.shared_count - len(pair.sample_resources)
                print(f"           ... (+{extra} more)")

    if report.corrupt_packages:
        print(f"Corrupt or non-DBPF .package file(s) ({len(report.corrupt_packages)}):")
        for cp in report.corrupt_packages:
            owner_tag = f" [{cp.owner}]" if cp.owner else " [unmanaged]"
            print(f"  [ERR ] {cp.rel_path}{owner_tag}: {cp.error}")

    print(
        f"Summary: {len(report.conflicts)} conflict pair(s) "
        f"({report.high_severity_count} high, {report.medium_severity_count} medium; "
        f"{report.resolved_count} resolved by priority, {report.unresolved_count} unresolved), "
        f"{len(report.corrupt_packages)} corrupt .package file(s)"
    )
    if report.unresolved_count > 0:
        print(
            "Tip: resolve a conflict with `llamapkg priority resolve <winner_slug> <loser_slug>` "
            "or `llamapkg priority set <slug> 600`."
        )
    if report.conflicts and not args.verbose:
        print("Tip: pass --verbose to print exact conflicting TGI resource IDs.")
    return 1 if (report.high_severity_count > 0 or report.corrupt_packages) else 0


def _cmd_priority(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    action = args.priority_action

    if action == "list":
        entries = list_priority_rules(db, include_default=bool(args.all))
        synced = is_resource_cfg_priority_synced(mods_dir, db)
        if _use_json(args):
            _print_json(
                {
                    "mods_dir": str(mods_dir),
                    "resource_cfg_synced": synced,
                    "default_priority": DEFAULT_LOAD_PRIORITY,
                    "rules": [e.to_dict() for e in entries],
                }
            )
            return 0
        print(f"LlamaPkg Load-Order Priorities — {mods_dir}")
        print(f"  Resource.cfg sync: {'OK' if synced else 'OUT OF SYNC (run llamapkg priority sync)'}")
        if not entries:
            print(
                f"  All mods use Sims 4 default Priority {DEFAULT_LOAD_PRIORITY}. "
                "Use `llamapkg priority set <slug> 600` or `llamapkg priority resolve <winner> <loser>`."
            )
            return 0
        for e in entries:
            st = "ON " if e.enabled else "OFF"
            active = "active" if e.is_active_in_resource_cfg else ("default" if e.is_default else "inactive")
            print(
                f"  P{e.priority:<4d} [{st}] {e.slug:24.24s} ({len(e.package_files)} .package) [{active}]"
            )
        return 0

    if action == "set":
        mod, sync = set_mod_priority(args.slug, args.priority, db=db, mods_dir=mods_dir)
        if _use_json(args):
            _print_json({"mod": mod.to_dict(), "sync": sync.to_dict()})
            return 0
        print(
            f"Set load priority for {mod.slug} -> Priority {mod.load_priority} "
            f"(higher overrides lower; Resource.cfg {'updated' if sync.changed else 'already synced'})."
        )
        return 0

    if action == "reset":
        if args.all:
            reset_slugs: list[str] = []
            for mod in db.list_mods():
                if mod.load_priority != DEFAULT_LOAD_PRIORITY:
                    db.set_load_priority(mod.slug, DEFAULT_LOAD_PRIORITY)
                    reset_slugs.append(mod.slug)
            sync = sync_resource_cfg_priorities(mods_dir, db)
            if _use_json(args):
                _print_json({"reset_slugs": reset_slugs, "sync": sync.to_dict()})
                return 0
            print(f"Reset {len(reset_slugs)} mod(s) back to default Priority {DEFAULT_LOAD_PRIORITY}.")
            return 0
        if not args.slug:
            raise ValueError("Provide a mod slug or pass --all to reset all load priorities.")
        mod, sync = reset_mod_priority(args.slug, db=db, mods_dir=mods_dir)
        if _use_json(args):
            _print_json({"mod": mod.to_dict(), "sync": sync.to_dict()})
            return 0
        print(f"Reset load priority for {mod.slug} -> default Priority {mod.load_priority}.")
        return 0

    if action == "resolve":
        res = resolve_conflict_priority(args.winner, args.loser, db=db, mods_dir=mods_dir)
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        print(
            f"Resolved conflict: {res.winner_slug} (Priority {res.winner_priority}) "
            f"now overrides {res.loser_slug} (Priority {res.loser_priority})."
        )
        print(f"  Synced: {res.sync.resource_cfg_path}")
        return 0

    if action == "sync":
        sync = sync_resource_cfg_priorities(mods_dir, db, create_if_missing=True)
        if _use_json(args):
            _print_json(sync.to_dict())
            return 0
        print(
            f"Synced {len(sync.active_rules)} active priority rule(s) to {sync.resource_cfg_path} "
            f"({'updated' if sync.changed else 'no changes'})."
        )
        return 0

    return 2


def _cmd_bundle(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    action = args.bundle_action

    if action == "list":
        bundles = list_cc_bundles(paths)
        if _use_json(args):
            _print_json({"bundles": [b.to_dict() for b in bundles]})
            return 0
        if not bundles:
            print(
                "No reversible CC bundles created yet. "
                "Merge pure-.package CC mods with `llamapkg bundle create <name> <mod1> <mod2> ...`."
            )
            return 0
        print(f"Reversible CC Bundles ({len(bundles)}):")
        for b in bundles:
            mod = db.get_mod(b.bundle_slug)
            st = ("ON " if mod.enabled else "OFF") if mod else "???"
            print(
                f"  [{st}] {b.bundle_slug:22.22s} | {len(b.member_slugs):3d} mod(s) "
                f"({b.source_package_count} .package, {b.resource_count} res, "
                f"{_format_size(b.merged_size_bytes)}) — {b.name}"
            )
        return 0

    if action == "show":
        bm = load_cc_bundle(paths, args.bundle)
        if _use_json(args):
            _print_json(bm.to_dict())
            return 0
        print(f"CC Bundle: {bm.name} ({bm.bundle_slug})")
        print(f"  Members ({len(bm.member_slugs)}): {', '.join(bm.member_slugs)}")
        print(
            f"  Merged: {bm.source_package_count} .package -> 1 .package "
            f"({bm.resource_count} resources, {bm.overridden_resource_count} overridden)"
        )
        print(
            f"  Size: {_format_size(bm.merged_size_bytes)} "
            f"(source total: {_format_size(bm.source_total_bytes)})"
        )
        return 0

    if action == "create":
        slugs = list(args.slugs or [])
        if args.all_category:
            wanted = set(parse_categories(args.all_category))
            for m in list_bundle_eligible_mods(db, paths):
                if any(c in wanted for c in m.categories):
                    slugs.append(m.slug)
        res = create_cc_bundle(
            args.name,
            slugs,
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            categories=args.category,
            replace=bool(args.replace),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        bm = res.manifest
        print(
            f"Created reversible CC bundle '{bm.name}' ({bm.bundle_slug}): "
            f"merged {len(bm.member_slugs)} mod(s) ({bm.source_package_count} .package -> 1 .package, "
            f"{bm.resource_count} resources, {_format_size(bm.merged_size_bytes)})."
        )
        print(
            f"  Disabled {len(res.disabled_members)} individual member mod(s) in Mods/ "
            "(all original staged files preserved — run `llamapkg bundle unmerge "
            f"{bm.bundle_slug}` anytime to restore)."
        )
        return 0

    if action == "rebuild":
        res = rebuild_cc_bundle(
            args.bundle,
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        bm = res.manifest
        print(
            f"Rebuilt CC bundle '{bm.name}' ({bm.bundle_slug}): "
            f"{bm.source_package_count} .package, {bm.resource_count} resources, "
            f"{_format_size(bm.merged_size_bytes)}."
        )
        return 0

    if action == "unmerge":
        res = unmerge_cc_bundle(
            args.bundle,
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        print(
            f"Unmerged CC bundle '{res.bundle_slug}': restored {len(res.restored_enabled_members)} "
            f"enabled mod(s) in Mods/"
            + (
                f", kept {len(res.kept_disabled_members)} disabled"
                if res.kept_disabled_members
                else ""
            )
            + "."
        )
        return 0

    return 2


def _cmd_api_check(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    if args.provider == "virustotal":
        from llamapkg.security import test_virustotal_api

        diag = test_virustotal_api(config.security)
    elif args.provider == "compat":
        from llamapkg.compat import test_compat_feeds

        diag = test_compat_feeds(config.compat)
    else:
        registry = build_default_registry()
        provider = registry.create(args.provider, config)
        if args.url:
            if isinstance(provider, WebProvider):
                diag = provider.probe_url(args.url)
            else:
                diag = WebProvider(config.web).probe_url(args.url)
        else:
            diag = provider.check_api()
    if _use_json(args):
        _print_json(diag.to_dict())
    else:
        _print_api_diagnostic(diag)
    return 0 if diag.ok else 1


def _cmd_search(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    registry = build_default_registry()
    provider = registry.create(args.provider, config)
    mods = provider.search(args.query, limit=args.limit)
    if _use_json(args):
        _print_json({"provider": provider.name, "results": [m.to_dict() for m in mods]})
        return 0

    if not mods:
        print(f"No results on {provider.name} for {args.query!r}.")
        return 0

    for m in mods:
        authors = ", ".join(m.authors) if m.authors else "unknown"
        dist_note = "" if m.allow_distribution else " [manual download only]"
        print(f"[{m.mod_id}] {m.name} by {authors}{dist_note}")
        if m.summary:
            summary = m.summary if len(m.summary) <= 100 else (m.summary[:97] + "...")
            print(f"    {summary}")
        if m.website_url:
            print(f"    {m.website_url}")
    return 0


def _handoff_manual_download(
    *,
    downloads_dir: Path,
    file_page_url: str | None,
    target_file: Any,
    open_browser: bool,
    no_wait: bool,
    wait_timeout: float,
    quiet: bool,
) -> tuple[DownloadMatch | None, bool]:
    """Check `downloads_dir` and optionally open browser + wait for a hash-verified download.

    Returns `(match, browser_opened)`.
    """
    existing = find_matching_download(downloads_dir, target_file)
    if existing is not None:
        return existing, False

    if not open_browser:
        return None, False

    opened = False
    if file_page_url:
        opened, msg = open_in_browser(file_page_url)
        if not quiet:
            print(f"  [handoff] {msg}")
    elif not quiet:
        print("  [handoff] No official download page URL available for browser launch.")

    if no_wait:
        return None, opened

    if not quiet:
        expected_name = target_file.file_name or target_file.display_name or target_file.file_id
        hash_note = (
            f"sha1={target_file.sha1[:10]}..."
            if target_file.sha1
            else (f"md5={target_file.md5[:10]}..." if target_file.md5 else "filename")
        )
        print(
            f"  [handoff] Waiting up to {int(wait_timeout)}s for {expected_name} "
            f"in {downloads_dir} ({hash_note}) — press Ctrl+C to cancel..."
        )
    match = wait_for_matching_download(
        downloads_dir,
        target_file,
        timeout_seconds=wait_timeout,
    )
    return match, opened


def _handoff_patreon_download(
    *,
    downloads_dir: Path,
    page_url: str | None,
    file_pattern: str,
    exclude_sha256: str | None,
    open_browser: bool,
    no_wait: bool,
    wait_timeout: float,
    quiet: bool,
) -> tuple[DownloadMatch | None, bool]:
    """Check `downloads_dir` by pattern + new SHA-256 and optionally open Patreon in browser."""
    existing = find_matching_pattern_download(
        downloads_dir,
        file_pattern,
        exclude_sha256=exclude_sha256,
    )
    if existing is not None:
        return existing, False

    if not open_browser:
        return None, False

    opened = False
    if page_url:
        opened, msg = open_in_browser(page_url)
        if not quiet:
            print(f"  [handoff] {msg}")
    elif not quiet:
        print("  [handoff] No Patreon URL recorded for browser launch.")

    if no_wait:
        return None, opened

    if not quiet:
        print(
            f"  [handoff] Waiting up to {int(wait_timeout)}s for a new file matching "
            f"{file_pattern!r} in {downloads_dir} — press Ctrl+C to cancel..."
        )
    match = wait_for_matching_pattern_download(
        downloads_dir,
        file_pattern,
        exclude_sha256=exclude_sha256,
        timeout_seconds=wait_timeout,
    )
    return match, opened


def _cmd_install(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    registry = build_default_registry()
    provider_name = args.provider
    if provider_name == "curseforge" and args.mod_id.lower().startswith(("http://", "https://")):
        provider_name = "web"
    provider = registry.create(provider_name, config)
    manager, _ = _make_manager(args, paths, config)
    paths.ensure_dirs()

    browser_dl_dir = resolve_browser_downloads_dir(
        config,
        explicit=Path(args.downloads_dir) if args.downloads_dir else None,
    )

    verified_by: str | None = None
    extra_meta: dict[str, Any] = {}
    try:
        if isinstance(provider, WebProvider):
            target = parse_web_url(args.mod_id)
            if not target.is_direct_download:
                # Trigger clean browser handoff for custom webpage URLs.
                provider.download_file(args.mod_id, file_id=args.file_id, dest_dir=paths.downloads_dir)
            dl, validators = provider.download_direct_url(
                target.url,
                dest_dir=paths.downloads_dir / provider.name / normalize_slug(target.host),
                fallback_slug=args.name,
            )
            extra_meta = {
                "host": target.host,
                "download_url": target.url,
                "file_pattern": derive_file_pattern(
                    dl.archive_path.name,
                    normalize_slug(args.name or dl.mod.slug),
                ),
                "archive_name": dl.archive_path.name,
                **validators,
            }
        else:
            dl = provider.download_file(
                args.mod_id,
                file_id=args.file_id,
                dest_dir=paths.downloads_dir / provider.name / str(args.mod_id),
            )
        archive_path = dl.archive_path
        remote_mod = dl.mod
        remote_file = dl.file
        download_payload: dict[str, Any] = dl.to_dict()
    except ManualDownloadRequiredError as exc:
        if provider.name in {"patreon", "web"}:
            pattern = args.file_pattern or (exc.file.file_name or f"*{args.name or exc.mod.slug}*")
            match, opened = _handoff_patreon_download(
                downloads_dir=browser_dl_dir,
                page_url=exc.file_page_url,
                file_pattern=pattern,
                exclude_sha256=None,
                open_browser=args.open,
                no_wait=args.no_wait,
                wait_timeout=args.wait_timeout,
                quiet=_use_json(args),
            )
            if match is not None and provider.name == "web":
                target = parse_web_url(exc.file_page_url or args.mod_id)
                extra_meta = {
                    "host": target.host,
                    "file_pattern": args.file_pattern
                    or derive_file_pattern(match.path.name, normalize_slug(args.name or match.path.stem)),
                    "archive_name": match.path.name,
                }
        else:
            match, opened = _handoff_manual_download(
                downloads_dir=browser_dl_dir,
                file_page_url=exc.file_page_url,
                target_file=exc.file,
                open_browser=args.open,
                no_wait=args.no_wait,
                wait_timeout=args.wait_timeout,
                quiet=_use_json(args),
            )
        if match is None:
            result_payload = {
                "status": "browser-opened" if (args.open and args.no_wait) else "manual-download-required",
                "mod": exc.mod.to_dict(),
                "file": exc.file.to_dict(),
                "file_page_url": exc.file_page_url,
                "downloads_dir": str(browser_dl_dir),
                "browser_opened": opened,
            }
            if _use_json(args):
                _print_json(result_payload)
            else:
                if args.open and args.no_wait:
                    print(
                        f"Opened official page for {exc.mod.name}. Once downloaded to {browser_dl_dir}, "
                        f"run `llamapkg install {exc.mod.mod_id} --open` or `llamapkg add <archive> ...`."
                    )
                elif args.open:
                    print(
                        f"Timed out waiting for {exc.file.file_name or exc.file.file_id} in {browser_dl_dir}. "
                        f"Download it from {exc.file_page_url} and re-run `llamapkg install {exc.mod.mod_id}`.",
                        file=sys.stderr,
                    )
                else:
                    print(f"Manual download required for {exc.mod.name}.", file=sys.stderr)
                    if exc.file_page_url:
                        print(f"  Official page: {exc.file_page_url}", file=sys.stderr)
                    print(
                        f"  Hint: run `llamapkg install {exc.mod.mod_id} --open` for one-command browser handoff.",
                        file=sys.stderr,
                    )
            return 0 if (args.open and args.no_wait) else 1

        archive_path = match.path
        remote_mod = exc.mod
        remote_file = exc.file
        verified_by = match.verified_by
        download_payload = {
            "source": "browser-downloads",
            "match": match.to_dict(),
            "mod": remote_mod.to_dict(),
            "file": remote_file.to_dict(),
        }

    inferred_ver = infer_version_from_filename(archive_path.name) if provider.name in {"web", "patreon"} else None
    resolved_categories = parse_categories(args.category) if args.category else None
    if not resolved_categories and remote_mod.categories:
        inferred = _infer_curseforge_categories(remote_mod.categories)
        if inferred:
            resolved_categories = inferred

    report = manager.add(
        archive_path,
        slug=args.name or (normalize_slug(archive_path.stem) if provider.name == "web" and verified_by else remote_mod.slug),
        display_name=args.name or (archive_path.stem if provider.name == "web" and verified_by else remote_mod.name),
        version=inferred_ver or remote_file.display_name or remote_file.file_name or remote_file.file_id or provider.name,
        enabled=not args.disabled,
        flat=args.flat,
        force=args.force,
        replace=args.replace,
        source_provider=provider.name,
        source_id=remote_mod.mod_id,
        source_file_id=remote_file.file_id or None,
        source_url=remote_mod.website_url,
        source_meta=extra_meta,
        categories=resolved_categories,
    )
    if _use_json(args):
        _print_json({"download": download_payload, "install": report.to_dict()})
        return 0

    mod = report.mod
    via_note = f" via {archive_path.name} (verified by {verified_by})" if verified_by else ""
    print(
        f"Installed {mod.slug} ({mod.version}) from {provider.name} "
        f"[id={mod.source_id}, file={mod.source_file_id}]{via_note}"
    )
    for orig, deployed in report.hoisted_scripts:
        print(f"  [depth<=1] hoisted {orig} -> {deployed}")
    for warn in report.warnings:
        print(f"  [warn] {warn}")
    return 0


def _cmd_update(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    registry = build_default_registry()
    db = Database(paths.db_file)
    registered = set(registry.available())

    if args.slugs:
        targets = []
        for slug in args.slugs:
            mod = db.get_mod(slug)
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            targets.append(mod)
    else:
        check_alt_flag = bool(getattr(args, "check_alt", False))
        targets = [
            m
            for m in db.list_mods()
            if m.source_provider in registered or (check_alt_flag and bool(m.alt_links))
        ]

    if not targets:
        if _use_json(args):
            _print_json({"updates": []})
        else:
            print("No remote-tracked mods installed to check for updates.")
        return 0

    manager: ModManager | None = None
    if not args.check_only:
        manager, _ = _make_manager(args, paths, config)

    browser_dl_dir = resolve_browser_downloads_dir(
        config,
        explicit=Path(args.downloads_dir) if args.downloads_dir else None,
    )

    check_alt_flag = bool(getattr(args, "check_alt", False))
    output_items: list[dict[str, Any]] = []
    for mod in targets:
        if mod.source_provider not in registered:
            alt_checks: list[dict[str, Any]] = []
            if check_alt_flag and mod.alt_links:
                from llamapkg.alt_links import check_alt_links_for_updates

                alt_checks = check_alt_links_for_updates(mod, config)
            hotfixes = [a for a in alt_checks if a.get("update_available")]
            item: dict[str, Any] = {
                "slug": mod.slug,
                "provider": mod.source_provider,
                "status": "alt-update" if hotfixes else "skipped",
                "note": (
                    f"Alternate link update available: {hotfixes[0]['label']} ({hotfixes[0]['url']})"
                    if hotfixes
                    else "Local or unregistered provider; cannot auto-check."
                ),
            }
            if alt_checks:
                item["alt_link_checks"] = alt_checks
            output_items.append(item)
            if not _use_json(args):
                if hotfixes:
                    for hf in hotfixes:
                        print(
                            f"  [alt-upd] {mod.slug}: {hf['label']} ({hf['provider']}) — {hf['message']}"
                        )
                        print(f"            page: {hf['url']}")
                else:
                    print(f"  [skip]   {mod.slug}: {item['note']}")
            continue

        provider = registry.create(mod.source_provider, config)
        check = provider.check_update(mod)
        if getattr(args, "changelog", False) and check.update_available and not check.changelog:
            latest_fid = check.latest_file.file_id if check.latest_file else None
            try:
                check.changelog = provider.fetch_changelog(mod, file_id=latest_fid)
            except Exception:
                check.changelog = None
        entry: dict[str, Any] = check.to_dict()
        entry["applied"] = False
        if check_alt_flag and mod.alt_links:
            from llamapkg.alt_links import check_alt_links_for_updates

            alt_checks = check_alt_links_for_updates(mod, config)
            entry["alt_link_checks"] = alt_checks
            if not _use_json(args):
                for hf in alt_checks:
                    if hf.get("update_available"):
                        print(
                            f"  [alt-upd] {mod.slug} ({hf['label']}): {hf['message']} -> {hf['url']}"
                        )

        is_patreon = mod.source_provider == "patreon"
        is_itch = mod.source_provider == "itch"
        is_web = mod.source_provider == "web"
        is_patreon_bookmark = (
            is_patreon
            and not check.update_available
            and not mod.source_meta.get("feed_url")
            and not (mod.source_meta.get("campaign_id") and config.patreon.access_token)
        )
        is_itch_bookmark = is_itch and not check.update_available and check.latest_file is None
        is_web_bookmark = (
            is_web
            and not check.update_available
            and not mod.source_meta.get("download_url")
            and not mod.source_meta.get("feed_url")
            and not mod.source_meta.get("manifest_url")
        )
        is_bookmark = is_patreon_bookmark or is_itch_bookmark or is_web_bookmark

        if not check.update_available and not (is_bookmark and not args.check_only):
            entry["status"] = "bookmark" if is_bookmark else "up-to-date"
            if not _use_json(args):
                if is_bookmark:
                    label_src = "Patreon" if is_patreon else ("itch.io" if is_itch else "Website")
                    print(f"  [manual] {mod.slug}: {label_src} bookmark ({mod.version})")
                    if check.manual_download_url:
                        print(f"           page: {check.manual_download_url}")
                    if check.note:
                        print(f"           {check.note}")
                else:
                    print(f"  [ok]     {mod.slug}: up to date ({mod.version})")
        elif args.check_only:
            entry["status"] = "update-available"
            latest_label = check.latest_file.display_name if check.latest_file else "newer"
            if not _use_json(args):
                tag = "[manual]" if check.requires_manual_download else "[update]"
                print(f"  {tag:8s} {mod.slug}: {mod.version} -> {latest_label}")
                if check.manual_download_url and check.requires_manual_download:
                    print(f"           page: {check.manual_download_url}")
                if check.note:
                    print(f"           {check.note}")
                if check.changelog:
                    cl_lines = check.changelog.splitlines()
                    max_lines = len(cl_lines) if getattr(args, "changelog", False) else 8
                    print("           changelog:")
                    for ln in cl_lines[:max_lines]:
                        print(f"             {ln}")
                    if len(cl_lines) > max_lines:
                        print(
                            f"             ... ({len(cl_lines) - max_lines} more line(s); pass --changelog for full notes)"
                        )
        elif is_patreon or is_itch or is_web:
            if getattr(args, "changelog", False) and check.changelog and not _use_json(args):
                print(f"  [notes]  {mod.slug} changelog:")
                for ln in check.changelog.splitlines():
                    print(f"             {ln}")
            if manager is None:
                raise RuntimeError("Mod manager is required to apply updates.")
            paths.ensure_dirs()
            direct_dl_url = (
                check.latest_file.download_url
                if (is_web and check.update_available and check.latest_file and check.latest_file.download_url)
                else None
            )
            archive_path: Path | None = None
            verified_by: str | None = None
            extra_validators: dict[str, str] = {}

            if is_itch and check.update_available and check.latest_file and not check.requires_manual_download:
                from llamapkg.providers.base import RemoteMod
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
                            check.latest_file,
                            paths.downloads_dir / provider.name / mod.slug,
                        )
                        archive_path = dl.archive_path
                    except ManualDownloadRequiredError as exc:
                        check.requires_manual_download = True
                        check.manual_download_url = exc.file_page_url or check.manual_download_url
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
                        dest_dir=paths.downloads_dir / provider.name / mod.slug,
                        page_url=check.manual_download_url or mod.source_url,
                        expected_sha256=expected_sha256,
                        fallback_slug=mod.slug,
                    )
                    archive_path = dl.archive_path
                except ManualDownloadRequiredError as exc:
                    check.requires_manual_download = True
                    check.manual_download_url = exc.file_page_url or check.manual_download_url

            if archive_path is None:
                file_pattern = (
                    (mod.source_meta or {}).get("file_pattern")
                    or (check.latest_file.file_name if check.latest_file else None)
                    or f"*{mod.slug}*"
                )
                match, opened = _handoff_patreon_download(
                    downloads_dir=browser_dl_dir,
                    page_url=check.manual_download_url or mod.source_url,
                    file_pattern=str(file_pattern),
                    exclude_sha256=mod.archive_sha256,
                    open_browser=args.open,
                    no_wait=args.no_wait,
                    wait_timeout=args.wait_timeout,
                    quiet=_use_json(args),
                )
                if match is None:
                    entry["browser_opened"] = opened
                    entry["status"] = (
                        "browser-opened"
                        if (args.open and args.no_wait)
                        else ("manual-required" if check.update_available else "bookmark")
                    )
                    if not _use_json(args):
                        src_label = "Patreon" if is_patreon else ("itch.io" if is_itch else "website")
                        if args.open and args.no_wait:
                            print(
                                f"  [opened] {mod.slug}: opened {src_label} page "
                                "(run `llamapkg import-downloads` once saved)"
                            )
                        elif args.open:
                            print(
                                f"  [timeout] {mod.slug}: no new archive matching {file_pattern!r} "
                                f"found in {browser_dl_dir}"
                            )
                        else:
                            label = (
                                f"{mod.version} -> {check.latest_file.display_name}"
                                if (check.update_available and check.latest_file)
                                else f"{src_label.capitalize()} bookmark ({mod.version})"
                            )
                            print(f"  [manual] {mod.slug}: {label}")
                            if check.manual_download_url:
                                print(f"           page: {check.manual_download_url}")
                            print(
                                f"           hint: run `llamapkg update {mod.slug} --open` "
                                f"to open {src_label} and watch ~/Downloads"
                            )
                    output_items.append(entry)
                    continue

                archive_path = match.path
                verified_by = match.verified_by
                entry["download_match"] = match.to_dict()

            new_version = (
                (
                    check.latest_file.display_name
                    if (
                        is_web
                        and mod.source_meta.get("manifest_url")
                        and check.latest_file
                        and check.latest_file.display_name
                    )
                    else None
                )
                or infer_version_from_filename(archive_path.name)
                or (
                    check.latest_file.display_name
                    if (check.update_available and check.latest_file and check.latest_file.display_name)
                    else archive_path.stem
                )
            )
            new_file_id = (
                check.latest_file.file_id
                if (check.latest_file and check.latest_file.file_id)
                else mod.source_file_id
            )
            updated_meta = dict(mod.source_meta or {})
            updated_meta["archive_name"] = archive_path.name
            updated_meta.update(extra_validators)
            if is_web and check.latest_file and check.latest_file.file_date and mod.source_url:
                if parse_web_url(mod.source_url).site_kind in {"mts", "tsr"}:
                    updated_meta["page_updated_at"] = check.latest_file.file_date
            manager.add(
                archive_path,
                slug=mod.slug,
                display_name=mod.name,
                version=new_version,
                enabled=mod.enabled,
                force=args.force,
                replace=True,
                source_provider=provider.name,
                source_id=mod.source_id,
                source_file_id=new_file_id,
                source_url=mod.source_url,
                source_meta=updated_meta,
            )
            entry["status"] = "updated-from-downloads" if verified_by else "updated"
            entry["applied"] = True
            if not _use_json(args):
                via = f" ({archive_path.name}, {verified_by})" if verified_by else f" ({archive_path.name})"
                print(f"  [updated] {mod.slug}: {mod.version} -> {new_version}{via}")
        else:
            if manager is None or check.latest_file is None:
                raise RuntimeError("Mod manager and latest file metadata are required to apply updates.")
            if getattr(args, "changelog", False) and check.changelog and not _use_json(args):
                print(f"  [notes]  {mod.slug} changelog:")
                for ln in check.changelog.splitlines():
                    print(f"             {ln}")
            paths.ensure_dirs()
            archive_path: Path | None = None
            remote_name = mod.name
            remote_url = mod.source_url
            verified_by: str | None = None

            if not check.requires_manual_download:
                try:
                    dl = provider.download_file(
                        check.source_id,
                        file_id=check.latest_file.file_id,
                        dest_dir=paths.downloads_dir / provider.name / check.source_id,
                    )
                    archive_path = dl.archive_path
                    remote_name = dl.mod.name
                    remote_url = dl.mod.website_url
                except ManualDownloadRequiredError as exc:
                    check.requires_manual_download = True
                    check.manual_download_url = exc.file_page_url or check.manual_download_url

            if archive_path is None:
                match, opened = _handoff_manual_download(
                    downloads_dir=browser_dl_dir,
                    file_page_url=check.manual_download_url,
                    target_file=check.latest_file,
                    open_browser=args.open,
                    no_wait=args.no_wait,
                    wait_timeout=args.wait_timeout,
                    quiet=_use_json(args),
                )
                if match is not None:
                    archive_path = match.path
                    verified_by = match.verified_by
                    entry["download_match"] = match.to_dict()
                else:
                    entry["browser_opened"] = opened
                    entry["status"] = (
                        "browser-opened" if (args.open and args.no_wait) else "manual-required"
                    )
                    if not _use_json(args):
                        latest_label = check.latest_file.display_name or check.latest_file.file_id
                        if args.open and args.no_wait:
                            print(
                                f"  [opened] {mod.slug}: opened page for {latest_label} "
                                f"(run `llamapkg import-downloads` once saved)"
                            )
                        elif args.open:
                            print(
                                f"  [timeout] {mod.slug}: did not detect {check.latest_file.file_name} "
                                f"in {browser_dl_dir}"
                            )
                        else:
                            print(f"  [manual] {mod.slug}: {mod.version} -> {latest_label}")
                            if check.manual_download_url:
                                print(f"           page: {check.manual_download_url}")
                            print(
                                f"           hint: run `llamapkg update {mod.slug} --open` "
                                "for browser handoff"
                            )
                    output_items.append(entry)
                    continue

            manager.add(
                archive_path,
                slug=mod.slug,
                display_name=remote_name,
                version=(
                    check.latest_file.display_name
                    or check.latest_file.file_name
                    or check.latest_file.file_id
                ),
                enabled=mod.enabled,
                force=args.force,
                replace=True,
                source_provider=provider.name,
                source_id=check.source_id,
                source_file_id=check.latest_file.file_id,
                source_url=remote_url,
            )
            entry["status"] = "updated-from-downloads" if verified_by else "updated"
            entry["applied"] = True
            if not _use_json(args):
                via = f" (from Downloads, verified by {verified_by})" if verified_by else ""
                print(
                    f"  [updated] {mod.slug}: {mod.version} -> "
                    f"{check.latest_file.display_name}{via}"
                )

        output_items.append(entry)

    if getattr(args, "notify", False):
        avail = [u for u in output_items if u.get("update_available")]
        notify_parts: list[str] = []
        if avail:
            names = ", ".join(str(u.get("slug")) for u in avail[:5])
            more = f" (+{len(avail) - 5} more)" if len(avail) > 5 else ""
            notify_parts.append(f"{len(avail)} mod update(s) available: {names}{more}.")
        try:
            from llamapkg.gameversion import check_game_version

            _, gdir, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
            gv = check_game_version(paths, gdir, db=db)
            if gv.updated_since_last_seen and gv.current_version:
                notify_parts.append(
                    f"New Sims 4 patch detected ({gv.last_seen_version} -> {gv.current_version})!"
                )
        except Exception:
            pass
        if notify_parts:
            send_desktop_notification(
                "LlamaPkg — Sims 4 Updates Available",
                " ".join(notify_parts),
                urgency="normal",
            )

    if _use_json(args):
        _print_json({"updates": output_items})
    return 0


def _cmd_import_downloads(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    """One-shot hash-verified import of pending remote updates already saved in ~/Downloads."""
    registry = build_default_registry()
    db = Database(paths.db_file)
    registered = set(registry.available())

    if args.slugs:
        targets = []
        for slug in args.slugs:
            mod = db.get_mod(slug)
            if mod is None:
                print(f"Error: mod {slug!r} is not installed.", file=sys.stderr)
                return 1
            targets.append(mod)
    else:
        check_alt_flag = bool(getattr(args, "check_alt", False))
        targets = [
            m
            for m in db.list_mods()
            if m.source_provider in registered or (check_alt_flag and bool(m.alt_links))
        ]

    browser_dl_dir = resolve_browser_downloads_dir(
        config,
        explicit=Path(args.downloads_dir) if args.downloads_dir else None,
    )
    manager, _ = _make_manager(args, paths, config)

    results: list[dict[str, Any]] = []
    imported_count = 0

    for mod in targets:
        if mod.source_provider not in registered:
            continue
        provider = registry.create(mod.source_provider, config)
        check = provider.check_update(mod)

        if mod.source_provider in {"patreon", "itch", "web"}:
            file_pattern = (
                (mod.source_meta or {}).get("file_pattern")
                or (check.latest_file.file_name if check.latest_file else None)
                or f"*{mod.slug}*"
            )
            match = find_matching_pattern_download(
                browser_dl_dir,
                str(file_pattern),
                exclude_sha256=mod.archive_sha256,
            )
            if match is None:
                if check.update_available:
                    results.append(
                        {
                            "slug": mod.slug,
                            "status": "not-found",
                            "expected_pattern": str(file_pattern),
                            "file_page_url": check.manual_download_url,
                        }
                    )
                    if not _use_json(args):
                        print(
                            f"  [pending]  {mod.slug}: no new file matching {file_pattern!r} "
                            f"in {browser_dl_dir}"
                        )
                else:
                    results.append({"slug": mod.slug, "status": "up-to-date"})
                continue

            new_version = (
                infer_version_from_filename(match.path.name)
                or (
                    check.latest_file.display_name
                    if (check.update_available and check.latest_file and check.latest_file.display_name)
                    else match.path.stem
                )
            )
            new_file_id = (
                check.latest_file.file_id
                if (check.latest_file and check.latest_file.file_id)
                else mod.source_file_id
            )
            updated_meta = dict(mod.source_meta or {})
            updated_meta["archive_name"] = match.path.name
            if mod.source_provider == "web" and check.latest_file and check.latest_file.file_date and mod.source_url:
                if parse_web_url(mod.source_url).site_kind in {"mts", "tsr"}:
                    updated_meta["page_updated_at"] = check.latest_file.file_date
            manager.add(
                match.path,
                slug=mod.slug,
                display_name=mod.name,
                version=new_version,
                enabled=mod.enabled,
                force=args.force,
                replace=True,
                source_provider=provider.name,
                source_id=mod.source_id,
                source_file_id=new_file_id,
                source_url=mod.source_url,
                source_meta=updated_meta,
            )
            imported_count += 1
            results.append(
                {
                    "slug": mod.slug,
                    "status": "imported",
                    "version": new_version,
                    "file_id": new_file_id,
                    "match": match.to_dict(),
                }
            )
            if not _use_json(args):
                print(
                    f"  [imported] {mod.slug}: {mod.version} -> {new_version} "
                    f"({match.path.name}, {match.verified_by})"
                )
            continue

        if not check.update_available or check.latest_file is None:
            results.append({"slug": mod.slug, "status": "up-to-date"})
            continue

        match = find_matching_download(browser_dl_dir, check.latest_file)
        if match is None:
            results.append(
                {
                    "slug": mod.slug,
                    "status": "not-found",
                    "expected_file": check.latest_file.file_name,
                    "file_page_url": check.manual_download_url,
                }
            )
            if not _use_json(args):
                print(
                    f"  [pending]  {mod.slug}: {check.latest_file.file_name} not yet in {browser_dl_dir}"
                )
            continue

        manager.add(
            match.path,
            slug=mod.slug,
            display_name=mod.name,
            version=(
                check.latest_file.display_name
                or check.latest_file.file_name
                or check.latest_file.file_id
            ),
            enabled=mod.enabled,
            force=args.force,
            replace=True,
            source_provider=provider.name,
            source_id=check.source_id,
            source_file_id=check.latest_file.file_id,
            source_url=mod.source_url,
        )
        imported_count += 1
        results.append(
            {
                "slug": mod.slug,
                "status": "imported",
                "version": check.latest_file.display_name,
                "file_id": check.latest_file.file_id,
                "match": match.to_dict(),
            }
        )
        if not _use_json(args):
            print(
                f"  [imported] {mod.slug}: {mod.version} -> {check.latest_file.display_name} "
                f"({match.path.name}, verified by {match.verified_by})"
            )

    if _use_json(args):
        _print_json(
            {
                "downloads_dir": str(browser_dl_dir),
                "imported_count": imported_count,
                "results": results,
            }
        )
    elif imported_count == 0 and not any(r["status"] == "not-found" for r in results):
        print(f"No pending remote mod updates found to import from {browser_dl_dir}.")
    return 0


def _cmd_match_curseforge(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    db = Database(paths.db_file)
    provider = CurseForgeProvider(config.curseforge)
    report = auto_match_curseforge_mods(
        paths=paths,
        db=db,
        provider=provider,
        slugs=list(args.slugs) if args.slugs else None,
        include_linked=bool(args.include_linked),
        dry_run=bool(args.dry_run),
        apply_categories=not bool(args.no_categories),
    )
    if _use_json(args):
        _print_json(report.to_dict())
        return 0

    mode_lbl = "Dry-run preview" if report.dry_run else "Auto-matched"
    print(
        f"{mode_lbl}: scanned {report.scanned_mods} mod(s) ({report.scanned_files} file(s)); "
        f"matched {len(report.matched)}, unmatched {len(report.unmatched_slugs)}, "
        f"skipped already linked {report.skipped_already_linked}."
    )
    for item in report.matched:
        tag = "[plan]" if report.dry_run else "[linked]"
        upd_note = (
            f" -> UPDATE AVAILABLE: {item.latest_version}"
            if item.update_available and item.latest_version
            else " (up to date)"
        )
        print(
            f"  {tag:8s} {item.slug} -> {item.remote_name} (ID {item.remote_mod_id}) "
            f"[{item.matched_version}]{upd_note}"
        )
    if report.dry_run and report.matched:
        print("Re-run without --dry-run to save these CurseForge links.")
    return 0


def _cmd_duplicates(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    report = scan_duplicates(
        mods_dir=mods_dir,
        db=db,
        paths=paths,
        include_disabled=bool(args.include_disabled),
    )
    if args.exact_only:
        report.filename_groups = []
    elif args.filename_only:
        report.exact_groups = []

    cleanup_dict: dict[str, Any] | None = None
    if args.trash_recommended:
        targets = report.recommended_removals(include_filename_collisions=False)
        if args.dry_run:
            cleanup_dict = {
                "dry_run": True,
                "would_remove": [e.to_dict() for e in targets],
                "reclaimable_bytes": sum(e.size_bytes for e in targets),
            }
        else:
            cleanup = trash_duplicate_entries(
                targets,
                paths=paths,
                config=config,
                db=db,
                mods_dir=mods_dir,
                permanent=bool(args.permanent),
            )
            cleanup_dict = cleanup.to_dict()

    if _use_json(args):
        payload = report.to_dict()
        if cleanup_dict is not None:
            payload["cleanup"] = cleanup_dict
        _print_json(payload)
        return 0

    print(
        f"Scanned {report.scanned_files} mod file(s) in {report.mods_dir}: "
        f"{len(report.exact_groups)} exact duplicate group(s) "
        f"({_format_size(report.total_reclaimable_bytes)} reclaimable), "
        f"{len(report.filename_groups)} same-filename collision(s)."
    )
    for grp in report.exact_groups:
        print(
            f"\n  [EXACT] sha256={grp.key[:12]}... ({len(grp.entries)} copies, "
            f"{_format_size(grp.reclaimable_bytes)} reclaimable)"
        )
        for e in grp.entries:
            tag = "[KEEP]" if e.recommended_keep else "[DUP ]"
            owner = e.owner_slug or "unmanaged"
            print(f"    {tag} {e.rel_path} ({_format_size(e.size_bytes)}, owner={owner})")
    for grp in report.filename_groups:
        print(f"\n  [NAME ] {grp.key} ({len(grp.entries)} different versions/files)")
        for e in grp.entries:
            tag = "[KEEP]" if e.recommended_keep else "[ALT ]"
            owner = e.owner_slug or "unmanaged"
            print(
                f"    {tag} {e.rel_path} ({_format_size(e.size_bytes)}, "
                f"sha={e.sha256[:10]}, owner={owner})"
            )

    if cleanup_dict is not None:
        if args.dry_run:
            would = cleanup_dict["would_remove"]
            print(
                f"\nDry-run: would move {len(would)} exact duplicate(s) to Trash "
                f"({_format_size(cleanup_dict['reclaimable_bytes'])})."
            )
        else:
            action = "Permanently deleted" if args.permanent else "Moved to Trash"
            print(
                f"\n{action}: {len(cleanup_dict['removed_mods'])} mod(s), "
                f"{len(cleanup_dict['removed_unmanaged_files'])} unmanaged file(s) "
                f"({_format_size(cleanup_dict['reclaimed_bytes'])} reclaimed)."
            )
            for sk in cleanup_dict["skipped"]:
                print(f"  [skip] {sk}")
    return 0


def _cmd_poly_scan(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    report = scan_high_poly_packages(
        mods_dir=mods_dir,
        db=db,
        threshold=int(args.threshold),
        include_all=bool(args.all),
        filter_slugs=list(args.slugs) if args.slugs else None,
    )
    if _use_json(args):
        _print_json(report.to_dict())
        return 0

    flagged = report.high_count + report.warning_count
    print(
        f"Polygon Scan — {report.mods_dir} (threshold: {report.threshold:,} polys)\n"
        f"Scanned {report.scanned_packages} .package file(s); {report.mesh_packages} with meshes, "
        f"{flagged} above threshold ({report.high_count} high, {report.warning_count} warning)."
    )
    if not report.items:
        print("  [OK] No high-poly CC meshes found above threshold.")
        return 0

    for item in report.items:
        tag = {"high": "[HIGH]", "warning": "[WARN]", "ok": "[ OK ]"}[item.severity]
        owner = item.owner or "unmanaged"
        print(
            f"  {tag} {item.max_lod_polys:>8,} tris (peak) | {item.max_lod_vertices:>7,} verts | "
            f"{item.mesh_kind:13s} | {owner:18.18s} | {item.rel_path}"
        )
    return 0


def _cmd_packs(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    del config
    action = args.packs_action
    if action == "list":
        entries = list_packs_with_state(paths)
        kind_filter = (args.kind or "").strip().lower()
        if kind_filter:
            entries = [
                (p, dis)
                for p, dis in entries
                if kind_filter in p.kind.lower() or p.code.lower().startswith(kind_filter)
            ]
        if args.disabled_only:
            entries = [(p, dis) for p, dis in entries if dis]
        disabled_codes = load_disabled_packs(paths)
        flag = build_disable_packs_flag(disabled_codes)
        if _use_json(args):
            _print_json(
                {
                    "disabled_packs": disabled_codes,
                    "launch_flag": flag,
                    "packs": [{**p.to_dict(), "disabled": dis} for p, dis in entries],
                }
            )
            return 0
        for p, dis in entries:
            state = "[OFF]" if dis else "[ON ]"
            print(f"  {state} {p.code:5s}  {p.kind:11s}  {p.name}")
        if flag:
            print(f"\nSteam Launch Options flag:\n  {flag}")
        else:
            print("\nNo packs disabled (all installed packs load normally).")
        return 0

    if action == "flag":
        disabled_codes = load_disabled_packs(paths)
        flag = build_disable_packs_flag(disabled_codes)
        if _use_json(args):
            _print_json({"disabled_packs": disabled_codes, "launch_flag": flag})
        elif flag:
            print(flag)
        else:
            print("(no packs disabled)")
        return 0

    if action == "disable":
        current = set(load_disabled_packs(paths))
        added = parse_pack_codes(args.codes)
        saved = save_disabled_packs(paths, current | set(added))
        flag = build_disable_packs_flag(saved)
        if _use_json(args):
            _print_json({"disabled_packs": saved, "launch_flag": flag})
        else:
            print(f"Disabled {len(added)} pack(s). Launch Options flag:\n  {flag}")
        return 0

    if action == "enable":
        if args.all:
            saved = save_disabled_packs(paths, [])
        else:
            if not args.codes:
                raise ValueError("Specify one or more pack codes (e.g. GP09) or pass --all.")
            current = set(load_disabled_packs(paths))
            to_enable = set(parse_pack_codes(args.codes))
            saved = save_disabled_packs(paths, current - to_enable)
        flag = build_disable_packs_flag(saved)
        if _use_json(args):
            _print_json({"disabled_packs": saved, "launch_flag": flag})
        elif flag:
            print(f"Updated disabled packs. Launch Options flag:\n  {flag}")
        else:
            print("All packs enabled (no -disablepacks flag needed).")
        return 0

    if action == "set":
        saved = save_disabled_packs(paths, args.codes)
        flag = build_disable_packs_flag(saved)
        if _use_json(args):
            _print_json({"disabled_packs": saved, "launch_flag": flag})
        elif flag:
            print(f"Saved {len(saved)} disabled pack(s). Launch Options flag:\n  {flag}")
        else:
            print("Cleared all disabled packs.")
        return 0

    return 2


def _cmd_saves(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    action = args.saves_action

    def _resolve_saves_dir() -> Path:
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        gdir = game_data_dir or (
            mods_dir.parent if mods_dir.name.lower() == "mods" else mods_dir
        )
        return gdir / "saves"

    if action == "list":
        saves_dir: Path | None = None
        slots: list[Any] = []
        try:
            saves_dir = _resolve_saves_dir()
            slots = list_save_slots(saves_dir)
        except FileNotFoundError:
            pass
        backups = list_save_backups(paths)
        if _use_json(args):
            _print_json(
                {
                    "saves_dir": str(saves_dir) if saves_dir else None,
                    "live_slots": [s.to_dict() for s in slots],
                    "backups": [b.to_dict() for b in backups],
                }
            )
            return 0
        print(f"Live Saves ({saves_dir or 'not detected'}): {len(slots)} slot(s)")
        for s in slots[:10]:
            print(
                f"  {s.filename:24s} {_format_size(s.size_bytes):>10s} "
                f"(+{s.version_backups} .ver backups)  {s.modified_at[:19]}"
            )
        print(f"\nLlamaPkg Save Backups ({len(backups)}):")
        if not backups:
            print("  (none — run `llamapkg saves backup 'Before Patch'` to create a snapshot)")
        for b in backups:
            print(
                f"  {b.backup_id:34s} {b.slot_count:2d} slot(s) ({b.file_count:3d}f) "
                f"{_format_size(b.archive_size_bytes):>9s}  {b.label}"
            )
        return 0

    if action == "backup":
        saves_dir = _resolve_saves_dir()
        rec = create_save_backup(
            saves_dir,
            paths=paths,
            label=args.label,
            include_versions=not bool(args.primary_only),
        )
        if _use_json(args):
            _print_json(rec.to_dict())
            return 0
        print(
            f"Created save backup {rec.backup_id} ({rec.slot_count} slot(s), {rec.file_count} file(s), "
            f"{_format_size(rec.original_size_bytes)} -> {_format_size(rec.archive_size_bytes)} zip)."
        )
        return 0

    if action == "restore":
        saves_dir = _resolve_saves_dir()
        res = restore_save_backup(
            args.backup,
            saves_dir=saves_dir,
            paths=paths,
            create_safety_backup=not bool(args.no_safety_backup),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        print(
            f"Restored {res.restored_files} save file(s) from {res.backup.backup_id} ({res.backup.label}) "
            f"into {saves_dir}."
        )
        if res.safety_backup is not None:
            print(f"  Safety backup of previous saves created: {res.safety_backup.backup_id}")
        return 0

    if action == "delete":
        rec = delete_save_backup(args.backup, paths=paths)
        if _use_json(args):
            _print_json({"deleted": rec.to_dict()})
            return 0
        print(f"Deleted save backup {rec.backup_id} ({rec.label}).")
        return 0

    return 2


def _cmd_play(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    profile_name = getattr(args, "profile", None)
    if profile_name:
        db = Database(paths.db_file)
        mods_dir, game_data_dir, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
        res = launch_with_profile(
            paths=paths,
            config=config,
            db=db,
            mods_dir=mods_dir,
            name=profile_name,
            game_data_dir=game_data_dir,
            clear_cache=False if bool(args.no_auto_cache) else None,
            force_clear_cache=bool(args.clear_cache),
            apply_disabled_packs=not bool(args.no_disable_packs),
            backup_save=False if bool(getattr(args, "no_backup", False)) else None,
            extra_args=list(args.extra_arg) if args.extra_arg else None,
            dry_run=bool(args.dry_run),
        )
        if _use_json(args):
            _print_json(res.to_dict())
            return 0 if (res.launch.launched or res.launch.dry_run) and res.launch.command else 1
        print(res.message)
        if res.launch.command:
            print(f"  Command: {' '.join(res.launch.command)}")
        return 0 if (res.launch.launched or res.launch.dry_run) and res.launch.command else 1

    mods_dir_opt: Path | None = None
    game_data_dir_opt: Path | None = None
    try:
        mods_dir_opt, game_data_dir_opt, _ = resolve_mods_dir(
            config, explicit_mods_dir=_explicit_mods_dir(args)
        )
    except FileNotFoundError:
        pass

    res_launch = launch_sims4(
        paths=paths,
        mods_dir=mods_dir_opt,
        game_data_dir=game_data_dir_opt,
        clear_stale_cache=not bool(args.no_auto_cache),
        force_clear_cache=bool(args.clear_cache),
        apply_disabled_packs=not bool(args.no_disable_packs),
        extra_args=list(args.extra_arg) if args.extra_arg else None,
        dry_run=bool(args.dry_run),
    )
    if _use_json(args):
        _print_json(res_launch.to_dict())
        return 0 if (res_launch.launched or res_launch.dry_run) and res_launch.command else 1

    print(res_launch.message)
    if res_launch.command:
        print(f"  Command: {' '.join(res_launch.command)}")
    return 0 if (res_launch.launched or res_launch.dry_run) and res_launch.command else 1


def _cmd_meta(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    del config
    db = Database(paths.db_file)
    mod = db.get_mod(args.slug)
    if mod is None:
        print(f"Error: mod {args.slug!r} is not installed.", file=sys.stderr)
        return 1

    notes_arg: Any = ...
    if args.clear_notes:
        notes_arg = None
    elif args.notes is not None:
        notes_arg = args.notes

    reqs_arg: Any = ...
    if args.clear_requires:
        reqs_arg = []
    elif args.requires is not None:
        reqs_arg = args.requires

    gv_arg: Any = ...
    if getattr(args, "clear_game_version", False):
        gv_arg = None
    elif getattr(args, "game_version", None) is not None:
        gv_arg = args.game_version

    updated = db.update_mod_details(
        mod.slug, notes=notes_arg, requires=reqs_arg, game_version=gv_arg
    )
    if updated is None:
        raise RuntimeError(f"Mod {mod.slug!r} disappeared during metadata update.")

    # Optional multi-source alternate links management in source_meta["alt_links"]
    clear_links = bool(getattr(args, "clear_links", False))
    add_links = list(getattr(args, "add_link", None) or [])
    remove_links = list(getattr(args, "remove_link", None) or [])
    if clear_links or add_links or remove_links:
        from llamapkg.alt_links import add_alt_link_to_meta, remove_alt_link_from_meta

        new_meta = dict(updated.source_meta or {})
        if clear_links:
            new_meta.pop("alt_links", None)
        for q in remove_links:
            new_meta, removed = remove_alt_link_from_meta(new_meta, q)
            if removed is None:
                raise ValueError(f"No alternate link matching {q!r} on mod {updated.slug!r}.")
        for spec in add_links:
            new_meta, _ = add_alt_link_to_meta(new_meta, spec)
        updated = db.update_source_link(
            updated.slug,
            source_provider=updated.source_provider,
            source_id=updated.source_id,
            source_file_id=updated.source_file_id,
            source_url=updated.source_url,
            source_meta=new_meta,
        )
        if updated is None:
            raise RuntimeError(f"Mod {mod.slug!r} disappeared while saving alternate links.")

    missing, disabled = db.check_dependency_issues(updated.slug)
    dependents = [d.slug for d in db.get_dependents(updated.slug)]

    if _use_json(args):
        _print_json(
            {
                "mod": updated.to_dict(),
                "alt_links": updated.alt_links,
                "missing_requires": missing,
                "disabled_requires": disabled,
                "dependents": dependents,
            }
        )
        return 0

    print(f"Updated metadata for {updated.name} ({updated.slug}):")
    print(f"  Requires: {', '.join(updated.requires) if updated.requires else '(none)'}")
    if missing:
        print(f"  [warn] Missing dependency: {', '.join(missing)}")
    if disabled:
        print(f"  [warn] Disabled dependency: {', '.join(disabled)}")
    if dependents:
        print(f"  Required by: {', '.join(dependents)}")
    print(f"  Notes:    {updated.notes or '(none)'}")
    print(f"  GameVer:  {updated.game_version or '(not stamped)'}")
    if updated.alt_links:
        print("  Alt Links:")
        for idx, al in enumerate(updated.alt_links, 1):
            print(f"    [{idx}] {al['label']} ({al['provider']}): {al['url']}")
    else:
        print("  Alt Links: (none)")
    return 0


def _cmd_open_page(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    del config
    from llamapkg.alt_links import resolve_alt_link

    db = Database(paths.db_file)
    mod = db.get_mod(args.slug)
    if mod is None:
        print(f"Error: mod {args.slug!r} is not installed.", file=sys.stderr)
        return 1

    urls: list[tuple[str, str]] = []
    if getattr(args, "all", False):
        if mod.source_url:
            urls.append((f"Primary ({mod.source_provider})", mod.source_url))
        for al in mod.alt_links:
            urls.append((f"{al['label']} ({al['provider']})", al["url"]))
        if not urls:
            raise ValueError(f"Mod {mod.slug!r} has no primary or alternate URLs configured.")
    elif getattr(args, "alt", None) is not None:
        query = args.alt if args.alt != "__FIRST__" else None
        chosen = resolve_alt_link(mod.alt_links, query)
        if chosen is None:
            if not mod.alt_links:
                raise ValueError(
                    f"Mod {mod.slug!r} has no alternate links. Add one with `llamapkg meta {mod.slug} --add-link \"Label=https://...\"`."
                )
            raise ValueError(f"No alternate link matching {query!r} on mod {mod.slug!r}.")
        urls.append((f"{chosen['label']} ({chosen['provider']})", chosen["url"]))
    else:
        if mod.source_url:
            urls.append((f"Primary ({mod.source_provider})", mod.source_url))
        elif mod.alt_links:
            first = mod.alt_links[0]
            urls.append((f"{first['label']} ({first['provider']})", first["url"]))
        else:
            raise ValueError(f"Mod {mod.slug!r} does not have a tracked URL or alternate link.")

    results: list[dict[str, Any]] = []
    for label, url in urls:
        if getattr(args, "print_only", False):
            results.append({"label": label, "url": url, "opened": False})
        else:
            ok, msg = open_in_browser(url)
            results.append({"label": label, "url": url, "opened": ok, "message": msg})

    if _use_json(args):
        _print_json({"slug": mod.slug, "links": results})
        return 0

    for item in results:
        if getattr(args, "print_only", False):
            print(item["url"])
        else:
            print(f"{item['label']}: {item['url']} ({item.get('message', '')})")
    return 0


def _cmd_patch_day(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    from llamapkg.gameversion import acknowledge_game_version, check_game_version

    mods_dir, game_data_dir, _ = resolve_mods_dir(
        config, explicit_mods_dir=_explicit_mods_dir(args)
    )
    db = Database(paths.db_file)

    if getattr(args, "status", False):
        gv = check_game_version(paths, game_data_dir, db=db)
        if _use_json(args):
            _print_json(gv.to_dict())
            return 0
        print(f"Sims 4 GameVersion.txt: {gv.current_version or '(not found)'}")
        print(f"Last acknowledged:      {gv.last_seen_version or '(none)'}")
        if gv.updated_since_last_seen:
            print(
                f"[WARN] New Sims 4 patch detected: {gv.last_seen_version} -> {gv.current_version}"
            )
        if gv.stale_script_mods:
            print(
                f"Enabled script mods not yet verified on {gv.current_version}: "
                + ", ".join(gv.stale_script_mods)
            )
        return 0

    if getattr(args, "ack", False) or getattr(args, "mark_verified", False):
        gv = acknowledge_game_version(paths, game_data_dir, db=db)
        marked = 0
        if getattr(args, "mark_verified", False) and gv.current_version:
            for mod in db.list_mods(enabled=True):
                db.update_mod_details(mod.slug, game_version=gv.current_version)
                marked += 1
        if _use_json(args):
            _print_json({"game_version": gv.to_dict(), "marked_verified": marked})
            return 0
        if gv.current_version:
            msg = f"Acknowledged Sims 4 version {gv.current_version}."
            if marked:
                msg += f" Marked {marked} enabled mod(s) verified for this patch."
            print(msg)
        else:
            print("GameVersion.txt not found in The Sims 4 user data folder.")
        return 0

    gv_before = check_game_version(paths, game_data_dir, db=db)
    report = run_patch_day_safe_mode(
        paths=paths,
        config=config,
        db=db,
        mods_dir=mods_dir,
        game_data_dir=game_data_dir,
        dry_run=bool(args.dry_run),
        save_restore_profile=not bool(args.no_save_profile),
        backup_saves=not bool(args.no_backup_saves),
        clear_cache=not bool(args.no_clear_cache),
        enable_options_ini=bool(args.enable_options_ini),
    )
    if _use_json(args):
        payload = report.to_dict()
        payload["game_version"] = gv_before.to_dict()
        _print_json(payload)
        return 0

    if gv_before.updated_since_last_seen:
        print(
            f"[PATCH DETECTED] The Sims 4 updated: {gv_before.last_seen_version} -> {gv_before.current_version}"
        )
    elif gv_before.current_version:
        print(f"Sims 4 GameVersion.txt: {gv_before.current_version}")

    mode = "Dry-run preview" if report.dry_run else "Patch Day Safe Mode applied"
    print(
        f"{mode}: {len(report.script_mods)} script mod(s) + "
        f"{len(report.cascade_dependents)} dependent mod(s) "
        f"({'would be disabled' if report.dry_run else 'disabled'}); "
        f"{report.kept_cc_count} pure .package CC mod(s) remain enabled."
    )
    for item in report.script_mods:
        tag = "[plan]" if report.dry_run else "[off ]"
        print(
            f"  {tag} {item.slug:24.24s} ({len(item.script_files)} script, {item.package_count} pkg) — {item.reason}"
        )
    for item in report.cascade_dependents:
        tag = "[plan]" if report.dry_run else "[dep ]"
        print(f"  {tag} {item.slug:24.24s} ({item.package_count} pkg) — {item.reason}")
    if report.saved_profile_name:
        print(f"  Restore profile saved: {report.saved_profile_name} (`llamapkg profile use {report.saved_profile_name}`)")
    if report.save_backup_id:
        print(f"  Saves backup created:  {report.save_backup_id}")
    if report.cache_cleared:
        print("  Cleared stale localthumbcache.package.")
    if report.options_ini_message:
        print(f"  Options.ini: {report.options_ini_message}")
    return 0


def _cmd_security(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    import tempfile

    from llamapkg.archives import extract_source, unwrap_single_root
    from llamapkg.config import add_security_exclusion, remove_security_exclusion
    from llamapkg.security import (
        scan_mods_security,
        scan_path_security,
        trash_security_findings,
    )

    if getattr(args, "exclude", None):
        updated = add_security_exclusion(args.exclude, paths)
        if _use_json(args):
            _print_json({"excluded_slugs": updated})
        else:
            print(f"Excluded {args.exclude!r} from security scans. Allowlist: {', '.join(updated)}")
        return 0
    if getattr(args, "unexclude", None):
        updated = remove_security_exclusion(args.unexclude, paths)
        if _use_json(args):
            _print_json({"excluded_slugs": updated})
        else:
            print(
                f"Removed {args.unexclude!r} from security exclusions. "
                f"Allowlist: {', '.join(updated) if updated else '(empty)'}"
            )
        return 0
    if getattr(args, "list_excluded", False):
        excl = list(config.security.excluded_slugs)
        if _use_json(args):
            _print_json({"excluded_slugs": excl})
        elif not excl:
            print("No mods are currently excluded from security scans.")
        else:
            print("Security scan exclusions (trusted mods):")
            for item in excl:
                print(f"  - {item}")
        return 0

    use_clamav = bool(getattr(args, "clamav", False))
    use_vt = bool(getattr(args, "virustotal", False))
    include_disabled = bool(getattr(args, "include_disabled", False))
    target_arg = getattr(args, "path", None)

    mods_dir: Path | None = None
    db: Database | None = None
    if target_arg:
        src = Path(target_arg).expanduser()
        if not src.exists():
            raise FileNotFoundError(f"Target path does not exist: {src}")
        ext = src.suffix.lower()
        if src.is_file() and ext in {".zip", ".7z", ".rar"}:
            with tempfile.TemporaryDirectory(prefix="llamapkg-secscan-") as tmp_raw:
                tmp_dir = Path(tmp_raw)
                extract_source(src, tmp_dir)
                payload_root = unwrap_single_root(tmp_dir)
                report = scan_path_security(
                    payload_root,
                    target_label=str(src),
                    use_clamav=use_clamav,
                    use_virustotal=use_vt,
                    security_config=config.security,
                )
        else:
            report = scan_path_security(
                src,
                target_label=str(src),
                use_clamav=use_clamav,
                use_virustotal=use_vt,
                security_config=config.security,
            )
    else:
        mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
        db = Database(paths.db_file)
        report = scan_mods_security(
            mods_dir,
            db=db,
            include_disabled=include_disabled,
            use_clamav=use_clamav,
            use_virustotal=use_vt,
            security_config=config.security,
        )

    quarantined_unmanaged = 0
    disabled_mods: list[str] = []
    if getattr(args, "trash", False) and mods_dir is not None and db is not None:
        crit = [f for f in report.findings if f.severity == "critical"]
        recs = trash_security_findings(crit, paths=paths, mods_dir=mods_dir, db=db)
        quarantined_unmanaged = len(recs)
        mgr = ModManager(paths=paths, config=config, mods_dir=mods_dir, db=db)
        for slug in sorted({f.owner_slug for f in crit if f.owner_slug}):
            mod = db.get_mod(slug)
            if mod is not None and mod.enabled:
                mgr.disable(slug)
                disabled_mods.append(slug)

    if _use_json(args):
        payload = report.to_dict()
        if getattr(args, "trash", False):
            payload["quarantined_unmanaged"] = quarantined_unmanaged
            payload["disabled_mods"] = disabled_mods
        _print_json(payload)
        return 1 if (report.has_blocking_threats and not getattr(args, "trash", False)) else 0

    layers = ["Layer 1 (Binaries/Magic)", "Layer 2 (.ts4script AST/Bytecode)"]
    if report.clamav_used:
        layers.append("Layer 3A (ClamAV)")
    if report.virustotal_used:
        layers.append("Layer 3B (VirusTotal Hash)")
    print(
        f"LlamaPkg 3-Layer Security Scan — {report.target_label}\n"
        f"  Scanned: {report.scanned_files} file(s), {report.scanned_scripts} .ts4script archive(s)\n"
        f"  Layers:  {', '.join(layers)}"
    )
    if report.excluded_files:
        print(
            f"  Excluded: {report.excluded_files} file(s) from trusted allowlist "
            f"({', '.join(report.excluded_mods)})"
        )
    for note in report.layer3_notes:
        print(f"  [note] {note}")
    if not report.findings:
        print("  [OK] No executables, disguised binaries, or malicious script patterns detected.")
    else:
        for f in report.findings:
            tag = "CRIT" if f.severity == "critical" else ("WARN" if f.severity == "warning" else "INFO")
            owner = f" [{f.owner_slug}]" if f.owner_slug else ""
            loc = f"{f.relative_path}::{f.member_path}" if f.member_path else f.relative_path
            print(f"  [{tag}] ({f.layer}) {f.title} — {loc}{owner}")
            print(f"         {f.details}")
        print(
            f"\nSummary: {report.critical_count} critical, {report.warning_count} warning(s), "
            f"{report.info_count} info."
        )
    if getattr(args, "trash", False):
        print(
            f"Quarantined: {quarantined_unmanaged} unmanaged file(s) moved to Trash, "
            f"{len(disabled_mods)} managed mod(s) disabled."
        )
    return 1 if (report.has_blocking_threats and not getattr(args, "trash", False)) else 0


def _cmd_compat(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    from llamapkg.compat import check_mod_compatibility
    from llamapkg.config import add_compat_feed, load_config, remove_compat_feed, save_config

    action = getattr(args, "compat_action", "check")
    if action == "feeds":
        add_url = getattr(args, "add", None)
        rm_url = getattr(args, "remove", None)
        clear_all = bool(getattr(args, "clear", False))
        if add_url:
            feeds = add_compat_feed(add_url, paths)
            msg = f"Added compatibility feed: {add_url}"
        elif rm_url:
            feeds = remove_compat_feed(rm_url, paths)
            msg = f"Removed compatibility feed: {rm_url}"
        elif clear_all:
            cfg_file = load_config(paths, env={})
            cfg_file.compat.feed_urls = []
            save_config(cfg_file, paths)
            feeds = []
            msg = "Cleared all configured compatibility feeds."
        else:
            feeds = list(config.compat.feed_urls)
            msg = None

        if _use_json(args):
            _print_json({"feed_urls": feeds})
        else:
            if msg:
                print(msg)
            if not feeds:
                print("No Patch Compatibility feeds configured.")
                print("Add one with: llamapkg compat feeds --add <https://...json-or-local-file>")
            else:
                print(f"Configured Patch Compatibility feeds ({len(feeds)}):")
                for idx, u in enumerate(feeds, 1):
                    print(f"  {idx}. {u}")
        return 0

    db = Database(paths.db_file)
    explicit_feeds = getattr(args, "feed", None) or None

    if action == "disable-broken":
        refresh = not bool(getattr(args, "offline", False)) and bool(
            explicit_feeds or config.compat.feed_urls
        )
        rep = check_mod_compatibility(
            db,
            paths,
            config.compat,
            feed_urls=explicit_feeds,
            refresh=refresh,
        )
        broken_slugs = rep.enabled_broken_slugs
        dry_run = bool(getattr(args, "dry_run", False))
        cascaded_slugs: list[str] = []
        disabled_slugs: list[str] = []

        if broken_slugs:
            dep_pairs = find_transitive_dependents(db, broken_slugs, enabled_only=True)
            cascaded_slugs = [d.slug for d, _ in dep_pairs]
            all_slugs = [*broken_slugs, *[s for s in cascaded_slugs if s not in broken_slugs]]
            if not dry_run:
                mgr, _ = _make_manager(args, paths, config)
                for slug in all_slugs:
                    mod = db.get_mod(slug)
                    if mod is not None and mod.enabled:
                        mgr.disable(slug)
                        disabled_slugs.append(slug)

        if _use_json(args):
            _print_json(
                {
                    "dry_run": dry_run,
                    "broken_slugs": broken_slugs,
                    "cascaded_dependents": cascaded_slugs,
                    "disabled_slugs": disabled_slugs,
                    "report": rep.to_dict(),
                }
            )
            return 0

        if not broken_slugs:
            print("No enabled mods are flagged BROKEN in the compatibility feed.")
            return 0
        verb = "Would disable" if dry_run else "Disabled"
        print(f"{verb} {len(broken_slugs)} broken mod(s): {', '.join(broken_slugs)}")
        if cascaded_slugs:
            print(f"  + {len(cascaded_slugs)} dependent mod(s): {', '.join(cascaded_slugs)}")
        return 0

    # Default action: check
    offline = bool(getattr(args, "offline", False))
    rep = check_mod_compatibility(
        db,
        paths,
        config.compat,
        feed_urls=explicit_feeds,
        refresh=not offline,
    )
    only_issues = bool(getattr(args, "only_issues", False))
    shown = [
        m for m in rep.matches if (not only_issues or m.status in {"broken", "needs_update"})
    ]

    if _use_json(args):
        payload = rep.to_dict()
        if only_issues:
            payload["matches"] = [m.to_dict() for m in shown]
        _print_json(payload)
        return 1 if rep.broken_count > 0 else 0

    mode_str = "cached" if rep.from_cache else "live"
    gv_str = f" · target patch {rep.feed_game_version}" if rep.feed_game_version else ""
    print(
        f"LlamaPkg Patch Compatibility Check ({mode_str}{gv_str})\n"
        f"  Installed mods: {rep.total_installed_mods} · Feed entries: {rep.total_feed_entries} · Matched: {len(rep.matches)}"
    )
    for err in rep.errors:
        print(f"  [ERR] {err}")
    if not shown:
        if rep.total_feed_entries > 0:
            print("  [OK] No compatibility issues matched your installed mods.")
    else:
        for m in shown:
            state = "enabled" if m.mod_enabled else "disabled"
            ver_info = f" (installed: {m.installed_version or '?'}, fix: {m.fixed_version})" if m.fixed_version else ""
            print(f"  [{m.badge_label:10s}] {m.mod_name} [{m.mod_slug}] ({state}){ver_info}")
            if m.version_note:
                print(f"               {m.version_note}")
            if m.notes:
                print(f"               {m.notes}")
            if m.url:
                print(f"               link: {m.url}")
    print(
        f"\nSummary: {rep.broken_count} broken, {rep.needs_update_count} needs update, "
        f"{rep.updated_count} updated, {rep.compatible_count} compatible."
    )
    return 1 if rep.broken_count > 0 else 0


def _cmd_health(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    from llamapkg.health import scan_mod_health, trash_health_issues

    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    report = scan_mod_health(
        mods_dir,
        db=db,
        paths=paths,
        include_disabled=bool(args.include_disabled),
    )

    cleanup = None
    if getattr(args, "trash_broken", False):
        targets = [i for i in report.issues if i.severity == "error"]
        if getattr(args, "include_stray_archives", False):
            targets = list(report.issues)
        cleanup = trash_health_issues(
            targets,
            mods_dir=mods_dir,
            paths=paths,
            config=config,
            db=db,
            permanent=bool(getattr(args, "permanent", False)),
        )

    if _use_json(args):
        payload = report.to_dict()
        if cleanup is not None:
            payload["cleanup"] = cleanup.to_dict()
        _print_json(payload)
        return 1 if (report.error_count > 0 and cleanup is None) else 0

    print(
        f"LlamaPkg Deep Health Scan — {report.mods_dir} "
        f"({report.scanned_packages} .package, {report.scanned_scripts} .ts4script)"
    )
    if not report.issues:
        print("  [OK] No wrong-game (Sims 2/3), corrupt, 0-byte, or stray archive files found.")
    else:
        for issue in report.issues:
            tag = "ERR " if issue.severity == "error" else "WARN"
            owner = f" [{issue.owner_slug}]" if issue.owner_slug else " [unmanaged]"
            print(f"  [{tag}] ({issue.badge_label}) {issue.rel_path}{owner} ({_format_size(issue.size_bytes)})")
            print(f"         {issue.detail}")
            if issue.hint:
                print(f"         hint: {issue.hint}")
        print(
            f"\nSummary: {report.error_count} error(s) "
            f"({report.wrong_game_count} wrong-game, {report.corrupt_count} corrupt/empty), "
            f"{report.warning_count} warning(s) ({report.stray_archive_count} stray archive(s))."
        )

    if cleanup is not None:
        verb = "Permanently deleted" if getattr(args, "permanent", False) else "Moved to Trash"
        print(
            f"{verb}: {len(cleanup.removed_mods)} managed mod(s), "
            f"{len(cleanup.removed_unmanaged_files)} unmanaged file(s) "
            f"({_format_size(cleanup.reclaimed_bytes)} reclaimed)."
        )
    return 1 if (report.error_count > 0 and cleanup is None) else 0


def _cmd_cas_fix(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    from llamapkg.cas_fixer import (
        apply_cas_batch_fix,
        inspect_cas_packages,
        list_cas_backups,
        restore_cas_backup,
    )

    action = getattr(args, "cas_fix_action", "inspect")
    if action == "backups":
        recs = list_cas_backups(paths)
        if _use_json(args):
            _print_json({"backups": [r.to_dict() for r in recs]})
            return 0
        if not recs:
            print("No CAS batch-fix backups found.")
            return 0
        print(f"CAS batch-fix backups ({len(recs)}):")
        for r in recs:
            fixes = ", ".join(r.fix_ids)
            print(f"  {r.backup_id}  ({r.file_count} file(s), {_format_size(r.total_bytes)})  [{fixes}]")
        return 0

    if action == "restore":
        res = restore_cas_backup(args.backup_id, paths=paths)
        if _use_json(args):
            _print_json(res.to_dict())
            return 0
        print(
            f"Restored {len(res.restored_files)} .package file(s) from CAS backup {res.backup_id}."
        )
        if res.missing_backups:
            print(f"  Missing backup copies: {', '.join(res.missing_backups)}")
        return 0

    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)

    if action == "inspect":
        target = Path(args.path).expanduser() if getattr(args, "path", None) else mods_dir
        rep = inspect_cas_packages(target, db=db)
        if _use_json(args):
            _print_json(rep.to_dict())
            return 0
        print(
            f"LlamaPkg CAS CC Inspector — {rep.target}\n"
            f"  Scanned: {rep.scanned_packages} .package(s) · CAS packages: {len(rep.cas_packages)} "
            f"· CASP entries: {rep.total_casps} ({rep.total_random_enabled} allow random townies)"
        )
        for pkg in rep.cas_packages:
            owner = f" [{pkg.owner_slug}]" if pkg.owner_slug else ""
            bt = ", ".join(pkg.body_types[:3]) or "-"
            sw = " ".join(pkg.swatch_colors[:6])
            sw_txt = f"  swatches: {sw}" if sw else ""
            print(
                f"  - {pkg.rel_path}{owner}: {pkg.casp_count} CASP(s), "
                f"{pkg.random_enabled_count} random-enabled, types: {bt}{sw_txt}"
            )
        return 0

    # action == "apply"
    fix_ids = list(getattr(args, "fix", None) or [])
    raw_targets = getattr(args, "path", None) or []
    target_paths = [Path(p).expanduser() for p in raw_targets] or None
    rep = apply_cas_batch_fix(
        fix_ids,
        mods_dir=mods_dir,
        paths=paths,
        db=db,
        target_paths=target_paths,
        dry_run=bool(getattr(args, "dry_run", False)),
        create_backup=not bool(getattr(args, "no_backup", False)),
    )
    if _use_json(args):
        _print_json(rep.to_dict())
        return 0
    verb = "Would patch" if rep.dry_run else "Patched"
    print(
        f"{verb} {rep.total_modified_casps} CASP resource(s) across "
        f"{len(rep.modified_packages)} .package file(s) "
        f"({rep.unchanged_packages} unchanged, {rep.skipped_casps} skipped)."
    )
    if rep.backup_id:
        print(f"  Automatic backup saved: {rep.backup_id} (restore with `llamapkg cas-fix restore {rep.backup_id}`)")
    for rec in rep.modified_packages[:25]:
        owner = f" [{rec.owner_slug}]" if rec.owner_slug else ""
        print(f"  - {rec.rel_path}{owner}: {rec.modified_casps} CASP(s)")
    for err in rep.errors:
        print(f"  [ERR] {err}")
    return 1 if rep.errors else 0


def _cmd_cas_check(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    mods_dir, _, _ = resolve_mods_dir(config, explicit_mods_dir=_explicit_mods_dir(args))
    db = Database(paths.db_file)
    game_install = Path(args.game_install_dir).expanduser() if args.game_install_dir else None
    rep = scan_cas_cc_dependencies(
        mods_dir,
        db=db,
        paths=paths,
        game_install_dir=game_install,
    )
    if _use_json(args):
        _print_json(rep.to_dict())
        return 1 if rep.missing_mesh_count > 0 else 0

    print(f"CAS CC Mesh & Pack Check — {rep.mods_dir}")
    print(
        f"  Scanned {rep.scanned_packages} .package file(s), {rep.scanned_casps} CASP part(s), "
        f"{rep.indexed_geoms} GEOM mesh(es) indexed"
    )
    if not rep.issues:
        print("  [OK] No missing custom CAS meshes or required-pack warnings detected.")
        return 0
    for issue in rep.issues:
        tag = "ERR " if issue.severity == "error" else "WARN"
        owner = f" [{issue.owner_slug}]" if issue.owner_slug else " [unmanaged]"
        print(f"  [{tag}] {issue.title}{owner}")
        print(f"         {issue.detail}")
        if issue.hint:
            print(f"         hint: {issue.hint}")
    print(
        f"Summary: {rep.missing_mesh_count} missing-mesh error(s), "
        f"{rep.pack_warning_count} required-pack warning(s)"
    )
    return 1 if rep.missing_mesh_count > 0 else 0


def _cmd_notify(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    del paths, config
    action = args.notify_action
    if action == "status":
        st = get_timer_status()
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print(f"Background Update Timer: {'installed' if st.installed else 'not installed'}")
        print(f"  Service unit: {st.service_file}")
        print(f"  Timer unit:   {st.timer_file}")
        if st.on_calendar:
            print(f"  Schedule:     OnCalendar={st.on_calendar}")
        return 0

    if action == "install":
        st = install_update_timer(
            on_calendar=args.on_calendar,
            exec_override=getattr(args, "exec_cmd", None),
        )
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print(f"Installed systemd --user update timer ({st.timer_file}, OnCalendar={st.on_calendar}).")
        if st.systemctl_note:
            print(f"  {st.systemctl_note}")
        return 0

    if action == "uninstall":
        st = uninstall_update_timer()
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print(f"Removed systemd --user update timer ({st.timer_file}).")
        return 0

    if action == "test":
        ok, msg = send_desktop_notification(
            "LlamaPkg Test Notification",
            "Desktop notifications are working for Sims 4 mod & patch alerts.",
        )
        if _use_json(args):
            _print_json({"ok": ok, "message": msg})
            return 0 if ok else 1
        print(msg)
        return 0 if ok else 1

    return 2


def _cmd_desktop(args: argparse.Namespace, paths: AppPaths, config: AppConfig) -> int:
    del paths, config
    action = args.desktop_action
    if action == "status":
        st = get_desktop_status()
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print(f"Desktop Launcher: {'installed' if st.installed else 'not installed'}")
        print(f"  Desktop file: {st.desktop_file} ({'ok' if st.desktop_exists else 'missing'})")
        print(f"  SVG icon:     {st.icon_file} ({'ok' if st.icon_exists else 'missing'})")
        if st.exec_command:
            print(f"  Exec:         {st.exec_command}")
        return 0

    if action == "install":
        st = install_desktop_entry(exec_override=getattr(args, "exec_cmd", None))
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print("Installed LlamaPkg desktop launcher and icon:")
        print(f"  Desktop file: {st.desktop_file}")
        print(f"  SVG icon:     {st.icon_file}")
        print(f"  Exec:         {st.exec_command}")
        return 0

    if action == "uninstall":
        st = uninstall_desktop_entry()
        if _use_json(args):
            _print_json(st.to_dict())
            return 0
        print(f"Removed LlamaPkg desktop launcher ({st.desktop_file}) and icon ({st.icon_file}).")
        return 0

    return 2


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output machine-readable JSON.")
    common.add_argument("--mods-dir", default=argparse.SUPPRESS, help="Override Sims 4 Mods directory.")

    parser = argparse.ArgumentParser(
        prog=__cli_name__,
        description=f"{__app_name__} — A Linux-native package manager for The Sims 4.",
        parents=[common],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{__app_name__} {__version__} ({__app_id__})",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # detect
    p_detect = sub.add_parser(
        "detect",
        parents=[common],
        help="Locate Steam, Debian, Flatpak, or custom 1222670 prefixes.",
    )
    p_detect.set_defaults(handler=_cmd_detect)

    # config
    p_config = sub.add_parser("config", parents=[common], help="Inspect or modify ~/.config/llamapkg/config.toml.")
    cfg_sub = p_config.add_subparsers(dest="config_action", required=True)
    p_cfg_show = cfg_sub.add_parser("show", parents=[common], help="Show active configuration.")
    p_cfg_show.set_defaults(handler=_cmd_config)
    p_cfg_paths = cfg_sub.add_parser("paths", parents=[common], help="Show resolved XDG paths.")
    p_cfg_paths.set_defaults(handler=_cmd_config)
    p_cfg_set = cfg_sub.add_parser("set", parents=[common], help="Set a configuration value.")
    p_cfg_set.add_argument("key", help="Config key (e.g. mods_dir, deploy_mode, curseforge.api_key).")
    p_cfg_set.add_argument("value", help="Value to persist.")
    p_cfg_set.set_defaults(handler=_cmd_config)

    # add
    p_add = sub.add_parser(
        "add",
        parents=[common],
        help="Extract archive/file, enforce .ts4script depth <= 1, stage & symlink.",
    )
    p_add.add_argument("path", help="Path to .zip, .7z, .rar, .package, .ts4script, or directory.")
    p_add.add_argument("--name", help="Override package slug/name (e.g. MCCC).")
    p_add.add_argument(
        "-c",
        "--category",
        action="append",
        help="Category label(s), comma-separated or repeated (e.g. -c utility,bug-fix).",
    )
    p_add.add_argument("--mod-version", help="Version label to record (default: local).")
    p_add.add_argument(
        "--curseforge-id",
        help="Verify archive hash against a CurseForge mod ID and link it for update checks.",
    )
    p_add.add_argument(
        "--file-id",
        help="Optional CurseForge file ID to verify against when using --curseforge-id.",
    )
    p_add.add_argument(
        "--patreon-url",
        help="Link mod to a Patreon creator or post URL for browser handoff and update tracking.",
    )
    p_add.add_argument(
        "--itch-url",
        help="Link mod to an itch.io project URL (https://<creator>.itch.io/<project>) for devlog/API tracking.",
    )
    p_add.add_argument(
        "--game-id",
        help="Optional itch.io numeric game ID (auto-discovered from data.json when omitted).",
    )
    p_add.add_argument(
        "--url",
        help="Link mod to a custom website URL (e.g. creator site, Tumblr, itch.io, GitHub).",
    )
    p_add.add_argument(
        "--download-url",
        help="Optional direct archive URL for ETag/Last-Modified update checks & direct download.",
    )
    p_add.add_argument(
        "--manifest-url",
        help="Optional JSON manifest or GitHub Releases API URL for automatic version checks.",
    )
    p_add.add_argument(
        "--feed-url",
        help="Optional RSS/Atom feed URL for automatic Patreon or website release detection.",
    )
    p_add.add_argument(
        "--campaign-id",
        help="Optional Patreon campaign ID for API v2 update detection (with PATREON_ACCESS_TOKEN).",
    )
    p_add.add_argument(
        "--post-id",
        help="Optional initial post or version ID representing the installed release.",
    )
    p_add.add_argument(
        "--file-pattern",
        help="Downloads filename glob for browser handoff (e.g. '*Lumpinou*RPO*.zip').",
    )
    p_add.add_argument(
        "--post-filter",
        help="Keywords to filter feed/campaign posts for this mod.",
    )
    p_add.add_argument("--disabled", action="store_true", help="Stage the mod without enabling it.")
    p_add.add_argument("--flat", action="store_true", help="Deploy directly into Mods/ without a <slug> subfolder.")
    p_add.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_add.add_argument("--replace", action="store_true", help="Replace/upgrade an existing mod with the same slug.")
    p_add.add_argument(
        "--no-duplicates",
        action="store_true",
        help="Reject installation if an exact duplicate file or archive is already installed.",
    )
    p_add.add_argument("--notes", help="Optional personal notes for this mod.")
    p_add.add_argument(
        "--requires",
        action="append",
        help="Required library mod slug(s), comma-separated or repeated (e.g. --requires xml-injector).",
    )
    p_add.add_argument(
        "--allow-unsafe",
        action="store_true",
        help="Override install-time 3-Layer Security Scanner blocks (only if you fully trust this file).",
    )
    p_add.set_defaults(handler=_cmd_add)

    # link
    p_link = sub.add_parser(
        "link",
        parents=[common],
        help="Attach or update CurseForge, Patreon, or custom website metadata on an installed mod.",
    )
    p_link.add_argument("slug", help="Installed mod slug to link.")
    p_link.add_argument("--curseforge-id", help="CurseForge numeric mod ID.")
    p_link.add_argument("--file-id", help="Optional CurseForge file ID.")
    p_link.add_argument("--patreon-url", help="Patreon creator or post URL.")
    p_link.add_argument("--itch-url", help="itch.io project URL (https://<creator>.itch.io/<project>).")
    p_link.add_argument("--game-id", help="Optional itch.io numeric game ID.")
    p_link.add_argument("--url", help="Custom website URL (creator page, blog, itch.io, GitHub).")
    p_link.add_argument("--download-url", help="Optional direct archive URL (ETag/Last-Modified tracking).")
    p_link.add_argument("--manifest-url", help="Optional JSON manifest or GitHub Releases API URL.")
    p_link.add_argument("--feed-url", help="Optional RSS/Atom feed URL for release detection.")
    p_link.add_argument("--campaign-id", help="Optional Patreon campaign ID (for API v2).")
    p_link.add_argument("--post-id", help="Optional post or version ID for the installed release.")
    p_link.add_argument("--file-pattern", help="Downloads filename glob (e.g. '*BetterBuildBuy*.zip').")
    p_link.add_argument("--post-filter", help="Keywords to match relevant feed/campaign posts.")
    p_link.set_defaults(handler=_cmd_link)

    # rename
    p_rename = sub.add_parser(
        "rename",
        parents=[common],
        help="Rename an installed mod's display name and/or package slug safely.",
    )
    p_rename.add_argument("slug", help="Current installed mod slug.")
    p_rename.add_argument("--name", help="New friendly display name (e.g. 'MC Command Center').")
    p_rename.add_argument("--slug", dest="new_slug", help="New lowercase package slug.")
    p_rename.set_defaults(handler=_cmd_rename)

    # adopt
    p_adopt = sub.add_parser(
        "adopt",
        parents=[common],
        help="Scan existing unmanaged mods in Mods/, stage them, fix script depth, and symlink back.",
    )
    p_adopt.add_argument(
        "targets",
        nargs="*",
        help="Optional specific folder/file name(s) inside Mods/ to adopt (default: all unmanaged items).",
    )
    p_adopt.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview what would be adopted without modifying Mods/ or the database.",
    )
    p_adopt.add_argument(
        "--group-loose",
        metavar="SLUG",
        help="Bundle all loose top-level .package/.ts4script files into one package (e.g. 'loose-cc').",
    )
    p_adopt.add_argument(
        "-c",
        "--category",
        action="append",
        help="Optional default category/categories for adopted mods (comma-separated or repeated).",
    )
    p_adopt.add_argument(
        "--flat",
        action="store_true",
        help="Keep adopted files directly in Mods/ instead of grouping under Mods/<slug>/.",
    )
    p_adopt.set_defaults(handler=_cmd_adopt)

    # bisect (50/50 troubleshooting)
    p_bisect = sub.add_parser(
        "bisect",
        parents=[common],
        help="Automate 50/50 binary-search mod troubleshooting.",
    )
    bisect_sub = p_bisect.add_subparsers(dest="bisect_action", required=True)
    p_b_start = bisect_sub.add_parser(
        "start",
        parents=[common],
        help="Start a 50/50 bisect across currently enabled mods.",
    )
    p_b_start.add_argument(
        "--keep",
        nargs="+",
        metavar="SLUG",
        help="Essential/library mod slug(s) to keep enabled throughout every bisect step (e.g. xml-injector).",
    )
    p_b_start.add_argument(
        "--keep-category",
        nargs="+",
        metavar="CAT",
        help="Keep all enabled mods in these category/categories active during bisect (e.g. library).",
    )
    p_b_start.add_argument(
        "--no-clear-cache",
        action="store_true",
        help="Do not automatically delete localthumbcache.package between bisect swaps.",
    )
    p_b_start.set_defaults(handler=_cmd_bisect)

    p_b_bad = bisect_sub.add_parser(
        "bad",
        parents=[common],
        help="Mark the currently active half as BAD (bug/crash still reproduces).",
    )
    p_b_bad.set_defaults(handler=_cmd_bisect)

    p_b_good = bisect_sub.add_parser(
        "good",
        parents=[common],
        help="Mark the currently active half as GOOD (bug/crash did not reproduce).",
    )
    p_b_good.set_defaults(handler=_cmd_bisect)

    p_b_status = bisect_sub.add_parser(
        "status",
        parents=[common],
        help="Show current 50/50 bisect session state.",
    )
    p_b_status.set_defaults(handler=_cmd_bisect)

    p_b_reset = bisect_sub.add_parser(
        "reset",
        parents=[common],
        help="Restore original enabled mods and end the bisect session.",
    )
    p_b_reset.add_argument(
        "--disable-culprit",
        action="store_true",
        help="Restore all other mods while leaving the isolated culprit disabled.",
    )
    p_b_reset.set_defaults(handler=_cmd_bisect)

    # profile
    p_profile = sub.add_parser(
        "profile",
        parents=[common],
        help="Save, inspect, and switch named enabled-mod loadouts.",
    )
    prof_sub = p_profile.add_subparsers(dest="profile_action", required=True)

    p_p_save = prof_sub.add_parser(
        "save",
        parents=[common],
        help="Save current enabled mods (plus optional Save & Pack preset) as a profile.",
    )
    p_p_save.add_argument("name", help="Profile name (e.g. legacy, medieval, vanilla, realism).")
    p_p_save.add_argument("--description", help="Optional short description.")
    p_p_save.add_argument(
        "--empty",
        action="store_true",
        help="Create an empty (zero-mod / vanilla) profile without disabling mods first.",
    )
    p_p_save.add_argument(
        "--save-slot",
        help="Link this profile to a Sims 4 save slot (e.g. Slot_00000002.save).",
    )
    p_p_save.add_argument(
        "--save-label",
        help="Optional friendly label for the linked save (e.g. 'Legacy Save').",
    )
    p_p_save.add_argument(
        "--disable-packs",
        help="Profile-specific pack codes to disable on launch (e.g. EP09,GP09).",
    )
    p_p_save.add_argument(
        "--use-current-packs",
        action="store_true",
        help="Snapshot your current global Pack Disabler selection into this profile.",
    )
    p_p_save.add_argument(
        "--all-packs",
        action="store_true",
        help="Always launch this profile with all packs enabled (ignore global disabled packs).",
    )
    p_p_save.add_argument(
        "--backup-on-launch",
        action="store_true",
        help="Automatically back up The Sims 4/saves/ before launching this profile.",
    )
    p_p_save.add_argument(
        "--no-clear-cache",
        action="store_true",
        help="Keep localthumbcache.package when launching this profile.",
    )
    p_p_save.set_defaults(handler=_cmd_profile)

    p_p_link = prof_sub.add_parser(
        "link",
        parents=[common],
        help="Configure or update Save-slot, Pack Disabler, and launch preset options on an existing profile.",
    )
    p_p_link.add_argument("name", help="Existing profile name.")
    p_p_link.add_argument("--description", help="Update profile description.")
    p_p_link.add_argument("--save-slot", help="Link to a Sims 4 save slot (e.g. Slot_00000002.save).")
    p_p_link.add_argument("--clear-save-slot", action="store_true", help="Unlink the associated save slot.")
    p_p_link.add_argument("--save-label", help="Friendly label for the linked save.")
    p_p_link.add_argument("--clear-save-label", action="store_true", help="Clear the linked save label.")
    p_p_link.add_argument("--disable-packs", help="Profile-specific disabled pack codes (e.g. EP09,GP09).")
    p_p_link.add_argument(
        "--use-current-packs",
        action="store_true",
        help="Copy current global Pack Disabler codes into this profile.",
    )
    p_p_link.add_argument(
        "--all-packs",
        action="store_true",
        help="Override global Pack Disabler to enable all packs for this profile.",
    )
    p_p_link.add_argument(
        "--inherit-packs",
        action="store_true",
        help="Clear profile pack override and inherit global Pack Disabler.",
    )
    p_p_link.add_argument("--backup-on-launch", action="store_true", help="Enable automatic pre-launch saves backup.")
    p_p_link.add_argument("--no-backup-on-launch", action="store_true", help="Disable automatic pre-launch saves backup.")
    p_p_link.add_argument("--clear-cache-on-launch", action="store_true", help="Clear stale cache on launch (default).")
    p_p_link.add_argument("--no-clear-cache", action="store_true", help="Skip clearing stale cache on launch.")
    p_p_link.set_defaults(handler=_cmd_profile)

    p_p_list = prof_sub.add_parser("list", parents=[common], help="List saved profiles.")
    p_p_list.set_defaults(handler=_cmd_profile)

    p_p_show = prof_sub.add_parser("show", parents=[common], help="Show mods and launch preset for a profile.")
    p_p_show.add_argument("name", help="Profile name.")
    p_p_show.set_defaults(handler=_cmd_profile)

    p_p_use = prof_sub.add_parser("use", parents=[common], help="Switch active Mods/ symlinks to a saved profile.")
    p_p_use.add_argument("name", help="Profile name.")
    p_p_use.add_argument(
        "--no-clear-cache",
        action="store_true",
        help="Do not delete localthumbcache.package when switching profiles.",
    )
    p_p_use.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_p_use.set_defaults(handler=_cmd_profile)

    p_p_play = prof_sub.add_parser(
        "play",
        parents=[common],
        help="Switch to a saved profile, apply its Save & Pack preset, and launch The Sims 4.",
    )
    p_p_play.add_argument("name", help="Profile name to switch to and launch.")
    p_p_play.add_argument("--clear-cache", action="store_true", help="Force-clear all Sims 4 cache files.")
    p_p_play.add_argument("--no-clear-cache", action="store_true", help="Skip clearing stale cache.")
    p_p_play.add_argument("--no-backup", action="store_true", help="Skip automatic pre-launch saves backup.")
    p_p_play.add_argument("--no-disable-packs", action="store_true", help="Launch with all packs enabled.")
    p_p_play.add_argument("--extra-arg", action="append", help="Additional launch argument (repeatable).")
    p_p_play.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_p_play.add_argument("--dry-run", action="store_true", help="Preview profile switch and launch command only.")
    p_p_play.set_defaults(handler=_cmd_profile)

    p_p_del = prof_sub.add_parser("delete", parents=[common], help="Delete a saved profile.")
    p_p_del.add_argument("name", help="Profile name.")
    p_p_del.set_defaults(handler=_cmd_profile)

    # export / restore (portable lockfile & curated Markdown collection)
    p_export = sub.add_parser(
        "export",
        parents=[common],
        help="Export a portable JSON lockfile or shareable Markdown modlist (full setup or curated subset).",
    )
    p_export.add_argument("slugs", nargs="*", help="Optional subset of mod slugs to export as a curated collection.")
    p_export.add_argument("-o", "--output", help="Write output to path (default: stdout).")
    p_export.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Output format: portable 'json' lockfile (default) or shareable 'markdown' modlist.",
    )
    p_export.add_argument("--category", help="Filter exported mods to specific category/categories.")
    p_export.add_argument("--title", help="Optional collection title (used in Markdown & lockfile metadata).")
    p_export.add_argument("--description", help="Optional collection description.")
    p_export.add_argument("--enabled-only", action="store_true", help="Only include enabled mods.")
    p_export.add_argument("--profile", help="Export enabled states from a specific saved profile.")
    p_export.set_defaults(handler=_cmd_export)

    p_restore = sub.add_parser(
        "restore",
        parents=[common],
        help="Restore mods and enabled states from a portable LlamaPkg lockfile.",
    )
    p_restore.add_argument("lockfile", help="Path to exported lockfile JSON.")
    p_restore.add_argument("--dry-run", action="store_true", help="Preview restore actions without changes.")
    p_restore.add_argument(
        "--open",
        action="store_true",
        help="Open browser pages for manual-download mods and watch ~/Downloads.",
    )
    p_restore.add_argument(
        "--no-wait",
        action="store_true",
        help="With --open, launch browser pages without waiting.",
    )
    p_restore.add_argument("--downloads-dir", help="Override browser Downloads folder.")
    p_restore.add_argument(
        "--wait-timeout",
        type=float,
        default=180.0,
        help="Seconds to wait per manual download with --open (default: 180).",
    )
    p_restore.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_restore.set_defaults(handler=_cmd_restore)

    # logs (lastException inspector)
    p_logs = sub.add_parser(
        "logs",
        parents=[common],
        help="Inspect Sims 4 lastException/lastUIException logs and attribute failing mods.",
    )
    p_logs.add_argument("--list", action="store_true", help="List available Sims 4 exception/crash logs.")
    p_logs.add_argument("--file", help="Inspect a specific lastException.txt file path.")
    p_logs.add_argument("--all", action="store_true", help="Show all reports in the file (default: latest 3).")
    p_logs.add_argument(
        "--clear",
        action="store_true",
        help="Delete old lastException/lastUIException/lastCrash logs from The Sims 4 folder.",
    )
    p_logs.set_defaults(handler=_cmd_logs)

    # cache
    p_cache = sub.add_parser("cache", parents=[common], help="Manage Sims 4 cache files.")
    cache_sub = p_cache.add_subparsers(dest="cache_action", required=True)
    p_cache_clear = cache_sub.add_parser(
        "clear",
        parents=[common],
        help="Safely clear localthumbcache.package, avatarcache, cache/, and cachestr/.",
    )
    p_cache_clear.add_argument(
        "--include-logs",
        action="store_true",
        help="Also delete lastException/lastUIException/lastCrash logs.",
    )
    p_cache_clear.add_argument("--dry-run", action="store_true", help="Preview files without deleting.")
    p_cache_clear.set_defaults(handler=_cmd_cache)

    # tray
    p_tray = sub.add_parser(
        "tray",
        parents=[common],
        help="Install and manage Sims 4 Tray/ items (lots, rooms, households).",
    )
    tray_sub = p_tray.add_subparsers(dest="tray_action", required=True)
    p_tray_add = tray_sub.add_parser(
        "add",
        parents=[common],
        help="Extract Tray files from an archive/folder and deploy flat into Tray/.",
    )
    p_tray_add.add_argument("path", help="Path to archive, folder, or single Tray file.")
    p_tray_add.add_argument("--name", help="Override Tray item slug/name.")
    p_tray_add.add_argument("--force", action="store_true", help="Overwrite existing Tray files.")
    p_tray_add.add_argument(
        "--allow-unsafe",
        action="store_true",
        help="Override install-time 3-Layer Security Scanner blocks (only if you fully trust this archive).",
    )
    p_tray_add.set_defaults(handler=_cmd_tray)

    p_tray_list = tray_sub.add_parser("list", parents=[common], help="List installed Tray items.")
    p_tray_list.set_defaults(handler=_cmd_tray)

    p_tray_scan = tray_sub.add_parser(
        "scan",
        parents=[common],
        help="Scan The Sims 4/Tray/ for existing or in-game created lots, rooms, and households.",
    )
    p_tray_scan.set_defaults(handler=_cmd_tray)

    p_tray_cc = tray_sub.add_parser(
        "cc",
        parents=[common],
        help="Inspect a Tray Lot, Room, or Household to find all Custom Content .package files it uses.",
    )
    p_tray_cc.add_argument("slug", help="Tracked Tray item slug (run `llamapkg tray scan` first).")
    p_tray_cc.add_argument(
        "--include-disabled",
        action="store_true",
        help="Also match against disabled mods stored in staging.",
    )
    p_tray_cc.set_defaults(handler=_cmd_tray)

    p_tray_exp = tray_sub.add_parser(
        "export",
        parents=[common],
        help="Export a Tray item and its used Custom Content .package files into a shareable .zip.",
    )
    p_tray_exp.add_argument("slug", help="Tracked Tray item slug to export.")
    p_tray_exp.add_argument(
        "output",
        nargs="?",
        help="Destination .zip file path (default: ./<slug>-tray-export.zip).",
    )
    p_tray_exp.add_argument(
        "--no-cc",
        action="store_true",
        help="Export only the Tray files without bundling matched CC .package files.",
    )
    p_tray_exp.add_argument(
        "--include-disabled",
        action="store_true",
        help="Also include matched CC from disabled staged mods.",
    )
    p_tray_exp.set_defaults(handler=_cmd_tray)

    p_tray_rm = tray_sub.add_parser("remove", parents=[common], help="Remove installed Tray item(s).")
    p_tray_rm.add_argument("slugs", nargs="+", help="Installed Tray item slug(s) to remove.")
    p_tray_rm.add_argument(
        "--permanent",
        action="store_true",
        help="Permanently delete instead of moving to recoverable Trash.",
    )
    p_tray_rm.set_defaults(handler=_cmd_tray)

    # trash
    p_trash = sub.add_parser(
        "trash",
        parents=[common],
        help="List, restore, purge, or empty recoverable deleted mods and Tray items.",
    )
    trash_sub = p_trash.add_subparsers(dest="trash_action", required=True)
    p_tr_list = trash_sub.add_parser("list", parents=[common], help="List items currently in Trash.")
    p_tr_list.set_defaults(handler=_cmd_trash)

    p_tr_rest = trash_sub.add_parser(
        "restore",
        parents=[common],
        help="Restore trashed mod(s) or Tray item(s) by Trash ID or slug.",
    )
    p_tr_rest.add_argument("targets", nargs="+", help="Trash ID(s) or slug(s) to restore.")
    p_tr_rest.add_argument("--force", action="store_true", help="Overwrite conflicting unmanaged files.")
    p_tr_rest.set_defaults(handler=_cmd_trash)

    p_tr_purge = trash_sub.add_parser(
        "purge",
        parents=[common],
        help="Permanently delete specific item(s) from Trash.",
    )
    p_tr_purge.add_argument("targets", nargs="+", help="Trash ID(s) or slug(s) to purge permanently.")
    p_tr_purge.set_defaults(handler=_cmd_trash)

    p_tr_empty = trash_sub.add_parser(
        "empty",
        parents=[common],
        help="Permanently delete all items in Trash.",
    )
    p_tr_empty.set_defaults(handler=_cmd_trash)

    # rollback (Pre-Update Version Rollback)
    p_rb = sub.add_parser(
        "rollback",
        parents=[common],
        help="List, apply, or clear automatic pre-update mod version rollback snapshots.",
    )
    rb_sub = p_rb.add_subparsers(dest="rollback_action", required=True)

    p_rb_list = rb_sub.add_parser(
        "list",
        parents=[common],
        help="List stored pre-update version rollback snapshots (all mods or one slug).",
    )
    p_rb_list.add_argument("slug", nargs="?", help="Optional mod slug to filter snapshots.")
    p_rb_list.set_defaults(handler=_cmd_rollback)

    p_rb_apply = rb_sub.add_parser(
        "apply",
        parents=[common],
        help="Roll back an updated mod to its previous captured version (or a specific snapshot ID).",
    )
    p_rb_apply.add_argument("slug", help="Mod slug to roll back.")
    p_rb_apply.add_argument(
        "snapshot_id",
        nargs="?",
        help="Optional snapshot ID, prefix, or saved version (defaults to the most recent snapshot).",
    )
    p_rb_apply.add_argument(
        "--no-clear-cache",
        action="store_true",
        help="Do not delete localthumbcache.package after rolling back.",
    )
    p_rb_apply.add_argument(
        "--no-snapshot-current",
        action="store_true",
        help="Do not keep a rollback snapshot of the currently active version before reverting.",
    )
    p_rb_apply.add_argument("--force", action="store_true", help="Overwrite conflicting unmanaged files.")
    p_rb_apply.set_defaults(handler=_cmd_rollback)

    p_rb_del = rb_sub.add_parser(
        "delete",
        parents=[common],
        help="Permanently delete one stored rollback snapshot.",
    )
    p_rb_del.add_argument("slug", help="Mod slug.")
    p_rb_del.add_argument("snapshot_id", help="Snapshot ID, prefix, or saved version.")
    p_rb_del.set_defaults(handler=_cmd_rollback)

    p_rb_clear = rb_sub.add_parser(
        "clear",
        parents=[common],
        help="Clear stored rollback snapshots (for one mod or all mods) to reclaim disk space.",
    )
    p_rb_clear.add_argument("slug", nargs="?", help="Optional mod slug (omit to clear across all mods).")
    p_rb_clear.add_argument(
        "--keep",
        type=int,
        default=0,
        help="Keep the N newest snapshots per mod (default: 0 = delete all).",
    )
    p_rb_clear.set_defaults(handler=_cmd_rollback)

    # insights (Library Insights & Storage Breakdown)
    p_ins = sub.add_parser(
        "insights",
        parents=[common],
        help="Show Mods & Tray disk usage, largest files, script vs. CC breakdown, reclaimable space, and health score.",
    )
    p_ins.add_argument(
        "--top",
        type=int,
        default=12,
        help="Number of largest files to list (default: 12).",
    )
    p_ins.add_argument(
        "--no-doctor",
        action="store_true",
        help="Skip running Doctor checks when computing the health score.",
    )
    p_ins.set_defaults(handler=_cmd_insights)

    # collection (Shareable .llamapack Mod Collections)
    p_coll = sub.add_parser(
        "collection",
        parents=[common],
        help="Export, inspect, and import shareable creator-friendly `.llamapack` mod collections.",
    )
    coll_sub = p_coll.add_subparsers(dest="collection_action", required=True)

    p_c_exp = coll_sub.add_parser(
        "export",
        parents=[common],
        help="Export a lightweight `.llamapack` mod collection (links & metadata only, never mod files).",
    )
    p_c_exp.add_argument("output", help="Destination path (`.llamapack` appended automatically if omitted).")
    p_c_exp.add_argument("slugs", nargs="*", help="Optional subset of mod slugs to include.")
    p_c_exp.add_argument("--title", help="Collection title.")
    p_c_exp.add_argument("--author", help="Collection author / creator handle.")
    p_c_exp.add_argument("--description", help="Short collection description.")
    p_c_exp.add_argument("--tags", help="Comma-separated collection tags (e.g. realism,maxis-match).")
    p_c_exp.add_argument("--profile", help="Export mods from a saved profile.")
    p_c_exp.add_argument("--category", help="Filter mods by category.")
    p_c_exp.add_argument("--enabled-only", action="store_true", help="Include only enabled mods.")
    p_c_exp.set_defaults(handler=_cmd_collection)

    p_c_insp = coll_sub.add_parser(
        "inspect",
        parents=[common],
        help="Preview a `.llamapack` collection against your currently installed mods.",
    )
    p_c_insp.add_argument("file", help="Path to `.llamapack` file.")
    p_c_insp.set_defaults(handler=_cmd_collection)

    p_c_imp = coll_sub.add_parser(
        "import",
        parents=[common],
        help="Import a `.llamapack` collection (apply curated metadata and/or open creator download links).",
    )
    p_c_imp.add_argument("file", help="Path to `.llamapack` file.")
    p_c_imp.add_argument(
        "--apply-metadata",
        action="store_true",
        help="Apply curated categories, priorities, notes, dependencies, and alt-links to matching installed mods.",
    )
    p_c_imp.add_argument(
        "--open-links",
        action="store_true",
        help="Open creator download pages in your browser for missing mods.",
    )
    p_c_imp.set_defaults(handler=_cmd_collection)

    # self-update (Opt-In GitHub Releases check)
    p_su = sub.add_parser(
        "self-update",
        parents=[common],
        help="Check GitHub Releases for a newer LlamaPkg version (respects stable/nightly channel).",
    )
    p_su.add_argument(
        "--channel",
        choices=VALID_UPDATE_CHANNELS,
        help="Override configured update channel ('stable' or 'nightly').",
    )
    p_su.add_argument(
        "--refresh",
        action="store_true",
        help="Bypass the local 12-hour cache and query GitHub Releases live.",
    )
    p_su.set_defaults(handler=_cmd_self_update)

    # completion
    p_open = sub.add_parser(
        "open",
        parents=[common],
        help="Open Mods/, Tray/, game data, staging, or config folder in the default file manager.",
    )
    p_open.add_argument(
        "target",
        nargs="?",
        default="mods",
        choices=("mods", "tray", "saves", "game", "staging", "config"),
        help="Folder to open (default: mods).",
    )
    p_open.add_argument(
        "--print-only",
        action="store_true",
        help="Print the resolved folder path without launching the file manager.",
    )
    p_open.set_defaults(handler=_cmd_open)

    p_comp = sub.add_parser(
        "completion",
        parents=[common],
        help="Generate shell tab-completion script (bash, zsh, or fish).",
    )
    p_comp.add_argument("shell", choices=SUPPORTED_SHELLS, help="Target shell.")
    p_comp.set_defaults(handler=_cmd_completion)

    # tui
    p_tui = sub.add_parser(
        "tui",
        parents=[common],
        help="Launch the zero-dependency curses terminal UI.",
    )
    p_tui.set_defaults(handler=_cmd_tui)

    # gui
    p_gui = sub.add_parser(
        "gui",
        parents=[common],
        help="Launch the native desktop GUI (Qt6 or GTK4/libadwaita).",
    )
    p_gui.add_argument(
        "--toolkit",
        choices=VALID_GUI_TOOLKITS,
        help="Override GUI toolkit (auto, qt, or gtk; defaults to ui.toolkit in config.toml).",
    )
    p_gui.add_argument(
        "--check-toolkits",
        action="store_true",
        help="Report installed GUI/TUI toolkits and exit without opening a window.",
    )
    p_gui.set_defaults(handler=_cmd_gui)

    # category
    p_cat = sub.add_parser(
        "category",
        parents=[common],
        help="Categorize mods (gameplay, bug-fix, utility, library, cas, build-buy, etc.).",
    )
    cat_sub = p_cat.add_subparsers(dest="category_action", required=True)
    p_cat_set = cat_sub.add_parser("set", parents=[common], help="Replace category/categories on one or more mods.")
    p_cat_set.add_argument("category", help="Category name(s), comma-separated (e.g. utility,bug-fix).")
    p_cat_set.add_argument("slugs", nargs="+", help="Installed mod slug(s) to categorize.")
    p_cat_set.set_defaults(handler=_cmd_category)

    p_cat_add = cat_sub.add_parser("add", parents=[common], help="Add category/categories to one or more mods.")
    p_cat_add.add_argument("category", help="Category name(s) to append, comma-separated.")
    p_cat_add.add_argument("slugs", nargs="+", help="Installed mod slug(s) to update.")
    p_cat_add.set_defaults(handler=_cmd_category)

    p_cat_rm = cat_sub.add_parser("remove", parents=[common], help="Remove specific category/categories from mod(s).")
    p_cat_rm.add_argument("category", help="Category name(s) to remove, comma-separated.")
    p_cat_rm.add_argument("slugs", nargs="+", help="Installed mod slug(s) to update.")
    p_cat_rm.set_defaults(handler=_cmd_category)

    p_cat_clear = cat_sub.add_parser("clear", parents=[common], help="Remove all categories from one or more mods.")
    p_cat_clear.add_argument("slugs", nargs="+", help="Installed mod slug(s) to uncategorize.")
    p_cat_clear.set_defaults(handler=_cmd_category)

    p_cat_list = cat_sub.add_parser("list", parents=[common], help="List categories and mod counts.")
    p_cat_list.set_defaults(handler=_cmd_category)

    # enable / disable
    p_enable = sub.add_parser("enable", parents=[common], help="Link staged mod(s) into Mods/.")
    p_enable.add_argument("slugs", nargs="*", help="Installed mod slug(s) to enable.")
    p_enable.add_argument("--all", action="store_true", help="Enable all currently disabled mods.")
    p_enable.add_argument("-c", "--category", help="Enable all disabled mods in this category.")
    p_enable.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_enable.set_defaults(handler=lambda a, p, c: _cmd_toggle(a, p, c, enable=True))

    p_disable = sub.add_parser(
        "disable",
        parents=[common],
        help="Unlink mod(s) from Mods/ without deleting staged files.",
    )
    p_disable.add_argument("slugs", nargs="*", help="Installed mod slug(s) to disable.")
    p_disable.add_argument("--all", action="store_true", help="Disable all currently enabled mods.")
    p_disable.add_argument("-c", "--category", help="Disable all enabled mods in this category.")
    p_disable.add_argument(
        "--cascade",
        action="store_true",
        help="Also disable any enabled mods that transitively require the disabled mod(s).",
    )
    p_disable.set_defaults(handler=lambda a, p, c: _cmd_toggle(a, p, c, enable=False))

    # remove
    p_remove = sub.add_parser("remove", parents=[common], help="Remove installed mod(s).")
    p_remove.add_argument("slugs", nargs="+", help="Installed mod slug(s) to remove.")
    p_remove.add_argument("--keep-staged", action="store_true", help="Keep files in ~/.local/share/llamapkg/staging/.")
    p_remove.add_argument(
        "--permanent",
        action="store_true",
        help="Permanently delete staged files instead of moving to recoverable Trash.",
    )
    p_remove.set_defaults(handler=_cmd_remove)

    # list / info
    p_list = sub.add_parser("list", parents=[common], help="List installed mods.")
    state_grp = p_list.add_mutually_exclusive_group()
    state_grp.add_argument("--enabled", action="store_true", help="Show only enabled mods.")
    state_grp.add_argument("--disabled", action="store_true", help="Show only disabled mods.")
    p_list.add_argument("--provider", help="Filter by source provider (e.g. local, curseforge, patreon, web).")
    p_list.add_argument(
        "-c",
        "--category",
        help="Filter by category (e.g. gameplay, bug-fix, utility, library, or uncategorized).",
    )
    p_list.add_argument(
        "-s",
        "--search",
        help="Filter by mod name, slug, category, provider, or inner .package/.ts4script filename.",
    )
    p_list.set_defaults(handler=_cmd_list)

    p_info = sub.add_parser("info", parents=[common], help="Show detailed metadata and files for a mod.")
    p_info.add_argument("slug", help="Installed mod slug.")
    p_info.set_defaults(handler=_cmd_info)

    # doctor
    p_doctor = sub.add_parser(
        "doctor",
        parents=[common],
        help="Flag nested scripts, dupes, Resource.cfg issues, stale cache, and Options.ini.",
    )
    p_doctor.add_argument(
        "--fix",
        action="store_true",
        help="Apply all safe fixes (stale cache, Resource.cfg, and empty folders in Mods/).",
    )
    p_doctor.add_argument("--fix-cache", action="store_true", help="Delete stale localthumbcache.package.")
    p_doctor.add_argument(
        "--fix-resource-cfg",
        action="store_true",
        help="Create or repair Mods/Resource.cfg with standard depth-5 rules.",
    )
    p_doctor.add_argument(
        "--fix-empty-dirs",
        action="store_true",
        help="Remove leftover empty subdirectories inside Mods/.",
    )
    p_doctor.add_argument(
        "--fix-options",
        action="store_true",
        help="Re-enable Custom Content & Script Mods in The Sims 4/Options.ini (with .bak backup).",
    )
    p_doctor.set_defaults(handler=_cmd_doctor)

    # conflicts (DBPF 2.1 resource override detector)
    p_conflicts = sub.add_parser(
        "conflicts",
        parents=[common],
        help="Scan DBPF .package indexes for overlapping Sims 4 resource (TGI) overrides.",
    )
    p_conflicts.add_argument(
        "slugs",
        nargs="*",
        help="Optional mod slug(s) to focus conflict results on.",
    )
    p_conflicts.add_argument(
        "--include-metadata",
        action="store_true",
        help="Include harmless NameMap/Manifest metadata resources.",
    )
    p_conflicts.add_argument(
        "--include-internal",
        action="store_true",
        help="Include overrides between two .package files owned by the same mod.",
    )
    p_conflicts.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="List exact conflicting TGI (Type:Group:Instance) resource IDs.",
    )
    p_conflicts.set_defaults(handler=_cmd_conflicts)

    # priority (Load-Order / Override Priority Rules & Resource.cfg Conflict Resolution)
    p_prio = sub.add_parser(
        "priority",
        parents=[common],
        help="Manage Sims 4 Resource.cfg load-order override priorities and resolve .package conflicts.",
    )
    prio_sub = p_prio.add_subparsers(dest="priority_action", required=True)

    p_prio_list = prio_sub.add_parser(
        "list",
        parents=[common],
        help="List mods with custom load-order override priorities.",
    )
    p_prio_list.add_argument(
        "--all",
        action="store_true",
        help="Include mods at the default Priority 500.",
    )
    p_prio_list.set_defaults(handler=_cmd_priority)

    p_prio_set = prio_sub.add_parser(
        "set",
        parents=[common],
        help="Assign a numeric Sims 4 Priority (100-9999; default 500; higher wins) and sync Resource.cfg.",
    )
    p_prio_set.add_argument("slug", help="Installed mod slug.")
    p_prio_set.add_argument("priority", type=int, help="Numeric Priority (100-9999; higher overrides lower).")
    p_prio_set.set_defaults(handler=_cmd_priority)

    p_prio_reset = prio_sub.add_parser(
        "reset",
        parents=[common],
        help="Reset a mod (or --all mods) back to default Priority 500.",
    )
    p_prio_reset.add_argument("slug", nargs="?", help="Installed mod slug to reset.")
    p_prio_reset.add_argument("--all", action="store_true", help="Reset all mods to default Priority 500.")
    p_prio_reset.set_defaults(handler=_cmd_priority)

    p_prio_resolve = prio_sub.add_parser(
        "resolve",
        parents=[common],
        help="Make <winner> override <loser> by raising its Resource.cfg Priority automatically.",
    )
    p_prio_resolve.add_argument("winner", help="Mod slug that should win the override conflict.")
    p_prio_resolve.add_argument("loser", help="Mod slug that should yield to the winner.")
    p_prio_resolve.set_defaults(handler=_cmd_priority)

    p_prio_sync = prio_sub.add_parser(
        "sync",
        parents=[common],
        help="Write/sync LlamaPkg's managed load-order priority rules into Mods/Resource.cfg.",
    )
    p_prio_sync.set_defaults(handler=_cmd_priority)

    # bundle (Reversible DBPF 2.1 .package CC Bundler)
    p_bundle = sub.add_parser(
        "bundle",
        parents=[common],
        help="Reversibly merge multiple pure-.package CC mods into one fast-loading DBPF 2.1 .package.",
    )
    bundle_sub = p_bundle.add_subparsers(dest="bundle_action", required=True)

    p_b_list = bundle_sub.add_parser("list", parents=[common], help="List active reversible CC bundles.")
    p_b_list.set_defaults(handler=_cmd_bundle)

    p_b_show = bundle_sub.add_parser("show", parents=[common], help="Show members and stats for a CC bundle.")
    p_b_show.add_argument("bundle", help="Bundle slug.")
    p_b_show.set_defaults(handler=_cmd_bundle)

    p_b_create = bundle_sub.add_parser(
        "create",
        parents=[common],
        help="Merge >=2 pure-.package CC mods into a reversible bundle (disables originals safely).",
    )
    p_b_create.add_argument("name", help="Display name / slug for the new CC bundle.")
    p_b_create.add_argument("slugs", nargs="*", help="Installed pure-.package mod slugs to merge.")
    p_b_create.add_argument(
        "--all-category",
        help="Automatically include all eligible pure-.package mods in the given category (e.g. cas, build-buy).",
    )
    p_b_create.add_argument("--category", help="Optional comma-separated categories for the bundle mod.")
    p_b_create.add_argument("--replace", action="store_true", help="Overwrite an existing bundle with the same slug.")
    p_b_create.set_defaults(handler=_cmd_bundle)

    p_b_rebuild = bundle_sub.add_parser(
        "rebuild",
        parents=[common],
        help="Re-merge an existing CC bundle from its members' latest staged .package files.",
    )
    p_b_rebuild.add_argument("bundle", help="Bundle slug to rebuild.")
    p_b_rebuild.set_defaults(handler=_cmd_bundle)

    p_b_unmerge = bundle_sub.add_parser(
        "unmerge",
        parents=[common],
        help="Remove a merged CC bundle and restore its original individual mods in Mods/.",
    )
    p_b_unmerge.add_argument("bundle", help="Bundle slug to unmerge.")
    p_b_unmerge.set_defaults(handler=_cmd_bundle)

    # api check
    p_api = sub.add_parser("api", parents=[common], help="Remote API diagnostics.")
    api_sub = p_api.add_subparsers(dest="api_action", required=True)
    p_api_check = api_sub.add_parser(
        "check",
        parents=[common],
        help="Report actual HTTP status, headers, endpoint, and diagnosis.",
    )
    p_api_check.add_argument(
        "provider",
        nargs="?",
        default="curseforge",
        help="Provider to check (curseforge, patreon, itch, web, or virustotal; default: curseforge).",
    )
    p_api_check.add_argument(
        "--url",
        help="Optional specific website/feed/manifest/archive URL to probe transparently.",
    )
    p_api_check.set_defaults(handler=_cmd_api_check)

    # search / install / update
    p_search = sub.add_parser("search", parents=[common], help="Search remote provider for Sims 4 mods.")
    p_search.add_argument("query", help="Search query.")
    p_search.add_argument("--provider", default="curseforge", help="Provider name (default: curseforge).")
    p_search.add_argument("--limit", type=int, default=10, help="Maximum results (default: 10).")
    p_search.set_defaults(handler=_cmd_search)

    p_install = sub.add_parser("install", parents=[common], help="Download and install a mod from a remote provider.")
    p_install.add_argument(
        "mod_id",
        help="Provider mod ID (CurseForge numeric ID, or an http(s):// URL for custom websites).",
    )
    p_install.add_argument(
        "--provider",
        default="curseforge",
        help="Provider name (curseforge, patreon, web; auto-selects web for http(s):// URLs).",
    )
    p_install.add_argument("--file-id", help="Specific file ID to install (default: latest).")
    p_install.add_argument("--name", help="Override local package slug.")
    p_install.add_argument(
        "-c",
        "--category",
        action="append",
        help="Category label(s), comma-separated or repeated (overrides automatic CurseForge mapping).",
    )
    p_install.add_argument(
        "--file-pattern",
        help="Optional Downloads filename glob when installing a webpage via --open.",
    )
    p_install.add_argument("--disabled", action="store_true", help="Stage without enabling.")
    p_install.add_argument("--flat", action="store_true", help="Deploy directly into Mods/ without a <slug> subfolder.")
    p_install.add_argument("--force", action="store_true", help="Overwrite unmanaged files in Mods/.")
    p_install.add_argument("--replace", action="store_true", help="Replace existing mod with the same slug.")
    p_install.add_argument(
        "--open",
        action="store_true",
        help="For manual-download mods, open the official page in your browser and watch Downloads.",
    )
    p_install.add_argument(
        "--no-wait",
        action="store_true",
        help="With --open, launch the browser page and exit immediately without waiting.",
    )
    p_install.add_argument("--downloads-dir", help="Override browser Downloads folder to scan/watch.")
    p_install.add_argument(
        "--wait-timeout",
        type=float,
        default=180.0,
        help="Seconds to wait for a manual download with --open (default: 180).",
    )
    p_install.set_defaults(handler=_cmd_install)

    p_update = sub.add_parser("update", parents=[common], help="Check for and apply updates for remote-tracked mods.")
    p_update.add_argument("slugs", nargs="*", help="Optional mod slug(s) to check (default: all remote mods).")
    p_update.add_argument("--check-only", action="store_true", help="Only check for updates without downloading.")
    p_update.add_argument(
        "--changelog",
        action="store_true",
        help="Fetch and display release notes / changelogs (including CurseForge file changelogs) before applying.",
    )
    p_update.add_argument(
        "--check-alt",
        action="store_true",
        help="Also probe secondary/alternate mod links (creator sites, Patreon) to spot early hotfixes.",
    )
    p_update.add_argument(
        "--notify",
        action="store_true",
        help="Send a native Linux desktop notification (notify-send) if mod updates or a new EA patch are detected.",
    )
    p_update.add_argument("--force", action="store_true", help="Overwrite unmanaged files during update.")
    p_update.add_argument(
        "--open",
        action="store_true",
        help="For manual-download updates, open the official page in your browser and watch Downloads.",
    )
    p_update.add_argument(
        "--no-wait",
        action="store_true",
        help="With --open, launch browser tabs for manual updates without waiting.",
    )
    p_update.add_argument("--downloads-dir", help="Override browser Downloads folder to scan/watch.")
    p_update.add_argument(
        "--wait-timeout",
        type=float,
        default=180.0,
        help="Seconds to wait per manual download with --open (default: 180).",
    )
    p_update.set_defaults(handler=_cmd_update)

    p_import_dl = sub.add_parser(
        "import-downloads",
        parents=[common],
        help="Scan ~/Downloads for hash-verified updates for tracked manual-download mods.",
    )
    p_import_dl.add_argument("slugs", nargs="*", help="Optional mod slug(s) to check (default: all remote mods).")
    p_import_dl.add_argument("--downloads-dir", help="Override browser Downloads folder to scan.")
    p_import_dl.add_argument("--force", action="store_true", help="Overwrite unmanaged files during import.")
    p_import_dl.set_defaults(handler=_cmd_import_downloads)

    p_match_cf = sub.add_parser(
        "match-curseforge",
        parents=[common],
        help="Auto-match local/adopted mods against CurseForge by MurmurHash2 file fingerprint.",
    )
    p_match_cf.add_argument(
        "slugs",
        nargs="*",
        help="Optional mod slug(s) to scan (default: all unlinked local mods).",
    )
    p_match_cf.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview CurseForge fingerprint matches without saving links.",
    )
    p_match_cf.add_argument(
        "--include-linked",
        action="store_true",
        help="Also scan mods that are already linked to a remote provider.",
    )
    p_match_cf.add_argument(
        "--no-categories",
        action="store_true",
        help="Do not auto-fill empty mod categories from matched CurseForge metadata.",
    )
    p_match_cf.set_defaults(handler=_cmd_match_curseforge)

    p_dups = sub.add_parser(
        "duplicates",
        parents=[common],
        help="Find exact-content (SHA-256) and same-filename duplicate mod files and safely clean them up.",
    )
    dups_mode = p_dups.add_mutually_exclusive_group()
    dups_mode.add_argument("--exact-only", action="store_true", help="Show only exact SHA-256 content duplicates.")
    dups_mode.add_argument("--filename-only", action="store_true", help="Show only same-filename collisions.")
    p_dups.add_argument(
        "--include-disabled",
        action="store_true",
        help="Also include disabled managed mods stored in staging.",
    )
    p_dups.add_argument(
        "--trash-recommended",
        action="store_true",
        help="Safely move recommended non-kept exact duplicates to recoverable Trash.",
    )
    p_dups.add_argument("--dry-run", action="store_true", help="Preview --trash-recommended without deleting.")
    p_dups.add_argument(
        "--permanent",
        action="store_true",
        help="With --trash-recommended, permanently delete instead of moving to Trash.",
    )
    p_dups.set_defaults(handler=_cmd_duplicates)

    p_poly = sub.add_parser(
        "poly-scan",
        parents=[common],
        help="Scan CAS (GEOM) and Build/Buy (MLOD) .package meshes for high polygon counts.",
    )
    p_poly.add_argument(
        "slugs",
        nargs="*",
        help="Optional mod slug(s) to focus polygon scanning on.",
    )
    p_poly.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_HIGH_POLY_THRESHOLD,
        help=f"Polygon warning threshold for peak LOD0 mesh (default: {DEFAULT_HIGH_POLY_THRESHOLD}).",
    )
    p_poly.add_argument(
        "--all",
        action="store_true",
        help="Include all mesh packages even when below the polygon threshold.",
    )
    p_poly.set_defaults(handler=_cmd_poly_scan)

    # packs (Sims 4 Pack Disabler / -disablepacks:... helper)
    p_packs = sub.add_parser(
        "packs",
        parents=[common],
        help="Manage disabled Sims 4 packs and generate the Steam `-disablepacks:...` Launch Options flag.",
    )
    packs_sub = p_packs.add_subparsers(dest="packs_action", required=True)
    p_pk_list = packs_sub.add_parser("list", parents=[common], help="List Sims 4 packs and disabled state.")
    p_pk_list.add_argument("--kind", help="Filter by kind (expansion, game, stuff, kit, or EP/GP/SP).")
    p_pk_list.add_argument("--disabled-only", action="store_true", help="Show only currently disabled packs.")
    p_pk_list.set_defaults(handler=_cmd_packs)

    p_pk_flag = packs_sub.add_parser(
        "flag",
        parents=[common],
        help="Print the exact `-disablepacks:...` Steam Launch Options flag.",
    )
    p_pk_flag.set_defaults(handler=_cmd_packs)

    p_pk_dis = packs_sub.add_parser("disable", parents=[common], help="Add pack code(s) to `-disablepacks:...`.")
    p_pk_dis.add_argument("codes", nargs="+", help="Pack code(s), e.g. GP09 EP09 SP22.")
    p_pk_dis.set_defaults(handler=_cmd_packs)

    p_pk_en = packs_sub.add_parser("enable", parents=[common], help="Re-enable pack code(s) or --all.")
    p_pk_en.add_argument("codes", nargs="*", help="Pack code(s) to re-enable.")
    p_pk_en.add_argument("--all", action="store_true", help="Re-enable all disabled packs.")
    p_pk_en.set_defaults(handler=_cmd_packs)

    p_pk_set = packs_sub.add_parser("set", parents=[common], help="Replace disabled pack list with given code(s).")
    p_pk_set.add_argument("codes", nargs="*", help="Pack code(s) to disable (omit to clear all).")
    p_pk_set.set_defaults(handler=_cmd_packs)

    # saves (The Sims 4/saves/ backup & rollback)
    p_saves = sub.add_parser(
        "saves",
        parents=[common],
        help="Snapshot, list, restore, and delete compressed backups of The Sims 4/saves/.",
    )
    saves_sub = p_saves.add_subparsers(dest="saves_action", required=True)
    p_sv_list = saves_sub.add_parser("list", parents=[common], help="List live save slots and stored backups.")
    p_sv_list.set_defaults(handler=_cmd_saves)

    p_sv_bak = saves_sub.add_parser("backup", parents=[common], help="Create a compressed backup of saves/.")
    p_sv_bak.add_argument("label", nargs="?", help="Optional descriptive label (e.g. 'Before Patch').")
    p_sv_bak.add_argument(
        "--primary-only",
        action="store_true",
        help="Only back up primary Slot_*.save files (skip .ver0-.ver4 rolling backups).",
    )
    p_sv_bak.set_defaults(handler=_cmd_saves)

    p_sv_rest = saves_sub.add_parser(
        "restore",
        parents=[common],
        help="Roll back The Sims 4/saves/ to a stored backup (creates an automatic safety backup first).",
    )
    p_sv_rest.add_argument("backup", help="Backup ID, unique prefix, or label.")
    p_sv_rest.add_argument(
        "--no-safety-backup",
        action="store_true",
        help="Skip creating an automatic pre-restore safety snapshot of current saves.",
    )
    p_sv_rest.set_defaults(handler=_cmd_saves)

    p_sv_del = saves_sub.add_parser("delete", parents=[common], help="Delete a stored save backup.")
    p_sv_del.add_argument("backup", help="Backup ID, unique prefix, or label.")
    p_sv_del.set_defaults(handler=_cmd_saves)

    # play (Launch The Sims 4 via Steam with -disablepacks:... & stale cache cleanup)
    p_play = sub.add_parser(
        "play",
        parents=[common],
        help="Launch The Sims 4 via Steam (optionally switching to a Save-Linked Profile & Launch Preset).",
    )
    p_play.add_argument(
        "--profile",
        help="Switch to a saved profile and apply its Save & Pack launch preset before starting.",
    )
    p_play.add_argument(
        "--clear-cache",
        action="store_true",
        help="Force-clear all Sims 4 cache files before launching.",
    )
    p_play.add_argument(
        "--no-auto-cache",
        action="store_true",
        help="Do not automatically delete stale localthumbcache.package before launching.",
    )
    p_play.add_argument(
        "--no-disable-packs",
        action="store_true",
        help="Launch with all installed packs enabled (ignore saved `-disablepacks:...`).",
    )
    p_play.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip automatic pre-launch saves backup when launching with `--profile`.",
    )
    p_play.add_argument(
        "--extra-arg",
        action="append",
        help="Additional launch argument to pass to The Sims 4 (repeatable).",
    )
    p_play.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved Steam launch command without starting the game.",
    )
    p_play.set_defaults(handler=_cmd_play)

    # meta (Mod Notes & Library Dependencies)
    p_meta = sub.add_parser(
        "meta",
        parents=[common],
        help="Set or view personal notes and required library dependencies on an installed mod.",
    )
    p_meta.add_argument("slug", help="Installed mod slug.")
    p_meta.add_argument("--notes", help="Set personal notes for this mod.")
    p_meta.add_argument("--clear-notes", action="store_true", help="Clear personal notes.")
    p_meta.add_argument(
        "--requires",
        action="append",
        help="Set required library slug(s), comma-separated or repeated (e.g. xml-injector).",
    )
    p_meta.add_argument("--clear-requires", action="store_true", help="Clear declared dependencies.")
    p_meta.add_argument("--game-version", help="Stamp the Sims 4 patch version this mod was verified on.")
    p_meta.add_argument("--clear-game-version", action="store_true", help="Clear the stamped Sims 4 patch version.")
    p_meta.add_argument(
        "--add-link",
        action="append",
        help="Add or update a secondary mod link (format: 'Label=https://...' or bare 'https://...').",
    )
    p_meta.add_argument(
        "--remove-link",
        action="append",
        help="Remove an alternate mod link by 1-based index, label, or URL.",
    )
    p_meta.add_argument("--clear-links", action="store_true", help="Clear all alternate mod links.")
    p_meta.set_defaults(handler=_cmd_meta)

    # open-page (Open primary or alternate mod page in browser)
    p_op = sub.add_parser(
        "open-page",
        parents=[common],
        help="Open a mod's primary source page or an alternate link in your browser.",
    )
    p_op.add_argument("slug", help="Installed mod slug.")
    p_op.add_argument(
        "--alt",
        nargs="?",
        const="__FIRST__",
        default=None,
        help="Open an alternate link instead of the primary URL (optional label, URL, or 1-based index).",
    )
    p_op.add_argument("--all", action="store_true", help="Open both the primary URL and all alternate links.")
    p_op.add_argument("--print-only", action="store_true", help="Print the resolved URL(s) instead of opening a browser.")
    p_op.set_defaults(handler=_cmd_open_page)

    # patch-day (Patch Day Safe Mode & GameVersion.txt patch tracker)
    p_pd = sub.add_parser(
        "patch-day",
        parents=[common],
        help="Check GameVersion.txt for Sims 4 patches and disable whole script mods plus dependents.",
    )
    p_pd.add_argument("--status", action="store_true", help="Show detected GameVersion.txt status and exit.")
    p_pd.add_argument("--ack", action="store_true", help="Acknowledge the current Sims 4 GameVersion.txt patch without disabling mods.")
    p_pd.add_argument(
        "--mark-verified",
        action="store_true",
        help="Acknowledge current GameVersion.txt and mark all currently enabled mods verified for it.",
    )
    p_pd.add_argument("--dry-run", action="store_true", help="Preview script mods & cascaded dependents without mutating.")
    p_pd.add_argument("--no-save-profile", action="store_true", help="Skip saving the `pre-patch-day` restore profile.")
    p_pd.add_argument("--no-backup-saves", action="store_true", help="Skip backing up The Sims 4/saves/ first.")
    p_pd.add_argument("--no-clear-cache", action="store_true", help="Skip clearing localthumbcache.package.")
    p_pd.add_argument(
        "--enable-options-ini",
        action="store_true",
        help="Re-enable Custom Content & Script Mods flags in Options.ini after a Sims 4 patch.",
    )
    p_pd.set_defaults(handler=_cmd_patch_day)

    # compat (Patch Compatibility Status Checker — Community Broken-Mod Feeds)
    p_cmp = sub.add_parser(
        "compat",
        parents=[common],
        help="Check installed mods against community broken-mod / patch compatibility JSON feeds.",
    )
    cmp_sub = p_cmp.add_subparsers(dest="compat_action", required=True)
    p_cmp_chk = cmp_sub.add_parser(
        "check",
        parents=[common],
        help="Fetch configured (or explicit) compatibility feeds and report mod statuses.",
    )
    p_cmp_chk.add_argument(
        "--feed",
        action="append",
        help="Optional http(s):// JSON feed URL or local .json file (repeatable; overrides saved feeds).",
    )
    p_cmp_chk.add_argument(
        "--offline",
        action="store_true",
        help="Use only the locally cached compatibility feed without making network requests.",
    )
    p_cmp_chk.add_argument(
        "--only-issues",
        action="store_true",
        help="Display only mods flagged BROKEN or NEEDS UPDATE.",
    )
    p_cmp_chk.set_defaults(handler=_cmd_compat)

    p_cmp_feeds = cmp_sub.add_parser(
        "feeds",
        parents=[common],
        help="List, add, remove, or clear configured Patch Compatibility feed URLs/files.",
    )
    p_cmp_feeds.add_argument("--add", metavar="URL_OR_FILE", help="Add a compatibility JSON feed URL or file path.")
    p_cmp_feeds.add_argument("--remove", metavar="URL_OR_FILE", help="Remove a configured feed URL or file path.")
    p_cmp_feeds.add_argument("--clear", action="store_true", help="Remove all configured compatibility feeds.")
    p_cmp_feeds.set_defaults(handler=_cmd_compat)

    p_cmp_dis = cmp_sub.add_parser(
        "disable-broken",
        parents=[common],
        help="Safely disable all enabled mods flagged BROKEN (plus transitive dependents).",
    )
    p_cmp_dis.add_argument("--feed", action="append", help="Optional http(s):// feed URL or local .json file.")
    p_cmp_dis.add_argument("--offline", action="store_true", help="Use cached compatibility feed only.")
    p_cmp_dis.add_argument("--dry-run", action="store_true", help="Preview which mods would be disabled without mutating.")
    p_cmp_dis.set_defaults(handler=_cmd_compat)

    # security (3-Layer Mod Security Scanner)
    p_sec = sub.add_parser(
        "security",
        parents=[common],
        help="Run the 3-Layer Mod Security Scanner (executables/magic bytes, .ts4script AST/bytecode, optional ClamAV & VirusTotal hash lookup).",
    )
    p_sec.add_argument(
        "path",
        nargs="?",
        help="Optional archive (.zip/.7z/.rar), single file, or folder to scan (defaults to Mods/).",
    )
    p_sec.add_argument(
        "--include-disabled",
        action="store_true",
        help="When scanning Mods/, also inspect staged files of disabled mods.",
    )
    p_sec.add_argument(
        "--clamav",
        action="store_true",
        help="Enable Layer 3A local antivirus scan via clamdscan/clamscan if installed.",
    )
    p_sec.add_argument(
        "--virustotal",
        action="store_true",
        help="Enable Layer 3B privacy-first VirusTotal SHA-256 hash-only lookup (requires VIRUSTOTAL_API_KEY).",
    )
    p_sec.add_argument(
        "--trash",
        action="store_true",
        help="Quarantine critical findings in Mods/ (moves unmanaged files to recoverable Trash & disables flagged managed mods).",
    )
    p_sec.add_argument(
        "--exclude",
        metavar="SLUG",
        help="Add a trusted mod slug or filename pattern (e.g. better-exceptions) to security scan exclusions.",
    )
    p_sec.add_argument(
        "--unexclude",
        metavar="SLUG",
        help="Remove a mod slug or pattern from security scan exclusions.",
    )
    p_sec.add_argument(
        "--list-excluded",
        action="store_true",
        help="List all trusted mods currently excluded from security scans.",
    )
    p_sec.set_defaults(handler=_cmd_security)

    # health (Deep Broken-File & Wrong-Game CC Scanner)
    p_hlth = sub.add_parser(
        "health",
        parents=[common],
        help="Scan Mods/ for wrong-game (Sims 2/3) packages, 0-byte/corrupt files, broken .ts4script zips, and stray archives.",
    )
    p_hlth.add_argument(
        "--include-disabled",
        action="store_true",
        help="Also inspect staged files of currently disabled mods.",
    )
    p_hlth.add_argument(
        "--trash-broken",
        action="store_true",
        help="Move detected broken/wrong-game error items safely into recoverable Trash.",
    )
    p_hlth.add_argument(
        "--include-stray-archives",
        action="store_true",
        help="When used with --trash-broken, also move stray unextracted archives to Trash.",
    )
    p_hlth.add_argument(
        "--permanent",
        action="store_true",
        help="Permanently delete instead of moving to recoverable Trash (only with --trash-broken).",
    )
    p_hlth.set_defaults(handler=_cmd_health)

    # cas-fix (Sims 4 Studio-lite CAS CC Batch Fixer)
    p_cfix = sub.add_parser(
        "cas-fix",
        parents=[common],
        help="Inspect CAS CC flags/swatches and apply safe backed-up batch fixes (Disallow for Random, Gender/Age flags).",
    )
    cfix_sub = p_cfix.add_subparsers(dest="cas_fix_action", required=True)
    p_cf_ins = cfix_sub.add_parser(
        "inspect",
        parents=[common],
        help="Inspect CASP flags, body types, ages, genders, and ARGB swatch colors.",
    )
    p_cf_ins.add_argument("path", nargs="?", help="Optional .package file or folder (defaults to Mods/).")
    p_cf_ins.set_defaults(handler=_cmd_cas_fix)

    p_cf_app = cfix_sub.add_parser(
        "apply",
        parents=[common],
        help="Apply one or more safe CAS CC batch fixes with automatic backup.",
    )
    p_cf_app.add_argument(
        "--fix",
        action="append",
        required=True,
        help="Batch fix ID (repeatable): disallow_random, allow_random, enable_all_genders, enable_teen_to_elder, strip_deprecated.",
    )
    p_cf_app.add_argument(
        "--path",
        action="append",
        help="Optional specific .package file(s) to patch (defaults to all .package files in Mods/).",
    )
    p_cf_app.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files.")
    p_cf_app.add_argument("--no-backup", action="store_true", help="Skip creating an automatic rollback backup.")
    p_cf_app.set_defaults(handler=_cmd_cas_fix)

    cfix_sub.add_parser(
        "backups",
        parents=[common],
        help="List saved CAS batch-fix backups.",
    ).set_defaults(handler=_cmd_cas_fix)

    p_cf_res = cfix_sub.add_parser(
        "restore",
        parents=[common],
        help="Restore original .package files from a CAS batch-fix backup.",
    )
    p_cf_res.add_argument("backup_id", help="Backup ID from `llamapkg cas-fix backups`.")
    p_cf_res.set_defaults(handler=_cmd_cas_fix)

    # cas-check (Missing-Mesh & Required-Pack Warnings for CAS CC)
    p_cas = sub.add_parser(
        "cas-check",
        parents=[common],
        help="Scan CASP .package files for missing custom GEOM meshes (recolors without mesh) and disabled/missing required packs.",
    )
    p_cas.add_argument(
        "--game-install-dir",
        help="Optional path to The Sims 4 install folder (containing EP01/GP01/SP01) to also detect unowned packs.",
    )
    p_cas.set_defaults(handler=_cmd_cas_check)

    # notify (Desktop Notifications & Optional systemd --user Update Timer)
    p_notif = sub.add_parser(
        "notify",
        parents=[common],
        help="Manage background Linux desktop update/patch notifications via systemd --user timers.",
    )
    notif_sub = p_notif.add_subparsers(dest="notify_action", required=True)
    notif_sub.add_parser("status", parents=[common], help="Check systemd --user update timer status.").set_defaults(
        handler=_cmd_notify
    )
    p_nf_inst = notif_sub.add_parser(
        "install",
        parents=[common],
        help="Install & enable a systemd --user timer running `llamapkg update --check-only --notify`.",
    )
    p_nf_inst.add_argument(
        "--on-calendar",
        default="daily",
        help="systemd OnCalendar schedule (e.g. daily, hourly, weekly, '*-*-* 18:00:00'; default: daily).",
    )
    p_nf_inst.add_argument("--exec", dest="exec_cmd", help="Override llamapkg executable path in the service unit.")
    p_nf_inst.set_defaults(handler=_cmd_notify)
    notif_sub.add_parser("uninstall", parents=[common], help="Disable & remove the systemd --user timer.").set_defaults(
        handler=_cmd_notify
    )
    notif_sub.add_parser("test", parents=[common], help="Send a test desktop notification via notify-send.").set_defaults(
        handler=_cmd_notify
    )

    # desktop (Linux .desktop launcher & SVG app icon installer)
    p_desk = sub.add_parser(
        "desktop",
        parents=[common],
        help="Install, uninstall, or inspect LlamaPkg's Linux app launcher (.desktop) and SVG icon.",
    )
    desk_sub = p_desk.add_subparsers(dest="desktop_action", required=True)
    p_dk_st = desk_sub.add_parser("status", parents=[common], help="Check desktop launcher installation status.")
    p_dk_st.set_defaults(handler=_cmd_desktop)

    p_dk_in = desk_sub.add_parser("install", parents=[common], help="Install .desktop launcher and SVG icon for current user.")
    p_dk_in.add_argument(
        "--exec",
        dest="exec_cmd",
        help="Optional custom llamapkg command prefix for Exec= (default: auto-detected).",
    )
    p_dk_in.set_defaults(handler=_cmd_desktop)

    p_dk_un = desk_sub.add_parser("uninstall", parents=[common], help="Remove user .desktop launcher and SVG icon.")
    p_dk_un.set_defaults(handler=_cmd_desktop)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    paths = AppPaths.resolve()

    try:
        config = load_config(paths)
        return int(args.handler(args, paths, config))
    except ProviderError as exc:
        if _use_json(args):
            _print_json(
                {
                    "error": str(exc),
                    "diagnostic": exc.diagnostic.to_dict() if exc.diagnostic else None,
                }
            )
        else:
            if exc.diagnostic is not None:
                _print_api_diagnostic(exc.diagnostic, stream=sys.stderr)
            else:
                print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (LlamaPkgError, ArchiveError, FileNotFoundError, KeyError, ValueError) as exc:
        if _use_json(args):
            _print_json({"error": str(exc)})
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        from llamapkg.security import SecurityThreatError

        if isinstance(exc, SecurityThreatError):
            if _use_json(args):
                _print_json({"error": str(exc), "security_report": exc.report.to_dict()})
            else:
                print(f"Security Block: {exc}", file=sys.stderr)
                for f in exc.report.findings:
                    if f.severity == "critical":
                        loc = (
                            f"{f.relative_path}::{f.member_path}"
                            if f.member_path
                            else f.relative_path
                        )
                        print(f"  [CRITICAL] ({f.layer}) {f.title} — {loc}", file=sys.stderr)
                        print(f"             {f.details}", file=sys.stderr)
            return 1
        raise
    except KeyboardInterrupt:
        print("Aborted.", file=sys.stderr)
        return 130
