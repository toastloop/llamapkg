# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Diagnostics engine (`llamapkg doctor`) for Sims 4 Mods/ and Linux/Proton setups."""

from __future__ import annotations

from collections import defaultdict
import os
from pathlib import Path
import re

from llamapkg.archives import classify_file, sha256_file
from llamapkg.config import AppPaths
from llamapkg.db import Database
from llamapkg.dbpf import scan_package_conflicts
from llamapkg.installer import MAX_PACKAGE_DEPTH, MAX_SCRIPT_DEPTH, path_depth
from llamapkg.models import DoctorFinding, DoctorReport

STANDARD_RESOURCE_CFG = """Priority 500
PackedFile *.package
PackedFile */*.package
PackedFile */*/*.package
PackedFile */*/*/*.package
PackedFile */*/*/*/*.package
PackedFile */*/*/*/*/*.package
"""

_INI_BOOL_RE = re.compile(r"^\s*(modsdisabled|scriptmodsenabled)\s*=\s*(\d+)", re.IGNORECASE)


def _check_resource_cfg(
    mods_dir: Path,
    *,
    db: Database | None = None,
    fix: bool = False,
) -> tuple[list[DoctorFinding], list[str]]:
    from llamapkg.priority import is_resource_cfg_priority_synced, sync_resource_cfg_priorities

    findings: list[DoctorFinding] = []
    fixes: list[str] = []
    cfg_path = mods_dir / "Resource.cfg"

    if not cfg_path.is_file():
        if fix:
            mods_dir.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            if db is not None:
                sync_resource_cfg_priorities(mods_dir, db)
            fixes.append(f"Created standard Resource.cfg at {cfg_path}")
            findings.append(
                DoctorFinding(
                    severity="ok",
                    code="RESOURCE_CFG_FIXED",
                    title="Resource.cfg created",
                    detail="Wrote standard depth-5 Resource.cfg.",
                    path=str(cfg_path),
                )
            )
            return findings, fixes
        findings.append(
            DoctorFinding(
                severity="error",
                code="RESOURCE_CFG_MISSING",
                title="Missing Resource.cfg",
                detail="The Sims 4 requires Mods/Resource.cfg to load .package files.",
                path=str(cfg_path),
                hint="Run `llamapkg doctor --fix-resource-cfg` or launch the game once to regenerate it.",
            )
        )
        return findings, fixes

    try:
        content = cfg_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        findings.append(
            DoctorFinding(
                severity="error",
                code="RESOURCE_CFG_UNREADABLE",
                title="Unreadable Resource.cfg",
                detail=str(exc),
                path=str(cfg_path),
            )
        )
        return findings, fixes

    lines = [line.strip().lower() for line in content.splitlines() if line.strip()]
    has_priority = any(line.startswith("priority") for line in lines)
    packed_lines = [line for line in lines if line.startswith("packedfile") and "*.package" in line]

    if not has_priority or not packed_lines:
        if fix:
            cfg_path.write_text(STANDARD_RESOURCE_CFG, encoding="utf-8")
            if db is not None:
                sync_resource_cfg_priorities(mods_dir, db)
            fixes.append(f"Rewrote malformed Resource.cfg at {cfg_path}")
            findings.append(
                DoctorFinding(
                    severity="ok",
                    code="RESOURCE_CFG_FIXED",
                    title="Resource.cfg repaired",
                    detail="Replaced malformed Resource.cfg with standard depth-5 rules.",
                    path=str(cfg_path),
                )
            )
        else:
            findings.append(
                DoctorFinding(
                    severity="error",
                    code="RESOURCE_CFG_INVALID",
                    title="Invalid or incomplete Resource.cfg",
                    detail="Resource.cfg is missing Priority or PackedFile *.package directives.",
                    path=str(cfg_path),
                    hint="Run `llamapkg doctor --fix-resource-cfg` to restore the standard file.",
                )
            )
    else:
        max_slashes = max((line.count("/") for line in packed_lines), default=0)
        if max_slashes < MAX_PACKAGE_DEPTH:
            findings.append(
                DoctorFinding(
                    severity="warn",
                    code="RESOURCE_CFG_SHALLOW",
                    title=f"Resource.cfg only scans {max_slashes} subfolder level(s)",
                    detail="Standard Sims 4 Resource.cfg supports up to 5 subfolders.",
                    path=str(cfg_path),
                    hint="Run `llamapkg doctor --fix-resource-cfg` to enable standard 5-level scanning.",
                )
            )
        else:
            findings.append(
                DoctorFinding(
                    severity="ok",
                    code="RESOURCE_CFG_OK",
                    title="Resource.cfg valid",
                    detail=f"Covers up to {max_slashes} subfolder levels.",
                    path=str(cfg_path),
                )
            )

    if db is not None and not is_resource_cfg_priority_synced(mods_dir, db):
        if fix:
            sync_res = sync_resource_cfg_priorities(mods_dir, db)
            fixes.append(
                f"Synced {len(sync_res.active_rules)} load-order priority rule(s) into {cfg_path}"
            )
            findings.append(
                DoctorFinding(
                    severity="ok",
                    code="RESOURCE_CFG_PRIORITY_SYNCED",
                    title="Load-order priority rules synced into Resource.cfg",
                    detail=f"Updated {len(sync_res.active_rules)} active priority rule(s).",
                    path=str(cfg_path),
                )
            )
        else:
            findings.append(
                DoctorFinding(
                    severity="warn",
                    code="RESOURCE_CFG_PRIORITY_DRIFT",
                    title="Resource.cfg is out of sync with LlamaPkg load-order priority rules",
                    detail="One or more mods have custom override priorities not yet reflected in Mods/Resource.cfg.",
                    path=str(cfg_path),
                    hint="Run `llamapkg priority sync` or `llamapkg doctor --fix-resource-cfg`.",
                )
            )
    return findings, fixes


