"""Offline regressions for install ownership, selection and cancellation."""
import inspect
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(__file__))]
import _sandbox_home
_sandbox_home.isolate()
import _fuzz_common as fz
import app_driver
from cubeon import instances, thread_safe_ui

passed = failed = 0

def check(label, condition):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print(f"  {'ok' if condition else 'FAIL'} {label}")


def function_from_controls(controls, name):
    seen = set()
    def visit(fn):
        if not inspect.isfunction(fn) or id(fn) in seen:
            return None
        seen.add(id(fn))
        if fn.__name__ == name:
            return fn
        for value in inspect.getclosurevars(fn).nonlocals.values():
            found = visit(value)
            if found:
                return found
    for control in controls:
        found = visit(getattr(control, 'on_click', None))
        if found:
            return found
    raise AssertionError(f"Missing callback {name}")

stubs = fz.install_safe_stubs()
installed = [{'id': '1.20.1', 'type': 'release'}]
stubs.core.get_installed_versions = lambda: list(installed)
page = app_driver.DriverPage()
stubs.app.run_sync(page)
controls = list(fz.every_control(page))
begin = function_from_controls(controls, '_begin_install_and_launch')
scope = inspect.getclosurevars(begin).nonlocals
worker = inspect.getclosurevars(scope['do_install_and_launch']).nonlocals
state = scope['state']
jobs = []

class DeferredThread:
    def __init__(self, target, args=(), **kwargs):
        self.target = target
        self.run = lambda: target(*args)
    def start(self):
        # Snackbars and loader-support notices also start short workers.
        # Only defer the install worker; those UI helpers own no install slot.
        target = self.target
        if inspect.isfunction(target) and 'do_install_and_launch' in inspect.getclosurevars(target).nonlocals:
            jobs.append(self.run)

# A selection has no authority to write/download game files.
select = function_from_controls(controls, '_pick_version')
with patch.object(stubs.core, 'install_version') as install:
    select('1.21.11', 'fabric')
    check('selecting an online version downloads nothing', install.call_count == 0)

with patch('main.threading.Thread', DeferredThread):
    begin('1.21.11', 'tester')
    begin('1.20.1', 'tester')
    check('the shared card refuses a second simultaneous install', len(jobs) == 1)
    scope['_cancel_event']('1.21.11').set()
    with patch.object(stubs.core.jre, 'ensure_java_for_version') as java:
        jobs.pop(0)()
        check('cancellation before the worker skips Java setup', java.call_count == 0)
check('an immediate cancel survives until the worker starts',
      scope['progress_stage'].value == 'CANCELLED' and state['installing_version'] is None)
check('cancel returns a usable main button',
      not scope['progress_bar'].visible and not scope['progress_spinner'].visible)

# The loader choice belongs to the attempt, even if selection changes while
# the worker is waiting to run. Stop in the fake loader, before any spawn.
loader_calls = []
install_order = []
def prepare_java(version, *args, **kwargs):
    install_order.append('java')
    kwargs['cancel_check']()
    return '/tmp/verified-java'

def install_base(version, progress, status, maximum, **kwargs):
    install_order.append('game')
    check('verified Java skips the duplicate Mojang runtime', kwargs.get('explicit_java') is True)
    maximum(10)
    progress(5)
    installed.append({'id': version, 'type': 'release'})

def cancelled_loader(loader, mc, progress, status, maximum, **kwargs):
    loader_calls.append((loader, mc))
    kwargs['cancel_event'].set()
    raise RuntimeError('fixture: cancelled during loader download')

with patch.object(stubs.core, 'install_version', install_base), \
     patch.object(stubs.core.jre, 'ensure_java_for_version', prepare_java), \
     patch.object(stubs.core, 'install_mod_loader', cancelled_loader), \
     patch.object(stubs.core, 'is_loader_supported', return_value=True), \
     patch.object(stubs.core, 'delete_version') as delete, \
     patch('main.threading.Thread', DeferredThread):
    state['mod_loader'] = 'fabric'
    begin('1.21.11', 'tester')
    state['mod_loader'] = 'forge'
    jobs.pop(0)()
    check('changing selection cannot change the loader being installed',
          loader_calls == [('fabric', '1.21.11')])
    check('Java is prepared before game-file installation', install_order[:2] == ['java', 'game'])
    check('loader cancellation keeps the verified base version',
          '1.21.11' in state['installed'] and delete.call_count == 0)
    check('loader cancellation releases the install claim',
          state['installing_version'] is None and scope['progress_stage'].value == 'CANCELLED')

# A successful loader install creates its own launchable id. The click ran on
# the base vanilla row, so the worker must select the loader instance it just
# installed - otherwise the next Play (and the next launcher start, through
# cfg["last_version"]) launched vanilla: the "I downloaded Fabric but got
# vanilla" report.
selection_scope = inspect.getclosurevars(
    function_from_controls(controls, 'on_version_selected')).nonlocals
saved_configs = []

def save_config(value):
    saved_configs.append(dict(value))

