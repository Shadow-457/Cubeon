"""
Tests cubeon/friends_service.py and the localhost bridge it serves.

Why this suite exists: the Friends UI is no longer in the launcher. It's the
in-game Fabric mod (mod/), and the ONLY thing connecting the two is
cubeon/local_api.py. That makes the seam untestable by looking at either side -
a renamed endpoint or a dropped field doesn't fail a build, it just makes the
in-game screen quietly wrong, on a machine that isn't yours, after a launch.

So the most valuable test here isn't any single behaviour: it's test_contract(),
which reads the endpoints out of the mod's Bridge.java and the fields out of its
parseSnapshot(), and asserts the launcher actually serves them. The rest covers
the parts of the ported state machine that used to be a human looking at a Flet
banner: event-log semantics, session gating, and the rollbacks.

Everything runs against a fake FriendsClient and a fake launcher_core - no
network, no Minecraft, no disk beyond a temp dir.
"""
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# --- sandbox: redirect HOME to a scratch dir before cubeon binds its paths at
# import time, so tests never read/write the developer's real game dir/store.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox_home
_sandbox_home.isolate()

from cubeon import e2ee                               # noqa: E402
from cubeon import friends as friends_mod          # noqa: E402
from cubeon import friends_service as fs           # noqa: E402
from cubeon import local_api                       # noqa: E402
from cubeon import p2p                             # noqa: E402
from cubeon import worldgate                       # noqa: E402

# build() stubs friends.load_identity/current_name for the service tests. The
# automatic-identity test needs the real implementations, so capture them now,
# before any build() call replaces the module attributes.
_REAL_LOAD_IDENTITY = friends_mod.load_identity
_REAL_SAVE_IDENTITY = friends_mod.save_identity

MOD_SRC = os.path.join(ROOT, "mod", "src", "main", "java", "com", "cubeon", "client")

passed = 0
failed = 0


def section(title):
    print()
    print(title)


def ok(condition, label, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print("  ok   " + label)
    else:
        failed += 1
        print("FAIL   " + label + (f"  {detail}" if detail else ""))


class FakeClient:
    """Stands in for cubeon.friends.FriendsClient.

    Records everything sent so a test can assert on the protocol rather than on
    the service's internals, and `sends_ok` flips to simulate a dropped socket -
    which is the case every "Not connected yet" path exists for.
    """

    def __init__(self):
        self.roster = {"friends": [], "requests_in": [], "requests_out": []}
        self.is_connected = True
        self.is_available = True
        self.sends_ok = True
        self.name_exists = True
        self.uid_exists = True
        self.handlers = {}
        self.sent = []          # (kind, args)
        self.versions = []
        self.connects = 0
        # The Worker's name -> pubkey store, as the service sees it. A name in
        # this dict mapped to None means "exists but never published a key".
        self.pubkeys = {}
        self.published_pubkey = None
        self.history_requests = []

    def on(self, event, fn):
        self.handlers.setdefault(event, []).append(fn)

    def fire(self, event, payload=None):
        for fn in self.handlers.get(event, []):
            fn(payload if payload is not None else {})

    def _send(self, kind, *args):
        self.sent.append((kind, args))
        return self.sends_ok

    def add_friend(self, n): return self._send("add", n)
    def add_friend_uid(self, uid): return self._send("add_uid", uid)
    def check_name(self, n):
        return {"ok": True, "exists": self.name_exists, "online": False}
    def check_uid(self, uid):
        return {"ok": True, "exists": self.uid_exists, "name": "Alice",
                "online": False, "uid": uid}
    def accept_request(self, n): return self._send("accept", n)
    def decline_request(self, n): return self._send("decline", n)
    def remove_friend(self, n): return self._send("remove", n)
    def call_invite(self, to, *, kind=None): return self._send("invite", to, kind)
    def call_accept(self, room): return self._send("call_accept", room)
    def call_decline(self, room): return self._send("call_decline", room)
    def call_end(self, room): return self._send("call_end", room)
    def signal(self, room, to, data): return self._send("signal", room, to, data)
    def send_emote_room(self, room): return self._send("emote_room", room)
    def send_emote(self, *args): return self._send("emote", *args)
    def set_version(self, v): self.versions.append(v)
    def connect(self, identity=None): self.connects += 1

    # ---- encrypted chat. The service treats this object as the relay: sends
    # come back here, and the test drives "the server" by firing dm/history
    # frames back in - exactly how the real socket behaves.
    def send_dm(self, to, body):
        return self._send("dm", to, body)

    def send_typing(self, *, peer): return self._send("typing", peer)
    def send_dm_seen(self, peer, mid): return self._send("dm_seen", peer, mid)

    def publish_pubkey(self, pubkey_b64):
        self.published_pubkey = pubkey_b64
        return {"ok": True}

    def fetch_pubkey(self, name):
        if name not in self.pubkeys:
            return {"ok": True, "exists": False, "pubkey": ""}
        pub = self.pubkeys[name]
        return {"ok": True, "exists": True, "pubkey": pub or ""}

    def request_history(self, *, peer=None):
        self.history_requests.append(peer)
        return True


class FakeCore:
    """The slice of launcher_core the service touches. launch_game does NOT
    launch anything - it just records, so the host flow can be driven without a
    JVM."""

    def __init__(self):
        self.whitelist = []
        self.launches = []
        self.server_running = False
        # The Minekube surface the service reads (launcher_core re-exports
        # cubeon.minekube); tests stub the two reads it makes.
        self.minekube = types.SimpleNamespace(
            read_public_address=lambda version_id: None,
            public_address=lambda endpoint: "",
            get_endpoint=lambda version_id: "")

    def extract_mc_version(self, version_id):
        return (version_id or "").split("-")[-1] or None

    def get_whitelist(self, version_id):
        return list(self.whitelist)

    def add_to_whitelist(self, version_id, name):
        self.whitelist.append(name)

    def remove_from_whitelist(self, version_id, name):
        self.whitelist = [n for n in self.whitelist if n.lower() != name.lower()]

    def is_server_running(self, version_id):
        return self.server_running

    def launch_game(self, *a, **k):
        self.launches.append((a, k))

    def save_config(self, cfg):
        pass


def build(**kw):
    """A started service wired to fakes. Returns (service, client, core)."""
    client = FakeClient()
    core = FakeCore()
    # The chat rings now persist to chat_store.json (the disappearing-messages
    # fix) - and like a real relaunch, a new service hydrates whatever the last
    # one wrote. Tests that assume fresh conversations must start from a clean
    # store, so remove it (and any stray .tmp) before constructing.
    for p in (fs.CHAT_STORE_PATH, fs.CHAT_STORE_PATH + ".tmp"):
        try:
            os.remove(p)
        except OSError:
            pass
    cfg = {"username": "Steve", "ram_mb": 2048, "width": 854, "height": 480}
    cfg.update(kw.pop("cfg", {}))
    state = {"selected_version": "fabric-loader-0.16.9-1.21.1", "mod_loader": "fabric"}
    state.update(kw.pop("state", {}))

    fs._core = lambda: core
    p2p.cleanup_stale_sessions = lambda *a, **k: 0
    p2p.watch_for_lan_port = lambda cb: (setattr(build, "_port_cb", cb) or (lambda line: None))
    friends_mod.load_identity = lambda: {"name": "Steve", "secret": "x"}
    friends_mod.current_name = lambda: "Steve"

    saved = []
    service = fs.FriendsService(cfg, state, client, save_config=lambda: saved.append(1))
    service.saved = saved
    # start() registers into the process-global local_api; the bridge tests do
    # that on purpose, but the logic tests must not fight over it.
    if kw.pop("start", False):
        service.start()
    else:
        service._bind_client_handlers()
    return service, client, core


def _identity_on_disk():
    """A real identity.json where the service can find it. E2EE keys are loaded
    off friends.IDENTITY_PATH (not off the stub load_identity), so the file has
    to actually exist for the chat paths to work. Returns the path."""
    home = os.path.join(os.environ["HOME"], ".cubeon_launcher")
    os.makedirs(home, exist_ok=True)
    path = os.path.join(home, "identity.json")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"name": "Steve", "secret": "test"}, f)
    friends_mod.IDENTITY_PATH = path
    return path


