package com.cubeon.client.ui;

import com.cubeon.client.hud.HudFeatures;
import java.util.Arrays;
import java.util.ArrayList;
import java.util.Locale;

/** Searchable feature catalogue shared by all native Minecraft adapters. */
public final class HudMenu {
    // Existing action IDs are retained for the original five overlays and tools.
    public static final int EMOTES=15, HEALTH=16, ANIMATIONS=17, WING_DEPTH=18,
            OTHER_COSMETICS=19, CAMERA_BLUR=20, BLUR_INTENSITY=21, RESET=22,
            FRIENDS=23, DONE=24, SPRINT=53, CLOCK_MODE=54, SKINS=55, MENU_ANIMATIONS=56, OWN_NAME_TAG=57,
            FULL_BRIGHT=58, REMOVE_FOG=59, HUD_EDITOR=61, DETAIL=70, SEARCH=100, CATEGORY=101, PREVIOUS=107, NEXT=108, BACK=109,
            THEMES=60, CLIENT_SETTINGS=124, MODS=125, MENU_SCALE=126, CLEAR_SEARCH=127,
            ARMOR_SLOT=128, ACTION_COUNT=132, NONE=-1;
    private static final String[] CATEGORIES={"All", "HUD", "Player", "Render", "Movement", "Cosmetics"};
    private static final int[] V2_NAV = {MODS, FRIENDS, SKINS, HUD_EDITOR, CLIENT_SETTINGS};
    private static final HudFeatures[] OVERLAYS=HudFeatures.values();
    private static final String[] ARMOR_LABELS = {"Show the helmet", "Show the chestplate", "Show the leggings", "Show the boots"};
    private static final int SETTING_ROW_H = 42, SECTION_HEADING_H = 26, SLIDER_ROW_H = 64;
    public interface Settings {
        boolean visible(int overlay); float scale(int overlay);
        boolean health(); boolean animations(); boolean wingDepth(); boolean otherCosmetics();
        boolean cameraBlur(); float blurIntensity();
        default void setBlurIntensity(float value) { }
        default boolean sprint() { return false; }
        default boolean fullBright() { return false; }
        default boolean removeFog() { return false; }
        default boolean worldClock() { return false; }
        default boolean ownNameTag() { return false; }
        default boolean menuAnimations() { return true; }
        default float menuScale() { return MenuLayout.DEFAULT_ZOOM; }
        default void setMenuScale(float value) { }
        default void setScale(int overlay, float value) { }
        default boolean armorSlot(int slot) { return true; }
        default void toggleArmorSlot(int slot) { }
        default boolean canEditHud() { return false; }
        default void save() { }
    }
    public record Rect(int x,int y,int w,int h) {
        public boolean contains(double px,double py) { return px>=x&&px<x+w&&py>=y&&py<y+h; }
    }
    public record Preview(int overlay, Rect bounds) { }
    private record Feature(String slot,String category,int action,int overlay) { }
    private static final Feature[] FEATURES;
    static {
        var features=new ArrayList<Feature>();
        for (HudFeatures feature:OVERLAYS) features.add(new Feature(feature.slot,feature.category,toggleAction(feature.ordinal()),feature.ordinal()));
        features.add(new Feature("sprint","Movement",SPRINT,-1));
        features.add(new Feature("camera_blur","Render",CAMERA_BLUR,-1));
        features.add(new Feature("full_bright","Render",FULL_BRIGHT,-1));
        features.add(new Feature("health","Player",HEALTH,-1));
        features.add(new Feature("animations","Cosmetics",ANIMATIONS,-1));
        features.add(new Feature("wing_depth","Cosmetics",WING_DEPTH,-1));
        features.add(new Feature("other_cosmetics","Cosmetics",OTHER_COSMETICS,-1));
        features.add(new Feature("menu_animations","Render",MENU_ANIMATIONS,-1));
        features.add(new Feature("own_name_tag","Player",OWN_NAME_TAG,-1));
        features.add(new Feature("remove_fog","Render",REMOVE_FOG,-1));
        FEATURES=features.toArray(Feature[]::new);
    }
    public static int toggleAction(int overlay) { return overlay<5?overlay*3:25+(overlay-5)*3; }
    public static int overlayIndex(int action) { return action>=0&&action<15?action/3:action>=25&&action<25+(OVERLAYS.length-5)*3?5+(action-25)/3:-1; }
    public static int overlayOperation(int action) { return action<15?action%3:(action-25)%3; }
    public static int featureCount() { return FEATURES.length; }
    private static boolean configurable(Feature feature) {
        return ClientUi.V2_MENUS || feature.overlay < 0 || feature.slot.equals("clock");
    }
    private final Rect[] controls=new Rect[ACTION_COUNT], cards=new Rect[FEATURES.length];
    private final float[] glow=new float[ACTION_COUNT];
    private final float[] toggleMotion=new float[FEATURES.length];
    private boolean initializedToggles;
    private int draggingScale=-1, drawOffset, pressedAction=NONE;
    private long pressedUntil;
    public void press(int action) { pressedAction=action; pressedUntil=System.nanoTime()+120_000_000L; }
    private boolean pressed(int action) { return pressedAction==action && System.nanoTime()<pressedUntil; }
    private boolean scaleChanged;
    private int width,height,x,y,panelWidth,panelHeight,selection=NONE,category,page,pages=1,detail=-1;
    private boolean searchFocused,ignoreNextSlash,dirty=true,compact,clientSettings;
    private MenuLayout.Frame frame;
    private Preview preview;
    private String query="";
    private int[] filtered=new int[0];
    private double lastX=Double.NaN,lastY=Double.NaN;
    private final long opened=System.nanoTime();
    private long lastFrame=opened;
    private long changedAt=opened;
    private Settings latest;
    private ThemeMenu themes;
    public Rect control(int action) { return action>=0&&action<ACTION_COUNT?controls[action]:null; }
    public Rect inputControl() { return controls[themes==null?SEARCH:ThemeMenu.FIELD]; }
    public int selection() { return selection; }
    public String query() { return query; }
    public boolean searchFocused() { return themes==null?searchFocused:themes.focused(); }
    public int pages() { return pages; }
    public int page() { return page; }
    public Preview preview() {
        if (preview == null || drawOffset == 0) return preview;
        Rect bounds = preview.bounds();
        return new Preview(preview.overlay(), new Rect(bounds.x, bounds.y + drawOffset, bounds.w, bounds.h));
    }
    public boolean showingDetails() { return detail >= 0; }
    public void showOverlaySettings(int overlay) { activate(DETAIL + overlay); }
    public boolean back() {
        if(themes!=null) { if(!themes.back()) { themes=null; dirty=true; } return true; }
        if(searchFocused) { searchFocused=false; return true; }
        if(detail>=0) { finishScale(); detail=-1; dirty=true; changedAt=System.nanoTime(); return true; }
        if(clientSettings) { activate(MODS); return true; }
        return false;
    }
    public void focusSearch() { if(themes!=null) return; detail=-1; clientSettings=false; searchFocused=true; dirty=true; }
    public void focusSearchShortcut() { focusSearch(); ignoreNextSlash=true; }
    public boolean type(int codepoint) {
        if(themes!=null) return themes.type(codepoint);
        if(!searchFocused) return false;
        if(ignoreNextSlash) { ignoreNextSlash=false; if(codepoint=='/') return true; }
        if(!Character.isISOControl(codepoint)&&Character.isValidCodePoint(codepoint)&&query.codePointCount(0,query.length())<40) {
            query+=new String(Character.toChars(codepoint)); page=0; dirty=true;
        }
        return true;
    }
    public boolean backspace() {
        if(themes!=null) return themes.backspace();
        if(!searchFocused) return false;
        if(!query.isEmpty()) query=query.substring(0,query.offsetByCodePoints(query.length(),-1));
        page=0; dirty=true; return true;
    }
    public boolean activate(int action) {
        if(themes!=null) {
            if(action==BACK) { themes=null; dirty=true; }
            else { themes.activate(action); dirty=true; }
            return true;
        }
        if(action==THEMES && !ClientUi.V2_MENUS) { finishScale(); themes=new ThemeMenu(); searchFocused=false; dirty=true; return true; }
        if(action==SEARCH) { focusSearch(); return true; }
        if(action==CLEAR_SEARCH) { query=""; page=0; focusSearch(); return true; }
        searchFocused=false;
        if(action==CLIENT_SETTINGS||action==MODS) {
            finishScale(); clientSettings=action==CLIENT_SETTINGS; detail=-1; dirty=true; return true;
        }
        if(action>=CATEGORY&&action<CATEGORY+CATEGORIES.length) { finishScale(); category=action-CATEGORY; page=0; detail=-1; dirty=true; changedAt=System.nanoTime(); return true; }
        if(action==PREVIOUS||action==NEXT) { scroll(action==NEXT?1:-1); return true; }
        if(action==BACK) { finishScale(); detail=-1; dirty=true; changedAt=System.nanoTime(); return true; }
        if(action>=DETAIL&&action<DETAIL+FEATURES.length) { finishScale(); detail=action-DETAIL; dirty=true; changedAt=System.nanoTime(); return true; }
        if (action >= ARMOR_SLOT && action < ARMOR_SLOT + ARMOR_LABELS.length && latest != null) {
            latest.toggleArmorSlot(action - ARMOR_SLOT);
            latest.save();
            return true;
        }
        return false;
    }
    public boolean scroll(int amount) {
        if(themes!=null) return true;
        if(detail>=0||clientSettings) return false;
        int next=Math.max(0,Math.min(pages-1,page+amount));
        if(next!=page) changedAt=System.nanoTime();
        page=next; dirty=true; return true;
    }
    public int hit(double px,double py) {
        py-=drawOffset;
        for(int i=0;i<controls.length;i++) if(controls[i]!=null&&controls[i].contains(px,py)) return i;
        return NONE;
    }
    private int scaleOverlay(int action) {
        int index=overlayIndex(action);
        return detail>=0&&index>=0&&overlayOperation(action)==2&&controls[action]!=null?index:-1;
    }
    public boolean beginScale(double px,double py) {
        if(themes!=null) return false;
        int action=hit(px,py), index=scaleOverlay(action);
        if(latest==null) return false;
        if(action==BLUR_INTENSITY) index=-2;
        else if(action==MENU_SCALE) index=-3;
        else if(index<0) return false;
        searchFocused=false; selection=action; draggingScale=index; scaleChanged=false;
        return dragScale(px);
    }
    public boolean dragScale(double px) {
        if(draggingScale==-1||latest==null) return false;
        Rect r=controls[draggingScale==-2?BLUR_INTENSITY:draggingScale==-3?MENU_SCALE:toggleAction(draggingScale)+2];
        if(r==null) { finishScale(); return false; }
        int pad=frame==null?10:Math.max(4,frame.px(12));
        float fraction=(float)Math.max(0,Math.min(1,(px-r.x-pad)/Math.max(1,r.w-2*pad)));
        float minimum=minimum(draggingScale), maximum=maximum(draggingScale);
        float value=Math.round((minimum+fraction*(maximum-minimum))*100)/100f;
        setScale(draggingScale,value);
        return true;
    }
    private void setScale(int overlay,float value) {
        if(Math.abs(currentScale(overlay)-value)>.0001f) {
            if(overlay==-2) latest.setBlurIntensity(value);
            else if(overlay==-3) latest.setMenuScale(value);
            else latest.setScale(overlay,value);
            scaleChanged=true;
        }
    }
    private float currentScale(int index) {
        return index==-2?latest.blurIntensity():index==-3?latest.menuScale():latest.scale(index);
    }
    private static float minimum(int index) { return index==-2?0:index==-3?MenuLayout.MIN_ZOOM:.5f; }
    private static float maximum(int index) { return index==-2?1:index==-3?MenuLayout.DEFAULT_ZOOM:2; }
    public boolean finishScale() {
        if(draggingScale==-1) return false;
        if(draggingScale==-3 && scaleChanged) dirty=true;
        draggingScale=-1;
        if(scaleChanged&&latest!=null) latest.save();
        scaleChanged=false; return true;
    }
    public boolean adjustScale(float amount) {
        int index=selection==BLUR_INTENSITY?-2:selection==MENU_SCALE?-3:scaleOverlay(selection);
        if(index==-1||latest==null) return false;
        float value=Math.max(minimum(index),Math.min(maximum(index),Math.round((currentScale(index)+amount)*100)/100f));
        setScale(index,value);
        if(index==-3 && scaleChanged) dirty=true;
        if(scaleChanged) latest.save();
        scaleChanged=false; return true;
    }
    public void step(int direction) {
        searchFocused=false;
        int next=selection;
        for(int i=0;i<ACTION_COUNT;i++) { next=Math.floorMod(next+direction,ACTION_COUNT); if(controls[next]!=null) { selection=next; return; } }
    }
    public void layout(int w,int h) {
        if(!dirty&&w==width&&h==height) return;
        width=w; height=h; dirty=false;
        Arrays.fill(controls,null); Arrays.fill(cards,null);
        if (ClientUi.V2_MENUS) {
            layoutV2(w, h);
            if (selection >= 0 && controls[selection] == null) selection = NONE;
            return;
        }
        panelWidth=Math.min(w-32,Math.min(560,Math.max(288,Math.round(w*.80f))));
        panelHeight=Math.min(h-24,Math.min(320,Math.max(216,Math.round(h*.78f))));
        x=(w-panelWidth)/2; y=(h-panelHeight)/2; compact=panelWidth<496||panelHeight<290;
        if(themes!=null) { themes.layout(controls,x,y,panelWidth,panelHeight); return; }
        {
            controls[HUD_EDITOR]=new Rect(x+10,y+8,20,20);
            int[] tools={THEMES,SKINS,RESET,EMOTES,FRIENDS,DONE};
            int tool=20,gap=4,toolsWidth=tools.length*tool+(tools.length-1)*gap;
            int toolsLeft=x+panelWidth-10-toolsWidth;
            for(int i=0;i<tools.length;i++) controls[tools[i]]=new Rect(toolsLeft+i*(tool+gap),y+8,tool,tool);
        }
        if(detail>=0) {
            controls[BACK]=new Rect(x+12,y+40,72,22);
            Feature f=FEATURES[detail]; int top=y+100, row=28, cell=(panelWidth-30)/2;
            controls[f.action]=new Rect(x+12,top,cell,24);
            if(f.slot.equals("clock")) controls[CLOCK_MODE]=new Rect(x+18+cell,top+row,cell,24);
            if(f.slot.equals("camera_blur")) controls[BLUR_INTENSITY]=new Rect(x+12,top+row,panelWidth-24,36);
        } else {
            controls[SEARCH]=new Rect(x+12,y+36,panelWidth-24,22);
            int categoryTop=y+64;
            for(int i=0;i<CATEGORIES.length;i++) {
                int cw=(panelWidth-24-5*4)/6;
                controls[CATEGORY+i]=new Rect(x+12+i*(cw+4),categoryTop,cw,20);
            }
            int left=x+12, top=y+90, availableW=panelWidth-24;
            int cols=availableW<320?1:2;
            int pager=y+panelHeight-28, room=Math.max(42,pager-top-6);
            int rows=Math.max(1,Math.min(4,(room+6)/48)), capacity=cols*rows;
            filterFeatures();
            pages=Math.max(1,(filtered.length+capacity-1)/capacity); page=Math.min(page,pages-1);
            int cw=(availableW-(cols-1)*8)/cols;
            int cardHeight=Math.min(46,(room-(rows-1)*6)/rows);
            for(int j=0;j<capacity&&page*capacity+j<filtered.length;j++) {
                int index=filtered[page*capacity+j]; Feature f=FEATURES[index];
                int cx=left+(j%cols)*(cw+8),cy=top+(j/cols)*(cardHeight+6);
                cards[index]=new Rect(cx,cy,cw,cardHeight);
                if(configurable(f)) {
                    int settingsSize=Math.min(18,cardHeight-10);
                    controls[f.action]=new Rect(cx,cy,cw-settingsSize-10,cardHeight);
                    controls[DETAIL+index]=new Rect(cx+cw-settingsSize-5,
                            cy+(cardHeight-settingsSize)/2,settingsSize,settingsSize);
                } else controls[f.action]=cards[index];
            }
            controls[PREVIOUS]=new Rect(left,pager,28,20);
            controls[NEXT]=new Rect(left+availableW-28,pager,28,20);
        }
        if(selection>=0&&controls[selection]==null) selection=NONE;
    }

