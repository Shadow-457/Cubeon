"""
The Chat tab: the launcher's social surface.

Before this tab, the only friends UI was the in-game "Cubeon" mod, which talks
to the launcher over the localhost bridge. That left the launcher itself with a
realtime friends connection (FriendsService), a roster, encrypted DMs and friend
requests but no screen to use any of it. This tab is that screen, and it talks
to the same process-scoped FriendsService directly instead of going through the
HTTP bridge the mod uses.

What it shows, on one screen:
  - the automatic Cubeon ID: an 8-digit number the server assigns on first
    connect (00000001, 00000002, ...), shown so a friend can add you,
  - the friend roster with presence and each friend's ID, plus add-by-ID,
  - incoming requests (accept / decline) and outgoing ones,
  - the selected conversation, decrypted by the service, with a composer.

The chat identity is the ID, not a name: a name is only a cosmetic label and
the owning secret is never shown or asked for. friends.ensure_identity() still
mints the internal name the relay keys the friend graph on, so there is no
claim prompt and no rename here.

Design rules it follows:
  - The roster and conversation sit on the launcher's dark key art.
    Translucent message fills distinguish sides and failed sends.
  - Bubbles size to their rendered text and wrap within the conversation pane.
  - Sends are OPTIMISTIC (2026-09-20): the bubble appears the instant Enter
    is pressed (dim, "Sending..."), the relay's echo-filed line replaces it,
    and a refusal or 12s silence turns it red "Couldn't send" (_pending /
    _append_optimistic / _sweep_pending). A red bubble is NOT thrown away: a
    late echo takes over that exact slot, so one message can never render as
    two bubbles (the dupe the user saw when the echo missed the 12s window).
  - The poll cadence is adaptive (2026-09-23): 1.5s idle, 0.5s while a
    conversation is open, 0.25s for a couple of seconds after a send (a tick
    is ~2ms of in-process dict work) - so chat feels immediate instead of
    lagging behind a fixed slow poll.
  - The reversed transcript anchors new messages at the bottom without
    interrupting history reading; opening or sending jumps to the latest.
  - Composer drafts survive friend switches and tab closes within the
    session (_drafts; saved on every keystroke, restored on _select) - a
    half-typed message is never lost.
  - Bubbles are click-to-copy, and every bubble/roster stamp carries the
    full date on hover. The clock line is GROUPED: only the first bubble of
    a same-side run (or a new day) shows it.
  - The first supported media link in a bubble previews in place: direct
    GIF/image URLs and Giphy share links animate/render through Flet, while
    YouTube links use a thumbnail card. Other HTTP(S) links use a local host/URL card. No relay
    fields, metadata request, or media worker.
  - The roster can be filtered by name or ID (find_field, client-side over
    the last roster snapshot - the service is never queried per keystroke).
  - All service calls run on this module's own poll thread; every control write
    is wrapped in thread_safe_ui.TREE_LOCK and repainted with
    thread_safe_ui.refresh(control), never a whole-page update.
  - Built lazily the first time the tab opens (main.py's _ensure_tab), so no
    poll thread and no roster read happens until then.
"""
import base64
import asyncio
from copy import deepcopy
import os
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

import flet as ft
from ui.content_states import skeleton_block
from ui.content_tiles import GLASS_DARK, GLASS_EDGE, GLASS_FIELD
from cubeon import i18n

from cubeon.theme import (
    hover_hint,
    RADIUS, RADIUS_LG, ON_ACCENT, WARNING, TEXT_FAINT, ACCENT_HI,
    CARD_FILL, ROW_HOVER, ACCENT_TINT, ACCENT_TINT_HI, SURFACE_MAX,
    AVATAR_COLORS, attach_hover, block, keyboard_target,
)
from cubeon.config import validate_username
from cubeon import dialogs as _dialogs
from cubeon import faces as _faces
from cubeon import friends as _friends
from cubeon import profile as _profile
from cubeon import thread_safe_ui
from cubeon import motion
from cubeon import scrolling
from cubeon import emoji as _emoji

_POLL_SECONDS = 1.5
# Faster cadences (see _poll_interval): while a conversation is open the user
# is watching the transcript, so a new message lands within half a second; for
# a few seconds after sending, faster still, so the sender's own bubble
# confirms almost immediately. A tick is pure in-process dict work (measured
# ~2ms with a 20-friend roster + 50-message ring), so this costs nothing.
_POLL_ACTIVE_SECONDS = 0.5
_POLL_FAST_SECONDS = 0.25
# How long after a send the fast cadence stays armed (a relay echo normally
# lands in well under a second; this covers the round trip + a slow tick).
_CONFIRM_WINDOW_S = 2.0
# Unconfirmed/failed bubbles are kept so a late echo can take their place -
# but only a bounded number per conversation, so a long session can't grow
# them without limit.
_MAX_PENDING = 64
# The store keeps the last friends_service._MAX_CHAT (200) messages per peer, so
# a rebuilt transcript can never be longer than that. A conversation left open
# for a long session appended bubbles forever instead: measured 501 transcript
# controls / 2650 tab controls after 500 messages, while a rebuild would have
# shown 201. Cap it at twice the store bound, trimmed in ONE slice delete (like
# the server console's 800-line cap) - never one pop(0) per message.
_MAX_TRANSCRIPT = 400
_BUBBLE_MAX = 560
_BUBBLE_PAD_X = 14
# Head thumbnails load progressively: every poll tick paints at most this many
# faces (2-3 at a time), top/visible friends first, instead of putting every
# avatar image into one giant repaint the moment the roster mounts.
_FACE_BATCH = 3
# A name with no face yet is looked up again after this many seconds (the
# disk layer keeps its own much longer negative cache for real 404s).
_FACE_MISS_RETRY = 30.0
_LINK_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_GIPHY_ID_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")
_IMAGE_EXTENSIONS = (".gif", ".png", ".jpg", ".jpeg", ".webp")
# Skin faces are square pixel art: a small corner radius suits them better than
# the launcher-wide card radius.
_AVATAR_RADIUS = 8

# Existing core callers and the composer now share the complete offline table.
_EMOJI_CODES = _emoji.SHORTCODES
_expand_emoji_codes = _emoji.expand_emoji


@ft.control("TextField")
class _Composer(ft.TextField):
    # Flet 0.86.5's focus() invokes the unused normal FocusNode when
    # shift_enter=True. Its retained native focus property targets the active
    # node during build, preserving Enter/Shift+Enter and the existing editor.
    focus: str | None = None

    async def request_focus(self):
        with thread_safe_ui.TREE_LOCK:
            self.focus = str(time.monotonic_ns())
        thread_safe_ui.refresh(self)


def _clean_http_url(value):
    """Return a bounded HTTP(S) link with sentence punctuation removed."""
    candidate = str(value or "").strip()
    if not candidate or len(candidate) > 2048:
        return None
    candidate = candidate.rstrip(".,!?;:")
    for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
        while candidate.endswith(closing) and candidate.count(opening) < candidate.count(closing):
            candidate = candidate[:-1]
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    return candidate


def _youtube_video_id(parsed):
    host = (parsed.hostname or "").lower().rstrip(".")
    parts = [part for part in parsed.path.split("/") if part]
    video_id = None
    if host in ("youtu.be", "www.youtu.be") and parts:
        video_id = parts[0]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        if parsed.path.rstrip("/") == "/watch":
            video_id = (parse_qs(parsed.query).get("v") or [None])[0]
        elif len(parts) >= 2 and parts[0] in ("embed", "shorts", "live"):
            video_id = parts[1]
    elif host in ("youtube-nocookie.com", "www.youtube-nocookie.com"):
        if len(parts) >= 2 and parts[0] == "embed":
            video_id = parts[1]
    return video_id if video_id and _YOUTUBE_ID_RE.fullmatch(video_id) else None


def _giphy_gif_id(parsed):
    """Resolve Giphy's share-page ID locally, preserving its case."""
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in ("giphy.com", "www.giphy.com", "m.giphy.com"):
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2 or parts[0] not in ("gifs", "stickers", "embed"):
        return None
    gif_id = parts[1].rsplit("-", 1)[-1]
    return gif_id if _GIPHY_ID_RE.fullmatch(gif_id) else None


def _link_preview(text):
    """Describe the best dependency-free link preview in a message.

    Direct image links and Giphy share pages are rendered by Flet's image control
    (including animated GIFs). YouTube pages use the service's stable thumbnail
    endpoint and open the original link when activated; pinned Flet has no video/WebView control.
    A normal HTTP(S) link falls back to a local host/URL card, without fetching
    page metadata. Rich media wins when a message contains both kinds.
    """
    fallback = None
    for match in _LINK_RE.finditer(str(text or "")):
        url = _clean_http_url(match.group(0))
        if not url:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        video_id = _youtube_video_id(parsed)
        if video_id:
            return {
                "kind": "youtube",
                "url": url,
                "source": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                "label": "Open YouTube video",
            }
        if parsed.path.lower().endswith(_IMAGE_EXTENSIONS):
            return {
                "kind": "gif" if parsed.path.lower().endswith(".gif") else "image",
                "url": url,
                "source": url,
                "label": "Open animated GIF" if parsed.path.lower().endswith(".gif")
                         else "Open image",
            }
        gif_id = _giphy_gif_id(parsed)
        if gif_id:
            return {
                "kind": "gif",
                "url": url,
                "source": f"https://media.giphy.com/media/{gif_id}/giphy.gif",
                "label": "Open animated GIF",
            }
        if fallback is None:
            host = (parsed.hostname or "").lower().rstrip(".")
            fallback = {
                "kind": "link",
                "url": url,
                "host": host,
                "label": f"Open {host}",
            }
    return fallback


def _fmt_time(ts_ms) -> str:
    """A message timestamp (server sends ms) as a short local clock time."""
    try:
        ts = int(ts_ms)
        if ts > 10_000_000_000:   # ms epoch; seconds stay below this for now
            ts //= 1000
        return time.strftime("%H:%M", time.localtime(ts))
    except (TypeError, ValueError, OSError):
        return ""


