#!/usr/bin/env python
"""Offline contract tests for the shared Mac/Windows Assistant state machine."""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

import numpy
from PIL import Image, ImageDraw, ImageGrab

import collect_wecom_smart_summary as cli
from wecom_assistant import AssistantError, AssistantPending, AssistantRun, Control, Window, composer_controls
from wecom_assistant_desktop import (
    Desktop, MacDesktop, WindowsDesktop, composer_placeholder_candidates,
    composer_tool_layout, confidence_value, mac_send_icon_matches,
    visual_assistant_anchors, visual_composer_boxes,
)
import wecom_assistant_desktop as desktop_api


FINGERPRINT = "PRAS-20261205-111111-1234"
PROMPT = f"请原样保留采集标识：{FINGERPRINT}\n总结指定周期。"
ANSWER = f"{FINGERPRINT}\n完成了一项工作。"
MAIN = Window("main", "企业微信", (0, 0, 1000, 800))
ASSISTANT = Window("assistant", "智能助理·大圆", (0, 0, 900, 700))


def control(path, role, name="", value="", box=(20, 20, 70, 65)):
    return Control(path, role, (name,) if name else (), value, box, None)


ENTRY = control((0,), "button", "助理")
NEW_CHAT = control((0, 0), "button", "新建会话")
COPY = control((1, 1, 3), "button", "复制", box=(200, 400, 230, 430))
MARKER = control((1, 1, 1), "text", value=FINGERPRINT)
PARAGRAPH = control((1, 1, 2), "text", value="完成了一项工作。")
SEND = control((2, 2), "button", "发送", box=(630, 625, 660, 655))


class FakeDesktop:
    def __init__(self, shortcut=False):
        self.active = MAIN
        self.can_shortcut = shortcut
        self.shortcut_name = "double-option" if shortcut else "off"
        self.assistant_titles = set(Desktop.assistant_titles)
        self.visual_page = None
        self.visual_windows = []
        self.actions = []
        self.draft = ""
        self.answer = []
        self.clipboard = "上一次的内容"
        self.stamp = 11
        self.new_clipboard = ANSWER
        self.cancel_foreground = False
        self.entry = [ENTRY]
        self.entry_after_enlarge = None
        self.enlarged_main = None
        self.enlarge_targets = []
        self.ocr_windows = []
        self.ocr_entry = None
        self.settle_reads = 0

    def visual_assistant_page(self, window):
        self.visual_windows.append(window)
        return self.visual_page

    def windows(self):
        return [self.active]

    def controls(self, window):
        if window.key == MAIN.key:
            if window == self.enlarged_main and self.entry_after_enlarge is not None:
                return self.entry_after_enlarge
            return self.entry
        if self.settle_reads:
            self.settle_reads -= 1
            return []
        editor = control((2, 1), "editor", value=self.draft, box=(200, 550, 650, 640))
        return [NEW_CHAT, editor, *([SEND] if self.draft else []), *self.answer]

    def main_window(self, windows):
        return MAIN if MAIN in windows else None

    def activate(self, window):
        self.active = window
        return window

    def foreground(self):
        return self.active

    def shortcut(self, window):
        if self.can_shortcut:
            self.actions.append("shortcut")
            self.active = ASSISTANT
        return self.can_shortcut

    def visual_entry(self, window):
        self.ocr_windows.append(window)
        return self.ocr_entry

    def enlarge(self, window):
        self.enlarge_targets.append(window)
        if window == MAIN and self.enlarged_main is not None:
            self.active = self.enlarged_main
        return self.active

    def focus(self, window, candidate):
        self.actions.append("focus")

    def paste(self, window, candidate, prompt):
        self.actions.append("paste")
        self.draft = prompt
        if self.cancel_foreground:
            self.active = None

    def click(self, window, candidate):
        self.actions.extend(candidate.names)
        if candidate == ENTRY:
            self.active = ASSISTANT
        elif candidate == NEW_CHAT:
            self.answer = []
            self.draft = ""
        elif candidate == SEND:
            self.draft = ""
            self.answer = [MARKER, PARAGRAPH, COPY]
        elif candidate == COPY and self.new_clipboard is not None:
            self.clipboard = self.new_clipboard
            self.stamp += 1

    def clipboard_stamp(self):
        return self.stamp

    def clipboard_text(self):
        return self.clipboard


class NavigationRunMixin:
    def runner(self, desktop, **opts):
        args = argparse.Namespace(
            global_budget_seconds=20, max_wait_seconds=1, stable_seconds=0,
            assistant_context=[], assistant_enter_sends=False, poll_interval=3,
        )
        for field, value in opts.items():
            setattr(args, field, value)
        run = AssistantRun(desktop, Mock(), args)
        # A virtual desktop advances deterministically on polling.
        run.wait = lambda seconds, probe, **_: next(
            (value for value in (probe() for _ in range(8)) if value is not None), None,
        )
        return run


class WindowsForegroundTests(NavigationRunMixin, unittest.TestCase):
    def test_background_handoff_only_waits_for_the_selected_target(self):
        for success in (True, False):
            clock = [0.]
            desktop = WindowsDesktop.__new__(WindowsDesktop)
            desktop.user = Mock()
            desktop.user.SetForegroundWindow.return_value = 0
            desktop.user.IsIconic.return_value = False
            desktop.window = Mock(return_value=ASSISTANT)
            desktop.input = Mock()
            desktop.activation_deadline = 6.
            desktop.foreground = Mock(side_effect=lambda: ASSISTANT if success and clock[0] > 2 else MAIN)
            with patch.object(desktop_api.time, "monotonic", side_effect=lambda: clock[0]), \
                 patch.object(desktop_api.time, "sleep", side_effect=lambda t: clock.__setitem__(0, clock[0]+t)):
                if success:
                    self.assertEqual(desktop.activate(ASSISTANT), ASSISTANT)
                else:
                    with self.assertRaisesRegex(AssistantError, "置前超时"):
                        desktop.activate(ASSISTANT)
            self.assertLess(clock[0], 6.11)
            desktop.user.SetForegroundWindow.assert_called_once()
            self.assertFalse(desktop.input.mock_calls)

    def test_restore_settles_before_binding_controls(self):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        settled = Window(MAIN.key, MAIN.title, (-820, 20, 180, 820))
        desktop.foreground = Mock(side_effect=[MAIN, settled] + [settled]*6)
        desktop.user = Mock()
        clock = [0.]
        with patch.object(desktop_api.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(desktop_api.time, "sleep", side_effect=lambda t: clock.__setitem__(0, clock[0]+t)):
            self.assertEqual(desktop.activate(MAIN), settled)
        self.assertGreaterEqual(clock[0], .33)
        desktop.user.SetForegroundWindow.assert_not_called()

    def test_activation_never_follows_a_focus_switch(self):
        for other in (None, ASSISTANT):
            desktop = WindowsDesktop.__new__(WindowsDesktop)
            desktop.foreground = Mock(side_effect=[MAIN, other, MAIN])
            with self.assertRaisesRegex(AssistantError, "置前稳定检查"):
                desktop.activate(MAIN)
            self.assertEqual(desktop.foreground.call_count, 2)

    def test_changes_during_control_read_are_distinguished_and_redacted(self):
        for current, reason in [(None, "失去前台"),
                                (Window("hidden", "private", MAIN.box), "另一企微窗口"),
                                (Window(MAIN.key, "private", (1, 0, 1001, 800)), "边界发生变化")]:
            desktop = FakeDesktop()
            desktop.foreground = Mock(side_effect=[MAIN, current])
            with self.assertRaisesRegex(AssistantError, "读取控件后.*" + reason) as caught:
                self.runner(desktop).fresh(MAIN)
            self.assertNotIn("private", str(caught.exception))
            self.assertNotIn("hidden", str(caught.exception))
            self.assertFalse(desktop.actions)

    def test_ocr_cannot_outlive_window_position(self):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        other = Window(MAIN.key, MAIN.title, (1, 0, 1001, 800))
        desktop.foreground = Mock(side_effect=[MAIN, MAIN, other])
        desktop._occluded = Mock(return_value=None)
        desktop._capture_region = Mock(return_value=Image.new("RGB", (1000, 800), "white"))
        desktop.ocr = Mock(return_value=([], None))
        frame = {}
        with patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}), \
             self.assertRaisesRegex(AssistantError, "OCR 后.*边界发生变化"):
            desktop.visual_assistant_page(MAIN, evidence=frame)
        self.assertEqual(frame, {})


