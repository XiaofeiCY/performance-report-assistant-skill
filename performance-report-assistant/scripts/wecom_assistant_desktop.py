"""Native window, accessibility, input, and clipboard adapters for WeCom."""
from __future__ import annotations

import ctypes
import math
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wecom_assistant import (
    ASSISTANT_LABELS, NEW_CHAT, AssistantError, Control, Window, inside, label,
    foreground_target, same_window, unique, verified_foreground,
)


def text_values(*values: Any) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


def mac_screen_box(rect: Any, primary_top: float) -> tuple[int, int, int, int]:
    """Convert AppKit's bottom-left screen coordinates to AX's top-left coordinates."""
    x, y = rect.origin.x, rect.origin.y
    width, height = rect.size.width, rect.size.height
    return round(x), round(primary_top - y - height), round(x + width), round(primary_top - y)


def overlap_area(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> int:
    left, top, right, bottom = first
    other_left, other_top, other_right, other_bottom = second
    return max(0, min(right, other_right) - max(left, other_left)) * max(
        0, min(bottom, other_bottom) - max(top, other_top)
    )


VISUAL_IDENTITY_LABELS = frozenset({"智能助理", "智能助理大圆", "大圆"})
VISUAL_COMPOSER_LABELS = frozenset({"问问大圆", "输入你想总结"})
VISUAL_COMPOSER_PREFIXES = ("问问大圆", "输入")
VISUAL_CONFIDENCE = 0.75
# Hidden windows also appear in the Z chain. Bound work independently of
# cycle detection, and never accept a partially checked chain.
OCCLUSION_SCAN_LIMIT = 2048
VISIBLE_OVERLAP = "上方可见窗口矩形相交"
COMPOSER_BORDER = (230, 231, 232)


def confidence_value(value: Any) -> float | None:
    """Coerce an OCR confidence to a finite float in [0, 1]; None when unusable.

    RapidOCR 1.2.3 returns string confidences; comparing them with the float
    threshold raises TypeError. A value that cannot be trusted is never
    treated as a pass.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return None
    return number


def _longest_run(matched: Any) -> tuple[int, int]:
    """Start index and length of the longest run of truthy values."""
    best = best_start = current = current_start = 0
    for index, value in enumerate(matched):
        if value:
            current += 1
            if current > best:
                best, best_start = current, index - current + 1
        else:
            current = 0
    return best_start, best


def _border_mask(image: Any) -> Any:
    import numpy

    array = numpy.asarray(image.convert("RGB")).astype(int)
    return numpy.abs(array - numpy.array(COMPOSER_BORDER)).sum(axis=2) <= 12


def _edge_column(mask: Any, expected: int, top: int, bottom: int, side: str) -> int | None:
    """Border column near a horizontal border endpoint that covers the box
    height; prefers the outermost column ("left"/"right")."""
    matched = {}
    span = bottom - top - 3
    if span <= 0:
        return None
    for column in range(max(0, expected - 12), min(mask.shape[1], expected + 13)):
        covered = int(mask[top + 2:bottom - 2, column].sum())
        if covered / span >= 0.6:
            matched[column] = covered
    if not matched:
        return None
    return min(matched) if side == "left" else max(matched)


def visual_composer_boxes(image: Any, *, filled: bool = False) -> list[tuple[float, float, float, float]]:
    """Detect bordered white boxes in the bottom half of the capture.

    A box needs horizontal border rows spanning at least 35% of the capture
    width, matching vertical border edges, and a white interior. Relative
    bounds (fractions of the capture) are returned. Only a previously verified
    editor after paste can use the denser text layout.
    """
    import numpy

    mask = _border_mask(image)
    height, width = mask.shape
    if width < 60 or height < 60:
        return []
    minimum_run = width * 0.35
    hrows = []
    for y in range(height // 2, height):
        start, length = _longest_run(mask[y, width // 5:])
        if length >= minimum_run:
            hrows.append((y, start + width // 5, start + width // 5 + length - 1))
    array = numpy.asarray(image.convert("RGB")).astype(int)
    boxes = []
    for index, (top, start, end) in enumerate(hrows):
        for bottom, _, _ in hrows[index + 1:]:
            if bottom - top < height * 0.06:
                continue
            left = _edge_column(mask, start, top, bottom, "left")
            right = _edge_column(mask, end, top, bottom, "right")
            if left is None or right is None or right - left < width * 0.3:
                continue
            interior = array[top + 2:bottom - 2, left + 2:right - 2]
            if interior.size == 0:
                continue
            paper = numpy.abs(interior - 255).sum(axis=2) <= 12
            white = paper.mean()
            if white < 0.85:
                # A full Chinese prompt covers more pixels than a short test.
                # Keep the border, white side padding and inter-line gaps.
                if not filled or white < .60 or min(paper[:, :5].mean(), paper[:, -5:].mean()) < .95:
                    continue
                if (paper.mean(axis=1) >= .98).mean() < .15:
                    continue
            boxes.append((left / width, top / height, right / width, bottom / height))
    return boxes


def composer_tool_layout(image: Any, box: tuple[float, float, float, float]) -> bool:
    """Verify the observed tool layout around a composer box: a tool strip
    right above the top border, dark tool icons at the bottom-left inside,
    and one compact blue send square with a white glyph at the bottom-right.
    """
    import numpy

    array = numpy.asarray(image.convert("RGB")).astype(int)
    height, width = array.shape[:2]
    left, top = round(box[0] * width), round(box[1] * height)
    right, bottom = round(box[2] * width), round(box[3] * height)
    box_height, box_width = bottom - top, right - left
    if box_height < 8 or box_width < 8:
        return False
    inner = array[top + box_height // 2:bottom - 2, left + 3:right - 3]
    if inner.size == 0:
        return False
    middle = inner.shape[1] // 2
    left_half = inner[:, :middle]
    dark = (left_half.max(axis=2) <= 150) & (left_half.max(axis=2) - left_half.min(axis=2) <= 60)
    if int(dark.sum()) < 20:
        return False
    right_half = inner[:, middle:]
    blue = (right_half[..., 2] - right_half[..., 0] >= 75) & (right_half[..., 2] - right_half[..., 1] >= 35)
    blue_count = int(blue.sum())
    if blue_count < 40:
        return False
    ys, xs = numpy.where(blue)
    blob_width = int(xs.max() - xs.min()) + 1
    blob_height = int(ys.max() - ys.min()) + 1
    if not (box_width * 0.02 <= blob_width <= box_width * 0.12 and 0.5 <= blob_width / blob_height <= 1.8):
        return False
    if blue_count / (blob_width * blob_height) < 0.5:
        return False
    if ((xs.min() + xs.max()) / 2 < right_half.shape[1] * 0.6
            or (ys.min() + ys.max()) / 2 < inner.shape[0] * 0.45):
        return False
    glyph_x1 = left + 3 + middle + int(xs.min())
    glyph_y1 = top + box_height // 2 + int(ys.min())
    glyph = numpy.abs(array[glyph_y1:glyph_y1 + blob_height, glyph_x1:glyph_x1 + blob_width] - 255).sum(axis=2) <= 30
    return float(glyph.mean()) >= 0.02 and int(glyph.sum()) >= 10


def composer_placeholder_candidates(
        rows: list[tuple[str, tuple[int, int, int, int]]],
        box: tuple[int, int, int, int]) -> list[tuple[str, tuple[int, int, int, int]]]:
    """Placeholder-prefix OCR rows in the bottom half, outside the left
    navigation zone. Prefix matching alone never proves a composer — the
    caller must require an independent editor-structure match."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    return [
        (normalized, candidate) for normalized, candidate in rows
        if normalized.startswith(VISUAL_COMPOSER_PREFIXES)
        and candidate[1] >= top + height // 2 and candidate[0] >= left + width // 5
    ]


