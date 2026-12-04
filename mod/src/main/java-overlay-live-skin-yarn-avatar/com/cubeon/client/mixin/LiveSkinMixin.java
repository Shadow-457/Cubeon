package com.cubeon.client.mixin;
import com.cubeon.client.skins.LiveSkin;
import com.cubeon.client.skins.CosmeticSkinTexture;
import com.cubeon.client.cosmetics.CosmeticPlayers;
import com.cubeon.client.hud.screen.SkinNative;
import com.cubeon.client.skins.LiveCape;
import com.cubeon.client.skins.LiveCapeTexture;
import com.cubeon.client.skins.LiveSkinTexture;
import com.cubeon.client.skins.RemoteSkins;
import com.cubeon.client.skins.RemoteSkinTexture;
import net.minecraft.client.MinecraftClient;
import net.minecraft.client.network.AbstractClientPlayerEntity;
import net.minecraft.util.Identifier;
import net.minecraft.entity.player.SkinTextures;
import net.minecraft.util.AssetInfo;
import net.minecraft.entity.player.PlayerSkinType;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

/** Native Cubeon skin fallback for every player; confirmed cape choices remain local-only. */
@Mixin(value=AbstractClientPlayerEntity.class, priority=900)
public abstract class LiveSkinMixin {
    private static Identifier cubeon$vanillaElytra;
    private static Identifier cubeon$elytra() {
        if(cubeon$vanillaElytra==null) {
            var old=Identifier.tryParse("minecraft:textures/entity/elytra.png");
            cubeon$vanillaElytra=MinecraftClient.getInstance().getResourceManager().getResource(old).isPresent()
                    ?old:Identifier.tryParse("minecraft:textures/entity/equipment/wings/elytra.png");
        }
        return cubeon$vanillaElytra;
    }
    private String cubeon$name() { return ((AbstractClientPlayerEntity)(Object)this).getName().getString(); }
    @Inject(method="getSkin",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$skin(CallbackInfoReturnable<SkinTextures> callback) {
        var original=callback.getReturnValue(); if(original==null) return;
        var client = MinecraftClient.getInstance();
        boolean local = (Object)this == client.player;
        var session = client.getSession();
        var account = local ? LiveSkin.accountProfile(session.getAccessToken(), session.getUuidOrNull()) : null;
        var skin = local && account == null ? LiveSkin.get() : null;
        var cape = local ? LiveCape.get() : null;
        RemoteSkins.context(client.world);
        var remote = local ? RemoteSkins.getOfficial(account) : RemoteSkins.get(cubeon$name());
        var remoteTexture = RemoteSkinTexture.texture(account == null ? cubeon$name() : account.toString(), remote);
        boolean visible=SkinNative.capeVisible();
        var texture=skin==null?remoteTexture:LiveSkinTexture.texture();
        boolean slim=texture==null?original.model()==PlayerSkinType.SLIM:(skin!=null?skin.slim():remote.slim());
        var body=CosmeticSkinTexture.texture(texture==null?original.body().texturePath():texture, this,
                CosmeticPlayers.selection((AbstractClientPlayerEntity)(Object)this), slim);
        var capeTexture=local?LiveCapeTexture.texture():null;
        var newCape=local?LiveCape.texture(cape,visible,original.cape(),capeTexture==null?null:new AssetInfo.TextureAssetInfo(capeTexture,capeTexture)):original.cape();
        callback.setReturnValue(new SkinTextures(texture==null&&body.equals(original.body().texturePath())?original.body():new AssetInfo.TextureAssetInfo(body,body), newCape,
                local?LiveCape.elytra(cape,original.elytra(),cape!=null?new AssetInfo.TextureAssetInfo(cubeon$elytra(),cubeon$elytra()):null):original.elytra(), texture==null?original.model():(skin!=null?skin.slim():remote.slim())?PlayerSkinType.SLIM:PlayerSkinType.WIDE,
                texture==null?original.secure():false));
    }
}
