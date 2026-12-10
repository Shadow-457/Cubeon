"""Compact catalogue tiles with a lazy, width-aware native grid."""
import flet as ft
from cubeon import motion, thread_safe_ui
from cubeon.theme import RADIUS, attach_hover, BORDER, SURFACE, CARD_FILL, CARD_BORDER
from ui.chrome import PaneFade, SNAP, position_pane


# Frosted-glass tiles for tabs that sit on the blurred key art.
GLASS = ft.Colors.with_opacity(0.52, '#000000')
GLASS_DARK = ft.Colors.with_opacity(0.68, '#000000')
GLASS_HOVER = ft.Colors.with_opacity(0.36, '#000000')
GLASS_EDGE = ft.Colors.with_opacity(0.07, '#ffffff')
GLASS_FIELD = ft.Colors.with_opacity(0.45, '#000000')
GLASS_BLUR = ft.Blur(18, 18)

CARD_HEIGHT = 268  # browse cover cards (name, author, blurb, install)


def tile_grid(*, rows=False, cards=False, glass=False):
    grid = ft.GridView(runs_count=3, child_aspect_ratio=3.6, spacing=12,
                       run_spacing=12, expand=True, cache_extent=384,
                       build_controls_on_demand=True, padding=0)
    grid._tile_width = 1080
    grid._tile_height = 432
    grid._tile_mode = True
    grid._row_mode = rows
    grid._cards = cards
    grid._glass = glass
    grid.on_capacity_change = None

    def resized(event):
        ft.context.disable_auto_update()
        width = event.width
        height = event.height
        if not width or not height or (abs(width - grid._tile_width) < 1 and abs(height - grid._tile_height) < 1):
            return
        with thread_safe_ui.TREE_LOCK:
            previous = tile_capacity(grid)
            grid._tile_width = width
            grid._tile_height = height
            layout_tiles(grid, grid._tile_mode)
            capacity = tile_capacity(grid)
            if capacity != previous and grid.on_capacity_change:
                grid.on_capacity_change(capacity)
        thread_safe_ui.refresh(grid)

    grid.on_size_change = resized
    grid.size_change_interval = 100
    layout_tiles(grid)
    return grid


