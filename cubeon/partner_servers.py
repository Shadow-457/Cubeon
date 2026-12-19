"""Partner servers pinned into every instance's multiplayer list.

Minecraft keeps the multiplayer list in ``<game dir>/servers.dat``: uncompressed
NBT whose root compound holds a ``servers`` list of ``{name, ip, icon?,
acceptTextures?}`` compounds. Cubeon pins its partner entries at the top of that
list before every launch, so a partner shows up in the game's server section on
every instance - and returns on the next Play if the player deletes it in game.

Only the partner entries are touched. The player's own servers keep their
position, name and icon, other root tags round-trip unchanged, and a file that
cannot be parsed at all is rebuilt from the partner entries alone (the game
would have discarded it too).
"""
from __future__ import annotations

import logging
import os
import struct
import tempfile

log = logging.getLogger(__name__)

# The pinned list. `name` is what the game's server section shows next to the
# address; `address` is the host[:port] the game connects to.
PARTNERS = (
    {"name": "FoundryTale (Partner)", "address": "foundrytale.cc.cd"},
)

# Addresses pinned by older launcher versions that should be removed from an
# existing servers.dat when the file is refreshed.
REMOVED_PARTNER_ADDRESSES = {"lostsmps4.playwithbao.com"}

DEFAULT_PORT = 25565
MAX_DEPTH = 32

# NBT tag ids, in the order the format numbers them.
TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12

_FIXED = {TAG_BYTE: ">b", TAG_SHORT: ">h", TAG_INT: ">i", TAG_LONG: ">q",
          TAG_FLOAT: ">f", TAG_DOUBLE: ">d"}


class NbtError(ValueError):
    """`servers.dat` is not NBT we can read; the caller starts from empty."""


def address_key(address) -> tuple[str, int] | None:
    """An address as the game compares it: lowercase host, 25565 without a port."""
    text = str(address or "").strip()
    if not text:
        return None
    host, separator, port = text.rpartition(":")
    if not separator:
        return text.lower(), DEFAULT_PORT
    try:
        number = int(port)
    except ValueError:
        return text.lower(), DEFAULT_PORT
    return (host or text).lower(), number


# ---------------------------------------------------------------------------
# NBT
# ---------------------------------------------------------------------------


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, count: int) -> bytes:
        end = self.pos + count
        if count < 0 or end > len(self.data):
            raise NbtError("truncated")
        chunk = self.data[self.pos:end]
        self.pos = end
        return chunk

    def unpack(self, fmt: str):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self) -> str:
        return self.take(self.unpack(">H")).decode("utf-8", "replace")

    def tag(self, kind: int, depth: int = 0):
        if depth > MAX_DEPTH:
            raise NbtError("nested too deep")
        if kind in _FIXED:
            return self.unpack(_FIXED[kind])
        if kind == TAG_STRING:
            return self.string()
        if kind == TAG_BYTE_ARRAY:
            return self.take(self.unpack(">i"))
        if kind in (TAG_INT_ARRAY, TAG_LONG_ARRAY):
            count = self.unpack(">i")
            if count < 0:
                raise NbtError("negative array length")
            size = 4 if kind == TAG_INT_ARRAY else 8
            return list(struct.unpack(">%d%s" % (count, "i" if size == 4 else "q"),
                                      self.take(count * size)))
        if kind == TAG_LIST:
            element = self.unpack(">b")
            count = self.unpack(">i")
            if element == TAG_END or count <= 0:
                return element, []
            if count > len(self.data):
                raise NbtError("list longer than the file")
            return element, [self.tag(element, depth + 1) for _ in range(count)]
        if kind == TAG_COMPOUND:
            value = {}
            while True:
                child = self.unpack(">b")
                if child == TAG_END:
                    return value
                name = self.string()
                value[name] = (child, self.tag(child, depth + 1))
        raise NbtError("unknown tag %d" % kind)


