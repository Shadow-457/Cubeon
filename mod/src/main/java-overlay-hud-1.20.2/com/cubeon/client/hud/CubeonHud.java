package com.cubeon.client.hud;

import com.cubeon.client.hud.screen.ClientUiDraw;
import com.cubeon.client.ui.ClientUi;
import com.cubeon.client.ui.MenuUi;
import com.cubeon.client.hud.screen.MoveOverlayScreen;
import net.fabricmc.fabric.api.client.rendering.v1.HudRenderCallback;
import net.minecraft.client.MinecraftClient;
import net.minecraft.client.gui.DrawContext;
import net.minecraft.entity.EquipmentSlot;
import net.minecraft.item.ItemStack;
import net.minecraft.entity.player.PlayerEntity;
import net.minecraft.util.hit.EntityHitResult;
import net.minecraft.util.hit.HitResult;
import net.minecraft.util.math.Box;
import net.minecraft.util.math.Vec3d;

import java.util.ArrayDeque;

/**
 * The five movable HUD overlays: FPS, keystrokes (W / A S D / LMB RMB / space, lit
 * green while held), armour durability, ping and a CPS counter. The keystroke boxes
 * read the player's real movement and attack bindings, so rebinding in controls also
 * rebinds the display. Everything can be dragged anywhere from the Cubeon Client menu.
 */
public final class CubeonHud {
	/** Which of the overlays a screen method refers to. */
	public enum Overlay {
		FPS,
		KEYS,
		ARMOR,
		PING,
		CPS, CLOCK, SYSTEM, POTIONS, COORDINATES, DIRECTION, BIOME, DAYLIGHT, COMBO
	}

	static final int KEY_SIZE = 20;
	static final int GAP = 2;
	static final int MOUSE_BUTTON_WIDTH = (3 * KEY_SIZE + GAP) / 2;
	static final int SPACE_HEIGHT = 6;

	// Armour rows: a real item icon with the remaining durability next to it, the
	// layout used by the usual PvP clients - helmet, chestplate, leggings, boots.
	// Only worn, damageable items get a row; empty slots are simply skipped. The
	// held item and offhand deliberately have no row (2026-10-28): their durability
	// is already on the hotbar, and this HUD is about armour.
	static final int ARMOR_ICON_SIZE = 16;
	static final int ARMOR_ROW_HEIGHT = 16;
	static final int ARMOR_SLOTS = 4;
	static final int ARMOR_WIDTH = 44;
	static final int ARMOR_HEIGHT = ARMOR_SLOTS * ARMOR_ROW_HEIGHT;


	private static final int BOX_BACKGROUND = 0xC814161B;
	private static final int BOX_BACKGROUND_DOWN = 0xE0245B2A;
	private static final int BOX_BORDER = 0xFF33363C;
	private static final int BOX_BORDER_DOWN = 0xFF57C96B;
	private static final int KEY_TEXT = 0xFF8C8C92;
	private static final int KEY_TEXT_DOWN = 0xFFFFFFFF;
	private static final int FPS_BACKGROUND = 0x88000000;
	private static final int DIM_TEXT = 0xFF6A6A70;

	private static final int COLOR_GOOD = 0xFF57C96B;
	private static final int COLOR_OK = 0xFFFFD75F;
	private static final int COLOR_BAD = 0xFFFF5F5F;

	// CPS sampling: press edges collected once per rendered frame, pruned to the last second.
	private static final ArrayDeque<Long> LEFT_CLICKS = new ArrayDeque<>();
	private static final ArrayDeque<Long> RIGHT_CLICKS = new ArrayDeque<>();
	private static boolean wasAttackDown;
	private static boolean wasUseDown;

	private CubeonHud() {
	}

	public static void register() {
		LegacyHealthProjection.register();
		// This version's Fabric API predates HudElementRegistry, so the older
		// event-based callback is used instead. The second lambda parameter is unused.
		HudRenderCallback.EVENT.register((context, tickDelta) -> render(context));
	}

