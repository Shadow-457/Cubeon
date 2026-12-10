#!/usr/bin/env python3
"""
Tests for the flexible cape work in cubeon/capes.py. Run with:

    python tools/test_capes.py

No network, no real .minecraft: HOME is pointed at a temp directory before
cubeon imports (see _sandbox_home).

Covers still-cape compatibility (GIF regressions are in test_gif_capes.py):
  * any image becomes a valid cape sheet with resolution-matched faces,
  * set_active_cape / sync: LocalSkin/capes/<USERNAME>.png appears, is the
    fitted sheet, and the bundled default works offline with rename/hide/opt-out.
"""
import io
import os
import sys
import tempfile
import types
from unittest.mock import patch

import _sandbox_home
_home = _sandbox_home.isolate()

# Stub minecraft_launcher_lib like the other tests: paths.py only needs
# get_minecraft_directory().
_fake_mc = os.path.join(_home, ".minecraft")
_mll = types.ModuleType("minecraft_launcher_lib")
_mll.utils = types.SimpleNamespace(get_minecraft_directory=lambda: _fake_mc)
sys.modules["minecraft_launcher_lib"] = _mll

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image                                              # noqa: E402

from cubeon import capes                                           # noqa: E402
peer_publisher = patch("cubeon.skins._publish_skin_async").start()

_checks = []


def check(name, ok, detail=""):
    _checks.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def _png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _make_still(w=40, h=40, color=(200, 30, 30, 255)):
    return _png_bytes(Image.new("RGBA", (w, h), color))


def _tmpfile(data, suffix=".png"):
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


# --------------------------------------------------------------------------
# 1. Flexible input: any decodable image becomes a cape.
# --------------------------------------------------------------------------
src = _tmpfile(_make_still())
ok, err = capes.validate_cape_file(src)
check("still PNG validates", ok, err)

entry = capes.add_custom_cape(src, "test still")
sheet_path = capes.get_custom_cape_path(entry["filename"])
with Image.open(sheet_path) as im:
    check("40×40 art fits the higher resolution sheet",
          im.size == (256, 128), f"got {im.size}")
    check("both cape faces carry the artwork",
          all(im.getpixel((x, 32)) == (200, 30, 30, 255) for x in (20, 64)))
    check("off-panel transparent", im.getpixel((160, 20))[3] == 0)

# JPEG input (wrong shape AND wrong format) must be accepted and fitted.
jpg = Image.new("RGB", (300, 100), (10, 120, 220))
jb = io.BytesIO(); jpg.save(jb, "JPEG")
src2 = _tmpfile(jb.getvalue(), ".jpg")
entry2 = capes.add_custom_cape(src2, "wide jpg")
with Image.open(capes.get_custom_cape_path(entry2["filename"])) as im:
    check("JPEG accepted, fitted to 1024×512", im.size == (1024, 512), f"got {im.size}")
    px = im.getpixel((80, 128))
    check("JPEG panel painted",
          all(abs(a - b) <= 12 for a, b in zip(px[:3], (10, 120, 220))),
          f"got {px}")

# A real 2:1 cape-shaped PNG passes through untouched.
cape_shaped = Image.new("RGBA", (128, 64), (0, 0, 0, 0))
cape_shaped.paste(Image.new("RGBA", (20, 32), (90, 90, 255, 255)), (2, 2))
src3 = _tmpfile(_png_bytes(cape_shaped))
entry3 = capes.add_custom_cape(src3, "hd cape")
with Image.open(capes.get_custom_cape_path(entry3["filename"])) as im:
    check("cape-shaped 128x64 kept as-is", im.size == (128, 64), f"got {im.size}")

# Still images keep their existing plain-cape metadata.
check("entry has no animated flag", "animated" not in entry
      and "animated" not in entry2 and "animated" not in entry3)

# --------------------------------------------------------------------------
# 2. set_active_cape / sync: LocalSkin/capes/<USERNAME>.png appears, is the
#    fitted sheet, and rename/none cleans up the old file.
# --------------------------------------------------------------------------
capeA = capes.add_custom_cape(src, "cape a")
capeB = capes.add_custom_cape(src3, "cape b")

cfg = {"username": "Tester", "active_cape": capeA["filename"]}
capes.set_active_cape(cfg, capeA["filename"])
synced = os.path.join(capes.CSL_LOCAL_CAPES_DIR, "Tester.png")
check("csl LocalSkin cape synced", os.path.isfile(synced), synced)
with Image.open(synced) as im:
    check("synced cape is the fitted sheet",
          im.getpixel((20, 32))[:3] == (200, 30, 30), f"got {im.getpixel((20, 32))}")
check("successful selection queues the public still", peer_publisher.call_args.args[0] is cfg)

capes.set_active_cape(cfg, None)
with open(capes._DEFAULT_CAPE_PATH, "rb") as f:
    default_cape = f.read()
with open(synced, "rb") as f:
    check("unsetting an upload restores the bundled Cubeon cape", f.read() == default_cape)

cfg2 = {"username": "Tester", "active_cape": capeB["filename"]}
capes.set_active_cape(cfg2, capeB["filename"])
synced2 = os.path.join(capes.CSL_LOCAL_CAPES_DIR, "Tester.png")
check("re-sync writes new sheet", os.path.isfile(synced2))