class WindowsOpeningTests(unittest.TestCase):
    """Run the real entry and Win32 inspection code against a virtual clock and handles."""

    def simulate(self, frames, *, x=40, sidebar=False, budget=15, extra=False, moving=False):
        clock = [0.]
        self.events = []
        self.reads = []
        self.trace = Mock()
        main = Window((1, 1001), "企业微信", MAIN.box, 1)
        popup = Window((2, 1002), "企业微信-智能助理", (x, 20, x+900, 720), 2)
        other = Window((3, 1003), "私密对话框", MAIN.box, 3)
        duplicate = Window((4, 1004), popup.title, popup.box, 4)
        windows = {w.native: w for w in (main, popup, other, duplicate)}
        d = WindowsDesktop.__new__(WindowsDesktop)
        d.shortcut_name = "off" if sidebar else "shift-alt-d"
        d.activate = lambda w: w
        d.shortcut = lambda w: False if sidebar else self.events.append("shortcut") or True
        d.click = lambda w, c: self.events.append("sidebar")
        d.enlarge = Mock(side_effect=AssertionError("unexpected resize"))

        def front():
            if not self.events:
                return 1
            handle = 2 if len(self.events) == 2 else frames[min(len(self.reads), len(frames)-1)]
            self.reads.append(handle)
            return handle

        def enumerate_windows():
            result = [main]
            if self.reads and self.reads[-1] == 2:
                result.append(popup)
            if self.events and extra:
                result.append(duplicate)
            return result

        def rect(hwnd, raw):
            if hwnd == 8:
                return 0
            r = raw._obj
            r.left, r.top, r.right, r.bottom = windows[hwnd].box
            if moving and hwnd == 2 and len(self.reads) < 4:
                r.left += 40
            return 1

        def process(handle, flags, buf, size):
            buf.value = "private-app.exe" if handle == 1005 else "WXWork.exe"
            return 1

        d.windows = enumerate_windows
        d.user = NS(GetForegroundWindow=front, IsWindowVisible=lambda h: h != 6,
                    GetWindowThreadProcessId=lambda h, p: setattr(p._obj, "value", 1000+h),
                    GetWindowRect=rect,
                    GetWindowTextW=lambda h, b, n: setattr(b, "value", windows[h].title))
        d.kernel = NS(OpenProcess=lambda flags, inherit, pid: 0 if pid == 1007 else pid,
                      QueryFullProcessImageNameW=process, CloseHandle=Mock())
        self.page_reads = []

        def controls(w):
            if self.events:
                self.page_reads.append((w.native, clock[0]))
            return [ENTRY] if w == main else []

        d.controls = controls
        d.visual_assistant_page = Mock(return_value=(True, "测试入口已验证"))
        self.visual = d.visual_assistant_page
        with patch.object(desktop_api.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(desktop_api.time, "sleep", side_effect=lambda t: clock.__setitem__(0, clock[0]+t)):
            run = AssistantRun(d, self.trace, NS(global_budget_seconds=budget))
            try:
                self.assertEqual(run.open(), popup)
            finally:
                self.elapsed = clock[0]

    def test_gap_to_popup_on_either_display_without_early_reads(self):
        for x in (40, -1700, 2200):
            for frames in ([2], [0, 0, 2], [1, 0, 1, 2]):
                with self.subTest(x=x, frames=frames):
                    self.simulate(frames, x=x)
                    self.assertEqual(self.events, ["shortcut"])
                    self.assertTrue(all(h == 2 and t >= .25 for h, t in self.page_reads))
                    self.visual.assert_called_once()
                    self.assertLess(self.elapsed, 4)
                    log = next(entry.kwargs for entry in self.trace.log.call_args_list
                               if entry.kwargs.get("method") == "entry_foreground")
                    self.assertEqual((log["source"], log["status"], log["empty_reads"]),
                                     ("shortcut", "stable", frames.count(0)))

    def test_moving_popup_must_settle_again_before_controls(self):
        self.simulate([2], x=-1700, moving=True)
        self.assertGreaterEqual(self.page_reads[0][1], 3 * .08 + .25)
        self.visual.assert_called_once()

    def test_focus_loss_after_window_binding_still_stops(self):
        with self.assertRaisesRegex(AssistantError, "读取控件前.*失去前台"):
            self.simulate([2] * 5 + [0, 2])
        self.assertEqual(self.events, ["shortcut"])
        self.assertFalse(self.page_reads)
        self.visual.assert_not_called()

    def test_sidebar_uses_the_same_passive_handoff(self):
        self.simulate([0, 2], x=-1400, sidebar=True)
        self.assertEqual(self.events, ["sidebar"])
        self.visual.assert_called_once()

    def test_timeout_stops_without_fallback_or_capture(self):
        for frames, sidebar, limit in [([0], False, 4), ([0, 1], False, 4),
                                       ([0], True, 6), ([0], False, .32), ([1, 2], False, .2)]:
            with self.subTest(frames=frames, limit=limit):
                with self.assertRaisesRegex(AssistantError, "超时|时间上限"):
                    self.simulate(frames, sidebar=sidebar, budget=limit if limit < 1 else 15)
                self.assertAlmostEqual(self.elapsed, limit)
                self.assertEqual(self.events, ["sidebar" if sidebar else "shortcut"])
                self.assertFalse(self.page_reads)
                self.visual.assert_not_called()

    def test_unsafe_foreground_fails_closed_with_redacted_reason(self):
        for hwnd, message in [(3, "其他企微窗口"), (5, "非企微"), (6, "不可见"),
                              (7, "无法核实.*归属"), (8, "边界")]:
            with self.subTest(hwnd=hwnd):
                with self.assertRaisesRegex(AssistantError, message) as caught:
                    self.simulate([0, hwnd, 2])
                self.assertEqual(self.events, ["shortcut"])
                self.assertEqual(self.reads, [0, hwnd])
                self.assertFalse(self.page_reads)
                self.visual.assert_not_called()
                log = str(self.trace.log.call_args_list) + str(caught.exception)
                for secret in ("私密对话框", "private-app", "WXWork.exe", str(1000+hwnd)):
                    self.assertNotIn(secret, log)

    def test_popup_loss_or_conflict_never_follows_another_window(self):
        for frames, extra in [([2, 0, 2], False), ([2, 1], False), ([2, 4], False),
                              ([2], True), ([1], True)]:
            with self.subTest(frames=frames, extra=extra):
                with self.assertRaises(AssistantError):
                    self.simulate(frames, extra=extra)
                self.assertEqual(self.events, ["shortcut"])
                self.assertFalse(self.page_reads)
                self.visual.assert_not_called()

    def test_unchanged_main_can_still_fall_back_to_verified_sidebar(self):
        self.simulate([1])
        self.assertEqual(self.events, ["shortcut", "sidebar"])
        self.visual.assert_called_once()


class AssistantNavigationTests(NavigationRunMixin, unittest.TestCase):

    def test_untitled_mac_popup_has_text_entry_and_one_large_composer(self):
        popup = Window("mac-popup", "", (-1491, -40, -531, 680))
        heading = control((0, 1), "text", value="智能助理", box=(-1442, 11, -1380, 35))
        new_chat = control((0, 6), "text", value="新建会话", box=(-1442, 97, -1388, 119))
        badge = control((0, 3), "editor", box=(-1335, 17, -1317, 29))
        composer = control((0, 27, 0), "editor", box=(-1206, 546, -555, 608))
        controls = [heading, new_chat, badge, composer]
        run = self.runner(FakeDesktop())
        self.assertTrue(run.assistant_page(popup, controls))
        self.assertEqual(composer_controls(popup, controls), [composer])
        self.assertFalse(run.assistant_page(popup, [heading, new_chat, badge]))
        self.assertEqual(run.visual_only, False)

    def test_mac_shortcut_and_rebind_late_rendering_window(self):
        desktop = FakeDesktop(shortcut=True)
        desktop.settle_reads = 2
        result = self.runner(desktop).open()
        self.assertEqual(result, ASSISTANT)
        self.assertEqual(desktop.actions, ["shortcut"])

    def test_windows_default_shortcut_validates_before_sidebar(self):
        desktop = FakeDesktop()
        desktop.shortcut_name = "double-ctrl"
        desktop.require_foreground = Mock()

        def press(key):
            desktop.actions.append(key)
            if desktop.actions == ["ctrl", "ctrl"]:
                desktop.active = ASSISTANT

        desktop.input = NS(press=press)
        desktop.shortcut = lambda window: WindowsDesktop.shortcut(desktop, window)
        run = self.runner(desktop)
        with patch.object(desktop_api.time, "sleep"):
            self.assertEqual(run.open(), ASSISTANT)
        self.assertEqual(desktop.actions, ["ctrl", "ctrl"])
        self.assertEqual(desktop.require_foreground.call_args_list, [call(MAIN), call(MAIN)])
        self.assertEqual(desktop.enlarge_targets, [])
        run.trace.log.assert_any_call(stage=run.stage, method="shortcut", hotkey="double-ctrl", status="verified")

    def test_windows_side_entry_full_run(self):
        desktop = FakeDesktop()
        shifted_entry = control((0,), "button", "助理", box=(20, 740, 70, 785))
        desktop.entry = [shifted_entry]
        # In production the coordinates are refreshed by the native adapter.
        actual = desktop.click

        def click(window, candidate):
            actual(window, candidate)
            if candidate == shifted_entry:
                desktop.active = ASSISTANT

        desktop.click = click
        run = self.runner(desktop)
        self.assertEqual(run.collect(run.open(), PROMPT, FINGERPRINT), ANSWER)
        self.assertEqual(desktop.actions, ["助理", "新建会话", "focus", "paste", "发送", "复制"])

    def test_already_open(self):
        desktop = FakeDesktop(shortcut=True)
        desktop.active = ASSISTANT
        self.assertEqual(self.runner(desktop).open(), ASSISTANT)
        self.assertEqual(desktop.actions, [])
        self.assertEqual(desktop.enlarge_targets, [])

    def test_shortcut_failure_enlarges_before_rechecking_controls(self):
        desktop = FakeDesktop()
        desktop.shortcut_name = "double-ctrl"
        desktop.shortcut = Mock(return_value=True)
        desktop.entry = []
        desktop.enlarged_main = Window("main", "企业微信", (-40, 10, 1460, 1000))
        moved = control((2,), "button", "助理", box=(-28, 860, 24, 899))
        desktop.entry_after_enlarge = [moved]
        desktop.click = Mock(side_effect=lambda *_: setattr(desktop, "active", ASSISTANT))
        run = self.runner(desktop)
        self.assertEqual(run.open(), ASSISTANT)
        desktop.shortcut.assert_called_once_with(MAIN)
        self.assertEqual(desktop.enlarge_targets, [MAIN])
        self.assertEqual(desktop.ocr_windows, [])
        desktop.click.assert_called_once_with(desktop.enlarged_main, moved)
        entry_sequence = [entry for entry in run.trace.log.call_args_list
                          if entry.kwargs.get("method") in {"shortcut", "sidebar"}]
        self.assertEqual(entry_sequence, [
            call(stage=run.stage, method="shortcut", hotkey="double-ctrl", status="attempted"),
            call(stage=run.stage, method="shortcut", hotkey="double-ctrl", status="not_opened"),
            call(stage=run.stage, method="sidebar", status="searching"),
            call(stage=run.stage, method="sidebar", status="attempted"),
            call(stage=run.stage, method="sidebar", status="verified"),
        ])

    def test_sidebar_ocr_uses_only_the_enlarged_geometry(self):
        desktop = FakeDesktop()
        desktop.entry = []
        desktop.enlarged_main = Window("main", "企业微信", (-40, 10, 1460, 1000))
        desktop.ocr_entry = control((), "button", "助理", box=(-28, 860, 24, 899))
        desktop.click = Mock(side_effect=lambda *_: setattr(desktop, "active", ASSISTANT))
        self.assertEqual(self.runner(desktop).open(), ASSISTANT)
        self.assertEqual(desktop.enlarge_targets, [MAIN])
        self.assertEqual(desktop.ocr_windows, [desktop.enlarged_main, desktop.enlarged_main])
        desktop.click.assert_called_once_with(desktop.enlarged_main, desktop.ocr_entry)

    def test_small_recognized_popup_can_enlarge_independently(self):
        desktop = FakeDesktop()
        popup = Window("assistant", "智能助理·大圆", (0, 0, 430, 420))
        desktop.active = popup
        native_controls = desktop.controls
        desktop.controls = lambda window: [NEW_CHAT] if window == popup else native_controls(window)
        desktop.enlarge = Mock(side_effect=lambda _: desktop.activate(ASSISTANT))
        self.assertEqual(self.runner(desktop).open(), ASSISTANT)
        desktop.enlarge.assert_called_once_with(popup)

    def test_popup_opened_by_sidebar_can_enlarge_without_changing_main_window(self):
        desktop = FakeDesktop()
        popup = Window("assistant", "智能助理·大圆", (0, 0, 430, 420))
        controls = desktop.controls
        desktop.controls = lambda window: [NEW_CHAT] if window == popup else controls(window)
        desktop.click = Mock(side_effect=lambda *_: desktop.activate(popup))
        desktop.enlarge = Mock(side_effect=lambda _: desktop.activate(ASSISTANT))
        self.assertEqual(self.runner(desktop).open(), ASSISTANT)
        desktop.enlarge.assert_called_once_with(popup)
        desktop.click.assert_called_once_with(MAIN, ENTRY)

    def test_enlarge_rejects_foreground_change_before_click(self):
        desktop = FakeDesktop()
        desktop.entry = []
        desktop.enlarge = Mock(return_value=ASSISTANT)
        with self.assertRaisesRegex(AssistantError, "窗口归属"):
            self.runner(desktop).open()
        self.assertEqual(desktop.actions, [])

    def test_ambiguous_sidebar_never_clicks(self):
        desktop = FakeDesktop()
        desktop.entry += [control((1,), "button", "助理", box=(20, 95, 70, 125))]
        with self.assertRaisesRegex(AssistantError, "多个候选"):
            self.runner(desktop).open()
        self.assertEqual(desktop.actions, [])

    def test_missing_sidebar_never_clicks(self):
        desktop = FakeDesktop()
        desktop.entry = [control((0,), "button", "助理设置")]
        with self.assertRaisesRegex(AssistantError, "没有唯一"):
            self.runner(desktop).open()
        self.assertEqual(desktop.actions, [])

    def test_source_label_is_checked_before_paste(self):
        desktop = FakeDesktop()
        run = self.runner(desktop, assistant_context=["选定项目群"])
        with self.assertRaisesRegex(AssistantError, "来源标签"):
            run.collect(run.open(), PROMPT, FINGERPRINT)
        self.assertNotIn("paste", desktop.actions)

    def test_foreground_loss_after_paste_never_sends(self):
        desktop = FakeDesktop()
        desktop.cancel_foreground = True
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "失去前台"):
            run.collect(run.open(), PROMPT, FINGERPRINT)
        self.assertNotIn("发送", desktop.actions)

    def test_reject_unchanged_clipboard_even_if_marked(self):
        desktop = FakeDesktop()
        desktop.clipboard = ANSWER
        desktop.new_clipboard = None
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "剪贴板未更新"):
            run.collect(run.open(), PROMPT, FINGERPRINT)

    def test_reject_copied_prompt(self):
        desktop = FakeDesktop()
        desktop.new_clipboard = PROMPT
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "剪贴板未更新"):
            run.collect(run.open(), PROMPT, FINGERPRINT)

    def test_reject_copied_previous_result(self):
        desktop = FakeDesktop()
        desktop.new_clipboard = "PRAS-20261204-111111-1234\n上一期事项"
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "剪贴板未更新"):
            run.collect(run.open(), PROMPT, FINGERPRINT)


