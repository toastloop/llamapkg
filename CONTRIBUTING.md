# Contributing to LlamaPkg

Thank you for your interest in contributing to LlamaPkg!

## Core Design Principles

- **Zero third-party Python runtime dependencies** for the core library, CLI, and TUI (Python 3.11+ standard library only). Optional GUI toolkits (`PyQt6`/`PySide6` and `PyGObject`/GTK4/libadwaita) must remain optional.
- **No anti-bot / CAPTCHA bypassing:** Never scrape around Cloudflare or bypass creator distribution flags (`allowModDistribution=false`); use the official browser handoff workflow instead.
- **Accessibility first:** Every new GUI control must expose an accessible name, description, tooltip, and keyboard shortcut via `src/llamapkg/ui/a11y.py`.
- **Feature parity:** Keep core workflows accessible from the CLI (`--json` supported), TUI, Qt6 GUI, and GTK4 GUI wherever practical.
- **REUSE 3.3 licensing compliance:** New Python or shell source files must include `SPDX-FileCopyrightText` and `SPDX-License-Identifier` (`MIT`) headers (verified automatically in CI by `fsfe/reuse-action`).

## Local Development Setup

```bash
git clone https://github.com/toastloop/llamapkg.git
cd llamapkg

# Run directly from source
./bin/llamapkg --help

# Optional: install dev & GUI dependencies on Debian/Ubuntu
sudo apt install python3-pyqt6 qt6-svg-plugins python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ffmpeg p7zip-full
```

Or on NixOS / Nix:

```bash
nix develop
```

## Running Tests & Linting

```bash
# Run the full test suite (matches Linux CI, including ResourceWarning checks)
make test

# Quick core & packaging tests
make test-fast

# Lint check
make lint
```

## Pull Request Workflow

1. Branch from `main`: `git checkout -b feat/my-change` or `fix/my-fix`.
2. Add or update unit tests in `tests/` covering your change.
3. Ensure `make test` and `make lint` pass cleanly with zero warnings.
4. Update `README.md` / `CHANGELOG.md` (`[Unreleased]`) if user-facing behavior changed.
5. Open a Pull Request targeting `main` and wait for Linux, macOS, and Windows CI checks to pass.

## Cutting a Release (Maintainers)

```bash
# 1. Bump all 10 versioned files and verify packaging metadata
make bump VER=0.2.0

# 2. Finalize CHANGELOG.md, commit, tag, and push
git commit -am "Release v0.2.0"
git tag v0.2.0
git push origin main v0.2.0
```
