# Cubeon Bench

A local Minecraft Java texture-pack and skin editor. Projects, imported files,
preferences, and activity stay in your browser. No account is required.

The public `/cubeon-bench` entry shows the landing page on your first visit.
Opening the workspace saves `cb-bench-entered` locally; later visits open
`/cubeon-bench/workspace` directly. Existing `cb-data` workspace saves also skip
the introduction, without moving or changing projects. `/cubeon-bench/landing`
always opens the introduction; blocked browser storage leaves it available.

Both surfaces use the main site's cookieless Vercel Web Analytics endpoint.
Only page visits are counted, not project names, edits, files or local activity.
The public landing page is indexable; the workspace uses `noindex, follow`.
Run `python3 tools/prepare_bench_site.py` from the repository root after landing
edits to sync `index.html`, maintain the sitemap entry and rebuild the social card.

**Log out** is available at the top of Settings and in the profile menu. It
saves your workspace and returns to Welcome, staying logged out after a reload.
Your projects and preferences remain on this device; choose **Open Bench**
to return. If saving fails, the workspace stays open so you can retry or back up.

## Run locally

From this directory, run:

```sh
python3 tools/serve.py --port 8000
```

Open **http://127.0.0.1:8000/cubeon-bench/**. Use the same address, port, and
browser profile to access your saved projects. This server serves only the app.
The main website serves it at `/cubeon-bench`.

The landing page is **http://127.0.0.1:8000/cubeon-bench/landing**. Explore
the texture-editing stations, switch the screenshot theme, and inspect the
interactive feature inventory. Google sign-in is marked **Coming soon**; guest
links open the workspace. Its design and font assets work offline. Test the
landing with `python3 tools/test_landing.py`; `--capture-editor` refreshes editor
screenshots using an isolated browser profile.

Directly opening `workspace.html` supports file mode and bundled textures. Localhost
or HTTPS provides the complete IndexedDB storage and app installation workflow.

## Editing and projects

Choose **New project** on Home to open the project sidebar and start a skin or
texture pack. Projects support
renaming, duplication, favorites, search, sorting, and export. Deleted projects
stay in **Settings → Trash** until permanently removed. **Pack details** opens
the same sidebar to edit the description, creator, version, Minecraft
compatibility, and an optional PNG icon.

The library contains 3,964 original Minecraft PNGs with native proportions,
transparency, and animation sheets. New packs support Original, 2×, 4×, and 8×.
Imports retain their resolution. Block previews use companion faces, items show
pixel edges, and skins use Minecraft's 64×64 layout. Rose bushes and other crossed
textures preview on two diagonal planes. Crops such as wheat and aquatic plants
such as seagrass use four inset planes. Layer depth follows those surfaces in the
editor. Static block textures and square item textures at 16×16 and above support
layer depth. Geometry export covers mapped cuboid models and static square items.
Imported JSON models are preserved in exports and previews use the built-in geometry.

**Mirror raised depth** adds a layer's raised pixels to the opposite side in
the preview and on supported exported models. Recesses stay on the edited
face. The setting is saved with the layer and follows undo and redo.

The default tools are **Draw**, **Erase**, **Fill**, and **Pick**. Choose a color,
then paint on the canvas. **More tools** contains shapes, selection, and shading;
their keyboard shortcuts also open the relevant controls. **More colors and
opacity** contains HEX, opacity, studio colors, and recent colors. Mirroring
and custom brush sizes are under **Brush settings**.
Choose **Glow** in the canvas tool dock or press **J**. Drag with the selected
color to paint a bright center and fading halo. Brush size controls the spread,
and opacity controls the strength. Each stroke edits the active layer and
exports with the texture pixels.
On supported 3D textures, use the layer's **3D depth** slider or type an exact
value beside it. Both controls adjust the depth in steps of 0.001 Minecraft model
unit. Pixel relief and pack model geometry use the 16×16 model grid. Exported
textures keep their resolution.
Previously saved per-pixel cuts and recesses appear in the preview and in exports
for supported models. Click a block face in Preview to edit its mapped
texture; relief and recess walls appear on every matching block face.
On full cubes, opaque raised rims of a uniform depth wrap around the corners.
Bench draws raised pixels at the same elevation as one surface to avoid seams.
Painted relief keeps its colors in the preview and in exports. Grayscale
relief follows biome colors on textures such as grass.
Re-export existing packs to apply the updated relief geometry.
The canvas opens fitted to its available space. Its footer contains **Fit**,
zoom, **Grid**, **Hand** panning, and **Help**. For skin projects, use **Skin guide**
in **Edit** to outline the head, body, and limbs.
Manual zoom stays put;
Fit follows window/sidebar changes. Tool guidance explains what to do next.
Choose **Compare** above the canvas and drag the divider between the original
and edited texture. The arrow keys move the divider and **Escape** closes it.
New skin imports retain their source image for comparisons. Older imported
skins use the default Steve texture when their original file is unavailable.
**Colors in this texture** offers reusable source colors with exact alpha.
Affected grass/leaves have an **In-game colors** switch between grayscale source
and natural Minecraft colors. This changes the display; saved/exported pixels
retain their original values.

