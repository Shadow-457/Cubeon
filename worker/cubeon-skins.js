/**
 * Cubeon identity + skin API - Cloudflare Worker (free tier, no VPS).
 *
 * Dual-layer identity model: skins are anchored strictly to a persistent
 * UUID v4 (the one each launcher generates in auth_key.json and passes to
 * Minecraft via --uuid), while display names are ephemeral pointers.
 * Writes are authorized with each machine's private secret token, presented
 * as a Bearer header - only its SHA-256 is ever stored, so a leaked public
 * UUID alone lets nobody overwrite anyone's skin or pointer.
 *
 *   POST /api/heartbeat      {username, uuid}   Bearer -> claim/verify UUID,
 *                                               repoint username at it
 *   POST /api/skin           {uuid, model, skin} Bearer -> publish a sheet
 *   POST /api/cape           {uuid, cape}      Bearer -> publish the small still
 *   GET  /api/unlocks        Bearer -> this UUID's earned-milestone ids
 *   POST /api/unlocks        {uuid, milestones} Bearer -> merge unlocks
 *   GET  /skins/<name>.json  CustomSkinAPI lookup for CustomSkinLoader:
 *                            name -> UUID -> texture id (CSL then fetches
 *                            <root>/skins/textures/<id> for the bytes)
 *   GET  /skins/textures/<id> the PNG bytes CSL requests for one texture
 *   GET  /textures/<id>      the same PNG bytes, alias for hand-seeding
 *   POST /report             {username, reason?} flag a published skin
 *   GET  /health             plain-text OK, for debugging by hand
 *
 * Deployed at: https://cubeon-skins.hamza-457-shahbaz.workers.dev/
 * Bindings required: KV namespace bound as SKINS.
 *
 * ------------------------------------------------------------------------
 * KV LAYOUT
 *
 *   pointer:<lowercase-username> TEXT  the UUID this name currently points at
 *   skin:<uuid>                  JSON  {"id": "<content id>", "model": "default"|"slim"}
 *   owner:<uuid>                 TEXT  SHA-256 of the secret allowed to write
 *                                      this UUID (set on first write; TOFU)
 *   texture:<sha256>             TEXT  base64 of the PNG
 *   report:<uuid>                JSON  a pending moderation report (self-expiring)
 *   blocked:<uuid>               any   presence = moderation kill-switch
 *   unlocks:<uuid>               TEXT  comma-joined earned milestone ids
 *
 * The unlocks ledger is a single comma-joined string (not per-milestone
 * keys, no timestamps): a milestone unlock costs exactly ONE write ever -
 * the merge below only PUTs when the set GREW, so re-posting an identical
 * set, or a reinstall restoring its ledger from the server, costs zero
 * writes. Reads have a daily quota too; public caching reduces repeated reads.
 *
 * The plan's `skin:` value is a bare content id; we store {"id","model"} so
 * the CSL payload can put the id under the right key ("default" vs "slim")
 * without a second KV read - slim skins served as "default" render with 4px
 * arms, which is exactly the bug that field prevents. The id, never a URL, is
 * what goes in the profile: CSL resolves textures as `root + "textures/" +
 * <id>`, so a URL value makes it fetch a double-prefixed path and drop the
 * texture.
 *
 * Textures are stored base64-as-text rather than binary on purpose: it means a
 * skin can be pasted straight into the KV dashboard by hand, with no wrangler
 * and no Node install. Skins are 2-8 KB, so the ~33% base64 overhead is
 * irrelevant against KV's 25 MB value limit.
 *
 * Usernames are lowercased for pointer keys because CustomSkinAPI lookups are
 * case-insensitive, while the profile response echoes what was asked for.
 * ------------------------------------------------------------------------
 */

/**
 * The Cubeon cape, inlined as base64 (269 bytes).
 *
 * Every Cubeon user gets this cape - it is the launcher's main growth loop
 * ("what cape is that?" -> "what launcher is that?"). It is inlined rather
 * than stored in KV because it is by far the most-requested texture: one
 * fetch per player per session. Inlining keeps it at zero KV reads, which
 * matters against the free tier's 100k reads/day.
 *
 * DO NOT EDIT THESE TWO CONSTANTS BY HAND. Run `python tools/make_cape.py` -
 * it regenerates the PNG and rewrites both values here. Transcribing base64
 * manually corrupted one character the first time it was tried, which serves
 * as a broken PNG that only reveals itself in-game. CAPE_ID must stay equal
 * to the file's real sha256 so the texture is content-addressed and safe to
 * cache immutably.
 */
const CAPE_B64 =
  "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAgCAYAAACinX6EAAAA1ElEQVR4nO3XMQrCMBQG4L/FK3kDZ8ce" +
  "wN0ziGtXOzh5BnEM8QQuQgUXTyB4Bp0sCS8KhTRP0/+bMjzKez9pQgoAWB1mT0S0ntsi5veGVMYeHogf" +
  "6JAm78VmcfpauNxNu3Wf2l9XajegLRhAYys0tkrdiwoRgDv4GELwAggNnHsIXgDWtKJgWx+TNaNB/AJu" +
  "CLkPDzjXoMuaFrfzPXUvKngNajegzQtgX19FwcU8kjWjQewAN4Tchwc+HIKhnZCr0Z8B3Q7o84L7p9ce" +
  "EREREREREQkvl8czzu3uCb0AAAAASUVORK5CYII=";

const CAPE_ID = "c9124188d636edfeaa78b07cdb123dd22026dad435330fdd2c6ef3497f4be789";

/** Content-addressed, so a given id's bytes can never change. Cache hard. */
const IMMUTABLE = "public, max-age=31536000, immutable";
/**
 * Profiles are mutable (a player can change skin), so only cache briefly.
 * Long enough to absorb a room full of players joining at once, short enough
 * that a new upload shows up without the user wondering if it broke.
 */
const PROFILE_CACHE = "public, max-age=60";

const USERNAME_RE = /^[A-Za-z0-9_]{3,16}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TEXTURE_ID_RE = /^[a-f0-9]{64}$/;

// Upload limits. A 64x64 skin PNG is ~1-6 KB; 24 KB is generous headroom while
// still rejecting anything that clearly isn't a skin. The JSON body carries the
// PNG base64-encoded (~33% larger) plus model/uuid.
const MAX_SKIN_BYTES = 24 * 1024;
const MAX_SKIN_BODY = 48 * 1024;
const MAX_CAPE_BYTES = 36 * 1024;
const MAX_CAPE_BODY = 50 * 1024;
const MAX_HEARTBEAT_BODY = 1024;
const MAX_REPORT_BODY = 1024;

