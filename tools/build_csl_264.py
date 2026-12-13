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
TEXTURE_CLASS = "customskinloader/fake/texture/FakeHttpTexture"
TEXTURE_SOURCE = f"Common/src/main/java/{TEXTURE_CLASS}.java"
COMMON_JAR = "META-INF/jar-jar/CustomSkinLoader-Common.jar"
OUTPUT = ROOT / "assets/jars/CustomSkinLoader_Universal-15.1+cubeon.26.4.jar"


def patch_texture(source):
    # In 26.4 the downloader owns both the image (closed during upload) and
    # the registered provider. Process pixels before handing it the image.
    start = source.index(b"    public static class V2 extends SimpleTexture")
    end = source.index(b"        // 24w46a+", start)
    source = source[:start] + b"""    public static class V2 {
        private static final String DOMAIN = "customskinloader";

        public static Function<NativeImage, CompletableFuture<?>> createTexture(
                Function<NativeImage, CompletableFuture<?>> upload, Identifier location, boolean isSkin) {
            if (!isSkin) {
                return image -> upload.apply(parseCape(image));
            }
            if (!location.toString().startsWith(DOMAIN + ":")) return upload;
            return image -> {
                String model = FakeSkinBuffer.judgeType0(new FakeNativeImage(image));
                return CompletableFuture.completedFuture(new AbstractMap.SimpleEntry<>(model, upload.apply(image)));
            };
        }

        private static synchronized NativeImage parseCape(NativeImage image) {
            FakeNativeImage cape = (FakeNativeImage) new FakeCapeBuffer().parseUserSkin(new FakeNativeImage(image));
            return cape.getImage();
        }

""" + source[end:]
    for name in ("client.Minecraft", "client.renderer.texture.SimpleTexture",
                 "client.renderer.texture.TextureContents", "server.packs.resources.ResourceManager"):
        source = source.replace(f"import net.minecraft.{name};\n".encode(), b"")
    return (source.replace(b"SimpleEntry<NativeImage,", b"SimpleEntry<String,")
            .replace(b"() -> FakeSkinBuffer.judgeType0(new FakeNativeImage(entry.getKey()))", b"entry::getKey"))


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
        sources = {JAVA_SOURCE: fixed, TEXTURE_SOURCE: patch_texture(original.read(TEXTURE_SOURCE))}
        for member in original.infolist():
            updated.writestr(member, sources[member.filename] if member.filename in sources else original.read(member))
    return sources, output.getvalue()


def build(checkout, release, libraries, dest):
    if hashlib.sha256(release.read_bytes()).hexdigest() != RELEASE_HASH:
        raise ValueError("Expected the official CustomSkinLoader Universal 15.1 release")
    sources, source_archive = sources_with_fix(checkout)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        common = work / "Common.jar"
        with zipfile.ZipFile(release) as original:
            common.write_bytes(original.read(COMMON_JAR))
        with zipfile.ZipFile(io.BytesIO(source_archive)) as archive:
            for name in archive.namelist():
                if name in sources or name.startswith(("Dummy/Common/src/main/java/net/", "Dummy/Common/src/main/java/com/")):
                    archive.extract(name, work)
        subprocess.run(["javac", "--release", "8", "-Xlint:-options", "-classpath",
                        os.pathsep.join(map(str, (release, common, *libraries))), "-d", str(work),
                        "-sourcepath", str(work / "Dummy/Common/src/main/java"),
                        *(str(work / name) for name in sources)], check=True)
        patched = io.BytesIO()
        with zipfile.ZipFile(common) as original, zipfile.ZipFile(patched, "w") as updated:
            for member in original.infolist():
                name = member.filename
                data = original.read(member)
                if name in {TEXTURE_CLASS + suffix for suffix in (".class", "$V1.class", "$V2.class")}:
                    data = (work / name).read_bytes()
                updated.writestr(member, data)
        classfile = f"{PATCH_CLASS}.class"
        with zipfile.ZipFile(release) as original, zipfile.ZipFile(dest, "w") as output:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == classfile:
                    data = (work / classfile).read_bytes()
                elif member.filename == COMMON_JAR:
                    data = patched.getvalue()
                elif member.filename == "fabric.mod.json":
                    descriptor = json.loads(data)
                    descriptor["version"] = "15.1+cubeon.26.4"
                    descriptor.setdefault("depends", {})["minecraft"] = "26.4"
                    data = (json.dumps(descriptor, indent=2) + "\n").encode()
                output.writestr(member, data)
            notice = zipfile.ZipInfo("META-INF/Cubeon-source.txt")
            output.writestr(notice, "Modified for Minecraft 26.4 by Cubeon on 2026-12-13.\n"
                            "See LICENSE (GPL-3.0-only) and CustomSkinLoader-source.zip.\n"
                            f"https://github.com/xfl03/MCCustomSkinLoader/tree/{REVISION}\n")
            output.writestr(zipfile.ZipInfo("META-INF/CustomSkinLoader-source.zip"), source_archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="MCCustomSkinLoader Git checkout containing v15.1")
    parser.add_argument("release", type=Path, help="Official Universal 15.1 release JAR")
    parser.add_argument("libraries", type=Path, nargs="+", help="ASM, ASM Tree, authlib and DataFixerUpper JARs")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    build(args.checkout, args.release, args.libraries, args.output)


if __name__ == "__main__":
    main()
