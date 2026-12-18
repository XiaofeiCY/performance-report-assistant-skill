"""Windows offline CLI replay. Real OCR, synthetic screen, input and clipboard.

Run from the checkout with Python 3.11+ and Windows OCR dependencies.
Optionally pass a local skill directory to verify an installed copy.
Use --long-answer to verify scrolling and the Markdown marker heading in copied text.
Use --from-shortcut to open the second-display Assistant across a NULL foreground gap.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import itertools
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont


WINDOW_ORIGIN = (2400, 101)
MARKER = "PRAS-20261216-111000-4321"
BODY = "示例项目完成报表日期筛选修复，3 个测试样例全部通过\n下周计划补测跨月场景，尚未执行"
ANSWER = f"{MARKER}\n{BODY}\nEND-{MARKER}"
LONG_BODY = "".join(f"模拟记录第 {i:02d} 项，检查跨屏滚动与复制。\n" for i in range(1, 25)) + BODY
LONG_ANSWER = f"{MARKER}\n{LONG_BODY}\nEND-{MARKER}"


def paint(state, prompt="", *, scroll=None):
    """Draw the minimal page structure recognized by the production code."""
    image = Image.new("RGB", (960, 877), (245, 247, 250))
    draw = ImageDraw.Draw(image)
    nav = ImageFont.truetype("msyh.ttc", 17)
    font = ImageFont.truetype("msyh.ttc", 15)
    draw.text((30, 35), "智能助理", font=nav, fill="black")
    if state != "transition":
        draw.text((48, 110), "新建会话", font=nav, fill="#222426")
    lines = []
    for text in prompt.splitlines():
        line = ""
        for char in text:
            if font.getlength(line + char) > 610:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    top = min(732, 851 - (70 + 21 * len(lines)))
    draw.rounded_rectangle((284, top, 935, 851), radius=7, fill="white", outline=(230, 231, 232))
    if not prompt:
        hint = "问问大圆，输入问题或使用技能" if state == "answer" else "问问大圆"
        draw.text((301, top+16), hint, font=nav, fill=(170, 171, 172))
    for i, line in enumerate(lines):
        draw.text((301, top+12+i*21), line, font=font, fill="#212327")
    draw.rectangle((303, 815, 315, 828), fill="#555555")
    color = (0, 115, 245) if prompt else (160, 202, 248)
    draw.rounded_rectangle((894, 812, 923, 841), radius=4, fill=color)
    draw.line([(903, 827), (909, 821), (915, 827)], fill="white", width=2)
    draw.line([(909, 821), (909, 834)], fill="white", width=2)
    if state == "answer":
        lines = (LONG_ANSWER if scroll is not None else ANSWER).splitlines()
        column = Image.new("RGB", (651, 1600), (245, 247, 250))
        ink_draw = ImageDraw.Draw(column)
        if scroll is not None:
            ink_draw.text((17, 184), "采集标识", font=nav, fill="#252627")
        for i, text in enumerate(lines):
            ink_draw.text((17, 224+i*36), text, font=font, fill="#252627")
        toolbar = 390 + (len(lines)-4)*36

        def glyph(index, points, ink=(150, 154, 160)):
            ink_draw.line([(17+32*index+a, toolbar+b) for a, b in points], fill=ink, width=1)

        glyph(0, [(3, 3), (3, 0), (13, 0), (13, 10), (10, 10)], (38, 126, 240))
        glyph(0, [(0, 3), (10, 3), (10, 13), (0, 13), (0, 3)], (38, 126, 240))
        glyph(1, [(6, 0), (13, 13), (0, 13), (6, 0)])
        glyph(2, [(6, 13), (13, 0), (0, 0), (6, 13)])
        glyph(3, [(0, 0), (13, 0), (13, 13), (0, 13), (0, 0)])
        glyph(4, [(0, 0), (13, 7), (0, 13), (0, 0)])
        offset = scroll or 0
        image.paste(column.crop((0, 73+offset, 651, 732+offset)), (284, 73))
    return image


class Fixture:
    def __init__(self, window, expected_prompt, long_answer):
        self.window = window
        self.expected_prompt = expected_prompt
        self.state = "initial"
        self.image = paint("initial")
        self.events = []
        self.clip = "original"
        self.stamp = 10
        self.caret = False
        self.prompt = ""
        self.pointer = None
        self.offset = 0 if long_answer else None
        # The rendered heading and copied Markdown differ on actual long answers.
        self.answer = "## 采集标识\n\n" + LONG_ANSWER if long_answer else ANSWER
        self.copy_y = 678 if long_answer else 390

    def local(self, box):
        x, y = WINDOW_ORIGIN
        return box[0]-x, box[1]-y, box[2]-x, box[3]-y

    def capture(self, box):
        shot = self.image.crop(self.local(box))
        if self.state == "transition" and box == self.window.box:
            self.image = paint("answer", scroll=self.offset)
            self.state = "answer"
        if self.state == "draft" and 640 < shot.width < 651 and shot.height > 60:
            self.caret = not self.caret
            if self.caret:
                ImageDraw.Draw(shot).line((15, 16, 15, 30), fill="black")
        return shot

    def move(self, window, box):
        a, b, c, d = self.local(box)
        assert window == self.window and 0 <= a < c <= 960 and 0 <= b < d <= 877
        self.pointer = box

    def verify(self, window, box):
        assert window == self.window and box == self.pointer

    def scroll(self, window, anchor):
        self.verify(window, anchor)
        a, b, c, d = self.local(anchor)
        assert 290 < a < c < 630 and 210 < b < d < 260
        assert self.state == "answer" and self.offset in (0, 144, 288, 432)
        self.offset += 144
        self.events.append("wheel")
        self.image = paint("answer", scroll=self.offset)

    def copy(self, value, *args, **kwargs):
        self.clip = value
        self.stamp += 1

    def key(self, key):
        assert self.state == "draft"
        self.events.append(key)
        if key == "v":
            self.prompt = self.clip
            self.image = paint("draft", self.prompt)
        elif key == "c":
            self.copy(self.prompt)
        else:
            assert key in {"a", "right"}

    def click(self, **kwargs):
        a, b, c, d = self.local(self.pointer)
        x, y = (a+c)//2, (b+d)//2
        if self.state == "initial" and 40 < x < 130 and 100 < y < 140:
            self.state = "new"
            self.events.append("new")
        elif self.state == "new" and 295 < x < 405 and 740 < y < 790:
            self.state = "draft"
            self.events.append("focus")
        elif self.state == "draft" and 894 <= x <= 923 and 812 <= y <= 841:
            assert self.clip == "original" and self.prompt == self.expected_prompt
            self.events.append("submit")
            self.image = paint("transition")
            self.state = "transition"
        elif self.state == "answer" and 301 <= x < 315 and self.copy_y <= y < self.copy_y+14:
            self.events.append("copy")
            self.copy(self.answer)
        else:
            raise AssertionError((self.state, x, y))


def replay(skill, long_answer=False, from_shortcut=False):
    sys.path.insert(0, str(skill / "scripts"))
    import collect_wecom_smart_summary as cli
    import wecom_assistant
    from wecom_assistant_desktop import WindowsDesktop

    assert Path(cli.__file__).resolve().parent == (skill / "scripts").resolve()
    x, y = WINDOW_ORIGIN
    window = wecom_assistant.Window((1, 1), "企业微信-智能助理", (x, y, x+960, y+877), 1)
    period = "2026-12-14..2026-12-18"
    expected = cli.visual_prompt(SimpleNamespace(period=period, prompt_file=None), MARKER)
    fixture = Fixture(window, expected, long_answer)
    # Skip the native constructor entirely. No real handles or input driver.
    desktop = WindowsDesktop.__new__(WindowsDesktop)
    desktop.user = Mock()
    desktop.ocr = None
    desktop.windows = lambda: [window]
    desktop.foreground = lambda: window
    desktop.controls = lambda w: []
    desktop.activate = lambda w: w
    desktop._occluded = lambda w: None
    desktop._capture_region = fixture.capture
    desktop.move_verified = fixture.move
    desktop.verify_pointer = fixture.verify
    desktop.scroll_visual_answer = fixture.scroll
    desktop.clipboard_text = lambda: fixture.clip
    desktop.clipboard_stamp = lambda: fixture.stamp
    desktop.clipboard_has_only_plain_text = lambda **kw: True
    desktop.write_draft_clipboard = fixture.copy
    desktop.input = SimpleNamespace(hold_key=lambda key: contextlib.nullcontext(),
                                    press=fixture.key, click=fixture.click)
    if from_shortcut:
        main = wecom_assistant.Window((2, 1), "企业微信", (20, 50, 1100, 950), 2)
        desktop.shortcut_name = "shift-alt-d"
        desktop.windows = lambda: [main, window] if fixture.events else [main]
        desktop.foreground = lambda: window if fixture.events else main
        desktop.user.GetForegroundWindow.side_effect = itertools.chain([None, None], itertools.repeat(1))
        inspect = desktop._inspect_window
        desktop._inspect_window = lambda hwnd: (window, "") if hwnd == 1 else inspect(hwnd)

        def press(key):
            if key == "d":
                assert not fixture.events
                fixture.events.append("shortcut")
            else:
                fixture.key(key)

        desktop.input.press = press
    with tempfile.TemporaryDirectory() as tmp:
        opts = ["collector", "--windows-visual", "collect", "--period", period,
                "--stable-seconds", "1", "--poll-interval", "1", "--max-wait-seconds", "90",
                "--global-budget-seconds", "150", "--screenshot-dir", tmp]
        result = io.StringIO()
        with (patch.object(wecom_assistant, "make_desktop", return_value=desktop),
              patch.object(cli, "_print_countdown"),
              patch.object(cli, "generate_fingerprint", return_value=MARKER),
              patch.object(sys, "argv", opts), contextlib.redirect_stdout(result)):
            code = cli.main()
        assert code == 0, (code, fixture.events, result.getvalue())
        scrolls = ["wheel"] * 4 if long_answer else []
        opening = ["shortcut"] if from_shortcut else []
        assert fixture.events == [*opening, "new", "focus", "v", "a", "c", "right", "submit", *scrolls, "copy"]
        if from_shortcut:
            assert desktop.user.GetForegroundWindow.call_count >= 3
        assert fixture.clip == fixture.answer
        expected_result = (LONG_ANSWER if long_answer else ANSWER).rsplit("\n", 1)[0]
        assert expected_result in result.getvalue() and "END-" not in result.getvalue()
        assert "## 采集标识" not in result.getvalue()
        assert not list(Path(tmp).iterdir()), "Expected automatic cleanup of run diagnostics"
        print("Offline Windows replay passed with real OCR:", fixture.events)


if __name__ == "__main__":
    if sys.platform != "win32" or not __debug__:
        raise SystemExit("Run on Windows without -O")
    default = Path(__file__).resolve().parents[1] / "performance-report-assistant"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skill", nargs="?", type=Path, default=default)
    parser.add_argument("--long-answer", action="store_true")
    parser.add_argument("--from-shortcut", action="store_true")
    args = parser.parse_args()
    replay(args.skill.resolve(), args.long_answer, args.from_shortcut)
