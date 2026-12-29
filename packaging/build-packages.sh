#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT
# Reusable multi-format Linux packager for LlamaPkg.
# Builds: tar.gz, deb, rpm, pkg.tar.zst (Arch), AppImage, Flatpak, and Snap.
set -euo pipefail
umask 022

APP_NAME="llamapkg"
DISPLAY_NAME="LlamaPkg"
APP_ID="io.github.toastloop.LlamaPkg"
APP_URL="https://github.com/toastloop/LlamaPkg"
APP_SUMMARY="A Linux-native package manager for The Sims 4 mods, Tray items, and saves."
MAINTAINER="toastloop <https://github.com/toastloop/LlamaPkg>"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ALL_FORMATS=(tar.gz deb rpm pkg.tar.zst appimage flatpak snap)
SELECTED_FORMATS=()
OUT_DIR="${REPO_ROOT}/dist"
VERSION=""
RELEASE="1"
ARCH="$(uname -m)"
STRICT=0
CLEAN=0
KEEP_WORK=0
CHECK_TOOLS_ONLY=0

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Build Linux distribution packages for ${DISPLAY_NAME}.

Options:
  -f, --formats LIST     Comma-separated formats to build (default: all).
                         Supported: tar.gz, deb, rpm, pkg.tar.zst (alias: arch),
                                    appimage, flatpak, snap
  -o, --out-dir DIR      Output directory for built packages (default: ./dist)
  -v, --version VER      Override package version (default: read from pyproject.toml)
      --release NUM      Package release number for deb/rpm/arch (default: 1)
      --arch ARCH        Target architecture for AppImage/Flatpak/Snap (default: ${ARCH})
      --strict           Fail if any requested format's host tool is missing
      --clean            Remove output directory before building
      --keep-work        Keep temporary staging workspace for inspection
      --check-tools      Show available packaging tools and exit
  -h, --help             Show this help message

Examples:
  $(basename "$0") --check-tools
  $(basename "$0") --formats tar.gz,deb,pkg.tar.zst
  $(basename "$0") --formats rpm,appimage,flatpak,snap --strict
EOF
}

detect_version() {
  python3 - "${REPO_ROOT}/pyproject.toml" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as fh:
    data = tomllib.load(fh)
print(data["project"]["version"])
PY
}

normalize_format() {
  case "${1,,}" in
    tar.gz|tarball|tgz) echo "tar.gz" ;;
    deb|debian|ubuntu) echo "deb" ;;
    rpm|fedora|redhat|rhel) echo "rpm" ;;
    pkg.tar.zst|arch|pacman|zst) echo "pkg.tar.zst" ;;
    appimage) echo "appimage" ;;
    flatpak) echo "flatpak" ;;
    snap|snapcraft) echo "snap" ;;
    all) echo "all" ;;
    *)
      echo "Error: unknown package format '$1'." >&2
      exit 2
      ;;
  esac
}

find_appimagetool() {
  if [[ -n "${APPIMAGETOOL:-}" && -x "${APPIMAGETOOL}" ]]; then
    echo "${APPIMAGETOOL}"
    return 0
  fi
  for cand in appimagetool appimagetool-x86_64.AppImage appimagetool-aarch64.AppImage; do
    if command -v "${cand}" >/dev/null 2>&1; then
      command -v "${cand}"
      return 0
    fi
  done
  return 1
}

