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
            self.assertNotIn("示例内容ZX812", trace)
            self.assertNotIn(PROMPT_MARKER, trace)
            self.assertNotIn("关联来源XY908", trace + output.getvalue())
            return code, output.getvalue()

    def test_new_only(self):
        self.assertEqual(self.invoke("new")[0], 0)
        self.assertEqual(self.s.events, [NEW])
        self.s.desktop.clip.copy.assert_not_called()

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

    def test_changed_draft_never_sent(self):
        self.s.changed = True
        self.assertEqual(self.invoke("collect", "--assistant-enter-sends")[0], 1)
        self.assertFalse(self.s.submitted)

    def test_nontext_clipboard_is_preserved(self):
        self.s.desktop.clipboard_has_only_plain_text.return_value = False
        self.assertEqual(self.invoke("draft")[0], 1)
        self.s.desktop.clip.copy.assert_not_called()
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
    def test_post_transition_rounding_does_not_allow_moved_label(self):
        self.assertTrue(visual.same_label(NEW, (2447, 220, 2501, 232)))
        self.assertFalse(visual.same_label(NEW, (2447, 260, 2500, 273)))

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

    def test_only_current_answer_can_scroll_without_click(self):
        s = Scenario()
        run = AssistantRun(s.desktop, Mock(), NS(global_budget_seconds=30))
        vc = visual.VisualCollection(run)
        vc.window = WINDOW
        frame = page()
        self.assertFalse(vc.scroll_marked_answer(frame, FP))
        frame["rows"] += [(FP.casefold(), (2700,300,2900,330)), ("x", (2700,340,2900,370))]
        self.assertTrue(vc.scroll_marked_answer(frame, FP))
        s.desktop.input.scroll.assert_called_once_with("down")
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
