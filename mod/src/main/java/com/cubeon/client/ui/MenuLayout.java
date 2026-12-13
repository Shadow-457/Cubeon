package com.cubeon.client.ui;

/** Layout in v2 design units, shared across the native Fabric screens. */
public final class MenuLayout {
    public static final float DESIGN_W = 1600, DESIGN_H = 900;
    public static final float DEFAULT_ZOOM = 1.2f, MIN_ZOOM = .75f;
    public static final int PANEL_W = 1320, PANEL_H = 680, PAD = 22;
    public static final int BAR_H = 56, NAV_H = 34, LIST_GAP = 14;
    public static final int CONTENT_W = PANEL_W - 2 * PAD;
    public static final int GRID_TOP = PAD + BAR_H + LIST_GAP;
    public static final int GRID_H = PANEL_H - BAR_H - NAV_H - 3 * PAD - LIST_GAP;
    public static final int NAV_TOP = PANEL_H - PAD - NAV_H;
    public static final int MOD_COLUMNS = 3, CARD_H = 86, CARD_GAP = 14;
    public static final int CARD_W = (CONTENT_W - (MOD_COLUMNS - 1) * CARD_GAP) / MOD_COLUMNS;
    public static final int CHAT_RAIL_W = 224, CHAT_PAD = 12, CHAT_CONTROL_GAP = 6;
    public static final int CHAT_HEADER_H = 42, CHAT_ROW_H = 32, CHAT_ROW_GAP = 4;
    public static final int CHAT_AVATAR = 22, CHAT_FIELD_H = 32, CHAT_SEND_W = 64;
    public static final int CHAT_TEXT = 15, CHAT_LINE_H = 19;
    public static final int CHAT_BUBBLE_X = 10, CHAT_BUBBLE_Y = 6, CHAT_BUBBLE_GAP = 5;
    public static final int CHAT_OUTGOING = 0xFF254621, CHAT_INCOMING = 0xFF222920;
    public static final int SETTINGS_LEFT_W = 540, SETTINGS_GAP = 22, SETTINGS_PREVIEW_H = 310;
    public static final int EDITOR_TOP = 26, EDITOR_H = 54, EDITOR_BUTTON = 36, EDITOR_GAP = 8;
    public static final int EDITOR_PAD = 20, EDITOR_EDGE = 9, EDITOR_DONE_GAP = 12;
    public static final String VERSION_ART = "textures/gui/fx/wilderness-bound.png";
    public static final int PANEL_FILL = 0xE80A0D0B, PANEL_BORDER = 0xFF39422F;
    public static final int TEXT = 0xFFDDF6D5, MUTED = 0xFFC2D7BA, GREEN = 0xFF46BA34;

    public enum Page {
        MODS("Mods", "\uE9B0"), FRIENDS("Friends", "\uEA21"), COSMETICS("Cosmetics", "\uF19E"),
        EDIT("Edit HUD", "\uE150"), SETTINGS("Settings", "\uE8B8");

        public final String label;
        public final String glyph;

        Page(String label, String glyph) {
            this.label = label;
            this.glyph = glyph;
        }
    }

    private MenuLayout() { }

    public static float baseScale(float width, float height) {
        return Math.min(width / DESIGN_W, height / DESIGN_H) * .92f;
    }

    public static float zoom(float width, float height, float wanted) {
        float fit = baseScale(width, height);
        float room = fit <= 0 ? DEFAULT_ZOOM :
                .98f * Math.min(width / (PANEL_W * fit), height / (PANEL_H * fit));
        return Math.max(MIN_ZOOM, Math.min(wanted, Math.min(1.5f, room)));
    }

    public static Frame frame(int width, int height, float requestedZoom) {
        float scale = Math.max(.01f, baseScale(width, height) * zoom(width, height, requestedZoom));
        int designX = (Math.round(width / scale) - PANEL_W) / 2;
        int designY = (Math.round(height / scale) - PANEL_H) / 2;
        return new Frame(Math.round(designX * scale), Math.round(designY * scale), scale);
    }

    public record Frame(int left, int top, float scale) {
        public int px(float distance) { return Math.round(distance * scale); }
        public int x(float distance) { return left + px(distance); }
        public int y(float distance) { return top + px(distance); }
        public float textScale(int size) { return scale * size / 9; }

        public HudMenu.Rect rect(int x, int y, int width, int height) {
            return new HudMenu.Rect(x(x), y(y), px(x + width) - px(x), px(y + height) - px(y));
        }

        public HudMenu.Rect nav(Page page) {
            int width = CONTENT_W / Page.values().length;
            return rect(PAD + width * page.ordinal(), NAV_TOP, width, NAV_H);
        }
    }
}
