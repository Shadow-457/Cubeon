"""Artwork-led Play screen with a bottom-aligned launch footer."""
import flet as ft

from cubeon import thread_safe_ui


class PlayHome:
    FOOTER_WIDTH = 384

    def __init__(self, *, art, hero, title, action, actions, fps, progress=None):
        self.art = art
        self.title = title
        self.hero = hero
        self.tools = actions
        self._geometry = None
        footer_items = [c for c in (progress, action, fps) if c is not None]
        self.footer = ft.Container(
            ft.Column(
                footer_items, tight=True, spacing=6,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            width=self.FOOTER_WIDTH, data="play-footer",
        )
        footer_row = ft.Row([self.footer], alignment=ft.MainAxisAlignment.CENTER)
        self.header_row = ft.Row(
            [ft.Container(hero, expand=True), actions], spacing=20,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self.header = ft.Column([self.header_row], spacing=12, data="play-instance-header",
                                horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.hero_area = ft.Container(expand=True)
        self.body = ft.Column(
            [self.header, self.hero_area, footer_row], spacing=16,
            expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.host = ft.Container(self.body, left=0, top=0, right=0, bottom=0)
        self.root = ft.Stack([
            art,
            ft.Container(left=0, top=0, right=0, bottom=0,
                         gradient=ft.LinearGradient(
                             begin=ft.Alignment.TOP_CENTER,
                             end=ft.Alignment.BOTTOM_CENTER,
                             colors=["#00000000", "#10000000", "#58000000",
                                     "#BA000000", "#E0000000"],
                             stops=[0, .35, .60, .85, 1]),
                         ignore_interactions=True),
            ft.Container(left=0, top=0, right=0, height=180,
                         gradient=ft.LinearGradient(
                             begin=ft.Alignment.TOP_CENTER,
                             end=ft.Alignment.BOTTOM_CENTER,
                             colors=["#66000000", "#00000000"]),
                         ignore_interactions=True),
            self.host,
        ], expand=True, fit=ft.StackFit.EXPAND, data="play-home")

    def fit(self, width, height, *, viewport, art_inset, repaint=True):
        # Hidden native windows can report the 1x1 bootstrap viewport.
        if width < 160 or height < 160:
            return
        geometry = (width, height, viewport, art_inset)
        with thread_safe_ui.TREE_LOCK:
            if geometry == self._geometry:
                return
            self._geometry = geometry
            left, top = art_inset
            compact = width < 900 or height < 560
            narrow = width < 520
            padding = 16 if compact else 24
            self.art.left, self.art.top = -left, -top
            self.art.width, self.art.height = viewport
            self.host.padding = padding
            self.title.size = 26 if narrow else 36 if compact else 44
            header = [self.hero, self.tools] if narrow else [self.header_row]
            if self.header.controls != header:
                self.header.controls = header
            short = height < 360
            self.body.scroll = ft.ScrollMode.AUTO if short else None
            self.hero_area.expand = None if short else True
            self.hero_area.height = 8 if short else None
            self.footer.width = min(self.FOOTER_WIDTH, max(1, width - padding * 2))
        if repaint:
            thread_safe_ui.refresh(self.root)