	private static void render(DrawContext context) {
		MinecraftClient client = MinecraftClient.getInstance();

		if (client.player == null) {
			return;
		}

		sampleClicks(client);

		// Debug tools (F3/F3+B) keep the HUD visible. F1 still hides it,
		// and the position editor draws its own live ghost instead.
		if (client.options.hudHidden || client.currentScreen instanceof MoveOverlayScreen) {
			return;
		}

		CubeonHudConfig config = CubeonHudConfig.get();
		int screenW = context.getScaledWindowWidth();
		int screenH = context.getScaledWindowHeight();

		if (config.showFps) {
			renderOverlay(context, client, config, Overlay.FPS, screenW, screenH, CubeonHud::renderFps);
		}

		if (config.showKeys) {
			renderOverlay(context, client, config, Overlay.KEYS, screenW, screenH,
					(drawContext, minecraftClient, x, y) -> renderKeys(drawContext, minecraftClient, x, y, false));
		}

		if (config.showArmor) {
			renderOverlay(context, client, config, Overlay.ARMOR, screenW, screenH, CubeonHud::renderArmor);
		}

		if (config.showPing) {
			renderOverlay(context, client, config, Overlay.PING, screenW, screenH, CubeonHud::renderPing);
		}

		if (config.showCps) {
			renderOverlay(context, client, config, Overlay.CPS, screenW, screenH, CubeonHud::renderCps);
		}

        if (config.extrasEnabled()) {
            for (Overlay overlay : Overlay.values()) if (overlay.ordinal() >= 5 && config.extraEnabled(slotOf(overlay)))
                renderOverlay(context, client, config, overlay, screenW, screenH,
                        (draw, mc, x, y) -> renderExtra(draw, mc, overlay, x, y, false));
        }

        com.cubeon.client.hud.screen.FriendsToastRenderer.render(context, client, screenW, screenH);

		LegacyHealthProjection.render(context, client);
	}

	/** Counts press edges of the attack/use bindings once per frame. */
	private static void sampleClicks(MinecraftClient client) {
		boolean attack = client.options.attackKey.isPressed();
		boolean use = client.options.useKey.isPressed();
		long now = System.currentTimeMillis();

		if (attack && !wasAttackDown) {
			LEFT_CLICKS.addLast(now);
		}

		if (use && !wasUseDown) {
			RIGHT_CLICKS.addLast(now);
		}

		wasAttackDown = attack;
		wasUseDown = use;

		prune(LEFT_CLICKS, now);
		prune(RIGHT_CLICKS, now);
	}

	private static void prune(ArrayDeque<Long> clicks, long now) {
		while (!clicks.isEmpty() && now - clicks.peekFirst() > 1000L) {
			clicks.removeFirst();
		}
	}

	// ------------------------------------------------------------- size & placement math

	public static int widthOf(Overlay overlay, MinecraftClient client) {
		int base = switch (overlay) {
			case FPS -> fpsWidth(client);
			case KEYS -> widgetWidth();
			case ARMOR -> ARMOR_WIDTH;
			case PING -> pingWidth(client);
			case CPS -> cpsWidth(client);
			default -> ExtraHud.width(HudFeatures.at(overlay.ordinal()), client.textRenderer::getWidth);
		};
		return Math.max(1, Math.round(base * CubeonHud.scaleOf(overlay)));
	}

	public static int heightOf(Overlay overlay, MinecraftClient client) {
		int base = switch (overlay) {
			case FPS -> fpsHeight(client);
			case KEYS -> widgetHeight();
			case ARMOR -> ARMOR_HEIGHT;
			case PING -> client.textRenderer.fontHeight + 3;
			case CPS -> cpsHeight(client);
			default -> ExtraHud.height(HudFeatures.at(overlay.ordinal()));
		};
		return Math.max(1, Math.round(base * CubeonHud.scaleOf(overlay)));
	}

	public static int widgetWidth() {
		return 3 * KEY_SIZE + 2 * GAP;
	}

	public static int widgetHeight() {
		return 3 * KEY_SIZE + 3 * GAP + SPACE_HEIGHT;
	}

