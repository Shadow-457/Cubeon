[Documentation](README.md) / User guide

# User guide

## Install and launch

Download the build for your operating system from
[www.ylet.online/download](https://www.ylet.online/download).
Packaged builds do not require a separate Python installation.

- **Windows:** open the setup executable. It installs Cubeon and adds a Start
  menu entry without needing administrator rights.
- **Linux:** run `bash` with the downloaded `Cubeon-<version>-Linux-x86_64-Setup.sh` filename to install Cubeon and its
  app menu entry. The setup includes everything and supports systems without
  FUSE. For an AppImage, grant
  execute permission and launch it from your file manager or terminal.
- **macOS:** choose the Apple Silicon or Intel DMG, then drag Cubeon into
  Applications. These preview builds are ad-hoc signed and may require
  Gatekeeper approval. Download a newer DMG for upgrades.

Only approve a security warning after checking the download's source.
Do not disable system-wide security protections to launch an app.

For a Linux AppImage downloaded to the current directory, replace `VERSION`
with the version in its filename:

```bash
chmod +x Cubeon-VERSION-Linux-x86_64.AppImage
./Cubeon-VERSION-Linux-x86_64.AppImage
```

On Wayland, a native Flet display crash can sometimes be avoided by choosing
XWayland explicitly, if your desktop provides it:

```bash
GDK_BACKEND=x11 ./Cubeon-VERSION-Linux-x86_64.AppImage
```

Cubeon preserves explicit GTK/EGL/renderer environment choices through crash
recovery, including when an old software-rendering fallback marker exists.
Automatic recovery still has a two-restart limit. An `eglGetPlatformDisplayEXT`
provider error can also indicate unavailable or mismatched EGL libraries in a
container; a backend override does not repair missing system libraries.

Linux releases restore the original library search path for Minecraft and native
helpers, keeping the launcher's bundled Python libraries separate from system
OpenGL and Vulkan dependencies. This preserves normal hardware rendering.

If you are running the source rather than a release, follow
[Development setup](development/setup.md).

## System tray

On Windows and Linux desktops with a supported tray, closing the window keeps
Cubeon running. Choose **Open Cubeon** from the tray to return to the same
window and page. Choose **Quit Cubeon** to exit the launcher, or turn off
**Close to system tray** under **Settings → Appearance** to make closing the
window exit directly. On desktops without a tray, closing the window exits.

Cubeon reopens on the last launcher tab and Settings section after a normal
exit. It also restores the selected installed instance and window placement.

## First game launch

First-time setup walks through **Welcome → Player name → Start**. Your name
is saved when you select **Open launcher**; **Back** keeps your draft. **Skip**
uses your existing valid name, or Steve. You can replay setup from Settings.

1. Set your local player name during setup, in **Settings → Account**, or by
   clicking the name tag above the **Wardrobe** preview.
2. Open **Instances** in Play and select **New instance**.
3. Fabric is selected by default. Choose another loader if needed, then choose
   a compatible Minecraft version and a block or mob icon.
4. Review memory and Java settings if needed, then select **Download & Play**.

On the **Install** version step, use **Snapshots** and **Legacy** beside search
to include preview builds and older versions. You can enable both together;
the selected loader still determines which versions it supports.

In **Instances**, use the small pencil on a card to choose its icon. The same
panel offers **20 blocks** and **20 mob heads**. The small upload icon beside
those choices adds your own PNG, JPG, WebP or animated GIF. Your selection is saved per
instance, including during New Instance setup. Clicking the card itself still selects the instance. Play shows the
loader as a compact tag beside the version.

On a Fabric instance card, use the sliders icon to choose a compatible Fabric
Loader build for that Minecraft version. Quit the game before switching. The
instance keeps its worlds, mods, settings, and name.

The first launch downloads missing game components and can take longer.
In **Instances → New instance**, you can choose a Java version and loader you
already have. **Create & Play** reuses the game files and starts a separate
instance with its own worlds, mods, and settings. Use **Rename** on Play to
give either instance a name. **Folder** opens the selected instance's game
directory. On Windows it opens directly in File Explorer.

Cubeon adds **In-Game Account Switcher** on the first successful setup for each
compatible Java instance. Play checks the Minecraft version, loader, and required
mods. If a compatible set is unavailable, Play continues with the existing mods.
You can disable or remove the switcher in **Mods → Installed** for that instance.

To play on a server that requires a Minecraft account, open **In-Game Account
Switcher** in Minecraft and sign in with a Microsoft account that has Java
Edition before connecting. The server checks that account and applies its
usual access rules.

On supported Fabric and Quilt builds, Cubeon Client uses the active Minecraft
profile's skin when Mojang supplies one. Your equipped Cubeon accessories still
show on your screen when Cubeon Client is enabled. Other Cubeon players look up
published cosmetics by your in-game name. They can see your published
accessories when you join with the name Cubeon published them under.

While a game is open, **Play Another** starts the selected inactive instance.
If you've selected a running instance, it opens the instance picker. **Quit
Game** closes the selected running instance, or the most recently launched one
if your selection is inactive. Two legacy instances that share their mod and
pack folders need separate game folders before they can run together.

Each Java instance remembers its **Maximum RAM** in **Settings → Performance
→ Memory**. Select one instance on Play and set its RAM, then select another
and set a different value. Existing RAM settings supply the default for new
instances. The advanced Java memory readout follows your selection.

Selecting an existing instance restores its version and loader. The folder icon
opens its game folder. **Upload cover image** sets its background and **Use
version artwork** restores the default. Your render and
simulation distances stay saved for that instance. Performance/tweaks applies performance
defaults once, then preserves later video changes. Turning it off restores previous
graphics settings where you have not changed the boosted values yourself.
Enable **Sync game settings** beside Performance/tweaks to reapply its video preset before
every launch, including after in-game edits. It uses 4-chunk render distance,
5-chunk simulation distance where supported, VSync off, unlimited FPS, minimal
particles, disabled clouds/shadows/smooth lighting, and reduced entity distance.
It also restores supported renderer culling, deferred chunk building and fast
batching options, uses two chunk-builder threads, and disables Iris/Oculus
shaders and Cubeon motion-blur effects. Shader-pack selections are retained.
The shorter view and reduced effects trade visual detail for less rendering work.
Driver and rendering-compatibility workarounds stay preserved.
New instances receive version-appropriate settings on their first launch.
Turning sync off stops enforcement; turning Performance/tweaks off restores eligible
original video and mod settings from per-instance backups. FPS gains depend on the machine
and scene; the preset does not guarantee a particular frame rate.
Boost works independently of the Cubeon Client switch on Fabric, Quilt, Forge
and NeoForge. In ordinary instances it installs compatible performance mods
when builds exist for that Minecraft version. The automatic suite includes Sodium,
Lithium, ImmediatelyFast, Entity Culling, FerriteCore, ModernFix,
BadOptimizations, C2ME, Cull Fewer Leaves, Debugify, Ixeris, Krypton,
Optimized Block Entities (OBE), Particle Core, quick-pack, ScalableLux,
Sciophobia, ServerCore, Sodium Extra, Structure Layout Optimizer, VMP,
AppleSkin, Mouse Tweaks and Mod Menu. It also installs compatible Fabric API,
Fabric Language Kotlin, Fzzy Config, Placeholder API and Resourceful Config
builds, and resolves required dependencies before Play using the selected
Java runtime. YACL is installed automatically when Sciophobia requires it.
Optional Fabric modules that need a newer runtime can remain unloaded when
no mod requires them, as with C2ME's native math module on Java 21. ServerCore and the
world-generation optimizers can benefit the singleplayer integrated server;
they do not optimize a remote multiplayer server from your client.
Forge uses Embeddium and Canary/Radium, while NeoForge prefers Sodium and
Lithium. Every download must match the selected Minecraft version and loader;
a missing compatible build is skipped.
The small options button beside Performance/tweaks lets you select More
Culling, Enhanced Block Entities and Exordium individually. These are off by
default and may change visual/HUD behavior. Selecting More Culling skips
Cull Fewer Leaves; selecting Enhanced Block Entities skips automatic OBE.
Existing copies of either block-entity optimizer prevent adding the other.
An installed More Culling also prevents adding Cull Fewer Leaves, and an
installed Cull Fewer Leaves prevents adding More Culling. Sodium Extra and
Cull Fewer Leaves require enabled Sodium; they are skipped with VulkanMod,
alternative renderers, or disabled/removed Sodium. Unchecking optional mods
stops automatic additions; disable already installed copies in Mods → Installed.
Existing alternatives and disabled/removed mods
are respected. Turning Boost off stops new additions and restores eligible
graphics settings; installed mods remain manageable under Mods → Installed.

Modpacks keep their author's selected mods and library versions during install
and launch. Performance/tweaks can still apply its video settings, but adds no mods and
does not automatically replace pack dependencies. Install extra performance
mods, Cubeon Client or CustomSkinLoader explicitly from Mods if you want them;
existing copies remain usable. The Client and skin support switches still apply.

With Discord desktop running, Cubeon's Rich Presence uses **Cubeon** as the
status name. The card includes **Cubeon website** and **Join Discord**
buttons and shows your version and loader while playing, for example
`1.21.11 (Fabric)`. The small icon uses your published skin face when
available and the Cubeon icon otherwise.

Discord can also detect Minecraft when Cubeon launches it.
The Minecraft entry alone doesn't tell you which launcher or account a player
used.

To show only Cubeon, keep Discord's **Share my activity** on. In Discord's
**User Settings → Games & Apps → Registered Games**, turn off detection for
**Minecraft** and for **Medal** if it is listed. If Medal still publishes its
own activity, turn off **Promote my Medal profile using Rich Presence** in
Medal's **Settings → Privacy & Security → Privacy & Visibility**. Cubeon can
update its own card, and each player controls the other entries in their apps.
[Discord activity settings](https://support.discord.com/hc/en-us/articles/7931156448919-Activity-Sharing-on-Discord-FAQ) · [Medal Rich Presence settings](https://support.medal.tv/support/solutions/articles/48001159956)

An offline profile does not authenticate you to servers that require a
Microsoft/Mojang account.

## Importing a FastClient instance

Open **Settings → Import**, select **Find instances**, and choose the FastClient
instance you'd like to bring over. For a custom installation, select **Choose
folder** and locate its FastClient folder. Check the world and mod summary,
choose its **Name in Cubeon**, then select **Import to Cubeon**. **What gets
copied** shows the source folder and additional details.

Import copies your mods, configs, worlds, packs, options, servers and screenshots
into a separate instance. It uses FastClient's local game, loader, libraries and
assets without downloads. You can import a Minecraft version you already have in
Cubeon. Each import uses FastClient's asset index revision. Missing required
files or changes to reviewed files stop the import. If the optional Minecraft
logging configuration is missing, the game uses its default logging in Cubeon.
FastClient's original profile stays intact. Accounts, launcher Java and memory
settings, FastClient's HUD and its config/cache folders stay with FastClient.
You can cancel the copy from the same Settings page.

## Mods, packs, and cosmetics

- **Mods:** select a compatible modded instance first. In **Browse**, switch
  between **Modrinth** and **CurseForge** to see each provider's results.
  Pasting a project link opens its provider's tab. A Fabric mod does not
  work just because another loader is installed. Disable or remove optional
  performance mods such as More Culling in **Mods → Installed**; Play respects
  that choice for this instance. You can install them again from the Mods browser.
  More Culling requires an explicit choice in the Performance/tweaks options. On first
  Play after updating, old launcher-managed copies in ordinary profiles are
  disabled once and remain recoverable in Installed. Manual jars, modpack
  content, and mods requiring More Culling are preserved. An old browser install
  may also be disabled because its saved metadata matches automatic installs;
  deliberately installing or re-enabling it is respected.
- **Resource packs:** work with Vanilla as well as modded instances, subject
  to Minecraft version compatibility. Enable them in the game's settings.
- **Shaders:** require a compatible loader and shader runtime, such as Iris
  or Oculus. Downloading a shader ZIP alone does not enable shaders.
- **Modpacks:** carry their own Minecraft and loader requirements. Review
  the pack's requirements before installing it. Cubeon installs the files
  selected by the pack manifest and preserves their versions during automatic
  preparation. Dependency repairs remain explicit actions in Mods.
- **Wardrobe:** choose Skin, Cape, Pets, Back, Head, Feet or Aura. Use **Store**
  to download more items, then select one in its category to equip it.
  Item grids scroll independently. Card menus contain Delete and skin arm-model actions.
  Skin and Cape share a player preview with an idle motion at the shoulders and
  cape. Skin shows the equipped cape's design beside the front view. Drag the
  player or use the rotation arrows to turn. The Cape tab starts with a rear
  view. Gear and Store use the full library width.
  Shoulder and back items are drawn in
  game by Cubeon Client. Skins and capes need compatible skin support.
  The launcher copies your Wardrobe selections to the instance when you play.
  With Cubeon Client and managed skin support enabled, switching skins in
  Wardrobe also updates your character while Minecraft is running.
  If Cubeon cannot prepare the downloaded cosmetics pack, equipped built-in cosmetics
  still apply. Cubeon keeps your downloaded selections and tries them again
  the next time you launch Minecraft.
  In game, shoulder pets breathe and look around; wings beat slowly at rest,
  speed up smoothly when sprinting and spread with lifting strokes during gliding.
  With an elytra equipped, your selected wings replace its appearance. You still
  need the elytra item to fly; durability and flight controls work as usual.
  The five wing themes
  offer the original cute **Small** wings and layered **Giant** wings. Each Giant feather
  flexes and recoils with a slight delay while its root stays attached.
  Press **N** with **Giant** wings equipped to spread them and
  play a short dragon-style wing flare; it settles back automatically. Rebind
  **Dragon Wing Flare** in Minecraft's Controls → Key Binds → Cubeon Client.
  Small wings keep their gentle normal movement and completely ignore N.
  Giant feathers have separate curved surfaces and depth. In client settings (**K**),
  turn **3D wings** off for a simpler flat mesh that keeps the overall flapping and N
  flare. This saves rendering work on weaker GPUs; Small wings are unaffected.
  **Other cosmetics** starts off. Turn it on to see other Cubeon players' selected
  wings, backpacks and shoulder pets within 64 blocks. Your own items stay visible
  either way. Viewers who leave **Other cosmetics** off see your normal elytra.
  Missing wing artwork or an unknown selection also keeps the normal elytra.
  Shared selections use the skin service; players need the updated
  Cubeon Client and managed skin support in the launcher to publish their choices.
  Changes may take about a minute to appear for others. The N flare stays local.
  Backpacks sway while you move. The launcher preview shows
  the resting model. Restart Minecraft after changing the companion mod.
- **In-game HUD and zoom:** press K in game to open the Cubeon Client menu.
  The HUD stays visible when using F3 debug information or F3+B hitboxes;
  F1 still hides it along with Minecraft's HUD.
  Search the categorized feature cards, use their switches to toggle a feature,
  and choose **Configure** for Move, size and feature-specific options.
  K and in-game Friends open in compact centered charcoal panels with clear
  controls and the Cubeon logo. Cubeon players in the Tab list show the logo beside their name.
  **Own name tag** under Player shows your name in third person (off by default).
  **Menu animations** under Render turns opening, hover and
  page motion off for the K menu, Friends and emote picker.
  Drag the size slider from 0.50× to 2.00×; Left/Right makes fine adjustments
  when the slider is selected. The new size appears immediately and saves on release.
  Clock (system/world time), system usage, potion effects, coordinates, compass,
  biome, day/light, combo counter and auto sprint all start **disabled**.
  Readouts use the original HUD's white shadowed text and a small black backing
  that fits their content. Empty potion lists and an idle combo counter stay
  hidden during gameplay; potion timers remain visible beside long effect names.
  The combo counter counts confirmed melee damage to one opponent; incoming
  damage, changing targets or a three-second gap resets it.
  Auto sprint follows vanilla hunger and movement restrictions.
  System usage shows Java heap RAM and Minecraft's **GPU frame load**, with a
  dash when unavailable; it does not measure total hardware GPU/VRAM usage. Sizes are independent,
  so making the keystrokes bigger does not enlarge the FPS
  counter. The armour overlay shows only the four worn pieces, not the item in
  your hand. **Enemy Health** toggles ten hearts beneath nearby enemy names
  (players and hostile mobs), with full, half and empty hearts. The row reflects
  health as a proportion of maximum health; 19 of 20 health shows nine full hearts
  and one half heart. It starts off and remembers your choice; enemies
  behind walls and teammates are hidden. **Cosmetic motion** starts on;
  switch it off to keep pets, wings and packs still, including individual feather
  movement and the N flare. This skips animation calculations.
  **Camera motion blur** starts off and is available in every supported client
  version. It softens the scene while turning the camera using a fixed 8 ms
  exposure, so its strength does not scale with FPS or VSync. The HUD and menus
  stay sharp. Turning it off frees its scene buffer and skips blur rendering.
  **Blur intensity** adjusts the strength from 25% to 200% in 25% steps;
  click it to advance, with 100% preserving the original effect. After 200% it
  returns to 25%. Both choices are saved.
  **Motion blur+** under Render blends recent world frames for smooth motion,
  including moving players and entities. Its strength slider ranges from 25% to 200%;
  the effect uses elapsed time so exposure remains consistent at different FPS.
  It starts off, keeps HUDs and menus sharp, and replaces Camera motion blur when enabled.
  **Reset layout** restores overlay positions and sizes.
  Tab/arrows select controls; Enter activates them. In the drag editor,
  other enabled HUDs stay visible at their saved sizes and positions, with amber
  frames marking overlaps. Release the mouse to save and choose Done or press Enter to return.
  Sodium and vanilla video options accept **1 chunk** for render and simulation
  distance. Render distance 1 gives very short visibility and can improve FPS;
  simulation 1 reduces nearby ticking in local worlds. Multiplayer simulation
  remains controlled by the server. Normal defaults/maxima are preserved.
  Hold Z to zoom in; scroll the wheel to adjust it.
  Looking around is slower and lightly smoothed while zoomed; release to return.
  Z can be rebound under Controls → Key Binds → Cubeon Client. Zoom is
  available on Minecraft 1.20-1.21.11; the 26.x releases use a different FOV
  system and do not have it yet.
- **Freelook:** hold Left Alt and move the mouse to orbit your player without
  changing your aim. Scroll up to bring the camera closer, down to move it
  farther (1–32 blocks, with normal wall collision). Release to restore your
  previous perspective. Menus and focus loss also stop freelook; press the key
  again to resume. F5 keeps the perspective you choose. Rebind Left Alt under
  Controls → Key Binds → Cubeon Client. Available in all supported client
  versions; freelook takes priority when held together with zoom.
- **Emotes:** press B, or K → Emotes, to open the circular picker. The library
  includes Wave, Dance, Bow, Salute, Shrug, Point, Clap, Laugh, Sit and Celebrate.
  Move the mouse over a wedge and click, or press 1–8. Arrows/Tab and Enter also
  work. Choose **Edit wheel** in the center (or press E) to add or remove favorites: the wheel
  holds up to eight, saved in the order you add them. Selected entries have an
  grey edge; remove one before adding another when full. Click **Done** to
  return. Esc or right click returns from editing, then closes the picker;
  click the center to stop an emote. Move, jump, attack or use an item to
  cancel. The center's **ON/OFF** button toggles emote display and saves your choice.
  Other players running the updated Cubeon Client can see them on ordinary
  servers without a server mod. Both launchers need an online Cubeon connection
  and both players must join using the same server address. Offline emotes remain visible to you. Unmodified
  Minecraft clients cannot display these animations.
- **In-game cosmetics:** on supported Fabric versions from Minecraft 1.20 through
  26.4, open **K → Cosmetics** while playing. The compatibility client also
  has a **Cosmetics** button on Minecraft's main menu.
  **Back** selects wings/back items and **Shoulder** selects pets;
  preview an item, then **Confirm** to equip it, or confirm **None** to remove that slot.
  **Show wings in preview** hides wings only in the wardrobe viewport while keeping them equipped.
  The **Skins** tab lets you browse saved skins, drag the 3D preview or
  use the Left/Right keys to rotate it, and choose **CONFIRM** to save and immediately
  update your own player. Selecting a preview alone does not apply it.
  **Import PNG** opens a file picker; you can also drop a 64×64 or legacy
  64×32 skin PNG onto the page. Enter a Minecraft username and choose
  the **+** button to import that player's public Mojang skin without changing
  your account or username. Imported skins join the same library used by the
  launcher. The toolbar lets you switch list/grid, export a PNG, or delete an
  unused skin (click trash twice to confirm). Confirm a different skin before
  deleting the one you wear. The arm control cycles Auto, Alex and Steve;
  the six buttons beside the player toggle Minecraft's hat, jacket, sleeves
  and trouser layers and save those visibility settings. Keep Cubeon open and
  enable **CustomSkinLoader** under Settings → Game → In game. Other players'
  views still depend on their compatible skin support and service/cache refresh.
  The **Capes** tab offers **Cubeon Cape**, **No Cape**, eight original built-in
  capes, and your uploaded capes. Verdant Crest, Ember Sigil, Lunar Veil and
  Royal Chevron are static; Aurora Flow, Prism Cascade, Ender Rift and Solar
  Pulse are animated. They are also available in launcher **Wardrobe → My items → Cape**
  without downloads or uploads. Built-in capes cannot be deleted.
  Import or drop a cape image, rotate the player to preview it, then choose
  **CONFIRM** to save and update it immediately. GIF, APNG and animated WebP
  imports keep their frames, transparency, timing and loops in-game. Still and
  animated cape sheets use the 2:1 Minecraft layout at up to **1024×512**.
  Flat animations fit the outer face and use solid black on the back and edges.
  Selecting an older upload with duplicated faces and empty edges applies the
  black backing. Still artwork fits both faces. The importer picks a lower
  resolution for longer animations to stay within its pixel
  budget. Uploads accept up to 8 MB and 500 frames, with up to 32 frames at
  1024×512. Reimport an older upload from its original file to recover detail.
  Animation requires the Fabric Cubeon Client. Older clients display the
  first frame through CustomSkinLoader. Keep Cubeon open while playing.
  Other Cubeon players receive one still at up to **128×64**, taken from
  the first frame with visible artwork. **No Cape** hides the cape locally.
  Selecting **Cubeon Cape** restores the default for everyone.
- **Skin arms:** each uploaded skin has an **Auto / Alex / Steve** control.
  Auto detects normal skin sheets; choose **Alex · 3 px** for a slim skin
  whose editor filled its unused pixels, or **Steve · 4 px** for wide arms.
  The choice is saved for that skin. Restart Minecraft after changing it.

Screenshots live under **Settings → Screenshots**. Its folder button opens the
selected capture's folder, or the active instance's screenshots when no capture
is selected. **Stats** shows total playtime, the last seven days, your longest
recorded session and daily streak. Its last-30-days chart switches between
**Day** and **Week**. **Where you play** counts games with recorded server
connections, using the latest 1,000 completed games. Existing total playtime
stays intact. Stats updates after the game closes and does not measure the
game's frame rate.

### Finding a mod

Mods is one content area with four selectors: **Mods**, **Modpacks**,
**Resource Packs**, and **Shaders**. Search directly below them, use **Installed**
to manage your files, or **Import mods** to add local JARs. Optional category and
compatibility choices sit under **Filters**. Compact tiles show artwork, name,
author, download count and installed status; click a tile for its description
and versions. **Install** adds the matching build. Open an installed mod's
**Versions** tab and choose **Switch** beside a compatible release to replace
the active build for that instance. Modpacks create their own
instances and do not need to match the selected Minecraft version.
If Quilt reports resource or shader ZIPs under `<mods>`, Cubeon moves those
misplaced packs to the game folder's `mods_user_backup/` on the next launch.
To use one in an instance, select that instance and use **Import packs** or
**Import shaders** in the matching content selector.
In **Mods → Browse**, clear the search to see popular mods. Scroll near the
bottom or choose **Load more** to append another batch. Search results and other
Browse catalogues use page controls.

Mod search shows the selected Minecraft version, loader, and category. Keep
**Compatible only** enabled to find mods for that instance. If a mod seems
missing, use **Search all versions and loaders** from an empty search, or turn off
**Compatible only** and select **All** categories. Each result shows whether it
comes from Modrinth or CurseForge. Installation checks the actual release for
your Minecraft version and loader; a failed check offers Retry.

Use a mod's name or paste a Modrinth or CurseForge project/file link into the
search field. Cubeon searches both catalogues with your text and filters. A
pasted link resolves directly; installation still requires a matching release.
Projects with the same name remain separate because they may be different forks.
If one catalogue is unavailable, the other's results remain usable. Some
CurseForge files require downloading on the official page; their details offer
**Open CurseForge** and **Import from file**.

Click a mod, resource pack or shader to open its full-page details. **Back** or
Escape returns to the same catalogue. **Overview** shows the README and metadata;
**Versions** lists builds and **Gallery** shows project images. The header's
**Install** action uses the matching build for the selected instance.

### Horizon content mods for Rust

Select **Rust · Beta 26.3** on Play, then open **Mods**. The launcher searches
Horizon automatically. Enter a mod name or paste its Horizon project link,
open its details, and choose **Install**. **Versions** lets you choose a release
or update an installed mod. **Import mods** accepts local `.hmod` files.

Use **Installed** to enable, disable or remove these mods. New installs start
enabled; updates keep your previous enabled/disabled choice. Restart the game
to apply changes.

This beta supports content mods, such as added blocks, items and recipes.
Java JARs, WebAssembly code and native-code mods are unavailable. Some content
packages need a separate native mod; check their description before installing.
The launcher keeps Cubeon's current engine.

### Checking installed content

For Java mods you already have, choose **Mods → Import mods** and select one or more
JARs. Review the target instance, compatibility and dependency warnings before
importing. Identical files are skipped even if renamed. Select a replacement
explicitly to keep the previous build disabled as a backup. Each file reports
its result, so a bad file does not stop the rest. Cubeon reserves the bundled
client's mod ID. A different mod can use a similar filename. If an installed
integration already uses that exact filename, the review shows the available
name Cubeon will use. Use **Check compatibility** afterward and choose
**Install** in the results to fetch missing dependencies.

Installed search is fuzzy: full names, filenames, IDs, slugs, common typos and
name initials can match. For example, `concurent`, `ccme` and `c2me` find
Concurrent Chunk Management Engine. Exact matches rank ahead of fuzzy matches.

Choose the instance on Play, then open **Mods → Resource Packs** or **Shaders → Installed**.
Each installed tile has an enable/disable switch. Disabling keeps the file and applies to
that instance on the next launch; re-enable it with the same switch. Other
instances keep their own state. Enabled packs are available to select in
Minecraft's resource-pack or shader settings; the launcher does not select them.
Installed packs use their included `pack.png` or saved project artwork. If no
image is available, Cubeon shows its logo.

**Check compatibility** in **Mods → Installed** performs a quick local check in
the background. Enabling, disabling, or removing an installed Java mod runs a
fresh check for that instance and shows the result in Installed. Resource packs
and shaders have the same manual action. Mod checks read
the actual installed JARs, including bundled modules, required dependencies,
duplicate copies and declared loader/version conflicts; they make no network requests.

If issues exist, a popup names the affected mods and missing dependencies.
**Install**, **Resolve**, or **Install & resolve** finds a compatible set for the
listed issues. Nothing changes until you click that action. Changed JARs are kept
as disabled backups, and failed resolution stays retryable rather than pretending
the profile is compatible. Downloads can take longer than the local check.

Play uses the same offline mod gate before starting Minecraft. If issues exist,
it stops and offers the results popup. Resolve them and press Play again, or
choose **Run anyway** to launch the displayed instance once with the reviewed
issues. This action does not resolve or disable mods; Minecraft's loader can
still reject them. It applies only to that instance and the checked mod files,
expires after five minutes, and never becomes a saved preference. Changed mods
or newly detected issues require another review. Close does not authorize a launch.
Checks reuse the Java version verified during Play. Until Java is verified, the
status explicitly says runtime checks are pending. A Java requirement can be
resolved by finding a mod build compatible with the current runtime; the action
does not silently change your system Java installation.

Automatic checks leave existing mods untouched. A mod's explicit Install action
still includes its declared required dependencies; additional conflicts require
the results popup action. Crash reports offer **Check compatibility**, **Analyze log**,
Copy log and Discord support.

If entities disappear or skins flicker, close Minecraft and select the affected
instance on Play. **Settings → Performance → Fix problems → Rendering → Apply compatibility** turns
off extra entity culling and enhanced batching in existing mod configs. Other
preferences and skin files stay intact. Restart Minecraft to test it; FPS may
decrease. **Restore settings** restores the saved values while preserving later
edits. This is an optional workaround, not a diagnosis of every rendering bug.

Compatibility checks cannot detect arbitrary bugs or undeclared gameplay conflicts
inside a mod. Launch-time configuration checks stay non-interactive; declared mod
issues in ordinary mod profiles stop launch without holding a launch worker open
while you review them. Curated modpacks use the installed loader's resolution.

With VulkanMod enabled, Performance/tweaks skips adding Sodium, Sodium Extra,
Cull Fewer Leaves, ImmediatelyFast, and Exordium to the selected instance. The compatibility screen flags active
Sodium and Exordium copies and any mod that declares a matching VulkanMod
conflict. Use the screen's **Disable** action to keep the JAR and try the
compatible combination. VulkanMod availability follows its published
Minecraft and Fabric versions.

Forge and NeoForge ranges use Maven version ordering. For example,
LionfishAPI `2.4-Fix` satisfies `[2.4,)`, Create `0.5.1.j` satisfies
`[0.5.1,)`, and Flywheel `0.6.11-13` satisfies `[0.6.11,0.6.12)`.
A bare Forge version such as `1.20-2.11.33` is a recommendation, so it
does not reject an installed Moonlight `1.20-2.13.82`. Bracketed exact pins
such as `[2.4]` and upper bounds still apply. Fabric semantic prerelease
and exact-version rules remain unchanged.

Modpack installs use the files selected by the pack manifest, including
CurseForge file IDs and Modrinth file hashes. A mod's explicit Modrinth
dependency release ID also selects that exact release. Unpinned dependency
projects can select a newer build; the installed JAR graph is checked afterward,
and **Resolve** verifies replacement JARs against all declared requirements
before applying changes. Signed JARs with large manifests and unscoped Forge
dependency arrays do not by themselves mean a mod is unreadable.

For modpacks, **Check compatibility** checks the enabled JAR files and reports
**Mod files checked · loader checks on Play**. Cubeon preserves the pack's
selected versions and lets Fabric, Quilt, Forge or NeoForge interpret their
metadata and dependencies. A descriptor Cubeon cannot interpret does not make
the file unreadable. Missing files, damaged archives and checksum failures are
reported before Play; reinstall the pack to restore damaged files. Explicit
**Resolve** still uses Cubeon's dependency resolver when you choose it.

### Website crash Doctor

Click **Analyze log** in a crash report to open the website with a redacted log excerpt
already filled in and on-device instructions ready. You can also open
[Cubeon Doctor](https://www.ylet.online/doctor) and upload a `.log` or `.txt`
file (up to 2 MB). Uploading starts AI analysis automatically. To paste a log or
review the uploaded text, expand the log editor and choose **Analyze log**.

The result shows the likely cause and all repair steps as a numbered Markdown
list. Mod names, dependencies and settings are named when the log identifies
them. Apply one change at a time and test a fresh launch. Expand **See the error
lines** for the evidence, or save the instructions as a `.md` file.

AI tries Groq first and falls back to Kilo’s `kilo-auto/free` router through Cubeon’s server. No visitor sign-in
is needed. AI is limited to three analyses per 30-minute window per network
address on each server instance. When the quota is reached, the page shows
how long to wait. On-device checks remain available without using AI quota.
If AI is unavailable, on-device instructions remain available; you
can also choose **Check on this device instead** in the log editor.
That check covers common mod, Java, memory, config, archive, graphics and
connection failures. When the error identifies a mod, the instructions name
it and explain how to disable it for one test and re-enable it if needed.
If ownership is unclear, Doctor asks for the full loading error instead of
guessing from a class or mixin filename. Missing dependencies get installation
instructions, rather than a suggestion to disable them.
Automated redaction cannot catch every private detail. AI shares the excerpt
with Groq and, if its analysis fails, Kilo and its selected free provider. Their
data policies apply; Kilo's free providers may retain or use it. Remove
private information before uploading, or paste and review it in the editor.
Large logs are shortened; the original file stays on disk. **Clear** removes the
log and instructions from the page.

## Friends and servers

Friends-enabled builds include chat and in-game integration. Some public
builds omit these features. You do not need to deploy the backend yourself
to use a build configured for Cubeon's services.

Choose **Chat** from Minecraft’s main menu, press **G** in game, or choose
**Friends** in the **K** client menu to message your Cubeon friends. Keep the launcher open: both views share the same
encrypted conversations, so messages sent in either place appear in both.
In the launcher's **Chat** tab, search your friends by name or Cubeon ID.
To send a friend request, paste their 8-digit Cubeon ID into the same field
and click **Add**.

Type `:` in the message field to open the scrollable emoji picker.
Keep typing a name to search and press Enter to insert the first match (for
example, `:wilte` then Enter inserts 🥀), or finish a code such as `:smile:`, `:flag_us:` or
`:woman_astronaut:` to convert when you send. The complete bundled Unicode catalog includes flags, skin
tones, families and other joined emoji sequences. The picker keeps the typing field
focused; unknown codes remain ordinary text. Emoji appearance uses your system's
emoji fonts.
Use Enter to send, Ctrl+Up/Down to select a friend, and the wheel or Page Up/Down
to scroll. The game keeps your draft until the friends relay confirms the
message is in the shared conversation. An unconfirmed send retains its draft
and asks you to check the conversation before sending again; there are no
automatic resends. Rebind G in Minecraft's Controls.
New live messages and invitations show a compact Cubeon toast in game; an open
conversation stays quiet, and old history does not trigger alerts.

In supported Fabric builds, **K → Render → Full Bright** lights dark areas
while preserving Minecraft's saved brightness setting. It starts off. Turning it
off restores normal lighting. **K → Render → Remove Fog** hides distance, weather
and underwater fog in supported Fabric and Quilt builds for Minecraft 1.21.2 and
later. It starts off and affects rendering only. Turning it off restores the
previous fog state. The keystrokes HUD keeps WASD, LMB/RMB and the space bar
aligned at every HUD scale.

Minecraft's Mod Menu title/button count shows loaded top-level mod files.
Bundled Fabric API modules and libraries stay visible in Mod Menu's detailed list
but do not inflate that count. Cubeon's Installed list can also include disabled
files; those do not count as loaded in the game.

Minecraft's regular chat automatically stacks consecutive identical styled
messages as **hello ×4** within ten seconds. Different senders, intervening
messages and server changes start a new stack. This is always enabled and
changes only the displayed lines; original message history and signatures remain.

**Servers → Overview** shows the selected server’s status, addresses and recent
RAM usage. Use **Start**, **Restart**, and **Stop** here. The chart measures the
running Java process. **Configured heap** shows the memory setting for the next
start. **Players** shows the online count and configured player limit. The live
count uses the local server’s status response. Use either copy button to copy
the corresponding address.

Installing a Paper server also prepares its Connect plugin: when no verified
local copy exists, Cubeon downloads it from the plugin developer's GitHub release,
checks the archive, installs it into the server's `plugins` folder and caches it
for other servers. It is no longer included in the launcher download. First use
needs internet unless a valid local copy is available. If the plugin download
fails, the local server remains installed; starting it retries plugin setup.
Downloading the server does not accept the Minecraft EULA or start it automatically.

Local server hosting runs on your computer. Built-in public tunnels and
automatic internet world sharing are no longer supported. Players outside
your local network need a separately configured, reachable server address.

Cubeon's partner servers lead the in-game multiplayer list in every instance.
Each Play pins **FoundryTale (Partner)** (`foundrytale.cc.cd`) first, followed by
**LostSMP (Partner)** (`lostsmps4.playwithbao.com`). If you delete a partner in
game, it returns the next time you press Play. Your own servers keep their order,
names, favicons and texture settings.

## Launcher settings

Settings has separate **Account**, **Game**, **Performance**, **Appearance**, **Theme**,
**Notifications**, **Files**, **Launcher**, and **Screenshots** sections. Advanced Java,
version options, maintenance and backup scheduling stay collapsed until opened.

**Settings → About** includes acknowledgements and source links for Horizon Client,
the foundation of Cubeon's Rust Edition, and Minekube Connect, the server connector.
Its brand card uses Cubeon's cube mark and bundled Minecraftia and Inter fonts;
the block illustration hides on narrow windows while the links remain accessible.

**Settings → Game → In game** has separate **Cubeon Client** and
**CustomSkinLoader (CSL)** switches. Turn either off to stop its in-game features
on the next launch. CSL controls skins and capes; Cubeon Client controls the
Cubeon menu and HUD. Choices save immediately and also apply to modpack installs.
Turn either switch back on to restore the copy disabled by that setting.
You can also switch **Cubeon Client** on or off in **Mods → Installed**.
It shares the Settings preference for all instances and stays available after
the client has been disabled.

On ordinary Fabric instances from Minecraft 1.20 through 26.4, **Play** installs
the matching Cubeon Client when the switch is enabled. The private v2 bundle
supplies the full client on 26.3 with Fabric API and a compatible Fabric Loader.
The other releases use native compatibility builds with the HUD, zoom, camera
blur, Friends and cosmetics. The v2 builds use Minecraft's original title
panorama and native buttons in the title and pause menus. **Client settings**,
**Cosmetics** and **Chat** appear on the right as space permits.

On 26.3, use the gear beside a HUD widget in **Mods** to change its settings and
see them in the preview. **Edit** opens the v2 HUD editor with support for saved
legacy placements. The client menu defaults to 120% scale. The **Server Address**
HUD shows the current multiplayer address and uses `cubeon.play` in singleplayer
and previews outside a server. **Nametag Icon** can show the Cubeon logo beside
known Cubeon players in Tab and on visible in-world nametags.

Managed skins prefer Cubeon, then TLauncher and Ely.by, with Mojang as the
final fallback. Cubeon Client also loads these player skins directly when CSL
cannot display them. Restart Minecraft after changing the skin setup; each
player needs a published skin on one of those services to show a custom skin.

In **Settings → Appearance → Launcher**, open **Language** and search by native name,
English name, or language code. Select a language, then click the **Restart** button
that appears below the saved choice to apply it. Arabic, English, Russian, and Spanish appear first, followed by Chinese, Hindi,
Portuguese (Brazil and Portugal), French, German, Japanese, Turkish, Korean, Italian, Polish, Indonesian,
Ukrainian, Urdu, Bengali, Persian, Malay, Pashto, and Roman Urdu. Core navigation and
controls are translated; detailed messages without a translation fall back to English.
Arabic, Urdu, Persian, and Pashto use a right-to-left layout.

**Custom title bar** defaults on for Windows (including Windows 10) and Linux. An
explicit saved choice to switch it off is preserved. Restart after changing it.

**Settings → Customize** lets you move the top bar and sidebar to any edge of
the launcher. If they share an edge, the top bar sits on the outside. Changes
apply immediately and are saved for the next launch. **Reset layout** returns
the bars to the top and left edges. This setting is experimental.

**Settings → Appearance → Launcher color** has a color wheel. Drag around it to
choose a hue and toward the center for a softer color. Adjust **Brightness** or
enter six hex digits in **Color** for an exact choice. A miniature launcher
previews the palette immediately. The accent adapts for readable buttons, while
warning and error colors retain their meaning.

Changes stay in the preview until you choose **Save color**. Then choose
**Restart to apply**. **Original green** previews Cubeon's default palette;
save and restart to restore it. Existing saved palettes stay compatible.
An explicit `--color1` launch overrides the saved palette for that run.

Install checks that Java exists, can run, and meets the selected game's requirement.
It uses suitable installed Java first, otherwise downloads or repairs a verified
runtime automatically. Download sources are measured on your connection, with server
fallback, parallel transfers where supported, and resume after interruption. Leave
**Java path** blank for automatic setup, or enter an executable, JDK folder or bin folder.

In **Settings → Performance → Advanced Java settings**, expand **Cubeon's default flags** to see the
options derived from your memory setting and hardware, with explanations and skipped
options. This readout updates when you change RAM or custom flags. Custom flags go
after defaults; choosing another garbage collector suppresses Cubeon's G1 options.
Turn off **Use Cubeon's default Java flags** to remove all Cubeon-added flags
on the next game launch. This also removes Cubeon's `-Xmx` and `-Xms` values,
so the RAM slider no longer sets the heap. Set your own heap flags in **Custom
Java flags** if needed. Minecraft and loader arguments remain required. The
switch saves immediately; no launcher restart is needed.

**Settings → Notifications → Chat messages** controls incoming message
notifications immediately. Open conversations in a focused launcher or the companion
mod suppress their alerts; old history and your own sent messages do not trigger them.

## Updates

Installed Windows copies and writable, user-owned x86_64 Linux AppImages check
the public GitHub Releases feed at startup. A newer stable release downloads
in the background and must match GitHub's SHA-256 checksum before installation.
Cubeon defers installation to a later startup while games, downloads, servers,
backups or file organization are active.

Windows closes Cubeon, runs setup silently, and leaves the updated app closed.
Linux replaces the AppImage atomically and reopens it, keeping the original at
`<AppImage>.cubeon-previous`. If the replacement exits or fails to acknowledge
its first UI paint within two minutes, the helper restores that recovery copy.
Failed installations pause automatic retry of that file for 24 hours.

Network failures, missing checksums, insufficient space or redirected/read-only
installation paths leave the existing installation in use. Manual upgrades and
beta previews remain available from the [download page](https://www.ylet.online/download):
close Cubeon and Minecraft, stop hosted servers, then run setup for your existing folder.
Mac previews are upgraded manually using the matching DMG; source checkouts
are updated from source. Older updaters that expect fixed filenames may need
one manual upgrade to a build that supports versioned release assets.

Reinstalling Cubeon keeps its data folders. Windows setup stages files before
replacement and restores the old program if replacement fails.

## Data and troubleshooting

| Location | Contents |
| --- | --- |
| `~/.cubeon_launcher/` | Settings, local identity, caches, and server data |
| `~/.cubeon_launcher/cubeon.log` | Launcher log |
| `~/.cubeon_minecraft/` | Cubeon's game files |

`~` means your home folder. The game path can be overridden in a development
environment. Back up worlds before removing game files, and keep identity
files private.

**Instances** is the main folder for your Minecraft installations. Visible
folders use readable names such as `26.3-Fabric`, `1.21.11-Fabric` or your custom
name. Minecraft's shared version downloads, assets and libraries are stored
inside `instances/.runtime/`; there are no duplicate runtime copies or links.
Long loader build IDs are only used inside that hidden runtime folder.

For migrated instances, worlds are in
`~/.cubeon_minecraft/instances/<instance>/saves/`. Each world is a folder
containing `level.dat`. Some instances have an inner `minecraft/` folder, so
their worlds are in `minecraft/saves/`. The easiest route is to select the
instance, click **Folder** on Play, and open `saves/` (or `minecraft/saves/`). A version you haven't
played may not have any world saves yet.

**Open Mods Folder** opens the folder Minecraft reads: add a compatible JAR to
install it, or remove it to uninstall it. Deleting a registered instance clears
its entry even if the version files or metadata are damaged. Its game folder
goes under `backups/deleted-instances/` for recovery when the folder exists.

The **Organize Minecraft files** prompt migrates old global content, removes old
content folders from the main directory and combines shared version files under
Instances. Choose **Migrate now** for an old installation or **Organize folders**
if its content is already migrated, then **Restart Launcher**. **Later** keeps
the current setup working; the same action is under **Settings → Files**.

Worlds, configs and settings stay with their own instance. Folder renames move
existing files together without merging worlds or resetting settings. Original
global content is retained under `backups/legacy-content/shared-<id>/`.
Interrupted moves can recover, and completed instances keep newer changes.
Close Minecraft before organizing. Older launchers do not understand the new
paths; keep using the updated launcher after migration.

If the app will not start, run it from a terminal and record the error.
For a failed game launch, check the selected version, loader, Java path,
and memory setting. For missing skins, capes or cosmetics on 26.3, check that
the selected instance uses Fabric and that **Cubeon Client** and
**CustomSkinLoader** are on under **Settings → Game → In game**. In
**Mods → Installed**, check for an enabled **Fabric API** in that instance.
If Cubeon Client is missing, use **Mods → Browse** to install it into the
selected instance. Restart Minecraft after changing these settings.

[Report an issue](https://github.com/cubeon-dev/cubeon_launcher/issues) with your
operating system, Cubeon version, steps to reproduce, and relevant log
lines. Remove tokens, identity details, usernames, and private server
addresses before attaching logs.

Building or maintaining a release is covered in the
[build guide](release/build.md), not required for normal use.

In-game client themes: press **K → Themes** to choose Spring, Summer, Autumn or
Winter. **Custom** lets you edit accent, background, card, border, text and muted
text colors using six-digit hex codes. Preview changes locally, then select
**Apply** to save them for that instance. **Back** discards unapplied changes.
These themes change the in-game client menus.
