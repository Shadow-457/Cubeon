"""Check the Play view's native controls and backdrop order."""
import sys
from pathlib import Path

import flet as ft

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_driver
from _fuzz_common import walk

driver = app_driver.build_headless()


def control(data, tree=driver.page):
    return next(c for c in walk(tree) if getattr(c, 'data', None) == data)


home = control('play-home')
footer = control('play-footer', home)
header = control('play-instance-header', home)
play = control('play-launch', footer)
other = control('launch-another-instance', footer)
actions = control('play-actions', footer)
fps = control('play-fps-tile', footer)
picker = control('play-switch-instance', actions)
assert isinstance(play, ft.FilledButton) and isinstance(other, ft.FilledButton)
assert play.on_click.__name__ == '_main_action_click'
assert ft.ControlState.FOCUSED in play.style.side
assert home.controls[0].data == 'window-backdrop'
assert all(layer.ignore_interactions for layer in home.controls[1:-1])
assert footer.blur is None and footer.bgcolor is None
switch = next(c for c in walk(fps) if isinstance(c, ft.Switch))
assert switch.scale is None and switch.height is None
assert not any(isinstance(c, ft.Image) for c in walk(footer))
assert any(isinstance(c, ft.Row) and c.controls == [footer]
           and c.alignment == ft.MainAxisAlignment.CENTER for c in walk(home))
assert control('play-instance-tools', header) not in list(walk(footer))
assert not any(getattr(c, 'data', None) == 'play-account-name' for c in walk(home))
assert not any(isinstance(c, ft.Icon) for c in walk(fps))
assert picker.height == play.height
assert picker.content.icon == ft.Icons.SWAP_HORIZ_ROUNDED
assert picker.cubeon_keyboard_button in actions.content.controls[-1].controls
assert footer.content.controls == [actions, fps]

print('PASS native Play actions, full-size FPS switch, and transparent footer')
