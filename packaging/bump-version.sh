#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
# Atomically bump LlamaPkg's version across source, AppStream metainfo, and all packaging specs.
# Usage: ./packaging/bump-version.sh <new-version> [--dry-run] [--no-test]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NEW_VER=""
DRY_RUN=0
RUN_TEST=1

usage() {
  cat <<EOF
Usage: $(basename "$0") <version> [OPTIONS]

Atomically update LlamaPkg's version across pyproject.toml, __init__.py,
AppStream metainfo, Nix flake, Arch PKGBUILDs, RPM spec, Snapcraft,
Homebrew formula, and Inno Setup installer.

Options:
  --dry-run   Preview changes without writing any files
  --no-test   Skip running tests/test_packaging.py after updating
  -h, --help  Show this help message

Example:
  $(basename "$0") 0.2.0
  $(basename "$0") 0.2.0-rc.1 --dry-run
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --no-test) RUN_TEST=0; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "Error: unknown option '$1'" >&2; usage >&2; exit 2 ;;
    *)
      if [[ -n "${NEW_VER}" ]]; then
        echo "Error: unexpected extra argument '$1'" >&2
        exit 2
      fi
      NEW_VER="${1#v}"
      shift
      ;;
  esac
done

if [[ -z "${NEW_VER}" ]]; then
  echo "Error: missing required <version> argument." >&2
  usage >&2
  exit 2
fi

python3 - "${REPO_ROOT}" "${NEW_VER}" "${DRY_RUN}" <<'PY'
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import sys

repo = Path(sys.argv[1])
new_ver = sys.argv[2].strip()
dry_run = sys.argv[3] == "1"

if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?", new_ver):
    raise SystemExit(f"Error: invalid SemVer '{new_ver}' (expected e.g. 0.2.0 or 0.2.0-rc.1)")

today_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d")
rpm_date = datetime.now(timezone.utc).strftime("%a %b %d %Y")
updated: list[str] = []


def patch_file(rel_path: str, transform) -> None:
    path = repo / rel_path
    old = path.read_text(encoding="utf-8")
    new = transform(old)
    if new != old:
        updated.append(rel_path)
        if not dry_run:
            path.write_text(new, encoding="utf-8")


patch_file(
    "pyproject.toml",
    lambda s: re.sub(r'(?m)^version\s*=\s*"[^"]+"', f'version = "{new_ver}"', s, count=1),
)
patch_file(
    "src/llamapkg/__init__.py",
    lambda s: re.sub(r'(?m)^__version__\s*=\s*"[^"]+"', f'__version__ = "{new_ver}"', s, count=1),
)
patch_file(
    "flake.nix",
    lambda s: re.sub(r'(?m)^(\s*)version\s*=\s*"[^"]+";', rf'\1version = "{new_ver}";', s, count=1),
)
patch_file(
    "packaging/arch/PKGBUILD",
    lambda s: re.sub(
        r"(?m)^pkgrel=.*$",
        "pkgrel=1",
        re.sub(r"(?m)^pkgver=.*$", f"pkgver={new_ver}", s, count=1),
        count=1,
    ),
)
patch_file(
    "packaging/arch/PKGBUILD-bin",
    lambda s: re.sub(
        r"(?m)^pkgrel=.*$",
        "pkgrel=1",
        re.sub(r"(?m)^pkgver=.*$", f"pkgver={new_ver}", s, count=1),
        count=1,
    ),
)
patch_file(
    "packaging/snap/snapcraft.yaml",
    lambda s: re.sub(r"(?m)^version:\s*'[^']+'", f"version: '{new_ver}'", s, count=1),
)
patch_file(
    "packaging/windows/llamapkg.iss",
    lambda s: re.sub(
        r'(?m)^(\s*#define\s+AppVersion\s+)"[^"]+"',
        rf'\1"{new_ver}"',
        s,
        count=1,
    ),
)
patch_file(
    "packaging/homebrew/llamapkg.rb",
    lambda s: re.sub(
        r'(?m)^(\s*version\s+)"[^"]+"',
        rf'\1"{new_ver}"',
        re.sub(
            r"/releases/download/v[^/]+/llamapkg-[^-]+-linux-any\.tar\.gz",
            f"/releases/download/v{new_ver}/llamapkg-{new_ver}-linux-any.tar.gz",
            s,
            count=1,
        ),
        count=1,
    ),
)


def _patch_rpm(s: str) -> str:
    s = re.sub(
        r"%\{!\?_llamapkg_version:[^}]+\}",
        f"%{{!?_llamapkg_version:{new_ver}}}",
        s,
        count=1,
    )
    marker = f"- {new_ver}-1"
    if marker not in s and "%changelog\n" in s:
        entry = (
            f"%changelog\n"
            f"* {rpm_date} toastloop <https://github.com/toastloop/llamapkg> - {new_ver}-1\n"
            f"- Release LlamaPkg {new_ver}\n\n"
        )
        s = s.replace("%changelog\n", entry, 1)
    return s


patch_file("packaging/rpm/llamapkg.spec", _patch_rpm)


def _patch_metainfo(s: str) -> str:
    if f'version="{new_ver}"' in s:
        return s
    snippet = (
        "  <releases>\n"
        f'    <release version="{new_ver}" date="{today_iso}">\n'
        "      <description>\n"
        f"        <p>Release {new_ver} of LlamaPkg.</p>\n"
        "      </description>\n"
        "    </release>\n"
    )
    return s.replace("  <releases>\n", snippet, 1)


patch_file("assets/io.github.toastloop.LlamaPkg.metainfo.xml", _patch_metainfo)

mode = "DRY-RUN (would update)" if dry_run else "Updated"
if not updated:
    print(f"All files are already at version {new_ver}.")
else:
    print(f"{mode} {len(updated)} file(s) to version {new_ver}:")
    for rel in updated:
        print(f"  - {rel}")
PY

if [[ "${DRY_RUN}" -eq 0 && "${RUN_TEST}" -eq 1 ]]; then
  echo ""
  echo "Verifying packaging metadata consistency..."
  QT_QPA_PLATFORM=offscreen PYTHONPATH="${REPO_ROOT}/src" \
    python3 -W error::ResourceWarning -m unittest discover -s "${REPO_ROOT}/tests" -p "test_packaging.py" -v
  echo ""
  echo "Next steps:"
  echo "  1. Update CHANGELOG.md with highlights for v${NEW_VER}"
  echo "  2. git diff && git commit -am \"Release v${NEW_VER}\""
  echo "  3. git tag v${NEW_VER} && git push origin main v${NEW_VER}"
fi