// Moderation reports self-expire (seconds): long enough for a human to review,
// short enough to reclaim KV without a cron.
const REPORT_TTL = 60 * 60 * 24 * 30;

// decodeURIComponent throws URIError on a malformed escape sequence, and an
// unhandled throw in fetch() surfaces as a Cloudflare "error 1101" page. A
// URL can't hold a raw invalid %-sequence, so the encoded pathname is a safe
// fallback - worst case the route patterns 404 it, which is right for garbage.
function safePathname(url) {
  try {
    return decodeURIComponent(url.pathname);
  } catch {
    return url.pathname;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = safePathname(url);

    // Write routes first, so the read-only guard below can't swallow them.
    //
    // Every one of them is throttled per IP first. KV writes are the scarce
    // resource (1k/day, account-wide) and the FIRST-CONTACT path is
    // deliberately unauthenticated - trust-on-first-use is the whole identity
    // model, so there is no account to rate-limit against. That leaves an
    // attacker with an unbounded supply of (random uuid, random secret) pairs
    // able to spend 2 writes per POST and take the whole account's budget down
    // by lunchtime, which would break skins for everyone. The signature
    // checks below cannot help: a random uuid and a random secret are both
    // perfectly well-formed.
    const cosmeticsRead = (request.method === "GET" || request.method === "HEAD")
      && path.startsWith("/cosmetics/") && path.endsWith(".json");
    const gate = cosmeticsRead ? await throttleCosmeticsRead(request)
      : await throttle(request, env, WRITE_RATE);
    if (gate) return gate;

    if (path === "/api/heartbeat") {
      if (request.method !== "POST") return methodNotAllowed("POST");
      return handleHeartbeat(request, env);
    }
    if (path === "/api/skin") {
      if (request.method !== "POST") return methodNotAllowed("POST");
      return handleSkinUpload(request, env);
    }
    if (path === "/api/cape") {
      if (request.method !== "POST") return methodNotAllowed("POST");
      return handleCapeUpload(request, env);
    }
    if (path === "/api/cosmetics") {
      if (request.method !== "POST") return methodNotAllowed("POST");
      return handleCosmetics(request, env);
    }
    if (path === "/api/unlocks") {
      if (request.method === "POST") return handleUnlocksPost(request, env);
      if (request.method === "GET") return handleUnlocksGet(request, env);
      return methodNotAllowed("GET, POST");
    }
    if (path === "/report") {
      if (request.method !== "POST") return methodNotAllowed("POST");
      return handleReport(request, env);
    }

    if (request.method !== "GET" && request.method !== "HEAD") {
      return methodNotAllowed("GET, HEAD");
    }

    if (path === "/health") {
      return new Response("cubeon-skins ok\n", {
        headers: { "Content-Type": "text/plain; charset=utf-8" },
      });
    }

    if (path.startsWith("/cosmetics/") && path.endsWith(".json")) {
      const name = path.slice("/cosmetics/".length, -5);
      return publicRead(request, env, "cosmetics", name, () => serveCosmetics(name.toLowerCase(), env));
    }

    if (path.startsWith("/textures/")) {
      const id = path.slice("/textures/".length);
      return publicRead(request, env, "texture", id, () => serveTexture(id, env));
    }

    // CSL resolves profile texture values as `root + "textures/" + <id>` with
    // root = ".../skins/", so this is the path CSL actually fetches the PNGs
    // from. /textures/<id> above is kept as an alias (hand-seeding, old
    // records) but serves the exact same bytes.
    if (path.startsWith("/skins/textures/")) {
      const id = path.slice("/skins/textures/".length);
      return publicRead(request, env, "texture", id, () => serveTexture(id, env));
    }

    // CustomSkinAPI route: /skins/<username>.json
    if (path.startsWith("/skins/") && path.endsWith(".json")) {
      const rawName = path.slice("/skins/".length, -".json".length);
      return publicRead(request, env, "profile", rawName, () => serveProfile(rawName.toLowerCase(), env));
    }

    // Face avatars: /faces/<username>.png - the 8x8 head crop (hat layer
    // included), upscaled to 128. Rendered and uploaded BY THE LAUNCHER as a
    // content-addressed texture (crops can't be decoded in a Worker without
    // a PNG codec), then keyed by uuid. Same resolution chain as
    // serveProfile: name -> pointer -> uuid -> face texture.
    if (path.startsWith("/faces/") && path.endsWith(".png")) {
      const rawName = path.slice("/faces/".length, -".png".length);
      return publicRead(request, env, "face", rawName, () => serveFace(rawName.toLowerCase(), env));
    }

    return notFound();
  },
};

