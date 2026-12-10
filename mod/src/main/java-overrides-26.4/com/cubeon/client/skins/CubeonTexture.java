package com.cubeon.client.skins;

import com.mojang.blaze3d.platform.NativeImage;
import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.renderpearl.api.textures.GpuSampler;
import com.mojang.renderpearl.api.textures.GpuTextureView;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.texture.ExternalTextureProvider;
import net.minecraft.client.renderer.texture.TextureHandle;
import net.minecraft.client.renderer.texture.TextureResources;
import net.minecraft.resources.Identifier;

import java.util.HashMap;
import java.util.Map;

/** Render-thread owner for the GPU resource and reusable skin pixels. */
final class CubeonTexture implements TextureHandle {
    private static final Map<Identifier, CubeonTexture> OWNED = new HashMap<>();
    private final TextureResources resources;
    private NativeImage pixels;

    private CubeonTexture(TextureResources resources, NativeImage pixels) {
        this.resources = resources;
        this.pixels = pixels;
    }

    static CubeonTexture register(Identifier id, NativeImage pixels) {
        CubeonTexture image = null;
        try {
            image = new CubeonTexture(TextureResources.from2dImage(id::toString, pixels), pixels);
            Minecraft.getInstance().getTextureManager().registerProvider(id,
                    new ExternalTextureProvider(image, (name, path) -> { }));
        } catch (RuntimeException | Error error) {
            if (image == null) pixels.close();
            else image.close();
            throw error;
        }
        var previous = OWNED.put(id, image);
        if (previous != null) previous.close();
        return image;
    }

    static void release(Identifier id) {
        var image = OWNED.remove(id);
        if (image == null) return;
        Minecraft.getInstance().getTextureManager().release(id);
        image.close();
    }

    NativeImage pixels() { return pixels; }

    void replacePixels(NativeImage next) {
        try {
            var encoder = RenderSystem.getDevice().createCommandEncoder();
            next.writeToGpuTexture(encoder, resources.texture());
        } catch (RuntimeException | Error error) {
            next.close();
            throw error;
        }
        pixels.close();
        pixels = next;
    }

    private void close() {
        pixels.close();
        resources.close();
    }

    @Override public GpuTextureView textureView() { return resources.textureView(); }
    @Override public GpuSampler sampler() { return resources.sampler(); }
}
