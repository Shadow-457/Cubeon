"""Offline pane repaint costs and thumbnail-worker handoff regressions."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import _sandbox_home
_sandbox_home.isolate()

import flet as ft
import flet.canvas as canvas
from cubeon import theme, thread_safe_ui
from ui.stats_chart import PlaytimeChart
from ui.stats_tab import build_stats_tab
from ui import skin_tab
from _fuzz_common import walk


class PaneRepaints(unittest.TestCase):
    def test_chart_retains_shapes_and_selection_for_unchanged_values(self):
        chart = PlaytimeChart("#46BA34", "#293023", "#9DB394")
        chart.set_values([1, 2, 0], ["Monday", "Tuesday", "Today"])
        chart._select_point(SimpleNamespace(local_position=ft.Offset(42, 50)))
        shapes = tuple(chart.canvas.shapes)
        with patch.object(thread_safe_ui, "refresh") as refresh:
            chart.set_values([1, 2, -1], ["Monday", "Tuesday", "Today"])
        self.assertEqual(chart.selected, 0)
        self.assertEqual(len(chart.canvas.shapes), len(shapes))
        self.assertTrue(all(a is b for a, b in zip(shapes, chart.canvas.shapes)))
        self.assertFalse(refresh.called, "unchanged data requested a repaint")
        # Retention must not hide a real data change at the selected point.
        with patch.object(thread_safe_ui, "refresh") as refresh:
            chart.set_values([2, 2, 0], ["Monday", "Tuesday", "Today"])
        self.assertEqual(chart.readout.value, "Monday · 2h")
        self.assertTrue(refresh.called)

    def test_chart_draws_the_timeline_in_one_stroke(self):
        chart = PlaytimeChart("#46BA34", "#293023", "#9DB394")
        chart.set_values([1] * 30, [str(day) for day in range(30)])
        strokes = [shape for shape in chart.canvas.shapes if shape.data == "Hours played"]
        self.assertEqual(len(strokes), 1)
        self.assertIsInstance(strokes[0], canvas.Path)
        self.assertEqual(strokes[0].paint.style, ft.PaintingStyle.STROKE)
        self.assertEqual(len(strokes[0].elements), 30)
        with patch.object(thread_safe_ui, "refresh") as refresh:
            chart.set_height(230)
        self.assertEqual(len(refresh.call_args_list), 1)
        self.assertIs(refresh.call_args.args[0], chart.control)

    def build_stats(self):
        colors = {key: getattr(theme, key) for key in (
            "BG", "SURFACE", "SURFACE_HI", "BORDER", "ACCENT", "ACCENT_DIM",
            "TEXT", "TEXT_DIM", "DANGER", "FONT_DISPLAY", "FONT_MONO")}
        return build_stats_tab(SimpleNamespace(), {}, {}, section_label=lambda *a: None,
                               go_to_tab=lambda *a: None, initial_background=False, **colors)

    def test_stats_unchanged_refresh_retains_rows_and_sends_no_updates(self):
        with patch("ui.stats_tab.milestones.snapshot", return_value={}):
            root, reload_stats = self.build_stats()
            servers = next(c for c in walk(root) if c.data == "stats-servers")
            chart = next(c for c in walk(root) if c.data == "activity-histogram")
            rows, shapes = tuple(servers.controls), tuple(chart.shapes)
            with patch.object(thread_safe_ui, "refresh") as refresh:
                reload_stats()
            self.assertFalse(refresh.called, "unchanged data requested a repaint")
            self.assertEqual(len(servers.controls), len(rows))
            self.assertTrue(all(a is b for a, b in zip(rows, servers.controls)))
            self.assertEqual(len(chart.shapes), len(shapes))
            self.assertTrue(all(a is b for a, b in zip(shapes, chart.shapes)))

    def test_stats_changed_metric_only_updates_the_overview(self):
        snapshot = {}
        with patch("ui.stats_tab.milestones.snapshot", side_effect=lambda: dict(snapshot)):
            root, reload_stats = self.build_stats()
            snapshot["seconds_played"] = 3600
            with patch.object(thread_safe_ui, "refresh") as refresh:
                reload_stats()
        self.assertEqual([call.args[0].data for call in refresh.call_args_list], ["stats-overview"])

    def test_stats_server_change_only_updates_its_host(self):
        snapshot = {"longest_session_seconds": 3600}
        with patch("ui.stats_tab.milestones.snapshot", side_effect=lambda: dict(snapshot)):
            root, reload_stats = self.build_stats()
            servers = next(c for c in walk(root) if c.data == "stats-servers")
            host = next(c for c in walk(root) if servers in getattr(c, "controls", []))
            snapshot["session_history"] = [{"id": "one", "started": time.time() - 60,
                                            "seconds": 30, "servers": ["play.example.test"]}]
            with patch.object(thread_safe_ui, "refresh") as refresh:
                reload_stats()
        self.assertEqual(len(refresh.call_args_list), 1)
        self.assertIs(refresh.call_args.args[0], host)
        self.assertTrue(any(getattr(c, "value", None) == "play.example.test" for c in walk(servers)))

    def test_stats_resize_sends_one_update_for_the_new_geometry(self):
        with patch("ui.stats_tab.milestones.snapshot", return_value={}):
            root, _ = self.build_stats()
        overview = next(c for c in walk(root) if c.data == "stats-overview")
        with patch.object(thread_safe_ui, "refresh") as refresh:
            root.on_size_change(SimpleNamespace(width=1000, height=700))
            overview.on_size_change(SimpleNamespace(height=98))
        self.assertEqual(len(refresh.call_args_list), 1)
        self.assertIs(refresh.call_args.args[0], root.content)

    def test_stats_recovers_then_keeps_the_last_result_on_refresh_failure(self):
        outcomes = [RuntimeError("initial fixture failure"), {}, RuntimeError("refresh fixture failure")]
        with patch("ui.stats_tab.milestones.snapshot", side_effect=outcomes):
            root, reload_stats = self.build_stats()
            servers = next(c for c in walk(root) if c.data == "stats-servers")
            self.assertEqual(servers.controls[0].value, "Activity unavailable.")
            reload_stats()
            self.assertEqual(servers.controls[0].value, "No servers in this range.")
            retained = servers.controls[0]
            with patch.object(thread_safe_ui, "refresh") as refresh:
                reload_stats()
        self.assertFalse(refresh.called, "a failed refresh repainted the retained result")
        self.assertIs(servers.controls[0], retained)

    def test_thumbnail_worker_cannot_retire_its_successor(self):
        # Run the exact handoff between the old drain releasing TREE_LOCK and
        # returning. A new scroll/flush may start the next worker in that gap.
        card = SimpleNamespace(control=ft.Container(), thumb_job=None, entry={},
                               mark_failed=lambda: None)
        grid = SimpleNamespace(contains=lambda c: c is card,
                               window_cards=lambda: (card,), thumb_window={id(card)})
        job = skin_tab.ThumbJob(grid=grid, card=card, pane="skin", kind="skin", filename="sample.png")
        worker = skin_tab.ThumbnailWorker(SimpleNamespace(grids=[grid]),
                                          SimpleNamespace(render=lambda *a: None), lambda: "skin")
        handed_off, jobs = False, []

        class QueuedThread:
            def __init__(self, target, **kwargs):
                self.target = target

            def start(self):
                jobs.append(self.target)

        @contextmanager
        def handoff_lock():
            nonlocal handed_off
            with thread_safe_ui.TREE_LOCK:
                yield
            if not handed_off and not worker._running:
                handed_off = True
                card.thumb_job = job
                worker.flush()

        with patch.object(skin_tab, "tree_lock", handoff_lock), \
                patch.object(skin_tab, "threading", SimpleNamespace(Thread=QueuedThread)):
            worker._running = True
            worker._drain()
            self.assertTrue(handed_off)
            self.assertEqual(len(jobs), 1)
            self.assertTrue(worker._running, "the old drain cleared its successor's running flag")
            self.assertEqual(len(worker._pending), 1)
            self.assertIs(worker._pending[0], job)
            jobs.pop()()
            self.assertFalse(worker._running)
            self.assertEqual(worker._pending, [])

    def test_thumbnail_worker_restores_pending_jobs_after_failure(self):
        cards = [SimpleNamespace(control=ft.Container(), thumb_job=None, entry={},
                                 mark_failed=lambda: None) for _ in range(2)]
        grid = SimpleNamespace(contains=lambda c: any(c is card for card in cards),
                               window_cards=lambda: tuple(cards), thumb_window={id(c) for c in cards})
        jobs = [skin_tab.ThumbJob(grid=grid, card=c, pane="skin", kind="skin", filename=str(i))
                for i, c in enumerate(cards)]
        service = SimpleNamespace(render=lambda *a: None)
        worker = skin_tab.ThumbnailWorker(SimpleNamespace(grids=[grid]), service, lambda: "skin")
        worker._pending = list(jobs)
        worker._running = True
        with patch.object(service, "render", side_effect=RuntimeError("fixture render failure")):
            worker._drain()
        self.assertFalse(worker._running)
        self.assertEqual(worker._pending, [])
        self.assertIs(cards[1].thumb_job, jobs[1])


if __name__ == "__main__":
    unittest.main()
