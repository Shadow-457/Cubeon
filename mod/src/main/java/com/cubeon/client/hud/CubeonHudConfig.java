package com.cubeon.client.hud;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import net.fabricmc.loader.api.FabricLoader;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

/**
 * Persisted toggles and overlay positions, stored as cubeon-client-hud.json in the config folder.
 *
 * <p>Positions are kept as fractions of the free space that is left after the overlay's
 * own size is subtracted from the screen, so a saved spot stays at the same relative
 * place at any window size, resolution or aspect ratio.
 */
public final class CubeonHudConfig {
	private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();
	private static final Path FILE = FabricLoader.getInstance().getConfigDir().resolve("cubeon-client-hud.json");
	/**
	 * The HUD's file name before it was renamed (this mod absorbed that mod, and the
	 * old name describes it), read ONCE as a migration so an upgrading player keeps
	 * their overlay positions and toggles instead of silently getting the defaults
	 * back. Never written: the first save lands in {@link #FILE}, after which this
	 * one is dead weight and the player can delete it.
	 */
	private static final Path LEGACY_FILE = FabricLoader.getInstance().getConfigDir().resolve("keyhud.json");

	public boolean showFps = false;
	public boolean showKeys = false;
	public boolean showArmor = false;
	public boolean showPing = false;
	public boolean showCps = false;
	/** Compact bars anchored beneath nearby enemy names, opt-in. */
	public boolean showEnemyHealth = false;
	public boolean showOwnNameTag = false;
	/** All new HUD widgets and movement/render features are opt-in. */
	public java.util.Map<String, ExtraOverlay> extraOverlays = new java.util.HashMap<>();
	public boolean autoSprint = false;
	/** Bright lightmap exposure without changing the vanilla brightness preference. */
	public boolean fullBright = false;
	/** Hide every fog layer (distance, weather, fluid) through the game's own fog switch. */
	public boolean removeFog = false;
	public boolean worldClock = false;
	public static final class ExtraOverlay {
		public boolean enabled = false;
		public float x, y;
		public Float scale = null;
		public ExtraOverlay() { }
		ExtraOverlay(HudFeatures feature) { x = feature.defaultX(); y = feature.defaultY(); }
	}
	public ExtraOverlay extra(String slot) {
		if (extraOverlays == null) extraOverlays = new java.util.HashMap<>();
		HudFeatures feature = HudFeatures.slot(slot);
		if (feature == null || !feature.extra()) throw new IllegalArgumentException("Unknown extra overlay: " + slot);
		return extraOverlays.computeIfAbsent(slot, key -> new ExtraOverlay(feature));
	}
	public boolean extraEnabled(String slot) {
		ExtraOverlay value = extraOverlays == null ? null : extraOverlays.get(slot);
		return value != null && value.enabled;
	}
	public boolean extrasEnabled() {
		for (HudFeatures feature : HudFeatures.ALL)
			if (feature.extra() && extraEnabled(feature.slot)) return true;
		return false;
	}
	/** Keep cosmetics visible but skip all posing when disabled. */
	public boolean cosmeticAnimations = true;
	/** Opening, hover and navigation motion across the client menus. */
	public boolean menuAnimations = true;
	public float menuScale = 1.2F;
	/** Layered curved Giant feathers; false selects the inexpensive flat mesh. */
	public boolean wingDepth = false;
	/** One-time migration: older configs defaulted to the expensive mesh. */
	private int wingDepthConfigVersion = 0;
	/** Saved opt-in for future peer cosmetics; current renderers remain local-only. */
	public boolean showOtherCosmetics = false;
	/** Fixed-exposure camera blur, opt-in; independent of frame rate. */
	public boolean cameraMotionBlur = false;
	/** Exposure multiplier from 0 (none) to 1 (100%). */
	public float cameraBlurIntensity = 1.0F;
	/** Receive and display player emotes, independent of decorative items. */
	public boolean showEmotes = true;
	/** Up to eight favorite names, ordered clockwise from the top of the wheel. */
	public String[] emoteFavorites = com.cubeon.client.emotes.EmoteFavorites.defaults();

	public boolean showArmorHelmet = true;
	public boolean showArmorChest = true;
	public boolean showArmorLegs = true;
	public boolean showArmorFeet = true;

	public boolean armorSlot(int slot) {
		return switch (slot) {
			case 0 -> showArmorHelmet;
			case 1 -> showArmorChest;
			case 2 -> showArmorLegs;
			case 3 -> showArmorFeet;
			default -> throw new IllegalArgumentException("Unknown armor slot: " + slot);
		};
	}

	public void toggleArmorSlot(int slot) {
		switch (slot) {
			case 0 -> showArmorHelmet = !showArmorHelmet;
			case 1 -> showArmorChest = !showArmorChest;
			case 2 -> showArmorLegs = !showArmorLegs;
			case 3 -> showArmorFeet = !showArmorFeet;
			default -> throw new IllegalArgumentException("Unknown armor slot: " + slot);
		}
	}