def visual_assistant_anchors(rows: list[tuple[str, tuple[int, int, int, int]]],
                             box: tuple[int, int, int, int]) -> tuple[int, int, int]:
    """Count OCR anchor candidates per region: assistant identity, new chat,
    composer-placeholder candidates.

    Geometry conventions mirror the native checks: identity in the top-left
    quarter, new chat in the left navigation fifth. A composer candidate is
    every exact placeholder label in the bottom half, outside the left
    navigation zone; conflicts are preserved and never filtered by row order.
    A candidate count alone cannot confirm an editable composer — the caller
    must add independent editor-structure evidence.
    """
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    identity = new_chat = composer = 0
    for normalized, candidate in rows:
        if not inside(candidate, box):
            continue
        if (normalized in VISUAL_IDENTITY_LABELS
                and candidate[0] < left + width // 4 and candidate[1] < top + height // 5):
            identity += 1
        elif normalized in NEW_CHAT and candidate[0] < left + width // 5:
            new_chat += 1
        elif (normalized in VISUAL_COMPOSER_LABELS
                and candidate[1] >= top + height // 2
                and candidate[0] >= left + width // 5):
            composer += 1
    return identity, new_chat, composer


def visual_anchor_relevant(normalized: str, candidate: tuple[int, int, int, int],
                           box: tuple[int, int, int, int]) -> bool:
    """Whether an OCR row would be counted by the visual anchor checks
    (identity, new chat, or a composer placeholder candidate). A row with an
    unusable confidence that could otherwise affect a uniqueness count must
    stop the verification instead of being silently dropped."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if not inside(candidate, box):
        return False
    if (normalized in VISUAL_IDENTITY_LABELS
            and candidate[0] < left + width // 4
            and candidate[1] < top + height // 5):
        return True
    if normalized in NEW_CHAT and candidate[0] < left + width // 5:
        return True
    return (normalized.startswith(VISUAL_COMPOSER_PREFIXES)
            and candidate[1] >= top + height // 2
            and candidate[0] >= left + width // 5)


def mac_send_icon_matches(image: Any) -> bool:
    """Recognize the blue, upward-arrow control within its current AX bounds."""
    pixels = image.convert("RGB").resize((30, 30))

    def blue(x: int, y: int) -> bool:
        red, green, blue_channel = pixels.getpixel((x, y))
        return blue_channel - red >= 75 and blue_channel - green >= 35

    def pale(left: int, top: int, right: int, bottom: int) -> bool:
        return any(pixels.getpixel((x, y))[0] >= 145 for x in range(left, right) for y in range(top, bottom))

    return (
        all(blue(x, y) for x, y in ((5, 15), (24, 15), (15, 7), (15, 23)))
        and pale(13, 8, 17, 12) and pale(12, 17, 18, 21)
        and pale(9, 12, 13, 16) and pale(17, 12, 21, 16)
    )


@dataclass(frozen=True, eq=False)
class MacWindowKey:
    pid: int
    native: Any
    equal: Any

    def __eq__(self, other: object) -> bool:
        return isinstance(other, MacWindowKey) and self.pid == other.pid and self.equal(self.native, other.native)


class Desktop:
    assistant_titles = frozenset({"智能助理", "智能助理大圆", "大圆"})

    def __init__(self) -> None:
        self.ocr = None

    def visual_assistant_page(self, window: Window) -> tuple[bool, str] | None:
        """Read-only OCR page verification; None means unsupported on this platform."""
        return None

    def require_foreground(self, expected: Window, checkpoint: str = "操作前复核") -> None:
        verified_foreground(expected, self.foreground(), checkpoint)

    def settled_window(self, original: Window) -> Window:
        previous = original.box
        stable_since = time.monotonic()
        deadline = stable_since + 1.6
        while time.monotonic() < deadline:
            current = self.foreground()
            if current is None or not same_window(original, current):
                raise AssistantError("放大窗口期间企微目标窗失去前台")
            now = time.monotonic()
            if current.box != previous:
                previous = current.box
                stable_since = now
            elif current.box != original.box and now - stable_since >= 0.25:
                return current
            time.sleep(0.1)
        current = self.foreground()
        if current is None or not same_window(original, current) or current.box != previous:
            raise AssistantError("窗口放大后未稳定在已验证的位置")
        if current.box != original.box and time.monotonic() - stable_since < 0.25:
            raise AssistantError("窗口放大后仍在改变尺寸")
        return current

    def main_window(self, windows: list[Window]) -> Window | None:
        candidates = [
            w for w in windows if any(
                c.role == "button" and c.named({"消息", "聊天"})
                and inside(c.box, w.box) and c.box[0] < w.box[0] + 100
                for c in self.controls(w)
            ) or label(w.title) in {"企业微信", "wecom"}
        ]
        if len(candidates) > 1:
            raise AssistantError("发现多个企微主窗口，无法确定操作对象")
        if candidates:
            return candidates[0]
        return None

    def _capture_region(self, box: tuple[int, int, int, int]) -> Any:
        from PIL import ImageGrab
        return ImageGrab.grab(bbox=box)

    def visual_entry(self, window: Window) -> Control | None:
        """Fallback for an inaccessible sidebar control. Scan only its visible crop.

        A sidebar label with an unusable confidence stops the fallback instead
        of silently hiding a possible name conflict."""
        self.require_foreground(window)
        try:
            from PIL import ImageGrab
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            return None

        self.prepare_screen_capture()
        left, top, right, bottom = window.box
        width = min(110, (right - left) // 8)
        height = bottom - top
        if width < 20 or height < 50:
            return None
        image = self._capture_region((left, top, left + width, bottom))
        scale_x = width / (image.width * 3)
        scale_y = height / (image.height * 3)
        if self.ocr is None:
            self.ocr = RapidOCR()
        import numpy

        self.require_foreground(window)
        enlarged = image.convert("RGB").resize((image.width * 3, image.height * 3))
        rows, _ = self.ocr(numpy.asarray(enlarged))
        self.require_foreground(window)
        candidates = {}
        unusable_label = False
        for points, text, confidence in rows or ():
            name = label(text)
            if name not in ASSISTANT_LABELS or name == "大圆":
                continue
            score = confidence_value(confidence)
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            box = (
                left + round(min(xs) * scale_x), top + round(min(ys) * scale_y),
                left + round(max(xs) * scale_x), top + round(max(ys) * scale_y),
            )
            if score is None:
                # A dropped label could hide a name conflict and yield a
                # pseudo-unique clickable target.
                if inside(box, (left, top, left + width, top + height)):
                    unusable_label = True
                continue
            if score < 0.75:
                continue
            if inside(box, (left, top, left + width, top + height)):
                candidates[box] = Control((), "button", (name,), "", box, None)
        if unusable_label:
            return None
        return unique(list(candidates.values()), "侧栏助理文字")


class MacDesktop(Desktop):
    bundle_id = "com.tencent.WeWorkMac"

    def __init__(self, shortcut: str | None):
        super().__init__()
        try:
            import AppKit
            import ApplicationServices
            import CoreFoundation
            import Quartz
            import objc
        except ImportError as exc:
            raise AssistantError("缺少 macOS 桌面依赖，请安装 requirements-wecom.txt") from exc
        self.appkit = AppKit
        self.ax = ApplicationServices
        self.q = Quartz
        self.cf = CoreFoundation
        self.objc = objc
        hiservices = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework/HIServices"
        )
        self.ax_value_get = hiservices.AXValueGetValue
        self.ax_value_get.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p)
        self.ax_value_get.restype = ctypes.c_bool
        self.ax_value_create = hiservices.AXValueCreate
        self.ax_value_create.argtypes = (ctypes.c_uint32, ctypes.c_void_p)
        self.ax_value_create.restype = ctypes.c_void_p
        self.ax_set_value = hiservices.AXUIElementSetAttributeValue
        self.ax_set_value.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self.ax_set_value.restype = ctypes.c_int32
        cf_library = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.cf_create_string = cf_library.CFStringCreateWithCString
        self.cf_create_string.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32)
        self.cf_create_string.restype = ctypes.c_void_p
        self.cf_release = cf_library.CFRelease
        self.cf_release.argtypes = (ctypes.c_void_p,)
        self.cf_release.restype = None
        self.shortcut_name = shortcut or "double-option"
        if self.shortcut_name not in {"double-option", "off"}:
            raise AssistantError("macOS 的助理快捷键支持 double-option 或 off")
        if not self.ax.AXIsProcessTrusted():
            raise AssistantError("当前运行进程缺少 macOS 辅助功能权限")
        self.workspace = AppKit.NSWorkspace.sharedWorkspace()
        registered = self.workspace.URLForApplicationWithBundleIdentifier_(self.bundle_id)
        if registered is None:
            raise AssistantError("找不到 macOS 已注册的企业微信客户端")
        self.bundle_path = Path(registered.path()).resolve()
        self.roots: dict[int, Any] = {}
        if not self.applications():
            raise AssistantError("请先打开已登录的企业微信 macOS 客户端")
        self.board = AppKit.NSPasteboard.generalPasteboard()

    def owns(self, app: Any) -> bool:
        if app is None or app.isTerminated() or app.bundleIdentifier() != self.bundle_id:
            return False
        url = app.bundleURL()
        return url is not None and Path(url.path()).resolve() == self.bundle_path

    def applications(self) -> list:
        apps = self.appkit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(self.bundle_id)
        return [app for app in apps if self.owns(app)]

    def root(self, pid: int) -> Any:
        if pid not in self.roots:
            root = self.ax.AXUIElementCreateApplication(pid)
            self.ax.AXUIElementSetMessagingTimeout(root, 0.7)
            self.roots[pid] = root
        return self.roots[pid]

    def attr(self, el: Any, name: str) -> Any:
        status, value = self.ax.AXUIElementCopyAttributeValue(el, name, None)
        return value if status == 0 else None

    def box(self, el: Any) -> tuple[int, int, int, int]:
        p = self.attr(el, "AXPosition")
        s = self.attr(el, "AXSize")
        if p is None or s is None:
            return (0, 0, 0, 0)
        point, size = CGPoint(), CGSize()
        if not self.ax_value_get(self.objc.pyobjc_id(p), 1, ctypes.byref(point)):
            return (0, 0, 0, 0)
        if not self.ax_value_get(self.objc.pyobjc_id(s), 2, ctypes.byref(size)):
            return (0, 0, 0, 0)
        return (round(point.x), round(point.y), round(point.x + size.width), round(point.y + size.height))

    def wrap(self, native: Any, pid: int) -> Window | None:
        if native is None or self.attr(native, "AXMinimized"):
            return None
        title = self.attr(native, "AXTitle") or ""
        rect = self.box(native)
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
        return Window(MacWindowKey(pid, native, self.cf.CFEqual), title, rect, native)

    def windows(self) -> list[Window]:
        windows = []
        for app in self.applications():
            pid = app.processIdentifier()
            for native in self.attr(self.root(pid), "AXWindows") or ():
                window = self.wrap(native, pid)
                if window is not None:
                    windows.append(window)
        return windows

    def foreground(self) -> Window | None:
        front = self.workspace.frontmostApplication()
        if not self.owns(front):
            return None
        pid = front.processIdentifier()
        return self.wrap(self.attr(self.root(pid), "AXFocusedWindow"), pid)

    def activate(self, window: Window) -> Window:
        front = self.foreground()
        if front is not None and same_window(window, front):
            return front
        app = self.appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(window.key.pid)
        if not self.owns(app):
            raise AssistantError("企微窗口原进程已退出或归属发生变化")
        app.activateWithOptions_(self.appkit.NSApplicationActivateIgnoringOtherApps)
        self.ax.AXUIElementPerformAction(window.native, "AXRaise")
        for _ in range(10):
            front = self.foreground()
            if front is not None and same_window(window, front):
                return front
            time.sleep(0.1)
        raise AssistantError("无法将指定的企微窗口置前")

    def set_geometry(self, window: Window, attribute: str, kind: int, value: Any) -> bool:
        pointer = self.ax_value_create(kind, ctypes.byref(value))
        if not pointer:
            return False
        try:
            name = self.cf_create_string(None, attribute.encode("utf-8"), self.cf.kCFStringEncodingUTF8)
            if not name:
                return False
            try:
                return self.ax_set_value(self.objc.pyobjc_id(window.native), name, pointer) == 0
            finally:
                self.cf_release(name)
        finally:
            self.cf_release(pointer)

    def enlarge(self, window: Window) -> Window:
        self.require_foreground(window)
        screens = list(self.appkit.NSScreen.screens())
        if not screens:
            return window
        primary = screens[0].frame()
        primary_top = primary.origin.y + primary.size.height
        screen = max(screens, key=lambda item: overlap_area(window.box, mac_screen_box(item.frame(), primary_top)))
        if overlap_area(window.box, mac_screen_box(screen.frame(), primary_top)) == 0:
            return window
        desired = mac_screen_box(screen.visibleFrame(), primary_top)
        left, top, right, bottom = desired
        before = window.box
        if (desired == before or right - left < before[2] - before[0]
                or bottom - top < before[3] - before[1]):
            return window
        for attribute in ("AXSize", "AXPosition"):
            error, writable = self.ax.AXUIElementIsAttributeSettable(window.native, attribute, None)
            if error != 0 or not writable:
                return window
        self.require_foreground(window)
        if not self.set_geometry(window, "AXSize", 2, CGSize(right - left, bottom - top)):
            return self.settled_window(window)
        current = self.foreground()
        if current is None or not same_window(current, window):
            raise AssistantError("调整尺寸后企微目标窗失去前台")
        self.set_geometry(current, "AXPosition", 1, CGPoint(left, top))
        return self.settled_window(window)

    def controls(self, window: Window) -> list[Control]:
        controls = []
        stack = [((), window.native, False)]
        visited = 0
        deadline = time.monotonic() + 4
        while stack and visited < 400 and time.monotonic() < deadline:
            path, el, in_message_row = stack.pop()
            visited += 1
            kind = self.attr(el, "AXRole")
            if kind in {
                "AXButton", "AXMenuButton", "AXRadioButton", "AXPopUpButton",
                "AXTextField", "AXTextArea", "AXStaticText", "AXHeading", "AXWebArea",
                "AXGroup", "AXLink",
            }:
                names = text_values(*(self.attr(el, prop) for prop in (
                    "AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXIdentifier",
                )))
                value = self.attr(el, "AXValue")
                status, actions = self.ax.AXUIElementCopyActionNames(el, None)
                clickable = status == 0 and "AXPress" in (actions or ())
                if kind in {"AXTextField", "AXTextArea"}:
                    if in_message_row:
                        role = "text"
                    elif any("搜索" in n for n in names) or self.attr(el, "AXSubrole") == "AXSearchField":
                        role = "search"
                    else:
                        role = "editor"
                elif kind in {"AXButton", "AXMenuButton", "AXRadioButton", "AXPopUpButton"} or clickable:
                    role = "button"
                else:
                    role = {"AXHeading": "heading", "AXWebArea": "document"}.get(kind, "text")
                if names or isinstance(value, str) or role == "editor" or (role == "button" and clickable):
                    bounds = self.box(el)
                    # Editors and action controls must have their own on-screen bounds.
                    if role not in {"editor", "button"} or inside(bounds, window.box):
                        enabled = self.attr(el, "AXEnabled")
                        controls.append(Control(
                            path, role, names, value if isinstance(value, str) else "", bounds, el,
                            enabled is None or bool(enabled),
                        ))
            if len(path) < 18:
                children = self.attr(el, "AXChildren") or ()
                child_in_row = in_message_row or kind == "AXRow"
                stack.extend((path + (i,), c, child_in_row) for i, c in reversed(list(enumerate(children))))
        return controls

    def prepare_screen_capture(self) -> None:
        if not self.q.CGPreflightScreenCaptureAccess():
            raise AssistantError("界面截图识别需要 macOS 屏幕录制权限")

    def anonymous_send(self, window: Window, editor: Control, controls: list[Control]) -> Control | None:
        from PIL import ImageGrab

        self.require_editor_focus(window, editor)
        _, _, edge, baseline = editor.box
        candidates = []
        for control in controls:
            x1, y1, x2, y2 = control.box
            width, height = x2 - x1, y2 - y1
            if (control.role == "button" and control.enabled and not control.names and control.native is not None
                    and control.path[:-1] == editor.path[:-2] and control.path != editor.path
                    and 0 < width <= height * 1.5 and 0 < height <= width * 1.5
                    and 0 <= edge - x2 <= width and 0 <= y1 - baseline <= height
                    and inside(control.box, window.box)):
                candidates.append(control)
        target = unique(candidates, "输入区右下角未命名按钮")
        if target is None:
            return None
        self.prepare_screen_capture()
        if not mac_send_icon_matches(ImageGrab.grab(bbox=target.box)):
            return None
        self.require_editor_focus(window, editor)
        return target

    def scroll_answer(self, window: Window, anchor: Control) -> bool:
        self.require_foreground(window)
        element = anchor.native
        for _ in range(min(len(anchor.path), 8)):
            element = self.attr(element, "AXParent")
            if element is None or self.attr(element, "AXRole") == "AXWindow":
                return False
            if self.attr(element, "AXRole") == "AXScrollArea":
                self.require_foreground(window)
                bar = self.attr(element, "AXVerticalScrollBar")
                if bar is not None:
                    position = self.attr(bar, "AXValue")
                    status, writable = self.ax.AXUIElementIsAttributeSettable(bar, "AXValue", None)
                    if status == 0 and writable and isinstance(position, (float, int)) and 0 <= position <= 1:
                        if position == 1:
                            return False
                        self.require_foreground(window)
                        if self.ax.AXUIElementSetAttributeValue(bar, "AXValue", 1.0) == 0:
                            return True
                        self.require_foreground(window)
                return self.ax.AXUIElementPerformAction(element, "AXScrollDownByPage") == 0
        return False

    def key(self, window: Window, code: int, flags: int = 0, modifier: bool = False) -> None:
        self.require_foreground(window)
        for down in (True, False):
            event = self.q.CGEventCreateKeyboardEvent(None, code, down)
            if event is None:
                raise AssistantError("无法创建 macOS 键盘事件")
            if modifier:
                self.q.CGEventSetType(event, self.q.kCGEventFlagsChanged)
            self.q.CGEventSetFlags(event, flags if down or not modifier else 0)
            self.q.CGEventPost(self.q.kCGHIDEventTap, event)

    def shortcut(self, window: Window) -> bool:
        if self.shortcut_name == "off":
            return False
        for _ in range(2):
            self.key(window, 58, self.q.kCGEventFlagMaskAlternate, modifier=True)
            time.sleep(0.075)
        return True

    def click(self, window: Window, control: Control) -> None:
        self.require_foreground(window)
        if control.native is not None:
            if self.ax.AXUIElementPerformAction(control.native, "AXPress") == 0:
                return
        left, top, right, bottom = control.box
        x, y = ((left + right) / 2, (top + bottom) / 2)
        layers = self.q.CGWindowListCopyWindowInfo(self.q.kCGWindowListOptionOnScreenOnly, 0)
        for layer in layers or ():
            bounds = layer.get("kCGWindowBounds", {})
            lx, ly = bounds.get("X", 0), bounds.get("Y", 0)
            if (layer.get("kCGWindowLayer") == 0
                    and lx <= x < lx + bounds.get("Width", 0)
                    and ly <= y < ly + bounds.get("Height", 0)):
                layer_box = (round(lx), round(ly), round(lx + bounds["Width"]), round(ly + bounds["Height"]))
                if layer.get("kCGWindowOwnerPID") == window.key.pid and layer_box == window.box:
                    break
                raise AssistantError("目标坐标处显示的是其他窗口")
        else:
            raise AssistantError("无法确认目标坐标处的窗口归属")
        self.require_foreground(window)
        for kind in (self.q.kCGEventLeftMouseDown, self.q.kCGEventLeftMouseUp):
            event = self.q.CGEventCreateMouseEvent(None, kind, (x, y), self.q.kCGMouseButtonLeft)
            if event is None:
                raise AssistantError("无法创建 macOS 鼠标事件")
            self.q.CGEventPost(self.q.kCGHIDEventTap, event)

    def focus(self, window: Window, editor: Control) -> None:
        self.require_foreground(window)
        if self.ax.AXUIElementSetAttributeValue(editor.native, "AXFocused", True) != 0:
            self.click(window, editor)

    def require_editor_focus(self, window: Window, editor: Control) -> None:
        self.require_foreground(window)
        focused = self.attr(self.root(window.key.pid), "AXFocusedUIElement")
        if focused is None or self.box(focused) != editor.box:
            raise AssistantError("焦点未落在已验证的助理输入区")

    def paste(self, window: Window, editor: Control, value: str) -> None:
        self.require_editor_focus(window, editor)
        previous = []
        for item in self.board.pasteboardItems() or ():
            representations = [(kind, item.dataForType_(kind)) for kind in item.types()]
            if any(data is None for _, data in representations):
                raise AssistantError("剪贴板含无法保留的数据，已停止粘贴")
            previous.append(representations)
        self.require_editor_focus(window, editor)
        self.board.clearContents()
        stamp = self.clipboard_stamp()
        try:
            if not self.board.setString_forType_(value, self.appkit.NSPasteboardTypeString):
                raise AssistantError("写入企微提示词到系统剪贴板失败")
            stamp = self.clipboard_stamp()
            self.require_editor_focus(window, editor)
            self.key(window, 9, self.q.kCGEventFlagMaskCommand)
            time.sleep(0.35)
        finally:
            if self.clipboard_stamp() == stamp:
                items = []
                for representations in previous:
                    item = self.appkit.NSPasteboardItem.alloc().init()
                    for kind, data in representations:
                        item.setData_forType_(data, kind)
                    items.append(item)
                self.board.clearContents()
                if items:
                    self.board.writeObjects_(items)

    def submit_focused(self, window: Window, editor: Control) -> None:
        self.require_editor_focus(window, editor)
        self.key(window, 36)

    def clipboard_stamp(self) -> int:
        return self.board.changeCount()

    def clipboard_text(self) -> str:
        return self.board.stringForType_(self.appkit.NSPasteboardTypeString) or ""


class WindowsDesktop(Desktop):
    assistant_titles = Desktop.assistant_titles | frozenset({"企业微信-智能助理"})

    def __init__(self, shortcut: str | None):
        super().__init__()
        try:
            import interception
            import pyperclip
            import uiautomation as auto
        except ImportError as exc:
            raise AssistantError("缺少 Windows 桌面依赖或 Interception 驱动模块") from exc
        self.shortcut_name = shortcut or "double-ctrl"
        if self.shortcut_name not in {"off", "double-ctrl", "shift-alt-d"}:
            raise AssistantError("Windows 的助理快捷键支持 off、double-ctrl 或 shift-alt-d")
        self.auto = auto
        if hasattr(auto, "SetGlobalSearchTimeout"):
            auto.SetGlobalSearchTimeout(0.8)
        self.input = interception
        self.clip = pyperclip
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        )
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user.GetAncestor.restype = wintypes.HWND
        self.user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user.GetWindow.restype = wintypes.HWND
        self.user.WindowFromPoint.argtypes = (wintypes.POINT,)
        self.user.WindowFromPoint.restype = wintypes.HWND
        self.user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        for name in ("SetForegroundWindow", "IsWindowVisible", "IsZoomed", "IsIconic"):
            getattr(self.user, name).argtypes = (wintypes.HWND,)
        self.user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user.OpenClipboard.argtypes = (wintypes.HWND,)
        self.user.EnumClipboardFormats.argtypes = (wintypes.UINT,)
        self.user.EnumClipboardFormats.restype = wintypes.UINT
        set_dpi = getattr(self.user, "SetThreadDpiAwarenessContext", None)
        if set_dpi is not None:
            set_dpi.argtypes = (ctypes.c_void_p,)
            set_dpi.restype = ctypes.c_void_p
            set_dpi(ctypes.c_void_p(-4))
        self.input.auto_capture_devices()

    def _window_owner(self, hwnd: int) -> tuple[int | None, str]:
        unknown = "无法核实窗口进程归属"
        pid = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None, unknown
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return None, unknown
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not self.kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) or not buf.value:
                return None, unknown
            if Path(buf.value).name.casefold() not in {"wxwork.exe", "wecom.exe"}:
                return None, "前台切换到非企微进程"
            return pid.value, ""
        finally:
            self.kernel.CloseHandle(handle)

    def _inspect_window(self, hwnd: int) -> tuple[Window | None, str]:
        """Classify a single observation without logging any window identifiers."""
        if not hwnd:
            return None, "没有前台窗口句柄"
        if not self.user.IsWindowVisible(hwnd):
            return None, "前台窗口不可见"
        pid, reason = self._window_owner(hwnd)
        if pid is None:
            return None, reason
        rect = wintypes.RECT()
        if not self.user.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None, "无法读取前台窗口边界"
        title = ctypes.create_unicode_buffer(256)
        self.user.GetWindowTextW(hwnd, title, len(title))
        return Window((hwnd, pid), title.value, (rect.left, rect.top, rect.right, rect.bottom), hwnd), ""

    def window(self, hwnd: int) -> Window | None:
        return self._inspect_window(hwnd)[0]

    def windows(self) -> list[Window]:
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd: int, _: int) -> bool:
            window = self.window(hwnd)
            if window:
                found.append(window)
            return True

        if not self.user.EnumWindows(visit, 0):
            raise AssistantError("无法枚举企微窗口，未确认唯一目标")
        return found

    def foreground(self) -> Window | None:
        return self.window(self.user.GetForegroundWindow())

    def wait_for_popup(self, main: Window, deadline: float) -> tuple[Window | None, int]:
        """Observe the main-to-Assistant handoff. Never focus, read UIA, capture or type here."""
        candidate = None
        stable_since = 0.
        empty_reads = 0
        while time.monotonic() < deadline:
            hwnd = self.user.GetForegroundWindow()
            current, reason = self._inspect_window(hwnd)
            now = time.monotonic()
            if current is None:
                # Only a raw NULL before a candidate appears is a possible activation gap.
                if hwnd or candidate is not None:
                    raise AssistantError(f"大圆唤起期间前台校验失败（{reason}）")
                empty_reads += 1
            elif same_window(current, main):
                if candidate is not None:
                    raise AssistantError("大圆出现后前台又切回企微主窗口")
                if current.box != main.box or label(current.title) != label(main.title):
                    raise AssistantError("大圆唤起期间企微主窗口标题或边界变化")
            else:
                if label(current.title) not in self.assistant_titles:
                    raise AssistantError("大圆唤起期间前台切换到其他企微窗口")
                if candidate is not None and (not same_window(candidate, current)
                                              or label(current.title) != label(candidate.title)):
                    raise AssistantError("唤起期间大圆候选窗口身份发生变化")
                if candidate is None or candidate.box != current.box:
                    candidate, stable_since = current, now
                left, top, right, bottom = current.box
                if now - stable_since >= .25 and left < right and top < bottom:
                    matches = [w for w in self.windows() if label(w.title) in self.assistant_titles]
                    if len(matches) != 1 or matches[0] != current:
                        raise AssistantError("未能确认唯一且稳定的大圆前台窗口")
                    if time.monotonic() >= deadline:
                        break
                    return current, empty_reads
            time.sleep(min(.08, max(0., deadline - time.monotonic())))

        if candidate is not None:
            raise AssistantError("等待大圆窗口边界稳定超时")
        if empty_reads:
            raise AssistantError("唤起时曾无前台窗口句柄，等待大圆置前超时")
        # Only a continuously unchanged main window can reach sidebar fallback.
        if any(label(w.title) in self.assistant_titles for w in self.windows()):
            raise AssistantError("检测到大圆窗口但未确认其置前，停止侧栏回退")
        if self.foreground() != main:
            raise AssistantError("回退前未能确认原企微主窗口")
        return None, 0

    def prepare_visual(self) -> None:
        """Load local OCR before activation so the first frame is not held during model setup."""
        from rapidocr_onnxruntime import RapidOCR

        if self.ocr is None:
            self.ocr = RapidOCR()

    def _settle_activation(self, target: Window) -> Window:
        """Wait out a possible restore animation before binding any controls or pixels."""
        stable_since = time.monotonic()
        until = min(stable_since + 1.6, getattr(self, "activation_deadline", float("inf")))
        while time.monotonic() < until:
            time.sleep(.08)
            current = foreground_target(target, self.foreground(), "置前稳定检查")
            if label(current.title) != label(target.title):
                raise AssistantError("置前期间企微目标窗口标题变化")
            now = time.monotonic()
            left, top, right, bottom = current.box
            if current.box != target.box:
                target, stable_since = current, now
            elif now - stable_since >= .25 and left < right and top < bottom:
                return current
        raise AssistantError("置前后企微窗口边界未稳定，未进行页面操作")

    def activate(self, window: Window) -> Window:
        current = self.foreground()
        if current is not None and same_window(window, current):
            return self._settle_activation(current)
        hwnd = window.native
        # Revalidate ownership after UIA enumeration, before requesting activation.
        target = self.window(hwnd)
        if target is None or not same_window(window, target) or label(target.title) != label(window.title):
            raise AssistantError("准备置前时企微目标窗口已变化")
        if self.user.IsIconic(hwnd):
            self.user.ShowWindow(hwnd, 9)  # SW_RESTORE
        requested = self.user.SetForegroundWindow(hwnd)
        # Windows can deny a background process a foreground switch. Allow a
        # supervised handoff only at entry. Never send input, take screenshots
        # or re-activate while waiting. A later loss of focus always aborts.
        start = time.monotonic()
        deadline = min(start + 15, getattr(self, "activation_deadline", float("inf")))
        name = "大圆" if label(target.title) in self.assistant_titles else "企微主"
        notified = False
        while time.monotonic() < deadline:
            current = self.foreground()
            if current is not None and same_window(window, current):
                return self._settle_activation(current)
            if not notified and time.monotonic() - start >= 1:
                print(f"企微：等待指定的{name}窗口置前。请切换到该窗口后停止操作。", flush=True)
                notified = True
            time.sleep(0.1)
        detail = "系统未接受置前请求" if not requested else "未取得指定窗口焦点"
        raise AssistantError(f"等待{name}窗口置前超时（{detail}），未操作页面")

    def enlarge(self, window: Window) -> Window:
        self.require_foreground(window)
        if self.user.IsZoomed(window.native):
            return window
        self.user.ShowWindow(window.native, 3)  # SW_MAXIMIZE
        return self.settled_window(window)

    @staticmethod
    def box(el: Any) -> tuple[int, int, int, int]:
        rect = el.BoundingRectangle
        return (rect.left, rect.top, rect.right, rect.bottom)

    def controls(self, window: Window) -> list[Control]:
        root = self.auto.ControlFromHandle(window.native)
        if root is None:
            return []
        controls = []
        stack = [((), root)]
        deadline = time.monotonic() + 4
        visited = 0
        while stack and visited < 400 and time.monotonic() < deadline:
            path, el = stack.pop()
            visited += 1
            try:
                if not el.IsOffscreen:
                    kind = el.ControlTypeName
                    names = text_values(el.Name, el.HelpText, el.AutomationId)
                    if kind == "EditControl":
                        role = "search" if any("搜索" in n for n in names) else "editor"
                    elif kind in {"ButtonControl", "MenuItemControl", "TabItemControl", "ListItemControl", "HyperlinkControl", "ComboBoxControl"}:
                        role = "button"
                    else:
                        role = {"DocumentControl": "document", "TitleBarControl": "heading"}.get(kind, "text")
                    value = ""
                    if role == "editor":
                        pattern = el.GetValuePattern()
                        if pattern is None or pattern.IsReadOnly:
                            role = "text"
                        else:
                            value = pattern.Value or ""
                    if names or value or role == "editor":
                        bounds = self.box(el)
                        if role not in {"editor", "button"} or inside(bounds, window.box):
                            controls.append(Control(path, role, names, value, bounds, el, bool(el.IsEnabled)))
                if len(path) < 18:
                    stack.extend((path + (i,), c) for i, c in reversed(list(enumerate(el.GetChildren()))))
            except Exception:
                # A destroyed UIA node is no longer a usable target.
                continue
        return controls

    def _display_regions(self) -> list[tuple[int, int, int, int]]:
        """Physical desktop coordinates in the same DPI context as GetWindowRect."""
        regions = []
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        @callback
        def visit(_monitor, _dc, rect, _data):
            bounds = rect.contents
            regions.append((bounds.left, bounds.top, bounds.right, bounds.bottom))
            return True

        if not self.user.EnumDisplayMonitors(None, None, visit, 0):
            raise AssistantError("无法核实显示器边界")
        return regions

    def _capture_region(self, box: tuple[int, int, int, int]) -> Any:
        from PIL import ImageGrab

        left, top, right, bottom = box
        # Subtract visible monitor rectangles. Virtual desktop bounds alone
        # include gaps between staggered monitors, which Pillow fills black.
        uncovered = [box]
        for x1, y1, x2, y2 in self._display_regions():
            remaining = []
            for a, b, c, d in uncovered:
                x, y, u, v = max(a, x1), max(b, y1), min(c, x2), min(d, y2)
                if x >= u or y >= v:
                    remaining.append((a, b, c, d))
                    continue
                for part in ((a, b, c, y), (a, v, c, d), (a, y, x, v), (u, y, c, v)):
                    if part[0] < part[2] and part[1] < part[3]:
                        remaining.append(part)
            uncovered = remaining
        if uncovered:
            raise AssistantError("截图区域超出可见显示范围或跨越显示器间隙")
        try:
            # Pillow subtracts the virtual desktop origin itself, including
            # negative offsets. Only the requested crop reaches the caller.
            image = ImageGrab.grab(bbox=box, all_screens=True)
        except (OSError, ValueError) as exc:
            raise AssistantError("Windows 区域截图失败") from exc
        if image.size != (right - left, bottom - top):
            raise AssistantError("截图尺寸与目标区域不一致")
        if image.getbbox() is None:
            raise AssistantError("目标区域截图全黑")
        return image

    def _occluded(self, window: Window) -> str | None:
        """Detect any visible window above the target in the z-order whose
        rectangle overlaps the target, including partial occlusion.

        GW_HWNDPREV walks toward the top of the z-order. An unreadable
        rectangle or a chain longer than the scan limit means safety cannot
        be confirmed and stops the verification.
        """
        left, top, right, bottom = window.box
        above = self.user.GetWindow(window.native, 3)  # GW_HWNDPREV: the next window above in the z-order
        seen = {window.native}
        while above:
            if above in seen:
                return "上方窗口遍历出现循环"
            if len(seen) > OCCLUSION_SCAN_LIMIT:
                return "上方窗口遍历达到上限"
            seen.add(above)
            if self.user.IsWindowVisible(above):
                rect = wintypes.RECT()
                if not self.user.GetWindowRect(above, ctypes.byref(rect)):
                    return "上方窗口矩形读取失败"
                if (rect.left < right and rect.right > left
                        and rect.top < bottom and rect.bottom > top):
                    return VISIBLE_OVERLAP
            above = self.user.GetWindow(above, 3)
        return None

    def _confirm_navigation_row(self, image, window, name, box) -> bool:
        """Re-read just one weak but exact label on the same frame, never a guessed point."""
        import numpy
        from PIL import ImageOps

        x, y = window.box[:2]
        a, b, c, d = box
        # Line detection on a dense answer may clip an antialiased edge.
        # Only an exact, single but weak re-read permits one wider margin.
        # Never retry conflicting text, invalid confidence or multiple rows.
        for padding in sorted({max(2, round((d-b)/n)) for n in (4, 3)}):
            region = a-x-padding, b-y-padding, c-x+padding, d-y+padding
            if not inside(region, (0, 0, image.width//5, image.height//3)):
                return False
            row = ImageOps.autocontrast(image.crop(region).convert("L")).convert("RGB")
            rows, _ = self.ocr(numpy.asarray(row.resize((row.width*3, row.height*3))))
            if not rows or len(rows) != 1:
                return False
            _, text, confidence = rows[0]
            value = confidence_value(confidence)
            if label(text) != name or value is None:
                return False
            if value >= VISUAL_CONFIDENCE:
                return True
        return False

    def visual_assistant_page(self, window: Window, *, evidence=None) -> tuple[bool, str] | None:
        """OCR page verification used only when UIA exposes no usable controls.

        Verifies in memory the assistant identity and new-chat anchors, then
        requires an independent composer structure: exactly one bordered white
        box in the bottom half with the observed tool layout (dark tools bottom-left, one blue send square bottom-right) and
        exactly one placeholder-prefix text row inside it. Text alone never
        confirms a composer; every missing piece fails safe. A candidate row
        with an unusable confidence that would affect an anchor uniqueness
        count stops the verification instead of being dropped. Nothing is
        saved and no clickable control is produced. Stops on focus loss,
        occlusion, or ambiguity.
        """
        try:
            self.prepare_visual()
        except ImportError:
            return False, "缺少视觉验证依赖"
        self.require_foreground(window, "大圆截图前")
        self.prepare_screen_capture()
        left, top, right, bottom = window.box
        width, height = right - left, bottom - top
        if width < 200 or height < 200:
            return False, "窗口尺寸不足，未执行视觉验证"
        obstruction = self._occluded(window)
        if obstruction:
            return False, f"截图前遮挡检查未通过（{obstruction}），未执行视觉验证"
        try:
            image = self._capture_region(window.box)
        except AssistantError as exc:
            return False, str(exc)
        self.require_foreground(window, "大圆截图后")
        import numpy

        enlarged = image.convert("RGB").resize((image.width * 3, image.height * 3))
        rows, _ = self.ocr(numpy.asarray(enlarged))
        self.require_foreground(window, "大圆 OCR 后")
        obstruction = self._occluded(window)
        if obstruction:
            return False, f"识别后遮挡检查未通过（{obstruction}），结果作废"
        scale_x = width / (image.width * 3)
        scale_y = height / (image.height * 3)
        candidates = []
        unusable_conflicts = []
        weak_navigation = []
        for points, text, confidence in rows or ():
            score = confidence_value(confidence)
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            candidate = (
                left + round(min(xs) * scale_x), top + round(min(ys) * scale_y),
                left + round(max(xs) * scale_x), top + round(max(ys) * scale_y),
            )
            if score is None:
                # A dropped candidate could hide a name conflict that the
                # anchor counts must preserve.
                if visual_anchor_relevant(label(text), candidate, (left, top, right, bottom)):
                    unusable_conflicts.append((label(text), candidate))
                continue
            if score < VISUAL_CONFIDENCE:
                if label(text) in NEW_CHAT and visual_anchor_relevant(label(text), candidate, window.box):
                    weak_navigation.append((label(text), candidate))
                continue
            candidates.append((label(text), candidate))
        identity, new_chat, composer = visual_assistant_anchors(
            candidates, (left, top, right, bottom))
        if weak_navigation and (new_chat or len(weak_navigation) > 1):
            return False, "新建会话存在多个候选，无法确认唯一目标"
        if identity == 1 and not new_chat and weak_navigation and not unusable_conflicts:
            row = weak_navigation[0]
            confirmed = self._confirm_navigation_row(image, window, *row)
            self.require_foreground(window, "导航行复核后")
            obstruction = self._occluded(window)
            if obstruction:
                return False, f"导航行复核后遮挡检查未通过（{obstruction}），结果作废"
            if confirmed:
                candidates.append(row)
                new_chat = 1
        counts = f"助理标识 {identity}、新建会话 {new_chat}、输入区 {composer}"
        if identity != 1 or new_chat != 1:
            return False, counts
        boxes = visual_composer_boxes(image)
        if not boxes:
            return False, counts + "；未发现输入框结构证据（边框与工具布局），按证据不足停止"
        if len(boxes) > 1:
            return False, counts + "；发现多个疑似输入框结构，按歧义停止"
        composer_box = boxes[0]
        box_abs = (
            left + round(composer_box[0] * width), top + round(composer_box[1] * height),
            left + round(composer_box[2] * width), top + round(composer_box[3] * height),
        )
        if not composer_tool_layout(image, composer_box):
            return False, counts + "；输入框结构不完整，缺少边框内工具布局证据，按证据不足停止"
        # Suggestions above the border may also start with "输入". They cannot
        # establish editor identity. A row straddling the border is ambiguous.
        if any(not name.startswith(VISUAL_COMPOSER_PREFIXES) or overlap_area(rect, box_abs)
               for name, rect in unusable_conflicts):
            return False, counts + "；发现置信度无效的相关候选文字，无法排除同名冲突，按歧义停止"
        placeholder_rows = [row for row in composer_placeholder_candidates(candidates, window.box)
                            if overlap_area(row[1], box_abs)]
        inside_rows = [row for row in placeholder_rows if inside(row[1], box_abs)]
        if len(placeholder_rows) != 1 or not inside_rows:
            if placeholder_rows:
                return False, counts + "；占位文字候选存在同名冲突，按歧义停止"
            return False, counts + "；输入框结构内缺少占位文字证据，按证据不足停止"
        placeholder_box = placeholder_rows[0][1]
        if placeholder_box[3] > box_abs[1] + (box_abs[3] - box_abs[1]) // 2:
            return False, counts + "；占位文字位置与输入框结构不一致，按证据不足停止"
        if evidence is not None:
            # Caller-owned, transient frame. Never put pixels or OCR rows in trace.
            evidence.update(image=image, rows=candidates, editor=box_abs, placeholder=placeholder_box)
        return True, counts + "；输入框结构（边框、工具布局）与占位文字交叉验证一致，视觉入口验证通过"

    def prepare_screen_capture(self) -> None:
        pass

    def scroll_answer(self, window: Window, anchor: Control) -> bool:
        self.require_foreground(window)
        element = anchor.native
        for _ in range(min(len(anchor.path), 8)):
            element = element.GetParentControl()
            if element is None or element.NativeWindowHandle == window.native:
                return False
            pattern = element.GetScrollPattern()
            if pattern is not None and pattern.VerticallyScrollable:
                if not 0 <= pattern.VerticalScrollPercent < 100:
                    return False
                self.require_foreground(window)
                scroll_to = getattr(pattern, "SetScrollPercent", None)
                if scroll_to is not None:
                    scroll_to(-1.0, 100.0)  # UIA_ScrollPatternNoScroll horizontally.
                else:
                    pattern.Scroll(2, 4)  # NoAmount horizontally, SmallIncrement vertically.
                return True
        return False

    def shortcut(self, window: Window) -> bool:
        self.require_foreground(window)
        if self.shortcut_name == "off":
            return False
        if self.shortcut_name == "double-ctrl":
            self.input.press("ctrl")
            time.sleep(0.075)
            self.require_foreground(window)
            self.input.press("ctrl")
        else:
            with self.input.hold_key("shift"), self.input.hold_key("alt"):
                self.require_foreground(window)
                self.input.press("d")
        return True

    def move_verified(self, window: Window, box: tuple[int, int, int, int]) -> None:
        self.require_foreground(window)
        if not inside(box, window.box):
            raise AssistantError("操作目标超出大圆窗口")
        left, top, right, bottom = box
        x, y = (left + right) // 2, (top + bottom) // 2
        hit = self.user.WindowFromPoint(wintypes.POINT(x, y))
        if self.user.GetAncestor(hit, 2) != window.native:
            raise AssistantError("目标坐标处显示的是其他窗口")
        # Win32 uses the same signed desktop coordinates as WindowFromPoint.
        if not self.user.SetCursorPos(x, y):
            raise AssistantError("无法将鼠标移至已验证目标")
        self.verify_pointer(window, box)

    def verify_pointer(self, window: Window, box: tuple[int, int, int, int]) -> None:
        self.require_foreground(window)
        pos = wintypes.POINT()
        if not self.user.GetCursorPos(ctypes.byref(pos)) or not (
                box[0] <= pos.x < box[2] and box[1] <= pos.y < box[3]):
            raise AssistantError("实际鼠标落点偏离目标，已取消点击")
        if self.user.GetAncestor(self.user.WindowFromPoint(pos), 2) != window.native:
            raise AssistantError("点击前目标坐标被其他窗口遮挡")

    def scroll_visual_answer(self, window: Window, anchor: tuple[int, int, int, int]) -> None:
        """One notch without clicking or moving off the verified wheel position."""
        if any(self.user.GetAsyncKeyState(key) & 0x8000 for key in
               (0x01, 0x02, 0x04, 0x10, 0x11, 0x12, 0x5B, 0x5C)):
            raise AssistantError("鼠标按键或修饰键仍按下，未滚动回答")
        self.verify_pointer(window, anchor)
        self.input.scroll("down")

    def click(self, window: Window, control: Control) -> None:
        self.move_verified(window, control.box)
        self.input.click(button="left")

    def focus(self, window: Window, editor: Control) -> None:
        self.click(window, editor)

    def require_editor_focus(self, window: Window, editor: Control) -> None:
        self.require_foreground(window)
        focused = self.auto.GetFocusedControl()
        if focused is None or self.box(focused) != editor.box:
            raise AssistantError("焦点未落在已验证的助理输入区")

    def clipboard_has_only_plain_text(self, *, allow_history=False) -> bool:
        history = self.user.RegisterClipboardFormatW("CanIncludeInClipboardHistory") if allow_history else 0
        if allow_history:
            self._history_format = None
        if not self.user.OpenClipboard(None):
            raise AssistantError("剪贴板暂不可读")
        try:
            fmt = 0
            has_unicode = False
            while True:
                ctypes.set_last_error(0)
                fmt = self.user.EnumClipboardFormats(fmt)
                if not fmt:
                    if ctypes.get_last_error():
                        raise AssistantError("剪贴板格式枚举失败")
                    break
                if fmt == history:
                    self._history_format = history
                elif fmt not in {1, 7, 13, 16}:  # ANSI, OEM, Unicode, locale
                    return False
                has_unicode |= fmt == 13
            if allow_history and self._history_format:
                if not has_unicode:
                    return False
                import win32clipboard
                data = win32clipboard.GetClipboardData(history)
                if not isinstance(data, bytes) or len(data) < 4 or int.from_bytes(data[:4], "little") not in (0, 1):
                    return False
                self._history_value = data[:4]
            return True
        finally:
            self.user.CloseClipboard()

    def write_draft_clipboard(self, value: str, expected_stamp: int, *, restore=False):
        if not self._history_format:
            if self.clipboard_stamp() != expected_stamp:
                raise AssistantError("剪贴板已变化，未覆盖")
            self.clip.copy(value)
            return
        import win32clipboard as cb
        import win32gui
        # Use a message-only owner. Set the history policy in the same lock
        # as the text, before publishing the clipboard to other processes.
        owner = win32gui.CreateWindow("STATIC", "", 0, 0, 0, 0, 0, -3, 0, 0, None)
        try:
            cb.OpenClipboard(owner)
            try:
                if self.clipboard_stamp() != expected_stamp:
                    raise AssistantError("剪贴板已变化，未覆盖")
                cb.EmptyClipboard()
                cb.SetClipboardData(self._history_format, self._history_value if restore else bytes(4))
                cb.SetClipboardText(value, 13)
            finally:
                cb.CloseClipboard()
        finally:
            win32gui.DestroyWindow(owner)

    def paste(self, window: Window, editor: Control, value: str) -> None:
        self.require_editor_focus(window, editor)
        # Write directly where the application exposes a writable standard control.
        try:
            editor.native.GetValuePattern().SetValue(value)
        except Exception:
            # The legacy client may expose the input but require normal paste.
            self.require_editor_focus(window, editor)
            stamp_before = self.clipboard_stamp()
            if not self.clipboard_has_only_plain_text():
                raise AssistantError("剪贴板含无法保留的非纯文本格式，已停止粘贴")
            previous = self.clipboard_text()
            if self.clipboard_stamp() != stamp_before:
                raise AssistantError("准备粘贴时剪贴板已被其他应用修改")
            self.clip.copy(value)
            stamp = self.clipboard_stamp()
            try:
                self.require_editor_focus(window, editor)
                with self.input.hold_key("ctrl"):
                    self.input.press("v")
                time.sleep(0.35)
            finally:
                if self.clipboard_stamp() == stamp:
                    self.clip.copy(previous)

    def submit_focused(self, window: Window, editor: Control) -> None:
        self.require_editor_focus(window, editor)
        self.input.press("enter")

    def clipboard_stamp(self) -> int:
        return self.user.GetClipboardSequenceNumber()

    def clipboard_text(self) -> str:
        return self.clip.paste()
