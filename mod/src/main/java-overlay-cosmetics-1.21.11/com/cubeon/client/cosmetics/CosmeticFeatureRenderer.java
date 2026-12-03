package com.cubeon.client.cosmetics;

import com.cubeon.client.hud.CubeonHudConfig;

import net.minecraft.client.MinecraftClient;
import net.minecraft.client.render.OverlayTexture;
import net.minecraft.client.render.RenderLayers;
import net.minecraft.client.render.VertexConsumer;
import net.minecraft.client.render.command.OrderedRenderCommandQueue;
import net.minecraft.client.render.entity.PlayerEntityRenderer;
import net.minecraft.client.render.entity.feature.FeatureRenderer;
import net.minecraft.client.render.entity.feature.FeatureRendererContext;
import net.minecraft.client.render.entity.model.PlayerEntityModel;
import net.minecraft.client.render.entity.state.PlayerEntityRenderState;
import net.minecraft.client.util.math.MatrixStack;
import net.minecraft.util.Identifier;

/**
 * Draws selected local and opted-in peer cosmetics (1.21.11).
 *
 * <p>1.21.11 moved the entity render-layer factories off {@code RenderLayer}
 * onto {@code RenderLayers}; the queued submission API is 1.21.9's. That one
 * rename is the whole reason this copy exists.
 */
public final class CosmeticFeatureRenderer
        extends FeatureRenderer<PlayerEntityRenderState, PlayerEntityModel> {

    @SuppressWarnings("unchecked")
    public CosmeticFeatureRenderer(PlayerEntityRenderer renderer) {
        super((FeatureRendererContext<PlayerEntityRenderState, PlayerEntityModel>)
                (Object) renderer);
    }

    private final CosmeticAnimation.PosedQuad posed = new CosmeticAnimation.PosedQuad();

    private boolean replacesElytra;

    public void enableElytraReplacement() { replacesElytra = true; }

    @Override
    public void render(MatrixStack matrices, OrderedRenderCommandQueue queue,
                       int light, PlayerEntityRenderState state, float limbAngle,
                       float limbDistance) {
        CosmeticElytra.begin(state);
        CosmeticView view = CosmeticPlayers.view(state.id, state.age / 20.0f, state.isGliding);
        if (view == null) return;
        draw(matrices, queue, light, view);
    }

    private void draw(MatrixStack matrices, OrderedRenderCommandQueue queue,
                      int light, CosmeticView view) {
        CosmeticCatalog.Catalog catalog = CosmeticCatalog.get();
        if (catalog == null) {
            return;
        }
        for (String slot : CosmeticSelection.SLOTS) {
            if ("trail".equals(slot) || view.items().get(slot) == null) continue;
            if ("feet".equals(slot)) {
                // Each shoe follows its native leg; compensate the standing pivot.
                for (String leg : new String[] {"left_leg", "right_leg"}) {
                    matrices.push();
                    try {
                        boolean left = "left_leg".equals(leg);
                        (left ? getContextModel().leftLeg : getContextModel().rightLeg).applyTransform(matrices);
                        matrices.translate((left ? -1.9f : 1.9f) / 16, -12 / 16.0f, 0);
                        drawItem(catalog, slot, matrices, queue, light, view, leg);
                    } finally { matrices.pop(); }
                }
                continue;
            }
            matrices.push();
            try {
                if ("face".equals(slot) || "head".equals(slot)) {
                    getContextModel().head.applyTransform(matrices);
                } else if ("hand".equals(slot) || "aura".equals(slot) && !catalog.auraUsesTorso(view.items().get(slot))) {
                    getContextModel().rightArm.applyTransform(matrices);
                    // Art is in standing body space; the native arm pivot is (-5, 2, 0).
                    matrices.translate(5 / 16.0f, -2 / 16.0f, 0);
                } else {
                    getContextModel().body.applyTransform(matrices);
                }
                drawItem(catalog, slot, matrices, queue, light, view, null);
            } finally {
                matrices.pop();
            }
        }
    }

    private void drawItem(CosmeticCatalog.Catalog catalog, String slot,
                          MatrixStack matrices, OrderedRenderCommandQueue queue,
                          int light, CosmeticView view, String leg) {
        CosmeticCatalog.Item selected = catalog.get(view.items().get(slot));
        final CosmeticCatalog.Item item = selected == null ? null
                : selected.forWingDepth(CubeonHudConfig.get().wingDepth);
        if (item == null) {
            return;
        }
        final CosmeticAnimation.Frame itemAnimation = view.animation() == null ? null : view.animation().forItem(item);
        boolean fullbright = item.usesAuraFullbright();
        for (int pass = 0; pass < item.renderPassCount(); pass++) {
            if (fullbright && pass == 1 && !item.softGlow) continue;
            final boolean halo = pass == 2;
            final boolean blended = halo || (pass == 1 && item.softGlow);
            final int samples = halo ? CosmeticAnimation.PosedQuad.HALO_SAMPLES : 1;
            final int tint = halo ? CosmeticAnimation.PosedQuad.HALO_TINT : 255;
            final int passLight = pass == 0 && !fullbright ? light : 0xF000F0;
            Identifier texture = Identifier.of("cubeon-client",
                    "textures/cosmetics/" + (pass == 0 ? item.texture : item.emissiveTexture));
            // Custom batches group layers by type. Blend authored light after the opaque base.
            (item.softGlow && blended ? queue.getBatchingQueue(1) : queue)
                    .submitCustom(matrices, blended ? RenderLayers.entityTranslucentEmissive(texture, false)
                    : RenderLayers.entityCutoutNoCull(texture),
                    (entry, buffer) -> {
                        for (CosmeticGeometry.Quad quad : CosmeticGeometry.quads(
                                item, catalog.anchorX(item.slot))) {
                            if (leg != null && !leg.equals(quad.motion)) continue;
                            posed.set(quad, itemAnimation);
                            for (int sample = 0; sample < samples; sample++) {
                                if (halo) posed.setHaloOffset(sample);
                                float dx = halo ? posed.haloX : 0;
                                float dy = halo ? posed.haloY : 0;
                                float dz = halo ? posed.haloZ : 0;
                                for (int i = 0; i < 4; i++) {
                                    buffer.vertex(entry, (posed.x[i] + dx) / 16.0f,
                                                    (posed.y[i] + dy) / 16.0f, (posed.z[i] + dz) / 16.0f)
                                            .color(tint, tint, tint, halo ? posed.haloAlpha : 255)
                                            .texture(quad.u[i], quad.v[i])
                                            .overlay(OverlayTexture.DEFAULT_UV)
                                            .light(passLight)
                                            .normal(entry, posed.normalX, posed.normalY,
                                                    posed.normalZ);
                                }
                            }
                        }
                    });
        }
        if (replacesElytra) CosmeticElytra.drawn(item);
    }
}