// Cache only public reads. Query strings, aliases and letter case cannot create
// duplicate KV lookups. No identity/authentication/moderation write is cached.
// Cache API entries reduce KV reads; the incoming Worker invocation still counts.
const publicInflight = new WeakMap();
async function publicRead(request, env, kind, value, load) {
  if (!(kind === "texture" ? TEXTURE_ID_RE : USERNAME_RE).test(value)) return notFound();
  const url = new URL(request.url);
  url.pathname = `/__cubeon_read_v1/${kind}/${value.toLowerCase()}`;
  url.search = "";
  const key = new Request(url.toString());
  let cache;
  try { cache = globalThis.caches?.default; } catch { /* Cache may be unavailable locally. */ }
  let response;
  try { response = cache && await cache.match(key); } catch { /* KV remains the fallback. */ }
  if (!response) {
    let pending = publicInflight.get(env);
    if (!pending) { pending = new Map(); publicInflight.set(env, pending); }
    let job = pending.get(key.url);
    if (!job) {
      job = (async () => {
        const result = await load();
        if (result.status === 200 && !result.headers.has("ETag"))
          result.headers.set("ETag", `"${await sha256Hex(await result.clone().text())}"`);
        if (result.status === 404) result.headers.set("Cache-Control", PROFILE_CACHE);
        if (cache && (result.status === 200 || result.status === 404)) {
          try { await cache.put(key, result.clone()); } catch { /* Never turn cache trouble into an outage. */ }
        }
        return result;
      })();
      // Bound in-isolate coordination even if many distinct players arrive.
      if (pending.size < 256) pending.set(key.url, job);
      try { response = await job; }
      finally { if (pending.get(key.url) === job) pending.delete(key.url); }
    } else response = await job;
    response = response.clone();
  }
  // One canonical cached JSON can still echo each caller's exact spelling.
  if (response.status === 200 && (kind === "profile" || kind === "cosmetics")) {
    const body = await response.json();
    body.username = value;
    response = new Response(JSON.stringify(body), { headers: response.headers });
    response.headers.delete("Content-Length");
    // Case changes the representation. Preserve correct conditional GET semantics.
    if (value !== value.toLowerCase())
      response.headers.set("ETag", `"${await sha256Hex(JSON.stringify(body))}"`);
  }
  const etag = response.headers.get("ETag");
  const matches = (request.headers.get("If-None-Match") || "").split(",")
    .some(tag => tag.trim() === "*" || tag.trim().replace(/^W\//, "") === etag);
  if (response.status === 200 && matches) {
    const headers = new Headers(response.headers); headers.delete("Content-Length");
    return new Response(null, { status: 304, headers });
  }
  return request.method === "HEAD"
    ? new Response(null, { status: response.status, headers: response.headers }) : response;
}

// ------------------------------------------------------------------ abuse ---

// Requests per window, per IP, for the write routes. Sized from the honest
// client's actual behaviour, not from a guess: a launcher syncs its identity
// ONCE per launch and only re-uploads when the sheet actually changed, and
// putIfChanged makes the steady state zero writes. Even a first-ever install
// (claim + rename + upload + face) is 3-4 POSTs. The old report route is the
// chatty one, but it is already deduped server-side and only reachable for a
// name that resolves.
//
// 20/minute still clears any honest burst (a first-ever install is 3-4 POSTs;
// a reinstall or a retry storm is a handful) and makes draining the account
// budget take real time: burning 1000 writes needs 500 POSTs, and 500 POSTs
// from one IP now takes over 25 minutes instead of one second. Be honest that
// this is a speed bump, not a wall - 20/min is still 40 writes/min, so one IP
// reaches the day's budget in about 25 minutes. The binding (per-POP) and the
// 00:00 UTC refill are the real walls; wrangler-skins.toml names the dashboard
// binding. With the binding bound the edge enforces it; without it the
// per-isolate fallback below still bounds a single attacker's rate.
const WRITE_RATE = { max: 20, windowMs: 60_000 };

// Fallback limiter state. Module scope, so it lives as long as the isolate -
// which is the worst case for an attacker (isolates are recycled, so this
// resets on a cold start, and a distributed attack spans many isolates).
// That is exactly why the binding is the real answer and this is only a
// backstop, but an unbound-by-default Worker must not be wide open.
const fallbackRL = new Map();
const cosmeticsReadRL = new Map();
async function throttleCosmeticsRead(request) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (cosmeticsReadRL.size > 4096) cosmeticsReadRL.clear();
  return fallbackAllow(cosmeticsReadRL, ip, 240, 60_000, Date.now()) ? null : tooMany();
}

/**
 * Sliding-window limiter over {max} requests per {windowMs} for one key.
 * Mirrors cubeon-friends.js limiterAllow (same window semantics), kept local
 * because this Worker is deployed from the dashboard and cannot import.
 */
function fallbackAllow(map, key, max, windowMs, now) {
  const hits = (map.get(key) || []).filter((t) => now - t < windowMs);
  hits.push(now);
  map.set(key, hits);
  return hits.length <= max;
}

/**
 * The abuse gate for the write routes. Returns a 429 Response when the caller
 * should be turned away, or null to proceed.
 *
 * Two gates, and EITHER may refuse - a bound Worker still runs the local one.
 * The binding is the one that reliably caps sustained abuse; it converges late
 * (measured 2026-10-17: about a hundred rapid requests before the first
 * refusal), so the local gate is kept as best-effort defence in depth. It may
 * be inert live, because requests for a cold Worker need not share an isolate.
 *
 * The key is the client IP; "unknown" buckets anything without a CF header,
 * which is the safe direction (a shared bucket throttles more, not less).
 */
async function throttle(request, env, { max, windowMs }) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (env.RATE_LIMITER) {
    const rl = await env.RATE_LIMITER.limit({ key: ip }).catch(() => null);
    if (rl && rl.success === false) return tooMany();
  }
  if (!fallbackAllow(fallbackRL, ip, max, windowMs, Date.now())) {
    return tooMany();
  }
  return null;
}

function tooMany() {
  return problem(429, "rate_limited");
}

// The second hole in the write path, and the one that needs no flood: NAME
// DISPLACEMENT.
//
// The pointer table is last-writer-wins (names are unowned labels - that is
// the design), and two guards exist for it: a per-IDENTITY move cooldown and a
// per-VICTIM "contested" warning. Both are defeated by the same trick, and the
// trick is free: an attacker who wants @SomeName just presents a FRESH uuid
// (and a fresh secret) on each attempt. A fresh identity has no lastmove stamp,
// so the cooldown never fires, and the victim gets warned AFTER the fact while
// their skin is already gone - serveProfile resolves the name to the attacker's
// uuid, which has no skin record, so the victim's friends see a cape-only
// profile. Renaming back is itself a move, costing the victim up to an hour.
//
// The fix keys the cooldown to the NAME, which is what the attacker actually
// wants, instead of only to the identity, which they can mint for free. A
// contested name locks for POINTER_MOVE_COOLDOWN_S after it is taken from
// someone.
//
// The exemption is what keeps honest users fast, and it is precise: a
// displacement is allowed when the previous holder is YOU. So a victim
// reclaiming their own name is never throttled (the stamp names the victim as
// the previous holder), while an attacker's second incarnation is a different
// identity and waits.
//
// Deliberate consequence, documented rather than accidental: renaming ONTO a
// name that was taken from someone else within the last hour now 429s. That is
// the price of making contested names cost something, and it is strictly
// better than the victim silently losing their skin.
//
// The window is POINTER_MOVE_COOLDOWN_S (declared further down, in the
// per-identity guard) on purpose: one cooldown, two keys. It is referenced
// from inside the async function below rather than aliased into a module
// constant here, because a top-level initializer at this point would read that
// const before its own declaration and throw at import.

/**
 * Whether this heartbeat may displace the current holder of {nameKey}.
 *
 * `current` is the PRE-move holder (what the caller already read). Returns a
 * 429 Response to refuse, or null to allow. Pure reads, no writes.
 */
async function nameMoveBlocked(current, uuidLower, nameKey, env) {
  if (current === null || current === uuidLower) return null; // claim, not a displacement
  const stamp = await env.SKINS.get(`namemove:${nameKey}`);
  // No stamp but someone holds it: a name claimed BEFORE this guard shipped.
  // Allowing one displacement is the migration path - the stamp is written on
  // every pointer write from now on, including a first claim of a free name, so
  // this branch is legacy-only and each name passes through it at most once.
  if (stamp === null) return null;
  const [at, prevHolder] = String(stamp).split(":");
  const elapsed = nowSeconds() - parseInt(at, 10);
  if (Number.isNaN(elapsed) || elapsed >= POINTER_MOVE_COOLDOWN_S) return null;
  // The previous holder may always take their own name back - that is the
  // legitimately-punished party getting a fast path, and the only identity
  // that can exploit it is the one already named in the stamp.
  if (prevHolder === uuidLower) return null;
  return problem(429, "name_move_cooldown");
}