    private void filterFeatures() {
        var matches=new ArrayList<Integer>();
        String needle=query.toLowerCase(Locale.ROOT).trim();
        for(int i=0;i<FEATURES.length;i++) {
            Feature feature=FEATURES[i];
            if(feature.action==REMOVE_FOG&&!com.cubeon.client.hud.RemoveFog.available()) continue;
            String label=latest==null?feature.slot:latestLabel(feature);
            if((category==0||feature.category.equals(CATEGORIES[category])) &&
                    (needle.isEmpty()||(label+" "+feature.slot+" "+feature.category).toLowerCase(Locale.ROOT).contains(needle))) matches.add(i);
        }
        filtered=matches.stream().mapToInt(Integer::intValue).toArray();
    }

    private void layoutV2(int width, int height) {
        frame = MenuLayout.frame(width, height, latest == null ? MenuLayout.DEFAULT_ZOOM : latest.menuScale());
        preview = null;
        for (MenuLayout.Page page : MenuLayout.Page.values()) controls[V2_NAV[page.ordinal()]] = frame.nav(page);
        int left = MenuLayout.PAD, right = MenuLayout.PANEL_W - MenuLayout.PAD;
        controls[DONE] = frame.rect(right - 56, left, 56, MenuLayout.BAR_H);
        int body = MenuLayout.GRID_TOP + SECTION_HEADING_H;
        if (clientSettings) {
            int column = (MenuLayout.CONTENT_W - MenuLayout.SETTINGS_GAP) / 2;
            controls[MENU_SCALE] = frame.rect(left, body, column, SLIDER_ROW_H);
            controls[MENU_ANIMATIONS] = frame.rect(left, body + SLIDER_ROW_H, column, SETTING_ROW_H);
            controls[EMOTES] = frame.rect(left + column + MenuLayout.SETTINGS_GAP, body, column, SETTING_ROW_H);
            return;
        }
        if (detail >= 0) {
            Feature feature = FEATURES[detail];
            controls[BACK] = frame.rect(left, left, 56, MenuLayout.BAR_H);
            controls[feature.action] = frame.rect(right - 190, left, 122, MenuLayout.BAR_H);
            int column = MenuLayout.SETTINGS_LEFT_W;
            if (feature.overlay >= 0) {
                controls[feature.action + 2] = frame.rect(left, body, column, SLIDER_ROW_H);
                body += SLIDER_ROW_H;
                if (latest != null && latest.canEditHud()) {
                    controls[feature.action + 1] = frame.rect(left, body, column, SETTING_ROW_H);
                    body += SETTING_ROW_H;
                    int previewLeft = left + column + MenuLayout.SETTINGS_GAP;
                    preview = new Preview(feature.overlay, frame.rect(previewLeft,
                            MenuLayout.GRID_TOP + SECTION_HEADING_H, right - previewLeft, MenuLayout.SETTINGS_PREVIEW_H));
                }
            }
            if (feature.slot.equals("clock")) controls[CLOCK_MODE] = frame.rect(left, body, column, SETTING_ROW_H);
            if (feature.slot.equals("armor")) {
                for (int i = 0; i < ARMOR_LABELS.length; i++) {
                    controls[ARMOR_SLOT + i] = frame.rect(left, body + i * SETTING_ROW_H, column, SETTING_ROW_H);
                }
            }
            if (feature.slot.equals("camera_blur")) controls[BLUR_INTENSITY] = frame.rect(left, body, column, SLIDER_ROW_H);
            return;
        }
        controls[RESET] = frame.rect(right - 166, left, 98, MenuLayout.BAR_H);
        int searchEnd = right - (query.isEmpty() ? 178 : 218);
        controls[SEARCH] = frame.rect(left + 118, left, searchEnd - left - 118, MenuLayout.BAR_H);
        if (!query.isEmpty()) controls[CLEAR_SEARCH] = frame.rect(right - 212, left + 10, 34, 36);
        filterFeatures();
        int columns = MenuLayout.MOD_COLUMNS;
        int rows = (MenuLayout.GRID_H + MenuLayout.CARD_GAP) / (MenuLayout.CARD_H + MenuLayout.CARD_GAP);
        pages = Math.max(1, (filtered.length + columns - 1) / columns - rows + 1);
        page = Math.min(page, pages - 1);
        for (int i = 0; i < rows * columns && page * columns + i < filtered.length; i++) {
            int index = filtered[page * columns + i];
            Feature feature = FEATURES[index];
            int cx = left + i % columns * (MenuLayout.CARD_W + MenuLayout.CARD_GAP);
            int cy = MenuLayout.GRID_TOP + i / columns * (MenuLayout.CARD_H + MenuLayout.CARD_GAP);
            cards[index] = frame.rect(cx, cy, MenuLayout.CARD_W, MenuLayout.CARD_H);
            controls[feature.action] = configurable(feature)
                    ? frame.rect(cx, cy, MenuLayout.CARD_W - 52, MenuLayout.CARD_H) : cards[index];
            if (configurable(feature)) {
                controls[DETAIL + index] = frame.rect(cx + MenuLayout.CARD_W - 48, cy + (MenuLayout.CARD_H - 36) / 2, 36, 36);
            }
        }
    }
    private final String[] featureLabels=new String[FEATURES.length];
    private String latestLabel(Feature f) { for(int i=0;i<FEATURES.length;i++) if(FEATURES[i]==f) return featureLabels[i]==null?f.slot:featureLabels[i]; return f.slot; }
    private boolean enabled(Feature f,Settings s) {
        if(f.overlay>=0) return s.visible(f.overlay);
        return switch(f.action) { case SPRINT->s.sprint(); case HEALTH->s.health();
            case ANIMATIONS->s.animations(); case WING_DEPTH->s.wingDepth(); case OTHER_COSMETICS->s.otherCosmetics();
            case CAMERA_BLUR->s.cameraBlur(); case FULL_BRIGHT->s.fullBright(); case REMOVE_FOG->s.removeFog();
            case MENU_ANIMATIONS->s.menuAnimations(); case OWN_NAME_TAG->s.ownNameTag(); default->false; };
    }
    public void render(ClientUi.Canvas canvas,int w,int h,int mx,int my,Settings s) {
        if(featureLabels[0]==null) { for(int i=0;i<FEATURES.length;i++) featureLabels[i]=canvas.translate("cubeonclient.hud."+FEATURES[i].slot); dirty=true; } latest=s; layout(w,h);
        if(themes!=null) {
            drawOffset=0;
            if(lastX!=mx || lastY!=my) { selection=hit(mx,my); lastX=mx; lastY=my; }
            themes.render(canvas,controls,x,y,panelWidth,panelHeight,selection); return;
        }
        long now=System.nanoTime();
        float ease=s.menuAnimations()?1-(float)Math.exp(-Math.min(.1f,(now-lastFrame)/1e9f)*18):1; lastFrame=now;
        float opening=s.menuAnimations()?progress(now,opened,220_000_000f):1;
        drawOffset=Math.round((1-opening)*8);
        if(draggingScale==-1&&(lastX!=mx||lastY!=my)) { selection=hit(mx,my); lastX=mx; lastY=my; }
        canvas=MenuUi.transform(canvas,drawOffset,opening);
        float fade=1;
        for(int i=0;i<glow.length;i++) glow[i]+=((selection==i?1:0)-glow[i])*ease;
        for(int i=0;i<FEATURES.length;i++) {
            float target=enabled(FEATURES[i],s)?1:0;
            toggleMotion[i]=initializedToggles?toggleMotion[i]+(target-toggleMotion[i])*ease:target;
        }
        initializedToggles=true;
        if (ClientUi.V2_MENUS) {
            renderV2(canvas, mx, my-drawOffset, s);
            return;
        }
        MenuUi.pixelPanel(canvas,x,y,panelWidth,panelHeight,10,MenuUi.SURFACE,MenuUi.BORDER_HI,fade);
        int titleRoom=controls[THEMES].x-(x+38)-5;
        ClientUi.left(canvas,ClientUi.fit(canvas,canvas.translate("cubeonclient.menu.title"),
                Math.max(40,titleRoom)),x+38,y+14,ClientUi.alpha(MenuUi.TEXT,fade));
        ClientUi.Canvas frame=canvas;
        if(s.menuAnimations()) canvas=MenuUi.transform(canvas,0,.55f+.45f*progress(now,changedAt,130_000_000f));
        if(detail>=0) {
            Feature f=FEATURES[detail];
            action(canvas,BACK,canvas.translate("cubeonclient.menu.back"),false,fade);
            ClientUi.left(canvas,latestLabel(f),x+94,y+47,ClientUi.alpha(MenuUi.TEXT,fade));
            String hint=canvas.translate("cubeonclient.hud."+f.slot+"_hint");
            ClientUi.left(canvas,ClientUi.fit(canvas,hint,panelWidth-24),x+12,y+77,ClientUi.alpha(MenuUi.DIM,fade));
            action(canvas,f.action,canvas.translate(enabled(f,s)?"cubeonclient.menu.enabled":"cubeonclient.menu.disabled"),enabled(f,s),fade);
            action(canvas,CLOCK_MODE,canvas.translate(s.worldClock()?"cubeonclient.menu.world_time":"cubeonclient.menu.system_time"),false,fade);
            slider(canvas,BLUR_INTENSITY,s.blurIntensity(),fade);
        } else {
            Rect search=controls[SEARCH];
            MenuUi.pixelPanel(canvas,search.x,search.y,search.w,search.h,6,MenuUi.SURFACE_HI,searchFocused?MenuUi.ACCENT:MenuUi.BORDER,fade);
            String text=query.isEmpty()?canvas.translate("cubeonclient.menu.search"):query;
            ClientUi.left(canvas,ClientUi.fit(canvas,text+(searchFocused?" |":""),search.w-16),search.x+8,search.y+8,ClientUi.alpha(query.isEmpty()?MenuUi.FAINT:MenuUi.TEXT,fade));
            for(int i=0;i<CATEGORIES.length;i++) {
                Rect r=controls[CATEGORY+i];
                MenuUi.pixelPanel(canvas,r.x,r.y,r.w,r.h,5,category==i?MenuUi.SELECTED:MenuUi.SURFACE,
                        category==i?MenuUi.BORDER_HI:ClientUi.mix(MenuUi.SURFACE,MenuUi.BORDER,glow[CATEGORY+i]),fade);
                canvas.text(ClientUi.fit(canvas,canvas.translate("cubeonclient.menu.category_"+CATEGORIES[i].toLowerCase(Locale.ROOT)+(panelWidth<420&&i>=3?"_compact":"")),r.w-8),r.x+r.w/2,r.y+6,
                        ClientUi.alpha(category==i?MenuUi.ACCENT_HI:MenuUi.DIM,fade));
            }
            for(int i=0;i<FEATURES.length;i++) {
                Rect card=cards[i]; if(card==null) continue; Feature f=FEATURES[i];
                float hover=glow[f.action]; boolean on=enabled(f,s);
                int shift=pressed(f.action)?2:0;
                int fill=on?ClientUi.mix(MenuUi.SURFACE_HI,MenuUi.ACCENT,.32f):MenuUi.SURFACE;
                int border=on?MenuUi.ACCENT:ClientUi.mix(MenuUi.BORDER,MenuUi.DIM,hover);
                MenuUi.pixelPanel(canvas,card.x,card.y+shift,card.w,card.h-shift,0,fill,border,fade);
                int icon=20;
                HudIcon.draw(canvas,i,card.x+8,card.y+(card.h-icon)/2+shift,icon,on,fade);
                int textX=card.x+icon+16;
                Rect settings=controls[DETAIL+i];
                int textRight=settings==null?card.x+card.w-8:settings.x-6;
                ClientUi.left(canvas,ClientUi.fit(canvas,latestLabel(f),textRight-textX),textX,
                        card.y+(card.h-9)/2+shift,ClientUi.alpha(on?MenuUi.TEXT:MenuUi.DIM,fade));
                if(settings!=null) HudIcon.settings(canvas,settings.x,settings.y,settings.w,glow[DETAIL+i],fade);
            }
            if(filtered.length==0) canvas.text(canvas.translate("cubeonclient.menu.no_matches"),x+panelWidth/2,y+panelHeight/2,ClientUi.alpha(MenuUi.DIM,fade));
            action(canvas,PREVIOUS,"‹",false,fade); action(canvas,NEXT,"›",false,fade);
            canvas.text((page+1)+" / "+pages,x+panelWidth/2,controls[PREVIOUS].y+6,ClientUi.alpha(MenuUi.FAINT,fade));
        }
        canvas=frame;
        for(int id:new int[]{HUD_EDITOR,THEMES,SKINS,RESET,EMOTES,FRIENDS,DONE}) {
            Rect r=controls[id]; HudIcon.tool(canvas,id,r.x,r.y,r.w,glow[id],fade);
        }
    }

