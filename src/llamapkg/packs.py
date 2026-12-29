# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Sims 4 Pack Disabler (`-disablepacks:...` Steam / EA App Launch Options generator)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from llamapkg.config import AppPaths

PACK_CODE_RE = re.compile(r"^(EP|GP|SP|FP)(\d{1,3})$", re.IGNORECASE)
_KIND_ORDER = {"EP": 0, "GP": 1, "SP": 2, "FP": 3}


@dataclass(frozen=True, slots=True)
class Sims4Pack:
    """Metadata for a single official Sims 4 pack or kit."""

    code: str
    name: str
    kind: str  # "Expansion" | "Game Pack" | "Stuff Pack" | "Kit" | "Free Pack"

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "name": self.name, "kind": self.kind}


SIMS4_PACKS: tuple[Sims4Pack, ...] = (
    # Expansion Packs
    Sims4Pack("EP01", "Get to Work", "Expansion"),
    Sims4Pack("EP02", "Get Together", "Expansion"),
    Sims4Pack("EP03", "City Living", "Expansion"),
    Sims4Pack("EP04", "Cats & Dogs", "Expansion"),
    Sims4Pack("EP05", "Seasons", "Expansion"),
    Sims4Pack("EP06", "Get Famous", "Expansion"),
    Sims4Pack("EP07", "Island Living", "Expansion"),
    Sims4Pack("EP08", "Discover University", "Expansion"),
    Sims4Pack("EP09", "Eco Lifestyle", "Expansion"),
    Sims4Pack("EP10", "Snowy Escape", "Expansion"),
    Sims4Pack("EP11", "Cottage Living", "Expansion"),
    Sims4Pack("EP12", "High School Years", "Expansion"),
    Sims4Pack("EP13", "Growing Together", "Expansion"),
    Sims4Pack("EP14", "Horse Ranch", "Expansion"),
    Sims4Pack("EP15", "For Rent", "Expansion"),
    Sims4Pack("EP16", "Lovestruck", "Expansion"),
    Sims4Pack("EP17", "Life & Death", "Expansion"),
    Sims4Pack("EP18", "Businesses & Hobbies", "Expansion"),
    Sims4Pack("EP19", "Enchanted by Nature", "Expansion"),
    # Game Packs
    Sims4Pack("GP01", "Outdoor Retreat", "Game Pack"),
    Sims4Pack("GP02", "Spa Day", "Game Pack"),
    Sims4Pack("GP03", "Dine Out", "Game Pack"),
    Sims4Pack("GP04", "Vampires", "Game Pack"),
    Sims4Pack("GP05", "Parenthood", "Game Pack"),
    Sims4Pack("GP06", "Jungle Adventure", "Game Pack"),
    Sims4Pack("GP07", "StrangerVille", "Game Pack"),
    Sims4Pack("GP08", "Realm of Magic", "Game Pack"),
    Sims4Pack("GP09", "Star Wars: Journey to Batuu", "Game Pack"),
    Sims4Pack("GP10", "Dream Home Decorator", "Game Pack"),
    Sims4Pack("GP11", "My Wedding Stories", "Game Pack"),
    Sims4Pack("GP12", "Werewolves", "Game Pack"),
    # Stuff Packs
    Sims4Pack("SP01", "Luxury Party Stuff", "Stuff Pack"),
    Sims4Pack("SP02", "Perfect Patio Stuff", "Stuff Pack"),
    Sims4Pack("SP03", "Cool Kitchen Stuff", "Stuff Pack"),
    Sims4Pack("SP04", "Spooky Stuff", "Stuff Pack"),
    Sims4Pack("SP05", "Movie Hangout Stuff", "Stuff Pack"),
    Sims4Pack("SP06", "Romantic Garden Stuff", "Stuff Pack"),
    Sims4Pack("SP07", "Kids Room Stuff", "Stuff Pack"),
    Sims4Pack("SP08", "Backyard Stuff", "Stuff Pack"),
    Sims4Pack("SP09", "Vintage Glamour Stuff", "Stuff Pack"),
    Sims4Pack("SP10", "Bowling Night Stuff", "Stuff Pack"),
    Sims4Pack("SP11", "Fitness Stuff", "Stuff Pack"),
    Sims4Pack("SP12", "Toddler Stuff", "Stuff Pack"),
    Sims4Pack("SP13", "Laundry Day Stuff", "Stuff Pack"),
    Sims4Pack("SP14", "My First Pet Stuff", "Stuff Pack"),
    Sims4Pack("SP15", "Moschino Stuff", "Stuff Pack"),
    Sims4Pack("SP16", "Tiny Living Stuff", "Stuff Pack"),
    Sims4Pack("SP17", "Nifty Knitting Stuff", "Stuff Pack"),
    Sims4Pack("SP18", "Paranormal Stuff", "Stuff Pack"),
    Sims4Pack("SP46", "Home Chef Hustle Stuff", "Stuff Pack"),
    Sims4Pack("SP49", "Crystal Creations Stuff", "Stuff Pack"),
    # Kits & Free Packs
    Sims4Pack("SP20", "Throwback Fit Kit", "Kit"),
    Sims4Pack("SP21", "Country Kitchen Kit", "Kit"),
    Sims4Pack("SP22", "Bust the Dust Kit", "Kit"),
    Sims4Pack("SP23", "Courtyard Oasis Kit", "Kit"),
    Sims4Pack("SP24", "Fashion Street Kit", "Kit"),
    Sims4Pack("SP25", "Industrial Loft Kit", "Kit"),
    Sims4Pack("SP26", "Incheon Arrivals Kit", "Kit"),
    Sims4Pack("SP28", "Modern Menswear Kit", "Kit"),
    Sims4Pack("SP29", "Blooming Rooms Kit", "Kit"),
    Sims4Pack("SP30", "Carnaval Streetwear Kit", "Kit"),
    Sims4Pack("SP31", "Decor to the Max Kit", "Kit"),
    Sims4Pack("SP32", "Moonlight Chic Kit", "Kit"),
    Sims4Pack("SP33", "Little Campers Kit", "Kit"),
    Sims4Pack("SP34", "First Fits Kit", "Kit"),
    Sims4Pack("SP35", "Desert Luxe Kit", "Kit"),
    Sims4Pack("SP36", "Pastel Pop Kit", "Kit"),
    Sims4Pack("SP37", "Everyday Clutter Kit", "Kit"),
    Sims4Pack("SP38", "Simtimates Collection Kit", "Kit"),
    Sims4Pack("SP39", "Bathroom Clutter Kit", "Kit"),
    Sims4Pack("SP40", "Greenhouse Haven Kit", "Kit"),
    Sims4Pack("SP41", "Basement Treasures Kit", "Kit"),
    Sims4Pack("SP42", "Grunge Revival Kit", "Kit"),
    Sims4Pack("SP43", "Book Nook Kit", "Kit"),
    Sims4Pack("SP44", "Poolside Splash Kit", "Kit"),
    Sims4Pack("SP45", "Modern Luxe Kit", "Kit"),
    Sims4Pack("SP47", "Castle Estate Kit", "Kit"),
    Sims4Pack("SP48", "Goth Galore Kit", "Kit"),
    Sims4Pack("SP50", "Urban Homage Kit", "Kit"),
    Sims4Pack("SP51", "Party Essentials Kit", "Kit"),
    Sims4Pack("SP52", "Riviera Retreat Kit", "Kit"),
    Sims4Pack("SP53", "Cozy Bistro Kit", "Kit"),
    Sims4Pack("SP54", "Artist Studio Kit", "Kit"),
    Sims4Pack("SP55", "Storybook Nursery Kit", "Kit"),
    Sims4Pack("FP01", "Holiday Celebration Pack", "Free Pack"),
)