class WindowsVisualEntryTests(NavigationRunMixin, unittest.TestCase):
    WINDOWS_POPUP = Window("win-assistant", "企业微信-智能助理", (0, 0, 900, 700))
    COUNTS = "助理标识 1、新建会话 1、输入区 1"
    VERIFIED = COUNTS + "；输入框结构（边框、工具布局）与占位文字交叉验证一致，视觉入口验证通过"
    INSUFFICIENT = COUNTS + "；未发现输入框结构证据（边框与工具布局），按证据不足停止"

    def visual_desktop(self):
        desktop = FakeDesktop()
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        desktop.controls = lambda window: []
        desktop.visual_page = (True, self.VERIFIED)
        return desktop

    def test_windows_accepts_only_the_exact_assistant_title(self):
        self.assertIn("企业微信-智能助理", WindowsDesktop.assistant_titles)
        self.assertNotIn("企业微信-智能助理", Desktop.assistant_titles)
        desktop = FakeDesktop()
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        run = self.runner(desktop)
        self.assertTrue(run.assistant_identity(self.WINDOWS_POPUP, []))
        for title in ("企业微信-智能助理-设置", "我的企业微信-智能助理", "企业微信 智能助理 历史"):
            self.assertFalse(run.assistant_identity(Window("w", title, (0, 0, 900, 700)), []))

    def test_existing_window_visual_entry_fails_safe_without_editor_evidence(self):
        desktop = self.visual_desktop()
        desktop.active = self.WINDOWS_POPUP
        desktop.visual_page = (False, self.INSUFFICIENT)
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "视觉验证"):
            run.open()
        self.assertEqual(desktop.actions, [])
        run.trace.log.assert_any_call(stage=run.stage, method="visual_page",
                                      status="failed", counts=self.INSUFFICIENT)

    def test_shortcut_opened_popup_visual_entry_fails_safe(self):
        desktop = self.visual_desktop()
        desktop.shortcut_name = "shift-alt-d"
        desktop.shortcut = Mock(side_effect=lambda window: setattr(desktop, "active", self.WINDOWS_POPUP) or True)
        desktop.visual_page = (False, self.INSUFFICIENT)
        run = self.runner(desktop)
        with self.assertRaisesRegex(AssistantError, "视觉验证"):
            run.open()
        self.assertEqual(desktop.actions, [])
        run.trace.log.assert_any_call(stage=run.stage, method="shortcut",
                                      hotkey="shift-alt-d", status="attempted")
        run.trace.log.assert_any_call(stage=run.stage, method="visual_page",
                                      status="failed", counts=self.INSUFFICIENT)

    def test_existing_window_visual_entry_succeeds_with_editor_evidence(self):
        desktop = self.visual_desktop()
        desktop.active = self.WINDOWS_POPUP
        run = self.runner(desktop)
        self.assertEqual(run.open(), self.WINDOWS_POPUP)
        self.assertEqual(desktop.actions, [])
        self.assertTrue(run.visual_only)
        run.trace.log.assert_any_call(stage=run.stage, method="visual_page",
                                      status="verified", counts=self.VERIFIED)

    def test_shortcut_opened_popup_visual_entry_succeeds_with_editor_evidence(self):
        desktop = self.visual_desktop()
        desktop.shortcut_name = "shift-alt-d"
        desktop.shortcut = Mock(side_effect=lambda window: setattr(desktop, "active", self.WINDOWS_POPUP) or True)
        run = self.runner(desktop)
        self.assertEqual(run.open(), self.WINDOWS_POPUP)
        self.assertEqual(desktop.actions, [])
        run.trace.log.assert_any_call(stage=run.stage, method="shortcut",
                                      hotkey="shift-alt-d", status="attempted")
        run.trace.log.assert_any_call(stage=run.stage, method="visual_page",
                                      status="verified", counts=self.VERIFIED)

    def test_occlusion_does_not_maximize_assistant(self):
        desktop = self.visual_desktop()
        desktop.active = self.WINDOWS_POPUP
        desktop.visual_page = (False, "截图前遮挡检查未通过（上方窗口遍历达到上限），未执行视觉验证")
        with self.assertRaisesRegex(AssistantError, "遮挡检查未通过"):
            self.runner(desktop).open()
        self.assertEqual(desktop.enlarge_targets, [])
        self.assertEqual(desktop.actions, [])

    def test_visual_failure_reports_counts_and_never_clicks(self):
        desktop = self.visual_desktop()
        desktop.active = self.WINDOWS_POPUP
        desktop.visual_page = (False, "助理标识 1、新建会话 0、输入区 1")
        with self.assertRaisesRegex(AssistantError, "视觉验证：助理标识 1、新建会话 0、输入区 1"):
            self.runner(desktop).open()
        self.assertEqual(desktop.actions, [])

    def test_visual_only_entry_never_starts_collection(self):
        desktop = self.visual_desktop()
        desktop.active = self.WINDOWS_POPUP
        run = self.runner(desktop)
        self.assertEqual(run.open(), self.WINDOWS_POPUP)
        with self.assertRaisesRegex(AssistantError, "仅完成视觉入口验证"):
            run.collect(self.WINDOWS_POPUP, PROMPT, FINGERPRINT)
        self.assertEqual(desktop.actions, [])

    def test_visual_verification_skipped_when_window_not_foreground(self):
        desktop = self.visual_desktop()
        desktop.foreground = Mock(return_value=MAIN)
        desktop.visual_page = (True, self.COUNTS)
        run = self.runner(desktop)
        self.assertFalse(run.assistant_page(self.WINDOWS_POPUP, []))
        self.assertEqual(desktop.visual_windows, [])

    def test_native_controls_short_circuit_visual_verification(self):
        desktop = FakeDesktop()
        desktop.active = ASSISTANT
        desktop.visual_page = (True, self.COUNTS)
        run = self.runner(desktop)
        self.assertTrue(run.assistant_page(ASSISTANT, desktop.controls(ASSISTANT)))
        self.assertEqual(desktop.visual_windows, [])
        desktop.controls = lambda window: [NEW_CHAT]
        self.assertFalse(run.assistant_page(ASSISTANT, [NEW_CHAT]))
        self.assertEqual(desktop.visual_windows, [])

    def test_main_window_is_not_assistant_identity(self):
        run = self.runner(FakeDesktop())
        self.assertFalse(run.assistant_identity(MAIN, []))

    def test_main_window_never_runs_visual_verification(self):
        desktop = self.visual_desktop()
        desktop.active = MAIN
        run = self.runner(desktop)
        self.assertFalse(run.assistant_identity(MAIN, []))
        self.assertFalse(run.assistant_page(MAIN, []))
        self.assertEqual(desktop.visual_windows, [])

    def test_near_miss_title_never_runs_visual_verification(self):
        desktop = self.visual_desktop()
        impostor = Window("w", "企业微信-智能助理-设置", (0, 0, 900, 700))
        desktop.active = impostor
        run = self.runner(desktop)
        self.assertFalse(run.assistant_identity(impostor, []))
        self.assertFalse(run.assistant_page(impostor, []))
        self.assertEqual(desktop.visual_windows, [])


