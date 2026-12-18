"""No desktop access. Exercise the Windows visual CLI against an in-memory adapter."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw

import collect_wecom_smart_summary as cli
import wecom_visual_collection as visual
from wecom_assistant import AssistantError, Window, AssistantRun, PROMPT_MARKER
from wecom_assistant_desktop import WindowsDesktop

FP = "PRAS-20261215-111111-1234"
ANSWER = FP + "\n示例内容ZX812\n" + visual.end_marker(FP)
WINDOW = Window(42, "企业微信-智能助理", (2400, 101, 3360, 978), 42)
EDITOR = (2684, 833, 3335, 952)
COPY_BOX = (2701, 715, 2715, 729)
PLACEHOLDER = (2701, 852, 2910, 864)
NEW = (2447, 219, 2500, 232)


def page():
    return dict(image=Image.new("RGB", (960, 877), "white"), editor=EDITOR,
                rows=[("新建会话", NEW), ("当前屏幕内容", (2764, 804, 2841, 817)),
                      ("问问大圆", PLACEHOLDER)], placeholder=PLACEHOLDER)


class Scenario:
    def __init__(self):
        self.events = []
        self.stamp = 10
        self.value = "original"
        self.draft_text = ""
        self.response = ANSWER
        self.submitted = False
        self.changed = False
        self.extra_source = False
        self.desktop = Mock()
        d = self.desktop
        d.windows.return_value = [WINDOW]
        d.assistant_titles = WindowsDesktop.assistant_titles
        d.controls.return_value = []
        d.activate.return_value = WINDOW
        d.foreground.return_value = WINDOW
        d._occluded.return_value = None
        d.visual_assistant_page.side_effect = self.visual_page
        d._capture_region.side_effect = lambda b: Image.new("RGB", (b[2]-b[0], b[3]-b[1]), "white")
        d.clipboard_stamp.side_effect = lambda: self.stamp
        d.clipboard_has_only_plain_text.return_value = True
        d.clipboard_text.side_effect = lambda: self.value
        d.clip.copy.side_effect = self.copy
        d.write_draft_clipboard.side_effect = lambda text, stamp, **kw: self.copy(text)
        d.input.hold_key.side_effect = lambda _: contextlib.nullcontext()
        d.input.press.side_effect = self.press
        d.input.click.side_effect = self.click

    def visual_page(self, window, evidence=None):
        if evidence is not None:
            evidence.update(page())
            if self.extra_source:
                evidence["rows"].append(("关联来源XY908", (2880,804,2990,817)))
            if self.submitted:
                evidence["rows"].append((visual.end_marker(FP).casefold(), (2700, 671, 2900, 688)))
        return True, "verified"

    def copy(self, value):
        self.stamp += 1
        self.value = value

    def press(self, key):
        self.events.append(key)
        if key == "v":
            self.draft_text = self.value
        if key == "c":
            self.copy(self.draft_text + ("!" if self.changed else ""))
        if key == "enter":
            self.submitted = True

    def click(self, **kwargs):
        target = self.desktop.verify_pointer.call_args.args[1]
        self.events.append(target)
        if target == COPY_BOX:
            self.copy(self.response)


class AnswerEnvelopeTests(unittest.TestCase):
    def test_only_a_leading_marker_heading_is_removed(self):
        expected = FP + "\n示例内容ZX812"
        for heading in ("采集标识", "采集标识：", "# 采集标识", "## 采集标识", "### 采集标识:"):
            for separator in ("\n", "\n\n", "\r\n \r\n"):
                with self.subTest(heading=heading, separator=separator):
                    text = "\ufeff\n" + heading + separator + ANSWER + "\n"
                    self.assertEqual(visual.verified_visual_answer(text, FP), expected)

    def test_original_exact_first_line_forms_are_preserved(self):
        for prefix in ("", "采集标识：", "采集标识: "):
            self.assertEqual(visual.verified_visual_answer(prefix + ANSWER, FP),
                             prefix + FP + "\n示例内容ZX812")

    def test_heading_must_be_followed_by_exact_bare_id(self):
        for prefix in ("## 采集标识\n>", "## 采集标识\n采集标识：",
                       "## 采集标识\n编号\n", "## 采集标识\n\u200b", "## 采集标识 (旧)\n"):
            with self.subTest(prefix=prefix), self.assertRaises(AssistantError):
                visual.verified_visual_answer(prefix + ANSWER, FP)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.s = Scenario()

    def invoke(self, mode, *options):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            argv = ["collector", "--windows-visual", mode, "--period", "2026-12-01..2026-12-05",
                    "--screenshot-dir", tmp, "--diagnostics-policy", "keep", "--stable-seconds", "1",
                    "--poll-interval", "1", "--max-wait-seconds", "12", *options]
            clock = [20.]
            def advance(t):
                clock[0] += t
            for item in (patch.object(sys, "platform", "win32"), patch.object(sys, "argv", argv),
                         patch("wecom_assistant.make_desktop", return_value=self.s.desktop),
                         patch.object(cli, "_print_countdown"), patch.object(cli, "generate_fingerprint", return_value=FP),
                         patch.object(visual.time, "sleep", side_effect=advance),
                         patch.object(visual.time, "monotonic", side_effect=lambda: clock[0]),
                         patch.object(visual.VisualCollection, "focus_proof"),
                         patch.object(visual.VisualCollection, "current_editor", return_value=EDITOR),
                         patch.object(visual, "copy_icons", return_value=[(301, 614, 315, 628)]),
                         contextlib.redirect_stdout(output)):
                stack.enter_context(item)
            code = cli.main()
            trace = next(Path(tmp).glob("*/trace.jsonl")).read_text(encoding="utf8")
            if code:
                summary = next(Path(tmp).glob("*/failure_summary.md")).read_text(encoding="utf8")
                self.assertNotIn("示例内容ZX812", summary)
                self.assertNotIn(PROMPT_MARKER, summary)
                if code == 75:
                    self.assertIn(FP, summary)
                    self.assertIn("--resume-fingerprint", summary)
                    self.assertNotIn("重新运行 full-auto", summary)
            self.assertNotIn("示例内容ZX812", trace)
            self.assertNotIn(PROMPT_MARKER, trace)
            self.assertNotIn("关联来源XY908", trace + output.getvalue())
            return code, output.getvalue()

    def test_preview_is_exact_and_does_not_connect_to_desktop(self):
        out = io.StringIO()
        period = "2026-12-01..2026-12-05"
        argv = ["collector", "--windows-visual", "collect", "--period", period, "--prompt-only"]
        with patch.object(sys, "argv", argv), patch.object(cli, "generate_fingerprint", return_value=FP), \
             patch("wecom_assistant.make_desktop") as desktop, patch.object(cli, "_create_temp_run_dir") as create, \
             contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(), 0)
            desktop.assert_not_called()
            create.assert_not_called()
        self.assertEqual(self.invoke("draft")[0], 0)
        self.assertEqual(out.getvalue().split("\n", 1)[1].strip(), self.s.draft_text)
        self.assertIn(visual.end_marker(FP), self.s.draft_text)
        self.assertIn("首行仅写上面的 PRAS 编号", self.s.draft_text)

    def test_uncertain_submission_is_pending_with_no_second_attempt(self):
        press = self.s.press
        def dispatch(key):
            press(key)
            if key == "enter":
                raise OSError("示例内容ZX812")
        self.s.desktop.input.press.side_effect = dispatch
        code, out = self.invoke("collect", "--assistant-enter-sends")
        self.assertEqual(code, 75)
        self.assertIn(FP, out)
        self.assertNotIn("示例内容ZX812", out)
        self.assertEqual(self.s.events.count("enter"), 1)
        self.assertNotIn(COPY_BOX, self.s.events)

    def test_new_only(self):
        self.assertEqual(self.invoke("new")[0], 0)
        self.assertEqual(self.s.events, [NEW])
        self.s.desktop.clip.copy.assert_not_called()
        self.s.desktop.clipboard_has_only_plain_text.assert_not_called()

    def test_external_recommendations_do_not_change_action_sequence(self):
        for mode in ("new", "draft", "collect"):
            with self.subTest(mode=mode):
                self.s = Scenario()
                options = ["--assistant-enter-sends"] if mode == "collect" else []
                self.assertEqual(self.invoke(mode, *options)[0], 0)
                expected = self.s.events.copy()
                self.s = Scenario()
                self.s.extra_source = True
                code, out = self.invoke(mode, *options)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.s.events, expected)

    def test_external_recommendations_are_optional(self):
        frame = page()
        frame["rows"] = frame["rows"][:1] + frame["rows"][2:]
        ImageDraw.Draw(frame["image"]).rectangle((480,705,494,715), fill="black")
        self.assertEqual(visual.empty_targets(frame, WINDOW, True).placeholder, PLACEHOLDER)

    def test_internal_card_blocks_even_without_ocr(self):
        frame = page()
        ImageDraw.Draw(frame["image"]).rectangle((520,750,720,797), fill=(245,245,245))
        for blank in (False, True):
            with self.assertRaises(AssistantError):
                visual.empty_targets(frame, WINDOW, blank)

    def test_draft_is_not_submitted(self):
        self.assertEqual(self.invoke("draft")[0], 0)
        self.assertEqual(self.s.events, [NEW, PLACEHOLDER, "v", "a", "c", "right"])
        self.assertEqual(self.s.value, "original")
        self.assertIn(visual.end_marker(FP), self.s.draft_text)

    def test_one_request_and_exact_clipboard(self):
        code, output = self.invoke("collect", "--assistant-enter-sends")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.s.events.count("enter"), 1)
        self.assertEqual(self.s.events.count(COPY_BOX), 1)
        self.assertIn(FP + "\n示例内容ZX812", output)
        self.assertNotIn(visual.end_marker(FP), output)

    def test_markdown_marker_heading_in_new_and_resumed_answer(self):
        body = "## 示例内容ZX812\n\n| 列 | 值 |\n|---|---|\n| 甲 | 乙 |"
        for resume in (False, True):
            with self.subTest(resume=resume):
                self.s = Scenario()
                self.s.submitted = resume
                self.s.response = f"## 采集标识\n\n{FP}\n\n{body}\n\n{visual.end_marker(FP)}".replace("\n", "\r\n")
                options = ("--resume-fingerprint", FP, "--resume-activate") if resume else ("--assistant-enter-sends",)
                code, out = self.invoke("collect", *options)
                self.assertEqual(code, 0, out)
                self.assertIn(FP + "\n\n" + body, out)
                self.assertNotIn("## 采集标识", out)
                self.assertNotIn(visual.end_marker(FP), out)
                self.assertEqual(self.s.events.count(COPY_BOX), 1)
                if resume:
                    self.assertEqual(self.s.events, [COPY_BOX])
                    self.s.desktop.write_draft_clipboard.assert_not_called()
                    self.s.desktop.shortcut.assert_not_called()
                else:
                    self.assertEqual(self.s.events.count("enter"), 1)

    def test_heading_never_turns_a_substring_or_incomplete_copy_into_evidence(self):
        other = FP[:-1] + "9"
        footer = visual.end_marker(FP)
        prefix = "## 采集标识\n\n"
        for value in (
            "前言\n" + prefix + ANSWER, "## 非采集标识\n" + ANSWER, prefix + prefix + ANSWER,
            prefix + "引用 " + ANSWER, prefix + ANSWER.replace(FP, other, 1),
            prefix + ANSWER.replace(FP, FP.lower(), 1), prefix + ANSWER.replace(FP, FP+"0", 1),
            prefix + FP + "\n\n" + footer, prefix + FP + "\n示例内容ZX812",
            prefix + FP + "\n示例内容ZX812\n" + visual.end_marker(other),
            prefix + FP + "\n" + ANSWER, prefix + ANSWER + "\n" + footer,
            prefix + FP + "\n" + other + "\n示例内容ZX812\n" + footer,
            prefix + ANSWER + "\n额外内容", prefix + PROMPT_MARKER + ANSWER,
        ):
            with self.subTest(value=value):
                self.s = Scenario()
                self.s.submitted = True
                self.s.response = value
                code, out = self.invoke("collect", "--resume-fingerprint", FP)
                self.assertEqual(code, 75)
                self.assertNotIn("示例内容ZX812", out)
                self.assertEqual(self.s.events, [COPY_BOX])

    def test_clipboard_change_during_read_stays_pending(self):
        self.s.submitted = True
        def changed():
            self.s.stamp += 1
            return ANSWER
        self.s.desktop.clipboard_text.side_effect = changed
        code, out = self.invoke("collect", "--resume-fingerprint", FP)
        self.assertEqual(code, 75)
        self.assertNotIn("示例内容ZX812", out)
        self.assertEqual(self.s.events, [COPY_BOX])

    def test_arrow_path_submits_once_leaves_hover_and_copies(self):
        arrow = (3294, 913, 3324, 943)
        original_click = self.s.click
        def click(**kwargs):
            original_click(**kwargs)
            if self.s.events[-1] == arrow:
                self.s.submitted = True
        self.s.desktop.input.click.side_effect = click
        capture = self.s.desktop._capture_region.side_effect
        def pixels(box):
            image = capture(box)
            if box == EDITOR:
                draw = ImageDraw.Draw(image)
                draw.rounded_rectangle((610,80,639,109), radius=4, fill=(0,115,245))
                draw.line([(619,95),(625,89),(631,95)], fill="white", width=2)
                draw.line([(625,89),(625,102)], fill="white", width=2)
            return image
        self.s.desktop._capture_region.side_effect = pixels
        code, output = self.invoke("collect")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.s.events, [NEW, PLACEHOLDER, "v", "a", "c", "right", arrow, COPY_BOX])
        moves = [c.args[1] for c in self.s.desktop.move_verified.call_args_list]
        self.assertEqual(moves[:3], [NEW, PLACEHOLDER, arrow])
        self.assertTrue(visual.inside(moves[3], WINDOW.box))
        self.assertGreater(moves[3][1], EDITOR[3])
        self.assertNotIn(moves[3], self.s.events)
        self.assertEqual(moves[4], COPY_BOX)
        self.assertEqual(moves[5:], [moves[3]])

    def test_obstruction_after_submission_stops_without_copy_or_retry(self):
        self.s.desktop._occluded.side_effect = lambda _: "遮挡" if self.s.submitted else None
        code, out = self.invoke("collect", "--assistant-enter-sends")
        self.assertEqual(code, 75)
        self.assertIn("遮挡", out)
        self.assertEqual(self.s.events.count("enter"), 1)
        self.assertNotIn(COPY_BOX, self.s.events)

    def test_transition_after_submission_cannot_trigger_an_action(self):
        calls = []
        def delayed(window, evidence=None):
            if self.s.submitted and len(calls) < 2:
                calls.append(True)
                self.assertNotIn(COPY_BOX, self.s.events)
                return False, "助理标识 1、新建会话 0、输入区 0"
            return self.s.visual_page(window, evidence)
        self.s.desktop.visual_assistant_page.side_effect = delayed
        code, out = self.invoke("collect", "--assistant-enter-sends")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.s.events.count("enter"), 1)
        self.assertEqual(self.s.events.count(COPY_BOX), 1)
        self.s.desktop.scroll_visual_answer.assert_not_called()

    def test_overlay_during_poll_discards_frame_then_rechecks_without_input(self):
        pages = []
        overlay = []
        def observed(window, evidence=None):
            if self.s.submitted:
                pages.append(True)
                if len(pages) == 2:
                    overlay.extend([visual.VISIBLE_OVERLAP] * 3)
            return self.s.visual_page(window, evidence)
        self.s.desktop.visual_assistant_page.side_effect = observed
        self.s.desktop._occluded.side_effect = lambda _: overlay.pop() if overlay else None
        code, out = self.invoke("collect", "--assistant-enter-sends")
        self.assertEqual(code, 0, out)
        self.assertGreaterEqual(len(pages), 5)
        self.assertEqual(self.s.events.count("enter"), 1)
        self.assertEqual(self.s.events.count(COPY_BOX), 1)

    def test_ongoing_overlap_or_lost_focus_never_triggers_copy(self):
        for lost in (True, False):
            self.s = Scenario()
            def blocked(_):
                if not self.s.submitted:
                    return None
                if lost:
                    self.s.desktop.foreground.return_value = None
                return visual.VISIBLE_OVERLAP
            self.s.desktop._occluded.side_effect = blocked
            code, out = self.invoke("collect", "--assistant-enter-sends")
            self.assertEqual(code, 75)
            self.assertIn("失去前台" if lost else "遮挡", out)
            self.assertEqual(self.s.events.count("enter"), 1)
            self.assertNotIn(COPY_BOX, self.s.events)
            self.s.desktop.scroll_visual_answer.assert_not_called()

    def test_copy_toast_does_not_cause_a_second_click(self):
        overlay = [visual.VISIBLE_OVERLAP] * 2
        self.s.desktop._occluded.side_effect = lambda _: (
            overlay.pop() if COPY_BOX in self.s.events and overlay else None)
        self.assertEqual(self.invoke("collect", "--assistant-enter-sends")[0], 0)
        self.assertEqual(self.s.events.count(COPY_BOX), 1)

    def test_missing_navigation_is_not_accepted_for_input_or_copy(self):
        self.s.desktop.visual_assistant_page.side_effect = lambda *a, **k: (
            False, "助理标识 1、新建会话 0、输入区 0")
        self.assertEqual(self.invoke("collect", "--resume-fingerprint", FP)[0], 75)
        self.assertFalse(self.s.events)
        self.s.desktop.scroll_visual_answer.assert_not_called()

    def test_changed_draft_never_sent(self):
        self.s.changed = True
        self.assertEqual(self.invoke("collect", "--assistant-enter-sends")[0], 1)
        self.assertFalse(self.s.submitted)

    def test_nontext_clipboard_is_preserved(self):
        for mode in ("draft", "collect"):
            with self.subTest(mode=mode):
                self.s = Scenario()
                self.s.desktop.clipboard_has_only_plain_text.return_value = False
                code, out = self.invoke(mode)
                self.assertEqual(code, 1)
                self.assertIn("纯文本", out)
                self.s.desktop.windows.assert_not_called()
                self.s.desktop.clipboard_text.assert_not_called()
                self.s.desktop.write_draft_clipboard.assert_not_called()
                self.assertFalse(self.s.events)

    def test_nontext_after_preflight_is_still_preserved(self):
        self.s.desktop.clipboard_has_only_plain_text.side_effect = [True, False]
        self.assertEqual(self.invoke("collect")[0], 1)
        self.assertIn(NEW, self.s.events)
        self.s.desktop.clipboard_text.assert_not_called()
        self.s.desktop.write_draft_clipboard.assert_not_called()
        self.assertNotIn("v", self.s.events)

    def test_no_unverified_enter_on_missing_arrow(self):
        self.assertEqual(self.invoke("collect")[0], 1)
        self.assertNotIn("enter", self.s.events)
        self.assertFalse(self.s.submitted)

    def test_resume_has_no_input(self):
        self.s.submitted = True
        code, output = self.invoke("collect", "--resume-fingerprint", FP)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.s.events, [COPY_BOX])
        self.s.desktop.activate.assert_not_called()
        self.s.desktop.clipboard_has_only_plain_text.assert_not_called()

    def test_authorized_resume_can_only_activate_one_existing_assistant(self):
        self.s.submitted = True
        options = ("--resume-fingerprint", FP, "--resume-activate")
        for windows in ([], [WINDOW, WINDOW]):
            self.s.desktop.windows.return_value = windows
            self.assertEqual(self.invoke("collect", *options)[0], 75)
            self.s.desktop.activate.assert_not_called()
            self.assertFalse(self.s.events)
        self.s.desktop.windows.return_value = [WINDOW]
        self.assertEqual(self.invoke("collect", *options)[0], 0)
        self.s.desktop.activate.assert_called_once_with(WINDOW)
        self.s.desktop.shortcut.assert_not_called()
        self.assertEqual(self.s.events, [COPY_BOX])
        self.s.desktop.write_draft_clipboard.assert_not_called()

    def test_resume_cannot_start_a_new_request_if_marker_omitted(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.invoke("collect", "--resume-activate")
        self.assertFalse(self.s.events)

    def test_other_conversation_stays_pending(self):
        self.assertEqual(self.invoke("collect", "--resume-fingerprint", FP)[0], 75)
        self.assertEqual(self.s.events, [])

    def test_stale_or_incomplete_answer_is_never_exported(self):
        for value in ("old\n示例内容ZX812", FP + "\n示例内容ZX812", FP + "\n" + visual.end_marker(FP)):
            self.s = Scenario()
            self.s.response = value
            code, out = self.invoke("collect", "--assistant-enter-sends")
            self.assertEqual(code, 75)
            self.assertNotIn("示例内容ZX812", out)
            self.assertEqual(self.s.events.count("enter"), 1)

    def test_mode_conflicts(self):
        for options in [("--entry-only",), ("--assistant-context", "test"), ("--probe-only",),
                        ("--output", "file"), ("--assistant-enter-sends",), ("--legacy-smart-summary",)]:
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.invoke("draft", *options)
        self.assertFalse(self.s.events)


@unittest.skipUnless(sys.platform == "win32", "Win32 clipboard format API")
class ClipboardTests(unittest.TestCase):
    def test_history_metadata_only_with_plain_unicode(self):
        for formats, data, expected in [
            ([50005,13,16,1,7], bytes(4), True),
            ([13,50005], bytes([1,0,0,0]), True),
            ([13,50005], bytes([2,0,0,0]), False),
            ([13,50005,50006], bytes(4), False),
            ([50005,13,8], bytes(4), False),
            ([50005], bytes(4), False),
        ]:
            d = WindowsDesktop.__new__(WindowsDesktop)
            d.user = Mock()
            d.user.RegisterClipboardFormatW.return_value = 50005
            d.user.EnumClipboardFormats.side_effect = formats+[0]
            with patch.dict(sys.modules, {"win32clipboard": Mock(GetClipboardData=Mock(return_value=data))}):
                self.assertEqual(d.clipboard_has_only_plain_text(allow_history=True), expected)
            d.user.CloseClipboard.assert_called_once()

    def test_history_policy_restored_and_changed_clipboard_not_overwritten(self):
        d = WindowsDesktop.__new__(WindowsDesktop)
        d._history_format = 50005
        d._history_value = bytes([1,0,0,0])
        d.clipboard_stamp = Mock(return_value=42)
        cb = Mock()
        with patch.dict(sys.modules, {"win32clipboard": cb, "win32gui": Mock()}):
            with self.assertRaises(AssistantError):
                d.write_draft_clipboard("test", 41)
            cb.EmptyClipboard.assert_not_called()
            d.write_draft_clipboard("draft", 42)
            cb.SetClipboardData.assert_called_with(50005, bytes(4))
            d.write_draft_clipboard("test", 42, restore=True)
            cb.SetClipboardData.assert_called_with(50005, d._history_value)


class PixelTests(unittest.TestCase):
    def test_caret_can_expand_hint_without_moving_editor_or_text(self):
        def observed(blinking):
            frame = page()
            box = (2700,849,2911,867) if blinking else PLACEHOLDER
            frame["placeholder"] = box
            frame["rows"][-1] = ("问问大圆", box)
            draw = ImageDraw.Draw(frame["image"])
            draw.rectangle((304,751,508,761), fill=(185,185,185))
            if blinking:
                draw.line((300,746,300,765), fill=(70,70,70))
            return frame

        a, b = observed(False), observed(True)
        quiet, blink = [visual.empty_targets(frame, WINDOW, True) for frame in (a,b)]
        self.assertFalse(visual.same_label(quiet.placeholder, blink.placeholder))
        quiet.verify_against(blink)
        blink.verify_against(quiet)
        s = Scenario()
        vc = visual.VisualCollection(AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30)))
        vc.window = WINDOW
        s.desktop._capture_region.side_effect = lambda box: a["image"].crop(visual.local(box, WINDOW))
        vc.click(b, blink.placeholder)
        ImageDraw.Draw(a["image"]).rectangle((340,752,370,757), fill="black")
        with self.assertRaises(AssistantError):
            vc.click(b, blink.placeholder)
        self.assertEqual(s.events, [blink.placeholder])

    def test_hint_rounding_with_identical_ink_but_not_real_motion(self):
        def observed(ocr_offset, ink_offset=0):
            frame = page()
            a, b, c, d = PLACEHOLDER
            box = a, b+ocr_offset, c, d+ocr_offset
            frame["placeholder"] = box
            frame["rows"][-1] = ("问问大圆", box)
            ink = (a+1, b+ink_offset, c-1, d-2+ink_offset)
            ImageDraw.Draw(frame["image"]).rectangle(visual.local(ink, WINDOW), fill=(185,185,185))
            return visual.empty_targets(frame, WINDOW, True)

        first, rounded = observed(0), observed(3)
        self.assertFalse(visual.same_label(first.placeholder, rounded.placeholder))
        rounded.verify_against(first)
        for changed in (observed(3, 3), observed(4)):
            with self.assertRaises(AssistantError):
                changed.verify_against(first)

    def test_dense_prompt_is_only_accepted_within_the_previous_editor(self):
        image = Image.new("RGB", (960,877), (245,247,250))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((284,640,935,851), radius=6, fill="white", outline=(230,231,232))
        for y in range(656,796,20):
            for x in range(300,900,14):
                draw.rectangle((x,y,x+9,y+10), fill=(30,30,30))
        self.assertFalse(visual.visual_composer_boxes(image))
        s = Scenario()
        vc = visual.VisualCollection(AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30)))
        vc.window = WINDOW
        s.desktop._capture_region.side_effect = lambda _: image
        self.assertEqual(vc.current_editor(EDITOR), (2684,741,3335,952))
        with self.assertRaises(AssistantError):
            vc.current_editor((2710,833,3335,952))
        draw.rectangle((286,647,293,840), fill=(90,90,90))
        with self.assertRaises(AssistantError):
            vc.current_editor(EDITOR)

    def test_hover_release_requires_focus_and_unchanged_pointer(self):
        s = Scenario()
        vc = visual.VisualCollection(AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30)))
        vc.window = WINDOW
        arrow = (3294, 913, 3324, 943)
        s.desktop.foreground.return_value = None
        with self.assertRaises(AssistantError):
            vc.leave_button(arrow)
        s.desktop.foreground.return_value = WINDOW
        s.desktop.verify_pointer.side_effect = AssistantError("鼠标已离开")
        with self.assertRaises(AssistantError):
            vc.leave_button(arrow)
        s.desktop.move_verified.assert_not_called()
        s.desktop.input.click.assert_not_called()

    def test_post_transition_rounding_does_not_allow_moved_label(self):
        self.assertTrue(visual.same_label(NEW, (2447, 220, 2501, 232)))
        self.assertFalse(visual.same_label(NEW, (2447, 260, 2500, 273)))

    def test_only_small_ocr_rounding_is_allowed_between_frames(self):
        target = visual.Targets(NEW, EDITOR, PLACEHOLDER)
        visual.Targets((2447,220,2501,232), EDITOR, (2702,852,2910,864)).verify_against(target)
        for changed in (visual.Targets((2447,225,2500,238), EDITOR, PLACEHOLDER),
                        visual.Targets(NEW, (2684,834,3335,952), PLACEHOLDER),
                        visual.Targets(NEW, EDITOR, (2706,852,2910,864))):
            with self.assertRaises(AssistantError):
                changed.verify_against(target)

    def test_copy_requires_matching_footer_and_unique_toolbar(self):
        frame = page()
        box = (301,614,315,628)
        with patch.object(visual, "copy_icons", return_value=[box]) as icons:
            self.assertIsNone(visual.answer_action(frame, FP, WINDOW))
            frame["rows"].append((visual.end_marker(FP).casefold(), (2700,671,2900,688)))
            self.assertEqual(visual.answer_action(frame, FP, WINDOW)[0], COPY_BOX)
            icons.return_value = [box, box]
            self.assertIsNone(visual.answer_action(frame, FP, WINDOW))
            icons.return_value = [box]
            frame["rows"].append(("正在生成", (2700,640,2900,660)))
            self.assertIsNone(visual.answer_action(frame, FP, WINDOW))

    def test_short_and_long_reply_toolbar_pixels_and_highlighted_copy(self):
        grey, blue = (150,154,160), (38,126,240)
        for y in (170, 610):
            for color in (grey, blue):
                image = Image.new("RGB", (960,877), (245,247,250))
                draw = ImageDraw.Draw(image)
                x = 301
                def glyph(index, points, ink=grey):
                    draw.line([(x+32*index+a, y+b) for a,b in points], fill=ink, width=1)
                glyph(0, [(3,3),(3,0),(13,0),(13,10),(10,10)], color)
                glyph(0, [(0,3),(10,3),(10,13),(0,13),(0,3)], color)
                glyph(1, [(6,0),(13,13),(0,13),(6,0)])
                glyph(2, [(6,13),(13,0),(0,0),(6,13)])
                glyph(3, [(0,0),(13,0),(13,13),(0,13),(0,0)])
                glyph(4, [(0,0),(13,7),(0,13),(0,0)])
                editor = visual.local(EDITOR, WINDOW)
                self.assertEqual(visual.copy_icons(image, editor), [(x,y,x+14,y+14)])
                glyph(1, [(6,0),(13,13),(0,13),(6,0)], blue)
                self.assertFalse(visual.copy_icons(image, editor))

    def test_only_current_answer_can_scroll_without_click(self):
        s = Scenario()
        run = AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30))
        vc = visual.VisualCollection(run)
        vc.window = WINDOW
        frame = page()
        self.assertFalse(vc.scroll_marked_answer(frame, FP))
        frame["rows"] += [(FP.casefold(), (2700,300,2900,330)), ("x", (2700,340,2900,370))]
        self.assertTrue(vc.scroll_marked_answer(frame, FP))
        s.desktop.scroll_visual_answer.assert_called_once_with(WINDOW, (2700,300,2900,330))
        s.desktop.input.click.assert_not_called()

    def test_visual_wheel_is_one_down_event_and_requires_unmodified_pointer(self):
        d = WindowsDesktop.__new__(WindowsDesktop)
        d.user = Mock()
        d.input = Mock()
        d.verify_pointer = Mock()
        anchor = (2700,300,2900,330)
        d.user.GetAsyncKeyState.return_value = 0x8000
        with self.assertRaises(AssistantError):
            d.scroll_visual_answer(WINDOW, anchor)
        d.input.scroll.assert_not_called()
        d.user.GetAsyncKeyState.return_value = 0
        d.verify_pointer.side_effect = AssistantError("偏离")
        with self.assertRaises(AssistantError):
            d.scroll_visual_answer(WINDOW, anchor)
        d.input.scroll.assert_not_called()
        d.verify_pointer.side_effect = None
        d.scroll_visual_answer(WINDOW, anchor)
        d.verify_pointer.assert_called_with(WINDOW, anchor)
        d.input.scroll.assert_called_once_with("down")

    def test_only_overlapping_upward_progress_permits_continued_scrolling(self):
        rng = np.random.default_rng(42)
        pixels = rng.integers(0, 256, (1200, 651), dtype=np.uint8)
        first = Image.fromarray(pixels[:620])
        self.assertEqual(visual.answer_shift(first, first), 0)
        self.assertEqual(visual.answer_shift(first, Image.fromarray(pixels[125:745])), 125)
        self.assertIsNone(visual.answer_shift(first, Image.fromarray(pixels[500:1120])))
        self.assertIsNone(visual.answer_shift(first, Image.new("L", first.size, 240)))
        self.assertIsNone(visual.answer_shift(first, first.crop((0, 0, 500, 300))))

    def test_long_answer_scroll_stops_at_toolbar_and_cannot_exceed_total_limit(self):
        s = Scenario()
        vc = visual.VisualCollection(AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30)))
        vc.window = WINDOW
        frame = page()
        frame["rows"] += [(FP.casefold(), (2700,300,2900,330)), ("x", (2700,340,2900,370))]
        with (patch.object(visual.time, "sleep"), patch.object(visual, "answer_shift", return_value=125),
              patch.object(visual, "copy_icons", side_effect=[[], [], [COPY_BOX]])):
            self.assertTrue(vc.scroll_marked_answer(frame, FP))
        self.assertEqual(s.desktop.scroll_visual_answer.call_count, 3)
        self.assertEqual(vc.wheel_count, 3)
        vc.wheel_count = 95
        with (patch.object(visual.time, "sleep"), patch.object(visual, "answer_shift", return_value=125),
              patch.object(visual, "copy_icons", return_value=[])):
            self.assertTrue(vc.scroll_marked_answer(frame, FP))
            self.assertFalse(vc.scroll_marked_answer(frame, FP))
        self.assertEqual(s.desktop.scroll_visual_answer.call_count, 4)
        s.desktop.input.click.assert_not_called()

    def test_caret(self):
        arr = np.full((80, 200, 3), 255, dtype=np.uint8)
        other = arr.copy()
        other[12:28, 17] = 0
        self.assertEqual(visual.caret_change(arr, other, (16, 13)), (17, 12))
        self.assertIsNone(visual.caret_change(arr, other, (90, 13)))
        other[12:28, 30:60] = 0
        self.assertIsNone(visual.caret_change(arr, other))
        self.assertIsNone(visual.caret_change(arr, arr))

    def test_isolated_blue_text_pixel_and_duplicate_arrows(self):
        image = Image.new("RGB", (651,119), "white")
        draw = ImageDraw.Draw(image)
        draw.point((524,69), fill=(0,115,245))
        for x in (614, 550):
            draw.rounded_rectangle((x,80,x+29,109), radius=4, fill=(0,115,245))
            draw.line([(x+9,95),(x+15,89),(x+21,95)], fill="white",width=2)
            draw.line([(x+15,89),(x+15,102)], fill="white",width=2)
            if x == 614:
                self.assertEqual(visual.enabled_arrow(image, EDITOR), (3298,913,3328,943))
            else:
                with self.assertRaises(AssistantError):
                    visual.enabled_arrow(image, EDITOR)

    def test_solid_blue_square_is_not_an_arrow(self):
        image = Image.new("RGB", (651,119), "white")
        ImageDraw.Draw(image).rectangle((610,80,639,109), fill=(0,115,245))
        with self.assertRaises(AssistantError):
            visual.enabled_arrow(image, EDITOR)

    def test_enabled_arrow_and_reject_idle(self):
        for blue in [(172,207,250), (0,115,245)]:
            image = Image.new("RGB", (651,119), "white")
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((610,80,639,109), radius=4, fill=blue)
            draw.line([(619,95),(625,89),(631,95)],fill="white",width=2)
            draw.line([(625,89),(625,102)],fill="white",width=2)
            if blue[0]:
                with self.assertRaises(AssistantError):
                    visual.enabled_arrow(image, EDITOR)
            else:
                self.assertEqual(visual.enabled_arrow(image, EDITOR), (3294,913,3324,943))

    def test_internal_content_or_history_blocks_input(self):
        for extra in [("已加入的卡片", (2920,851,3050,873)), ("历史", (2700,300,2900,320))]:
            frame = page()
            frame["rows"].append(extra)
            with self.assertRaises(AssistantError):
                visual.empty_targets(frame, WINDOW, True)

    def test_focus_and_occlusion(self):
        scenario = Scenario()
        run = AssistantRun(scenario.desktop, Mock(), NS(global_budget_seconds=30))
        vc = visual.VisualCollection(run)
        vc.window = WINDOW
        scenario.desktop._occluded.return_value = "遮挡"
        with self.assertRaises(AssistantError):
            vc.guard()
        scenario.desktop.foreground.return_value = None
        with self.assertRaises(AssistantError):
            vc.guard()
        self.assertFalse(scenario.events)

    def test_cursor_mismatch_never_clicks(self):
        d = WindowsDesktop.__new__(WindowsDesktop)
        d.user = Mock()
        d.require_foreground = Mock()
        d.user.GetAncestor.return_value = WINDOW.native
        d.input = Mock()
        with self.assertRaises(AssistantError):
            d.move_verified(WINDOW, NEW)
        d.input.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
