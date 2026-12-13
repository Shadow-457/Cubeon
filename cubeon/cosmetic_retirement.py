"""Stable identities of designs removed from the public/local collection."""

FIRE_AURA_ID = "aura_fire-aura"

STORE_IDS = frozenset({
    "cubeon-morpho-orbit", "cubeon-zephyr-sprite", "cubeon-dune-runner-cap",
    "cubeon-cloudlet-headwings", "cubeon-dawnflare-halo", "cubeon-fire-aura",
    "cubeon-cape-killer-thunder", "killer-cape-thunder-preview",
})
BUNDLED_IDS = frozenset({"head_crown", "head_halo", FIRE_AURA_ID})


def retired(item):
    return item.get("id") in BUNDLED_IDS or item.get("store_id", item.get("id")) in STORE_IDS
