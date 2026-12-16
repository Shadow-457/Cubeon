#!/usr/bin/env python3
"""
Tests for the network-publishing half of cubeon/skins.py - run with:

    python tools/test_skins_net.py

Needs nothing installed and touches no network: it points HOME at a temp
directory, stubs minecraft_launcher_lib, and swaps skins.requests for a fake
that records the call and returns a canned response. So no .minecraft folder,
no Worker, and no real HTTP.

What's worth keeping here is the contract between this client and the Worker
(worker/cubeon-skins.js), because the two are tested separately and a drift
between them is invisible until a real player's skin silently doesn't show:

  * the composed sheet the client uploads must pass the Worker's PNG guard
    (worker_is_skin_png below is that guard, reimplemented from the Worker),
  * writes are Bearer-authorized by THIS machine's secret_token and keyed to
    its persistent public_uuid - never by name,
  * write-frugality only works if the client skips BOTH calls when nothing
    changed (KV writes are scarce): a rename alone costs one heartbeat, a new
    PNG alone costs one upload,
  * a 403 (this UUID is owned by another secret) must be swallowed, not
    retried in a way that spins, and must NOT poison the dedupe marker.
"""
import base64
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import types
from unittest.mock import patch

import requests as _real_requests

# --- Sandbox: temp HOME + stubbed mll, before importing anything of ours ----
_tmp = tempfile.mkdtemp(prefix="cubeon-skins-net-test-")
os.environ["HOME"] = _tmp
os.environ["USERPROFILE"] = _tmp  # Windows equivalent, for Path.home()

_fake_mc = os.path.join(_tmp, ".minecraft")
_mll = types.ModuleType("minecraft_launcher_lib")
_mll.utils = types.SimpleNamespace(get_minecraft_directory=lambda: _fake_mc)
sys.modules["minecraft_launcher_lib"] = _mll

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cubeon import skins                                            # noqa: E402
from cubeon.config import stable_secret, stable_uuid                # noqa: E402
from PIL import Image                                               # noqa: E402

_original_publish_async = skins._publish_skin_async
_original_post = skins._post

failures = 0


def check(label, ok, extra=""):
    global failures
    print(f"{'  ok  ' if ok else ' FAIL '} {label}{'  ' + str(extra) if extra else ''}")
    if not ok:
        failures += 1