**Edit** holds color and brush settings, **Animation** holds the frame controls,
and **3D** holds layers and depth. **Vector** opens shape and path tools for
pack textures and animation frames at exactly 8× their original Minecraft
dimensions. For a custom pack texture without a Minecraft original, the
shorter side must be 128 pixels. On narrow screens, open **Editor tools** in
the header to reach the tabs.

Choose **Vector → Pen** to draw a custom path. Click to place a corner, or drag
to pull out Bézier handles. Click the first anchor to close the shape, or press
**Enter** to finish it open. Use **Nodes** to move anchors and adjust their
handles. Hold **Alt / Option** to move a handle independently. Double-click a
segment to add an anchor while preserving the curve. The anchor controls can
make it smooth, turn it into a corner, or remove it.

Use **Select** to move and resize a shape. Rectangles, ellipses, lines, and
polygons are available as drawing tools. Choose **Edit anchors** to convert one
to a path. **Fill** and **Stroke** use the color chooser and preview changes as
you make them. The width field uses texture pixels. Each shape occupies one
texture layer, with visibility, order, and opacity in **3D**.

Shift-click layer names, shape names, or shapes on the canvas to add or remove
individual items from the selection. In **3D**, **Merge selected** combines
visible flat pixel layers at the topmost selected layer's position. **Join
selected** groups shapes or layers with independent properties such as depth
and visibility. Expand a joined group to edit its members and use **Ungroup**
to separate them. Joining preserves paint order, curves, and depth. Both actions
support Undo, and workspace backups retain joined groups.

The canvas renders paths at screen resolution in every tools tab and on the
edited side of **Compare**.
Animation frames and 3D faces also render vector artwork at preview resolution.
In the 3D preview for static blocks and square items, uniform vector depth
raises the shape along its outline. Flat vector artwork also covers the raised
faces below it in the layer stack. Minecraft pack exports use cuboid geometry.
The pixel grid starts off when a vector shape is visible and can be turned on
from the footer. PNG and resource-pack exports use the texture's configured
dimensions. Workspace backups preserve the editable shapes. **Rasterize**
converts a shape to a pixel layer for painting or merging. Saved shapes on
other texture sizes and skins still render and can be converted with
**3D → Rasterize layer**. Shapes drawn in the one-frame view are clipped
to that frame. Rasterize and merge layers before resizing the animation sheet.

Use **3D preview** beside the open texture tabs to view the model. The **3D**
tools remain available while you preview it, so you can adjust layers live.

Drag the sidebar dividers to resize them. Widths persist, with at least 320
pixels reserved for the desktop canvas. Divider arrow keys adjust widths and
double-click restores defaults. **⋯ → Texture actions** offers image import and
PNG download, flip, rotate, clear, and reset. Dark mode uses a dark transparency checkerboard.

Choose **Animation → Create animation** to start with two copies of your texture.
Animated textures open on one editable frame. Select a frame, switch to **Edit**
to choose a color, then return to **Animation** and press **Play**.
**Add frame** copies the selected frame. The default duration field uses seconds,
rounded to the nearest Minecraft tick. Shorter means faster. Preview,
thumbnails, adding frames, and timing stay together in the panel.

