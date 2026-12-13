package com.cubeon.client.hud.screen;
import net.minecraft.text.Text;
import net.minecraft.text.Style;
import net.minecraft.util.Identifier;
import net.minecraft.text.StyleSpriteSource;

/** Custom screen typography; gameplay HUD and resource-pack defaults remain independent. */
final class ClientUiFont {
    private static final Style STYLE = Style.EMPTY.withFont(new StyleSpriteSource.Font(Identifier.tryParse("cubeon-client:ui")));
    private static final Style SYMBOL_STYLE = Style.EMPTY.withFont(new StyleSpriteSource.Font(Identifier.tryParse("cubeon-client:material-symbols-rounded")));
    private ClientUiFont() { }
    static Text text(String value) { return Text.literal(value).setStyle(STYLE); }
    static Text symbol(String value) { return Text.literal(value).setStyle(SYMBOL_STYLE); }
}
