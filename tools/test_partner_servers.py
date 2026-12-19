"""Partner servers lead every instance's multiplayer list, on every launch."""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from cubeon import partner_servers as pinned

PARTNER_NAMES = ["FoundryTale (Partner)"]
PARTNER_ADDRESSES = ["foundrytale.cc.cd"]
ADDRESS = PARTNER_ADDRESSES[0]
failures = []


def check(ok, why):
    print(("  ok  " if ok else "FAIL  ") + why)
    if not ok:
        failures.append(why)


def string(text):
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def vanilla_dat(entries):
    """A hand-built servers.dat, written from the format's spec, not the module."""
    body = b""
    for name, ip in entries:
        body += b"\x08" + string("name") + string(name)
        body += b"\x08" + string("ip") + string(ip)
        body += b"\x00"
    return (b"\x0a\x00\x00" + b"\x09" + string("servers")
            + b"\x0a" + struct.pack(">i", len(entries)) + body + b"\x00")


def entries(path):
    with open(path, "rb") as stream:
        return pinned._entries(pinned.decode(stream.read()))


def names(path):
    return [entry["name"][1] for entry in entries(path)]


def addresses(path):
    return [entry["ip"][1] for entry in entries(path)]


def write(path, payload):
    with open(path, "wb") as stream:
        stream.write(payload)


with tempfile.TemporaryDirectory() as folder:
    game = os.path.join(folder, "instance")
    path = os.path.join(game, "servers.dat")

    check(pinned.ensure_game_dir(game) is True, "a fresh instance gets a server list")
    check(names(path) == PARTNER_NAMES and addresses(path) == PARTNER_ADDRESSES,
          "FoundryTale is the only partner in a fresh instance")

    before = open(path, "rb").read()
    check(pinned.ensure_game_dir(game) is False, "an already-pinned list reports no change")
    check(open(path, "rb").read() == before, "an already-pinned list is not rewritten")

    write(path, vanilla_dat([("Mine", "mc.example.com"), ("Second", "two.example.com:25566")]))
    check(pinned.ensure_game_dir(game) is True, "a vanilla list is extended")
    check(names(path) == [*PARTNER_NAMES, "Mine", "Second"],
          "the partners lead and the player's own order is kept")
    check(addresses(path) == [*PARTNER_ADDRESSES, "mc.example.com", "two.example.com:25566"],
          "the player's addresses are untouched")

    # Deleting the entry in game writes the list without it.
    write(path, vanilla_dat([("Mine", "mc.example.com")]))
    check(pinned.ensure_game_dir(game) is True and names(path) == [*PARTNER_NAMES, "Mine"],
          "partners deleted in game return on the next launch")

    # Renaming it in game keeps the address, so the pin replaces the copy.
    write(path, vanilla_dat([("Foundry on my list", ADDRESS),
                            ("Mine", "mc.example.com"), ("My favourite server", ADDRESS)]))
    pinned.ensure_game_dir(game)
    check(names(path) == [*PARTNER_NAMES, "Mine"],
          "an existing list moves FoundryTale above and replaces the renamed copy")
    check(addresses(path).count(ADDRESS) == 1, "a partner appears once, never twice")

    # A partner removed from the launcher is removed from existing profiles.
    write(path, vanilla_dat([("LostSMP (Partner)", "lostsmps4.playwithbao.com"),
                            ("Mine", "mc.example.com")]))
    pinned.ensure_game_dir(game)
    check(names(path) == [*PARTNER_NAMES, "Mine"]
          and "lostsmps4.playwithbao.com" not in addresses(path),
          "the removed LostSMP partner is cleaned from existing profiles")

    # The game compares addresses case-insensitively, with 25565 defaulted.
    write(path, vanilla_dat([("Copy", ADDRESS.upper() + ":25565")]))
    pinned.ensure_game_dir(game)
    check(addresses(path) == PARTNER_ADDRESSES and names(path) == PARTNER_NAMES,
          "the same host in another case or with an explicit port is the same server")

    write(path, vanilla_dat([("Copy", ADDRESS.upper() + ":25566")]))
    pinned.ensure_game_dir(game)
    check(names(path) == [*PARTNER_NAMES, "Copy"],
          "a partner on another port is a different entry")

    write(path, vanilla_dat([("Other", ADDRESS + ".eu")]))
    pinned.ensure_game_dir(game)
    check(names(path) == [*PARTNER_NAMES, "Other"],
          "a look-alike host is not mistaken for the partner")

    # Fields the game adds (favicon, texture prompt) survive the rewrite.
    icon = b"\x08" + string("icon") + string("data:image/png;base64,AAAA")
    accepted = b"\x01" + string("acceptTextures") + b"\x01"
    entry = (b"\x08" + string("name") + string("Mine") + b"\x08" + string("ip")
             + string("mc.example.com") + icon + accepted + b"\x00")
    write(path, b"\x0a\x00\x00" + b"\x09" + string("servers") + b"\x0a"
          + struct.pack(">i", 1) + entry + b"\x00")
    pinned.ensure_game_dir(game)
    mine = entries(path)[len(PARTNER_NAMES)]
    check(mine.get("icon", (None, None))[1] == "data:image/png;base64,AAAA"
          and mine.get("acceptTextures", (None, None))[1] == 1,
          "a player's favicon and texture setting survive")

    # Unknown root tags are not dropped either.
    root = {"servers": (pinned.TAG_LIST, (pinned.TAG_COMPOUND, [])),
            "note": (pinned.TAG_STRING, "keep me")}
    write(path, pinned.encode(root))
    pinned.ensure_game_dir(game)
    with open(path, "rb") as stream:
        kept = pinned.decode(stream.read())
    check(kept.get("note", (None, None))[1] == "keep me",
          "other root tags round-trip unchanged")

    # A half-written file (crash mid-save) has nothing the game would keep.
    write(path, b"\x0a\x00\x00\x09\x00\x07servers\x0a\x00\x00\x00\x05")
    check(pinned.ensure_game_dir(game) is True, "a truncated list is rebuilt")
    check(names(path) == PARTNER_NAMES, "the rebuilt list still holds the active partner")

    write(path, b"")
    check(pinned.ensure_game_dir(game) is True and names(path) == PARTNER_NAMES,
          "an empty list file is rebuilt")

print()
if failures:
    print("%d failed" % len(failures))
    sys.exit(1)
print("PASS: partner pinning is ordered, idempotent, and restores itself")
