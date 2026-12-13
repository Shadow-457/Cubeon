package com.cubeon.client.ui;

import com.cubeon.client.hud.CubeonHudConfig;
import com.cubeon.client.hud.CubeonHudConfig.Layout;
import java.util.ArrayDeque;

/** Floating toolbars and selection frame; native screens retain drag/scale/save ownership. */
public final class HudEditorChrome {
    private HudEditorChrome() { }

    public static final class Editor {
        private static final String TITLE = "Editing HUD layout";
        private static final String[] TOOL_ICONS = {"\uE166", "\uE15A", "\uF053"};
        private static final int HISTORY_LIMIT = 20;
        private final ArrayDeque<Layout> undo = new ArrayDeque<>();
        private final ArrayDeque<Layout> redo = new ArrayDeque<>();
        private final HudMenu.Rect[] tools = new HudMenu.Rect[TOOL_ICONS.length];
        private Layout before;
        private HudMenu.Rect bar, done;

        public void beginChange() {
            if (ClientUi.V2_MENUS) before = CubeonHudConfig.get().layout();
        }

        public void finishChange() {
            if (before == null) return;
            if (!before.sameAs(CubeonHudConfig.get().layout())) {
                remember(undo, before);
                redo.clear();
            }
            before = null;
        }

        private static void remember(ArrayDeque<Layout> history, Layout layout) {
            history.addLast(layout);
            if (history.size() > HISTORY_LIMIT) history.removeFirst();
        }

        private void restore(ArrayDeque<Layout> from, ArrayDeque<Layout> to) {
            if (from.isEmpty()) return;
            var config = CubeonHudConfig.get();
            remember(to, config.layout());
            config.restoreLayout(from.removeLast());
        }

        public boolean done(int width, int height, double x, double y) {
            return ClientUi.V2_MENUS ? done != null && done.contains(x, y) : HudEditorChrome.done(width, height, x, y);
        }

        public boolean clickToolbar(double x, double y) {
            if (bar == null || !bar.contains(x, y)) return false;
            if (tools[0].contains(x, y)) restore(undo, redo);
            else if (tools[1].contains(x, y)) restore(redo, undo);
            else if (tools[2].contains(x, y)) {
                beginChange();
                CubeonHudConfig.resetPositions();
                finishChange();
            } else return true;
            CubeonHudConfig.save();
            return true;
        }

        public void render(ClientUi.Canvas canvas, int width, int height, String title,
                           int mouseX, int mouseY, int x, int y, int w, int h, boolean dragging) {
            if (!ClientUi.V2_MENUS) {
                HudEditorChrome.render(canvas, width, height, title, mouseX, mouseY, x, y, w, h, dragging);
                return;
            }
            renderSelection(canvas, width, height, x, y, w, h, dragging);
            float scale = Math.max(.01f, MenuLayout.baseScale(width, height));
            int titleWidth = (int)Math.ceil(canvas.width(TITLE) * 15 / 9f);
            int doneWidth = (int)Math.ceil(canvas.width("Done") * 15 / 9f) + 2 * MenuLayout.EDITOR_PAD;
            int buttonsWidth = TOOL_ICONS.length * MenuLayout.EDITOR_BUTTON + (TOOL_ICONS.length - 1) * MenuLayout.EDITOR_GAP;
            int barWidth = 2 * MenuLayout.EDITOR_PAD + titleWidth + buttonsWidth
                    + MenuLayout.EDITOR_DONE_GAP + doneWidth + MenuLayout.EDITOR_EDGE;
            MenuLayout.Frame frame = new MenuLayout.Frame((width - Math.round(barWidth * scale)) / 2, 0, scale);
            bar = frame.rect(0, MenuLayout.EDITOR_TOP, barWidth, MenuLayout.EDITOR_H);
            MenuUi.panel(canvas, bar.x(), bar.y(), bar.w(), bar.h(), frame.px(14), 0xD90B0D0A, MenuLayout.PANEL_BORDER, 1);
            int buttonY = MenuLayout.EDITOR_TOP + (MenuLayout.EDITOR_H - MenuLayout.EDITOR_BUTTON) / 2;
            MenuUi.menuText(canvas, frame, TITLE, frame.x(MenuLayout.EDITOR_PAD), bar.y() + bar.h() / 2,
                    frame.px(titleWidth + 4), 15, 0xFFFFFFFF);
            int doneX = barWidth - MenuLayout.EDITOR_EDGE - doneWidth;
            int toolX = doneX - MenuLayout.EDITOR_DONE_GAP - buttonsWidth;
            for (int i = 0; i < TOOL_ICONS.length; i++) {
                HudMenu.Rect button = frame.rect(toolX + i * (MenuLayout.EDITOR_BUTTON + MenuLayout.EDITOR_GAP),
                        buttonY, MenuLayout.EDITOR_BUTTON, MenuLayout.EDITOR_BUTTON);
                tools[i] = button;
                boolean active = i == 0 ? !undo.isEmpty() : i == 1 ? !redo.isEmpty() : true;
                boolean hover = active && button.contains(mouseX, mouseY);
                MenuUi.panel(canvas, button.x(), button.y(), button.w(), button.h(), frame.px(10),
                        hover ? 0xED1A2015 : 0xD90B0D0A, MenuLayout.PANEL_BORDER, 1);
                canvas.symbol(TOOL_ICONS[i], button.x() + button.w() / 2, button.y() + button.h() / 2,
                        active ? MenuLayout.TEXT : MenuUi.FAINT, 20 * scale / 11);
            }
            done = frame.rect(doneX, buttonY, doneWidth, MenuLayout.EDITOR_BUTTON);
            MenuUi.panel(canvas, done.x(), done.y(), done.w(), done.h(), frame.px(10),
                    done.contains(mouseX, mouseY) ? 0xFF3A742F : 0xFF275623, MenuLayout.GREEN, 1);
            canvas.textScaled("Done", done.x() + done.w() / 2, done.y() + (done.h() - frame.px(15)) / 2,
                    0xFFFFFFFF, frame.textScale(15));
        }
    }

