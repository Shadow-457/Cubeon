package com.cubeon.client.hud.screen;

import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHudConfig;
import com.cubeon.client.ui.HudMenu;

import net.minecraft.client.gui.DrawContext;
import net.minecraft.util.Identifier;
import com.mojang.blaze3d.systems.RenderSystem;
import java.util.HashMap;
import java.util.Map;

/** Native cached texture quads; no image rasterization or upload on the render thread. */
public final class ClientUiDraw {
    private static final Map<String, Identifier> TEXTURES = new HashMap<>();
    public static net.minecraft.client.texture.Sprite effectIcon(net.minecraft.util.Identifier id) { return net.minecraft.client.MinecraftClient.getInstance().getStatusEffectSpriteManager().getSprite(net.minecraft.registry.Registries.STATUS_EFFECT.get(id)); }
    private ClientUiDraw() { }
    public static void image(DrawContext context, String path, int x, int y, int w, int h, int u, int v,
                      int regionW, int regionH, int textureW, int textureH, int color) {
        if (w <= 0 || h <= 0 || (color >>> 24) == 0) return;
        Identifier texture = TEXTURES.computeIfAbsent(path, value -> Identifier.tryParse("cubeon-client:" + value));
        context.setShaderColor(((color >>> 16) & 255) / 255f, ((color >>> 8) & 255) / 255f,
                (color & 255) / 255f, (color >>> 24) / 255f);
        RenderSystem.enableBlend();
        RenderSystem.defaultBlendFunc();
        try {
            context.drawTexture(texture, x, y, w, h, (float)u, (float)v, regionW, regionH, textureW, textureH);
        } finally {
            RenderSystem.disableBlend();
            context.setShaderColor(1, 1, 1, 1);
        }
    }
    public static void effect(DrawContext context, net.minecraft.client.texture.Sprite sprite, int x, int y) { context.drawSprite(x, y, 0, 10, 10, sprite); }

    public static com.cubeon.client.ui.ClientUi.Canvas canvas(DrawContext context, net.minecraft.client.font.TextRenderer textRenderer) { return new com.cubeon.client.ui.ClientUi.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) { context.fill(x0, y0, x1, y1, color); }
            public boolean textures() { return true; }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int regionW, int regionH, int textureW, int textureH, int color) {
                ClientUiDraw.image(context, path, x, y, w, h, u, v, regionW, regionH, textureW, textureH, color);
            }
            public void text(String value, int x, int y, int color) {
                var label = (com.cubeon.client.ui.ClientUi.V2_MENUS ? ClientUiFont.text(value) : net.minecraft.text.Text.literal(value));
                context.drawText(textRenderer, label, x - textRenderer.getWidth(label) / 2, y, color, false);
            }
            public int width(String value) { return textRenderer.getWidth((com.cubeon.client.ui.ClientUi.V2_MENUS ? ClientUiFont.text(value) : net.minecraft.text.Text.literal(value))); }
            public void textScaled(String value, int x, int y, int color, float scale) {
                scaled(ClientUiFont.text(value), x, y, color, scale);
            }
            public void symbol(String glyph, int x, int y, int color, float scale) {
                scaled(ClientUiFont.symbol(glyph), x, y - Math.round(4.5f * scale), color, scale);
            }
            private void scaled(net.minecraft.text.Text label, int x, int y, int color, float scale) {
                if (scale <= 0 || color >>> 24 < 4) return;
                var matrices = context.getMatrices(); matrices.push();
                matrices.translate(x, y, 0); matrices.scale(scale, scale, 1);
                context.drawText(textRenderer, label, -textRenderer.getWidth(label) / 2, 0, color, false);
                matrices.pop();
            }
            public String translate(String key) { return net.minecraft.text.Text.translatable(key).getString(); }
        }; }
    static void hudPreview(DrawContext context, HudMenu.Preview preview, int screenWidth, int screenHeight) {
        if (preview == null) return;
        var client = net.minecraft.client.MinecraftClient.getInstance();
        if (client.player == null) return;
        var config = CubeonHudConfig.get();
        var overlay = CubeonHud.Overlay.values()[preview.overlay()];
        var bounds = preview.bounds();
        int w = CubeonHud.widthOf(overlay, client), h = CubeonHud.heightOf(overlay, client);
        float fit = Math.max(.05f, Math.min(1, Math.min((bounds.w() - 12f) / w, (bounds.h() - 12f) / h)));
        float dx = bounds.x() + (bounds.w() - w * fit) / 2 - CubeonHud.posX(overlay, config, client, screenWidth) * fit;
        float dy = bounds.y() + (bounds.h() - h * fit) / 2 - CubeonHud.posY(overlay, config, client, screenHeight) * fit;
        context.enableScissor(bounds.x(), bounds.y(), bounds.x() + bounds.w(), bounds.y() + bounds.h());
        var pose = context.getMatrices();
        pose.push();
        try {
            pose.translate(dx, dy, 0);
            pose.scale(fit, fit, 1);
            CubeonHud.renderPreview(context, client, config, overlay, screenWidth, screenHeight);
        } finally {
            pose.pop();
            context.disableScissor();
        }
    }

}
