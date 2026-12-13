# Rust runtime delivery

The launcher pins Rust 26.3 beta 3 in `cubeon/rust_engine.py`. It fetches
`https://cubeon-client.hamza-457-shahbaz.workers.dev/rust/26.3-beta.3/manifest.json`.
The same public Worker serves Fabric client JARs; Rust has separate Neon tables.
No database credentials reach the launcher.

The manifest advertises exact Linux/Windows x86-64 archive URLs, SHA-256 and
byte size, plus the corresponding source archive. Artifact URLs include their
digest. The launcher checks build/version/platform, restricts downloads to the
delivery service, resumes hash-specific partial files, verifies archive and
individual runtime file hashes, then installs by reversible directory swap.
Minecraft JARs/assets/prepared data remain separate official/local inputs.
A clean early EOF can occur on streamed downloads without Content-Length.
The launcher compares bytes received with the manifest size and retries with
Range. A full-length SHA-256 mismatch still discards the corrupt partial.

For a fresh UI test, keep verified checkout bundles outside
`build/rust-engine/<platform>` and run
`python tools/launch_sandbox.py rust-neon --isolated-game` with a new sandbox
name. Pick Rust · Beta and 26.3 under New instance, then Download & Play.
An existing valid installation stays offline on Play. The isolated game
folder also needs its own Minecraft inputs.

`worker/rust-releases.sql` stores immutable artifacts and 1 MiB chunks. Each
chunk has its own hash. `worker/rust-delivery.js` streams batches of at most
four chunks, verifies them before sending, and supports HEAD and byte ranges.
The owner uploader resumes already verified chunks; the release manifest is
published only after both platform bundles and source have uploaded.

The native Rust source remains local at `native/cubeon-rust/`, ignored and
untracked in Git. Corresponding LGPL source is published separately as the
manifest's `source` artifact, along with retained license notices in each
runtime. Removing the directory from current Git tracking does not erase old
commits or rewrite repository history. Ordinary launcher builds fetch runtimes;
they do not need the native source tree.

Owner builds use `tools/build_rust_engine.py`. Its `package()` accepts
`target_platform` when packaging cross-compiled executables. The manual Rust
CI workflow accepts a pinned Neon source URL and SHA-256, restores that source,
and builds platform artifacts. It does not publish automatically.

Publish and deploy through the existing owner connection and Worker:

```bash
python worker/manage-rust.py --linux PATH.zip --windows PATH.zip \
  --source PATH.tar.gz --receipt build/rust-engine/neon-release.json
npx wrangler deploy --config worker/wrangler-client.toml
```

Checks: `node worker/test-rust-delivery.mjs`,
`node worker/test-client-delivery.mjs`, `python tools/test_rust_engine.py`.
Verify live full downloads and resumed ranges for each platform against the
published size/hash, then install from an isolated launcher home without a
local bundle. A successful deployment alone does not verify artifact delivery.