    private void renderV2(ClientUi.Canvas canvas, int mx, int my, Settings settings) {
        MenuUi.menuFrame(canvas, frame, true);
        MenuUi.navigation(canvas, frame, clientSettings ? MenuLayout.Page.SETTINGS : MenuLayout.Page.MODS, mx, my);
        int left = MenuLayout.PAD;
        Rect close = controls[DONE];
        v2Button(canvas, close, "", "\uE5CD", selection == DONE);
        if (clientSettings) {
            title(canvas, "Settings", left);
            sectionTitle(canvas, "Interface", left);
            v2Slider(canvas, MENU_SCALE, "Menu Scale", settings.menuScale(),
                    Math.round(settings.menuScale() * 100) + "%");
            settingToggle(canvas, MENU_ANIMATIONS, "Menu animations", settings.menuAnimations());
            sectionTitle(canvas, "Emotes", left + (MenuLayout.CONTENT_W + MenuLayout.SETTINGS_GAP) / 2);
            v2Button(canvas, controls[EMOTES], "Emotes", null, selection == EMOTES);
            return;
        }
        if (detail >= 0) {
            Feature feature = FEATURES[detail];
            v2Button(canvas, controls[BACK], "", "\uE5C4", selection == BACK);
            int icon = Math.max(1, frame.px(36)), iconX = frame.x(left + 76), textX = frame.x(left + 124);
            int middle = frame.y(left + MenuLayout.BAR_H / 2);
            if (canvas.textures()) canvas.image(catalogueIcon(feature.slot), iconX, middle - icon / 2, icon, icon,
                    0, 0, 120, 120, 120, 120, 0xFFFFFFFF);
            int titleRoom = controls[feature.action].x - textX - frame.px(12);
            v2Text(canvas, latestLabel(feature), textX, middle - frame.px(8), titleRoom, 20, MenuLayout.TEXT);
            v2Text(canvas, "Mod settings", textX, middle + frame.px(14), titleRoom, 13, MenuLayout.MUTED);
            v2Button(canvas, controls[feature.action], enabled(feature, settings) ? "Enabled" : "Disabled",
                    null, enabled(feature, settings) || selection == feature.action);
            if (feature.overlay >= 0 || controls[BLUR_INTENSITY] != null) sectionTitle(canvas, "General", left);
            if (feature.overlay >= 0) {
                float value = settings.scale(feature.overlay);
                v2Slider(canvas, feature.action + 2, "Size", value, Math.round(value * 100) + "%");
                if (controls[feature.action + 1] != null) {
                    v2Button(canvas, controls[feature.action + 1], "Move on HUD", null, selection == feature.action + 1);
                }
            }
            if (controls[CLOCK_MODE] != null) {
                settingToggle(canvas, CLOCK_MODE, "Minecraft world time", settings.worldClock());
            }
            if (feature.slot.equals("armor")) {
                for (int i = 0; i < ARMOR_LABELS.length; i++) {
                    settingToggle(canvas, ARMOR_SLOT + i, ARMOR_LABELS[i], settings.armorSlot(i));
                }
            }
            if (controls[BLUR_INTENSITY] != null) {
                v2Slider(canvas, BLUR_INTENSITY, "Motion blur intensity", settings.blurIntensity(),
                        Math.round(settings.blurIntensity() * 100) + "%");
            }
            if (feature.overlay < 0 && controls[BLUR_INTENSITY] == null) {
                String key = "cubeonclient.hud." + feature.slot + "_hint";
                String hint = canvas.translate(key);
                if (!hint.equals(key)) v2Text(canvas, hint, frame.x(left), frame.y(MenuLayout.GRID_TOP + 16),
                        frame.px(MenuLayout.CONTENT_W), 15, MenuLayout.MUTED);
            }
            if (preview != null) drawPreview(canvas);
            return;
        }

        title(canvas, "Mods", left);
        Rect search = controls[SEARCH];
        v2Panel(canvas, search, 10, 0xC0131711, searchFocused ? MenuLayout.GREEN : MenuLayout.PANEL_BORDER);
        int mid = search.y + search.h / 2;
        canvas.symbol("\uEF7A", search.x + frame.px(19), mid, MenuLayout.MUTED, 18 * frame.scale() / 11);
        v2Text(canvas, query.isEmpty() ? "Search " + FEATURES.length + " mods…" : query + (searchFocused ? " |" : ""),
                search.x + frame.px(38), mid, search.w - frame.px(76), 16, query.isEmpty() ? MenuLayout.MUTED : MenuLayout.TEXT);
        if (controls[CLEAR_SEARCH] != null) v2Button(canvas, controls[CLEAR_SEARCH], "", "\uE5CD", selection == CLEAR_SEARCH);
        v2Button(canvas, controls[RESET], "Reset", null, selection == RESET);
        if (filtered.length == 0) {
            String empty = canvas.translate("cubeonclient.menu.no_matches");
            int room = frame.px(MenuLayout.CONTENT_W);
            int textW = Math.round(canvas.width(empty) * 17 * frame.scale() / 9);
            v2Text(canvas, empty, frame.x(left) + (room-textW)/2, frame.y(MenuLayout.GRID_TOP + MenuLayout.GRID_H/2),
                    room, 17, MenuLayout.MUTED);
        }
        for (int i = 0; i < cards.length; i++) {
            Rect card = cards[i];
            if (card == null) continue;
            Feature feature = FEATURES[i];
            float enabled = toggleMotion[i];
            boolean hover = card.contains(mx, my);
            int fill = ClientUi.mix(0xDF131711, 0xE8283A23, Math.max(hover ? 1 : 0, enabled * .72f));
            int border = ClientUi.mix(hover ? 0xFF6B8D5D : MenuLayout.PANEL_BORDER, MenuLayout.GREEN, enabled * .68f);
            v2Panel(canvas, card, 8, fill, border);
            mid = card.y + card.h / 2;
            int icon = Math.max(1, frame.px(38));
            if (canvas.textures()) canvas.image(catalogueIcon(feature.slot), card.x + frame.px(16), mid - icon / 2,
                    icon, icon, 0, 0, 120, 120, 120, 120, ClientUi.alpha(0xFFFFFFFF, .70f + .30f * enabled));
            Rect gear = controls[DETAIL + i];
            int toggleX = card.x + card.w - frame.px(gear == null ? 62 : 108);
            int nameX = card.x + frame.px(66);
            v2Text(canvas, latestLabel(feature), nameX, mid, toggleX - nameX - frame.px(12), 18, MenuLayout.TEXT);
            int knob = Math.max(2, frame.px(18)), trackW = Math.max(5, frame.px(48)), trackH = Math.max(3, frame.px(26));
            ClientUi.rounded(canvas, toggleX, mid - trackH/2, trackW, trackH, trackH / 2,
                    ClientUi.mix(0xA1131711, 0xFF17674E, enabled));
            int inset = Math.max(1, frame.px(4));
            ClientUi.rounded(canvas, toggleX + inset + Math.round((trackW - knob - inset * 2) * enabled),
                    mid - knob/2, knob, knob, knob / 2, ClientUi.mix(0xFF889B97, MenuLayout.TEXT, enabled));
            if (gear != null) {
                v2Button(canvas, gear, "", "\uE8B8", selection == DETAIL + i || gear.contains(mx, my));
            }
        }
        if (pages > 1) {
            int trackH = frame.px(MenuLayout.GRID_H);
            int thumbH = Math.max(frame.px(42), trackH / pages);
            int thumbY = frame.y(MenuLayout.GRID_TOP) + Math.round((trackH - thumbH) * page / (float)(pages - 1));
            int trackX = frame.x(MenuLayout.PANEL_W - 13), trackW = Math.max(2, frame.px(5));
            ClientUi.rounded(canvas, trackX, frame.y(MenuLayout.GRID_TOP), trackW, trackH, trackW/2, 0xFF1D251A);
            ClientUi.rounded(canvas, trackX, thumbY, trackW, thumbH, trackW/2, 0xFF6B8D5D);
        }
    }

