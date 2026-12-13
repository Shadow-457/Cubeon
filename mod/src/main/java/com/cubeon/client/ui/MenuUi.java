package com.cubeon.client.ui;

/** Compact charcoal controls shared by the in-game menus. */
public final class MenuUi {
    public static int SURFACE = 0xFF12161B, SURFACE_HI = 0xFF1A2027,
            SELECTED = 0xFF24321D, BORDER = 0xFF303943, BORDER_HI = 0xFF537A2B,
            TEXT = 0xFFE6EDF3, DIM = 0xFFA8B3C0, FAINT = 0xFF798696,
            ACCENT = 0xFF83C13D, ACCENT_HI = 0xFFA6D065, ON_ACCENT = 0xFF15210D;

    private MenuUi() { }

    static { refreshTheme(); }
    public static void refreshTheme() {
        if (ClientUi.V2_MENUS) {
            palette(new int[]{ClientUi.ACCENT, ClientUi.SURFACE, ClientUi.SURFACE_HI,
                    ClientUi.BORDER_HI, ClientUi.TEXT, ClientUi.DIM});
        } else {
            palette(ClientTheme.colors());
        }
    }
    public static void palette(int[] colors) {
        ACCENT=0xFF000000|colors[0]; SURFACE=0xFF000000|colors[1]; SURFACE_HI=0xFF000000|colors[2];
        BORDER=0xFF000000|colors[3]; TEXT=0xFF000000|colors[4]; DIM=0xFF000000|colors[5];
        SELECTED=ClientUi.mix(SURFACE_HI,ACCENT,.15f); BORDER_HI=ClientUi.mix(BORDER,ACCENT,.55f);
        ACCENT_HI=ClientUi.mix(ACCENT,TEXT,.35f); FAINT=ClientUi.mix(SURFACE,DIM,.72f); ON_ACCENT=SURFACE;
    }

    public static void panel(ClientUi.Shapes canvas, int x, int y, int w, int h, int radius,
                             int fill, int border, float fade) {
        if (w <= 0 || h <= 0) return;
        int r = Math.max(0, Math.min(ClientUi.V2_MENUS ? 10 : 6, Math.min(radius, Math.min(w, h) / 2)));
        if (ClientUi.V2_MENUS || fill >>> 24 == 0) {
            ClientUi.rounded(canvas, x, y, w, h, r, ClientUi.alpha(fill, fade));
            int rim = ClientUi.alpha(border, fade);
            if (rim >>> 24 == 0) return;
            canvas.fill(x + r, y, x + w - r, y + 1, rim);
            canvas.fill(x + r, y + h - 1, x + w - r, y + h, rim);
            canvas.fill(x, y + r, x + 1, y + h - r, rim);
            canvas.fill(x + w - 1, y + r, x + w, y + h - r, rim);
            if (canvas.textures() && r > 0) {
                for (int dy = 0; dy < 2; dy++) for (int dx = 0; dx < 2; dx++)
                    canvas.image("textures/ui/rounded-rims.png", x + dx * (w - r), y + dy * (h - r), r, r,
                            (r - 1) * 128 + dx * 64, dy * 64, 64, 64, 2048, 128, rim);
            } else for (int row = 0; row < r; row++) {
                double dy = r - row - .5;
                int inset = (int)Math.ceil(r - Math.sqrt(r * r - dy * dy));
                int inner = row == 0 ? w / 2 : Math.max(inset + 1,
                        1 + (int)Math.ceil(r - 1 - Math.sqrt((r - 1) * (r - 1) - dy * dy)));
                for (int cy : new int[]{y + row, y + h - row - 1}) {
                    canvas.fill(x + inset, cy, x + inner, cy + 1, rim);
                    canvas.fill(x + w - inner, cy, x + w - inset, cy + 1, rim);
                }
            }
            return;
        }
        ClientUi.rounded(canvas, x, y, w, h, r, ClientUi.alpha(border, fade));
        if (w > 2 && h > 2)
            ClientUi.rounded(canvas, x + 1, y + 1, w - 2, h - 2, Math.max(0, r - 1), ClientUi.alpha(fill, fade));
    }

