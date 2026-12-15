"""Offline replay of two user-provided images. No desktop, clipboard or live input."""
from __future__ import annotations

import argparse
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from wecom_assistant import AssistantError, AssistantRun, Window
from wecom_assistant_desktop import WindowsDesktop
from wecom_visual_collection import (
    VisualCollection, answer_action, copy_icons, empty_targets, end_marker, local,
)


def replay(blank, completed):
    if completed.size != blank.size:
        raise AssistantError("回放要求同一尺寸的窗口样本")
    x, y = 2400, 101  # Synthetic secondary monitor origin, never a live click.
    w = Window(1, "企业微信-智能助理", (x, y, x+blank.width, y+blank.height), 1)
    desktop = WindowsDesktop.__new__(WindowsDesktop)
    desktop.user = Mock()
    desktop.input = Mock()
    desktop.ocr = None
    desktop._occluded = Mock(return_value=None)
    desktop._display_regions = Mock(return_value=[w.box])
    desktop.windows = Mock(return_value=[w])
    desktop.foreground = Mock(return_value=w)
    desktop.activate = Mock(return_value=w)
    desktop.controls = Mock(return_value=[])
    desktop.move_verified = Mock()
    desktop.verify_pointer = Mock()
    trace = Mock()
    run = AssistantRun(desktop, trace, SimpleNamespace(global_budget_seconds=120, resume_fingerprint=None))
    flow = VisualCollection(run)
    flow.window = w

    def capture(bbox, all_screens):
        if not all_screens:
            raise AssistantError("未启用跨屏裁剪")
        image = blank if desktop.input.click.called else completed
        return image.crop(local(bbox, w))

    with patch("PIL.ImageGrab.grab", side_effect=capture):
        frame = flow.page()
        try:
            empty_targets(frame, w, True)
        except AssistantError:
            pass
        else:
            raise AssistantError("旧回答被误认成空白页")
        targets = empty_targets(frame, w, False)
        icons = copy_icons(frame["image"], local(targets.editor, w))
        if len(icons) != 1:
            raise AssistantError("未定位唯一复制图标")
        marker = "PRAS-20260101-000000-1234"
        if answer_action(frame, marker, w) is not None:
            raise AssistantError("无标识的回答不得复制")
        # Inject only a synthetic OCR row. The icon pixels and neighboring
        # controls are the original sample. This is not a live marker test.
        a, b, c, d = icons[0]
        height = d-b
        frame["rows"].append((end_marker(marker).casefold(),
                              (x+a, y+b-3*height, x+c+10*height, y+b-2*height)))
        action = answer_action(frame, marker, w)
        if not action or action[0] != (x+a, y+b, x+c, y+d):
            raise AssistantError("合成标识与复制目标未对齐")
        if flow.execute("new", "", marker) is not None:
            raise AssistantError("新建阶段不应返回回答")
        desktop.input.click.assert_called_once_with(button="left", delay=0)
        desktop.verify_pointer.assert_called_once_with(w, targets.new)
        desktop.input.press.assert_not_called()
    print("离线回放通过：真实 OCR、新建模拟点击一次、空白页复核、唯一复制图标、旧回答拒绝、合成尾标定位。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blank")
    parser.add_argument("completed")
    args = parser.parse_args()
    with Image.open(args.blank) as blank, Image.open(args.completed) as completed:
        replay(blank.convert("RGB"), completed.convert("RGB"))