// ------------------------------------------------------------------- writes

/**
 * Extracts and SHA-256-hashes the Bearer secret, or returns null when the
 * header is absent/malformed/too short to be real.
 */
async function bearerSecretHash(request) {
  const header = request.headers.get("Authorization") || "";
  if (!header.startsWith("Bearer ")) return null;
  const secret = header.slice("Bearer ".length).trim();
  if (secret.length < 16 || secret.length > 256) return null;
  return sha256Hex(secret);
}

/**
 * Trust-on-first-use ownership of a UUID, shared by every write route:
 * the first writer claims owner:<uuid> by having its secret hash recorded;
 * every later write must present a secret with the SAME hash. Only the hash
 * is stored, so a KV dump leaks nothing replayable. Returns true when the
 * caller may proceed.
 */
async function ownsUuid(uuid, secretHash, env) {
  const owner = await env.SKINS.get(`owner:${uuid}`);
  if (owner === null) {
    // First-contact TOFU claim. A quota-exhausted put throws; translate it
    // so callers see a retryable 429 instead of a 500 (the client cools
    // off either way, but a clean status keeps tail logs honest).
    let freshClaim;
    try {
      await env.SKINS.put(`owner:${uuid}`, secretHash);
      freshClaim = true;
    } catch (e) {
      if (String(e && e.message).includes("limit exceeded")) {
        return "quota";
      }
      throw e;
    }
    // Race fix (TOCTOU): two concurrent FIRST writes for the same uuid can
    // both see owner === null and both PUT (KV has no compare-and-swap on
    // the free tier). The last put wins silently otherwise - so re-read and
    // verify the recorded hash is OURS. A losing racer gets the honest 403
    // instead of a false "claimed". Costs one free read, only on the
    // first-contact path (once per identity, ever).
    const settled = await env.SKINS.get(`owner:${uuid}`);
    if (settled !== null && settled !== secretHash) {
      return false;
    }
    // "claimed" (not true): tells the heartbeat this was the identity's
    // very first contact, so its initial name pointer is a fresh claim,
    // not a "move" - the anti-hijack cooldown must not throttle it, and
    // it must not stamp lastmove for the rename that follows a typo fix.
    return freshClaim ? "claimed" : true;
  }
  // Constant-time compare (mirrors cubeon-friends.js) so a timing side channel
  // can't reveal how many leading hex chars of the owner hash matched.
  return constantTimeEqual(owner, secretHash);
}

/**
 * put-if-changed: KV reads are free (100k/day), writes are the scarce thing
 * (1k/day account-wide on the free tier). Every steady-state heartbeat /
 * re-upload used to re-PUT identical bytes, so a fleet of idle launchers
 * burned the whole account's budget by lunchtime. Compare-then-write keeps
 * the steady state at ZERO writes.
 */
async function putIfChanged(env, key, value, options) {
  if (options && options.expirationTtl) {
    // TTL puts can't be compared against a plain read (a fresh read of a
    // TTL'd key returns the value, but re-putting is what refreshes the
    // clock) - so TTL writes always go through.
    try {
      await env.SKINS.put(key, value, options);
    } catch (e) {
      if (String(e && e.message).includes("limit exceeded")) {
        return "quota";
      }
      throw e;
    }
    return true;
  }
  const existing = await env.SKINS.get(key);
  if (existing === value) return false;
  try {
    await env.SKINS.put(key, value);
  } catch (e) {
    if (String(e && e.message).includes("limit exceeded")) {
      return "quota";
    }
    throw e;
  }
  return true;
}

/**
 * How long an identity must wait between MOVING name pointers. Honest
 * renames are rare (minutes-to-months apart); pointer hijacking is the one
 * griefing vector this API has (names are unowned labels, last-writer
 * wins). A per-identity cooldown makes "keep flipping someone else's name
 * to me" cost an hour per flip while costing honest users nothing.
 *
 * Implementation: lastmove:<uuid> records the second of this identity's
 * last pointer move. The FIRST move an identity ever makes is its initial
 * claim (no prior stamp) and is free - otherwise a fresh install plus an
 * immediate typo-fix rename would be throttled. Steady-state heartbeats
 * (pointer already ours) cost zero writes and consume no cooldown, and a
 * victim reclaiming their name after a hijack is fast because the
 * HIJACKER's move is what got stamped - the cooldown is per-identity.
 */
const POINTER_MOVE_COOLDOWN_S = 3600;

/**
 * Whether a name is currently "contested" from one identity's point of
 * view: a DIFFERENT identity held the pointer recently (within the move
 * cooldown). `current` must be the PRE-move holder, so callers pass what
 * they read BEFORE their own write. Pure read, no writes.
 */
async function nameContested(current, uuidLower, env) {
  if (current === null || current === uuidLower) return false;
  const theirMove = await env.SKINS.get(`lastmove:${current}`);
  if (theirMove === null) return true; // held by someone else, no stamp: pre-guard holder
  const elapsed = nowSeconds() - parseInt(theirMove, 10);
  return !Number.isNaN(elapsed) && elapsed < POINTER_MOVE_COOLDOWN_S;
}