    private void title(ClientUi.Canvas canvas, String text, int left) {
        v2Text(canvas, text, frame.x(left + 12), frame.y(MenuLayout.PAD + MenuLayout.BAR_H / 2),
                frame.px(MenuLayout.CONTENT_W - 180), 20, MenuLayout.TEXT);
    }

    private void v2Text(ClientUi.Canvas canvas, String text, int x, int middle, int width, int size, int color) {
        MenuUi.menuText(canvas, frame, text, x, middle, width, size, color);
    }

    private void sectionTitle(ClientUi.Canvas canvas, String label, int designX) {
        v2Text(canvas, label, frame.x(designX + 4), frame.y(MenuLayout.GRID_TOP + 8),
                frame.px(MenuLayout.SETTINGS_LEFT_W), 16, MenuLayout.TEXT);
    }

    private void settingToggle(ClientUi.Canvas canvas, int action, String label, boolean on) {
        Rect row = controls[action];
        v2Panel(canvas, row, 8, 0xE8131711, selection == action ? MenuLayout.GREEN : MenuLayout.PANEL_BORDER);
        int pad = frame.px(14), mid = row.y + row.h / 2;
        int trackW = Math.max(5, frame.px(44)), trackH = Math.max(3, frame.px(22));
        int tx = row.x + row.w - pad - trackW, ty = mid - trackH / 2;
        v2Text(canvas, label, row.x + pad, mid, tx - row.x - 2 * pad, 15, MenuLayout.TEXT);
        ClientUi.rounded(canvas, tx, ty, trackW, trackH, trackH / 2, on ? MenuLayout.GREEN : MenuLayout.PANEL_BORDER);
        int edge = Math.max(1, frame.px(3)), knob = Math.max(1, trackH - 2 * edge);
        ClientUi.rounded(canvas, on ? tx + trackW - knob - edge : tx + edge, ty + edge,
                knob, knob, knob / 2, MenuLayout.TEXT);
    }

