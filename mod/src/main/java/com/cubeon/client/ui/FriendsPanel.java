package com.cubeon.client.ui;

import com.cubeon.client.Bridge;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.function.Function;

/** Custom Cubeon artwork and conversation state. Native adapters provide only text input. */
public final class FriendsPanel {
    public static final int SEND = -2, CLOSE = -3, NONE = -1;
    private static final LinkedHashMap<String, String> DRAFTS = new LinkedHashMap<>();
    private static final LinkedHashMap<String, Long> PENDING = new LinkedHashMap<>();
    private static final int NAV_ACTION = -10;
    private final Bridge bridge;
    private final Function<String, int[]> portraits;
    private String peer = "";
    private long sentId;
    private String draftKey() { return bridge.snapshot().you() + ":" + peer; }
    private int x, y, w, h, rail, friendOffset, drawnOffset, scroll, wrappedWidth, transcriptHeight;
    private float wrappedScale;
    private List<Bridge.Friend> drawnFriends;
    private MenuLayout.Frame frame;
    private float menuScale = MenuLayout.DEFAULT_ZOOM;
    private List<Bridge.ChatMessage> wrappedMessages = List.of();
    private record Bubble(List<String> lines, boolean outgoing, int width, int height, int top) { }
    private final List<Bubble> bubbles = new ArrayList<>();
    private final LinkedHashMap<Bridge.ChatMessage, Bubble> wrapCache = new LinkedHashMap<>();
    private final long opened = System.nanoTime();
    private String localError = "";
    private int pressed = NONE;
    private long pressedUntil;
    public void press(int action) { pressed = action; pressedUntil = System.nanoTime() + 120_000_000L; }
    private int pressOffset(int action) { return pressed == action && System.nanoTime() < pressedUntil ? 2 : 0; }

    public FriendsPanel(Bridge bridge) {
        this(bridge, name -> null);
    }

    public FriendsPanel(Bridge bridge, Function<String, int[]> portraits) {
        this.bridge = bridge;
        this.portraits = portraits;
        bridge.start();
        bridge.wake();
    }

