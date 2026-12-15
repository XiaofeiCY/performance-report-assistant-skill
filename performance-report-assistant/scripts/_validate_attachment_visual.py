#!/usr/bin/env python
"""Offline replay of the Windows visual entry verification on a user-provided
Assistant screenshot, using the machine's real RapidOCR.

Usage:
  python -B -X utf8 performance-report-assistant/scripts/_validate_attachment_visual.py <absolute-image-path>

In-memory only: the image replaces the desktop capture via a patched
ImageGrab; foreground and occlusion checks are simulated, no window is
touched, nothing is written, and OCR text is never printed. Exit 0 only when
the full visual verification passes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from wecom_assistant import Window
from wecom_assistant_desktop import WindowsDesktop


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="absolute path of the Assistant screenshot")
    args = parser.parse_args(argv)
    image_path = args.image
    if not image_path.is_file():
        print(f"样本不存在：{image_path}", flush=True)
        return 2
    image = Image.open(image_path).convert("RGB")
    window = Window(("attachment", 0), "企业微信-智能助理",
                    (0, 0, image.width, image.height), 0)
    desktop = WindowsDesktop.__new__(WindowsDesktop)
    desktop.ocr = None
    desktop.require_foreground = Mock()
    desktop.prepare_screen_capture = Mock()
    desktop._display_regions = Mock(return_value=[window.box])
    desktop._occluded = Mock(return_value=False)
    with patch("PIL.ImageGrab.grab", return_value=image):
        ok, detail = desktop.visual_assistant_page(window)
    print(f"视觉入口验证：{'通过' if ok else '未通过'}（{detail}）", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
