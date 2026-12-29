# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Load-Order / Override Priority rules and Resource.cfg conflict resolution.

In The Sims 4, `Mods/Resource.cfg` assigns numeric `Priority` tiers to `.package`
paths (default `Priority 500`). Higher priority numbers override lower priority
numbers for colliding `(Type, Group, Instance)` DBPF resources — without moving or
renaming mod files or breaking `.ts4script` depth rules.

LlamaPkg manages explicit per-mod priorities in SQLite (`mods.load_priority`) and
synchronizes a cleanly delimited, reversible block at the bottom of `Mods/Resource.cfg`
while preserving any user-authored directives above it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
import fnmatch
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from llamapkg.db import Database
from llamapkg.models import (
    DEFAULT_LOAD_PRIORITY,
    MAX_LOAD_PRIORITY,
    MIN_LOAD_PRIORITY,
    ModRecord,
)

PRIORITY_STEP = 100
MANAGED_BLOCK_BEGIN = "# >>> LlamaPkg Load-Order Priority Rules (managed automatically) >>>"
MANAGED_BLOCK_END = "# <<< LlamaPkg Load-Order Priority Rules <<<"

STANDARD_BASE_RESOURCE_CFG = """Priority 500
PackedFile *.package
PackedFile */*.package
PackedFile */*/*.package
PackedFile */*/*/*.package
PackedFile */*/*/*/*.package
PackedFile */*/*/*/*/*.package
"""

_PRIORITY_RE = re.compile(r"^\s*priority\s+(-?\d+)\s*$", re.IGNORECASE)
_PACKEDFILE_RE = re.compile(r"^\s*packedfile\s+(.+?)\s*$", re.IGNORECASE)


@dataclass(slots=True)
class PriorityRuleEntry:
    """Summary of one mod's load-order priority rule."""

    slug: str
    name: str
    priority: int
    enabled: bool
    package_files: list[str] = field(default_factory=list)

    @property
    def is_default(self) -> bool:
        return self.priority == DEFAULT_LOAD_PRIORITY

    @property
    def is_active_in_resource_cfg(self) -> bool:
        return self.enabled and (not self.is_default) and bool(self.package_files)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["is_default"] = self.is_default
        data["is_active_in_resource_cfg"] = self.is_active_in_resource_cfg
        return data


@dataclass(slots=True)
class PrioritySyncResult:
    """Result of synchronizing LlamaPkg's managed priority block into `Mods/Resource.cfg`."""

    resource_cfg_path: Path
    active_rules: list[PriorityRuleEntry] = field(default_factory=list)
    managed_block_present: bool = False
    changed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_cfg_path": str(self.resource_cfg_path),
            "active_rules": [r.to_dict() for r in self.active_rules],
            "managed_block_present": self.managed_block_present,
            "changed": self.changed,
        }


@dataclass(slots=True)
class ConflictResolutionResult:
    """Result of resolving a `.package` conflict by boosting one mod's priority above another."""

    winner_slug: str
    loser_slug: str
    winner_priority: int
    loser_priority: int
    sync: PrioritySyncResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "winner_slug": self.winner_slug,
            "loser_slug": self.loser_slug,
            "winner_priority": self.winner_priority,
            "loser_priority": self.loser_priority,
            "sync": self.sync.to_dict(),
        }


def validate_priority(value: int) -> int:
    """Validate and normalize a Sims 4 Resource.cfg priority integer (100-9999)."""
    try:
        ival = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid load priority {value!r}; expected an integer.") from exc
    if ival < MIN_LOAD_PRIORITY or ival > MAX_LOAD_PRIORITY:
        raise ValueError(
            f"Load priority must be between {MIN_LOAD_PRIORITY} and {MAX_LOAD_PRIORITY} (got {ival})."
        )
    return ival


def parse_resource_cfg_priorities(text: str) -> list[tuple[int, str]]:
    """Parse `(priority, packedfile_pattern)` pairs from a Sims 4 `Resource.cfg`."""
    rules: list[tuple[int, str]] = []
    current_priority = DEFAULT_LOAD_PRIORITY
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        m_prio = _PRIORITY_RE.match(line)
        if m_prio:
            current_priority = int(m_prio.group(1))
            continue
        m_pf = _PACKEDFILE_RE.match(line)
        if m_pf:
            pattern = m_pf.group(1).replace("\\", "/").lstrip("/")
            if pattern:
                rules.append((current_priority, pattern))
    return rules


