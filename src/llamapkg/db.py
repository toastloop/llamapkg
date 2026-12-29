# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""SQLite persistence layer for LlamaPkg staged and deployed mods."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any

from llamapkg.archives import normalize_slug, parse_categories
from llamapkg.models import (
    DEFAULT_LOAD_PRIORITY,
    MAX_LOAD_PRIORITY,
    MIN_LOAD_PRIORITY,
    ModFileRecord,
    ModRecord,
)

SCHEMA_VERSION = 7


def parse_requires(raw: list[str] | str | None, *, exclude_slug: str | None = None) -> list[str]:
    """Normalize comma/whitespace-separated dependency mod slugs into a sorted unique list."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        for chunk in raw.replace(";", ",").split(","):
            tokens.extend(chunk.strip().split())
    else:
        for item in raw:
            for chunk in str(item).replace(";", ",").split(","):
                tokens.extend(chunk.strip().split())
    excl = normalize_slug(exclude_slug) if exclude_slug else None
    found: set[str] = set()
    for tok in tokens:
        if not tok:
            continue
        norm = normalize_slug(tok)
        if norm and norm != excl:
            found.add(norm)
    return sorted(found)

STANDARD_CATEGORIES = (
    "gameplay",
    "bug-fix",
    "utility",
    "library",
    "ui",
    "cas",
    "build-buy",
    "override",
    "tuning",
    "other",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source_provider TEXT NOT NULL DEFAULT 'local',
    source_id TEXT,
    source_file_id TEXT,
    source_url TEXT,
    source_meta TEXT,
    category TEXT,
    categories TEXT,
    staging_path TEXT NOT NULL,
    deploy_mode TEXT NOT NULL DEFAULT 'symlink',
    archive_sha256 TEXT,
    installed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    notes TEXT,
    requires TEXT,
    game_version TEXT,
    load_priority INTEGER NOT NULL DEFAULT 500
);

CREATE TABLE IF NOT EXISTS mod_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mod_id INTEGER NOT NULL REFERENCES mods(id) ON DELETE CASCADE,
    rel_stage_path TEXT NOT NULL,
    rel_mods_path TEXT NOT NULL,
    file_type TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_mods_provider_source
    ON mods(source_provider, source_id);

CREATE INDEX IF NOT EXISTS idx_mod_files_mod_id
    ON mod_files(mod_id);

CREATE INDEX IF NOT EXISTS idx_mod_files_rel_mods_path
    ON mod_files(rel_mods_path);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class Database:
    """Thin, explicit SQLite store for LlamaPkg package metadata."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(SCHEMA_SQL)
            # Upgrade v1 databases cleanly by adding source_meta if missing.
            cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(mods)").fetchall()
            }
            if "source_meta" not in cols:
                conn.execute("ALTER TABLE mods ADD COLUMN source_meta TEXT")
            if "category" not in cols:
                conn.execute("ALTER TABLE mods ADD COLUMN category TEXT")
            if "categories" not in cols:
                conn.execute("ALTER TABLE mods ADD COLUMN categories TEXT")
                # Backfill multi-category JSON from legacy single category column.
                legacy_rows = conn.execute(
                    "SELECT id, category FROM mods WHERE category IS NOT NULL AND category != ''"
                ).fetchall()
                for lrow in legacy_rows:
                    cats = parse_categories(str(lrow["category"]))
                    conn.execute(
                        "UPDATE mods SET categories = ? WHERE id = ?",
                        (json.dumps(cats) if cats else None, int(lrow["id"])),
                    )
            if "requires" not in cols:
                conn.execute("ALTER TABLE mods ADD COLUMN requires TEXT")
            if "game_version" not in cols:
                conn.execute("ALTER TABLE mods ADD COLUMN game_version TEXT")
            if "load_priority" not in cols:
                conn.execute(
                    "ALTER TABLE mods ADD COLUMN load_priority INTEGER NOT NULL DEFAULT 500"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_mods_category ON mods(category);"
            )
            row = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = ?",
                (SCHEMA_VERSION,),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utc_now_iso()),
                )

    def _row_to_file(self, row: sqlite3.Row) -> ModFileRecord:
        return ModFileRecord(
            id=int(row["id"]),
            mod_id=int(row["mod_id"]),
            rel_stage_path=str(row["rel_stage_path"]),
            rel_mods_path=str(row["rel_mods_path"]),
            file_type=str(row["file_type"]),
            sha256=str(row["sha256"]),
            size_bytes=int(row["size_bytes"]),
        )

    def _row_to_mod(
        self, row: sqlite3.Row, files: list[ModFileRecord] | None = None
    ) -> ModRecord:
        raw_meta = row["source_meta"]
        source_meta: dict[str, Any] = {}
        if raw_meta:
            try:
                parsed = json.loads(str(raw_meta))
                if isinstance(parsed, dict):
                    source_meta = parsed
            except json.JSONDecodeError:
                source_meta = {}

        cats: list[str] = []
        raw_cats = row["categories"]
        if raw_cats:
            try:
                parsed_cats = json.loads(str(raw_cats))
                if isinstance(parsed_cats, list):
                    cats = parse_categories([str(c) for c in parsed_cats])
            except json.JSONDecodeError:
                cats = parse_categories(str(raw_cats))
        elif row["category"]:
            cats = parse_categories(str(row["category"]))

        reqs: list[str] = []
        raw_reqs = row["requires"] if "requires" in row.keys() else None
        if raw_reqs:
            try:
                parsed_reqs = json.loads(str(raw_reqs))
                if isinstance(parsed_reqs, list):
                    reqs = parse_requires([str(r) for r in parsed_reqs], exclude_slug=str(row["slug"]))
            except json.JSONDecodeError:
                reqs = parse_requires(str(raw_reqs), exclude_slug=str(row["slug"]))

        return ModRecord(
            id=int(row["id"]),
            slug=str(row["slug"]),
            name=str(row["name"]),
            version=str(row["version"]),
            enabled=bool(row["enabled"]),
            source_provider=str(row["source_provider"]),
            source_id=row["source_id"],
            source_file_id=row["source_file_id"],
            source_url=row["source_url"],
            source_meta=source_meta,
            category=cats[0] if cats else None,
            categories=cats,
            staging_path=str(row["staging_path"]),
            deploy_mode=str(row["deploy_mode"]),
            archive_sha256=row["archive_sha256"],
            installed_at=str(row["installed_at"]),
            updated_at=str(row["updated_at"]),
            notes=row["notes"],
            requires=reqs,
            game_version=row["game_version"] if "game_version" in row.keys() else None,
            load_priority=(
                int(row["load_priority"])
                if ("load_priority" in row.keys() and row["load_priority"] is not None)
                else DEFAULT_LOAD_PRIORITY
            ),
            files=files if files is not None else [],
        )

    def _fetch_files(self, conn: sqlite3.Connection, mod_id: int) -> list[ModFileRecord]:
        rows = conn.execute(
            "SELECT * FROM mod_files WHERE mod_id = ? ORDER BY rel_mods_path ASC",
            (mod_id,),
        ).fetchall()
        return [self._row_to_file(r) for r in rows]

    def get_mod(self, slug: str) -> ModRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if row is None:
                return None
            files = self._fetch_files(conn, int(row["id"]))
            return self._row_to_mod(row, files)

    def get_mod_by_source(self, provider: str, source_id: str) -> ModRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM mods WHERE source_provider = ? AND source_id = ?",
                (provider, source_id),
            ).fetchone()
            if row is None:
                return None
            files = self._fetch_files(conn, int(row["id"]))
            return self._row_to_mod(row, files)

    def list_mods(
        self,
        *,
        enabled: bool | None = None,
        provider: str | None = None,
        category: str | None = None,
    ) -> list[ModRecord]:
        clauses: list[str] = []
        params: list[object] = []
        if enabled is not None:
            clauses.append("enabled = ?")
            params.append(1 if enabled else 0)
        if provider is not None:
            clauses.append("source_provider = ?")
            params.append(provider)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM mods {where} ORDER BY LOWER(slug) ASC",  # noqa: S608  # static ?-only clauses
                params,
            ).fetchall()
            result: list[ModRecord] = []
            for row in rows:
                files = self._fetch_files(conn, int(row["id"]))
                result.append(self._row_to_mod(row, files))
            if category is not None:
                if category.lower() in {"none", "uncategorized", ""}:
                    result = [m for m in result if not m.categories]
                else:
                    wanted = parse_categories(category)
                    wanted_set = set(wanted)
                    result = [m for m in result if any(c in wanted_set for c in m.categories)]
            return result

    def save_mod(self, mod: ModRecord) -> ModRecord:
        """Insert or update a mod and replace its tracked file entries atomically."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, installed_at FROM mods WHERE LOWER(slug) = LOWER(?)",
                (mod.slug,),
            ).fetchone()
            meta_json = json.dumps(mod.source_meta, sort_keys=True) if mod.source_meta else None
            cats_list = parse_categories(mod.categories if mod.categories else mod.category)
            primary_cat = cats_list[0] if cats_list else None
            cats_json = json.dumps(cats_list) if cats_list else None
            reqs_list = parse_requires(mod.requires, exclude_slug=mod.slug)
            reqs_json = json.dumps(reqs_list) if reqs_list else None
            if existing is None:
                cursor = conn.execute(
                    """
                    INSERT INTO mods (
                        slug, name, version, enabled, source_provider,
                        source_id, source_file_id, source_url, source_meta, category, categories,
                        staging_path, deploy_mode, archive_sha256, installed_at, updated_at, notes, requires, game_version, load_priority
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mod.slug,
                        mod.name,
                        mod.version,
                        1 if mod.enabled else 0,
                        mod.source_provider,
                        mod.source_id,
                        mod.source_file_id,
                        mod.source_url,
                        meta_json,
                        primary_cat,
                        cats_json,
                        mod.staging_path,
                        mod.deploy_mode,
                        mod.archive_sha256,
                        mod.installed_at,
                        mod.updated_at,
                        mod.notes,
                        reqs_json,
                        mod.game_version,
                        int(mod.load_priority),
                    ),
                )
                mod_id = int(cursor.lastrowid)
            else:
                mod_id = int(existing["id"])
                installed_at = str(existing["installed_at"])
                conn.execute(
                    """
                    UPDATE mods SET
                        slug = ?, name = ?, version = ?, enabled = ?,
                        source_provider = ?, source_id = ?, source_file_id = ?,
                        source_url = ?, source_meta = ?, category = ?, categories = ?, staging_path = ?,
                        deploy_mode = ?, archive_sha256 = ?, installed_at = ?, updated_at = ?, notes = ?, requires = ?, game_version = ?, load_priority = ?
                    WHERE id = ?
                    """,
                    (
                        mod.slug,
                        mod.name,
                        mod.version,
                        1 if mod.enabled else 0,
                        mod.source_provider,
                        mod.source_id,
                        mod.source_file_id,
                        mod.source_url,
                        meta_json,
                        primary_cat,
                        cats_json,
                        mod.staging_path,
                        mod.deploy_mode,
                        mod.archive_sha256,
                        installed_at,
                        mod.updated_at,
                        mod.notes,
                        reqs_json,
                        mod.game_version,
                        int(mod.load_priority),
                        mod_id,
                    ),
                )
                conn.execute("DELETE FROM mod_files WHERE mod_id = ?", (mod_id,))

            for mf in mod.files:
                conn.execute(
                    """
                    INSERT INTO mod_files (
                        mod_id, rel_stage_path, rel_mods_path, file_type, sha256, size_bytes
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mod_id,
                        mf.rel_stage_path,
                        mf.rel_mods_path,
                        mf.file_type,
                        mf.sha256,
                        mf.size_bytes,
                    ),
                )

            row = conn.execute("SELECT * FROM mods WHERE id = ?", (mod_id,)).fetchone()
            if row is None:
                raise RuntimeError(f"Failed to reload mod record id={mod_id}.")
            files = self._fetch_files(conn, mod_id)
            return self._row_to_mod(row, files)

    def set_enabled(
        self,
        slug: str,
        enabled: bool,
        *,
        deploy_mode: str | None = None,
    ) -> ModRecord | None:
        with self._connect() as conn:
            if deploy_mode is not None:
                conn.execute(
                    "UPDATE mods SET enabled = ?, deploy_mode = ?, updated_at = ? WHERE LOWER(slug) = LOWER(?)",
                    (1 if enabled else 0, deploy_mode, utc_now_iso(), slug),
                )
            else:
                conn.execute(
                    "UPDATE mods SET enabled = ?, updated_at = ? WHERE LOWER(slug) = LOWER(?)",
                    (1 if enabled else 0, utc_now_iso(), slug),
                )
            row = conn.execute(
                "SELECT * FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_mod(row, self._fetch_files(conn, int(row["id"])))

    def set_load_priority(self, slug: str, priority: int) -> ModRecord | None:
        """Update the Sims 4 Resource.cfg load-order priority (100-9999, default 500) on a mod."""
        val = int(priority)
        if val < MIN_LOAD_PRIORITY or val > MAX_LOAD_PRIORITY:
            raise ValueError(
                f"Load priority must be between {MIN_LOAD_PRIORITY} and {MAX_LOAD_PRIORITY} (got {val})."
            )
        with self._connect() as conn:
            conn.execute(
                "UPDATE mods SET load_priority = ?, updated_at = ? WHERE LOWER(slug) = LOWER(?)",
                (val, utc_now_iso(), slug),
            )
            row = conn.execute(
                "SELECT * FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_mod(row, self._fetch_files(conn, int(row["id"])))

    def update_source_link(
        self,
        slug: str,
        *,
        source_provider: str,
        source_id: str | None = None,
        source_file_id: str | None = None,
        source_url: str | None = None,
        source_meta: dict[str, Any] | None = None,
        version: str | None = None,
    ) -> ModRecord | None:
        """Update remote tracking metadata on an already-installed mod."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, version FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if existing is None:
                return None
            mod_id = int(existing["id"])
            new_version = version if version is not None else str(existing["version"])
            meta_json = json.dumps(source_meta, sort_keys=True) if source_meta else None
            conn.execute(
                """
                UPDATE mods SET
                    source_provider = ?,
                    source_id = ?,
                    source_file_id = ?,
                    source_url = ?,
                    source_meta = ?,
                    version = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    source_provider,
                    source_id,
                    source_file_id,
                    source_url,
                    meta_json,
                    new_version,
                    utc_now_iso(),
                    mod_id,
                ),
            )
            row = conn.execute("SELECT * FROM mods WHERE id = ?", (mod_id,)).fetchone()
            if row is None:
                raise RuntimeError(f"Failed to reload mod record id={mod_id}.")
            return self._row_to_mod(row, self._fetch_files(conn, mod_id))

    def set_categories(self, slug: str, categories: list[str] | str | None) -> ModRecord | None:
        """Replace all category labels on an installed mod."""
        cats = parse_categories(categories)
        primary = cats[0] if cats else None
        cats_json = json.dumps(cats) if cats else None
        with self._connect() as conn:
            conn.execute(
                "UPDATE mods SET category = ?, categories = ?, updated_at = ? WHERE LOWER(slug) = LOWER(?)",
                (primary, cats_json, utc_now_iso(), slug),
            )
            row = conn.execute(
                "SELECT * FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_mod(row, self._fetch_files(conn, int(row["id"])))

    def set_category(self, slug: str, category: str | None) -> ModRecord | None:
        """Assign or clear category label(s) on an installed mod (accepts comma-separated list)."""
        return self.set_categories(slug, category)

    def add_categories(self, slug: str, categories: list[str] | str) -> ModRecord | None:
        """Append one or more categories to an installed mod without removing existing ones."""
        existing = self.get_mod(slug)
        if existing is None:
            return None
        merged = parse_categories([*existing.categories, *parse_categories(categories)])
        return self.set_categories(existing.slug, merged)

    def remove_categories(self, slug: str, categories: list[str] | str) -> ModRecord | None:
        """Remove specific categories from an installed mod while keeping the rest."""
        existing = self.get_mod(slug)
        if existing is None:
            return None
        to_remove = set(parse_categories(categories))
        remaining = [c for c in existing.categories if c not in to_remove]
        return self.set_categories(existing.slug, remaining)

    def update_mod_details(
        self,
        slug: str,
        *,
        name: str | None = None,
        version: str | None = None,
        category: str | None = ...,  # type: ignore[assignment]
        categories: list[str] | None = ...,  # type: ignore[assignment]
        notes: str | None = ...,  # type: ignore[assignment]
        requires: list[str] | str | None = ...,  # type: ignore[assignment]
        game_version: str | None = ...,  # type: ignore[assignment]
    ) -> ModRecord | None:
        """Update non-structural metadata (display name, version, categories, notes, requires, game_version)."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM mods WHERE LOWER(slug) = LOWER(?)",
                (slug,),
            ).fetchone()
            if existing is None:
                return None
            mod_id = int(existing["id"])
            new_name = name.strip() if (name is not None and name.strip()) else str(existing["name"])
            new_version = (
                version.strip() if (version is not None and version.strip()) else str(existing["version"])
            )
            if categories is not ...:
                cats = parse_categories(categories)
                new_category = cats[0] if cats else None
                new_cats_json = json.dumps(cats) if cats else None
            elif category is not ...:
                cats = parse_categories(category)
                new_category = cats[0] if cats else None
                new_cats_json = json.dumps(cats) if cats else None
            else:
                new_category = existing["category"]
                new_cats_json = existing["categories"]
            if notes is ...:
                new_notes = existing["notes"]
            else:
                cleaned_notes = notes.strip() if isinstance(notes, str) else None
                new_notes = cleaned_notes or None
            if requires is ...:
                new_reqs_json = existing["requires"] if "requires" in existing.keys() else None
            else:
                reqs = parse_requires(requires, exclude_slug=str(existing["slug"]))
                new_reqs_json = json.dumps(reqs) if reqs else None
            if game_version is ...:
                new_game_ver = existing["game_version"] if "game_version" in existing.keys() else None
            else:
                cleaned_gv = game_version.strip() if isinstance(game_version, str) else None
                new_game_ver = cleaned_gv or None
            conn.execute(
                """
                UPDATE mods SET name = ?, version = ?, category = ?, categories = ?, notes = ?, requires = ?, game_version = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, new_version, new_category, new_cats_json, new_notes, new_reqs_json, new_game_ver, utc_now_iso(), mod_id),
            )
            row = conn.execute("SELECT * FROM mods WHERE id = ?", (mod_id,)).fetchone()
            if row is None:
                raise RuntimeError(f"Failed to reload mod record id={mod_id}.")
            return self._row_to_mod(row, self._fetch_files(conn, mod_id))

    def get_dependents(self, slug: str, *, enabled_only: bool = False) -> list[ModRecord]:
        """Return installed mods whose `requires` list includes `slug`."""
        target = normalize_slug(slug)
        return [
            m
            for m in self.list_mods(enabled=True if enabled_only else None)
            if target in m.requires
        ]

    def check_dependency_issues(self, slug: str) -> tuple[list[str], list[str]]:
        """Return `(missing_slugs, disabled_slugs)` for a mod's declared `requires`."""
        mod = self.get_mod(slug)
        if mod is None or not mod.requires:
            return [], []
        by_slug = {m.slug.lower(): m for m in self.list_mods()}
        missing: list[str] = []
        disabled: list[str] = []
        for req in mod.requires:
            target = by_slug.get(req.lower())
            if target is None:
                missing.append(req)
            elif not target.enabled:
                disabled.append(target.slug)
        return missing, disabled

    def all_dependency_warnings(self) -> list[tuple[ModRecord, list[str], list[str]]]:
        """Return `(mod, missing_requires, disabled_requires)` for all enabled mods with unmet deps."""
        all_mods = self.list_mods()
        by_slug = {m.slug.lower(): m for m in all_mods}
        issues: list[tuple[ModRecord, list[str], list[str]]] = []
        for mod in all_mods:
            if not mod.enabled or not mod.requires:
                continue
            missing: list[str] = []
            disabled: list[str] = []
            for req in mod.requires:
                target = by_slug.get(req.lower())
                if target is None:
                    missing.append(req)
                elif not target.enabled:
                    disabled.append(target.slug)
            if missing or disabled:
                issues.append((mod, missing, disabled))
        return issues

    def category_counts(self) -> dict[str, int]:
        """Return `{category_or_uncategorized: count}` across all assigned categories."""
        counts: dict[str, int] = {}
        for mod in self.list_mods():
            if not mod.categories:
                counts["uncategorized"] = counts.get("uncategorized", 0) + 1
            else:
                for cat in mod.categories:
                    counts[cat] = counts.get(cat, 0) + 1
        return dict(sorted(counts.items()))

    def delete_mod(self, slug: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM mods WHERE LOWER(slug) = LOWER(?)", (slug,))
            return cur.rowcount > 0

    def find_file_owners(
        self, rel_mods_paths: list[str], *, exclude_slug: str | None = None
    ) -> dict[str, str]:
        """Return `{rel_mods_path: owner_slug}` for any path tracked by another mod."""
        if not rel_mods_paths:
            return {}
        placeholders = ",".join("?" for _ in rel_mods_paths)
        params: list[object] = list(rel_mods_paths)
        sql = f"""
            SELECT mf.rel_mods_path, m.slug
            FROM mod_files mf
            JOIN mods m ON m.id = mf.mod_id
            WHERE mf.rel_mods_path IN ({placeholders})
        """  # noqa: S608  # placeholders are strictly generated '?' tokens
        if exclude_slug is not None:
            sql += " AND LOWER(m.slug) != LOWER(?)"
            params.append(exclude_slug)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return {str(r["rel_mods_path"]): str(r["slug"]) for r in rows}