def _check_options_ini(
    game_data_dir: Path | None,
    *,
    fix: bool = False,
) -> tuple[list[DoctorFinding], list[str]]:
    if game_data_dir is None:
        return [], []
    options_path = game_data_dir / "Options.ini"
    if not options_path.is_file():
        return [], []
    try:
        text = options_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], []

    settings: dict[str, int] = {}
    for line in text.splitlines():
        m = _INI_BOOL_RE.match(line)
        if m:
            settings[m.group(1).lower()] = int(m.group(2))

    needs_mods = settings.get("modsdisabled") == 1
    needs_scripts = settings.get("scriptmodsenabled") == 0
    findings: list[DoctorFinding] = []
    fixes: list[str] = []

    if fix and (needs_mods or needs_scripts):
        from llamapkg.patchday import fix_options_ini_mods

        ok, msg = fix_options_ini_mods(
            game_data_dir,
            enable_mods=True,
            enable_scripts=True,
        )
        if ok:
            fixes.append(msg)
            findings.append(
                DoctorFinding(
                    severity="ok",
                    code="OPTIONS_INI_FIXED",
                    title="Enabled Custom Content & Script Mods in Options.ini",
                    detail=msg,
                    path=str(options_path),
                )
            )
            return findings, fixes

    if needs_mods:
        findings.append(
            DoctorFinding(
                severity="warn",
                code="OPTIONS_MODS_DISABLED",
                title="Custom Content and Mods are disabled in Options.ini",
                detail="`modsdisabled = 1` in Options.ini (often reset automatically after a game patch).",
                path=str(options_path),
                hint="Run `llamapkg doctor --fix-options` (or enable 'Custom Content and Mods' in Game Options).",
            )
        )
    if needs_scripts:
        findings.append(
            DoctorFinding(
                severity="warn",
                code="OPTIONS_SCRIPTS_DISABLED",
                title="Script Mods are disabled in Options.ini",
                detail="`scriptmodsenabled = 0` in Options.ini; .ts4script mods will not run.",
                path=str(options_path),
                hint="Run `llamapkg doctor --fix-options` (or enable 'Script Mods Allowed' in Game Options).",
            )
        )
    if not findings and settings:
        findings.append(
            DoctorFinding(
                severity="ok",
                code="OPTIONS_INI_OK",
                title="Options.ini allows custom content and script mods",
                detail="Both mods and script mods are enabled in game options.",
                path=str(options_path),
            )
        )
    return findings, fixes


