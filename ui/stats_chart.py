"""Responsive playtime timeline for the Stats dashboard."""
import math

import flet as ft
import flet.canvas as canvas

from cubeon import activity, thread_safe_ui


class PlaytimeChart:
    LEFT, RIGHT, TOP, BOTTOM = 42, 8, 12, 27

    def __init__(self, accent, border, muted):
        self.accent, self.border, self.muted = accent, border, muted
        self.width, self.height = 620, 190
        self.hours, self.labels = [], []
        self.selected = None
        self.readout = ft.Text("", size=11, color=muted, max_lines=1,
                               overflow=ft.TextOverflow.ELLIPSIS, data="stats-chart-readout")
        self.canvas = canvas.Canvas(
            height=self.height, content=ft.Container(height=self.height),
            on_resize=self._resize, resize_interval=100, data="activity-histogram")
        self.control = ft.Container(content=self.canvas, height=self.height,
                                    on_tap_down=self._select_point)

    def set_height(self, height, *, repaint=True):
        with thread_safe_ui.TREE_LOCK:
            height = max(170, float(height))
            if height == self.height:
                return
            self.height = height
            self.control.height = self.canvas.height = self.canvas.content.height = height
            self._draw(repaint=False)
            if repaint:
                thread_safe_ui.refresh(self.control)

    def set_values(self, hours, labels):
        with thread_safe_ui.TREE_LOCK:
            hours = [activity.nonnegative(value) for value in hours]
            labels = list(labels)
            if hours == self.hours and labels == self.labels and self.canvas.shapes:
                return
            if labels != self.labels:
                self.selected = None
            self.hours = hours
            self.labels = labels
            if not any(self.hours):
                self.selected = None
            self._update_readout()
            self._draw()

    def _resize(self, event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            width = max(self.LEFT + self.RIGHT + 1, float(event.width or self.width))
            if width == self.width:
                return
            self.width = width
            self._draw()

    def _select_point(self, event):
        ft.context.disable_auto_update()
        position = event.local_position
        with thread_safe_ui.TREE_LOCK:
            if (position is None or not any(self.hours)
                    or not (self.LEFT <= position.x <= self.width - self.RIGHT
                            and self.TOP <= position.y <= self.height - self.BOTTOM)):
                return
            fraction = (position.x - self.LEFT) / (self.width - self.RIGHT - self.LEFT)
            index = round(fraction * (len(self.hours) - 1))
            if self.selected != index:
                self.selected = index
                self._update_readout()
                self._draw()

    def _update_readout(self):
        if self.selected is not None:
            seconds = round(self.hours[self.selected] * 3600, 3)
            value = f"{self.labels[self.selected]} · {activity.duration_label(seconds)}"
        elif any(self.hours):
            seconds = round(sum(self.hours) * 3600, 3)
            value = f"{activity.duration_label(seconds)} recorded in this range"
        else:
            value = "No playtime recorded in this range."
        if self.readout.value != value:
            self.readout.value = value
            thread_safe_ui.refresh(self.readout)

    def _draw(self, *, repaint=True):
        left, right = self.LEFT, self.width - self.RIGHT
        top, bottom = self.TOP, self.height - self.BOTTOM
        peak = max(self.hours, default=0) or 4
        units, suffix = (60, "m") if peak < 1 else (1, "h")
        display_peak = max(2, peak * units)
        step = 10 ** int(math.log10(display_peak / 2))
        display_maximum = math.ceil(display_peak / (2 * step)) * 2 * step
        maximum = display_maximum / units
        self.canvas.cubeon_chart_maximum = maximum
        self.canvas.cubeon_series = [("Hours played", self.hours, self.accent)]
        shapes = []
        for fraction in (1, .5, 0):
            y = bottom - (bottom - top) * fraction
            shapes.extend([
                canvas.Line(left, y, right, y, paint=ft.Paint(color=self.border, stroke_width=1)),
                canvas.Text(0, y, f"{display_maximum * fraction:g}{suffix}", style=ft.TextStyle(size=10, color=self.muted),
                            alignment=ft.Alignment.CENTER_LEFT),
            ])
        count = len(self.hours)
        slot = (right - left) / max(1, count - 1)
        points = [(left + index * slot, bottom - (bottom - top) * value / maximum)
                  for index, value in enumerate(self.hours)]
        if any(self.hours):
            path = [canvas.Path.MoveTo(left, bottom)]
            path.extend(canvas.Path.LineTo(x, y) for x, y in points)
            path.extend([canvas.Path.LineTo(points[-1][0], bottom), canvas.Path.Close()])
            shapes.append(canvas.Path(path, paint=ft.Paint(color=ft.Colors.with_opacity(.08, self.accent))))
            if count > 1:
                # One native stroke avoids a draw/paint object per day while
                # the reveal mask repaints the stationary timeline.
                shapes.append(canvas.Path(
                    [canvas.Path.MoveTo(*points[0]),
                     *(canvas.Path.LineTo(x, y) for x, y in points[1:])],
                    paint=ft.Paint(color=self.accent, stroke_width=2, style=ft.PaintingStyle.STROKE),
                    data="Hours played"))
            if count == 1:
                shapes.append(canvas.Circle(points[0][0], points[0][1], 3, paint=ft.Paint(color=self.accent)))
        if self.selected is not None:
            x, y = points[self.selected]
            shapes.extend([
                canvas.Line(x, top, x, bottom, paint=ft.Paint(
                    color=ft.Colors.with_opacity(.35, self.accent), stroke_width=1)),
                canvas.Circle(x, y, 4, paint=ft.Paint(color=self.accent)),
            ])
        tick_count = min(count, max(2, min(6, int((right - left) // 90))))
        for tick in range(tick_count):
            index = round(tick * (count - 1) / max(1, tick_count - 1))
            x = left + index * slot
            alignment = (ft.Alignment.CENTER_LEFT if index == 0 else
                         ft.Alignment.CENTER_RIGHT if index == count - 1 else ft.Alignment.CENTER)
            shapes.append(canvas.Text(x, self.height - 9, self.labels[index],
                                      style=ft.TextStyle(size=10, color=self.muted), alignment=alignment))
        self.canvas.shapes[:] = shapes
        if repaint:
            thread_safe_ui.refresh(self.canvas)
