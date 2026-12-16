# The UI Layer - `main.py` + `ui/`

> How the user interface is structured, how tabs are built, and how the Play button orchestrates everything.

---

## Architecture

```
main.py
  ├── Sidebar (nav buttons, brand, "Signed in as")
  ├── Content area (switches between tabs)
  │     ├── play_tab          (inline in main.py, ~1500 lines)
  │     ├── profile_tab       (inline in main.py, ~200 lines)
  │     ├── settings_tab      (inline in main.py, ~300 lines)
  │     ├── mods_tab          (ui/mods_tab.py)
  │     ├── modpacks_tab      (ui/modpacks_tab.py)
  │     ├── server_console_tab    (ui/server_tab.py)
  │     ├── server_plugins_tab    (ui/server_tab.py)
  │     ├── stats_tab         (ui/stats_tab.py)
  │     ├── chat_tab          (ui/chat_tab.py, Friends-enabled builds only)
  │     └── server_settings_tab   (ui/server_tab.py)
  └── Backup system (Settings section)
```

**Why Play/Profile/Settings are inline:** These tabs have the most complex state wiring (version dropdown, loader toggle, play button, username fields, avatar). Keeping them in `main.py` avoids passing 50+ widget references between files. The other tabs are simpler and live in `ui/`.

---

## main.py - The Core

### Startup Flow

```python
def main(page: ft.Page):
    # 1. Thread-safe UI
    thread_safe_ui.install(page)

    # 2. Window config
    page.title = "Cubeon Launcher"
    page.window.width = 1180
    ...

    # 3. Load config
    cfg = core.load_config()

    # 4. Ensure identity
    core.ensure_auth_key()

    # 5. Build sidebar
    sidebar = build_sidebar(...)

    # 6. Build all tabs
    play_tab = build_play_tab(...)
    mods_tab, refresh_mods, ... = build_mods_tab(...)
    modpacks_tab, ... = build_modpacks_tab(...)
    server_tab, ... = build_server_tab(...)

    # 6b. Friends service backs BOTH the in-game mod (via localhost bridge) and
    #     the launcher's own Chat tab (ui/chat_tab.py, built lazily).
    friends_service = FriendsService(cfg, state, friends_client); friends_service.start()
    friends.ensure_identity()   # mint the secret-derived handle on first run

    # 7. First paint
    refresh_version_list()

    # 8. Bring up Friends connection (only if an identity predated this launch;
    #    a freshly minted one connects when the Chat tab first opens)
    friends_client.connect()
```

### Sidebar and tab entry

The launcher has a fixed 64px rail of native Flet icons and a sliding accent
marker. Native offset tweening runs inside its own small paint viewport, keeping
animation out of tab-content painting and rail layout. Selection colors the
active glyph; the surrounding tile stays transparent. Keyboard focus has a neutral
outline, and active hover keeps the accent. Servers sub-tabs share one selected
icon, and Settings is pinned below the scrolling navigation area. The content
selectors inside Mods retain the supplied SVGs for Mods, Modpacks, Resource Packs
and Shaders, with their original artwork colors.

`switch_tab()` changes visibility on retained `TabPane` wrappers and paints the
shell through its parent Stack. Native first visits mount a lightweight loading
pane; `TabEntryQueue` constructs the tab off the UI event loop, commits under
`TREE_LOCK` and publishes only for the current navigation generation. Completed
hidden tabs stay cached. Headless callers prepare inline. Content refreshes
follow the shell paint and target their own controls; worker repaint bursts
coalesce per control and event loop.

### Mods loading responsibilities

`ui/mods_tab.py::ModsView` owns retained controls and routes entry, content-type
changes and Browse/Installed changes through `_load_visible_content()`.

