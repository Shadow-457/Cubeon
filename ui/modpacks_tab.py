"""
Cubeon - Modpacks tab UI.

Installing a modpack is a bigger, one-shot action than installing a single mod:
one click pulls a whole Minecraft version + mod loader + a fixed mod set + the
pack's config. So this tab is deliberately simpler than the Mods tab - no
per-version/loader picker, because the pack itself dictates those. You browse
Modrinth and CurseForge packs (or import a .mrpack / CurseForge .zip you already
have), hit Install, watch the progress, and the pack lands as a ready-to-play
version on the Play tab.

Because the pack dictates its own Minecraft version, browsing is NOT filtered
down to whatever is selected on the Play tab - a version-locked pack like
RLCraft (1.12.2 only) has to stay installable from any starting state.

Backed entirely by cubeon/modpacks.py via the launcher_core facade - see that
module for how CurseForge packs are converted into the one install pipeline.
"""

import logging
import os
import re
import subprocess
import threading

import flet as ft
from ui.image_memory import preview_image
from cubeon import i18n

from cubeon.theme import (hover_hint,   # design system: corner radius, hover helper/tokens/underline tabs
    RADIUS, attach_hover, ACCENT_HI, ON_ACCENT, text_tab,
    ROW_HOVER, ACCENT_TINT, TEXT_FAINT, CARD_BORDER, CARD_FILL,
)
from cubeon import icons as _icons  # disk cache for Modrinth project art
from cubeon import eta as cubeon_eta  # measured "time left" for downloads
from cubeon import status_text  # keeps "<... at 0x...>" out of labels

import launcher_core as core
from cubeon import instances as instance_info
from cubeon import modpacks as modpacks_backend
from cubeon import thread_safe_ui  # control-level refresh() for per-file progress floods
from cubeon.background_refresh import BackgroundRefresh
from cubeon.icon_loader import IconLoader
from ui.modpack_detail import ModpackDetailPage
from ui.install_feedback import InstallRegistry, compact_status
from ui.content_states import loading_rows, empty_state
from ui.content_tiles import (
    SEARCH_DELAY, catalogue_views, content_header, downloads_label, layout_tiles,
    tile_capacity, tile_grid, update_view_action,
)
from ui.content_tiles import style_tile as _style_tile, GLASS_FIELD


def style_tile(tile, surface, border, hover, **kw):
    """Pack tiles are frosted glass over the blurred artwork."""
    return _style_tile(tile, surface, border, hover, glass=True, **kw)


from cubeon.paths import CUBEON_HOME
from cubeon.fuzzy_search import search_items