# --------------------------------------------------------------------------
# 3. The Cape pane's None: a transparent LocalSkin cape hides the shared
#    Cubeon cape locally, and picking any cape again lifts the hide.
# --------------------------------------------------------------------------
cfg3 = {"username": "Tester"}
before_hide = peer_publisher.call_count
capes.set_hide_cubeon_cape(cfg3, True)
check("None leaves the public cape alone", peer_publisher.call_count == before_hide)
check("None sets hide_cubeon_cape", cfg3.get("hide_cubeon_cape") is True)
check("None clears a custom cape", cfg3.get("active_cape") is None)
check("None writes a LocalSkin cape", os.path.isfile(synced))
with Image.open(synced) as im:
    check("the hiding cape is fully transparent", im.getbbox() is None,
          f"bbox={im.getbbox()}")
check("None records the synced username", cfg3.get("csl_synced_cape_name") == "Tester")

cfg4 = {"username": "Tester", "hide_cubeon_cape": True}
capes.set_active_cape(cfg4, capeA["filename"])
check("picking a custom cape lifts the hide",
      cfg4.get("hide_cubeon_cape") is False)
with Image.open(synced) as im:
    check("picking a custom cape rewrites the LocalSkin cape",
          im.getpixel((20, 32))[:3] == (200, 30, 30), f"got {im.getpixel((20, 32))}")

cfg5 = {"username": "Tester"}
capes.set_hide_cubeon_cape(cfg5, True)
check("hide can be turned on again", os.path.isfile(synced))
capes.set_hide_cubeon_cape(cfg5, False)
with open(synced, "rb") as f:
    check("turning None off restores the bundled cape", f.read() == default_cape)

offline_cfg = {"username": "OfflinePlayer"}
capes.sync_local_cape_to_csl(offline_cfg)
offline_path = os.path.join(capes.CSL_LOCAL_CAPES_DIR, "OfflinePlayer.png")
with open(offline_path, "rb") as f:
    check("a fresh player gets the exact bundled cape without network access",
          f.read() == default_cape)
stamp = os.stat(offline_path).st_mtime_ns
capes.sync_local_cape_to_csl(offline_cfg)
check("an unchanged default cape is not rewritten", os.stat(offline_path).st_mtime_ns == stamp)
offline_cfg["username"] = "RenamedPlayer"
capes.sync_local_cape_to_csl(offline_cfg)
check("rename removes the old owned default cape", not os.path.exists(offline_path))
renamed_path = os.path.join(capes.CSL_LOCAL_CAPES_DIR, "RenamedPlayer.png")
check("rename mirrors the default under the new name", os.path.isfile(renamed_path))
offline_cfg["manage_skin_mod"] = False
capes.sync_local_cape_to_csl(offline_cfg)
check("management opt-out removes the owned default cape", not os.path.exists(renamed_path))

hand_path = os.path.join(capes.CSL_LOCAL_CAPES_DIR, "HandPlayer.png")
with open(hand_path, "wb") as f:
    f.write(_make_still(64, 32))
hand_stamp = os.stat(hand_path).st_mtime_ns
capes.sync_local_cape_to_csl({"username": "HandPlayer"})
check("default sync preserves a cape placed by hand", os.stat(hand_path).st_mtime_ns == hand_stamp)

with patch.object(capes, "_DEFAULT_CAPE_PATH", "/missing/bundled-cape.png"):
    capes.sync_local_cape_to_csl({"username": "MissingAsset"})
check("a missing bundled asset does not block sync or create a broken cape",
      not os.path.exists(os.path.join(capes.CSL_LOCAL_CAPES_DIR, "MissingAsset.png")))

# Delete removes the stored file and drops the entry.
capes.delete_custom_cape(capeB["filename"])
check("deleted cape file removed",
      not os.path.exists(capes.get_custom_cape_path(capeB["filename"])))
check("deleted cape dropped from meta",
      capeB["filename"] not in [c["filename"] for c in capes.list_custom_capes()])

prior_meta = capes._load_capes_meta()
with open(capes.CAPES_META_PATH, "rb") as f:
    prior_bytes = f.read()
for failure in ("serialize", "replace"):
    raised = False
    try:
        if failure == "serialize":
            capes._save_capes_meta({"capes": [object()]})
        else:
            with patch("cubeon.atomicio.os.replace", side_effect=OSError("write failed")):
                capes._save_capes_meta({"capes": []})
    except (TypeError, OSError):
        raised = True
    with open(capes.CAPES_META_PATH, "rb") as f:
        check(f"cape {failure} failure preserves prior bytes", raised and f.read() == prior_bytes)
    check(f"cape {failure} failure preserves metadata", capes._load_capes_meta() == prior_meta)
check("cape failed writes clean temporary files",
      not any(n.startswith(".atomic-") for n in os.listdir(capes.CAPES_DIR)))

# --------------------------------------------------------------------------
fails = [n for n, ok, _ in _checks if not ok]
patch.stopall()
print()
print(f"{len(_checks) - len(fails)}/{len(_checks)} passed")
if fails:
    print("FAILED: " + ", ".join(fails))
    sys.exit(1)