PACKS_BY_CODE: dict[str, Sims4Pack] = {p.code: p for p in SIMS4_PACKS}

# Mapping from official Sims 4 DBPF group/header numeric Pack IDs to pack codes.
# Used by the CAS CC scanner to identify required packs from CASP / EA GEOM group IDs.
PACK_ID_TO_CODE: dict[int, str] = {
    0x01: "GP01",  # Outdoor Retreat
    0x02: "FP01",  # Holiday Celebration Pack
    0x03: "EP01",  # Get to Work
    0x04: "SP01",  # Luxury Party Stuff
    0x05: "SP02",  # Perfect Patio Stuff
    0x06: "GP02",  # Spa Day
    0x07: "SP03",  # Cool Kitchen Stuff
    0x08: "SP04",  # Spooky Stuff
    0x09: "EP02",  # Get Together
    0x0A: "GP03",  # Dine Out
    0x0B: "SP05",  # Movie Hangout Stuff
    0x0C: "SP06",  # Romantic Garden Stuff
    0x0D: "SP07",  # Kids Room Stuff
    0x0E: "SP08",  # Backyard Stuff
    0x0F: "SP09",  # Vintage Glamour Stuff
    0x10: "SP10",  # Bowling Night Stuff
    0x11: "GP04",  # Vampires
    0x12: "GP05",  # Parenthood
    0x13: "GP06",  # Jungle Adventure
    0x14: "GP07",  # StrangerVille
    0x15: "GP08",  # Realm of Magic
    0x16: "GP09",  # Star Wars: Journey to Batuu
    0x17: "GP10",  # Dream Home Decorator
    0x18: "EP03",  # City Living
    0x19: "EP04",  # Cats & Dogs
    0x1A: "EP05",  # Seasons
    0x1B: "EP06",  # Get Famous
    0x1C: "EP07",  # Island Living
    0x1D: "EP08",  # Discover University
    0x1E: "EP09",  # Eco Lifestyle
    0x1F: "EP10",  # Snowy Escape
    0x20: "SP11",  # Fitness Stuff
    0x21: "SP12",  # Toddler Stuff
    0x22: "SP13",  # Laundry Day Stuff
    0x23: "SP14",  # My First Pet Stuff
    0x24: "SP15",  # Moschino Stuff
    0x25: "SP16",  # Tiny Living Stuff
    0x26: "SP17",  # Nifty Knitting Stuff
    0x27: "SP18",  # Paranormal Stuff
    0x34: "EP11",  # Cottage Living
    0x35: "EP12",  # High School Years
    0x36: "EP13",  # Growing Together
    0x37: "EP14",  # Horse Ranch
    0x38: "EP15",  # For Rent
    0x39: "EP16",  # Lovestruck
    0x3A: "EP17",  # Life & Death
    0x3B: "EP18",  # Businesses & Hobbies
    0x3C: "EP19",  # Enchanted by Nature
    0x3E: "GP11",  # My Wedding Stories
    0x3F: "GP12",  # Werewolves
}


