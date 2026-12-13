# Cubeon Rust beta integration

Status updated 2026-12-13. Cubeon Rust 26.3 beta 3 uses Horizon
`e42f66f356a06d2217c9468870bc92a8418a9282`. Both optimized `fast` builds
and the corresponding source are available through [Neon](rust-delivery.md).
Linux checks covered prepared output version 5, terrain rendering, companion
controls, texture packs, content mods and world save/reopen. The Windows
executables passed launch API checks under Wine. Native Windows gameplay
and comparative FPS measurements remain unverified.

## Product behavior

Use the existing Play Instances/version panel:
**New instance → engine/mod loader → Rust · Beta → 26.3 → icon → Download & Play**.
Rust has exactly one version, including when the Java catalogue is unavailable.
The installed instance is `cubeon-rust-26.3`, labeled Rust · Beta. There is no
additional sidebar destination.

Selecting Rust disables Servers navigation and hosting setup/start/restart.
Selecting Java restores those controls. A Java server already running remains
running and retains its stop path. Native singleplayer keeps the integrated
world simulation that gameplay needs.

Rust uses Cubeon's local name and stable UUID. Account/session activation,
Microsoft sign-in, premium-session renewal, upstream chat credentials, telemetry,
default server injection and upstream hosted cosmetics are disabled. This
beta retains the essential game engine, renderer, input, audio and local storage.
Java mod JARs cannot run in the native engine.

Select the Rust instance on Play and open **Mods** to browse Horizon content
mods inside the launcher. Search by name or paste a `playhorizon.dev/mods/…`
link, open details and select **Install** or a specific release under
**Versions**. **Import mods** accepts local `.hmod` packages. **Installed**
provides enable/disable and remove controls; changes apply on the next launch.
New mods start enabled and updates preserve an existing disabled choice.

This integration supports API 0.2 content mods for 26.3. Native-code and
WebAssembly mod installation remain unavailable through the launcher, with their compatibility reason.
It does not upgrade the engine. Some content packages supply assets for a
separate native mod; their project description explains that requirement.

Resource packs can also be imported or downloaded for the Rust instance from the
launcher. They are stored directly in its `resourcepacks/` folder as regular files
or directories, since native pack discovery rejects symlinks by default. Enable
and order packs in the game's resource-pack screen. Java shader packs remain gated.

Native appearance reads Cubeon's CSL-compatible LocalSkin mirrors first, then
public Cubeon skins/capes, with explicit slim models and transparent hidden capes.
It honors the launcher's skin-management preference. This implements the native
appearance loader; it does not install or execute the Java CustomSkinLoader JAR.

The native Cubeon Client opens with **K** or the pause-menu button; **Right Shift**
remains an alias while the menu binding is unchanged.
It provides HUD overlays, a drag/resize editor, auto sprint, enemy health,
**C** zoom, **Left Alt** freelook and a **B** emote wheel. Controls wait until
world loading finishes. HUD preferences use `config/cubeon-client-hud.json`.
Friends, messages and emotes use Cubeon's authenticated launcher loopback bridge,
and the existing native sharing screen remains available. The launcher client
preference controls the companion. Camera motion blur uses the current world image
before the HUD. Full cosmetic geometry remains outside the native implementation.

The UI labels **1000 FPS as a target**. The smoke captures establish working
native rendering, not measured FPS or a guarantee for any computer.

## Source and ownership

The owner checkout keeps ignored, local-only `native/cubeon-rust/` source pinned to
`e42f66f356a06d2217c9468870bc92a8418a9282` (2026-12-12, LGPL-3.0-or-later), its required local crate closure,
patched third-party dependencies, research pins and original Java exporter
sources. The LGPL license, historical MIT notices and third-party notices are retained.
Horizon's separate launcher and hosted applications are excluded. Corresponding
source is distributed as a verified archive through the Neon runtime service;
see [Rust delivery](rust-delivery.md). Removing source from the current Git tree
does not rewrite old history.

Cubeon builds `cubeon-rust` and `cubeon-rust-prepare` from this tree. Engine
acquisition uses Cubeon's pinned bundles. Optional content-mod discovery reads
Horizon's public registry through the launcher; it does not change the runtime
pin or use Horizon accounts or relay services. Internal package/type names remain where needed to preserve gameplay
and make future source patches reviewable. Intertwined optional systems retain
passive types; their service entry points are disabled.

Cubeon maintains engine fixes, platform builds, exporters and compatibility.
Future upstream patches may be reviewed manually; they are optional source
inputs. Rust libraries/toolchains and Minecraft resources retain their own
dependencies and licenses.

## Asset acquisition and preparation

| Material | Source |
| --- | --- |
| Native executables, original compiled exporters, fingerprints and notices | Verified local Cubeon bundle or Cubeon's pinned GitHub release |
| Minecraft 26.3 client/server JARs, libraries and asset objects | Verified local cache, otherwise official Mojang manifest URLs |
| Prepared engine textures, sounds and world data | Generated locally on the player's machine |