	/**
	 * Size of each overlay, independent of the others (2026-10-28). A single
	 * global scale made the keystrokes widget and the FPS counter share one
	 * size, so making one readable made the other huge.
	 *
	 * <p>Null means "not set by this version" - {@link #scaleFor(String)} then
	 * falls back to {@link #scale}, which is what an upgraded config's shared
	 * size becomes. The fields stay null in a config saved without ever
	 * touching that overlay, so the old global value keeps working.
	 */
	public Float fpsScale = null;
	public Float keysScale = null;
	public Float armorScale = null;
	public Float pingScale = null;
	public Float cpsScale = null;

	/**
	 * The legacy single size, kept so a config written by an older jar (and an
	 * older jar reading a newer config) still means what it meant. New code
	 * reads per-overlay sizes through {@link #scaleFor(String)}.
	 */
	public float scale = 1.0F;

	/** How far the hold-to-zoom key magnifies: 1 = off, 8 = strongest. */
	public float zoomFactor = 4.0F;

	/** 0 = flush left, 1 = flush right. */
	public float fpsX = 0.0F;
	/** 0 = top, 1 = bottom. */
	public float fpsY = 0.0F;
	/** 0 = flush left, 1 = flush right. */
	public float keysX = 0.0F;
	/** 0 = top, 1 = bottom. */
	public float keysY = 0.55F;
	/** 0 = flush left, 1 = flush right. */
	public float armorX = 1.0F;
	/** 0 = top, 1 = bottom. */
	public float armorY = 0.35F;
	/** 0 = flush left, 1 = flush right. */
	public float pingX = 1.0F;
	/** 0 = top, 1 = bottom. */
	public float pingY = 0.0F;
	/** 0 = flush left, 1 = flush right. */
	public float cpsX = 0.0F;
	/** 0 = top, 1 = bottom. */
	public float cpsY = 0.10F;

	private static CubeonHudConfig instance = new CubeonHudConfig();

	private CubeonHudConfig() {
	}

	public static CubeonHudConfig get() {
		return instance;
	}

	public static void load() {
		com.cubeon.client.ui.ClientTheme.load(FILE.resolveSibling("cubeon-client-theme.properties"));
		try {
			// New name first, then the pre-rename file (see LEGACY_FILE).
			Path source = Files.exists(FILE) ? FILE : (Files.exists(LEGACY_FILE) ? LEGACY_FILE : null);

			if (source != null) {
				CubeonHudConfig loaded = GSON.fromJson(Files.readString(source, StandardCharsets.UTF_8), CubeonHudConfig.class);

				if (loaded != null) {
					instance = loaded;
				}
			}
		} catch (Exception e) {
			CubeonHudClient.LOGGER.warn("Could not read cubeon-client-hud.json, using defaults.", e);
		}

		if (instance.wingDepthConfigVersion < 1) {
			instance.wingDepth = false;
			instance.wingDepthConfigVersion = 1;
		}
		instance.clampAll();
	}

	public static void save() {
		try {
			instance.wingDepthConfigVersion = 1;
			instance.clampAll();
			Files.writeString(FILE, GSON.toJson(instance) + System.lineSeparator(), StandardCharsets.UTF_8);
		} catch (Exception e) {
			CubeonHudClient.LOGGER.warn("Could not write cubeon-client-hud.json.", e);
		}
	}

	private record Placement(float x, float y, Float scale) { }

	/** Undo and reset restore placement without touching the rest of the player's preferences. */
	public static final class Layout {
		private final float sharedScale;
		private final List<Placement> placements;

		private Layout(float sharedScale, List<Placement> placements) {
			this.sharedScale = sharedScale;
			this.placements = List.copyOf(placements);
		}

		public boolean sameAs(Layout other) {
			return sharedScale == other.sharedScale && placements.equals(other.placements);
		}
	}

	public Layout layout() {
		List<Placement> placements = new ArrayList<>(HudFeatures.ALL.length);
		for (HudFeatures feature : HudFeatures.ALL) {
			placements.add(switch (feature) {
				case FPS -> new Placement(fpsX, fpsY, fpsScale);
				case KEYS -> new Placement(keysX, keysY, keysScale);
				case ARMOR -> new Placement(armorX, armorY, armorScale);
				case PING -> new Placement(pingX, pingY, pingScale);
				case CPS -> new Placement(cpsX, cpsY, cpsScale);
				default -> {
					ExtraOverlay extra = extraOverlays == null ? null : extraOverlays.get(feature.slot);
					yield extra == null ? new Placement(feature.defaultX(), feature.defaultY(), null)
							: new Placement(extra.x, extra.y, extra.scale);
				}
			});
		}
		return new Layout(scale, placements);
	}

	public void restoreLayout(Layout layout) {
		scale = layout.sharedScale;
		for (HudFeatures feature : HudFeatures.ALL) {
			Placement p = layout.placements.get(feature.ordinal());
			switch (feature) {
				case FPS -> { fpsX = p.x; fpsY = p.y; fpsScale = p.scale; }
				case KEYS -> { keysX = p.x; keysY = p.y; keysScale = p.scale; }
				case ARMOR -> { armorX = p.x; armorY = p.y; armorScale = p.scale; }
				case PING -> { pingX = p.x; pingY = p.y; pingScale = p.scale; }
				case CPS -> { cpsX = p.x; cpsY = p.y; cpsScale = p.scale; }
				default -> {
					ExtraOverlay extra = extra(feature.slot);
					extra.x = p.x;
					extra.y = p.y;
					extra.scale = p.scale;
				}
			}
		}
	}

