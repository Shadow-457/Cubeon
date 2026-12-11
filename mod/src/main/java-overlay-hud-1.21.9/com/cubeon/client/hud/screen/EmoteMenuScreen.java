package com.cubeon.client.hud.screen;
import com.cubeon.client.Bridge;
import com.cubeon.client.ui.ClientUi;
import com.cubeon.client.emotes.EmoteClient;
import com.cubeon.client.emotes.EmoteState;
import com.cubeon.client.emotes.EmoteWheel;
import com.cubeon.client.hud.CubeonHudConfig;
import net.minecraft.client.gui.DrawContext;
import net.minecraft.client.gui.screen.Screen;
import net.minecraft.text.Text;
import org.lwjgl.glfw.GLFW;
import net.minecraft.client.input.KeyInput;
import net.minecraft.client.gui.Click;

/** Circular emote picker. B opens; click or 1–8 plays; Esc/right click cancels. */
public final class EmoteMenuScreen extends Screen {
    private final SkinNative backdrop=new SkinNative();
    private final EmoteWheel wheel = new EmoteWheel(CubeonHudConfig.get().emoteFavorites);
    public EmoteMenuScreen() { super(Text.translatable("cubeonclient.menu.emotes")); }
    @Override protected void init() { wheel.layout(this.width, this.height); }
    @Override public void renderBackground(DrawContext context, int mouseX, int mouseY, float delta) {
        backdrop.frost(context,this.width,this.height,delta);
    }
    @Override public void render(DrawContext context, int mouseX, int mouseY, float delta) {
        super.render(context, mouseX, mouseY, delta);
        wheel.render(new EmoteWheel.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) { context.fill(x0, y0, x1, y1, color); }
            public boolean textures() { return true; }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int regionW, int regionH, int textureW, int textureH, int color) {
                ClientUiDraw.image(context, path, x, y, w, h, u, v, regionW, regionH, textureW, textureH, color);
            }
            public void text(String value, int x, int y, int color) {
                var label = ClientUiFont.text(value);
                context.drawText(textRenderer, label, x - textRenderer.getWidth(label) / 2, y, color, false);
            }
            public int width(String value) { return textRenderer.getWidth(ClientUiFont.text(value)); }
            public String translate(String key) { return Text.translatable(key).getString(); }
        }, this.width, this.height, mouseX, mouseY, CubeonHudConfig.get().showEmotes, Bridge.get().emotesReady(), CubeonHudConfig.get().menuAnimations);
    }
    @Override public boolean mouseClicked(Click event, boolean doubleClick) {
        if (event.button() == 1) { close(); return true; }
        if (event.button() == 0) return choose(wheel.hit(event.x(), event.y()));
        return super.mouseClicked(event, doubleClick);
    }
    @Override public boolean keyPressed(KeyInput event) {
        return key(event.key()) || super.keyPressed(event);
    }
    private boolean key(int key) {
        if (key >= GLFW.GLFW_KEY_1 && key <= GLFW.GLFW_KEY_8) return choose(wheel.editing() ? wheel.choiceAt(key - GLFW.GLFW_KEY_1) : key - GLFW.GLFW_KEY_1);
        if (wheel.editing() && key == GLFW.GLFW_KEY_9) return choose(wheel.choiceAt(8));
        if (wheel.editing() && key == GLFW.GLFW_KEY_0) return choose(wheel.choiceAt(9));
        if (wheel.editing() && key == GLFW.GLFW_KEY_BACKSPACE) return wheel.backspace();
        if (wheel.editing() && key == GLFW.GLFW_KEY_PAGE_UP) return wheel.page(-1);
        if (wheel.editing() && key == GLFW.GLFW_KEY_PAGE_DOWN) return wheel.page(1);
        if (key == GLFW.GLFW_KEY_E) { wheel.edit(!wheel.editing()); return true; }
        if (key == GLFW.GLFW_KEY_LEFT || key == GLFW.GLFW_KEY_UP) { wheel.step(-1); return true; }
        if (key == GLFW.GLFW_KEY_RIGHT || key == GLFW.GLFW_KEY_DOWN || key == GLFW.GLFW_KEY_TAB) { wheel.step(1); return true; }
        if (key == GLFW.GLFW_KEY_ENTER || key == GLFW.GLFW_KEY_KP_ENTER) return choose(wheel.selection());
        if (key == GLFW.GLFW_KEY_B) { if (wheel.editing()) { wheel.edit(false); return true; } if (!choose(wheel.selection())) close(); return true; }
        return false;
    }
    @Override public boolean charTyped(net.minecraft.client.input.CharInput event) {
        return wheel.type((char)event.codepoint()) || super.charTyped(event);
    }
    private boolean choose(int selection) {
        if (selection == EmoteWheel.SEARCH) return true;
        if (selection == EmoteWheel.PREVIOUS) return wheel.page(-1);
        if (selection == EmoteWheel.NEXT) return wheel.page(1);
        if (selection == EmoteWheel.EDIT) { wheel.edit(true); return true; }
        if (selection == EmoteWheel.DONE) { wheel.edit(false); return true; }
        if (wheel.editing()) {
            if (selection < 0 || selection >= EmoteState.NAMES.length) return false;
            if (wheel.toggleFavorite(selection)) {
                CubeonHudConfig.get().emoteFavorites = wheel.favorites();
                CubeonHudConfig.save();
            }
            return true;
        }
        if (selection == EmoteWheel.TOGGLE) {
            if (CubeonHudConfig.get().showEmotes) EmoteClient.play(-1);
            CubeonHudConfig.get().showEmotes = !CubeonHudConfig.get().showEmotes;
            CubeonHudConfig.save(); return true;
        }
        if (selection < EmoteWheel.STOP || selection >= wheel.slots() || !CubeonHudConfig.get().showEmotes) return false;
        EmoteClient.play(wheel.emote(selection)); close(); return true;
    }
    @Override public void close() {
        if (wheel.editing()) { wheel.edit(false); return; }
        if (this.client != null) this.client.setScreen(null);
    }
    @Override public boolean shouldPause() { return false; }
}