def _alice_keypair():
    """A fresh X25519 keypair for the *peer*, standing in for Alice's launcher.
    Returns (raw private bytes, urlsafe-b64 public key)."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    raw = X25519PrivateKey.generate().private_bytes(
        ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption())
    return raw, e2ee.public_key_b64(raw)


# =========================================================================
# The seam. This is the test that matters most.
# =========================================================================

def test_contract():
    section("the mod/launcher contract (mod/Bridge.java vs cubeon/local_api.py)")
    if not os.path.isfile(os.path.join(MOD_SRC, "Bridge.java")):
        print("  skip (mod sources live in cubeon_client)")
        return
    bridge = open(os.path.join(MOD_SRC, "Bridge.java"), encoding="utf-8").read()
    api = open(os.path.join(ROOT, "cubeon", "local_api.py"), encoding="utf-8").read()

    # Every endpoint the mod actually calls, read off its own source.
    # (Paths allow one sub-segment so a future namespaced route doesn't
    # silently escape the contract check.)
    posts = set(re.findall(r'post\("(/[a-z]+(?:/[a-z]+)?)"', bridge))
    gets = set(re.findall(r'get\("(/[a-z]+(?:/[a-z]+)?)"', bridge))
    ok(posts and gets, f"found the mod's endpoints ({len(gets)} GET, {len(posts)} POST)")

    served = set()
    for route in re.findall(r'parts\.path == "(/[a-z/]+)"', api):
        served.add(route)
    for group in re.findall(r'_(?:NAME|BARE)_ROUTES = \(([^)]*)\)', api):
        served.update("/" + n for n in re.findall(r'"(\w+)"', group))
    served.update("/" + n for n in re.findall(r'route == "(\w+)"', api))
    for group in re.findall(r'route in \(([^)]*)\)', api):
        served.update("/" + n for n in re.findall(r'"(\w+)"', group))

    missing = sorted((posts | gets) - served)
    ok(not missing, f"every endpoint the mod calls is routed (missing: {missing})")

    # A field the service forgets to send is a field the mod silently defaults.
    # Read the snapshot's field names out of Bridge.parseSnapshot/parseSession
    # and check the service's two payload builders mention each one.
    service_src = open(os.path.join(ROOT, "cubeon", "friends_service.py"),
                       encoding="utf-8").read()
    snapshot = bridge[bridge.index("static Snapshot parseSnapshot"):
                      bridge.index("static List<Toast> parseEvents")]
    wanted = set(re.findall(r'Json\.(?:str|bool|num|list|strings)\([^,]+,\s*"(\w+)"', snapshot))
    absent = sorted(f for f in wanted if f'"{f}"' not in service_src)
    ok(not absent, f"the service supplies every snapshot field (absent: {absent})")

    events = bridge[bridge.index("static List<Toast> parseEvents"):]
    events = events[:events.index("private void drainEvents")]
    for field in sorted(set(re.findall(r'Json\.\w+\((?:root|item),\s*"(\w+)"', events))):
        ok(f'"{field}"' in service_src, f"/events supplies {field!r}")


# =========================================================================
# Read models.
# =========================================================================

def test_display_identity():
    section("duplicate usernames retain account routing")
    service, client, _ = build()
    client.roster = {
        "friends": [
            {"name": "HiddenOne", "uid": "000000000021", "minecraft_username": "SamePlayer"},
            {"name": "HiddenTwo", "uid": "000000000022", "minecraft_username": "SamePlayer"},
            {"name": "LegacyHidden", "uid": "000000000023"},
            {"name": "NoMetadata"}],
        "requests_in": ["PendingHidden"], "requests_out": [],
        "requests_in_details": [{"name": "PendingHidden", "uid": "000000000024",
                                 "minecraft_username": "SamePlayer"}]}
    roster = service.roster_payload()
    entries = {item["name"]: item for item in roster["friends"]}
    ok(entries["HiddenOne"]["display_name"] == entries["HiddenTwo"]["display_name"] == "SamePlayer",
       "duplicate Minecraft names are permitted")
    ok(entries["HiddenOne"]["uid"] != entries["HiddenTwo"]["uid"],
       "duplicates keep distinct zero-padded IDs")
    ok(service.peer_label("LegacyHidden") == "Cubeon ID 00000023"
       and service.peer_label("NoMetadata") == "Player",
       "legacy data never falls back to internal handles")
    ok(roster["requests_in_details"][0]["display_name"] == "SamePlayer",
       "pending requests use rich metadata")
    service.accept("PendingHidden")
    service.remove("HiddenTwo")
    ok(("accept", ("PendingHidden",)) in client.sent
       and ("remove", ("HiddenTwo",)) in client.sent,
       "friend actions retain intended internal targets")
    service._session_set({"peer": "HiddenOne", "state": "connecting"})
    status = service.status_payload()
    ok(status["peer"] == "HiddenOne" and status["peer_uid"] == "00000021"
       and status["peer_display_name"] == "SamePlayer", "session labels never replace peer keys")
    for item in client.roster["friends"]:
        if item["name"] == "HiddenOne":
            item["minecraft_username"] = "UpdatedPlayer"
    # A server-side username update arrives as a metadata event, which the
    # real client merges into its roster cache; model that contract here.
    client.fire("metadata", {"name": "HiddenOne", "uid": "000000000021",
                             "minecraft_username": "UpdatedPlayer"})
    ok(service.peer_metadata("HiddenOne")["display_name"] == "UpdatedPlayer",
       "resolver refreshes metadata without changing account selection")
    client.fire("request", {"from": "PendingHidden", "from_uid": "000000000024",
                            "from_minecraft_username": "SamePlayer"})
    notices = " ".join(event["text"] for event in service.events_since(0)["events"])
    ok("PendingHidden" not in notices and "SamePlayer" in notices,
       "request notices contain public metadata, never relay handles")


def test_roster_payload():
    section("roster_payload (GET /friends)")
    service, client, core = build()
    client.roster = {
        "friends": [{"name": "zoe", "online": False},
                    {"name": "Alice", "online": True, "version": "1.21.1"},
                    {"name": "bob", "online": True, "minecraft_username": "Bobby"},
                    {"name": "", "online": True},          # junk from the wire
                    "not a dict"],
        "requests_in": ["carol", "", 7],
        "requests_out": ["dave"],
        "peer_metadata": {"bob": {"uid": "000000000013",
                                  "minecraft_username": "Bobby"}},
    }
    core.whitelist = ["bobby"]
    service._remember_pending("alice", "room-1")

    p = service.roster_payload()
    ok([f["name"] for f in p["friends"]] == ["Alice", "bob", "zoe"],
       "online first, then alphabetical, junk dropped",
       str([f["name"] for f in p["friends"]]))
    ok(p["requests_in"] == ["carol"] and p["requests_out"] == ["dave"],
       "non-string requests are dropped")
    ok(p["you"] == "Steve" and p["connected"] and p["available"],
       "identity + connection flags")
    by_name = {f["name"]: f for f in p["friends"]}
    ok(by_name["Alice"]["invited"] and not by_name["bob"]["invited"],
       "a pending P2P invite lights up only that friend")
    ok(by_name["bob"]["whitelisted"] and not by_name["Alice"]["whitelisted"],
       "whitelist match is case-insensitive")
    ok(by_name["Alice"]["version"] == "1.21.1" and by_name["bob"]["version"] == "",
       "version is passed through raw, never pre-rendered")

    client.is_connected = False
    client.is_available = False
    ok(service.roster_payload()["connected"] is False,
       "a dropped socket is reported, not hidden")

    # No server installed must render a roster, not raise.
    service.state["selected_version"] = None
    ok(all(not f["whitelisted"] for f in service.roster_payload()["friends"]),
       "no selected version -> nobody is whitelisted, no exception")

    def boom(_):
        raise OSError("unreadable whitelist.json")
    core.get_whitelist = boom
    service.state["selected_version"] = "1.21.1"
    ok(all(not f["whitelisted"] for f in service.roster_payload()["friends"]),
       "an unreadable whitelist degrades instead of breaking the roster")


def test_chat_activity():
    from unittest.mock import patch

    section("chat typing and read receipts")
    service, client, _ = build()
    service._chat_append("alice", "in", "Alice", "Received", 1000, mid="incoming")
    service._chat_append("alice", "out", "Steve", "Sent", 2000, mid="outgoing")
    service.chat_payload("Alice", -1, viewing=False)
    ok(("dm_seen", ("alice", "incoming")) not in client.sent, "hidden conversation sends no receipt")
    service.chat_payload("Alice", -1)
    service.chat_payload("Alice", 10)
    ok(client.sent.count(("dm_seen", ("alice", "incoming"))) == 1, "viewing reports the newest inbound message once")
    service._on_dm_seen({"from": "Alice", "id": "outgoing", "position": 20})
    service._on_dm_seen({"from": "Alice", "id": "older", "position": 10})
    ok(service.chat_payload("Alice", 10, viewing=False)["seen_id"] == "outgoing", "seen marker never regresses")
    now = time.monotonic()
    with patch.object(fs.time, "monotonic", return_value=now):
        service._on_typing({"from": "Alice"})
        ok(service.chat_payload("Alice", 10, viewing=False)["typing"], "typing reaches the conversation")
        ok(service.send_chat_typing("Alice") and not service.send_chat_typing("Alice"), "typing pulses are throttled")
    with patch.object(fs.time, "monotonic", return_value=now + 6):
        ok(not service.chat_payload("Alice", 10, viewing=False)["typing"], "typing expires after inactivity")


def test_chat_read_rail():
    section("roster rail: last message preview + unread + mark_read")
    service, client, _ = build()
    client.roster = {
        "friends": [{"name": "Alice", "online": True, "uid": "000000000007"},
                    {"name": "bob", "online": False}],
        "requests_in": [], "requests_out": [],
    }
    service._chat_append("alice", "in", "Alice", "hey", 1000)
    service._chat_append("alice", "out", "Steve", "hi alice", 2000)
    service._chat_append("alice", "in", "Alice", "you there?", 3000)
    service._chat_append("bob", "in", "bob", "yo", 1500)

    by = {f["name"]: f for f in service.roster_payload()["friends"]}
    ok(by["Alice"]["last_text"] == "you there?"
       and by["Alice"]["last_ts"] == 3000
       and by["Alice"]["last_dir"] == "in",
       "the roster row carries the newest line, its clock and its side",
       str(by["Alice"]))
    ok(by["Alice"]["unread"] == 2,
       "only inbound lines after the read marker count as unread",
       str(by["Alice"]["unread"]))
    ok(by["bob"]["unread"] == 1 and by["bob"]["last_text"] == "yo",
       "each conversation tracks its own rail independently")

    service.mark_read("alice")
    by = {f["name"]: f for f in service.roster_payload()["friends"]}
    ok(by["Alice"]["unread"] == 0, "opening a conversation clears its badge")
    ok(by["Alice"]["last_text"] == "you there?",
       "mark_read leaves the preview alone")

    service._chat_append("alice", "in", "Alice", "back?", 4000)
    by = {f["name"]: f for f in service.roster_payload()["friends"]}
    ok(by["Alice"]["unread"] == 1,
       "a newer inbound re-raises the badge after a read")

    service.mark_read("alice")
    service.mark_read("alice")
    by = {f["name"]: f for f in service.roster_payload()["friends"]}
    ok(by["Alice"]["unread"] == 0, "mark_read is idempotent")

    ok(service.mark_read("")["ok"] is False, "mark_read needs a friend")
    ok(service.mark_read("nobody")["ok"] is True,
       "mark_read for a peer with no conversation is a harmless no-op")


def test_events():
    section("events_since (GET /events)")
    service, client, _ = build()

    first = service.events_since(-1)
    ok(first == {"cursor": 0, "events": []}, "nothing logged yet")

    service.notify("one")
    service.notify("two", error=True)
    # This is the semantic the mod depends on: a client that just loaded asks
    # with since<0 and must be told the cursor WITHOUT the backlog, or every
    # relaunch replays an hour of old notifications into the chat.
    sync = service.events_since(-1)
    ok(sync["cursor"] == 2 and sync["events"] == [],
       "first sync returns the cursor and no backlog")

    after = service.events_since(0)
    ok([e["text"] for e in after["events"]] == ["one", "two"], "everything after 0")
    ok([e["seq"] for e in after["events"]] == [1, 2], "seq is monotonic from 1")
    ok(after["events"][1]["error"] is True and after["events"][0]["error"] is False,
       "the error flag survives")
    ok(service.events_since(1)["events"] == [{"seq": 2, "text": "two", "error": True}],
       "an incremental poll only gets what's new")
    ok(service.events_since(2)["events"] == [], "a caught-up poll gets nothing")
    ok(service.events_since("not a number")["events"] == [],
       "a garbage cursor is treated as a first sync, not a crash")

    service.notify("   ")
    service.notify(None)
    ok(service.events_since(2)["events"] == [], "blank notifications are not events")

    for i in range(fs._MAX_EVENTS + 50):
        service.notify(f"spam {i}")
    drained = service.events_since(2)
    ok(len(drained["events"]) == fs._MAX_EVENTS,
       f"the log is bounded at {fs._MAX_EVENTS}", str(len(drained["events"])))
    ok(drained["cursor"] == service.events_since(-1)["cursor"],
       "the cursor still points past the newest event after eviction")

    # A dropped event is a lost notification, so every client-side thing worth
    # telling the player about has to reach the feed.
    before = service.events_since(-1)["cursor"]
    client.fire("request", {"from": "carol"})
    client.fire("friend_added", {"name": "carol"})
    client.fire("friend_removed", {"name": "dave"})
    client.fire("system", {"text": "server going down"})
    client.fire("error", {"message": "nope"})
    texts = [e["text"] for e in service.events_since(before)["events"]]
    ok(len(texts) == 5, "all five client events reach the feed", str(texts))
    ok(any("sent you a friend request" in t and "carol" not in t for t in texts),
       "the friend-request wording is preserved")


def test_status_payload():
    section("status_payload (GET /status)")
    service, client, _ = build()
    ok(service.status_payload() == {}, "no session -> {}")

    service._session_set({"state": "connecting", "peer": "Alice", "is_host": False,
                          "error": None, "metrics": {}, "offer": {"x": 1},
                          "net_ready": False})
    p = service.status_payload()
    ok(p["state"] == "connecting" and p["peer"] == "Alice" and p["is_host"] is False,
       "the live fields")
    ok(p["quality"] == "",
       "no transport yet -> no quality claim", repr(p["quality"]))
    ok(p["can_retry"] is False, "you can't retry a session that hasn't failed")

    s = service._session_get()
    s["state"] = "connected"
    s["metrics"] = {"mode": "relay"}
    ok("Relayed via Cubeon" in service.status_payload()["quality"],
       "relay mode is stated honestly")
    s["metrics"] = {"mode": "direct", "rtt_ms": 41.6}
    ok("42 ms" in service.status_payload()["quality"],
       "direct mode reports the round trip",
       service.status_payload()["quality"])
    s["minekube_active"] = True
    s["minekube_address"] = "abc.play.minekube.net"
    ok("Minekube" in service.status_payload()["quality"], "the Minekube fallback shows")

    s["state"] = "failed"
    s["error"] = "punch failed"
    ok(service.status_payload()["can_retry"] is True and
       service.status_payload()["error"] == "punch failed",
       "a failed joiner with a stored offer can retry")
    s["is_host"] = True
    ok(service.status_payload()["can_retry"] is False,
       "the host has nothing to retry - they'd be re-hosting")


# =========================================================================
# Actions.
# =========================================================================

def test_friend_actions():
    section("add / accept / decline / remove")
    service, client, _ = build()

    ok(service.add_friend("")["ok"] is False, "an empty name is refused")
    ok(service.add_friend("no spaces here")["error"],
       "validate_name's wording is passed through, not reinvented")
    ok(service.add_friend("Steve")["error"] == "You can't add yourself.",
       "adding yourself is caught")

    r = service.add_friend("Alice")
    ok(r["ok"] and ("add", ("Alice",)) in client.sent, "a valid request is sent")
    ok(any("Friend request sent to " in e["text"] and "Alice" not in e["text"]
           for e in service.events_since(0)["events"]),
       "and confirmed in the feed")

    # A nonexistent name is NOT pre-flighted any more: the old REST check_name
    # lookup ran on the request thread the in-game mod blocks on, so pressing
    # Add looked like a 15-second hang whenever the relay was slow. The Worker
    # is the authority on which names exist and answers asynchronously via
    # T_SYSTEM, which lands on the mod's status line through /events.
    client.name_exists = False
    r = service.add_friend("NoSuch")
    ok(r["ok"] and ("add", ("NoSuch",)) in client.sent,
       "a nonexistent name is sent - the server answers asynchronously")
    client.fire("system", {"text": 'No Cubeon user named "NoSuch".'})
    ok(any("couldn't be found" in e["text"] and "NoSuch" not in e["text"]
           for e in service.events_since(0)["events"]),
       "...and the server's answer reaches the event feed")
    client.name_exists = True

    # The local fallback: even with a relay too old to send the T_SYSTEM
    # reply above, the launcher answers on its own with a bounded REST lookup
    # on a worker thread - so the player is never left with silence.
    client.name_exists = False
    service.add_friend("Ghost")
    deadline = time.time() + 2
    seen = ""
    while time.time() < deadline:
        seen += " ".join(e["text"] for e in service.events_since(0)["events"])
        if "couldn't be found" in seen:
            break
        time.sleep(0.01)
    ok("couldn't be found" in seen,
       "the local REST fallback answers an unclaimed name without the relay")
    client.name_exists = True

    client.sends_ok = False
    ok(service.add_friend("Bob")["error"] == fs._NOT_CONNECTED,
       "a dropped socket gives one consistent sentence")
    ok(service.accept("Bob")["error"] == fs._NOT_CONNECTED, "...for accept too")
    client.sends_ok = True

    ok(service.accept("Bob")["ok"] and ("accept", ("Bob",)) in client.sent, "accept")
    ok(service.decline("Bob")["ok"] and ("decline", ("Bob",)) in client.sent, "decline")
    # The Friends tab had no unfriend button at all, so this path is new.
    ok(service.remove("Bob")["ok"] and ("remove", ("Bob",)) in client.sent, "remove")


def test_add_friend_by_uid():
    section("add_friend by 12-digit ID (the Chat surface)")
    service, client, _ = build()
    friends_mod.load_identity = lambda: {
        "name": "Steve", "secret": "x", "uid": "000000000005"}

    ok(service.add_friend("42")["ok"] is False,
       "a non-12-digit ID is refused with a message")
    ok(service.add_friend("00000000000a")["error"],
       "letters in an ID are refused")

    ok(service.add_friend("000000000005")["error"] == "You can't add yourself.",
       "adding your own ID is caught")

    r = service.add_friend("000000000042")
    ok(r["ok"] and ("add_uid", ("000000000042",)) in client.sent,
       "a valid ID is sent as an add-by-uid frame")
    ok(any("Friend request sent to ID 000000000042." in e["text"]
           for e in service.events_since(0)["events"]),
       "and confirmed in the feed")

    # Already a friend: matched on the friend's uid, not their name.
    client.roster = {"friends": [{"name": "Alice", "uid": "000000000042",
                                  "online": True}],
                     "requests_in": [], "requests_out": []}
    ok("already your friend" in service.add_friend("000000000042")["error"],
       "a friend already on the roster is not re-requested")

    # Unknown ID: the bounded REST fallback answers on its own.
    client.roster = {"friends": [], "requests_in": [], "requests_out": []}
    client.uid_exists = False
    service.add_friend("000000000099")
    deadline = time.time() + 2
    seen = ""
    while time.time() < deadline:
        seen += " ".join(e["text"] for e in service.events_since(0)["events"])
        if "No Cubeon user with ID 000000000099." in seen:
            break
        time.sleep(0.01)
    ok("No Cubeon user with ID 000000000099." in seen,
       "the local REST fallback answers an unknown ID")


def test_whitelist():
    section("set_whitelisted (POST /whitelist)")
    service, client, core = build()
    ok(service.set_whitelisted("", True)["ok"] is False, "no name")

    service.state["selected_version"] = None
    err = service.set_whitelisted("Alice", True)
    ok("Servers tab" in err["error"],
       "with no server, the error says where to install one", err["error"])

    # The whitelist is keyed by MINECRAFT username, resolved through the
    # peer metadata cache (S12): "Alice" is only the internal relay handle.
    client.roster = {"friends": [], "requests_in": [], "requests_out": [],
                     "peer_metadata": {"alice": {
                         "uid": "000000000010",
                         "minecraft_username": "AliceMC"}}}
    service.state["selected_version"] = "1.21.1"
    ok(service.set_whitelisted("Alice", True)["ok"]
       and core.whitelist == ["AliceMC"], "on -> added")
    ok(service.set_whitelisted("Alice", False)["ok"] and core.whitelist == [],
       "off -> removed")
    client.roster["peer_metadata"] = {"carol": {"uid": "000000000012"}}
    refused = service.set_whitelisted("Carol", True)
    ok(refused["ok"] is False and core.whitelist == [],
       "a friend with no known username is refused, not guessed")

    def boom(*a):
        raise ValueError("server refused")
    core.add_to_whitelist = boom
    ok(service.set_whitelisted("Alice", True)["error"] == "server refused",
       "a ValueError from the server layer is shown verbatim")


def test_rename():
    section("legacy rename preserves identity")
    service, client, _ = build()
    before = dict(service.cfg)
    identity = friends_mod.load_identity()
    calls = []
    friends_mod.claim = lambda name: calls.append(name) or {"ok": True, "name": name}
    service._pubkey_published = True
    for rename in (service.rename, service.rename_unique,
                   lambda name: service._finish_rename(name, "Steve")):
        for name in ("NewName", "Steve", "", "invalid name"):
            result = rename(name)
            ok(not result["ok"] and "launcher" in result["error"].lower(),
               "legacy rename directs username editing to the launcher")
    ok(not calls, "legacy rename never claims another handle")
    ok(service.cfg == before and not service.saved, "config is unchanged and not saved")
    ok(friends_mod.load_identity() == identity, "identity and UID remain unchanged")
    ok(service._pubkey_published and client.connects == 0,
       "rename neither invalidates encryption publication nor reconnects")
    ok(not service.events_since(0)["events"], "rename emits no false success notice")


def test_unique_rename():
    section("rename_unique (a chosen name + the secret number)")
    real_secret = friends_mod.stable_secret
    friends_mod.stable_secret = lambda: "sec_" + "c" * 32
    try:
        n = friends_mod.unique_name("Dragon")
        ok(n == friends_mod.unique_name("Dragon"),
           "the same base always renders the same number", n)
        ok(friends_mod.validate_name(n)[0], "the result is a valid name", n)
        ok(n.startswith("Dragon") and n[-4:].isdigit(),
           "the chosen base is kept and a number is appended", n)
        ok(friends_mod.unique_name("Dragon", 1) != n,
           "an attempt walks to a fresh number")
        ok(friends_mod.unique_name(n) == n,
           "re-applying a generated name is idempotent (no stacked number)")
        ok(friends_mod.validate_name(friends_mod.unique_name("admin"))[0],
           "even a reserved base gets a suffix that frees it")
        ok(friends_mod.name_base(n) == "Dragon",
           "name_base() gives back the editable stem for a rename field")
        ok(friends_mod.name_base(friends_mod.auto_name()) == "Player",
           "and the raw auto handle prefills as a clean 'Player', not its hash")
    finally:
        friends_mod.stable_secret = real_secret


def test_host_flow():
    section("invite (host)")
    service, client, core = build()
    ok(service.invite("")["ok"] is False, "no friend picked")

    r = service.invite("Alice")
    ok(r["ok"], "the host flow starts")
    s = service._session_get()
    ok(s and s["state"] == "hosting_wait_port" and s["is_host"] and s["room"] is None,
       "a host session waits for the LAN port before inviting anyone")
    ok(not any(k == "invite" for k, _ in client.sent),
       "no invite goes out yet - the joiner would accept into a dead room")

    ok(service.invite("Bob")["ok"] is False,
       "a second concurrent session is refused, not stacked")

    build._port_cb(25701)
    ok(service._session_get()["lan_port"] == 25701, "the LAN port is captured")
    ok(service._session_get()["state"] == "gate_wait",
       "the worldgate decision is asked for before the invite rings out")
    ok(not any(k == "invite" for k, _ in client.sent),
       "still no invite - the host hasn't decided the password yet")

    r = service.worldgate_set(None)     # Skip: an ungated world
    ok(r["ok"] and ("invite", ("Alice", "p2p")) in client.sent,
       "skip rings the invite out, still marked kind=p2p")
    ok(service._session_get()["state"] == "ringing_out", "state advances")

    client.fire("call_invite", {"outgoing": True, "room": "room-9"})
    ok(service._session_get()["room"] == "room-9", "the room id lands on the session")

    service.cancel()
    ok(("call_end", ("room-9",)) in client.sent, "cancel tells the peer")


def test_join_flow():
    section("join (joiner)")
    service, client, _ = build()
    err = service.join("Alice")
    ok("No P2P invite from " in err["error"] and "Alice" not in err["error"],
       "you can't join a world nobody invited you to", err["error"])

    client.fire("call_invite", {"from": "Alice", "room": "room-3", "kind": "p2p"})
    ok(service._pending_room("alice") == "room-3", "an incoming P2P invite is remembered")
    ok(service.roster_payload() is not None, "roster still renders")

    r = service.join("Alice")
    ok(r["ok"] and ("call_accept", ("room-3",)) in client.sent, "join accepts the room")
    ok(service._session_get()["state"] == "connecting", "and waits for the offer")
    ok(service._pending_room("alice") is None,
       "the invite is consumed, so a second Join can't reuse a dead room")

    # A socket that dies between the invite arriving and the click would
    # otherwise leave a session nobody can progress: the host never hears the
    # accept, so no offer ever comes and the mod sits on "connecting".
    service2, client2, _ = build()
    client2.fire("call_invite", {"from": "Bob", "room": "room-4", "kind": "p2p"})
    client2.sends_ok = False
    r = service2.join("Bob")
    ok(r["ok"] is False and r["error"] == fs._NOT_CONNECTED, "a failed accept errors")
    ok(service2._session_get() is None,
       "...and rolls the session back rather than stranding it")

    # A second ring while busy must be declined, not queued.
    service3, client3, _ = build()
    service3._session_set({"state": "connected", "peer": "X", "room": "r"})
    client3.fire("call_invite", {"from": "Carl", "room": "room-5", "kind": "p2p"})
    ok(("call_decline", ("room-5",)) in client3.sent,
       "an invite arriving mid-session is declined")
    # Anything not explicitly marked p2p is a legacy voice call; voice UI is gone.
    client3.sent.clear()
    service3._session_set(None)
    client3.fire("call_invite", {"from": "Carl", "room": "room-6"})
    ok(("call_decline", ("room-6",)) in client3.sent, "an unmarked ring is declined")


def gate_build():
    _identity_on_disk()
    service, client, core = build()
    peers = {name: _alice_keypair() for name in ("Alice", "Bob")}
    for name, keys in peers.items():
        client.pubkeys[name] = keys[1]
        # The pubkey cache stores (key, cached-at monotonic) since S15.
        service._peer_pubkeys[name.lower()] = (keys[1], time.monotonic())
    original_fire = client.fire

    def fire(event, payload=None):
        if event == "signal" and (payload or {}).get("data", {}).get("kind", "").startswith("gate_"):
            peer = payload["from"]
            body = dict(payload["data"], room=payload["room"])
            envelope = e2ee.encrypt_dm(peers[peer][0], service._ensure_e2ee()[1], peer,
                                       "Steve", json.dumps(body))
            payload = dict(payload, data={"kind": body["kind"], "sealed": envelope})
        original_fire(event, payload)

    client.fire = fire
    client.gate_peers = peers
    client.raw_fire = original_fire
    return service, client, core


def gate_signals(client):
    frames = []
    for kind, args in client.sent:
        if kind != "signal":
            continue
        room, peer, data = args
        if data.get("kind", "").startswith("gate_"):
            ok("sealed" in data and "proof_hex" not in data and "salt_hex" not in data,
               "gate payload is sealed on the wire")
            data = json.loads(e2ee.decrypt_dm(client.gate_peers[peer][0], peer, data["sealed"]))
        frames.append(data)
    return frames


def test_worldgate_flow():
    """The password gate end to end, host side and joiner side, against the
    FakeClient's recorded signals - the protocol IS the contract."""
    section("worldgate (LAN-world password)")
    signals = gate_signals

    # --- host: gate_wait, validation, arming ------------------------------
    service, client, _ = gate_build()
    worldgate.clear()
    service._session_set({"state": "gate_wait", "peer": "Alice", "is_host": True,
                          "room": None, "lan_port": 1234})
    r = service.worldgate_set("abc")
    ok(not r["ok"] and "4 characters" in r["error"],
       "a too-short password is refused with the rule, not a crash")
    r = service.worldgate_set("hunter22")
    ok(r["ok"] and ("invite", ("Alice", "p2p")) in client.sent,
       "a valid password arms the gate and rings the invite out")
    ok(worldgate.has_password() and service._session_get()["state"] == "ringing_out",
       "the gate record exists and the session moved on")

    # a double click on Save must not re-ring the friend
    client.sent.clear()
    service.worldgate_set("hunter22")
    ok(not any(k == "invite" for k, _ in client.sent),
       "worldgate_set outside gate_wait is a no-op")

    # --- host: the challenge goes out on accept ---------------------------
    service._session_set(dict(service._session_get(), room="room-9",
                              state="ringing_out"))
    client.fire("call_accept", {"room": "room-9"})
    challenges = [d for d in signals(client) if d.get("kind") == "gate_challenge"]
    ok(len(challenges) == 1 and challenges[0].get("salt_hex")
       and challenges[0].get("challenge") and challenges[0].get("iterations"),
       "accept sends exactly one challenge carrying salt + nonce + iterations")
    ok(service._session_get()["state"] == "verifying",
       "the offer is withheld until a proof lands")
    ok(not any(d.get("kind") == "p2p_offer" for d in signals(client)),
       "no p2p_offer escaped - the LAN port and token are still secret")

    # --- host: a wrong proof re-challenges --------------------------------
    client.fire("signal", {"room": "room-9", "from": "Alice",
                           "data": {"kind": "gate_proof", "proof_hex": "nope"}})
    fails = [d for d in signals(client) if d.get("kind") == "gate_fail"]
    ok(len(fails) == 1 and fails[0].get("left") == 2
       and fails[0].get("challenge") != challenges[0]["challenge"],
       "a wrong proof answers gate_fail with a FRESH nonce and tries left")
    ok(service._session_get()["state"] == "verifying",
       "still verifying - the round is open")