check_tools_matrix() {
  printf "%-14s %-12s %s\n" "FORMAT" "STATUS" "TOOL / INSTALL HINT"
  printf "%-14s %-12s %s\n" "------" "------" "-------------------"

  if command -v tar >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "tar.gz" "READY" "$(command -v tar)"
  else
    printf "%-14s %-12s %s\n" "tar.gz" "MISSING" "Install tar"
  fi

  if command -v dpkg-deb >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "deb" "READY" "$(command -v dpkg-deb)"
  else
    printf "%-14s %-12s %s\n" "deb" "MISSING" "apt install dpkg-dev / dnf install dpkg"
  fi

  if command -v rpmbuild >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "rpm" "READY" "$(command -v rpmbuild)"
  else
    printf "%-14s %-12s %s\n" "rpm" "MISSING" "dnf install rpm-build / apt install rpm"
  fi

  if command -v makepkg >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "pkg.tar.zst" "READY" "$(command -v makepkg) (native)"
  elif command -v bsdtar >/dev/null 2>&1 && command -v zstd >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "pkg.tar.zst" "READY" "$(command -v bsdtar) + $(command -v zstd) (cross-build)"
  else
    printf "%-14s %-12s %s\n" "pkg.tar.zst" "MISSING" "Install makepkg OR libarchive-tools (bsdtar) + zstd"
  fi

  local ait=""
  if ait="$(find_appimagetool 2>/dev/null)"; then
    printf "%-14s %-12s %s\n" "appimage" "READY" "${ait}"
  else
    printf "%-14s %-12s %s\n" "appimage" "MISSING" "Install appimagetool (or set APPIMAGETOOL=/path/to/appimagetool)"
  fi

  if command -v flatpak-builder >/dev/null 2>&1 && command -v flatpak >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "flatpak" "READY" "$(command -v flatpak-builder)"
  else
    printf "%-14s %-12s %s\n" "flatpak" "MISSING" "Install flatpak + flatpak-builder + org.gnome.Sdk//51"
  fi

  if command -v snapcraft >/dev/null 2>&1; then
    printf "%-14s %-12s %s\n" "snap" "READY" "$(command -v snapcraft)"
  else
    printf "%-14s %-12s %s\n" "snap" "MISSING" "snap install snapcraft --classic"
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -f|--formats)
      IFS=',' read -ra _raw_fmts <<< "$2"
      for _f in "${_raw_fmts[@]}"; do
        _nf="$(normalize_format "$_f")"
        if [[ "$_nf" == "all" ]]; then
          SELECTED_FORMATS=("${ALL_FORMATS[@]}")
        else
          SELECTED_FORMATS+=("$_nf")
        fi
      done
      shift 2
      ;;
    -o|--out-dir)
      OUT_DIR="$2"
      shift 2
      ;;
    -v|--version)
      VERSION="$2"
      shift 2
      ;;
    --release)
      RELEASE="$2"
      shift 2
      ;;
    --arch)
      ARCH="$2"
      shift 2
      ;;
    --strict)
      STRICT=1
      shift
      ;;
    --clean)
      CLEAN=1
      shift
      ;;
    --keep-work)
      KEEP_WORK=1
      shift
      ;;
    --check-tools)
      CHECK_TOOLS_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: unknown option '$1'." >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "${CHECK_TOOLS_ONLY}" -eq 1 ]]; then
  check_tools_matrix
  exit 0
fi

