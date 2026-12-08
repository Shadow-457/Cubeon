"""
Cubeon - Play tab version management UI.

The Play tab's "manage my versions" surface used to be built inline in
``main()`` across ~350 lines: the Game-version button and its search dialog,
the instance list, and the rename/delete actions on the hero. This module
keeps that one concern in one place and lets ``cubeon/instances.py`` feed all
of it the same descriptor dict.

  * ``VersionPicker`` - the Game-version button plus a right-hand slide-in
    panel that lists installed instances with a configurable block/mob icon,
    and can switch to a
    three-step "New instance" setup: loader, Minecraft version, icon. Rows are
    tagged with the loader, client support, a snapshot badge and (online) the release date;
    a "Latest release" shortcut jumps straight to the current release.

The panel is deliberately NOT a dialog: a dialog dims the whole launcher and
stacks on top of whatever else is open. The Play tab's version controls belong
beside the hero, so they use the same non-modal sheet as the Account panel.
It is pure view code: it takes callbacks and descriptor dicts in and never
reaches for the config, the network or the game dir itself. That keeps it
cheap to unit-test and free of the import cycle that would come from importing
``launcher_core`` here.
"""
import threading

import flet as ft
from ui.image_memory import preview_image
from cubeon import i18n

from cubeon.theme import (
    hover_hint,
    RADIUS, RADIUS_LG, ACCENT, ACCENT_TINT, TEXT, TEXT_DIM,
    TEXT_FAINT, SURFACE, SURFACE_HI, BORDER, DANGER,
    FONT_MONO, FONT_DISPLAY, WARNING, section_label,
)
from cubeon import instances as instance_info
from cubeon import thread_safe_ui
from cubeon import instance_icons
from cubeon.cubeonfriends import client_support_status

BANNER_FADE_MS = 180
LOADER_ICON_SOURCES = {
    loader: f"loader-icons/{loader}.png"
    for loader in ("vanilla", "fabric", "quilt", "forge", "neoforge", "rust")
}


class VersionBanner:
    """Retain both image layers; fade only when the artwork source changes.

    Flet 0.86's AnimatedSwitcher assigns its child a UniqueKey on every
    rebuild, so unrelated overlay changes can restart the background fade.
    """

    def __init__(self, source="titleimg.jpg"):
        self.source = source or "titleimg.jpg"
        self._active = 0
        self._frames = [self._frame(self.source), self._frame(self.source, fade_layer=True)]
        self.control = ft.Stack(
            self._frames, fit=ft.StackFit.EXPAND, expand=True, data="play-banner",
        )

    @staticmethod
    def _frame(source, *, fade_layer=False):
        return ft.Image(
            src=source, fit=ft.BoxFit.COVER, gapless_playback=True,
            # Sample the original artwork at high quality as the viewport
            # changes; keep its full decode and retained image identity.
            filter_quality=ft.FilterQuality.HIGH,
            left=0, top=0, right=0, bottom=0,
            key="play-banner-fade" if fade_layer else "play-banner-base",
            opacity=0 if fade_layer else 1,
            animate_opacity=ft.Animation(BANNER_FADE_MS, ft.AnimationCurve.EASE_IN_OUT)
            if fade_layer else None,
        )

    def set_source(self, source):
        source = source or "titleimg.jpg"
        with thread_safe_ui.TREE_LOCK:
            if source == self.source:
                return False
            self.source = source
            self._active = 1 - self._active
            self._frames[self._active].src = source
            # The lower image stays opaque: fading the top layer in/out
            # gives a cross-fade without a blank or dark intermediate frame.
            self._frames[1].opacity = self._active
        thread_safe_ui.refresh(self.control)
        return True


def _chip(label, *, accent=False, danger=False):
    """A small mono tag used on picker rows and instance rows."""
    if danger:
        color, bg = DANGER, ft.Colors.with_opacity(0.14, DANGER)
    elif accent:
        color, bg = ACCENT, ACCENT_TINT
    else:
        color, bg = ft.Colors.with_opacity(0.82, TEXT), SURFACE_HI
    return ft.Container(
        content=ft.Text(label, size=11, color=color,
                        weight=ft.FontWeight.W_600, font_family=FONT_MONO),
        bgcolor=bg, border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(horizontal=8, vertical=4),
    )


def _group_header(text):
    return ft.Container(content=section_label(text),
                        padding=ft.padding.Padding.only(left=4, top=8, bottom=4))


class ClientSupportBadge(ft.Container):
    """Small capability check for installed cards, downloads and Play."""

    def __init__(self, version=None, loader=None):
        super().__init__(
            content=ft.Icon(ft.Icons.CHECK_CIRCLE_ROUNDED, size=16),
            width=18, height=20,
            alignment=ft.Alignment.CENTER,
            visible=False,
        )
        self.set_version(version, loader)

    def set_version(self, version, loader):
        status = client_support_status(version, loader)
        self.visible = status is not None
        self.data = "cubeon-client-" + (status or "unsupported")
        self.content.color = WARNING if status == "beta" else ACCENT
        self.tooltip = hover_hint("Cubeon Client supported · Beta" if status == "beta"
                                  else "Cubeon Client supported")


def format_release(value) -> str:
    """A short, sortable-looking date for the picker's right column.

    Accepts the ISO string Mojang ships (``2024-06-13T...``) or an epoch
    number; anything else is shown as-is. Empty for None.
    """
    if not value:
        return ""
    if isinstance(value, (int, float)):
        import time
        try:
            return time.strftime("%Y-%m-%d", time.localtime(value))
        except (OSError, ValueError):
            return ""
    text = str(value)
    return text[:10] if len(text) >= 10 else text


