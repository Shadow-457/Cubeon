package com.cubeon.client.hud.screen;

import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHudConfig;
import com.cubeon.client.ui.HudMenu;

import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.resources.Identifier;
import net.minecraft.client.renderer.RenderPipelines;
import java.util.HashMap;
import java.util.Map;

/** Native cached texture quads; no image rasterization or upload on the render thread. */
public final class ClientUiDraw {
    private static final Map<String, Identifier> TEXTURES = new HashMap<>();
    private ClientUiDraw() { }
    public static void image(GuiGraphicsExtractor context, String path, int x, int y, int w, int h, int u, int v,
                      int regionW, int regionH, int textureW, int textureH, int color) {
        if (w <= 0 || h <= 0 || (color >>> 24) == 0) return;
        Identifier texture = TEXTURES.computeIfAbsent(path, value -> Identifier.fromNamespaceAndPath("cubeon-client", value));
        context.blit(RenderPipelines.GUI_TEXTURED, texture, x, y, (float)u, (float)v,
                w, h, regionW, regionH, textureW, textureH, color);
    }

    public static com.cubeon.client.ui.ClientUi.Canvas canvas(GuiGraphicsExtractor graphics, net.minecraft.client.gui.Font font) { return new com.cubeon.client.ui.ClientUi.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) { graphics.fill(x0, y0, x1, y1, color); }
            public boolean textures() { return true; }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int regionW, int regionH, int textureW, int textureH, int color) {
                ClientUiDraw.image(graphics, path, x, y, w, h, u, v, regionW, regionH, textureW, textureH, color);
            }
            public void text(String value, int x, int y, int color) {
                var label = (com.cubeon.client.ui.ClientUi.V2_MENUS ? ClientUiFont.text(value) : net.minecraft.network.chat.Component.literal(value));
                graphics.text(font, label, x - font.width(label) / 2, y, color, false);
            }
            public int width(String value) { return font.width((com.cubeon.client.ui.ClientUi.V2_MENUS ? ClientUiFont.text(value) : net.minecraft.network.chat.Component.literal(value))); }
            public void textScaled(String value, int x, int y, int color, float scale) {
                scaled(ClientUiFont.text(value), x, y, color, scale);
            }
            public void symbol(String glyph, int x, int y, int color, float scale) {
                scaled(ClientUiFont.symbol(glyph), x, y - Math.round(4.5f * scale), color, scale);
            }
            private void scaled(net.minecraft.network.chat.Component label, int x, int y, int color, float scale) {
                if (scale <= 0 || color >>> 24 < 4) return;
                var matrices = graphics.pose(); matrices.pushMatrix();
                matrices.translate(x, y); matrices.scale(scale, scale);
                graphics.text(font, label, -font.width(label) / 2, 0, color, false);
                matrices.popMatrix();
            }
            public String translate(String key) { return net.minecraft.network.chat.Component.translatable(key).getString(); }
        }; }
    static void hudPreview(GuiGraphicsExtractor graphics, HudMenu.Preview preview, int screenWidth, int screenHeight) {
        if (preview == null) return;
        var client = net.minecraft.client.Minecraft.getInstance();
        if (client.player == null) return;
        var config = CubeonHudConfig.get();
        var overlay = CubeonHud.Overlay.values()[preview.overlay()];
        var bounds = preview.bounds();
        int w = CubeonHud.widthOf(overlay, client), h = CubeonHud.heightOf(overlay, client);
        float fit = Math.max(.05f, Math.min(1, Math.min((bounds.w() - 12f) / w, (bounds.h() - 12f) / h)));
        float dx = bounds.x() + (bounds.w() - w * fit) / 2 - CubeonHud.posX(overlay, config, client, screenWidth) * fit;
        float dy = bounds.y() + (bounds.h() - h * fit) / 2 - CubeonHud.posY(overlay, config, client, screenHeight) * fit;
        graphics.enableScissor(bounds.x(), bounds.y(), bounds.x() + bounds.w(), bounds.y() + bounds.h());
        var pose = graphics.pose();
        pose.pushMatrix();
        try {
            pose.translate(dx, dy);
            pose.scale(fit, fit);
            CubeonHud.renderPreview(graphics, client, config, overlay, screenWidth, screenHeight);
        } finally {
            pose.popMatrix();
            graphics.disableScissor();
        }
    }

}