class VisualFallbackGateTests(NavigationRunMixin, unittest.TestCase):
    """Only irrelevant static controls may fall through to the read-only
    visual verification. Any interactive control or partial native target
    blocks it safely, and the trace records the decision."""

    POPUP = Window("win-assistant", "企业微信-智能助理", (0, 0, 900, 700))
    VERIFIED = ("助理标识 1、新建会话 1、输入区 0；输入框结构（边框、工具布局）"
                "与占位文字交叉验证一致，视觉入口验证通过")

    def fallback_desktop(self, controls):
        desktop = FakeDesktop()
        desktop.active = self.POPUP
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        desktop.controls = lambda window: list(controls)
        desktop.visual_page = (True, self.VERIFIED)
        return desktop

    def check(self, controls):
        desktop = self.fallback_desktop(controls)
        run = self.runner(desktop)
        ok = run.assistant_page(self.POPUP, desktop.controls(self.POPUP))
        return desktop, run, ok

    def test_title_only_static_text_enters_visual_verification(self):
        title = control((), "text", "企业微信-智能助理", box=(10, 5, 210, 30))
        desktop, run, ok = self.check([title])
        self.assertTrue(ok)
        self.assertEqual(desktop.visual_windows, [self.POPUP])
        self.assertTrue(run.visual_only)

    def test_empty_controls_still_enter_visual_verification(self):
        desktop, run, ok = self.check([])
        self.assertTrue(ok)
        self.assertEqual(desktop.visual_windows, [self.POPUP])

    def test_static_text_other_than_title_enters_visual_verification(self):
        note = control((0,), "text", value="智能助理", box=(20, 10, 120, 40))
        desktop, run, ok = self.check([note])
        self.assertTrue(ok)
        self.assertEqual(desktop.visual_windows, [self.POPUP])

    def test_partial_native_target_blocks_visual_fallback(self):
        desktop, run, ok = self.check([NEW_CHAT])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])

    def test_conflicting_native_targets_block_visual_fallback(self):
        editor = control((2,), "editor", box=(200, 550, 650, 640))
        duplicate = control((0, 1), "button", "新建会话", box=(20, 130, 110, 158))
        desktop, run, ok = self.check([NEW_CHAT, duplicate, editor])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])

    def test_disabled_interactive_control_blocks_visual_fallback(self):
        disabled = control((0,), "button", "发送", box=(630, 625, 660, 655))
        disabled = Control(disabled.path, disabled.role, disabled.names, disabled.value,
                           disabled.box, None, enabled=False)
        desktop, run, ok = self.check([disabled])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])

    def test_unrelated_button_blocks_visual_fallback(self):
        desktop, run, ok = self.check([control((0,), "button", "历史", box=(200, 200, 260, 230))])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])

    def test_editor_elsewhere_blocks_visual_fallback(self):
        top_editor = control((3,), "editor", box=(200, 100, 650, 140))
        desktop, run, ok = self.check([top_editor])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])

    def test_blocked_fallback_logs_skip_reason_without_visual_call(self):
        desktop, run, ok = self.check([control((0,), "button", "历史", box=(200, 200, 260, 230))])
        self.assertFalse(ok)
        self.assertEqual(desktop.visual_windows, [])
        skips = [call for call in run.trace.log.call_args_list
                 if call.kwargs.get("method") == "assistant_page"
                 and call.kwargs.get("status") == "visual_skipped"]
        self.assertTrue(skips)
        self.assertIn("reason", skips[0].kwargs)
        self.assertIn("control_total", skips[0].kwargs)


class ControlDiagnosticsTests(unittest.TestCase):
    def test_roles_and_bounds_are_counted_without_names_or_values(self):
        from wecom_assistant import control_diagnostics
        controls = [
            control((0,), "button", "新建会话", box=(20, 90, 110, 120)),
            control((0,), "text", value="智能助理", box=(20, 10, 120, 40)),
            control((1,), "editor", value="内部数据勿泄", box=(200, 550, 650, 640)),
        ]
        info = control_diagnostics(controls)
        self.assertEqual(info["control_total"], 3)
        self.assertEqual(info["role_counts"], {"button": 1, "text": 1, "editor": 1})
        for entry in info["control_sample"]:
            self.assertEqual(set(entry), {"role", "bounds", "enabled"})
        serialized = json.dumps(info, ensure_ascii=False)
        self.assertNotIn("新建会话", serialized)
        self.assertNotIn("智能助理", serialized)
        self.assertNotIn("内部数据勿泄", serialized)

    def test_sample_is_deduplicated_and_bounded(self):
        from wecom_assistant import CONTROL_SAMPLE_LIMIT, control_diagnostics
        rows = [control((i,), "text", box=(i, i, i + 1, i + 1)) for i in range(10)]
        info = control_diagnostics(rows + [control((9,), "text", box=(9, 9, 10, 10))])
        self.assertEqual(len(info["control_sample"]), 10)
        many = [control((i,), "text", box=(i, i, i + 1, i + 1))
                for i in range(CONTROL_SAMPLE_LIMIT + 50)]
        info = control_diagnostics(many)
        self.assertEqual(info["sample_size"], CONTROL_SAMPLE_LIMIT)
        self.assertEqual(len(info["control_sample"]), CONTROL_SAMPLE_LIMIT)