async function handleHeartbeat(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");

  const body = await readJsonLimited(request, MAX_HEARTBEAT_BODY);
  if (!body) return problem(400, "bad_body");

  const { username, uuid } = body;
  if (typeof username !== "string" || !USERNAME_RE.test(username)) {
    return problem(400, "bad_username");
  }
  if (typeof uuid !== "string" || !UUID_RE.test(uuid)) {
    return problem(400, "bad_uuid");
  }

  const uuidLower = uuid.toLowerCase();
  const nameKey = `pointer:${username.toLowerCase()}`;

  const claimed = await ownsUuid(uuidLower, secretHash, env);
  if (claimed === "quota") {
    return problem(429, "kv_write_budget_exhausted");
  }
  if (!claimed) {
    return problem(403, "not_yours");
  }

  const current = await env.SKINS.get(nameKey);
  if (current === uuidLower) {
    // Steady state: already our pointer. Zero writes, no cooldown consumed.
    // No contest possible: the pre-read holder IS us.
    return json({ status: "ok", name_contested: false }, "no-store");
  }

  // This heartbeat would MOVE the pointer. First contact ("claimed" from
  // ownsUuid) means the identity held no name before - the initial claim is
  // free and unthrottled (a fresh install followed by a typo-fix rename
  // must work). Every later move is cooldown-checked: a stamp exists from
  // the identity's first real move, and a victim reclaiming their name
  // stays fast because the HIJACKER's move is what got stamped.
  if (claimed !== "claimed") {
    const lastMove = await env.SKINS.get(`lastmove:${uuidLower}`);
    if (lastMove !== null) {
      const elapsed = nowSeconds() - parseInt(lastMove, 10);
      if (!Number.isNaN(elapsed) && elapsed < POINTER_MOVE_COOLDOWN_S) {
        return problem(429, "name_move_cooldown");
      }
    }
  }

  // …and every move that takes a name OFF someone else is additionally checked
  // against the NAME's own cooldown, because the per-identity stamp above is
  // free to sidestep with a brand-new uuid (see nameMoveBlocked). Runs for
  // first-contact claims too: "no name yet, taking yours" IS a displacement.
  const blocked = await nameMoveBlocked(current, uuidLower, nameKey, env);
  if (blocked) return blocked;

  // Compare-then-write: a repeat heartbeat under the same name (every
  // launcher start) must cost ZERO writes - only a real rename PUTs.
  const put = await putIfChanged(env, nameKey, uuidLower);
  if (put === "quota") {
    return problem(429, "kv_write_budget_exhausted");
  }
  if (put && claimed !== "claimed") {
    // A real (non-first) move happened - stamp this identity's move time so
    // rapid further moves are throttled. First claims don't stamp. Guard
    // against a quota failure here too; an unstamped move just means one
    // un-throttled extra move, not a correctness break.
    try {
      await env.SKINS.put(`lastmove:${uuidLower}`, String(nowSeconds()));
    } catch (e) {
      if (!String(e && e.message).includes("limit exceeded")) throw e;
    }
  }
  if (put) {
    // Stamp the NAME whenever its pointer changes, INCLUDING the very first
    // claim of an unclaimed name (prevHolder = "none"). That is what makes a
    // fresh-uuid attacker unable to walk in an hour-free window right after
    // someone picks a name: the stamp exists from the claim, so the first
    // displacement is already refused. It also means two new players racing for
    // the same free name resolve to first-writer-wins instead of flip-flopping.
    //
    // `current` is the previous holder - null on a first claim - and it is what
    // earns that identity the reclaim fast path in nameMoveBlocked. A quota
    // failure here is not fatal: it leaves the name unguarded for one window,
    // which is the pre-fix behaviour, not a new bug.
    try {
      await env.SKINS.put(`namemove:${nameKey}`,
        `${nowSeconds()}:${current === null ? "none" : current}`);
    } catch (e) {
      if (!String(e && e.message).includes("limit exceeded")) throw e;
    }
  }

  // Name-in-use signal: `current` is the PRE-move holder, so if it was a
  // DIFFERENT identity that moved onto this name recently, we just took
  // the label away from them. The launcher surfaces this as a warning
  // instead of a silent last-writer-wins mystery.
  return json({ status: "ok", name_contested: await nameContested(current, uuidLower, env),
    fresh_identity: claimed === "claimed" }, "no-store");
}

/**
 * Whether a name pointer was moved by a DIFFERENT identity recently - i.e.
 * two Cubeon users are fighting over the label. Pure read, no writes.
/**
 * POST /api/skin - publish a player's own skin against their UUID.
 *
 * Body (JSON): { uuid, model: "default"|"slim", skin: <base64 PNG> },
 * Authorization: Bearer <secret_token>.
 *
 * Content-addressed id (SHA-256 of the exact bytes), matching the cape's
 * scheme - so /textures/<id> is safe to cache immutably and re-uploading an
 * unchanged skin overwrites the same keys instead of leaking storage.
 *
 * The record stores the bare id, not a URL: CSL resolves textures as
 * `root + "textures/" + <value>`, so the profile value must be just the id
 * (see serveProfile) - handing it a URL made CSL fetch a nonsense double
 * prefixed path and silently drop the skin/cape.
 */
// Only bundled catalogue IDs cross the network; no uploaded meshes or texture URLs.
const COSMETIC_IDS = {
  back: new Set(["back_aurora_wings", "back_ember_wings", "back_frost_wings",
    "back_leaf_wings", "back_void_wings", "back_aurora_wings_small",
    "back_ember_wings_small", "back_frost_wings_small", "back_leaf_wings_small",
    "back_void_wings_small", "back_gear_pack", "back_scholar_pack", "back_lantern_pack",
    "back_shell_pack", "back_banner_pack"]),
  shoulder: new Set(["shoulder_ember_fox", "shoulder_moss_frog", "shoulder_lantern_moth",
    "shoulder_frost_cub", "shoulder_cloud_serpent", "shoulder_gear_imp", "shoulder_spore_sprite",
    "shoulder_star_owl", "shoulder_tide_turtle", "shoulder_pumpkin_pal",
    "shoulder_moon_cat", "shoulder_ruby_dragon", "shoulder_dusk_crow"]),
  face: new Set(["face_spectacles", "face_goggles", "face_mask", "face_visor"]),
  head: new Set(["head_halo", "head_horns", "head_crown"]),
  waist: new Set(["waist_belt", "waist_pouch", "waist_sheath"]),
  hand: new Set(["hand_bracelet", "hand_glove", "hand_gadget"]),
  trail: new Set(["trail_footsteps", "trail_leaves"]),
  aura: new Set(["aura_butterfly", "aura_fire-aura", "aura_math"]),
};

async function handleCosmetics(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");
  const body = await readJsonLimited(request, 1024);
  if (!body) return problem(400, "bad_body");
  const uuid = typeof body.uuid === "string" ? body.uuid.toLowerCase() : "";
  if (!UUID_RE.test(uuid)) return problem(400, "bad_uuid");
  const selection = {};
  for (const slot of Object.keys(COSMETIC_IDS)) {
    // Old clients send only the two original slots. New fields are optional;
    // omission clears them, so switching to an old client cannot leave ghost items.
    const value = body[slot] === undefined ? null : body[slot];
    if (value !== null && !COSMETIC_IDS[slot].has(value))
      return problem(400, "bad_cosmetic");
    selection[slot] = value;
  }
  // A heartbeat must establish ownership first; this route cannot claim a UUID.
  const owner = await env.SKINS.get(`owner:${uuid}`);
  if (!owner || !constantTimeEqual(owner, secretHash)) return problem(403, "not_yours");
  if (await env.SKINS.get(`blocked:${uuid}`)) return problem(403, "blocked");
  const record = JSON.stringify(selection);
  const put = await putIfChanged(env, `cosmetics:${uuid}`, record);
  if (put === "quota") return problem(429, "kv_write_budget_exhausted");
  return json({ status: "ok" }, "no-store");
}