Drag frame handles to reorder, or use **Alt+↑/↓**. Reordering preserves pixels,
timing, and repeated references, supports undo/redo, and exports the sequence.
Switch between **Edit** and **Animation** with **Shift+F**. Mobile frame
selection closes the drawer so you can paint.
**More options** provides native tick timing (20 ticks = 1 second), shared timing,
blending, moving/removing frames, the full sheet view, and disabling animation.
Saved frame/sheet view preferences are respected. In 3D preview, animated faces
and item silhouettes follow the active frame. Raised or recessed layer relief
remains static-only because Minecraft model geometry cannot change with animation
metadata; creating an animation is blocked while such depth exists, so it cannot
be discarded accidentally.

Activity counts distinct project textures whose pixels or animation metadata
changed on each local calendar day. Repeated edits count once per texture that
day; opening projects and changing display settings do not count.

The underline moves between panel tabs while the canvas keeps its width.
Reordered frame rows glide into position. The app's **Reduce motion** setting
and system preference stop these effects immediately.

## Import, export, and backups

In a texture pack, choose **Sky → Import image** to turn a panorama into an
Overworld sky. Bench tone-maps Radiance HDR files (`.hdr` and `.rgbe`) and
also accepts PNG, JPEG, WebP, and AVIF. A 2:1 equirectangular panorama gives
the best wrap. Preview the six faces, choose **Apply sky**, then export the
resource pack ZIP. Sky images stay on your device and are included in workspace
backups. Use the exported pack with **OptiFine Custom Sky** or **Skyboxify**
on Fabric. [Skyboxify](https://modrinth.com/mod/skyboxify) · [OptiFine Custom Sky](https://optifine.readthedocs.io/custom_sky.html)

In **3D preview**, rotate the view to look around the saved sky. **Show sky**
controls the backdrop for that project. The exported pack includes the saved
sky while the preview switch is off.

Open a texture and choose **Import image** above the canvas (Ctrl / ⌘ Shift I).
Browse, drop, or paste a PNG, JPG, or WebP. Compare the source crop with the
actual output; choose Fill, Fit, or Stretch, move/zoom the crop, rotate/flip,
and select a texture resolution. Resizing suggests sharp pixels for pixel art
and smooth sampling for photos. Extra options preserve transparency or fill a
background color. Grass/leaves/water can preview Minecraft's tint without
changing saved image colors. A framed checker shows the exact texture bounds;
**Preview backdrop → Auto / Light / Dark** helps inspect dark or light pixels
without changing the exported image. Files stay on your device.

**Apply image** saves through normal edit history; Cancel changes nothing, and
Undo restores the previous pixels and dimensions. Animated imports default to
the selected frame; an explicit sheet option replaces the complete sheet while
preserving frame order/timing. Their sizes stay fixed, and skins require a
prepared 64×64 layout. Images are limited to 16 MB / 16 million pixels. Dropping
an image onto an open editor uses this preview workflow.

Use **Import** or drop one Java resource-pack ZIP, 64×64 skin PNG, or Cubeon
workspace backup. Pack imports handle wrapper folders and preserve namespaces,
animation metadata, models, sounds, fonts, and other binary files.

Packs export with `pack.mcmeta` at the root and textures under
`assets/<namespace>/textures/`. New packs export edited textures, or their
starting texture when untouched; Minecraft supplies other vanilla textures.
Skins export as PNGs. Creator/version details also appear in
`.cubeon/project.json`. New packs default to Java 26.1 compatibility; Pack
details offers other supported versions.

**Settings → Backups** exports all projects, Trash, edits, animations, and
original imported files to a `.cubeon.zip`. Restore merges projects with new
IDs and commits project data and binary files together. Existing work is
preserved. Profile/appearance restoration is optional.

Projects autosave in IndexedDB. The save indicator reports completed writes
and failures. Heavy edits/imports stay out of localStorage. Browser quotas and
clearing browser data affect local saves. Use **Protect local saves** and keep
workspace backups for portability.

## Offline and installation

Offline access prepares automatically on localhost or HTTPS, including all
bundled textures and local fonts. After **Offline ready** appears, reload,
editing, and export work without a connection. Install through the browser's
app menu or **Settings → Offline app**; support depends on the browser.

Localhost fetches current files first so changes appear on reload, with a cache
fallback when disconnected. An old cache-first worker in an already-open tab
may need one hard refresh. Hosted updates wait for **Save and update**.

## Shortcuts

Press **F1** or **?** to open the searchable **Keyboard shortcuts** sidebar. Ctrl below
also supports ⌘ on Mac. Click a frame to use frame commands; click the canvas
to use pixel commands. Text fields keep their normal typing and clipboard keys.

| Action | Shortcut |
| --- | --- |
| Quick actions / help | Ctrl K / F1 or ? |
| New project / import pack or skin | Ctrl Alt N / Ctrl O |
| Import image as texture / paste image | Ctrl Shift I / Ctrl V with an image copied |
| Save / undo / redo | Ctrl S / Ctrl Z / Ctrl Shift Z or Ctrl Y |
| Export project / texture PNG | Ctrl Shift E / Ctrl Alt E |
| Search textures | Ctrl F |
| Previous / next tab; close texture tab | Alt ← / →; Shift W |
| Previous / next texture page | `,` / `.` |
| Canvas / 3D preview | P |
| Draw / erase / fill / select | 1 / 2 / 3 / 4 or B / E / G / M |
| Pick color / line / rectangle / ellipse | 5 / 6 / 7 / 8 or I / L / R / O |
| Lighten / darken / color picker | U / D / C |
| Glow brush | J |
| Mirror left–right / top–bottom | Shift X / Shift Y |
| Add layer | Shift N |
| Temporary color pick / filled shape | Alt + click / hold Shift while drawing |
| Select all / deselect pixels | Ctrl A / Ctrl Shift A or Escape |
| Copy / cut / paste pixels | Ctrl C / X / V on canvas |
| Clear selected pixels | Delete / Backspace on canvas |
| Finish a Pen path open / closed | Enter / Shift Enter |
| Insert an anchor | Double-click a segment in Nodes |
| Move a curve handle independently | Alt / Option + drag the handle |
| Nudge a shape or anchor | Arrows in Vector; Shift moves five pixels |
| Delete a shape or anchor / duplicate a shape | Delete or Backspace / Ctrl D in Vector |
| Copy / cut / paste animation frame | Ctrl C / X / V in frame panel |
| Frame copy / cut / paste from canvas | Ctrl Shift C / X / V |
| Duplicate selected frame | Ctrl D |
| Remove frame | Delete / Backspace in frame panel |
| Select previous / next frame | Arrows in frame list; Page Up / Down on canvas |
| First / last frame | Home / End in frame list |
| Reorder frame | Alt ↑ / ↓ in frame panel |
| Animation play / pause | Space in frame panel; Shift Space on canvas |
| Create animation / add frame | Shift A |
| Switch Edit / Animation | Shift F |
| Brush size / zoom / 100% zoom | [ ] / + − / 0 |
| Fit canvas / toggle grid / Hand tool | F / Shift G / H |
| Temporary canvas pan | Hold Space and drag |
| Rotate 3D model / larger steps | Arrows / Shift + arrows |
| Reset 3D / auto-rotate | F or 0 / Space |
| Resize focused sidebar divider | ← / → |
| Move between panel tabs | ← / → or Home / End, then Enter |
| Focus / activate controls | Tab or Shift Tab / Enter or Space |
| Close panel / leave editor | Escape |

Frame copying preserves exact pixels and duration. Pasting inserts an independent
frame after the selection; its dimensions must match the destination animation.
The internal frame clipboard works across open projects in this session. Frame
removal keeps at least one frame and is undoable. Animated 3D faces use persistent
canvas surfaces, so playback does not replace/decode a PNG every frame.

## Development and verification

No build step is required. After changing bundled textures, regenerate the
catalog and offline/file-mode fallback:

```sh
python3 tools/build_texture_catalog.py
```

Run `node tools/test_preview.mjs` for the block and item geometry check.

Browser checks require Playwright/Chromium, or Firefox and Pillow:

```sh
python3 tools/test_app.py
python3 tools/test_app.py --vectors-only
python3 tools/test_website_browser.py
python3 tools/test_website_firefox.py
python3 tools/test_website_firefox.py --mobile
python3 tools/test_website_firefox.py --workflow
```

The app suite checks editing, resizing, backups, failure recovery, offline
reload/export, animation reordering/export, and mobile layouts. Firefox's
workflow also checks large projects and a full browser restart. Read
`agents/docs/module-map.md` before changing modules. Bump `sw.js`'s `VERSION`
whenever shipped app assets change.

ZIP support uses the vendored MIT-licensed fflate library
(`vendor/fflate.LICENSE`). Inter is bundled under `fonts/OFL.txt`.
