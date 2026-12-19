[Documentation](../README.md) / Architecture

# Architecture

Cubeon has a Python desktop launcher, a Fabric companion mod, and Cloudflare
Workers for online features. Minecraft runs as a separate Java process on
the user's computer.

```mermaid
flowchart LR
    subgraph Launcher[Desktop launcher]
        UI[Flet interface] --> Core[Game and service modules]
        Core --> Bridge[Local API bridge]
    end
    Core -->|Launch| Game[Minecraft Java process]
    Game <-->|Companion mod HTTP| Bridge
    Core <-->|HTTP and WebSocket| Workers[Cloudflare Workers]
```

The localhost bridge is used by the companion mod in Friends-enabled
configurations. Vanilla launches do not require that integration.

## Components

| Location | Responsibility |
| --- | --- |
| `main.py` | Application startup, window setup, navigation, and launch orchestration |
| `ui/` | Flet tab builders and dialogs |
| `cubeon/` | Launching, storage, downloads, services, and shared UI support |
| `launcher_core.py` | Compatibility facade for the underlying Python modules |
| `assets/brackets.json` | Minecraft and client-version compatibility matrix |
| `packaging/` | Platform build and installer scripts |
| `tools/` | Regression checks, development harnesses, and release tools |

Most game and service logic can run without a Flet page. The `cubeon/`
package also contains UI helpers such as theme and motion; it is not a
strictly UI-free package.

## Desktop UI

`main.py` owns shared configuration and session state. Tab builders receive
the state and callbacks they need, returning a control tree and refresh
functions. Tabs are constructed lazily and retained for later navigation.
The shell wraps each tab in `ui.chrome.TabPane`. During a navigation repaint,
`thread_safe_ui.update_scope` enables Flet isolation at those panes, so the
parent Stack sends visibility without traversing retained libraries or
transcripts. Content changes repaint their own controls or hosts. Ordinary
full-page updates retain normal traversal for existing handlers; the isolation
scope is applied during the actual diff, including queued worker updates.
`ui.chrome.TabReveal` keeps the launcher panes in fixed Stack slots. The rail
icon projects a center onto the adjacent pane edge. One 460 ms native mask
animates the front pane while both pages keep their layout bounds. An incoming
front pane grows a circular clip. An outgoing front pane opens a circular
cutout. A scoped shell update starts the transition and a second update settles
it. Reduced Motion and switches within Servers select immediately. The Server
chips are part of the shared Server viewport and reveal with its page.
`ui.chrome.TabEntryQueue` prepares native first visits on one page-context
worker. An idle worker can prepare Mods, Stats or Settings on rail hover and
attach the pane hidden. Hover never replaces queued navigation or starts Chat,
Wardrobe or Servers. Direct first visits keep the current page visible during
construction, then attach and reveal the new pane in one shell update.
Server forms are ready after the initial snapshot or load error. Same-server
refreshes preserve drafts and keep forms editable. Stats and Screenshots read
their initial local data before opening. Settings applies the selected section
and fits its navigation to the pane width before the first paint.
Warm navigation refreshes wait for the reveal to settle. The screenshot
gallery retains its cards and selected preview.
One worker loads thumbnail PNG bytes for the current viewport, nearby rows
and the first screen that Flet shows on re-entry. It releases artwork beyond
those rows and drops late loads for cards that have left the window.
Rapid navigation keeps the latest pending entry,
and generation checks keep hidden completions from changing the visible tab.
Do not prebuild heavy tabs on the UI event loop after startup. Mods queues the
embedded Modpacks build on its first category visit, and fresh cached Mods
navigation skips unchanged installed-list rendering. Mods, Modpacks and
Plugins share the retained Browse and Installed viewport and its pane slide.
Entering embedded Modpacks uses the same movement. The Mods category selector
shifts its selected icon within the button while the tint clears.
The 64px sidebar uses Flet icons and a slim accent marker. `ui.chrome.NavSlider`
moves the marker using native offset animation inside a separate, noninteractive
paint viewport, so animation frames do not relayout the rail or repaint tab
content. It shares the tab-switch patch and reuses existing window resize events;
unchanged scroll events cause no paint. The settle is 120ms; reduced motion
snaps it into place. Native animations still require renderer frames, so headless
diff timings do not certify native frame rate.
The active glyph uses the accent color; tiles stay transparent, and keyboard
focus has a neutral outline. Server sub-tabs share the Servers position, and
Settings remains pinned below the rail.
Mods' content selectors retain the supplied Mods, Modpacks, Resource Packs and
Shaders SVGs and their original artwork colors.