    private void drawPreview(ClientUi.Canvas canvas) {
        sectionTitle(canvas, "Preview", MenuLayout.PAD + MenuLayout.SETTINGS_LEFT_W + MenuLayout.SETTINGS_GAP);
        Rect box = preview.bounds();
        v2Panel(canvas, box, 10, 0xE8131711, MenuLayout.PANEL_BORDER);
        if (canvas.textures() && box.w > 4 && box.h > 4) {
            int imageW = Math.min(960, 540 * box.w / box.h);
            canvas.image(MenuLayout.VERSION_ART, box.x + 2, box.y + 2, box.w - 4, box.h - 4,
                    (960 - imageW) / 2, 0, imageW, 540, 960, 540, 0xA8FFFFFF);
        }
    }

    private void v2Panel(ClientUi.Canvas canvas, Rect rect, int radius, int fill, int border) {
        MenuUi.panel(canvas, rect.x, rect.y, rect.w, rect.h, Math.max(2, frame.px(radius)), fill, border, 1);
    }

    private void v2Button(ClientUi.Canvas canvas, Rect rect, String label, String glyph, boolean lit) {
        v2Panel(canvas, rect, 10, lit ? 0xF1212A1C : 0xE8131711, lit ? 0xFF6B8D5D : MenuLayout.PANEL_BORDER);
        int mid = rect.y + rect.h / 2;
        if (glyph != null) canvas.symbol(glyph, rect.x + rect.w / 2, mid, MenuLayout.TEXT, 19 * frame.scale() / 11);
        else {
            float scale = Math.max(.35f, 15 * frame.scale() / 9);
            String shown = ClientUi.fit(canvas, label, (int)Math.max(0, (rect.w - frame.px(12)) / scale));
            canvas.textScaled(shown, rect.x + rect.w / 2, mid - frame.px(7), MenuLayout.TEXT, scale);
        }
    }

