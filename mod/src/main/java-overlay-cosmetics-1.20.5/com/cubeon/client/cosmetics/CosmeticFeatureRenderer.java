package com.cubeon.client.cosmetics;

import com.cubeon.client.hud.CubeonHudConfig;

import net.minecraft.client.MinecraftClient;
import net.minecraft.client.render.OverlayTexture;
import net.minecraft.client.render.RenderLayer;
import net.minecraft.client.render.VertexConsumer;
import net.minecraft.client.render.VertexConsumerProvider;
import net.minecraft.client.render.entity.PlayerEntityRenderer;
import net.minecraft.client.render.entity.feature.FeatureRenderer;
import net.minecraft.client.render.entity.feature.FeatureRendererContext;
import net.minecraft.client.render.entity.model.PlayerEntityModel;
import net.minecraft.client.util.math.MatrixStack;
import net.minecraft.entity.player.PlayerEntity;
import net.minecraft.util.Identifier;

/**
 * Draws selected local and opted-in peer cosmetics (1.20.5 - 1.20.6).
 *
 * <p>Identical to the 1.20 copy except for the vertex call: 1.20.5 replaced the
 * {@code Matrix4f}/{@code Matrix3f} overloads with
 * {@code MatrixStack.Entry} ones, so the pose and the normal matrix travel
 * together. {@code next()} is still required on this era.
 */
public final class CosmeticFeatureRenderer
        extends FeatureRenderer<PlayerEntity, PlayerEntityModel<PlayerEntity>> {

    @SuppressWarnings({"unchecked", "rawtypes"})
    public CosmeticFeatureRenderer(PlayerEntityRenderer renderer) {
        super((FeatureRendererContext<PlayerEntity, PlayerEntityModel<PlayerEntity>>)
                (Object) renderer);
    }

    private final CosmeticAnimation.PosedQuad posed = new CosmeticAnimation.PosedQuad();

    private boolean replacesElytra;

    public void enableElytraReplacement() { replacesElytra = true; }

    @Override
    public void render(MatrixStack matrices, VertexConsumerProvider vertexConsumers,
                       int light, PlayerEntity entity, float limbAngle,
                       float limbDistance, float tickDelta, float animationProgress,
                       float headYaw, float headPitch) {
        CosmeticElytra.begin(entity);
        CosmeticView view = CosmeticPlayers.view(entity, (entity.age + tickDelta) / 20.0f, entity.isFallFlying());
        if (view == null) return;
        draw(matrices, vertexConsumers, light, view);
    }

    private void draw(MatrixStack matrices, VertexConsumerProvider vertexConsumers,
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
                        (left ? getContextModel().leftLeg : getContextModel().rightLeg).rotate(matrices);
                        matrices.translate((left ? -1.9f : 1.9f) / 16, -12 / 16.0f, 0);
                        drawItem(catalog, slot, matrices, vertexConsumers, light, view, leg);
                    } finally { matrices.pop(); }
                }
                continue;
            }
            matrices.push();
            try {
                if ("face".equals(slot) || "head".equals(slot)) {
                    getContextModel().head.rotate(matrices);
                } else if ("hand".equals(slot) || "aura".equals(slot) && !catalog.auraUsesTorso(view.items().get(slot))) {
                    getContextModel().rightArm.rotate(matrices);
                    // Art is in standing body space; the native arm pivot is (-5, 2, 0).
                    matrices.translate(5 / 16.0f, -2 / 16.0f, 0);
                } else {
                    getContextModel().body.rotate(matrices);
                }
                drawItem(catalog, slot, matrices, vertexConsumers, light, view, null);
            } finally {
                matrices.pop();
            }
        }
    }

    private void drawItem(CosmeticCatalog.Catalog catalog, String slot,
                          MatrixStack matrices, VertexConsumerProvider vertexConsumers,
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
            VertexConsumer buffer = vertexConsumers.getBuffer(
                    blended ? RenderLayer.getEntityTranslucentEmissive(texture, false)
                    : RenderLayer.getEntityCutoutNoCull(texture));
            MatrixStack.Entry entry = matrices.peek();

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
                        buffer.vertex(entry, (posed.x[i] + dx) / 16.0f, (posed.y[i] + dy) / 16.0f,
                                        (posed.z[i] + dz) / 16.0f)
                                .color(tint, tint, tint, halo ? posed.haloAlpha : 255)
                                .texture(quad.u[i], quad.v[i])
                                .overlay(OverlayTexture.DEFAULT_UV)
                                .light(passLight)
                                .normal(entry, posed.normalX, posed.normalY, posed.normalZ);
                        buffer.next();
                    }
                }
            }
        }
        if (replacesElytra) CosmeticElytra.drawn(item);
    }
}