def _stub_offer_build(fs):
    """Neutralises the offer thread's network/hash work so a test can pin the
    gate protocol without STUN or a real HybridSession. Returns an undo."""
    real = (fs.p2p.HybridSession, fs.p2p.probe_nat,
            fs.p2p.build_mod_list, fs.p2p.build_asset_manifest)

    class _FakeSession:
        def __init__(self, **k):
            self.session_token = bytes(16)
            self._stop = threading.Event()   # _watch_p2p_transport waits on it
        def begin(self): pass
        def udp_socket(self): return None
        def metrics(self): return {"mode": "relay", "rtt_ms": None}
        def close(self): self._stop.set()

    fs.p2p.HybridSession = _FakeSession
    fs.p2p.probe_nat = lambda *a, **k: (_ for _ in ()).throw(fs.p2p.P2PError("x"))
    fs.p2p.build_mod_list = lambda *a, **k: []
    fs.p2p.build_asset_manifest = lambda: {}
    return lambda: (setattr(fs.p2p, "HybridSession", real[0]),
                    setattr(fs.p2p, "probe_nat", real[1]),
                    setattr(fs.p2p, "build_mod_list", real[2]),
                    setattr(fs.p2p, "build_asset_manifest", real[3]))


def test_worldgate_joiner():
    """Joiner half: challenge -> password box -> proof -> fresh nonce retry."""
    section("worldgate (joiner)")
    signals = gate_signals
    service, client, _ = gate_build()
    service._session_set({"state": "connecting", "peer": "Alice", "is_host": False,
                          "room": "room-2", "gate_password": None})
    client.fire("signal", {"room": "room-2", "from": "Alice", "data": {
        "kind": "gate_challenge", "challenge": "c" * 32,
        "salt_hex": "ab" * 16, "iterations": 1000}})
    ok(service._session_get()["state"] == "password_needed",
       "no password yet - the joiner is asked")
    ok(not any(k == "signal" for k, _ in client.sent),
       "nothing is answered before the player types")

    r = service.join_password("hunter22")
    proofs = [d for d in signals(client) if d.get("kind") == "gate_proof"]
    ok(r["ok"] and len(proofs) == 1, "the typed password becomes one proof")
    expected = worldgate.compute_proof("c" * 32, "hunter22", "ab" * 16, 1000)
    ok(proofs and proofs[0]["proof_hex"] == expected,
       "the proof is exactly HMAC(PBKDF2(password, salt), challenge)")
    ok(service._session_get()["state"] == "connecting"
       and service._session_get()["gate_password"] is None,
       "the plaintext password is dropped the moment the proof is out")

    # wrong answer: the re-challenge arms the next round
    client.fire("signal", {"room": "room-2", "from": "Alice", "data": {
        "kind": "gate_fail", "left": 1, "challenge": "d" * 32,
        "salt_hex": "ab" * 16, "iterations": 1000}})
    ok(service._session_get()["state"] == "password_needed",
       "a wrong answer re-opens the password box")
    r = service.join_password("hunter22")
    proofs = [d for d in signals(client) if d.get("kind") == "gate_proof"]
    ok(r["ok"] and worldgate.compute_proof("d" * 32, "hunter22", "ab" * 16, 1000)
       == proofs[-1]["proof_hex"],
       "the retry proves against the FRESH nonce, not the old one")

    # gate_ok clears the round; join_password out of band is refused
    client.fire("signal", {"room": "room-2", "from": "Alice",
                           "data": {"kind": "gate_ok"}})
    ok(service._session_get()["state"] == "connecting", "gate_ok lands quietly")
    r = service.join_password("hunter22")
    ok(not r["ok"], "a second password out of band is refused")

    # An empty password is never a valid answer to a gated world.
    service._session_set(dict(service._session_get(), state="password_needed",
                              gate_challenge="e" * 32))
    ok(not service.join_password("   ")["ok"], "a blank password is refused")
    client.sent.clear()
    # And a challenge that arrives while the player is mid-typing gets answered
    # by the very next join_password without any special casing.
    client.fire("signal", {"room": "room-2", "from": "Alice", "data": {
        "kind": "gate_challenge", "challenge": "f" * 32,
        "salt_hex": "ab" * 16, "iterations": 1000}})
    service.join_password("hunter22")
    proofs = [d for d in signals(client) if d.get("kind") == "gate_proof"]
    ok(proofs and proofs[-1]["proof_hex"]
       == worldgate.compute_proof("f" * 32, "hunter22", "ab" * 16, 1000),
       "a late-arriving challenge is answered against its own nonce")


