package com.cubeon.client.hud.screen;

import com.mojang.blaze3d.platform.InputConstants;
import net.minecraft.client.input.KeyEvent;
import com.cubeon.client.hud.CubeonHudConfig;
import com.cubeon.client.ui.ClientUi;
import com.cubeon.client.ui.HudEditorChrome;
import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHud.Overlay;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.network.chat.Component;

/**
 * Drag editor: enabled peers stay visible beside the selected live widget
 * (highlighted so it is easy to see) and can be dragged anywhere with the left mouse
 * button. Done returns to the menu with the new spot saved.
 */
public final class MoveOverlayScreen extends Screen {
	private static final int PADDING = 2;
    private static final Overlay[] OVERLAYS = Overlay.values();

	private final Screen parent;
    private final HudEditorChrome.Editor editor = new HudEditorChrome.Editor();
	private Overlay overlay;

	/** Grab offset in pixels from the widget's top-left corner to the click point. */
	private double grabX;
	private double grabY;
	private boolean dragging;
	private boolean resizing;
	private int resizeX, resizeY;
	private float resizeBaseWidth, resizeBaseHeight;

	public MoveOverlayScreen(Screen parent) { this(parent, firstEnabled()); }

	public MoveOverlayScreen(Screen parent, Overlay overlay) {
		super(Component.translatable(switch (overlay) {
				case FPS -> "cubeonclient.editor.fps";
				case KEYS -> "cubeonclient.editor.keys";
				case ARMOR -> "cubeonclient.editor.armor";
				case PING -> "cubeonclient.editor.ping";
				case CPS -> "cubeonclient.editor.cps";
                default -> "cubeonclient.hud." + CubeonHud.slotOf(overlay);
			}));
		this.parent = parent;
		this.overlay = overlay;
	}
	private static Overlay firstEnabled() {
		CubeonHudConfig config=CubeonHudConfig.get();
		for(Overlay candidate:OVERLAYS) if(CubeonHud.enabled(candidate,config)) return candidate;
		return Overlay.FPS;
	}

	@Override
	protected void init() { }

	@Override
	public void extractBackground(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float partialTick) {
		// Translucent darkening instead of the vanilla background, so the world and the
		// real HUD stay visible while choosing a spot.
		graphics.fill(0, 0, this.width, this.height, 0x22000000);
	}