async function serveCosmetics(username, env) {
  if (!USERNAME_RE.test(username)) return notFound();
  const uuid = await env.SKINS.get(`pointer:${username.toLowerCase()}`);
  if (!uuid || await env.SKINS.get(`blocked:${uuid}`)) return notFound();
  const record = await env.SKINS.get(`cosmetics:${uuid}`, "json");
  const extras = {};
  for (const slot of ["face", "head", "waist", "hand", "trail", "aura"]) {
    if (COSMETIC_IDS[slot].has(record?.[slot])) extras[slot] = record[slot];
  }
  return json({ version: 1, username, uuid, ...extras,
    back: COSMETIC_IDS.back.has(record?.back) ? record.back : null,
    shoulder: COSMETIC_IDS.shoulder.has(record?.shoulder) ? record.shoulder : null }, PROFILE_CACHE);
}

async function handleSkinUpload(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");

  const body = await readJsonLimited(request, MAX_SKIN_BODY);
  if (!body) return problem(400, "bad_body");

  const uuid = typeof body.uuid === "string" ? body.uuid.toLowerCase() : "";
  if (!UUID_RE.test(uuid)) return problem(400, "bad_uuid");

  let bytes;
  try {
    bytes = base64ToBytes(body.skin);
  } catch {
    return problem(400, "bad_skin");
  }
  if (bytes.length > MAX_SKIN_BYTES || !isSkinPng(bytes)) return problem(400, "bad_skin");
  const model = body.model === "slim" ? "slim" : "default";

  const claimed = await ownsUuid(uuid, secretHash, env);
  if (claimed === "quota") {
    return problem(429, "kv_write_budget_exhausted");
  }
  if (!claimed) {
    return problem(403, "not_yours");
  }

  // A moderator-frozen player can't be written to (serveProfile 404s them on
  // read too), so a reported skin can't just be re-uploaded.
  if (await env.SKINS.get(`blocked:${uuid}`)) return problem(403, "blocked");

  const id = await sha256HexBytes(bytes);

  // Optional companion face avatar (128x128 head crop, rendered client-side).
  // Content-addressed like the sheet itself: same face -> same id -> zero
  // extra KV writes when the skin didn't change. Missing/invalid face just
  // skips the field - older launchers keep working.
  let faceId = null;
  if (typeof body.face === "string" && body.face.length > 0) {
    let faceBytes;
    try {
      faceBytes = base64ToBytes(body.face);
    } catch {
      faceBytes = null;
    }
    // Face avatars are 128x128 (head crop upscaled client-side), so they get
    // their own dimension guard; anything else about them is content-checked
    // by the hash, not the shape.
    if (faceBytes && faceBytes.length <= MAX_SKIN_BYTES && isPngWithSize(faceBytes, 128, 128)) {
      faceId = await sha256HexBytes(faceBytes);
    }
  }

  // Compare-then-write on every key: a re-upload of unchanged content (the
  // launcher uploads when its local hash state was lost, e.g. after the
  // state file was deleted) must cost ZERO writes, not three.
  const quota = await putSkinRecord(env, uuid, {
    id,
    model,
    face: faceId,
    sheetB64: bytesToBase64(bytes),
    faceB64: faceId ? body.face : null,
  });
  if (quota) return problem(429, "kv_write_budget_exhausted");

  return json({ ok: true, id }, "no-store");
}

async function handleCapeUpload(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");
  const body = await readJsonLimited(request, MAX_CAPE_BODY);
  if (!body) return problem(400, "bad_body");
  const uuid = typeof body.uuid === "string" ? body.uuid.toLowerCase() : "";
  if (!UUID_RE.test(uuid)) return problem(400, "bad_uuid");
  const owner = await env.SKINS.get(`owner:${uuid}`);
  if (!owner || !constantTimeEqual(owner, secretHash)) return problem(403, "not_yours");
  if (await env.SKINS.get(`blocked:${uuid}`)) return problem(403, "blocked");

  let id = null;
  const key = `cape:${uuid}`;
  if (body.cape !== null) {
    let bytes;
    try { bytes = base64ToBytes(body.cape); }
    catch { return problem(400, "bad_cape"); }
    if (bytes.length > MAX_CAPE_BYTES || !isPeerCapePng(bytes)) return problem(400, "bad_cape");
    id = await sha256HexBytes(bytes);
    if ((await putIfChanged(env, `texture:${id}`, bytesToBase64(bytes))) === "quota")
      return problem(429, "kv_write_budget_exhausted");
  } else if (!await env.SKINS.get(key)) {
    return json({ ok: true, id }, "no-store");
  }
  if ((await putIfChanged(env, key, id || CAPE_ID)) === "quota")
    return problem(429, "kv_write_budget_exhausted");
  return json({ ok: true, id }, "no-store");
}

/**
 * Persists a skin record and its textures with put-if-changed semantics:
 * textures only when the content id is new, the record only when it differs.
 * Returns true when the write budget was exhausted (caller -> 429).
 */
async function putSkinRecord(env, uuid, { id, model, face, sheetB64, faceB64 }) {
  if ((await putIfChanged(env, `texture:${id}`, sheetB64)) === "quota") return true;
  if (face && (await putIfChanged(env, `texture:${face}`, faceB64)) === "quota") return true;
  const recordJson = JSON.stringify({
    id,
    model,
    ...(face ? { face } : {}),
  });
  return (await putIfChanged(env, `skin:${uuid}`, recordJson)) === "quota";
}

/**
 * Earned-milestone ids from the unlocks:<uuid> ledger, as a Set.
 * The set is validated against the KNOWN_MILESTONES catalogue so a bad
 * client can't stuff arbitrary strings into the ledger (it's write-once
 * per id, but garbage ids would still bloat the value and the response).
 */
const KNOWN_MILESTONES = new Set(["founder", "veteran", "party", "host"]);

async function readUnlockSet(env, uuid) {
  const raw = await env.SKINS.get(`unlocks:${uuid}`);
  if (!raw) return new Set();
  return new Set(String(raw).split(",").filter((m) => KNOWN_MILESTONES.has(m)));
}

/**
 * GET /api/unlocks - the ledger for this UUID, for cross-install restore.
 * Body: none, Authorization: Bearer <secret>. The secret must own the UUID
 * (same TOFU check as the write routes - the ledger is player-private).
 */