    private int units(int legacy, int design) { return frame == null ? legacy : Math.max(1, frame.px(design)); }
    private int rosterTop() { return units(64, MenuLayout.GRID_TOP + 36); }
    private int rosterPitch() { return units(36, MenuLayout.CHAT_ROW_H + MenuLayout.CHAT_ROW_GAP); }
    private int rosterX() { return x + units(8, MenuLayout.PAD + MenuLayout.CHAT_PAD); }
    private int rosterRight() { return x + rail - units(4, MenuLayout.CHAT_PAD); }
    private int rosterRowHeight() { return units(32, MenuLayout.CHAT_ROW_H); }
    private int friendRows() {
        return Math.max(1, (units(h - 16, MenuLayout.NAV_TOP - 10) - rosterTop()) / rosterPitch());
    }
    private List<Bridge.Friend> friendsOnScreen() {
        return drawnFriends == null ? bridge.snapshot().friends() : drawnFriends;
    }
    public void layout(int width, int height) {
        if (ClientUi.V2_MENUS) {
            frame = MenuLayout.frame(width, height, menuScale);
            x = frame.left(); y = frame.top();
            w = frame.px(MenuLayout.PANEL_W); h = frame.px(MenuLayout.PANEL_H);
            rail = frame.px(MenuLayout.PAD + MenuLayout.CHAT_RAIL_W);
            return;
        }
        w = Math.min(width - 32, Math.min(660, Math.max(288, Math.round(width * .84f))));
        h = Math.min(height - 24, Math.min(380, Math.max(216, Math.round(height * .84f))));
        x = (width - w) / 2; y = (height - h) / 2; rail = Math.max(88, Math.min(156, w / 4));
    }
    public void setMenuScale(float scale) { menuScale = scale; }
    private int bodyX() { return x + rail + units(16, MenuLayout.CHAT_PAD + 1); }
    private int bodyRight() { return x + w - units(16, MenuLayout.PAD + MenuLayout.CHAT_PAD); }
    private HudMenu.Rect closeBox() {
        return frame == null ? new HudMenu.Rect(x+w-36,y+12,24,24) :
                frame.rect(MenuLayout.PANEL_W - MenuLayout.PAD - MenuLayout.CHAT_FIELD_H,
                        MenuLayout.PAD + (MenuLayout.BAR_H - MenuLayout.CHAT_FIELD_H) / 2,
                        MenuLayout.CHAT_FIELD_H, MenuLayout.CHAT_FIELD_H);
    }
    private HudMenu.Rect sendBox() {
        if (frame == null) return new HudMenu.Rect(x+w-44,y+h-44,32,28);
        int height = Math.max(18, frame.px(MenuLayout.CHAT_FIELD_H));
        int width = Math.max(16, frame.px(MenuLayout.CHAT_SEND_W));
        return new HudMenu.Rect(bodyRight() - width,
                frame.y(MenuLayout.GRID_TOP + MenuLayout.GRID_H - MenuLayout.CHAT_PAD - 20) - height,
                width, height);
    }
    public int inputX() { return frame == null ? bodyX() : bodyX() + units(1, 10); }
    public int inputY() { return sendBox().y() + inputTopPadding(); }
    public int inputWidth() { return Math.max(1, sendBox().x() - inputX() - units(12, 16)); }
    public int inputHeight() { return frame == null ? 16 : sendBox().h() - inputTopPadding(); }
    private int inputTopPadding() { return frame == null ? 7 : (sendBox().h() - 9) / 2; }
    private int headerBottom() { return y + units(52, MenuLayout.GRID_TOP + MenuLayout.CHAT_HEADER_H); }
    private int transcriptTop() { return frame == null ? y + 64 : headerBottom() + units(2, MenuLayout.CHAT_CONTROL_GAP); }
    private int transcriptBottom() { return sendBox().y() - units(36, MenuLayout.CHAT_CONTROL_GAP); }
    private int lineHeight() { return units(12, MenuLayout.CHAT_LINE_H); }
    private int bubblePaddingX() { return units(10, MenuLayout.CHAT_BUBBLE_X); }
    private int bubblePaddingY() { return units(6, MenuLayout.CHAT_BUBBLE_Y); }
    private int bubbleGap() { return units(8, MenuLayout.CHAT_BUBBLE_GAP); }
    public static MenuLayout.Page navigationPage(int action) {
        int index = NAV_ACTION - action;
        return index >= 0 && index < MenuLayout.Page.values().length ? MenuLayout.Page.values()[index] : null;
    }
    public String peer() { return peer; }
    public String draft() {
        synchronized (DRAFTS) {
            String key = draftKey();
            Long pending = PENDING.get(key);
            var sent = bridge.chatSent();
            if (pending != null && pending == sent.id()) {
                PENDING.remove(key);
                if (sent.result().ok() && DRAFTS.getOrDefault(key, "").trim().equals(sent.text())) DRAFTS.remove(key);
                if (!sent.result().ok()) localError = sent.result().error();
            } else if (pending != null) sentId = pending;
            return DRAFTS.getOrDefault(key, "");
        }
    }
    public void saveDraft(String text) {
        if (peer.isEmpty()) return;
        synchronized (DRAFTS) {
            if (text.isEmpty()) DRAFTS.remove(draftKey()); else DRAFTS.put(draftKey(), text);
            while (DRAFTS.size() > 32) {
                String oldest = DRAFTS.keySet().iterator().next(); DRAFTS.remove(oldest); PENDING.remove(oldest);
            }
        }
    }
    public boolean ensurePeer() {
        if (peer.isEmpty() && !friendsOnScreen().isEmpty()) { select(0); return true; }
        return false;
    }
    public void select(int index) {
        var friends = friendsOnScreen();
        if (index < 0 || index >= friends.size()) return;
        String next = friends.get(index).name();
        if (next.equals(peer)) return;
        peer = next; scroll = 0; localError = ""; bridge.openChat(peer);
    }
    public void step(int direction) {
        var friends = friendsOnScreen();
        for (int i = 0; i < friends.size(); i++) if (friends.get(i).name().equals(peer)) {
            int next = Math.floorMod(i + direction, friends.size()); select(next);
            friendOffset = Math.max(0, next - friendRows() + 1); return;
        }
        ensurePeer();
    }
    public boolean send(String text) {
        saveDraft(text);
        if (text.isBlank()) return false;
        long id = bridge.sendChat(peer, text);
        if (id == 0) { localError = bridge.chat().sending() ? "Sending…" : "Couldn't send. Keep Cubeon connected and try again."; return false; }
        sentId = id;
        synchronized (DRAFTS) {
            PENDING.put(draftKey(), id);
            while (PENDING.size() > 32) PENDING.remove(PENDING.keySet().iterator().next());
        }
        localError = ""; return true;
    }
    /** Clear this send's unchanged draft only after relay-confirmed shared storage. */
    public boolean completed(String text) {
        var sent = bridge.chatSent();
        if (sentId == 0 || sent.id() != sentId) return false;
        sentId = 0;
        synchronized (DRAFTS) { PENDING.remove(bridge.snapshot().you() + ":" + sent.peer()); }
        if (!sent.result().ok()) { localError = sent.result().error(); return false; }
        if (peer.equals(sent.peer()) && text.trim().equals(sent.text())) { saveDraft(""); return true; }
        synchronized (DRAFTS) {
            if (DRAFTS.getOrDefault(bridge.snapshot().you() + ":" + sent.peer(), "").trim().equals(sent.text())) DRAFTS.remove(bridge.snapshot().you() + ":" + sent.peer());
        }
        return false;
    }
    public void close() { bridge.closeChat(); }
    public int hit(double mx, double my) {
        if (closeBox().contains(mx, my)) return CLOSE;
        if (sendBox().contains(mx, my)) return SEND;
        if (frame != null) for (MenuLayout.Page page : MenuLayout.Page.values()) {
            if (frame.nav(page).contains(mx, my)) return NAV_ACTION - page.ordinal();
        }
        int top = y + rosterTop(), pitch = rosterPitch();
        if (mx >= rosterX() && mx < rosterRight()
                && my >= top && my < top + friendRows() * pitch) {
            int row = (int)my - top;
            int index = drawnOffset + row / pitch;
            if ((frame == null || row % pitch < rosterRowHeight()) && index < friendsOnScreen().size()) {
                return index;
            }
        }
        return NONE;
    }
    public void scroll(double mx, double amount) {
        if (mx < x + rail) {
            int count = friendsOnScreen().size(), visible = friendRows();
            friendOffset = Math.max(0, Math.min(Math.max(0, count - visible), friendOffset - (int)Math.signum(amount) * 3));
        } else scroll = Math.max(0, Math.min(Math.max(0, transcriptHeight - Math.max(1, transcriptBottom() - transcriptTop())),
                scroll + (int)Math.signum(amount) * 36));
    }
    private void avatar(ClientUi.Canvas c, String name, String username, int left, int top, int size, boolean online, float fade) {
        int[] pixels = ClientUi.V2_MENUS && !username.isEmpty() ? portraits.apply(username) : null;
        if (pixels == null) {
            MenuUi.pixelPanel(c, left, top, size, size, 0, MenuUi.SELECTED, MenuUi.BORDER, fade);
            String initial = name.isEmpty() ? "?" : name.substring(0, Character.charCount(name.codePointAt(0))).toUpperCase(java.util.Locale.ROOT);
            float scale = frame == null ? 1 : frame.textScale(12);
            c.textScaled(initial, left + size / 2, top + (size - Math.round(9 * scale)) / 2,
                    ClientUi.alpha(MenuUi.TEXT, fade), scale);
        } else {
            for (int row = 0; row < 8; row++) for (int col = 0; col < 8; col++) {
                c.fill(left + col * size / 8, top + row * size / 8, left + (col + 1) * size / 8,
                        top + (row + 1) * size / 8, ClientUi.alpha(pixels[row * 8 + col], fade));
            }
        }
        int dot = Math.min(size, units(4, 6)), inset = units(2, 2);
        ClientUi.rounded(c, left + size - dot - inset, top + size - dot - inset, dot, dot, frame == null ? 0 : dot / 2,
                ClientUi.alpha(online ? MenuUi.ACCENT : MenuUi.FAINT, fade));
    }
    public void render(ClientUi.Canvas canvas, int width, int height, int mx, int my) {
        render(canvas, width, height, mx, my, true);
    }
    public void render(ClientUi.Canvas canvas, int width, int height, int mx, int my, boolean animate) {
        layout(width, height);
        var snapshot = bridge.snapshot();
        drawnFriends = snapshot.friends();
        float fade = animate ? Math.min(1, (System.nanoTime() - opened) / 160_000_000f) : 1;
        HudMenu.Rect close = closeBox();
        if (frame != null) {
            MenuUi.menuFrame(canvas, frame, true);
            MenuUi.navigation(canvas, frame, MenuLayout.Page.FRIENDS, mx, my);
            MenuUi.menuText(canvas, frame, "Friends & Chat", frame.x(MenuLayout.PAD + MenuLayout.CHAT_PAD),
                    frame.y(MenuLayout.PAD + MenuLayout.BAR_H / 2), close.x() - frame.x(MenuLayout.PAD + MenuLayout.CHAT_PAD),
                    20, MenuLayout.TEXT);
            canvas.symbol("\uE5CD", close.x()+close.w()/2, close.y()+close.h()/2,
                    close.contains(mx,my)?MenuLayout.TEXT:MenuLayout.MUTED, frame.scale()*16/11);
        } else {
            MenuUi.pixelPanel(canvas, x, y, w, h, 10, MenuUi.SURFACE, MenuUi.BORDER_HI, fade);
            MenuUi.mark(canvas, x + 12, y + 16, fade);
            ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.friends.chat_title"), rail - 46),
                    x + 40, y + 21, ClientUi.alpha(MenuUi.TEXT, fade));
            MenuUi.pixelButton(canvas, close.x(), close.y() + pressOffset(CLOSE), close.w(), close.h(), "×",
                    close.contains(mx,my) ? 1 : 0, false, fade);
        }
        canvas.fill(x + rail, y + units(12, MenuLayout.GRID_TOP), x + rail + 1,
                y + units(h - 12, MenuLayout.GRID_TOP + MenuLayout.GRID_H),
                ClientUi.alpha(MenuUi.BORDER, fade));
        int left = bodyX(), bodyWidth = bodyRight() - left;
        var view = bridge.chat();
        var selected = drawnFriends.stream().filter(friend -> friend.name().equals(peer)).findFirst().orElse(null);
        int nameOffset = units(32, MenuLayout.CHAT_AVATAR + 8);
        int headerY = y + units(16, MenuLayout.GRID_TOP);
        int headerIcon = units(24, MenuLayout.CHAT_AVATAR);
        int headerMid = headerY + units(12, MenuLayout.CHAT_HEADER_H / 2);
        if (!peer.isEmpty()) {
            avatar(canvas, selected == null ? peer : selected.displayName(), selected == null ? "" : selected.minecraftUsername(),
                    left, headerMid - headerIcon / 2, headerIcon, selected != null && selected.online(), fade);
            String name = selected == null ? peer : selected.displayName();
            if (frame != null) MenuUi.menuText(canvas, frame, name, left + nameOffset, headerMid,
                    bodyWidth - nameOffset, 16, MenuLayout.TEXT);
            else ClientUi.left(canvas, ClientUi.fit(canvas, name, bodyWidth - nameOffset),
                    left + nameOffset, headerY + 1, ClientUi.alpha(MenuUi.TEXT, fade));
        }
        String status = snapshot.connected()
                ? canvas.translate(selected != null && selected.online() ? "cubeonclient.friends.online_synced" : "cubeonclient.friends.synced")
                : snapshot.connectionLine();
        if (frame == null) ClientUi.left(canvas, ClientUi.fit(canvas, status, bodyWidth - nameOffset),
                left + (peer.isEmpty() ? 0 : nameOffset), headerY + 16,
                ClientUi.alpha(snapshot.connected() ? MenuUi.DIM : MenuUi.FAINT, fade));
        else MenuUi.menuText(canvas, frame, "Friends", rosterX(), y + units(1, MenuLayout.GRID_TOP + 22),
                rosterRight() - rosterX(), 13, MenuLayout.MUTED);
        int rule = headerBottom();
        canvas.fill(left, rule, bodyRight(), rule + 1, ClientUi.alpha(MenuUi.BORDER, fade));
        var friends = drawnFriends;
        int visible = friendRows();
        friendOffset = Math.max(0, Math.min(friendOffset, Math.max(0, friends.size() - visible)));
        drawnOffset = friendOffset;
        for (int i = friendOffset; i < Math.min(friends.size(), friendOffset + visible); i++) {
            var friend = friends.get(i);
            int pitch = rosterPitch(), top = y + rosterTop() + (i - friendOffset) * pitch + (frame == null ? pressOffset(i) : 0);
            boolean active = friend.name().equals(peer);
            int rowX = rosterX(), rowW = rosterRight() - rowX, rowH = rosterRowHeight();
            int face = units(20, MenuLayout.CHAT_AVATAR), nameX = rowX + units(8, 4) + face + units(6, 8);
            if (frame != null) {
                ClientUi.rounded(canvas, rowX, top, rowW, rowH, frame.px(5),
                        active ? 0xFF23381E : hit(mx,my)==i ? 0xFF131711 : 0);
            } else {
                MenuUi.pixelPanel(canvas, rowX, top, rowW, pitch - 4, 0, active ? MenuUi.SELECTED :
                        hit(mx,my)==i ? MenuUi.SURFACE_HI : MenuUi.SURFACE, active ? MenuUi.ACCENT : MenuUi.BORDER, fade);
            }
            avatar(canvas, friend.displayName(), friend.minecraftUsername(), rowX + units(8, 4),
                    top + ((frame == null ? pitch : rowH) - face) / 2,
                    face, friend.online(), fade);
            if (frame != null) {
                int badgeWidth = 0;
                if (friend.unread() > 0) {
                    String unread = friend.unread() > 99 ? "99+" : Integer.toString(friend.unread());
                    float scale = frame.textScale(11);
                    badgeWidth = Math.max(frame.px(18), Math.round(canvas.width(unread) * scale) + frame.px(10));
                    int bx = rosterRight() - badgeWidth - frame.px(4), mid = top + rowH / 2;
                    ClientUi.rounded(canvas, bx, mid - frame.px(8), badgeWidth, frame.px(16), frame.px(6), MenuLayout.GREEN);
                    canvas.textScaled(unread, bx + badgeWidth / 2, mid - Math.round(scale * 4.5f), ClientUi.ON_ACCENT, scale);
                }
                MenuUi.menuText(canvas, frame, friend.displayName(), nameX, top + rowH / 2,
                        rosterRight() - badgeWidth - frame.px(8) - nameX, 14, MenuLayout.TEXT);
            } else ClientUi.left(canvas, ClientUi.fit(canvas, friend.displayName(), rowX + rowW - nameX - 3),
                    nameX, top + 5, ClientUi.alpha(MenuUi.TEXT, fade));
            if (!ClientUi.V2_MENUS) ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate(friend.online() ? "cubeonclient.friends.online" : "cubeonclient.friends.offline"), rail - 52), x + 42, top + 18, ClientUi.alpha(MenuUi.FAINT, fade));
        }
        int top = transcriptTop(), bottom = transcriptBottom();
        if (peer.isEmpty()) {
            ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.friends.empty"), bodyWidth), left, top + 16, ClientUi.alpha(MenuUi.DIM, fade));
            ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.friends.add_hint"), bodyWidth), left, top + 32, ClientUi.alpha(MenuUi.FAINT, fade));
        } else if (view.loading()) {
            for (int i = 0; i < 3 && top + i * 28 + 20 <= bottom; i++) MenuUi.pixelPanel(canvas, left + (i % 2) * 24, top + i * 28, Math.max(16, bodyWidth - 32 - i * 12), 20, 0, MenuUi.SURFACE_HI, MenuUi.BORDER, fade);
        } else {
            int limit = frame == null ? bodyWidth - 16 : Math.min(frame.px(560), bodyWidth * 7 / 10);
            wrap(canvas, view.peer().equals(peer) ? view.messages() : List.of(), Math.max(16, limit));
            int viewport = Math.max(1, bottom - top);
            scroll = Math.min(scroll, Math.max(0, transcriptHeight - viewport));
            int offset = Math.max(0, transcriptHeight - viewport) - scroll;
            if (bubbles.isEmpty()) ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.friends.say_hello"), bodyWidth), left, top + 12, ClientUi.alpha(MenuUi.FAINT, fade));
            for (Bubble bubble : bubbles) {
                int by = top + bubble.top - offset;
                if (by >= bottom || by + bubble.height <= top) continue;
                int bx = bubble.outgoing ? left + bodyWidth - bubble.width : left;
                int clipTop = Math.max(top, by), clipBottom = Math.min(bottom, by + bubble.height);
                // Clip borders along with the bubble; partial rows never draw over the composer.
                ClientUi.Canvas clipped = new ClientUi.Canvas() {
                    public void fill(int x0,int y0,int x1,int y1,int color) {
                        y0=Math.max(clipTop,y0); y1=Math.min(clipBottom,y1);
                        if(y1>y0) canvas.fill(x0,y0,x1,y1,color);
                    }
                    public void text(String text,int x,int y,int color) { canvas.text(text,x,y,color); }
                    public int width(String text) { return canvas.width(text); }
                    public String translate(String key) { return canvas.translate(key); }
                    public boolean textures() { return canvas.textures(); }
                    public void image(String path, int x, int y, int w, int h, int u, int v,
                                      int regionW, int regionH, int textureW, int textureH, int color) {
                        int firstY = Math.max(y, clipTop), lastY = Math.min(y + h, clipBottom);
                        if (lastY <= firstY) return;
                        int firstV = (firstY - y) * regionH / h;
                        int lastV = (lastY - y) * regionH / h;
                        canvas.image(path, x, firstY, w, lastY - firstY, u, v + firstV,
                                regionW, lastV - firstV, textureW, textureH, color);
                    }
                };
                int fill = bubble.outgoing ? MenuUi.SELECTED : MenuUi.SURFACE_HI;
                int border = bubble.outgoing ? MenuUi.BORDER_HI : MenuUi.BORDER;
                if (ClientUi.V2_MENUS) {
                    ClientUi.rounded(clipped, bx, by, bubble.width, bubble.height, frame.px(9),
                            ClientUi.alpha(bubble.outgoing ? MenuLayout.CHAT_OUTGOING : MenuLayout.CHAT_INCOMING, fade));
                } else {
                    MenuUi.pixelPanel(clipped, bx, by, bubble.width, bubble.height, 0, fill, border, fade);
                }
                for (int i = 0; i < bubble.lines.size(); i++) {
                    int lineY = by + (frame == null ? 8 : bubblePaddingY()) + i * lineHeight();
                    String line = bubble.lines.get(i);
                    if (lineY < top || lineY + (frame == null ? 9 : lineHeight()) > bottom) continue;
                    if (frame != null) MenuUi.menuText(canvas, frame, line, bx + bubblePaddingX(), lineY + lineHeight() / 2,
                            bubble.width - 2 * bubblePaddingX(), MenuLayout.CHAT_TEXT, ClientUi.alpha(MenuLayout.TEXT, fade));
                    else ClientUi.left(canvas, line, bx + bubblePaddingX(), lineY, ClientUi.alpha(MenuUi.TEXT, fade));
                }
            }
        }
        String error = localError.isEmpty() ? view.error() : localError;
        String feedback = !error.isEmpty() ? error : view.sending() ? canvas.translate("cubeonclient.friends.confirming") : "";
        if (frame != null) {
            HudMenu.Rect send = sendBox();
            String line = feedback.isEmpty() && !snapshot.connected() ? status : feedback;
            if (!line.isEmpty()) MenuUi.menuText(canvas, frame, line, left, send.y() + send.h() + units(1, 10),
                    bodyWidth, 12, error.isEmpty() ? MenuLayout.MUTED : 0xFFFF9C89);
        } else if (!feedback.isEmpty()) {
            // Two short lines preserve a useful refusal at the smallest GUI scale.
            List<String> feedbackLines = split(canvas, feedback, bodyWidth);
            for (int i = 0; i < Math.min(2, feedbackLines.size()); i++) ClientUi.left(canvas, feedbackLines.get(i), left,
                    sendBox().y() - 24 + i * 11,
                    ClientUi.alpha(error.isEmpty() ? MenuUi.DIM : 0xFFFF9C89, fade));
        }
        HudMenu.Rect send = sendBox();
        int composerLeft = frame == null ? left - 4 : left;
        MenuUi.pixelPanel(canvas, composerLeft, send.y(), send.x() - composerLeft - units(6, MenuLayout.CHAT_CONTROL_GAP),
                send.h(), units(6, 6), MenuUi.SURFACE_HI, MenuUi.BORDER, fade);
        boolean ready = !peer.isEmpty() && snapshot.connected() && !view.sending();
        if (frame != null) {
            MenuUi.panel(canvas,send.x(),send.y(),send.w(),send.h(),Math.max(3,frame.px(6)),
                    ready ? hit(mx,my)==SEND ? 0xFF5FD24B : MenuLayout.GREEN : MenuUi.SELECTED, 0, fade);
            float labelScale = frame.textScale(14);
            canvas.textScaled("Send", send.x() + send.w() / 2, send.y() + (send.h() - Math.round(9 * labelScale)) / 2,
                    ready ? ClientUi.ON_ACCENT : MenuLayout.MUTED, labelScale);
            return;
        }
        MenuUi.pixelButton(canvas, x + w - 44, y + h - 44 + pressOffset(SEND), 32, 28, "", ready && hit(mx, my) == SEND ? 1 : 0, ready, fade);
        int ax = x + w - 36, ay = y + h - 38 + pressOffset(SEND);
        int color = ClientUi.alpha(ready ? MenuUi.ACCENT_HI : MenuUi.FAINT, fade);
        // Sixteen-pixel send arrow, with the same two-pixel strokes as the client menu.
        canvas.fill(ax + 2, ay + 7, ax + 14, ay + 9, color);
        for (int i = 0; i < 3; i++) {
            canvas.fill(ax + 8 + i * 2, ay + 1 + i * 2, ax + 10 + i * 2, ay + 3 + i * 2, color);
            canvas.fill(ax + 8 + i * 2, ay + 13 - i * 2, ax + 10 + i * 2, ay + 15 - i * 2, color);
        }
        if (!ClientUi.V2_MENUS) ClientUi.left(canvas, ClientUi.fit(canvas, canvas.translate("cubeonclient.friends.keyboard_hint"), bodyWidth), left, y + h - 11, ClientUi.alpha(MenuUi.FAINT, fade));
    }
    private static List<String> split(ClientUi.Canvas canvas, String text, int width) {
        var result = new ArrayList<String>();
        for (String paragraph : text.replace('\r', ' ').replace('§', ' ').split("\n", -1)) {
            int start = 0;
            if (paragraph.isEmpty()) result.add("");
            while (start < paragraph.length()) {
                int end = start, space = -1;
                while (end < paragraph.length()) {
                    int next = end + Character.charCount(paragraph.codePointAt(end));
                    if (canvas.width(paragraph.substring(start, next)) > width) break;
                    if (paragraph.charAt(end) == ' ') space = end;
                    end = next;
                }
                if (end == start) end += Character.charCount(paragraph.codePointAt(start));
                if (end < paragraph.length() && space > start) end = space;
                result.add(paragraph.substring(start, end)); start = end;
                while (start < paragraph.length() && paragraph.charAt(start) == ' ') start++;
            }
        }
        return result;
    }
    private void wrap(ClientUi.Canvas canvas, List<Bridge.ChatMessage> messages, int width) {
        float scale = frame == null ? 1 : frame.textScale(MenuLayout.CHAT_TEXT);
        if (width == wrappedWidth && scale == wrappedScale && messages.equals(wrappedMessages)) return;
        if (width != wrappedWidth || scale != wrappedScale) wrapCache.clear();
        wrappedScale = scale;
        wrappedWidth = width; wrappedMessages = messages; bubbles.clear(); transcriptHeight = 0;
        for (var message : messages) {
            Bubble cached = wrapCache.get(message);
            if (cached == null) {
                int pad = bubblePaddingX() * 2;
                List<String> lines = split(canvas, message.text(), Math.max(1, (int)((width - pad) / scale)));
                int widest = 0; for (String line : lines) widest = Math.max(widest, canvas.width(line));
                cached = new Bubble(List.copyOf(lines), "out".equals(message.direction()),
                        Math.min(width, Math.max(units(32, 28), (int)Math.ceil(widest * scale) + pad)),
                        lines.size() * lineHeight() + 2 * bubblePaddingY(), 0);
                wrapCache.put(message, cached);
                while (wrapCache.size() > 200) wrapCache.remove(wrapCache.keySet().iterator().next());
            }
            bubbles.add(new Bubble(cached.lines, cached.outgoing, cached.width, cached.height, transcriptHeight));
            transcriptHeight += cached.height + bubbleGap();
        }
        transcriptHeight = Math.max(0, transcriptHeight - bubbleGap());
    }
}