	@Override
	public void extractRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float partialTick) {
		super.extractRenderState(graphics, mouseX, mouseY, partialTick);

		if (this.minecraft == null) {
			return;
		}

		CubeonHudConfig config = CubeonHudConfig.get();
		ClientUi.Canvas ui = ClientUi.V2_MENUS ? ClientUiDraw.canvas(graphics, font) : canvas(graphics);
		int x = CubeonHud.posX(overlay, config, this.minecraft, this.width);
		int y = CubeonHud.posY(overlay, config, this.minecraft, this.height);
		int w = CubeonHud.widthOf(overlay, this.minecraft);
		int h = CubeonHud.heightOf(overlay, this.minecraft);

        for (Overlay other : OVERLAYS) {
            if (other == overlay || !CubeonHud.enabled(other, config)) continue;
            CubeonHud.renderPreview(graphics, this.minecraft, config, other, this.width, this.height);
            HudEditorChrome.peer(ui, this.width, this.height,
                    CubeonHud.posX(other, config, this.minecraft, this.width),
                    CubeonHud.posY(other, config, this.minecraft, this.height),
                    CubeonHud.widthOf(other, this.minecraft), CubeonHud.heightOf(other, this.minecraft), x, y, w, h);
        }
        CubeonHud.renderPreview(graphics, this.minecraft, config, overlay, this.width, this.height);

        editor.render(ui, this.width, this.height,
                ui.translate("cubeonclient.hud."+CubeonHud.slotOf(overlay)),
                mouseX, mouseY, x, y, w, h, this.dragging||this.resizing);
	}

	@Override
	public boolean mouseClicked(MouseButtonEvent event, boolean doubleClick) {
        if (event.button() == 1) {
            if (editor.done(this.width, this.height, event.x(), event.y())) { onClose(); return true; }
            if (editor.clickToolbar(event.x(), event.y())) return true;
        }
        if (event.button() == 3) {
            if (ClientUi.V2_MENUS && this.minecraft != null) {
                Overlay target = hitOverlay(event.x(), event.y());
                if (target != null) {
                    CubeonHudMenuScreen.openOverlaySettings(this, target);
                    return true;
                }
            }
            onClose();
            return true;
        }

		// Preserve native screen focus handling before grabbing the preview.
		if (super.mouseClicked(event, doubleClick)) {
			return true;
		}

		// 26.3 moved input from GLFW to SDL, and SDL numbers the mouse buttons
		// from 1 (SDL_BUTTON_LEFT = 1, middle = 2, right = 3) where GLFW started
		// at 0. Vanilla's own ContainerEventHandler now drags on button() == 1;
		// the old "== 0" never matched here, so nothing could ever be grabbed -
		// "can't move the widgets" on 26.3 only. 26.1/26.2 are still GLFW (== 0).
		if (event.button() == 1 && this.minecraft != null) {
			Overlay hit=hitOverlay(event.x(),event.y());
			if(hit==null) return false;
			this.overlay=hit;
			editor.beginChange();
			CubeonHudConfig config = CubeonHudConfig.get();
			int x=CubeonHud.posX(overlay,config,this.minecraft,this.width),y=CubeonHud.posY(overlay,config,this.minecraft,this.height);
			int w=CubeonHud.widthOf(overlay,this.minecraft),h=CubeonHud.heightOf(overlay,this.minecraft);
			if(HudEditorChrome.resizeHandle(x,y,w,h,event.x(),event.y())) {
				float scale=CubeonHud.scaleOf(overlay);
				this.resizeX=x;this.resizeY=y;this.resizeBaseWidth=w/scale;this.resizeBaseHeight=h/scale;
				this.resizing=true;this.dragging=false;return true;
			}
			this.grabX = event.x() - CubeonHud.posX(overlay, config, this.minecraft, this.width);
			this.grabY = event.y() - CubeonHud.posY(overlay, config, this.minecraft, this.height);
			this.dragging = true;
			this.resizing = false;
			return true;
		}

		return false;
	}

	@Override
	public boolean mouseDragged(MouseButtonEvent event, double dragX, double dragY) {
		if (super.mouseDragged(event, dragX, dragY)) {
			return true;
		}

		if (this.resizing && this.minecraft != null) {
			float scale=(float)Math.max((event.x()-this.resizeX)/Math.max(1,this.resizeBaseWidth),
					(event.y()-this.resizeY)/Math.max(1,this.resizeBaseHeight));
			CubeonHudConfig config=CubeonHudConfig.get();
			config.setScaleForLive(CubeonHud.slotOf(overlay),scale);
			CubeonHud.moveTo(overlay,config,this.minecraft,this.resizeX,this.resizeY,this.width,this.height);
			return true;
		}

		if (this.dragging && this.minecraft != null) {
			CubeonHud.moveTo(overlay, CubeonHudConfig.get(), this.minecraft,
					(int) Math.round(event.x() - this.grabX), (int) Math.round(event.y() - this.grabY),
					this.width, this.height);
			return true;
		}

		return false;
	}

	@Override
	public boolean mouseReleased(MouseButtonEvent event) {
		if (this.dragging || this.resizing) {
			this.dragging = false;
			this.resizing = false;
			editor.finishChange();
			CubeonHudConfig.save();
			return true;
		}

		return super.mouseReleased(event);
	}

	@Override
	public void removed() {
		editor.finishChange();
		CubeonHudConfig.save();
	}

	@Override
	public void onClose() {
		CubeonHudConfig.save();

		if (this.minecraft != null) {
			this.minecraft.gui.setScreen(this.parent);
		}
	}

	@Override
	public boolean isPauseScreen() {
		return false;
	}

    @Override public boolean keyPressed(KeyEvent event) {
        return key(event.key()) || super.keyPressed(event);
    }
    private boolean key(int key) {
        if (key == InputConstants.KEY_RETURN || key == InputConstants.KEY_NUMPADENTER) { onClose(); return true; }
        return false;
    }
    private ClientUi.Canvas canvas(GuiGraphicsExtractor graphics) { return new ClientUi.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) { graphics.fill(x0, y0, x1, y1, color); }
            public boolean textures() { return true; }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int regionW, int regionH, int textureW, int textureH, int color) {
                ClientUiDraw.image(graphics, path, x, y, w, h, u, v, regionW, regionH, textureW, textureH, color);
            }
            public void text(String value, int x, int y, int color) {
                var label = ClientUiFont.text(value);
                graphics.text(font, label, x - font.width(label) / 2, y, color, false);
            }
            public int width(String value) { return font.width(ClientUiFont.text(value)); }
            public String translate(String key) { return Component.translatable(key).getString(); }
        }; }

	private Overlay hitOverlay(double mouseX,double mouseY) {
		if(isOverWidget(overlay,mouseX,mouseY)) return overlay;
		CubeonHudConfig config=CubeonHudConfig.get();
		for(int i=OVERLAYS.length-1;i>=0;i--) {
			Overlay candidate=OVERLAYS[i];
			if(candidate!=overlay&&CubeonHud.enabled(candidate,config)&&isOverWidget(candidate,mouseX,mouseY)) return candidate;
		}
		return null;
	}
	private boolean isOverWidget(Overlay target,double mouseX, double mouseY) {
		CubeonHudConfig config = CubeonHudConfig.get();
		int x = CubeonHud.posX(target, config, this.minecraft, this.width) - PADDING;
		int y = CubeonHud.posY(target, config, this.minecraft, this.height) - PADDING;
		int w = CubeonHud.widthOf(target, this.minecraft) + 2 * PADDING;
		int h = CubeonHud.heightOf(target, this.minecraft) + 2 * PADDING;

		return mouseX >= x && mouseX <= x + w && mouseY >= y && mouseY <= y + h;
	}
}
