package com.cubeon.client.emotes;

import java.util.ArrayList;
import java.util.List;

/** Stable names in config; neither catalog additions nor reordering changes favorites. */
public final class EmoteFavorites {
    public static final int MAX = 8;
    private EmoteFavorites() { }
    public static String[] defaults() {
        return new String[]{"wave", "dance", "bow", "salute", "shrug", "point", "clap", "celebrate"};
    }
    public static String[] normalize(String[] names) {
        return normalize(names, EmoteState.NAMES.length);
    }
    static String[] normalize(String[] names, int catalogSize) {
        List<String> valid = new ArrayList<>();
        if (names != null) for (String name : names) {
            int id = EmoteState.id(name);
            if (id >= 0 && id < catalogSize && !valid.contains(name)) valid.add(name);
            if (valid.size() == MAX) break;
        }
        return valid.isEmpty() ? defaults() : valid.toArray(String[]::new);
    }
}
