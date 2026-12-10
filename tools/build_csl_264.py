"""Build the Fabric 26.4 compatibility copy of CustomSkinLoader 15.1."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
REVISION = "5830503dfce07eb272a58754f3d748ba77415107"
RELEASE_HASH = "c8769a38b3cc1da2a7b2f5827d1a53a24cd1ef6d0784b1eb545569f5882a2ffb"
PATCH_CLASS = "customskinloader/bootstrap/transformer/patch/RenderPatch"
JAVA_SOURCE = f"Bootstrap/Core/src/main/java/{PATCH_CLASS}.java"
OUTPUT = ROOT / "assets/jars/CustomSkinLoader_Universal-15.1+cubeon.26.4.jar"


def sources_with_fix(checkout):
    archive = subprocess.check_output(["git", "-C", str(checkout), "archive",
                                       "--format=zip", REVISION])
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive)) as original, zipfile.ZipFile(output, "w") as updated:
        source = original.read(JAVA_SOURCE)
        start = source.index(b'"player-tab-overlay.extract-render-state.v2"')
        end = source.index(b"// 19w39a", start)
        updated_rule = source[start:end].replace(
            b'findMethod(PLAYER_TAB_OVERLAY, "extractRenderState"',
            b'findMethod(PLAYER_TAB_OVERLAY, "extractContents"',
        )
        if updated_rule == source[start:end]:
            raise ValueError("The upstream player-list rule did not match")
        fixed = source[:start] + updated_rule + source[end:]
        for member in original.infolist():
            updated.writestr(member, fixed if member.filename == JAVA_SOURCE else original.read(member))
    return fixed, output.getvalue()


def build(checkout, release, asm, dest):
    if hashlib.sha256(release.read_bytes()).hexdigest() != RELEASE_HASH:
        raise ValueError("Expected the official CustomSkinLoader Universal 15.1 release")
    source, source_archive = sources_with_fix(checkout)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        (work / "RenderPatch.java").write_bytes(source)
        subprocess.run(["javac", "--release", "8", "-Xlint:-options", "-classpath",
                        os.pathsep.join(map(str, (release, *asm))), "-d", str(work),
                        str(work / "RenderPatch.java")], check=True)
        classfile = f"{PATCH_CLASS}.class"
        with zipfile.ZipFile(release) as original, zipfile.ZipFile(dest, "w") as output:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == classfile:
                    data = (work / classfile).read_bytes()
                elif member.filename == "fabric.mod.json":
                    descriptor = json.loads(data)
                    descriptor["version"] = "15.1+cubeon.26.4"
                    descriptor.setdefault("depends", {})["minecraft"] = "26.4"
                    data = (json.dumps(descriptor, indent=2) + "\n").encode()
                output.writestr(member, data)
            notice = zipfile.ZipInfo("META-INF/Cubeon-source.txt")
            output.writestr(notice, "Modified for Minecraft 26.4 by Cubeon on 2026-12-09.\n"
                            "See LICENSE (GPL-3.0-only) and CustomSkinLoader-source.zip.\n"
                            f"https://github.com/xfl03/MCCustomSkinLoader/tree/{REVISION}\n")
            output.writestr(zipfile.ZipInfo("META-INF/CustomSkinLoader-source.zip"), source_archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="MCCustomSkinLoader Git checkout containing v15.1")
    parser.add_argument("release", type=Path, help="Official Universal 15.1 release JAR")
    parser.add_argument("asm", type=Path, nargs="+", help="ASM and ASM Tree JARs from Fabric Loader")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    build(args.checkout, args.release, args.asm, args.output)


if __name__ == "__main__":
    main()
