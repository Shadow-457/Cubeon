package com.cubeon.client.hud.screen;

import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHudConfig;
import com.cubeon.client.ui.HudMenu;

import net.minecraft.client.gui.DrawContext;
import net.minecraft.util.Identifier;
import net.minecraft.client.gl.RenderPipelines;
import java.util.HashMap;
import java.util.Map;

/** Native cached texture quads; no image rasterization or upload on the render thread. */
public final class ClientUiDraw {
    private static final Map<String, Identifier> TEXTURES = new HashMap<>();
    public static net.minecraft.client.texture.Sprite effectIcon(net.minecraft.util.Identifier id) { return net.minecraft.client.MinecraftClient.getInstance().getAtlasManager().getSprite(new net.minecraft.client.util.SpriteIdentifier(net.minecraft.util.Identifier.ofVanilla("textures/atlas/gui.png"), id.withPrefixedPath("mob_effect/"))); }
    private ClientUiDraw() { }
    public static void image(DrawContext context, String path, int x, int y, int w, int h, int u, int v,
                      int regionW, int regionH, int textureW, int textureH, int color) {
        if (w <= 0 || h <= 0 || (color >>> 24) == 0) return;
        Identifier texture = TEXTURES.computeIfAbsent(path, value -> Identifier.tryParse("cubeon-client:" + value));
        context.drawTexture(RenderPipelines.GUI_TEXTURED, texture, x, y, (float)u, (float)v,
                w, h, regionW, regionH, textureW, textureH, color);
    }
    public static void effect(DrawContext context, net.minecraft.client.texture.Sprite sprite, int x, int y) { context.drawSpriteStretched(net.minecraft.client.gl.RenderPipelines.GUI_TEXTURED, sprite, x, y, 10, 10); }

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
                var matrices = context.getMatrices(); matrices.pushMatrix();
                matrices.translate(x, y); matrices.scale(scale, scale);
                context.drawText(textRenderer, label, -textRenderer.getWidth(label) / 2, 0, color, false);
                matrices.popMatrix();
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
        pose.pushMatrix();
        try {
            pose.translate(dx, dy);
            pose.scale(fit, fit);
            CubeonHud.renderPreview(context, client, config, overlay, screenWidth, screenHeight);
        } finally {
            pose.popMatrix();
            context.disableScissor();
        }
    }

}
