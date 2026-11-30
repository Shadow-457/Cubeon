"""The hero PLAY button must survive a real pointer: hit-test regressions.

Headless harnesses can fire on_click directly, so they can never see what a
REAL window does when a painted layer sits on top of a button and absorbs the
tap. That is exactly how PLAY died (2026-10-18/19): the liquid-glass commit
added the sheen sweep as the LAST child of the footer Stack - a full-size
layer painted OVER the button, opaque to hit tests whenever the pointer was
inside it (hover = opacity 1, and every click follows a hover). The user
clicked PLAY, nothing happened, and the session log showed zero handler
activity.

These checks are static (source-shape) because the failure mode only exists
with a real pointer. They pin the invariant:
  1. decorative chrome is a DESCENDANT of play_button's content (taps land
     on the widget that owns on_click), and
  2. nothing is painted as a sibling behind or above the button in the footer.

Run: python3 tools/test_play_hit_testing.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()

_passed, _failed = 0, 0


def ok(condition, message):
    global _passed, _failed
    if condition:
        _passed += 1
        print(f"  ok  {message}")
    else:
        _failed += 1
        print(f"  FAIL  {message}")


# --------------------------------------------------------------------------
print("decorative frame placement (the real-window click eater)")

# Extract the play_button creation block.
m = re.search(r"    play_button = ft\.Container\(.*?\n    \)\n", src, re.S)
ok(m is not None, "play_button block found")
button_block = m.group(0) if m else ""

# Frame and label are both descendants of the click owner.
m2 = re.search(
    r"    play_button = ft\.Container\(\s*content=ft\.Stack\(\[.*?"
    r"\[play_button_icon, play_button_text\]",
    src, re.S)
ok(m2 is not None,
   "play_button.content contains its frame and icon+label (taps reach on_click)")
ok('src="pixel_button_frame.svg"' in button_block and 'border_radius=0' in button_block,
   "the reference pixel frame belongs to the original click owner")

# ...and decorative chrome must NOT be a sibling painted after the button.
# The Play tab mounts the button directly in a footer Row (next to the
# instance picker); look at that mount window instead of pinning the exact
# row order, which changes whenever the Play card is rearranged.
mount_match = re.search(r"play_action_host = ft\.Container\(\s*content=ft\.Row\(\[play_target, launch_another_target\]", src)
mount_at = mount_match.start() if mount_match else -1
ok(mount_at != -1 and "play_target = theme.keyboard_target(play_button" in src,
   "the footer mounts the button with its native keyboard target")
home_src = open(os.path.join(ROOT, "ui", "play_home.py"), encoding="utf-8").read()
ok('action=play_action_host' in src and '[self.fields, action]' in home_src,
   "the action host belongs to the responsive Play footer")
footer_block = src[mount_at:mount_at + 270]
ok("play_sheen" not in footer_block and "pixel_button_frame.svg" not in footer_block,
   "the footer paints no decorative layer ON TOP of the button")
# The permanent Fix crash button was removed from the Play footer (repair now
# lives in Installed's Check & repair / the Doctor). Keep it from creeping back.
ok("fix_crash_button" not in src and 'data="play-fix-crash"' not in src,
   "the Play footer has no Fix crash button (moved to Installed / Doctor)")
ok("hero_glow" not in src,
   "the Play/QUIT aura is gone (2026-10-23 user ask)")

# --------------------------------------------------------------------------
print("the button itself")
ok("on_click=_main_action_click" in button_block,
   "on_click is _main_action_click (play / cancel / quit by state)")
ok("ink=False" in button_block, "ink=False (no ripple, hand-painted affordance)")

# The working mode must not disable the button (the FIXING MODS... lock).
ok(not re.search(r'"working".{0,900}play_button\.disabled = True', src, re.S),
   "the background-repair mode never disables PLAY (2026-10-18 lock)")

print()
print(f"{_passed} passed, {_failed} failed")
sys.exit(1 if _failed else 0)