	/** Puts every overlay back to its factory position and size. */
	public static void resetPositions() {
		instance.restoreLayout(new CubeonHudConfig().layout());
	}

	public static final float MIN_SCALE = 0.5F;
	public static final float MAX_SCALE = 2.0F;

	/** The size of one overlay ("fps", "keys", "armor", "ping", "cps"). */
	public float scaleFor(String slot) {
		Float value = switch (slot) {
			case "fps" -> fpsScale;
			case "keys" -> keysScale;
			case "armor" -> armorScale;
			case "ping" -> pingScale;
			case "cps" -> cpsScale;
			default -> {
				ExtraOverlay extra = extraOverlays == null ? null : extraOverlays.get(slot);
				yield extra == null ? null : extra.scale;
			}
		};
		return value == null ? clampScale(scale) : clampScale(value);
	}

	/** Sets one overlay's size and saves. Unknown slots are ignored. */
	public void setScaleFor(String slot, float value) {
		setScaleForLive(slot, value);
		save();
	}

	/** Live slider updates stay in memory; the owning screen saves on release. */
	public void setScaleForLive(String slot, float value) {
		float clamped = clampScale(value);
		switch (slot) {
			case "fps" -> fpsScale = clamped;
			case "keys" -> keysScale = clamped;
			case "armor" -> armorScale = clamped;
			case "ping" -> pingScale = clamped;
			case "cps" -> cpsScale = clamped;
			default -> {
				HudFeatures feature = HudFeatures.slot(slot);
				if (feature == null || !feature.extra()) return;
				extra(slot).scale = clamped;
			}
		}
	}

	/** Clears the per-overlay sizes, so every overlay uses {@link #scale} again. */
	public void resetScales() {
		fpsScale = null;
		keysScale = null;
		armorScale = null;
		pingScale = null;
		cpsScale = null;
		if (extraOverlays != null) for (ExtraOverlay value : extraOverlays.values())
			if (value != null) value.scale = null;
		// The reset button means "back to how a fresh install looks", so the
		// legacy shared value goes back to 1.0 too - leaving it at an old
		// global size would make every overlay still oversized after a reset
		// that visibly did nothing.
		scale = 1.0F;
	}

	private static float clampScale(float value) {
		if (Float.isNaN(value)) {
			return 1.0F;
		}
		return Math.max(MIN_SCALE, Math.min(MAX_SCALE, value));
	}

	public static float clamp01(float value) {
		if (Float.isNaN(value)) {
			return 0.0F;
		}

		return Math.max(0.0F, Math.min(1.0F, value));
	}

	private void clampAll() {
		if (extraOverlays == null) extraOverlays = new java.util.HashMap<>();
		extraOverlays.entrySet().removeIf(entry -> {
			HudFeatures feature = HudFeatures.slot(entry.getKey());
			return feature == null || !feature.extra() || entry.getValue() == null;
		});
		for (ExtraOverlay value : extraOverlays.values()) {
			value.x = clamp01(value.x); value.y = clamp01(value.y);
			if (value.scale != null) value.scale = clampScale(value.scale);
		}
		if (!Float.isFinite(menuScale)) menuScale = 1.2F;
		menuScale = Math.max(0.75F, Math.min(1.2F, menuScale));
		if (!Float.isFinite(cameraBlurIntensity)) cameraBlurIntensity = 1.0F;
		cameraBlurIntensity = Math.max(0F, Math.min(1.0F, cameraBlurIntensity));
		emoteFavorites = com.cubeon.client.emotes.EmoteFavorites.normalize(emoteFavorites);
		fpsX = clamp01(fpsX);
		fpsY = clamp01(fpsY);
		keysX = clamp01(keysX);
		keysY = clamp01(keysY);
		armorX = clamp01(armorX);
		armorY = clamp01(armorY);
		pingX = clamp01(pingX);
		pingY = clamp01(pingY);
		cpsX = clamp01(cpsX);
		cpsY = clamp01(cpsY);

		scale = clampScale(scale);

		if (fpsScale != null) fpsScale = clampScale(fpsScale);
		if (keysScale != null) keysScale = clampScale(keysScale);
		if (armorScale != null) armorScale = clampScale(armorScale);
		if (pingScale != null) pingScale = clampScale(pingScale);
		if (cpsScale != null) cpsScale = clampScale(cpsScale);

		// 1 is "no zoom" and would make the hold key look broken, so the
		// useful range starts a little in.
		if (Float.isNaN(zoomFactor)) zoomFactor = 4.0F;
		if (zoomFactor < 1.25F) zoomFactor = 1.25F;
		if (zoomFactor > 8.0F) zoomFactor = 8.0F;
	}
}