def pack_code_from_id(pack_id: int) -> str | None:
    """Resolve an internal Sims 4 numeric Pack ID (0 = Base Game) to a pack code like 'EP05'."""
    if pack_id <= 0:
        return None
    return PACK_ID_TO_CODE.get(int(pack_id))


def format_pack_label(code: str) -> str:
    """Format a pack code with its human-readable pack name (e.g. 'EP05 (Seasons)')."""
    pack = PACKS_BY_CODE.get(code.upper())
    return f"{pack.code} ({pack.name})" if pack is not None else code.upper()


def detect_installed_packs(game_install_dir: Path | None = None) -> set[str] | None:
    """Detect installed Sims 4 pack folders (`EP01`, `GP01`, `SP01`, ...) inside the game install dir.

    Returns `None` if no Sims 4 installation directory is found (so callers never emit false
    'missing pack' warnings when the game binary directory isn't known).
    """
    candidates: list[Path] = []
    if game_install_dir is not None:
        candidates.append(game_install_dir.expanduser())
    else:
        home = Path.home()
        candidates.extend(
            [
                home / ".local" / "share" / "Steam" / "steamapps" / "common" / "The Sims 4",
                home / ".steam" / "steam" / "steamapps" / "common" / "The Sims 4",
                home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam" / "steamapps" / "common" / "The Sims 4",
            ]
        )

    for root in candidates:
        if not root.is_dir():
            continue
        # Confirm it looks like an actual Sims 4 install root (Game/ or Data/ present).
        if not ((root / "Game").is_dir() or (root / "Data").is_dir()):
            continue
        installed: set[str] = set()
        for child in root.iterdir():
            if not child.is_dir():
                continue
            m = PACK_CODE_RE.match(child.name)
            if m:
                installed.add(f"{m.group(1).upper()}{int(m.group(2)):02d}")
        return installed
    return None