    private void v2Slider(ClientUi.Canvas canvas, int action, String label, float value, String readout) {
        Rect box = controls[action];
        v2Panel(canvas, box, 9, 0xE8131711, selection == action ? MenuLayout.GREEN : MenuLayout.PANEL_BORDER);
        int pad = Math.max(4,frame.px(12));
        v2Text(canvas, label + "   " + readout, box.x + pad, box.y + frame.px(20), box.w - 2*pad, 16, MenuLayout.TEXT);
        int kind = action == MENU_SCALE ? -3 : action == BLUR_INTENSITY ? -2 : scaleOverlay(action);
        float fraction = (value - minimum(kind)) / (maximum(kind) - minimum(kind));
        int track = box.w - 2*pad, cy = box.y + frame.px(47), filled = Math.round(track*fraction);
        int thick = Math.max(2,frame.px(5)), knob = Math.max(4,frame.px(12)), left = box.x+pad;
        ClientUi.rounded(canvas,left,cy-thick/2,track,thick,thick/2,0xFF39422F);
        ClientUi.rounded(canvas,left,cy-thick/2,filled,thick,thick/2,MenuLayout.GREEN);
        ClientUi.rounded(canvas,left+filled-knob/2,cy-knob/2,knob,knob,knob/2,MenuLayout.TEXT);
    }