class VisualAnchorTests(unittest.TestCase):
    BOX = (0, 0, 900, 700)

    def row(self, text, box):
        return (text, box)

    def test_unique_triple_matches_each_region(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("新建会话", (20, 70, 110, 98)),
            self.row("问问大圆", (200, 600, 310, 628)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (1, 1, 1))

    def test_duplicates_and_missing_anchors_are_counted(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("大圆", (140, 12, 180, 38)),
            self.row("新建会话", (20, 70, 110, 98)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (2, 1, 0))

    def test_body_prefix_text_is_not_a_composer(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("新建会话", (20, 70, 110, 98)),
            self.row("问问大圆今天开会了吗", (210, 362, 430, 387)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (1, 1, 0))

    def test_history_placeholder_name_is_not_a_composer(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("新建会话", (20, 70, 110, 98)),
            self.row("问问大圆", (20, 90, 120, 118)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (1, 1, 0))

    def test_duplicate_placeholder_is_ambiguous(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("新建会话", (20, 70, 110, 98)),
            self.row("问问大圆", (200, 600, 310, 628)),
            self.row("问问大圆", (320, 600, 430, 628)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (1, 1, 2))

    def test_duplicate_placeholder_at_different_heights_is_not_filtered(self):
        rows = [
            self.row("智能助理", (20, 10, 120, 40)),
            self.row("新建会话", (20, 70, 110, 98)),
            self.row("问问大圆", (210, 362, 320, 387)),
            self.row("问问大圆", (210, 600, 320, 628)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (1, 1, 2))

    def test_wrong_regions_and_body_text_never_match(self):
        rows = [
            self.row("智能助理", (400, 10, 500, 40)),
            self.row("新建会话", (300, 70, 390, 98)),
            self.row("问问大圆", (20, 200, 110, 228)),
            self.row("大圆说今天完成了工作", (30, 400, 400, 428)),
            self.row("助理", (20, 10, 60, 38)),
        ]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (0, 0, 0))

    def test_outside_window_rows_are_ignored(self):
        rows = [self.row("智能助理", (820, 10, 960, 40))]
        self.assertEqual(visual_assistant_anchors(rows, self.BOX), (0, 0, 0))


def _overlapping_fill(hwnd, byref_rect):
    byref_rect._obj.left, byref_rect._obj.top = 10, 10
    byref_rect._obj.right, byref_rect._obj.bottom = 40, 40
    return 1


class OcclusionTests(unittest.TestCase):
    WINDOW = Window(("hwnd", 1), "企业微信-智能助理", (0, 0, 50, 50), 1)
    VISUAL_WINDOW = Window(("hwnd", 1), "企业微信-智能助理", (0, 0, 300, 240), 1)
    ABOVE = 3  # GW_HWNDPREV — the next window above the target in the z-order
    BELOW = 2  # GW_HWNDNEXT — the next window below the target in the z-order

    def desktop_with(self, get_window, visible=lambda hwnd: True, rect_fill=_overlapping_fill):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        user = Mock()
        user.GetWindow = Mock(side_effect=get_window)
        user.IsWindowVisible = Mock(side_effect=visible)
        user.GetWindowRect = Mock(side_effect=rect_fill)
        desktop.user = user
        return desktop

    def test_window_above_with_overlapping_rect_is_occlusion(self):
        desktop = self.desktop_with(lambda hwnd, cmd: 9 if (hwnd, cmd) == (1, self.ABOVE) else 0)
        self.assertIn("矩形相交", desktop._occluded(self.WINDOW))

    def test_window_below_is_never_treated_as_occlusion(self):
        desktop = self.desktop_with(lambda hwnd, cmd: 9 if (hwnd, cmd) == (1, self.BELOW) else 0)
        self.assertFalse(desktop._occluded(self.WINDOW))

    def test_occlusion_one_window_above_is_detected(self):
        def chain(hwnd, cmd):
            if cmd != self.ABOVE:
                return 0
            return {1: 5, 5: 9}.get(hwnd, 0)

        desktop = self.desktop_with(chain, visible=lambda hwnd: hwnd != 5)
        self.assertTrue(desktop._occluded(self.WINDOW))

    def test_invisible_window_above_is_not_occlusion(self):
        desktop = self.desktop_with(
            lambda hwnd, cmd: 9 if (hwnd, cmd) == (1, self.ABOVE) else 0,
            visible=lambda hwnd: False,
        )
        self.assertFalse(desktop._occluded(self.WINDOW))

    def test_non_overlapping_window_above_is_not_occlusion(self):
        def far_fill(hwnd, byref_rect):
            byref_rect._obj.left, byref_rect._obj.top = 200, 200
            byref_rect._obj.right, byref_rect._obj.bottom = 220, 220
            return 1

        desktop = self.desktop_with(
            lambda hwnd, cmd: 9 if (hwnd, cmd) == (1, self.ABOVE) else 0,
            rect_fill=far_fill,
        )
        self.assertFalse(desktop._occluded(self.WINDOW))

    def test_unreadable_window_rect_stops_verification(self):
        desktop = self.desktop_with(
            lambda hwnd, cmd: 9 if (hwnd, cmd) == (1, self.ABOVE) else 0,
            rect_fill=lambda hwnd, byref_rect: 0,
        )
        self.assertIn("读取失败", desktop._occluded(self.WINDOW))

    def test_long_chain_checks_windows_beyond_64(self):
        def chain(hwnd, cmd):
            return hwnd + 1 if hwnd < 100 else 0
        desktop = self.desktop_with(chain, visible=lambda hwnd: False)
        self.assertIsNone(desktop._occluded(self.WINDOW))
        desktop = self.desktop_with(chain, visible=lambda hwnd: hwnd == 100)
        self.assertIn("矩形相交", desktop._occluded(self.WINDOW))

    def test_cycle_does_not_pass_or_spin(self):
        desktop = self.desktop_with(lambda hwnd, cmd: 2 if hwnd != 2 else 3,
                                    visible=lambda hwnd: False)
        self.assertIn("循环", desktop._occluded(self.WINDOW))
        self.assertEqual(desktop.user.GetWindow.call_count, 3)

    def test_unbounded_z_chain_stops_within_scan_limit(self):
        desktop = self.desktop_with(
            lambda hwnd, cmd: hwnd + 1 if cmd == self.ABOVE else 0,
            visible=lambda hwnd: False,
        )
        self.assertIn("遍历达到上限", desktop._occluded(self.WINDOW))

    def make_visual_desktop(self):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        desktop._display_regions = Mock(return_value=[self.VISUAL_WINDOW.box])
        desktop.require_foreground = Mock()
        desktop.prepare_screen_capture = Mock()
        desktop.ocr = Mock(return_value=([], None))
        return desktop

    def test_capture_skipped_when_occluded(self):
        desktop = self.make_visual_desktop()
        desktop._occluded = Mock(return_value=True)
        grab = Mock()
        with (
            patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}),
            patch.object(ImageGrab, "grab", grab),
        ):
            ok, detail = desktop.visual_assistant_page(self.VISUAL_WINDOW)
        self.assertFalse(ok)
        self.assertIn("遮挡", detail)
        grab.assert_not_called()

    def test_occlusion_rechecked_after_recognition(self):
        desktop = self.make_visual_desktop()
        desktop._occluded = Mock(side_effect=[False, True])
        image = Image.new("RGB", (300, 240), (245, 247, 250))
        grab = Mock(return_value=image)
        with (
            patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}),
            patch.object(ImageGrab, "grab", grab),
        ):
            ok, detail = desktop.visual_assistant_page(self.VISUAL_WINDOW)
        self.assertFalse(ok)
        self.assertIn("结果作废", detail)
        grab.assert_called_once()


def composer_image(box=(0.30, 0.76, 0.97, 0.97), toolbar=True, border=True,
                   tools=True, send=True, white=True, second_box=False,
                   size=(300, 240)) -> Image.Image:
    """Synthetic capture with the observed Assistant composer proportions:
    chat background, a white rounded box with a light gray border, a tool
    strip above it, dark tools bottom-left, and a blue send square with a
    white glyph bottom-right."""
    image = Image.new("RGB", size, (245, 247, 250))
    draw = ImageDraw.Draw(image)

    def place(fx1, fy1, fx2, fy2):
        x1, y1, x2, y2 = (round(fx1 * size[0]), round(fy1 * size[1]),
                          round(fx2 * size[0]), round(fy2 * size[1]))
        if white:
            draw.rectangle([x1, y1, x2, y2], fill=(255, 255, 255))
        if border:
            draw.rectangle([x1, y1, x2, y2], outline=(230, 231, 232))
        if toolbar:
            draw.rectangle([x1 + 4, y1 - round(size[1] * 0.05), x2 - 4, y1 - 4],
                           fill=(238, 240, 243))
            for i in range(6):
                draw.line([x1 + 10 + i * 8, y1 - 10, x1 + 10 + i * 8, y1 - 5],
                          fill=(40, 44, 52))
        if tools:
            draw.rectangle([x1 + 6, y2 - 14, x1 + 11, y2 - 2], fill=(16, 20, 26))
            draw.rectangle([x1 + 16, y2 - 11, x1 + 20, y2 - 4], fill=(16, 20, 26))
        if send:
            draw.rounded_rectangle([x2 - 22, y2 - 22, x2 - 2, y2 - 2], radius=5,
                                   fill=(172, 207, 250))
            draw.polygon([(x2 - 15, y2 - 9), (x2 - 12, y2 - 14), (x2 - 9, y2 - 9)],
                         fill=(255, 255, 255))

    place(*box)
    if second_box:
        place(0.30, 0.55, 0.97, 0.65)
    return image


class WindowsRegionTests(unittest.TestCase):
    """Keep Pillow's actual desktop-offset crop, replace only the Win32 backend."""

    def setUp(self):
        self.desktop = WindowsDesktop.__new__(WindowsDesktop)
        self.desktop.require_foreground = Mock()
        self.desktop._occluded = Mock(return_value=None)
        self.desktop._display_regions = Mock(return_value=[
            (-400, -80, 0, 320), (0, 0, 400, 320), (400, 0, 800, 320)])
        self.desktop.ocr = Mock(return_value=([], None))

    @staticmethod
    def backend(image, origin):
        def capture(layered, all_screens, *args):
            canvas = Image.new("RGB", (1200, 400) if all_screens else (400, 320))
            x, y = (-400, -80) if all_screens else (0, 0)
            canvas.paste(image, (origin[0] - x, origin[1] - y))
            return (x, y), canvas.size, canvas.tobytes("raw", "BGR", 0, -1)
        return capture

    @unittest.skipUnless(sys.platform == "win32", "Pillow Win32 crop")
    def test_desktop_offsets_keep_page_and_sidebar_pixels(self):
        image = composer_image()
        rows = VisualPageEvidenceTests
        for x, y in [(40, 28), (440, 28), (-360, -50)]:
            with self.subTest(origin=(x, y)), patch.object(
                Image.core, "grabscreen_win32", self.backend(image, (x, y))
            ), patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}):
                window = Window(1, "企业微信-智能助理", (x, y, x+300, y+240), 1)
                self.desktop.ocr.return_value = ([rows.IDENTITY, rows.NEW_CHAT, rows.GARBLED], None)
                ok, detail = self.desktop.visual_assistant_page(window)
                numpy.testing.assert_array_equal(self.desktop.ocr.call_args.args[0],
                                                 numpy.asarray(image.resize((900, 720))))
                self.assertTrue(ok, detail)
                self.desktop.ocr.return_value = ([], None)
                self.desktop.visual_entry(window)
                numpy.testing.assert_array_equal(self.desktop.ocr.call_args.args[0],
                    numpy.asarray(image.crop((0, 0, 37, 240)).resize((111, 720))))

    def test_bad_frames_never_reach_ocr(self):
        for size, color, reason in [((300, 240), "black", "全黑"), ((299, 240), "white", "尺寸")]:
            with patch.object(ImageGrab, "grab", return_value=Image.new("RGB", size, color)), \
                 patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}):
                ok, detail = self.desktop.visual_assistant_page(
                    Window(1, "企业微信-智能助理", (0, 0, 300, 240), 1))
                self.assertFalse(ok)
                self.assertIn(reason, detail)
                self.desktop.ocr.assert_not_called()

    def test_offscreen_or_gap_rejected_before_grab(self):
        with patch.object(ImageGrab, "grab") as grab:
            for box in [(600, 0, 900, 240), (-120, -20, 180, 220)]:
                with self.assertRaisesRegex(AssistantError, "显示"):
                    self.desktop._capture_region(box)
            grab.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Win32 monitor callback")
    def test_monitor_enumeration_and_seam(self):
        def enumerate_displays(dc, clip, callback, data):
            for bounds in [(-400, -80, 0, 320), (0, 0, 400, 320)]:
                rect = desktop_api.wintypes.RECT(*bounds)
                self.assertTrue(callback(None, None, ctypes.pointer(rect), data))
            return 1

        del self.desktop._display_regions
        self.desktop.user = Mock(EnumDisplayMonitors=enumerate_displays)
        image = composer_image()
        with patch.object(Image.core, "grabscreen_win32", self.backend(image, (-120, 20))):
            crop = self.desktop._capture_region((-120, 20, 180, 260))
            self.assertEqual(crop.tobytes(), image.tobytes())
        self.desktop.user.EnumDisplayMonitors = Mock(return_value=0)
        with patch.object(ImageGrab, "grab") as grab, self.assertRaisesRegex(AssistantError, "边界"):
            self.desktop._capture_region((0, 0, 300, 240))
        grab.assert_not_called()