# =====================================================================
# VERSION PICKER - the Game-version button and its side panel
# =====================================================================
class VersionPicker:
    """The compact "Game version" button plus the slide-in panel behind it.

    The real ``ft.Dropdown`` stays the source of truth in ``main`` (dozens of
    paths read/write it); this only draws its face and the panel. The panel
    keeps its OWN filtered copy of the available list, so typing in the search
    box can never move the selection or start a download - a bug the previous
    inline implementation had.

    The panel has two modes:

      * ``installed`` - select-only cards with icon editing and on-disk size
        (walked off-thread), plus "New instance".
      * ``icons``     - 20 blocks or 20 mob heads for the chosen instance.
      * ``new``       - one setup step at a time: loader, compatible version,
        block/mob icon. Only the final Download & Play click commits.

    It replaces both the old ``AlertDialog`` picker and the separate Instances
    manager dialog: the Play tab's version controls are one non-modal surface.
    """

    PANEL_W = 440
    ANIM_MS = 260
    # Mounted squashed and parked off-screen, exactly like the Account panel:
    # one write opens it, so there is no start-value frame to flush.
    SQUASH = 0.04

    def __init__(self, page, *, get_selected, label_for, on_pick, on_browse_online,
                 get_instances=None, get_pack_name=None, on_open=None,
                 loaders=None, instance_exists=None, get_icon=None, on_set_icon=None,
                 get_supported_versions=None, on_create=None, on_upload_icon=None,
                 version_filters=None, get_reusable_versions=None, is_running=None,
                 on_change_fabric_loader=None):
        self.page = page
        self.get_selected = get_selected
        self.label_for = label_for or (lambda _v: None)
        self.on_pick = on_pick
        self.on_browse_online = on_browse_online
        self.get_instances = get_instances or (lambda: [])
        self.get_pack_name = get_pack_name
        self.on_open = on_open
        self.instance_exists = instance_exists
        self.get_reusable_versions = get_reusable_versions or (lambda _loader: {})
        self.is_running = is_running or (lambda _vid: False)
        self.on_change_fabric_loader = on_change_fabric_loader
        self._launch_choice = None
        self.get_icon = get_icon or (lambda _v: None)
        self.on_set_icon = on_set_icon
        self.on_upload_icon = on_upload_icon
        self.get_supported_versions = get_supported_versions
        self.on_create = on_create
        self._new_step = 1
        self._new_version = None
        self._new_icon = instance_icons.default()
        self._loader_versions = {}
        self._support_loading = False
        self._support_error = False
        self._support_generation = 0
        self._catalogue_loader = None
        self._icon_version = None
        self._icon_category = 'block'
        # (id, label) pairs. The loader is chosen here, while downloading a
        # NEW instance, and then belongs to that installation (2026-10-26).
        self.loaders = list(loaders or [("vanilla", "Vanilla")])
        self._default_install_loader = (
            "fabric" if any(lid == "fabric" for lid, label in self.loaders) else self.loaders[0][0])
        self._install_loader = self._default_install_loader

        self._entries: list = []
        self._online = False
        self._latest = None
        # Installed instances and a separate three-step creation flow.
        self._mode = "installed"
        self._offline = False
        self._loading = False

        self.label = ft.Text("No versions installed yet", size=14, color=TEXT_DIM,
                             font_family=FONT_MONO, expand=True)

        self.button = ft.Container(
            content=ft.Row(
                [self.label, ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, size=18,
                                     color=TEXT_DIM)],
                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            # Transparent fill: the frosted sheet this button is wrapped in on
            # the Play tab supplies the tint, so only one layer shows.
            bgcolor=ft.Colors.TRANSPARENT,
            border=ft.border.Border.all(1, BORDER),
            border_radius=RADIUS,
            height=48,
            padding=ft.padding.Padding.symmetric(horizontal=12),
            ink=False,
            tooltip=hover_hint("Pick a Minecraft version"),
            on_click=lambda e: self.open(),
        )

        self.filter_field = ft.TextField(
            hint_text="Filter versions... e.g. 1.20",
            border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
            bgcolor=SURFACE_HI, border_radius=RADIUS, height=44, text_size=13,
            content_padding=ft.padding.Padding.symmetric(horizontal=12, vertical=12),
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            on_change=lambda e: self.rebuild(),
            visible=False,  # only worth showing once there's a long online list
        )
        self.version_filters = ft.Column(
            [version_filters] if version_filters is not None else [],
            spacing=0, visible=False,
        )

        self.offline_notice = ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.WIFI_OFF_ROUNDED, color=TEXT_DIM, size=14),
                 ft.Text("Couldn't load versions. Try again in a moment.",
                         size=12, color=TEXT_DIM)],
                spacing=8,
            ),
            visible=False,
        )

        self.latest_chip = ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.STAR_ROUNDED, color=ACCENT, size=13),
                 ft.Text("Latest release", size=12, color=ACCENT,
                         weight=ft.FontWeight.W_600)],
                spacing=8,
            ),
            on_click=lambda e: self._pick(self._latest),
            ink=False,
            visible=False,
        )

        # The ONE way to create an instance: a clear button, not a text link.
        self.browse_link = ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.ADD_ROUNDED, color=ACCENT, size=16),
                 ft.Text(i18n.t("New instance"), size=13, color=ACCENT,
                         weight=ft.FontWeight.W_700)],
                spacing=8, tight=True,
            ),
            bgcolor=ACCENT_TINT, border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(horizontal=16, vertical=8),
            on_click=lambda e: self._browse(),
            ink=False,
        )
        self.back_link = ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.ARROW_BACK_ROUNDED, color=TEXT_DIM, size=14),
                 ft.Text(i18n.t("Back"), size=12.5, color=TEXT_DIM, weight=ft.FontWeight.W_600)],
                spacing=8, tight=True,
            ),
            padding=ft.padding.Padding.symmetric(horizontal=8, vertical=8),
            on_click=lambda e: self._back(),
            ink=False,
            visible=False,
        )

        # Install-time loader choice (2026-10-26): shown only in "New
        # instance" mode, because an installed instance's loader is fixed.
        self._loader_chips: dict[str, ft.Container] = {}
        self._loader_labels: dict[str, ft.Text] = {}
        loader_chip_row = ft.Column(spacing=8, tight=True,
                                   horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        loader_descriptions = {
            "vanilla": "Minecraft without a mod loader.",
            "fabric": "For Fabric mods.",
            "quilt": "For Quilt-compatible mods.",
            "forge": "For Forge mods and modpacks.",
            "neoforge": "For NeoForge mods and modpacks.",
            "rust": "Minecraft 26.3 only. Multiplayer servers are unavailable.",
        }
        for lid, label in self.loaders:
            title = ft.Text(label, size=14, color=TEXT, weight=ft.FontWeight.W_600)
            chip = ft.Container(
                content=ft.Row([
                    preview_image(LOADER_ICON_SOURCES.get(lid, LOADER_ICON_SOURCES["vanilla"]),
                                  width=36, height=36, fit=ft.BoxFit.CONTAIN,
                                  gapless_playback=True),
                    ft.Column([
                        title,
                        ft.Text(loader_descriptions.get(lid, "Use mods made for this loader."),
                                size=11.5, color=TEXT_DIM),
                    ], spacing=4, tight=True, expand=True),
                ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                data=f"install-loader-{lid}",
                bgcolor=ACCENT_TINT if lid == self._install_loader else SURFACE_HI,
                border=ft.border.Border.all(
                    1, ACCENT if lid == self._install_loader else BORDER),
                border_radius=RADIUS,
                padding=ft.padding.Padding.symmetric(horizontal=16, vertical=12),
                ink=False,
                on_click=lambda e, k=lid: self._set_install_loader(k),
            )
            self._loader_chips[lid] = chip
            self._loader_labels[lid] = title
            loader_chip_row.controls.append(chip)
        self.loader_row = ft.Column(
            [
                loader_chip_row,
            ],
            spacing=8, visible=False, expand=True, scroll=ft.ScrollMode.AUTO,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.loader_hint = ft.Text(
            "Minecraft without a mod loader.", size=11, color=TEXT_DIM)
        self.version_heading = ft.Text(
            "Choose a Minecraft version", size=10.5, color=TEXT_DIM,
            weight=ft.FontWeight.W_600, visible=False)
        self.install_hint = ft.Text(
            "Select a version, then press Download & Play.",
            size=11, color=TEXT_DIM, visible=False)
        self.retry_link = ft.TextButton(
            i18n.t("Retry"), on_click=lambda e: self._load_versions(), visible=False)
        self.step_label = ft.Text("", size=11, color=ACCENT, visible=False)
        self.next_button = ft.FilledButton(
            "Choose version", on_click=lambda e: self._next(), visible=False,
            data="new-instance-next")

        # Bounded lazy viewport: the panel is a long list, and building every
        # row at once made opening it visibly hitch on a big install set.
        self.list = ft.ListView([], spacing=4, scroll=ft.ScrollMode.AUTO,
                                expand=True, cache_extent=320,
                                build_controls_on_demand=True)

        self.title = ft.Text("Instances", size=22, color=TEXT,
                             font_family=FONT_DISPLAY, expand=True)
        self.custom_icon_preview = preview_image(src='', width=28, height=28, fit=ft.BoxFit.CONTAIN,
                                           tooltip=hover_hint('Custom icon'), visible=False)
        self.icon_upload = ft.IconButton(
            icon=ft.Icons.UPLOAD_ROUNDED, icon_size=16, icon_color=TEXT_DIM,
            width=32, height=32, tooltip=hover_hint('Upload custom icon'), data='instance-icon-upload',
            on_click=lambda e: self._upload_icon(), visible=callable(on_upload_icon),
        )
        self.icon_categories = ft.Row([
            ft.TextButton(i18n.t('Blocks'), on_click=lambda e: self._change_icon_category('block')),
            ft.TextButton(i18n.t('Mob heads'), on_click=lambda e: self._change_icon_category('mob')),
            ft.Container(expand=True), self.custom_icon_preview, self.icon_upload,
        ], visible=False, spacing=8)
        self.subtitle = ft.Text(
            "Switch, rename, or remove an installed instance.",
            size=11.5, color=TEXT_DIM,
        )
        self.instance_actions = ft.Row([], spacing=6, visible=False,
                                       data="version-instance-actions")

        # --- the sheet itself (same choreography as the Account panel) -----
        self.scrim = ft.Container(
            bgcolor=ft.Colors.with_opacity(0.55, "#000000"),
            left=0, top=0, right=0, bottom=0,
            opacity=0, visible=False, ink=False,
            data="versions-scrim",
            on_click=lambda e: self.close(),
            animate_opacity=ft.Animation(200),
        )
        self.panel = ft.Container(
            bgcolor=SURFACE,
            width=self.PANEL_W,
            top=0, bottom=0,
            right=-self.PANEL_W,
            data="versions-panel",
            animate_position=ft.Animation(self.ANIM_MS,
                                          ft.AnimationCurve.EASE_OUT_CUBIC),
            animate_scale=ft.Animation(self.ANIM_MS,
                                       ft.AnimationCurve.EASE_OUT_CUBIC),
            scale=ft.Scale(scale_x=1, scale_y=self.SQUASH,
                           alignment=ft.Alignment.TOP_RIGHT),
            border_radius=ft.BorderRadius(top_left=RADIUS, top_right=0,
                                          bottom_left=RADIUS, bottom_right=0),
            shadow=ft.BoxShadow(
                blur_radius=16,
                color=ft.Colors.with_opacity(0.45, "#000000"),
                offset=ft.Offset(-8, 0),
            ),
            padding=ft.padding.Padding.only(left=24, right=24, top=24, bottom=24),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            self.title,
                            ft.IconButton(
                                icon=ft.Icons.CLOSE_ROUNDED, icon_size=20,
                                icon_color=TEXT_DIM, tooltip=hover_hint(i18n.t("Close")),
                                on_click=lambda e: self.close(),
                            ),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.subtitle,
                    self.instance_actions,
                    self.step_label,
                    ft.Container(height=8),
                    self.filter_field,
                    self.version_filters,
                    self.loader_row,
                    self.offline_notice,
                    self.retry_link,
                    self.version_heading,
                    self.icon_categories,
                    self.list,
                    self.install_hint,
                    ft.Container(height=8),
                    ft.Row(
                        [self.back_link, self.latest_chip,
                         ft.Container(expand=True), self.browse_link, self.next_button],
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=8,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

        # `ScrollPage` in the scrolling test has no overlay; a real page does.
        overlay = getattr(page, "overlay", None)
        if overlay is not None:
            overlay.extend([self.scrim, self.panel])

    # -- state fed in by main -----------------------------------------
    def set_source(self, entries, *, online, latest=None):
        """Replace the list this panel filters and rebuild its rows.

        No ``page.update()`` here on purpose: callers may be mid-paint, and the
        panel usually isn't even open yet. ``open()`` / ``rebuild()`` flush.
        """
        self._entries = list(entries or [])
        self._online = bool(online)
        self._latest = latest
        self._offline = False
        self._loading = False
        self.offline_notice.visible = False
        self._apply_mode()
        if self._mode == "new":
            self._render_new()
        elif self._mode == "icons":
            self._render_icons()
        elif self.is_open():
            # An install/delete finished while the sheet was open: keep the
            # installed rows in step instead of waiting for the next reopen.
            self._render_installed()
            thread_safe_ui.refresh(self.list)

    def set_offline(self):
        """The online fetch failed: say so and hide the filter."""
        if self._install_loader == "rust":
            return
        self._offline = True
        self._loading = False
        self._apply_mode()
        self.filter_field.visible = False
        self.latest_chip.visible = False
        if self._mode == "new":
            self._render_new()
            thread_safe_ui.refresh(self.panel)

    def sync_label(self):
        """Mirror the dropdown's current value onto the button's label."""
        val = self.get_selected()
        label = self.label_for(val) if val else None
        self.label.value = (label or val or "No versions installed yet")
        self.label.color = TEXT if (label or val) else TEXT_DIM
        thread_safe_ui.refresh(self.button)

    # -- interaction ---------------------------------------------------
    def _apply_mode(self):
        self.instance_actions.visible = self._mode == "installed" and bool(self.instance_actions.controls)
        native = self._install_loader == "rust"
        new = self._mode == "new"
        versions = new and self._new_step == 2
        icons = self._mode == "icons" or (new and self._new_step == 3)
        if new:
            reusable = self._new_version in self.get_reusable_versions(self._install_loader)
            self.title.value = i18n.t('New instance')
            self.step_label.value = f"Step {self._new_step} of 3 · " + {
                1: "Loader", 2: "Minecraft version", 3: "Instance icon"}[self._new_step]
            loader = dict(self.loaders).get(self._install_loader, self._install_loader)
            self.subtitle.value = {
                1: "Choose the loader your mods need.",
                2: ("Minecraft 26.3 only. Multiplayer servers are unavailable." if native
                    else f"{loader} · Choose a Minecraft version."),
                3: f"{loader} · Minecraft {self._new_version}",
            }[self._new_step]
            self.next_button.content = {
                1: "Choose version", 2: "Choose icon",
                3: "Create & Play" if reusable else "Download & Play"}[self._new_step]
            self.next_button.disabled = bool(
                self._new_step > 1 and not self._new_version
                or self._new_step == 2 and not reusable and (
                    self._loading or self._support_loading or self._offline or self._support_error))
        elif icons:
            self.title.value = i18n.t('Choose icon')
            self.subtitle.value = 'Pick a block, mob head or custom image.'
        else:
            self.title.value = 'Launch another' if self._launch_choice else 'Instances'
            self.subtitle.value = ('Pick an instance to start.' if self._launch_choice
                                   else 'Switch instances or choose their icons.')
        self.icon_categories.visible = icons
        self.step_label.visible = new
        self.next_button.visible = new
        self.list.visible = not new or self._new_step != 1
        self.filter_field.visible = bool(versions and not native and (
            (self._online and not self._offline) or self.get_reusable_versions(self._install_loader)))
        self.version_filters.visible = bool(versions and not native and self.version_filters.controls)
        self.loader_row.visible = bool(new and self._new_step == 1)
        self.version_heading.visible = False
        self.install_hint.visible = bool(versions and native)
        if native:
            self.install_hint.value = "1000 FPS target. Actual performance depends on hardware and settings."
        self.retry_link.visible = bool(versions and (self._offline or self._support_error))
        self.latest_chip.visible = bool(versions and not native and self._online and self._latest)
        self.back_link.visible = new or icons
        self.browse_link.visible = not new and not icons
        self.offline_notice.visible = bool(versions and (self._offline or self._support_error))

    def _set_install_loader(self, loader_id):
        """Choose the loader for the NEXT download only (2026-10-26)."""
        if loader_id not in self._loader_chips:
            return
        if loader_id == self._install_loader and self._new_version:
            return
        self._install_loader = loader_id
        self._new_version = None
        self._new_icon = instance_icons.default(loader_id)
        self._icon_category = 'mob' if self._new_icon.startswith('mob-') else 'block'
        self.loader_hint.value = {
            "vanilla": "Minecraft without a mod loader.",
            "fabric": "For Fabric mods.",
            "quilt": "For Quilt-compatible mods.",
            "forge": "For Forge mods and modpacks.",
            "neoforge": "For NeoForge mods and modpacks.",
            "rust": "Minecraft 26.3 only. Multiplayer servers are unavailable.",
        }.get(loader_id, "Use mods made for this loader.")
        for lid, chip in self._loader_chips.items():
            active = lid == loader_id
            chip.bgcolor = ACCENT_TINT if active else SURFACE_HI
            chip.border = ft.border.Border.all(1, ACCENT if active else BORDER)
            self._loader_labels[lid].color = ACCENT if active else TEXT
            self._loader_labels[lid].weight = (ft.FontWeight.W_700 if active
                                              else ft.FontWeight.W_600)
        thread_safe_ui.refresh(self.loader_row)
        if self._mode == "new":
            if self._new_step == 2:
                self._load_versions()
            else:
                self._apply_mode()
                thread_safe_ui.refresh(self.panel)

    def _back(self):
        if self._mode == "new" and self._new_step > 1:
            self._new_step -= 1
            self._apply_mode()
            self._render_new()
            thread_safe_ui.refresh(self.panel)
            return
        self._mode = "installed"
        self.filter_field.value = ""
        self._offline = False
        self.offline_notice.visible = False
        self._apply_mode()
        self._render_installed()
        thread_safe_ui.refresh(self.panel)

    def is_open(self) -> bool:
        return self.panel.right == 0

    def open(self, *, launch_choice=None):
        if self.on_open:
            try:
                self.on_open()
            except Exception:
                pass
        self._mode = "installed"
        self._launch_choice = launch_choice
        self.filter_field.value = ""
        self._offline = False
        self.offline_notice.visible = False
        self._set_install_loader(self._default_install_loader)
        self._apply_mode()
        self.sync_label()
        self._render_installed()
        self.scrim.visible = True
        self.scrim.opacity = 1
        self.panel.right = 0
        self.panel.scale = ft.Scale(scale_x=1, scale_y=1,
                                    alignment=ft.Alignment.TOP_RIGHT)
        # Per-control diff, not page.update(): a whole-page update re-syncs
        # every mounted tab and is what made the old dialogs feel heavy.
        thread_safe_ui.refresh(self.scrim)
        thread_safe_ui.refresh(self.panel)

    def close(self, e=None):
        self._launch_choice = None
        self.panel.right = -self.PANEL_W
        self.panel.scale = ft.Scale(scale_x=1, scale_y=self.SQUASH,
                                    alignment=ft.Alignment.TOP_RIGHT)
        self.scrim.opacity = 0

        def _retire_scrim():
            # If the panel was reopened inside the fade window, the scrim is
            # legitimately visible again - hiding it would leave an open panel
            # with no dim and no click-catcher.
            try:
                with thread_safe_ui.TREE_LOCK:
                    if self.panel.right != -self.PANEL_W:
                        return
                    self.scrim.visible = False
                    # Retire animated icons after the close animation; the
                    # mounted panel keeps its existing slide choreography.
                    self.list.visible = False
                    self.icon_categories.visible = False
                    thread_safe_ui.refresh(self.scrim)
                    thread_safe_ui.refresh(self.list)
                    thread_safe_ui.refresh(self.icon_categories)
            except Exception:
                pass  # a late scrim hide must never surface as an error

        timer = threading.Timer(0.25, _retire_scrim)
        timer.daemon = True
        timer.start()
        thread_safe_ui.refresh(self.scrim)
        thread_safe_ui.refresh(self.panel)

    def rebuild(self):
        if self._mode == "new":
            self._render_new()
        elif self._mode == 'icons':
            self._render_icons()
        else:
            self._render_installed()
        thread_safe_ui.refresh(self.list)

    def refresh_rows(self):
        """Re-draw the installed rows while the panel is on screen.

        Called after Rename/Delete (including actions taken from a panel row):
        the panel stays mounted, so without this it would keep showing the old
        name or the instance that was just removed.
        """
        if not self.is_open() or self._mode != "installed":
            return
        try:
            self._render_installed()
        except Exception:
            pass
        thread_safe_ui.refresh(self.list)

    def _browse(self):
        self._mode = "new"
        self._new_step = 1
        self._new_version = None
        self._set_install_loader(self._default_install_loader)
        self.filter_field.value = ""
        self._load_versions()

    def _load_versions(self):
        self._catalogue_loader = self._install_loader
        if self._install_loader == "rust":
            self._support_generation += 1
            self._loading = self._offline = self._support_error = self._support_loading = False
            self._apply_mode()
            self._render_new()
            thread_safe_ui.refresh(self.panel)
            return
        self._loading = True
        self._offline = False
        self._support_error = False
        self._support_generation += 1
        generation, loader = self._support_generation, self._install_loader
        self._support_loading = bool(loader != "vanilla" and self.get_supported_versions
                                     and loader not in self._loader_versions)
        self._apply_mode()
        self._render_new()
        thread_safe_ui.refresh(self.panel)
        if self.on_browse_online:
            self.on_browse_online()
        else:
            self._loading = False
        if self._support_loading:
            def fetch_support():
                try:
                    supported = set(self.get_supported_versions(loader))
                except Exception:
                    supported = None
                with thread_safe_ui.TREE_LOCK:
                    if generation != self._support_generation:
                        return
                    self._support_loading = False
                    self._support_error = supported is None
                    if supported is not None:
                        self._loader_versions[loader] = supported
                    self._apply_mode()
                    self.rebuild()
                    thread_safe_ui.refresh(self.panel)
            threading.Thread(target=fetch_support, daemon=True,
                             name="instance-loader-versions").start()

    def _next(self):
        if self._mode != "new":
            return
        if self._new_step == 1:
            self._new_step = 2
            if (self._catalogue_loader != self._install_loader
                    or self._offline or self._support_error):
                self._load_versions()
            else:
                self._apply_mode()
                self._render_new()
                thread_safe_ui.refresh(self.panel)
        elif self._new_step == 2:
            if self.next_button.disabled or not self._new_version:
                return
            self._new_step = 3
            self._apply_mode()
            self._render_icons()
            thread_safe_ui.refresh(self.panel)
        elif self._new_version:
            # Nothing is selected/downloaded in main until this final click.
            if self.on_create:
                if self.on_create(self._new_version, self._install_loader, self._new_icon) is False:
                    return
                self.close()
                self._mode = "installed"  # ignore a queued second Finish click
            else:
                self._commit_pick(self._new_version, self._install_loader)

    def _pick(self, key):
        if not key:
            return
        if self._mode == "new":
            if self._new_step != 2 or not any(e["id"] == key for e in self._available_entries()):
                return
            self._new_version = key
            self._apply_mode()
            self._render_new()
            thread_safe_ui.refresh(self.panel)
            return
        self._commit_pick(key)

    def _commit_pick(self, key, install_loader=None):
        # Only a NEW download carries a loader choice. Installed instances
        # keep the loader they were created with.
        launch_choice = self._launch_choice
        if launch_choice and self.is_running(key):
            return
        self.close()
        if self.on_pick:
            if install_loader and install_loader != "vanilla":
                self.on_pick(key, install_loader)
            else:
                self.on_pick(key)
        if launch_choice:
            launch_choice()

    # -- rows ----------------------------------------------------------
    def _open_icons(self, version_id):
        if not callable(self.on_set_icon):
            return
        with thread_safe_ui.TREE_LOCK:
            self._icon_version = version_id
            self._mode = 'icons'
            current = self.get_icon(version_id)
            self._icon_category = 'mob' if isinstance(current,str) and current.startswith('mob-') else 'block'
            self._apply_mode()
            self._render_icons()
        thread_safe_ui.refresh(self.panel)

    def _change_icon_category(self, category):
        with thread_safe_ui.TREE_LOCK:
            self._icon_category = category
            self._render_icons()
        thread_safe_ui.refresh(self.list)
        thread_safe_ui.refresh(self.icon_categories)

    def _choose_icon(self, icon_id):
        if self._mode == "new" and self._new_step == 3:
            if instance_icons.valid(icon_id):
                with thread_safe_ui.TREE_LOCK:
                    self._new_icon = icon_id
                    self._render_icons()
                    thread_safe_ui.refresh(self.list)
                    thread_safe_ui.refresh(self.icon_categories)
            return
        if not instance_icons.valid(icon_id) or not self._icon_version:
            return
        with thread_safe_ui.TREE_LOCK:
            if self.on_set_icon(self._icon_version,icon_id) is False:
                return
            self._back()
        thread_safe_ui.refresh(self.panel)

    def _icon_target(self):
        return (self._mode, self._icon_version, self._new_step, self._new_version, self._install_loader)

    def _upload_icon(self):
        if (not callable(self.on_upload_icon) or self.icon_upload.disabled or not self.is_open()
                or not (self._mode == 'icons' or self._mode == 'new' and self._new_step == 3)):
            return
        with thread_safe_ui.TREE_LOCK:
            target = self._icon_target()
            self.icon_upload.disabled = True
            thread_safe_ui.refresh(self.icon_upload)

        def finished(icon_id):
            with thread_safe_ui.TREE_LOCK:
                self.icon_upload.disabled = False
                thread_safe_ui.refresh(self.icon_upload)
                if icon_id and self.is_open() and target == self._icon_target():
                    self._choose_icon(icon_id)

        try:
            self.on_upload_icon(finished)
        except Exception:
            finished(None)
            raise

    def _render_icons(self):
        current = self._new_icon if self._mode == "new" else self.get_icon(self._icon_version)
        self.custom_icon_preview.visible = instance_icons.is_custom(current)
        self.custom_icon_preview.src = instance_icons.source(current) if self.custom_icon_preview.visible else ''
        for button, category in zip(self.icon_categories.controls, ('block', 'mob')):
            active = category == self._icon_category
            button.style = ft.ButtonStyle(color=ACCENT if active else TEXT_DIM,
                                          bgcolor=ACCENT_TINT if active else 'transparent')
        tiles=[]
        for icon in instance_icons.CATALOG:
            if icon['category'] != self._icon_category:
                continue
            active = current == icon['id']
            tiles.append(ft.Container(
                data='instance-icon-option-' + icon['id'],
                content=ft.Column([
                    preview_image(src=icon['src'],width=56,height=64,fit=ft.BoxFit.CONTAIN),
                    ft.Text(icon['name'],size=10,color=ACCENT if active else TEXT_DIM,
                            max_lines=1,overflow=ft.TextOverflow.ELLIPSIS),
                ],spacing=4,horizontal_alignment=ft.CrossAxisAlignment.CENTER,tight=True),
                expand=True,bgcolor=ACCENT_TINT if active else SURFACE_HI,
                border=ft.border.Border.all(1,ACCENT if active else BORDER),
                border_radius=RADIUS,padding=8,tooltip=hover_hint(icon['name']),ink=False,
                on_click=lambda e,key=icon['id']:self._choose_icon(key),
            ))
        self.list.controls[:] = [ft.Row(tiles[i:i+4],spacing=8) for i in range(0,len(tiles),4)]

    def _installed_row(self, inst, selected):
        """Select-only card with a bundled SVG icon and a separate edit click.

        Rename and Delete live on Play. Opening this list never fetches art.
        """
        vid = inst["id"]
        name = inst.get("display_name") or vid
        base = inst.get("base_version") or ""
        loader = inst.get("loader") or "vanilla"
        loader_label = inst.get("loader_label") or "Vanilla"
        if inst.get("incomplete") and name.endswith(" (incomplete)"):
            name = name[:-len(" (incomplete)")]
        # A plain install's display name is just its id ("26.3"); the card
        # reads "Minecraft 26.3" like the reference. A loader/pack/renamed
        # instance keeps its own name.
        title = name
        if not base or name.strip().lower() in {
                str(vid).lower(), str(base).lower()}:
            title = f"Minecraft {base or vid}"
        pack = ""
        if self.get_pack_name:
            try:
                pack = self.get_pack_name(vid) or ""
            except Exception:
                pack = ""
        # "FastClient + Fabric 1.21.11": the pack (when there is one), then the
        # loader and base version. Vanilla keeps it to "Vanilla 1.21.11".
        subtitle = " + ".join(
            part for part in (pack, f"{loader_label} {base}".strip()) if part)

        meta_bits = []
        n = inst.get("mod_count") or 0
        if n:
            meta_bits.append(f"{n} mod" + ("s" if n != 1 else ""))
        played = instance_info.relative_time(inst.get("last_played"))
        if played:
            meta_bits.append(f"played {played}")

        size_text = ft.Text("\u2026", size=10.5, color=TEXT_FAINT,
                            font_family=FONT_MONO)

        thumb = preview_image(src=instance_icons.source(self.get_icon(vid),loader=loader),
                         fit=ft.BoxFit.CONTAIN,width=104,height=118)
        edit = ft.IconButton(icon=ft.Icons.EDIT_ROUNDED,icon_size=16,icon_color=TEXT_DIM,
                             tooltip=hover_hint(i18n.t('Choose icon')),data='instance-icon-edit-' + vid,
                             on_click=lambda e,v=vid:self._open_icons(v),
                             visible=callable(self.on_set_icon) and self._launch_choice is None,
                             right=4,top=4)
        art_controls = [
            ft.Container(content=thumb, alignment=ft.Alignment.CENTER,
                         left=0, right=0, top=0, bottom=0),
            edit,
        ]
        running = self.is_running(vid)
        if (loader == "fabric" and base and not inst.get("incomplete")
                and self.on_change_fabric_loader and self._launch_choice is None):
            art_controls.append(ft.IconButton(
                icon=ft.Icons.TUNE_ROUNDED, icon_size=16, icon_color=TEXT_DIM,
                tooltip=hover_hint(i18n.t("Change Fabric loader version")),
                data=f"instance-fabric-loader-{vid}", left=4, top=4, disabled=running,
                on_click=lambda e: self.on_change_fabric_loader(vid, base),
            ))
        art = ft.Container(
            # Keep the card's square region while centering the smaller icon.
            aspect_ratio=1.0,
            bgcolor=SURFACE,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.Stack(art_controls),
        )

        selected_chip = ft.Container(
            content=ft.Text("selected", size=9, color=ACCENT,
                            weight=ft.FontWeight.W_700,
                            font_family=FONT_MONO),
            bgcolor=ACCENT_TINT,
            border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(horizontal=8, vertical=4),
            visible=selected,
        )
        return ft.Container(
            data=f"version-panel-row-{vid}",
            content=ft.Column(
                [
                    art,
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(
                                            title, size=14, color=TEXT,
                                            weight=ft.FontWeight.W_700,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS,
                                            expand=True),
                                        selected_chip,
                                        _chip("running", accent=True) if running
                                        else ft.Container(visible=False),
                                        _chip("incomplete", danger=True)
                                        if inst.get("incomplete")
                                        else ft.Container(visible=False),
                                    ],
                                    spacing=8,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                                ft.Row([
                                    ft.Text(subtitle, size=11, color=TEXT_DIM,
                                            max_lines=1, expand=True,
                                            overflow=ft.TextOverflow.ELLIPSIS),
                                    ClientSupportBadge(base or vid, loader),
                                ], spacing=6),
                                ft.Row(
                                    [ft.Text("  \u00b7  ".join(meta_bits),
                                             size=10.5, color=TEXT_FAINT,
                                             font_family=FONT_MONO,
                                             max_lines=1,
                                             overflow=ft.TextOverflow.ELLIPSIS,
                                             expand=True),
                                     size_text],
                                    spacing=8,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                            ],
                            spacing=4, tight=True,
                        ),
                        padding=ft.padding.Padding.symmetric(
                            horizontal=12, vertical=8),
                    ),
                ],
                spacing=0,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            bgcolor=ACCENT_TINT if selected else SURFACE_HI,
            border=ft.border.Border.all(1, ACCENT if selected else BORDER),
            border_radius=RADIUS_LG,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ink=False,
            expand=True,
            on_click=(None if self._launch_choice and running else
                      lambda e, v=vid: self._pick(v)),
        ), size_text, inst

    def _render_installed(self):
        """Re-draw the installed list from the LIVE instance listing."""
        try:
            listing = self.get_instances() or []
        except Exception:
            listing = []
        selected = self.get_selected()
        cards, size_slots = [], []
        for inst in listing:
            row, size_text, meta = self._installed_row(
                inst, inst["id"] == selected)
            cards.append(row)
            size_slots.append((inst["id"], meta.get("folder") or inst["id"],
                               size_text))
        if cards:
            # Two square art cards per row, like the reference grid. The
            # placeholder keeps a lone last card at half width instead of
            # stretching it across the panel.
            if len(cards) % 2:
                cards.append(ft.Container(expand=True))
            rows = [ft.Row(cards[i:i + 2], spacing=12,
                           vertical_alignment=ft.CrossAxisAlignment.START)
                    for i in range(0, len(cards), 2)]
        else:
            rows = [ft.Container(
                content=ft.Text(
                    "No instances yet. Press \u201cNew instance\u201d to add one.",
                    size=12, color=TEXT_DIM),
                padding=ft.padding.Padding.symmetric(horizontal=12, vertical=16))]
        with thread_safe_ui.TREE_LOCK:
            self.list.controls[:] = rows
        if size_slots:
            threading.Thread(target=self._fill_sizes, args=(size_slots,),
                             daemon=True, name="ux-instance-sizes").start()

    def _row(self, entry, selected):
        text = entry.get("text") or entry.get("id") or ""
        chips = []
        if entry.get("incomplete"):
            chips.append(_chip("incomplete", danger=True))
        elif entry.get("loader") and entry["loader"] != "vanilla":
            chips.append(_chip(entry.get("loader_label") or entry["loader"],
                               accent=True))
        if entry.get("type") == "snapshot":
            chips.append(_chip("snapshot"))
        date = format_release(entry.get("release_time"))
        tail = [ft.Text(date, size=10.5, color=TEXT_FAINT,
                        font_family=FONT_MONO)] if date else []
        header = ft.Row(
                [
                    ft.Icon(ft.Icons.CHECK_ROUNDED if selected else ft.Icons.CIRCLE,
                            size=12, color=ACCENT if selected else "transparent"),
                    ft.Text(text, size=13, expand=True,
                            color=TEXT if selected else TEXT_DIM,
                            weight=ft.FontWeight.W_600 if selected else ft.FontWeight.W_400),
                    ClientSupportBadge(entry.get("id"), self._install_loader),
                    *chips,
                    *tail,
                ],
                spacing=8,
            )
        return ft.Container(
            content=header,
            bgcolor=ACCENT_TINT if selected else None,
            border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(horizontal=12, vertical=8),
            ink=False,
            on_click=lambda e, k=entry.get("id"): self._pick(k),
            animate=100,
        )

    def _available_entries(self):
        if self._install_loader == "rust":
            if self.instance_exists and self.instance_exists("rust", "26.3"):
                return []
            return [{"id": "26.3", "text": "Minecraft 26.3", "loader": "rust",
                     "loader_label": "Rust · Beta", "type": "release"}]
        query = (self.filter_field.value or "").strip().lower()

        def matches(e):
            if not query:
                return True
            return (query in (e.get("id") or "").lower()
                    or query in (e.get("text") or "").lower())

        supported = self._loader_versions.get(self._install_loader)
        reusable = self.get_reusable_versions(self._install_loader)
        online_entries = (self._entries if not (self._loading or self._support_loading
                                                or self._offline or self._support_error)
                          else [])
        entries = {e["id"]: e for e in online_entries
                   if e.get("loader", "vanilla") == "vanilla"
                   and (supported is None or e["id"] in supported)}
        for vid in reusable:
            entries.setdefault(vid, {"id": vid, "text": f"Minecraft {vid}"})
        return [entry for entry in entries.values() if matches(entry)]

    def _render_new(self):
        # A foreground Next/Back can race a catalogue/support completion.
        # Protect the loading snapshot and row construction together so an
        # older loading render cannot overwrite the completed worker's rows.
        with thread_safe_ui.TREE_LOCK:
            self._render_new_locked()

    def _render_new_locked(self):
        if self._new_step == 1:
            self.list.controls[:] = []
            return
        if self._new_step == 3:
            self._render_icons()
            return
        query = (self.filter_field.value or "").strip().lower()
        available = self._available_entries()
        self.latest_chip.visible = bool(
            not self._loading and not self._support_loading and not self._support_error
            and not self._offline and self._latest
            and any(e["id"] == self._latest for e in available))
        rows = [self._row(e, e["id"] == self._new_version) for e in available]
        if self._loading or self._support_loading:
            rows.append(ft.Container(
                content=ft.Row([
                    ft.ProgressRing(width=18, height=18, stroke_width=2, color=ACCENT),
                    ft.Text("Loading compatible versions…", color=TEXT_DIM, size=12),
                ], spacing=12), padding=12))
        if self._support_error:
            rows.append(ft.Text("Couldn't check this loader's versions. Press Retry.",
                                size=12, color=TEXT_DIM))
        if not rows:
            msg = ("Already installed. Select Rust from your Instances list."
                   if self._install_loader == "rust" else
                   "No versions match your search." if query else
                   "Loading versions..." if self._online is False
                   and not self.offline_notice.visible
                   else "Nothing new to add.")
            if query and not self._loading and not self._support_loading:
                matching = [e for e in self._entries
                            if e.get("loader", "vanilla") == "vanilla"
                            and (query in (e.get("id") or "").lower()
                                 or query in (e.get("text") or "").lower())]
                supported = self._loader_versions.get(self._install_loader)
                if matching and supported is not None and not any(e["id"] in supported for e in matching):
                    msg = (f"No matching versions for {self._install_loader.title()}. "
                           "Go Back to choose another loader.")
            if self.offline_notice.visible:
                msg = "Can't reach the version list right now."
            rows.append(ft.Container(
                content=ft.Text(msg, size=12, color=TEXT_DIM),
                padding=ft.padding.Padding.symmetric(horizontal=12, vertical=16)))
        with thread_safe_ui.TREE_LOCK:
            self.list.controls[:] = rows

    @staticmethod
    def _fill_sizes(slots):
        for vid, folder, text in slots:
            try:
                size = instance_info.instance_size_bytes(vid, folder)
            except Exception:
                size = None
            label = instance_info.format_size(size) or "\u2014"
            try:
                text.value = label
                thread_safe_ui.refresh(text)
            except Exception:
                pass


__all__ = ["VersionBanner", "VersionPicker", "ClientSupportBadge", "format_release"]