def build_modpacks_tab(page: ft.Page, cfg: dict, state: dict, *,
                        section_label, go_to_pack, embedded=False,
                        BG, SURFACE, SURFACE_HI, BORDER, ACCENT, ACCENT_DIM,
                        TEXT, TEXT_DIM, DANGER, FONT_DISPLAY, FONT_MONO):
    """
    Args:
        go_to_pack(meta): callback main.py provides - refresh the Play tab's
            version list, select this pack's launchable version, and switch to
            Play. Called both right after an install and when the user taps an
            already-installed pack.
    Returns:
        (modpacks_tab, refresh_installed_packs) - call refresh_installed_packs
        whenever the tab is opened so the 'Installed packs' list stays honest.
    """

    # One install at a time - the whole thing writes to a shared game dir, and
    # two packs installing at once would race each other's version/loader.
    busy = {"value": False}
    # A browse-row click spends a moment resolving the pack file over the
    # network BEFORE run_install() can set `busy`. That window used to let a
    # second click (or a re-render handing out a fresh row) start a second
    # install worker. `preparing` claims the slot synchronously, on the click
    # thread, so the second click is refused before it touches the network.
    preparing = {"value": False}
    browse_rows = {}
    install_registry = InstallRegistry()
    active_feedback = {"job": None}
    installed_rows = {}
    pack_art = IconLoader()
    pack_details = ModpackDetailPage(page, {
        "RADIUS": RADIUS, "ACCENT": ACCENT, "ON_ACCENT": ON_ACCENT,
        "CARD_FILL": CARD_FILL, "CARD_BORDER": CARD_BORDER,
        "TEXT": TEXT, "TEXT_DIM": TEXT_DIM, "TEXT_FAINT": TEXT_FAINT,
        "SURFACE_HI": SURFACE_HI, "FONT_DISPLAY": FONT_DISPLAY, "FONT_MONO": FONT_MONO,
    }, pack_art)

    def _remember_row(cache, key, entry):
        cache[key] = entry
        if len(cache) > 200:
            cache.pop(next(iter(cache)))

    def _pack_presentation(pack):
        description = pack.get("description") or ""
        if len(description) > 90:
            description = description[:87] + "..."
        versions = pack.get("versions") or []
        selected = state.get("selected_mc_version")
        line = f"{pack.get('downloads', 0):,} downloads"
        if selected and versions and selected not in versions:
            line += "  ·  installs its own Minecraft version"
        return description, line

    def _pack_icon(url, size):
        if url:
            source = _icons.peek_src(url)
            image = preview_image(src=source if _icons.valid_source(source) else 'icon_64.png', width=size, height=size,
                             data=url, border_radius=RADIUS, fit=ft.BoxFit.COVER,
                             gapless_playback=True,
                             error_content=preview_image(src='icon_64.png', width=size, height=size, fit=ft.BoxFit.CONTAIN))
            _load_pack_icon(image, url)
            return image
        return preview_image(src='icon_64.png', width=size, height=size, fit=ft.BoxFit.CONTAIN)

    def _load_pack_icon(image, url):
        image.data = url
        def ready(source):
            if image.data == url and image.src != source and _icons.valid_source(source):
                image.src = source
                thread_safe_ui.refresh(image)
        if not _icons.peek_src(url):
            pack_art.request(url, ready)

    def _sync_pack_icon(row, old_url, url, size, installed=False):
        if old_url == url:
            return
        holder = row.content.controls[0]
        image = holder.content if installed else holder
        if isinstance(image, ft.Image) and url:
            source = _icons.peek_src(url)
            image.src = source if _icons.valid_source(source) else 'icon_64.png'
            _load_pack_icon(image, url)
        elif installed:
            holder.content = _pack_icon(url, size)
        else:
            row.content.controls[0] = _pack_icon(url, size)
    # Guards the one-time refresh of the 'Installed packs' list once an install
    # actually starts overwriting the target profile (see status_cb below). A
    # reinstall of an already-listed pack would otherwise keep showing its old
    # stale row - still Play-able - for the whole duration of the bar.
    installed_refresh_done = {"done": False}

    # Cancellation of the in-flight install. The flag is the source of truth:
    # the backend installers can ONLY be stopped by raising from a progress
    # callback (mll and the download loop both abort on that), and some of them
    # re-wrap the exception - so the worker decides "cancelled" from this event,
    # never from the exception type.
    install_cancel = threading.Event()

    class _InstallCancelled(Exception):
        """Raised out of the progress callbacks to abort a cancelled install."""

    def _check_cancel():
        if install_cancel.is_set():
            raise _InstallCancelled()

    def on_cancel_install(e=None):
        """Ask the install to stop. Only sets the flag - the installing worker
        notices between steps and reports it, so this button can never leave
        the card in a state the worker doesn't agree with."""
        if not busy["value"]:
            return
        install_cancel.set()
        install_cancel_btn.disabled = True
        install_status.value = "Cancelling..."
        install_status.color = TEXT_DIM
        thread_safe_ui.refresh(install_status)
        thread_safe_ui.refresh(install_cancel_btn)

    # --- Live install progress (hidden until an install starts) -------------
    install_status = ft.Text("", size=13, color=TEXT, font_family=FONT_MONO)
    install_bar = ft.ProgressBar(value=0, color=ACCENT, bgcolor=SURFACE_HI, border_radius=RADIUS)
    install_bar.data = 1  # holds the current phase's max (mirrors mods_tab pattern)
    # A big pack is a long download, so the progress surface must offer a way
    # out. Hidden unless an install is genuinely in flight, and disarmed at the
    # tail (see status_cb) where stopping is no longer possible.
    install_cancel_btn = ft.TextButton(
        i18n.t("Cancel"), visible=False,
        style=ft.ButtonStyle(color=TEXT_DIM),
        tooltip=hover_hint("Stop this modpack install"),
        on_click=on_cancel_install,
    )
    install_card = ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [install_status, ft.Container(expand=True), install_cancel_btn],
                    spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                install_bar,
            ],
            spacing=12,
        ),
        bgcolor=SURFACE, border=ft.border.Border.all(1, ACCENT_DIM), border_radius=RADIUS,
        padding=16, visible=False,
    )

    # The measured "time left" (cubeon/eta.py). The status line always carries
    # the core's own text; the estimate is appended to it while it is worth
    # showing, so a pack install stops being a bare percent with no horizon.
    _eta = cubeon_eta.EtaEstimator()
    _status_line = {"text": "Starting..."}

    def _status_with_eta(text):
        text = status_text.human(text)
        _status_line["text"] = text
        left = _eta.text()
        return f"{text} · {left}" if left else text

    def status_cb(text):
        _check_cancel()
        install_status.value = _status_with_eta(text)
        install_status.color = TEXT
        if active_feedback["job"]:
            active_feedback["job"].status(install_status.value)
        # The core installer HIDES the target profile's _modpack.json marker
        # (renames it to .bak) the instant its rebuild starts, before
        # downloading the MC version. Refresh the list at that first step so a
        # pack being reinstalled stops showing as "Installed" while the bar
        # runs; it reappears when _end_install_ok refreshes again on success
        # (and on failure, when the core restores the .bak).
        if (busy["value"] and not installed_refresh_done["done"]
                and (text.startswith("Installing Minecraft")
                     or text.startswith("Downloading mods"))):
            installed_refresh_done["done"] = True
            refresh_installed_packs()
        # Per-file flood: repaint just the status line + bar.
        thread_safe_ui.refresh(install_status)
        thread_safe_ui.refresh(install_bar)

    def progress_cb(val):
        _check_cancel()
        mx = install_bar.data or 1
        install_bar.value = min(1, max(0, val / mx)) if mx else None
        _eta.note(val, mx)
        install_status.value = _status_with_eta(_status_line["text"])
        if active_feedback["job"]:
            active_feedback["job"].status(f"{int(install_bar.value * 100)}% · {install_status.value}")
        thread_safe_ui.refresh(install_bar)
        thread_safe_ui.refresh(install_status)

    def max_cb(val):
        _check_cancel()
        install_bar.data = val or 1
        install_bar.value = None
        _eta.reset()
        thread_safe_ui.refresh(install_bar)

    def _begin_install():
        with thread_safe_ui.TREE_LOCK:
            busy["value"] = True
            preparing["value"] = False
            installed_refresh_done["done"] = False
            install_cancel.clear()
            install_card.visible = True
            install_bar.value = None  # indeterminate until the first real progress
            install_bar.data = 1
            _eta.reset()
            _status_line["text"] = "Starting..."
            install_status.value = "Starting..."
            install_status.color = TEXT
            install_cancel_btn.disabled = False
            install_cancel_btn.visible = True
            thread_safe_ui.refresh(install_card)

    def _end_install_ok(meta):
        with thread_safe_ui.TREE_LOCK:
            if active_feedback["job"]:
                active_feedback["job"].finish()
                active_feedback["job"] = None
            install_cancel_btn.visible = False
            install_status.value = f"Installed {meta.get('name', 'modpack')} ✓"
            install_status.color = ACCENT
            install_bar.value = 1
            thread_safe_ui.refresh(install_card)
            preparing["value"] = False
            busy["value"] = False
        # Phase 7: a local OS toast. A modpack install is the longest thing the
        # launcher does, so this is the one people actually walk away from.
        # Best-effort by construction (see cubeon/osnotify.py).
        try:
            from cubeon import osnotify
            osnotify.install_finished("modpack", meta.get("name", "modpack"))
        except Exception:
            pass
        # The pack IS installed at this point. A UI refresh failure (stale
        # control, unreadable pack meta) must not travel back to worker()'s
        # broad except and relabel this success as "Install failed". Each
        # refresh is independent: one failing must not skip the other.
        try:
            refresh_installed_packs()
        except Exception:
            logging.getLogger(__name__).warning(
                "modpack installed, but the installed-packs list refresh "
                "failed", exc_info=True)
        try:
            _render_page()  # so its Install button flips to "Installed"
        except Exception:
            logging.getLogger(__name__).warning(
                "modpack installed, but the browse list refresh failed",
                exc_info=True)
        # Hand off to the Play tab so the pack is immediately playable.
        try:
            go_to_pack(meta)
        except Exception:
            logging.getLogger(__name__).warning(
                "modpack installed, but the Play-tab handoff failed",
                exc_info=True)

    def _end_install_err(message):
        with thread_safe_ui.TREE_LOCK:
            if active_feedback["job"]:
                active_feedback["job"].finish(error=message)
                active_feedback["job"] = None
            install_card.visible = True
            install_cancel_btn.visible = False
            install_status.value = status_text.human(message)
            install_status.color = DANGER
            install_bar.value = 0
            thread_safe_ui.refresh(install_card)
            preparing["value"] = False
            busy["value"] = False

    def _end_install_cancelled():
        """A cancelled install is a choice, not a failure - report it calmly.
        The pack's _modpack.json marker was dropped when the install began (a
        partially downloaded pack must never look installed), so it simply
        won't appear in the list until a completed install writes it back."""
        with thread_safe_ui.TREE_LOCK:
            if active_feedback["job"]:
                active_feedback["job"].finish(error="Install cancelled")
                active_feedback["job"] = None
            install_cancel_btn.visible = False
            install_status.value = "Install cancelled - nothing was marked as installed."
            install_status.color = TEXT_DIM
            install_bar.value = 0
            thread_safe_ui.refresh(install_card)
            preparing["value"] = False
            busy["value"] = False

    def run_install(*, url=None, file_path=None, cf_file=None, icon_url=None,
                    source_id=None, preclaimed=False, feedback=None):
        """cf_file: a get_modpack_file() result with source='curseforge' -
        installed through the CF->mrpack converter instead of the raw-mrpack
        path (a CurseForge zip isn't an .mrpack). icon_url: the browse hit's
        thumbnail, saved into the pack meta for the installed list.
        source_id: the browse hit's platform project id ("modrinth:..." for
        Modrinth; CurseForge derives its own), so two packs with the same
        display name do not merge into one instance.

        ``preclaimed`` means the caller already claimed the install slot
        synchronously (the browse row does, before its network lookup) so this
        call must not refuse itself.
        """
        if not preclaimed:
            if busy["value"] or preparing["value"]:
                return False
            preparing["value"] = True
        if feedback is not None:
            if not preclaimed and not feedback.start(text="Preparing..."):
                preparing["value"] = False
                return False
            active_feedback["job"] = feedback
        elif not preclaimed:
            active_feedback["job"] = None
        _begin_install()

        def worker():
            try:
                if cf_file is not None:
                    meta = core.install_modpack_from_cf(
                        cf_file["project_id"], cf_file["file_id"],
                        progress_cb=progress_cb, status_cb=status_cb, max_cb=max_cb,
                        icon_url=icon_url)
                elif url is not None:
                    meta = core.install_modpack_from_url(
                        url, progress_cb=progress_cb, status_cb=status_cb, max_cb=max_cb,
                        icon_url=icon_url, source_id=source_id)
                else:
                    meta = core.install_modpack_from_file(
                        file_path, progress_cb=progress_cb, status_cb=status_cb, max_cb=max_cb)
                _end_install_ok(meta)
            except core.ModpackError as me:
                # A cancel usually surfaces as the network/format error the
                # aborting callback produced, so check the event BEFORE
                # reporting a failure the user deliberately caused.
                if install_cancel.is_set():
                    _end_install_cancelled()
                else:
                    _end_install_err(str(me))
            except Exception as ex:
                if install_cancel.is_set():
                    _end_install_cancelled()
                    return
                # mll surfaces its own exceptions (e.g. UnsupportedVersion)
                # with a version/build number in the message, which reads as
                # jargon since it's rarely the actual MC version the user
                # picked - it's usually the loader build the pack declared
                # for a version the launcher was never asked to install.
                # get_modpack_file() should already have refused an
                # incompatible pack before this point; if mll still raised,
                # say so plainly instead of showing the raw exception.
                type_name = type(ex).__name__
                if type_name == "FileNotFoundError":
                    # The loader installer is the one thing a pack install
                    # executes; a missing/relocated Java used to surface as a
                    # raw "FileNotFoundError: [WinError 2] ..." on Windows.
                    _end_install_err(
                        "Couldn't start the mod loader installer - the Java it "
                        "needs has moved or been removed. Reinstall Java, or "
                        "point Cubeon at it in Settings, then try again.")
                elif type_name in ("UnsupportedVersion", "VersionNotFound", "ExternalProgramError"):
                    _end_install_err(
                        "This modpack's Minecraft version or mod loader build "
                        "isn't supported by the installer. Try a different pack "
                        f"or a different published version of this one. ({ex})"[:220]
                    )
                else:  # network, disk, or anything else - keep the message visible
                    _end_install_err(f"Install failed: {type_name}: {ex}"[:200])

        threading.Thread(target=worker, daemon=True).start()

    # --- Install from a local .mrpack file ----------------------------------

    def handle_mrpack_files(files):
        if not files or busy["value"]:
            return
        run_install(file_path=files[0].path)

    def on_mrpack_picked(e):
        # Old-Flet path: pick_files() ran synchronously and the result
        # arrives here via on_result. Untyped rather than annotated as
        # ft.FilePickerResultEvent - missing on some pinned Flet builds
        # (e.g. 0.86.x), which would crash this def at import time.
        handle_mrpack_files(e.files)

    mrpack_picker = ft.FilePicker()
    mrpack_picker.on_result = on_mrpack_picked

    # Same version-spanning FilePicker registration dance used elsewhere in the
    # app (skin_tab.py, mods_tab.py): newer Flet self-registers Services, older
    # Flet needs the explicit overlay append.
    _registered = False
    _services_list = getattr(page, "_services", None)
    _already = (
        _services_list is not None
        and hasattr(_services_list, "_services")
        and mrpack_picker in _services_list._services
    )
    _register_fn = getattr(page, "register_service", None)
    if _already:
        _registered = True
    elif callable(_register_fn):
        try:
            _register_fn(mrpack_picker)
            _registered = True
        except Exception:
            _registered = False
    if not _registered:
        try:
            if mrpack_picker not in page.overlay:
                page.overlay.append(mrpack_picker)
        except Exception:
            pass

    def open_mrpack_picker(e):
        if busy["value"]:
            return
        core.run_file_picker(
            page, mrpack_picker,
            on_files=handle_mrpack_files,
            dialog_title="Choose a modpack (.mrpack or CurseForge .zip)",
            allow_multiple=False,
            allowed_extensions=["mrpack", "zip"],
        )

    # --- Create (author + export) a modpack ---------------------------------
    # The mirror of installing: pick one installed (version, loader) profile,
    # choose which of its mods to include, and write it back out as a .mrpack.
    # There's no cross-version FilePicker "save" helper in this app (only the
    # pick_files open flow), so exports land in CUBEON_HOME and we open that
    # folder for the user instead of prompting for a path.

    def _open_folder(path):
        """Reveal a folder in the OS file manager - same cross-platform
        approach as cubeon/mods.py's open_mods_folder()."""
        try:
            if os.name == "nt":
                os.startfile(path)
            elif os.uname().sysname == "Darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:
            pass

    def _pack_filename(name, version):
        """A safe .mrpack filename stem from the pack name + version."""
        stem = "".join(c if (c.isalnum() or c in "-_.") else "_"
                       for c in f"{name}-{version}").strip("_.")
        return (stem or "modpack") + ".mrpack"

    def open_create_dialog(e=None):
        if busy["value"]:
            return
        try:
            profiles = [p for p in core.list_profiles() if p.get("mod_count")]
        except Exception:
            profiles = []

        name_field = ft.TextField(
            label="Pack name", value="", border_color=BORDER, focused_border_color=ACCENT,
            color=TEXT, label_style=ft.TextStyle(color=TEXT_DIM),
            bgcolor=SURFACE_HI, border_radius=RADIUS, height=52,
        )
        version_field = ft.TextField(
            label=i18n.t("Version"), value="1.0.0", border_color=BORDER, focused_border_color=ACCENT,
            color=TEXT, label_style=ft.TextStyle(color=TEXT_DIM),
            bgcolor=SURFACE_HI, border_radius=RADIUS, height=52,
        )
        desc_field = ft.TextField(
            label="Description (optional)", value="", multiline=True, min_lines=1, max_lines=3,
            border_color=BORDER, focused_border_color=ACCENT, color=TEXT,
            label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI, border_radius=RADIUS,
        )
        profile_dd = ft.Dropdown(
            label="Version and loader", border_color=BORDER, focused_border_color=ACCENT,
            color=TEXT, label_style=ft.TextStyle(color=TEXT_DIM), bgcolor=SURFACE_HI,
            options=[
                ft.dropdown.Option(
                    key=p["key"],
                    text=f"{p.get('mc_version', '?')} · {(p.get('loader') or 'vanilla').title()}"
                         f" ({p.get('mod_count', 0)} mods)",
                )
                for p in profiles
            ],
        )
        mods_column = ft.ListView(spacing=4, scroll=ft.ScrollMode.AUTO,
                                  cache_extent=320)
        mod_checks = []  # rebuilt whenever the selected profile changes
        create_status = ft.Text("", size=12, color=TEXT_DIM)

        def selected_profile():
            return next((p for p in profiles if p["key"] == profile_dd.value), None)

        def rebuild_mods(_=None):
            mod_checks.clear()
            mods_column.controls.clear()
            p = selected_profile()
            if not p:
                mods_column.controls.append(ft.Text("Pick a version and loader above.",
                                                    size=12, color=TEXT_DIM))
                page.update()
                return
            try:
                mods = core.list_mods(p["mc_version"], p["loader"],
                                      profile_key=p["key"])
            except Exception as ex:
                mods_column.controls.append(ft.Text(f"Couldn't read mods: {ex}", size=12, color=DANGER))
                page.update()
                return
            if not mods:
                mods_column.controls.append(ft.Text("This version has no mods yet.", size=12, color=TEXT_DIM))
                page.update()
                return
            for m in mods:
                label = m["display_name"] + ("" if m["enabled"] else " (disabled)")
                cb = ft.Checkbox(label=label, value=True, active_color=ACCENT,
                                 label_style=ft.TextStyle(color=TEXT, size=13))
                cb.data = m["filename"]  # exact filename the backend expects
                mod_checks.append(cb)
                mods_column.controls.append(cb)
            page.update()

        profile_dd.on_select = rebuild_mods

        def close_dlg():
            # Shared cross-Flet dialog plumbing (Flet 0.86: pop_dialog).
            from cubeon import dialogs as cubeon_dialogs
            cubeon_dialogs.close_dialog(page, dlg)

        def do_create(e=None):
            if busy["value"]:
                return
            p = selected_profile()
            if not p:
                create_status.value = "Pick a version and loader first."
                create_status.color = DANGER
                page.update()
                return
            name = (name_field.value or "").strip()
            version = (version_field.value or "").strip()
            if not name:
                name_field.error_text = "Enter a pack name."
                page.update()
                return
            name_field.error_text = None
            if not version:
                version_field.error_text = "Enter a version."
                page.update()
                return
            version_field.error_text = None
            picked = [cb.data for cb in mod_checks if cb.value]

            busy["value"] = True
            create_status.value = "Exporting..."
            create_status.color = TEXT
            page.update()

            def cb_status(text):
                create_status.value = text
                create_status.color = TEXT
                page.update()

            def worker():
                try:
                    dest = os.path.join(CUBEON_HOME, _pack_filename(name, version))
                    out = modpacks_backend.export_mrpack(
                        name, version, p["mc_version"], p["loader"], picked, dest,
                        description=(desc_field.value or "").strip(),
                        summarize_cb=cb_status, profile=p["key"],
                    )
                    create_status.value = f"Saved to {out} ✓"
                    create_status.color = ACCENT
                    page.update()
                    _open_folder(CUBEON_HOME)  # reveal the .mrpack for the user
                except modpacks_backend.ModpackError as me:
                    create_status.value = str(me)
                    create_status.color = DANGER
                    page.update()
                except Exception as ex:
                    create_status.value = f"Export failed: {type(ex).__name__}: {ex}"[:200]
                    create_status.color = DANGER
                    page.update()
                finally:
                    busy["value"] = False

            threading.Thread(target=worker, daemon=True).start()

        # Preselect the first profile so its mods are shown immediately.
        if profiles:
            profile_dd.value = profiles[0]["key"]
            rebuild_mods()
        else:
            mods_column.controls.append(
                ft.Text("No installed mods to export yet. Add mods in the Mods tab first.",
                        size=12, color=TEXT_DIM))

        dlg = ft.AlertDialog(
            modal=True, bgcolor=SURFACE,
            title=ft.Text("Create modpack", color=TEXT, weight=ft.FontWeight.W_800),
            content=ft.Container(
                content=ft.Column(
                    [
                        name_field,
                        # expand ratios instead of intrinsic widths - the
                        # "Version and loader" text ("1.21.11 · Fabric (N mods)")
                        # is long enough to overflow the fixed-width dialog when
                        # the dropdown sizes to its content, which clipped it off
                        # the right edge. Constraining both to share the row width
                        # keeps them inside the dialog.
                        ft.Row(
                            [ft.Container(content=version_field, expand=2),
                             ft.Container(content=profile_dd, expand=3)],
                            spacing=12,
                        ),
                        desc_field,
                        ft.Text("Mods to include", size=12, color=TEXT_DIM),
                        ft.Container(content=mods_column, height=180),
                        create_status,
                    ],
                    spacing=12, tight=True,
                ),
                width=440,
            ),
            actions=[
                ft.TextButton(i18n.t("Cancel"), on_click=lambda e: close_dlg()),
                ft.TextButton("Export .mrpack", on_click=do_create,
                              style=ft.ButtonStyle(color=ACCENT)),
            ],
        )
        from cubeon import dialogs as cubeon_dialogs
        cubeon_dialogs.open_dialog(page, dlg)

    # --- Browse Modrinth modpacks -------------------------------------------

    search_field = ft.TextField(
        hint_text="Search modpacks…",
        border_color='transparent', focused_border_color=ACCENT_DIM, color=TEXT,
        hint_style=ft.TextStyle(color=TEXT_DIM, size=13), text_style=ft.TextStyle(size=13),
        bgcolor=GLASS_FIELD, dense=True,
        border_radius=RADIUS, height=36,
        content_padding=ft.padding.Padding.symmetric(horizontal=12, vertical=6),
        prefix_icon=ft.Icons.SEARCH_ROUNDED,
        on_submit=lambda e: run_search(),  # Enter = search immediately
        on_change=lambda e: _schedule_live_search(),  # typing = debounced search
        expand=True,
    )

    results_view = tile_grid(glass=True)
    browse_status = ft.Text("", size=12, color=TEXT_DIM)
    browse_title = ft.Text("Popular modpacks", size=12,
                           color=TEXT_DIM, font_family=FONT_MONO)
    # Page requests follow the visible grid capacity. Pages are fetched ON DEMAND - opening the
    # tab loads page 1 only and each pager click fetches just that page from
    # both providers (Modrinth + CurseForge) for its offset. Fetched pages are
    # cached in browse_state["pages"] so stepping back is instant.
    PAGE_SIZE = 24  # Resizing must never restart provider requests.
    MAX_PAGES = -(-100 // PAGE_SIZE)
    browse_state = {
        "results": [],          # items on the page currently rendered
        "page": 0,
        "empty_msg": "",
        "errors": {},
        "pages": {},            # page_num -> merged hits already fetched
        "total_pages": MAX_PAGES,
        "gen": None,            # generation these pages belong to
    }

    pager_label = ft.Text("", size=12, color=TEXT_DIM, font_family=FONT_MONO)
    pager_prev = ft.Container(content=ft.Icon(ft.Icons.CHEVRON_LEFT_ROUNDED, size=18, color=TEXT),
                              padding=8, border_radius=RADIUS, ink=False)
    pager_next = ft.Container(content=ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, size=18, color=TEXT),
                              padding=8, border_radius=RADIUS, ink=False)
    pager_row = ft.Row([pager_prev, pager_label, pager_next],
                       alignment=ft.MainAxisAlignment.CENTER, spacing=4, visible=False)
    pager_outer = ft.Row([ft.Container(browse_status, expand=True, alignment=ft.Alignment.CENTER_LEFT),
                          pager_row, ft.Container(expand=True)],
                         alignment=ft.MainAxisAlignment.CENTER, spacing=4, height=40)

    def _current_query() -> str:
        return search_field.value.strip()

    # --- CurseForge ---------------------------------------------------------
    # There is NO "paste your key" control here, deliberately (2026-10-18). A
    # launcher that asks a player for a publisher API key is a self-inflicted
    # support ticket; Cubeon ships ONE key for everybody instead, injected at
    # build time from the CURSEFORGE_API_KEY release secret
    # (cubeon/modpacks._curseforge_api_key(), step 4). Keyless, this tab is a
    # fixed catalogue of classics (cfwidget can RESOLVE a project but cannot
    # list or search one: curseforge.com's search/feed/sitemap are
    # Cloudflare-403 to non-browser clients and api.curseforge.com is 403
    # without a key), so a build WITHOUT the secret shows the classics and a
    # build WITH it shows the whole catalogue - no user action either way.

    page_inflight = set()
    # Keep only complete successful first pages. Provider results must still
    # merge incrementally, and failed/empty searches must remain retryable.
    first_pages = {}

    def _load_page(page_num: int, gen: int):
        """Fetches ONE page (PAGE_SIZE hits) from BOTH providers for the
        current query, merging each provider's hits into the page as they
        land - Modrinth is fast and shows up first, CurseForge (keyless
        cfwidget probes especially) folds in when it finishes. Only this page
        is fetched; the rest wait for the pager."""
        # Deliberately NOT scoped to the Play tab's selected Minecraft version:
        # a pack installs its own version and loader (see this module's
        # docstring - RLCraft is 1.12.2 only), so filtering the browse by
        # whatever happens to be selected made version-locked classics
        # unsearchable. Typing "crazy craft" (1.20.1) or "rlcraft" while 1.21
        # was selected returned "no packs found", which reads as "Cubeon does
        # not have that pack" rather than "not for your version" - the row's
        # own advisory hint (see _render_page) is where a version difference
        # belongs, because it is information, not a filter.
        request = (gen, page_num)
        if request in page_inflight:
            return
        page_inflight.add(request)
        query = _current_query()
        limit = PAGE_SIZE
        offset = page_num * limit
        provider_results = {"modrinth": [], "curseforge": []}
        finished = set()
        failed = set()
        provider_lock = threading.Lock()

        def publish(provider, hits, *, error=False):
            with provider_lock, thread_safe_ui.TREE_LOCK:
                finished.add(provider)
                if len(finished) == 2:
                    page_inflight.discard(request)
                if gen != search_gen["v"] or query != _current_query():
                    return
                if error:
                    failed.add(provider)
                provider_results[provider] = (hits or [])[:limit]
                merged = core.merge_modpack_hits(
                    provider_results["modrinth"], provider_results["curseforge"], query)
                # Keep loading until both providers finish when neither has
                # results. A failed provider must never leave an inert loader.
                if not merged and len(finished) < 2:
                    return
                browse_state["errors"][page_num] = bool(failed) and not merged
                browse_state["pages"][page_num] = merged
                # A short page is the end of the result set; a full one leaves
                # the advertised page count alone.
                if len(finished) == 2 and not failed and all(
                        len(hits) < limit for hits in provider_results.values()):
                    browse_state["total_pages"] = min(
                        browse_state["total_pages"], page_num + 1)
                if not page_num and len(finished) == 2 and merged and not failed:
                    first_pages[query] = (merged, browse_state["total_pages"])
                    if len(first_pages) > 12:
                        first_pages.pop(next(iter(first_pages)))
                if browse_state["page"] == page_num:
                    _render_page()

        def mr_worker():
            try:
                hits = core.search_modpacks_modrinth(
                    query, limit=limit, offset=offset)
            except Exception:
                logging.getLogger(__name__).warning("Modrinth pack search failed", exc_info=True)
                publish("modrinth", [], error=True)
                return
            publish("modrinth", hits)

        def cf_worker():
            try:
                hits = core.search_modpacks_curseforge(
                    query, limit=limit, offset=offset)
            except Exception:
                logging.getLogger(__name__).warning("CurseForge pack search failed", exc_info=True)
                publish("curseforge", [], error=True)
                return
            publish("curseforge", hits)

        for provider, worker in (('modrinth', mr_worker), ('curseforge', cf_worker)):
            try:
                threading.Thread(target=worker, daemon=True).start()
            except Exception:
                logging.getLogger(__name__).warning('Could not start pack search', exc_info=True)
                publish(provider, [], error=True)

    def render_results(empty_msg):
        """Resets the browse to page 1 for the current query and starts its
        fetch. Later pages load only when the pager asks for them."""
        with thread_safe_ui.TREE_LOCK:
            browse_state["empty_msg"] = empty_msg
            browse_state["page"] = 0
            browse_state["pages"] = {}
            browse_state["errors"] = {}
            browse_state["results"] = []
            browse_state["total_pages"] = MAX_PAGES
            browse_state["gen"] = search_gen["v"]
            browse_state["query"] = _current_query()
            cached = first_pages.get(browse_state["query"])
            if cached:
                browse_state["pages"][0], browse_state["total_pages"] = cached
            _render_page()

    def installed_pack_tokens() -> set:
        """Punctuation-free tokens of installed modpack *names*, so a Modrinth
        browse result that's already installed shows 'Installed' next to the
        name instead of another Install button. Installing a pack doesn't
        persist its Modrinth project id, so this matches by name - best-effort,
        the same way the resource-pack/shader tabs match on filename. A miss
        only leaves the Install button in place.

        Uses the tab's cached scan (refresh_installed_packs invalidates it):
        the browse repaints once per provider, and re-walking every profile's
        marker on each of those was more disk work on the UI thread."""
        tokens = set()
        for p in _scan_installed_packs():
            token = re.sub(r"[^a-z0-9]+", "", (p.get("name") or "").lower())
            if token:
                tokens.add(token)
        return tokens

    def _render_page():
        with thread_safe_ui.TREE_LOCK:
            if browse_state["gen"] is None:
                # No browse has been started yet (a re-render triggered by an
                # install before the tab's first load) - nothing to show.
                return
            page_num = browse_state["page"]
            if page_num not in browse_state["pages"]:
                # Not fetched yet: show loading and go get just this page.
                if (not results_view.controls or isinstance(results_view.controls[0], (ft.Text, ft.Row))
                        or getattr(results_view.controls[0], "data", None) == "content-empty"):
                    results_view.controls[:] = [loading_rows(fill=BORDER)]
                    layout_tiles(results_view, False)
                results_view.disabled = getattr(results_view.controls[0], 'data', None) != 'content-loading'
                browse_status.value = 'Loading modpacks…'
                pager_row.visible = False
                # Scoped paint: switch_tab already sent the shell. A full diff here
                # made the first Modpacks visit do two whole-tree passes back to
                # back (the reported tab-switch hitch).
                thread_safe_ui.refresh(results_view)
                thread_safe_ui.refresh(browse_status)
                thread_safe_ui.refresh(pager_row)
                _load_page(page_num, browse_state.get("gen"))
                return
            results = browse_state["pages"][page_num]
            total_pages = max(1, browse_state["total_pages"])
            page_num = max(0, min(page_num, total_pages - 1))
            browse_state["page"] = page_num
            results = browse_state["pages"].get(page_num, [])
            browse_state["results"] = results

            rows = []
            if browse_state["errors"].get(page_num):
                rows.append(empty_state("Search unavailable", "Check your connection, then try again.",
                                        icon=ft.Icons.WIFI_OFF_ROUNDED, action_label="Retry",
                                        on_action=lambda e: run_search()))
            elif not results:
                rows.append(empty_state(browse_state.get("empty_msg") or "No modpacks found",
                                        "Try a different search."))
            else:
                installed = installed_pack_tokens()
                for pack in results:
                    title = re.sub(r"[^a-z0-9]+", "", (pack.get("title") or "").lower())
                    slug = re.sub(r"[^a-z0-9]+", "", (pack.get("slug") or "").lower())
                    is_installed = (bool(title) and title in installed) or \
                        (bool(slug) and slug in installed)
                    rows.append(build_pack_row(pack, is_installed))
            results_view.controls[:] = rows
            layout_tiles(results_view, bool(results) and not browse_state['errors'].get(page_num))
            results_view.disabled = False

            browse_status.value = ""
            if (results and page_num == 0 and not _current_query()
                    and not core.curseforge_enabled()):
                # CurseForge classics (RLCraft, SkyFactory, ...) ARE included now,
                # keyless via cfwidget. The optional key unlocks full search +
                # faster installs - but that's detail for the hover, not a
                # sentence on the page.
                browse_status.value = "Includes CurseForge classics."
                browse_status.tooltip = (
                    hover_hint("Popular CurseForge packs like RLCraft and SkyFactory are "
                    "included. A free CurseForge key unlocks the full catalogue "
                    "and faster installs."))
            pager_label.value = f"Page {page_num + 1} of {total_pages}"
            pager_row.visible = total_pages > 1
            pager_prev.disabled = page_num <= 0
            pager_next.disabled = page_num >= total_pages - 1
            # The fetch usually lands after the user has already switched tabs or
            # started scrolling. Repaint this tab's result region only.
            thread_safe_ui.refresh(results_view)
            thread_safe_ui.refresh(browse_status)
            thread_safe_ui.refresh(pager_label)
            thread_safe_ui.refresh(pager_row)
            thread_safe_ui.refresh(pager_prev)
            thread_safe_ui.refresh(pager_next)

    def _prev(e=None):
        if browse_state["page"] > 0:
            browse_state["page"] -= 1
            _render_page()

    def _next(e=None):
        total_pages = max(1, browse_state["total_pages"])
        if browse_state["page"] < total_pages - 1:
            browse_state["page"] += 1
            _render_page()

    pager_prev.on_click = _prev
    pager_next.on_click = _next

    def load_popular():
        with thread_safe_ui.TREE_LOCK:
            search_gen["v"] += 1
            browse_title.value = "POPULAR MODPACKS"
            # Loading state: repaint just the browse region.
            thread_safe_ui.refresh(browse_title)
            render_results(empty_msg="No modpacks found.")

    # Search runs in TWO PHASES PER PAGE: Modrinth results render the moment
    # their (fast) request lands, then CurseForge hits are merged in when the
    # slower cfwidget probes finish - the user reads real results instead of
    # watching a spinner for the worst of the two providers. The generation
    # counter makes a slow older search unable to overwrite a newer one.
    search_gen = {"v": 0}
    _search_debounce = {"timer": None}

    def _schedule_live_search(e=None):
        """Debounced on_change: cancel any pending search, start a new one
        (same pattern as the Mods tab)."""
        pending = _search_debounce["timer"]
        if pending is not None:
            pending.cancel()
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if _current_query() in first_pages:
                run_search()
                return
        _search_debounce["timer"] = threading.Timer(SEARCH_DELAY, run_search)
        _search_debounce["timer"].daemon = True
        _search_debounce["timer"].start()

    def run_search():
        with thread_safe_ui.TREE_LOCK:
            pending = _search_debounce['timer']
            if pending is not None:
                pending.cancel()
                _search_debounce['timer'] = None
            query = search_field.value.strip()
            if (browse_state['gen'] is not None and browse_state.get('query') == query
                    and not any(browse_state['errors'].values())):
                _render_page()
                return
            if not query:
                load_popular()
                return
            search_gen["v"] += 1
            browse_title.value = f'RESULTS FOR "{query.upper()}"'
            thread_safe_ui.refresh(browse_title)
            render_results(empty_msg="No modpacks found for that search.")

    def build_pack_row(pack, is_installed=False):
        """
        Creates a row for a modpack in the browse results.

        Styled like the mods tab's browse row: the pack's NAME leads (14px,
        bold) with description and download count as quiet metadata, the
        whole row transparent until hovered, and the install action a
        restrained green wash instead of a solid slab - so five rows don't
        stack five loud buttons.
        """
        key = (pack.get("provider"), str(pack.get("project_id") or pack.get("slug") or pack["title"]))
        feedback = install_registry.project(("modpack", pack.get("provider")), key[1], pack.get("slug"))
        cached = browse_rows.get(key)
        if cached:
            metadata, row, sync_action = cached
            _sync_pack_icon(row, metadata.get("icon_url"), pack.get("icon_url"), 48)
            metadata.clear()
            metadata.update(pack)
            labels = row.content.controls[1].controls
            labels[0].controls[0].value = pack["title"]
            labels[1].value = pack.get('author') or pack.get('author_name') or 'Community project'
            labels[2].value = downloads_label(pack.get('downloads'))
            row.tooltip = hover_hint(' · '.join(filter(None, _pack_presentation(pack))))
            sync_action(is_installed)
            return row
        pack = dict(pack)
        install_btn_text = ft.Text(
            i18n.t("Installed") if is_installed else i18n.t("Install"),
            size=12.5, weight=ft.FontWeight.W_700,
            color=TEXT_FAINT if is_installed else ACCENT,
        )
        install_btn = ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.CHECK_ROUNDED if is_installed else ft.Icons.DOWNLOAD_ROUNDED,
                         color=TEXT_FAINT if is_installed else ACCENT, size=15),
                 install_btn_text],
                spacing=8, tight=True,
            ),
            bgcolor=None if is_installed else ACCENT_TINT,
            width=84, height=30, alignment=ft.Alignment.CENTER,
            border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(horizontal=12, vertical=8),
            ink=False,
            disabled=is_installed,
        )

        def on_install(e):
            # Claim the install slot HERE, on the click thread, before any
            # network work. The old order (look up the pack file, then set
            # busy) let a second click - or a re-rendered row with a fresh
            # button - start a second worker for the same pack. That is the
            # "it installed twice with different mod counts" report.
            if busy["value"] or preparing["value"]:
                return
            if is_installed or not feedback.start(text="Preparing..."):
                return
            active_feedback["job"] = feedback
            preparing["value"] = True
            thread_safe_ui.refresh(install_btn)

            def worker():
                try:
                    # Prefer a pack build matching the Minecraft version
                    # selected on the Play tab, so a pack that publishes for
                    # several versions installs the one the user is actually
                    # using (that's what keeps mll from being handed a
                    # version/loader combination nobody asked for - see
                    # get_modpack_file()'s docstring).
                    wanted_mc = state.get("selected_mc_version")
                    file_info = None
                    if wanted_mc:
                        file_info = core.get_modpack_file(pack["project_id"],
                                                          mc_version=wanted_mc)
                    if not file_info or not file_info.get("url"):
                        # ...but do not *require* a match. A modpack declares and
                        # installs its own Minecraft version + loader, so it need
                        # not agree with the Play tab at all. Refusing on mismatch
                        # made every version-locked classic uninstallable: RLCraft
                        # is 1.12.2-only, so unless the user happened to have
                        # 1.12.2 selected first, the only pack anyone actually
                        # asks for by name could never be installed.
                        file_info = core.get_modpack_file(pack["project_id"])
                    if not file_info or not file_info.get("url"):
                        _end_install_err(f"{pack['title']} has no installable version.")
                        return
                    if file_info.get("source") == "curseforge":
                        run_install(cf_file=file_info, icon_url=pack.get("icon_url"),
                                    preclaimed=True)
                    else:
                        run_install(url=file_info["url"], icon_url=pack.get("icon_url"),
                                    source_id=(f"modrinth:{pack['project_id']}"
                                               if pack.get("project_id") else None),
                                    preclaimed=True)
                except Exception as ex:
                    _end_install_err(f"Couldn't start install: {ex}"[:200])

            threading.Thread(target=worker, daemon=True).start()

        if not is_installed:
            install_btn.on_click = on_install

        def _install_chosen_version(v, _pack=pack):
            """User picked a specific published version in the detail page.
            run_install's raw-URL path is host-allowlisted inside
            install_modpack_from_url, and packs install their own MC version,
            so no Play-tab compatibility check applies here."""
            url = (v or {}).get("url")
            if url:
                run_install(url=url, icon_url=_pack.get("icon_url"),
                            source_id=(f"modrinth:{_pack['project_id']}"
                                       if _pack.get("project_id") else None), feedback=feedback)

        def _open_pack_detail(e=None, _pack=pack, _install=on_install):
            pack_details.open(
                _pack,
                on_install=None if is_installed else _install,
                on_install_version=(None if is_installed else
                                    _install_chosen_version),
                feedback=feedback, installed=is_installed,
            )

        description, meta_line = _pack_presentation(pack)
        installed_badge = ft.Container(
            ft.Row([ft.Icon(ft.Icons.CHECK_ROUNDED, size=11, color=ACCENT),
                    ft.Text(i18n.t('Installed'), size=9, color=ACCENT)], spacing=3, tight=True),
            bgcolor=ACCENT_TINT, border_radius=4,
            padding=ft.padding.Padding.symmetric(horizontal=5, vertical=2), visible=is_installed,
        )

        # Cheap, advisory-only compatibility hint from the search hit's own
        # `versions` list (already returned by /search - no extra request).
        # This is NOT authoritative: Modrinth's search index can lag behind
        # what /project/<id>/version actually reports, which is exactly why
        # get_modpack_file() re-checks for real at install time regardless
        # of what's shown here. Phrased as information, not a warning: the
        # pack installs its own Minecraft version, so a mismatch with the
        # Play tab is normal and no longer blocks the install.
        icon = _pack_icon(pack.get("icon_url"), 48)

        # Hover lift: transparent at rest, faint surface under the cursor -
        # same affordance as the mods tab's rows, no permanent slab.
        row = style_tile(
            ft.Container(
                content=ft.Row(
                    [
                        icon,
                        ft.Column(
                            [
                                ft.Row([ft.Text(pack["title"], size=13.5, color=TEXT,
                                                weight=ft.FontWeight.W_600, max_lines=1,
                                                overflow=ft.TextOverflow.ELLIPSIS, expand=True, expand_loose=True),
                                        installed_badge], spacing=6),
                                ft.Text(pack.get('author') or pack.get('author_name') or 'Community project',
                                        size=11.5, color=TEXT_DIM, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                                ft.Text(downloads_label(pack.get('downloads')), size=11, color=TEXT_FAINT),
                            ],
                            spacing=4, expand=True,
                        ),
                        install_btn,
                    ],
                    spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                border_radius=RADIUS,
                padding=ft.padding.Padding.symmetric(horizontal=12, vertical=12),
                on_click=_open_pack_detail,
                tooltip=hover_hint(' · '.join(filter(None, (description, meta_line)))),
            ),
            SURFACE, BORDER, ROW_HOVER,
        )

        seen = {"result": feedback.result_id}
        def paint(job):
            nonlocal is_installed
            if seen["result"] != job.result_id:
                seen["result"] = job.result_id
                if job.result == "success":
                    is_installed = True
            icon = install_btn.content.controls[0]
            installed_badge.visible = is_installed and not job.busy
            install_btn.visible = not is_installed or job.busy
            icon.icon = ft.Icons.CHECK_ROUNDED if is_installed and not job.busy else ft.Icons.DOWNLOAD_ROUNDED
            install_btn_text.value = compact_status(job.text) if job.busy else i18n.t("Installed") if is_installed else 'Try again' if job.result == 'error' else i18n.t("Install")
            install_btn_text.color = TEXT_DIM if job.busy else TEXT_FAINT if is_installed else DANGER if job.result == 'error' else ACCENT
            icon.color = install_btn_text.color
            install_btn.bgcolor = ROW_HOVER if job.busy else None if is_installed or job.result == 'error' else ACCENT_TINT
            install_btn.disabled = job.busy or is_installed
            install_btn.tooltip = hover_hint(job.text if job.busy or job.result == "error" else None)
            install_btn.on_click = None if is_installed and not job.busy else on_install

        def sync_action(installed):
            nonlocal is_installed
            is_installed = installed
            paint(feedback)

        feedback.watch(install_btn, paint)
        feedback.watch(row, paint)

        _remember_row(browse_rows, key, (pack, row, sync_action))
        return row

    # --- Installed packs -----------------------------------------------------

    installed_view = tile_grid(glass=True)
    installed_count = ft.Text("", size=12, color=TEXT_DIM, font_family=FONT_MONO)
    delete_status = ft.Text("", size=12, color=TEXT_DIM)

    def _close_any_dialog(dlg):
        from cubeon import dialogs as cubeon_dialogs
        cubeon_dialogs.close_dialog(page, dlg)

    def _open_any_dialog(dlg):
        from cubeon import dialogs as cubeon_dialogs
        cubeon_dialogs.open_dialog(page, dlg)

    def _play_installed(m):
        """Installed-pack Play button. While another install is running the
        disk behind an already-listed pack may be mid-rewrite (its row is a
        moment away from being removed by the status_cb refresh), so launching
        would start a half-finished instance - refuse until the bar clears."""
        if busy["value"]:
            install_status.value = "Wait for the current install to finish before playing this pack."
            install_status.color = DANGER
            thread_safe_ui.refresh(install_status)
            return
        go_to_pack(m)

    def build_installed_row(meta):
        key = meta.get("version_id") or (meta.get("mc_version"), meta.get("loader"), meta.get("name"))
        cached = installed_rows.get(key)
        if cached:
            metadata, row = cached
            _sync_pack_icon(row, metadata.get("icon_url"), meta.get("icon_url"), 44, installed=True)
            metadata.clear()
            metadata.update(meta)
            labels = row.content.controls[1].controls
            labels[0].value = meta.get("name", "Modpack")
            labels[1].value = f"{meta.get('mc_version', '?')} · {(meta.get('loader') or 'vanilla').title()} · {meta.get('mod_count', 0)} mods"
            return row
        meta = dict(meta)
        loader = (meta.get("loader") or "vanilla").title()
        subtitle = f"{meta.get('mc_version', '?')} · {loader} · {meta.get('mod_count', 0)} mods"

        play_btn = attach_hover(ft.Container(
            content=ft.Row([ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED, color=ON_ACCENT, size=16),
                            ft.Text(i18n.t("Play"), size=13, weight=ft.FontWeight.W_700, color=ON_ACCENT)], spacing=4),
            bgcolor=ACCENT, border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(horizontal=16, vertical=8), ink=False,
            on_click=lambda e, m=meta: _play_installed(m),
        ), ACCENT, ACCENT_HI)

        def do_delete(m):
            if busy["value"]:
                install_status.value = "Wait for the current install to finish before deleting packs."
                install_status.color = DANGER
                thread_safe_ui.refresh(install_status)
                return
            version_id = m.get("version_id")
            name = m.get("name", "Modpack")
            # Packs own a private profile (unlike the legacy shared one), so
            # its folder-full-of-mods can be offered for deletion - with an
            # explicit tick in the dialog, never automatically.
            try:
                private_profile = core.private_profile_for_deletion(version_id)
            except Exception:
                private_profile = None
            delete_profile_cb = ft.Checkbox(
                label=("Also delete this pack's mods and settings ("
                       f"{private_profile[1] / (1024 * 1024):.0f} MB)" if private_profile else ""),
                value=False, active_color=DANGER,
            ) if private_profile else None

            def confirm(e=None):
                _close_any_dialog(dlg)
                # 1) Remove the installed Minecraft version this pack created,
                #    same call the Play tab's own "Delete instance" uses.
                deleted_version = False
                if version_id:
                    try:
                        core.delete_version(version_id)
                        deleted_version = True
                    except ValueError as ve:
                        # A missing/already-deleted version folder isn't
                        # fatal here - the tracking record still needs to
                        # go either way, which is exactly the stale-listing
                        # bug this button exists to let people fix by hand.
                        if "no longer exists" not in str(ve).lower():
                            delete_status.value = f"Couldn't delete {name}: {ve}"
                            delete_status.color = DANGER
                            thread_safe_ui.refresh(delete_status)
                            return
                # 2) Remove the modpack-tracking record so it stops being
                #    listed here, regardless of whether step 1 found a
                #    version folder to remove (covers the exact case this
                #    button was added for: a pack whose version was already
                #    deleted some other way and kept showing up anyway).
                try:
                    forgot = core.forget_modpack_for_version(version_id) if version_id else False
                except Exception:
                    forgot = False
                # 2b) The pack's private profile is only removed when the user
                #     ticked the box; the shared legacy profile is never
                #     offered (private_profile_for_deletion returns None).
                if private_profile and delete_profile_cb is not None \
                        and delete_profile_cb.value:
                    try:
                        core.delete_instance_profile(private_profile[0])
                    except ValueError as ex:
                        logging.getLogger(__name__).warning(
                            "could not delete pack profile: %s", ex)
                # 3) Keep config/state pointers consistent with the Play
                #    tab's own delete flow, in case this was the selected
                #    or last-launched version.
                if version_id:
                    labels = dict(cfg.get("version_labels") or {})
                    if labels.pop(version_id, None) is not None:
                        cfg["version_labels"] = labels
                    if cfg.get("last_version") == version_id:
                        cfg["last_version"] = None
                    if state.get("selected_version") == version_id:
                        state["selected_version"] = None
                    core.save_config(cfg)
                    try:
                        instance_info.forget_played(version_id)
                    except Exception:
                        pass
                refresh_installed_packs()
                if deleted_version or forgot:
                    delete_status.value = f"Deleted {name}"
                    delete_status.color = ACCENT
                else:
                    delete_status.value = f"{name} had nothing left to delete."
                    delete_status.color = TEXT_DIM
                thread_safe_ui.refresh(delete_status)

            content_lines = [
                ft.Text(f"This permanently deletes '{name}' and its Minecraft "
                        "version from your versions folder.", size=13, color=TEXT),
            ]
            if not version_id:
                content_lines.append(
                    ft.Text("This pack isn't installed in a version folder - "
                            "only its entry will be removed.", size=12, color=TEXT_DIM))
            else:
                content_lines.append(
                    ft.Text("Your mods, skins, and worlds are not affected.",
                            size=12, color=TEXT_DIM))
                if delete_profile_cb is not None:
                    content_lines.append(delete_profile_cb)
                    content_lines.append(ft.Text(
                        "This pack keeps its own mod list: tick to remove that "
                        "folder too (it is used only by this pack).",
                        size=12, color=TEXT_DIM))

            dlg = ft.AlertDialog(
                modal=True, bgcolor=SURFACE,
                title=ft.Text("Delete modpack?", color=TEXT, weight=ft.FontWeight.W_800),
                content=ft.Container(
                    content=ft.Column(content_lines, spacing=8, tight=True),
                    width=380,
                ),
                actions=[
                    ft.TextButton(i18n.t("Cancel"), on_click=lambda e: _close_any_dialog(dlg)),
                    ft.TextButton(i18n.t("Delete"), on_click=confirm, style=ft.ButtonStyle(color=DANGER)),
                ],
            )
            _open_any_dialog(dlg)

        delete_btn = ft.IconButton(
            ft.Icons.DELETE_OUTLINE_ROUNDED, icon_color=DANGER, icon_size=20,
            tooltip=hover_hint("Delete this modpack"),
            on_click=lambda e, m=meta: do_delete(m),
        )

        # Installed rows match the browse rows: transparent at rest, lift on
        # hover - one calm surface instead of stacked rectangles.
        # The pack's Modrinth art, recorded in its meta at install time, so an
        # installed pack is as easy to recognise as it was in the browse list.
        # A pack imported from disk has no recorded art and keeps the glyph.
        pack_icon = _pack_icon(meta.get("icon_url"), 44)
        row = style_tile(
            ft.Container(
                content=ft.Row(
                    [
                        ft.Container(width=44, height=44, bgcolor=ROW_HOVER, border_radius=RADIUS,
                                     content=pack_icon,
                                     alignment=ft.Alignment.CENTER),
                        ft.Column(
                            [
                                ft.Text(meta.get("name", "Modpack"), size=13.5, color=TEXT,
                                        weight=ft.FontWeight.W_600, max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                        tooltip=hover_hint(meta.get("name", "Modpack"))),
                                ft.Text(subtitle, size=11, color=TEXT_DIM,
                                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=hover_hint(subtitle)),
                            ],
                            spacing=4, expand=True,
                        ),
                        play_btn,
                        delete_btn,
                    ],
                    spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                border_radius=RADIUS,
                padding=ft.padding.Padding.symmetric(horizontal=12, vertical=8),
            ),
            SURFACE, BORDER, ROW_HOVER,
        )
        _remember_row(installed_rows, key, (meta, row))
        return row

    # One scan of the installed packs per refresh, shared by the list, the
    # "Installed (N)" tab count and the browse rows' "Installed" badges. The
    # ROWS are built only when the Installed pane is actually shown: entering
    # the Modpacks tab lands on Browse, so building a full row (icon read or
    # prefetch, delete dialog, hover handlers) for every installed pack there
    # was pure stall - measured at ~43 ms for 40 packs before this.
    installed_search = ft.TextField(
        hint_text='Search installed modpacks...', expand=True, height=36, dense=True,
        border_color='transparent', focused_border_color=ACCENT_DIM, color=TEXT,
        hint_style=ft.TextStyle(color=TEXT_DIM, size=13), text_style=ft.TextStyle(size=13),
        bgcolor=GLASS_FIELD,
        border_radius=RADIUS, prefix_icon=ft.Icons.SEARCH_ROUNDED,
        content_padding=ft.padding.Padding.symmetric(horizontal=12, vertical=6),
        on_change=lambda event: _render_installed_rows(installed_cache['packs'] or []))
    installed_cache = {"packs": None}
    installed_limit = {"value": 25}

    def _scan_installed_packs():
        # Browse badge rendering runs under the UI lock; never scan there.
        return installed_cache["packs"] or []

    def _render_installed_rows(packs):
        query = installed_search.value.strip().lower()
        packs = search_items(packs, query)
        rows = []
        if not packs and query:
            rows.append(empty_state('No matching installed packs', 'Try a different search.'))
        elif not packs:
            rows.append(empty_state("No modpacks installed yet", "Browse modpacks or import a .mrpack file.",
                                    icon=ft.Icons.INVENTORY_2_ROUNDED, action_label="Browse",
                                    on_action=lambda e: on_view_change("browse")))
        else:
            limit = max(installed_limit['value'], tile_capacity(installed_view))
            for meta in packs[:limit]:
                rows.append(build_installed_row(meta))
            if len(packs) > limit:
                def more(_e):
                    installed_limit['value'] = limit + 25
                    _render_installed_rows(installed_cache['packs'] or [])
                rows.append(ft.TextButton('Show more installed packs', on_click=more))
        installed_view.controls[:] = rows
        layout_tiles(installed_view, bool(packs))
        # Scoped diff of this tab's list (not page.update(): switching TO
        # modpacks used to re-sync every mounted tab over the wire - the
        # frame hitch on each tab switch).
        thread_safe_ui.refresh(installed_view)

    def _apply_installed_packs(packs):
        installed_cache["packs"] = packs
        installed_count.value = f"{len(packs)} installed" if packs else ""
        if active_view["value"] == "installed":
            _render_installed_rows(packs)
        thread_safe_ui.refresh(installed_count)
        _build_view_segment(len(packs))  # keep "Installed (N)" tab count fresh

    pack_refresh = BackgroundRefresh(core.list_installed_modpacks, _apply_installed_packs,
                                     name='modpacks-refresh')

    def refresh_installed_packs(*, background=False):
        if background:
            pack_refresh.request()
            return
        pack_refresh.invalidate()
        packs = core.list_installed_modpacks()
        with thread_safe_ui.TREE_LOCK:
            _apply_installed_packs(packs)

    # The Browse and Installed lists share the retained catalogue viewport.
    active_view = {"value": "browse"}

    browse_pane = ft.Column(
        [
            install_card,
            results_view,
            pager_outer,
        ],
        spacing=10,
        visible=True,
        expand=True,
    )

    installed_pane = ft.Column(
        [
            delete_status,
            installed_view,
        ],
        spacing=10,
        visible=False,
        expand=True,
    )
    viewport, _, _, select_view = catalogue_views(browse_pane, installed_pane)

    view_segment_row = ft.Row(spacing=8)

    def _build_view_segment(n_packs=None):
        if n_packs is None:
            n_packs = len(installed_cache['packs'] or [])
        update_view_action(view_segment_row, active_view['value'], n_packs, on_view_change,
                           data='modpacks-installed-toggle', color=TEXT_DIM)

    def on_view_change(new_view):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if active_view["value"] == new_view:
                return
            active_view["value"] = new_view
            select_view(new_view)
            search_browse_host.visible = new_view == "browse"
            search_installed_host.visible = new_view == "installed"
            thread_safe_ui.refresh(search_port)
            _build_view_segment()
        if new_view == "installed":
            refresh_installed_packs(background=True)

    _build_view_segment()

    # --- Assemble ------------------------------------------------------------

    def _ghost_action(icon, label, on_click):
        return attach_hover(ft.Container(
            content=ft.Row([ft.Icon(icon, color=TEXT_DIM, size=14),
                            ft.Text(label, color=TEXT_DIM, size=12, weight=ft.FontWeight.W_600)],
                           spacing=6, tight=True),
            border_radius=RADIUS, height=36, alignment=ft.Alignment.CENTER,
            padding=ft.padding.Padding.symmetric(horizontal=12, vertical=6),
            ink=False, on_click=on_click,
        ), "transparent", ROW_HOVER)

    # Same toolbar as Mods: search on the left, actions on the right. Both
    # search fields stay mounted in one slot so switching views moves nothing.
    search_browse_host = ft.Container(search_field, expand=True)
    search_installed_host = ft.Container(installed_search, expand=True, visible=False)
    search_port = ft.Stack([search_browse_host, search_installed_host],
                           width=320, height=36, fit=ft.StackFit.EXPAND)
    toolbar = ft.Row(
        [ft.Row([search_port], tight=True),
         ft.Row([view_segment_row,
                 _ghost_action(ft.Icons.ADD_ROUNDED, "Create modpack", open_create_dialog),
                 _ghost_action(ft.Icons.UPLOAD_FILE_ROUNDED, "Import pack", open_mrpack_picker)],
                spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)],
        wrap=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN, spacing=16, run_spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    # Context labels stay mounted (their updates keep working) but are not shown.
    hidden_labels = ft.Container(ft.Column([browse_title, installed_count]), visible=False)

    catalogue_host = ft.Column(
        [toolbar, hidden_labels, viewport],
        spacing=10,
        expand=True,
        data="modpacks-catalogue",
    )
    modpacks_tab = ft.Column([catalogue_host, pack_details.control], spacing=0, expand=True)
    modpacks_tab.close_detail = pack_details.close
    modpacks_tab.on_detail_change = None

    def detail_visibility_changed(visible):
        catalogue_host.visible = not visible
        thread_safe_ui.refresh(catalogue_host)
        if modpacks_tab.on_detail_change:
            modpacks_tab.on_detail_change(visible)
    pack_details.on_visibility_change = detail_visibility_changed

    installed_view.on_capacity_change = lambda capacity: _render_installed_rows(installed_cache['packs'] or [])
    return modpacks_tab, refresh_installed_packs, load_popular