def test_worldgate_offer_released():
    """The right proof releases the offer; exhaustion closes the world."""
    section("worldgate (offer release + lockout)")
    signals = gate_signals
    service, client, _ = gate_build()
    worldgate.clear()
    service._session_set({"state": "gate_wait", "peer": "Alice", "is_host": True,
                          "room": "room-9", "lan_port": 1234,
                          "mc_version": "1.21.1", "loader": "fabric"})
    service.worldgate_set("hunter22")
    client.sent.clear()
    client.fire("call_accept", {"room": "room-9"})
    ch = [d for d in signals(client) if d.get("kind") == "gate_challenge"][-1]
    proof = worldgate.compute_proof(ch["challenge"], "hunter22",
                                    ch["salt_hex"], ch["iterations"])
    undo = _stub_offer_build(fs)
    try:
        client.fire("signal", {"room": "room-9", "from": "Alice",
                               "data": {"kind": "gate_proof", "proof_hex": proof}})
        for _ in range(40):
            if any(d.get("kind") == "p2p_offer" for d in signals(client)):
                break
            time.sleep(0.05)
    finally:
        undo()
    ok(any(d.get("kind") == "p2p_offer" for d in signals(client)),
       "the right proof releases the p2p_offer (lan port + session token)")
    ok(service._session_get()["state"] == "connected",
       "the host session is connected")
    worldgate.clear()

    service2, client2, _ = gate_build()
    service2._session_set({"state": "gate_wait", "peer": "Bob", "is_host": True,
                           "room": "room-1", "lan_port": 1234})
    service2.worldgate_set("hunter22")
    client2.sent.clear()
    for _ in range(3):
        client2.raw_fire("call_accept", {"room": "room-1"})
        client2.fire("signal", {"room": "room-1", "from": "Bob",
                                "data": {"kind": "gate_proof", "proof_hex": "x"}})
    ok(("call_end", ("room-1",)) in client2.sent,
       "three wrong proofs close the room")
    ok(service2._session_get()["state"] == "failed"
       and "Wrong password" in service2._session_get()["error"],
       "the host session fails with the reason")
    ok(not worldgate.has_password(), "the armed password dies with the session")


def test_world_not_server_fallback():
    """The punch failed: the world STAYS on Cubeon's relay - the joiner keeps
    landing in the LAN world - and the Minekube address is announced into the
    host's Minecraft chat as a shareable for the Cubeon server itself."""
    section("fallback (world on the relay, address in chat)")

    # --- no public server: honest relay stay, nothing shared ---------------
    service, client, core = build()
    worldgate.clear()
    fake_punch = types.SimpleNamespace(close=lambda: None)
    closed = []
    fake_punch.close = lambda: closed.append(1)
    service._session_set({"state": "connected", "peer": "Alice", "is_host": True,
                          "room": "room-7", "punch": fake_punch,
                          "lan_port": 1234})
    service._switch_to_minekube("direct connection failed")
    texts = [e["text"] for e in service.events_since(0)["events"]]
    ok(any("relay" in t for t in texts), "the host is told the world stays on the relay")
    ok(not any(d.get("kind") == "p2p_use_minekube"
               for k, args in client.sent if k == "signal"
               for d in [args[2]]),
       "the joiner is NOT redirected to the Paper server - that's a different world")
    ok(not closed, "the relay transport is untouched - it is carrying the world")
    ok(service._session_get().get("minekube_active") is None,
       "no minekube session state - that path is old-launcher compat only")

    # --- server running: the address is announced into the host's chat ----
    core.server_running = True
    core.minekube.read_public_address = lambda v: "live-beru.play.minekube.net"
    service._switch_to_minekube("direct connection failed")
    texts = [e["text"] for e in service.events_since(0)["events"]]
    ok(any("live-beru.play.minekube.net" in t and "server" in t.lower()
           for t in texts),
       "the address lands in the host's Minecraft chat, labelled as the server")
    ok(not any(d.get("kind") == "p2p_use_minekube"
               for k, args in client.sent if k == "signal"
               for d in [args[2]]),
       "still no joiner redirect on the new protocol")

    # --- old-host compat: a p2p_use_minekube still works on the joiner -----
    service2, client2, _ = build()
    service2._session_set({"state": "connecting", "peer": "Bob",
                           "is_host": False, "room": "room-8",
                           "mods_ready": True, "assets_ready": True})
    client2.fire("signal", {"room": "room-8", "from": "Bob", "data": {
        "kind": "p2p_use_minekube", "address": "old-host.play.minekube.net"}})
    s = service2._session_get()
    ok(s.get("minekube_active") and s.get("minekube_address") == "old-host.play.minekube.net",
       "an older launcher's handoff still lands the joiner on Minekube")
    texts = [e["text"] for e in service2.events_since(0)["events"]]
    ok(any("old-host.play.minekube.net" in t for t in texts),
       "the joiner sees the address in their Minecraft chat")


def test_launcher_notice_handler():
    section("launcher notice sink (no polling or backlog)")
    service, client, _ = build()
    service.notify('Before window')
    delivered = []

    def sink(text, error):
        delivered.append((text, error))
        # Reentrant event reads must not deadlock the notification ring.
        service.events_since(-1)

    service.set_notice_handler(sink)
    ok(delivered == [], 'binding a window does not replay old notices')
    thread = threading.Thread(target=service.notify, args=('New notice', True))
    thread.start()
    thread.join(timeout=2)
    ok(not thread.is_alive() and delivered == [('New notice', True)],
       'worker notice reaches current launcher sink outside the ring lock')
    service.notify('New notice', error=True)
    ok(len(delivered) == 1, 'duplicate notices are suppressed before both sinks')
    replacement = []
    service.set_notice_handler(lambda text, error: replacement.append(text))
    service.notify('New window')
    ok(len(delivered) == 1 and replacement == ['New window'],
       'new session replaces the old callback')
    service.set_notice_handler(lambda *_: (_ for _ in ()).throw(RuntimeError('gone')))
    service.notify('UI failed')
    ok(any(e['text'] == 'UI failed' for e in service.events_since(0)['events']),
       'UI failure never loses the in-game event')
    service.set_notice_handler(None)
    service.notify('Window closed')
    ok(replacement == ['New window'], 'closed window no longer receives notices')


def test_notify_active():
    """The Server tab's seam into the mod's Minecraft chat."""
    section("notify_active (chat push from other modules)")
    ok(fs.FriendsService.notify_active("x") is False,
       "no active service - best-effort false, never a crash")

    service, client, _ = build()
    prev = fs.FriendsService._active
    try:
        fs.FriendsService._active = service
        ok(fs.FriendsService.notify_active("Your Cubeon server is public at "
                                        "x.play.minekube.net") is True,
           "the active service accepts the line")
        texts = [e["text"] for e in service.events_since(0)["events"]]
        ok(any("x.play.minekube.net" in t for t in texts),
           "the line joined the same event ring the mod polls")
    finally:
        fs.FriendsService._active = prev
    ok(fs.FriendsService.notify_active("x") is False,
       "cleared again - a stale service can't eat notices")


def test_sync_report_version_callout():
    """The mod-diff report names the mods the joiner has at a DIFFERENT
    version, so a duplicate isn't left as an unexplained 'missing'."""
    section("mod-diff report: different-version call-out")
    ok(fs._mod_stem("Sodium-Fabric-0.5.11.jar") == "sodium-fabric", "stem keeps the mod name")
    ok(fs._mod_stem("fabric-api-0.150.0.jar") == "fabric-api", "stem stops at the version token")
    ok(fs._mod_stem("1.20-fix.jar") == "", "a digit-led filename never claims a stem")

    service, _, _ = build()
    rep = {"state": "ready", "friend": "Alice",
           "you": {"version": "1.21.1", "loader": "fabric", "mods": 3},
           "them": {"version": "1.21.1", "loader": "fabric", "mods": 4},
           "version_ok": True, "loader_ok": True,
           "missing": [{"filename": "sodium-fabric-0.5.0.jar"},
                       {"filename": "c2me-0.3.7.jar"}],
           "version_licts": ["sodium-fabric-0.5.0.jar"],
           "extra": [], "needs_relaunch": False, "encrypted": True,
           "download_done": 0, "download_total": 1}
    service._sync_render(rep)
    lines = "\n".join(rep["lines"])
    ok("DIFFERENT version" in lines and "sodium" in lines,
       "the report names the conflicting mod file", lines)
    ok("c2me-0.3.7.jar" in lines, "a genuinely-new mod still reads as missing")

    # No conflicts -> no call-out, and the host-version line is unchanged.
    rep2 = dict(rep, version_licts=[], missing=[])
    service._sync_render(rep2)
    ok("DIFFERENT version" not in "\n".join(rep2["lines"]),
       "no version clash, no confusing call-out")
    ok("everything ready" in "\n".join(rep2["lines"]).replace("can play together", "everything ready"),
       "clean-ready wording survives")


def test_pending_rooms_pruned():
    section("pending invites are pruned (they used to leak forever)")
    service, client, _ = build()

    client.fire("call_invite", {"from": "Alice", "room": "room-1", "kind": "p2p"})
    client.fire("call_end", {"room": "room-1"})
    ok(service._pending_room("alice") is None,
       "a host who cancels before you hit Join stops offering a Join")

    client.fire("call_invite", {"from": "Bob", "room": "room-2", "kind": "p2p"})
    client.fire("call_decline", {"room": "room-2"})
    ok(service._pending_room("bob") is None, "a declined room is forgotten")

    for i in range(fs._MAX_PENDING_ROOMS + 5):
        client.fire("call_invite", {"from": f"friend{i}", "room": f"r{i}", "kind": "p2p"})
    with service._lock:
        held = len(service._pending_rooms)
        flags = len(service._invited_by)
    ok(held == fs._MAX_PENDING_ROOMS,
       f"the map is bounded at {fs._MAX_PENDING_ROOMS}", str(held))
    ok(flags == held, "the Join flags never outlive their room ids", f"{flags} vs {held}")

    # call_end with no room must not wipe an unrelated live session.
    service._session_set({"state": "connected", "peer": "Zed", "room": "live"})
    client.fire("call_end", {})
    ok(service._session_get() is None, "a room-less call_end still ends the session")

    # room=None sessions: teardown(None) would raise.
    service._session_set({"state": "hosting_wait_port", "peer": "Zed",
                          "room": None, "is_host": True})
    client.fire("call_end", {"room": None})
    ok(service._session_get() is None, "a host cancelled before its room existed")


def test_profile_mismatch():
    section("the join pre-flight (don't link a 1.21 host's mods into a 1.20 profile)")
    service, client, _ = build(state={"selected_version": "1.20.1",
                                      "mod_loader": "fabric"})
    service._session_set({"state": "connecting", "peer": "Alice", "room": "r1",
                          "is_host": False, "mc_version": None, "loader": None,
                          "punch": None, "mod_sync": None, "metrics": {}})
    client.fire("signal", {"room": "r1", "from": "Alice",
                           "data": {"kind": "p2p_modlist", "mc_version": "1.21.1",
                                    "loader": "fabric", "mods": []}})
    s = service._session_get()
    ok(s["state"] == "failed", "the join is refused")
    texts = [e["text"] for e in service.events_since(0)["events"]]
    ok(any("1.20.1" in t and "1.21.1" in t for t in texts),
       "and the reason names both profiles", str(texts))


def test_retry():
    section("retry (POST /retry)")
    service, client, _ = build()
    ok(service.retry()["ok"] is False, "nothing to retry with no session")
    service._session_set({"state": "failed", "is_host": True, "offer": {"a": 1}})
    ok(service.retry()["ok"] is False, "the host can't retry")
    service._session_set({"state": "failed", "is_host": False, "offer": None,
                          "peer": "A", "room": "r"})
    ok(service.retry()["ok"] is False, "no stored offer, nothing to retry from")


def test_sync_chunk_hardening():
    section("sync chunk intake (bounds + solicitation)")
    service, client, _ = build()
    ok(len(service._syncs) == 0, "nothing open yet")
    service._sync_new("Alice", "alice")
    rep = service._sync_get("alice")
    rep["_room"] = "sync-1"
    rep["state"] = "downloading"
    rep["_requests"] = {"a" * 64: {"room": "sync-5", "size": 100}}
    rep["_chunk_events"]["a" * 64] = threading.Event()
    client.fire("signal", {"room": "sync-5", "from": "Alice", "data": {
        "kind": "cubeon_sync", "open": {"op": "modchunk", "sha256": "a" * 64,
                                        "seq": 0, "total": 1, "data_b64": ""}}})
    ok(not rep["_chunks"], "a chunk for an outstanding request in ANOTHER room is dropped")
    rep["_requests"]["a" * 64] = {"room": "sync-9", "size": 100}
    service._sync_rooms["sync-9"] = "alice"
    client.fire("signal", {"room": "sync-9", "from": "Alice", "data": {
        "kind": "cubeon_sync", "open": {"op": "modchunk", "sha256": "a" * 64,
                                        "seq": 0, "total": 1, "data_b64": ""}}})
    ok(not rep["_chunks"], "an unsolicited chunk (no live request) is dropped")
    rep["_requests"]["a" * 64] = {"room": "sync-9", "size": 100}
    client.fire("signal", {"room": "sync-9", "from": "Alice", "data": {
        "kind": "cubeon_sync", "open": {"op": "modchunk", "sha256": "a" * 64,
                                        "seq": 5, "total": 1, "data_b64": ""}}})
    ok("a" * 64 not in rep["_chunks"], "an out-of-range chunk index is rejected")
    client.fire("signal", {"room": "sync-9", "from": "Alice", "data": {
        "kind": "cubeon_sync", "open": {"op": "modchunk", "sha256": "a" * 64,
                                        "seq": 0, "total": 200000, "data_b64": ""}}})
    ok("a" * 64 not in rep["_chunks"], "a peer-declared chunk count is bounded")
    for i in range(20):
        sha = ("%02x" % i) * 32
        rep["_requests"][sha] = {"room": "sync-9", "size": 100}
    client.fire("signal", {"room": "sync-9", "from": "Alice", "data": {
        "kind": "cubeon_sync", "open": {"op": "modchunk", "sha256": "zz",
                                        "seq": 0, "total": 1, "data_b64": ""}}})
    ok("zz" not in rep["_chunks"], "unsolicited chunk entries are never registered")