	public static int posX(Overlay overlay, CubeonHudConfig config, MinecraftClient client, int screenW) {
		float fraction = switch (overlay) {
			case FPS -> config.fpsX;
			case KEYS -> config.keysX;
			case ARMOR -> config.armorX;
			case PING -> config.pingX;
			case CPS -> config.cpsX;
			default -> config.extra(slotOf(overlay)).x;
		};
		return Math.round(fraction * Math.max(0, screenW - widthOf(overlay, client)));
	}

	public static int posY(Overlay overlay, CubeonHudConfig config, MinecraftClient client, int screenH) {
		float fraction = switch (overlay) {
			case FPS -> config.fpsY;
			case KEYS -> config.keysY;
			case ARMOR -> config.armorY;
			case PING -> config.pingY;
			case CPS -> config.cpsY;
			default -> config.extra(slotOf(overlay)).y;
		};
		return Math.round(fraction * Math.max(0, screenH - heightOf(overlay, client)));
	}

	/** Stores a new top-left pixel position of an overlay as clamped fractions. */
	public static void moveTo(Overlay overlay, CubeonHudConfig config, MinecraftClient client,
			int x, int y, int screenW, int screenH) {
		int freeX = Math.max(0, screenW - widthOf(overlay, client));
		int freeY = Math.max(0, screenH - heightOf(overlay, client));
		float fractionX = freeX == 0 ? 0.0F : (float) x / freeX;
		float fractionY = freeY == 0 ? 0.0F : (float) y / freeY;

		switch (overlay) {
			case FPS -> {
				config.fpsX = CubeonHudConfig.clamp01(fractionX);
				config.fpsY = CubeonHudConfig.clamp01(fractionY);
			}
			case KEYS -> {
				config.keysX = CubeonHudConfig.clamp01(fractionX);
				config.keysY = CubeonHudConfig.clamp01(fractionY);
			}
			case ARMOR -> {
				config.armorX = CubeonHudConfig.clamp01(fractionX);
				config.armorY = CubeonHudConfig.clamp01(fractionY);
			}
			case PING -> {
				config.pingX = CubeonHudConfig.clamp01(fractionX);
				config.pingY = CubeonHudConfig.clamp01(fractionY);
			}
			case CPS -> {
				config.cpsX = CubeonHudConfig.clamp01(fractionX);
				config.cpsY = CubeonHudConfig.clamp01(fractionY);
			}
			default -> {
                var value = config.extra(slotOf(overlay));
                value.x = CubeonHudConfig.clamp01(fractionX); value.y = CubeonHudConfig.clamp01(fractionY);
            }
		}
	}

	/**
	 * Draws one overlay at its own size. A single transform around the whole HUD
	 * cannot work any more: each overlay has a size of its own
	 * ({@link CubeonHudConfig#scaleFor(String)}), so its pixels are scaled and
	 * its screen position is divided by that same scale.
	 */
	private static void renderOverlay(DrawContext context, MinecraftClient client, CubeonHudConfig config,
			Overlay overlay, int screenW, int screenH, OverlayRenderer renderer) {
		float scale = config.scaleFor(slotOf(overlay));
		context.getMatrices().push();
		context.getMatrices().scale(scale, scale, 1.0F);
		renderer.render(context, client,
				Math.round(posX(overlay, config, client, screenW) / scale),
				Math.round(posY(overlay, config, client, screenH) / scale));
		context.getMatrices().pop();
	}

	/** Enabled overlays are previewed without changing the player's visibility choices. */
    public static boolean enabled(Overlay overlay, CubeonHudConfig config) {
        return switch (overlay) {
            case FPS -> config.showFps; case KEYS -> config.showKeys;
            case ARMOR -> config.showArmor; case PING -> config.showPing; case CPS -> config.showCps;
            default -> config.extraEnabled(slotOf(overlay));
        };
    }
    public static void renderPreview(DrawContext context, MinecraftClient client, CubeonHudConfig config,
                                     Overlay overlay, int screenW, int screenH) {
        OverlayRenderer renderer = switch (overlay) {
            case FPS -> CubeonHud::renderFps;
            case KEYS -> (d,c,x,y) -> renderKeys(d,c,x,y,true);
            case ARMOR -> CubeonHud::renderArmor;
            case PING -> CubeonHud::renderPing;
            case CPS -> CubeonHud::renderCps;
            default -> (d,c,x,y) -> renderExtra(d,c,overlay,x,y,true);
        };
        renderOverlay(context,client,config,overlay,screenW,screenH,renderer);
    }

