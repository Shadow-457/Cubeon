package com.cubeon.client.hud.screen;
import com.cubeon.client.hud.CubeonHudConfig;
import net.minecraft.client.gui.DrawContext;
import net.minecraft.client.gui.screen.Screen;
import net.minecraft.text.Text;
import org.lwjgl.glfw.GLFW;
import net.minecraft.client.input.KeyInput;
import net.minecraft.client.gui.Click;

import com.cubeon.client.hud.CubeonHud;
import com.cubeon.client.hud.CubeonHud.Overlay;
import com.cubeon.client.ui.ClientUi;
import com.cubeon.client.ui.HudMenu;
import com.cubeon.client.ui.MenuLayout;

/** Cubeon HUD settings, with custom cards and native input adapters. */
public final class CubeonHudMenuScreen extends Screen {
    private final SkinNative backdrop = new SkinNative();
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
        public boolean canEditHud() { return client != null && client.player != null; }
    };
    private final Screen origin;
    public CubeonHudMenuScreen() { this(null); }
    public CubeonHudMenuScreen(Screen origin) {
        super(Text.translatable("cubeonclient.menu.title"));
        this.origin = origin;
    }
    public static void openPage(MenuLayout.Page page, Screen parent) {
        var client = net.minecraft.client.MinecraftClient.getInstance();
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
        if (next != null) client.setScreen(next);
    }
    static void openOverlaySettings(Screen editor, Overlay overlay) {
        var details = new CubeonHudMenuScreen(editor);
        details.menu.showOverlaySettings(overlay.ordinal());
        net.minecraft.client.MinecraftClient.getInstance().setScreen(details);
    }
    @Override protected void init() { menu.layout(this.width, this.height); }
    @Override public void renderBackground(DrawContext context, int mouseX, int mouseY, float delta) {
        backdrop.draw(context, this.width, this.height, delta);
    }
    @Override public void render(DrawContext context, int mouseX, int mouseY, float delta) {
        super.render(context, mouseX, mouseY, delta);
        menu.render(canvas(context), this.width, this.height, mouseX, mouseY, settings);
        ClientUiDraw.hudPreview(context, menu.preview(), this.width, this.height);
    }

    private ClientUi.Canvas canvas(DrawContext context) {
        return ClientUiDraw.canvas(context, textRenderer);
    }
    @Override public boolean mouseClicked(Click event, boolean doubleClick) {
        if (event.button() == 1) { close(); return true; }
        if (event.button() == 0) { boolean handled = menu.beginScale(event.x(), event.y()) || choose(menu.hit(event.x(), event.y())); return handled; }
        return super.mouseClicked(event, doubleClick);
    }
    @Override public boolean mouseDragged(Click event, double dx, double dy) {
        return event.button() == 0 && menu.dragScale(event.x()) || super.mouseDragged(event, dx, dy);
    }
    @Override public boolean mouseReleased(Click event) {
        return event.button() == 0 && menu.finishScale() || super.mouseReleased(event);
    }
    @Override public boolean keyPressed(KeyInput event) {
        return key(event.key()) || super.keyPressed(event);
    }

    @Override public boolean charTyped(net.minecraft.client.input.CharInput event) {
        return menu.type(event.codepoint()) || super.charTyped(event);
    }
    @Override public boolean mouseScrolled(double x, double y, double horizontal, double amount) {
        return menu.scroll(amount < 0 ? 1 : -1);
    }

    private boolean key(int key) {
        if (key == GLFW.GLFW_KEY_ESCAPE && origin instanceof MoveOverlayScreen && menu.showingDetails()) { close(); return true; }
        if (key == GLFW.GLFW_KEY_ESCAPE && menu.back()) return true;
        if (key == GLFW.GLFW_KEY_BACKSPACE && menu.backspace()) return true;
        if (menu.searchFocused()) {
            if (key == GLFW.GLFW_KEY_ENTER) menu.activate(HudMenu.NONE);
            return true;
        }
        if (key == GLFW.GLFW_KEY_LEFT && menu.adjustScale(-.01f)) return true;
        if (key == GLFW.GLFW_KEY_RIGHT && menu.adjustScale(.01f)) return true;
        if (key == GLFW.GLFW_KEY_SLASH) { menu.focusSearchShortcut(); return true; }
        if (key >= GLFW.GLFW_KEY_1 && key <= GLFW.GLFW_KEY_5) return choose((key - GLFW.GLFW_KEY_1) * 3);
        if (key == GLFW.GLFW_KEY_LEFT || key == GLFW.GLFW_KEY_UP) { menu.step(-1); return true; }
        if (key == GLFW.GLFW_KEY_RIGHT || key == GLFW.GLFW_KEY_DOWN || key == GLFW.GLFW_KEY_TAB) { menu.step(1); return true; }
        if (key == GLFW.GLFW_KEY_ENTER || key == GLFW.GLFW_KEY_KP_ENTER || key == GLFW.GLFW_KEY_SPACE) return choose(menu.selection());
        if (key == GLFW.GLFW_KEY_G) return choose(HudMenu.FRIENDS);
        if (key == GLFW.GLFW_KEY_E) return choose(HudMenu.EMOTES);
        if (key == GLFW.GLFW_KEY_RIGHT_SHIFT) { close(); return true; }
        return false;
    }

    private boolean choose(int action) {
        if (action < 0 || action >= HudMenu.ACTION_COUNT) return false;
        if (action == HudMenu.BACK && origin instanceof MoveOverlayScreen) { close(); return true; }
        menu.press(action);
        net.minecraft.client.gui.widget.ButtonWidget.builder(Text.empty(), button -> { }).build().playDownSound(client.getSoundManager());
        if (menu.activate(action)) return true;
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
                    if (origin instanceof MoveOverlayScreen) close();
                    else if (this.client != null && this.client.player != null)
                        this.client.setScreen(new MoveOverlayScreen(this, overlay));
                }
                case 2 -> { /* Size is controlled by the slider, including arrow keys. */ }
            }
            return true;
        }
        switch (action) {
            case HudMenu.HUD_EDITOR -> { if (this.client != null && this.client.player != null) this.client.setScreen(new MoveOverlayScreen(this)); }
            case HudMenu.SKINS -> { if (this.client != null) this.client.setScreen(new SkinLibraryScreen(this)); }
            case HudMenu.FRIENDS -> { if (this.client != null) this.client.setScreen(new FriendsChatScreen(this)); }
            case HudMenu.EMOTES -> { if (this.client != null) this.client.setScreen(new EmoteMenuScreen()); }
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
            case HudMenu.DONE -> close();
        }
        return true;
    }

    @Override public void removed() { menu.finishScale(); CubeonHudConfig.save(); }
    @Override public void close() {
        CubeonHudConfig.save();
        if (this.client != null) this.client.setScreen(origin);
    }
    @Override public boolean shouldPause() { return origin != null && origin.shouldPause(); }
}