Feature pages share the current version's bundled blurred artwork. The sidebar
and title bar add a darker tint to the same artwork. Overview and Stats tint
that artwork behind their panels. Wardrobe uses the same translucent card fills
and rims as Mods and lets the artwork show through its library grid. Play keeps
the sharp cover with the instance heading and tools at the top. Its footer
crops the pre-blurred artwork at the window's coordinates and contains the
instance picker, FPS Boost and native launch buttons. The profile chip opens
Wardrobe. Its name tag and Settings → Account edit the same launcher username.

`ui/mods_tab.py::ModsView` loads the selected content pane through
`_load_visible_content()`. Browse starts the first provider page, then requests
installation badges after results arrive. Installed loads its snapshot before
starting the automatic compatibility check. `InstalledSnapshot` includes the
instance's verified loader, read once on the worker; tile rendering uses that
snapshot while actual installation actions revalidate the on-disk instance.
`cubeon/mod_catalogue.py::ProviderPage` keeps independent pending, successful
and failed provider outcomes. Hidden completions cache data; returning paints
the latest cached page without restarting its requests. Icon metadata updates
repaint only changed artwork holders. The public builder still returns four
values: root, installed refresh, entry hook and profile refresh.

Downloads and service polling must not block UI handlers. Background tree
mutations use `thread_safe_ui.TREE_LOCK`. Pass one changed control or its
containing panel to `thread_safe_ui.refresh(control)` to repaint it on Flet's
event loop. Worker bursts coalesce per control and event loop, with pending
keys cleared before diffing so a mutation during a paint can request another
delivery.

Refreshing a label, unread count, or presence ring should not recreate its
parent row or retransmit unchanged artwork. Existing controls can be updated
in place. See [Launcher](launcher.md) for more detailed entry points.

Appearance's `ui/color_studio.py` uses a responsive native hue/saturation wheel,
one brightness slider and a hex field with a retained launcher preview. Pointer
events perform no image decoding, filesystem work or saves. `launcher_palette`
retains the validated seed, depth and vividness recipe for compatibility;
choosing a color preserves existing depth/vividness values. `color_templates.py` derives
contrast-checked dark surfaces and accents while preserving semantic colors.
The package startup hook applies it before UI token imports; explicit color
flags and installer mode retain their palette overrides. Saving is transactional
and takes effect after a launcher restart.

## Game launch

The Play flow selects a Minecraft version and loader, installs missing
components, prepares the selected instance's content, and starts Java.

- `cubeon/versions.py` handles game versions and installation.
- `cubeon/mod_loaders.py` handles loader installation.
- `cubeon/launch.py` constructs the game command and starts the process.
- `cubeon/instances.py` reads installed-instance metadata.
- `cubeon/mods.py`, `modpacks.py`, and `content.py` manage installed content.
  Individual Mods discovery combines Modrinth and CurseForge through
  [the provider catalogue](mod-catalogue.md).

Selecting an installed instance must use that instance's loader, not leave
an unrelated loader toggle selected. Shared downloads can be reused, but
one instance's active mods or packs must not leak into another.

The storage and synchronization model is described in
[Content storage](content-storage.md) and [Mod management](mod-management.md).

## Identity and local state

The launcher's files live under `~/.cubeon_launcher/`; game files default
to `~/.cubeon_minecraft/`. `cubeon/paths.py` defines these locations.

An offline Minecraft username is not an authenticated Microsoft identity.
Cubeon's skin identity uses a public UUID and private capability token in
`auth_key.json`. The friends service has its own persisted identity and
relay-assigned ID. Do not treat display names as ownership credentials or
publish local identity files in diagnostic reports.

## Friends and the companion mod

`cubeon/friends_service.py` owns the process-level social service. The Chat
tab consumes that service directly; the in-game mod uses the authenticated
localhost bridge in `cubeon/local_api.py`. Both views operate on the same
launcher service rather than opening unrelated chat sessions.

The Worker handles presence and signaling. Direct-message encryption is
implemented in `cubeon/e2ee.py`. Voice audio is an optional dependency;
signaling support does not imply that audio is installed.

Friends can be disabled in a packaged build. `cubeon/features.py` resolves
the build marker and configuration override. See [Friends](friends.md),
[Networking](p2p.md), and the protocol reference in `cubeon_web`.

## Backend services

| Worker | Responsibility |
| --- | --- |
| `cubeon-skins.js` | Skin identity, uploads, cape delivery, and CustomSkinAPI reads |
| `cubeon-invites.js` | Invite-code creation and resolution |
| `cubeon-friends.js` | WebSocket presence, chat, groups, and call signaling |
| `cubeon-downloads.js` | Public download access to release assets |
| `cubeon-waitlist.js` | Website waitlist |

Hosted service source and Wrangler configuration live in the `cubeon_web`
repository. Configuration
in the repository is not proof of a currently healthy deployment. Follow
that repository's Worker guide for deployment and verification.