def _full_date(ts_ms) -> str:
    """A timestamp as \"Mar 3, 2026 · 14:23\" — the hover detail for bubbles
    and roster rows, where the compact clock hides the day."""
    try:
        ts = int(ts_ms)
        if ts <= 0:
            return ""
        if ts > 10_000_000_000:
            ts //= 1000
        return time.strftime("%b %d, %Y · %H:%M", time.localtime(ts))
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _short_stamp(ts_ms) -> str:
    """Roster-row stamp: \"14:23\" for today, \"Mar 3\" for anything older this
    year, \"Mar 3, 2025\" before that - a conversation from last week doesn't
    need a clock, and this year's rows don't need the year."""
    full = _full_date(ts_ms)
    if not full:
        return ""
    try:
        ts = int(ts_ms)
        if ts > 10_000_000_000:
            ts //= 1000
        then = time.localtime(ts)
    except (TypeError, ValueError, OSError):
        return full
    now = time.localtime()
    if (then.tm_year, then.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("%H:%M", then)
    label = f"{time.strftime('%b', then)} {then.tm_mday}"
    return label if then.tm_year == now.tm_year else f"{label}, {then.tm_year}"


def _day_key(ts_ms):
    """(calendar day string, human label) for a message timestamp.

    The day string is what the transcript groups on; the label is what a
    separator reads. Blank ts (an old/seeded message with no clock) returns
    (None, "") so it never forces a bogus "Today" separator."""
    try:
        ts = int(ts_ms)
        if ts <= 0:
            return None, ""
        if ts > 10_000_000_000:
            ts //= 1000
        lt = time.localtime(ts)
        key = time.strftime("%Y-%m-%d", lt)
        now = time.localtime()
        if key == time.strftime("%Y-%m-%d", now):
            return key, "Today"
        if key == time.strftime("%Y-%m-%d", time.localtime(
                time.mktime(now) - 86400)):
            return key, "Yesterday"
        return key, time.strftime("%B %d, %Y", lt)
    except (TypeError, ValueError, OSError, OverflowError):
        return None, ""


def build_chat_tab(page: ft.Page, cfg: dict, state: dict, service, *,
                   section_label, show_notice=None,
                   BG, SURFACE, SURFACE_HI, BORDER, ACCENT, ACCENT_DIM,
                   TEXT, TEXT_DIM, DANGER, FONT_DISPLAY, FONT_MONO):
    """Builds the Chat tab. Returns (root_control, refresh).

    `service` is the process-scoped FriendsService, or None in a public build
    with the feature disabled - in which case the tab renders a short notice
    and does nothing (it is unreachable from the nav in that build anyway).
    `refresh` is main.py's hook when the tab opens; it reconciles once without
    waiting for the next poll tick.
    """

    # Shared surface treatment for the two glass panes: flat translucent black
    # (same fill as the Stats panels) with a lit hairline rim and the large
    # corner radius used by cards. No backdrop blur - these panes sit inside a
    # scrollable/tabbed surface and blur would cost on every repaint.
    def _panel(content, **kwargs):
        kwargs.setdefault("border_radius", RADIUS_LG)
        return ft.Container(
            content=content,
            bgcolor=GLASS_DARK,
            border=ft.Border.all(1, GLASS_EDGE),
            **kwargs,
        )

    # --- no-service build: a plain notice, no threads --------------------
    if service is None:
        notice = ft.Container(
            content=ft.Column(
                [
                    ft.Container(
                        ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, size=26,
                                color=TEXT_DIM),
                        width=56, height=56, bgcolor=GLASS_FIELD,
                        border_radius=RADIUS_LG, alignment=ft.Alignment.CENTER,
                        border=ft.Border.all(1, GLASS_EDGE),
                    ),
                    ft.Text(i18n.t("Chat"), size=28, color=TEXT,
                            font_family=FONT_DISPLAY),
                    ft.Text("Chat is disabled in this build.", size=13,
                            color=TEXT_DIM),
                    ft.Text("It's only available in development builds.",
                            size=12, color=TEXT_FAINT),
                ],
                spacing=8,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            alignment=ft.Alignment.CENTER,
            expand=True,
        )
        return notice, (lambda: None)

    # --- live model ------------------------------------------------------
    selected = {"name": None}
    activity = {"out": None, "seen": None, "typing": False}
    typing_edit = {"at": 0.0, "sent": 0.0}
    last_seq = {}          # canon friend -> highest message seq seen
    _last_roster = {"v": None}
    _roster_sig = {"v": None}
    _identity_sig = {"v": None}
    _header_sig = {"v": None}
    _friend_rows = {}
    _request_rows = {}
    # Head-thumbnail cache + progressive loader. A label maps to the last
    # base64 face read from the disk layer together with the faces.revision()
    # token it was read at, so repaints reuse the encoded string without
    # touching disk. Labels without a face are queued and loaded a few per
    # tick (see _FACE_BATCH); the initial/color avatar paints immediately.
    _face_cache = {}
    _face_queue = []
    _face_queued = {}
    _face_priority = {}
    _face_seq = {"v": 0}
    _face_boxes = {}
    _you_picture = {"key": None, "src": None}
    _last_day = {}
    _last_dir = {}
    # Optimistic sends: canon friend -> [{"text", "wrap", "ts", "t0",
    # "failed"}] for bubbles shown before the relay's echo confirms them. The
    # echo-filed message REPLACES its pending bubble in _append_messages. A
    # bubble that timed out (failed=True) stays in the list on purpose: if the
    # echo lands late the real line takes over that same slot, so one message
    # can never show up twice (a red "Couldn't send" bubble PLUS the real one).
    _pending = {}
    # Fast-confirm window: after a send, poll every _POLL_FAST_SECONDS until
    # this deadline, so the sender's own bubble confirms in a few hundred ms
    # instead of waiting out a full idle tick. Set by _do_send / _run.done.
    _fast_until = {"v": 0.0}
    # The poll loop's own wake-up: a handler that just changed something wins
    # an immediate tick instead of waiting for the next interval.
    _wake = threading.Event()
    # Composer drafts: canon friend -> composer text, kept across friend
    # switches and tab closes within the session (the tab stays mounted once
    # built; a fresh launch starts with empty drafts).
    _drafts = {}
    _filter = {"v": "all"}
    _pane_width = {"v": None}
    _add_busy = {"v": False}
    # Outgoing requests the user cancelled THIS session. The row is hidden
    # immediately on a successful decline; the marker is dropped as soon as the
    # roster itself stops listing the name. Long-term the removal is durable -
    # FriendsClient.decline_request also strips the name from the cached roster
    # on disk - so this set only covers the paint between click and roster tick.
    _canceled = set()
    tick_lock = threading.Lock()
    stop = threading.Event()

    # --- controls --------------------------------------------------------
    def _refresh(*controls):
        for control in controls:
            thread_safe_ui.refresh(control)

    you_avatar = ft.Container(width=34, height=34, border_radius=RADIUS)

    you_text = ft.Text("", size=13, color=TEXT,
                       weight=ft.FontWeight.W_600, max_lines=1,
                       overflow=ft.TextOverflow.ELLIPSIS)
    # The 8-digit ID is the personal, un-takeable account handle - owned by the
    # secret, never renamed away. It stays small and quiet: it's what a
    # friend types to ADD you, not your display identity.
    your_id_text = ft.Text("Waiting for your ID…", size=11, color=TEXT_DIM,
                           font_family=FONT_MONO, selectable=True,
                           max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    def _do_copy(_e=None):
        value = your_id_text.value or ""
        try:
            from flet.controls.services.clipboard import Clipboard
            page.run_task(Clipboard().set, value)
        except Exception:
            pass   # headless/older hosts have no clipboard service
        _set_status("Cubeon ID copied to clipboard.")

    copy_id_btn = ft.IconButton(
        icon=ft.Icons.CONTENT_COPY_ROUNDED, icon_size=14,
        width=30, height=30, padding=0,
        icon_color=TEXT_DIM, tooltip=hover_hint("Copy your Cubeon ID"),
        visible=False, on_click=_do_copy,
        style=ft.ButtonStyle(shape=block(8), overlay_color=ROW_HOVER),
    )

    def _focus(control):
        try:
            page.run_task(control.request_focus if isinstance(control, _Composer) else control.focus)
        except Exception:
            pass

    def _filter_roster(_event):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            _rebuild_friends(_last_roster["v"] or {})

    add_submit = ft.TextButton(
        i18n.t("Add"), height=30, tooltip=hover_hint("Send a friend request to an 8-digit Cubeon ID"),
        on_click=lambda e: _do_add(), data="chat-add-friend",
        style=ft.ButtonStyle(color=ACCENT_HI, bgcolor=ACCENT_TINT, shape=block(8),
                             overlay_color=ACCENT_TINT_HI,
                             padding=ft.Padding.symmetric(horizontal=12),
                             text_style=ft.TextStyle(size=12, weight=ft.FontWeight.W_700)),
    )

    # Client-side roster filter: narrows the Friends list by name (or ID)
    # without touching the service - every keystroke just re-renders the
    # matching rows from the last roster snapshot.
    find_field = ft.TextField(
        hint_text=i18n.t("Search name or ID"),
        prefix_icon=ft.Icons.SEARCH_ROUNDED,
        prefix_icon_size_constraints=ft.BoxConstraints(min_width=34, max_width=34),
        border=ft.InputBorder.NONE,
        color=TEXT,
        cursor_color=ACCENT,
        hint_style=ft.TextStyle(color=TEXT_FAINT, size=13),
        text_style=ft.TextStyle(size=13),
        height=38,
        expand=True,
        content_padding=ft.padding.Padding.symmetric(horizontal=2, vertical=8),
        on_change=_filter_roster,
        on_submit=lambda e: _do_add(from_search=True),
        data="chat-friend-search",
    )
    search_box = ft.Container(
        content=ft.Row([find_field, add_submit], spacing=0,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=GLASS_FIELD,
        border=ft.Border.all(1, GLASS_EDGE),
        border_radius=12,
        padding=ft.Padding.only(left=6, right=4),
    )

    def _search_focus(focused):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            search_box.border = ft.Border.all(
                1, ft.Colors.with_opacity(0.50, ACCENT) if focused else GLASS_EDGE)
        thread_safe_ui.refresh(search_box)
    find_field.on_focus = lambda e: _search_focus(True)
    find_field.on_blur = lambda e: _search_focus(False)

    requests_col = ft.Column(spacing=6)
    requests_section = ft.Column([section_label(i18n.t("Requests")), requests_col],
                                 spacing=8, visible=False)
    # Shown on the filter row ("3 online"); blank when nobody is online.
    friends_count = ft.Text("", size=11, color=TEXT_DIM)
    roster_loading = ft.Column([
        ft.Container(ft.Row([
            skeleton_block(38, 38, fill=BORDER),
            ft.Column([skeleton_block(132, 12, fill=BORDER),
                       skeleton_block(88, 8, fill=BORDER)], spacing=8, expand=True),
        ], spacing=12), padding=ft.Padding(10, 9, 10, 9))
        for _ in range(4)
    ], spacing=4, data="chat-roster-loading")
    friends_col = ft.ListView([roster_loading], expand=True, spacing=3, padding=0,
                              build_controls_on_demand=True, cache_extent=216,
                              scroll=ft.ScrollMode.AUTO, data="chat-roster")

    def _choose_filter(value):
        with thread_safe_ui.TREE_LOCK:
            _filter["v"] = value
            _rebuild_friends(_last_roster["v"] or {})

    def _style_filter_button(button, selected_tab):
        button.style = ft.ButtonStyle(
            color=ACCENT_HI if selected_tab else TEXT_DIM,
            bgcolor=ACCENT_TINT if selected_tab else ft.Colors.TRANSPARENT,
            shape=block(8),
            overlay_color=ACCENT_TINT_HI if selected_tab else ROW_HOVER,
            padding=ft.Padding.symmetric(horizontal=12),
            text_style=ft.TextStyle(
                size=12,
                weight=ft.FontWeight.W_600 if selected_tab else ft.FontWeight.W_500),
        )

    all_filter = ft.TextButton("All", height=28, on_click=lambda e: _choose_filter("all"))
    unread_filter = ft.TextButton("Unread", height=28, on_click=lambda e: _choose_filter("unread"))
    _style_filter_button(all_filter, True)
    _style_filter_button(unread_filter, False)
    filter_row = ft.Row([all_filter, unread_filter, ft.Container(friends_count, expand=True,
                         alignment=ft.Alignment.CENTER_RIGHT, padding=ft.Padding.only(right=8))],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER)

    transcript_header = ft.Text("", size=16, color=TEXT,
                                weight=ft.FontWeight.W_700, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS)
    transcript_sub = ft.Text("", size=11, color=TEXT_DIM, max_lines=1,
                             overflow=ft.TextOverflow.ELLIPSIS)
    header_avatar = ft.Container(width=40, height=40, border_radius=RADIUS,
                                 visible=False)
    header_dot = ft.Container(width=11, height=11, border_radius=6,
                              bgcolor=ACCENT_HI, right=-2, bottom=-2,
                              border=ft.Border.all(2, "#0B0D0A"), visible=False)
    header_avatar_stack = ft.Stack([header_avatar, header_dot], width=40, height=40,
                                   clip_behavior=ft.ClipBehavior.NONE)
    peer_id_btn = ft.IconButton(
        icon=ft.Icons.CONTENT_COPY_ROUNDED, icon_size=17, icon_color=TEXT_DIM,
        width=36, height=36, tooltip=hover_hint("Copy friend's Cubeon ID"), visible=False,
        on_click=lambda e: _copy_peer_id(),
        style=ft.ButtonStyle(shape=block(9), overlay_color=ROW_HOVER),
    )
    remove_btn = ft.IconButton(icon=ft.Icons.PERSON_REMOVE_ROUNDED,
                               icon_size=18, icon_color=TEXT_DIM,
                               hover_color=DANGER, width=36, height=36,
                               tooltip=hover_hint("Remove friend"), visible=False,
                               style=ft.ButtonStyle(
                                   shape=block(9),
                                   overlay_color=ft.Colors.with_opacity(0.16, DANGER)))
    # Index zero is the newest message and the viewport starts at the bottom.
    # A reversed lazy list draws only nearby messages on tab return; an eager
    # transcript laid out the entire conversation again whenever shown.
    transcript = ft.ListView(expand=True, spacing=0, auto_scroll=False,
                             reverse=True, build_controls_on_demand=True,
                             cache_extent=160,
                             padding=ft.padding.Padding.symmetric(
                                 vertical=12, horizontal=16), visible=False)
    typing_label = ft.Text("Typing…", size=11, color=ACCENT_HI, visible=False, data="chat-typing")
    seen_label = ft.Text("Seen", size=11, color=TEXT_FAINT, visible=False, data="chat-seen")
    composer_status = ft.Text("", size=11, color=DANGER, max_lines=2,
                              overflow=ft.TextOverflow.ELLIPSIS, visible=False)
    activity_row = ft.Container(
        ft.Row([typing_label, ft.Container(content=composer_status, expand=True), seen_label],
               spacing=8),
        height=26, visible=False, data="chat-activity-slot",
        padding=ft.Padding.symmetric(horizontal=20))

    def _sync_activity():
        typing = bool(selected["name"] and activity["typing"])
        seen = bool(activity["out"] and activity["out"] == activity["seen"] and not any(
            not item["failed"] for item in _pending.get(selected["name"], ())))
        visible = bool(selected["name"])
        if (typing, seen, visible) == (typing_label.visible, seen_label.visible, activity_row.visible):
            return
        typing_label.visible, seen_label.visible = typing, seen
        activity_row.visible = visible
        thread_safe_ui.refresh(activity_row)

    def _on_composer_change(_e=None):
        """Keep the open conversation's draft fresh while typing, so leaving
        the conversation (or the tab) never loses what was half-typed."""
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            key = selected["name"]
            if not key:
                return
            value = composer.value or ""
            # Preserve native input verbatim while keys are arriving. Sending
            # expands closed codes; explicit completion inserts an emoji.
            # Rewriting value here can overwrite the next fast keystroke.
            if value.strip():
                _drafts[key] = value
                typing_edit["at"] = time.monotonic()
            else:
                _drafts.pop(key, None)
                typing_edit["at"] = 0.0
            _sync_composer()
            _sync_emoji_suggestions()

    def _composer_focus(focused):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            state["chat_composing"] = focused
            composer_row.border = ft.Border.all(
                1, ft.Colors.with_opacity(0.50, ACCENT) if focused else GLASS_EDGE)
        thread_safe_ui.refresh(composer_row)

    composer = _Composer(
        hint_text=i18n.t("Message..."),
        border=ft.InputBorder.NONE,
        color=TEXT,
        cursor_color=ACCENT,
        selection_color=ft.Colors.with_opacity(0.28, ACCENT),
        hint_style=ft.TextStyle(color=TEXT_FAINT, size=14),
        text_size=14,
        expand=True,
        multiline=True,
        shift_enter=True,
        min_lines=1,
        max_lines=4,
        content_padding=ft.Padding.symmetric(horizontal=6, vertical=10),
        on_submit=lambda e: _submit_composer(),
        on_change=_on_composer_change,
        on_focus=lambda e: _composer_focus(True),
        on_blur=lambda e: _composer_focus(False),
    )
    # A clean circular action: soft neutral ring when there's nothing to send,
    # solid green with a dark arrow when ready. The hover fill reads live
    # state so leaving the pointer can never light up a disabled button.
    send_state = {"enabled": False}

    def _paint_send_hover(hot):
        if send_state["enabled"]:
            send_btn.bgcolor = ACCENT_HI if hot else ACCENT
        else:
            send_btn.bgcolor = ft.Colors.with_opacity(0.24, TEXT_FAINT) if hot else GLASS_EDGE

    send_btn = ft.Container(
        content=ft.Icon(ft.Icons.SEND_ROUNDED, size=18, color=TEXT_FAINT),
        border_radius=20, width=40, height=40,
        bgcolor=GLASS_EDGE, alignment=ft.Alignment.CENTER, ink=False,
        tooltip=hover_hint("Send message · Enter"),
        on_click=lambda e: _do_send(),
    )
    motion.polish(send_btn, on_hover_fill=_paint_send_hover)
    send_target = keyboard_target(send_btn, "Send message")
    def _sync_composer(connected=None):
        if connected is None:
            connected = bool((_last_roster["v"] or {}).get("connected"))
        can_send = bool(selected["name"] and (composer.value or "").strip() and connected)
        send_state["enabled"] = can_send
        send_btn.disabled = not can_send
        send_btn.cubeon_keyboard_button.disabled = not can_send
        send_btn.bgcolor = ACCENT if can_send else GLASS_EDGE
        send_btn.content.color = ON_ACCENT if can_send else TEXT_FAINT
        _refresh(send_btn, send_btn.content, send_btn.cubeon_keyboard_button)

    # --- :name: emoji suggestions ----------------------------------------
    def _complete_emoji(code):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            composer.value = re.sub(r":[a-z0-9_+-]*$", _EMOJI_CODES[code],
                                    composer.value or "", flags=re.IGNORECASE)
            _on_composer_change()
            thread_safe_ui.refresh(composer)

        _focus(composer)

    # Bound the width so the first page still scrolls on very wide windows.
    emoji_suggestions = ft.GridView(width=576, max_extent=48, child_aspect_ratio=1,
        spacing=4, run_spacing=4, padding=0, expand=True, cache_extent=96,
        build_controls_on_demand=True, scroll=ft.ScrollMode.ALWAYS, visible=False)
    emoji_count = ft.Text("", size=11, color=TEXT_DIM)
    # Keep this slot in the Column even when closed. Inserting/removing an
    # unkeyed sibling before TextField recreates its native editor on ':'.
    emoji_host = ft.Container(ft.Column([emoji_count, emoji_suggestions], spacing=6), height=0,
                             margin=ft.Margin(14, 0, 14, 0),
                             padding=ft.Padding.only(left=8, right=8),
                             bgcolor=GLASS_FIELD,
                             border=ft.Border.all(1, GLASS_EDGE),
                             border_radius=12,
                             clip_behavior=ft.ClipBehavior.HARD_EDGE)
    emoji_pool = []
    emoji_results = {"codes": [], "loaded": 0}
    _emoji_sig = {"v": None}

    def _append_emoji_page():
        # Page Python controls as well as native cells. Opening ':' creates
        # 48 buttons, not a control tree for four thousand emoji at once.
        start = emoji_results["loaded"]
        end = min(start + 48, len(emoji_results["codes"]))
        for index in range(start, end):
            code = emoji_results["codes"][index]
            if index == len(emoji_pool):
                emoji_pool.append(ft.TextButton(content=ft.Text(size=22),
                    style=ft.ButtonStyle(color=TEXT, bgcolor=GLASS_FIELD, padding=4,
                                         shape=block(8))))
            button = emoji_pool[index]
            button.content.value = _EMOJI_CODES[code]
            button.style.bgcolor = ACCENT_TINT if index == 0 else GLASS_FIELD
            button.tooltip = hover_hint(f"Insert :{code}:")
            button.on_click = lambda e, c=code: _complete_emoji(c)
        emoji_results["loaded"] = end
        emoji_suggestions.controls = emoji_pool[:end]

    def _emoji_scrolled(event):
        ft.context.disable_auto_update()
        if event.pixels < event.max_scroll_extent - 48:
            return
        with thread_safe_ui.TREE_LOCK:
            if not emoji_suggestions.visible or emoji_results["loaded"] >= len(emoji_results["codes"]):
                return
            _append_emoji_page()
        thread_safe_ui.refresh(emoji_suggestions)

    emoji_suggestions.on_scroll = _emoji_scrolled
    emoji_suggestions.scroll_interval = 100

    def _sync_emoji_suggestions():
        match = re.search(r"(?:^|\s):([a-z0-9_+-]*)$", composer.value or "", re.IGNORECASE)
        query = match[1].lower() if match else None
        sig = (query, bool(selected["name"]))
        if sig == _emoji_sig["v"]:
            return
        _emoji_sig["v"] = sig
        codes = _emoji.matching_shortcodes(query) if query is not None else []
        emoji_results.update(codes=codes, loaded=0)
        _append_emoji_page()
        emoji_count.value = f"{len(codes):,} {'emoji' if len(codes) == 1 else 'emojis'} · Enter picks first · type to search"
        emoji_suggestions.visible = bool(codes and selected["name"])
        emoji_host.height = 184 if emoji_suggestions.visible else 0
        thread_safe_ui.refresh(emoji_host)
        if emoji_suggestions.visible:
            scrolling.to_top(page, emoji_suggestions)

    def _submit_composer():
        ft.context.disable_auto_update()
        # Enter accepts the first current search result before sending a draft.
        with thread_safe_ui.TREE_LOCK:
            code = (emoji_results["codes"][0]
                    if emoji_suggestions.visible and emoji_results["codes"] else None)
        if code:
            _complete_emoji(code)
        else:
            _do_send()

    composer_row = ft.Container(
        ft.Row([composer, send_target], spacing=4,
               vertical_alignment=ft.CrossAxisAlignment.END),
        bgcolor=GLASS_FIELD,
        border=ft.Border.all(1, GLASS_EDGE),
        border_radius=20,
        padding=ft.Padding.only(left=12, right=5, top=2, bottom=2),
        margin=ft.Margin(14, 4, 14, 14),
        visible=False,
        data="chat-composer-bar",
    )

    # A quiet centered placeholder: one soft icon tile, a short title and hint.
    empty_icon = ft.Container(
        content=ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, size=26, color=ACCENT),
        width=56, height=56, bgcolor=ACCENT_TINT, border_radius=18,
        border=ft.Border.all(1, ft.Colors.with_opacity(0.22, ACCENT)),
        alignment=ft.Alignment.CENTER,
    )
    empty_title = ft.Text("", size=15, weight=ft.FontWeight.W_600,
                          text_align=ft.TextAlign.CENTER, color=TEXT_DIM)
    empty_sub = ft.Text("", size=12, color=TEXT_FAINT,
                        text_align=ft.TextAlign.CENTER, width=340)
    empty_state = ft.Container(
        content=ft.Column(
            [empty_icon, ft.Container(height=4), empty_title, empty_sub],
            spacing=4, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
        ),
        alignment=ft.Alignment.CENTER, expand=True,
    )

    history = {"generation": 0, "loading": False, "failed": False}
    history_loading = ft.Container(
        ft.Column([
            ft.Row([
                ft.Container(ft.Column([
                    skeleton_block(height=12, fill=BORDER),
                    ft.Row([skeleton_block(height=8, fill=BORDER, expand=3),
                            ft.Container(expand=1)], spacing=0),
                ], spacing=10), padding=16, bgcolor=GLASS_FIELD,
                    border=ft.Border.all(1, GLASS_EDGE), border_radius=RADIUS_LG,
                    expand=3),
                ft.Container(expand=2),
            ][::direction], spacing=0)
            for direction in (1, -1, 1, -1)
        ], spacing=16, alignment=ft.MainAxisAlignment.END, expand=True),
        expand=True, padding=ft.Padding(16, 12, 16, 12), visible=False,
        ignore_interactions=True, data="chat-history-loading")
    conversation_host = ft.Stack([transcript, empty_state, history_loading],
                                 fit=ft.StackFit.EXPAND, expand=True,
                                 data="chat-conversation")

    def _sync_empty_state():
        name = selected["name"]
        has_messages = bool(transcript.controls)
        loading = bool(name and history["loading"] and not has_messages)
        history_loading.visible = loading
        empty_state.visible = (not name or not has_messages) and not loading
        transcript.visible = bool(name and has_messages)
        if name:
            label, _uid = _peer_identity(name, _friend_by_name(name) or {})
            empty_title.value = "No messages yet"
            empty_sub.value = f"Say hi to {label}."
            if history["failed"] and not has_messages:
                empty_title.value = "Couldn't load this conversation"
                empty_sub.value = "Chat will retry when you reconnect."
        elif _last_roster["v"] is None:
            # Roster not loaded yet: say nothing rather than "no friends".
            empty_title.value = empty_sub.value = ""
        elif (_last_roster["v"] or {}).get("friends"):
            empty_title.value = "Select a chat"
            empty_sub.value = "Pick a friend from the list."
        else:
            empty_title.value = "No friends yet"
            empty_sub.value = "Paste a friend’s Cubeon ID into the search box to add them."
        empty_icon.visible = bool(empty_title.value)
        _refresh(conversation_host)

    conn_banner_text = ft.Text("", size=12, color=WARNING, expand=True, max_lines=2,
                              overflow=ft.TextOverflow.ELLIPSIS)
    reconnect_btn = ft.TextButton(
        "Reconnect", on_click=lambda e: _run(
            service.reconnect_chat,
            lambda res: _set_status("Reconnecting to chat…" if res.get("ok") else
                                    res.get("error") or "Couldn't reconnect.",
                                    error=not res.get("ok")),
            "cubeon-chat-reconnect"),
        style=ft.ButtonStyle(color=ACCENT_HI, bgcolor=ACCENT_TINT, shape=block(8),
                             overlay_color=ACCENT_TINT_HI,
                             padding=ft.Padding.symmetric(horizontal=10),
                             text_style=ft.TextStyle(size=12, weight=ft.FontWeight.W_600)))
    conn_banner = ft.Container(
        content=ft.Row([ft.Icon(ft.Icons.CLOUD_OFF_ROUNDED, size=16,
                                color=WARNING),
                        conn_banner_text, reconnect_btn],
                       spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=SURFACE_MAX,
        border=ft.Border.all(1, ft.Colors.with_opacity(0.45, WARNING)),
        border_radius=RADIUS,
        padding=ft.padding.Padding.symmetric(horizontal=12, vertical=8),
        top=0, left=0, right=0, visible=False,
        data="chat-connection-warning",
    )
    conversation_host.controls.append(conn_banner)

    # --- head-thumbnail cache + progressive loader -----------------------
    # faces.get_face_b64() reads the per-user PNG cache (and schedules a single
    # background download on a miss). Paint a row's initial/color avatar
    # immediately, keep the encoded face in _face_cache so rebuilds/repaints
    # never re-read or re-encode it, and let each poll tick pull only the next
    # _FACE_BATCH faces (friends at the top of the list first, then requests,
    # with the open conversation's header first of all). Each arrival repaints
    # just its own avatar control(s), so opening a big roster stays smooth.
    _AUTO = object()

    def _face_revision():
        try:
            return _faces.revision()
        except Exception:
            return None

    def _register_face_box(label, box, size):
        if not label or box is None:
            return
        entries = _face_boxes.setdefault(label, [])
        for index, (existing, _size) in enumerate(entries):
            if existing is box:
                entries[index] = (box, size)
                return
        entries.append((box, size))

    def _unregister_face_box(label, box):
        entries = _face_boxes.get(label)
        if not entries:
            return
        entries[:] = [entry for entry in entries if entry[0] is not box]
        if not entries:
            _face_boxes.pop(label, None)

    def _queue_face(label, priority=0):
        if not label:
            return
        now = time.monotonic()
        entry = _face_cache.get(label)
        if entry is not None and entry.get("rev") == _face_revision():
            if entry.get("src") or now - entry.get("at", 0.0) < _FACE_MISS_RETRY:
                return
        if label not in _face_queued:
            _face_queue.append(label)
        # Re-queued stale labels move to the back so a changed/renamed face
        # never waits behind an older pending request entry forever.
        _face_seq["v"] += 1
        _face_queued[label] = _face_seq["v"]
        if label not in _face_priority or priority < _face_priority[label]:
            _face_priority[label] = priority

    def _queue_due_faces():
        now = time.monotonic()
        for label, entry in list(_face_cache.items()):
            if entry.get("src") is None and now - entry.get("at", 0.0) >= _FACE_MISS_RETRY:
                _queue_face(label, 1)

    def _apply_face_locked(label, src):
        """Paint a loaded face into every avatar currently showing a label."""
        changed = []
        for box, size in list(_face_boxes.get(label, [])):
            _paint_avatar(box, label, size, source=src)
            changed.append(box)
        if selected["name"]:
            header_label, _uid = _peer_identity(
                selected["name"], _friend_by_name(selected["name"]) or {})
            if header_label == label:
                _paint_avatar(header_avatar, label, 40, source=src)
                changed.append(header_avatar)
        return changed

    def _flush_face_batch(limit=_FACE_BATCH):
        with thread_safe_ui.TREE_LOCK:
            if not _face_queue:
                _queue_due_faces()
            if not _face_queue:
                return
            order = sorted(_face_queue, key=lambda n: (
                _face_priority.get(n, 0), _face_queued.get(n, 0)))
            batch = order[:limit]
            for label in batch:
                try:
                    _face_queue.remove(label)
                except ValueError:
                    pass
                _face_queued.pop(label, None)
                _face_priority.pop(label, None)
            revision = _face_revision()
        loaded = []
        for label in batch:
            try:
                src = _faces.get_face_b64(label)
            except Exception:
                src = None
            loaded.append((label, src, revision))
        changed = []
        with thread_safe_ui.TREE_LOCK:
            for label, src, rev in loaded:
                _face_cache[label] = {"src": src, "rev": rev,
                                      "at": time.monotonic()}
                if src:
                    changed.extend(_apply_face_locked(label, src))
        for control in changed:
            thread_safe_ui.refresh(control)

    # --- small builders --------------------------------------------------
    def _avatar_color(name):
        h = 0
        for ch in (name or "?"):
            h = (h * 31 + ord(ch)) & 0xFFFFFFFF
        return AVATAR_COLORS[h % len(AVATAR_COLORS)]

    def _paint_avatar(box, name, size, online=None, source=_AUTO, face_priority=0):
        """Fills an existing rounded-square avatar with the player's Cubeon
        face (fetched from the skins Worker, disk-cached by cubeon.faces)
        when one exists, falling back to the name's initial in a stable
        per-name color. No outline: presence is a small dot the roster row
        draws on top of the avatar (`online` is accepted for old callers but
        no longer changes the avatar itself).

        `source` is an explicit face (the uploaded self picture, a face from
        the batch loader). When omitted, the cached face paints instantly and
        a miss queues a progressive lookup while the initial stays visible."""
        color = _avatar_color(name)
        explicit = source is not _AUTO
        face = source if explicit else None
        if not explicit:
            entry = _face_cache.get(name)
            if entry is not None:
                face = entry.get("src")
                if entry.get("rev") != _face_revision():
                    _queue_face(name, face_priority)
            else:
                _queue_face(name, face_priority)
        with thread_safe_ui.TREE_LOCK:
            box.width = box.height = size
            box.border_radius = _AVATAR_RADIUS
            box.border = None
            box.alignment = ft.Alignment.CENTER
            if face:
                box.bgcolor = SURFACE_HI
                if isinstance(box.content, ft.Image):
                    if box.content.src != face:
                        box.content.src = face
                else:
                    box.content = ft.Image(
                        src=face, width=size, height=size,
                        fit=ft.BoxFit.COVER, border_radius=_AVATAR_RADIUS,
                        gapless_playback=True)
            elif not explicit and isinstance(box.content, ft.Image):
                # Renamed or revalidating rows keep their last pixels until
                # the new face lands rather than flashing back to initials.
                box.bgcolor = SURFACE_HI
            else:
                box.bgcolor = ft.Colors.with_opacity(0.16, color)
                if not isinstance(box.content, ft.Text):
                    box.content = ft.Text(size=int(size * 0.42),
                                          weight=ft.FontWeight.W_700)
                box.content.value = (name[:1] or "?").upper()
                box.content.color = color

    def _avatar(name, size, online=None, face_priority=0):
        box = ft.Container()
        _paint_avatar(box, name, size, online, face_priority=face_priority)
        return box

    def _get_you_picture():
        """Read the uploaded profile picture only when its file changes."""
        pfp_path = _profile.get_profile_picture_path(cfg)
        if not pfp_path:
            _you_picture.update(key=None, src=None)
            return None
        try:
            stat = os.stat(pfp_path)
            key = (pfp_path, stat.st_mtime_ns, stat.st_size)
            if key == _you_picture["key"]:
                return _you_picture["src"]
            with open(pfp_path, "rb") as picture:
                source = base64.b64encode(picture.read()).decode("ascii")
            _you_picture.update(key=key, src=source)
            return source
        except OSError:
            _you_picture.update(key=None, src=None)
            return None

    def _pill(label, fill, fg, on_click):
        return ft.TextButton(
            ft.Text(label, size=11),
            style=ft.ButtonStyle(color=fg, bgcolor=fill, shape=block(8),
                                 overlay_color=ROW_HOVER,
                                 padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                                 text_style=ft.TextStyle(size=11, weight=ft.FontWeight.W_600)),
            on_click=on_click, tooltip=hover_hint(label),
        )

    def _presence(f):
        online = bool(f.get("online"))
        if online and f.get("version"):
            return f"Playing {f['version']}", ACCENT
        if online:
            return "Online", ACCENT
        return "Offline", TEXT_FAINT

    def _unread_badge(count):
        return ft.Container(
            content=ft.Text(str(count) if count < 100 else "99+", size=10,
                            color=ON_ACCENT, weight=ft.FontWeight.W_700),
            bgcolor=ACCENT, border_radius=999, ink=False,
            alignment=ft.Alignment.CENTER,
            padding=ft.padding.Padding.symmetric(horizontal=7, vertical=2),
        )

    def _identity_label(metadata):
        uid = _friends.canonical_uid(metadata.get("uid")) or ""
        username = metadata.get("minecraft_username")
        username = username if isinstance(username, str) else ""
        if username != username.strip() or not validate_username(username)[0]:
            username = ""
        return username or (f"Cubeon ID {uid}" if uid else "Player"), uid

    def _peer_identity(name, details=None):
        metadata = {}
        resolver = getattr(service, "peer_metadata", None)
        if callable(resolver):
            try:
                resolved = resolver(name)
                if isinstance(resolved, dict):
                    metadata.update(resolved)
            except Exception:
                pass
        if details is None:
            roster = _last_roster["v"] or {}
            for key in ("friends", "requests_in_details", "requests_out_details"):
                for row in roster.get(key) or []:
                    if isinstance(row, dict) and row.get("name") == name:
                        metadata.update(row)
        elif isinstance(details, dict):
            metadata.update(details)
        return _identity_label(metadata)

    def _recipient(name, details=None):
        label, uid = _peer_identity(name, details)
        recipient = (f"{label} (Cubeon ID {uid})"
                     if uid and label != f"Cubeon ID {uid}" else label)
        resolver = getattr(service, "peer_label", None)
        if callable(resolver):
            try:
                resolved = resolver(name)
                if resolved == recipient:
                    return resolved
            except Exception:
                pass
        return recipient

    def _uid_line(uid):
        return f"Cubeon ID {uid}" if uid else "Cubeon ID unavailable"

    def _friend_row(f):
        name = f.get("name") or ""
        label, uid = _peer_identity(name, f)
        is_sel = selected["name"] == name
        online = bool(f.get("online"))
        last_text = str(f.get("last_text") or "").strip()
        last_ts = int(f.get("last_ts") or 0)
        unread = int(f.get("unread") or 0)
        if last_text:
            preview = ("You: " if f.get("last_dir") == "out" else "") + last_text
            preview = preview.replace("\n", " ")
            preview_color = TEXT if unread else TEXT_DIM
        else:
            preview, preview_color = _presence(f)
        if (_drafts.get(name) or "").strip():
            preview = "Draft: " + _drafts[name].replace("\n", " ")
            preview_color = WARNING
        stamp = _short_stamp(last_ts) if last_ts else ""
        stamp_color = ACCENT_HI if unread else TEXT_FAINT
        title_weight = ft.FontWeight.W_600 if is_sel or unread else ft.FontWeight.W_500
        # Selected conversation: a quiet green wash, no outline. Other rows
        # stay bare until hovered (ROW_HOVER lift).
        fill = ft.Colors.with_opacity(0.10, ACCENT) if is_sel else None
        hover_fill = (ft.Colors.with_opacity(0.16, ACCENT) if is_sel else ROW_HOVER)
        row_border = None
        cached = _friend_rows.get(name)
        if cached:
            row = cached["row"]
            if cached.get("label") != label:
                _unregister_face_box(cached.get("label"), cached["avatar"])
                _register_face_box(label, cached["avatar"], 38)
                cached["label"] = label
            _paint_avatar(cached["avatar"], label, 38)
            cached["dot"].visible = online
            cached["title"].value = label
            cached["title"].weight = title_weight
            cached["preview"].value = preview
            cached["preview"].color = preview_color
            cached["stamp"].value = stamp
            cached["stamp"].color = stamp_color
            cached["stamp"].tooltip = hover_hint(_full_date(last_ts) if last_ts else None)
            cached["badge"].visible = bool(unread)
            cached["badge"].content.value = str(unread) if unread < 100 else "99+"
            row.bgcolor = fill
            row.border = row_border
            row.tooltip = hover_hint(_recipient(name, f))
            attach_hover(row, fill, hover_fill)
            return row
        avatar = _avatar(label, 38)
        # Presence: one small green dot on the avatar's corner (offline = none).
        dot = ft.Container(width=11, height=11, border_radius=6, bgcolor=ACCENT_HI,
                           right=-2, bottom=-2, visible=online,
                           border=ft.Border.all(2, "#0B0D0A"))
        badge = _unread_badge(unread)
        badge.visible = bool(unread)
        trailing = ft.Column(
            [
                ft.Text(stamp, size=10, color=stamp_color,
                        tooltip=hover_hint(_full_date(last_ts) if last_ts else None)),
                badge,
            ],
            spacing=4, tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.END,
        )
        row = ft.Container(
            content=ft.Row(
                [
                    ft.Stack([avatar, dot], width=38, height=38,
                             clip_behavior=ft.ClipBehavior.NONE),
                    ft.Column(
                        [
                            ft.Text(label, size=14, color=TEXT, weight=title_weight,
                                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(preview, size=12, color=preview_color,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                        ],
                        spacing=2, tight=True, expand=True,
                    ),
                    trailing,
                ],
                spacing=11,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=fill,
            border=row_border,
            border_radius=RADIUS,
            ink=False,
            padding=ft.padding.Padding.symmetric(horizontal=10, vertical=9),
            tooltip=hover_hint(_recipient(name, f)),
            on_click=lambda e, n=name: _select(n),
        )
        _register_face_box(label, avatar, 38)
        attach_hover(row, fill, hover_fill)
        details = row.content.controls[1].controls
        _friend_rows[name] = {
            "row": row, "avatar": avatar, "dot": dot, "title": details[0],
            "preview": details[1], "label": label,
            "stamp": trailing.controls[0], "badge": badge,
        }
        return row

    def _request_row(name, outgoing=False):
        label, uid = _peer_identity(name)
        key = (outgoing, name)
        cached = _request_rows.get(key)
        title = f"Waiting on {label}" if outgoing else label
        if cached:
            if cached.get("label") != label:
                _unregister_face_box(cached.get("label"), cached["avatar"])
                _register_face_box(label, cached["avatar"], 30)
                cached["label"] = label
            _paint_avatar(cached["avatar"], label, 30, face_priority=1)
            cached["title"].value = title
            cached["uid"].value = _uid_line(uid)
            cached["row"].tooltip = hover_hint(_recipient(name))
            return cached["row"]
        avatar = _avatar(label, 30, face_priority=1)
        actions = (
            [_pill("Cancel", GLASS_EDGE, TEXT_DIM, lambda e, n=name: _cancel_out(n))]
            if outgoing else [
                ft.IconButton(icon=ft.Icons.CHECK_ROUNDED, icon_size=17,
                              width=30, height=30, padding=0, icon_color=ACCENT_HI,
                              bgcolor=ACCENT_TINT,
                              style=ft.ButtonStyle(shape=block(8),
                                                   overlay_color=ACCENT_TINT_HI),
                              tooltip=hover_hint(f"Accept {label}'s request"),
                              on_click=lambda e, n=name: _accept(n)),
                ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, icon_size=17,
                              width=30, height=30, padding=0, icon_color=TEXT_DIM,
                              hover_color=DANGER,
                              style=ft.ButtonStyle(
                                  shape=block(8),
                                  overlay_color=ft.Colors.with_opacity(0.16, DANGER)),
                              tooltip=hover_hint(f"Decline {label}'s request"),
                              on_click=lambda e, n=name: _decline(n)),
            ])
        row = ft.Container(
            tooltip=hover_hint(_recipient(name)),
            content=ft.Row(
                [
                    avatar,
                    ft.Column([
                        ft.Text(title, size=12,
                                color=TEXT_DIM if outgoing else TEXT,
                                weight=None if outgoing else ft.FontWeight.W_600,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(_uid_line(uid), size=10, color=TEXT_FAINT,
                                font_family=FONT_MONO, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=3, tight=True, expand=True),
                    *actions,
                ],
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=GLASS_FIELD,
            border=ft.Border.all(1, GLASS_EDGE),
            border_radius=RADIUS,
            padding=ft.padding.Padding.symmetric(
                horizontal=8, vertical=6 if not outgoing else 5),
        )
        details = row.content.controls[1].controls
        _register_face_box(label, avatar, 30)
        _request_rows[key] = {
            "row": row, "avatar": avatar, "label": label,
            "title": details[0], "uid": details[1],
        }
        return row

    # --- rendering -------------------------------------------------------
    def _set_status(text, error=False):
        text = str(text or "").strip()
        if text and show_notice is not None:
            show_notice(text, error)

    def _set_composer_status(text):
        text = str(text or "").strip()
        composer_status.value = text
        composer_status.visible = bool(text)
        thread_safe_ui.refresh(composer_status)

    def _mark_read(name):
        fn = getattr(service, "mark_read", None)
        if not callable(fn):
            return
        try:
            fn(name)
        except Exception:
            pass

    def _set_open(name, open_):
        """Tell the service whether this conversation is REALLY on screen.

        Tabs here are lazy-built and then retained, so the poller keeps
        running after the player navigates away. chat_payload()'s poll
        heartbeat would therefore keep the conversation marked "open" from
        another tab and silently swallow that friend's message toasts - which
        is exactly when a toast is wanted. The poll receives the same viewing
        state so hidden tabs neither suppress notifications nor mark lines read.
        """
        fn = getattr(service, "set_open_conversation", None)
        if not callable(fn):
            return
        try:
            fn(name, open_=bool(open_))
        except Exception:
            pass

    def _apply_identity(roster):
        shown, uid = _identity_label({
            "uid": roster.get("you_uid"),
            "minecraft_username": roster.get("you_minecraft_username"),
        })
        connected = bool(roster.get("connected"))
        available = bool(roster.get("available"))
        connection = roster.get("connection") or {}
        you_source = _get_you_picture() or _faces.get_face_b64(shown)
        sig = (shown, uid, roster.get("you_minecraft_username"),
               roster.get("you_display_name"), connected, available, you_source,
               connection.get("state"), connection.get("message"),
               connection.get("retry_in"))
        if sig == _identity_sig["v"]:
            return
        _identity_sig["v"] = sig
        you_text.value = shown
        your_id_text.value = uid or "Waiting for your ID…"
        copy_id_btn.visible = bool(uid)
        you_avatar.tooltip = hover_hint(_uid_line(uid))
        _paint_avatar(you_avatar, shown, 34, source=you_source)
        if not connected:
            conn_banner_text.value = (connection.get("message") or
                ("Connecting to chat. Your draft will stay here until you're connected."
                 if available else "Chat support is missing. Update or reinstall Cubeon."))
            retry_in = connection.get("retry_in")
            if retry_in:
                conn_banner_text.value += f" Next attempt in {retry_in}s."
            conn_banner_text.tooltip = hover_hint(conn_banner_text.value)
            reconnect_btn.visible = available
            conn_banner.visible = True
        else:
            conn_banner.visible = False
        _sync_composer(connected)
        _sync_empty_state()
        for ctrl in (you_text, your_id_text, copy_id_btn, you_avatar,
                     conn_banner, empty_sub):
            thread_safe_ui.refresh(ctrl)

    def _rebuild_requests(roster):
        incoming = [n for n in (roster.get("requests_in") or [])
                    if isinstance(n, str) and n]
        outgoing_all = [n for n in (roster.get("requests_out") or [])
                        if isinstance(n, str) and n]
        # Cancelled-this-session rows stay hidden even if the running Worker
        # (before the bidirectional-DELETE redeploy) keeps returning them;
        # once the roster genuinely drops a name, forget the marker.
        _canceled.intersection_update(set(outgoing_all))
        outgoing = [n for n in outgoing_all if n not in _canceled]
        with thread_safe_ui.TREE_LOCK:
            active = {(False, name) for name in incoming} | {
                (True, name) for name in outgoing}
            for key in list(_request_rows):
                if key not in active:
                    entry = _request_rows.pop(key)
                    _unregister_face_box(entry.get("label"), entry.get("avatar"))
            requests_col.controls[:] = [
                _request_row(name) for name in incoming] + [
                _request_row(name, outgoing=True) for name in outgoing]
            requests_section.visible = bool(active)

    def _rebuild_friends(roster):
        friends = [f for f in (roster.get("friends") or [])
                   if isinstance(f, dict) and f.get("name")]
        active = {f["name"] for f in friends}
        unread_count = sum(bool(f.get("unread")) for f in friends)
        online_count = sum(bool(f.get("online")) for f in friends)
        friends_count.value = f"{online_count} online" if online_count else ""
        unread_filter.content = f"Unread ({unread_count})" if unread_count else "Unread"
        for button, key in ((all_filter, "all"), (unread_filter, "unread")):
            _style_filter_button(button, _filter["v"] == key)
        if roster_loading.visible:
            _refresh(friends_count, filter_row)
            return
        if _filter["v"] == "unread":
            friends = [f for f in friends if f.get("unread")]
        raw_query = (find_field.value or "").strip()
        query = _friends.canonical_uid(raw_query) or raw_query.lower()
        if query:
            def _match(f):
                label, uid = _peer_identity(f.get("name"), f)
                return (query in (label or "").lower()
                        or (uid and query in uid))
            friends = [f for f in friends if _match(f)]
        with thread_safe_ui.TREE_LOCK:
            for name in list(_friend_rows):
                if name not in active:
                    entry = _friend_rows.pop(name)
                    _unregister_face_box(entry.get("label"), entry.get("avatar"))
            rows = [requests_section] if requests_section.visible else []
            if not friends and not query:
                rows.append(
                    ft.Text("You're all caught up." if _filter["v"] == "unread" else
                            i18n.t("No friends yet. Add one above."), size=12,
                            color=TEXT_FAINT))
            elif not friends:
                rows.append(
                    ft.Text("No unread conversation matches." if _filter["v"] == "unread" else
                            "No friend matches that name or ID.", size=12,
                            color=TEXT_FAINT))
            friends.sort(key=lambda f: (
                -int(f.get("last_ts") or 0), -bool(f.get("unread")),
                -bool(f.get("online")), _identity_label(f)[0].casefold()))
            for f in friends:
                rows.append(_friend_row(f))
            friends_col.controls[:] = rows
        _refresh(friends_col, friends_count, filter_row)

    def _copy_peer_id():
        f = _friend_by_name(selected["name"]) or {}
        _label, uid = _identity_label(f)
        if uid:
            _copy_message(uid)

    def _friend_by_name(name):
        for f in (_last_roster["v"] or {}).get("friends") or []:
            if isinstance(f, dict) and f.get("name") == name:
                return f
        return None

    def _refresh_header():
        name = selected["name"]
        if not name:
            return
        f = _friend_by_name(name) or {}
        label, uid = _peer_identity(name, f)
        sub, _sub_color = _presence(f)
        online = bool(f.get("online"))
        cached = _face_cache.get(label)
        face_src = cached.get("src") if cached else None
        sig = (name, label, uid, sub, online, face_src)
        if sig == _header_sig["v"]:
            return
        _header_sig["v"] = sig
        transcript_header.value = label
        transcript_header.tooltip = hover_hint(_recipient(name, f))
        transcript_sub.value = f"{sub}  ·  {_uid_line(uid)}"
        transcript_sub.color = TEXT_DIM
        composer.hint_text = f"Message {label}…"
        peer_id_btn.visible = bool(uid)
        peer_id_btn.tooltip = hover_hint(f"Copy Cubeon ID {uid}")
        header_dot.visible = online
        _paint_avatar(header_avatar, label, 40, online, face_priority=-1)
        header_avatar.tooltip = hover_hint(_recipient(name, f))
        remove_btn.tooltip = hover_hint(f"Remove {_recipient(name, f)}")
        for ctrl in (transcript_header, transcript_sub, header_avatar, header_dot,
                     remove_btn, peer_id_btn, composer):
            thread_safe_ui.refresh(ctrl)

    def _render_roster(roster=None, force=False):
        if roster is not None:
            roster_loading.visible = False
            _last_roster["v"] = roster
            if not selected["name"]:
                _sync_empty_state()
        roster = _last_roster["v"]
        if roster is None:
            return
        _refresh_header()
        requests = [n for key in ("requests_in", "requests_out")
                    for n in roster.get(key) or [] if isinstance(n, str) and n]
        friend_rows = [f for f in (roster.get("friends") or [])
                       if isinstance(f, dict) and f.get("name")]
        # Resolving identities is cheap and cached; faces themselves are read
        # by the progressive batch loader (_flush_face_batch), never for the
        # whole roster at once. The signature still carries the identities
        # and the faces.revision() token, so a rename or a landed face wakes
        # the roster and repaints rows in place from the face cache.
        friend_identities = tuple(
            _peer_identity(f.get("name"), f) for f in friend_rows)
        request_identities = tuple(_peer_identity(n) for n in requests)
        sig = (roster.get("friends") or [],
               roster.get("requests_in") or [],
               roster.get("requests_out") or [],
               roster.get("requests_in_details") or [],
               roster.get("requests_out_details") or [],
               tuple(zip(requests, request_identities)),
               friend_identities,
               _face_revision(),
               tuple(sorted(_canceled)),
               selected["name"])
        if not force and sig == _roster_sig["v"]:
            return
        _roster_sig["v"] = deepcopy(sig)
        _rebuild_requests(roster)
        _rebuild_friends(roster)

    def _bubble_max_width():
        w = _pane_width["v"] or max(160, (getattr(page, "width", None) or 1000) - 440)
        return max(48, min(_BUBBLE_MAX, int(w * 0.82) - 32))

    def _embed_width(max_w):
        return max(48, min(420, max_w))

    def _resize_link_embed(embed, max_w):
        width = _embed_width(max_w)
        data = embed.data or {}
        ratio = float(data.get("ratio") or (9 / 16))
        height = 64 if data.get("kind") == "link" else max(27, round(width * ratio))
        embed.width = width
        embed.height = height
        if embed.controls:
            visual = embed.controls[0]
            visual.width = width
            visual.height = height

    def _open_link(url):
        safe_url = _clean_http_url(url)
        if not safe_url:
            return
        try:
            page.run_task(ft.UrlLauncher().launch_url, safe_url)
        except Exception:
            pass

    def _make_link_embed(text, max_w):
        preview = _link_preview(text)
        if not preview:
            return None
        width = _embed_width(max_w)
        ratio = 0.24 if preview["kind"] == "link" else 9 / 16
        height = 64 if preview["kind"] == "link" else max(27, round(width * ratio))
        if preview["kind"] == "link":
            visual = ft.Container(
                content=ft.Row([
                    ft.Container(
                        ft.Icon(ft.Icons.PUBLIC_ROUNDED, size=20, color=ACCENT_HI),
                        width=40, height=40, bgcolor=ACCENT_TINT,
                        border_radius=10, alignment=ft.Alignment.CENTER),
                    ft.Column([
                        ft.Text(preview["host"], size=13, color=TEXT,
                                weight=ft.FontWeight.W_700,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(preview["url"], size=10, color=TEXT_DIM,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=2, tight=True, expand=True),
                    ft.Icon(ft.Icons.OPEN_IN_NEW_ROUNDED, size=15, color=TEXT_FAINT),
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                width=width, height=height, padding=ft.Padding(10, 8, 10, 8),
                bgcolor=ft.Colors.with_opacity(0.55, SURFACE_MAX),
                border=ft.Border.all(1, GLASS_EDGE),
                border_radius=10, ink=False, tooltip=hover_hint(preview["label"]),
                on_click=lambda e, url=preview["url"]: _open_link(url),
            )
            target = keyboard_target(visual, preview["label"])
            target.data = {"chat_link_embed": True, "ratio": ratio,
                           "kind": preview["kind"], "url": preview["url"]}
            return target
        fallback = ft.Container(
            content=ft.Column([
                ft.Icon(ft.Icons.BROKEN_IMAGE_OUTLINED, size=24, color=TEXT_FAINT),
                ft.Text("Preview unavailable", size=10, color=TEXT_FAINT),
            ], spacing=6, tight=True,
               horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=SURFACE_HI, alignment=ft.Alignment.CENTER,
        )
        image = ft.Image(
            src=preview["source"], fit=(ft.BoxFit.COVER if preview["kind"] == "youtube"
                                        else ft.BoxFit.CONTAIN),
            left=0, top=0, right=0, bottom=0, gapless_playback=True,
            filter_quality=ft.FilterQuality.MEDIUM,
            error_content=fallback,
            semantics_label=("YouTube video thumbnail" if preview["kind"] == "youtube"
                             else "Shared image preview"),
        )
        layers = [image]
        if preview["kind"] == "youtube":
            layers.extend([
                ft.Container(
                    content=ft.Container(
                        ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED, size=30, color=ON_ACCENT),
                        width=52, height=40, bgcolor="#CC111111", border_radius=12,
                        alignment=ft.Alignment.CENTER),
                    left=0, top=0, right=0, bottom=0,
                    alignment=ft.Alignment.CENTER, ignore_interactions=True),
                ft.Container(
                    ft.Text("YouTube", size=10, color="#FFFFFFFF",
                            weight=ft.FontWeight.W_700),
                    left=8, bottom=8, bgcolor="#CC111111", border_radius=6,
                    padding=ft.Padding(7, 3, 7, 3), ignore_interactions=True),
            ])
        visual = ft.Container(
            content=ft.Stack(layers, fit=ft.StackFit.EXPAND),
            width=width, height=height, bgcolor=SURFACE,
            border=ft.Border.all(1, GLASS_EDGE),
            border_radius=10,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS, ink=False,
            tooltip=hover_hint(preview["label"]),
            on_click=lambda e, url=preview["url"]: _open_link(url),
        )
        target = keyboard_target(visual, preview["label"])
        target.data = {"chat_link_embed": True, "ratio": ratio,
                       "kind": preview["kind"], "url": preview["url"]}
        return target

    def _on_pane_size(e):
        width = getattr(e, "width", None)
        if not width or abs(width - (_pane_width["v"] or 0)) < 1:
            return
        with thread_safe_ui.TREE_LOCK:
            _pane_width["v"] = width
            max_w = _bubble_max_width()
            for wrap in transcript.controls:
                row = getattr(wrap, "content", None)
                if not isinstance(row, ft.Row) or len(row.controls) != 1:
                    continue
                bubble = row.controls[0]
                if isinstance(getattr(bubble, "content", None), ft.Column):
                    row.width = max_w + 2 * _BUBBLE_PAD_X
                    for child in bubble.content.controls[1:]:
                        if (isinstance(child, ft.Stack) and isinstance(child.data, dict)
                                and child.data.get("chat_link_embed")):
                            _resize_link_embed(child, max_w)
            empty_sub.width = min(340, max(100, width - 48))
            _refresh(transcript, empty_sub)
        _stick_bottom()

    def _day_separator(label):
        """A centered "Today"/date label marking where a new day begins, in
        place of a bare stream of timestamps. Text only: no rules."""
        return ft.Container(
            content=ft.Text(label, size=11, color=TEXT_DIM,
                            weight=ft.FontWeight.W_600,
                            text_align=ft.TextAlign.CENTER),
            alignment=ft.Alignment.CENTER,
            margin=ft.Margin(0, 18, 0, 8),
        )

    def _stick_bottom(force=False):
        """Latest is offset zero; new messages stay anchored there naturally.

        Only opening or sending needs a scroll command. Never scroll
        through a lazy list's estimated maximum to find its latest message.
        """
        with thread_safe_ui.TREE_LOCK:
            if not force or not transcript.visible:
                return
            name = selected["name"]
            generation = history["generation"]
        animation = scrolling.animation()

        async def latest():
            # The scoped patch must reach the native viewport before jumping.
            await asyncio.sleep(0)
            with thread_safe_ui.TREE_LOCK:
                if (selected["name"] != name or history["generation"] != generation
                        or state.get("active_tab", "chat") != "chat"):
                    return
                ancestor = transcript
                while ancestor is not page:
                    if ancestor is None or not ancestor.visible:
                        return
                    ancestor = ancestor.parent
            try:
                await transcript.scroll_to(offset=0, duration=animation.duration,
                                           curve=animation.curve)
            except RuntimeError as error:
                # Own the async listener completion, matching scrolling.py's
                # narrow detached/session/scroll-listener timeout contract.
                listener = f"{type(transcript).__qualname__}({transcript._i})"
                message = str(error)
                if message in ("Session closed", f"{listener} Control must be added to the page first"):
                    return
                if re.fullmatch(r"TimeoutException after [\d:.]+: Timeout waiting for invoke "
                                r"method listener for " + re.escape(listener + ".scroll_to"), message):
                    return
                raise
        page.run_task(latest)

    def _copy_message(text):
        """Copy a single message's text; the bubble is the + copy affordance."""
        try:
            from flet.controls.services.clipboard import Clipboard
            page.run_task(Clipboard().set, text)
            _set_status("Message copied.")
        except Exception:
            pass   # headless/older hosts have no clipboard service

    def _make_bubble(text, mine, ts, dim=False, failed=False, status=None,
                     with_time=True):
        """One message bubble. `dim` is the optimistic pre-echo state; `failed`
        marks a send that the service refused. `with_time` is the grouped-clock
        rule: consecutive messages from one side show no clock (the full date
        lives on hover); the first message of a group or day does."""
        max_w = _bubble_max_width()
        rows = [ft.Text(text, size=14, selectable=True,
                        color=TEXT_DIM if dim else TEXT)]
        embed = _make_link_embed(text, max_w)
        if embed:
            rows.append(embed)
        meta = _fmt_time(ts)
        if status:
            rows.append(ft.Text(meta + ("  ·  " + status if meta else status),
                                size=10, color=DANGER if failed else TEXT_FAINT,
                                tooltip=hover_hint(_full_date(ts) if ts else None)))
        elif meta and with_time:
            rows.append(ft.Text(meta, size=10, color=TEXT_FAINT,
                                tooltip=hover_hint(_full_date(ts) if ts else None)))
        # Soft tinted pills: "mine" is a green wash with a faint green rim,
        # "theirs" a steady dark surface. A message still in flight is the
        # same wash, faded; a failed one is tinted red (its status line says
        # why). The tail corner sits on the speaker's side.
        if failed:
            fill = ft.Colors.with_opacity(0.14, DANGER)
            rim = ft.Colors.with_opacity(0.45, DANGER)
        elif mine:
            fill = ft.Colors.with_opacity(0.18, ACCENT)
            rim = ft.Colors.with_opacity(0.20 if dim else 0.32, ACCENT)
        else:
            fill = ft.Colors.with_opacity(0.88, SURFACE_HI)
            rim = ft.Colors.with_opacity(0.55, BORDER)
        radius = (ft.BorderRadius(14, 14, 14, 4) if mine
                  else ft.BorderRadius(14, 14, 4, 14))
        return ft.Container(
            content=ft.Column(rows, spacing=4, tight=True,
                              horizontal_alignment=(ft.CrossAxisAlignment.END if mine
                                                    else ft.CrossAxisAlignment.START)),
            bgcolor=fill,
            border=ft.Border.all(1, rim),
            opacity=0.55 if dim else 1,
            border_radius=radius,
            padding=ft.Padding.symmetric(horizontal=_BUBBLE_PAD_X, vertical=8),
            ink=False,
            tooltip=hover_hint(_full_date(ts) + "  ·  click to copy" if ts else "Click to copy this message"),
            on_click=lambda e, t=text: _copy_message(t),
        )

    def _bubble_row(bubble, mine, gap):
        # Wrap gives its child a finite width and lets the native text layout
        # measure the actual glyphs before deciding whether to break a line.
        return ft.Container(
            content=ft.Row(
                [bubble], wrap=True, width=_bubble_max_width() + 2 * _BUBBLE_PAD_X,
                alignment=(ft.MainAxisAlignment.END if mine
                           else ft.MainAxisAlignment.START)),
            alignment=ft.Alignment.CENTER_RIGHT if mine else ft.Alignment.CENTER_LEFT,
            margin=ft.Margin(0, gap, 0, 0),
        )

    def _trim_transcript():
        """Keep the transcript bounded to the newest bubbles, in one operation.

        Called once per batch/render (both callers already hold TREE_LOCK), not
        once per message. Everything downstream tolerates a bubble vanishing:
        `_pending` entries whose wrap is gone fall into the existing
        `except ValueError` path and the echo appends a fresh bubble.
        """
        if len(transcript.controls) > _MAX_TRANSCRIPT:
            del transcript.controls[_MAX_TRANSCRIPT:]

    def _append_optimistic(name, text):
        """Show an outgoing message BEFORE the relay confirms it, so pressing
        Enter feels instant. The real echo-filed line replaces this bubble
        in _append_messages; a refusal marks it failed in _do_send's done()."""
        ts = int(time.time() * 1000)
        with thread_safe_ui.TREE_LOCK:
            day, label = _day_key(ts)
            if day and day != _last_day.get(name):
                _last_day[name] = day
                _last_dir[name] = None
                transcript.controls.insert(0, _day_separator(label))
            _last_dir[name] = "out"
            wrap = _bubble_row(
                _make_bubble(text, True, ts, dim=True, status="Sending…"),
                True, 2)
            transcript.controls.insert(0, wrap)
            q = _pending.setdefault(name, [])
            entry = {"text": text, "wrap": wrap, "ts": ts,
                     "t0": time.monotonic(), "failed": False,
                     "after_seq": last_seq.get(name, -1)}
            q.append(entry)
            # Bound the queue (this is what a session with an offline relay
            # looks like: every send times out and stays as a red bubble).
            while len(q) > _MAX_PENDING:
                q.pop(0)
            _trim_transcript()
            _sync_activity()
        thread_safe_ui.refresh(transcript)
        _sync_empty_state()
        _stick_bottom(force=True)
        return entry

    def _fail_pending(name, text=None, entry=None, rejected=False):
        """Turn a pending bubble into a red "couldn't send" bubble. Called on
        a send refusal (matched by text) and on the send timeout sweep.

        The entry STAYS in _pending (marked failed) rather than being dropped:
        that is what lets a late-arriving real line replace this bubble in
        place instead of appending a second one for the same message."""
        with thread_safe_ui.TREE_LOCK:
            q = _pending.get(name) or []
            if entry is None:
                for p in q:
                    if p["text"] == text:
                        entry = p
                        break
            if entry is None:
                return
            if rejected:
                entry["rejected"] = True
            if entry.get("failed"):
                return
            entry["failed"] = True
            entry["rejected"] = rejected
            try:
                idx = transcript.controls.index(entry["wrap"])
                fresh = _bubble_row(
                    _make_bubble(entry["text"], True, entry["ts"],
                                 failed=True, status="Couldn't send"), True, 2)
                transcript.controls[idx] = fresh
                entry["wrap"] = fresh
            except ValueError:
                pass   # the conversation was rebuilt - nothing to mark
            _sync_activity()
        thread_safe_ui.refresh(transcript)

    def _sweep_pending():
        """A pending bubble that was never confirmed (relay dropped it, echo
        never arrived) can't stay "Sending…" forever: after 12s it goes red
        like a refusal. If it DOES land later, the real line replaces the red
        bubble in _append_messages instead of duplicating it."""
        cutoff = time.monotonic() - 12.0
        stale = [(name, p) for name, q in list(_pending.items())
                 for p in list(q)
                 if p["t0"] < cutoff and not p.get("failed")]
        for name, p in stale:
            _fail_pending(name, entry=p)

    def _append_messages_inner(msgs, name, *, snapshot=False):
        if snapshot:
            _reset_transcript(name)
        for m in msgs:
            seq = m.get("seq")
            if seq is not None:
                last_seq[name] = max(last_seq.get(name, -1), int(seq))
            mine = m.get("dir") == "out"
            side = "out" if mine else "in"
            text = m.get("text") or ""
            ts = m.get("ts")
            # A confirmed echo of a message we showed optimistically replaces
            # that pending bubble (FIFO by text) instead of duplicating it. A
            # bubble that already timed out red is replaced IN PLACE, keeping
            # its slot: otherwise the same message shows twice (the red
            # "Couldn't send" bubble plus the real line) whenever the echo
            # arrived after the 12s sweep.
            if mine:
                activity["out"] = m.get("id")
                q = [] if m.get("restored") else _pending.get(name) or []
                handled_in_place = False
                for p in list(q):
                    if (p["text"] != text or p.get("rejected")
                            or (seq is not None and int(seq) <= p.get("after_seq", -1))):
                        continue
                    q.remove(p)
                    if p.get("failed"):
                        # Replace the red bubble where it sits: appending the
                        # real line as well would show the message twice.
                        with thread_safe_ui.TREE_LOCK:
                            try:
                                pos = transcript.controls.index(p["wrap"])
                                transcript.controls[pos] = _bubble_row(
                                    _make_bubble(text, True, ts), True, 2)
                                handled_in_place = True
                            except ValueError:
                                handled_in_place = False
                    else:
                        with thread_safe_ui.TREE_LOCK:
                            try:
                                transcript.controls.remove(p["wrap"])
                            except ValueError:
                                pass
                    break
                if handled_in_place:
                    continue   # this message is on screen - do not append it
            day, label = _day_key(ts)
            prev_side = _last_dir.get(name)
            new_day = bool(day and day != _last_day.get(name))
            if new_day:
                _last_day[name] = day
                _last_dir[name] = None
                prev_side = None
                transcript.controls.insert(0, _day_separator(label))
            # Grouped-clock rule: only the first bubble of a group (or day)
            # shows the clock; run-on messages from the same side keep the
            # transcript quiet, with the full date on hover.
            with_time = new_day or prev_side != side
            gap = 3 if prev_side == side else 10
            _last_dir[name] = side
            transcript.controls.insert(0, _bubble_row(
                _make_bubble(text, mine, ts, with_time=with_time), mine, gap))
        if snapshot:
            _restore_pending(name)
        _trim_transcript()
        _sync_empty_state()
        thread_safe_ui.refresh(transcript)

    def _append_messages(msgs, name, *, snapshot=False):
        if not msgs or selected["name"] != name:
            return
        with thread_safe_ui.TREE_LOCK:
            _append_messages_inner(msgs, name, snapshot=snapshot)
        _stick_bottom()

    def _reset_transcript(name):
        transcript.controls.clear()
        last_seq[name] = -1
        _last_day[name] = _last_dir[name] = None
        activity["out"] = None

    def _restore_pending(name):
        for pending in _pending.get(name) or []:
            pending["wrap"] = _bubble_row(_make_bubble(
                pending["text"], True, pending["ts"], dim=not pending["failed"],
                failed=pending["failed"],
                status="Couldn't send" if pending["failed"] else "Sending…"), True, 2)
            transcript.controls.insert(0, pending["wrap"])

    # --- actions ---------------------------------------------------------
    def _select(name):
        prev = selected["name"]
        if prev == name:
            _stick_bottom(force=True)
            _focus(composer)
            return
        if prev:
            _set_open(prev, False)
        with thread_safe_ui.TREE_LOCK:
            if prev:
                _drafts[prev] = composer.value
            state["chat_composing"] = False
            selected["name"] = name
            activity.update(out=None, seen=None, typing=False)
            typing_edit["at"] = 0.0
            _sync_activity()
            history.update(generation=history["generation"] + 1, loading=True, failed=False)
            transcript.auto_scroll = False
            composer_status.visible = False
            composer.value = _drafts.get(name) or ""
            _header_sig["v"] = None
            _refresh_header()
            header_avatar.visible = header_row.visible = True
            remove_btn.visible = header_rule.visible = True
            remove_btn.on_click = lambda e, n=name: _confirm_remove(n)
            composer_row.visible = True
            _roster_sig["v"] = None
            # Restore pending messages before waking the history worker, so an
            # echo can replace their existing slots without racing a remount.
            _reset_transcript(name)
            _restore_pending(name)
            _trim_transcript()
            _sync_empty_state()
            _sync_composer()
            _sync_emoji_suggestions()
            _refresh(conversation_host, transcript_header, transcript_sub,
                     header_avatar, header_dot, remove_btn, header_rule, composer_row,
                     composer_status, composer, header_row)
        _mark_read(name)
        refresh()
        _stick_bottom(force=True)
        _focus(composer)

    def _run(action, done, label):
        """Run a service call off the UI thread. Several do real network I/O
        (claim a name, publish/lookup an E2EE key), and a Flet event handler
        runs on the UI thread - doing that inline freezes the whole window."""
        def work():
            try:
                res = action() or {}
            except Exception:
                res = {"ok": False, "error": "That didn't work. Please try again."}
            with thread_safe_ui.TREE_LOCK:
                done(res)
            _tick()
            _wake.set()   # the poll loop re-checks soon after any action
        threading.Thread(target=work, daemon=True, name=label).start()

    def _do_send():
        name = selected["name"]
        text = _expand_emoji_codes(composer.value or "").strip()
        if not name or not text:
            return
        if _last_roster["v"] and not _last_roster["v"].get("connected"):
            _set_composer_status("Chat is reconnecting. Your message is kept in the draft.")
            _drafts[name] = composer.value
            _focus(composer)
            return

        _set_composer_status("")
        # Optimistic: clear the box and show the bubble NOW. send_chat blocks
        # on the peer-pubkey lookup + WS send (~a second); the user must never
        # wait on that. If the send is refused, the pending bubble turns red
        # below; if it's accepted, the relay's echo files the real line which
        # replaces the pending bubble in _append_messages.
        composer.value = ""
        with thread_safe_ui.TREE_LOCK:
            typing_edit["at"] = 0.0
        _drafts.pop(name, None)   # the message left the box - draft is spent
        thread_safe_ui.refresh(composer)
        _sync_composer()
        _sync_emoji_suggestions()
        pending = _append_optimistic(name, text)
        # Confirm fast: poll every _POLL_FAST_SECONDS until the echo files the
        # real line, so the bubble flips out of "Sending…" in a few hundred ms
        # instead of waiting out an idle tick.
        _fast_until["v"] = time.monotonic() + _CONFIRM_WINDOW_S
        _wake.set()

        def done(res):
            if not res.get("ok"):
                _fail_pending(name, entry=pending, rejected=True)
                # Preserve a refused message for editing/resending, without
                # replacing anything the user has typed since pressing Send.
                if selected["name"] == name:
                    _set_composer_status(res.get("error")
                                         or "Couldn't send that message.")
                    if not composer.value:
                        composer.value = text
                        _drafts[name] = text
                        thread_safe_ui.refresh(composer)
                        _sync_composer()
                elif not _drafts.get(name):
                    _drafts[name] = text

        _run(lambda: service.send_chat(name, text), done, "cubeon-chat-send")
        _focus(composer)

    def _do_add(*, from_search=False):
        ft.context.disable_auto_update()
        with thread_safe_ui.TREE_LOCK:
            if _add_busy["v"]:
                return
            raw = (find_field.value or "").strip()
            uid = _friends.canonical_uid(raw)
            if not uid:
                if not from_search:
                    _set_status("Enter your friend's 8-digit Cubeon ID.", error=True)
                    _focus(find_field)
                return
            _add_busy["v"] = True
            add_submit.disabled = True
            thread_safe_ui.refresh(add_submit)

        def done(res):
            _add_busy["v"] = False
            add_submit.disabled = False
            thread_safe_ui.refresh(add_submit)
            if res.get("ok"):
                _set_status(f"Friend request sent to ID {uid}.")
                if (find_field.value or "").strip() == raw:
                    find_field.value = ""
                    thread_safe_ui.refresh(find_field)
                    _rebuild_friends(_last_roster["v"] or {})
            else:
                _set_status(res.get("error") or "Couldn't send that request.",
                            error=True)

        try:
            _run(lambda: service.add_friend(uid), done, "cubeon-chat-add")
        except RuntimeError:
            with thread_safe_ui.TREE_LOCK:
                done({"ok": False})

    def _accept(name):
        _forward(service.accept, name)

    def _decline(name):
        _forward(service.decline, name,
                 f"Declined {_recipient(name)}'s request.")

    def _cancel_out(name):
        """Withdraw a pending OUTGOING request.

        The row is hidden IMMEDIATELY on success. The deployed Worker now
        deletes BOTH directions on a DECLINE (2026-09-24 deploy), and
        FriendsClient.decline_request also drops the name from the cached
        roster on disk - so a cancel sticks across restarts even against an
        older Worker that keeps returning the stale row. The _canceled marker
        is belt-and-braces for the current session and drops as soon as the
        roster stops listing the name."""
        def done(res):
            if res.get("ok"):
                _canceled.add(name)
                _set_status(f"Request to {_recipient(name)} canceled.")
                _render_roster(force=True)
            else:
                _set_status(res.get("error") or "That didn't work.",
                            error=True)
        _run(lambda: service.decline(name), done, "cubeon-chat-cancel")

    def _forward(method, name, success=None):
        def done(res):
            _set_status(success if res.get("ok")
                        else (res.get("error") or "That didn't work."),
                        error=not res.get("ok"))

        _run(lambda: method(name), done, "cubeon-chat-request")

    def _do_remove(name):
        recipient = _recipient(name)

        def done(res):
            if res.get("ok"):
                if selected["name"] == name:
                    _clear_conversation()
                _set_status(f"Removed {recipient}.")
            else:
                _set_status(res.get("error") or "Couldn't remove that friend.",
                            error=True)

        _run(lambda: service.remove(name), done, "cubeon-chat-remove")

    def _clear_conversation():
        if selected["name"]:
            _drafts[selected["name"]] = composer.value
            _set_open(selected["name"], False)
        selected["name"] = None
        state["chat_composing"] = False
        transcript.auto_scroll = False
        composer.value = ""
        with thread_safe_ui.TREE_LOCK:
            transcript.controls.clear()
            activity.update(out=None, seen=None, typing=False)
            typing_edit["at"] = 0.0
            _sync_activity()
        transcript.visible = False
        empty_state.visible = True
        transcript_header.value = ""
        transcript_header.tooltip = None
        transcript_sub.value = ""
        _header_sig["v"] = None
        header_avatar.tooltip = None
        header_avatar.visible = False
        header_dot.visible = False
        header_row.visible = False
        peer_id_btn.visible = False
        remove_btn.tooltip = hover_hint("Remove friend")
        remove_btn.visible = False
        header_rule.visible = False
        composer_row.visible = False
        composer_status.visible = False
        _roster_sig["v"] = None
        for ctrl in (transcript, empty_state, transcript_header,
                     transcript_sub, header_avatar, header_dot, remove_btn, header_rule,
                     composer_row, composer_status,
                     composer, header_row, peer_id_btn):
            thread_safe_ui.refresh(ctrl)
        _sync_empty_state()
        _sync_composer()
        _sync_emoji_suggestions()

    def _confirm_remove(name):
        dlg = ft.AlertDialog(modal=True)
        dlg.title = ft.Text(f"Remove {_recipient(name)}?", size=18, color=TEXT,
                            font_family=FONT_DISPLAY)
        dlg.content = ft.Text("They'll disappear from your friends list. You "
                              "can add them back later.", size=13, color=TEXT_DIM)
        dlg.actions = [
            ft.TextButton(i18n.t("Cancel"),
                          on_click=lambda e: _dialogs.close_dialog(page, dlg)),
            ft.TextButton(i18n.t("Remove"), on_click=lambda e: (
                _dialogs.close_dialog(page, dlg), _do_remove(name))),
        ]
        _dialogs.open_dialog(page, dlg)

    # --- poll loop -------------------------------------------------------
    def _tick():
        _tick_locked()

    def _tick_locked():
        if not tick_lock.acquire(blocking=False):
            return
        try:
            try:
                roster = service.roster_payload()
            except Exception:
                roster = None
            # A socket callback can hold its lifecycle lock while delivering
            # a launcher notice. Never wait for service/socket locks while
            # holding TREE_LOCK, or neither thread can make progress.
            if roster is not None:
                with thread_safe_ui.TREE_LOCK:
                    _apply_identity(roster)
                    _render_roster(roster)
            else:
                with thread_safe_ui.TREE_LOCK:
                    if roster_loading.visible:
                        roster_loading.visible = False
                        friends_col.controls.clear()
                        _set_status("Couldn't load friends. Chat will retry.", error=True)
                        _refresh(friends_col)
            with thread_safe_ui.TREE_LOCK:
                name = selected["name"]
                generation = history["generation"]
                typed_at = typing_edit["at"]
                should_send_typing = typed_at > typing_edit["sent"] and time.monotonic() - typed_at < 3
            if name:
                viewing = (state.get("active_tab", "chat") == "chat"
                           and state.get("window_focused", True)
                           and not state.get("account_open", False))
                _set_open(name, viewing)
                send_typing = getattr(service, "send_chat_typing", None)
                if viewing and should_send_typing and callable(send_typing):
                    if send_typing(name):
                        with thread_safe_ui.TREE_LOCK:
                            typing_edit["sent"] = max(typing_edit["sent"], typed_at)
                with thread_safe_ui.TREE_LOCK:
                    _sweep_pending()
                history_failed = False
                try:
                    kwargs = ({"viewing": viewing, "viewer": "launcher"}
                              if callable(getattr(service, "set_open_conversation", None))
                              else {})
                    payload = service.chat_payload(
                        name, last_seq.get(name, -1), **kwargs) or {}
                except Exception:
                    payload = {}
                    history_failed = True
                with thread_safe_ui.TREE_LOCK:
                    if name == selected["name"] and generation == history["generation"]:
                        changed = history["loading"] or history["failed"] != history_failed
                        history.update(loading=False, failed=history_failed)
                        messages = payload.get("messages") or []
                        history_cursor = payload.get("history_cursor")
                        _append_messages(messages, name, snapshot=isinstance(history_cursor, int))
                        if isinstance(history_cursor, int):
                            last_seq[name] = history_cursor
                        activity.update(typing=bool(payload.get("typing")), seen=payload.get("seen_id"))
                        _sync_activity()
                        if changed and not messages:
                            _sync_empty_state()
                if viewing:
                    _mark_read(name)
            # Head-thumbnail work runs LAST, after the roster, messages and
            # read receipts for this tick are already on screen. It paints
            # only the next 2-3 faces and never delays a message appearing.
            _flush_face_batch()
        finally:
            tick_lock.release()

    def refresh():
        # The pane is retained and already has its history. Reading service
        # metadata/history on the navigation callback blocks the tab swap.
        # Wake its existing worker to fetch only messages after last_seq.
        if poll_thread.is_alive():
            _wake.set()
        else:
            _tick()  # initial/headless build or unavailable worker

    def _poll_interval():
        """How long the poll loop sleeps before its next tick.

        Idle (no conversation open, nothing in flight) keeps the old relaxed
        1.5s; an open conversation means someone is watching the transcript,
        so new lines land in half a second; and for a couple of seconds after
        a send we poll fastest, which is what confirms the sender's own bubble
        promptly instead of making them watch "Sending…"."""
        if (any(not p["failed"] for q in _pending.values() for p in q)
                or time.monotonic() < _fast_until["v"]
                or _face_queue):
            return _POLL_FAST_SECONDS
        if selected["name"]:
            return _POLL_ACTIVE_SECONDS
        return _POLL_SECONDS

    def _poller():
        while not stop.is_set():
            try:
                _tick()
            except Exception:
                pass
            if _wake.wait(_poll_interval()):
                _wake.clear()

    def _poller():
        while not stop.is_set():
            try:
                _tick()
            except Exception:
                pass
            if _wake.wait(_poll_interval()):
                _wake.clear()

    # --- layout ----------------------------------------------------------
    # Two quiet glass cards on the shared key art: a narrow roster rail and
    # the conversation. The outer panes stay transparent/flat (the tab sits
    # flush on the backdrop); the cards are inner surfaces with a lit hairline
    # rim - no blur, so list scrolling and message updates stay cheap.
    sidebar = _panel(
        ft.Column(
            [
                ft.Container(
                    ft.Text(i18n.t("Chat"), size=24, color=TEXT, font_family=FONT_DISPLAY),
                    height=34, alignment=ft.Alignment.CENTER_LEFT,
                ),
                search_box,
                filter_row,
                friends_col,
                ft.Container(height=1, bgcolor=GLASS_EDGE),
                ft.Container(
                    content=ft.Row(
                        [
                            you_avatar,
                            ft.Column(
                                [
                                    you_text,
                                    ft.Row([ft.Text("ID", size=10, color=TEXT_FAINT,
                                                    weight=ft.FontWeight.W_600),
                                            your_id_text], spacing=6),
                                ],
                                spacing=2, tight=True, expand=True,
                            ),
                            copy_id_btn,
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    bgcolor=GLASS_FIELD,
                    border=ft.Border.all(1, GLASS_EDGE),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    tooltip=hover_hint("Share your Cubeon ID so friends can add you"),
                ),
            ],
            spacing=10,
            expand=True,
        ),
        padding=ft.Padding.only(left=12, right=12, top=12, bottom=12),
        border_radius=ft.BorderRadius(RADIUS_LG, 0, RADIUS_LG, 0),
        expand=True,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )
    left = ft.Container(
        width=336,
        padding=ft.Padding.only(top=12, bottom=12),
        content=sidebar,
    )

    # The hairline rule under the conversation header. It only makes sense
    # when a header exists - with no friend selected the header is invisible,
    # and this rule alone rendered as a stray floating line across the pane.
    header_rule = ft.Container(height=1, bgcolor=GLASS_EDGE, visible=False)
    header_row = ft.Container(
        content=ft.Row([
            header_avatar_stack,
            ft.Column([transcript_header, transcript_sub], spacing=2,
                      expand=True, tight=True),
            peer_id_btn, remove_btn,
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.only(left=16, right=12, top=12, bottom=10),
        visible=False,
    )
    conversation = _panel(
        ft.Column(
            [
                header_row,
                header_rule,
                conversation_host,
                activity_row,
                emoji_host,
                composer_row,
            ],
            spacing=0,
            expand=True,
        ),
        border_radius=ft.BorderRadius(0, RADIUS_LG, 0, RADIUS_LG),
        expand=True,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )
    right = ft.Container(
        expand=True,
        padding=ft.Padding.only(top=12, bottom=12),
        on_size_change=_on_pane_size,
        size_change_interval=100,
        content=conversation,
    )

    class _ChatRoot(ft.Row):
        # Keep the root contract explicit: the shared backdrop owns these
        # effects, so the chat row itself never paints a nested surface.
        blur = None
        gradient = None
        bgcolor = None
        border = None

    # One continuous window: the roster rail and conversation share a seam
    # (no floating gap between two separate cards).
    root = _ChatRoot(
        [left, ft.Container(width=0), right],
        spacing=0,
        expand=True,
        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
    )

    # Poll only after every control exists, so a tick can never touch an
    # unassigned local; then reconcile once immediately for the first paint.
    poll_thread = threading.Thread(target=_poller, daemon=True,
                                   name="cubeon-chat-tab")
    poll_thread.start()
    refresh()
    return root, refresh