| Work | Owner and timing |
| --- | --- |
| Catalogue requests | First page from each provider on Browse entry; later pages on demand |
| Partial provider outcomes | `cubeon/mod_catalogue.py::ProviderPage`; successes, failures and pending sources stay independent |
| Installed data and instance loader | `InstalledSnapshot`, read through `BackgroundRefresh` after Browse results arrive or on Installed entry |
| Installed cards and automatic checks | Built/run for Installed, after its snapshot completes; fresh snapshots are reused |
| Install eligibility | Cached verified loader while painting; actual install actions recheck the selected instance |
| Icons | Retained holders repaint when artwork actually changes |

A cached return does not replay searches or remount rows. Work completed while
Mods is hidden updates caches; reopening displays the latest cached page.
Install, toggle and remove completions update their captured instance's inventory
even after selection changes, while status and repaints stay with the current
instance. A hidden completion preserves another instance's pending refresh.
Changing a profile while hidden defers fetching until entry. Selecting embedded
Modpacks keeps its existing lazy builder and stops hidden Mods publication.
The four-value `build_mods_tab()` callback interface remains compatible.

Canonical Rust instances use Horizon's API in the same view for content-mod
browsing, details, releases, `.hmod` import, enable/disable and removal. Native
code remains unavailable with its compatibility reason. See
[the Horizon catalogue contract](mod-catalogue.md#horizon-content-mods-for-rust)
for package verification, conversion and native storage paths.

Regression checks: `test_mod_ui_stability.py`, `test_mod_catalogue.py`,
`test_rust_mods.py`, `test_tab_navigation.py`, `test_mods_management_ui.py` and
`test_tab_repaint_scope.py` in `tools/`.

### The Play Tab (Inline)

The Play tab is the most complex. Its composition is a deliberate hierarchy:
page heading ("Play" + "Launch Minecraft your way.") → one compact, top-aligned
hero card with three bands separated by `pixel_divider()`:

**Instance header:**
- Grass-block emblem, instance title ("Minecraft 1.20.1"), loader chip + version meta
- Rename/Delete instance buttons (Delete is dim until hovered)

**Configuration:**
- Game version (dropdown button) | Account (username) on one row, both 48px
- Mod loader segmented toggle (Vanilla/Fabric/Quilt/Forge/NeoForge); selected
  segment = solid deep green thumb (`ACCENT_DEEP`, the `#052400` secondary) +
  green semibold label (the dot only marks "installed for this version")
- Version dropdown filters online/offline via the picker dialog

**Action footer:**
- PLAY button (changes color/text based on state) right-aligned at 280px
- Progress bar + status text

The card is never stretched to fill the window; blank canvas below it is
intentional negative space, not extra card padding.

**Play button states:**
| State | Color | Text | Action |
|-------|-------|------|--------|
| `play` | Green | "PLAY" | Launches game |
| `download` | Cyan | "DOWNLOAD & PLAY" | Installs version, then launches |
| `busy` | Dim | "WORKING..." | Disabled, shows progress |
| `running` | Green accent | "GAME RUNNING..." | Disabled while game is open |
| `incomplete` | Red | "INCOMPLETE INSTALL" | Disabled, version is broken |

**Version filtering:**
The online version list has 600+ entries. A live filter field narrows it as you type (e.g. "1.20" → only 1.20.x releases). The filter is hidden when only installed versions are shown (short list, no need).

### The Profile Tab (Inline)

Shows:
- Avatar with animated parrot
- Username field (mirrors the Play tab's field)
- Profile picture upload/remove
- In-game skin section (reuses `build_skin_section()` from `skin_tab.py`)
- Hat picker
- Cape picker

### The Settings Tab (Inline)

Shows:
- RAM slider (bounded by system RAM, with warning above recommended)
- Window resolution fields
- Java path field
- Backup system (enable/disable, frequency, restore)

---

## ui/mods_tab.py

**Purpose:** Browse/download mods from Modrinth, manage installed mods.

**Structure:**
```
Header ("Mods" / "Resource Packs" / "Shaders")
  ├── Content-type tabs (text_tab style, underline indicator)
  ├── Search field (live search with debounce)
  ├── Category chips (collapsed behind "..." button)
  ├── Browse results (paginated, 5 per page)
  │     ├── Recommended/popular mods
  │     └── Search results
  └── Installed list
        ├── Filter field
        ├── Mod rows (icon + name + size + toggle + delete)
        └── "Show all" expander
```

**Key behaviors:**
- **Live search:** Typing triggers a debounced search (450ms). No search button needed.
- **Popular Mods:** With an empty search, scrolling near the bottom appends the
  next batch of up to 24 hits per provider. The grid keeps existing cards and
  its scroll position. Retry fetches each failed provider again at the same offset.
- **Category filters:** Collapsed behind a "..." button to save vertical space. Green dot shows when a filter is active.
- **Content type switching:** The same UI works for Mods, Resource Packs, and Shaders. Mods use per-profile folders; resource packs/shaders go into shared game folders.
- **Mod icons:** Installed mods only store their Modrinth slug, not the icon URL. A bulk slug→icon lookup fetches real art after the list renders.
- **Mod detail menu (2026-09-12):** clicking any mod row (browse or installed, except protected/system files) opens `open_mod_detail()`, all screenshots in a scrollable strip, a compact meta line, a one-click **"Install latest"** (or "You're up to date"), the description collapsed behind **"Read more"**, and versions grouped so only ~8 compatible builds show with a **"Show all N versions"** toggle. Uses `cubeon/dialogs.py` + `thread_safe_ui.refresh`.
- **Automatic repair:** `cubeon/mods.py:mod_doctor()` fixes leftover duplicate copies, missing required dependencies, jars built for the wrong loader/version, and mods that declare a version conflict via Fabric's `breaks` (read from each jar's own `fabric.mod.json`: Modrinth doesn't expose it). A clash with no compatible replacement on either side turns the clashing mod off (reversible) so the game still launches. It runs after installs (browse, detail, install-from-file) and on the Installed pane's explicit "Fix problems" review. It no longer runs proactively when an instance is selected, and the launch path runs only the config-only `include=("launch",)` pass, so ignoring or declining the doctor can never block a launch. Crash repair is a small, evidence-first flow in `cubeon/crash.py`: Fix crash reads the newest crash log, says what happened in one sentence, then runs the same dependency/conflict/launch-config checks and fixes what they can (RAM, a rejected JVM option, a corrupt jar, mod deps/conflicts). There is no separate crash-diagnosis engine. User-facing wording stays "Fix problems" / "Fixed N of M problem(s)", the word "doctor" never reaches the UI.

---

## ui/modpacks_tab.py

**Purpose:** Browse/install Modrinth modpacks.

**Structure:**
```
Installed packs list
  ├── Pack cards (name, version, mods, Play button)
  └── "Install from file" button

Browse packs
  ├── Search field
  ├── Pack results (icon, name, description, install button)
  └── Install flow (confirmation → progress → done)
```

**Install flow:**
1. User clicks "Install" on a browse result
2. Summary dialog shows pack name, version, mod count
3. User confirms
4. Background thread: download `.mrpack` → install MC version → install loader → download mods → extract overrides
5. Pack appears in "Installed" list

---

## Friends - there is no Friends tab

**Purpose:** Social features - Cubeon name, friends list, friend requests, P2P worlds.

**Where the UI lives:** inside Minecraft. `mod/` is a Fabric mod that adds a
Friends button to the game's own pause menu and draws Minecraft's widgets. You
want your friends list when you're *in a world* deciding who to invite, not
behind an alt-tab, so the UI went to where the player already is.

**Where the logic lives:** `cubeon/friends_service.py` - headless, no Flet. It
owns the realtime client's callbacks, the P2P state machine, and a notification
feed. `cubeon/local_api.py` exposes it over 127.0.0.1 with a random token
written 0600 to `~/.cubeon_launcher/local_api.json`; the mod reads that file.

```
Minecraft (mod/)                 launcher (this process)
  CubeonClientScreen  --HTTP-->  local_api.py  -->  FriendsService
    polls GET /friends, /status, /events?since=
    POSTs /invite /join /add /accept /decline /remove
          /whitelist /rename /cancel /retry
```

**Key behaviors:**
- Connects at startup, so presence is live before the game even launches
- One jar per Minecraft bracket (`assets/brackets.json`), installed into the active
  Fabric profile at launch by `cubeon/cubeonfriends.py`
- Every notification the tab used to toast is an event in the feed the mod drains

**Adding an in-game action:** add the method to `FriendsService`, a setter +
route to `local_api.py`, a call to the mod's `Bridge.java`, and a button in
`CubeonClientScreen.java`. `tools/test_friends_service.py::test_contract`
reads the mod's source and fails if the launcher doesn't serve what it calls.

---

## ui/server_tab.py

**Purpose:** Local Paper server management.

**Three sub-tabs:**
1. **Console** - live server output, command input, start/stop buttons
2. **Plugins** - install/search/toggle/delete plugins from Modrinth
3. **Settings** - motd, gamemode, difficulty, max players, view distance, whitelist, EULA

**Key behaviors:**
- Server process is tracked per-version in `_server_processes`
- Orphan detection finds servers left running from previous sessions
- "Smooth mode" auto-installs a curated low-ping plugin stack
- AuthMe is auto-installed and protected from deletion (it's the login security layer for public servers)

---

## ui/skin_tab.py

**Purpose:** Skin, cape, shoulder-item and back-item management. Embedded in
the Profile tab. Hats were removed on 2026-09-16; do not reintroduce them.

**Structure:** one preview, four panes switched by `text_tab` tabs.
```
In-Game Skin   Your Skins (None + uploads, each Use/Delete) + Upload
Cape           Your Capes (None + shared Cubeon cape + uploads) + Upload
Shoulder       Shoulder item tiles (None + 10 items) from cubeon.cosmetics
Back           Back item tiles (None + 10 items) from cubeon.cosmetics
```

**Key behaviors:**
- Previews render from the actual skin pixels using PIL (no external API); the
  3D body in the pane is the shared native-client preview.
- Skin "None" writes the built-in Steve sheet to CSL LocalSkin and forces the
  classic model, so a previously published Worker skin does not win locally.
- Cape "None" writes a transparent LocalSkin cape and sets `hide_cubeon_cape`,
  which also hides the shared cape in the preview. Friends still see the
  published skin and shared cape; there is no delete route for those.
- Switching pane turns the model (cape/back face away, shoulder at 25 degrees)
  so the choice is visible immediately.
- The skin section rebuilds every time the Profile tab opens to reflect the
  current version/loader.
- Uses a shared FilePicker passed in from main.py (not creating its own each
  rebuild).

---

## ui/chat_tab.py

**Purpose:** the launcher-side social screen, friend roster + presence, incoming
/ outgoing requests, and encrypted DMs. It drives the process-scoped
`FriendsService` **directly** (the same object the in-game mod reaches through
the localhost bridge), so friends/chat work without launching Minecraft.

**Structure:**
```
Chat
  ├── Left rail (290px)
  │     ├── header: "Chat" + connection dot + Connected/Connecting/Add-on missing
  │     ├── identity: avatar + "You are <auto handle>" + "Your Cubeon name"
  │     ├── rename field + save (adds the secret number)
  │     ├── add-friend field (person-add prefix icon) + send
  │     ├── Requests (only shown when there are any: accept / decline / pending)
  │     └── Friends (avatar initial, name, presence / playing version)
  └── Right pane
        ├── conversation header (avatar + name + presence) + remove-friend button
        ├── transcript (empty state centered until a friend is picked)
        └── composer (rounded field + square accent send button)
```

**Key behaviors:**
- The conversation list follows the newest message time on each roster
  refresh. Unread conversations have badges and their own filter.
- The transcript is a bounded reversed lazy list: newest messages are first,
  with latest at offset zero. Manual scrolling uses the native viewport without
  a Python scroll callback or a latest button. Opening or sending requests
  offset zero. Queued jumps check conversation generation
  and tab visibility, and own their asynchronous listener completion.
- Link previews reuse the responsive inline image control for direct image/GIF
  URLs and Giphy `gifs`, `stickers`, and `embed` share pages. Giphy IDs resolve
  locally to its GIF CDN; preview activation opens the original shared URL.
  YouTube uses a thumbnail card, and other HTTP(S) links use a host/URL card.
  Rich media takes precedence over a plain link in the same message, with no
  page-metadata fetch or relay change.
- Built lazily; only exists in `features.friends_enabled()` builds. In a public
  build `service is None` and the tab returns a static notice.
- Polls on its own daemon thread (`_POLL_SECONDS = 1.5`) via
  `cubeon/thread_safe_ui.py`, never calls Flet from the service's threads.
- Opening the retained Chat tab wakes its poll worker to refresh the roster and
  fetch any new messages for the selected conversation.
- The Cubeon name is automatic: `friends.ensure_identity()` mints a deterministic
  `Player_<sha256(secret)[:8]>` handle; there is no claim prompt. See
  [the launcher identity reference](launcher.md#configpy) for the identity model.
- The rename field calls `FriendsService.rename_unique(base)`, which appends a
  4-digit number derived from the same secret ("Dragon" -> "Dragon4821") and
  retries if that exact handle is already taken. Prefilled with the current stem
  via `friends.name_base()`.
- Service calls that hit the network (`send_chat`, `add_friend`, accept/decline,
  remove, rename) run through the module's `_run()` helper on a daemon thread -
  a Flet click handler is on the UI thread and must never block on I/O.
- **Presentation (2026-09-11 rework):** message bubbles hug their text (width
  measured from the longest line, capped at half the window) instead of all
  being a fixed 380px; "mine" bubbles are an `ACCENT_TINT` wash (not a solid
  green slab) so green stays semantic; avatars are stable per-name colors from
  `theme.AVATAR_COLORS`; the empty state is centered in the pane; message text
  uses the clean body font, not mono.

---

## Shared Patterns Across Tabs

### Builder Functions

Every tab module exports a builder function:

```python
def build_mods_tab(page, cfg, state, version_dropdown, *, section_label, BG, ...):
    # Build widgets
    return mods_tab, refresh_mods_list, load_recommended_mods, ...
```

Returns: (tab_widget, callback1, callback2, ...). The callbacks let `main.py` trigger refreshes from other tabs (e.g., "version changed → refresh mods list").

### State Sharing

Two shared dicts flow through the system:
- `cfg` - persistent settings (saved to disk)
- `state` - transient runtime state (rebuilt on startup)

Both are passed by reference, so any module can read/write them.

### Background Threads

Every long operation (download, install, network call) runs on a daemon thread:

```python
def worker():
    try:
        result = core.do_something(...)
        # Update UI
        status_text.value = result
        page.update()
    except Exception as ex:
        status_text.value = f"Error: {ex}"
        page.update()

threading.Thread(target=worker, daemon=True).start()
```

### Error Display

Business logic returns result dicts, not exceptions:

```python
result = core.some_operation()
if result["ok"]:
    status_text.value = "Success!"
else:
    status_text.value = result["message"]  # Already human-readable
```

### FilePicker Registration

Flet FilePickers must be registered once and reused. Every tab that needs file picking follows this pattern:

```python
# Created once in main.py
skin_file_picker = ft.FilePicker()
page.overlay.append(skin_file_picker)

# Passed to the tab builder
build_skin_section(page, cfg, ..., file_picker=skin_file_picker)

# The tab points on_result at its own handler
file_picker.on_result = on_files_picked
```

Creating a new FilePicker each rebuild would silently break - only the first registration ever receives results.