    public static void button(ClientUi.Canvas canvas, int x, int y, int w, int h, String label,
                              float hover, boolean primary, float fade) {
        int fill = ClientUi.mix(primary ? SELECTED : SURFACE_HI, SELECTED, hover);
        panel(canvas, x, y, w, h, Math.min(6, h / 2), fill,
                primary ? BORDER_HI : ClientUi.mix(BORDER, BORDER_HI, hover), fade);
        canvas.text(ClientUi.fit(canvas, label, w - 12), x + w / 2, y + (h - 9) / 2,
                ClientUi.alpha(primary ? TEXT : ClientUi.mix(DIM, TEXT, hover), fade));
    }

    /** Catalogue chrome on the public client uses a two-pixel bevel. */
    public static void pixelPanel(ClientUi.Canvas canvas, int x, int y, int w, int h, int radius,
                                  int fill, int border, float fade) {
        if (ClientUi.V2_MENUS) {
            panel(canvas, x, y, w, h, radius > 0 ? radius : 5, fill, border, fade);
            return;
        }
        if (w < 4 || h < 4) return;
        int rim=ClientUi.alpha(border,fade);
        canvas.fill(x,y,x+w,y+h,rim);
        canvas.fill(x+2,y+2,x+w-2,y+h-2,ClientUi.alpha(fill,fade));
        canvas.fill(x+2,y+2,x+w-2,y+4,ClientUi.alpha(ClientUi.mix(fill,TEXT,.16f),fade));
        canvas.fill(x+2,y+h-4,x+w-2,y+h-2,ClientUi.alpha(ClientUi.mix(fill,0xFF000000,.35f),fade));
    }

    public static void pixelButton(ClientUi.Canvas canvas,int x,int y,int w,int h,String label,
                                   float hover,boolean primary,float fade) {
        int fill=ClientUi.mix(primary?SELECTED:SURFACE_HI,SELECTED,hover);
        pixelPanel(canvas,x,y,w,h,0,fill,primary?ACCENT:ClientUi.mix(BORDER,ACCENT,hover),fade);
        canvas.text(ClientUi.fit(canvas,label,w-12),x+w/2,y+(h-9)/2,
                ClientUi.alpha(primary?TEXT:ClientUi.mix(DIM,TEXT,hover),fade));
    }

    public static void toggle(ClientUi.Canvas canvas, int x, int y, boolean on, float fade) {
        toggle(canvas, x, y, on ? 1 : 0, fade);
    }

    public static void toggle(ClientUi.Canvas canvas, int x, int y, float position, float fade) {
        ClientUi.rounded(canvas, x, y, 24, 12, 6,
                ClientUi.alpha(ClientUi.mix(BORDER, ACCENT, position), fade));
        ClientUi.rounded(canvas, x + 2 + Math.round(position * 12), y + 2, 8, 8, 4,
                ClientUi.alpha(TEXT, fade));
    }

    /** Only drawing moves; callers use the same offset for their hit targets. */
    public static ClientUi.Canvas transform(ClientUi.Canvas canvas, int dy, float opacity) {
        if (dy == 0 && opacity == 1) return canvas;
        return new ClientUi.Canvas() {
            public void fill(int x0, int y0, int x1, int y1, int color) {
                canvas.fill(x0, y0 + dy, x1, y1 + dy, ClientUi.alpha(color, opacity));
            }
            public void text(String value, int x, int y, int color) {
                canvas.text(value, x, y + dy, ClientUi.alpha(color, opacity));
            }
            public void textScaled(String value, int x, int y, int color, float scale) {
                canvas.textScaled(value, x, y + dy, ClientUi.alpha(color, opacity), scale);
            }
            public void symbol(String glyph, int x, int y, int color, float scale) {
                canvas.symbol(glyph, x, y + dy, ClientUi.alpha(color, opacity), scale);
            }
            public int width(String value) { return canvas.width(value); }
            public String translate(String key) { return canvas.translate(key); }
            public boolean textures() { return canvas.textures(); }
            public void image(String path, int x, int y, int w, int h, int u, int v,
                              int rw, int rh, int tw, int th, int color) {
                canvas.image(path, x, y + dy, w, h, u, v, rw, rh, tw, th,
                        ClientUi.alpha(color, opacity));
            }
        };
    }