def install_loader_ok(loader, mc, progress, status, maximum, **kwargs):
    vid = f'{loader}-loader-0.19.5-{mc}'
    installed.append({'id': vid, 'type': 'release'})
    return vid

launched = []
java_used = []
ram_used = []
exit_callbacks = {}
loader_id = 'fabric-loader-0.19.5-1.21.11'
second_id = '1.21.11-fabric-copy'
worker['cfg']['instance_ram'] = {loader_id: 2048, second_id: 4096}

def launch_ok(version_id, *args, **kwargs):
    launched.append(version_id)
    ram_used.append(args[1])
    java_used.append(args[4])
    exit_callbacks[version_id] = kwargs['on_exit']
    return SimpleNamespace(session_id=version_id)

with patch.object(stubs.core, 'install_mod_loader', install_loader_ok), \
     patch.object(stubs.core.jre, 'ensure_java_for_version', return_value='/tmp/verified-java'), \
     patch.object(stubs.core, 'is_loader_supported', return_value=True), \
     patch.object(stubs.core, 'launch_game', launch_ok), \
     patch.object(stubs.core, 'save_config', save_config), \
     patch.object(stubs.app._rpc, 'set_activity') as rpc_activity, \
     patch('main.threading.Thread', DeferredThread):
    select('1.21.11', 'fabric')
    begin('1.21.11', 'tester')
    jobs.pop(0)()

check('a loader install launches the loader instance',
      launched == [loader_id])
check('the launch receives the Java that passed preflight', java_used == ['/tmp/verified-java'])
check('the installed loader instance becomes the selected one',
      selection_scope['version_dropdown'].value == loader_id
      and state.get('selected_version') == loader_id
      and state.get('mod_loader') == 'fabric')
check('the loader selection is persisted for the next start',
      bool(saved_configs) and saved_configs[-1].get('last_version') == loader_id)
check('The Cubeon Discord card shows the version and loader that launched',
      rpc_activity.call_args is not None
      and rpc_activity.call_args.kwargs.get('state') == '1.21.11 (Fabric)')
check('the playing Discord card retains its elapsed timer and artwork',
      rpc_activity.call_args is not None
      and isinstance(rpc_activity.call_args.kwargs.get('start'), int)
      and 'large_image' in rpc_activity.call_args.kwargs)
check('Discord omits the repeated app name and resolves the published player face',
      'details' not in rpc_activity.call_args.kwargs
      and callable(rpc_activity.call_args.kwargs.get('small_image_provider'))
      and rpc_activity.call_args.kwargs['small_image_provider']() == stubs.core.get_discord_face_url('tester')
      and rpc_activity.call_args.kwargs.get('small_text') == 'tester')

def create_copy(source_id, mc_version, loader):
    installed.append({'id': second_id, 'type': 'release', 'instance': {
        'name': 'Minecraft 1.21.11 (Fabric) #2', 'mc_version': mc_version, 'loader': loader}})
    return second_id

with patch.object(instances, 'create_fresh_instance', side_effect=create_copy) as create, \
     patch.object(stubs.core.jre, 'ensure_java_for_version', return_value='/tmp/verified-java'), \
     patch.object(stubs.core, 'launch_game', launch_ok), \
     patch.object(stubs.core, 'install_mod_loader') as install_again, \
     patch.object(stubs.app._rpc, 'set_activity'), \
     patch('main.threading.Thread', DeferredThread):
    check('New Instance accepts the same loader and version while a game is running',
          worker['picker'].on_create('1.21.11', 'fabric', 'block-tnt') is True)
    jobs.pop(0)()
    check('New Instance reuses the installed loader and launches the newly created ID',
          create.call_args.args == (loader_id, '1.21.11', 'fabric')
          and not install_again.called and launched == [loader_id, second_id])
    check('launch uses the exact target’s 2 GB or 4 GB allocation',
          ram_used == [2048, 4096])
    check('both instances have independent running claims',
          list(state['running_sessions']) == [loader_id, second_id])
    exit_callbacks[loader_id](0, [], loader_id)
    check('an older game exiting leaves the newer running claim intact',
          list(state['running_sessions']) == [second_id])

scope['progress_bar'].visible = True
scope['set_bar'](None)
scope['set_bar'](0)
check('a new phase can leave an indeterminate bar at real zero', scope['progress_bar'].value == 0)
scope['set_bar'](.5, instant=True)
scope['set_bar'](None)
check('a new unmeasured phase hides the previous percentage',
      scope['progress_bar'].value is None and not worker['progress_percent'].visible)

# Reopening the welcome tour never needs a config reset.
function_from_controls(controls, 'switch_tab')('settings')
replay = next(c for c in fz.every_control(page) if getattr(c, 'data', None) == 'replay-onboarding')
before = len(page.overlay)
replay.on_click(None)
check('Settings can reopen onboarding', len(page.overlay) >= before and page.overlay[-1].opacity == 1)
print(f'\n{passed} passed, {failed} failed')
sys.exit(1 if failed else 0)