def find_empty_dirs(mods_dir: Path) -> list[Path]:
    """Return empty subdirectories under `mods_dir` in bottom-up removal order (never `mods_dir` itself)."""
    mods_root = mods_dir.expanduser()
    if not mods_root.is_dir():
        return []
    empty_paths: set[Path] = set()
    ordered: list[Path] = []
    for root_str, dirnames, filenames in os.walk(mods_root, topdown=False, followlinks=False):
        current = Path(root_str)
        if current == mods_root or current.is_symlink():
            continue
        if filenames:
            continue
        # Only empty if every child directory is itself already known empty (and not a symlink)
        all_children_empty = True
        for dname in dirnames:
            child = current / dname
            if child.is_symlink() or child not in empty_paths:
                all_children_empty = False
                break
        if all_children_empty:
            empty_paths.add(current)
            ordered.append(current)
    return ordered


def run_doctor(
    *,
    mods_dir: Path,
    db: Database,
    paths: AppPaths,
    game_data_dir: Path | None = None,
    fix_cache: bool = False,
    fix_resource_cfg: bool = False,
    fix_empty_dirs: bool = False,
    fix_options_ini: bool = False,
) -> DoctorReport:
    """Inspect a Sims 4 Mods setup for common Linux/Proton and Sims 4 mod pitfalls."""
    mods_dir = mods_dir.expanduser()
    if game_data_dir is None and mods_dir.name.lower() == "mods":
        game_data_dir = mods_dir.parent

    report = DoctorReport(mods_dir=mods_dir, game_data_dir=game_data_dir)

    if not mods_dir.is_dir():
        report.findings.append(
            DoctorFinding(
                severity="error",
                code="MODS_DIR_MISSING",
                title="Mods directory does not exist",
                detail=f"Expected Mods directory at {mods_dir}",
                path=str(mods_dir),
                hint="Launch The Sims 4 once or set the correct directory with `llamapkg config set mods_dir ...`.",
            )
        )
        return report

    if not os.access(mods_dir, os.W_OK):
        report.findings.append(
            DoctorFinding(
                severity="error",
                code="MODS_DIR_READONLY",
                title="Mods directory is not writable",
                detail=f"Current user cannot write to {mods_dir}",
                path=str(mods_dir),
            )
        )
    else:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="MODS_DIR_OK",
                title="Mods directory accessible",
                detail=str(mods_dir),
                path=str(mods_dir),
            )
        )

    rc_findings, rc_fixes = _check_resource_cfg(mods_dir, db=db, fix=fix_resource_cfg)
    report.findings.extend(rc_findings)
    report.fixed_actions.extend(rc_fixes)

    # Scan Mods/ tree.
    names_by_lower: dict[str, list[str]] = defaultdict(list)
    hashes_by_sha: dict[str, list[str]] = defaultdict(list)
    nested_scripts: list[tuple[str, int]] = []
    deep_packages: list[tuple[str, int]] = []
    broken_symlinks: list[str] = []
    stray_archives: list[str] = []
    misplaced_tray: list[str] = []
    newest_mod_mtime = 0.0

    for root_str, dirnames, filenames in os.walk(mods_dir, followlinks=False):
        root_path = Path(root_str)
        # Also inspect symlinked directories if dangling.
        for dname in list(dirnames):
            dpath = root_path / dname
            if dpath.is_symlink() and not dpath.exists():
                broken_symlinks.append(dpath.relative_to(mods_dir).as_posix())

        for fname in filenames:
            fpath = root_path / fname
            rel = fpath.relative_to(mods_dir)
            rel_str = rel.as_posix()

            if fpath.is_symlink() and not fpath.exists():
                broken_symlinks.append(rel_str)
                continue

            if fname.lower() == "resource.cfg" and rel.parent == Path("."):
                continue

            try:
                st = fpath.stat()
                newest_mod_mtime = max(newest_mod_mtime, st.st_mtime)
            except OSError:
                continue

            ftype = classify_file(rel)
            depth = path_depth(rel)

            if ftype == "ts4script":
                if depth > MAX_SCRIPT_DEPTH:
                    nested_scripts.append((rel_str, depth))
                names_by_lower[fname.lower()].append(rel_str)
                hashes_by_sha[sha256_file(fpath)].append(rel_str)
            elif ftype == "package":
                if depth > MAX_PACKAGE_DEPTH:
                    deep_packages.append((rel_str, depth))
                names_by_lower[fname.lower()].append(rel_str)
                hashes_by_sha[sha256_file(fpath)].append(rel_str)
            elif ftype == "archive":
                stray_archives.append(rel_str)
            elif ftype == "tray":
                misplaced_tray.append(rel_str)

    if nested_scripts:
        for rel_str, depth in nested_scripts:
            report.findings.append(
                DoctorFinding(
                    severity="error",
                    code="NESTED_SCRIPT",
                    title=f"Nested .ts4script exceeds max depth ({depth} > {MAX_SCRIPT_DEPTH})",
                    detail=f"The Sims 4 ignores .ts4script files more than 1 subfolder deep: {rel_str}",
                    path=str(mods_dir / rel_str),
                    hint="Move this .ts4script up to Mods/ or Mods/<ModFolder>/, or install via `llamapkg add`.",
                )
            )
    else:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="SCRIPT_DEPTH_OK",
                title="All .ts4script files within depth <= 1",
                detail="No overly nested script mods detected.",
            )
        )

    for rel_str, depth in deep_packages:
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="DEEP_PACKAGE",
                title=f"Deeply nested .package file (depth {depth} > {MAX_PACKAGE_DEPTH})",
                detail=f"Default Resource.cfg will not load: {rel_str}",
                path=str(mods_dir / rel_str),
                hint="Move this .package closer to Mods/ (at most 5 subfolders deep).",
            )
        )

    for rel_str in broken_symlinks:
        report.findings.append(
            DoctorFinding(
                severity="error",
                code="BROKEN_SYMLINK",
                title="Broken symlink in Mods/",
                detail=f"Dangling symlink points to a missing target: {rel_str}",
                path=str(mods_dir / rel_str),
                hint="Re-enable or re-add the owning mod, or remove the stale symlink.",
            )
        )

    dup_found = False
    for sha, rel_paths in hashes_by_sha.items():
        if len(rel_paths) > 1:
            dup_found = True
            report.findings.append(
                DoctorFinding(
                    severity="warn",
                    code="DUPLICATE_CONTENT",
                    title=f"Identical duplicate mod files ({len(rel_paths)} copies)",
                    detail=f"SHA-256 {sha[:12]}: " + ", ".join(rel_paths),
                    hint="Remove duplicate copies to avoid script conflicts or slow load times.",
                )
            )

    reported_name_pairs: set[tuple[str, ...]] = {
        tuple(sorted(paths_list)) for paths_list in hashes_by_sha.values() if len(paths_list) > 1
    }
    for fname_lower, rel_paths in names_by_lower.items():
        if len(rel_paths) > 1 and tuple(sorted(rel_paths)) not in reported_name_pairs:
            dup_found = True
            report.findings.append(
                DoctorFinding(
                    severity="warn",
                    code="DUPLICATE_FILENAME",
                    title=f"Duplicate mod filename: {fname_lower}",
                    detail="Found in multiple locations (possibly conflicting versions): "
                    + ", ".join(rel_paths),
                    hint="Keep only the newest version to prevent game tuning conflicts.",
                )
            )
    if not dup_found:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="DUPLICATES_OK",
                title="No duplicate mod files detected",
                detail="No conflicting filenames or identical file hashes found in Mods/.",
            )
        )

    # Deep DBPF 2.1 (.package) resource conflict check.
    conflict_report = scan_package_conflicts(mods_dir=mods_dir, db=db)
    if conflict_report.conflicts:
        top_pair = conflict_report.conflicts[0]
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="PACKAGE_CONFLICT",
                title=(
                    f"DBPF resource overrides detected across {len(conflict_report.conflicts)} "
                    f".package pair(s) ({conflict_report.high_severity_count} high-severity)"
                ),
                detail=(
                    f"Top conflict: {top_pair.file_a} <-> {top_pair.file_b} "
                    f"({top_pair.shared_count} shared resource(s))"
                ),
                hint="Run `llamapkg conflicts --verbose` to inspect conflicting mods and TGI resource IDs.",
            )
        )
    elif conflict_report.scanned_packages > 0:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="PACKAGE_CONFLICTS_OK",
                title=f"No DBPF resource conflicts across {conflict_report.scanned_packages} .package file(s)",
                detail=f"Indexed {conflict_report.total_resources_indexed} resource(s) with zero cross-mod overrides.",
            )
        )

    if conflict_report.corrupt_packages:
        sample = ", ".join(cp.rel_path for cp in conflict_report.corrupt_packages[:4])
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="CORRUPT_PACKAGE",
                title=f"Unreadable or non-DBPF .package file(s) ({len(conflict_report.corrupt_packages)})",
                detail=sample,
                hint="Run `llamapkg conflicts` to see exact DBPF parse errors; re-download corrupted files.",
            )
        )

    for rel_str in stray_archives:
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="STRAY_ARCHIVE",
                title="Unextracted archive inside Mods/",
                detail=f"The Sims 4 cannot load archived mods directly: {rel_str}",
                path=str(mods_dir / rel_str),
                hint="Remove the archive from Mods/ and install it using `llamapkg add <archive>`.",
            )
        )

    if misplaced_tray:
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="MISPLACED_TRAY",
                title=f"Tray files placed inside Mods/ ({len(misplaced_tray)} file(s))",
                detail=", ".join(misplaced_tray[:6]) + ("..." if len(misplaced_tray) > 6 else ""),
                hint="Move Tray files (.trayitem, .blueprint, .householdbinary, etc.) to The Sims 4/Tray/.",
            )
        )

    # Check (and optionally prune) leftover empty subdirectories in Mods/.
    empty_dirs = find_empty_dirs(mods_dir)
    if empty_dirs:
        rel_empties = [d.relative_to(mods_dir).as_posix() for d in empty_dirs]
        if fix_empty_dirs:
            removed_empties: list[str] = []
            for dpath in empty_dirs:
                try:
                    dpath.rmdir()
                    rel_d = dpath.relative_to(mods_dir).as_posix()
                    removed_empties.append(rel_d)
                    report.fixed_actions.append(f"Removed empty folder {dpath}")
                except OSError:
                    continue
            if removed_empties:
                report.findings.append(
                    DoctorFinding(
                        severity="ok",
                        code="EMPTY_DIRS_CLEANED",
                        title=f"Removed {len(removed_empties)} empty folder(s) from Mods/",
                        detail=", ".join(removed_empties[:6])
                        + ("..." if len(removed_empties) > 6 else ""),
                    )
                )
        else:
            report.findings.append(
                DoctorFinding(
                    severity="warn",
                    code="EMPTY_DIRS",
                    title=f"Empty folder(s) left behind in Mods/ ({len(rel_empties)})",
                    detail=", ".join(rel_empties[:6]) + ("..." if len(rel_empties) > 6 else ""),
                    hint="Run `llamapkg doctor --fix-empty-dirs` (or `llamapkg doctor --fix`) to clean them up.",
                )
            )

    # Check LlamaPkg database consistency against filesystem.
    drift_issues = 0
    for mod in db.list_mods():
        stage_root = paths.staging_dir / mod.staging_path
        if not stage_root.is_dir():
            drift_issues += 1
            report.findings.append(
                DoctorFinding(
                    severity="error",
                    code="MISSING_STAGE",
                    title=f"Missing staging directory for {mod.slug}",
                    detail=f"Expected staged files at {stage_root}",
                    path=str(stage_root),
                    hint=f"Re-add the mod with `llamapkg add <archive> --name {mod.slug} --replace`.",
                )
            )
            continue
        if mod.enabled:
            missing_deployed = [
                f.rel_mods_path
                for f in mod.files
                if not (mods_dir / f.rel_mods_path).exists()
            ]
            if missing_deployed:
                drift_issues += 1
                report.findings.append(
                    DoctorFinding(
                        severity="warn",
                        code="MOD_DRIFT_MISSING",
                        title=f"Enabled mod {mod.slug!r} is missing {len(missing_deployed)} file(s) in Mods/",
                        detail=", ".join(missing_deployed[:5]),
                        hint=f"Run `llamapkg enable {mod.slug}` to recreate links from staging.",
                    )
                )
    if drift_issues == 0:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="DB_SYNC_OK",
                title="Tracked mods match staging and Mods/",
                detail="All LlamaPkg-managed mods are in sync.",
            )
        )

    # Check declared library dependencies for enabled mods.
    for dep_mod, missing_deps, disabled_deps in db.all_dependency_warnings():
        parts: list[str] = []
        hints: list[str] = []
        if missing_deps:
            parts.append("missing: " + ", ".join(missing_deps))
            hints.append("install " + ", ".join(missing_deps))
        if disabled_deps:
            parts.append("disabled: " + ", ".join(disabled_deps))
            hints.append("run `llamapkg enable " + " ".join(disabled_deps) + "`")
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="MISSING_DEPENDENCY",
                title=f"Unmet dependency for enabled mod {dep_mod.slug!r}",
                detail="; ".join(parts),
                hint=" or ".join(hints).capitalize() + ".",
            )
        )

    # Check stale cache (`localthumbcache.package`).
    if game_data_dir is not None:
        thumbcache = game_data_dir / "localthumbcache.package"
        if thumbcache.is_file():
            try:
                cache_mtime = thumbcache.stat().st_mtime
            except OSError:
                cache_mtime = 0.0
            if newest_mod_mtime > cache_mtime:
                if fix_cache:
                    thumbcache.unlink(missing_ok=True)
                    report.fixed_actions.append(f"Deleted stale cache {thumbcache}")
                    report.findings.append(
                        DoctorFinding(
                            severity="ok",
                            code="CACHE_CLEARED",
                            title="Cleared stale localthumbcache.package",
                            detail="The game will regenerate a clean thumbnail cache on next launch.",
                            path=str(thumbcache),
                        )
                    )
                else:
                    report.findings.append(
                        DoctorFinding(
                            severity="warn",
                            code="STALE_THUMBCACHE",
                            title="Stale localthumbcache.package detected",
                            detail="Mod files were modified more recently than localthumbcache.package.",
                            path=str(thumbcache),
                            hint="Run `llamapkg doctor --fix-cache` to delete it safely before launching.",
                        )
                    )
            else:
                report.findings.append(
                    DoctorFinding(
                        severity="ok",
                        code="THUMBCACHE_OK",
                        title="localthumbcache.package is newer than Mods/",
                        detail="No stale thumbnail cache detected.",
                        path=str(thumbcache),
                    )
                )

    opt_findings, opt_fixes = _check_options_ini(game_data_dir, fix=fix_options_ini)
    report.findings.extend(opt_findings)
    report.fixed_actions.extend(opt_fixes)

    # Deep broken-file & wrong-game CC check (Sims 2/3 DBPF, 0-byte, corrupt .package/.ts4script).
    from llamapkg.health import scan_mod_health

    health_rep = scan_mod_health(mods_dir, db=db, paths=paths, include_disabled=False)
    for issue in health_rep.issues:
        if issue.code == "STRAY_ARCHIVE":
            continue  # Already reported directly above by doctor.
        report.findings.append(
            DoctorFinding(
                severity=issue.severity,  # type: ignore[arg-type]
                code=issue.code,
                title=f"{issue.title}: {issue.rel_path}",
                detail=issue.detail,
                path=str(issue.abs_path),
                hint=issue.hint or "Run `llamapkg health --trash-broken` to move broken files safely to Trash.",
            )
        )

    # 3-Layer Mod Security check (Layer 1 executable/disguised binaries + Layer 2 .ts4script AST/bytecode).
    from llamapkg.config import load_config
    from llamapkg.security import scan_mods_security

    sec_cfg = load_config(paths).security
    sec_rep = scan_mods_security(
        mods_dir,
        db=db,
        include_disabled=False,
        security_config=sec_cfg,
    )
    if sec_rep.findings:
        for sf in sec_rep.findings:
            loc = (
                f"{sf.relative_path}::{sf.member_path}"
                if sf.member_path
                else sf.relative_path
            )
            hint_extra = (
                f" Or exclude trusted mod with `llamapkg security --exclude {sf.owner_slug}`."
                if sf.owner_slug
                else ""
            )
            report.findings.append(
                DoctorFinding(
                    severity="error" if sf.severity == "critical" else "warn",
                    code="SECURITY_THREAT" if sf.severity == "critical" else "SECURITY_WARNING",
                    title=f"Security ({sf.layer}): {sf.title} ({loc})",
                    detail=sf.details,
                    path=str(sf.file_path) if sf.file_path else None,
                    hint=(
                        "Run `llamapkg security` for full 3-layer scan (with optional --clamav / --virustotal) "
                        f"or quarantine untrusted files.{hint_extra}"
                    ),
                )
            )
    else:
        excl_note = (
            f", {sec_rep.excluded_files} excluded ({', '.join(sec_rep.excluded_mods)})"
            if sec_rep.excluded_files
            else ""
        )
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="SECURITY_OK",
                title=(
                    f"Security scan clean ({sec_rep.scanned_files} file(s), "
                    f"{sec_rep.scanned_scripts} script(s){excl_note})"
                ),
                detail="No executables, disguised binaries, or malicious script patterns detected in Mods/.",
            )
        )

    # CAS CC missing-mesh & required-pack dependency check.
    from llamapkg.cas_cc import scan_cas_cc_dependencies

    cas_rep = scan_cas_cc_dependencies(mods_dir, db=db, paths=paths)
    for c_issue in cas_rep.issues:
        report.findings.append(
            DoctorFinding(
                severity=c_issue.severity,  # type: ignore[arg-type]
                code=c_issue.code,
                title=c_issue.title,
                detail=c_issue.detail,
                path=str(c_issue.abs_path),
                hint=c_issue.hint,
            )
        )

    # Check cached Patch Compatibility statuses (strictly offline; zero startup latency).
    if paths is not None:
        from llamapkg.compat import load_cached_compat_report

        compat_rep = load_cached_compat_report(db, paths)
        if compat_rep.total_feed_entries > 0:
            broken_matches = [m for m in compat_rep.matches if m.status == "broken"]
            upd_matches = [
                m for m in compat_rep.matches if m.status == "needs_update" and m.mod_enabled
            ]
            for bm in broken_matches:
                sev = "error" if bm.mod_enabled else "warn"
                state_tag = "enabled" if bm.mod_enabled else "disabled"
                detail_bits = [b for b in (bm.notes, bm.version_note) if b]
                report.findings.append(
                    DoctorFinding(
                        severity=sev,  # type: ignore[arg-type]
                        code="COMPAT_BROKEN",
                        title=f"Patch-broken mod ({state_tag}): {bm.mod_name} [{bm.mod_slug}]",
                        detail=" · ".join(detail_bits)
                        or f"Flagged BROKEN in {bm.feed_name or 'compatibility feed'}.",
                        hint=(
                            f"Disable with `llamapkg disable {bm.mod_slug}` or `llamapkg compat disable-broken`."
                            if bm.mod_enabled
                            else "Keep disabled until the creator releases a compatible update."
                        ),
                    )
                )
            for um in upd_matches:
                detail_bits = [b for b in (um.version_note, um.notes) if b]
                report.findings.append(
                    DoctorFinding(
                        severity="warn",
                        code="COMPAT_NEEDS_UPDATE",
                        title=f"Mod needs patch update: {um.mod_name} [{um.mod_slug}]",
                        detail=" · ".join(detail_bits)
                        or f"Flagged NEEDS UPDATE in {um.feed_name or 'compatibility feed'}.",
                        hint=f"Check updates with `llamapkg update` or visit {um.url or 'the creator page'}.",
                    )
                )
            if not broken_matches and not upd_matches:
                report.findings.append(
                    DoctorFinding(
                        severity="ok",
                        code="COMPAT_OK",
                        title=(
                            f"Patch compatibility clean ({len(compat_rep.matches)} matched against "
                            f"{compat_rep.total_feed_entries} feed entries)"
                        ),
                        detail="No enabled mods are flagged broken or outdated in the cached compatibility feed.",
                    )
                )

    # Check The Sims 4 GameVersion.txt for newly installed EA patches.
    from llamapkg.gameversion import check_game_version

    gv = check_game_version(paths, game_data_dir, db=db)
    if gv.updated_since_last_seen and gv.current_version:
        stale_note = (
            f" ({len(gv.stale_script_mods)} enabled script mod(s) predate this patch)"
            if gv.stale_script_mods
            else ""
        )
        report.findings.append(
            DoctorFinding(
                severity="warn",
                code="GAME_PATCH_DETECTED",
                title=f"Sims 4 patch detected: {gv.last_seen_version} -> {gv.current_version}",
                detail=f"GameVersion.txt changed since last acknowledged launch{stale_note}.",
                path=str(gv.version_file) if gv.version_file else None,
                hint="Run `llamapkg patch-day` to enter Patch Day Safe Mode, or `llamapkg patch-day --ack` once mods are updated.",
            )
        )
    elif gv.current_version:
        report.findings.append(
            DoctorFinding(
                severity="ok",
                code="GAME_VERSION_OK",
                title=f"Sims 4 version: {gv.current_version}",
                detail="No unacknowledged Sims 4 patch detected in GameVersion.txt.",
                path=str(gv.version_file) if gv.version_file else None,
            )
        )
    return report
