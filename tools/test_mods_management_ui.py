"""Content UI actions stay scoped, responsive and retryable under races."""
import inspect
import base64
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import weakref
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import _sandbox_home
_sandbox_home.isolate()
import _fuzz_common as fz
import flet as ft
from app_driver import DriverPage
from cubeon.theme import hint_message
from cubeon import icons, thread_safe_ui
from cubeon.theme import THEME, section_label
from ui import mods_tab as ui_mods
from ui.mods_tab import build_mods_tab
from test_content_install_feedback import ImmediateExecutor, QueuedThread, functions, env


class ManagementUI(unittest.TestCase):
    def setUp(self):
        self.stubs = fz.install_safe_stubs()
        self.core = self.stubs.core
        self.page = DriverPage()
        self.state = {'selected_mc_version': '1.21.11', 'mod_loader': 'fabric'}
        self.dropdown = ft.Dropdown(value='instance-A')
        self.items = []
        self.cfg = {}
        self.core.list_mods = lambda *a, **k: []
        self.core.list_content = lambda *a, **k: [dict(m) for m in self.items]
        self.patches = [patch('threading.Thread', QueuedThread),
                        patch.object(ui_mods, 'ThreadPoolExecutor', ImmediateExecutor),
                        patch.object(icons, 'prefetch'),
                        patch.object(thread_safe_ui, 'refresh'),
                        patch('ui.install_feedback._active_feedback', weakref.WeakSet())]
        for p in self.patches: p.start(); self.addCleanup(p.stop)
        QueuedThread.jobs.clear()
        root, self.refresh, load, browse = build_mods_tab(
            self.page, self.cfg, self.state, self.dropdown, section_label=section_label, **THEME)
        self.root = root
        self.fns = functions(self.refresh, load, browse, *[getattr(c, 'on_click', None) for c in fz.walk(root)])
        self.active = env(self.fns['_ct'])['active_content']
        self.scope = env(self.fns['_render_installed_snapshot'])

    def row(self, kind='resourcepack'):
        self.active['type'] = kind
        self.items[:] = [{'filename': 'test.zip', 'display_name': 'Test', 'size_kb': 1, 'enabled': True}]
        self.refresh()
        return self.scope['mods_list_view'].controls[0]

    def test_views_keep_pending_actions_and_cached_rows_independent(self):
        first = self.refresh.__self__
        second = ui_mods.ModsView(
            self.page, {}, dict(self.state), ft.Dropdown(value=self.dropdown.value),
            section_label=section_label, **THEME)
        item = {'filename': 'demo.jar', 'display_name': 'Demo', 'size_kb': 1, 'enabled': True}
        row = first.build_installed_row(dict(item))
        other = second.build_installed_row(dict(item))
        self.assertIs(first.build_installed_row(dict(item)), row)
        self.assertIs(second.build_installed_row(dict(item)), other)
        self.assertIsNot(row, other)
        switch, other_switch = row.content.controls[2], other.content.controls[2]
        switch.value = False
        switch.on_change(None)
        self.assertTrue(switch.disabled)
        self.assertFalse(other_switch.disabled)
        self.assertTrue(other_switch.value)
        self.assertTrue(first.row_actions)
        self.assertFalse(second.row_actions)
        first.mod_search_field.value = 'demo'
        first.type_preferences['mod'] = ('demo', '', '', 'browse', 50)
        self.assertEqual(second.mod_search_field.value, '')
        self.assertFalse(second.type_preferences)

    def client_row(self, name='cubeon-client-1.jar'):
        self.active['type'] = 'mod'
        self.core.list_mods = lambda *a, **k: [{'filename': name, 'display_name': 'Cubeon Client',
                                             'size_kb': 10, 'enabled': True, 'protected': True}]
        self.refresh()
        return self.scope['mods_list_view'].controls[0]

    def test_client_current_and_legacy_rows_save_preference_without_toggling_jar(self):
        for name in ('cubeon-client-1.jar', 'cubeon-friends-1.jar'):
            with self.subTest(name=name):
                self.cfg.clear()
                row = self.client_row(name)
                switch = row.content.controls[2]
                self.assertIsInstance(switch, ft.Switch)
                self.assertEqual(len(row.content.controls), 3)  # no delete action
                with patch.object(self.core, 'save_config') as save, patch.object(self.core, 'toggle_mod') as toggle:
                    switch.value = False
                    switch.on_change(None)
                    save.assert_called_once_with(self.cfg)
                    toggle.assert_not_called()
                self.assertFalse(self.cfg['client_mod_enabled'])
                self.assertFalse(switch.value)
                self.assertIn('Next launch', row.content.controls[1].controls[1].value)
                self.assertTrue(self.fns['_cached_installed']()[0]['enabled'])
                self.refresh()
                self.assertIs(self.scope['mods_list_view'].controls[0], row)
                self.assertFalse(switch.value)
                with patch.object(self.core, 'save_config'):
                    switch.value = True
                    switch.on_change(None)
                self.assertTrue(self.cfg['client_mod_enabled'])

    def test_client_failed_save_rolls_back_switch_and_remains_retryable(self):
        row = self.client_row()
        switch = row.content.controls[2]
        with patch.object(self.core, 'save_config', side_effect=OSError('disk full')):
            switch.value = False
            switch.on_change(None)
        self.assertNotIn('client_mod_enabled', self.cfg)
        self.assertTrue(switch.value)
        self.assertIn('disk full', env(self.fns['_set_installed_status'])['installed_status'].value)
        with patch.object(self.core, 'save_config'):
            switch.value = False
            switch.on_change(None)
        self.assertFalse(switch.value)

    def test_client_active_disabled_and_legacy_copies_show_one_switch(self):
        self.core.list_mods = lambda *a, **k: [
            {'filename': name, 'display_name': name.removesuffix('.disabled').removesuffix('.jar'),
             'size_kb': 10, 'enabled': not name.endswith('.disabled'), 'protected': True}
            for name in ('cubeon-friends-old.jar.disabled', 'cubeon-client-1.jar.disabled', 'cubeon-client-1.jar')]
        self.refresh()
        rows = self.scope['mods_list_view'].controls
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].content.controls[1].controls[0].value, 'Cubeon Client')
        self.assertEqual(len(self.fns['_cached_installed']()), 3)
        self.assertFalse(self.scope['client_preference_row'].visible)
        switch = rows[0].content.controls[2]
        with patch.object(self.core, 'save_config'):
            switch.value = False
            switch.on_change(None)
        self.assertFalse(switch.value)
        self.assertIs(self.scope['mods_list_view'].controls[0], rows[0])
        self.assertEqual(len(self.fns['_cached_installed']()), 3)

    def test_client_opt_in_stays_available_after_jar_is_removed_and_across_views(self):
        self.cfg['client_mod_enabled'] = False
        self.refresh()
        fallback = self.scope['client_preference_row']
        switch = self.scope['client_preference_switch']
        self.assertTrue(fallback.visible)
        self.assertFalse(switch.value)
        self.root.select_content_type('resourcepack')
        self.assertFalse(fallback.visible)
        self.root.select_content_type('mod')
        self.assertTrue(fallback.visible)
        with patch.object(self.core, 'save_config'):
            switch.value = True
            switch.on_change(None)
        self.assertTrue(self.cfg['client_mod_enabled'])
        self.assertTrue(fallback.visible)
        self.assertTrue(switch.value)

    def client_browse_tile(self):
        self.refresh()
        scope = env(self.fns['_render_browse_page'])
        scope['browse_state'].update(token=('test', None), pages={0: []}, page=0)
        self.fns['_render_browse_page']()
        row = next(c for c in fz.walk(scope['browse_results_view']) if getattr(c, 'data', None) == 'cubeon-client-browse')
        button = next(c for c in fz.walk(row) if getattr(c, 'data', None) == 'cubeon-client-install')
        self.assertFalse(any(getattr(c, 'data', None) == 'cubeon-client-catalog' for c in fz.walk(self.root)))
        return row, button

    def test_client_install_restores_deleted_jar_off_thread_and_enables_preference(self):
        self.cfg['client_mod_enabled'] = False
        row, button = self.client_browse_tile()
        self.assertEqual(button.content.controls[1].value, 'Install')
        self.assertIsNone(row.on_click)
        self.assertEqual(row.content.controls[0].content.src, 'icon_64.png')
        with patch('ui.mods_tab.resolve_profile_dir', return_value='/profile-A') as resolve, \
                patch('cubeon.cubeonfriends.ensure_installed', return_value=True) as install, \
                patch.object(self.core, 'save_config'):
            QueuedThread.jobs.clear()
            button.on_click(None)
            button.on_click(None)
            self.assertEqual(len(QueuedThread.jobs), 1)
            install.assert_not_called()
            self.assertTrue(button.disabled)
            self.core.list_mods = lambda *a, **k: [dict(filename='cubeon-client-1.jar', display_name='Cubeon Client', size_kb=10, enabled=True)]
            QueuedThread.jobs.pop()()
            resolve.assert_called_once_with('1.21.11', 'fabric', 'instance-A')
            install.assert_called_once_with('1.21.11', 'fabric', '/profile-A')
        self.assertTrue(self.cfg['client_mod_enabled'])
        self.assertFalse(button.disabled)
        self.assertEqual(button.content.controls[1].value, 'Reinstall')
        self.assertIn('installed', hint_message(button.tooltip))

    def test_client_install_reports_failed_preference_save_and_can_retry(self):
        self.cfg['client_mod_enabled'] = False
        _, button = self.client_browse_tile()
        QueuedThread.jobs.clear()
        with patch.object(self.core, 'save_config', side_effect=OSError('disk full')):
            button.on_click(None)
        self.assertFalse(self.cfg['client_mod_enabled'])
        self.assertEqual(QueuedThread.jobs, [])
        self.assertEqual(button.content.controls[1].value, 'Try again')
        self.assertIn('disk full', hint_message(button.tooltip))
        self.assertFalse(button.disabled)
        with patch.object(self.core, 'save_config'):
            button.on_click(None)
        self.assertEqual(len(QueuedThread.jobs), 1)

    def test_client_install_keeps_captured_instance_and_reports_missing_bundle(self):
        _, button = self.client_browse_tile()
        with patch('ui.mods_tab.resolve_profile_dir', return_value='/profile-A') as resolve, \
                patch('cubeon.cubeonfriends.ensure_installed', return_value=False) as install:
            QueuedThread.jobs.clear()
            button.on_click(None)
            self.dropdown.value = 'instance-B'
            QueuedThread.jobs.pop()()
            resolve.assert_called_once_with('1.21.11', 'fabric', 'instance-A')
            install.assert_called_once_with('1.21.11', 'fabric', '/profile-A')
            self.dropdown.value = 'instance-A'
            button.on_click(None)
            QueuedThread.jobs.pop()()
        self.assertIn('unavailable', hint_message(button.tooltip))
        self.assertEqual(button.content.controls[1].value, 'Try again')
        self.assertFalse(button.disabled)

    def test_client_browse_uses_reinstall_and_only_compatible_mod_profiles(self):
        self.client_row()
        _, button = self.client_browse_tile()
        self.assertEqual(button.content.controls[1].value, 'Reinstall')
        self.active['type'] = 'shader'
        self.assertIsNone(self.fns['_client_browse_entry']())
        self.active['type'] = 'mod'
        self.state.update(mod_loader='forge', selected_mc_version='1.8.9')
        self.assertIsNotNone(self.fns['_client_browse_entry']())
        self.state['selected_mc_version'] = '1.21.11'
        self.assertIsNone(self.fns['_client_browse_entry']())

    def test_client_browse_respects_query_filters_pagination_and_provider_cache(self):
        self.client_browse_tile()
        scope = env(self.fns['_render_browse_page'])
        self.assertEqual(scope['browse_state']['pages'][0], [])
        entry_scope = env(self.fns['_client_browse_entry'])
        search = env(self.fns['_browse_query'])['mod_search_field']
        search.value = 'cubeon'
        self.assertIsNotNone(self.fns['_client_browse_entry']())
        search.value = 'sodium'
        self.assertIsNone(self.fns['_client_browse_entry']())
        search.value = ''
        entry_scope['active_category']['value'] = 'worldgen'
        self.assertIsNone(self.fns['_client_browse_entry']())
        entry_scope['active_category']['value'] = ''
        scope['browse_state']['page'] = 1
        self.assertIsNone(self.fns['_client_browse_entry']())

    def test_bundled_client_is_available_while_loading_and_if_modrinth_fails(self):
        self.core.get_recommended_mods = lambda **kw: (_ for _ in ()).throw(OSError('offline'))
        QueuedThread.jobs.clear()
        self.fns['load_recommended_mods']()
        view = env(self.fns['_render_browse_page'])['browse_results_view']
        self.assertTrue(any(getattr(c, 'data', None) == 'cubeon-client-browse' for c in view.controls))
        self.assertFalse(view.disabled)
        QueuedThread.jobs.pop(0)()
        self.assertTrue(any(getattr(c, 'data', None) == 'cubeon-client-browse' for c in view.controls))
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        self.assertEqual(view.controls[0].data, 'cubeon-client-browse')
        self.assertTrue(view._tile_mode)
        self.assertFalse(view.disabled)

    def test_client_switch_uses_shared_settings_callback_and_ignores_stale_instance_row(self):
        settings = ft.Switch(value=True)
        calls = []
        def changed(enabled):
            calls.append(enabled)
            self.cfg['client_mod_enabled'] = enabled
            settings.value = enabled
            return True
        root, refresh, *_ = build_mods_tab(self.page, self.cfg, self.state, self.dropdown,
                                         section_label=section_label, on_client_mod_change=changed, **THEME)
        self.core.list_mods = lambda *a, **k: [{'filename': 'cubeon-client-1.jar', 'display_name': 'Client',
                                             'size_kb': 10, 'enabled': True, 'protected': True}]
        refresh()
        scope = env(functions(refresh)['_render_installed_snapshot'])
        switch = scope['mods_list_view'].controls[0].content.controls[2]
        with patch.object(self.core, 'save_config') as save:
            switch.value = False
            switch.on_change(None)
            save.assert_not_called()  # main owns persistence when wired
        self.assertFalse(settings.value)
        self.assertEqual(calls, [False])
        self.cfg['client_mod_enabled'] = True
        root.refresh_client_preference()
        self.assertTrue(switch.value)
        self.dropdown.value = 'instance-B'
        switch.on_change(None)
        self.assertEqual(calls, [False])

    def test_other_managed_mods_keep_lock_and_regular_mods_keep_disk_switch(self):
        self.core.list_mods = lambda *a, **k: [
            {'filename': 'CustomSkinLoader.jar', 'display_name': 'CSL', 'size_kb': 10,
             'enabled': True, 'protected': True},
            {'filename': 'other.jar', 'display_name': 'Other', 'size_kb': 10, 'enabled': True}]
        self.refresh()
        rows = self.scope['mods_list_view'].controls
        self.assertFalse(any(isinstance(c, ft.Switch) for c in fz.walk(rows[0])))
        switch = rows[1].content.controls[2]
        with patch.object(self.core, 'toggle_mod') as toggle, patch.object(self.core, 'save_config') as save:
            switch.on_change(None)
            QueuedThread.jobs.pop()()
            toggle.assert_called_once_with('1.21.11', 'fabric', 'other.jar', version_id='instance-A')
            save.assert_not_called()

    def test_content_selectors_keep_instance_and_update_import_and_search_labels(self):
        selector = next(c for c in fz.walk(self.root) if getattr(c, 'data', None) == 'content-resourcepack')
        header = env(self.fns['_apply_type_labels'])
        selector.on_click(None)
        self.assertEqual(self.dropdown.value, 'instance-A')
        self.assertEqual(header['header_title'].value, 'Resource Packs')
        self.assertEqual(header['local_install_label'].value, 'Import packs')
        self.assertFalse(any(isinstance(c, ft.PopupMenuButton) for c in fz.walk(self.root)))
        self.assertIn('resource packs', header['mod_search_field'].hint_text)

    def test_categories_are_gone_and_installed_is_one_action(self):
        # Categories and the Filters popover that held them were removed; the
        # Installed action is still the one way into the installed list.
        self.assertFalse(any(getattr(c, 'data', None) == 'mods-filters'
                             for c in fz.walk(self.root)))
        toggle = next(c for c in fz.walk(self.root) if getattr(c, 'data', None) == 'mods-installed-toggle')
        toggle.on_click(None)
        view = env(self.fns['on_view_change'])
        hosts = env(env(self.fns['_sync_view_hosts'])['select_view'])
        self.assertTrue(hosts['browse_host'].ignore_interactions)
        self.assertFalse(hosts['installed_host'].ignore_interactions)
        toggle = next(c for c in fz.walk(self.root) if getattr(c, 'data', None) == 'mods-installed-toggle')
        toggle.on_click(None)
        self.assertFalse(hosts['browse_host'].ignore_interactions)
        self.assertTrue(hosts['installed_host'].ignore_interactions)

    def test_resource_and_shader_switches_capture_instance_and_guard_stale_rows(self):
        for kind in ('resourcepack', 'shader'):
            row = self.row(kind)
            switch = row.content.controls[2]
            self.assertTrue(switch.value)
            calls = []
            self.core.toggle_content = lambda *a, **kw: calls.append((a, kw))
            switch.on_change(None)
            self.assertFalse(row.disabled)
            self.assertTrue(all(control.disabled for control in row.content.controls[2:]))
            self.assertEqual(row.content.controls[1].controls[1].value, 'Disabling…')
            from ui.install_feedback import any_busy
            self.assertTrue(any_busy())
            self.assertEqual(calls, [])
            self.dropdown.value = 'instance-B'
            QueuedThread.jobs.pop()()
            self.assertFalse(any_busy())
            self.assertEqual(calls[0][0], (kind, 'test.zip', '1.21.11', 'fabric'))
            self.assertEqual(calls[0][1]['version_id'], 'instance-A')
            switch.on_change(None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(QueuedThread.jobs, [])
            self.dropdown.value = 'instance-A'

    def test_delete_runs_off_the_handler_and_deduplicates(self):
        row = self.row()
        calls = []
        self.core.delete_content = lambda *a, **k: calls.append((a, k))
        button = row.content.controls[-1]
        button.on_click(None); button.on_click(None)
        self.assertEqual(calls, [])
        self.assertEqual(len(QueuedThread.jobs), 1)
        QueuedThread.jobs.pop()()
        self.assertEqual(len(calls), 1)
        self.assertFalse(row.disabled)

    def test_mod_enable_disable_and_delete_bypass_the_automatic_check_cooldown(self):
        view = self.refresh.__self__
        item = {'filename': 'dependency.jar', 'display_name': 'Dependency', 'size_kb': 1, 'enabled': True}
        self.core.list_mods = lambda *a, **k: [dict(m) for m in self.items]
        self.items[:] = [item]
        self.refresh()
        view.active_view['value'] = 'installed'
        target = view._installed_target()
        row = view.mods_list_view.controls[0]
        scanned = []

        def toggle(*args, **kwargs):
            item['enabled'] = not item['enabled']
            item['filename'] = 'dependency.jar' if item['enabled'] else 'dependency.jar.disabled'

        def scan(current):
            scanned.append((current, tuple(m['filename'] for m in self.items)))
            return {'unfixed': [] if self.items and item['enabled'] else [
                {'detail': 'Example Mod requires Dependency'}], 'elapsed': .001}

        with patch.object(self.core, 'toggle_mod', side_effect=toggle), \
                patch.object(self.core, 'delete_mod', side_effect=lambda *a, **k: self.items.clear()), \
                patch.object(ui_mods, 'check_content', side_effect=scan) as check, \
                patch.object(ui_mods, 'show_content_issues') as show:
            view.auto_check()
            QueuedThread.jobs.pop(0)()
            for expected in ('dependency.jar.disabled', 'dependency.jar'):
                switch = row.content.controls[2]
                switch.on_change(None)
                previous_checks = check.call_count
                self.assertEqual(len(QueuedThread.jobs), 1)
                QueuedThread.jobs.pop(0)()
                self.assertEqual(check.call_count, previous_checks)
                self.assertFalse(switch.disabled)
                self.assertEqual(len(QueuedThread.jobs), 1)
                QueuedThread.jobs.pop(0)()
                self.assertEqual(scanned[-1], (target, (expected,)))
                self.assertEqual(bool(view.repair_details.value), expected.endswith('.disabled'))
                self.assertIsNone(self.state.get('fixing_mods'))

            with patch.object(self.core, 'toggle_mod', side_effect=OSError('locked JAR')):
                row.content.controls[2].on_change(None)
                QueuedThread.jobs.pop(0)()
            self.assertFalse(QueuedThread.jobs)
            self.assertIn('locked JAR', view.installed_status.value)
            row.content.controls[-1].on_click(None)
            QueuedThread.jobs.pop(0)()
            QueuedThread.jobs.pop(0)()
            self.assertEqual(scanned, [(target, ('dependency.jar',)), (target, ('dependency.jar.disabled',)),
                                       (target, ('dependency.jar',)), (target, ())])
            self.assertIn('Example Mod requires Dependency', view.repair_details.value)
            show.assert_not_called()

    def test_rapid_mod_edits_queue_a_fresh_scan_and_keep_results_on_their_instance(self):
        view = self.refresh.__self__
        self.items = [
            {'filename': name, 'display_name': name, 'size_kb': 1, 'enabled': True}
            for name in ('first.jar', 'second.jar')
        ]
        self.core.list_mods = lambda *a, **k: [dict(m) for m in self.items] if k['version_id'] == 'instance-A' else []
        self.refresh()
        view.active_view['value'] = 'installed'
        target = view._installed_target()
        first, second = view.mods_list_view.controls[:2]
        stale = {'unfixed': [{'detail': 'Superseded scan'}]}
        fresh = {'unfixed': [{'detail': 'Current result for A'}]}
        with patch.object(self.core, 'toggle_mod'), patch.object(self.core, 'delete_mod'), \
                patch.object(ui_mods, 'check_content', side_effect=[stale, fresh]) as check, \
                patch.object(ui_mods, 'show_content_issues') as show:
            view.auto_check()
            first.content.controls[2].on_change(None)
            second.content.controls[-1].on_click(None)
            self.assertEqual(len(QueuedThread.jobs), 3)
            QueuedThread.jobs.pop(1)()
            QueuedThread.jobs.pop(1)()
            self.assertEqual(len(QueuedThread.jobs), 1)
            QueuedThread.jobs.pop(0)()
            self.assertEqual(len(QueuedThread.jobs), 1)
            self.assertNotIn('Superseded scan', view.repair_details.value)
            self.dropdown.value = 'instance-B'
            view._set_repair_status('Instance B status')
            self.state['active_tab'] = 'play'
            with patch.object(thread_safe_ui, 'refresh') as repaint:
                QueuedThread.jobs.pop(0)()
                repaint.assert_not_called()
            self.assertEqual(view.repair_status.value, 'Instance B status')
            self.assertEqual(view.repair_details.value, '')
            self.assertEqual([call.args for call in check.call_args_list], [(target,), (target,)])
            show.assert_not_called()
            self.dropdown.value = 'instance-A'
            self.state['active_tab'] = 'mods'
            self.refresh(background=True, navigation=True)
            self.assertFalse(view.check_repair_btn.disabled)
            self.assertEqual(view.repair_details.value, 'Current result for A')
            self.assertFalse(QueuedThread.jobs)

    def test_content_toggle_refresh_preserves_row_and_art(self):
        row = self.row()
        icon = row.content.controls[0]
        self.items[0].update(filename='test.zip.disabled', enabled=False)
        self.refresh()
        self.assertIs(self.scope['mods_list_view'].controls[0], row)
        self.assertIs(row.content.controls[0], icon)
        self.assertFalse(row.content.controls[2].value)

    def test_installed_pack_and_shader_art_have_question_mark_fallback(self):
        from PIL import Image
        stream = io.BytesIO()
        Image.new('RGB', (16, 16), 'green').save(stream, 'PNG')
        source = base64.b64encode(stream.getvalue()).decode('ascii')
        for kind in ('resourcepack', 'shader'):
            row = self.row(kind)
            self.assertEqual(row.content.controls[0].content.icon, ft.Icons.QUESTION_MARK_ROUNDED)
            self.items[0]['icon_source'] = source
            self.refresh()
            image = self.scope['mods_list_view'].controls[0].content.controls[0].content
            self.assertEqual(image.src, source)
            self.assertEqual(image.error_content.icon, ft.Icons.QUESTION_MARK_ROUNDED)
            self.items[0]['icon_source'] = 'aW52YWxpZA=='
            self.refresh()
            image = self.scope['mods_list_view'].controls[0].content.controls[0].content
            self.assertEqual(image.icon, ft.Icons.QUESTION_MARK_ROUNDED)

    def test_legacy_mod_artwork_updates_existing_holders_from_id_or_file_hash(self):
        from PIL import Image
        self.active['type'] = 'mod'
        file = ('unused.jar', (1, 2, 3, 4, 5))
        stream = io.BytesIO()
        Image.new('RGB', (16, 16), 'green').save(stream, 'PNG')
        source = base64.b64encode(stream.getvalue()).decode('ascii')
        url = 'https://cdn.modrinth.com/demo.png'
        items = [dict(filename='old-local.jar.disabled', display_name='Local', enabled=False, size_kb=2, icon_file=file),
                 dict(filename='old-pack.jar', display_name='Pack', enabled=True, size_kb=2, project_id='legacyID')]
        self.core.list_mods = lambda *a, **k: [dict(item) for item in items]
        view = self.refresh.__self__
        with (
            patch.object(ui_mods, 'find_mod_icon_projects', return_value={file: 'modrinth:published'}) as match,
            patch.object(self.core, 'get_mod_icons', side_effect=lambda refs: dict.fromkeys(refs, url)) as fetch,
            patch.object(icons, 'peek_src', side_effect=lambda ref: source if ref == url else None),
        ):
            self.refresh()
            rows = tuple(view.mods_list_view.controls[:2])
            holders = tuple(row.content.controls[0] for row in rows)
            self.assertTrue(all(holder.content.icon == ft.Icons.QUESTION_MARK_ROUNDED for holder in holders))
            match.assert_not_called()
            QueuedThread.jobs.pop(0)()
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [['legacyID'], ['published']])
            self.assertEqual([holder.content.src for holder in holders], [source, source])
            self.refresh()
            self.assertEqual(tuple(view.mods_list_view.controls[:2]), rows)
            self.assertEqual(tuple(row.content.controls[0] for row in rows), holders)

    def test_enabled_disabled_collision_has_two_distinct_rows(self):
        self.row()
        self.items.append(dict(self.items[0], filename='test.zip.disabled', enabled=False))
        self.refresh()
        rows = self.scope['mods_list_view'].controls
        self.assertEqual(len(rows), 2)
        self.assertIsNot(rows[0], rows[1])
        self.assertTrue(rows[0].content.controls[2].value)
        self.assertFalse(rows[1].content.controls[2].value)

    def test_row_thread_start_failure_releases_busy_state(self):
        row = self.row()
        self.core.toggle_content = lambda *a, **k: None
        with patch.object(QueuedThread, 'start', side_effect=RuntimeError('no thread')):
            row.content.controls[2].on_change(None)
        self.assertFalse(row.disabled)
        self.assertIn("Couldn't start", env(self.fns['_set_installed_status'])['installed_status'].value)
        row.content.controls[2].on_change(None)
        self.assertEqual(len(QueuedThread.jobs), 1)

    def test_background_refresh_never_scans_under_tree_lock(self):
        calls = []
        def list_mods(*a, **k):
            self.assertFalse(thread_safe_ui.TREE_LOCK._is_owned())
            calls.append(k['version_id']); return []
        self.core.list_mods = list_mods
        with thread_safe_ui.TREE_LOCK:
            self.refresh(background=True)
        self.assertFalse(calls)
        self.dropdown.value = 'instance-B'
        self.refresh(background=True)
        QueuedThread.jobs.pop()()
        self.assertEqual(calls, ['instance-B'])

    def test_cached_filter_and_badges_do_not_read_disk(self):
        self.row()
        self.core.list_content = lambda *a, **k: self.fail('filter read disk')
        self.scope['installed_filter_field'].value = 'test'
        self.fns['_render_installed_snapshot'](self.fns['_cached_installed']())
        self.assertEqual(self.fns['content_installed_tokens'](), {'test'})

    def test_local_install_keeps_original_target_and_does_not_paint_another_type(self):
        self.active['type'] = 'resourcepack'
        installed = []
        self.core.install_local_content = lambda *a, **k: installed.append((a, k))
        self.fns['handle_local_mod_files']([SimpleNamespace(path='test.zip', name='Test')])
        self.active['type'] = 'shader'; self.dropdown.value = 'instance-B'
        status = env(self.fns['handle_local_mod_files'])['local_install_status']
        status.value = 'current surface'
        QueuedThread.jobs.pop()()
        self.assertEqual(installed[0][0], ('resourcepack', 'test.zip', '1.21.11', 'instance-A', 'fabric'))
        self.assertEqual(status.value, 'current surface')
        self.assertFalse(env(self.fns['handle_local_mod_files'])['local_install_busy'])

    def test_windows_import_button_reports_failure_and_can_retry(self):
        view = self.refresh.__self__
        button = view.local_install_btn
        jar_paths = [r'C:\Mods\資料.jar', r'C:\Mods\Another Mod.jar']
        with patch.object(ui_mods, 'platform', 'win32'), \
                patch.object(ui_mods.winwindow, 'pick_files', side_effect=[OSError('native error'), [], jar_paths]) as pick, \
                patch('cubeon.local_mods.review_files', return_value={'entries': []}) as review, \
                patch('ui.local_mod_import.LocalModImport') as prompt:
            button.on_click(None)
            button.on_click(None)
            self.assertTrue(button.disabled)
            self.assertEqual(len(QueuedThread.jobs), 1)
            with self.assertLogs('ui.mods_tab', level='WARNING'):
                QueuedThread.jobs.pop()()
            self.assertIn('native error', view.local_install_status.value)
            self.assertTrue(view.local_install_status.visible)
            self.assertFalse(button.disabled)

            button.on_click(None)
            QueuedThread.jobs.pop()()
            self.assertFalse(view.local_install_status.visible)
            self.assertFalse(button.disabled)

            button.on_click(None)
            QueuedThread.jobs.pop()()
            self.assertTrue(button.disabled)
            QueuedThread.jobs.pop()()
            review.assert_called_once_with(jar_paths, '1.21.11', 'fabric', version_id='instance-A')
            prompt.return_value.open.assert_called_once_with()
            prompt.call_args.kwargs['closed']()
            self.assertFalse(button.disabled)
            self.assertEqual(pick.call_count, 3)
            pick.assert_called_with(title='Choose mod JARs to import', extensions=['jar'])

    def test_browse_completion_does_not_start_duplicate_fetch(self):
        calls = []
        self.core.get_recommended_mods = lambda **kw: calls.append(kw) or []
        self.fns['load_recommended_mods']()
        self.assertEqual(len(QueuedThread.jobs), 1)
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        self.assertEqual(len(calls), 1)
        self.assertEqual(QueuedThread.jobs, [])

    def test_popular_mods_load_one_page_at_a_time_and_reuse_rows_on_switch(self):
        calls = []
        def popular(**kw):
            calls.append(kw)
            return [{'project_id': f"mod-{kw['offset'] + i}",
                     'title': f"Mod {kw['offset'] + i}", 'downloads': 1}
                    for i in range(kw['limit'])]
        self.core.get_recommended_mods = popular
        self.fns['load_recommended_mods']()
        self.assertEqual(calls, [])
        self.assertEqual(len(QueuedThread.jobs), 1)
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        view = env(self.fns['_render_browse_page'])['browse_results_view']
        self.assertEqual(len(view.controls), 25)  # 24 provider results plus the local client
        first_rows = tuple(view.controls)
        self.assertTrue(view.build_controls_on_demand)
        self.assertEqual([(c['limit'], c['offset']) for c in calls], [(24, 0)])
        self.assertEqual(QueuedThread.jobs, [])

        with patch.object(ft.context, 'disable_auto_update') as disable_auto_update:
            self.refresh.__self__._load_more_browse()
            disable_auto_update.assert_called_once()
        self.assertEqual(tuple(view.controls), first_rows)
        self.assertEqual(len(QueuedThread.jobs), 1)
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        second_rows = tuple(view.controls)
        self.assertEqual(second_rows[:len(first_rows)], first_rows)
        self.assertEqual([(c['limit'], c['offset']) for c in calls], [(24, 0), (24, 24)])
        self.assertEqual(QueuedThread.jobs, [])
        with patch.object(ft.context, 'disable_auto_update') as disable_auto_update:
            self.root.select_content_type('resourcepack')
            self.root.select_content_type('mod')
            self.assertEqual(tuple(view.controls), second_rows)
            self.assertEqual(disable_auto_update.call_count, 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.page.update_calls, 0)

    def test_titles_appear_before_installed_file_scan_and_survive_scan_failure(self):
        project = {'project_id': 'immediate', 'title': 'Immediate title'}
        self.core.get_recommended_mods = lambda **kw: [project]
        def slow_scan(*a, **kw):
            visible = [c.value for c in fz.walk(self.root) if isinstance(c, ft.Text)]
            self.assertIn('Immediate title', visible)
            raise OSError('fixture scan unavailable')
        self.core.list_mods = slow_scan
        self.fns['load_recommended_mods']()
        QueuedThread.jobs.pop(0)()
        visible = [c.value for c in fz.walk(self.root) if isinstance(c, ft.Text)]
        self.assertIn('Immediate title', visible)
        self.assertNotIn('Search unavailable', visible)

    def test_initial_skeleton_is_enabled_and_lists_are_lazy(self):
        self.fns['_show_browse_loading']()
        browse = env(self.fns['_show_browse_loading'])['browse_results_view']
        self.assertFalse(browse.disabled)
        self.assertEqual(browse.controls[0].data, 'content-loading')
        for control in (browse, self.scope['mods_list_view']):
            self.assertIsInstance(control, ft.GridView)
            self.assertTrue(control.build_controls_on_demand)

    def test_modpacks_selector_keeps_both_engines_mounted_and_instance_unchanged(self):
        pack_host = ft.Container(expand=True)
        opened = []
        root, *_ = build_mods_tab(self.page, {}, self.state, self.dropdown,
                                section_label=section_label, modpacks_content=pack_host,
                                on_modpacks_open=lambda: opened.append(True), **THEME)
        before = tuple(root.controls)
        buttons = {kind: next(c for c in fz.walk(root) if c.data == 'content-' + kind)
                   for kind in ('mod', 'modpack', 'resourcepack', 'shader')}
        images = {kind: button.content.controls[0] for kind, button in buttons.items()}
        for kind, filename in {'mod': 'mods.svg', 'modpack': 'modpacks.svg',
                               'resourcepack': 'resource-packs.svg', 'shader': 'shaders.svg'}.items():
            image = images[kind]
            self.assertIsInstance(image, ft.Image)
            self.assertEqual(image.src, 'icons/' + filename)
            self.assertTrue((Path(__file__).resolve().parents[1] / 'assets' / image.src).is_file())
            self.assertIsNone(image.color)
        root.select_content_type('modpack')
        self.assertTrue(pack_host.visible)
        self.assertEqual(opened, [True])
        self.assertEqual(self.dropdown.value, 'instance-A')
        root.select_content_type('resourcepack')
        self.assertFalse(pack_host.visible)
        self.assertEqual(tuple(root.controls), before)
        self.assertTrue(all(buttons[kind].content.controls[0] is image
                            and image.color is None for kind, image in images.items()))

    def test_large_installed_list_expands_in_batches(self):
        self.active['type'] = 'resourcepack'
        self.items[:] = [{'filename': f'{i}.zip', 'display_name': str(i), 'size_kb': 1, 'enabled': True} for i in range(300)]
        self.refresh()
        view = self.scope['mods_list_view']
        first_rows = tuple(view.controls[:50])
        self.assertEqual(len(view.controls), 51)
        self.assertEqual(view.runs_count, 3)
        self.assertTrue(view.build_controls_on_demand)
        view.controls[-1].on_click(None)
        self.assertEqual(len(view.controls), 101)
        self.assertEqual(tuple(view.controls[:50]), first_rows)
        view.controls[-1].on_click(None)
        self.assertEqual(len(view.controls), 151)
        view.on_size_change(SimpleNamespace(width=700, height=300))
        self.assertEqual(len(view.controls), 151)

    def test_installed_and_browse_share_card_and_viewport_geometry(self):
        from ui.content_tiles import layout_tiles
        row = self.row()
        installed = self.scope['mods_list_view']
        browse = env(self.fns['_render_browse_page'])['browse_results_view']
        # Browse and Installed keep the same compact grid geometry.
        self.assertEqual(row.height, 96)
        for width in (320, 800, 1280, 1600):
            installed._tile_width = browse._tile_width = width
            layout_tiles(installed)
            layout_tiles(browse)
            self.assertEqual(browse.runs_count, installed.runs_count)
            self.assertEqual(browse.child_aspect_ratio, installed.child_aspect_ratio)
        panes = env(self.fns['on_view_change'])
        search = env(self.fns['_sync_view_hosts'])
        self.assertIs(search['installed_search_host'].content,
                      self.scope['installed_filter_field'])
        self.assertIs(panes['installed_pane'].controls[0], installed)
        self.assertIs(panes['browse_pane'].controls[0], browse)
        search_port = self.refresh.__self__.search_port
        self.assertEqual(search_port.controls,
                         [search['browse_search_host'], search['installed_search_host']])
        self.assertEqual(search_port.height, 36)
        footer = panes['installed_pane'].controls[-1]
        children = tuple(panes['installed_pane'].controls)
        self.fns['_set_installed_status']('Long action feedback ' * 40)
        self.fns['_set_repair_status']('Checking compatibility', '\n'.join(['Long issue'] * 10))
        self.assertEqual(tuple(panes['installed_pane'].controls), children)
        self.assertEqual(footer.height, 40)
        self.assertEqual(env(self.fns['_set_installed_status'])['installed_status'].max_lines, 1)

    def test_pack_check_status_defers_compatibility_to_loader_without_issue_dialog(self):
        view = self.refresh.__self__
        self.active['type'] = 'mod'
        view.active_view['value'] = 'installed'
        QueuedThread.jobs.clear()
        report = dict(checked=2, fixed=[], unfixed=[], loader_managed=True, elapsed=0.001)
        with patch.object(ui_mods, 'check_content', return_value=report), \
                patch.object(ui_mods, 'show_content_issues') as show, \
                patch.object(view, '_set_repair_status') as status:
            self.assertTrue(view._start_repair('1.21.11', 'fabric', self.dropdown.value, ['mods']))
            self.assertTrue(view.check_repair_btn.disabled)
            QueuedThread.jobs.pop()()
        show.assert_not_called()
        self.assertEqual(status.call_args.args[0], 'Mod files checked · loader checks on Play · 1 ms')
        self.assertFalse(view.check_repair_btn.disabled)

    def test_loading_cells_keep_final_grid_geometry_and_pager_space(self):
        from ui.content_tiles import tile_capacity
        scope = env(self.fns['_show_browse_loading'])
        browse = scope['browse_results_view']
        self.fns['_show_browse_loading']()
        self.assertEqual(len(browse.controls), tile_capacity(browse))
        self.assertTrue(browse._tile_mode)
        self.assertTrue(scope['browse_pager_row'].visible)
        self.assertTrue(scope['browse_pager_prev'].disabled)
        self.assertTrue(scope['browse_pager_next'].disabled)
        self.assertFalse(browse.disabled)
        geometry = (browse.runs_count, browse.child_aspect_ratio)
        self.refresh(background=True)
        installed = self.scope['mods_list_view']
        self.assertTrue(all(c.data == 'content-loading' for c in installed.controls))
        # Loading cells reserve the same compact slots in both views.
        self.assertEqual((browse.runs_count, browse.child_aspect_ratio), geometry)
        self.assertEqual(installed.child_aspect_ratio, geometry[1])

    def test_installed_snapshot_and_match_index_cache_expire_and_invalidate(self):
        self.active['type'] = 'resourcepack'
        self.items[:] = [dict(filename='demo.zip', display_name='Demo', size_kb=1, enabled=True)]
        with patch.object(self.core, 'list_content', wraps=self.core.list_content) as read:
            self.refresh()
            matches = self.fns['content_installed_tokens']()
            for _ in range(20):
                self.refresh(background=True)
                self.assertIs(self.fns['content_installed_tokens'](), matches)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(QueuedThread.jobs, [])
            self.refresh(background=True, force=True)
            QueuedThread.jobs.pop()()
            self.assertEqual(read.call_count, 2)
            self.assertIsNot(self.fns['content_installed_tokens'](), matches)
            timestamps = env(self.refresh)['installed_snapshot_at']
            timestamps[self.fns['_installed_target']()] -= 16
            self.refresh(background=True)
            QueuedThread.jobs.pop()()
            self.assertEqual(read.call_count, 3)
            self.items[0]['display_name'] = 'Changed'
            self.refresh()
            self.assertIn('changed', self.fns['content_installed_tokens']())
            self.assertNotIn('demo', self.fns['content_installed_tokens']())
            self.dropdown.value = 'instance-B'
            self.refresh(background=True)
            QueuedThread.jobs.pop()()
            self.assertEqual(read.call_count, 5)
        for i in range(20):
            self.dropdown.value = f'instance-{i}'
            self.refresh()
            self.fns['content_installed_tokens']()
        self.assertLessEqual(len(env(self.fns['_cached_installed'])['installed_snapshots']), 12)
        self.assertLessEqual(len(env(self.fns['_cache_matches'])['installed_match_sets']), 12)

    def test_detail_patches_late_icon_without_remount_or_another_installed_scan(self):
        from PIL import Image
        stream = io.BytesIO()
        Image.new('RGB', (16, 16), 'green').save(stream, 'PNG')
        source = base64.b64encode(stream.getvalue()).decode('ascii')
        self.refresh()
        self.core.get_mod_details = lambda ref: dict(title=ref, icon_url='https://example.invalid/icon.png')
        self.core.get_mod_versions = lambda *a, **kw: [dict(filename='demo.jar', url='offline', compatible=True)]
        artwork = env(self.fns['_art_image'])['artwork']
        requested = []
        with patch.object(artwork, 'request', side_effect=lambda url, cb: requested.append((url, cb))), \
                patch.object(self.core, 'list_mods') as reads:
            self.fns['open_mod_detail'](dict(project_id='demo'))
            host = self.root.controls[1]
            hero = host.controls[1]
            icon = hero.content.controls[0]
            self.assertEqual(icon.content.icon, ft.Icons.QUESTION_MARK_ROUNDED)
            QueuedThread.jobs.pop()()
            self.assertIs(hero.content.controls[0], icon)
            reads.assert_not_called()
            self.assertEqual(requested[0][0], 'https://example.invalid/icon.png')
            requested[0][1](source)
            self.assertEqual(icon.content.src, source)
            self.assertEqual((icon.width, icon.height, hero.height), (58, 58, 120))
            self.root.close_detail()
            previous = icon.content
            previous.src = 'retired'
            requested[0][1](source)
            self.assertIs(icon.content, previous)
            self.assertEqual(icon.content.src, 'retired')

    def test_view_fade_keeps_hosts_and_retires_previous_shade(self):
        self.fns['on_view_change']('installed')
        hosts = env(env(self.fns['_sync_view_hosts'])['select_view'])
        installed = hosts['installed_host']
        browse = hosts['browse_host']
        fades = hosts['fades']
        self.assertTrue(installed.visible)
        self.assertTrue(browse.visible)
        self.assertTrue(browse.ignore_interactions)
        self.assertEqual(installed.opacity, 1)
        self.assertEqual(installed.animate_offset.duration, 180)
        self.assertTrue(installed.offset.transform_hit_tests)
        self.assertGreater(browse.offset.y, 0)
        self.assertEqual(installed.animate_opacity.duration, 180)
        self.assertEqual(browse.animate_opacity.duration, 0)
        self.assertEqual(fades['installed'].control.animate_opacity.duration, 180)
        self.assertTrue(fades['installed'].shade.ignore_interactions)
        self.assertTrue(fades['installed'].shade.visible)
        self.assertEqual(fades['installed'].control.opacity, 0)
        self.fns['on_view_change']('browse')
        self.assertEqual(browse.opacity, 1)
        self.assertEqual(browse.animate_opacity.duration, 180)
        self.assertEqual(installed.animate_opacity.duration, 0)
        self.assertFalse(browse.disabled)
        self.assertTrue(installed.disabled)
        self.assertGreater(installed.offset.y, 0)
        self.assertEqual(browse.offset.y, 0)
        self.assertFalse(fades['installed'].shade.visible)
        self.assertTrue(fades['browse'].shade.visible)
        self.assertIs(hosts['installed_host'], installed)

    def test_background_refresh_does_not_revert_a_pending_toggle(self):
        row = self.row()
        switch = row.content.controls[2]
        switch.value = False
        switch.on_change(None)
        self.refresh()
        self.assertIs(self.scope['mods_list_view'].controls[0], row)
        self.assertFalse(switch.value)
        self.assertTrue(switch.disabled)
        self.assertEqual(row.content.controls[1].controls[1].value, 'Disabling…')
        QueuedThread.jobs.pop()()
        self.assertFalse(switch.disabled)

    def test_failed_refresh_retains_scrollable_cards_and_offers_retry(self):
        field = env(self.fns['_browse_key'])['mod_search_field']
        field.value = 'demo'
        self.core.search_mods = lambda *args, **kw: [
            {'project_id': 'demo', 'slug': 'demo', 'title': 'Demo', 'downloads': 10}]
        self.fns['run_mod_search']()
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        scope = env(self.fns['_render_browse_page'])
        view = scope['browse_results_view']
        before = tuple(view.controls)
        geometry = (view.runs_count, view.child_aspect_ratio)
        self.core.search_mods = lambda *args, **kw: (_ for _ in ()).throw(OSError('offline'))
        self.fns['_retry_search']()
        self.assertEqual(tuple(view.controls), before)
        self.assertFalse(view.disabled)
        while QueuedThread.jobs:
            QueuedThread.jobs.pop(0)()
        self.assertEqual(tuple(view.controls), before)
        self.assertEqual((view.runs_count, view.child_aspect_ratio), geometry)
        self.assertTrue(all(not c.ignore_interactions for c in view.controls))
        retry = env(self.fns['_show_browse_loading'])['browse_retry']
        self.assertFalse(retry.disabled)
        self.assertEqual(retry.opacity, 1)

    def test_resizing_only_changes_layout_and_preserves_request_offsets(self):
        scope = env(self.fns['_render_browse_page'])
        grid = scope['browse_results_view']
        field = env(self.fns['_browse_key'])['mod_search_field']
        field.value = 'animation'
        old_token = self.fns['_begin_browse']()
        old_key = old_token[1]
        grid.on_size_change(SimpleNamespace(width=1500, height=900))
        new_key = self.fns['_browse_key']()
        self.assertEqual(new_key, old_key)
        self.assertEqual(grid.runs_count, 4)
        calls = []
        self.core.search_mods = lambda *a, **kw: calls.append(kw) or []
        self.fns['_browse_fetch'](1, old_key)
        self.fns['_browse_fetch'](1, new_key)
        self.assertEqual([(kw['limit'], kw['offset']) for kw in calls], [(24, 24), (24, 24)])

    def test_type_switch_restores_query_rows_and_does_not_refetch(self):
        field = env(self.fns['_browse_key'])['mod_search_field']
        calls = []
        self.core.search_mods = lambda query, **kw: calls.append(query) or [
            {'project_id': 'saved', 'slug': 'saved', 'title': 'Saved search', 'downloads': 1}]
        field.value = 'saved query'
        self.fns['run_mod_search']()
        QueuedThread.jobs.pop(0)()
        scope = env(self.fns['_render_browse_page'])
        saved_rows = tuple(scope['browse_results_view'].controls)
        saved_token = scope['browse_state']['token']
        self.root.select_content_type('resourcepack')
        self.root.select_content_type('mod')
        current = env(self.fns['_render_browse_page'])
        self.assertEqual(field.value, 'saved query')
        self.assertEqual(current['browse_state']['token'], saved_token)
        self.assertEqual(tuple(current['browse_results_view'].controls), saved_rows)
        self.assertEqual(calls, ['saved query'])
        self.fns['run_mod_search']()
        self.assertEqual(calls, ['saved query'])

    def test_hidden_search_completion_is_cached_without_painting_wrong_type(self):
        field = env(self.fns['_browse_key'])['mod_search_field']
        self.core.search_mods = lambda *a, **kw: [
            {'project_id': 'late', 'title': 'Late mod', 'downloads': 1}]
        field.value = 'late query'
        self.fns['run_mod_search']()
        late = QueuedThread.jobs.pop(0)
        self.root.select_content_type('resourcepack')
        grid = env(self.fns['_render_browse_page'])['browse_results_view']
        before = tuple(grid.controls)
        late()
        self.assertEqual(tuple(grid.controls), before)
        self.root.select_content_type('mod')
        self.assertEqual(field.value, 'late query')
        self.assertEqual(env(self.fns['_render_browse_page'])['browse_state']['results'][0]['title'], 'Late mod')

    def test_download_start_failure_is_retryable(self):
        row = self.fns['build_browse_row']({'project_id': 'demo', 'title': 'Demo'})
        button = row.content.controls[-1]
        with patch.object(QueuedThread, 'start', side_effect=RuntimeError('no thread')):
            button.on_click(None)
        self.assertFalse(button.disabled)
        self.assertIn("Couldn't start", hint_message(button.tooltip))
        button.on_click(None)
        self.assertEqual(len(QueuedThread.jobs), 1)

    def test_detail_versions_build_in_bounded_batches(self):
        self.core.get_mod_details = lambda *a: {'title': 'Many versions', 'project_id': 'many'}
        self.core.get_mod_versions = lambda *a, **k: [
            {'filename': f'{i}.jar', 'url': 'offline', 'version_number': str(i), 'compatible': True}
            for i in range(1000)]
        self.fns['open_mod_detail']({'project_id': 'many'})
        QueuedThread.jobs.pop()()
        dialog = env(self.fns['open_mod_detail'])['detail_host']
        versions = next(c for c in fz.walk(dialog) if getattr(c, 'data', None) == 'mod-detail-tab-versions')
        versions.on_click(None)
        def buttons(): return [c for c in fz.walk(dialog) if hasattr(c, '_cubeon_install_paint')]
        self.assertEqual(len(buttons()), 9)
        more = next(c for c in fz.walk(dialog) if callable(getattr(c, 'on_click', None))
                    and isinstance(getattr(c, 'content', None), ft.Text)
                    and c.content.value.startswith('Show more versions'))
        more.on_click(None)
        self.assertEqual(len(buttons()), 34)

    def test_shader_setup_keeps_loader_and_uses_matching_project(self):
        self.active['type'] = 'shader'; self.state['mod_loader'] = 'forge'
        calls = []
        self.core.get_mod_download = lambda *a, **k: calls.append((a, k)) or None
        self.fns['_setup_shaders']()
        QueuedThread.jobs.pop()()
        self.assertEqual(calls[0][0], ('oculus',))
        self.assertEqual(calls[0][1]['loader'], 'forge')
        self.assertEqual(self.state['mod_loader'], 'forge')

    def test_installed_search_matches_declared_name_identity_and_filename(self):
        self.core.list_mods = lambda *args, **kwargs: [dict(filename='c2me-1.jar',
            display_name='Concurrent Chunk Management Engine', mod_id='c2me', slug='c2me-fabric',
            size_kb=1, enabled=True)]
        self.active['type'] = 'mod'
        self.refresh()
        field = env(self.fns['_render_installed_snapshot'])['installed_filter_field']
        for query in ('concurrent', 'concurent', 'concurent chunk', 'ccme', 'c2me', 'c2me-1.jar'):
            field.value = query
            self.fns['_render_installed_snapshot'](env(self.fns['_cached_installed'])['installed_snapshots'][('mod', '1.21.11', 'fabric', 'instance-A')])
            self.assertEqual(env(self.fns['_render_installed_snapshot'])['installed_count_text'].value, '1 of 1 shown')

    def test_details_back_and_stale_response_preserve_catalogue(self):
        self.core.get_mod_details = lambda ref: {'title': ref, 'body': '# README'}
        self.core.get_mod_versions = lambda *args, **kwargs: []
        self.fns['open_mod_detail']({'project_id': 'first'})
        first = QueuedThread.jobs.pop()
        self.fns['open_mod_detail']({'project_id': 'second'})
        second = QueuedThread.jobs.pop()
        first()
        host = self.root.controls[1]
        self.assertTrue(host.visible)
        self.assertFalse(any(isinstance(control, ft.Markdown) for control in fz.walk(host)))
        second()
        self.assertTrue(any(isinstance(control, ft.Markdown) for control in fz.walk(host)))
        self.assertEqual(self.page._dialogs.controls, [])
        self.root.close_detail()
        self.assertTrue(self.root.controls[0].visible)
        self.assertFalse(host.visible)
        self.fns['open_mod_detail']({'project_id': 'third'})
        pending = QueuedThread.jobs.pop()
        self.root.close_detail()
        pending()
        self.assertFalse(host.visible)
        self.assertEqual(host.controls, [])


if __name__ == '__main__': unittest.main()
