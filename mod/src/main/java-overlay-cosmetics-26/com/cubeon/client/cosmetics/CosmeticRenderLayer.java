package com.cubeon.client.cosmetics;

import com.cubeon.client.hud.CubeonHudConfig;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import net.minecraft.client.Minecraft;
import net.minecraft.client.model.player.PlayerModel;
import net.minecraft.client.renderer.SubmitNodeCollector;
import net.minecraft.client.renderer.entity.RenderLayerParent;
import net.minecraft.client.renderer.entity.layers.RenderLayer;
import net.minecraft.client.renderer.entity.state.AvatarRenderState;
import net.minecraft.client.renderer.rendertype.RenderType;
import net.minecraft.client.renderer.rendertype.RenderTypes;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.resources.Identifier;

/**
 * Draws selected local and opted-in peer cosmetics (26.x).
 *
 * <p>26.x queues all geometry through {@code SubmitNodeCollector}. The body
 * pose is applied before {@code submitCustomGeometry}, which snapshots it; the
 * callback then emits the same quads the launcher preview draws. The local
 * player is identified by entity id, which 26.x exposes directly on
 * {@code AvatarRenderState}.
 */
public final class CosmeticRenderLayer
        extends RenderLayer<AvatarRenderState, PlayerModel> {

    public CosmeticRenderLayer(RenderLayerParent<AvatarRenderState, PlayerModel> parent) {
        super(parent);
    }

    private final CosmeticAnimation.PosedQuad posed = new CosmeticAnimation.PosedQuad();

    private boolean replacesElytra;

    public void enableElytraReplacement() { replacesElytra = true; }

    @Override
    public void submit(PoseStack pose, SubmitNodeCollector collector, int light,
                       AvatarRenderState state, float limbAngle, float limbDistance) {
        CosmeticElytra.begin(state);
        CosmeticView view = CosmeticPlayers.view(state.id, state.ageInTicks / 20.0f, state.isFallFlying);
        if (view == null) return;
        CosmeticCatalog.Catalog catalog = CosmeticCatalog.get();
        if (catalog == null) return;
        for (String slot : CosmeticSelection.SLOTS) {
            if ("trail".equals(slot) || view.items().get(slot) == null) continue;
            if ("feet".equals(slot)) {
                for (String leg : new String[] {"left_leg", "right_leg"}) {
                    pose.pushPose();
                    try {
                        boolean left = "left_leg".equals(leg);
                        (left ? getParentModel().leftLeg : getParentModel().rightLeg).translateAndRotate(pose);
                        pose.translate((left ? -1.9f : 1.9f) / 16, -12 / 16.0f, 0);
                        drawItem(catalog, slot, pose, collector, light, view, leg);
                    } finally { pose.popPose(); }
                }
                continue;
            }
            pose.pushPose();
            try {
                if ("face".equals(slot) || "head".equals(slot)) {
                    getParentModel().head.translateAndRotate(pose);
                } else if ("hand".equals(slot) || "aura".equals(slot) && !catalog.auraUsesTorso(view.items().get(slot))) {
                    getParentModel().rightArm.translateAndRotate(pose);
                    pose.translate(5 / 16.0f, -2 / 16.0f, 0);
                } else {
                    getParentModel().body.translateAndRotate(pose);
                }
                drawItem(catalog, slot, pose, collector, light, view, null);
            } finally {
                pose.popPose();
            }
        }
    }

    private void drawItem(CosmeticCatalog.Catalog catalog, String slot,
                          PoseStack pose, SubmitNodeCollector collector, int light,
                          CosmeticView view, String leg) {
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
            Identifier texture = Identifier.fromNamespaceAndPath("cubeon-client",
                    "textures/cosmetics/" + (pass == 0 ? item.texture : item.emissiveTexture));
            // breezeEyes uses the translucent emissive layer with outlines disabled.
            RenderType type = blended ? RenderTypes.breezeEyes(texture)
                    : RenderTypes.entityCutout(texture, false);
            // Custom batches group layers by type. Blend authored light after the opaque base.
            (item.softGlow && blended ? collector.order(1) : collector)
                    .submitCustomGeometry(pose, type, (entry, buffer) -> {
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
                            buffer.addVertex(entry, (posed.x[i] + dx) / 16.0f, (posed.y[i] + dy) / 16.0f,
                                            (posed.z[i] + dz) / 16.0f)
                                    .setColor(tint, tint, tint, halo ? posed.haloAlpha : 255)
                                    .setUv(quad.u[i], quad.v[i])
                                    .setOverlay(OverlayTexture.NO_OVERLAY)
                                    .setLight(passLight)
                                    .setNormal(entry, posed.normalX, posed.normalY,
                                            posed.normalZ);
                        }
                    }
                }
            });
        }
        if (replacesElytra) CosmeticElytra.drawn(item);
    }
}
