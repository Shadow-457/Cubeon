package com.cubeon.client.hud.screen;

import net.minecraft.client.Minecraft;
import com.cubeon.client.hud.CubeonHudConfig;
import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;
import com.mojang.blaze3d.platform.InputConstants;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;

import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHud.Overlay;
import com.cubeon.client.ui.ClientUi;
import com.cubeon.client.ui.HudMenu;
import com.cubeon.client.ui.MenuLayout;

/** Cubeon HUD settings, with custom cards and native input adapters. */
public final class CubeonHudMenuScreen extends Screen {
    private static final Overlay[] OVERLAYS = Overlay.values();
    private final HudMenu menu = new HudMenu();
    private final HudMenu.Settings settings = new HudMenu.Settings() {
        public boolean visible(int index) {
            var config = CubeonHudConfig.get();
            return switch (OVERLAYS[index]) {
                case FPS -> config.showFps; case KEYS -> config.showKeys;
                case ARMOR -> config.showArmor; case PING -> config.showPing; case CPS -> config.showCps;
                default -> config.extraEnabled(CubeonHud.slotOf(OVERLAYS[index]));
            };
        }
        public float scale(int index) { return CubeonHud.scaleOf(OVERLAYS[index]); }
        public void setScale(int index, float value) { CubeonHudConfig.get().setScaleForLive(CubeonHud.slotOf(OVERLAYS[index]), value); }
        public void save() { CubeonHudConfig.save(); }
        public boolean menuAnimations() { return CubeonHudConfig.get().menuAnimations; }
        public float menuScale() { return CubeonHudConfig.get().menuScale; }
        public void setMenuScale(float value) { CubeonHudConfig.get().menuScale = value; }
        public boolean ownNameTag() { return CubeonHudConfig.get().showOwnNameTag; }
        public boolean health() { return CubeonHudConfig.get().showEnemyHealth; }
        public boolean animations() { return CubeonHudConfig.get().cosmeticAnimations; }
        public boolean wingDepth() { return CubeonHudConfig.get().wingDepth; }
        public boolean otherCosmetics() { return CubeonHudConfig.get().showOtherCosmetics; }
        public boolean cameraBlur() { return CubeonHudConfig.get().cameraMotionBlur; }
        public boolean fullBright() { return CubeonHudConfig.get().fullBright; }
        public boolean removeFog() { return CubeonHudConfig.get().removeFog; }
        public float blurIntensity() { return CubeonHudConfig.get().cameraBlurIntensity; }
        public void setBlurIntensity(float value) { CubeonHudConfig.get().cameraBlurIntensity=value; com.cubeon.client.hud.blur.CameraBlurRenderer.reset(); }
        public boolean sprint() { return CubeonHudConfig.get().autoSprint; }
        public boolean worldClock() { return CubeonHudConfig.get().worldClock; }
        public boolean armorSlot(int slot) { return CubeonHudConfig.get().armorSlot(slot); }
        public void toggleArmorSlot(int slot) { CubeonHudConfig.get().toggleArmorSlot(slot); }
        public boolean canEditHud() { return minecraft != null && minecraft.player != null; }
    };
    private final Screen origin;
    public CubeonHudMenuScreen() { this(null); }
    public CubeonHudMenuScreen(Screen origin) {
        super(Component.translatable("cubeonclient.menu.title"));
        this.origin = origin;
    }
    public static void open() { Minecraft.getInstance().gui.setScreen(new CubeonHudMenuScreen()); }
    public static void openPage(MenuLayout.Page page, Screen parent) {
        var client = net.minecraft.client.Minecraft.getInstance();
        CubeonHudMenuScreen mods = parent instanceof CubeonHudMenuScreen menu ? menu : new CubeonHudMenuScreen(parent);
        Screen next = switch (page) {
            case MODS, SETTINGS -> {
                mods.menu.activate(page == MenuLayout.Page.MODS ? HudMenu.MODS : HudMenu.CLIENT_SETTINGS);
                yield mods;
            }
            case FRIENDS -> new FriendsChatScreen(mods);
            case COSMETICS -> new SkinLibraryScreen(mods);
            case EDIT -> client.player == null ? null : new MoveOverlayScreen(mods);
        };
        if (next != null) client.gui.setScreen(next);
    }
    static void openOverlaySettings(Screen editor, Overlay overlay) {
        var details = new CubeonHudMenuScreen(editor);
        details.menu.showOverlaySettings(overlay.ordinal());
        Minecraft.getInstance().gui.setScreen(details);
    }
    @Override protected void init() { menu.layout(this.width, this.height); }
    @Override public void extractBackground(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float partialTick) {
        if (minecraft.level == null) extractPanorama(graphics, partialTick);
        extractBlurredBackground(graphics);
        graphics.fill(0, 0, this.width, this.height, 0x9309090C);
    }
    @Override public void extractRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float partialTick) {
        super.extractRenderState(graphics, mouseX, mouseY, partialTick);
        menu.render(canvas(graphics), this.width, this.height, mouseX, mouseY, settings);
        ClientUiDraw.hudPreview(graphics, menu.preview(), this.width, this.height);
        syncTextInput();
        var search = menu.inputControl();
        if (menu.searchFocused() && search != null) {
            minecraft.textInputManager().setTextInputArea(search.x(), search.y(),
                    search.x() + search.w(), search.y() + search.h());
        }
    }

    private ClientUi.Canvas canvas(GuiGraphicsExtractor graphics) {
        return ClientUiDraw.canvas(graphics, font);
    }
    @Override public boolean mouseClicked(MouseButtonEvent event, boolean doubleClick) {
        if (event.button() == InputConstants.MOUSE_BUTTON_RIGHT) { onClose(); return true; }
        if (event.button() == InputConstants.MOUSE_BUTTON_LEFT) { boolean handled = menu.beginScale(event.x(), event.y()) || choose(menu.hit(event.x(), event.y())); syncTextInput(); return handled; }
        return super.mouseClicked(event, doubleClick);
    }
    @Override public boolean mouseDragged(MouseButtonEvent event, double dx, double dy) {
        return event.button() == InputConstants.MOUSE_BUTTON_LEFT && menu.dragScale(event.x()) || super.mouseDragged(event, dx, dy);
    }
    @Override public boolean mouseReleased(MouseButtonEvent event) {
        return event.button() == InputConstants.MOUSE_BUTTON_LEFT && menu.finishScale() || super.mouseReleased(event);
    }
    @Override public boolean keyPressed(KeyEvent event) {
        boolean handled = key(event.key()) || super.keyPressed(event);
        syncTextInput();
        return handled;
    }

    // SDL only delivers CharacterEvents while a text-input owner is active.
    private void syncTextInput() {
        if (minecraft.gui.screen() == this)
            minecraft.textInputManager().onTextInputFocusChange(this, menu.searchFocused());
    }
    @Override public boolean isInputCaptured() { return menu.searchFocused(); }

    @Override public boolean charTyped(net.minecraft.client.input.CharacterEvent event) {
        return menu.type(event.codepoint()) || super.charTyped(event);
    }
    @Override public boolean mouseScrolled(double x, double y, double horizontal, double amount) {
        return menu.scroll(amount < 0 ? 1 : -1);
    }

    private boolean key(int key) {
        if (key == InputConstants.KEY_ESCAPE && origin instanceof MoveOverlayScreen && menu.showingDetails()) { onClose(); return true; }
        if (key == InputConstants.KEY_ESCAPE && menu.back()) return true;
        if (key == InputConstants.KEY_BACKSPACE && menu.backspace()) return true;
        if (menu.searchFocused()) {
            if (key == InputConstants.KEY_RETURN || key == InputConstants.KEY_NUMPADENTER) menu.activate(HudMenu.NONE);
            return true;
        }
        if (key == InputConstants.KEY_LEFT && menu.adjustScale(-.01f)) return true;
        if (key == InputConstants.KEY_RIGHT && menu.adjustScale(.01f)) return true;
        if (key == InputConstants.KEY_SLASH) { menu.focusSearchShortcut(); return true; }
        if (key >= InputConstants.KEY_1 && key <= InputConstants.KEY_5) return choose((key - InputConstants.KEY_1) * 3);
        if (key == InputConstants.KEY_LEFT || key == InputConstants.KEY_UP) { menu.step(-1); return true; }
        if (key == InputConstants.KEY_RIGHT || key == InputConstants.KEY_DOWN || key == InputConstants.KEY_TAB) { menu.step(1); return true; }
        if (key == InputConstants.KEY_RETURN || key == InputConstants.KEY_NUMPADENTER || key == InputConstants.KEY_SPACE) return choose(menu.selection());
        if (key == InputConstants.KEY_G) return choose(HudMenu.FRIENDS);
        if (key == InputConstants.KEY_E) return choose(HudMenu.EMOTES);
        if (key == InputConstants.KEY_RSHIFT) { onClose(); return true; }
        return false;
    }

    private boolean choose(int action) {
        if (action < 0 || action >= HudMenu.ACTION_COUNT) return false;
        if (action == HudMenu.BACK && origin instanceof MoveOverlayScreen) { onClose(); return true; }
        menu.press(action);
        minecraft.getSoundManager().play(net.minecraft.client.resources.sounds.SimpleSoundInstance.forUI(net.minecraft.sounds.SoundEvents.UI_BUTTON_CLICK, 1.0F));
        if (menu.activate(action)) { syncTextInput(); return true; }
        syncTextInput();
        CubeonHudConfig config = CubeonHudConfig.get();
        int overlayIndex = HudMenu.overlayIndex(action);
        if (overlayIndex >= 0) {
            Overlay overlay = OVERLAYS[overlayIndex];
            switch (HudMenu.overlayOperation(action)) {
                case 0 -> {
                    switch (overlay) {
                        case FPS -> config.showFps = !config.showFps;
                        case KEYS -> config.showKeys = !config.showKeys;
                        case ARMOR -> config.showArmor = !config.showArmor;
                        case PING -> config.showPing = !config.showPing;
                        case CPS -> config.showCps = !config.showCps;
                        default -> { var extra = config.extra(CubeonHud.slotOf(overlay)); extra.enabled = !extra.enabled; }
                    }
                    CubeonHudConfig.save();
                }
                case 1 -> {
                    if (origin instanceof MoveOverlayScreen) onClose();
                    else if (this.minecraft != null && this.minecraft.player != null)
                        this.minecraft.gui.setScreen(new MoveOverlayScreen(this, overlay));
                }
                case 2 -> { /* Size is controlled by the slider, including arrow keys. */ }
            }
            return true;
        }
        switch (action) {
            case HudMenu.HUD_EDITOR -> { if (this.minecraft != null && this.minecraft.player != null) this.minecraft.gui.setScreen(new MoveOverlayScreen(this)); }
            case HudMenu.SKINS -> { if (this.minecraft != null) this.minecraft.gui.setScreen(new SkinLibraryScreen(this)); }
            case HudMenu.FRIENDS -> { if (this.minecraft != null) this.minecraft.gui.setScreen(new FriendsChatScreen(this)); }
            case HudMenu.EMOTES -> { if (this.minecraft != null) this.minecraft.gui.setScreen(new EmoteMenuScreen()); }
            case HudMenu.OWN_NAME_TAG -> { config.showOwnNameTag = !config.showOwnNameTag; CubeonHudConfig.save(); }
            case HudMenu.HEALTH -> { config.showEnemyHealth = !config.showEnemyHealth; CubeonHudConfig.save(); }
            case HudMenu.MENU_ANIMATIONS -> { config.menuAnimations = !config.menuAnimations; CubeonHudConfig.save(); }
            case HudMenu.ANIMATIONS -> { config.cosmeticAnimations = !config.cosmeticAnimations; CubeonHudConfig.save(); }
            case HudMenu.WING_DEPTH -> { config.wingDepth = !config.wingDepth; CubeonHudConfig.save(); }
            case HudMenu.OTHER_COSMETICS -> { config.showOtherCosmetics = !config.showOtherCosmetics; CubeonHudConfig.save(); }
            case HudMenu.CAMERA_BLUR -> { config.cameraMotionBlur = !config.cameraMotionBlur;
                com.cubeon.client.hud.blur.CameraBlurRenderer.reset(); CubeonHudConfig.save(); }
            case HudMenu.FULL_BRIGHT -> { config.fullBright = !config.fullBright; CubeonHudConfig.save(); }
            case HudMenu.REMOVE_FOG -> { config.removeFog = !config.removeFog;
                com.cubeon.client.hud.RemoveFog.apply(); CubeonHudConfig.save(); }
            case HudMenu.SPRINT -> { config.autoSprint = !config.autoSprint; CubeonHudConfig.save(); }
            case HudMenu.CLOCK_MODE -> { config.worldClock = !config.worldClock; CubeonHudConfig.save(); }
            case HudMenu.RESET -> { CubeonHudConfig.resetPositions(); CubeonHudConfig.save(); }
            case HudMenu.DONE -> onClose();
        }
        return true;
    }

    @Override public void removed() {
        menu.finishScale();
        minecraft.textInputManager().stopTextInput(this);
        CubeonHudConfig.save();
    }
    @Override public void onClose() {
        CubeonHudConfig.save();
        if (this.minecraft != null) this.minecraft.gui.setScreen(origin);
    }
    @Override public boolean isPauseScreen() { return origin != null && origin.isPauseScreen(); }
}
