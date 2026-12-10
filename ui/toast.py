"""Launcher toasts and the per-window notification history."""
import asyncio
from dataclasses import dataclass
import logging
import threading
import time
import weakref

import flet as ft

from cubeon import dialogs as cubeon_dialogs
from cubeon import motion, thread_safe_ui
from cubeon.theme import (
    ACCENT, DANGER, FONT_BODY, GLASS_RIM, RADIUS, RADIUS_LG, SURFACE_HI,
    SURFACE_MAX, TEXT, TEXT_DIM, WARNING, ROW_HOVER, hover_hint,
)

log = logging.getLogger(__name__)

TOAST_W = 344
TOP_OFFSET = 64
RIGHT_OFFSET = 18
MAX_VISIBLE = 4
HISTORY_SIZE = 3
SLIDE_MS = 180
ENTER = ft.Offset(.035, 0)
REST = ft.Offset(0, 0)
_HISTORY_ENTER = {
    "top": ft.Offset(0, -.045), "bottom": ft.Offset(0, .045),
    "left": ft.Offset(-.025, 0), "right": ft.Offset(.025, 0),
}

_ERROR_WORDS = ("failed", "couldn't", "could not", "can't", "cannot", "error",
                "rejected", "isn't available", "no matching", "unavailable",
                "not found", "crash")
_OK_WORDS = ("fixed", "installed", "ready", "saved", "done", "connected",
             "copied", "restored", "no problems")
_KIND_STYLE = {
    "error": (DANGER, ft.Icons.ERROR_OUTLINE_ROUNDED),
    "ok": (ACCENT, ft.Icons.CHECK_CIRCLE_OUTLINE_ROUNDED),
    "warning": (WARNING, ft.Icons.WARNING_AMBER_ROUNDED),
    "info": (TEXT_DIM, ft.Icons.INFO_OUTLINE_ROUNDED),
}

_hosts = weakref.WeakValueDictionary()
_history = {}  # page identity -> session history
_active = {}   # (page identity, text) -> dismissal Event
_keyed = {}    # (page identity, replace_key) -> visible popup


def _kind(text):
    low = text.lower()
    if any(word in low for word in _ERROR_WORDS):
        return "error"
    if any(word in low for word in _OK_WORDS):
        return "ok"
    return "info"


@dataclass(eq=False)
class _Notice:
    key: str | None
    text: str = ""
    title: str | None = None
    kind: str = "info"
    busy: bool = False
    progress: float | None = None
    popup_hidden: bool = False