class VisualPageEvidenceTests(unittest.TestCase):
    """The OCR page verification requires identity and new-chat anchors plus
    an independent composer structure: exactly one bordered white box with
    the observed tool layout and exactly one placeholder-prefix row inside."""

    WINDOW = Window(("hwnd", 1), "企业微信-智能助理", (0, 0, 300, 240), 1)
    IDENTITY = ([(20, 10), (120, 10), (120, 40), (20, 40)], "智能助理", 0.95)
    NEW_CHAT = ([(20, 70), (110, 70), (110, 98), (20, 98)], "新建会话", 0.95)
    COMPOSER = ([(200, 600), (310, 600), (310, 628), (200, 628)], "问问大圆", 0.95)
    GARBLED = ([(300, 555), (420, 555), (420, 572), (300, 572)],
               "问问大圆输使用技能和机器", "0.8652248841065627")
    PLAIN = Image.new("RGB", (300, 240), (245, 247, 250))

    def verify(self, rows, image, *, recheck=None):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        desktop._display_regions = Mock(return_value=[self.WINDOW.box])
        desktop.require_foreground = Mock()
        desktop.prepare_screen_capture = Mock()
        desktop._occluded = Mock(return_value=False)
        desktop.ocr = Mock(side_effect=[(rows, None), (recheck, None), (recheck, None)])
        with (
            patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}),
            patch.object(ImageGrab, "grab", return_value=image),
        ):
            return desktop.visual_assistant_page(self.WINDOW)

    def test_weak_single_navigation_label_needs_strong_matching_read(self):
        weak = (*self.NEW_CHAT[:2], .72)
        rows = [self.IDENTITY, weak, self.GARBLED]
        for recheck, accepted in (([self.NEW_CHAT], True), ([weak], False),
                                  ([self.IDENTITY], False), ([self.NEW_CHAT]*2, False),
                                  ([(weak[0], weak[1], float("nan"))], False)):
            ok, detail = self.verify(rows, composer_image(), recheck=recheck)
            self.assertEqual(ok, accepted, detail)
        ok, _ = self.verify(rows+[self.NEW_CHAT], composer_image(), recheck=[self.NEW_CHAT])
        self.assertFalse(ok)

    def test_dense_answer_navigation_recheck_requires_one_exact_row_at_each_margin(self):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        win = Window(1, "企业微信-智能助理", (0, 0, 960, 877), 1)
        image = Image.new("RGB", (960, 877), "white")
        weak = (*self.NEW_CHAT[:2], .7399)
        for first, accepted in (([weak], True), ([self.IDENTITY], False),
                                ([weak, weak], False), ([], False),
                                ([(weak[0], weak[1], float("nan"))], False)):
            desktop.ocr = Mock(side_effect=[(first, None), ([self.NEW_CHAT], None)])
            ok = desktop._confirm_navigation_row(image, win, "新建会话", (48,118,100,131))
            self.assertEqual(ok, accepted)
            widths = [call.args[0].shape[1] for call in desktop.ocr.call_args_list]
            self.assertEqual(widths, [174, 180] if accepted else [174])

    def test_unique_triple_candidates_still_lack_editor_structure_evidence(self):
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.COMPOSER], self.PLAIN)
        self.assertFalse(ok)
        self.assertIn("证据不足", detail)
        self.assertIn("助理标识 1、新建会话 1、输入区 1", detail)

    def test_placeholder_like_body_text_is_insufficient_evidence(self):
        body = ([(210, 362), (320, 362), (320, 387), (210, 387)], "问问大圆", 0.95)
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, body], self.PLAIN)
        self.assertFalse(ok)
        self.assertIn("证据不足", detail)

    def test_duplicate_placeholder_at_different_heights_is_ambiguous(self):
        body = ([(210, 362), (320, 362), (320, 387), (210, 387)], "问问大圆", 0.95)
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, body, self.COMPOSER], self.PLAIN)
        self.assertFalse(ok)
        self.assertIn("助理标识 1、新建会话 1、输入区 2", detail)

    def test_garbled_placeholder_with_string_confidence_and_structure_passes(self):
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.GARBLED], composer_image())
        self.assertTrue(ok, detail)
        self.assertIn("交叉验证一致", detail)
        self.assertIn("助理标识 1、新建会话 1、输入区 0", detail)

    def test_exact_placeholder_inside_structure_passes(self):
        inside = ([(300, 555), (420, 555), (420, 572), (300, 572)], "问问大圆", "0.95")
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, inside], composer_image())
        self.assertTrue(ok, detail)
        self.assertIn("助理标识 1、新建会话 1、输入区 1", detail)

    def test_structure_without_placeholder_text_is_insufficient(self):
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT], composer_image())
        self.assertFalse(ok)
        self.assertIn("证据不足", detail)

    def test_external_suggestion_does_not_compete_with_verified_placeholder(self):
        body = ([(210, 362), (320, 362), (320, 387), (210, 387)], "问问大圆", 0.95)
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.GARBLED, body], composer_image())
        self.assertTrue(ok, detail)

    def test_invalid_confidence_placeholder_never_passes(self):
        garbled = ([(300, 555), (420, 555), (420, 572), (300, 572)],
                   "问问大圆输使用技能和机器", "high")
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, garbled], composer_image())
        self.assertFalse(ok)
        self.assertIn("歧义", detail)

    def test_external_suggestion_with_bad_score_does_not_compete(self):
        body = ([(210, 362), (320, 362), (320, 387), (210, 387)], "问问大圆")
        for bad in ("nan", "high", None):
            with self.subTest(confidence=bad):
                row = (body[0], body[1], bad)
                ok, detail = self.verify(
                    [self.IDENTITY, self.NEW_CHAT, self.GARBLED, row], composer_image())
                self.assertTrue(ok, detail)

    def test_border_crossing_or_second_internal_placeholder_blocks(self):
        for y in (540, 575):
            for score in (0.98, None):
                row = ([(300, y), (410, y), (410, y+18), (300, y+18)], "输入问题", score)
                ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.GARBLED, row], composer_image())
                self.assertFalse(ok, detail)

    def test_unusable_confidence_identity_duplicate_stops(self):
        dup = ([(20, 10), (120, 10), (120, 40), (20, 40)], "智能助理", "high")
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, dup], composer_image())
        self.assertFalse(ok)
        self.assertIn("歧义", detail)

    def test_unusable_confidence_new_chat_duplicate_stops(self):
        dup = ([(20, 70), (110, 70), (110, 98), (20, 98)], "新建会话", None)
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, dup], composer_image())
        self.assertFalse(ok)
        self.assertIn("歧义", detail)

    def test_unusable_confidence_placeholder_duplicate_inside_structure_stops(self):
        dup = ([(300, 560), (420, 560), (420, 577), (300, 577)], "问问大圆", "high")
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, dup], composer_image())
        self.assertFalse(ok)
        self.assertIn("歧义", detail)

    def test_unusable_confidence_unrelated_text_does_not_block(self):
        noise = ([(450, 300), (560, 300), (560, 325), (450, 325)], "今天天气不错", "high")
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, noise], composer_image())
        self.assertTrue(ok, detail)

    def test_unusable_confidence_label_outside_anchor_regions_does_not_block(self):
        noise = ([(500, 400), (600, 400), (600, 425), (500, 425)], "智能助理", "high")
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, noise], composer_image())
        self.assertTrue(ok, detail)

    def test_low_usable_confidence_body_row_keeps_threshold_strategy(self):
        body = ([(210, 362), (320, 362), (320, 387), (210, 387)], "问问大圆", 0.5)
        ok, detail = self.verify(
            [self.IDENTITY, self.NEW_CHAT, self.GARBLED, body], composer_image())
        self.assertTrue(ok, detail)

    def test_missing_send_square_fails_with_insufficient_evidence(self):
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.GARBLED],
                                 composer_image(send=False))
        self.assertFalse(ok)
        self.assertIn("结构不完整", detail)

    def test_two_bordered_boxes_are_ambiguous(self):
        ok, detail = self.verify([self.IDENTITY, self.NEW_CHAT, self.GARBLED],
                                 composer_image(second_box=True))
        self.assertFalse(ok)
        self.assertIn("歧义", detail)


class SidebarVisualEntryTests(unittest.TestCase):
    """The sidebar OCR fallback must never let an unusable-confidence label
    silently swallow a name conflict and produce a pseudo-unique target."""

    WINDOW = Window(("hwnd", 1), "企业微信-智能助理", (0, 0, 900, 700), 1)
    CROP = Image.new("RGB", (110, 700), (255, 255, 255))
    ASSISTANT_ROW = ([(30, 60), (150, 60), (150, 100), (30, 100)], "智能助理", "0.95")

    def entry_with(self, rows):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        desktop._display_regions = Mock(return_value=[self.WINDOW.box])
        desktop.require_foreground = Mock()
        desktop.prepare_screen_capture = Mock()
        desktop.ocr = Mock(return_value=(rows, None))
        with (
            patch.dict(sys.modules, {"rapidocr_onnxruntime": NS(RapidOCR=Mock())}),
            patch.object(ImageGrab, "grab", return_value=self.CROP),
        ):
            return desktop.visual_entry(self.WINDOW)

    def test_unusable_confidence_duplicate_label_never_yields_a_unique_target(self):
        duplicate = ([(30, 130), (150, 130), (150, 170), (30, 170)], "智能助理", "high")
        self.assertIsNone(self.entry_with([self.ASSISTANT_ROW, duplicate]))

    def test_unusable_confidence_unrelated_text_does_not_block(self):
        noise = ([(30, 130), (150, 130), (150, 170), (30, 170)], "设置", "high")
        entry = self.entry_with([self.ASSISTANT_ROW, noise])
        self.assertIsNotNone(entry)
        self.assertTrue(entry.named({"智能助理"}))

    def test_excluded_label_with_unusable_confidence_does_not_block(self):
        excluded = ([(30, 130), (150, 130), (150, 170), (30, 170)], "大圆", "high")
        entry = self.entry_with([self.ASSISTANT_ROW, excluded])
        self.assertIsNotNone(entry)
        self.assertTrue(entry.named({"智能助理"}))

    def test_low_usable_confidence_label_keeps_threshold_strategy(self):
        low = ([(30, 130), (150, 130), (150, 170), (30, 170)], "智能助理", 0.5)
        entry = self.entry_with([self.ASSISTANT_ROW, low])
        self.assertIsNotNone(entry)
        self.assertTrue(entry.named({"智能助理"}))