def _packedfile_matches(rel_mods_path: str, pattern: str) -> bool:
    """Match a Mods/-relative `.package` path against a Sims 4 `PackedFile` pattern."""
    rel_norm = rel_mods_path.replace("\\", "/").lstrip("/").lower()
    pat_norm = pattern.replace("\\", "/").lstrip("/").lower()
    if rel_norm == pat_norm:
        return True
    rel_parts = rel_norm.split("/")
    pat_parts = pat_norm.split("/")
    if len(rel_parts) != len(pat_parts):
        return False
    return all(fnmatch.fnmatchcase(rp, pp) for rp, pp in zip(rel_parts, pat_parts, strict=True))


def effective_package_priority(
    rel_mods_path: str,
    rules: list[tuple[int, str]],
    *,
    default_priority: int = DEFAULT_LOAD_PRIORITY,
) -> int:
    """Compute the highest matching `Priority` for `rel_mods_path` under `Resource.cfg` rules."""
    matched: list[int] = []
    for prio, pat in rules:
        if _packedfile_matches(rel_mods_path, pat):
            matched.append(prio)
    if not matched:
        return default_priority
    return max(matched)


def determine_conflict_winner(
    file_a: str,
    owner_a: str | None,
    priority_a: int,
    file_b: str,
    owner_b: str | None,
    priority_b: int,
) -> tuple[str, str, bool]:
    """Return `(winning_side: 'a'|'b', reason, resolved_by_priority)` for two colliding packages.

    Higher numeric Priority overrides lower numeric Priority in The Sims 4.
    When priorities are equal, the game falls back to alphabetical path order.
    """
    label_a = owner_a or file_a
    label_b = owner_b or file_b
    if priority_a > priority_b:
        return "a", f"{label_a} wins (Priority {priority_a} > {priority_b})", True
    if priority_b > priority_a:
        return "b", f"{label_b} wins (Priority {priority_b} > {priority_a})", True
    # Equal priority: Sims 4 loads alphabetically; later overrides earlier or order is ambiguous.
    winner_side = "b" if file_b.lower() >= file_a.lower() else "a"
    winner_label = label_b if winner_side == "b" else label_a
    return (
        winner_side,
        f"Unresolved (equal Priority {priority_a}; alphabetical order favors {winner_label})",
        False,
    )


def list_priority_rules(
    db: Database,
    *,
    include_default: bool = False,
) -> list[PriorityRuleEntry]:
    """List mod load-order priority rules sorted highest priority first, then slug."""
    entries: list[PriorityRuleEntry] = []
    for mod in db.list_mods():
        if not include_default and mod.load_priority == DEFAULT_LOAD_PRIORITY:
            continue
        pkgs = sorted(
            mf.rel_mods_path.replace("\\", "/")
            for mf in mod.files
            if mf.file_type == "package"
        )
        entries.append(
            PriorityRuleEntry(
                slug=mod.slug,
                name=mod.name,
                priority=mod.load_priority,
                enabled=mod.enabled,
                package_files=pkgs,
            )
        )
    entries.sort(key=lambda e: (-e.priority, e.slug.lower()))
    return entries


def strip_managed_priority_block(content: str) -> str:
    """Remove any previously written LlamaPkg managed priority block from `Resource.cfg` text."""
    lines = content.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        stripped = line.strip()
        if stripped == MANAGED_BLOCK_BEGIN:
            inside = True
            continue
        if stripped == MANAGED_BLOCK_END:
            inside = False
            continue
        if not inside:
            out.append(line)
    # Trim trailing blank lines cleanly while leaving one trailing newline.
    while out and not out[-1].strip():
        out.pop()
    return ("\n".join(out) + "\n") if out else ""


def render_managed_priority_block(db: Database) -> tuple[str, list[PriorityRuleEntry]]:
    """Render the managed `Priority` / `PackedFile` block for enabled non-default mods."""
    active_rules = [
        entry
        for entry in list_priority_rules(db, include_default=False)
        if entry.is_active_in_resource_cfg
    ]
    if not active_rules:
        return "", []

    by_prio: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for entry in active_rules:
        for rel_pkg in entry.package_files:
            by_prio[entry.priority].append((entry.slug, rel_pkg))

    lines: list[str] = [MANAGED_BLOCK_BEGIN]
    for prio in sorted(by_prio.keys()):
        lines.append(f"Priority {prio}")
        for _slug, rel_pkg in sorted(by_prio[prio], key=lambda item: (item[0].lower(), item[1].lower())):
            lines.append(f"PackedFile {rel_pkg}")
        lines.append("")
    if lines[-1] == "":
        lines.pop()
    lines.append(MANAGED_BLOCK_END)
    return "\n".join(lines) + "\n", active_rules


