"""The server's controls, connection addresses, and recent process memory."""
from collections import deque
import math
import time

import flet as ft
from flet import canvas
from flet.controls.services.clipboard import Clipboard

from cubeon import i18n, thread_safe_ui
from cubeon.activity import duration_label
from cubeon.instances import format_size
from cubeon.theme import (
    ACCENT, DANGER, FONT_BODY, FONT_MONO, TEXT, TEXT_DIM, TEXT_FAINT, block, hover_hint,
)
from ui.content_tiles import GLASS_BLUR, GLASS_DARK, GLASS_EDGE

_WINDOW_SECONDS = 60
_PLOT_HEIGHT = 158
_MEMORY_STEP = 128 * 1024 ** 2


class ServerOverview:
    def __init__(self, start, restart, stop, open_settings):
        self.version = None
        self.running = False
        self.player_capacity = None
        self.player_count = None
        self.process = None
        self.samples = deque(maxlen=31)
        self.width = 600
        self.title = ft.Text(i18n.t("Minecraft server"), size=30, weight=ft.FontWeight.W_600,
                             color=TEXT, font_family=FONT_BODY, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
        self.detail = ft.Text(color=TEXT_DIM, size=13, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
        self.status = ft.Text(i18n.t("Stopped"), color=TEXT_DIM, size=13, weight=ft.FontWeight.W_600,
                              max_lines=2, data="server-overview-status")
        self.start = ft.FilledButton(i18n.t("Start"), icon=ft.Icons.PLAY_ARROW_ROUNDED,
                                     on_click=start, disabled=True, data="server-overview-start")
        self.restart = ft.OutlinedButton(i18n.t("Restart"), icon=ft.Icons.RESTART_ALT_ROUNDED,
                                          on_click=restart, style=self._action_style(TEXT), disabled=True,
                                          data="server-overview-restart")
        self.stop = ft.OutlinedButton(i18n.t("Stop"), icon=ft.Icons.STOP_ROUNDED, on_click=stop,
                                       style=self._action_style(DANGER), disabled=True,
                                       data="server-overview-stop")
        self.setup = ft.FilledButton(i18n.t("Set up server"), icon=ft.Icons.ARROW_FORWARD_ROUNDED,
                                     on_click=open_settings, visible=False)
        self.ram = ft.Text("—", size=33, color=TEXT, weight=ft.FontWeight.W_600, data="server-ram-used")
        self.uptime = ft.Text("—", size=13, weight=ft.FontWeight.W_600, data="server-uptime")
        self.limit = ft.Text("—", size=13, weight=ft.FontWeight.W_600, data="server-heap-limit")
        self.players = ft.Text("—", size=16, color=TEXT, weight=ft.FontWeight.W_600,
                               data="server-overview-players")
        self.plot = canvas.Canvas(
            content=ft.Container(height=_PLOT_HEIGHT), height=_PLOT_HEIGHT,
            on_resize=self._resize, resize_interval=100, data="server-memory-chart",
        )
        self.empty_chart = ft.Container(
            ft.Text(i18n.t("Memory readings appear when the server runs"), size=13, color=TEXT_DIM),
            left=0, right=0, top=0, bottom=0, alignment=ft.Alignment.CENTER, ignore_interactions=True,
        )
        self.history_start = ft.Text("", size=11, color=TEXT_DIM)
        self.history_end = ft.Text("", size=11, color=TEXT_DIM)
        self.memory = ft.Column([
            ft.Column([self._section("RAM usage"), self.ram], spacing=2),
            ft.Stack([self.plot, self.empty_chart], height=_PLOT_HEIGHT, fit=ft.StackFit.EXPAND),
            ft.Row([self.history_start, self.history_end], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ft.Divider(height=16, color=GLASS_EDGE),
            ft.Row([self._metric("Uptime", self.uptime), self._metric("Configured heap", self.limit)],
                   spacing=24, wrap=True),
        ], spacing=7, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        local_row, self.lan, self.copy_lan = self._address("LAN address", "server-overview-lan")
        public_row, self.public, self.copy_public = self._address("Public address", "server-overview-public")
        readings = ft.ResponsiveRow([
            ft.Container(self.memory, col={"xs": 12, "md": 8}),
            ft.Container(
                ft.Column([self._section("Connections"), public_row, local_row,
                           ft.Divider(height=1, color=GLASS_EDGE),
                           ft.Row([self._section("Players"), self.players],
                                  alignment=ft.MainAxisAlignment.SPACE_BETWEEN)], spacing=13,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
                border=ft.Border(left=ft.BorderSide(1, GLASS_EDGE)), padding=ft.Padding.only(left=18),
                col={"xs": 12, "md": 4},
            ),
        ], spacing=26, run_spacing=22, vertical_alignment=ft.CrossAxisAlignment.START)
        self.view = ft.Column([
            ft.ResponsiveRow([
                ft.Column([self.title, ft.Row([self.status, self.detail], spacing=12, wrap=True)],
                          spacing=5, col={"xs": 12, "md": 6}),
                ft.Row([self.setup, self.start, self.restart, self.stop], wrap=True, spacing=8,
                       alignment=ft.MainAxisAlignment.END, col={"xs": 12, "md": 6}),
            ], spacing=12, run_spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Container(readings, bgcolor=GLASS_DARK,
                         border=ft.Border.all(1, GLASS_EDGE), blur=GLASS_BLUR,
                         border_radius=12, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, padding=18),
        ], spacing=20, expand=True, scroll=ft.ScrollMode.AUTO, visible=False,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH, data="server-overview-view")

    @staticmethod
    def _action_style(color):
        return ft.ButtonStyle(shape=block(), color={ft.ControlState.DEFAULT: color,
                                                   ft.ControlState.DISABLED: TEXT_FAINT})

    @staticmethod
    def _section(title):
        return ft.Text(i18n.t(title), size=15, color=TEXT, weight=ft.FontWeight.W_600)

    @staticmethod
    def _metric(label, value):
        return ft.Row([ft.Text(i18n.t(label), size=12, color=TEXT_DIM), value], spacing=7, tight=True)

    @staticmethod
    def _address(label, key):
        value = ft.Text("—", size=13, color=TEXT, font_family=FONT_MONO, selectable=True, expand=True,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, data=key)

        async def copy(_event):
            ft.context.disable_auto_update()
            if not button.disabled:
                await Clipboard().set(value.value)

        button = ft.IconButton(icon=ft.Icons.CONTENT_COPY_ROUNDED, icon_size=16, icon_color=TEXT_DIM,
                               width=30, height=30, padding=0,
                               size_constraints=ft.BoxConstraints(min_width=30, min_height=30),
                               disabled=True, tooltip=hover_hint(i18n.t("Copy address")), on_click=copy)
        return ft.Column([ft.Text(i18n.t(label), size=12, color=TEXT_DIM),
                          ft.Row([value, button], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)],
                         spacing=0), value, button

    def select(self, version):
        if self.version != version:
            self.version = version
            self.running = False
            self.player_capacity = None
            self.set_player_count(None)
            self.sample(None)

    def set_player_capacity(self, capacity):
        try:
            limit = int(capacity)
        except (ValueError, TypeError):
            limit = 0
        self.player_capacity = limit if limit > 0 else None

    def set_player_count(self, count):
        self.player_count = count
        value = str(count) if count is not None else "—"
        if self.player_capacity is not None:
            value = f"{value} / {self.player_capacity}"
        if self.players.value != value:
            self.players.value = value
            thread_safe_ui.refresh(self.players)

    def set_limit(self, ram_mb):
        self.limit.value = format_size(ram_mb * 1024 ** 2) if ram_mb else "—"

    def set_lan(self, lan):
        self.lan.value, self.copy_lan.disabled = lan or "—", not lan

    def set_public(self, public, *, pending=False):
        self.public.value = public or (i18n.t("Starting…") if pending else "—")
        self.copy_public.disabled = not public

    def sample(self, usage):
        key = (usage.pid, usage.started_at) if usage else None
        if key is None and self.process is None:
            return
        now = time.monotonic()
        if key != self.process:
            self.samples.clear()
            self.process = key
        if usage:
            if self.samples and now - self.samples[-1][0] > 6:
                self.samples.clear()
            self.samples.append((now, usage.ram_bytes))
        self.ram.value = format_size(usage.ram_bytes) if usage else "—"
        self.uptime.value = duration_label(time.time() - usage.started_at) if usage else "—"
        self.empty_chart.visible = not self.samples
        self._draw()
        thread_safe_ui.refresh(self.memory)

    def _resize(self, event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            width = max(80, float(event.width or self.width))
            if width != self.width:
                self.width = width
                self._draw()
                thread_safe_ui.refresh(self.plot)

    def _draw(self):
        if not self.samples:
            self.history_start.value = self.history_end.value = ""
            self.plot.shapes = []
            return
        left, right, top, bottom = 48, self.width - 5, 10, _PLOT_HEIGHT - 6
        latest = self.samples[-1][0]
        samples = [(when, size) for when, size in self.samples if latest - when <= _WINDOW_SECONDS]
        span = max(1, latest - samples[0][0])
        self.history_start.value = f"{round(span)} s ago" if len(samples) > 1 else ""
        self.history_end.value = i18n.t("Now")
        peak = max(size for _, size in samples)
        maximum = max(1, math.ceil(peak * 1.1 / _MEMORY_STEP)) * _MEMORY_STEP
        points = [(right - (latest - when) / span * (right - left),
                   bottom - size / maximum * (bottom - top)) for when, size in samples]
        shapes = []
        for position in (0, .5, 1):
            y = bottom - position * (bottom - top)
            shapes.extend([canvas.Line(left, y, right, y, paint=ft.Paint(color=GLASS_EDGE, stroke_width=1)),
                           canvas.Text(0, y, format_size(position * maximum) if position else "0",
                                       style=ft.TextStyle(size=10, color=TEXT_DIM),
                                       alignment=ft.Alignment.CENTER_LEFT)])
        path = [canvas.Path.MoveTo(points[0][0], bottom)]
        path.extend(canvas.Path.LineTo(x, y) for x, y in points)
        path.extend([canvas.Path.LineTo(right, bottom), canvas.Path.Close()])
        shapes.append(canvas.Path(path, paint=ft.Paint(color=ft.Colors.with_opacity(.10, ACCENT))))
        stroke = ft.Paint(color=ACCENT, stroke_width=2)
        shapes.extend(canvas.Line(*start, *end, paint=stroke) for start, end in zip(points, points[1:]))
        shapes.append(canvas.Circle(*points[-1], 3, paint=ft.Paint(color=ACCENT)))
        self.plot.shapes = shapes