Runtime archives exclude Minecraft JARs, textures, sounds and generated data.
The engine's LGPL license and retained third-party licenses do not grant rights
to publish Minecraft assets.

The adapter reuses Cubeon's official version installer and verifies the server
JAR against its Mojang SHA-1 before downloading. It compares the installed
version JSON's raw SHA-1 with the bundled runtime's `research-lock.json`.
Accepted local metadata is reused. When Mojang republishes the version JSON
or another launcher rewrites it, the adapter downloads the runtime's pinned
original from Mojang, verifies its SHA-1 and caches it separately under Rust's
`inputs/`. The preparer receives that file through `--version-json`, while
libraries and asset objects still come from the shared install. The shared
Java version JSON stays current, and a verified pinned cache needs no download.
Before export, the adapter also verifies the pinned manifest's applicable library
JARs and repairs missing/corrupt bytes from `libraries.minecraft.net`. Installing
the current Java metadata alone is insufficient when Mojang has changed its
library list since the Rust pin. Existing valid libraries are reused.

The Rust artifact CI uses `tools/fetch_rust_build_inputs.py` to seed its isolated
version directory with the verified source-pinned manifest before installing
libraries and assets. Accepted cached manifests are reused, and the manifest
and server checksums remain checked after installation.

First preparation requires
**exact Java 25** for the pinned exporters. It checks configured Java, PATH,
JAVA_HOME, managed Java 25 and bounded conventional local JDK directories,
including `~/jdks`, `~/.jdks` and SDKMAN. It probes the actual executable,
resolves symlinks to derive the correct Java home, and downloads a managed
runtime only when no compatible local JVM is found. Normal Java instance
selection still uses its existing minimum-version policy.

Java download phases have their own progress scale and explicitly identify Rust
resource preparation. Complete prepared resources are checked and cached by
Cubeon engine build; gameplay uses the native executable without Java.

## Launcher integration and recovery

`cubeon/rust_engine.py` owns native runtime verification, safe archive extraction,
official resource acquisition, preparation, instance discovery and launch.
Native routing in `paths.py`, `instances.py`, `versions.py`, `launch.py` and
`main.py` happens before Java profile validation, preflight, loader installation,
JAR staging and legacy world adoption.

The existing install/launch/run claims, cancellation, Play/Quit, detached process
watchdog, logs, playtime and exit callbacks are reused. Cancelling preparation
also terminates its exporter process tree. Runtime/resource replacements stage
and validate new files before swapping, retaining the previous files on failure.
Release metadata requests retry transient connection failures. Archive retries
resume verified transfers across launcher sessions. The archive SHA-256 and size
must match the pinned release metadata before extraction. The launcher logs
installation and preparer failures with their diagnostics.

Files live below `CUBEON_HOME/rust/`:

- `builds/<build>/<platform>/`: verified engine/exporter bundle.
- `downloads/<build>/`: checksum-addressed transfers kept until installation succeeds.
- `resources/<build>/`: locally prepared resources.
- `inputs/server-26.3.jar`: verified official server input.
- `inputs/manifest-26.3-<sha1>.json`: verified version metadata pinned by the runtime.
- `instances/26.3/`: isolated native worlds, settings and screenshots.
- `instances/26.3/cubeon-mods/<id>.hmod`: adapted Horizon/local content packages.
- `instances/26.3/cubeon-mods.txt`: native mod enable settings and key bindings.
- `instance.json`: installation/discovery marker.

Removing the Rust installation clears its marker and preserves worlds/settings.
Native folders do not adopt shared Java worlds or stage Java mod JARs.
Cubeon's stable UUID applies only to its local owner connection, including
after a name change; remote offline server and guest identity rules are retained.