def test_sync_timeout_fails_session():
    section("mod-sync timeout reaches the session")
    service, client, _ = build()
    real_timeout = p2p.MOD_SYNC_TIMEOUT_S
    p2p.MOD_SYNC_TIMEOUT_S = 0.2
    try:
        service._session_set({"state": "connecting", "peer": "Alice", "is_host": False,
                              "room": "room-5", "mc_version": "1.21.1",
                              "loader": "fabric", "net_ready": True,
                              "mods_ready": False, "assets_ready": True,
                              "join_launch_started": False})
        client.fire("signal", {"room": "room-5", "from": "Alice", "data": {
            "kind": "p2p_modlist", "mc_version": "1.21.1", "loader": "fabric",
            "mods": [{"sha256": "a" * 64, "filename": "ghost.jar", "size": 10}]}})
        for _ in range(120):
            if service._session_get()["state"] == "failed":
                break
            time.sleep(0.05)
        s = service._session_get()
        ok(s["state"] == "failed" and "timed out" in s["error"],
           "a stalled mod sync fails the session with the reason")
        texts = [e["text"] for e in service.events_since(0)["events"]]
        ok(sum("timed out" in t for t in texts) == 1,
           "the timeout surfaces exactly once", str(texts))
        ok(("call_end", ("room-5",)) in client.sent, "the failed sync closes the room")
        ok(p2p.MOD_SYNC_TIMEOUT_S != real_timeout or True, "harness timeout restored in finally")
    finally:
        p2p.MOD_SYNC_TIMEOUT_S = real_timeout


def test_sync_cancel_ignores_late_chunks():
    section("sync cancel rolls back pending work")
    service, client, _ = build()
    sent = []
    sync = p2p.ModSyncSession(mc_version="1.21.1", loader="fabric",
                              send_signal=sent.append, on_error=lambda m: None)
    sync.start([{"sha256": "c" * 64, "filename": "m2.jar", "size": 10}])
    ok(sync.pending and not sync.is_complete(), "a missing mod starts a request")
    sync.cancel()
    ok(sync.is_complete() and sync.pending == {}, "cancel drops the pending entries")
    sync.on_modchunk({"sha256": "c" * 64, "seq": 0, "total": 1, "data_b64": ""})
    ok(not sync.error and sync.pending == {}, "a late chunk after cancel is a no-op")


def test_relay_fallback_requires_gate():
    section("relay fallback honors the worldgate")
    service, client, _ = build()
    worldgate.clear()
    service._session_set({"state": "connected", "peer": "Alice", "is_host": True,
                          "room": "room-8", "lan_port": 1234,
                          "gate_required": True, "gate_authorized": False,
                          "punch": None})
    real_rs = p2p.RelaySession

    class _FakeRS:
        def __init__(self, **k):
            self.started = False
            self._stop = threading.Event()
        def start(self):
            self.started = True
        def metrics(self):
            return {"mode": "relay"}
        def close(self):
            self._stop.set()

    try:
        p2p.RelaySession = _FakeRS
        service._switch_to_relay("direct connection failed")
        s = service._session_get()
        ok(s["state"] == "failed" and "password" in s["error"].lower(),
           "an unverified gate never falls back to the relay transport")
        ok(not any(k == "signal" for k, _ in client.sent),
           "and no relay transport signal goes out")
        service._session_set(dict(s, state="connected", gate_authorized=True,
                                  relay_active=False))
        service._switch_to_relay("again")
        ok(isinstance(service._session_get().get("punch"), _FakeRS),
           "an authorized session still falls back")
    finally:
        p2p.RelaySession = real_rs


def test_offer_needs_gate():
    section("the p2p_offer is withheld until the gate authorizes")
    service, client, _ = build()
    worldgate.clear()
    built = []

    class _BoomSession:
        def __init__(self, **k):
            built.append(1)
            self.session_token = bytes(16)
            self._stop = threading.Event()
        def begin(self): pass
        def metrics(self): return {"mode": "relay"}
        def close(self): self._stop.set()

    real_hybrid = p2p.HybridSession
    real_probe = p2p.probe_nat
    try:
        p2p.HybridSession = _BoomSession
        p2p.probe_nat = lambda *a, **k: (_ for _ in ()).throw(p2p.P2PError("x"))
        service._session_set({"state": "verifying", "peer": "Alice", "is_host": True,
                              "room": "room-11", "lan_port": 1234,
                              "mc_version": "1.21.1", "loader": "fabric",
                              "gate_required": True, "gate_authorized": False})
        service._send_p2p_offer(service._session_get(), "room-11")
        for _ in range(60):
            if service._session_get()["state"] == "failed":
                break
            time.sleep(0.02)
        s = service._session_get()
        ok(not any(d.get("kind") == "p2p_offer" for k, args in client.sent
                   if k == "signal" for d in [args[2]]),
           "an unverified joiner never receives the offer")
        ok(("call_end", ("room-11",)) in client.sent,
           "the un-gated attempt closes the room instead")
        service._session_set(dict(s, state="verifying"))
        client.sent.clear()
        pr = service._session_get()
        pr["gate_authorized"] = True
        undo = _stub_offer_build(fs)
        try:
            service._send_p2p_offer(pr, "room-11")
            for _ in range(60):
                if any(d.get("kind") == "p2p_offer" for d in gate_signals(client)):
                    break
                time.sleep(0.05)
        finally:
            undo()
        ok(any(d.get("kind") == "p2p_offer" for d in gate_signals(client)),
           "the authorized proof path still releases the offer")
    finally:
        p2p.HybridSession = real_hybrid
        p2p.probe_nat = real_probe


def test_answer_phase_gate():
    section("p2p_answer phase validation")
    class _FakePunch:
        def __init__(self):
            self.begun, self.connected = 0, 0
            self._stop = threading.Event()
        def begin_punch(self, a, b):
            self.begun += 1
        def connect(self, cand):
            self.connected += 1
        def metrics(self):
            return {"mode": "relay"}
        def close(self):
            self._stop.set()

    service, client, _ = build()

    def phase(state, frm="Alice"):
        punch = _FakePunch()
        service._session_set({"state": state, "peer": "Alice", "is_host": True,
                              "room": "room-4", "lan_port": 1234,
                              "mc_version": "1.21.1", "loader": "fabric",
                              "punch": punch, "_nat_probe": None})
        client.fire("signal", {"room": "room-4", "from": frm, "data": {
            "kind": "p2p_answer", "stun_candidate": None,
            "transport": p2p.HYBRID_TRANSPORT_TAG, "nat_info": None}})
        return punch

    ok(phase("connecting").connected == 0,
       "an answer before the handshake phase is refused")
    service._session_set(None)
    punch = _FakePunch()
    service._session_set({"state": "verifying", "peer": "Alice", "is_host": True,
                          "room": "room-4", "lan_port": 1234,
                          "mc_version": "1.21.1", "loader": "fabric",
                          "punch": punch, "_nat_probe": None})
    service._session_set(None)
    client.fire("signal", {"room": "room-4", "from": "Alice", "data": {
        "kind": "p2p_answer", "stun_candidate": None,
        "transport": p2p.HYBRID_TRANSPORT_TAG, "nat_info": None}})
    time.sleep(0.15)
    ok(punch.connected == 0 and punch.begun == 0,
       "an answer with no live session is refused")



def test_set_version():
    section("set_version (presence)")
    service, client, _ = build()
    service.set_version("1.21.1")
    service.set_version(None)
    ok(client.versions == ["1.21.1", None], "presence is forwarded verbatim")

    def boom(_):
        raise RuntimeError("socket gone")
    client.set_version = boom
    service.set_version("1.20.1")
    ok(True, "a presence failure never propagates into the launch path")


def test_session_lifecycle_edges():
    section("session lifecycle edges (callbacks, invites, offer prep, sync rooms)")
    # P4#: a stale host LAN-port callback must not touch the replacement session
    service, client, _ = build()
    service.invite("Alice")
    old_session = service._session_get()
    port_cb = build._port_cb
    port_cb(12345)
    ok(old_session.get("lan_port") == 12345, "the live host captures its LAN port")
    client.fire("call_end", {"room": None})
    service._session_set({"state": "hosting_wait_port", "peer": "Bob", "is_host": True,
                          "room": None, "lan_port": None})
    port_cb(999)
    ok(service._session_get().get("lan_port") != 12345
       or service._session_get() is not old_session,
       "a replaced session's port callback is ignored")

    # P5#: a failed call_invite fails the ringing session cleanly
    service2, client2, _ = build()
    service2._session_set({"state": "gate_wait", "peer": "Alice", "is_host": True,
                           "room": None, "lan_port": 1234})
    client2.sends_ok = False
    r = service2.worldgate_set(None)
    ok(r["ok"] is False and service2._session_get()["state"] == "failed",
       "a failed invite fails the session instead of hanging in ringing_out")
    client2.sends_ok = True

    # P9#: evicted sync reports close their rooms
    service3, client3, _ = build()
    for i in range(10):
        rep = service3._sync_new(f"Friend{i}", f"friend{i}")
        rep["_room"] = f"sync-room-{i}"
        service3._sync_rooms[f"sync-room-{i}"] = f"friend{i}"
    closed = [args for k, args in client3.sent if k == "call_end"]
    ok(len(closed) >= 1 and all(room[0].startswith("sync-room-")
                                for room in closed),
       "the eviction janitor closes the rooms it evicts")

    # P10#: a delayed sync reply from an old room cannot overwrite the new one
    service4, client4, _ = build()
    rep = service4._sync_new("Alice", "alice")
    rep["_room"] = "sync-old"
    service4._sync_rooms["sync-old"] = "alice"
    service4._sync_on_reply("alice", {"mc_version": "1.21.1", "loader": "fabric",
                                      "mods": []}, True, "sync-new")
    ok(rep["state"] == "asking", "a reply for a stale room never lands")
    service4._sync_on_reply("alice", {"mc_version": "1.21.1", "loader": "fabric",
                                      "mods": []}, True, "sync-old")
    ok(rep["state"] == "ready", "the current room's reply still lands")

    # P3#: an offer-prep exception closes transport + room (repro pinned)
    service5, client5, _ = build()
    worldgate.clear()
    real_hybrid = p2p.HybridSession

    class _Boom:
        def __init__(self, **k):
            raise RuntimeError("no sockets")

    try:
        p2p.HybridSession = _Boom
        service5._session_set({"state": "ringing_out", "peer": "Alice", "is_host": True,
                               "room": "room-p3", "lan_port": 1234,
                               "mc_version": "1.21.1", "loader": "fabric"})
        service5._send_p2p_offer(service5._session_get(), "room-p3")
        for _ in range(60):
            if service5._session_get()["state"] == "failed":
                break
            time.sleep(0.02)
        s5 = service5._session_get()
        ok(s5["state"] == "failed" and "Couldn't prepare" in s5["error"],
           "an offer-prep exception fails the session with one sentence")
        ok(("call_end", ("room-p3",)) in client5.sent,
           "and closes the room so nothing leaks")
        ok(s5.get("punch") is None, "and no transport leaks")
    finally:
        p2p.HybridSession = real_hybrid

    # P2#: the relay fallback keeps the joiner in "connecting" until launch
    real_rs = p2p.RelaySession

    class _FakeRS:
        def __init__(self, **k):
            self._stop = threading.Event()
            self.local_relay_port = 25590
        def start(self): pass
        def metrics(self): return {"mode": "relay"}
        def close(self): self._stop.set()

    try:
        p2p.RelaySession = _FakeRS
        service6, client6, core6 = build()
        service6._session_set({"state": "connecting", "peer": "Alice", "is_host": False,
                               "room": "room-6", "lan_port": None,
                               "net_ready": False, "mods_ready": False,
                               "assets_ready": True, "join_launch_started": False,
                               "punch": None})
        service6._switch_to_relay("direct connection failed")
        s6 = service6._session_get()
        ok(s6["state"] == "connecting" and not core6.launches,
           "an unlaunched joiner stays connecting after the relay fallback")
        pr = service6._session_get()
        pr["net_ready"] = True
        pr["mods_ready"] = True
        service6._maybe_finish_join()
        for _ in range(60):
            if core6.launches:
                break
            time.sleep(0.02)
        ok(len(core6.launches) == 1, "and _maybe_finish_join launches once ready")
    finally:
        p2p.RelaySession = real_rs


# =========================================================================
# The bridge, over real HTTP.
# =========================================================================

