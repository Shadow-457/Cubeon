package com.cubeon.client.hud;

import java.lang.reflect.Field;
import java.lang.reflect.Modifier;

/** Uses Minecraft's debug fog switch, which exists from 1.21.2 onward. */
public final class RemoveFog {
    private static final Field FLAG = findFlag();
    private static Boolean previousFogEnabled;

    private RemoveFog() {
    }

    private static Field findFlag() {
        // Loom does not remap these reflection strings. Obfuscated releases
        // from 1.21.2 to 1.21.11 share the same Fabric intermediary IDs.
        Field field = findFlag("net.minecraft.class_758", "field_54018");
        if (field != null) return field;
        field = findFlag("net.minecraft.client.renderer.fog.FogRenderer", "fogEnabled");
        if (field != null) return field;
        field = findFlag("net.minecraft.client.render.fog.FogRenderer", "fogEnabled");
        if (field != null) return field;
        return findFlag("net.minecraft.client.render.BackgroundRenderer", "fogEnabled");
    }

    private static Field findFlag(String renderer, String fieldName) {
        try {
            Class<?> type = Class.forName(renderer, false, RemoveFog.class.getClassLoader());
            Field field = type.getDeclaredField(fieldName);
            if (field.getType() == boolean.class && Modifier.isStatic(field.getModifiers())) {
                field.setAccessible(true);
                return field;
            }
        } catch (ReflectiveOperationException | RuntimeException | LinkageError ignored) {
            // This namespace or fog switch may be unavailable.
        }
        return null;
    }

    /** Whether this Minecraft has the switch the toggle needs. */
    public static boolean available() {
        return FLAG != null;
    }

    /** Applies the saved choice; a no-op where the switch does not exist. */
    public static void apply() {
        if (FLAG == null) return;
        try {
            if (CubeonHudConfig.get().removeFog) {
                boolean enabled = FLAG.getBoolean(null);
                if (previousFogEnabled == null) previousFogEnabled = enabled;
                if (enabled) FLAG.setBoolean(null, false);
            } else if (previousFogEnabled != null) {
                FLAG.setBoolean(null, previousFogEnabled);
                previousFogEnabled = null;
            }
        } catch (IllegalAccessException ignored) {
            // Leave rendering to Minecraft when reflection is refused.
        }
    }
}