async function handleUnlocksGet(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");

  const url = new URL(request.url);
  const uuid = (url.searchParams.get("uuid") || "").toLowerCase();
  if (!UUID_RE.test(uuid)) return problem(400, "bad_uuid");

  const claimed = await ownsUuid(uuid, secretHash, env);
  if (claimed === "quota") return problem(429, "kv_write_budget_exhausted");
  if (!claimed) return problem(403, "not_yours");

  const set = await readUnlockSet(env, uuid);
  return json({ milestones: [...set].sort() }, "no-store");
}

/**
 * POST /api/unlocks - merge the launcher's earned set into the ledger.
 *
 * Body (JSON): { uuid, milestones: string[] }, Authorization: Bearer.
 *
 * Write discipline (the whole point of this endpoint's shape): the merged
 * set is PUT only when it GAINED at least one id - i.e. exactly one write
 * per milestone ever earned by this player. Re-posting the same set, the
 * reinstall-restore flow, or a fleet of launchers checking in costs zero
 * writes. Milestones can never be REMOVED through this route (a leaked
 * secret could grief by wiping a ledger otherwise); the response always
 * carries the full server-side set so the client can union locally.
 */
async function handleUnlocksPost(request, env) {
  const secretHash = await bearerSecretHash(request);
  if (!secretHash) return problem(401, "missing_or_bad_token");

  const body = await readJsonLimited(request, MAX_HEARTBEAT_BODY);
  if (!body) return problem(400, "bad_body");

  const uuid = typeof body.uuid === "string" ? body.uuid.toLowerCase() : "";
  if (!UUID_RE.test(uuid)) return problem(400, "bad_uuid");

  const incoming = Array.isArray(body.milestones)
    ? body.milestones.filter((m) => typeof m === "string" && KNOWN_MILESTONES.has(m))
    : [];
  if (incoming.length > KNOWN_MILESTONES.size) return problem(400, "bad_milestones");

  const claimed = await ownsUuid(uuid, secretHash, env);
  if (claimed === "quota") return problem(429, "kv_write_budget_exhausted");
  if (!claimed) return problem(403, "not_yours");

  const existing = await readUnlockSet(env, uuid);
  const merged = new Set([...existing, ...incoming]);
  if (merged.size > existing.size) {
    // Sort before joining so identical sets always serialize identically -
    // putIfChanged's byte comparison then keeps idempotent posts at zero
    // writes regardless of the client's ordering.
    const put = await putIfChanged(env, `unlocks:${uuid}`, [...merged].sort().join(","));
    if (put === "quota") {
      // Ledger couldn't persist. Answer 429 (the client backs off to the
      // daily-window retry and re-posts later) instead of 200-with-old-set
      // - the 200 shape was indistinguishable from success, which made the
      // client's ambiguity heuristics necessary. The local state stands
      // either way; only the backup write is deferred.
      return problem(429, "kv_write_budget_exhausted");
    }
  }
  return json({ milestones: [...merged].sort() }, "no-store");
}

/**
 * POST /report - flag a skin for a human to review. Body: { username, reason? }.
 *
 * Deliberately does NOT block: auto-blocking on report would hand any griefer
 * a censor button. It records report:<uuid>; a human sets blocked:<uuid> by
 * hand in the KV dashboard - the kill-switch serveProfile already honors.
 *
 * Write-frugal: only players with a resolved pointer AND a published skin can
 * be reported, and a cheap read dedupes repeated reports into zero writes.
 */
async function handleReport(request, env) {
  const body = await readJsonLimited(request, MAX_REPORT_BODY);
  if (!body) return problem(400, "bad_body");
  const username = body.username;
  if (typeof username !== "string" || !USERNAME_RE.test(username)) {
    return problem(400, "bad_username");
  }

  // Resolve the ephemeral name to the durable identity before storing
  // anything - reports survive renames, and blocking is per-player not
  // per-name (otherwise a banned player could dodge it by renaming).
  const targetUuid = await env.SKINS.get(`pointer:${username.toLowerCase()}`);
  if (!targetUuid) return json({ ok: true });                    // nobody home
  if (!(await env.SKINS.get(`skin:${targetUuid}`))) return json({ ok: true });  // nothing to report
  if (await env.SKINS.get(`report:${targetUuid}`)) return json({ ok: true });   // already flagged

  const reason = typeof body.reason === "string" ? body.reason.slice(0, 200) : "";
  const put = await putIfChanged(env, `report:${targetUuid}`,
    JSON.stringify({ reason, ts: nowSeconds() }),
    { expirationTtl: REPORT_TTL });
  if (put === "quota") return problem(429, "kv_write_budget_exhausted");
  return json({ ok: true });
}

// -------------------------------------------------------------------- reads

/**
 * Extracts the content id from a skin:<uuid> record, whatever shape it is in.
 *
 * The plan's record is {"id","model"} - the bare content id. Records written
 * before that (or hand-seeded from an older README) carry an absolute
 * `{"url": "<origin>/textures/<id>", ...}` instead; the id is its last path
 * segment. Both must resolve, or a player who uploaded under the old format
 * would silently lose their skin the moment the Worker is redeployed.
 * Returns null when there is no usable skin id (record absent, or neither
 * field holds a plausible 64-hex content id).
 */
function skinTextureId(record) {
  if (!record) return null;
  if (typeof record.id === "string" && TEXTURE_ID_RE.test(record.id)) return record.id;
  if (typeof record.url === "string") {
    const last = record.url.split("/").pop();
    if (TEXTURE_ID_RE.test(last)) return last;
  }
  return null;
}

/**
 * GET /skins/<name>.json - CustomSkinAPI profile lookup.
 *
 * Resolves the ephemeral name to the durable UUID, then hands CSL the master
 * skin id. Key ordering inside `textures` is the preference order, so the
 * skin comes before the cape.
 *
 * Texture VALUES ARE BARE IDS, never URLs: CSL resolves them as
 * `root + "textures/" + <value>` with root = ".../skins/", so an absolute URL
 * value makes CSL fetch ".../skins/textures/https://..." and silently drop the
 * skin. The id is what the texture is content-addressed by, and serveTexture
 * under /skins/textures/<id> (and /textures/<id>) is where the bytes live.
 *
 * The pointer gate IS the branding boundary: only a player this launcher has
 * heartbeated (i.e. a Cubeon user) ever resolves to a profile. A name with no
 * pointer 404s, so random premium players on a server are never dressed in
 * the Cubeon cape.
 */