def _pack_sort_key(code: str) -> tuple[int, int, str]:
    m = PACK_CODE_RE.match(code)
    if not m:
        return (99, 999, code)
    prefix, num = m.group(1).upper(), int(m.group(2))
    return (_KIND_ORDER.get(prefix, 50), num, code)


def normalize_pack_code(raw: str) -> str:
    """Validate and normalize a Sims 4 pack code (e.g. 'gp09' -> 'GP09')."""
    cleaned = raw.strip().upper()
    m = PACK_CODE_RE.match(cleaned)
    if not m:
        raise ValueError(
            f"Invalid Sims 4 pack code {raw!r}. Expected format like EP01, GP09, SP18, or FP01."
        )
    return f"{m.group(1).upper()}{int(m.group(2)):02d}"


def parse_pack_codes(raw_values: str | Iterable[str]) -> list[str]:
    """Parse comma/whitespace-separated or `-disablepacks:...` pack code strings."""
    tokens: list[str] = []
    if isinstance(raw_values, str):
        text = raw_values.strip()
        if text.lower().startswith("-disablepacks:"):
            text = text.split(":", 1)[1]
        tokens.extend(re.split(r"[\s,;]+", text))
    else:
        for item in raw_values:
            text = str(item).strip()
            if text.lower().startswith("-disablepacks:"):
                text = text.split(":", 1)[1]
            tokens.extend(re.split(r"[\s,;]+", text))

    seen: set[str] = set()
    normalized: list[str] = []
    for tok in tokens:
        if not tok:
            continue
        code = normalize_pack_code(tok)
        if code not in seen:
            seen.add(code)
            normalized.append(code)
    normalized.sort(key=_pack_sort_key)
    return normalized


def build_disable_packs_flag(codes: Iterable[str]) -> str:
    """Build the exact Sims 4 `-disablepacks:EP01,GP09` Launch Options flag."""
    normalized = parse_pack_codes(codes)
    if not normalized:
        return ""
    return f"-disablepacks:{','.join(normalized)}"


def disabled_packs_file(paths: AppPaths) -> Path:
    return paths.config_dir / "disabled_packs.json"


def load_disabled_packs(paths: AppPaths) -> list[str]:
    """Load persisted disabled pack codes from `~/.config/llamapkg/disabled_packs.json`."""
    target = disabled_packs_file(paths)
    if not target.is_file():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    raw_codes = raw.get("disabled_packs") if isinstance(raw, dict) else raw
    if not isinstance(raw_codes, list):
        return []
    valid: list[str] = []
    for item in raw_codes:
        try:
            code = normalize_pack_code(str(item))
            if code not in valid:
                valid.append(code)
        except ValueError:
            continue
    valid.sort(key=_pack_sort_key)
    return valid


def save_disabled_packs(paths: AppPaths, codes: Iterable[str]) -> list[str]:
    """Atomically persist disabled pack codes and return the sorted normalized list."""
    normalized = parse_pack_codes(codes)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    target = disabled_packs_file(paths)
    payload: dict[str, Any] = {
        "disabled_packs": normalized,
        "launch_flag": build_disable_packs_flag(normalized),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".disabled-packs-", suffix=".json", dir=paths.config_dir)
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
    return normalized


def list_packs_with_state(paths: AppPaths) -> list[tuple[Sims4Pack, bool]]:
    """Return `(pack, is_disabled)` for every known pack plus any custom disabled codes."""
    disabled = set(load_disabled_packs(paths))
    items: list[tuple[Sims4Pack, bool]] = [(p, p.code in disabled) for p in SIMS4_PACKS]
    for code in sorted(disabled, key=_pack_sort_key):
        if code not in PACKS_BY_CODE:
            prefix = code[:2]
            kind = {
                "EP": "Expansion",
                "GP": "Game Pack",
                "SP": "Stuff Pack",
                "FP": "Free Pack",
            }.get(prefix, "Custom")
            items.append((Sims4Pack(code=code, name=f"Custom Pack ({code})", kind=kind), True))
    return items