`cubeon/rust_mods.py` verifies original package sizes, SHA-256 and optional
minisign signatures, then adapts Horizon manifest/declaration names for the
fork. Artwork is preserved. Downloads reuse the global mod cache; adapted
instance files are regular ZIPs because native folders refuse symbolic links.
Failed publication restores the package, source receipt and enable settings.
See [Mod catalogue](../architecture/mod-catalogue.md#horizon-content-mods-for-rust)
for the API, content fence, revocations and update contracts.

## Building and distribution

`tools/fetch_rust_build_inputs.py` obtains verified official build inputs.
`tools/build_rust_engine.py` builds both native binaries and packages original
compiled exporter classes, source fingerprints, research lock and licenses.
It writes per-file SHA-256 metadata, a platform ZIP and an archive-size/digest
release manifest under `build/rust-engine/`, recording `build_profile` in both
runtime and build metadata. Manual CI uses Cargo's `release` profile
(thin LTO, one codegen unit). The published beta 3 uses `fast`.

Source checkouts use the verified local platform bundle. At install or normal
Play, a rebuilt local bundle replaces an earlier bundle with the same beta
identifier when its hashes differ. Play only refreshes verified local artifacts;
it never downloads, and invalid local bundles preserve the installed runtime.
Worlds and settings are untouched.
Fresh installs without a local platform bundle use the launcher's pinned
[beta 3 manifest](https://cubeon-client.hamza-457-shahbaz.workers.dev/rust/26.3-beta.3/manifest.json).
The Cubeon delivery Worker reads verified chunks from Neon. The launcher
resumes short streams from the last byte written and checks the complete
archive against its expected size and SHA-256 before installation.
Existing world and video settings are preserved.

`.github/workflows/rust-beta.yml` uses manual dispatch with a pinned Neon source
URL and SHA-256. It restores the verified local-only source, builds Linux/Windows
x64 artifacts and merges verified platform manifests. It does not publish.
The published beta 3 archives were built locally. Both passed live download,
installation and individual file verification in isolated launcher homes.

## Native Cubeon Client

The native client shares Fabric's menu artwork, HUD settings and client themes.
K opens its searchable feature menu and HUD editor, G opens launcher-backed
friends/chat, B opens the emote wheel, C holds zoom and Left Alt holds freelook.
These inputs can be changed in the native Controls settings; Right Shift remains
an alias for the default menu binding. All menu entry paths release the gameplay
cursor; closing the client restores mouse capture only when returning to gameplay.
Messages and friend actions wait for exact
launcher results, preserving drafts when a send fails or the account changes.
Camera motion blur uses the current world image before the HUD. Enemy health
shows a heart and rounded-up heart count beneath visible enemy names.

In-game wardrobe and additional cosmetic rendering are excluded from this change.
The manual CI workflow produces artifacts only. Publishing the runtime is a
separate step.
The local source launcher can use a verified same-beta bundle built from this checkout.

## Verification and remaining work

The December source update passed Linux offscreen rendering and control checks,
compiled appearance/bridge checks, local bundle installation and actual resource
regeneration. These automated checks cover the paths below; they do not certify
every inherited gameplay feature.

Completed checks:

- Focused launcher tests cover native path isolation, hashes/archive safety,
  cancellation, Java bypass, cached server/local Java reuse, same-beta replacement,
  26.3-only picker behavior and Server capability restoration.
- Real bundle installation, preparer validation, instance discovery and launch
  command generation passed in an isolated launcher home.
- Native preparer tests passed, including Java compatibility selection.
- The actual compiled profile API rejects account activation/discovery/join and
  preserves the owner's UUID across local name changes.
- An isolated Linux Vulkan game rendered terrain, saved and reopened the world
  with the same UUID after a name change, and injected no default server list.
- Offscreen native controls exercised the companion menus, saved auto sprint,
  HUD editor, zoom, freelook and emote wheel. Compiled worker checks verified
  local/public appearance, slim models, cape hiding, opt-out and authenticated
  friends/message/emote bridge behavior. The resource-pack screen was captured
  and visually inspected with its translated button and selected fixture pack.
- Native Flet captures verified the existing picker flow and Server
  unavailability/restoration. Cubeon's default mega smoke gate passed.
- Horizon's live API and a verified Additional Lights 3.1.4 download passed
  the launcher adapter. The installed Linux beta.2 loaded its custom registries,
  rendered terrain and saved/reopened an isolated world with the content mod.
- The updated optimized binary loaded Additional Lights and the owner's
  Gravestone asset package in isolated worlds. Their registries/resources and
  save/reopen checks passed. Gravestone is an assets package, not a verification
  of the separate native-code mod. Launcher installs remain limited to the
  supported API 0.2 content format.
- The launcher downloaded both published bundles without local build folders.
  Windows resumed at offsets 1,048,573 and 58,720,256. The downloaded Linux
  preparer validated the installed resources. Both Linux binaries report
  internal version `0.1.0` for this build. Use the verified runtime manifest
  to identify beta 3. Local evidence is under `build/horizon-update/verification/`.

These resolve the earlier dependency, UUID persistence and exporter-packaging
prototype questions. Interactive gameplay coverage and Windows execution remain
limited; the smoke tests do not certify every inherited game feature.
Measured FPS comparisons remain pending. Benchmarking must use matched
worlds, graphics, resolution, distances, camera movement, VSync and frame limits.

## Source references

- [Pinned LGPL license](https://github.com/horizon-rust/horizon/blob/e42f66f356a06d2217c9468870bc92a8418a9282/LICENSE).
- [Preparation and launch interface](https://github.com/horizon-rust/horizon/blob/e42f66f356a06d2217c9468870bc92a8418a9282/docs/api/launch.md).
- [Original account boundary](https://github.com/horizon-rust/horizon/blob/e42f66f356a06d2217c9468870bc92a8418a9282/docs/microsoft-account.md#the-owner-gate).
- [Resource preparer dependencies](https://github.com/horizon-rust/horizon/blob/e42f66f356a06d2217c9468870bc92a8418a9282/crates/horizon-prepare/Cargo.toml).