class ComposerStructureTests(unittest.TestCase):
    """The in-memory composer detector uses only relative geometry and color
    structure: border, dark bottom-left tools, blue send square."""

    def test_sample_proportions_detect_exactly_one_box_with_tool_layout(self):
        image = composer_image()
        boxes = visual_composer_boxes(image)
        self.assertEqual(len(boxes), 1)
        fx1, fy1, fx2, fy2 = boxes[0]
        self.assertTrue(0.25 < fx1 < 0.35 and 0.93 < fx2 < 1.0)
        self.assertTrue(0.70 < fy1 < 0.80 and 0.93 < fy2 < 1.0)
        self.assertTrue(composer_tool_layout(image, boxes[0]))

    def test_borderless_white_area_is_not_a_box(self):
        self.assertEqual(visual_composer_boxes(composer_image(border=False)), [])

    def test_non_white_interior_is_not_a_box(self):
        self.assertEqual(visual_composer_boxes(composer_image(white=False)), [])

    def test_left_nav_separator_alone_is_not_a_box(self):
        image = composer_image(border=False, toolbar=False, tools=False, send=False)
        ImageDraw.Draw(image).line([70, 120, 70, 230], fill=(230, 231, 232))
        self.assertEqual(visual_composer_boxes(image), [])

    def test_two_bordered_boxes_are_both_reported(self):
        self.assertGreaterEqual(len(visual_composer_boxes(composer_image(second_box=True))), 2)

    def test_missing_send_square_fails_tool_layout(self):
        image = composer_image(send=False)
        boxes = visual_composer_boxes(image)
        self.assertEqual(len(boxes), 1)
        self.assertFalse(composer_tool_layout(image, boxes[0]))

    def test_wrong_colored_send_square_fails_tool_layout(self):
        image = composer_image(send=False)
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle([269, 211, 289, 231], radius=5, fill=(150, 150, 150))
        boxes = visual_composer_boxes(image)
        self.assertEqual(len(boxes), 1)
        self.assertFalse(composer_tool_layout(image, boxes[0]))

    def test_missing_left_tools_fail_tool_layout(self):
        image = composer_image(tools=False)
        boxes = visual_composer_boxes(image)
        self.assertEqual(len(boxes), 1)
        self.assertFalse(composer_tool_layout(image, boxes[0]))

    def test_external_strip_not_required_for_internal_tools(self):
        image = composer_image(toolbar=False)
        boxes = visual_composer_boxes(image)
        self.assertEqual(len(boxes), 1)
        self.assertTrue(composer_tool_layout(image, boxes[0]))


class ComposerPlaceholderTests(unittest.TestCase):
    BOX = (0, 0, 900, 720)

    def test_garbled_long_placeholder_and_exact_labels_match_prefix(self):
        rows = [
            ("问问大圆输使用技能和机器", (300, 555, 510, 575)),
            ("输入你想总结", (300, 555, 400, 575)),
            ("问问大圆", (300, 555, 400, 575)),
        ]
        self.assertEqual(len(composer_placeholder_candidates(rows, self.BOX)), 3)

    def test_body_above_bottom_half_and_left_nav_rows_are_excluded(self):
        rows = [
            ("问问大圆今天开会了吗", (210, 100, 430, 125)),
            ("问问大圆", (20, 90, 120, 118)),
        ]
        self.assertEqual(composer_placeholder_candidates(rows, self.BOX), [])

    def test_unrelated_text_does_not_match(self):
        rows = [("请帮我总结", (300, 600, 400, 620))]
        self.assertEqual(composer_placeholder_candidates(rows, self.BOX), [])


class ConfidenceCompatibilityTests(unittest.TestCase):
    def test_string_confidences_are_coerced(self):
        self.assertEqual(confidence_value("0.8652248841065627"), 0.8652248841065627)
        self.assertEqual(confidence_value("0.75"), 0.75)
        self.assertEqual(confidence_value(0.75), 0.75)
        self.assertEqual(confidence_value(1), 1.0)

    def test_unusable_confidences_are_rejected(self):
        for value in ("high", "", "1.2", -0.1, float("nan"), float("inf"), None, object()):
            self.assertIsNone(confidence_value(value), value)


