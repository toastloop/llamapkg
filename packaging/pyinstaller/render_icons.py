# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Render LlamaPkg's SVG icon into Windows .ico and macOS .iconset PNGs using PyQt6."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import struct
import sys


def _render_svg_to_png_bytes(svg_path: Path, size: int) -> bytes:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6 import QtCore, QtGui  # type: ignore[import-not-found]

    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])
    _ = app

    img = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtCore.Qt.GlobalColor.transparent)
    try:
        from PyQt6 import QtSvg  # type: ignore[import-not-found]

        renderer = QtSvg.QSvgRenderer(str(svg_path))
        if not renderer.isValid():
            raise RuntimeError(f"Invalid SVG file: {svg_path}")
        painter = QtGui.QPainter(img)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        renderer.render(painter)
        painter.end()
    except ImportError as exc:
        icon = QtGui.QIcon(str(svg_path))
        pm = icon.pixmap(size, size)
        if pm.isNull():
            raise RuntimeError(
                f"Qt6 could not render SVG without PyQt6.QtSvg or qt6-svg-plugins: {svg_path}"
            ) from exc
        img = pm.toImage()

    buf = QtCore.QBuffer()
    buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    if not img.save(buf, "PNG"):
        raise RuntimeError(f"Failed encoding {size}x{size} PNG from {svg_path}")
    return bytes(buf.data())


def write_windows_ico(svg_path: Path, out_ico: Path) -> None:
    """Pack crisp PNG-encoded 16..256px icons into a standard Windows .ico file."""
    sizes = (16, 24, 32, 48, 64, 128, 256)
    frames = [(sz, _render_svg_to_png_bytes(svg_path, sz)) for sz in sizes]

    out_ico.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<HHH", 0, 1, len(frames))
    dir_entries: list[bytes] = []
    offset = 6 + 16 * len(frames)
    for sz, png in frames:
        dim = 0 if sz >= 256 else sz
        dir_entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset))
        offset += len(png)

    with out_ico.open("wb") as fh:
        fh.write(header)
        for entry in dir_entries:
            fh.write(entry)
        for _, png in frames:
            fh.write(png)


def write_macos_iconset(svg_path: Path, out_iconset_dir: Path) -> None:
    """Populate a macOS .iconset directory ready for `iconutil -c icns`."""
    out_iconset_dir.mkdir(parents=True, exist_ok=True)
    specs = (
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024),
    )
    for fname, sz in specs:
        (out_iconset_dir / fname).write_bytes(_render_svg_to_png_bytes(svg_path, sz))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render LlamaPkg SVG icon for Windows/macOS bundles.")
    parser.add_argument("--svg", required=True, type=Path)
    parser.add_argument("--ico", type=Path)
    parser.add_argument("--iconset", type=Path)
    args = parser.parse_args(argv)

    if args.ico:
        write_windows_ico(args.svg, args.ico)
        print(f"Wrote Windows icon: {args.ico}")
    if args.iconset:
        write_macos_iconset(args.svg, args.iconset)
        print(f"Wrote macOS iconset: {args.iconset}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
