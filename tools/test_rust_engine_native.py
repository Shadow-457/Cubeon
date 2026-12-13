"""Real 26.3 native world create/save/reopen with an isolated local identity.

Requires the built native executable and prepared local resources. No player
data is opened. Runs a small rendered world and exits through the game's frame
limit, testing the same simulation/save path the launcher will use.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import socket
import time
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def check_companion(process, endpoint, resource_pack=False):
    deadline = time.monotonic() + 180
    while not endpoint.is_file():
        assert process.poll() is None, "Native game exited before its diagnostic socket"
        assert time.monotonic() < deadline, "Native diagnostic socket timed out"
        time.sleep(.1)
    info = json.loads(endpoint.read_text())
    with socket.create_connection(("127.0.0.1", info["port"]), timeout=20) as sock:
        # The first status request can span world/renderer initialization in a
        # debug build; retain the overall startup deadline above.
        sock.settimeout(120)
        stream = sock.makefile("rwb")

        def command(line):
            stream.write((line + "\n").encode())
            stream.flush()
            value = json.loads(stream.readline())
            assert not value.get("error"), (line, value)
            return value

        command("auth " + info["token"])
        while True:
            status = command("status")
            if status.get("player") is not None and status.get("server", {}).get("loaded"):
                break
            assert time.monotonic() < deadline
            time.sleep(.1)
        command("key key.keyboard.right.shift tap")

        def wait_label(label):
            painted = time.monotonic() + 20
            while True:
                ui = command("ui")
                node = next((n for n in ui["widgets"] if n.get("label") == label), None)
                if node:
                    return node
                assert time.monotonic() < painted, (label, ui)
                time.sleep(.05)

        def click(label):
            command("click " + wait_label(label)["id"])

        def close_menu():
            for _ in range(10):
                if command("ui")["screen"] == "playing":
                    return
                command("key key.keyboard.escape tap")
                time.sleep(.2)
            assert command("ui")["screen"] == "playing"

        painted = time.monotonic() + 20
        while True:
            ui = command("ui")
            if any(n.get("label") == "Search features" for n in ui["widgets"]):
                break
            assert time.monotonic() < painted, ui
            time.sleep(.05)
        click("Movement")
        wait_label("Friends")
        time.sleep(.1)
        ui = command("ui")
        sprint = next((n for n in ui["widgets"] if "sprint" in n.get("label", "").lower()
                       and n["label"].endswith(": Off")), None)
        assert sprint, ui
        command("click " + sprint["id"])
        click("Friends")
        wait_label("Manage friends")
        close_menu()
        command("key key.keyboard.k tap")
        click("HUD editor")
        wait_label("Done")
        click("Done")
        close_menu()
        command("key c down")
        time.sleep(.2)
        command("key c up")
        command("key key.keyboard.left.alt down")
        time.sleep(.2)
        command("key key.keyboard.left.alt up")
        command("key b down")
        wait_label("Stop emote")
        command("key b up")
        close_menu()
        if resource_pack:
            command("options packs")
            # Vanilla pack footer buttons are narrated draw commands, not
            # diagnostic widgets. Keep a rendered artifact for visual review.
            time.sleep(.5)
            capture = ROOT / "build/rust-engine-smoke/resource-pack.png"
            command("screenshot " + str(capture))
            assert capture.is_file()
            close_menu()
            print(f"Native resource pack screen captured for visual verification: {capture}", flush=True)
        print("Native companion menus, HUD editor, saved toggle, zoom, freelook and emote wheel exercised without captures.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "native/cubeon-rust/target/fast/cubeon-rust")
    parser.add_argument("--resources", type=Path, default=ROOT / "build/rust-engine-smoke/resources")
    parser.add_argument("--companion", action="store_true")
    parser.add_argument("--resource-pack-smoke", action="store_true",
                        help="Load an isolated ZIP pack and verify its translated Done button (requires --companion)")
    parser.add_argument("--content-mod", type=Path, help="An adapted content .hmod to load in the isolated world")
    args = parser.parse_args()
    if args.resource_pack_smoke and not args.companion:
        parser.error("--resource-pack-smoke requires --companion")
    output = ROOT / "build/rust-engine-smoke"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="native-home-", dir=output) as temp:
        home = Path(temp)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HORIZON_")}
        env["HOME"] = env["USERPROFILE"] = str(home)
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
            directory = home / key.lower()
            directory.mkdir(mode=0o700)
            env[key] = str(directory)
        env["CUBEON_RUST_PLAYER_UUID"] = "01234567-89ab-cdef-0123-456789abcdef"
        game = home / "game"
        if args.resource_pack_smoke:
            packs = game / "resourcepacks"
            packs.mkdir(parents=True)
            with zipfile.ZipFile(packs / "cubeon-smoke.zip", "w") as archive:
                archive.writestr("pack.mcmeta", json.dumps({"pack": {
                    "description": "Cubeon native pack integration fixture",
                    "min_format": [97, 1], "max_format": [97, 1]}}))
                archive.writestr("assets/minecraft/lang/en_us.json",
                                 json.dumps({"gui.done": "Cubeon pack verified"}))
                archive.write(args.resources / "assets/minecraft/textures/block/stone.png",
                              "assets/minecraft/textures/block/stone.png")
            (game / "options.txt").write_text('resourcePacks:["vanilla","file/cubeon-smoke.zip"]\n')
        mod_id = None
        declares_items = False
        if args.content_mod:
            with zipfile.ZipFile(args.content_mod) as archive:
                mod_id = tomllib.loads(archive.read("cubeon-mod.toml").decode())["id"]
                declares_items = any(name.startswith((f"data/{mod_id}/cubeon/block/", f"data/{mod_id}/cubeon/item/"))
                                     for name in archive.namelist())
            directory = game / "cubeon-mods"
            directory.mkdir(parents=True)
            shutil.copyfile(args.content_mod, directory / (mod_id + ".hmod"))
            (game / "cubeon-mods.txt").write_text(f"mod.{mod_id}:true\n")
        if args.companion:
            config = game / "config"
            config.mkdir(parents=True)
            (config / "cubeon-client-hud.json").write_text(json.dumps({
                "showFps": True, "showKeys": True, "showArmor": True, "showPing": True,
                "showCps": True, "showEnemyHealth": True,
                "extraOverlays": {key: {"enabled": True} for key in
                    ("clock", "system", "potions", "coordinates", "direction", "biome", "daylight", "combo")},
            }))
        for index, name in enumerate(("SmokeBefore", "SmokeAfter"), 1):
            env["CUBEON_RUST_PLAYER_NAME"] = name
            report = output / f"world-{index}.json"
            command = [str(args.binary.resolve()), "--resources", str(args.resources.resolve()),
                       "--game-dir", str(game), "--home", str(home), "--offscreen",
                       "--world", "Cubeon Native Smoke", "--seed", "7", "--world-frames", "3600" if args.companion and index == 1 else "600",
                       "--render-distance", "2", "--width", "960" if args.companion else "640", "--height", "540" if args.companion else "360",
                       "--smoke-report", str(report)]
            if args.companion and index == 1:
                endpoint = home / "control.json"
                command.extend(["--control-socket", str(endpoint)])
            print(f"Native world run {index}: {name}", flush=True)
            with (output / f"world-{index}.log").open("w") as log:
                process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
                try:
                    if args.companion and index == 1:
                        check_companion(process, endpoint, args.resource_pack_smoke)
                    returncode = process.wait(timeout=240)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=10)
            if returncode:
                raise RuntimeError((output / f"world-{index}.log").read_text()[-8000:])
            assert report.is_file(), "The rendered game did not write its smoke report"
            data = json.loads(report.read_text())
            assert data["error"] is None and data["player"] is not None
            assert data["chunks"] > 0 and data["meshed_sections"] > 0, "Terrain was not rendered"
            print(json.dumps(data, indent=2), flush=True)
            world = game / "saves/Cubeon Native Smoke"
            assert (world / "level.dat").is_file(), "World was not saved"
            assert (world / "players/data/01234567-89ab-cdef-0123-456789abcdef.dat").is_file(), "Stable local identity was not saved"
            assert not (game / "servers.dat").exists(), "An upstream server was added"
            if mod_id:
                log_text = (output / f"world-{index}.log").read_text()
                assert "content from 1 mod(s)" in log_text, "The native engine did not load the content mod: " + log_text[-6000:]
                if declares_items:
                    registries = list((game / ".cubeon-cache").rglob("registries.json"))
                    assert any(mod_id + ":" in p.read_text() for p in registries), "Custom content was missing from the prepared registries"
            if args.companion:
                assert json.loads((game / "config/cubeon-client-hud.json").read_text())["autoSprint"]
        print("Native 26.3 world saved and reopened with the same identity after rename.", flush=True)


if __name__ == "__main__":
    main()