if [[ ${#SELECTED_FORMATS[@]} -eq 0 ]]; then
  SELECTED_FORMATS=("${ALL_FORMATS[@]}")
fi

if [[ -z "${VERSION}" ]]; then
  VERSION="$(detect_version)"
fi

if [[ "${CLEAN}" -eq 1 ]]; then
  rm -rf "${OUT_DIR}"
fi
mkdir -p "${OUT_DIR}"
OUT_DIR="$(cd "${OUT_DIR}" && pwd)"

WORK_DIR="$(mktemp -d -t llamapkg-pkg-XXXXXX)"
cleanup() {
  if [[ "${KEEP_WORK}" -eq 1 ]]; then
    echo "Keeping temporary workspace: ${WORK_DIR}"
  else
    rm -rf "${WORK_DIR}"
  fi
}
trap cleanup EXIT

# Build a clean FHS `/usr` staging root shared by tar.gz, deb, pkg.tar.zst, and AppImage.
STAGE_ROOT="${WORK_DIR}/stage-fhs"
prepare_fhs_stage() {
  rm -rf "${STAGE_ROOT}"
  mkdir -p \
    "${STAGE_ROOT}/usr/bin" \
    "${STAGE_ROOT}/usr/lib/${APP_NAME}" \
    "${STAGE_ROOT}/usr/share/applications" \
    "${STAGE_ROOT}/usr/share/icons/hicolor/scalable/apps" \
    "${STAGE_ROOT}/usr/share/metainfo" \
    "${STAGE_ROOT}/usr/share/licenses/${APP_NAME}" \
    "${STAGE_ROOT}/usr/share/doc/${APP_NAME}" \
    "${STAGE_ROOT}/usr/share/bash-completion/completions" \
    "${STAGE_ROOT}/usr/share/zsh/site-functions" \
    "${STAGE_ROOT}/usr/share/fish/vendor_completions.d"

  cp -a "${REPO_ROOT}/src/llamapkg" "${STAGE_ROOT}/usr/lib/${APP_NAME}/llamapkg"
  find "${STAGE_ROOT}/usr/lib/${APP_NAME}" -type d -name "__pycache__" -exec rm -rf {} +
  find "${STAGE_ROOT}/usr/lib/${APP_NAME}" -type f -name "*.pyc" -delete

  cat <<'EOF' > "${STAGE_ROOT}/usr/bin/llamapkg"
#!/bin/sh
export PYTHONPATH="/usr/lib/llamapkg${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m llamapkg "$@"
EOF
  chmod 0755 "${STAGE_ROOT}/usr/bin/llamapkg"

  cat <<'EOF' > "${STAGE_ROOT}/usr/bin/llamapkg-gui"
#!/bin/sh
export PYTHONPATH="/usr/lib/llamapkg${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m llamapkg gui "$@"
EOF
  chmod 0755 "${STAGE_ROOT}/usr/bin/llamapkg-gui"

  install -Dm644 "${REPO_ROOT}/assets/${APP_ID}.desktop" \
    "${STAGE_ROOT}/usr/share/applications/${APP_ID}.desktop"
  install -Dm644 "${REPO_ROOT}/assets/${APP_ID}.svg" \
    "${STAGE_ROOT}/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
  install -Dm644 "${REPO_ROOT}/assets/${APP_ID}.metainfo.xml" \
    "${STAGE_ROOT}/usr/share/metainfo/${APP_ID}.metainfo.xml"
  install -Dm644 "${REPO_ROOT}/LICENSE" \
    "${STAGE_ROOT}/usr/share/licenses/${APP_NAME}/LICENSE"
  install -Dm644 "${REPO_ROOT}/README.md" \
    "${STAGE_ROOT}/usr/share/doc/${APP_NAME}/README.md"

  PYTHONPATH="${REPO_ROOT}/src" python3 -m llamapkg completion bash \
    > "${STAGE_ROOT}/usr/share/bash-completion/completions/llamapkg"
  PYTHONPATH="${REPO_ROOT}/src" python3 -m llamapkg completion zsh \
    > "${STAGE_ROOT}/usr/share/zsh/site-functions/_llamapkg"
  PYTHONPATH="${REPO_ROOT}/src" python3 -m llamapkg completion fish \
    > "${STAGE_ROOT}/usr/share/fish/vendor_completions.d/llamapkg.fish"

  find "${STAGE_ROOT}" -type d -exec chmod 0755 {} +
  find "${STAGE_ROOT}/usr/lib/${APP_NAME}" -type f -exec chmod 0644 {} +
  chmod 0644 \
    "${STAGE_ROOT}/usr/share/bash-completion/completions/llamapkg" \
    "${STAGE_ROOT}/usr/share/zsh/site-functions/_llamapkg" \
    "${STAGE_ROOT}/usr/share/fish/vendor_completions.d/llamapkg.fish"
}

# Create a clean source tarball (used by rpmbuild and Arch makepkg).
SOURCE_TARBALL="${WORK_DIR}/${APP_NAME}-${VERSION}.tar.gz"
prepare_source_tarball() {
  if [[ -f "${SOURCE_TARBALL}" ]]; then
    return 0
  fi
  local src_stage="${WORK_DIR}/src-export/${APP_NAME}-${VERSION}"
  mkdir -p "${src_stage}"
  cp -a \
    "${REPO_ROOT}/pyproject.toml" \
    "${REPO_ROOT}/MANIFEST.in" \
    "${REPO_ROOT}/LICENSE" \
    "${REPO_ROOT}/README.md" \
    "${REPO_ROOT}/src" \
    "${REPO_ROOT}/assets" \
    "${REPO_ROOT}/bin" \
    "${src_stage}/"
  find "${src_stage}" -type d -name "__pycache__" -exec rm -rf {} +
  find "${src_stage}" -type f -name "*.pyc" -delete
  tar -czf "${SOURCE_TARBALL}" -C "${WORK_DIR}/src-export" "${APP_NAME}-${VERSION}"
}

declare -A RESULT_STATUS=()
declare -A RESULT_DETAIL=()
HAD_FAILURE=0

record_result() {
  local fmt="$1" status="$2" detail="$3"
  RESULT_STATUS["$fmt"]="$status"
  RESULT_DETAIL["$fmt"]="$detail"
  if [[ "$status" == "FAILED" ]]; then
    HAD_FAILURE=1
  elif [[ "$status" == "SKIPPED" && "${STRICT}" -eq 1 ]]; then
    HAD_FAILURE=1
  fi
}

build_targz() {
  if ! command -v tar >/dev/null 2>&1; then
    record_result "tar.gz" "SKIPPED" "Missing tool: tar"
    return 0
  fi
  local root_name="${APP_NAME}-${VERSION}-linux-any"
  local bundle="${WORK_DIR}/targz/${root_name}"
  mkdir -p "${bundle}"
  cp -a "${STAGE_ROOT}/usr" "${bundle}/usr"
  cp -a "${REPO_ROOT}/LICENSE" "${REPO_ROOT}/README.md" "${bundle}/"

  # Make portable wrappers inside tarball resolve relative to installation prefix.
  cat <<'EOF' > "${bundle}/install.sh"
#!/usr/bin/env bash
set -euo pipefail
umask 022
PREFIX="${PREFIX:-/usr/local}"
if [[ "${1:-}" == "--user" ]]; then
  PREFIX="${HOME}/.local"
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "${PREFIX}/bin" "${PREFIX}/lib/llamapkg" \
  "${PREFIX}/share/applications" \
  "${PREFIX}/share/icons/hicolor/scalable/apps" \
  "${PREFIX}/share/metainfo" \
  "${PREFIX}/share/licenses/llamapkg" \
  "${PREFIX}/share/doc/llamapkg" \
  "${PREFIX}/share/bash-completion/completions" \
  "${PREFIX}/share/zsh/site-functions" \
  "${PREFIX}/share/fish/vendor_completions.d"

rm -rf "${PREFIX}/lib/llamapkg/llamapkg"
cp -a "${SCRIPT_DIR}/usr/lib/llamapkg/llamapkg" "${PREFIX}/lib/llamapkg/llamapkg"

cat <<WRAP > "${PREFIX}/bin/llamapkg"
#!/bin/sh
export PYTHONPATH="${PREFIX}/lib/llamapkg\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m llamapkg "\$@"
WRAP
chmod 0755 "${PREFIX}/bin/llamapkg"

cat <<WRAP > "${PREFIX}/bin/llamapkg-gui"
#!/bin/sh
export PYTHONPATH="${PREFIX}/lib/llamapkg\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m llamapkg gui "\$@"
WRAP
chmod 0755 "${PREFIX}/bin/llamapkg-gui"

install -Dm644 "${SCRIPT_DIR}/usr/share/applications/io.github.toastloop.LlamaPkg.desktop" \
  "${PREFIX}/share/applications/io.github.toastloop.LlamaPkg.desktop"
install -Dm644 "${SCRIPT_DIR}/usr/share/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg" \
  "${PREFIX}/share/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg"
install -Dm644 "${SCRIPT_DIR}/usr/share/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml" \
  "${PREFIX}/share/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml"
install -Dm644 "${SCRIPT_DIR}/LICENSE" "${PREFIX}/share/licenses/llamapkg/LICENSE"
install -Dm644 "${SCRIPT_DIR}/README.md" "${PREFIX}/share/doc/llamapkg/README.md"
install -Dm644 "${SCRIPT_DIR}/usr/share/bash-completion/completions/llamapkg" \
  "${PREFIX}/share/bash-completion/completions/llamapkg"
install -Dm644 "${SCRIPT_DIR}/usr/share/zsh/site-functions/_llamapkg" \
  "${PREFIX}/share/zsh/site-functions/_llamapkg"
install -Dm644 "${SCRIPT_DIR}/usr/share/fish/vendor_completions.d/llamapkg.fish" \
  "${PREFIX}/share/fish/vendor_completions.d/llamapkg.fish"

echo "Installed LlamaPkg into ${PREFIX}"
EOF
  chmod 0755 "${bundle}/install.sh"

  cat <<'EOF' > "${bundle}/uninstall.sh"
#!/usr/bin/env bash
set -euo pipefail
umask 022
PREFIX="${PREFIX:-/usr/local}"
if [[ "${1:-}" == "--user" ]]; then
  PREFIX="${HOME}/.local"
fi
rm -rf \
  "${PREFIX}/bin/llamapkg" \
  "${PREFIX}/bin/llamapkg-gui" \
  "${PREFIX}/lib/llamapkg" \
  "${PREFIX}/share/applications/io.github.toastloop.LlamaPkg.desktop" \
  "${PREFIX}/share/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg" \
  "${PREFIX}/share/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml" \
  "${PREFIX}/share/licenses/llamapkg" \
  "${PREFIX}/share/doc/llamapkg" \
  "${PREFIX}/share/bash-completion/completions/llamapkg" \
  "${PREFIX}/share/zsh/site-functions/_llamapkg" \
  "${PREFIX}/share/fish/vendor_completions.d/llamapkg.fish"
echo "Removed LlamaPkg from ${PREFIX}"
EOF
  chmod 0755 "${bundle}/uninstall.sh"

  local out_file="${OUT_DIR}/${root_name}.tar.gz"
  tar -czf "${out_file}" -C "${WORK_DIR}/targz" "${root_name}"
  record_result "tar.gz" "BUILT" "${out_file}"
}

build_deb() {
  if ! command -v dpkg-deb >/dev/null 2>&1; then
    record_result "deb" "SKIPPED" "Missing tool: dpkg-deb (apt install dpkg-dev)"
    return 0
  fi
  local deb_stage="${WORK_DIR}/deb/${APP_NAME}_${VERSION}-${RELEASE}_all"
  mkdir -p "${deb_stage}/DEBIAN"
  chmod 0755 "${deb_stage}" "${deb_stage}/DEBIAN"
  cp -a "${STAGE_ROOT}/usr" "${deb_stage}/usr"

  local installed_kb
  installed_kb="$(du -sk "${deb_stage}/usr" | awk '{print $1}')"

  cat <<EOF > "${deb_stage}/DEBIAN/control"
Package: ${APP_NAME}
Version: ${VERSION}-${RELEASE}
Section: games
Priority: optional
Architecture: all
Installed-Size: ${installed_kb}
Maintainer: ${MAINTAINER}
Homepage: ${APP_URL}
Depends: python3 (>= 3.11)
Recommends: python3-pyqt6 | python3-gi, qt6-svg-plugins, gir1.2-gtk-4.0, gir1.2-adw-1, p7zip-full, libnotify-bin, ffmpeg
Description: ${APP_SUMMARY}
 LlamaPkg is an unofficial, fan-made, Linux-native package manager for
 The Sims 4 (Steam/Proton, Flatpak Steam, Heroic, Lutris, and Bottles).
 Includes CLI, zero-dependency curses TUI, and native Qt6 & GTK4 GUIs.
EOF
  chmod 0644 "${deb_stage}/DEBIAN/control"

  cat <<'EOF' > "${deb_stage}/DEBIAN/postinst"
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
EOF
  chmod 0755 "${deb_stage}/DEBIAN/postinst"
  cp "${deb_stage}/DEBIAN/postinst" "${deb_stage}/DEBIAN/postrm"
  chmod 0755 "${deb_stage}/DEBIAN/postrm"

  local out_file="${OUT_DIR}/${APP_NAME}_${VERSION}-${RELEASE}_all.deb"
  if dpkg-deb --help 2>&1 | grep -q -- '--root-owner-group'; then
    dpkg-deb --build --root-owner-group "${deb_stage}" "${out_file}" >/dev/null
  else
    dpkg-deb --build "${deb_stage}" "${out_file}" >/dev/null
  fi
  record_result "deb" "BUILT" "${out_file}"
}

build_rpm() {
  if ! command -v rpmbuild >/dev/null 2>&1; then
    record_result "rpm" "SKIPPED" "Missing tool: rpmbuild (dnf install rpm-build / apt install rpm)"
    return 0
  fi
  prepare_source_tarball
  local topdir="${WORK_DIR}/rpmbuild"
  mkdir -p "${topdir}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}
  cp "${SOURCE_TARBALL}" "${topdir}/SOURCES/${APP_NAME}-${VERSION}.tar.gz"
  cp "${SCRIPT_DIR}/rpm/llamapkg.spec" "${topdir}/SPECS/llamapkg.spec"

  rpmbuild \
    --define "_topdir ${topdir}" \
    --define "_llamapkg_version ${VERSION}" \
    --define "_llamapkg_release ${RELEASE}" \
    --define "dist %{nil}" \
    -bb "${topdir}/SPECS/llamapkg.spec" >/dev/null

  local built_rpm
  built_rpm="$(find "${topdir}/RPMS" -type f -name '*.rpm' | head -n 1)"
  if [[ -z "${built_rpm}" ]]; then
    record_result "rpm" "FAILED" "rpmbuild succeeded but no .rpm artifact was found"
    return 0
  fi
  local out_file="${OUT_DIR}/${APP_NAME}-${VERSION}-${RELEASE}.noarch.rpm"
  cp "${built_rpm}" "${out_file}"
  record_result "rpm" "BUILT" "${out_file}"
}

build_arch() {
  local out_file="${OUT_DIR}/${APP_NAME}-${VERSION}-${RELEASE}-any.pkg.tar.zst"

  # Path A: Native Arch makepkg when installed and not running as root.
  if command -v makepkg >/dev/null 2>&1 && [[ "$(id -u)" -ne 0 ]]; then
    prepare_source_tarball
    local arch_dir="${WORK_DIR}/arch-makepkg"
    mkdir -p "${arch_dir}"
    cp "${SOURCE_TARBALL}" "${arch_dir}/${APP_NAME}-${VERSION}.tar.gz"
    sed -e "s/^pkgver=.*/pkgver=${VERSION}/" -e "s/^pkgrel=.*/pkgrel=${RELEASE}/" \
      "${SCRIPT_DIR}/arch/PKGBUILD" > "${arch_dir}/PKGBUILD"
    (
      cd "${arch_dir}"
      PKGDEST="${OUT_DIR}" PKGEXT='.pkg.tar.zst' makepkg -f --noconfirm --nodeps >/dev/null
    )
    local built_pkg
    built_pkg="$(find "${OUT_DIR}" -maxdepth 1 -type f -name "${APP_NAME}-${VERSION}-${RELEASE}-*.pkg.tar.zst" | head -n 1)"
    if [[ -n "${built_pkg}" ]]; then
      record_result "pkg.tar.zst" "BUILT" "${built_pkg}"
      return 0
    fi
  fi

  # Path B: Portable cross-build of a valid pacman .pkg.tar.zst using bsdtar + zstd.
  if ! command -v bsdtar >/dev/null 2>&1 || ! command -v zstd >/dev/null 2>&1; then
    record_result "pkg.tar.zst" "SKIPPED" "Missing tools: makepkg OR bsdtar + zstd (apt install libarchive-tools zstd)"
    return 0
  fi

  local pkg_root="${WORK_DIR}/arch-pkg"
  mkdir -p "${pkg_root}"
  cp -a "${STAGE_ROOT}/usr" "${pkg_root}/usr"

  local total_size build_date
  total_size="$(du -sb "${pkg_root}/usr" | awk '{print $1}')"
  build_date="$(date -u +%s)"

  cat <<EOF > "${pkg_root}/.PKGINFO"
# Generated by LlamaPkg build-packages.sh
pkgname = ${APP_NAME}
pkgbase = ${APP_NAME}
pkgver = ${VERSION}-${RELEASE}
pkgdesc = ${APP_SUMMARY}
url = ${APP_URL}
builddate = ${build_date}
packager = ${MAINTAINER}
size = ${total_size}
arch = any
license = MIT
depend = python
depend = hicolor-icon-theme
optdepend = python-pyqt6: native Qt6 desktop GUI (KDE/LXQt)
optdepend = qt6-svg: SVG icon rendering for Qt6 GUI
optdepend = pyside6: alternative Qt6 desktop GUI
optdepend = python-gobject: native GTK4/libadwaita desktop GUI (GNOME)
optdepend = gtk4: GTK4 GUI toolkit
optdepend = libadwaita: libadwaita theme integration for GTK4 GUI
optdepend = 7zip: extract .7z and .rar mod archives
optdepend = ffmpeg: WebP/AVIF cover photo conversion for GTK4
optdepend = libnotify: desktop notifications for mod updates and EA patches
optdepend = clamav: optional Layer 3 antivirus scanning
EOF

  (
    cd "${pkg_root}"
    LC_ALL=C bsdtar --no-xattrs -czf .MTREE --format=mtree \
      --options='!all,use-set,type,uid,gid,mode,time,size,md5,sha256,link' \
      .PKGINFO usr
    LC_ALL=C bsdtar --no-xattrs -cf - .PKGINFO .MTREE usr | zstd -19 -T0 -q -o "${out_file}"
  )
  record_result "pkg.tar.zst" "BUILT" "${out_file}"
}

build_appimage() {
  local appdir="${WORK_DIR}/${DISPLAY_NAME}.AppDir"
  mkdir -p "${appdir}"
  cp -a "${STAGE_ROOT}/usr" "${appdir}/usr"
  cp "${REPO_ROOT}/assets/${APP_ID}.desktop" "${appdir}/${APP_ID}.desktop"
  cp "${REPO_ROOT}/assets/${APP_ID}.svg" "${appdir}/${APP_ID}.svg"
  if command -v rsvg-convert >/dev/null 2>&1; then
    rsvg-convert -w 256 -h 256 "${REPO_ROOT}/assets/${APP_ID}.svg" -o "${appdir}/${APP_ID}.png"
    ln -sf "${APP_ID}.png" "${appdir}/.DirIcon"
  elif command -v magick >/dev/null 2>&1; then
    magick -background none "${REPO_ROOT}/assets/${APP_ID}.svg" -resize 256x256 "${appdir}/${APP_ID}.png"
    ln -sf "${APP_ID}.png" "${appdir}/.DirIcon"
  else
    cp "${REPO_ROOT}/assets/${APP_ID}.svg" "${appdir}/.DirIcon"
  fi

  cat <<'EOF' > "${appdir}/AppRun"
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PYTHONPATH="${HERE}/usr/lib/llamapkg${PYTHONPATH:+:$PYTHONPATH}"
if [ "$#" -eq 0 ]; then
  exec python3 -m llamapkg gui
fi
exec python3 -m llamapkg "$@"
EOF
  chmod 0755 "${appdir}/AppRun"

  local ait=""
  if ! ait="$(find_appimagetool 2>/dev/null)"; then
    record_result "appimage" "SKIPPED" "Missing tool: appimagetool (AppDir verified; download appimagetool or set APPIMAGETOOL=...)"
    return 0
  fi

  local out_file="${OUT_DIR}/${DISPLAY_NAME}-${VERSION}-${ARCH}.AppImage"
  ARCH="${ARCH}" "${ait}" --no-appstream "${appdir}" "${out_file}" >/dev/null
  chmod 0755 "${out_file}"
  record_result "appimage" "BUILT" "${out_file}"
}

build_flatpak() {
  if ! command -v flatpak-builder >/dev/null 2>&1 || ! command -v flatpak >/dev/null 2>&1; then
    record_result "flatpak" "SKIPPED" "Missing tools: flatpak + flatpak-builder (install + org.gnome.Sdk//51)"
    return 0
  fi
  local fp_build="${WORK_DIR}/flatpak-build"
  local fp_repo="${WORK_DIR}/flatpak-repo"
  local out_file="${OUT_DIR}/${DISPLAY_NAME}-${VERSION}-${ARCH}.flatpak"

  flatpak-builder --force-clean --repo="${fp_repo}" "${fp_build}" \
    "${SCRIPT_DIR}/flatpak/${APP_ID}.yml" >/dev/null
  flatpak build-bundle "${fp_repo}" "${out_file}" "${APP_ID}" >/dev/null
  record_result "flatpak" "BUILT" "${out_file}"
}

build_snap() {
  if ! command -v snapcraft >/dev/null 2>&1; then
    record_result "snap" "SKIPPED" "Missing tool: snapcraft (snap install snapcraft --classic)"
    return 0
  fi
  local snap_work="${WORK_DIR}/snap-src"
  mkdir -p "${snap_work}/snap"
  cp -a \
    "${REPO_ROOT}/pyproject.toml" \
    "${REPO_ROOT}/MANIFEST.in" \
    "${REPO_ROOT}/LICENSE" \
    "${REPO_ROOT}/README.md" \
    "${REPO_ROOT}/src" \
    "${REPO_ROOT}/assets" \
    "${snap_work}/"
  sed -e "s/^version:.*/version: '${VERSION}'/" \
      -e "s|source: \.\./\.\.|source: .|" \
    "${SCRIPT_DIR}/snap/snapcraft.yaml" > "${snap_work}/snap/snapcraft.yaml"

  local out_file="${OUT_DIR}/${APP_NAME}_${VERSION}_${ARCH}.snap"
  (
    cd "${snap_work}"
    snapcraft pack --output "${out_file}" >/dev/null
  )
  record_result "snap" "BUILT" "${out_file}"
}

echo "Packaging ${DISPLAY_NAME} v${VERSION}-${RELEASE} (${ARCH}) -> ${OUT_DIR}"
prepare_fhs_stage

for fmt in "${SELECTED_FORMATS[@]}"; do
  case "${fmt}" in
    tar.gz)      build_targz ;;
    deb)         build_deb ;;
    rpm)         build_rpm ;;
    pkg.tar.zst) build_arch ;;
    appimage)    build_appimage ;;
    flatpak)     build_flatpak ;;
    snap)        build_snap ;;
  esac
