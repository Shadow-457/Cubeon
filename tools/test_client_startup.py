"""Exercise boot artwork and key migration; --native boots isolated cached Fabric 26.3."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "mod/src/main"
STARTUP_JAR = ROOT / "assets/jars/cubeon-client-1.0.0+mc1.21.11.jar"
STARTUP_PIXELS = "assets/cubeon-client/textures/gui/startup-logo.argb"
HARNESS = r'''
import com.cubeon.client.MenuKeyMigration;
import com.cubeon.client.ui.StartupUi;
import java.nio.file.*;
import java.util.*;
public class StartupTest {
    static void check(boolean ok,String why) { if(!ok) throw new AssertionError(why); }
    public static void main(String[] args) throws Exception {
        Path folder=Path.of(args[0]), options=folder.resolve("options.txt");
        MenuKeyMigration.migrate(folder.toFile());
        check(!Files.exists(options),"Missing options do not create a file");
        String original="guiScale:0\r\nkey_cubeon-client.open_menu:key.keyboard.k\r\nkey_other:key.keyboard.k\r\n";
        Files.writeString(options,original); MenuKeyMigration.migrate(folder.toFile());
        String migrated=Files.readString(options);
        check(migrated.equals(original.replace("open_menu:key.keyboard.k","open_menu:key.keyboard.right.shift")),"Only old menu default changes, preserving CRLF and GUI Auto");
        MenuKeyMigration.migrate(folder.toFile()); check(Files.readString(options).equals(migrated),"Migration is idempotent");
        for(String custom:List.of("key.keyboard.g","key.keyboard.unknown","key.mouse.4")) {
            Files.writeString(options,"key_cubeon-client.open_menu:"+custom+"\n");
            MenuKeyMigration.migrate(folder.toFile());
            check(Files.readString(options).equals("key_cubeon-client.open_menu:"+custom+"\n"),"Custom binding preserved");
        }
        check(StartupUi.opacity(0,-1)==1 && StartupUi.opacity(1000,0)==1,"Native loading and hold are fully visible");
        check(StartupUi.opacity(1500,0)==.5f && StartupUi.opacity(2000,0)==0,"Native fade timing preserved");
        for(int[] size:new int[][]{{32,48},{320,240},{480,320},{960,540}}) {
            List<int[]> quads=new ArrayList<>();
            StartupUi.Canvas canvas=(x0,y0,x1,y1,color)->{
                check(x0>=0&&y0>=0&&x1<=size[0]&&y1<=size[1]&&x0<=x1&&y0<=y1,"Boot artwork stays in bounds");
                quads.add(new int[]{x0,y0,x1,y1,color});
            };
            StartupUi.draw(canvas,size[0],size[1],.5f,1);
            check(quads.size()>32,"Real bundled logo decoded before resource packs");
            int[] track=quads.get(quads.size()-2), progress=quads.get(quads.size()-1);
            check(progress[0]==track[0]&&Math.abs((progress[2]-progress[0])*2-(track[2]-track[0]))<=1,"Bar tracks actual reload progress");
            quads.clear(); StartupUi.draw(canvas,size[0],size[1],Float.NaN,1);
            check((quads.get(quads.size()-1)[4]&0xFFFFFF)==0x293029,"Invalid progress stays empty");
            quads.clear(); StartupUi.draw(canvas,size[0],size[1],1,0);
            check(quads.isEmpty(),"Completed fade submits nothing");
        }
        System.out.println("Startup logo, progress, fade, bounds and safe key migration passed");
    }
}
'''

COCOA_HARNESS = r'''
import static org.lwjgl.glfw.GLFW.*;
import org.lwjgl.glfw.GLFWErrorCallback;

public class CocoaStartupTest {
    public static void main(String[] args) throws Exception {
        GLFWErrorCallback callback = GLFWErrorCallback.createPrint(System.err).set();
        if (!glfwInit()) throw new AssertionError("GLFW initialization failed");
        glfwWindowHint(GLFW_CLIENT_API, GLFW_NO_API);
        long window = glfwCreateWindow(854, 480, "Cubeon splash test", 0, 0);
        if (window == 0) throw new AssertionError("GLFW could not create a Cocoa window");
        try {
            glfwPollEvents();
            StartupTest.main(args);
            glfwPollEvents();
            System.out.println("Cubeon splash artwork rendered with Cocoa initialized on the Java first thread");
        } finally {
            glfwDestroyWindow(window);
            glfwTerminate();
            callback.free();
        }
    }
}
'''


def cocoa_classpath(folder):
    """Fetch the official client’s exact LWJGL and GLFW binaries."""
    with urlopen("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json", timeout=20) as response:
        manifest = json.load(response)
    url = next(item["url"] for item in manifest["versions"] if item["id"] == "1.21.11")
    with urlopen(url, timeout=20) as response:
        version = json.load(response)
    native = "natives-macos-arm64" if platform.machine() == "arm64" else "natives-macos"
    wanted = {
        f"org.lwjgl:{name}:3.3.3{suffix}"
        for name in ("lwjgl", "lwjgl-glfw") for suffix in ("", f":{native}")
    }
    targets = []
    for library in version["libraries"]:
        if library["name"] not in wanted:
            continue
        wanted.remove(library["name"])
        artifact = library["downloads"]["artifact"]
        with urlopen(artifact["url"], timeout=25) as response:
            data = response.read()
        if len(data) != artifact["size"] or hashlib.sha1(data).hexdigest() != artifact["sha1"]:
            raise RuntimeError(f"Bad library download for {library['name']}")
        target = folder / Path(artifact["path"]).name
        target.write_bytes(data)
        targets.append(target)
    if wanted:
        raise RuntimeError(f"Missing LWJGL libraries: {sorted(wanted)}")
    return os.pathsep.join(str(path) for path in [folder, *targets])


class StartupTests(unittest.TestCase):
    def test_shipped_artwork_and_migration(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            source = folder / "StartupTest.java"
            source.write_text(HARNESS)
            sources = [source]
            shipped_classpath = os.pathsep.join((temporary, str(STARTUP_JAR)))
            classpath, entrypoint = shipped_classpath, "StartupTest"
            if sys.platform == "darwin" and os.environ.get("CUBEON_TEST_COCOA_SPLASH") == "1":
                classpath = os.pathsep.join((cocoa_classpath(folder), str(STARTUP_JAR)))
                entrypoint = "CocoaStartupTest"
                cocoa = folder / f"{entrypoint}.java"
                cocoa.write_text(COCOA_HARNESS)
                sources.append(cocoa)
            subprocess.run(["javac", "--release", "17", "-cp", classpath, "-d", temporary,
                            *map(str, sources)],
                           check=True, capture_output=True, timeout=60)
            java = ["java", "-XstartOnFirstThread"] if sys.platform == "darwin" else ["java"]
            result = subprocess.run([*java, "--limit-modules", "java.base", "-cp", shipped_classpath,
                                     "StartupTest", temporary],
                                    capture_output=True, text=True, timeout=35)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            print(result.stdout.strip())
            if entrypoint == "CocoaStartupTest":
                settings = folder / "cocoa-settings"
                settings.mkdir()
                window = subprocess.run([*java, "-cp", classpath, entrypoint, str(settings)],
                                        capture_output=True, text=True, timeout=35)
                self.assertEqual(window.returncode, 0, window.stdout + window.stderr)
                print(window.stdout.strip())

    def test_shipped_startup_assets_and_hooks(self):
        matrix = json.loads((ROOT / "mod/brackets.json").read_text())
        for bracket in matrix["brackets"]:
            with self.subTest(version=bracket["key"]):
                self.assertEqual(len([o for o in bracket["overlays"] if o.startswith("loading-")]), 1)
                with zipfile.ZipFile(ROOT / f"assets/jars/cubeon-client-1.0.0+mc{bracket['key']}.jar") as jar:
                    self.assertEqual(jar.read("assets/cubeon-client/textures/gui/startup-logo.png"),
                                     (ROOT / "assets/icon_32.png").read_bytes())
                    if bracket["key"] == "1.21.11" or STARTUP_PIXELS in jar.namelist():
                        self.assertEqual(jar.read(STARTUP_PIXELS), (MAIN / "resources" / STARTUP_PIXELS).read_bytes())
                        startup = jar.read("com/cubeon/client/ui/StartupUi.class")
                        self.assertNotIn(b"javax/imageio", startup)
                        self.assertNotIn(b"java/awt", startup)
                    mixins = json.loads(jar.read("cubeon-client.mixins.json"))["client"]
                    self.assertIn("StartupLoadingMixin", mixins)
                    self.assertIn("GuiScaleDefaultMixin", mixins)


PROBE = r'''
package probe;
import com.cubeon.client.hud.screen.*;
import com.cubeon.client.ui.FriendsPanel;
import com.mojang.blaze3d.platform.InputConstants;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.minecraft.client.KeyMapping;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.client.input.MouseButtonInfo;
import java.lang.reflect.*;
public class StartupProbe implements ClientModInitializer {
    final boolean friendsSend = Boolean.getBoolean("probe.friendsSend");
    int stage,ticks;
    static void check(boolean ok,String why) { if(!ok) throw new AssertionError(why); }
    static Field field(Class<?> type, String name) throws Exception {
        Field field = type.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }
    static void checkChatSend(FriendsChatScreen screen) throws Exception {
        var panel = (FriendsPanel) field(FriendsChatScreen.class, "panel").get(screen);
        var input = (EditBox) field(FriendsChatScreen.class, "input").get(screen);
        field(FriendsPanel.class, "peer").set(panel, "ProbeFriend");
        for (int key : new int[] {InputConstants.KEY_RETURN, InputConstants.KEY_NUMPADENTER}) {
            String draft = "Draft from key " + key;
            input.setValue(draft);
            check(screen.keyPressed(new KeyEvent(key, 0, 0)), "Friends consumes Enter");
            check(panel.draft().equals(draft) && input.getValue().equals(draft), "Enter sends through the panel and keeps the offline draft");
        }
        String draft = "Draft from Send button";
        input.setValue(draft);
        int x = panel.inputX() + panel.inputWidth() + 28, y = panel.inputY();
        check(panel.hit(x, y) == FriendsPanel.SEND, "Mouse probe is over Send");
        var click = new MouseButtonEvent(x, y, new MouseButtonInfo(InputConstants.MOUSE_BUTTON_LEFT, 0));
        check(screen.mouseClicked(click, false), "Friends consumes the Send click");
        check(panel.draft().equals(draft) && input.getValue().equals(draft), "Send click keeps the offline draft");
    }
    public void onInitializeClient() {
        ClientTickEvents.END_CLIENT_TICK.register(mc -> {
            if(mc.gui.overlay()!=null || mc.gui.screen()==null) return;
            try {
                if(stage==0 && !friendsSend) {
                    check(mc.options.guiScale().get()==Integer.getInteger("probe.scale",2),"Saved/default GUI scale");
                    check(mc.options.cutoutLeaves().get()==Boolean.getBoolean("probe.leaves"),"Saved/default see-through leaves");
                    KeyMapping menu=KeyMapping.get("key.cubeon-client.open_menu");
                    check(menu!=null&&menu.getDefaultKey().getValue()==InputConstants.KEY_RSHIFT,"Right Shift default registered");
                    Field key=KeyMapping.class.getDeclaredField("key"); key.setAccessible(true);
                    check(((InputConstants.Key)key.get(menu)).getValue()==Integer.getInteger("probe.key",InputConstants.KEY_RSHIFT),"Actual loaded key binding");
                    // Saved choices survive a native reload of Options, too.
                    mc.options.guiScale().set(3); mc.options.cutoutLeaves().set(true); mc.options.save();
                    mc.options.guiScale().set(2); mc.options.cutoutLeaves().set(false); mc.options.load();
                    check(mc.options.guiScale().get()==3&&mc.options.cutoutLeaves().get(),"Player changes survive native save/load");
                    mc.options.guiScale().set(2);
                    mc.gui.setScreen(new CubeonHudMenuScreen());
                    System.out.println("CUBEON_NATIVE_MENU_READY"); stage=1;ticks=0;
                } else if(stage==0 || (stage==1 && ++ticks>=60)) {
                    mc.gui.setScreen(new FriendsChatScreen(mc.gui.screen()));
                    System.out.println("CUBEON_NATIVE_CHAT_READY");stage=2;ticks=0;
                } else if(stage==2 && ++ticks>=60) {
                    if (friendsSend) {
                        checkChatSend((FriendsChatScreen) mc.gui.screen());
                        System.out.println("CUBEON_NATIVE_CHAT_SEND_PASS");
                    }
                    System.out.println("CUBEON_STARTUP_NATIVE_PASS");mc.stop();stage=3;
                }
            } catch(Throwable error) {
                System.out.println("CUBEON_STARTUP_NATIVE_FAIL "+error);error.printStackTrace();mc.stop();stage=3;
            }
        });
    }
}
'''
NATIVE_MIXIN = r'''
package probe.mixin;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.screens.LoadingOverlay;
import org.spongepowered.asm.mixin.*;
import org.spongepowered.asm.mixin.injection.*;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;
@Mixin(LoadingOverlay.class)
public abstract class LoadingProbe {
    @Shadow @Final private boolean fadeIn;
    @Unique private boolean probe$seen;
    @Inject(method="extractRenderState",at=@At("TAIL"),require=1)
    private void probe$startup(GuiGraphicsExtractor graphics,int x,int y,float delta,CallbackInfo ci) {
        if(!fadeIn&&!probe$seen) { probe$seen=true;System.out.println("CUBEON_NATIVE_STARTUP_FRAME"); }
    }
}
'''


def native(args):
    from minecraft_launcher_lib.command import get_minecraft_command
    from PIL import ImageGrab
    game = args.minecraft_dir
    api = args.fabric_api
    java = Path.home() / "jdks/jdk-25.0.4.1+1/bin"
    output = ROOT / "archive/ui-captures/client-pixel"
    if args.friends_send:
        output /= "friends-send"
    output.mkdir(parents=True, exist_ok=True)
    display = subprocess.Popen(["Xvfb", "-displayfd", "1", "-screen", "0", "1000x700x24", "-nolisten", "tcp"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    number = display.stdout.readline().strip()
    assert number.isdigit(), "Xvfb did not start"
    env = dict(os.environ, DISPLAY=":" + number, WAYLAND_DISPLAY="")
    try:
        with tempfile.TemporaryDirectory(prefix="cubeon-startup-native-") as temporary:
            base = Path(temporary)
            classes = base / "classes"
            classes.mkdir()
            api_classes = base / "api"
            api_classes.mkdir()
            with zipfile.ZipFile(api) as jar:
                for entry in jar.namelist():
                    if entry.endswith(".jar"):
                        (api_classes / Path(entry).name).write_bytes(jar.read(entry))
            client = ROOT / "assets/jars/cubeon-client-1.0.0+mc26.3.jar"
            cp = os.pathsep.join(map(str, [game / "versions/26.3/26.3.jar", client,
                                          *sorted((game / "libraries").rglob("*.jar")), *api_classes.glob("*.jar")]))
            sources = [base / "StartupProbe.java", base / "LoadingProbe.java"]
            sources[0].write_text(PROBE)
            sources[1].write_text(NATIVE_MIXIN)
            subprocess.run([str(java / "javac"), "-proc:none", "--release", "17", "-cp", cp,
                            "-d", str(classes), *map(str, sources)], check=True, timeout=60)
            probe = base / "startup-probe.jar"
            with zipfile.ZipFile(probe, "w") as jar:
                for file in classes.rglob("*.class"):
                    jar.write(file, file.relative_to(classes).as_posix())
                jar.writestr("fabric.mod.json", json.dumps({"schemaVersion": 1, "id": "startup_probe", "version": "1",
                              "environment": "client", "entrypoints": {"client": ["probe.StartupProbe"]},
                              "mixins": ["startup-probe.mixins.json"]}))
                jar.writestr("startup-probe.mixins.json", json.dumps({"required": True, "package": "probe.mixin",
                              "compatibilityLevel": "JAVA_17", "client": ["LoadingProbe"]}))
            cases = [("defaults", "key_cubeon-client.open_menu:key.keyboard.k\n", 2, False, None),
                     ("saved-auto", "guiScale:0\ncutoutLeaves:true\nkey_cubeon-client.open_menu:key.keyboard.g\n", 0, True, 10),
                     ("saved-scale", "guiScale:3\ncutoutLeaves:false\n", 3, False, None)]
            if args.friends_send:
                cases = cases[:1]
            for name, saved, scale, leaves, key in cases:
                work = base / name
                mods = work / "mods"
                mods.mkdir(parents=True)
                for source in (client, api, probe):
                    shutil.copyfile(source, mods / source.name)
                sodium = Path.home() / ".cubeon_minecraft/cache/downloads/mods/sodium-fabric-0.9.3-beta.5+mc26.3.jar"
                if sodium.is_file():
                    shutil.copyfile(sodium, mods / sodium.name)
                (work / "options.txt").write_text(saved + "maxFps:60\nenableVsync:false\nonboardAccessibility:false\n")
                flags = ["-Xmx1536M", "-Xms256M", f"-Dprobe.scale={scale}", f"-Dprobe.leaves={str(leaves).lower()}"]
                if args.friends_send:
                    # An empty home keeps the probe disconnected from the real launcher bridge.
                    flags.extend(("-Dprobe.friendsSend=true", f"-Duser.home={work}"))
                if key is not None:
                    flags.append(f"-Dprobe.key={key}")
                command = get_minecraft_command("fabric-loader-0.20.1-26.3", str(game), {
                    "username": "StartupProbe", "uuid": "5f5e020167373e67b59baa2682e55583", "token": "0",
                    "executablePath": str(java / "java"), "gameDirectory": str(work), "jvmArguments": flags,
                    "customResolution": True, "resolutionWidth": "960", "resolutionHeight": "640"})
                log = output / f"{name}.log"
                with log.open("w") as stream:
                    process = subprocess.Popen(command, cwd=work, env=env, stdout=stream, stderr=subprocess.STDOUT)
                    deadline = time.monotonic() + 90
                    seen = set()
                    try:
                        while process.poll() is None and time.monotonic() < deadline:
                            content = log.read_text(errors="replace")
                            if name == "defaults":
                                for marker, image_name in [("CUBEON_NATIVE_STARTUP_FRAME", "startup"),
                                                           ("CUBEON_NATIVE_MENU_READY", "menu"),
                                                           ("CUBEON_NATIVE_CHAT_READY", "chat")]:
                                    if marker in content and marker not in seen:
                                        # Give menu extraction one frame; startup already has a native frame.
                                        if image_name != "startup":
                                            time.sleep(.25)
                                        ImageGrab.grab(xdisplay=env["DISPLAY"]).save(output / f"{image_name}.png")
                                        seen.add(marker)
                            time.sleep(.1)
                        assert process.poll() is not None, f"Native probe timed out: {log}"
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            process.wait(timeout=10)
                content = log.read_text(errors="replace")
                assert process.returncode == 0 and "CUBEON_STARTUP_NATIVE_PASS" in content, f"Native probe failed: {log}"
                assert "CUBEON_NATIVE_STARTUP_FRAME" in content, f"No real startup frame: {log}"
                if args.friends_send:
                    assert "CUBEON_NATIVE_CHAT_SEND_PASS" in content, f"Friends send controls did not run: {log}"
                    print("Fabric 26.3 Friends Return, keypad Enter, and Send passed with offline drafts intact", flush=True)
                else:
                    print(f"{name}: real Fabric + Sodium defaults, saved options, Right Shift, startup, menu and chat passed", flush=True)
    finally:
        display.terminate()
        display.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--native", action="store_true")
    mode.add_argument("--friends-send", action="store_true", help="Exercise the Friends send controls in real Fabric 26.3")
    parser.add_argument("--minecraft-dir", type=Path, default=Path.home() / ".cubeon_minecraft/instances/.runtime")
    parser.add_argument("--fabric-api", type=Path, default=Path.home() / ".cubeon_minecraft/instances/26.3-Fabric/minecraft/mods/fabric-api-0.166.2+26.3.jar")
    args, rest = parser.parse_known_args()
    if args.native or args.friends_send:
        native(args)
    else:
        unittest.main(argv=[__file__, *rest])
