package com.cubeon.client.mixin;
import com.cubeon.client.skins.LiveSkin;
import com.cubeon.client.skins.CosmeticSkinTexture;
import com.cubeon.client.cosmetics.CosmeticPlayers;
import net.minecraft.client.render.entity.PlayerModelPart;
import com.cubeon.client.skins.LiveCape;
import com.cubeon.client.skins.LiveCapeTexture;
import com.cubeon.client.skins.LiveSkinTexture;
import com.cubeon.client.skins.RemoteSkins;
import com.cubeon.client.skins.RemoteSkinTexture;
import net.minecraft.client.MinecraftClient;
import net.minecraft.client.network.AbstractClientPlayerEntity;
import net.minecraft.util.Identifier;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

/** Native Cubeon skin fallback for every player; confirmed cape choices remain local-only. */
@Mixin(value=AbstractClientPlayerEntity.class, priority=900)
public abstract class LiveSkinMixin {
    private boolean cubeon$local() { return (Object)this==MinecraftClient.getInstance().player; }
    private String cubeon$name() { return ((AbstractClientPlayerEntity)(Object)this).getName().getString(); }
    private java.util.UUID cubeon$account() {
        if (!cubeon$local()) return null;
        var session = MinecraftClient.getInstance().getSession();
        return LiveSkin.accountProfile(session.getAccessToken(), session.getUuidOrNull());
    }
    private RemoteSkins.Skin cubeon$remote(java.util.UUID account) {
        var client=MinecraftClient.getInstance(); RemoteSkins.context(client.world);
        return cubeon$local() ? RemoteSkins.getOfficial(account) : RemoteSkins.get(cubeon$name());
    }
    @Inject(method="getSkinTexture",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$skin(CallbackInfoReturnable<Identifier> callback) {
        var player=(AbstractClientPlayerEntity)(Object)this;
        var account = cubeon$account();
        var texture = cubeon$local() && account == null ? LiveSkinTexture.texture()
                : RemoteSkinTexture.texture(account == null ? cubeon$name() : account.toString(), cubeon$remote(account));
        var source=texture==null?callback.getReturnValue():texture;
        var body=CosmeticSkinTexture.texture(source,this,CosmeticPlayers.selection(player),"slim".equals(player.getModel()));
        if(body!=null&&!body.equals(callback.getReturnValue())) callback.setReturnValue(body);
    }
    @Inject(method="getModel",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$model(CallbackInfoReturnable<String> callback) {
        var account = cubeon$account();
        if (cubeon$local() && account == null) {
            var skin = LiveSkin.get();
            if (skin != null && LiveSkinTexture.texture() != null)
                callback.setReturnValue(skin.slim() ? "slim" : "default");
            return;
        }
        var remote = cubeon$remote(account);
        if (RemoteSkinTexture.texture(account == null ? cubeon$name() : account.toString(), remote) != null)
            callback.setReturnValue(remote.slim()?"slim":"default");
    }
    @Inject(method="getElytraTexture",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$elytra(CallbackInfoReturnable<Identifier> callback) {
        if(cubeon$local() && LiveCape.get()!=null) callback.setReturnValue(LiveCape.elytra(LiveCape.get(),
                callback.getReturnValue(),new Identifier("minecraft","textures/entity/elytra.png")));
    }
    @Inject(method="getCapeTexture",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$cape(CallbackInfoReturnable<Identifier> callback) {
        var cape=LiveCape.get();
        if(!cubeon$local()) return;
        boolean visible=MinecraftClient.getInstance().options.isPlayerModelPartEnabled(PlayerModelPart.CAPE);
        if(!visible) { callback.setReturnValue(null); return; }
        if(cape==null) { LiveCapeTexture.texture(); return; }
        var texture=LiveCapeTexture.texture();
        if(cape.hidden()) { callback.setReturnValue(null); return; } if(texture!=null) callback.setReturnValue(texture);
    }
    @Inject(method="canRenderCapeTexture",at=@At("RETURN"),cancellable=true,require=1)
    private void cubeon$capeVisible(CallbackInfoReturnable<Boolean> callback) {
        var cape=LiveCape.get();
        if(!cubeon$local()) return;
        if(!MinecraftClient.getInstance().options.isPlayerModelPartEnabled(PlayerModelPart.CAPE)) { callback.setReturnValue(false); return; }
        if(cape==null) { LiveCapeTexture.texture(); return; }
        var texture=LiveCapeTexture.texture();
        if(cape.hidden()) callback.setReturnValue(false);
        else if(texture!=null) callback.setReturnValue(true);
    }
}