async function serveProfile(username, env) {
  if (!USERNAME_RE.test(username)) return notFound();

  const key = username.toLowerCase();

  // 1. Name -> UUID via the pointer table. No pointer = not a Cubeon player
  // = nothing at all (per the identity API contract, so CSL also falls
  // through cleanly to its next source, e.g. LocalSkin).
  const targetUuid = await env.SKINS.get(`pointer:${key}`);
  if (!targetUuid) return notFound();

  // Moderation kill-switch, keyed by the DURABLE uuid (a rename can't dodge
  // it). Serving nothing (404) is deliberate: it makes the player fall back
  // to vanilla Steve/Alex rather than showing a reported skin to a lobby
  // full of kids while a human takes a look.
  if (await env.SKINS.get(`blocked:${targetUuid}`)) return notFound();

  // 2. UUID -> master skin content id. A heartbeated player who never
  // uploaded anything still gets their cape: cape-only profile, 200.
  // (This is the "cape for every Cubeon user" growth loop - a vanilla-Steve
  // Cubeon player is visible as a Cubeon player without shipping Steve as a
  // fake custom skin.)
  const [record, uploadedCape] = await Promise.all([
    env.SKINS.get(`skin:${targetUuid}`, "json"),
    env.SKINS.get(`cape:${targetUuid}`),
  ]);
  const cape = TEXTURE_ID_RE.test(uploadedCape || "") ? uploadedCape : CAPE_ID;
  const skinId = skinTextureId(record);
  if (!skinId) {
    return json({ username, textures: { cape } },
                PROFILE_CACHE);
  }

  // 3. Full profile. "slim" is the 3px-arm Alex model; anything else is classic.
  const textures = {
    [record.model === "slim" ? "slim" : "default"]: skinId,
    cape,
  };

  return json({ username, textures }, PROFILE_CACHE);
}

/**
 * GET /faces/<username>.png - the player's head crop (Discord presence,
 * web profiles, anywhere a small avatar beats a full sheet).
 *
 * Resolution: name -> pointer -> uuid -> skin record -> face id (falling
 * back to the full sheet id when the record predates face uploads - a
 * 64x64 sheet scaled by the client still reads fine as an avatar at
 * Discord's sizes). The username URL is mutable, even though its texture id
 * is immutable; never cache this name URL for a year.
 */
async function serveFace(username, env) {
  if (!USERNAME_RE.test(username)) return notFound();

  const targetUuid = await env.SKINS.get(`pointer:${username.toLowerCase()}`);
  if (!targetUuid) return notFound();
  if (await env.SKINS.get(`blocked:${targetUuid}`)) return notFound();

  const record = await env.SKINS.get(`skin:${targetUuid}`, "json");
  const faceId =
    (record && typeof record.face === "string" && TEXTURE_ID_RE.test(record.face))
      ? record.face
      : skinTextureId(record);
  if (!faceId) return notFound();

  const b64 = await env.SKINS.get(`texture:${faceId}`, "text");
  if (!b64) return notFound();
  return png(base64ToBytes(b64), PROFILE_CACHE, faceId);
}

/** Serves one texture's PNG bytes by content id. */

/** Serves one texture's PNG bytes by content id. */
async function serveTexture(id, env) {
  if (id === CAPE_ID) {
    return png(base64ToBytes(CAPE_B64), IMMUTABLE, id);
  }
  if (!TEXTURE_ID_RE.test(id)) return notFound();

  const b64 = await env.SKINS.get(`texture:${id}`, "text");
  if (!b64) return notFound();

  return png(base64ToBytes(b64), IMMUTABLE, id);
}

// --------------------------------------------------------------------- crypto

async function sha256HexBytes(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function sha256Hex(text) {
  return sha256HexBytes(new TextEncoder().encode(text));
}

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function base64ToBytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

// ----------------------------------------------------------------- validation

const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

/**
 * A real PNG whose IHDR says 64x64 or legacy 64x32 - the only valid Minecraft
 * skin dimensions. Cheap header parse (no decode): the 8-byte signature, then
 * IHDR's width/height as big-endian uint32s at bytes 16 and 20. Rejecting junk
 * here keeps the texture namespace to actual skins.
 */
function isSkinPng(bytes) {
  return isPngWithSize(bytes, 64, 64) || isPngWithSize(bytes, 64, 32);
}

/** PNG signature + IHDR dimension check; size-bounded above. */
function isPngWithSize(bytes, w, h) {
  if (!bytes || bytes.length < 24) return false;
  for (let i = 0; i < 8; i++) if (bytes[i] !== PNG_SIGNATURE[i]) return false;
  const width = ((bytes[16] << 24) | (bytes[17] << 16) | (bytes[18] << 8) | bytes[19]) >>> 0;
  const height = ((bytes[20] << 24) | (bytes[21] << 16) | (bytes[22] << 8) | bytes[23]) >>> 0;
  return width === w && height === h;
}

/** The launcher emits a single RGBA PNG with no animation or metadata chunks. */
function isPeerCapePng(bytes) {
  if (bytes.length < 45 || !(isPngWithSize(bytes, 64, 32) || isPngWithSize(bytes, 128, 64)))
    return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const chunk = offset => String.fromCharCode(...bytes.subarray(offset + 4, offset + 8));
  if (view.getUint32(8) !== 13 || chunk(8) !== "IHDR" ||
      bytes[24] !== 8 || bytes[25] !== 6 || bytes[26] || bytes[27] || bytes[28]) return false;
  let hasPixels = false;
  for (let offset = 33; offset + 12 <= bytes.length;) {
    const length = view.getUint32(offset);
    const end = offset + length + 12;
    if (end > bytes.length) return false;
    const type = chunk(offset);
    if (type === "IEND") return hasPixels && length === 0 && end === bytes.length;
    if (type !== "IDAT") return false;
    hasPixels ||= length > 0;
    offset = end;
  }
  return false;
}

// -------------------------------------------------------------------- helpers

function png(bytes, cacheControl = IMMUTABLE, id) {
  return new Response(bytes, {
    headers: { "Content-Type": "image/png", "Cache-Control": cacheControl,
      ...(id ? { ETag: `"${id}"` } : {}) },
  });
}

function json(body, cacheControl) {
  return new Response(JSON.stringify(body), {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": cacheControl,
    },
  });
}

function notFound() {
  return new Response("Not Found", { status: 404 });
}

function bytesToBase64(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

async function readJsonLimited(request, maxBytes) {
  const declared = Number(request.headers.get("Content-Length") || "0");
  if (declared > maxBytes) return null;
  let raw;
  try { raw = await request.text(); } catch { return null; }
  if (raw.length > maxBytes) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch { return null; }
}

function nowSeconds() { return Math.floor(Date.now() / 1000); }

function problem(status, error) {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

function methodNotAllowed(allow) {
  return new Response("Method Not Allowed", { status: 405, headers: { Allow: allow } });
}