    private static String catalogueIcon(String slot) {
        String file = switch (slot) {
            case "fps", "ping", "cps", "coordinates" -> slot;
            case "keys" -> "keystokes";
            case "armor" -> "armor-status";
            case "clock" -> "stopwatch";
            case "system" -> "system-resources";
            case "potions" -> "potion";
            case "direction" -> "direction-";
            case "biome" -> "horses";
            case "daylight" -> "playtime";
            case "combo" -> "combo-display";
            case "camera_blur" -> "motion-blur";
            case "full_bright" -> "brightness";
            case "health" -> "hearts";
            case "own_name_tag", "other_cosmetics", "wing_depth", "animations" -> "playermodel";
            default -> "ui-scaling";
        };
        return "textures/gui/icons/" + file + ".png";
    }
    private static float progress(long now,long start,float duration) {
        float t=Math.max(0,Math.min(1,(now-start)/duration));
        return 1-(1-t)*(1-t)*(1-t);
    }
    private void slider(ClientUi.Canvas canvas,int action,float value,float fade) {
        Rect r=controls[action]; if(r==null) return;
        MenuUi.pixelPanel(canvas,r.x,r.y,r.w,r.h,6,MenuUi.SURFACE_HI,
                selection==action?MenuUi.BORDER_HI:MenuUi.BORDER,fade);
        ClientUi.left(canvas,canvas.translate(action==BLUR_INTENSITY?"cubeonclient.hud.blur_intensity":"cubeonclient.menu.size")+"  "+(action==BLUR_INTENSITY?Math.round(value*100)+"%":String.format(Locale.ROOT,"%.2f×",value)),
                r.x+10,r.y+3,ClientUi.alpha(MenuUi.TEXT,fade));
        int left=r.x+10,track=r.w-20,cy=r.y+25;
        float fraction=Math.max(0,Math.min(1,(value-(action==BLUR_INTENSITY?0f:.5f))/(action==BLUR_INTENSITY?1f:1.5f)));
        int filled = Math.round(track * fraction);
        int trackRadius = ClientUi.V2_MENUS ? 2 : 0;
        ClientUi.rounded(canvas, left, cy - 2, track, 4, trackRadius, ClientUi.alpha(MenuUi.BORDER,fade));
        ClientUi.rounded(canvas, left, cy - 2, filled, 4, trackRadius, ClientUi.alpha(MenuUi.ACCENT,fade));
        ClientUi.rounded(canvas, left + filled - 4, cy - 5, 8, 10, ClientUi.V2_MENUS ? 4 : 0,
                ClientUi.alpha(selection==action?MenuUi.TEXT:MenuUi.DIM,fade));
    }
    private void action(ClientUi.Canvas canvas,int id,String text,boolean primary,float fade) {
        Rect r=controls[id]; if(r!=null) MenuUi.pixelButton(canvas,r.x,r.y+(pressed(id)?2:0),r.w,r.h-(pressed(id)?2:0),text,glow[id],primary,fade);
    }
}