class _NoticeRow:
    def __init__(self, close=None):
        self.icon = ft.Container(
            ft.Icon(ft.Icons.INFO_OUTLINE_ROUNDED, size=17),
            width=19, height=20, alignment=ft.Alignment.CENTER,
        )
        self.heading = ft.Text(
            size=13, color=TEXT, font_family=FONT_BODY, weight=ft.FontWeight.W_600,
            expand=True, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.detail = ft.Text(
            size=12, color=TEXT_DIM, font_family=FONT_BODY,
            max_lines=3, overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.percent = ft.Text(size=12, color=TEXT_DIM, font_family=FONT_BODY, visible=False)
        self.bar = ft.ProgressBar(bar_height=3, color=ACCENT, bgcolor=SURFACE_MAX,
                                  border_radius=RADIUS)
        self.body = ft.Column([
            ft.Row([self.heading, self.percent], spacing=8,
                   vertical_alignment=ft.CrossAxisAlignment.START), self.detail, self.bar,
        ], expand=True, spacing=5, tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        items = [self.icon, self.body]
        if close is not None:
            items.append(ft.IconButton(
                icon=ft.Icons.CLOSE_ROUNDED, icon_size=15, icon_color=TEXT_DIM,
                width=26, height=26, padding=0,
                size_constraints=ft.BoxConstraints(min_width=26, min_height=26),
                on_click=close, tooltip=hover_hint("Dismiss notification"), data="toast-close",
            ))
        self.row = ft.Row(items, spacing=9, vertical_alignment=ft.CrossAxisAlignment.START)

    def apply(self, notice):
        self.icon.content.color, self.icon.content.icon = _KIND_STYLE[notice.kind]
        self.heading.value = notice.title or notice.text
        self.detail.value = notice.text
        self.detail.visible = bool(notice.title and notice.title != notice.text)
        self.bar.visible = notice.busy
        self.set_progress(notice.progress if notice.busy else None, repaint=False)

    def set_progress(self, value, *, repaint=True):
        percent = "" if value is None else f"{int(value * 100)}%"
        if (self.bar.value, self.percent.value) == (value, percent):
            return
        self.bar.value = value
        self.percent.value = percent
        self.percent.visible = value is not None
        if repaint:
            thread_safe_ui.refresh(self.bar)
            thread_safe_ui.refresh(self.percent)


class _History:
    def __init__(self, page):
        self.page_id = id(page)
        self.page = weakref.proxy(page)
        self.records = []
        self.rows = {}
        self.open = False
        self._opening = None
        self.listing = ft.Column([], tight=True, spacing=0)
        close = ft.IconButton(
            ft.Icons.CLOSE_ROUNDED, icon_size=16, icon_color=TEXT_DIM, width=30, height=30,
            size_constraints=ft.BoxConstraints(min_width=30, min_height=30),
            tooltip=hover_hint("Close notifications"),
            on_click=lambda e: self.set_open(False),
        )
        self.panel = ft.Container(
            ft.Column([
                ft.Container(
                    ft.Row([
                        ft.Text("Notifications", size=14, color=TEXT, font_family=FONT_BODY,
                                weight=ft.FontWeight.W_600, expand=True),
                        close,
                    ], spacing=8),
                    padding=ft.Padding(15, 5, 7, 5),
                ),
                self.listing,
            ], tight=True, spacing=0),
            width=TOAST_W, padding=ft.Padding.only(bottom=3), data="notification-history",
            bgcolor=SURFACE_HI, border=ft.Border.all(1, GLASS_RIM), border_radius=RADIUS_LG,
            animate_offset=motion.BASE, animate_opacity=motion.BASE,
        )
        outside = ft.Container(
            bgcolor=ft.Colors.TRANSPARENT, left=0, right=0, top=0, bottom=0,
            on_click=lambda e: self.set_open(False),
        )
        self.layer = ft.Stack(
            [outside, self.panel], left=0, right=0, top=0, bottom=0,
            data="notification-overlay",
        )
        self.place("top")
        self.empty = ft.Container(
            ft.Text("No notifications yet", size=13, color=TEXT_DIM, font_family=FONT_BODY),
            padding=ft.Padding(14, 8, 14, 12),
        )
        self.listing.controls = [self.empty]

    def find(self, key):
        return next((notice for notice in self.records if notice.key == key), None)

    def remember(self, notice):
        if notice in self.records:
            if self.open:
                tile = self.rows[notice]
                tile._notice_row.apply(notice)
                thread_safe_ui.refresh(tile)
            return
        self.records.insert(0, notice)
        if len(self.records) > HISTORY_SIZE:
            # An ongoing install takes one slot until it finishes.
            oldest = next((item for item in reversed(self.records) if not item.busy),
                          self.records[-1])
            self.records.remove(oldest)
        self.sync()

    def sync(self):
        rows = {}
        listing = []
        for notice in sorted(self.records, key=lambda notice: not notice.busy):
            tile = self.rows.get(notice)
            if tile is None:
                row = _NoticeRow()
                tile = ft.Container(row.row, padding=ft.Padding(14, 11, 14, 11),
                                    border=ft.Border(top=ft.BorderSide(1, GLASS_RIM)))
                tile._notice_row = row
            tile._notice_row.apply(notice)
            rows[notice] = tile
            listing.append(tile)
        self.rows = rows
        self.listing.controls = listing or [self.empty]
        thread_safe_ui.refresh(self.listing)

    def place(self, edge, *, rtl=False):
        self.enter_offset = _HISTORY_ENTER.get(edge, _HISTORY_ENTER["top"])
        if edge in ("left", "right"):
            self.panel.top, self.panel.bottom = None, 12
            self.panel.left = 64 if edge == "left" else None
            self.panel.right = 64 if edge == "right" else None
        else:
            self.panel.top = 50 if edge == "top" else None
            self.panel.bottom = 50 if edge == "bottom" else None
            self.panel.left, self.panel.right = (12, None) if rtl else (None, 12)
        self.panel.width = min(TOAST_W, max(180, (getattr(self.page, "width", None) or TOAST_W + 24)
                                                 - (76 if edge in ("left", "right") else 24)))
        if self.open:
            thread_safe_ui.refresh(self.panel)

    async def _reveal(self, opening):
        # Let Flet mount the start pose before sending the animation target.
        await asyncio.sleep(.04)
        with thread_safe_ui.TREE_LOCK:
            if self._opening is not opening or _history.get(self.page_id) is not self:
                return
            self._opening = None
            self.panel.offset = REST
            self.panel.opacity = 1
            self.panel.ignore_interactions = False
            thread_safe_ui.refresh(self.panel)

    def set_open(self, opened):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if self.open == opened:
                return False
            self.open = opened
            host = _hosts.get(self.page_id)
            if host is not None:
                host.visible = not opened
            if opened:
                self._opening = object()
                self.panel.offset = self.enter_offset if motion.transforms() else REST
                self.panel.opacity = 0
                self.panel.ignore_interactions = True
                self.sync()
                self.page.overlay.append(self.layer)
            else:
                self._opening = None
                if self.layer in self.page.overlay:
                    self.page.overlay.remove(self.layer)
            _refresh_overlay(self.page)
            if opened:
                self.page.run_task(self._reveal, self._opening)
            return True


def history_button(page):
    """The bell toggles a retained panel beside the launcher chrome."""
    with thread_safe_ui.TREE_LOCK:
        history = _history.get(id(page))
        if history is None:
            history = _history[id(page)] = _History(page)
    return ft.IconButton(
        ft.Icons.NOTIFICATIONS_NONE_ROUNDED, icon_size=19, icon_color=TEXT_DIM,
        width=32, height=32, data="notifications-button", padding=0,
        size_constraints=ft.BoxConstraints(min_width=32, min_height=32),
        tooltip=hover_hint("Notifications"),
        style=ft.ButtonStyle(
            color={ft.ControlState.HOVERED: TEXT, ft.ControlState.FOCUSED: TEXT_DIM},
            overlay_color={ft.ControlState.HOVERED: ROW_HOVER, ft.ControlState.FOCUSED: ROW_HOVER},
            shape=ft.RoundedRectangleBorder(radius=RADIUS),
            side={ft.ControlState.FOCUSED: ft.BorderSide(1, GLASS_RIM)},
        ),
        on_click=lambda e: history.set_open(not history.open),
    )


def place_history(page, edge, *, rtl=False):
    with thread_safe_ui.TREE_LOCK:
        history = _history.get(id(page))
        if history is not None:
            history.place(edge, rtl=rtl)


def history_open(page):
    history = _history.get(id(page))
    return history is not None and history.open


def close_history(page):
    history = _history.get(id(page))
    return history is not None and history.set_open(False)


def _refresh_overlay(page):
    overlay = getattr(page, "_overlay", None)
    if overlay is not None:
        thread_safe_ui.refresh(overlay)
    else:
        page.update()


def _ensure_host(page):
    with thread_safe_ui.TREE_LOCK:
        host = _hosts.get(id(page))
        if host is None:
            column = ft.Column([], spacing=8, tight=True,
                               horizontal_alignment=ft.CrossAxisAlignment.END)
            host = ft.Container(content=column, top=TOP_OFFSET, right=RIGHT_OFFSET,
                                width=TOAST_W, data="toast-host")
            _hosts[id(page)] = host
        history = _history.get(id(page))
        panel_open = history is not None and history.open
        host.visible = not panel_open
        top_notices = -2 if panel_open else -1
        if len(page.overlay) >= -top_notices and page.overlay[top_notices] is host:
            return host
        if host in page.overlay:
            page.overlay.remove(host)
        if panel_open:
            page.overlay.insert(page.overlay.index(history.layer), host)
        else:
            page.overlay.append(host)
        # Only the mounted overlay parent can publish a newly attached host.
        _refresh_overlay(page)
    return host


class _Popup:
    def __init__(self, notice):
        self.notice = notice
        self.dismissed = threading.Event()
        self.cond = threading.Condition()
        self.duration = 0
        self.rescheduled = False
        self.row = _NoticeRow(self.close)
        self.action = ft.TextButton(
            "", height=28, visible=False, data="toast-action",
            style=ft.ButtonStyle(
                color=TEXT, padding=ft.Padding.symmetric(horizontal=0),
                text_style=ft.TextStyle(size=12, font_family=FONT_BODY,
                                        weight=ft.FontWeight.W_600),
            ),
        )
        self.row.body.controls.append(ft.Row([self.action], tight=True))
        card = ft.Container(
            self.row.row, width=TOAST_W,
            padding=ft.Padding(13, 10, 9, 10), bgcolor=SURFACE_HI,
            border=ft.Border.all(1, GLASS_RIM), border_radius=RADIUS,
        )
        self.wrap = ft.Container(
            card, offset=ENTER if motion.transforms() else REST,
            opacity=0, ignore_interactions=True,
            animate_offset=ft.Animation(SLIDE_MS, motion.EASE),
            animate_opacity=ft.Animation(SLIDE_MS, motion.EASE),
        )
        self.wrap._toast = self

    def close(self, _e=None):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            self.notice.popup_hidden = True
            self.retire()

    def retire(self):
        with self.cond:
            self.dismissed.set()
            self.cond.notify_all()

    def apply(self, duration, action, action_label):
        self.row.apply(self.notice)
        self.action.visible = bool(action and action_label)
        self.action.content = action_label or ""

        def clicked(e):
            self.close()
            try:
                action(e)
            except Exception:
                log.warning("toast action failed", exc_info=True)

        self.action.on_click = clicked if self.action.visible else None
        with self.cond:
            if duration != self.duration:
                self.duration = duration
                self.rescheduled = True
                self.cond.notify_all()


def _life(host, entry, key, replace_slot):
    column = host.content
    wrap = entry.wrap
    try:
        with thread_safe_ui.TREE_LOCK:
            if entry.dismissed.is_set():
                return
            column.controls.append(wrap)
            while len(column.controls) > MAX_VISIBLE:
                evicted = column.controls.pop(0)._toast
                evicted.notice.popup_hidden = True
                evicted.retire()
        thread_safe_ui.refresh(column)
        time.sleep(.04)
        with thread_safe_ui.TREE_LOCK:
            if not entry.dismissed.is_set():
                wrap.offset = REST
                wrap.opacity = 1
                wrap.ignore_interactions = False
        thread_safe_ui.refresh(wrap)

        with entry.cond:
            while not entry.dismissed.is_set():
                deadline = time.monotonic() + entry.duration / 1000 if entry.duration > 0 else None
                entry.rescheduled = False
                while not entry.dismissed.is_set() and not entry.rescheduled:
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        entry.dismissed.set()
                        break
                    entry.cond.wait(timeout=remaining)

        with thread_safe_ui.TREE_LOCK:
            wrap.offset = ENTER if motion.transforms() else REST
            wrap.opacity = 0
            wrap.ignore_interactions = True
        thread_safe_ui.refresh(wrap)
        time.sleep(SLIDE_MS / 1000 + .05)
        with thread_safe_ui.TREE_LOCK:
            if wrap in column.controls:
                column.controls.remove(wrap)
        thread_safe_ui.refresh(column)
    except Exception:
        log.warning("toast lifecycle error", exc_info=True)
    finally:
        with thread_safe_ui.TREE_LOCK:
            if key is not None and _active.get(key) is entry.dismissed:
                _active.pop(key, None)
            if replace_slot is not None and _keyed.get(replace_slot) is entry:
                _keyed.pop(replace_slot, None)


def show(page, message, duration=4000, action=None, action_label=None,
         bgcolor=None, text_color=None, *, title=None, kind=None,
         replace_key=None, busy=False, progress=None, begin=False, **_ignored):
    """Show a notice. Keyed updates reuse one history row until the next begin."""
    page_id = id(page)
    key = (page_id, (str(title), str(message)) if title else str(message)) if not replace_key else None
    slot = (page_id, replace_key) if replace_key else None
    entry = None
    try:
        with thread_safe_ui.TREE_LOCK:
            if key in _active:
                return
            history = _history.get(page_id)
            if history is None:
                history = _history[page_id] = _History(page)
            notice = history.find(replace_key) if slot and not begin else None
            if notice is None:
                notice = _Notice(replace_key)
            elif notice.busy and not busy:
                notice.popup_hidden = False
            notice.text = str(message)
            notice.title = str(title) if title else None
            notice.kind = kind if kind in _KIND_STYLE else _kind(notice.text)
            notice.busy, notice.progress = busy, progress
            history.remember(notice)
            if notice.popup_hidden:
                return

            entry = _keyed.get(slot)
            if entry is not None and entry.notice is notice and not entry.dismissed.is_set():
                entry.apply(duration, action, action_label)
                thread_safe_ui.refresh(entry.wrap)
                return
            if entry is not None:
                entry.retire()
            host = _ensure_host(page)
            entry = _Popup(notice)
            entry.apply(duration, action, action_label)
            if key is not None:
                _active[key] = entry.dismissed
            if slot is not None:
                _keyed[slot] = entry
            threading.Thread(target=_life, args=(host, entry, key, slot),
                             daemon=True, name="ux-toast").start()
            if notice.kind == "error":
                from cubeon import ui_sounds
                ui_sounds.play("error")
    except Exception:
        with thread_safe_ui.TREE_LOCK:
            if entry is not None and _active.get(key) is entry.dismissed:
                _active.pop(key, None)
            if entry is not None and _keyed.get(slot) is entry:
                _keyed.pop(slot, None)
        log.warning("toast failed", exc_info=True)


def update_progress(page, replace_key, value):
    """Update the record and repaint only the currently mounted progress views."""
    with thread_safe_ui.TREE_LOCK:
        history = _history.get(id(page))
        notice = history.find(replace_key) if history else None
        if notice is None or not notice.busy or notice.progress == value:
            return
        notice.progress = value
        entry = _keyed.get((id(page), replace_key))
        if entry and entry.notice is notice and not entry.dismissed.is_set():
            entry.row.set_progress(value)
        tile = history.rows.get(notice)
        if history.open and tile is not None:
            tile._notice_row.set_progress(value)


def dismiss(page, replace_key):
    with thread_safe_ui.TREE_LOCK:
        entry = _keyed.get((id(page), replace_key))
        if entry is not None:
            entry.close()


def install(page):
    """Route legacy snack requests through launcher notifications."""
    _ensure_host(page)
    cubeon_dialogs.show_snack = show


def uninstall(page):
    from cubeon import ui_sounds
    ui_sounds.configure(None, None)
    with thread_safe_ui.TREE_LOCK:
        history = _history.pop(id(page), None)
        if history is not None and history.layer in page.overlay:
            page.overlay.remove(history.layer)
        host = _hosts.pop(id(page), None)
        if host is not None and host in page.overlay:
            page.overlay.remove(host)
            for wrap in host.content.controls:
                wrap._toast.retire()
        for slot, entry in list(_keyed.items()):
            if slot[0] == id(page):
                entry.retire()
                _keyed.pop(slot, None)
        for key, dismissed in list(_active.items()):
            if key[0] == id(page):
                dismissed.set()
                _active.pop(key, None)
