"""Flet viewer for Minecraft screenshots."""

from __future__ import annotations

import math
import re
import threading
import time

import flet as ft
from ui.image_memory import preview_image
from cubeon import i18n

from cubeon import dialogs
from cubeon import screenshot_gallery as store
from cubeon import thread_safe_ui
from cubeon.background_refresh import BackgroundRefresh
from cubeon.theme import (
    hover_hint,
    BORDER, DANGER, FONT_BODY, FONT_DISPLAY, GLASS_BLUR_SOFT,
    RADIUS, ROW_HOVER, SURFACE_HI, SURFACE_MAX, TEXT, TEXT_DIM, TEXT_FAINT,
    card, keyboard_target,
)

# A cache miss can decode an entire screenshot. Cap concurrent renders
# across the preview and thumbnail workers.
_DECODE_POOL = threading.Semaphore(3)
_CAPTURE_NAME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2})\.(\d{2})\.\d{2}")
_THUMB_WIDTH, _THUMB_HEIGHT, _THUMB_GAP = 211, 64, 4
_THUMB_OVERSCAN = 320
_PLACEHOLDER = "icon.svg"


def build_screenshot_gallery_tab(page: ft.Page, *, on_back=None, initial_scan=False) -> tuple[ft.Control, callable]:
    """Build the full-canvas screenshots tab and return its refresh callback."""
    state = {"items": [], "selected": None, "scanned": False, "copying": False}
    thumb_refs = {}
    thumb_window = {}
    attempted_thumbs = set()
    thumb_offset = thumb_extent = 0.0
    loading_thumbs = False

    selected_image = preview_image(
        src=_PLACEHOLDER, width=620, height=430, fit=ft.BoxFit.CONTAIN,
        visible=False, gapless_playback=True, filter_quality=ft.FilterQuality.MEDIUM,
    )
    selected_image.width = selected_image.height = None
    placeholder_title = ft.Text("Loading screenshots…", size=17, color=TEXT,
                               font_family=FONT_BODY, weight=ft.FontWeight.W_600)
    placeholder_help = ft.Text("Press F2 in Minecraft to take a screenshot.",
                              size=13, color=TEXT_DIM, visible=False,
                              text_align=ft.TextAlign.CENTER)
    selected_empty = ft.Column(
        [
            ft.Icon(ft.Icons.PHOTO_LIBRARY_OUTLINED, size=28, color=TEXT_FAINT),
            placeholder_title, placeholder_help,
        ], spacing=10, tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
    )
    selected_name = ft.Text("", size=13, color=TEXT,
                            weight=ft.FontWeight.W_600, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS)
    selected_meta = ft.Text("", size=11, color=TEXT_DIM, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS)
    status = ft.Text("", size=12, color=TEXT_DIM, visible=False,
                     max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    capture_count = ft.Text("", size=12, color=TEXT_DIM)
    thumb_column = ft.ListView(spacing=_THUMB_GAP, scroll=ft.ScrollMode.AUTO,
                               expand=True, padding=0, cache_extent=_THUMB_OVERSCAN,
                               scroll_interval=60, size_change_interval=60)

    def _status(message=""):
        status.value = message
        status.visible = bool(message)
        thread_safe_ui.refresh(status)

    async def _copy_file_to_clipboard(filename):
        from flet.controls.services.clipboard import Clipboard

        copied = await Clipboard().set_files([store.clipboard_path(filename)])
        if copied is False:
            raise RuntimeError("the desktop clipboard rejected the screenshot")

    def _copy_selected(e=None):
        ft.context.disable_auto_update()
        filename = state.get("selected")
        if not filename or state["copying"]:
            return
        state["copying"] = True
        copy_button.disabled = True
        thread_safe_ui.refresh(copy_button)

        async def _copy():
            try:
                await _copy_file_to_clipboard(filename)
                dialogs.show_snack(page, "Screenshot copied to clipboard")
            except Exception as ex:
                dialogs.show_snack(page, f"Couldn't copy screenshot: {ex}")
            finally:
                with thread_safe_ui.TREE_LOCK:
                    state["copying"] = False
                    copy_button.disabled = state["selected"] is None
                    thread_safe_ui.refresh(copy_button)

        try:
            page.run_task(_copy)
        except Exception as ex:
            with thread_safe_ui.TREE_LOCK:
                state["copying"] = False
                copy_button.disabled = state["selected"] is None
                thread_safe_ui.refresh(copy_button)
            dialogs.show_snack(page, f"Couldn't copy screenshot: {ex}")

    copy_button = ft.TextButton(
        "Copy",
        icon=ft.Icons.CONTENT_COPY_ROUNDED,
        icon_color=TEXT_DIM,
        tooltip=hover_hint("Copy the selected screenshot"),
        disabled=True,
        height=36,
        style=ft.ButtonStyle(color=TEXT_DIM,
                            shape=ft.RoundedRectangleBorder(radius=RADIUS)),
        on_click=_copy_selected,
        data="screenshot-copy",
    )

    def _load_preview(filename):
        with _DECODE_POOL:
            return store.image_bytes(filename)

    def _paint_preview(encoded):
        selected_image.src = encoded
        selected_image.visible = True
        selected_image.opacity = 1
        selected_empty.visible = False
        thread_safe_ui.refresh(preview_canvas)

    def _preview_failed(_error):
        selected_image.src = _PLACEHOLDER
        selected_image.visible = False
        placeholder_title.value = "Couldn't open this screenshot"
        placeholder_help.visible = False
        selected_empty.visible = True
        thread_safe_ui.refresh(preview_canvas)

    previews = BackgroundRefresh(_load_preview, _paint_preview, failed=_preview_failed,
                                 name="cubeon-screenshot-preview")

    def _select(item):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            _select_locked(item)

    def _select_locked(item):
        filename = item["filename"]
        previous = state.get("selected")
        if previous == filename:
            return
        state["selected"] = filename
        selected_name.value = item["name"]
        selected_name.tooltip = hover_hint(item["name"])
        selected_meta.value = (
            f"{item['date']}  ·  {item['width']}×{item['height']}  ·  "
            f"{item['bytes'] / 1024:.0f} KB"
        )
        selected_meta.tooltip = hover_hint(selected_meta.value)
        placeholder_title.value = "Loading preview…"
        placeholder_help.visible = False
        selected_empty.visible = not selected_image.visible
        selected_image.opacity = .55 if selected_image.visible else 1
        copy_button.disabled = state["copying"]
        delete_button.disabled = False
        for name, selected in ((previous, False), (filename, True)):
            ref = thumb_refs.get(name) if name else None
            if ref is None:
                continue
            card = ref[0]
            card.bgcolor = SURFACE_MAX if selected else None
            thread_safe_ui.refresh(card)
        thread_safe_ui.refresh(preview_canvas)
        thread_safe_ui.refresh(preview_caption)
        try:
            previews.request(filename)
        except RuntimeError as error:
            _preview_failed(error)

    def _load_thumbnails():
        nonlocal loading_thumbs
        while True:
            with thread_safe_ui.TREE_LOCK:
                job = next(((name, ref) for name, ref in thumb_window.items()
                            if name not in attempted_thumbs), None)
                if job is None:
                    loading_thumbs = False
                    return
                filename, ref = job
                attempted_thumbs.add(filename)
            try:
                with _DECODE_POOL:
                    encoded = store.image_bytes(filename, max_size=(180, 112))
            except Exception:
                continue
            painted = False
            with thread_safe_ui.TREE_LOCK:
                if thumb_window.get(filename) is ref:
                    attempted_thumbs.add(filename)
                    card, image, loading, _ = ref
                    image.src = encoded
                    image.visible = True
                    loading.visible = False
                    thread_safe_ui.refresh(card)
                    painted = True
            # Pace 1-by-1 thumbnail paints on live UI loops so Flutter never
            # receives a burst of PNG decodes right as the tab opens.
            if painted and thread_safe_ui.has_ui_loop(page):
                time.sleep(0.035)

    def _update_thumb_window():
        """Keep artwork for the measured viewport and the first screen."""
        nonlocal thumb_window, loading_thumbs
        window = {}
        items = state["items"]
        if thumb_extent > 0 and items:
            stride = (_THUMB_WIDTH if thumb_column.horizontal else _THUMB_HEIGHT) + _THUMB_GAP
            max_offset = max(0, len(items) * stride - _THUMB_GAP - thumb_extent)
            offset = min(max(0, thumb_offset), max_offset)
            first = int(offset // stride)
            start = max(0, int((offset - _THUMB_OVERSCAN) // stride))
            stop = math.ceil((offset + thumb_extent + _THUMB_OVERSCAN) / stride)
            # Flutter rebuilds the list at offset zero when the tab is shown again.
            first_screen = min(start, math.ceil(thumb_extent / stride))
            # Prioritize the visible rows when a fast scroll jumps to an uncached area.
            for item in items[first:stop] + items[start:first] + items[:first_screen]:
                filename = item["filename"]
                window[filename] = thumb_refs[filename]

        for name, ref in thumb_window.items():
            if window.get(name) is ref:
                continue
            attempted_thumbs.discard(name)
            card, image, loading, _ = ref
            if thumb_refs.get(name) is ref and image.visible:
                image.src = _PLACEHOLDER
                image.visible = False
                loading.visible = True
                thread_safe_ui.refresh(card)
        thumb_window = window
        if not loading_thumbs and thumb_window.keys() - attempted_thumbs:
            loading_thumbs = True
            try:
                threading.Thread(target=_load_thumbnails, daemon=True,
                                 name="cubeon-screenshot-thumbnails").start()
            except RuntimeError:
                loading_thumbs = False

    def _thumb_resized(event):
        nonlocal thumb_extent
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            extent = event.width if thumb_column.horizontal else event.height
            if extent and math.isfinite(extent) and extent > 0:
                thumb_extent = extent
                _update_thumb_window()

    def _thumb_scrolled(event):
        nonlocal thumb_offset
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if math.isfinite(event.pixels) and event.pixels != thumb_offset:
                thumb_offset = event.pixels
                _update_thumb_window()

    thumb_column.on_size_change = _thumb_resized
    thumb_column.on_scroll = _thumb_scrolled

    def _render_list(items):
        old_items = {item["filename"]: item for item in state["items"]}
        state["items"] = items
        old_thumbs = dict(thumb_refs)
        thumb_refs.clear()
        thumb_column.controls.clear()
        if not items:
            previews.invalidate()
            state["selected"] = None
            selected_image.src = _PLACEHOLDER
            selected_image.visible = False
            selected_empty.visible = True
            placeholder_title.value = "No screenshots yet"
            placeholder_help.visible = True
            copy_button.disabled = delete_button.disabled = True
            thumbnails.visible = preview_caption.visible = False
            _update_thumb_window()
            thread_safe_ui.refresh(gallery_body)
            return

        thumbnails.visible = preview_caption.visible = True
        for item in items:
            filename = item["filename"]
            if old_items.get(filename) == item and filename in old_thumbs:
                ref = thumb_refs[filename] = old_thumbs[filename]
                thumb_column.controls.append(ref[3])
                continue
            image = preview_image(src=_PLACEHOLDER, width=88, height=52,
                                  fit=ft.BoxFit.COVER, visible=False)
            loading = ft.Text("?", size=16, color=TEXT_FAINT,
                              weight=ft.FontWeight.W_600)
            capture_name = _CAPTURE_NAME.fullmatch(item["name"])
            if capture_name:
                date, hour, minute = capture_name.groups()
                name = f"{hour}:{minute}"
            else:
                name, date = item["name"], item["date"].split("  ", 1)[0]
            card = ft.Container(
                content=ft.Row([
                    ft.Container(
                        content=ft.Stack([image, loading],
                                         alignment=ft.Alignment.CENTER),
                        width=88, height=52, bgcolor=SURFACE_HI,
                        border_radius=6, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        alignment=ft.Alignment.CENTER,
                    ),
                    ft.Column([
                        ft.Text(name, size=12, color=TEXT,
                                weight=ft.FontWeight.W_600, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(date, size=11, color=TEXT_DIM,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=3, expand=True, alignment=ft.MainAxisAlignment.CENTER),
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                width=_THUMB_WIDTH, height=_THUMB_HEIGHT, padding=6,
                bgcolor=SURFACE_MAX if filename == state["selected"] else None,
                border_radius=RADIUS, ink=False,
                tooltip=hover_hint(item['name']),
                on_click=lambda e, data=item: _select(data),
            )

            def hover(event, card=card, filename=filename):
                ft.context.disable_auto_update()
                with thread_safe_ui.TREE_LOCK:
                    card.bgcolor = (SURFACE_MAX if state["selected"] == filename else
                                    ROW_HOVER if str(event.data).lower() == "true" else None)
                    thread_safe_ui.refresh(card)

            card.on_hover = hover
            target = keyboard_target(card, item["name"])
            thumb_refs[filename] = (card, image, loading, target)
            thumb_column.controls.append(target)

        selected = next((item for item in items
                         if item["filename"] == state.get("selected")), None)
        if selected is not None and selected != old_items.get(selected["filename"]):
            state["selected"] = None
        _select_locked(selected or items[0])
        _update_thumb_window()
        thread_safe_ui.refresh(gallery_body)

    def _apply_scan(items):
        # Returning to the gallery keeps its selection and retained controls
        # when the inventory is unchanged.
        if not state["scanned"] or items != state["items"]:
            _render_list(items)
            state["scanned"] = True
        capture_count.value = (f"{len(items)} screenshot"
                               + ("s" if len(items) != 1 else "")) if items else ""
        thread_safe_ui.refresh(capture_count)
        _status()

    def _scan_failed(_error):
        _status("Couldn't scan screenshots. Try Refresh.")

    scans = BackgroundRefresh(lambda: store.list_screenshots(), _apply_scan,
                              name="cubeon-screenshot-scan", failed=_scan_failed)

    def _refresh(e=None, *, background=True):
        ft.context.disable_auto_update()
        try:
            if background:
                scans.request()
            else:
                items = store.list_screenshots()
                with thread_safe_ui.TREE_LOCK:
                    _apply_scan(items)
        except Exception as error:
            with thread_safe_ui.TREE_LOCK:
                _scan_failed(error)

    def _delete_selected(e=None):
        ft.context.disable_auto_update()
        filename = state.get("selected")
        if not filename:
            return
        item = next((x for x in state["items"] if x["filename"] == filename), None)
        if item is None:
            return

        def _cancel(_e=None):
            dialogs.close_dialog(page, confirm)

        def _confirm(_e=None):
            try:
                store.delete_screenshot(filename)
                with thread_safe_ui.TREE_LOCK:
                    if state.get("selected") == filename:
                        state["selected"] = None
                dialogs.close_dialog(page, confirm)
                _refresh()
            except Exception as ex:
                dialogs.show_snack(page, f"Couldn't delete screenshot: {ex}")

        confirm = ft.AlertDialog(
            modal=True,
            title=ft.Text("Delete screenshot?", color=TEXT),
            content=ft.Text(f"{item['name']} will be removed from Minecraft's screenshots folder.",
                            color=TEXT_DIM),
            actions=[
                ft.TextButton(i18n.t("Cancel"), on_click=_cancel),
                ft.TextButton(i18n.t("Delete"), on_click=_confirm,
                              style=ft.ButtonStyle(color=DANGER)),
            ],
        )
        dialogs.open_dialog(page, confirm)

    def _open_folder(e=None):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if folder_button.disabled:
                return
            filename = state.get("selected")
            folder_button.disabled = True
            thread_safe_ui.refresh(folder_button)

        def _finish(error=None):
            with thread_safe_ui.TREE_LOCK:
                folder_button.disabled = False
                thread_safe_ui.refresh(folder_button)
            if error is not None:
                dialogs.show_snack(page, f"Couldn't open folder: {error}")

        def _open():
            try:
                store.open_screenshots_folder(filename)
            except Exception as ex:
                _finish(ex)
            else:
                _finish()

        try:
            threading.Thread(target=_open, daemon=True,
                             name="cubeon-screenshot-folder").start()
        except Exception as ex:
            _finish(ex)

    folder_button = ft.IconButton(
        icon=ft.Icons.FOLDER_OPEN_ROUNDED, icon_color=TEXT_DIM,
        tooltip=hover_hint("Open screenshots folder"), on_click=_open_folder,
        data="screenshot-folder",
    )

    folder_button.width = folder_button.height = 34
    header_title = ft.Text(i18n.t("Screenshots"), size=24, color=TEXT, font_family=FONT_DISPLAY,
                           weight=ft.FontWeight.W_600, expand=True,
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    back = [ft.IconButton(
        icon=ft.Icons.ARROW_BACK_ROUNDED, icon_color=TEXT_DIM,
        width=34, height=34, tooltip=hover_hint(i18n.t("Back")), on_click=on_back,
        data="screenshots-back",
    )] if on_back is not None else [ft.Icon(ft.Icons.PHOTO_LIBRARY_OUTLINED,
                                          color=TEXT_DIM, size=20)]
    gallery_header = ft.Row([
        *back, header_title, capture_count,
        ft.IconButton(icon=ft.Icons.REFRESH_ROUNDED, icon_color=TEXT_DIM,
                      width=34, height=34, tooltip=hover_hint(i18n.t("Refresh")), on_click=_refresh,
                      data="screenshots-refresh"),
        folder_button,
    ], spacing=8, height=42, data="screenshots-toolbar")

    delete_button = ft.IconButton(
        icon=ft.Icons.DELETE_OUTLINE_ROUNDED, icon_color=DANGER,
        tooltip=hover_hint(i18n.t("Delete screenshot")), width=34, height=34,
        on_click=_delete_selected, data="screenshot-delete", disabled=True,
    )
    preview_canvas = ft.Container(
        ft.Stack([selected_image, ft.Container(selected_empty, alignment=ft.Alignment.CENTER)],
                 fit=ft.StackFit.EXPAND),
        expand=True,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        **card(padding=0, blur=GLASS_BLUR_SOFT),
    )
    preview_caption = ft.Row([
        ft.Column([selected_name, selected_meta], spacing=3, expand=True,
                  alignment=ft.MainAxisAlignment.CENTER),
        copy_button, delete_button,
    ], spacing=6, height=44, visible=False)
    gallery_body = ft.Container(
        expand=True,
        content=ft.Row([
            ft.Container(
                width=224, content=thumb_column,
                border=ft.Border(right=ft.BorderSide(1, BORDER)),
                padding=ft.Padding.only(right=12), visible=False,
            ),
            ft.Container(
                expand=True,
                content=ft.Column([preview_canvas, preview_caption], spacing=8, expand=True),
            ),
        ], spacing=16, expand=True),
    )

    gallery_tab = ft.Column(
        [gallery_header, gallery_body, status],
        spacing=12, expand=True, data="screenshot-gallery",
    )
    wide_body = gallery_body.content
    wide_body.vertical_alignment = ft.CrossAxisAlignment.STRETCH
    thumbnails, preview = wide_body.controls
    compact_body = ft.Column(spacing=8, expand=True,
                             horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    layout = {"compact": False}

    def layout_changed(event):
        nonlocal thumb_offset, thumb_extent
        ft.context.disable_auto_update()
        compact = float(event.width or 1000) < 680
        with thread_safe_ui.TREE_LOCK:
            if compact == layout["compact"]:
                return
            layout["compact"] = compact
            # Reuse the same preview and thumbnails. Small windows put the
            # image above a horizontal strip, leaving room for its actions.
            wide_body.controls.clear()
            compact_body.controls.clear()
            if compact:
                compact_body.controls.extend([preview, thumbnails])
            else:
                wide_body.controls.extend([thumbnails, preview])
            thumbnails.width = None if compact else 224
            thumbnails.height = 67 if compact else None
            thumbnails.padding = 0 if compact else ft.Padding.only(right=12)
            thumbnails.border = None if compact else ft.Border(right=ft.BorderSide(1, BORDER))
            capture_count.visible = not compact
            thumb_offset = thumb_extent = 0
            thumb_column.horizontal = compact
            gallery_body.content = compact_body if compact else wide_body
            _update_thumb_window()
            thread_safe_ui.refresh(gallery_tab)

    gallery_tab.on_size_change = layout_changed
    gallery_tab.size_change_interval = 100
    if initial_scan:
        _refresh(background=False)
    return gallery_tab, _refresh
