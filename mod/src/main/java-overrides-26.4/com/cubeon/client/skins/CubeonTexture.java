package com.cubeon.client.skins;

import com.mojang.blaze3d.platform.NativeImage;
import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.renderpearl.api.textures.FilterMode;
import com.mojang.renderpearl.api.textures.GpuSampler;
import com.mojang.renderpearl.api.textures.GpuTexture;
import com.mojang.renderpearl.api.textures.GpuTextureView;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.texture.ExternalTextureProvider;
import net.minecraft.client.renderer.texture.TextureHandle;
import net.minecraft.client.renderer.texture.TextureResources;
import net.minecraft.resources.Identifier;

import java.util.HashMap;
import java.util.Map;

/** Render-thread owner for the GPU resource and its backing image. */
public final class CubeonTexture implements TextureHandle {
    private static final Map<Identifier, CubeonTexture> OWNED = new HashMap<>();
    private final TextureResources resources;
    private NativeImage pixels;

    private CubeonTexture(TextureResources resources, NativeImage pixels) {
        this.resources = resources;
        this.pixels = pixels;
    }

    private static CubeonTexture create(String label, NativeImage pixels, FilterMode filter) {
        try {
            return new CubeonTexture(TextureResources.from2dImage(() -> label, pixels,
                    RenderSystem.getSamplerCache().getClampToEdge(filter)), pixels);
        } catch (RuntimeException | Error error) {
            pixels.close();
            throw error;
        }
    }

    public static CubeonTexture register(Identifier id, NativeImage pixels) {
        return register(id, pixels, FilterMode.NEAREST);
    }

    public static CubeonTexture register(Identifier id, NativeImage pixels, FilterMode filter) {
        CubeonTexture image = create(id.toString(), pixels, filter);
        try {
            Minecraft.getInstance().getTextureManager().registerProvider(id,
                    new ExternalTextureProvider(image, (name, path) -> { }));
        } catch (RuntimeException | Error error) {
            image.close();
            throw error;
        }
        var previous = OWNED.put(id, image);
        if (previous != null) previous.close();
        return image;
    }

    public static void release(Identifier id) {
        var image = OWNED.remove(id);
        if (image == null) return;
        Minecraft.getInstance().getTextureManager().release(id);
        image.close();
    }

    public NativeImage pixels() { return pixels; }
    public GpuTexture texture() { return resources.texture(); }

    public void upload() {
        writePixels(pixels);
    }

    void replacePixels(NativeImage next) {
        try {
            writePixels(next);
        } catch (RuntimeException | Error error) {
            next.close();
            throw error;
        }
        pixels.close();
        pixels = next;
    }

    private void writePixels(NativeImage image) {
        var encoder = RenderSystem.getDevice().createCommandEncoder();
        image.writeToGpuTexture(encoder, resources.texture());
        encoder.submit();
    }

    private void close() {
        pixels.close();
        resources.close();
    }

    @Override public GpuTextureView textureView() { return resources.textureView(); }
    @Override public GpuSampler sampler() { return resources.sampler(); }
}
