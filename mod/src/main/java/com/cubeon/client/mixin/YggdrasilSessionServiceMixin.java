package com.cubeon.client.mixin;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

import java.util.UUID;

/**
 * Preserve Cubeon's offline proxy compatibility for its launcher placeholder.
 * In-Game Account Switcher supplies a real session token after Microsoft login.
 * Those joins use authlib normally, including its error handling.
 */
@Mixin(targets = "com.mojang.authlib.yggdrasil.YggdrasilMinecraftSessionService",
       remap = false)
public abstract class YggdrasilSessionServiceMixin {

    private static final Logger LOGGER = LoggerFactory.getLogger("cubeon-client");

    /**
     * One log line per session, not one per join attempt, so a reconnect loop
     * against a strict server does not spam the game log.
     */
    private static boolean cubeon$warned;

    // The UUID overload is available in authlib 6–9. Target it explicitly so
    // authlib 4's GameProfile overload and authlib 10's new service stay native.
    @Inject(method = "joinServer(Ljava/util/UUID;Ljava/lang/String;Ljava/lang/String;)V",
            at = @At("HEAD"), cancellable = true,
            remap = false, require = 0)
    private void cubeon$skipSessionCheck(UUID profileId, String accessToken,
                                         String serverId, CallbackInfo ci) {
        if (!"0".equals(accessToken)) return;
        ci.cancel();
        if (!cubeon$warned) {
            cubeon$warned = true;
            LOGGER.info("Cubeon Client: using the launcher offline session.");
        }
    }
}