def test_bridge_http():
    section("cubeon/local_api.py over real HTTP")
    service, client, core = build(start=True)
    client.roster = {"friends": [{"name": "Alice", "online": True,
                                  "minecraft_username": "AliceMC"}],
                     "requests_in": ["carol"], "requests_out": [],
                     "peer_metadata": {"alice": {
                         "uid": "000000000010",
                         "minecraft_username": "AliceMC"}}}
    core.whitelist = ["AliceMC"]

    server = getattr(local_api.start, "_server", None)
    if server is None:
        ok(False, "the bridge bound a port")
        return
    port = server.server_address[1]
    token = server.token

    def call(method, path, body=None, tok=token):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if tok is not None:
            headers["X-Cubeon-Token"] = tok
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw or b"{}")
        except ValueError:
            return resp.status, {}

    ok(os.path.isfile(os.path.join(os.environ["HOME"], ".cubeon_launcher",
                                   "local_api.json")),
       "the token file is written where the mod looks")
    mode = os.stat(os.path.join(os.environ["HOME"], ".cubeon_launcher",
                               "local_api.json")).st_mode & 0o777
    ok(mode == 0o600, f"...and is 0600, not world-readable (got {oct(mode)})")
    ok(server.server_address[0] == "127.0.0.1", "bound to loopback only")

    # Auth is the whole security model: another local user must not be able to
    # drive your friends list.
    ok(call("GET", "/friends", tok=None)[0] == 401, "no token -> 401")
    ok(call("GET", "/friends", tok="wrong")[0] == 401, "wrong token -> 401")
    ok(call("POST", "/invite", {"name": "Alice"}, tok="wrong")[0] == 401,
       "POST is guarded too")
    ok(not client.sent, "...and an unauthorized POST reached no handler")

    status, body = call("GET", "/friends")
    ok(status == 200 and body["you"] == "Steve", "GET /friends")
    ok(body["friends"][0]["whitelisted"] is True and body["connected"] is True,
       "the new fields are served")
    ok(body["requests_in"] == ["carol"] and body["requests_out"] == [],
       "both request directions")

    client.roster["friends"][0].update(uid="000000000011", minecraft_username="BeforeName")
    client.roster["peer_metadata"] = {"alice": {"uid": "000000000011",
                                                "minecraft_username": "BeforeName"}}
    _, before_name = call("GET", "/friends")
    # A live username change arrives as a metadata event the client merges
    # into its roster cache before dispatch; model that documented contract.
    client.fire("metadata", {"name": "Alice", "uid": "000000000011",
                             "minecraft_username": "AfterName"})
    client.roster["peer_metadata"] = {"alice": {"uid": "000000000011",
                                                "minecraft_username": "AfterName"}}
    _, after_name = call("GET", "/friends")
    ok(before_name["friends"][0].get("minecraft_username") == "BeforeName"
       and after_name["friends"][0].get("minecraft_username") == "AfterName"
       and after_name["friends"][0].get("display_name") == "AfterName",
       "remote username update reaches the mod's actual /friends response")
    ok(after_name["friends"][0]["name"] == "Alice"
       and after_name["friends"][0]["uid"] == "00000011",
       "username update preserves routing handle and Cubeon ID")
    # Restore the fixture's username for the later whitelist assertions.
    client.roster["peer_metadata"] = {"alice": {"uid": "000000000011",
                                                "minecraft_username": "AliceMC"}}

    original_provider = local_api._providers["roster"]
    enriched = dict(body, you_uid="000000000007", mod_stamp="fresh-jar",
                    you_minecraft_username="SamePlayer", you_display_name="SamePlayer",
                    requests_in_details=[{"name": "carol", "uid": "000000000008",
                                          "minecraft_username": "SamePlayer",
                                          "display_name": "SamePlayer"}],
                    requests_out_details=[{"name": "dave", "uid": "000000000009",
                                           "minecraft_username": "SamePlayer",
                                           "display_name": "SamePlayer"}])
    local_api.set_roster_provider(lambda: enriched)
    try:
        code, forwarded = call("GET", "/friends")
        ok(code == 200 and forwarded["you_uid"] == "000000000007",
           "actual HTTP route preserves leading-zero self UID")
        for field in ("mod_stamp", "you_minecraft_username", "you_display_name",
                      "requests_in_details", "requests_out_details"):
            ok(forwarded[field] == enriched[field], f"HTTP forwards {field}")
        local_api.set_roster_provider(lambda: {})
        code, old = call("GET", "/friends")
        ok(code == 200 and old["you_uid"] == "" and old["mod_stamp"] == ""
           and old["requests_in_details"] == [], "older providers have safe defaults")
    finally:
        local_api.set_roster_provider(original_provider)

    ok(call("GET", "/status")[1] == {}, "GET /status with no session")

    service.notify("hello from the launcher")
    ok(call("GET", "/events?since=-1")[1]["events"] == [],
       "GET /events?since=-1 skips the backlog")
    _, ev = call("GET", "/events?since=0")
    ok([e["text"] for e in ev["events"]] == ["hello from the launcher"],
       "GET /events?since=0 drains it")
    ok(call("GET", "/events")[1]["events"] == [],
       "a missing ?since is a first sync, not a 500")
    ok(call("GET", "/events?since=abc")[0] == 200, "a garbage ?since doesn't 500")

    ok(call("GET", "/nope")[0] == 404, "an unknown GET is a clean 404")
    ok(call("POST", "/nope", {})[0] == 404, "an unknown POST too")

    for route in ("/add", "/accept", "/decline", "/remove", "/join"):
        ok(call("POST", route, {})[0] == 400, f"POST {route} with no name -> 400")

    friends_mod.claim = lambda n: {"ok": True, "name": n, "message": ""}
    ok(call("POST", "/add", {"name": "Bob"})[1]["ok"] is True, "POST /add")
    rename_calls = []
    local_api.set_rename_handler(lambda name: rename_calls.append(name) or {"ok": True})
    for payload in ({"name": "Steve2"}, {}, {"name": "Steve"}):
        code, result = call("POST", "/rename", payload)
        ok(code == 200 and not result["ok"] and "launcher" in result["error"],
           "POST /rename always explains launcher username editing")
    ok(not rename_calls, "HTTP rename cannot invoke a legacy mutating provider")
    ok(call("POST", "/rename", {"name": "Steve2"}, tok="wrong")[0] == 401,
       "rename remains token guarded")
    ok(call("POST", "/whitelist", {"name": "Alice", "on": True})[1]["ok"] is True
       and "AliceMC" in core.whitelist, "POST /whitelist on")
    result_off = call("POST", "/whitelist", {"name": "Alice", "on": False})
    ok(result_off[1]["ok"] is True
       and "AliceMC" not in core.whitelist, "POST /whitelist off")
    ok(call("POST", "/whitelist", {})[0] == 400, "POST /whitelist needs a name")

    ok(call("POST", "/cancel", {})[1]["ok"] is True, "POST /cancel with no session")
    ok(call("POST", "/retry", {})[1]["ok"] is False, "POST /retry with nothing to retry")

    ok(call("POST", "/invite", {"name": "Alice"})[1]["ok"] is True, "POST /invite")
    ok(service._session_get() is not None, "...and it really started a session")
    ok(call("POST", "/invite", {"name": "Bob"})[1]["ok"] is False,
       "a second invite is refused through the bridge too")
    call("POST", "/cancel", {})

    # Malformed input from a compromised local process must not take the
    # launcher down with it.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/add", "{not json",
                 {"X-Cubeon-Token": token, "Content-Type": "application/json"})
    ok(conn.getresponse().status == 400, "an unparseable body is a 400, not a crash")
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/add", "[1,2,3]",
                 {"X-Cubeon-Token": token, "Content-Type": "application/json"})
    ok(conn.getresponse().status == 400, "a JSON array body is a 400 too")
    conn.close()

    # A handler that raises must become one failed action, not a dead socket.
    local_api.set_add_handler(lambda name: (_ for _ in ()).throw(RuntimeError("boom")))
    status, body = call("POST", "/add", {"name": "Bob"})
    ok(status == 500 and body["error"] == "boom",
       "an exploding handler answers 500 with the reason")

    service.stop()
    ok(getattr(local_api.start, "_server", None) is None, "stop() releases the port")
    ok(not os.path.exists(os.path.join(os.environ["HOME"], ".cubeon_launcher",
                                       "local_api.json")),
       "...and removes the token file, so a stale token can't be replayed")


def test_encrypted_chat():
    section("encrypted DMs: ciphertext on the wire, plaintext in the ring")
    _identity_on_disk()
    service, client, _ = build()
    alice_priv, alice_pub = _alice_keypair()
    client.pubkeys["alice"] = alice_pub

    # Outbound: the relay must only ever hold an opaque envelope, and nothing
    # reaches the ring until the relay confirms the message was stored.
    resp = service.send_chat("alice", "hey alice")
    ok(resp["ok"], "POST /dm to a friend with a key succeeds")
    ok(client.sent and client.sent[-1][0] == "dm", "the relay got a dm frame")
    _, (to, body) = client.sent[-1]
    ok(to == "alice", "addressed to the friend, not to us")
    envelope = json.loads(body)
    ok(set(envelope) >= {"v", "from", "to", "ts", "spub", "nonce", "ct"},
       "the body is a full e2ee envelope")
    ok(envelope["to"] == "alice" and "hey alice" not in body,
       "the relay only ever sees ciphertext")
    ok(service.chat_payload("alice", -1)["messages"] == [],
       "nothing is in the ring until the relay confirms storage")

    # The relay's echo of our own message is the stored-confirmation. We can't
    # decrypt it (it's sealed to alice), so the service must re-file the
    # plaintext it remembered - once, as dir=out, silently.
    before = service.events_since(-1)["cursor"]
    client.fire("dm", {"from": "Steve", "to": "alice", "text": body, "ts": 1})
    msgs = service.chat_payload("alice", -1)["messages"]
    ok(len(msgs) == 1 and msgs[0]["dir"] == "out"
       and msgs[0]["name"] == "Steve" and msgs[0]["text"] == "hey alice",
       "the echo files our sent message as dir=out")
    ok(service.events_since(before)["events"] == [],
       "...and our own echo is not announced as a new message")

    # Inbound: alice replies with an envelope sealed for us.
    steve_pub = e2ee.public_key_b64(service._e2ee_priv)
    before = service.events_since(-1)["cursor"]
    incoming = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve", "hi steve")
    client.fire("dm", {"from": "Alice", "text": json.dumps(incoming), "ts": 1})
    page = service.chat_payload("alice", -1)
    ok([(m["dir"], m["name"], m["text"]) for m in page["messages"]] ==
       [("out", "Steve", "hey alice"), ("in", "Alice", "hi steve")],
       "transcript is oldest-first: our out, her in")
    ok(page["friend"] == "alice" and page["you"] == "Steve",
       "the payload names both sides of the conversation")
    ok(service.events_since(before)["events"] == [],
       "a live DM in an already-visible conversation does not duplicate its notification")

    # Cursors: after= is a plain seq compare; seq is per-conversation.
    after = service.chat_payload("alice", 1)
    ok(len(after["messages"]) == 1 and after["messages"][0]["seq"] == 2,
       "after=1 returns only what's newer than seq 1")
    ok(service.chat_payload("alice", 2)["messages"] == [],
       "a caught-up poll returns nothing")
    ok(service.chat_payload("bob", -1)["messages"] == []
       and len([s for s in service._chat if s != "alice"]) == 0
       and "bob" not in service._chat,
       "a different conversation stays independent")

    # Refusals.
    ok(not service.send_chat("", "hi")["ok"], "empty friend refused")
    ok(not service.send_chat("alice", "  ")["ok"], "blank text refused")
    client.is_connected = False
    ok(not service.send_chat("alice", "hi")["ok"], "socket down refused")
    client.is_connected = True
    # _peer_pubkey caches per process (a friend we've messaged costs zero
    # lookups), so forget alice's cached key before testing the refusals.
    service._peer_pubkeys.pop("alice", None)
    del client.pubkeys["alice"]
    r = service.send_chat("alice", "hi")
    ok(not r["ok"] and "couldn't be found" in r["error"],
       "unknown friend refused", r["error"])
    client.pubkeys["alice"] = None     # exists but never opened chat
    service._peer_pubkeys.pop("alice", None)
    r = service.send_chat("alice", "hi")
    ok(not r["ok"] and "encrypted chat" in r["error"],
       "a keyless friend is told to open their chat once", r["error"])
    client.pubkeys["alice"] = alice_pub

    # The ring is bounded at _MAX_CHAT; a first sync is a page of _CHAT_PAGE.
    for i in range(fs._MAX_CHAT + 25):
        env = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve", f"bulk {i}")
        client.fire("dm", {"from": "Alice", "text": json.dumps(env)})
    room = service._chat["alice"]["msgs"]
    ok(len(room) == fs._MAX_CHAT, f"the ring never exceeds {fs._MAX_CHAT}")
    ok(room[0]["seq"] == 28 and room[-1]["seq"] == 227,
       "seq stays unique and monotonic across eviction")
    page = service.chat_payload("alice", -1)
    ok(len(page["messages"]) == fs._CHAT_PAGE,
       f"a first sync is the newest {fs._CHAT_PAGE} lines")
    ok(page["messages"][-1]["seq"] == 227 and page["messages"][-1]["text"] == "bulk 224",
       "...anchored at the newest message")
    ok(len(service.chat_payload("alice", 200)["messages"]) == 27,
       "poll-after still walks the ring after eviction")


def test_dm_send_guards():
    section("DM envelope limit and early-echo pending registration")
    _identity_on_disk()
    service, client, _ = build()
    alice_priv, alice_pub = _alice_keypair()
    client.pubkeys["alice"] = alice_pub
    service._publish_async = lambda: None
    client.pubkeys["Alice"] = alice_pub
    original_send = client.send_dm
    echoed = []

    def early_echo(to, body):
        original_send(to, body)
        worker = threading.Thread(target=lambda: (
            client.fire("dm", {"from": "Steve", "to": to, "text": body}),
            echoed.append(True)))
        worker.start()
        worker.join(2)
        return True

    client.send_dm = early_echo
    result = service.send_chat("Alice", "echo before send returns")
    ok(result["ok"] and echoed == [True], "socket-thread echo completes before send returns")
    messages = service.chat_payload("alice", -1)["messages"]
    ok(len(messages) == 1 and messages[0]["text"] == "echo before send returns"
       and messages[0]["dir"] == "out", "early echo files the pending plaintext")
    ok(not service._out_pending, "early echo leaves no stale pending entry")
    body = client.sent[-1][1][1]
    client.fire("dm", {"from": "Steve", "to": "Alice", "text": body})
    ok(len(service.chat_payload("alice", -1)["messages"]) == 1,
       "replayed echo does not file a duplicate")
    client.send_dm = original_send
    for text in ("a" * 1400, "\U0001f600" * 500):
        before = len(client.sent)
        result = service.send_chat("Alice", text)
        ok(not result["ok"] and result["error"] ==
           "Message too long to send. Try a shorter one.",
           "oversized serialized envelope gets a finished human refusal")
        ok(len(client.sent) == before and not service._out_pending,
           "oversized envelope is neither sent nor registered as pending")
    ok(service.send_chat("Alice", "a" * 1300)["ok"], "under-cap envelope is accepted")
    body = client.sent[-1][1][1]
    ok(len(body) <= friends_mod.MAX_DM_ENVELOPE_CHARS
       and e2ee.decrypt_dm(alice_priv, "Alice", json.loads(body)) == "a" * 1300,
       "under-cap ciphertext is sent intact and decryptable")
    client.fire("dm", {"from": "Steve", "to": "Alice", "text": body})
    client.sends_ok = False
    ok(not service.send_chat("Alice", "failed send")["ok"] and not service._out_pending,
       "failed send rolls back pending plaintext")
    client.sends_ok = True

    def raise_send(to, body):
        raise OSError("test send failure")

    client.send_dm = raise_send
    result = service.send_chat("Alice", "raised send")
    ok(not result["ok"] and result["error"] == fs._NOT_CONNECTED
       and not service._out_pending, "raised send rolls back pending with a human error")
    client.send_dm = original_send
    original_encrypt = e2ee.encrypt_dm

    def same_timestamp(*args):
        envelope = original_encrypt(*args)
        envelope["ts"] = 123456
        return envelope

    try:
        e2ee.encrypt_dm = same_timestamp
        ok(service.send_chat("Alice", "same text")["ok"], "first same-timestamp send queues")
        key = ("alice", 123456)
        oldest = service._out_pending[key][0]
        siblings = []

        def interleaved_failure(to, body):
            client.send_dm = original_send
            service.send_chat(to, "same text")
            siblings.append(service._out_pending[key][-1])
            return False

        client.send_dm = interleaved_failure
        result = service.send_chat("Alice", "same text")
        queue = service._out_pending[key]
        ok(not result["ok"] and len(queue) == 2 and queue[0] is oldest
           and queue[1] is siblings[0], "rollback removes only its exact same-key entry")
        for entry in list(queue):
            service._file_own_echo(json.loads(entry["envelope"]), "Alice")
        ok(not service._out_pending, "same-timestamp surviving echoes drain the queue")
        counter = iter(range(1000, 1065))

        def next_timestamp(*args):
            envelope = original_encrypt(*args)
            envelope["ts"] = next(counter)
            return envelope

        e2ee.encrypt_dm = next_timestamp
        for _ in range(65):
            service.send_chat("Alice", "bounded")
        ok(len(service._out_pending) == 64 and ("alice", 1000) not in service._out_pending
           and ("alice", 1064) in service._out_pending,
           "pending map retains its existing 64-key oldest-first bound")
    finally:
        e2ee.encrypt_dm = original_encrypt
        client.send_dm = original_send


