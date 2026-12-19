"""Playtime overview, day/week/month timeline, and server activity."""
from collections import Counter
from datetime import date, datetime, timedelta

import flet as ft

from cubeon import activity, milestones, thread_safe_ui
from cubeon.theme import FONT_BODY, hover_hint
from cubeon.background_refresh import BackgroundRefresh
from ui.content_states import skeleton_block
from ui.content_tiles import GLASS_DARK, GLASS_EDGE
from ui.stats_chart import PlaytimeChart

DAYS = 30
MONTHS = 12
GROUPINGS = ("Day", "Week", "Month")


def _chart_values(summary, grouping="Day"):
    dates = [date.fromisoformat(value) for value in summary["dates"]]
    if grouping == "Day":
        labels = [day.strftime("%d %b") for day in dates]
        labels[-1] = "Today"
        return summary["hours"], labels
    if grouping == "Month":
        format_date = "%b '%y"
    else:
        format_date = "%d %b"
    groups = {}
    for day, hours in zip(dates, summary["hours"]):
        start = day.replace(day=1) if grouping == "Month" else day - timedelta(days=day.weekday())
        groups[start] = groups.get(start, 0) + hours
    return list(groups.values()), [day.strftime(format_date) for day in groups]


def build_stats_tab(page: ft.Page, cfg: dict, state: dict, *,
                    section_label, go_to_tab,
                    BG, SURFACE, SURFACE_HI, BORDER, ACCENT, ACCENT_DIM,
                    TEXT, TEXT_DIM, DANGER, FONT_DISPLAY, FONT_MONO,
                    initial_background=True):
    layout = {"viewport": None, "overview": None}
    cached_series = None
    cached_servers = None

    def text(value, size=12, muted=False, **kwargs):
        return ft.Text(value, size=size, color=TEXT_DIM if muted else TEXT, font_family=FONT_BODY, **kwargs)

    def panel(content, *, padding=16, **kwargs):
        return ft.Container(content=content, bgcolor=GLASS_DARK,
                            border=ft.Border.all(1, GLASS_EDGE),
                            border_radius=12, padding=padding, **kwargs)

    metric_values, metric_details, metrics, metric_skeletons = [], [], [], []
    for index, label in enumerate(("Total playtime", "Last 7 days", "Longest play day", "Current streak")):
        value = text("—", size=25, weight=ft.FontWeight.W_700, max_lines=1,
                     overflow=ft.TextOverflow.ELLIPSIS, data=f"stats-metric:{index}")
        detail = text("", size=11, muted=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        metric_values.append(value)
        metric_details.append(detail)
        value.visible = detail.visible = False
        value_slot = ft.Stack([value, skeleton_block(104, 26, fill=BORDER)], height=30)
        detail_slot = ft.Stack([detail, skeleton_block(142, 8, fill=BORDER, top=4)], height=16)
        metric_skeletons.extend([value_slot.controls[1], detail_slot.controls[1]])
        metrics.append(ft.Container(
            content=ft.Column([text(label, size=11, muted=True), value_slot, detail_slot], spacing=5),
            padding=ft.padding.Padding.symmetric(horizontal=18, vertical=16), col={"xs": 6, "md": 3},
            border=ft.Border(left=ft.BorderSide(1, GLASS_EDGE)) if index else None))
    overview = panel(ft.ResponsiveRow(metrics, spacing=0, run_spacing=0), padding=0, data="stats-overview")
    chart = PlaytimeChart(ACCENT, GLASS_EDGE, TEXT_DIM)
    range_label = text("Last 30 days", size=11, muted=True, data="stats-chart-range")

    def draw_chart():
        index = grouping.selected_index
        label = "Last 12 months" if GROUPINGS[index] == "Month" else "Last 30 days"
        if range_label.value != label:
            range_label.value = label
            thread_safe_ui.refresh(range_label)
        if cached_series is not None:
            chart.set_values(*cached_series[index])

    def change_group(event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            draw_chart()

    grouping = ft.CupertinoSlidingSegmentedButton(
        selected_index=0, thumb_color=SURFACE_HI, bgcolor=BG, padding=2,
        controls=[ft.Container(text(label, size=11), padding=ft.padding.Padding.symmetric(horizontal=10, vertical=4))
                  for label in GROUPINGS], on_change=change_group, data="stats-chart-grouping")
    chart_loading = ft.Container(
        content=ft.Column([
            skeleton_block(height=1, fill=BORDER),
            ft.Row([skeleton_block(height=h, fill=BORDER, expand=True)
                    for h in (38, 62, 48, 96, 75, 110, 84, 58, 74, 46)],
                   spacing=10, expand=True, vertical_alignment=ft.CrossAxisAlignment.END),
            skeleton_block(height=1, fill=BORDER),
        ], spacing=20), padding=ft.Padding(30, 12, 8, 27),
        left=0, right=0, top=0, bottom=0, data="stats-chart-loading")
    chart_host = ft.Stack([chart.control, chart_loading], height=chart.height)
    chart.control.visible = False
    timeline = panel(ft.Column([
        ft.ResponsiveRow([
            ft.Container(ft.Row([text("Hours played", weight=ft.FontWeight.W_600),
                                 range_label], spacing=8), col={"xs": 12, "sm": 6}),
            ft.Container(ft.Row([grouping], alignment=ft.MainAxisAlignment.END), col={"xs": 12, "sm": 6}),
        ], spacing=0, run_spacing=6), chart_host, ft.Container(chart.readout, height=16),
    ], spacing=8), data="stats-timeline")
    servers = ft.Column([], spacing=14, visible=False, data="stats-servers")
    server_loading = ft.Row([skeleton_block(height=12, fill=BORDER, expand=True),
                             skeleton_block(60, 10, fill=BORDER)], spacing=16,
                            data="stats-servers-loading")
    server_host = ft.Column([servers, server_loading], spacing=0, expand=True,
                            scroll=ft.ScrollMode.AUTO)
    server_panel = panel(ft.Column([text("Where you play", weight=ft.FontWeight.W_600), server_host], spacing=16),
                         height=264, data="stats-server-panel")

    panels = ft.Row([timeline, server_panel], wrap=True, spacing=14, run_spacing=14,
                    vertical_alignment=ft.CrossAxisAlignment.START)
    # Opacity keeps the controls measurable while Flet reports the first
    # viewport and overview sizes. Painting guessed dimensions jumps on entry.
    body = ft.Column([overview, panels], opacity=0,
                     spacing=14, scroll=ft.ScrollMode.AUTO, data="stats-content")
    root = ft.Container(content=body, expand=True, data="stats-dashboard")

    def apply_layout():
        viewport, overview_height = layout["viewport"], layout["overview"]
        if viewport is None or overview_height is None:
            return
        width, height = viewport
        # Both panels are bounded by layout. Loading and activity results share
        # the same server viewport, including when the panels stack.
        stacked = width < 900
        available = height - overview_height - 14
        timeline_height = max(280, min(available, 420) if stacked else available)
        # The toolbar wraps below 576px of chart width, independent of window width.
        chart_width = width if stacked else (width - 14) * .75
        toolbar_height = 60 if chart_width - 32 < 576 else 32
        timeline.width = chart_width
        server_panel.width = width if stacked else (width - 14) * .25
        timeline.height = timeline_height
        server_panel.height = 196 if stacked else timeline_height
        chart.set_height(timeline_height - 32 - toolbar_height - 32, repaint=False)
        chart_host.height = chart.height
        body.opacity = 1
        thread_safe_ui.refresh(body)

    def layout_changed(event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            width, height = float(event.width or 0), float(event.height or 0)
            if width > 0 and height > 0 and (width, height) != layout["viewport"]:
                layout["viewport"] = (width, height)
                apply_layout()
    root.on_size_change = layout_changed

    def overview_changed(event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            height = float(event.height or 0)
            previous = layout["overview"]
            if height > 0 and (previous is None or abs(height - previous) > 1):
                layout["overview"] = height
                apply_layout()
    overview.on_size_change = overview_changed

    def read_stats():
        # Disk reads and all summary preparation stay outside the control lock.
        stats = milestones.snapshot()
        today = date.today()
        daily = activity.range_summary(stats, DAYS, today=today)
        year, month = divmod(today.year * 12 + today.month - MONTHS, 12)
        year_days = (today - date(year, month + 1, 1)).days + 1
        monthly = activity.range_summary(stats, year_days, today=today)
        series = (_chart_values(daily), _chart_values(daily, "Week"), _chart_values(monthly, "Month"))
        records = activity.clean_sessions(stats.get("session_history"))
        recent = activity.period_summary(stats, "recent_week", today=today)
        prior = activity.period_summary(stats, "previous_week", today=today)["seconds_played"]
        current, best = activity.streaks(stats, today=today)
        # The chart aggregates every recorded session into a daily total.
        # Use that same source for the headline so a day split across several
        # launches cannot show 59m beside a 3h+ chart point.
        daily_longest = max(
            (activity.nonnegative(row.get("seconds_played"))
             for row in activity.clean_history(stats.get("activity")).values()),
            default=0,
        )
        longest = max(activity.nonnegative(stats.get("longest_session_seconds")),
                      max((row["seconds"] for row in records), default=0),
                      daily_longest)
        values = [activity.duration_label(stats.get("seconds_played")),
                  activity.duration_label(recent["seconds_played"]),
                  activity.duration_label(longest) if longest else "—", f"{current} day{'s' if current != 1 else ''}"]
        stamp = activity.nonnegative(stats.get("first_seen_at"))
        try:
            since = "Since " + datetime.fromtimestamp(stamp).strftime("%d %b") if stamp else "All recorded playtime"
        except (ValueError, OverflowError, OSError):
            since = "All recorded playtime"
        change = (recent["seconds_played"] - prior) / prior * 100 if prior else None
        comparison = (f"{abs(change):.0f}% {'more' if change >= 0 else 'less'} than the week before" if change else
                      "Same as the week before" if recent["seconds_played"] == prior else "No playtime the week before")
        details = [since, comparison, "Across recorded play days", f"Best: {best} day{'s' if best != 1 else ''}"]
        cutoff = today - timedelta(days=DAYS-1)
        counts = Counter()
        for row in records:
            try:
                day = datetime.fromtimestamp(row["started"] + row["seconds"]).date()
            except (ValueError, OverflowError, OSError):
                continue
            if cutoff <= day <= today:
                counts.update(row["servers"])
        return series, values, details, counts

    def finish_loading():
        for skeleton in metric_skeletons:
            skeleton.visible = False
        for control in metric_values + metric_details:
            control.visible = True
        chart_loading.visible = server_loading.visible = False
        chart.control.visible = servers.visible = True

    def apply_stats(result):
        nonlocal cached_series, cached_servers
        cached_series, values, details, counts = result
        loading = chart_loading.visible
        overview_changed = False
        for control, value, detail, caption in zip(metric_values, values, metric_details, details):
            if control.value != value or detail.value != caption:
                control.value, detail.value = value, caption
                overview_changed = True
        server_rows = tuple(counts.most_common(5))
        servers_changed = server_rows != cached_servers
        if servers_changed:
            cached_servers = server_rows
            servers.controls[:] = [text("No servers in this range.", size=11, muted=True)] if not server_rows else [
                ft.Row([ft.Container(content=text(server, size=11, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                     expand=True, tooltip=hover_hint(server)),
                        text(f"{count} session{'s' if count != 1 else ''}", size=10, muted=True)], spacing=8)
                for server, count in server_rows]
        if loading:
            finish_loading()
        draw_chart()
        # Warm visits retain native rows and canvas shapes when the snapshot
        # is unchanged. Only the first result needs to retire the skeletons.
        if loading or overview_changed:
            thread_safe_ui.refresh(overview)
        if loading:
            thread_safe_ui.refresh(chart_host)
        if loading or servers_changed:
            thread_safe_ui.refresh(server_host)

    def failed_stats(error):
        if cached_series is not None:
            return  # A refresh failure keeps the last complete dashboard.
        finish_loading()
        metric_details[0].value = "Couldn't load stats. Reopen Stats to retry."
        servers.controls[:] = [text("Activity unavailable.", size=11, muted=True)]
        thread_safe_ui.refresh(overview)
        thread_safe_ui.refresh(chart_host)
        thread_safe_ui.refresh(server_host)

    worker = BackgroundRefresh(read_stats, apply_stats, name="cubeon-stats-refresh", failed=failed_stats)

    def refresh_stats(*, background=False):
        if background:
            worker.request()
        else:
            worker.invalidate()
            try:
                result = read_stats()
            except Exception as error:
                with thread_safe_ui.TREE_LOCK:
                    failed_stats(error)
            else:
                with thread_safe_ui.TREE_LOCK:
                    apply_stats(result)

    refresh_stats(background=initial_background)
    return root, refresh_stats
