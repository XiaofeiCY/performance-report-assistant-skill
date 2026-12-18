"""Opt-in supervised Windows Assistant interactions. No captured pixels or text are logged."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import numpy as np

from wecom_assistant import (
    AssistantError, AssistantPending, BUSY, COPY, INTERACTIVE_ROLES, NEW_CHAT,
    PROMPT_MARKER, end_marker, inside, label, marker_first, new_chat_controls, verified_foreground,
)
from wecom_assistant_desktop import VISIBLE_OVERLAP, overlap_area, visual_composer_boxes


class WindowOverlap(AssistantError):
    """A confirmed overlap is distinct from an unreliable z-order check."""


@dataclass(frozen=True)
class Targets:
    new: tuple
    editor: tuple
    placeholder: tuple
    writing_area: np.ndarray | None = field(default=None, repr=False, compare=False)

    def verify_against(self, previous):
        # OCR may round the edges differently between two independently
        # verified frames. The pixel-derived editor border must stay exact.
        if self.editor != previous.editor:
            raise AssistantError("空白输入框边界发生变化")
        # Three pixels can be more than 20% of a thin text line. A pixel
        # match across the whole writing area distinguishes OCR rounding
        # from a real shift. Never apply this exception to the New button.
        for name, before, after, is_hint in (
            ("新建会话", previous.new, self.new, False),
            ("输入框占位提示", previous.placeholder, self.placeholder, True),
        ):
            delta = max(abs(a-b) for a, b in zip(before, after))
            if delta > 3 or not (same_label(before, after) or (is_hint and self.same_hint(previous))):
                raise AssistantError(f"{name}位置发生变化（最大偏移 {delta} 像素）")

    def same_hint(self, previous):
        first, second = previous.writing_area, self.writing_area
        if first is None or second is None or not (second.min(axis=2) < 245).any():
            return False
        area = writing_area(self.editor)
        origin = self.placeholder[0]-area[0], self.placeholder[1]-area[1]
        return np.array_equal(first, second) or caret_change(first, second, origin) is not None


def one(items, description):
    items = list(items)
    if len(items) != 1:
        raise AssistantError(f"无法唯一确认{description}")
    return items[0]


def local(box, window):
    x, y = window.box[:2]
    return box[0] - x, box[1] - y, box[2] - x, box[3] - y


def same_label(first, second):
    """Compare OCR boxes after a page transition, allowing edge rounding."""
    areas = [(x2-x1)*(y2-y1) for x1, y1, x2, y2 in (first, second)]
    return min(areas) > 0 and overlap_area(first, second) >= .8 * max(areas)


def writing_area(editor):
    x, y, right, bottom = editor
    height = bottom-y
    inset = max(3, height//14)
    return x+inset, y+inset, right-inset, y+height*3//5


def verify_empty_interior(image, editor, placeholder):
    """Inspect only the writing area. A placeholder may have a blinking caret."""
    area = writing_area(editor)
    inset = area[0] - editor[0]
    if not inside(area, editor) or not inside(placeholder, area):
        raise AssistantError("无法确认输入框内的占位提示，未输入")
    pixels = np.asarray(image.crop(area).convert("RGB"))
    # Block chips even when OCR missed their text. Dark foreground spanning
    # several columns is incompatible with the pale hint and a single caret.
    dark = pixels.max(axis=2) < 145
    columns = np.flatnonzero(dark.any(axis=0))
    if (len(columns) and np.ptp(columns) >= 4) or (pixels.min(axis=2) < 252).mean() > .15:
        raise AssistantError("输入框内可能已有卡片或文字，保留原内容")
    # Reject extra marks outside the hint, including low-contrast chips.
    ink = pixels.min(axis=2) < 245
    a, b, c, d = placeholder
    ink[max(0,b-area[1]-inset):d-area[1]+inset,
        max(0,a-area[0]-inset):c-area[0]+inset] = False
    if ink.any():
        raise AssistantError("输入框占位提示外存在其他内容，未输入")
    return pixels


def empty_targets(frame, window, require_blank):
    """Require the verified empty editor, and a blank conversation after New."""
    rows = frame["rows"]
    editor = frame["editor"]
    x, y, right, bottom = window.box
    new = one((box for name, box in rows if name in NEW_CHAT and
               inside(box, (x, y, x + (right - x) // 5, y + (bottom - y) // 3))),
              "导航区新建会话")
    placeholder = frame["placeholder"]
    if not inside(placeholder, editor):
        raise AssistantError("占位提示不在输入框内")
    if any(box != placeholder and inside(box, editor) for _, box in rows):
        raise AssistantError("输入框内已有其他内容，保留原草稿")
    pixels_in_editor = verify_empty_interior(frame["image"], local(editor, window), local(placeholder, window))
    if require_blank:
        # The upper conversation area must be empty. Suggested questions near
        # the bottom of a fresh conversation are not part of this band.
        band = (editor[0], y + (bottom-y)//12, editor[2], y + (editor[1]-y)*2//3)
        pixels = np.asarray(frame["image"].crop(local(band, window)), dtype=np.int16)
        if (not pixels.size or np.any(np.ptp(pixels, axis=(0, 1)) > 24)
                or any(inside(box, band) or (name in BUSY | COPY and box[0] >= editor[0])
                       for name, box in rows)):
            raise AssistantError("新建后仍有历史内容或生成状态，未输入")
    return Targets(new, editor, placeholder, pixels_in_editor)


def caret_change(first, second, hint=None):
    """Only a thin blinking vertical stroke inside the editor is focus evidence."""
    if first.shape != second.shape:
        return None
    diff = np.max(np.abs(first.astype(np.int16) - second.astype(np.int16)), axis=2)
    ys, xs = np.where(diff >= 40)
    if not len(xs):
        return None
    left, top, width, height = int(xs.min()), int(ys.min()), int(np.ptp(xs))+1, int(np.ptp(ys))+1
    if width > 4 or not 8 <= height <= 64 or len(set(ys)) < height * .85:
        return None
    if hint and (abs(left - hint[0]) > height or abs(top - hint[1]) > height):
        return None
    return left, top


def copy_icons(image, editor):
    """Find a complete five-icon row. Return only the overlapping-squares glyph."""
    import cv2

    left, top, right, _ = editor
    # A short reply can finish high in the conversation. Keep the entire
    # column above the composer, excluding the window header and sidebar.
    band = image.height // 12
    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)[band:top, left:right]
    r, g, b = pixels.transpose(2, 0, 1)
    grey = ((r >= 130) & (r < 210) & (b-r >= 3) & (b-r < 22) & (r <= g) & (g <= b))
    # The same overlapping squares can remain highlighted after Copy.
    # Allow blue only for that glyph, never for its four neighbours.
    blue = ((r >= 32) & (r < 170) & (g >= 115) & (b >= 231) &
            (g-r >= 30) & (g-r < 100) & (b-g >= 40))
    mask = grey | blue
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype("uint8"), connectivity=8)
    glyphs = [(int(x), int(y), int(w), int(h)) for x, y, w, h, n in stats[1:]
              if 9 <= w <= 48 and .75*w <= h <= 1.35*w and .1*w*h <= n <= .6*w*h]
    found = []
    for x, y, w, h in glyphs:
        if x > max(4*w, .12*(right-left)):
            continue
        group = sorted((a, c, d, e) for a, c, d, e in glyphs if a >= x and
                       abs((c+e/2)-(y+h/2)) <= .22*h and abs(d-w) <= .25*w)
        if len(group) < 5:
            continue
        row = group[:5]
        if any(blue[c:c+e, a:a+d].any() for a,c,d,e in row[1:]):
            continue
        gaps = np.diff([a for a, *_ in row])
        if min(gaps) < 1.8*w or max(gaps) > 2.8*w or np.ptp(gaps) > .25*w:
            continue
        def shape(glyph):
            a, c, d, e = glyph
            return cv2.resize(mask[c:c+e, a:a+d].astype("uint8"), (14, 14),
                              interpolation=cv2.INTER_NEAREST).astype(bool)
        copy, up, down, retry, forward = map(shape, row)
        # Front square lower-left, rear square upper-right, hollow center.
        if not (copy[:2, 4:12].any(axis=0).sum() >= 6
                and copy[-2:, 1:10].any(axis=0).sum() >= 6
                and copy[4:12, :2].any(axis=1).sum() >= 6
                and copy[1:10, -2:].any(axis=1).sum() >= 6
                and copy[2:5, 2:10].any(axis=0).sum() >= 6
                and copy[5:12, 9:12].any(axis=1).sum() >= 5
                and not copy[5:9, 3:8].any()):
            continue
        if not (up[-2:].sum() > up[:2].sum() and down[:2].sum() > down[-2:].sum()
                and not retry[5:9, 5:9].any() and forward[5:10, -3:].any()):
            continue
        found.append((left+x, band+y, left+x+w, band+y+h))
    return found


def answer_shift(before, after):
    """Confirm upward movement by matching the overlapping answer, never a fixed control."""
    import cv2

    if before.size != after.size:
        return None
    width, height = before.size
    if width < 100 or height < 100:
        return None
    # Exclude the edges and bottom overlay. The upper part of a scrolled
    # viewport must have been further down the preceding, verified viewport.
    strip = (width//12, height//10, width*11//12, height*4//5)
    previous = np.asarray(before.crop(strip).convert("L"))
    current = np.asarray(after.crop(strip).convert("L"))[:height//3]
    if current.std() < 4:
        return None
    scores = cv2.matchTemplate(previous, current, cv2.TM_CCOEFF_NORMED)
    _, score, _, (_, shift) = cv2.minMaxLoc(scores)
    return shift if score >= .90 else None


def answer_action(frame, fingerprint, window, diagnostics=None):
    """Require the current response marker and a unique, complete copy toolbar."""
    left, top, right, _ = frame["editor"]
    body = [(text, box) for text, box in frame["rows"]
            if left <= box[0] < box[2] <= right and box[3] < top]
    busy = any(any(token in text for token in BUSY) for text, _ in body)
    markers = [rect for text, rect in body if text == end_marker(fingerprint).casefold()]
    icons = copy_icons(frame["image"], local(frame["editor"], window))
    if diagnostics is not None:
        diagnostics.update(busy=busy, footer_count=len(markers), toolbar_count=len(icons))
    if busy or len(icons) != 1:
        return None
    x, y = window.box[:2]
    a, b, c, d = icons[0]
    box = a+x, b+y, c+x, d+y
    # A long answer may have scrolled the first line out of view. Require
    # the per-request footer immediately above this row, not a sidebar match.
    if len(markers) != 1 or not 0 < box[1]-markers[0][3] < 7*(d-b):
        return None
    if any(markers[0][3] < rect[1] < box[1] - (d-b) for _, rect in body):
        return None
    return box, tuple(body)


def verified_visual_answer(text: str, fingerprint: str) -> str:
    """Parse only the envelope of a copied Windows answer. Never search the body for a match."""
    lines = text.removeprefix("\ufeff").strip().splitlines()
    if not lines:
        raise AssistantError("复制结果为空")
    # WeCom can render a separate heading and include its Markdown in Copy.
    # Permit just this one label at the very start, then require the exact bare ID.
    header = 0
    if re.fullmatch(r"(?:#{1,6}[ \t]+)?采集标识[：:]?", lines[0].strip()):
        header = next((i for i in range(1, len(lines)) if lines[i].strip()), len(lines))
        if header == len(lines) or lines[header].strip() != fingerprint:
            raise AssistantError("采集标识标题后不是本次完整编号")
    elif not marker_first(lines[0], fingerprint):
        raise AssistantError("复制结果开头缺少本次精确采集标识")
    if lines[-1].strip() != end_marker(fingerprint):
        raise AssistantError("回答最后一行缺少本次精确结束标识")
    body = lines[header+1:-1]
    if not any(line.strip() for line in body):
        raise AssistantError("回答首尾标识之间缺少正文")
    if any(re.search(r"PRAS-[0-9]{8}-[0-9]{6}-[0-9]{4}", line, re.IGNORECASE) for line in body):
        raise AssistantError("回答正文含重复或其他请求的采集标识")
    return "\n".join(lines[header:-1]).rstrip()


class VisualCollection:
    def __init__(self, run):
        self.run = run
        self.desktop = run.desktop
        self.window = None
        self.submission_attempted = False
        self.wait_reason = None
        self.wheel_count = 0

    def active_window(self):
        self.run.check_budget()
        current = verified_foreground(self.window, self.desktop.foreground(), "大圆交互复核")
        if label(current.title) not in self.desktop.assistant_titles:
            raise AssistantError("大圆窗口标题已不符合身份要求")
        return current

    def guard(self):
        current = self.active_window()
        obstruction = self.desktop._occluded(current)
        if obstruction == VISIBLE_OVERLAP:
            raise WindowOverlap(f"大圆遮挡检查失败（{obstruction}）")
        if obstruction:
            raise AssistantError(f"大圆遮挡检查失败（{obstruction}）")

    def region(self, box):
        self.guard()
        if not inside(box, self.window.box):
            raise AssistantError("操作区域已越界")
        image = self.desktop._capture_region(box)
        self.guard()
        return image

    def page(self, waiting=False):
        self.wait_reason = None
        self.guard()
        controls = self.run.fresh(self.window)
        if new_chat_controls(self.window, controls) or any(c.role in INTERACTIVE_ROLES for c in controls):
            raise AssistantError("页面出现原生交互目标，停止视觉操作")
        frame = {}
        ok, reason = self.desktop.visual_assistant_page(self.window, evidence=frame)
        self.guard()
        if not ok:
            if VISIBLE_OVERLAP in reason:
                raise WindowOverlap(reason)
            # A newly submitted page can briefly hide the New Chat label.
            # Discard that frame entirely. Only wait on the same guarded
            # foreground window, never interact with an incomplete page.
            if waiting and reason.startswith("助理标识 1、新建会话 0、"):
                self.wait_reason = "navigation"
                return None
            if waiting and reason.startswith("助理标识 1、新建会话 1、") and any(
                cause in reason for cause in ("缺少边框内工具布局", "缺少占位文字证据", "未发现输入框结构")
            ):
                # While generating, the arrow may be replaced by a Stop icon.
                # Never allow a click or scroll on an incompletely verified page.
                self.wait_reason = "composer"
                return None
            raise AssistantError(reason)
        return frame

    def answer_frame(self, deadline):
        """During passive polling only, discard obscured frames and restart stability."""
        try:
            return self.page(waiting=True)
        except WindowOverlap:
            self.run.trace.log(stage=self.run.stage, event="answer_occluded")
            until = min(deadline, time.monotonic() + 6)
            while time.monotonic() < until:
                time.sleep(.2)
                try:
                    self.guard()
                except WindowOverlap:
                    continue
                # Never reuse an earlier OCR decision, even if the overlap is gone.
                return None
            raise

    def click(self, frame, box):
        # Compare the live target pixels to the pixels behind the OCR decision.
        original = frame["image"].crop(local(box, self.window))
        live = self.region(box)
        if live.tobytes() != original.tobytes() and not (
                box == frame.get("placeholder") and
                caret_change(np.asarray(original), np.asarray(live), (0, 0)) is not None):
            raise AssistantError("点击前目标画面变化")
        self.desktop.move_verified(self.window, box)
        self.guard()
        self.desktop.verify_pointer(self.window, box)
        self.desktop.input.click(button="left", delay=0)

    def start(self, mode):
        self.window = self.run.open()
        if not self.run.visual_only:
            raise AssistantError("当前可用原生控件，请使用原生采集模式")
        self.run.step("新建大圆空白会话")
        first = empty_targets(self.page(), self.window, False)
        frame = self.page()
        confirmed = empty_targets(frame, self.window, False)
        confirmed.verify_against(first)
        self.click(frame, confirmed.new)
        time.sleep(.5)
        frame = self.page()
        targets = empty_targets(frame, self.window, True)
        if not same_label(targets.new, confirmed.new):
            raise AssistantError("新建后导航目标已变化")
        self.run.trace.log(stage=self.run.stage, event="blank_editor_verified")
        if mode == "new":
            return None
        latest = self.page()
        focus = empty_targets(latest, self.window, True)
        focus.verify_against(targets)
        self.click(latest, focus.placeholder)
        return focus

    def focus_proof(self, editor, placeholder=None):
        x, y, right, bottom = editor
        # Stay above the tools and inside the editor border.
        box = (x+2, y+2, right-2, bottom - min(40, (bottom-y)//3))
        hint = (placeholder[0]-box[0], placeholder[1]-box[1]) if placeholder else None
        first = np.asarray(self.region(box))
        until = time.monotonic() + 2.5
        while time.monotonic() < until:
            time.sleep(.12)
            if caret_change(first, np.asarray(self.region(box)), hint) is not None:
                return
        raise AssistantError("未能在已验证输入框内确认闪烁光标，停止键盘操作")

    def key(self, key):
        self.guard()
        with self.desktop.input.hold_key("ctrl"):
            self.guard()
            self.desktop.input.press(key)

    def current_editor(self, previous):
        image = self.region(self.window.box)
        width, height = image.size
        x, y = self.window.box[:2]
        a, b, c, d = one(visual_composer_boxes(image, filled=True), "已粘贴草稿的输入框边界")
        box = (x+round(a*width), y+round(b*height), x+round(c*width), y+round(d*height))
        if box[1] > previous[1]+3 or any(abs(box[i]-previous[i]) > 3 for i in (0, 2, 3)):
            raise AssistantError("输入框位置变化")
        return box

    def require_text_clipboard(self):
        if not self.desktop.clipboard_has_only_plain_text(allow_history=True):
            raise AssistantError("剪贴板有非纯文本内容，未覆盖。请先保留所需内容，再从记事本复制一小段纯文本，重新授权后再试")

    def draft(self, targets, prompt):
        self.run.step("输入并核对大圆草稿")
        d = self.desktop
        self.focus_proof(targets.editor, targets.placeholder)
        before = d.clipboard_stamp()
        self.require_text_clipboard()
        previous = d.clipboard_text()
        self.guard()
        if d.clipboard_stamp() != before:
            raise AssistantError("粘贴前剪贴板发生变化")
        d.write_draft_clipboard(prompt, before)
        owned = d.clipboard_stamp()
        try:
            if d.clipboard_text().replace("\r\n", "\n") != prompt.replace("\r\n", "\n") or d.clipboard_stamp() != owned:
                raise AssistantError("粘贴前提示词校验失败")
            self.key("v")
            time.sleep(.5)
            editor = self.current_editor(targets.editor)
            self.focus_proof(editor)
            if d.clipboard_stamp() != owned:
                raise AssistantError("输入期间剪贴板发生变化")
            # Only the independently verified focused editor may be selected.
            self.key("a")
            if d.clipboard_stamp() != owned:
                raise AssistantError("核对草稿前剪贴板发生变化")
            self.key("c")
            time.sleep(.25)
            self.guard()
            stamp = d.clipboard_stamp()
            value = d.clipboard_text().replace("\r\n", "\n")
            if stamp == owned or value != prompt.replace("\r\n", "\n") or stamp != d.clipboard_stamp():
                raise AssistantError("未读回与提示词完全一致的草稿，未提交")
            owned = stamp
            self.guard()
            d.input.press("right")
        finally:
            if d.clipboard_stamp() == owned:
                d.write_draft_clipboard(previous, owned, restore=True)
        self.run.trace.log(stage=self.run.stage, event="draft_verified")
        return editor, self.region(editor)

    def submit(self, verified, fingerprint):
        if self.submission_attempted:
            raise AssistantError("已尝试提交，禁止重复操作")
        editor, baseline = verified
        self.run.step("提交已核对的大圆请求")
        self.focus_proof(editor)
        if self.current_editor(editor) != editor:
            raise AssistantError("提交前编辑器发生变化")
        frame = self.region(editor)
        if frame.tobytes() != baseline.tobytes() and caret_change(
                np.asarray(baseline), np.asarray(frame)) is None:
            raise AssistantError("核对后的草稿画面已改变，未提交")
        self.guard()
        arrow = None
        if self.run.args.assistant_enter_sends:
            self.submission_attempted = True
            self.desktop.input.press("enter")
        else:
            # Require the enabled blue up-arrow in the verified editor toolbar.
            arrow = enabled_arrow(frame, editor)
            self.desktop.move_verified(self.window, arrow)
            self.guard()
            if enabled_arrow(self.region(editor), editor) != arrow:
                raise AssistantError("提交前箭头位置发生变化")
            self.desktop.verify_pointer(self.window, arrow)
            self.submission_attempted = True
            self.desktop.input.click(button="left", delay=0)
        if arrow:
            self.leave_button(arrow)
        self.run.trace.log(stage=self.run.stage, event="prompt_submitted", fingerprint=fingerprint)

    def leave_button(self, button):
        """End a verified click away from its tooltip. No input at the destination.

        A tooltip can appear immediately after mouse-up and persist until
        the pointer moves. Check foreground, identity, geometry and actual
        hit tests for both endpoints. Do not capture or read until guard()
        has separately verified that the entire window is unobstructed.
        """
        left, _, right, bottom = self.active_window().box
        center = (left + right) // 2
        self.desktop.verify_pointer(self.window, button)
        self.desktop.move_verified(self.window, (center-2, bottom-4, center+2, bottom-1))

    def scroll_marked_answer(self, frame, fingerprint, deadline=None):
        deadline = self.run.deadline if deadline is None else deadline
        if self.wheel_count >= 96 or time.monotonic() >= deadline:
            return False
        left, top, right, _ = frame["editor"]
        body = [(text, box) for text, box in frame["rows"] if
                left <= box[0] < box[2] <= right and box[3] < top]
        marker = fingerprint.casefold()
        anchors = [b for t, b in body if t in {marker, "采集标识：" + marker, "采集标识:" + marker}]
        if (len(anchors) != 1 or any(any(token in t for token in BUSY) or t == end_marker(fingerprint).casefold()
                                     for t, _ in body)):
            return False
        anchor = anchors[0]
        if not any(b[1] > anchor[3] for _, b in body):
            return False
        # Hover over the verified marker only. Never click for scroll focus.
        if self.region(anchor).tobytes() != frame["image"].crop(local(anchor, self.window)).tobytes():
            return False
        view = left, self.window.box[1] + frame["image"].height//12, right, top
        if not inside(anchor, view):
            return False
        previous = frame["image"].crop(local(view, self.window))
        self.desktop.move_verified(self.window, anchor)
        # The client limits the distance of one wheel event. Keep the
        # pointer stationary. Every additional notch requires pixel evidence
        # of continuous motion within this same answer. Never click for focus.
        reason = "limit"
        while self.wheel_count < 96 and time.monotonic() < deadline:
            self.guard()
            self.desktop.scroll_visual_answer(self.window, anchor)
            self.wheel_count += 1
            for pause in (.16, .26):
                time.sleep(pause)
                current = self.region(view)
                if copy_icons(current, (0, current.height, current.width, current.height)):
                    reason = "toolbar"
                    break
                shift = answer_shift(previous, current)
                if shift:
                    break
            if reason == "toolbar":
                break
            if not shift:
                reason = "stationary" if shift == 0 else "unconfirmed_motion"
                break
            previous = current
        self.leave_button(anchor)
        self.run.trace.log(stage=self.run.stage, event="scroll_stopped",
                           wheel_count=self.wheel_count, reason=reason)
        return True

    def receive(self, fingerprint, prompt):
        self.run.step("等待本次大圆回答并核对复制结果")
        start = time.monotonic()
        deadline = min(self.run.deadline-5, start+self.run.args.max_wait_seconds)
        previous, since, logged = None, start, False
        last_state = None
        scrolls = 0
        while time.monotonic() < deadline:
            frame = self.answer_frame(deadline)
            now = time.monotonic()
            if now >= deadline:
                break
            if not logged and now-start >= 180:
                self.run.trace.log(stage=self.run.stage, event="still_waiting", fingerprint=fingerprint)
                logged = True
            counts = {}
            action = answer_action(frame, fingerprint, self.window, counts) if frame else None
            if not frame and self.wait_reason:
                counts["missing"] = self.wait_reason
            state = "answer_verified" if action else "waiting_for_answer" if frame else "waiting_for_editor"
            if (state, counts) != last_state:
                self.run.trace.log(stage=self.run.stage, event=state, **counts)
                last_state = state, counts
            if (frame and not action and not counts.get("toolbar_count") and scrolls < 3
                    and now - start >= self.run.args.stable_seconds
                    and self.scroll_marked_answer(frame, fingerprint, deadline)):
                scrolls += 1
                self.run.trace.log(stage=self.run.stage, result_scroll=scrolls)
            if action != previous:
                previous, since = action, now
            elif action and now-since >= self.run.args.stable_seconds:
                fresh = self.answer_frame(deadline)
                if not fresh or answer_action(fresh, fingerprint, self.window) != action:
                    previous = None
                    continue
                if time.monotonic() >= deadline:
                    break
                stamp = self.desktop.clipboard_stamp()
                self.run.trace.log(stage=self.run.stage, event="copy_target_verified")
                self.click(fresh, action[0])
                self.leave_button(action[0])
                self.run.trace.log(stage=self.run.stage, event="copy_clicked")

                def read():
                    try:
                        self.guard()
                    except WindowOverlap:
                        # A confirmation toast may cover the window briefly.
                        # Do not read until clear. Never click Copy again.
                        return None
                    current = self.desktop.clipboard_stamp()
                    if current == stamp:
                        return None
                    text = self.desktop.clipboard_text()
                    if current != self.desktop.clipboard_stamp():
                        raise AssistantError("读取回答时剪贴板再次变化，未采用复制内容")
                    if prompt and text.strip() == prompt.strip():
                        raise AssistantError("复制内容与原请求相同，未采用")
                    return verified_visual_answer(text, fingerprint)

                result = self.run.wait(4, read)
                if result:
                    self.run.trace.log(stage=self.run.stage, fingerprint_match=True, characters=len(result))
                    return result
                raise AssistantError("已点击复制，未在无遮挡时确认剪贴板更新，未再次点击")
            time.sleep(min(self.run.args.poll_interval, max(0, deadline - time.monotonic())))
        raise AssistantPending(f"尚未确认带本次标识的回答和唯一复制操作。保留会话，勿重发。标识 {fingerprint}")

    def execute(self, mode, prompt, fingerprint):
        if self.run.args.resume_fingerprint:
            if mode != "collect":
                raise AssistantError("仅完整模式可续取")
            self.run.step("确认原大圆窗口，仅续取")
            if fingerprint != self.run.args.resume_fingerprint:
                raise AssistantError("续取标识不一致，未操作页面")
        else:
            if mode not in ("new", "draft", "collect"):
                raise AssistantError("未知的视觉操作模式")
            if mode != "new" and (not prompt.startswith(PROMPT_MARKER + fingerprint + "\n")
                                   or not prompt.split("\n", 1)[1].strip() or "\x00" in prompt):
                raise AssistantError("提示词为空或本次标识不匹配")
            if mode != "new":
                # Reject rich formats before opening any window. Recheck at paste time.
                self.run.step("预检剪贴板格式")
                self.require_text_clipboard()
            targets = self.start(mode)
            if mode == "new":
                return None
            editor = self.draft(targets, prompt)
            if mode == "draft":
                return None
        try:
            if self.run.args.resume_fingerprint:
                if getattr(self.run.args, "resume_activate", False):
                    # Never use open(): no shortcut, sidebar, new conversation or paste.
                    target = one((w for w in self.desktop.windows()
                                  if label(w.title) in self.desktop.assistant_titles), "已打开的原大圆窗口")
                    self.run.check_budget()
                    self.window = self.desktop.activate(target)
                else:
                    self.window = self.desktop.foreground()
                    if self.window is None:
                        raise AssistantError("续取需要原大圆窗口保持前台")
                self.guard()
                self.run.trace.log(stage=self.run.stage, event="resume_without_submit", fingerprint=fingerprint)
            else:
                self.submit(editor, fingerprint)
            return self.receive(fingerprint, prompt)
        except AssistantPending:
            raise
        except (Exception, KeyboardInterrupt) as exc:
            if not self.submission_attempted and not self.run.args.resume_fingerprint:
                raise
            # A driver may fail after dispatch. Treat an uncertain click like
            # a pending request, even if the normal submission log was never reached.
            reason = str(exc) if isinstance(exc, AssistantError) else type(exc).__name__
            raise AssistantPending(f"{reason}。保留会话，勿重发。标识 {fingerprint}") from exc


def enabled_arrow(frame, editor):
    """Require a single saturated blue square with a white up-arrow, never the idle pale icon."""
    import cv2
    from wecom_assistant_desktop import mac_send_icon_matches
    width, height = frame.size
    if (width, height) != (editor[2]-editor[0], editor[3]-editor[1]):
        raise AssistantError("输入框截图尺寸变化，草稿未提交")
    pixels = np.asarray(frame.convert("RGB"), dtype=np.int16)
    red, green, blue = pixels.transpose(2, 0, 1)
    mask = (red < 110) & (blue > 180) & (blue-green > 35) & (blue-red > 100)
    # Colored text fringes must not expand the button's bounding rectangle.
    stats = cv2.connectedComponentsWithStats(mask.astype("uint8"), connectivity=8)[2]
    matches = []
    for component in stats[1:]:
        x, y, w, h, area = map(int, component)
        if x <= width*.8 or y <= height*.5 or area < 40:
            continue
        if not (.8 <= w/h <= 1.25 and .02 <= w/width <= .12 and area >= .55*w*h):
            continue
        if mac_send_icon_matches(frame.crop((x, y, x+w, y+h))):
            matches.append((x, y, w, h))
    x, y, w, h = one(matches, "可用的发送箭头，草稿未提交")
    if width-x-w > w or height-y-h > h:
        raise AssistantError("箭头不在输入框右下角，草稿未提交")
    return x+editor[0], y+editor[1], x+w+editor[0], y+h+editor[1]