	/** One overlay's saved size, including the legacy shared-size fallback. */
	public static float scaleOf(Overlay overlay) {
		return CubeonHudConfig.get().scaleFor(slotOf(overlay));
	}

	/** The config slot name of an overlay ("fps", "keys", ...). */
	public static String slotOf(Overlay overlay) {
		return switch (overlay) {
			case FPS -> "fps";
			case KEYS -> "keys";
			case ARMOR -> "armor";
			case PING -> "ping";
			case CPS -> "cps";
			default -> HudFeatures.at(overlay.ordinal()).slot;
		};
	}

	@FunctionalInterface
	private interface OverlayRenderer {
		void render(DrawContext context, MinecraftClient client, int x, int y);
	}

	// ------------------------------------------------------------------------ drawing

	public static void renderFps(DrawContext context, MinecraftClient client, int x, int y) {
		String text = client.getCurrentFps() + " FPS";
		int textWidth = client.textRenderer.getWidth(text);

		ClientUi.hudCard(extraCanvas(context, client), x, y, textWidth + 4, fpsHeight(client), FPS_BACKGROUND);
		context.drawTextWithShadow(client.textRenderer, text, x + 2, y + 1, 0xFFFFFFFF);
	}

	public static void renderKeys(DrawContext context, MinecraftClient client, int x, int y, boolean preview) {
		int secondRowY = y + KEY_SIZE + GAP;
		int thirdRowY = y + 2 * (KEY_SIZE + GAP);

		// W sits centred above the A S D row; held keys light up green.
		keyBox(context, client, x + KEY_SIZE + GAP, y, KEY_SIZE, KEY_SIZE, "W",
				preview || client.options.forwardKey.isPressed());
		keyBox(context, client, x, secondRowY, KEY_SIZE, KEY_SIZE, "A",
				preview || client.options.leftKey.isPressed());
		keyBox(context, client, x + KEY_SIZE + GAP, secondRowY, KEY_SIZE, KEY_SIZE, "S",
				preview || client.options.backKey.isPressed());
		keyBox(context, client, x + 2 * (KEY_SIZE + GAP), secondRowY, KEY_SIZE, KEY_SIZE, "D",
				preview || client.options.rightKey.isPressed());

		keyBox(context, client, x, thirdRowY, MOUSE_BUTTON_WIDTH, KEY_SIZE, "LMB",
				preview || client.options.attackKey.isPressed());
		keyBox(context, client, x + MOUSE_BUTTON_WIDTH + GAP, thirdRowY, MOUSE_BUTTON_WIDTH, KEY_SIZE, "RMB",
				preview || client.options.useKey.isPressed());

		spaceBar(context, client, x, y + 3 * (KEY_SIZE + GAP), widgetWidth(), preview || client.options.jumpKey.isPressed());
	}

	public static void renderArmor(DrawContext context, MinecraftClient client, int x, int y) {
		if (client.player == null) {
			return;
		}

		var player = client.player;
		ItemStack[] stacks = {
				player.getEquippedStack(EquipmentSlot.HEAD),
				player.getEquippedStack(EquipmentSlot.CHEST),
				player.getEquippedStack(EquipmentSlot.LEGS),
				player.getEquippedStack(EquipmentSlot.FEET),
		};

		int row = 0;

		boolean[] showSlots = {
				CubeonHudConfig.get().showArmorHelmet,
				CubeonHudConfig.get().showArmorChest,
				CubeonHudConfig.get().showArmorLegs,
				CubeonHudConfig.get().showArmorFeet,
		};

		for (int i = 0; i < stacks.length; i++) {
			if (!showSlots[i]) {
				continue;
			}

			ItemStack stack = stacks[i];

			if (stack.isEmpty() || stack.getMaxDamage() <= 0) {
				continue;
			}

			int rowY = y + row * ARMOR_ROW_HEIGHT;
			context.drawItem(stack, x, rowY);

			// Remaining uses, the number shown next to the icon.
			int remaining = stack.getMaxDamage() - stack.getDamage();
			context.drawTextWithShadow(client.textRenderer, String.valueOf(remaining),
					x + ARMOR_ICON_SIZE + 3, rowY + 4, 0xFFFFFFFF);
			row++;
		}
	}

