"""Run the real Yarn cosmetic renderers with hidden/decorated player name tags.

The game-facing objects are small draw-recording fixtures; catalogue, selection,
geometry and each complete renderer are production Java sources. Gradle builds
separately validate Minecraft's actual API. No window or network is needed.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / 'mod/src/main/java'
PACKAGE = 'com/cubeon/client/cosmetics/'
OVERLAYS = ('1.21.2', '1.21.5', '1.21.9', '1.21.11', '26')

FIXTURES = {
    "com/cubeon/client/hud/CubeonHudConfig.java": '''
package com.cubeon.client.hud;
public class CubeonHudConfig {
    private static final CubeonHudConfig CONFIG = new CubeonHudConfig();
    public boolean cosmeticAnimations = true;
    public boolean wingDepth = true;
    public boolean showOtherCosmetics = false;
    public static CubeonHudConfig get() { return CONFIG; }
}
''',
    'net/minecraft/client/MinecraftClient.java': '''
package net.minecraft.client;
public class MinecraftClient {
    public static MinecraftClient instance = new MinecraftClient();
    public static MinecraftClient getInstance() { return instance; }
    public net.minecraft.entity.player.PlayerEntity player = new net.minecraft.entity.player.PlayerEntity(42, "Local");
    public World world = new World();
    public static class World {
        public net.minecraft.entity.player.PlayerEntity peer = new net.minecraft.entity.player.PlayerEntity(99, "Remote");
        public Object getEntityById(int id) { return id == 42 ? instance.player : id == 99 ? peer : null; }
    }
}''',
    'net/minecraft/entity/player/PlayerEntity.java': '''
package net.minecraft.entity.player;
public class PlayerEntity {
    public final int id; public final String name;
    public boolean invisible, spectator; public double distance;
    public PlayerEntity(int id, String name) { this.id=id; this.name=name; }
    public int getId(){return id;}
    public Name getName(){return new Name(name);}
    public record Name(String value){public String getString(){return value;}}
    public boolean isInvisible(){return invisible;}
    public boolean isSpectator(){return spectator;}
    public boolean isSprinting(){return false;}
    public boolean isFallFlying(){return false;}
    public double squaredDistanceTo(PlayerEntity other){return distance;}
    public net.minecraft.util.math.Vec3d getVelocity(){return new net.minecraft.util.math.Vec3d();}
}''',
    'net/minecraft/client/render/entity/state/PlayerEntityRenderState.java': '''
package net.minecraft.client.render.entity.state;
public class PlayerEntityRenderState { public int id; public Object displayName; public float age = 80; public boolean isGliding; }
''',
    'net/minecraft/util/math/Vec3d.java': '''
package net.minecraft.util.math;
public class Vec3d { public double horizontalLength() { return 0; } }
''',
    'net/minecraft/client/util/math/MatrixStack.java': '''
package net.minecraft.client.util.math;
public class MatrixStack {
    public int depth;
    private Entry value = new Entry(0, 0, 0, 0);
    private final java.util.ArrayDeque<Entry> saved = new java.util.ArrayDeque<>();
    public void push() { saved.push(value); depth++; }
    public void pop() { value = saved.pop(); depth--; }
    public void translate(float x, float y, float z) {
        double c = Math.cos(value.pitch), s = Math.sin(value.pitch);
        value = new Entry(value.x + x, value.y + (float)(c*y-s*z),
                          value.z + (float)(s*y+c*z), value.pitch);
    }
    public void rotateX(float pitch) { value = new Entry(value.x, value.y, value.z, value.pitch + pitch); }
    public Entry peek() { return value; }
    public record Entry(float x, float y, float z, float pitch) {
        public float[] point(float px, float py, float pz) {
            double c = Math.cos(pitch), s = Math.sin(pitch);
            return new float[]{x + px, y + (float)(c*py-s*pz), z + (float)(s*py+c*pz)};
        }
    }
}''',
    'net/minecraft/client/render/entity/model/PlayerEntityModel.java': '''
package net.minecraft.client.render.entity.model;
import net.minecraft.client.util.math.MatrixStack;
public class PlayerEntityModel {
    public Body body = new Body();
    public Part head = new Part(0, 0), rightArm = new Part(-5, 2),
                leftLeg = new Part(1.9f, 12), rightLeg = new Part(-1.9f, 12);
    public static class Part {
        public static float leftPitch, rightPitch;
        public final float x, y;
        public Part(float x, float y) { this.x=x; this.y=y; }
        public void rotate(MatrixStack matrices) { applyTransform(matrices); }
        public void applyTransform(MatrixStack matrices) {
            matrices.translate(x/16, y/16, 0);
            if (y == 12) matrices.rotateX(x > 0 ? leftPitch : rightPitch);
        }
    }
    public static class Body {
        public static float y, z, pitch;
        public void rotate(MatrixStack matrices) { applyTransform(matrices); }
        public void applyTransform(MatrixStack matrices) {
            matrices.translate(0, y / 16, z / 16); matrices.rotateX(pitch);
        }
    }
}''',
    'net/minecraft/client/render/entity/feature/FeatureRendererContext.java': '''
package net.minecraft.client.render.entity.feature;
public interface FeatureRendererContext<S, M> { M getModel(); }
''',
    'net/minecraft/client/render/entity/PlayerEntityRenderer.java': '''
package net.minecraft.client.render.entity;
import net.minecraft.client.render.entity.feature.FeatureRendererContext;
import net.minecraft.client.render.entity.model.PlayerEntityModel;
import net.minecraft.client.render.entity.state.PlayerEntityRenderState;
public class PlayerEntityRenderer implements FeatureRendererContext<PlayerEntityRenderState, PlayerEntityModel> {
    public PlayerEntityModel getModel() { return new PlayerEntityModel(); }
}''',
    'net/minecraft/client/render/entity/feature/FeatureRenderer.java': '''
package net.minecraft.client.render.entity.feature;
import net.minecraft.client.util.math.MatrixStack;
import net.minecraft.client.render.VertexConsumerProvider;
import net.minecraft.client.render.command.OrderedRenderCommandQueue;
public class FeatureRenderer<S, M> {
    private final FeatureRendererContext<S, M> context;
    public FeatureRenderer(FeatureRendererContext<S, M> context) { this.context = context; }
    public M getContextModel() { return context.getModel(); }
    public void render(MatrixStack matrices, VertexConsumerProvider output, int light, S state, float a, float b) {}
    public void render(MatrixStack matrices, OrderedRenderCommandQueue output, int light, S state, float a, float b) {}
}''',
    'net/minecraft/util/Identifier.java': '''
package net.minecraft.util;
public record Identifier(String path) {
    public static Identifier of(String namespace, String path) { return new Identifier(path); }
}''',
    'net/minecraft/client/render/RenderLayer.java': '''
package net.minecraft.client.render;
import net.minecraft.util.Identifier;
public record RenderLayer(Identifier texture, boolean translucent) {
    public static RenderLayer getEntityCutoutNoCull(Identifier texture) { return new RenderLayer(texture, false); }
    public static RenderLayer getEntityTranslucentEmissive(Identifier texture, boolean outline) {
        if (outline) throw new AssertionError("The halo must not render an entity outline");
        return new RenderLayer(texture, true);
    }
}''',
    'net/minecraft/client/render/RenderLayers.java': '''
package net.minecraft.client.render;
import net.minecraft.util.Identifier;
public class RenderLayers {
    public static RenderLayer entityCutoutNoCull(Identifier texture) { return RenderLayer.getEntityCutoutNoCull(texture); }
    public static RenderLayer entityTranslucentEmissive(Identifier texture, boolean outline) {
        return RenderLayer.getEntityTranslucentEmissive(texture, outline);
    }
}''',
    'net/minecraft/client/render/OverlayTexture.java': '''
package net.minecraft.client.render;
public class OverlayTexture { public static final int DEFAULT_UV = 0; }
''',
    'net/minecraft/client/render/VertexConsumer.java': '''
package net.minecraft.client.render;
import net.minecraft.client.util.math.MatrixStack;
import probe.Draws;
public class VertexConsumer {
    public VertexConsumer vertex(MatrixStack.Entry entry, float x, float y, float z) { Draws.vertices++; Draws.points.add(entry.point(x, y, z)); return this; }
    public VertexConsumer color(int r, int g, int b, int a) { Draws.alphas.add(a); return this; }
    public VertexConsumer texture(float u, float v) { return this; }
    public VertexConsumer overlay(int value) { return this; }
    public VertexConsumer light(int value) { Draws.lights.add(value); return this; }
    public VertexConsumer normal(MatrixStack.Entry entry, float x, float y, float z) { return this; }
}''',
    'net/minecraft/client/render/VertexConsumerProvider.java': '''
package net.minecraft.client.render;
import probe.Draws;
public class VertexConsumerProvider {
    public VertexConsumer getBuffer(RenderLayer layer) {
        Draws.textures.add(layer.texture().path()); Draws.translucent.add(layer.translucent()); return new VertexConsumer();
    }
}''',
    'net/minecraft/client/render/command/OrderedRenderCommandQueue.java': '''
package net.minecraft.client.render.command;
import net.minecraft.client.render.*;
import net.minecraft.client.util.math.MatrixStack;
import probe.Draws;
public class OrderedRenderCommandQueue {
    private int order;
    public OrderedRenderCommandQueue getBatchingQueue(int order) {
        var batch = new OrderedRenderCommandQueue();
        batch.order = order;
        return batch;
    }
    public interface Geometry { void draw(MatrixStack.Entry entry, VertexConsumer consumer); }
    public void submitCustom(MatrixStack matrices, RenderLayer layer, Geometry geometry) {
        Draws.orders.add(order);
        Draws.textures.add(layer.texture().path()); Draws.translucent.add(layer.translucent()); geometry.draw(matrices.peek(), new VertexConsumer());
    }
}''',
    'probe/Draws.java': '''
package probe;
import java.util.*;
public class Draws {
    public static List<String> textures = new ArrayList<>();
    public static List<Boolean> translucent = new ArrayList<>();
    public static int vertices;
    public static List<float[]> points = new ArrayList<>();
    public static List<Integer> lights = new ArrayList<>(), alphas = new ArrayList<>(), orders = new ArrayList<>();
}
''',
    'probe/RendererTest.java': r'''
package probe;
import com.cubeon.client.cosmetics.*;
import java.lang.reflect.*;
import java.nio.file.*;
import java.util.*;
import net.minecraft.client.MinecraftClient;
import net.minecraft.client.render.entity.PlayerEntityRenderer;
import net.minecraft.client.render.entity.state.PlayerEntityRenderState;
import net.minecraft.client.util.math.MatrixStack;

public class RendererTest {
    static final java.util.concurrent.atomic.AtomicInteger requests = new java.util.concurrent.atomic.AtomicInteger();
    static final java.util.concurrent.atomic.AtomicInteger responseStatus = new java.util.concurrent.atomic.AtomicInteger(200);
    static final java.util.concurrent.CountDownLatch started = new java.util.concurrent.CountDownLatch(1);
    static final java.util.concurrent.CountDownLatch release = new java.util.concurrent.CountDownLatch(1);
    static final List<String> BOTH = List.of("textures/cosmetics/back_void_wings.png",
                                            "textures/cosmetics/shoulder_star_owl.png");
    static Object renderer;
    static Method render;
    static void checkMathGlyphs(String itemId) throws Exception {
        var state = new PlayerEntityRenderState();
        state.id = 42;
        var pose = new MatrixStack();
        var output = render.getParameterTypes()[1].getConstructor().newInstance();
        Draws.textures.clear();
        Draws.translucent.clear();
        Draws.lights.clear();
        Draws.points.clear();
        Draws.vertices = 0;
        var item = CosmeticCatalog.get().get(itemId);
        render.invoke(renderer, pose, output, 9, state, 0f, 0f);
        if (!Draws.textures.equals(List.of("textures/cosmetics/" + item.texture))
                || !Draws.translucent.equals(List.of(false)) || Draws.vertices != 216 * 4
                || Draws.lights.stream().anyMatch(light -> light != 0xF000F0) || pose.depth != 0)
            throw new AssertionError("Math Aura needs exactly one full-bright pass with all 108 glyphs");
    }
    static void checkGlow(String itemId, boolean fullbright, boolean soft) throws Exception {
        PlayerEntityRenderState state = new PlayerEntityRenderState(); state.id=42;
        MatrixStack pose = new MatrixStack();
        Object output=render.getParameterTypes()[1].getConstructor().newInstance();
        Draws.textures.clear();Draws.lights.clear();Draws.points.clear();Draws.vertices=0;
        Draws.translucent.clear();Draws.alphas.clear();Draws.orders.clear();
        render.invoke(renderer,pose,output,9,state,0f,0f);
        var item = CosmeticCatalog.get().get(itemId);
        var base = "textures/cosmetics/" + item.texture;
        var mask = "textures/cosmetics/" + item.emissiveTexture;
        boolean twoPasses = fullbright || soft;
        if (!Draws.textures.equals(twoPasses ? List.of(base, mask) : List.of(base, mask, mask))
                || !Draws.translucent.equals(twoPasses ? List.of(false, true) : List.of(false, false, true)))
            throw new AssertionError("Expected the halo to blend the emissive mask over the cutout passes");
        if (soft && !Draws.orders.isEmpty() && !Draws.orders.equals(List.of(0, 1)))
            throw new AssertionError("The queued renderer must blend the authored light after the base");
        int count = CosmeticGeometry.quads(item, CosmeticCatalog.get().anchorX(item.slot)).size() * 4;
        int haloStart = fullbright ? count : 2 * count;
        int samples = soft ? 0 : 8;
        if (Draws.vertices != haloStart + samples * count)
            throw new AssertionError("Unexpected repeated geometry for the glow atlas");
        for(int i=0;i<Draws.lights.size();i++) if(Draws.lights.get(i)!=(!fullbright&&i<count?9:0xF000F0))
            throw new AssertionError("Glow did not use full-bright lighting");
        for(int i=0;!fullbright && i<count;i++) if(!Arrays.equals(Draws.points.get(i),Draws.points.get(i+count)))
            throw new AssertionError("Glow detached from its animated surface");
        for (int start = 0; start < count; start += 4) {
            for (int sample = 0; sample < samples; sample++) {
                int index = haloStart + start * samples + sample * 4;
                for (int i = 0; i < 4; i++) {
                    var point = Draws.points.get(start + i);
                    var shifted = Draws.points.get(index + i);
                    var opposite = Draws.points.get(haloStart + start * samples + (sample ^ 1) * 4 + i);
                    double distance = 0;
                    for (int axis = 0; axis < 3; axis++) {
                        double delta = shifted[axis] - point[axis];
                        distance += delta * delta;
                        if (Math.abs(delta + opposite[axis] - point[axis]) > 1e-5)
                            throw new AssertionError("The halo must spread symmetrically around the posed quad");
                    }
                    double radius = sample < 4 ? 0.35 : 0.80;
                    int alpha = Draws.alphas.get(index + i);
                    if (Math.abs(Math.sqrt(distance) - radius / 16) > 1e-5
                            || alpha <= 0 || alpha >= 255
                            || sample >= 4 && alpha >= Draws.alphas.get(index - 16 + i))
                        throw new AssertionError("The halo must extend past the source and fade outward");
                }
            }
        }
        if(pose.depth!=0) throw new AssertionError("Glow leaked the native pose");
    }
    static void checkFeet(String itemId) throws Exception {
        var item = CosmeticCatalog.get().get(itemId);
        var part = net.minecraft.client.render.entity.model.PlayerEntityModel.Part.class;
        for (float stride : new float[] {0, .65f, -1.1f}) {
            part.getField("leftPitch").setFloat(null, stride);
            part.getField("rightPitch").setFloat(null, -stride);
            for (boolean motion : new boolean[] {true, false}) {
                com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations = motion;
                PlayerEntityRenderState state = new PlayerEntityRenderState(); state.id=42;
                MatrixStack pose = new MatrixStack();
                Object output = render.getParameterTypes()[1].getConstructor().newInstance();
                Draws.textures.clear(); Draws.points.clear(); Draws.vertices=0;
                render.invoke(renderer, pose, output, 0, state, 0f, 0f);
                int index=0;
                for (String leg : List.of("left_leg", "right_leg")) {
                    float pitch = "left_leg".equals(leg) ? stride : -stride;
                    double c=Math.cos(pitch), s=Math.sin(pitch);
                    for (var quad : CosmeticGeometry.quads(item,0)) {
                        if (!leg.equals(quad.motion)) continue;
                        for (int vertex=0;vertex<4;vertex++) {
                            float y=(quad.y[vertex]-12)/16, z=quad.z[vertex]/16;
                            float[] expected={quad.x[vertex]/16,12/16f+(float)(c*y-s*z),(float)(s*y+c*z)};
                            float[] actual=Draws.points.get(index++);
                            for(int axis=0;axis<3;axis++) if(Math.abs(actual[axis]-expected[axis])>.00001f)
                                throw new AssertionError("Shoe did not follow " + leg + " stride=" + stride);
                        }
                    }
                }
                if(index!=Draws.vertices || pose.depth!=0) throw new AssertionError("Duplicate shoe geometry or leaked leg pose");
            }
        }
    }
    static void check(int id, Object name, List<String> expected) throws Exception {
        PlayerEntityRenderState state = new PlayerEntityRenderState();
        state.id = id; state.displayName = name;
        MatrixStack pose = new MatrixStack();
        Object output = render.getParameterTypes()[1].getConstructor().newInstance();
        Draws.textures.clear(); Draws.points.clear(); Draws.vertices = 0;
        render.invoke(renderer, pose, output, 0, state, 0.0f, 0.0f);
        if (!Draws.textures.equals(expected) || (Draws.vertices > 0) != !expected.isEmpty()) {
            throw new AssertionError("id=" + id + " name=" + name + " drew " + Draws.textures);
        }
        if (pose.depth != 0) throw new AssertionError("Leaked body transform");
        boolean replaced = CosmeticElytra.consume(state);
        boolean wings = expected.stream().anyMatch(texture -> texture.contains("_wings"));
        if (replaced != wings) throw new AssertionError("Elytra fallback failed for id=" + id + " " + expected);
        if (CosmeticElytra.consume(state)) throw new AssertionError("Replacement must be consumed only once");
        if (!expected.isEmpty()) {
            int vertex = 0;
            var catalog = CosmeticCatalog.get();
            var body = net.minecraft.client.render.entity.model.PlayerEntityModel.Body.class;
            float offsetY = body.getField("y").getFloat(null) / 16;
            float offsetZ = body.getField("z").getFloat(null) / 16;
            float pitch = body.getField("pitch").getFloat(null);
            double c = Math.cos(pitch), sin = Math.sin(pitch);
            for (String idKey : List.of("back_void_wings", "shoulder_star_owl")) {
                var item = catalog.get(idKey).forWingDepth(com.cubeon.client.hud.CubeonHudConfig.get().wingDepth);
                var posed = new CosmeticAnimation.PosedQuad();
                var animation = com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations
                        ? CosmeticAnimation.sample(state.age / 20, 0, false).forItem(item) : null;
                for (var quad : CosmeticGeometry.quads(item, catalog.anchorX(item.slot))) {
                    posed.set(quad, animation);
                    for (int i = 0; i < 4; i++) {
                        float x = posed.x[i] / 16, y = posed.y[i] / 16, z = posed.z[i] / 16;
                        float[] wanted = {x, offsetY + (float)(c*y-sin*z), offsetZ + (float)(sin*y+c*z)};
                        float[] actual = Draws.points.get(vertex++);
                        for (int axis = 0; axis < 3; axis++) {
                            if (Math.abs(actual[axis] - wanted[axis]) > 0.00001F)
                                throw new AssertionError("Misplaced " + idKey + " vertex on axis " + axis
                                        + ": " + actual[axis] + " expected " + wanted[axis]);
                        }
                    }
                }
            }
            if (vertex != Draws.points.size()) throw new AssertionError("Unexpected geometry");
        }
    }
    static void settled(String key) throws Exception {
        var field = RemoteCosmetics.class.getDeclaredField("CACHE"); field.setAccessible(true);
        long deadline = System.nanoTime() + 2_000_000_000L;
        while (System.nanoTime() < deadline) {
            synchronized (RemoteCosmetics.class) {
                Object entry = ((java.util.Map<?,?>)field.get(null)).get(key.toLowerCase(java.util.Locale.ROOT));
                if (entry != null) {
                    var pending = entry.getClass().getDeclaredMethod("pending"); pending.setAccessible(true);
                    if (!(boolean)pending.invoke(entry)) return;
                }
            }
            Thread.sleep(2);
        }
        throw new AssertionError("Peer lookup did not settle: " + key);
    }
    public static void main(String[] args) throws Exception {
        var testClock = new java.util.concurrent.atomic.AtomicLong(1_000_000_000L);
        var clockField = RemoteCosmetics.class.getDeclaredField("clock"); clockField.setAccessible(true);
        clockField.set(null, (java.util.function.LongSupplier)testClock::get);
        java.net.URL.setURLStreamHandlerFactory(protocol -> !protocol.equals("https") ? null : new java.net.URLStreamHandler() {
            protected java.net.URLConnection openConnection(java.net.URL url) {
                if (!url.getHost().equals("cubeon-skins.hamza-457-shahbaz.workers.dev")
                        || !url.getPath().startsWith("/cosmetics/") || !url.getPath().endsWith(".json"))
                    throw new AssertionError("Unexpected network target");
                return new java.net.HttpURLConnection(url) {
                    public void connect(){} public void disconnect(){} public boolean usingProxy(){return false;}
                    public int getResponseCode() {
                        requests.incrementAndGet(); started.countDown();
                        try { if(!release.await(5,java.util.concurrent.TimeUnit.SECONDS))throw new AssertionError("Render waited for network"); }
                        catch(InterruptedException error){throw new RuntimeException(error);}
                        return responseStatus.get();
                    }
                    public String getHeaderField(String name){return name.equals("Retry-After") ? "3600" : null;}
                    public java.io.InputStream getInputStream(){return new java.io.ByteArrayInputStream(
                        "{\"back\":\"back_void_wings\",\"shoulder\":\"shoulder_star_owl\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8));}
                };
            }
        });
        CosmeticSelection.bind(Path.of(args[0]));
        String selection = Files.readString(Path.of(args[0]));
        if (!"back_void_wings".equals(CosmeticSelection.selectedWing()))
            throw new AssertionError("Equipped wing rig must enable N");
        Files.writeString(Path.of(args[0]), selection.replace("back_void_wings", "back_void_wings_small"));
        CosmeticSelection.bind(Path.of(args[0]));
        if (CosmeticSelection.selectedWing() != null)
            throw new AssertionError("Small wings must completely ignore N");
        Files.writeString(Path.of(args[0]), selection.replace("back_void_wings", "back_gear_pack"));
        CosmeticSelection.bind(Path.of(args[0]));
        if (CosmeticSelection.selectedWing() != null) throw new AssertionError("Pack must not enable N");
        Files.writeString(Path.of(args[0]), selection);
        CosmeticSelection.bind(Path.of(args[0]));
        // A delayed filesystem worker must not hold up frame snapshots.
        var readerField = CosmeticSelection.class.getDeclaredField("READER");
        readerField.setAccessible(true);
        var reader = (java.util.concurrent.ExecutorService) readerField.get(null);
        var diskStarted = new java.util.concurrent.CountDownLatch(1);
        var diskRelease = new java.util.concurrent.CountDownLatch(1);
        reader.execute(() -> {
            diskStarted.countDown();
            try { diskRelease.await(5, java.util.concurrent.TimeUnit.SECONDS); }
            catch (InterruptedException error) { throw new RuntimeException(error); }
        });
        if (!diskStarted.await(2, java.util.concurrent.TimeUnit.SECONDS)) throw new AssertionError("Reader never started");
        Files.writeString(Path.of(args[0]), "{}");
        Thread.sleep(260);
        long frameStart = System.nanoTime();
        for (int frame = 0; frame < 1000; frame++) {
            if (!"back_void_wings".equals(CosmeticSelection.snapshot().back()))
                throw new AssertionError("Frame did not retain snapshot during delayed read");
        }
        if (System.nanoTime() - frameStart > 100_000_000L) throw new AssertionError("Snapshots waited for storage");
        diskRelease.countDown();
        reader.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
        if (!CosmeticSelection.snapshot().empty()) throw new AssertionError("Async settings were not published");
        Files.writeString(Path.of(args[0]), selection);
        CosmeticSelection.bind(Path.of(args[0]));
        Class<?> type = Class.forName("com.cubeon.client.cosmetics.CosmeticFeatureRenderer");
        renderer = type.getConstructor(PlayerEntityRenderer.class).newInstance(new PlayerEntityRenderer());
        type.getMethod("enableElytraReplacement").invoke(renderer);
        render = Arrays.stream(type.getDeclaredMethods()).filter(m -> m.getName().equals("render")
                 && !m.isBridge()).findFirst().orElseThrow();
        check(42, null, BOTH);                       // F5 hides our own name tag.
        check(42, "[Team] Player", BOTH);            // Team/decorated text is irrelevant.
        check(99, "Player", List.of());              // Equal labels must not dress another player.
        check(99, null, List.of());
        if(requests.get()!=0)throw new AssertionError("Disabled peer setting must cause no requests");
        com.cubeon.client.hud.CubeonHudConfig.get().showOtherCosmetics=true;
        check(99, null, List.of());                 // Loading returns immediately, never blocks rendering.
        if(!started.await(2,java.util.concurrent.TimeUnit.SECONDS))throw new AssertionError("Peer lookup never started");
        check(42, null, BOTH);                      // Local selection remains instant while network blocks.
        release.countDown();
        long deadline=System.nanoTime()+2_000_000_000L;
        while(RemoteCosmetics.get("Remote").back()==null&&System.nanoTime()<deadline)Thread.sleep(5);
        check(99, "[Team] Decoration", BOTH);       // Authenticated peer selection uses native player name.
        check(99, null, BOTH);
        if(requests.get()!=1)throw new AssertionError("Every frame must reuse one cached response");
        var peer=MinecraftClient.instance.world.peer;
        peer.invisible=true; check(99,null,List.of()); peer.invisible=false;
        peer.spectator=true; check(99,null,List.of()); peer.spectator=false;
        peer.distance=4097; check(99,null,List.of()); peer.distance=0;
        com.cubeon.client.hud.CubeonHudConfig.get().showOtherCosmetics=false;
        check(99,null,List.of());                   // Turning OFF immediately hides previously loaded peers.
        check(42,null,BOTH);
        // Real model-space pose changes: standing body origin is zero, crouch moves
        // it down/back, swimming rotates it around X. Both items must follow.
        var body = net.minecraft.client.render.entity.model.PlayerEntityModel.Body.class;
        body.getField("y").setFloat(null, 3.2F);
        body.getField("z").setFloat(null, 4.0F);
        body.getField("pitch").setFloat(null, 0.5F);
        check(42, null, BOTH);
        body.getField("y").setFloat(null, 0);
        body.getField("z").setFloat(null, 0);
        body.getField("pitch").setFloat(null, (float)-Math.PI / 2);
        check(42, null, BOTH);
        // Off keeps the complete rest mesh visible, including body transforms.
        com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations = false;
        check(42, null, BOTH);
        com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations = true;
        check(42, null, BOTH);
        // Switching depth selects the four-quad mesh and matching texture instantly.
        com.cubeon.client.hud.CubeonHudConfig.get().wingDepth = false;
        var flatTextures = List.of("textures/cosmetics/back_void_wings_flat.png", BOTH.get(1));
        check(42, null, flatTextures);
        int flatCount = Draws.vertices;
        int expectedFlat = 16 + CosmeticGeometry.quads(CosmeticCatalog.get().get("shoulder_star_owl"), -7).size() * 4;
        if (flatCount != expectedFlat) throw new AssertionError("Flat wings must submit only sixteen vertices");
        com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations = false;
        check(42, null, flatTextures);
        com.cubeon.client.hud.CubeonHudConfig.get().cosmeticAnimations = true;
        com.cubeon.client.hud.CubeonHudConfig.get().wingDepth = true;
        check(42, null, BOTH);
        if (Draws.vertices <= flatCount * 10) throw new AssertionError("Depth OFF must reduce geometry work");
        Files.writeString(Path.of(args[0]), "{\"head\":\"store_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkGlow("store_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", false, false);
        Files.writeString(Path.of(args[0]), "{\"head\":\"store_cccccccccccccccccccccccccccccccc\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkGlow("store_cccccccccccccccccccccccccccccccc", false, true);
        Files.writeString(Path.of(args[0]), "{\"aura\":\"aura_fire-aura\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkGlow("aura_fire-aura", true, false);
        Files.writeString(Path.of(args[0]), "{\"aura\":\"aura_math\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkMathGlyphs("aura_math");
        Files.writeString(Path.of(args[0]), "{\"aura\":\"store_dddddddddddddddddddddddddddddddd\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkMathGlyphs("store_dddddddddddddddddddddddddddddddd");
        Files.writeString(Path.of(args[0]), "{\"feet\":\"store_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"}");
        CosmeticSelection.bind(Path.of(args[0]));
        checkFeet("store_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
        MinecraftClient.instance.player = null;
        check(42, null, List.of());                  // Leaving a world is harmless.
        MinecraftClient.instance = null;
        check(42, null, List.of());
        // Drive production expiry with a fake clock; no real-time sleeps for TTLs.
        RemoteCosmetics.context(new Object(), true);
        int before = requests.get();
        RemoteCosmetics.get("Remote"); settled("Remote");
        if (requests.get() != before) throw new AssertionError("World changes must reuse completed lookups");
        for (int minute=1; minute<=120; minute++) {
            testClock.addAndGet(java.util.concurrent.TimeUnit.MINUTES.toNanos(1));
            RemoteCosmetics.context(new Object(), true);
            RemoteCosmetics.get("Remote"); settled("Remote");
        }
        if (requests.get() - before != 24) throw new AssertionError("Two hours need 24 refreshes, not 120: " + (requests.get()-before));
        responseStatus.set(404);
        before = requests.get();
        RemoteCosmetics.get("Unknown"); settled("Unknown");
        for (int minute=1; minute<=120; minute++) {
            testClock.addAndGet(java.util.concurrent.TimeUnit.MINUTES.toNanos(1));
            RemoteCosmetics.get("Unknown"); settled("Unknown");
        }
        if (requests.get() - before != 9) throw new AssertionError("Missing players should cost one lookup plus eight refreshes");
        responseStatus.set(429);
        RemoteCosmetics.get("Limited"); settled("Limited");
        before = requests.get();
        RemoteCosmetics.context(new Object(), false);
        RemoteCosmetics.context(new Object(), true);
        for (int i=0;i<100;i++) RemoteCosmetics.get("Retry"+i);
        if (requests.get() != before) throw new AssertionError("429 must stop the whole request queue across world/setting changes");
        testClock.addAndGet(java.util.concurrent.TimeUnit.HOURS.toNanos(1));
        responseStatus.set(200);
        RemoteCosmetics.get("Recovered"); settled("Recovered");
        if (requests.get()!=before+1 || RemoteCosmetics.get("Recovered").back()==null)
            throw new AssertionError("Peer decorations should recover after service cooldown");
        before = requests.get();
        for(int i=0;i<1000;i++) RemoteCosmetics.get("Flood"+i);
        var cacheField = RemoteCosmetics.class.getDeclaredField("CACHE"); cacheField.setAccessible(true);
        for(int i=0;i<1000;i++) {
            boolean queued;
            synchronized(RemoteCosmetics.class) {
                queued = ((java.util.Map<?,?>)cacheField.get(null)).containsKey("flood"+i);
            }
            if(queued) settled("Flood"+i);
        }
        if(requests.get()-before>39) throw new AssertionError("Distinct-name storms must obey the shared token budget");
        System.out.println("Peer budget: 24 instead of 120 refreshes in two hours; missing-player cache, world reuse and 429 recovery passed.");
        System.out.println("Body poses, player identity, motion OFF, and instant 3D/flat texture/mesh switching passed.");
    }
}''',
}


def native_fixtures():
    """Same recorded geometry/visibility expectations through the Mojang adapter."""
    replacements = {
        'net.minecraft.client.render.entity.model.PlayerEntityModel': 'net.minecraft.client.model.player.PlayerModel',
        'net.minecraft.client.render.entity.state.PlayerEntityRenderState': 'net.minecraft.client.renderer.entity.state.AvatarRenderState',
        'net.minecraft.client.render.entity.PlayerEntityRenderer': 'net.minecraft.client.renderer.entity.AvatarRenderer',
        'net.minecraft.entity.player.PlayerEntity': 'net.minecraft.world.entity.player.Player',
        'net.minecraft.client.util.math.MatrixStack': 'com.mojang.blaze3d.vertex.PoseStack',
        'net.minecraft.client.MinecraftClient': 'net.minecraft.client.Minecraft',
        'net.minecraft.util.math.Vec3d': 'net.minecraft.world.phys.Vec3',
        'CosmeticFeatureRenderer': 'CosmeticRenderLayer',
        'PlayerEntityRenderState': 'AvatarRenderState', 'PlayerEntityModel': 'PlayerModel',
        'PlayerEntityRenderer': 'AvatarRenderer', 'PlayerEntity': 'Player',
        'MinecraftClient': 'Minecraft', 'MatrixStack': 'PoseStack',
        'getEntityById': 'getEntity', 'squaredDistanceTo': 'distanceToSqr',
        'getVelocity': 'getDeltaMovement', 'horizontalLength': 'horizontalDistance',
        'state.age': 'state.ageInTicks', 'instance.world': 'instance.level',
    }

    def adapt(text):
        for before, after in replacements.items():
            text = text.replace(before, after)
        return text

    fixtures = {name: FIXTURES[name] for name in
                ('com/cubeon/client/hud/CubeonHudConfig.java', 'probe/Draws.java')}
    fixtures['net/minecraft/client/Minecraft.java'] = adapt(FIXTURES['net/minecraft/client/MinecraftClient.java']).replace('World world', 'World level')
    fixtures['net/minecraft/world/entity/player/Player.java'] = adapt(FIXTURES['net/minecraft/entity/player/PlayerEntity.java']).replace('package net.minecraft.entity.player;', 'package net.minecraft.world.entity.player;')
    fixtures['net/minecraft/world/phys/Vec3.java'] = 'package net.minecraft.world.phys; public class Vec3 { public double horizontalDistance(){return 0;} }'
    fixtures['com/mojang/blaze3d/vertex/PoseStack.java'] = adapt(FIXTURES['net/minecraft/client/util/math/MatrixStack.java']).replace('package net.minecraft.client.util.math;', 'package com.mojang.blaze3d.vertex;').replace('Entry', 'Pose').replace('void push()', 'void pushPose()').replace('void pop()', 'void popPose()').replace('Pose peek()', 'Pose last()')
    fixtures['net/minecraft/client/model/player/PlayerModel.java'] = adapt(FIXTURES['net/minecraft/client/render/entity/model/PlayerEntityModel.java']).replace('package net.minecraft.client.render.entity.model;', 'package net.minecraft.client.model.player;').replace('applyTransform', 'translateAndRotate')
    fixtures['net/minecraft/client/renderer/entity/state/AvatarRenderState.java'] = 'package net.minecraft.client.renderer.entity.state; public class AvatarRenderState { public int id; public Object displayName; public float ageInTicks=80; public boolean isFallFlying; }'
    fixtures['net/minecraft/client/renderer/entity/RenderLayerParent.java'] = 'package net.minecraft.client.renderer.entity; public interface RenderLayerParent<S,M>{M getModel();}'
    fixtures['net/minecraft/client/renderer/entity/AvatarRenderer.java'] = '''package net.minecraft.client.renderer.entity;
import net.minecraft.client.renderer.entity.state.AvatarRenderState;
import net.minecraft.client.model.player.PlayerModel;
public class AvatarRenderer implements RenderLayerParent<AvatarRenderState,PlayerModel>{ public PlayerModel getModel(){return new PlayerModel();} }'''
    fixtures['net/minecraft/client/renderer/entity/layers/RenderLayer.java'] = '''package net.minecraft.client.renderer.entity.layers;
import net.minecraft.client.renderer.entity.RenderLayerParent;
import net.minecraft.client.renderer.SubmitNodeCollector;
import com.mojang.blaze3d.vertex.PoseStack;
public class RenderLayer<S,M>{ private final RenderLayerParent<S,M> parent;
 public RenderLayer(RenderLayerParent<S,M> p){parent=p;} public M getParentModel(){return parent.getModel();}
 public void submit(PoseStack p,SubmitNodeCollector c,int light,S state,float a,float b){} }'''
    fixtures['net/minecraft/resources/Identifier.java'] = 'package net.minecraft.resources; public record Identifier(String path){public static Identifier fromNamespaceAndPath(String n,String p){return new Identifier(p);}}'
    fixtures['net/minecraft/client/renderer/rendertype/RenderType.java'] = 'package net.minecraft.client.renderer.rendertype; public record RenderType(net.minecraft.resources.Identifier texture,boolean translucent){}'
    fixtures['net/minecraft/client/renderer/rendertype/RenderTypes.java'] = '''package net.minecraft.client.renderer.rendertype;
import net.minecraft.resources.Identifier;
public class RenderTypes {
    public static RenderType entityCutout(Identifier t,boolean ignored){return new RenderType(t,false);}
    public static RenderType breezeEyes(Identifier t){return new RenderType(t,true);}
}'''
    fixtures['net/minecraft/client/renderer/texture/OverlayTexture.java'] = 'package net.minecraft.client.renderer.texture; public class OverlayTexture{public static final int NO_OVERLAY=0;}'
    vertex = adapt(FIXTURES['net/minecraft/client/render/VertexConsumer.java']).replace('package net.minecraft.client.render;', 'package com.mojang.blaze3d.vertex;').replace('PoseStack.Entry', 'PoseStack.Pose')
    for before, after in (('vertex(', 'addVertex('), ('color(', 'setColor('), ('texture(', 'setUv('), ('overlay(', 'setOverlay('), ('light(', 'setLight('), ('normal(', 'setNormal(')):
        vertex = vertex.replace(before, after)
    fixtures['com/mojang/blaze3d/vertex/VertexConsumer.java'] = vertex
    fixtures['net/minecraft/client/renderer/SubmitNodeCollector.java'] = '''package net.minecraft.client.renderer;
import com.mojang.blaze3d.vertex.*;
import net.minecraft.client.renderer.rendertype.RenderType;
import probe.Draws;
public class SubmitNodeCollector {
 private int order;
 public SubmitNodeCollector order(int order){
     var batch = new SubmitNodeCollector();
     batch.order = order;
     return batch;
 }
 public interface Geometry{void draw(PoseStack.Pose pose,VertexConsumer buffer);}
 public void submitCustomGeometry(PoseStack p,RenderType type,Geometry geometry){
     Draws.orders.add(order);
     Draws.textures.add(type.texture().path());Draws.translucent.add(type.translucent());geometry.draw(p.last(),new VertexConsumer());
 }
}'''
    fixtures['probe/RendererTest.java'] = adapt(FIXTURES['probe/RendererTest.java']).replace('type.getConstructor(AvatarRenderer.class)', 'type.getConstructor(net.minecraft.client.renderer.entity.RenderLayerParent.class)').replace('m.getName().equals("render")', 'm.getName().equals("submit")')
    return fixtures


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'A JDK is required')
class CosmeticRendererTests(unittest.TestCase):
    def test_renderers_draw_local_player_without_a_name_tag(self):
        for overlay in OVERLAYS:
            with self.subTest(overlay=overlay), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                sources = []
                for relative, source in (native_fixtures() if overlay == '26' else FIXTURES).items():
                    path = root / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(source, encoding='utf-8')
                    sources.append(str(path))
                sources += [str(JAVA / 'com/cubeon/client/Json.java')]
                sources += [str(JAVA / PACKAGE / (name + '.java')) for name in
                            ('CosmeticCatalog', 'CosmeticSelection', 'CosmeticGeometry', 'CosmeticAnimation', 'WingAction', 'RemoteCosmetics', 'CosmeticView', 'CosmeticElytra')]
                api = 'mojang' if overlay == '26' else 'yarn'
                sources += [str(ROOT / f'mod/src/main/java-overlay-api-{api}' / PACKAGE / 'CosmeticPlayers.java')]
                sources += [str(ROOT / ('mod/src/main/java-overlay-cosmetics-' + overlay) /
                                PACKAGE / ('CosmeticRenderLayer.java' if overlay == '26' else 'CosmeticFeatureRenderer.java'))]
                classes = root / 'classes'
                compiled = subprocess.run(['javac', '--release', '17', '-d', str(classes), *sources],
                                          capture_output=True, text=True, timeout=60)
                self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
                resource = classes / 'assets/cubeon-client/cosmetics/catalog.json'
                resource.parent.mkdir(parents=True)
                shutil.copyfile(ROOT / 'assets/cosmetics/catalog.json', resource)
                artwork = classes / 'assets/cubeon-client/textures/cosmetics'
                artwork.mkdir(parents=True)
                for source in (ROOT / 'assets/cosmetics').glob('*.png'):
                    shutil.copyfile(source, artwork / source.name)
                selection = root / 'cubeon-cosmetics.json'
                from gen_store_collection import footwear
                from gen_cosmetics import render_item
                shoe = footwear()[0]
                image, boxes = render_item(shoe)
                model = dict(id='store_' + 'a' * 32, slot='feet', name=shoe['name'],
                             texture='store_' + 'a' * 32 + '.png', tex_w=image.width, tex_h=image.height,
                             boxes=boxes, wing_flare=False)
                from gen_store_collection import headwear
                halo = headwear()[0]
                image, boxes = render_item(halo)
                glowing = dict(id='store_' + 'b' * 32, slot='head', name=halo['name'],
                    texture='store_' + 'b' * 32 + '.png', emissive_texture='store_' + 'b' * 32 + '_glow.png',
                    tex_w=image.width, tex_h=image.height, boxes=boxes, wing_flare=False)
                soft = dict(glowing, id='store_' + 'c' * 32, texture='store_' + 'c' * 32 + '.png',
                            emissive_texture='store_' + 'c' * 32 + '_glow.png', soft_glow=True)
                catalog = json.loads(resource.read_text())
                math = next(item for item in catalog['items'] if item['id'] == 'aura_math')
                downloaded_math = dict(math, id='store_' + 'd' * 32, texture='store_' + 'd' * 32 + '.png',
                                       emissive_texture='store_' + 'd' * 32 + '_glow.png')
                (root / 'cubeon-store.json').write_text(json.dumps({'items': [model, glowing, soft, downloaded_math]}))
                selection.write_text(json.dumps({'version': 1, 'shoulder': 'shoulder_star_owl',
                                                 'back': 'back_void_wings'}), encoding='utf-8')
                checked = subprocess.run(['java', '-cp', str(classes), 'probe.RendererTest', str(selection)],
                                         capture_output=True, text=True, timeout=30)
                self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
                print(overlay + ': ' + checked.stdout.strip())


if __name__ == '__main__':
    unittest.main()