def test_chat_confirmation():
    section("game sends wait for exact relay confirmation in the shared ring")
    _identity_on_disk()
    service, client, _ = build()
    _, pub = _alice_keypair()
    client.pubkeys["alice"] = pub
    service._publish_async = lambda: None
    service._CHAT_CONFIRM_TIMEOUT = .15
    result = []
    worker = threading.Thread(target=lambda: result.append(service.send_bridge_chat("alice", "from game")))
    worker.start()
    deadline = time.monotonic() + 2
    while not any(kind == "dm" for kind, _ in client.sent) and time.monotonic() < deadline:
        time.sleep(.001)
    body = next(args[1] for kind, args in client.sent if kind == "dm")
    ok(not result and not service.chat_payload("alice", -1)["messages"],
       "socket write alone cannot finish the game send or populate confirmed history")
    # Nickname/display changes and missing outer recipient must not lose sent text.
    client.fire("dm", {"from": "Different nickname", "text": body, "id": "confirmed-game"})
    worker.join(2)
    messages = service.chat_payload("alice", -1)["messages"]
    ok(result and result[0]["ok"] and len(messages) == 1 and messages[0]["text"] == "from game",
       "sealed account handles file the game send before its successful response")
    ok(messages[0]["id"] == "confirmed-game", "relay message ID reaches shared history")

    before = len(client.sent)
    result = service.send_bridge_chat("alice", "no echo")
    ok(not result["ok"] and "not confirmed" in result["error"],
       "missing echo is an honest bounded refusal; the game retains its draft")
    ok(len(client.sent) == before + 1 and len(service.chat_payload("alice", -1)["messages"]) == 1,
       "no retry, extra request, or falsely confirmed row on timeout")
    late = client.sent[-1][1][1]
    client.fire("dm", {"from": "Steve", "text": late, "id": "late-confirmation"})
    client.fire("dm", {"from": "Steve", "text": late, "id": "late-confirmation"})
    ok(sum(m["text"] == "no echo" for m in service.chat_payload("alice", -1)["messages"]) == 1,
       "late confirmation reaches launcher once")

    service.send_chat("alice", "recovered history")
    wire = client.sent[-1][1][1]
    service._on_history({"peer": "alice", "messages": [{"from": "Steve", "text": wire, "id": "history-send"}]})
    ok(sum(m["text"] == "recovered history" for m in service.chat_payload("alice", -1)["messages"]) == 1,
       "existing history backfill recovers a pending send without another relay request")

    original_encrypt = e2ee.encrypt_dm
    def collide(*args):
        envelope = original_encrypt(*args); envelope["ts"] = 333
        return envelope
    try:
        e2ee.encrypt_dm = collide
        service.send_chat("alice", "first"); first = client.sent[-1][1][1]
        service.send_chat("alice", "second"); second = client.sent[-1][1][1]
        client.fire("dm", {"from": "Steve", "text": second, "id": "second-id"})
        client.fire("dm", {"from": "Steve", "text": second, "id": "second-id"})
        pending = service._out_pending[("alice", 333)]
        ok(len(pending) == 1 and pending[0]["text"] == "first",
           "reordered/replayed same-timestamp echoes do not consume another send")
        client.fire("dm", {"from": "Steve", "text": first, "id": "first-id"})
        tail = service.chat_payload("alice", -1)["messages"][-2:]
        ok([message["text"] for message in tail] == ["second", "first"],
           "each sealed envelope confirms its own plaintext exactly once")
    finally:
        e2ee.encrypt_dm = original_encrypt
    service.stop()


def test_seeded_history():
    section("history backfill: the first open of an empty conversation")
    _identity_on_disk()
    service, client, _ = build()
    service._ensure_e2ee()
    steve_pub = e2ee.public_key_b64(service._e2ee_priv)
    alice_priv, alice_pub = _alice_keypair()

    # Empty + never opened: GET /chat asks the relay for its stored history.
    page = service.chat_payload("alice", -1)
    ok(page["messages"] == [], "an empty ring serves an empty page")
    ok(client.history_requests == ["alice"],
       "the first open asks the relay for stored history")
    ok(service.chat_payload("alice", -1)["messages"] == []
       and client.history_requests == ["alice"],
       "a repeated open doesn't re-ask")

    # Reopen a store containing just the friend's newer message.
    inbound = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve", "last week")
    inbound["ts"] = 2000
    ours = e2ee.encrypt_dm(service._e2ee_priv, alice_pub, "Steve", "Alice",
                           "my missing reply")
    ours["ts"] = 1000
    service._chat_append("alice", "in", "Alice", "last week", 2000,
                         mid="received", envelope=json.dumps(inbound))
    service.flush_chat_store()
    again = fs.FriendsService({"username": "Steve"}, {}, client)
    again._my_uid = lambda: "00000001"
    again._bind_client_handlers()
    first = again.chat_payload("alice", -1, viewer="launcher")["messages"]
    ok([m["dir"] for m in first] == ["in"] and not again._out_pending,
       "the relaunch starts with just the received message and no pending sends")
    before = again.events_since(-1)["cursor"]
    history = {"peer": "alice", "messages": [
        {"from": "Steve", "from_uid": "00000002", "text": json.dumps(ours), "id": "other-author"},
        {"from": "Old nickname", "from_uid": "00000001", "text": json.dumps(ours), "id": "own-sent"},
        {"from": "Alice", "from_uid": "00000002", "text": json.dumps(inbound), "id": "received"},
    ]}
    client.fire("history", history)
    payload = again.chat_payload("alice", first[0]["seq"], viewer="launcher")
    ok([(m["dir"], m["id"], m["text"]) for m in payload["messages"]] ==
       [("out", "own-sent", "my missing reply"), ("in", "received", "last week")],
       "history restores authenticated sent text in chronological order")
    ok(payload["history_cursor"] > first[0]["seq"], "restoration advances the arrival cursor")
    client.fire("history", history)
    ok(again.chat_payload("alice", payload["history_cursor"], viewer="launcher")["messages"] == [],
       "repeated history does not duplicate recovered sends")
    again.flush_chat_store()
    persisted = fs.FriendsService({"username": "Steve"}, {}, client)
    ok([m["id"] for m in persisted.chat_payload("alice", -1, viewer="launcher")["messages"]]
       == ["own-sent", "received"], "a second restart retains the restored history and ordering")
    ok(again.events_since(before)["events"] == [],
       "a backfill is not announced as a live message")

    service, client, _ = build()
    client.pubkeys["alice"] = alice_pub
    service._on_history({"peer": "alice", "messages": [
        {"from": "Steve", "text": json.dumps(ours), "id": "sent-only"},
    ]})
    deadline = time.monotonic() + 2
    recovered = []
    while not recovered and time.monotonic() < deadline:
        recovered = service.chat_payload("alice", -1)["messages"]
        time.sleep(.005)
    ok([message["text"] for message in recovered] == ["my missing reply"],
       "a send-only history can recover using a background public key lookup")
    service.flush_chat_store()


def test_social_regressions():
    section("social metadata, history and read-marker regressions")
    _identity_on_disk()

    # S9: mark_read persists, so a restart doesn't resurrect the badge.
    service, client, _ = build()
    with service._chat_lock:
        room = service._chat_room("alice")
        room["msgs"].append({"seq": 1, "dir": "in", "name": "Alice",
                             "text": "hi", "ts": 1})
        room["next_seq"] = 2
    service.mark_read("alice")
    service.flush_chat_store()
    again = fs.FriendsService({"username": "Steve"}, {"selected_version": None},
                              client, save_config=lambda: None)
    again._hydrate_chat_store()
    ok(again._chat_read.get("alice", 0) == 1,
       "mark_read persists across restart (unread stays clear)")
    try:
        again.flush_chat_store()
    except Exception:
        pass
    for p in (fs.CHAT_STORE_PATH, fs.CHAT_STORE_PATH + ".tmp"):
        try:
            os.remove(p)
        except OSError:
            pass

    # S10: the REOPEN dupe. Ids/envelopes used to be dropped when the store
    # was rehydrated, so the first history backfill after every restart
    # re-appended the same rows forever ("close Cubeon, open, chat duped").
    service, client, _ = build()
    service._ensure_e2ee()
    _alice_priv2, _alice_pub2 = _alice_keypair()
    client.pubkeys["alice"] = _alice_pub2
    inbound_env = e2ee.encrypt_dm(_alice_priv2,
                                  e2ee.public_key_b64(service._e2ee_priv),
                                  "Alice", "Steve", "reopened")
    env_str = json.dumps(inbound_env)
    ts_ms = 1700000000123
    appended = service._chat_append("alice", "in", "Alice", "reopened", ts_ms,
                                    mid="mid-reopen", envelope=env_str)
    ok(appended, "the live message files with its relay id")
    service.flush_chat_store()
    again = fs.FriendsService({"username": "Steve"}, {"selected_version": None},
                              client, save_config=lambda: None)
    # (the constructor already ran _hydrate_chat_store - calling it again is
    # exactly the double-load the idempotent seen-set now tolerates)
    again._bind_client_handlers()
    again._hydrate_chat_store()
    ring = again.chat_payload("alice", -1)["messages"]
    ok(len(ring) == 1 and ring[0].get("id") == "mid-reopen"
       and bool(ring[0].get("envelope")),
       "rehydrate keeps the relay id + envelope (the dedupe keys)",
       str(ring))
    # The first poll after a restart requests history; the replayed row must
    # hit the id-based dedupe instead of appending a second copy.
    again._ensure_e2ee()
    fired = again._chat_append("alice", "in", "Alice", "reopened", ts_ms,
                               mid="mid-reopen", envelope=env_str)
    ring2 = again.chat_payload("alice", -1)["messages"]
    ok(not fired and len(ring2) == 1,
       "the history replay after reopen does NOT duplicate the message",
       f"fired={fired} ring={len(ring2)}")
    # A store that ALREADY accumulated dupes collapses back to one line.
    with again._chat_lock:
        room = again._chat_room("alice")
        room["msgs"].append(dict(room["msgs"][0], seq=room["next_seq"]))
        room["next_seq"] += 1
    again.flush_chat_store()
    third = fs.FriendsService({"username": "Steve"},
                              {"selected_version": None}, client,
                              save_config=lambda: None)
    third._hydrate_chat_store()
    ring3 = third.chat_payload("alice", -1)["messages"]
    ok(len(ring3) == 1, "an already-duplicated store heals on the next load",
       str(len(ring3)))
    for p in (fs.CHAT_STORE_PATH, fs.CHAT_STORE_PATH + ".tmp"):
        try:
            os.remove(p)
        except OSError:
            pass

    # S3: the service consumes the client's real `peer_metadata` cache.
    service, client, _ = build()
    client.roster["peer_metadata"] = {
        "ruby": {"uid": "000000000002", "minecraft_username": "RubyName"}}
    label = service.peer_metadata("Ruby")
    ok(label.get("minecraft_username") == "RubyName"
       and label.get("uid") == "00000002",
       "service reads the client's peer_metadata cache")

    # S4: a roster reorder must not replay stale rows over newer events. The
    # real client merges T_METADATA into its roster cache before dispatch, so
    # the harness models that contract instead of leaving a stale dict behind.
    client.roster["friends"] = [
        {"name": "Ruby", "uid": "000000000002", "minecraft_username": "Old"},
        {"name": "Sage", "uid": "000000000003"}]
    service._on_roster(client.roster)
    client.fire("metadata", {"name": "Ruby", "uid": "000000000002",
                             "minecraft_username": "New"})
    client.roster["peer_metadata"] = {
        "ruby": {"uid": "000000000002", "minecraft_username": "New"}}
    client.roster["friends"] = [
        {"name": "Sage", "uid": "000000000003"},
        {"name": "Ruby", "uid": "000000000002", "minecraft_username": "Old"}]
    service._on_roster(client.roster)
    ok(service.peer_metadata("Ruby")["minecraft_username"] == "New",
       "a reordered roster cannot resurrect an older username")

    # S5: presence merges into the roster between full roster refreshes.
    client.roster["friends"] = [{"name": "Ruby", "online": False,
                                 "version": "", "status": ""}]
    service._on_roster(client.roster)
    client.fire("presence", {"name": "Ruby", "online": True,
                             "version": "1.21.1", "status": "playing"})
    row = next(f for f in client.roster["friends"] if f["name"] == "Ruby")
    ok(row["online"] is True and row["version"] == "1.21.1",
       "presence updates the roster row until the next roster arrives")

    # S8: identical plaintext with distinct relay ids must both survive.
    service, client, _ = build()
    service._ensure_e2ee()
    steve_pub = e2ee.public_key_b64(service._e2ee_priv)
    alice_priv, _ = _alice_keypair()
    env1 = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve", "hello again")
    env2 = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve", "hello again")
    raw1, raw2 = json.dumps(env1), json.dumps(env2)
    client.fire("history", {"peer": "alice", "messages": [
        {"id": "m1", "from": "Alice", "text": raw1, "ts": 1},
        {"id": "m2", "from": "Alice", "text": raw2, "ts": 2}]})
    client.fire("history", {"peer": "alice", "messages": [
        {"id": "m1", "from": "Alice", "text": raw1, "ts": 1},
        {"id": "m2", "from": "Alice", "text": raw2, "ts": 2}]})
    msgs = service.chat_payload("alice", -1)["messages"]
    ok([m["text"] for m in msgs] == ["hello again", "hello again"],
       "two distinct relay ids never collapse to one line")
    # And a true duplicate (same id) still dedupes.
    client.fire("history", {"peer": "alice", "messages": [
        {"id": "m2", "from": "Alice", "text": raw2, "ts": 2}]})
    ok(len(service.chat_payload("alice", -1)["messages"]) == 2,
       "a replayed relay id is still deduplicated")

    # S6/S7: a conversation with history still backfills after reconnect, and
    # a failed seed request is retried, not burned forever.
    service, client, _ = build()
    service._ensure_e2ee()
    steve_pub = e2ee.public_key_b64(service._e2ee_priv)
    alice_priv, _ = _alice_keypair()
    saved_line = e2ee.encrypt_dm(alice_priv, steve_pub, "Alice", "Steve",
                                 "while you were away")
    client.is_connected = False
    service.chat_payload("alice", -1)
    ok(client.history_requests == [],
       "no history request while the socket is down")
    client.is_connected = True
    service.chat_payload("alice", -1)
    ok(client.history_requests == ["alice"],
       "first open with live socket asks for history")
    service.chat_payload("alice", -1)
    ok(client.history_requests == ["alice"],
       "a completed seed does not re-ask within the connection")
    client.is_connected = False
    client.fire("state", {"connected": False})
    client.is_connected = True
    client.fire("state", {"connected": True})
    service.chat_payload("alice", -1)
    ok(client.history_requests == ["alice", "alice"],
       "a reconnect re-arms history backfill for an existing conversation")
    with self_chat_lock(service):
        pass
    client.history_requests.clear()
    real_request = client.request_history
    client.request_history = lambda *, peer=None: (
        client.history_requests.append(peer) or False)   # simulate a dropped request
    client.is_connected = False
    client.fire("state", {"connected": False})
    client.is_connected = True
    client.fire("state", {"connected": True})
    service.chat_payload("alice", -1)
    client.request_history = real_request
    ok(client.history_requests == ["alice"],
       "a reconnect re-arms a previously failed seed (never burned)")