	public static void renderPing(DrawContext context, MinecraftClient client, int x, int y) {
		String text;
		int color;

		var handler = client.getNetworkHandler();
		var entry = handler == null || client.player == null ? null : handler.getPlayerListEntry(client.player.getUuid());

		if (entry == null) {
			text = "Ping: --";
			color = DIM_TEXT;
		} else {
			int latency = entry.getLatency();
			text = "Ping: " + latency + " ms";
			color = latency <= 60 ? COLOR_GOOD : latency <= 130 ? COLOR_OK : COLOR_BAD;
		}

		ClientUi.hudCard(extraCanvas(context, client), x, y, pingWidth(client), client.textRenderer.fontHeight + 3, FPS_BACKGROUND);
		context.drawTextWithShadow(client.textRenderer, text, x + 2, y + 1, color);
	}

	public static void renderCps(DrawContext context, MinecraftClient client, int x, int y) {
		int lineHeight = client.textRenderer.fontHeight + 2;

		ClientUi.hudCard(extraCanvas(context, client), x, y, cpsWidth(client), cpsHeight(client), FPS_BACKGROUND);
		context.drawTextWithShadow(client.textRenderer, "LMB: " + LEFT_CLICKS.size() + " CPS", x + 2, y + 1, 0xFFFFFFFF);
		context.drawTextWithShadow(client.textRenderer, "RMB: " + RIGHT_CLICKS.size() + " CPS", x + 2, y + lineHeight + 1, 0xFFFFFFFF);
	}

	private static void drawKeyCard(DrawContext context, MinecraftClient client, int x, int y, int width, int height, boolean down) {
		ClientUi.Canvas canvas = extraCanvas(context, client);
		ClientUi.hudCard(canvas, x, y, width, height, down ? BOX_BACKGROUND_DOWN : BOX_BACKGROUND);
		int border = down ? BOX_BORDER_DOWN : BOX_BORDER;
		if (ClientUi.V2_MENUS) {
			MenuUi.panel(canvas, x, y, width, height, ClientUi.HUD_CARD_RADIUS, 0, border, 1.0f);
		} else {
			drawOutline(context, x, y, width, height, border);
		}
	}

	public static void drawOutline(DrawContext context, int x, int y, int width, int height, int color) {
		context.fill(x, y, x + width, y + 1, color);
		context.fill(x, y + height - 1, x + width, y + height, color);
		context.fill(x, y, x + 1, y + height, color);
		context.fill(x + width - 1, y, x + width, y + height, color);
	}

	private static int fpsWidth(MinecraftClient client) {
		return client.textRenderer.getWidth(client.getCurrentFps() + " FPS") + 4;
	}

	private static int fpsHeight(MinecraftClient client) {
		return client.textRenderer.fontHeight + 3;
	}

	private static int pingWidth(MinecraftClient client) {
		return client.textRenderer.getWidth("Ping: 9999 ms") + 4;
	}

	private static int cpsWidth(MinecraftClient client) {
		return client.textRenderer.getWidth("LMB: 99 CPS") + 4;
	}

	private static int cpsHeight(MinecraftClient client) {
		return 2 * (client.textRenderer.fontHeight + 2) + 2;
	}




	private static void keyBox(DrawContext context, MinecraftClient client, int x, int y,
			int width, int height, String label, boolean down) {
		drawKeyCard(context, client, x, y, width, height, down);

		var textRenderer = client.textRenderer;
		int textX = x + (width - textRenderer.getWidth(label)) / 2;
		int textY = y + (height - textRenderer.fontHeight) / 2;
		context.drawTextWithShadow(textRenderer, label, textX, textY, down ? KEY_TEXT_DOWN : KEY_TEXT);
	}