def worker_is_skin_png(b: bytes) -> bool:
    """worker/cubeon-skins.js isSkinPng(), reimplemented: the 8-byte signature
    plus an IHDR that says 64x64 or legacy 64x32. If the client ever produces
    something this rejects, uploads 400 and no friend sees the skin."""
    sig = bytes([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
    if len(b) < 24 or b[:8] != sig:
        return False
    w = int.from_bytes(b[16:20], "big")
    h = int.from_bytes(b[20:24], "big")
    return (w == 64 and h == 64) or (w == 64 and h == 32)


# --- Fake requests: record the call, return whatever the test lined up -------
_calls = []
_next = {"raise": False}


class _FakeResp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


def _fake_post(url, json=None, headers=None, timeout=None):
    _calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
    if _next["raise"]:
        raise _real_requests.RequestException("simulated network failure")
    return _next["resp"]


# skins.py refers to requests.post / requests.RequestException by the module
# global `requests`, so rebinding that name is enough - and it keeps the real
# RequestException class so the except clause still matches.
skins.requests = types.SimpleNamespace(
    post=_fake_post, RequestException=_real_requests.RequestException,
)
skins._post = lambda url, **kwargs: skins.requests.post(url, **kwargs)

# Exercise the real transport seam without sending an authenticated request.
from cubeon import net
with patch.object(net, "_session") as pooled:
    _original_post("https://service.example/api/skin", json={"skin": "test"}, headers={"Authorization": "Bearer test"})
    check("skin writes use the existing pool once without transport retries",
          pooled.return_value.post.call_count == 1)


def reset_calls():
    _calls.clear()
    _next["raise"] = False


def clear_marker():
    skins._save_publish_state({})


def bearer_of(call):
    """The raw token out of a recorded call's Authorization header."""
    header = (call.get("headers") or {}).get("Authorization", "")
    return header[len("Bearer "):] if header.startswith("Bearer ") else None


def ok_all():
    _next["resp"] = _FakeResp(200, {"ok": True})


def next_response(status, payload=None):
    _next["resp"] = _FakeResp(status, payload)


# ---------------------------------------------------------------------------
# 1. The client<->Worker PNG contract: a composed sheet is a valid skin PNG
# ---------------------------------------------------------------------------
_content_src = os.path.join(_tmp, "content.png")
Image.new("RGBA", (64, 64), (200, 100, 100, 255)).save(_content_src)
_content = skins.add_custom_skin(_content_src, "Content")

default_cfg = {"username": "TestUser", "active_skin": _content["filename"],
               "manage_skin_mod": True}
png = skins._composed_skin_png(default_cfg)
check("composed sheet passes the Worker's PNG guard", worker_is_skin_png(png),
      f"{len(png)}B")
check("composed sheet is well under the 24KB skin cap", len(png) < 24 * 1024, f"{len(png)}B")

# ---------------------------------------------------------------------------
# 2. Happy path WITH content: heartbeat, skin/face, then optional cosmetics
#
# default_cfg carries a real uploaded skin - a no-skin player must NOT
# upload anything (see section 5), so the full two-call contract needs actual
# custom content. Skin publication must finish before optional cosmetic writes.
# ---------------------------------------------------------------------------
clear_marker()
reset_calls()
ok_all()
skins._publish_skin(default_cfg)

EMPTY_COSMETICS = {slot: None for slot in
                  ("shoulder", "back", "face", "head", "waist", "hand", "trail", "aura")}
check("first publish makes three POSTs (heartbeat + upload + cosmetics)", len(_calls) == 3, len(_calls))
hb = _calls[0] if _calls else {}
up = _calls[1] if len(_calls) > 1 else {}
peer = _calls[2] if len(_calls) > 2 else {}
check("cosmetic publication is authenticated, UUID-keyed and clears old peer items",
      peer.get("url") == skins.csl.CUBEON_API_BASE + "/api/cosmetics"
      and peer.get("json") == {"uuid": stable_uuid(), **EMPTY_COSMETICS}
      and bearer_of(peer) == stable_secret())
check("heartbeat goes to the heartbeat URL", hb.get("url") == skins._HEARTBEAT_URL)
check("upload goes to the skin URL", up.get("url") == skins._UPLOAD_URL)
check("both calls pass a timeout (can't hang forever)",
      hb.get("timeout") == skins._NET_TIMEOUT and up.get("timeout") == skins._NET_TIMEOUT)

check("heartbeat body carries the in-game username", hb.get("json", {}).get("username") == "TestUser")
check("heartbeat body carries THIS machine's public_uuid", hb.get("json", {}).get("uuid") == stable_uuid())
check("heartbeat is Bearer-authorized by the private token",
      bearer_of(hb) == stable_secret())
check("the private token NEVER rides in a request body",
      "secret" not in hb.get("json", {}) and "secret_token" not in hb.get("json", {}))

upload_body = up.get("json", {})
check("upload body carries the master UUID, not the name",
      upload_body.get("uuid") == stable_uuid() and "username" not in upload_body)
check("upload is Bearer-authorized by the same private token",
      bearer_of(up) == stable_secret())
check("opaque-arm custom skin uploads as classic model", upload_body.get("model") == "default")

decoded = base64.b64decode(upload_body.get("skin", ""))
check("body skin decodes to a valid skin PNG", worker_is_skin_png(decoded))
marker = skins._load_publish_state()
check("marker hash matches the exact bytes uploaded",
      marker.get("hash") == hashlib.sha256(decoded).hexdigest())
check("marker records name, uuid, model and endpoint base",
      marker.get("username") == "TestUser" and marker.get("uuid") == stable_uuid()
      and marker.get("model") == "default"
      and marker.get("base") == skins.csl.CUBEON_API_BASE)

# ---------------------------------------------------------------------------
# 3. Write-frugality: nothing changed => zero calls; each drift costs exactly
# one targeted call
#
# This is load-bearing, not a nicety: without it, every launch would burn KV
# writes re-sending the same data, and free-tier writes are the scarce resource.
# ---------------------------------------------------------------------------
reset_calls()
ok_all()
skins._publish_skin(default_cfg)
check("unchanged identity+skin makes NO calls at all", _calls == [], len(_calls))

# A stale content hash forces ONLY an upload (identity pointer didn't move).
marker["hash"] = "deadbeef"
skins._save_publish_state(marker)
reset_calls()
ok_all()
skins._publish_skin(default_cfg)
check("a stale content hash forces exactly one upload (no heartbeat)",
      len(_calls) == 1 and _calls[0]["url"] == skins._UPLOAD_URL, len(_calls))

# A rename forces ONLY a heartbeat (same machine, same skin under the same UUID).
reset_calls()
ok_all()
skins._publish_skin({**default_cfg, "username": "RenamedUser"})
check("rename fires exactly one heartbeat (no re-upload)",
      len(_calls) == 1 and _calls[0]["url"] == skins._HEARTBEAT_URL
      and _calls[0]["json"]["username"] == "RenamedUser", len(_calls))
check("rename heartbeat still carries the SAME public_uuid",
      _calls and _calls[0]["json"]["uuid"] == stable_uuid())

# A marker left by a *different* endpoint (a future API-base move) suppresses
# nothing: all confirmed state belongs to the previous backend.
skins._save_publish_state({"username": "TestUser", "uuid": stable_uuid(),
                           "model": "default", "hash": hashlib.sha256(png).hexdigest(),
                           "base": "https://old-worker.example"})
reset_calls()
ok_all()
skins._publish_skin(default_cfg)
check("a different endpoint needs pointer, cosmetics and skin in that backend",
      len(_calls) == 3 and _calls[0]["url"] == skins._HEARTBEAT_URL
      and _calls[1]["url"] == skins._UPLOAD_URL
      and _calls[2]["url"].endswith("/api/cosmetics"), len(_calls))

# ---------------------------------------------------------------------------
# 4. Failure handling: 403 and network errors are swallowed, don't poison
#    identity state, and leave a cooldown so a persistent outage isn't
#    hammered on every sync (syncs fire per launch AND per rename).
# ---------------------------------------------------------------------------
clear_marker()
reset_calls()
_next["resp"] = _FakeResp(403, {"error": "not_yours"})
with patch.object(skins.logging.getLogger(skins.__name__), "warning") as warning:
    skins._publish_skin(default_cfg)  # must not raise
    check("heartbeat diagnostics record only the HTTP status",
          warning.call_args.args == ("skin heartbeat failed: HTTP %s", 403))
check("a 403 on the heartbeat stops everything (one attempt)", len(_calls) == 1)
_state_after_403 = skins._load_publish_state()
check("a 403 records NO identity (so a later fix retries)",
      "username" not in _state_after_403)
check("a 403 records a cooldown (no retry storm)",
      _state_after_403.get("retry_not_before", 0) > 0)
# While the cooldown is live, a fresh sync is a no-op: no POST at all.
reset_calls()
skins._publish_skin(default_cfg)
check("during cooldown no POST is made", _calls == [])

# A 403 on the upload (after a successful heartbeat) keeps the identity half.
clear_marker()
reset_calls()
_next["raise"] = False
_responses_list = [_FakeResp(200, {"status": "ok"}), _FakeResp(403, {"error": "not_yours"})]
_seq = {"n": 0}
def _sequenced_post(url, json=None, headers=None, timeout=None):
    _seq["n"] += 1
    _calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
    if _next["raise"]:
        raise _real_requests.RequestException("simulated network failure")
    return _responses_list[_seq["n"] - 1]
_orig_post = skins.requests.post
skins.requests.post = _sequenced_post
try:
    skins._publish_skin(default_cfg)  # must not raise
finally:
    skins.requests.post = _orig_post
state = skins._load_publish_state()
check("heartbeat success survives an upload failure (identity half recorded)",
      state.get("username") == "TestUser" and state.get("uuid") == stable_uuid(),
      json.dumps(state))
check("failed upload leaves no hash in the marker (retried next sync)",
      state.get("hash") is None and state.get("cosmetics") is None
      and len(_calls) == 2 and _calls[-1]["url"] == skins._UPLOAD_URL)

clear_marker()
reset_calls()
_next["raise"] = True
with patch.object(skins.logging.getLogger(skins.__name__), "warning") as warning:
    skins._publish_skin(default_cfg)  # offline: must return quietly, never raise
    check("network diagnostics record the error type without credentials",
          warning.call_args.args == ("skin heartbeat failed: %s", "RequestException"))
check("a network error is swallowed (no raise)", True)
_net_err_state = skins._load_publish_state()
check("a network error records no identity",
      "username" not in _net_err_state)
check("a network error records a cooldown", 
      _net_err_state.get("retry_not_before", 0) > 0)

# A missing username is a no-op, never a POST.
reset_calls()
_next["raise"] = False
skins._publish_skin({"username": "", "active_skin": None})
check("empty username never uploads", _calls == [])

# ---------------------------------------------------------------------------
# 5. A VANILLA player (no skin): heartbeat only, never an upload
#
# The whole point of the pointer: a default-Steve Cubeon player heartbeats on
# first launch, which creates pointer:<name> -> <uuid> - and that pointer is
# what makes serveProfile hand them the shared cape. But they must NOT upload
# a Steve sheet: that would burn KV writes re-shipping a texture everyone has,
# and make the Worker serve Steve-as-a-skin instead of a clean cape-only
# profile.
# ---------------------------------------------------------------------------
vanilla_cfg = {"username": "VanillaUser", "active_skin": None}
clear_marker()
reset_calls()
ok_all()
skins._publish_skin(dict(vanilla_cfg))
check("vanilla first launch heartbeats and publishes empty cosmetic slots", len(_calls) == 2, len(_calls))
check("that call is the heartbeat", _calls and _calls[0]["url"] == skins._HEARTBEAT_URL)
check("no POST /api/skin without custom content",
      all(c["url"] != skins._UPLOAD_URL for c in _calls))
state = skins._load_publish_state()
check("vanilla marker records identity but no content hash",
      state.get("username") == "VanillaUser" and state.get("uuid") == stable_uuid()
      and state.get("hash") is None, json.dumps(state))

reset_calls()
ok_all()
skins._publish_skin(dict(vanilla_cfg))
check("second vanilla launch costs ZERO calls (write-frugal)", _calls == [], len(_calls))

reset_calls()
ok_all()
skins._publish_skin({**vanilla_cfg, "username": "RenamedVanilla"})
check("a vanilla rename fires exactly one heartbeat",
      len(_calls) == 1 and _calls[0]["url"] == skins._HEARTBEAT_URL
      and _calls[0]["json"]["username"] == "RenamedVanilla")

# A player who ADDS a skin after being vanilla uploads it (heartbeat already
# done, so exactly one upload call).
skins._save_publish_state({"username": "LateSkin", "uuid": stable_uuid(),
                           "base": skins.csl.CUBEON_API_BASE})
hat_cfg = {"username": "LateSkin", "active_skin": "late.png", "manage_skin_mod": True}
reset_calls()
ok_all()
# active_skin set -> has_custom True; stub the compose to a tiny valid PNG
# so the test doesn't depend on the file on disk.
_orig_compose = skins.compose_skin
skins.compose_skin = lambda cfg: Image.new("RGBA", (64, 64), (1, 2, 3, 255))
try:
    skins._publish_skin(hat_cfg)
finally:
    skins.compose_skin = _orig_compose
uploads = [c for c in _calls if c["url"] == skins._UPLOAD_URL]
heartbeats = [c for c in _calls if c["url"] == skins._HEARTBEAT_URL]
check("adding content later triggers ONLY the upload (no duplicate heartbeat)",
      len(uploads) == 1 and heartbeats == [], f"hb={len(heartbeats)} up={len(uploads)}")

# ---------------------------------------------------------------------------
# 6. Slim vs classic model is read from the stored skin metadata
# ---------------------------------------------------------------------------
classic_src = os.path.join(_tmp, "classic.png")
Image.new("RGBA", (64, 64), (200, 100, 100, 255)).save(classic_src)  # opaque = classic
classic = skins.add_custom_skin(classic_src, "Classic")

slim_src = os.path.join(_tmp, "slim.png")
slim_img = Image.new("RGBA", (64, 64), (100, 100, 200, 255))
# Slim/Alex reserves pixels after the full arm cube nets, including the
# top/bottom row. Side pixels x=47 and x=39 remain opaque in real Alex skins.
for x0, y0, x1, y1 in ((54, 20, 56, 32), (50, 16, 52, 20),
                        (46, 52, 48, 64), (42, 48, 44, 52)):
    for y in range(y0, y1):
        for x in range(x0, x1):
            slim_img.putpixel((x, y), (0, 0, 0, 0))
slim_img.save(slim_src)
slim = skins.add_custom_skin(slim_src, "Slim")

check("no active skin -> classic model", skins._active_skin_is_slim(None) is False)
check("unknown filename -> classic model", skins._active_skin_is_slim("nope.png") is False)
check("opaque-arm skin reads as classic", skins._active_skin_is_slim(classic["filename"]) is False)
check("transparent-arm skin reads as slim", skins._active_skin_is_slim(slim["filename"]) is True)

# The slim flag reaches the upload body as model:"slim".
clear_marker()
reset_calls()
ok_all()
skins._publish_skin({"username": "SlimUser", "active_skin": slim["filename"],
                     "manage_skin_mod": True})
uploads = [c for c in _calls if c["url"] == skins._UPLOAD_URL]
check("slim skin uploads model:'slim'", uploads and uploads[0]["json"]["model"] == "slim")

# ---------------------------------------------------------------------------
# 6. report_skin: posts, reports outcomes honestly, refuses empty names
# ---------------------------------------------------------------------------
reset_calls()
_next["resp"] = _FakeResp(200, {"ok": True})
ok = skins.report_skin("BadActor", "inappropriate")
check("report POSTs to the report URL", _calls and _calls[0]["url"] == skins._REPORT_URL)
check("report body carries username + reason",
      _calls and _calls[0]["json"] == {"username": "BadActor", "reason": "inappropriate"})
check("report returns True on 200", ok is True)

reset_calls()
_next["resp"] = _FakeResp(200, {"ok": True})
check("report omits an empty reason",
      skins.report_skin("BadActor") is True and "reason" not in _calls[0]["json"])

reset_calls()
_next["raise"] = True
check("report returns False on a network error", skins.report_skin("BadActor") is False)

reset_calls()
_next["raise"] = False
check("report refuses an empty username without a POST",
      skins.report_skin("  ") is False and _calls == [])

# ---------------------------------------------------------------------------
# 7. Wiring: sync_local_skin_to_csl publishes iff managed AND there's something
#    to show. (Publish is stubbed here so the real daemon thread never runs -
#    section 2 already proved _publish_skin itself.)
# ---------------------------------------------------------------------------
published = []
skins._publish_skin_async = lambda cfg: published.append(dict(cfg))

skins.sync_local_skin_to_csl({"username": "Wired", "active_skin": classic["filename"],
                              "manage_skin_mod": True})
check("sync publishes when managed and a skin is set", len(published) == 1, len(published))

published.clear()
skins.sync_local_skin_to_csl({"username": "Wired", "active_skin": classic["filename"],
                              "manage_skin_mod": False})
check("sync does NOT publish when skin-mod management is off", published == [])

published.clear()
skins.sync_local_skin_to_csl({"username": "Empty", "active_skin": None,
                              "manage_skin_mod": True})
check("sync DOES publish for a vanilla player too (heartbeat -> pointer -> cape)",
      len(published) == 1, len(published))

# Skin "None" must beat a previously published Worker skin locally: CSL falls
# through to the Worker when the LocalSkin file is absent, so None writes the
# built-in Steve sheet instead of deleting ours.
_empty_local = os.path.join(skins.CSL_LOCAL_SKINS_DIR, "Empty.png")
check("Skin None writes a LocalSkin default sheet",
      os.path.isfile(_empty_local), _empty_local)
with skins.Image.open(_empty_local) as _im:
    check("the Skin None sheet is the built-in Steve model",
          _im.size == skins.default_base_skin().size, _im.size)

# Our own previous file is replaced by the default; a hand-dropped LocalSkin
# file (never recorded by this launcher) is left alone.
skins.Image.new("RGBA", (64, 64), (200, 10, 10, 255)).save(_empty_local, "PNG")
skins.sync_local_skin_to_csl({"username": "Empty", "active_skin": None,
                              "csl_synced_name": "Empty",
                              "manage_skin_mod": False})
with skins.Image.open(_empty_local) as _im:
    check("Skin None replaces the launcher's own previous LocalSkin sheet",
          _im.getpixel((8, 8))[:3] != (200, 10, 10), _im.getpixel((8, 8)))
_hand = os.path.join(skins.CSL_LOCAL_SKINS_DIR, "Hand.png")
os.makedirs(skins.CSL_LOCAL_SKINS_DIR, exist_ok=True)
skins.Image.new("RGBA", (64, 64), (10, 10, 200, 255)).save(_hand, "PNG")
skins.sync_local_skin_to_csl({"username": "Hand", "active_skin": None,
                              "manage_skin_mod": False})
with skins.Image.open(_hand) as _im:
    check("Skin None never clobbers a hand-dropped LocalSkin file",
          _im.getpixel((8, 8))[:3] == (10, 10, 200), _im.getpixel((8, 8)))

published.clear()
skins.sync_local_skin_to_csl({"username": "", "active_skin": None,
                              "manage_skin_mod": True})
check("sync never publishes without a username", published == [])

# ---------------------------------------------------------------------------
# 8. Name-contested signal: the Worker's heartbeat response carries
#    name_contested (true = a different Cubeon identity held this name
#    recently). The client persists it for the UI warning and clears it on
#    the next clean success. Also: 429 name_move_cooldown is a cooldown
#    failure (retry later), same handling as any other non-200.
# ---------------------------------------------------------------------------
skins._publish_skin_async = lambda cfg: skins._publish_skin(cfg)  # run synchronously
reset_calls()
clear_marker()
next_response(200, {"status": "ok", "name_contested": True})
skins._publish_skin(dict(default_cfg))
check("contested heartbeat records name_contested=True",
      skins._load_publish_state().get("name_contested") is True)
check("name_contested() helper surfaces it", skins.name_contested() is True)

# A clean later heartbeat clears the flag.
reset_calls()
state = skins._load_publish_state()
state["username"] = "SomeoneElse"  # force identity_changed so a heartbeat fires
skins._save_publish_state(state)
next_response(200, {"status": "ok", "name_contested": False})
skins._publish_skin(dict(default_cfg))
check("clean heartbeat clears name_contested",
      skins._load_publish_state().get("name_contested") is False)

# Missing key (old worker / non-JSON body) counts as not contested.
reset_calls()
state = skins._load_publish_state()
state["username"] = "SomeoneElseAgain"
skins._save_publish_state(state)
next_response(200, {"status": "ok"})
skins._publish_skin(dict(default_cfg))
check("absent name_contested key reads as False",
      skins._load_publish_state().get("name_contested") is False)

# name_move_cooldown 429: treated as transient failure -> cooldown recorded,
# no identity half saved, so a post-cooldown sync retries.
reset_calls()
clear_marker()
next_response(429, {"error": "name_move_cooldown"})
skins._publish_skin(dict(default_cfg))
st = skins._load_publish_state()
check("429 name_move_cooldown records a retry cooldown",
      st.get("retry_not_before") is not None)
check("429 name_move_cooldown does NOT save the identity half",
      st.get("username") != "TestUser" or st.get("uuid") != skins.stable_uuid())

# ---------------------------------------------------------------------------
# 4. The Worker's write-path guards (source pins)
#
# CI runs Python, NOT the Node worker tests, so the security properties of
# worker/cubeon-skins.js are pinned here as well as in worker/test-worker.mjs.
# Two holes were found and closed on 2026-10-17, and both are exactly the kind
# of thing a later "simplification" would undo:
#
#   1. kv_write_budget_exhausted - the FIRST-CONTACT path is unauthenticated by
#      design (trust-on-first-use: there is no account to check), and every
#      POST costs 2 KV writes against a 1k/day account-wide budget. A random
#      uuid and a random secret are both well-formed, so nothing but a throttle
#      can stop a script from emptying the budget and breaking skins for
#      everyone.
#   2. name_move_cooldown - the cooldown was keyed only to the IDENTITY, and a
#      fresh uuid is free, so an attacker could take any name at will and the
#      victim's skin vanished from every friend's view (their name resolved to
#      the attacker's uuid, which has no skin record). The cooldown is now
#      keyed to the NAME too.
# ---------------------------------------------------------------------------
import os
WORKER_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "worker", "cubeon-skins.js")
if os.path.exists(WORKER_SRC):
    with open(WORKER_SRC, encoding="utf-8") as handle:
        worker_source = handle.read()


    def before(first, second):
        """`first` appears in the Worker source strictly before `second`."""
        a, b = worker_source.find(first), worker_source.find(second)
        return a != -1 and b != -1 and a < b


    check("the write routes are throttled per IP",
          "async function throttle(request, env" in worker_source
          and "env.RATE_LIMITER" in worker_source)
    check("the throttle runs BEFORE the write handlers (else it protects nothing)",
          before("await throttle(request, env, WRITE_RATE)", 'path === "/api/heartbeat"'))
    check("...and before the /report handler, which is the cheapest to spam",
          before("await throttle(request, env, WRITE_RATE)", 'path === "/report"'))
    # Read the cap instead of pinning it. The intent is a range: it must clear an
    # honest first install (~4 POSTs) with room for a reinstall or a retry storm,
    # and stay low enough that the account's 1000 writes/day is not a one-minute
    # job for one IP (each POST costs 2 writes). Pinning the literal meant tuning
    # the Worker turned this test red for no reason.
    write_cap = int(re.search(r"max: (\d+)", worker_source).group(1))
    check("the write cap is generous for an honest first install (~4 POSTs) and still tight",
          8 <= write_cap <= 30, f"max={write_cap}")
    check("a refused throttle is a clean 429, not a 500",
          '"rate_limited"' in worker_source and "function tooMany" in worker_source)
    check("a throttling failure degrades to the fallback, never to an error",
          ".catch(() => null)" in worker_source and "fallbackAllow(fallbackRL" in worker_source)
    check("the name-displacement guard is keyed to the NAME, not just the identity",
          "namemove:${nameKey}" in worker_source and "nameMoveBlocked" in worker_source)
    check("...and it is consulted on the heartbeat's move path",
          before("await nameMoveBlocked(current, uuidLower, nameKey, env)",
                 "await putIfChanged(env, nameKey, uuidLower)"))
    check("...exempting the previous holder, so a victim reclaims instantly",
          'prevHolder === uuidLower' in worker_source)
    check("the name stamp is written on the first claim too (no free displacement window)",
          '${current === null ? "none" : current}' in worker_source)
    check("the RATE_LIMITER opt-in is documented in the Worker's own config",
          "RATE_LIMITER" in open(os.path.join(os.path.dirname(WORKER_SRC),
                                              "wrangler-skins.toml"), encoding="utf-8").read())

else:
    print("\nWorker source checks skipped (worker lives in cubeon_web)")

clear_marker()
reset_calls()
ok_all()
peer_cfg = {"username": "PeerOwner", "active_back_item": "back_void_wings",
            "active_shoulder_item": "shoulder_star_owl"}
skins._publish_skin(peer_cfg)
check("first cosmetic selection heartbeats and publishes IDs without a skin upload",
      len(_calls) == 2 and _calls[1]["json"] == {
          "uuid": stable_uuid(), **EMPTY_COSMETICS,
          "back": "back_void_wings", "shoulder": "shoulder_star_owl"})
reset_calls()
skins._publish_skin(peer_cfg)
check("unchanged peer selection makes zero requests", _calls == [])
reset_calls()
peer_cfg["active_back_item"] = None
skins._publish_skin(peer_cfg)
check("clearing a back item sends null and preserves the selected shoulder",
      len(_calls) == 1 and _calls[0]["json"] == {
          "uuid": stable_uuid(), **EMPTY_COSMETICS, "shoulder": "shoulder_star_owl"})
reset_calls()
_next["resp"] = _FakeResp(403)
peer_cfg["active_shoulder_item"] = None
skins._publish_skin(peer_cfg)
marker = skins._load_publish_state()
check("failed cosmetic publication retains the prior selection and sets a cooldown",
      marker.get("cosmetics", {}).get("shoulder") == "shoulder_star_owl"
      and marker.get("retry_not_before", 0) > 0)
reset_calls()
skins._publish_skin(peer_cfg)
check("cosmetic failure cooldown prevents repeat requests", _calls == [])
marker["retry_not_before"] = 0
skins._save_publish_state(marker)
ok_all()
skins._publish_skin(peer_cfg)
check("a later retry clears the last shared shoulder without republishing identity",
      len(_calls) == 1 and skins._load_publish_state().get("cosmetics") == EMPTY_COSMETICS)

clear_marker()
reset_calls()
_responses_list = [_FakeResp(200), _FakeResp(200), _FakeResp(403)]
_seq["n"] = 0
skins.requests.post = _sequenced_post
try:
    skins._publish_skin(default_cfg)
finally:
    skins.requests.post = _orig_post
marker = skins._load_publish_state()
check("an optional cosmetic failure preserves the already published skin and face",
      marker.get("hash") == hashlib.sha256(png).hexdigest()
      and marker.get("face_hash") is not None and marker.get("cosmetics") is None
      and marker.get("retry_not_before", 0) > 0 and _seq["n"] == 3
      and _calls[1]["url"] == skins._UPLOAD_URL
      and _calls[2]["url"].endswith("/api/cosmetics"))

# Quota/backoff behavior must survive a real marker reload, not just memory.
reset_calls()
clear_marker()
next_response(200, {"status": "ok", "fresh_identity": True})
skins._publish_skin({"username": "BrandNew", "active_skin": None})
check("a confirmed new vanilla identity needs one request and no empty cosmetic write",
      len(_calls) == 1 and skins._load_publish_state().get("cosmetics") == EMPTY_COSMETICS)
reset_calls()
clear_marker()
_responses_list = [_FakeResp(200, {"fresh_identity": True}), _FakeResp(429,
                   {"error": "kv_write_budget_exhausted"}, {"Retry-After": "7200"})]
_seq["n"] = 0
skins.requests.post = _sequenced_post
try:
    with patch.object(skins.time, "time", return_value=100000):
        skins._publish_skin(default_cfg)
finally:
    skins.requests.post = _orig_post
marker = skins._load_publish_state()
check("failed upload keeps confirmed identity/cosmetics and backs off until the UTC quota reset",
      marker.get("username") == "TestUser" and marker.get("cosmetics") is not None
      and marker.get("hash") is None and marker.get("retry_not_before", 0) >= 172800
      and _seq["n"] == 2 and _calls[-1]["url"] == skins._UPLOAD_URL)
reset_calls()
with patch.object(skins.time, "time", return_value=100001):
    skins._publish_skin(default_cfg)
check("reloaded daily-quota marker suppresses all repeat requests", _calls == [])
marker = {}
with patch.object(skins.time, "time", return_value=100000):
    skins._record_publish_failure(marker, _FakeResp(503, headers={"Retry-After": "7200"}))
check("server Retry-After is respected", marker["retry_not_before"] >= 107200)
with patch.object(skins.time, "time", return_value=200000):
    skins._record_publish_failure(marker)
check("repeated failures increase the persisted retry delay", marker["retry_not_before"] >= 201200)

# API/identity changes require the same image to be uploaded into its new namespace.
clear_marker()
ok_all()
skins._publish_skin(default_cfg)
marker = skins._load_publish_state()
marker["base"] = "https://old.example"
skins._save_publish_state(marker)
reset_calls()
skins._publish_skin(default_cfg)
check("changing API base republishes the same image, not just the pointer",
      len(_calls) == 3 and any(c["url"] == skins._UPLOAD_URL for c in _calls))

from cubeon import capes

with (
    tempfile.TemporaryDirectory() as folder,
    patch.object(capes, "CAPES_DIR", folder),
    patch.object(capes, "CAPES_META_PATH", os.path.join(folder, "capes.json")),
):
    source = os.path.join(folder, "animation.gif")
    Image.new("RGBA", (160, 256), "red").save(source, save_all=True,
        append_images=[Image.new("RGBA", (160, 256), "blue")], duration=100, loop=0)
    cape = capes.add_custom_cape(source, "Sharing fixture")["filename"]
    cfg = {"username": "CapeTester"}
    clear_marker()
    next_response(200, {"fresh_identity": True})
    skins._publish_skin(cfg)
    cfg["active_cape"] = cape
    png = capes.peer_cape_png(cape)
    digest = hashlib.sha256(png).hexdigest()
    reset_calls()
    next_response(200, {"ok": True, "id": digest})
    skins._publish_skin(cfg)
    check("cape choice publishes only the small still using the existing identity",
          len(_calls) == 1 and _calls[0]["url"].endswith("/api/cape")
          and _calls[0]["headers"]["Authorization"] == "Bearer " + stable_secret()
          and _calls[0]["json"]["uuid"] == stable_uuid())
    with Image.open(io.BytesIO(base64.b64decode(_calls[0]["json"]["cape"]))) as peer:
        check("an HD animated cape shares one visible 128×64 PNG",
              peer.format == "PNG" and peer.size == (128, 64) and peer.n_frames == 1
              and peer.getpixel((7, 9)) == (255, 0, 0, 255))
    reset_calls()
    skins._publish_skin(cfg)
    skins._publish_skin({**cfg, "active_cape": None, "hide_cubeon_cape": True})
    check("an unchanged or locally hidden cape spends no network requests", not _calls)
    next_response(200, {"ok": True, "id": None})
    skins._publish_skin({**cfg, "active_cape": None})
    check("selecting the default clears only the custom cape",
          len(_calls) == 1 and _calls[0]["json"] == {"uuid": stable_uuid(), "cape": None})
    reset_calls()
    next_response(503)
    skins._publish_skin(cfg)
    state = skins._load_publish_state()
    check("a failed cape acknowledgment leaves a durable retry marker",
          state.get("cape_publish", {}).get("pending") is True)
    reset_calls()
    next_response(200, {"ok": True, "id": None})
    with patch.object(skins.time, "time", return_value=state["retry_not_before"] + 1):
        skins._publish_skin({**cfg, "active_cape": None})
    check("default selection clears a cape whose upload acknowledgment was lost",
          len(_calls) == 1 and _calls[0]["json"]["cape"] is None)

import threading
skins._publish_skin_async = _original_publish_async
first_started = threading.Event()
release_first = threading.Event()
latest_finished = threading.Event()
sent = []
def slow_publish(snapshot):
    sent.append(snapshot["active_back_item"])
    if len(sent) == 1:
        first_started.set()
        release_first.wait(3)
    else:
        latest_finished.set()
with patch.object(skins, "_publish_skin", side_effect=slow_publish):
    skins._publish_skin_async({"active_back_item": "first"})
    check("async publishing starts without blocking the UI", first_started.wait(2))
    skins._publish_skin_async({"active_back_item": "intermediate"})
    skins._publish_skin_async({"active_back_item": "latest"})
    release_first.set()
    check("rapid clicks publish the latest choice through the same worker", latest_finished.wait(3)
          and sent == ["first", "latest"])

print(f"\n{failures} CHECK(S) FAILED" if failures else "\nALL SKIN-NET CHECKS PASSED")
sys.exit(1 if failures else 0)