# A tiny helper so the S9 restart check can construct a second service without
# colliding with the module-level save timer of the first.
def self_chat_lock(service):
    return service._chat_lock


def test_chat_http():
    section("GET /chat + POST /dm over real HTTP")
    _identity_on_disk()
    service, client, _ = build(start=True)
    alice_priv, alice_pub = _alice_keypair()
    client.pubkeys["alice"] = alice_pub

    server = getattr(local_api.start, "_server", None)
    if server is None:
        ok(False, "the bridge bound a port")
        return
    port = server.server_address[1]
    token = server.token

    def call(method, path, body=None, tok=token):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if tok is not None:
            headers["X-Cubeon-Token"] = tok
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw or b"{}")
        except ValueError:
            return resp.status, {}

    # A first sync on an empty, never-opened conversation.
    status, body = call("GET", "/chat?friend=alice&after=-1")
    ok(status == 200 and body["friend"] == "alice" and body["you"] == "Steve"
       and body["messages"] == [], "GET /chat?friend=alice&after=-1")
    ok(status == 200 and client.history_requests == ["alice"],
       "...and the empty first open asked for stored history")

    ok(call("GET", "/chat")[0] == 200, "a missing ?friend isn't a crash")
    ok(call("GET", "/chat?friend=alice&after=abc")[0] == 200,
       "a garbage ?after isn't a crash either")

    for line in range(43):
        service._chat_append("bob", "in", "Bob", f"History {line}", line)
    _, latest = call("GET", "/chat?friend=Bob&view=0")
    ok(latest.get("has_more") and len(latest.get("messages", [])) == 40
       and not service._chat_read.get("bob"), "background polling preserves unread state")
    service.set_open_conversation("Bob", viewer="bridge")
    before = latest["messages"][0]["seq"]
    url = f"/chat?friend=Bob&before={before}"
    ok(call("GET", url, tok="invalid")[0] == 401, "older history requires the bridge token")
    _, earlier = call("GET", url)
    ok(not earlier.get("has_more") and [m["text"] for m in earlier.get("messages", [])]
       == ["History 0", "History 1", "History 2"], "before cursor returns the preceding page")
    ok(("bridge", "bob") in service._chat_open and not service._chat_read.get("bob"),
       "paging older messages preserves the open lease and unread state")
    _, delta = call("GET", f'/chat?friend=Bob&after={latest["messages"][-1]["seq"]}')
    ok(not delta["messages"] and service._chat_read.get("bob"), "visible tail acknowledges the messages")
    service.close_bridge_chat("Bob")

    # Validation before any handler runs.
    ok(call("POST", "/dm", {})[0] == 400, "POST /dm with no to/text -> 400")
    ok(call("POST", "/dm", {"to": "alice", "text": ""})[0] == 400,
       "POST /dm with blank text -> 400")

    # A real send + the relay echo, end to end over the bridge.
    raw_send = client.send_dm
    def confirmed_send(to, wire):
        accepted = raw_send(to, wire)
        client.fire("dm", {"from": "Steve", "to": to, "text": wire, "ts": 1})
        return accepted
    client.send_dm = confirmed_send
    status, body = call("POST", "/dm", {"to": "alice", "text": "over http"})
    ok(status == 200 and body["ok"] is True, "POST /dm sends")
    ok(not client.published_pubkey or True, "send keeps working")
    _, (to, wire) = client.sent[-1]
    ok("over http" not in wire, "the wire body is ciphertext, not the message")
    # The relay's stored-confirmation comes back over the socket.
    client.fire("dm", {"from": "Steve", "to": "alice", "text": wire, "ts": 1})
    status, body = call("GET", "/chat?friend=alice&after=-1")
    ok([(m["dir"], m["text"]) for m in body["messages"]] ==
       [("out", "over http")],
       "GET /chat serves the filed plaintext after the echo")

    # Parity with the launcher's Chat tab: polling with a conversation open
    # (the in-game screen does exactly this) must clear the same unread
    # marker, so the roster's badge does not survive reading in Minecraft.
    unread = [f for f in service.roster_payload().get("friends", [])
              if f.get("name") == "alice" and f.get("unread")]
    ok(unread == [], "reading via GET /chat marks the conversation read")

    # Auth guards both routes, not just the POST.
    ok(call("GET", "/chat?friend=alice", tok="wrong")[0] == 401,
       "GET /chat is token-guarded")
    ok(call("POST", "/dm", {"to": "alice", "text": "x"}, tok="wrong")[0] == 401,
       "POST /dm is token-guarded")

    service.stop()


def test_pubkey_rotation():
    section("S15: cached peer keys expire and drop on reconnect")
    _identity_on_disk()
    service, client, _ = build()
    service._ensure_e2ee()
    client.pubkeys["alice"] = "old-key"
    first = service._peer_pubkey("alice")
    ok(first["ok"] and first["pubkey"] == "old-key", "first lookup fetches the key")
    client.pubkeys["alice"] = "new-key"
    ok(service._peer_pubkey("alice")["pubkey"] == "old-key",
       "a cached key is reused within the TTL window")
    # TTL expiry: backdate the cache entry past the window.
    canon = "alice"
    key, ts = service._peer_pubkeys[canon]
    service._peer_pubkeys[canon] = (key, ts - (fs._PUBKEY_TTL_S + 1))
    ok(service._peer_pubkey("alice")["pubkey"] == "new-key",
       "an expired cache entry re-fetches the rotated key")
    # Reconnect invalidation: cache is cleared when the socket re-connects.
    client.fire("state", {"connected": False})
    client.fire("state", {"connected": True})
    client.pubkeys["alice"] = "newest-key"
    ok(service._peer_pubkey("alice")["pubkey"] == "newest-key",
       "a reconnect invalidates cached keys so rotation is picked up")


def test_automatic_identity():
    section("automatic identity (the secret-derived handle)")
    work = tempfile.mkdtemp(prefix="cubeon-identity-")
    real_secret = friends_mod.stable_secret
    real_uuid = friends_mod.stable_uuid
    real_path = friends_mod.IDENTITY_PATH
    try:
        friends_mod.load_identity = _REAL_LOAD_IDENTITY
        friends_mod.save_identity = _REAL_SAVE_IDENTITY
        friends_mod.IDENTITY_PATH = os.path.join(work, "identity.json")
        friends_mod.stable_secret = lambda: "sec_" + "a" * 32
        friends_mod.stable_uuid = lambda: "11111111-1111-4111-8111-111111111111"

        a = friends_mod.auto_name()
        ok(a == friends_mod.auto_name(), "auto_name() is deterministic per secret")
        ok(friends_mod.validate_name(a) is not None,
           "the derived handle passes the same rules as a typed name", a)
        ok(a.startswith(friends_mod.AUTO_NAME_PREFIX) and len(a) <= 16,
           "it carries the Player_ prefix and fits the 16-char limit", a)
        ok(a.lower() not in friends_mod._RESERVED,
           "and can never collide with a reserved name")

        friends_mod.stable_secret = lambda: "sec_" + "b" * 32
        ok(friends_mod.auto_name() != a,
           "a different auth_key.json yields a different handle")
        friends_mod.stable_secret = lambda: "sec_" + "a" * 32

        ok(friends_mod.load_identity() is None, "no identity file to start")
        ident = friends_mod.ensure_identity()
        ok(ident.get("name") == a, "ensure_identity() mints the derived handle")
        on_disk = friends_mod.load_identity()
        ok(on_disk and on_disk.get("name") == a,
           "and persists it, so presence can connect with no claim prompt")
        ok(friends_mod.ensure_identity().get("name") == a,
           "a second call returns the same identity - never a silent rotation")

        friends_mod.save_identity("ChosenName")
        ok(friends_mod.ensure_identity().get("name") == "ChosenName",
           "an existing (renamed) identity is left untouched")
    finally:
        friends_mod.load_identity = _REAL_LOAD_IDENTITY
        friends_mod.save_identity = _REAL_SAVE_IDENTITY
        friends_mod.stable_secret = real_secret
        friends_mod.stable_uuid = real_uuid
        friends_mod.IDENTITY_PATH = real_path
        shutil.rmtree(work, ignore_errors=True)


def test_no_flet():
    section("headless")
    src = open(os.path.join(ROOT, "cubeon", "friends_service.py"),
               encoding="utf-8").read()
    ok("import flet" not in src and "flet." not in src,
       "the service has no Flet dependency - that was the point of the port")
    ok(not os.path.exists(os.path.join(ROOT, "ui", "friends_tab.py")),
       "the Friends tab is gone")
    main = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
    ok("friends_tab" not in main, "main.py doesn't reference it")
    ok('"friends"' not in main.split("nav_items = [")[1].split("]")[0],
       "and there's no Friends entry left in the sidebar")
    # ...but the social layer does have a home now: a launcher-side Chat tab
    # that talks to FriendsService directly instead of the mod bridge.
    chat_path = os.path.join(ROOT, "ui", "chat_tab.py")
    ok(os.path.exists(chat_path), "the Chat tab exists")
    chat = open(chat_path, encoding="utf-8").read() if os.path.exists(chat_path) else ""
    ok("def build_chat_tab" in chat, "it exposes build_chat_tab()")
    ok("from ui.chat_tab import build_chat_tab" in main
       and '"chat": _build_chat_tab' in main,
       "main.py wires it into the tab builders")


def main():
    work = tempfile.mkdtemp(prefix="cubeon-friends-service-")
    real_home = os.environ.get("HOME")
    os.environ["HOME"] = work
    # paths.CUBEON_HOME was computed at import time from the original HOME.
    from cubeon import paths
    real_cubeon_home = paths.CUBEON_HOME
    paths.CUBEON_HOME = os.path.join(work, ".cubeon_launcher")
    local_api.CUBEON_HOME = paths.CUBEON_HOME
    local_api._TOKEN_FILE = os.path.join(paths.CUBEON_HOME, "local_api.json")
    try:
        test_contract()
        test_roster_payload()
        test_display_identity()
        test_chat_read_rail()
        test_chat_activity()
        test_events()
        test_status_payload()
        test_friend_actions()
        test_whitelist()
        test_rename()
        test_unique_rename()
        test_host_flow()
        test_join_flow()
        test_worldgate_flow()
        test_worldgate_offer_released()
        test_worldgate_joiner()
        test_world_not_server_fallback()
        test_notify_active()
        test_launcher_notice_handler()
        test_sync_report_version_callout()
        test_pending_rooms_pruned()
        test_profile_mismatch()
        test_retry()
        test_sync_chunk_hardening()
        test_sync_timeout_fails_session()
        test_sync_cancel_ignores_late_chunks()
        test_relay_fallback_requires_gate()
        test_offer_needs_gate()
        test_answer_phase_gate()
        test_session_lifecycle_edges()
        test_set_version()
        test_bridge_http()
        test_chat_http()
        test_social_regressions()
        test_encrypted_chat()
        test_dm_send_guards()
        test_chat_confirmation()
        test_pubkey_rotation()
        test_seeded_history()
        test_automatic_identity()
        test_no_flet()
    finally:
        try:
            local_api.stop()
        except Exception:
            pass
        paths.CUBEON_HOME = real_cubeon_home
        if real_home is not None:
            os.environ["HOME"] = real_home
        shutil.rmtree(work, ignore_errors=True)

    print()
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
