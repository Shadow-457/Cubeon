[Documentation](../README.md) / Development

# Cubeon Client delivery

`mod/brackets.json` owns both the client build routing and version badges.
`client_v2.supported_versions` gives 26.4, 26.3 and 1.21.11 green checks;
other available client brackets have yellow beta checks. `remote_versions`
enables Fabric downloads for every bracket in `mod/brackets.json`. This does
not change beta labels or certify those ports. The 1.20.1 full port is deferred;
only its existing compatibility JAR is published. Quilt and Forge JARs are
stored in Neon, while automatic launcher fetching currently applies to Fabric.

The full 26.3 reference is version 2.0.6. Full ports for 26.4 and 1.21.11
target versions 2.0.12 and 2.0.13 respectively. The 1.21.11 build retains the client modules and screens,
adapting rendering and input to the native engine. Owners build with:

```bash
python tools/build_mod_jars.py --client-v2 --offline 26.3 26.4 1.21.11
```

The private project requires JDK 25 for Gradle; 1.21.11 emits Java 21 bytecode
and uses remapping Loom 1.19.7. The 26.x builds use the unobfuscated engine.
Public checkouts without the private project retain their bundled compatibility
clients. Keep compatibility fallbacks when removing superseded private JARs:
they serve profiles whose loader or Fabric API cannot run the full client.

## Neon and the Worker

`worker/client-releases.sql` stores exact JAR bytes, metadata, SHA-256,
publication state and size in `cubeon_client_releases`. It limits files to
16 MiB and checks stored length. The owner publisher validates the ZIP CRC,
mod ID, version, Minecraft dependency, native menu and full-client marker.
It reuses the existing owner Neon connection configuration and keeps database
credentials out of the launcher:

```bash
python worker/manage-client.py --all
npx wrangler deploy --config worker/wrangler-client.toml
```

Configure `NEON_DATABASE_URL` as the client Worker's secret before deploying
in a new account. No schema or write endpoint is exposed publicly.

`https://cubeon-client.hamza-457-shahbaz.workers.dev/fabric/<minecraft>`
returns schema 1 with `minecraft`, `version`, `filename`, `sha256`,
`byte_size` and `full_client`. Add `?sha256=<digest>` to fetch the advertised
immutable JAR; metadata caches for 60 seconds. The Worker supports GET/HEAD,
limits requests, validates bytes before serving and returns redacted errors.
Its Neon transport overrides redirects to `manual`, which Workers supports.

## Instance preparation

`cubeonfriends.ensure_installed()` fetches after the automatic modpack,
disabled-client and removed-client checks. Play calls it only when the
client setting is enabled. Explicit installation from Mods uses the same
path. Network requests never run during badge rendering or mod-stamp polling.
Explicit installation rechecks metadata even if this launcher session already
downloaded that version; normal preparation reuses its verified session cache.

`cubeon/client_delivery.py` requests metadata and pins the file request to
its SHA-256. It verifies size, hash, ZIP integrity and exact descriptor before
promoting the cache receipt atomically. Files live under
`cache/client-v2/<sha256>/<filename>` in Cubeon's launcher home. This preserves
the previous file if a same-version replacement cannot save its receipt.
The cache also reads the initial flat layout. A remote version cannot downgrade
the shipped minimum or a newer cached release, or replace a full client with
a compatibility client.

The existing managed mod store installs those bytes in the selected instance.
Full clients require compatible Fabric Loader and Fabric API; preparation uses
the compatibility fallback when those requirements cannot be met. Network
failure retains verified cache/bundle selection and does not block Minecraft.

The 26.4 fix changes the menu blur shader recipe from `screenquad` to
`screentriangle`. A failure there caused Minecraft to clear its selected
resource packs, including the Store cosmetics pack; resource pack format 104
was already correct.

The 1.21.11 2.0.10 fix bridges its native `GlyphVisitor.acceptGlyph` and
`acceptEffect` callbacks to the shared text collectors and replays each kind
through the corresponding native callback. The newer renderer's single
`acceptRenderable` callback does not exist in 1.21.11. Leaving it as an
unconnected Java method silently cached empty letter collections in 2.0.9,
making vanilla labels and font-based icons disappear. The private port's
`LegacyGlyphVisitor` adapter preserves the collectors and their optimizations.

The 1.21.11 2.0.11 menu uses translucent panels and module cards over the live
world, with the existing blur and dim preferences. Static panel artwork appears
only outside a world. Its blur fragment input links `texCoord` by name to the
native `screenquad` vertex shader; retaining the newer explicit location makes
the pass sample a single color without a shader compile error.

The 1.21.11 2.0.13 build preserves the existing normalized HUD mouse buttons
in the layout code. Left drag moves widgets and right drag selects a group.
Opening module settings stops any remaining wheel movement at the clicked
position so Back returns to that card. The private native world test exercises
both the settings round trip and a widget drag.

## Verification

```bash
python tools/test_client_delivery.py
python tools/test_game_feature_switches.py
node worker/test-client-delivery.mjs
```

The delivery suite covers malformed metadata, corrupt or mismatched archives,
offline fallback, downgrade refusal, atomic promotion failure, instance isolation,
modpack/disabled-client gates and the actual badge colors. The Worker suite
covers pinned downloads, hashes, HEAD, request validation and rate limits.
Verify a deployment by installing each enabled version into an isolated empty
profile and comparing its bytes with the staged release and advertised digest.
Deployment configuration alone does not establish live service health.

Owners with the private source and cached 1.21.11 runtime can also run
`python cubeon-client-v2/ports/tests/test-text.py --mods-dir /path/to/mods`.
This launches an isolated Java21/Fabric game, checks native and collected glyph
vertices, captures vanilla/Cubeon/options text, reloads resources and checks
visible label pixels after the text caches have warmed. It copies enabled
mods without changing the original profile. Native screen construction alone
does not verify text visibility.
Add `--world /path/to/copied-test-world` to verify the in-world menu: it copies
the world into the isolated game, captures blur off/on and a changed camera,
and checks scene variation, softened edges and camera response outside the UI.