    public static boolean overlaps(int x, int y, int w, int h, int px, int py, int pw, int ph) {
        return x < px + pw && x + w > px && y < py + ph && y + h > py;
    }
    public static void peer(ClientUi.Canvas canvas, int width, int height, int x, int y, int w, int h,
                            int selectedX, int selectedY, int selectedW, int selectedH) {
        int color = overlaps(x,y,w,h,selectedX,selectedY,selectedW,selectedH)
                ? (ClientUi.V2_MENUS ? ClientUi.ACCENT : 0xD8FFC070) : 0x80939393;
        int left=Math.max(0,x-2),top=Math.max(0,y-2),right=Math.min(width,x+w+2),bottom=Math.min(height,y+h+2);
        if(right<=left||bottom<=top) return;
        outline(canvas, left, top, right, bottom, color);
    }
    private static void outline(ClientUi.Canvas canvas, int left, int top, int right, int bottom, int color) {
        if (ClientUi.V2_MENUS) {
            MenuUi.panel(canvas, left, top, right - left, bottom - top, 5, 0, color, 1);
            return;
        }
        canvas.fill(left,top,right,Math.min(bottom,top+1),color);
        canvas.fill(left,Math.max(top,bottom-1),right,bottom,color);
        canvas.fill(left,top,Math.min(right,left+1),bottom,color);
        canvas.fill(Math.max(left,right-1),top,right,bottom,color);
    }
    public static boolean done(int width, int height, double x, double y) {
        int panelWidth = Math.min(340, width - 24), left = (width - panelWidth) / 2;
        return x >= left + panelWidth - 80 && x < left + panelWidth - 8 && y >= height - 40 && y < height - 16;
    }
    public static boolean resizeHandle(int x, int y, int w, int h, double px, double py) {
        int left=x+w-9,top=y+h-9;
        return px>=left-2&&px<=x+w+3&&py>=top-2&&py<=y+h+3;
    }
    public static void render(ClientUi.Canvas canvas, int width, int height, String title,
                              int mouseX, int mouseY, int x, int y, int w, int h, boolean dragging) {
        int panelWidth = Math.min(340, width - 24), left = (width - panelWidth) / 2;
        MenuUi.panel(canvas, left, 12, panelWidth, 38, 10, MenuUi.SURFACE, MenuUi.BORDER_HI, 1);
        MenuUi.mark(canvas, left + 10, 22, 1);
        ClientUi.left(canvas, canvas.translate("cubeonclient.hud.editor"), left + 36, 20, MenuUi.TEXT);
        ClientUi.left(canvas, ClientUi.fit(canvas, title, panelWidth - 48), left + 36, 33, MenuUi.DIM);
        MenuUi.panel(canvas, left, height - 46, panelWidth, 36, 10, MenuUi.SURFACE, MenuUi.BORDER_HI, 1);
        ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.hud.drag_hint"), panelWidth - 104),
                left + 12, height - 32, MenuUi.DIM);
        MenuUi.button(canvas, left + panelWidth - 80, height - 40, 72, 24,
                canvas.translate("cubeonclient.emotes.done"), done(width, height, mouseX, mouseY) ? 1 : 0, true, 1);
        renderSelection(canvas, width, height, x, y, w, h, dragging);
    }

    private static void renderSelection(ClientUi.Canvas canvas, int width, int height,
                                        int x, int y, int w, int h, boolean dragging) {
        int color = dragging ? MenuUi.ACCENT_HI : MenuUi.ACCENT;
        // Draw the frame inside the screen even for widgets anchored flush to an edge.
        int x0 = Math.max(0, x - 3), y0 = Math.max(0, y - 3);
        int x1 = Math.min(width, x + w + 3), y1 = Math.min(height, y + h + 3);
        outline(canvas, x0, y0, x1, y1, color);
        int handleX=Math.max(x0,x1-9),handleY=Math.max(y0,y1-9);
        if (ClientUi.V2_MENUS) {
            MenuUi.panel(canvas, handleX, handleY, x1 - handleX, y1 - handleY, 3, MenuUi.SURFACE, color, 1);
        } else {
            canvas.fill(handleX,handleY,x1,y1,ClientUi.alpha(MenuUi.SURFACE,1));
            canvas.fill(handleX,Math.max(handleY,y1-2),x1,y1,color);
            canvas.fill(Math.max(handleX,x1-2),handleY,x1,y1,color);
        }
        canvas.fill(Math.max(handleX,x1-4),Math.max(handleY,y1-4),x1-2,y1-2,color);
        canvas.fill(Math.max(handleX,x1-7),Math.max(handleY,y1-4),x1-5,y1-2,color);
        canvas.fill(Math.max(handleX,x1-4),Math.max(handleY,y1-7),x1-2,y1-5,color);
    }
}