    public static void mark(ClientUi.Canvas canvas, int x, int y, float fade) {
        if (canvas.textures()) {
            canvas.image("icon.png", x, y, 20, 20, 0, 0, 128, 128, 128, 128, ClientUi.alpha(0xFFFFFFFF, fade));
        } else {
            canvas.fill(x + 4, y + 4, x + 16, y + 16, ClientUi.alpha(0xFF83C13D, fade));
        }
    }

    public static void menuFrame(ClientUi.Canvas canvas, MenuLayout.Frame frame, boolean art) {
        HudMenu.Rect panel = frame.rect(0, 0, MenuLayout.PANEL_W, MenuLayout.PANEL_H);
        panel(canvas, panel.x(), panel.y(), panel.w(), panel.h(), Math.max(2, frame.px(10)),
                MenuLayout.PANEL_FILL, MenuLayout.PANEL_BORDER, 1);
        if (art && canvas.textures()) {
            HudMenu.Rect inside = frame.rect(5, 5, MenuLayout.PANEL_W - 10, MenuLayout.PANEL_H - 10);
            int sourceHeight = 960 * (MenuLayout.PANEL_H - 10) / (MenuLayout.PANEL_W - 10);
            canvas.image(MenuLayout.VERSION_ART, inside.x(), inside.y(), inside.w(), inside.h(),
                    0, (540 - sourceHeight) / 2, 960, sourceHeight, 960, 540, 0x35FFFFFF);
        }
    }

    /** Draw a left-aligned label around the given row center in GUI coordinates. */
    public static void menuText(ClientUi.Canvas canvas, MenuLayout.Frame frame,
                                String text, int x, int middle, int width, int size, int color) {
        if (width <= 0) return;
        float scale = frame.textScale(size);
        String fit = ClientUi.fit(canvas, text, (int)(width / scale));
        canvas.textScaled(fit, x + Math.round(canvas.width(fit) * scale / 2),
                middle - Math.round(4.5f * scale), color, scale);
    }

    public static void navigation(ClientUi.Canvas canvas, MenuLayout.Frame frame, MenuLayout.Page current,
                                  int mouseX, int mouseY) {
        HudMenu.Rect bar = frame.rect(MenuLayout.PAD, MenuLayout.NAV_TOP, MenuLayout.CONTENT_W, MenuLayout.NAV_H);
        panel(canvas, bar.x(), bar.y(), bar.w(), bar.h(), Math.max(2, frame.px(9)), 0xD20B0D0A, MenuLayout.PANEL_BORDER, 1);
        for (MenuLayout.Page page : MenuLayout.Page.values()) {
            HudMenu.Rect tab = frame.nav(page);
            boolean selected = current == page;
            boolean hover = tab.contains(mouseX, mouseY);
            int insert = Math.max(1, frame.px(3));
            int color = selected || hover ? MenuLayout.TEXT : MenuLayout.MUTED;
            ClientUi.rounded(canvas, tab.x() + insert, tab.y() + insert, tab.w() - 2 * insert,
                    tab.h() - 2 * insert, Math.max(2, frame.px(6)), selected ? 0x2146BA34 : hover ? 0x1546BA34 : 0);
            if (selected) {
                int side = Math.max(2, frame.px(16));
                ClientUi.rounded(canvas, tab.x() + side, tab.y() + tab.h() - Math.max(2, frame.px(4)),
                        tab.w() - side * 2, Math.max(1, frame.px(2)), 1, MenuLayout.GREEN);
            }
            float scale = Math.max(.36f, 14 * frame.scale() / 9);
            int textWidth = Math.round(canvas.width(page.label) * scale);
            int groupX = tab.x() + (tab.w() - textWidth - frame.px(23)) / 2;
            int middle = tab.y() + tab.h() / 2;
            canvas.symbol(page.glyph, groupX + frame.px(7), middle, color, 15 * frame.scale() / 11);
            canvas.textScaled(page.label, groupX + frame.px(23) + textWidth / 2, middle - frame.px(7), color, scale);
        }
    }
}