done

# Generate SHA256SUMS.txt for all built artifacts in OUT_DIR.
BUILT_FILES=()
for fmt in "${SELECTED_FORMATS[@]}"; do
  if [[ "${RESULT_STATUS[$fmt]:-}" == "BUILT" && -f "${RESULT_DETAIL[$fmt]}" ]]; then
    BUILT_FILES+=("$(basename "${RESULT_DETAIL[$fmt]}")")
  fi
done
if [[ ${#BUILT_FILES[@]} -gt 0 ]]; then
  (
    cd "${OUT_DIR}"
    sha256sum "${BUILT_FILES[@]}" > SHA256SUMS.txt
  )
fi

echo ""
printf "%-14s %-10s %s\n" "FORMAT" "STATUS" "ARTIFACT / NOTE"
printf "%-14s %-10s %s\n" "------" "------" "---------------"
for fmt in "${SELECTED_FORMATS[@]}"; do
  st="${RESULT_STATUS[$fmt]:-UNKNOWN}"
  det="${RESULT_DETAIL[$fmt]:-}"
  if [[ "${st}" == "BUILT" && -f "${det}" ]]; then
    sz="$(du -h "${det}" | awk '{print $1}')"
    printf "%-14s %-10s %s (%s)\n" "${fmt}" "${st}" "${det}" "${sz}"
  else
    printf "%-14s %-10s %s\n" "${fmt}" "${st}" "${det}"
  fi
done
if [[ ${#BUILT_FILES[@]} -gt 0 ]]; then
  echo ""
  echo "Checksums written to: ${OUT_DIR}/SHA256SUMS.txt"
fi

exit "${HAD_FAILURE}"
