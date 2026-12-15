"""Opt-in supervised Windows Assistant interactions. No captured pixels or text are logged."""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from wecom_assistant import (
    AssistantError, AssistantPending, BUSY, COPY, INTERACTIVE_ROLES, NEW_CHAT,
    PROMPT_MARKER, inside, label, marked_result, new_chat_controls, same_window,
)
from wecom_assistant_desktop import overlap_area, visual_composer_boxes


@dataclass(frozen=True)
class Targets:
    new: tuple
    editor: tuple
    placeholder: tuple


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


def verify_empty_interior(image, editor, placeholder):
    """Inspect only the writing area. A placeholder may have a blinking caret."""
    x, y, right, bottom = editor
    height = bottom-y
    inset = max(3, height//14)
    area = (x+inset, y+inset, right-inset, y+height*3//5)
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
    verify_empty_interior(frame["image"], local(editor, window), local(placeholder, window))
    if require_blank:
        # The upper conversation area must be empty. Suggested questions near
        # the bottom of a fresh conversation are not part of this band.
        band = (editor[0], y + (bottom-y)//12, editor[2], y + (editor[1]-y)*2//3)
        pixels = np.asarray(frame["image"].crop(local(band, window)), dtype=np.int16)
        if (not pixels.size or np.any(np.ptp(pixels, axis=(0, 1)) > 24)
                or any(inside(box, band) or (name in BUSY | COPY and box[0] >= editor[0])
                       for name, box in rows)):
            raise AssistantError("新建后仍有历史内容或生成状态，未输入")
    return Targets(new, editor, placeholder)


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
    band = max(0, top - image.height // 3)
    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)[band:top, left:right]
    r, g, b = pixels.transpose(2, 0, 1)
    mask = ((r >= 130) & (r < 210) & (b-r >= 3) & (b-r < 22) & (r <= g) & (g <= b))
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


def end_marker(fingerprint):
    return "END-" + fingerprint


def answer_action(frame, fingerprint, window):
    """Require the current response marker and a unique, complete copy toolbar."""
    left, top, right, _ = frame["editor"]
    body = [(text, box) for text, box in frame["rows"]
            if left <= box[0] < box[2] <= right and box[3] < top]
    if any(any(token in text for token in BUSY) for text, _ in body):
        return None
    icons = copy_icons(frame["image"], local(frame["editor"], window))
    if len(icons) != 1:
        return None
    x, y = window.box[:2]
    a, b, c, d = icons[0]
    box = a+x, b+y, c+x, d+y
    # A long answer may have scrolled the first line out of view. Require
    # the per-request footer immediately above this row, not a sidebar match.
    markers = [rect for text, rect in body if text == end_marker(fingerprint).casefold()]
    if len(markers) != 1 or not 0 < box[1]-markers[0][3] < 7*(d-b):
        return None
    if any(markers[0][3] < rect[1] < box[1] - (d-b) for _, rect in body):
        return None
    return box, tuple(body)


class VisualCollection:
    def __init__(self, run):
        self.run = run
        self.desktop = run.desktop
        self.window = None

    def guard(self):
        self.run.check_budget()
        current = self.desktop.foreground()
        if (current is None or not same_window(current, self.window)
                or current.box != self.window.box or label(current.title) not in self.desktop.assistant_titles):
            raise AssistantError("大圆窗口身份、位置或焦点改变")
        obstruction = self.desktop._occluded(current)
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
        self.guard()
        controls = self.run.fresh(self.window)
        if new_chat_controls(self.window, controls) or any(c.role in INTERACTIVE_ROLES for c in controls):
            raise AssistantError("页面出现原生交互目标，停止视觉操作")
        frame = {}
        ok, reason = self.desktop.visual_assistant_page(self.window, evidence=frame)
        self.guard()
        if not ok:
            if waiting and reason.startswith("助理标识 1、新建会话 1、") and any(
                cause in reason for cause in ("缺少边框内工具布局", "缺少占位文字证据", "未发现输入框结构")
            ):
                # While generating, the arrow may be replaced by a Stop icon.
                # Never allow a click or scroll on an incompletely verified page.
                return None
            raise AssistantError(reason)
        return frame

    def click(self, frame, box):
        # Compare the live target pixels to the pixels behind the OCR decision.
        original = frame["image"].crop(local(box, self.window))
        if self.region(box).tobytes() != original.tobytes():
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
        if first != empty_targets(frame, self.window, False):
            raise AssistantError("新建前入口发生变化")
        self.click(frame, first.new)
        time.sleep(.5)
        frame = self.page()
        targets = empty_targets(frame, self.window, True)
        if not same_label(targets.new, first.new):
            raise AssistantError("新建后导航目标已变化")
        self.run.trace.log(stage=self.run.stage, event="blank_editor_verified")
        if mode == "new":
            return None
        latest = self.page()
        if empty_targets(latest, self.window, True) != targets:
            raise AssistantError("聚焦前空白输入框已变化")
        self.click(latest, targets.placeholder)
        return targets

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
        a, b, c, d = one(visual_composer_boxes(image), "输入框边界")
        box = (x+round(a*width), y+round(b*height), x+round(c*width), y+round(d*height))
        if any(abs(box[i]-previous[i]) > 3 for i in (0, 2, 3)):
            raise AssistantError("输入框位置变化")
        return box

    def draft(self, targets, prompt):
        self.run.step("输入并核对大圆草稿")
        d = self.desktop
        self.focus_proof(targets.editor, targets.placeholder)
        before = d.clipboard_stamp()
        if not d.clipboard_has_only_plain_text(allow_history=True):
            raise AssistantError("剪贴板有非纯文本内容，未覆盖")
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
        if self.run.args.assistant_enter_sends:
            self.desktop.input.press("enter")
        else:
            # Require the enabled blue up-arrow in the verified editor toolbar.
            box = enabled_arrow(frame, editor)
            self.desktop.move_verified(self.window, box)
            self.guard()
            if enabled_arrow(self.region(editor), editor) != box:
                raise AssistantError("提交前箭头位置发生变化")
            self.desktop.verify_pointer(self.window, box)
            self.desktop.input.click(button="left", delay=0)
        self.run.trace.log(stage=self.run.stage, event="prompt_submitted", fingerprint=fingerprint)

    def scroll_marked_answer(self, frame, fingerprint):
        left, top, right, _ = frame["editor"]
        body = [(text, box) for text, box in frame["rows"] if
                left <= box[0] < box[2] <= right and box[3] < top]
        marker = fingerprint.casefold()
        anchors = [b for t, b in body if t in {marker, "采集标识：" + marker, "采集标识:" + marker}]
        if (len(anchors) != 1 or any(t in BUSY or t == end_marker(fingerprint).casefold()
                                     for t, _ in body)):
            return False
        anchor = anchors[0]
        if not any(b[1] > anchor[3] for _, b in body):
            return False
        # Hover over the verified marker only. Never click for scroll focus.
        if self.region(anchor).tobytes() != frame["image"].crop(local(anchor, self.window)).tobytes():
            return False
        self.desktop.move_verified(self.window, anchor)
        self.guard()
        self.desktop.verify_pointer(self.window, anchor)
        self.desktop.input.scroll("down")
        return True

    def receive(self, fingerprint, prompt):
        self.run.step("等待本次大圆回答并核对复制结果")
        start = time.monotonic()
        deadline = min(self.run.deadline-5, start+self.run.args.max_wait_seconds)
        previous, since, logged = None, start, False
        last_state = None
        scrolls = 0
        while time.monotonic() < deadline:
            self.guard()
            frame = self.page(waiting=True)
            now = time.monotonic()
            if now >= deadline:
                break
            if not logged and now-start >= 180:
                self.run.trace.log(stage=self.run.stage, event="still_waiting", fingerprint=fingerprint)
                logged = True
            action = answer_action(frame, fingerprint, self.window) if frame else None
            state = "answer_verified" if action else "waiting_for_answer" if frame else "waiting_for_editor"
            if state != last_state:
                self.run.trace.log(stage=self.run.stage, event=state)
                last_state = state
            if (frame and not action and scrolls < 3 and now - start >= self.run.args.stable_seconds
                    and self.scroll_marked_answer(frame, fingerprint)):
                scrolls += 1
                self.run.trace.log(stage=self.run.stage, result_scroll=scrolls)
            if action != previous:
                previous, since = action, now
            elif action and now-since >= self.run.args.stable_seconds:
                fresh = self.page()
                if answer_action(fresh, fingerprint, self.window) != action:
                    previous = None
                    continue
                if time.monotonic() >= deadline:
                    break
                stamp = self.desktop.clipboard_stamp()
                self.click(fresh, action[0])

                def read():
                    self.guard()
                    current = self.desktop.clipboard_stamp()
                    if current == stamp:
                        return None
                    text = self.desktop.clipboard_text()
                    if (current != self.desktop.clipboard_stamp() or not marked_result(text, fingerprint)
                            or text.strip() == prompt.strip()):
                        raise AssistantError("复制内容未通过本次精确标识校验")
                    lines = text.strip().splitlines()
                    if lines[-1].strip() != end_marker(fingerprint) or not any(t.strip() for t in lines[1:-1]):
                        raise AssistantError("回答结尾标识不一致或缺少正文")
                    return "\n".join(lines[:-1]).rstrip()

                result = self.run.wait(4, read)
                if result:
                    self.run.trace.log(stage=self.run.stage, fingerprint_match=True, characters=len(result))
                    return result
                break
            time.sleep(min(self.run.args.poll_interval, max(0, deadline - time.monotonic())))
        raise AssistantPending(f"尚未确认带本次标识的回答和唯一复制操作。保留会话，勿重发。标识 {fingerprint}")

    def execute(self, mode, prompt, fingerprint):
        if self.run.args.resume_fingerprint:
            if mode != "collect":
                raise AssistantError("仅完整模式可续取")
            self.window = self.desktop.foreground()
            if self.window is None:
                raise AssistantError("续取需要原大圆窗口保持前台")
            self.guard()
            self.run.trace.log(stage=self.run.stage, event="resume_without_submit", fingerprint=fingerprint)
        else:
            if mode not in ("new", "draft", "collect"):
                raise AssistantError("未知的视觉操作模式")
            if mode != "new" and (not prompt.startswith(PROMPT_MARKER + fingerprint + "\n")
                                   or not prompt.split("\n", 1)[1].strip() or "\x00" in prompt):
                raise AssistantError("提示词为空或本次标识不匹配")
            targets = self.start(mode)
            if mode == "new":
                return None
            editor = self.draft(targets, prompt)
            if mode == "draft":
                return None
            self.submit(editor, fingerprint)
        try:
            return self.receive(fingerprint, prompt)
        except AssistantPending:
            raise
        except AssistantError as exc:
            raise AssistantPending(f"{exc}。保留会话，勿重发。标识 {fingerprint}") from exc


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