def _pack(kind: int, value) -> bytes:
    if kind in _FIXED:
        return struct.pack(_FIXED[kind], value)
    if kind == TAG_STRING:
        raw = str(value).encode("utf-8")
        return struct.pack(">H", len(raw)) + raw
    if kind == TAG_BYTE_ARRAY:
        return struct.pack(">i", len(value)) + bytes(value)
    if kind in (TAG_INT_ARRAY, TAG_LONG_ARRAY):
        code = "i" if kind == TAG_INT_ARRAY else "q"
        return struct.pack(">i", len(value)) + struct.pack(">%d%s" % (len(value), code), *value)
    if kind == TAG_LIST:
        element, items = value
        if not items:
            return struct.pack(">bi", TAG_END, 0)
        return (struct.pack(">bi", element, len(items))
                + b"".join(_pack(element, item) for item in items))
    if kind == TAG_COMPOUND:
        parts = []
        for name, (child_kind, child_value) in value.items():
            raw = str(name).encode("utf-8")
            parts.append(struct.pack(">bH", child_kind, len(raw)) + raw
                         + _pack(child_kind, child_value))
        return b"".join(parts) + b"\x00"
    raise NbtError("cannot write tag %d" % kind)


def decode(data: bytes) -> dict:
    """The root compound of an uncompressed NBT file (what ``servers.dat`` is)."""
    reader = _Reader(data)
    if reader.unpack(">b") != TAG_COMPOUND:
        raise NbtError("root is not a compound")
    name = reader.string()
    if name:
        log.debug("servers.dat root is named %r", name)
    return reader.tag(TAG_COMPOUND)


def encode(root: dict) -> bytes:
    """An uncompressed NBT file holding `root` as an unnamed compound."""
    return b"\x0a\x00\x00" + _pack(TAG_COMPOUND, root)


# ---------------------------------------------------------------------------
# Pinning
# ---------------------------------------------------------------------------


def _partner_entry(partner: dict) -> dict:
    return {"name": (TAG_STRING, str(partner["name"])),
            "ip": (TAG_STRING, str(partner["address"]))}


def _entry_address(entry) -> tuple[str, int] | None:
    if not isinstance(entry, dict):
        return None
    tag = entry.get("ip")
    if not isinstance(tag, tuple) or tag[0] != TAG_STRING:
        return None
    return address_key(tag[1])


def _entries(root: dict) -> list:
    servers = root.get("servers")
    if not isinstance(servers, tuple) or servers[0] != TAG_LIST:
        return []
    element, items = servers[1]
    if element != TAG_COMPOUND:
        return []
    return [item for item in items if isinstance(item, dict)]


def write_file(path: str, payload: bytes) -> None:
    """Replace `path` atomically, so a crash cannot truncate the server list."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".servers-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def ensure_file(path: str) -> bool:
    """Pin the partners at the top of the ``servers.dat`` at `path`.

    Returns True when the file changed. Safe to call before every launch: an
    already-pinned list is left untouched.
    """
    partners = [_partner_entry(partner) for partner in PARTNERS]
    pinned = {address_key(partner["address"]) for partner in PARTNERS}
    removed = {address_key(address) for address in REMOVED_PARTNER_ADDRESSES}
    try:
        with open(path, "rb") as stream:
            data = stream.read()
    except FileNotFoundError:
        data = b""
    except OSError:
        raise
    root = {}
    if data:
        try:
            root = decode(data)
        except NbtError as error:
            log.warning("servers.dat is unreadable (%s); rebuilding it", error)
            root = {}
    # A copy of a partner under any other name (the player renamed it, or an
    # older pin used another name) is replaced, so the pinned entry always
    # leads the list with its partner name.
    kept = [entry for entry in _entries(root)
            if _entry_address(entry) not in pinned | removed]
    updated = dict(root)
    updated["servers"] = (TAG_LIST, (TAG_COMPOUND, partners + kept))
    payload = encode(updated)
    if payload == data:
        return False
    write_file(path, payload)
    return True


def ensure_game_dir(game_dir: str) -> bool:
    """Pin the partners into one instance's game folder."""
    return ensure_file(os.path.join(game_dir, "servers.dat"))