	private static void spaceBar(DrawContext context, MinecraftClient client, int x, int y, int width, boolean down) {
		drawKeyCard(context, client, x, y, width, SPACE_HEIGHT, down);

		// The little dash in the middle, like the usual keystrokes mods draw.
		int dashX = x + width / 2 - 5;
		int dashY = y + SPACE_HEIGHT / 2;
		context.fill(dashX, dashY, dashX + 10, dashY + 1, down ? KEY_TEXT_DOWN : KEY_TEXT);
	}


    /** Names and bars share the projected label plane, including walking/hurt tilt. */
    private static void applyEnemyPose(DrawContext context, EnemyHealthBar.Pose pose) {
        context.getMatrices().peek().getPositionMatrix().mul(new org.joml.Matrix4f()
                .m00(pose.rightX()).m01(pose.rightY()).m10(pose.downX()).m11(pose.downY())
                .m30(pose.originX()).m31(pose.originY()));
    }

    public static void drawEnemyName(DrawContext context, MinecraftClient client, net.minecraft.text.Text label,
                                     EnemyHealthBar.Pose pose) {
        context.getMatrices().push();
        try {
            applyEnemyPose(context, pose);
            context.drawTextWithShadow(client.textRenderer, label,
                    -client.textRenderer.getWidth(label) / 2, 0, 0xFFE4E7EB);
        } finally {
            context.getMatrices().pop();
        }
    }

    public static void drawEnemyBar(DrawContext context, MinecraftClient client,
                                    EnemyHealthBar.Pose pose, int hearts) {
        context.getMatrices().push();
        try {
            applyEnemyPose(context, pose);
            EnemyHealthBar.drawLocal((x, y, right, bottom, color) ->
                    fillEnemyRect(context, x, y, right, bottom, color), hearts);
            context.drawTextWithShadow(client.textRenderer, Integer.toString(hearts),
                    Math.round(EnemyHealthBar.numberX(hearts)), EnemyHealthBar.TOP, 0xFFE4E7EB);
        } finally {
            context.getMatrices().pop();
        }
    }

    /** Unit quads keep health-bar coordinates fractional until native rasterization. */
    public static void fillEnemyRect(DrawContext context, float x, float y, float right, float bottom, int color) {
        context.getMatrices().push();
        try {
            context.getMatrices().translate(x, y, 0);
            context.getMatrices().scale(right - x, bottom - y, 1.0F);
            context.fill(0, 0, 1, 1, color);
        } finally {
            context.getMatrices().pop();
        }
    }

    public static boolean screenOpen() { var client = MinecraftClient.getInstance(); return client.currentScreen != null; }
    public static boolean hudHidden() { var client = MinecraftClient.getInstance(); return client.options.hudHidden; }
    public static void renderExtra(DrawContext context, MinecraftClient client, Overlay overlay, int x, int y, boolean preview) {
        ExtraHud.render(extraCanvas(context, client), HudFeatures.at(overlay.ordinal()), x, y, preview);
        if (overlay == Overlay.POTIONS) for (int i = 0; i < ExtraHud.effects().size(); i++) {
            if (ExtraHud.effects().get(i).icon() instanceof net.minecraft.client.texture.Sprite icon) { com.cubeon.client.hud.screen.ClientUiDraw.effect(context, icon, x + 2, y + 1 + i * 12); }
        }
    }
    private static ClientUi.Canvas extraCanvas(DrawContext context, MinecraftClient client) {
        return new ClientUi.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) { context.fill(x0, y0, x1, y1, color); }
            public boolean textures() { return true; }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int regionW, int regionH, int textureW, int textureH, int color) {
                ClientUiDraw.image(context, path, x, y, w, h, u, v, regionW, regionH, textureW, textureH, color);
            }
            public void text(String value, int centerX, int y, int color) { context.drawTextWithShadow(client.textRenderer, value, centerX - client.textRenderer.getWidth(value) / 2, y, color); }
            public int width(String value) { return client.textRenderer.getWidth(value); }
            public String translate(String key) { return net.minecraft.text.Text.translatable(key).getString(); }
        };
    }
}
