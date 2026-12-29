#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
# Build LlamaPkg.app and LlamaPkg-<ver>-macos-<arch>.dmg (universal2 by default on universal2 Python).
set -euo pipefail
umask 022

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${REPO_ROOT}"

VERSION=""
OUT_DIR="${REPO_ROOT}/dist-macos"
TARGET_ARCH="universal2"
PYTHON_BIN="${PYTHON_BIN:-python3}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) VERSION="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --target-arch) TARGET_ARCH="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "${VERSION}" ]]; then
  VERSION="$("${PYTHON_BIN}" -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")"
fi

mkdir -p "${OUT_DIR}"
OUT_DIR="$(cd "${OUT_DIR}" && pwd)"

BUILD_DIR="${REPO_ROOT}/build-macos"
rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}"

ICONSET_DIR="${BUILD_DIR}/LlamaPkg.iconset"
ICNS_PATH="${BUILD_DIR}/LlamaPkg.icns"

"${PYTHON_BIN}" packaging/pyinstaller/render_icons.py \
  --svg assets/io.github.toastloop.LlamaPkg.svg \
  --iconset "${ICONSET_DIR}"
iconutil -c icns "${ICONSET_DIR}" -o "${ICNS_PATH}"

PYI_ARCH_ARGS=()
DMG_ARCH_LABEL="${TARGET_ARCH}"
if [[ "${TARGET_ARCH}" == "universal2" ]]; then
  PYI_ARCH_ARGS+=(--target-arch universal2)
  DMG_ARCH_LABEL="universal"
elif [[ -n "${TARGET_ARCH}" ]]; then
  PYI_ARCH_ARGS+=(--target-arch "${TARGET_ARCH}")
fi

echo "Building LlamaPkg v${VERSION} for macOS (${TARGET_ARCH})..."
"${PYTHON_BIN}" -m PyInstaller \
  --noconfirm \
  --clean \
  --onedir \
  --windowed \
  --name LlamaPkg \
  --osx-bundle-identifier io.github.toastloop.LlamaPkg \
  --icon "${ICNS_PATH}" \
  "${PYI_ARCH_ARGS[@]}" \
  --paths "${REPO_ROOT}/src" \
  --add-data "${REPO_ROOT}/src/llamapkg/ui/assets:llamapkg/ui/assets" \
  --add-data "${REPO_ROOT}/assets/io.github.toastloop.LlamaPkg.svg:assets" \
  --hidden-import llamapkg.ui.qt_app \
  --hidden-import PyQt6.QtSvg \
  --exclude-module gi \
  --exclude-module tkinter \
  --distpath "${BUILD_DIR}/dist" \
  --workpath "${BUILD_DIR}/work" \
  --specpath "${BUILD_DIR}" \
  "${REPO_ROOT}/packaging/pyinstaller/llamapkg_entry.py"

APP_BUNDLE="${BUILD_DIR}/dist/LlamaPkg.app"
if [[ ! -d "${APP_BUNDLE}" ]]; then
  echo "Error: expected app bundle not found at ${APP_BUNDLE}" >&2
  exit 1
fi

# Update CFBundleShortVersionString and CFBundleVersion in Info.plist.
PLIST="${APP_BUNDLE}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "${PLIST}" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string ${VERSION}" "${PLIST}"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${VERSION}" "${PLIST}" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string ${VERSION}" "${PLIST}"

# Ad-hoc sign so Apple Silicon Macs accept the arm64 Mach-O slice cleanly.
codesign --force --deep --sign - "${APP_BUNDLE}"

# Verify universal2 Mach-O architectures when requested.
if [[ "${TARGET_ARCH}" == "universal2" ]]; then
  file "${APP_BUNDLE}/Contents/MacOS/LlamaPkg"
  lipo -info "${APP_BUNDLE}/Contents/MacOS/LlamaPkg"
fi

# Stage drag-to-Applications DMG folder.
DMG_STAGE="${BUILD_DIR}/dmg-stage"
mkdir -p "${DMG_STAGE}"
cp -a "${APP_BUNDLE}" "${DMG_STAGE}/LlamaPkg.app"
ln -s /Applications "${DMG_STAGE}/Applications"
cp "${REPO_ROOT}/LICENSE" "${DMG_STAGE}/LICENSE.txt"

DMG_OUT="${OUT_DIR}/LlamaPkg-${VERSION}-macos-${DMG_ARCH_LABEL}.dmg"
rm -f "${DMG_OUT}"
hdiutil create \
  -volname "LlamaPkg ${VERSION}" \
  -srcfolder "${DMG_STAGE}" \
  -ov \
  -format UDZO \
  "${DMG_OUT}"

echo "Built macOS DMG: ${DMG_OUT}"