class LongAssistantRunTests(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0.0
        self.desktop = FakeDesktop()
        self.desktop.active = ASSISTANT
        self.trace = Mock()
        self.request = cli.make_fingerprint_instruction(FINGERPRINT) + "\n统计指定周期。"
        self.request_control = control((1, 1, 0, 0), "text", value=self.request)
        self.busy_text = control((1, 1, 1, 0), "text", value="正在执行")
        self.reply = control((1, 1, 1, 1), "text", value=ANSWER)
        self.copy_visible = False
        self.desktop.scroll_answer = Mock(side_effect=self.scroll)
        click = self.desktop.click

        def copy(window, candidate):
            self.assertGreaterEqual(self.elapsed, 785)
            click(window, candidate)

        self.desktop.click = copy

    def scroll(self, window, anchor):
        self.assertEqual((window, anchor), (ASSISTANT, self.reply))
        self.assertGreaterEqual(self.elapsed, 785)
        self.copy_visible = True
        return True

    def sleep(self, seconds):
        self.elapsed += seconds

    def run_with_clock(self, max_wait=1800):
        args = argparse.Namespace(
            global_budget_seconds=1800, max_wait_seconds=max_wait, stable_seconds=5,
            assistant_context=[], assistant_enter_sends=False, poll_interval=5,
        )
        with patch("wecom_assistant.time", NS(monotonic=lambda: self.elapsed, sleep=self.sleep)):
            return AssistantRun(self.desktop, self.trace, args).resume(FINGERPRINT)

    def test_waits_beyond_twelve_minutes_then_scrolls_and_copies_once(self):
        controls = self.desktop.controls

        def snapshot(window):
            response = [self.reply] if self.elapsed >= 745 else []
            running = [self.busy_text] if self.elapsed < 780 else []
            copy = [COPY] if self.copy_visible else []
            return [*controls(window), self.request_control, *response, *running, *copy]

        self.desktop.controls = snapshot
        self.assertEqual(self.run_with_clock(), ANSWER)
        self.assertEqual(self.desktop.actions, ["复制"])
        self.desktop.scroll_answer.assert_called_once_with(ASSISTANT, self.reply)
        slow_events = [kwargs for _, kwargs in self.trace.log.call_args_list if kwargs.get("event") == "still_waiting"]
        self.assertEqual(len(slow_events), 1)

    def test_hard_limit_leaves_request_pending_without_clicking(self):
        self.desktop.answer = [self.request_control, self.busy_text]
        with self.assertRaisesRegex(AssistantPending, "仍显示执行中"):
            self.run_with_clock(max_wait=240)
        self.assertEqual(self.elapsed, 240)
        self.assertEqual(self.desktop.actions, [])

    def test_resume_rejects_a_conversation_with_only_an_answer(self):
        self.desktop.answer = [self.reply, COPY]
        with self.assertRaisesRegex(AssistantError, "未找到唯一的原请求"):
            self.run_with_clock()
        self.assertEqual(self.desktop.actions, [])


def screen_rect(x, y, width, height):
    return NS(origin=NS(x=x, y=y), size=NS(width=width, height=height))


class WindowEnlargementTests(unittest.TestCase):
    def test_windows_hotkey_default_and_explicit_overrides(self):
        modules = {name: Mock() for name in ("interception", "pyperclip", "uiautomation")}
        with patch.dict(sys.modules, modules), patch.object(desktop_api.ctypes, "WinDLL", create=True):
            self.assertEqual(WindowsDesktop(None).shortcut_name, "double-ctrl")
            self.assertEqual(WindowsDesktop("shift-alt-d").shortcut_name, "shift-alt-d")
            disabled = WindowsDesktop("off")
        disabled.require_foreground = Mock()
        self.assertFalse(disabled.shortcut(MAIN))
        modules["interception"].press.assert_not_called()

    def test_mac_uses_the_work_area_of_the_current_display_without_full_screen(self):
        desktop = MacDesktop.__new__(MacDesktop)
        primary = NS(frame=lambda: screen_rect(0, 0, 1440, 900))
        secondary = NS(
            frame=lambda: screen_rect(-1920, 0, 1920, 1080),
            visibleFrame=lambda: screen_rect(-1920, 48, 1920, 1002),
        )
        desktop.appkit = NS(NSScreen=NS(screens=lambda: [primary, secondary]))
        desktop.ax = NS(AXUIElementIsAttributeSettable=Mock(return_value=(0, True)))
        small = Window("mac-window", "企业微信", (-1491, -40, -901, 680))
        enlarged = Window("mac-window", "企业微信", (-1920, -150, 0, 852))
        desktop.foreground = Mock(side_effect=[small, small, enlarged])
        desktop.settled_window = Mock(return_value=enlarged)
        desktop.set_geometry = Mock(return_value=True)
        self.assertEqual(desktop.enlarge(small), enlarged)
        (_, size_attr, size_type, size), _ = desktop.set_geometry.call_args_list[0]
        (_, pos_attr, pos_type, point), _ = desktop.set_geometry.call_args_list[1]
        self.assertEqual((size_attr, size_type, size.width, size.height), ("AXSize", 2, 1920, 1002))
        self.assertEqual((pos_attr, pos_type, point.x, point.y), ("AXPosition", 1, -1920, -150))

    def test_mac_does_not_move_a_non_resizable_window(self):
        desktop = MacDesktop.__new__(MacDesktop)
        screen = NS(frame=lambda: screen_rect(0, 0, 1440, 900), visibleFrame=lambda: screen_rect(0, 50, 1440, 820))
        desktop.appkit = NS(NSScreen=NS(screens=lambda: [screen]))
        desktop.ax = NS(AXUIElementIsAttributeSettable=Mock(return_value=(0, False)))
        small = Window("mac-window", "企业微信", (0, 0, 590, 720))
        desktop.foreground = Mock(return_value=small)
        desktop.set_geometry = Mock()
        self.assertEqual(desktop.enlarge(small), small)
        desktop.set_geometry.assert_not_called()

    def test_windows_uses_native_maximize_and_skips_an_already_maximized_window(self):
        desktop = WindowsDesktop.__new__(WindowsDesktop)
        small = Window("win-window", "企业微信", (0, 0, 590, 720), 25)
        enlarged = Window("win-window", "企业微信", (0, 0, 1920, 1020), 25)
        desktop.foreground = Mock(side_effect=[small, enlarged])
        desktop.user = NS(IsZoomed=Mock(side_effect=[False, True]), ShowWindow=Mock())
        desktop.settled_window = Mock(return_value=enlarged)
        self.assertEqual(desktop.enlarge(small), enlarged)
        self.assertEqual(desktop.enlarge(enlarged), enlarged)
        desktop.user.ShowWindow.assert_called_once_with(25, 3)
        desktop.settled_window.assert_called_once_with(small)


class MacSendIconTests(unittest.TestCase):
    def image(self, glyph):
        return NS(convert=lambda _: NS(resize=lambda _: NS(
            getpixel=lambda point: (235, 240, 252) if point in glyph else (65, 124, 232),
        )))

    def test_blue_upward_arrow_passes(self):
        arrow = {(15, 10), (11, 13), (18, 13), (14, 19)}
        self.assertTrue(mac_send_icon_matches(self.image(arrow)))

    def test_generic_blue_button_and_down_arrow_fail(self):
        self.assertFalse(mac_send_icon_matches(self.image(set())))
        down_arrow = {(15, 19), (11, 16), (18, 16), (14, 10)}
        self.assertFalse(mac_send_icon_matches(self.image(down_arrow)))


class MacAccessibilityTests(unittest.TestCase):
    def test_message_text_area_is_read_as_answer_not_as_composer(self):
        def node(role, box, value=None, children=(), title=None, actions=()):
            return {
                "AXRole": role, "AXValue": value, "AXChildren": children,
                "AXTitle": title, "actions": actions, "box": box,
            }

        reply = node("AXTextArea", (225, 230, 570, 310), value=ANSWER)
        copy = node("AXButton", (225, 315, 255, 345), title="复制", actions=("AXPress",))
        row = node("AXRow", (200, 200, 760, 370), children=(reply, copy))
        composer = node("AXTextArea", (220, 550, 660, 650), value="")
        send = node("AXButton", (625, 651, 655, 681), actions=("AXPress",))
        root = node("AXWindow", (0, 0, 900, 700), children=(row, composer, send))
        desktop = MacDesktop.__new__(MacDesktop)
        desktop.attr = lambda native, key: native.get(key)
        desktop.box = lambda native: native["box"]
        desktop.ax = NS(AXUIElementCopyActionNames=lambda native, _: (0, native["actions"]))
        window = Window("assistant", "智能助理·大圆", root["box"], root)

        controls = desktop.controls(window)
        self.assertEqual([control.native for control in composer_controls(window, controls)], [composer])
        answer = next(control for control in controls if control.native is reply)
        self.assertEqual((answer.role, answer.value), ("text", ANSWER))
        self.assertTrue(any(control.native is send and control.role == "button" for control in controls))

    def test_scrolling_sets_only_the_verified_answer_areas_scrollbar(self):
        desktop = MacDesktop.__new__(MacDesktop)
        desktop.require_foreground = Mock()
        scrollbar = {"AXValue": 0.2}
        area = {"AXRole": "AXScrollArea", "AXVerticalScrollBar": scrollbar}
        marker = {"AXParent": {"AXRole": "AXCell", "AXParent": area}}
        anchor = Control((0, 1, 1, 2), "text", (), ANSWER, (20, 20, 300, 120), marker)
        desktop.attr = lambda native, key: native.get(key)
        desktop.ax = NS(AXUIElementIsAttributeSettable=Mock(return_value=(0, True)),
                        AXUIElementSetAttributeValue=Mock(return_value=0),
                        AXUIElementPerformAction=Mock())
        self.assertTrue(desktop.scroll_answer(ASSISTANT, anchor))
        desktop.ax.AXUIElementSetAttributeValue.assert_called_once_with(scrollbar, "AXValue", 1.0)
        desktop.ax.AXUIElementPerformAction.assert_not_called()


class AssistantCliTests(unittest.TestCase):
    def invoke(self, desktop, *options):
        output = io.StringIO()
        with (
            patch("sys.argv", ["collect_wecom_smart_summary.py", *options]),
            patch("wecom_assistant.make_desktop", return_value=desktop),
            patch.object(cli, "_print_countdown"),
            patch.object(cli, "generate_fingerprint", return_value=FINGERPRINT),
            contextlib.redirect_stdout(output),
        ):
            return cli.main(), output.getvalue()

    def test_entry_only_retains_diagnostics_and_never_opens_a_conversation(self):
        desktop = FakeDesktop(shortcut=True)
        with tempfile.TemporaryDirectory() as path:
            code, output = self.invoke(desktop, "--entry-only", "--screenshot-dir", path)
            self.assertEqual(code, 0)
            self.assertIn("已确认大圆窗口", output)
            self.assertEqual(desktop.actions, ["shortcut"])
            self.assertEqual(len(list(Path(path).glob("*/trace.jsonl"))), 1)

    def test_entry_only_visual_entry_fails_safe_without_editor_evidence(self):
        desktop = FakeDesktop()
        popup = Window("win-assistant", "企业微信-智能助理", (0, 0, 900, 700))
        desktop.active = popup
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        desktop.controls = lambda window: []
        desktop.visual_page = (False, "助理标识 1、新建会话 1、输入区 1；未发现输入框结构证据（边框与工具布局），按证据不足停止")
        with tempfile.TemporaryDirectory() as path:
            code, output = self.invoke(desktop, "--entry-only", "--screenshot-dir", path)
            self.assertEqual(code, 1, output)
            self.assertIn("企微采集停止", output)
            self.assertIn("视觉验证", output)
            self.assertEqual(desktop.actions, [])
            trace = next(Path(path).glob("*/trace.jsonl")).read_text(encoding="utf-8")
            self.assertIn('"method": "visual_page"', trace)
            self.assertIn('"status": "failed"', trace)

    def test_entry_only_visual_entry_succeeds_with_editor_evidence(self):
        desktop = FakeDesktop()
        popup = Window("win-assistant", "企业微信-智能助理", (0, 0, 900, 700))
        desktop.active = popup
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        desktop.controls = lambda window: []
        desktop.visual_page = (True, "助理标识 1、新建会话 1、输入区 0；输入框结构（边框、工具布局）与占位文字交叉验证一致，视觉入口验证通过")
        with tempfile.TemporaryDirectory() as path:
            code, output = self.invoke(desktop, "--entry-only", "--screenshot-dir", path)
            self.assertEqual(code, 0, output)
            self.assertIn("已确认大圆窗口", output)
            self.assertIn("视觉验证", output)
            self.assertEqual(desktop.actions, [])
            trace = next(Path(path).glob("*/trace.jsonl")).read_text(encoding="utf-8")
            self.assertIn('"method": "visual_page"', trace)
            self.assertIn('"status": "verified"', trace)

    def test_entry_only_with_title_only_controls_runs_visual_and_logs_desensitized(self):
        desktop = FakeDesktop()
        popup = Window("win-assistant", "企业微信-智能助理", (0, 0, 900, 700))
        desktop.active = popup
        desktop.assistant_titles = set(WindowsDesktop.assistant_titles)
        desktop.controls = lambda window: [control((), "text", "企业微信-智能助理",
                                                  box=(10, 5, 210, 30))]
        desktop.visual_page = (True, "助理标识 1、新建会话 1、输入区 0；输入框结构（边框、工具布局）与占位文字交叉验证一致，视觉入口验证通过")
        with tempfile.TemporaryDirectory() as path:
            code, output = self.invoke(desktop, "--entry-only", "--screenshot-dir", path)
            self.assertEqual(code, 0, output)
            self.assertIn("视觉验证", output)
            self.assertEqual(desktop.actions, [])
            trace = next(Path(path).glob("*/trace.jsonl")).read_text(encoding="utf-8")
            self.assertIn('"method": "visual_page"', trace)
            self.assertIn('"status": "verified"', trace)
            self.assertIn('"role_counts"', trace)
            self.assertIn('"control_total"', trace)
            self.assertNotIn("企业微信-智能助理", trace)

    def test_probe_only_records_desensitized_counts_and_listing_scope(self):
        desktop = FakeDesktop()
        desktop.active = MAIN
        with tempfile.TemporaryDirectory() as path:
            code, output = self.invoke(desktop, "--probe-only", "--screenshot-dir", path)
            self.assertEqual(code, 0, output)
            trace = next(Path(path).glob("*/trace.jsonl")).read_text(encoding="utf-8")
            self.assertIn("control_listing_scope", trace)
            self.assertIn('"role_counts"', trace)
            self.assertIn('"control_total"', trace)
            self.assertNotIn("助理", trace)

    def test_default_full_mode_outputs_verified_result_and_cleans_own_run(self):
        desktop = FakeDesktop()
        with tempfile.TemporaryDirectory() as path:
            base = Path(path)
            sibling = base / "unrelated.txt"
            sibling.write_text("keep", encoding="utf-8")
            output_json = base / "summary.json"
            code, output = self.invoke(
                desktop, "--period", "2026-11-30..2026-12-04", "--stable-seconds", "0",
                "--screenshot-dir", path, "--output-json", str(output_json),
            )
            self.assertEqual(code, 0, output)
            self.assertIn(ANSWER, output)
            self.assertEqual(json.loads(output_json.read_text(encoding="utf-8"))["fingerprint"], FINGERPRINT)
            self.assertEqual(sibling.read_text(encoding="utf-8"), "keep")
            self.assertEqual(list(base.glob("*/trace.jsonl")), [])

    def test_failure_keeps_trace_and_never_writes_result(self):
        desktop = FakeDesktop()
        desktop.entry = []
        with tempfile.TemporaryDirectory() as path:
            result = Path(path) / "summary.json"
            code, output = self.invoke(
                desktop, "--period", "2026-11-30..2026-12-04",
                "--screenshot-dir", path, "--output-json", str(result),
            )
            self.assertEqual(code, 1, output)
            self.assertIn("企微采集停止", output)
            self.assertFalse(result.exists())
            self.assertEqual(len(list(Path(path).glob("*/failure_summary.md"))), 1)

    def test_pending_exit_preserves_fingerprint_and_writes_no_report(self):
        desktop = FakeDesktop(shortcut=True)
        with tempfile.TemporaryDirectory() as path, patch.object(
            AssistantRun, "collect", side_effect=AssistantPending(f"本次标识 {FINGERPRINT}"),
        ):
            result = Path(path) / "summary.json"
            code, output = self.invoke(desktop, "--screenshot-dir", path, "--output-json", str(result))
            self.assertEqual(code, 75)
            self.assertIn("待取回", output)
            self.assertFalse(result.exists())
            trace = next(Path(path).glob("*/trace.jsonl")).read_text(encoding="utf-8")
            self.assertIn(FINGERPRINT, trace)
            self.assertIn('"status": "pending"', trace)


if __name__ == "__main__":
    unittest.main()