def layout_tiles(grid, compact=True):
    """Keep catalogue tiles 96 px and installed rows 76 px; notices span the viewport."""
    grid._tile_mode = compact
    width = grid._tile_width
    if getattr(grid, "_cards", False):
        # Cover cards: wide enough for a name + one line of blurb, three or
        # four to a row depending on the window.
        columns = max(2, int((width + 14) // 320))
        grid.runs_count = columns
        card_width = max(1.0, (width - 14 * (columns - 1)) / columns)
        grid.child_aspect_ratio = card_width / CARD_HEIGHT
        return
    columns = max(1, int((width + 12) // 352)) if compact and not grid._row_mode else 1
    grid.runs_count = columns
    height = (76 if grid._row_mode else 96) if compact else 400
    grid.child_aspect_ratio = max(1, (width - 12 * (columns - 1)) / columns) / height


def tile_capacity(grid):
    if getattr(grid, "_cards", False):
        columns = max(2, int((grid._tile_width + 14) // 320))
        rows = max(1, int((grid._tile_height + 14) // (CARD_HEIGHT + 14)))
        return min(100, columns * rows)
    columns = 1 if grid._row_mode else max(1, int((grid._tile_width + 12) // 352))
    rows = max(1, int((grid._tile_height + 12) // (88 if grid._row_mode else 108)))
    return min(100, columns * rows)


def loading_tiles(grid):
    """Reserve the same cells as real content, without a loading-only layout."""
    tiles = []
    for _ in range(tile_capacity(grid)):
        if getattr(grid, "_cards", False):
            tiles.append(ft.Container(
                content=ft.Column([
                    ft.Container(height=96, bgcolor=BORDER, border_radius=RADIUS),
                    ft.Container(height=12, bgcolor=BORDER, border_radius=RADIUS),
                    ft.Container(height=8, width=96, bgcolor=BORDER, border_radius=RADIUS),
                ], spacing=8),
                bgcolor=SURFACE, border_radius=RADIUS, padding=10,
                data='content-loading', ignore_interactions=True,
            ))
            continue
        tile = ft.Container(
            ft.Row([
                ft.Container(width=44, height=44, bgcolor=BORDER, border_radius=RADIUS),
                ft.Column([
                    ft.Container(height=12, bgcolor=BORDER, border_radius=RADIUS),
                    ft.Container(height=8, width=96, bgcolor=BORDER, border_radius=RADIUS),
                ], spacing=8, expand=True, alignment=ft.MainAxisAlignment.CENTER),
                ft.Container(width=104, height=30, bgcolor=BORDER, border_radius=RADIUS),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            data='content-loading', ignore_interactions=True,
        )
        tiles.append(style_tile(tile, SURFACE, BORDER, SURFACE,
                                height=76 if grid._row_mode else 96,
                                glass=getattr(grid, "_glass", False)))
    return tiles


def style_tile(tile, surface, border, hover, *, height=96, glass=False):
    if glass:
        surface, hover = GLASS, GLASS_HOVER
        # The shared artwork behind the catalogue is already blurred.
        tile.border = ft.border.Border.all(1, GLASS_EDGE)
    else:
        tile.border = ft.border.Border.all(1, border)
    tile.bgcolor = surface
    tile.border_radius = RADIUS
    tile.padding = ft.padding.Padding.symmetric(horizontal=14, vertical=12)
    tile.height = height
    tile.content.spacing = 14
    return attach_hover(tile, surface, hover)


def downloads_label(count):
    count = count or 0
    for unit, divisor in (("B", 1_000_000_000), ("M", 1_000_000), ("K", 1_000)):
        if count >= divisor:
            return f"{count / divisor:.1f}{unit}"
    return f"{count:,}"


def content_header(subtitle, view_action, *actions):
    """One toolbar layout for every retained content destination."""
    return ft.Row([ft.Container(subtitle, expand=True), view_action, *actions],
                  spacing=12, height=46, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def catalogue_views(browse, installed, *, fill=SURFACE):
    """Retain both grids and animate the selection in the shared viewport."""
    browse.visible = installed.visible = True
    browse_host = ft.Container(browse, expand=True, opacity=1, animate_opacity=SNAP)
    installed_host = ft.Container(installed, expand=True, opacity=0, animate_opacity=SNAP,
                                  ignore_interactions=True, disabled=True)
    position_pane(browse_host, True, animate=False)
    position_pane(installed_host, False, animate=False)
    fades = {view: PaneFade(fill) for view in ('browse', 'installed')}
    viewport = ft.Stack([browse_host, installed_host, *(fade.control for fade in fades.values())],
                        expand=True, fit=ft.StackFit.EXPAND)
    selected_view = 'browse'

    def select(view, *, animate=True):
        nonlocal selected_view
        if view == selected_view:
            return
        fades[selected_view].select(False, animate=False)
        fades[view].select(True, animate=animate)
        selected_view = view
        selected = browse_host if view == 'browse' else installed_host
        for host in (browse_host, installed_host):
            active = host is selected
            position_pane(host, active, animate=animate)
            host.ignore_interactions = not active
            host.disabled = not active
            # The incoming host rests at 0, so one update fades it in; the
            # outgoing host leaves instantly instead of dimming the glass.
            host.animate_opacity = motion.BASE if active and animate else SNAP
            host.opacity = int(active)
        thread_safe_ui.refresh(viewport)

    return viewport, browse_host, installed_host, select


def update_view_action(row, view, count, on_change, *, data, color, compact=False):
    """Update the same action control; refreshes never remount the toolbar."""
    destination = 'installed' if view == 'browse' else 'browse'
    if not row.controls:
        row.controls.append(ft.TextButton(data=data, width=154, height=40))
    button = row.controls[0]
    button.content = f'Installed ({count})' if destination == 'installed' else 'Browse'
    button.icon = ft.Icons.INVENTORY_2_OUTLINED if destination == 'installed' else ft.Icons.SEARCH_ROUNDED
    if compact:
        button.width, button.height = 140, 36
        button.style = ft.ButtonStyle(
            color=color, bgcolor='transparent',
            side=ft.BorderSide(1, 'transparent'),
            shape=ft.RoundedRectangleBorder(radius=RADIUS),
            padding=ft.padding.Padding.symmetric(horizontal=10),
            text_style=ft.TextStyle(size=12, weight=ft.FontWeight.W_600),
        )
    else:
        button.style = ft.ButtonStyle(color=color)
    button.on_click = lambda event: on_change(destination)
    thread_safe_ui.refresh(row)