def compose_resource_cfg(base_content: str | None, db: Database) -> tuple[str, list[PriorityRuleEntry], bool]:
    """Combine user/standard `Resource.cfg` directives with LlamaPkg's managed priority block."""
    raw_base = base_content if (base_content and base_content.strip()) else STANDARD_BASE_RESOURCE_CFG
    cleaned_base = strip_managed_priority_block(raw_base)
    if not cleaned_base.strip():
        cleaned_base = STANDARD_BASE_RESOURCE_CFG
    block, active_rules = render_managed_priority_block(db)
    if block:
        composed = cleaned_base.rstrip("\n") + "\n\n" + block
        return composed, active_rules, True
    return cleaned_base.rstrip("\n") + "\n", [], False


def is_resource_cfg_priority_synced(mods_dir: Path, db: Database) -> bool:
    """Return True if `Mods/Resource.cfg` matches LlamaPkg's expected priority block."""
    cfg_path = mods_dir / "Resource.cfg"
    block, active_rules = render_managed_priority_block(db)
    if not cfg_path.is_file():
        return not bool(active_rules)
    try:
        current = cfg_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    expected, _, _ = compose_resource_cfg(current, db)
    return current == expected


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".resource-cfg-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sync_resource_cfg_priorities(
    mods_dir: Path,
    db: Database,
    *,
    create_if_missing: bool = False,
) -> PrioritySyncResult:
    """Synchronize LlamaPkg's managed load-order priority block into `Mods/Resource.cfg`."""
    cfg_path = mods_dir / "Resource.cfg"
    existing: str | None = None
    if cfg_path.is_file():
        existing = cfg_path.read_text(encoding="utf-8", errors="replace")

    composed, active_rules, has_block = compose_resource_cfg(existing, db)
    if existing is None and not has_block and not create_if_missing:
        return PrioritySyncResult(
            resource_cfg_path=cfg_path,
            active_rules=[],
            managed_block_present=False,
            changed=False,
        )

    changed = existing != composed
    if changed:
        _atomic_write_text(cfg_path, composed)

    return PrioritySyncResult(
        resource_cfg_path=cfg_path,
        active_rules=active_rules,
        managed_block_present=has_block,
        changed=changed,
    )


def set_mod_priority(
    slug: str,
    priority: int,
    *,
    db: Database,
    mods_dir: Path,
) -> tuple[ModRecord, PrioritySyncResult]:
    """Set a mod's load priority (100-9999) and immediately sync `Mods/Resource.cfg`."""
    val = validate_priority(priority)
    updated = db.set_load_priority(slug, val)
    if updated is None:
        raise ValueError(f"Mod {slug!r} is not installed.")
    sync = sync_resource_cfg_priorities(mods_dir, db)
    return updated, sync


def reset_mod_priority(
    slug: str,
    *,
    db: Database,
    mods_dir: Path,
) -> tuple[ModRecord, PrioritySyncResult]:
    """Reset a mod's load priority back to Sims 4's default 500 and sync `Mods/Resource.cfg`."""
    return set_mod_priority(slug, DEFAULT_LOAD_PRIORITY, db=db, mods_dir=mods_dir)


def resolve_conflict_priority(
    winner_slug: str,
    loser_slug: str,
    *,
    db: Database,
    mods_dir: Path,
) -> ConflictResolutionResult:
    """Resolve a conflict by ensuring `winner_slug` has strictly higher priority than `loser_slug`."""
    winner = db.get_mod(winner_slug)
    if winner is None:
        raise ValueError(f"Winner mod {winner_slug!r} is not installed.")
    loser = db.get_mod(loser_slug)
    if loser is None:
        raise ValueError(f"Loser mod {loser_slug!r} is not installed.")
    if winner.slug.lower() == loser.slug.lower():
        raise ValueError("Winner and loser mods must be different mods.")

    winner_prio = winner.load_priority
    loser_prio = loser.load_priority

    if winner_prio <= loser_prio:
        if loser_prio >= MAX_LOAD_PRIORITY:
            loser_prio = MAX_LOAD_PRIORITY - PRIORITY_STEP
            db.set_load_priority(loser.slug, loser_prio)
            winner_prio = MAX_LOAD_PRIORITY
        else:
            winner_prio = min(
                MAX_LOAD_PRIORITY,
                max(DEFAULT_LOAD_PRIORITY, loser_prio) + PRIORITY_STEP,
            )
        db.set_load_priority(winner.slug, winner_prio)

    sync = sync_resource_cfg_priorities(mods_dir, db, create_if_missing=True)
    return ConflictResolutionResult(
        winner_slug=winner.slug,
        loser_slug=loser.slug,
        winner_priority=winner_prio,
        loser_priority=loser_prio,
        sync=sync,
    )
