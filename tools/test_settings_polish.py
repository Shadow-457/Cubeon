"""Settings resize retention, failed saves and background backup recovery."""
import inspect
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT)]
import _sandbox_home
_sandbox_home.isolate()
import flet as ft
import app_driver
from _fuzz_common import walk
from cubeon.theme import hint_message
from cubeon import atomicio, backup, config, thread_safe_ui
from ui.chrome import BAR_HEIGHT, BAR_WIDTH, HORIZONTAL_EDGES, SIDEBAR_WIDTH
from test_content_install_feedback import QueuedThread


def scope(function):
    return inspect.getclosurevars(function).nonlocals


class SettingsPolish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(threading.Thread, 'start'):
            cls.driver=app_driver.build_headless()
            cls.driver.open_tab('settings')
        switch=scope(cls.driver.tabs()['settings'].on_click)['switch_tab']
        cls.root=scope(switch)['tabs']['settings'].content
        cls.controls=list(walk(cls.root))
        cls.core=cls.driver.core

    def setUp(self):
        QueuedThread.jobs.clear()
        p=patch.object(thread_safe_ui,'refresh')
        self.repaint=p.start();self.addCleanup(p.stop)

    def control(self,handler=None,data=None):
        return next(c for c in self.controls if (data and c.data==data) or (
            handler and any(getattr(getattr(c,name,None),'__name__',None)==handler
                            for name in ('on_change','on_select','on_blur','on_click'))))

    def test_navigation_reflows_without_rebuilding_or_duplicate_controls(self):
        layout=scope(self.root.fit_width)
        targets=tuple(layout['rail'].controls)
        panes=scope(scope(self.root.select_section)['_rebuild_rail'])['rail_items']
        for width, compact in ((440,True),(690,True),(1100,False),(500,True),(1200,False)):
            self.root.on_size_change(SimpleNamespace(width=width,height=600))
            self.assertEqual(layout['compact_host'].visible,compact)
            self.assertEqual(tuple(layout['compact_rail'].controls if compact else layout['rail'].controls),targets)
            self.assertEqual(sum(len(c.controls) for c in (layout['compact_rail'],layout['rail'])),len(targets))
            self.assertTrue(all(item.width==(144 if compact else None) for item in panes.values()))
            self.root.select_section('game')
            self.repaint.reset_mock()
            self.root.select_section('theme')
            active=scope(self.root.select_section)['panes']
            self.assertEqual([key for key,pane in active.items() if pane.visible],['appearance'])
            self.assertEqual([id(c) for c in walk(self.root) if isinstance(c,ft.TextField)],
                             [id(c) for c in self.controls if isinstance(c,ft.TextField)])
            navigation=layout['compact_rail'] if compact else layout['rail']
            self.assertTrue(any(call.args[0] is navigation for call in self.repaint.call_args_list))

    def test_merged_sections_keep_actions_and_existing_links(self):
        panes=scope(self.root.select_section)['panes']
        self.assertEqual(set(panes),{'account','versions','appearance','customize','notifications','import','about'})
        def texts(key):
            return {str(c.value).casefold() for c in walk(panes[key]) if isinstance(c,ft.Text)}
        self.assertTrue({'backups','launcher','automatic backups'} <= texts('account'))
        self.assertTrue({'maximum ram','advanced java settings','minecraft files'} <= texts('versions'))
        java_pane = self.control(data='java-runtime-pane')
        self.assertIn(java_pane, list(walk(panes['versions'])))
        advanced_java = self.control(data='settings-java-advanced')
        self.assertNotIn(java_pane, list(walk(advanced_java)))
        self.assertTrue(java_pane.visible)
        self.assertTrue({'animations'} <= texts('appearance'))
        original=tuple(id(c) for c in walk(self.root))
        for alias,target in {'launcher':'account','system':'account','backups':'account',
                             'storage':'account','theme':'appearance',
                             'performance':'versions','memory':'versions','files':'versions'}.items():
            self.root.select_section(alias)
            self.assertEqual([key for key,pane in panes.items() if pane.visible],[target])
        self.assertEqual(tuple(id(c) for c in walk(self.root)),original)

    def test_customize_moves_live_shell_retains_tabs_and_restores_defaults(self):
        self.root.select_section('customize')
        bar = self.control(data='launcher-layout-top_bar')
        sidebar = self.control(data='launcher-layout-sidebar')
        reset = self.control(data='launcher-layout-reset')
        status = self.control(data='launcher-layout-status')
        change = scope(bar.on_select)['update_positions']
        cfg = scope(change)['cfg']
        layout = scope(scope(change)['on_layout_change'])['launcher_layout']
        nav = next(c for c in walk(layout.control) if c.data == 'launcher-nav-list')
        marker = layout.slider.marker
        mounted = tuple(id(control) for control in walk(layout.control))
        starting = config.launcher_layout(cfg)
        self.assertEqual([option.key for option in bar.options], list(config.LAUNCHER_EDGES))
        self.assertEqual([option.key for option in sidebar.options], list(config.LAUNCHER_EDGES))
        self.addCleanup(layout.place, starting)
        self.addCleanup(setattr, sidebar, 'value', starting['sidebar'])
        self.addCleanup(setattr, bar, 'value', starting['top_bar'])

        with patch.dict(cfg), patch.object(config, 'save_config', side_effect=OSError('fixture')):
            bar.value = 'bottom'
            bar.on_select(SimpleNamespace(control=bar))
            self.assertEqual(bar.value, 'top')
            self.assertEqual(layout.bar.top, 0)
            self.assertEqual(config.launcher_layout(cfg), starting)
            self.assertIn("Couldn't save", status.value)

        with tempfile.TemporaryDirectory() as folder, patch.dict(cfg), \
             patch.object(config, 'CONFIG_PATH', str(Path(folder) / 'config.json')):
            for bar_position, side_position in product(config.LAUNCHER_EDGES, repeat=2):
                with self.subTest(bar=bar_position, sidebar=side_position):
                    bar.value = bar_position
                    bar.on_select(SimpleNamespace(control=bar))
                    sidebar.value = side_position
                    sidebar.on_select(SimpleNamespace(control=sidebar))
                    saved = config.launcher_layout(config.load_config())
                    self.assertEqual(saved, {'top_bar': bar_position, 'sidebar': side_position})
                    self.assertEqual(tuple(id(control) for control in walk(layout.control)), mounted)
                    offsets = dict.fromkeys(config.LAUNCHER_EDGES, 0)
                    bar_size = BAR_HEIGHT if bar_position in HORIZONTAL_EDGES else BAR_WIDTH
                    offsets[bar_position] = bar_size
                    self.assertEqual(getattr(layout.rail, side_position), offsets[side_position])
                    offsets[side_position] += SIDEBAR_WIDTH
                    self.assertEqual({edge: getattr(layout.content, edge) for edge in offsets}, offsets)
                    self.assertIsNone(layout.content.foreground_decoration)
                    self.assertIsNone(layout.content.content.border_radius)
                    self.assertEqual(nav.horizontal, side_position in HORIZONTAL_EDGES)
                    self.assertEqual(getattr(marker, side_position), 5)
            self.assertFalse(status.value)
            reset.on_click(None)
            self.assertEqual((bar.value, sidebar.value), ('top', 'left'))
            self.assertEqual(config.launcher_layout(config.load_config()), starting)
            self.assertEqual(tuple(id(control) for control in walk(layout.control)), mounted)

    def test_customize_config_defaults_each_invalid_position_independently(self):
        self.assertEqual(config.launcher_layout({'launcher_layout': ['right']}),
                         {'top_bar': 'top', 'sidebar': 'left'})
        self.assertEqual(config.launcher_layout({'launcher_layout': {'top_bar': [], 'sidebar': 'right'}}),
                         {'top_bar': 'top', 'sidebar': 'right'})

    def test_about_shows_installed_build_and_project_links(self):
        from cubeon.updater import APP_VERSION
        self.assertEqual(self.control(data='about-version').value,APP_VERSION)
        self.assertTrue(self.control(data='about-platform').value)
        self.root.select_section('about')
        panes=scope(self.root.select_section)['panes']
        self.assertEqual([key for key,pane in panes.items() if pane.visible],['about'])
        for key,url in {'website':'https://www.ylet.online/',
                        'source':'https://github.com/cubeon-dev/cubeon_launcher',
                        'releases':'https://github.com/cubeon-dev/cubeon_launcher/releases',
                        'license':'https://github.com/cubeon-dev/cubeon_launcher/blob/main/LICENSE',
                        'horizon':'https://github.com/horizon-rust/horizon',
                        'minekube':'https://github.com/minekube/connect-java'}.items():
            control=self.control(data='about-link-'+key)
            self.assertEqual(hint_message(control.tooltip),url)
            self.assertIsNotNone(control.cubeon_keyboard_button)

    def test_about_hero_resizes_without_replacing_brand_or_links(self):
        from cubeon.theme import FONT_DISPLAY, FONT_MONO
        hero = self.control(data='about-hero')
        artwork = self.control(data='about-hero-art')
        wordmark = self.control(data='about-wordmark')
        logo = self.control(data='about-logo')
        self.assertEqual(logo.src, 'cube.svg')
        self.assertEqual(wordmark.font_family, FONT_DISPLAY)
        self.assertEqual(self.control(data='about-version').font_family, FONT_MONO)
        retained = tuple(id(control) for control in walk(hero))
        for width, visible, size in ((1040, True, 52), (630, False, 52),
                                     (340, False, 40), (1040, True, 52)):
            hero.on_size_change(SimpleNamespace(width=width))
            self.assertEqual(artwork.visible, visible)
            self.assertEqual((logo.width, logo.height), (size, size))
            self.assertEqual(retained, tuple(id(control) for control in walk(hero)))
            self.repaint.reset_mock()
            hero.on_size_change(SimpleNamespace(width=width))
            self.repaint.assert_not_called()

    def test_account_username_error_is_visible_and_failed_publish_can_retry(self):
        field=next(c for c in self.controls if isinstance(c,ft.TextField) and c.label=='Username')
        switch=scope(self.driver.tabs()['settings'].on_click)['switch_tab']
        play=scope(switch)['_tab_views']['play']
        self.assertFalse(any(isinstance(c,ft.TextField) and
                             (c.label=='Username' or c.hint_text=='Username') for c in walk(play)))
        keystroke=scope(field.on_change)['on_name_keystroke']
        values=scope(keystroke)
        publish=values['_publish_username'];cfg=scope(publish)['cfg'];old=dict(cfg)
        original=field.value
        with patch.object(threading.Timer,'start'):
            field.value='invalid name'
            field.on_change(None)
            self.assertTrue(field.error)
            field.on_submit(None)
            self.assertEqual(cfg,old)
            field.value='SettingsTester'
            field.on_change(None)
        with patch.object(self.core,'save_config',side_effect=OSError('fixture')):
            field.on_submit(None)
        self.assertEqual(cfg,old)
        self.assertEqual(field.value,'SettingsTester')
        self.assertIn("Couldn't save",field.error)
        self.assertIsNotNone(values['_name_state']['pending'])
        with patch.object(self.core,'save_config') as save, \
             patch.object(threading.Thread,'start'), \
             patch.object(self.core,'sync_local_skin_to_csl'), \
             patch.object(self.core,'sync_local_cape_to_csl'):
            field.on_submit(None)
            calls=save.call_count
            field.on_blur(None)
            self.assertEqual(save.call_count,calls)
            self.assertEqual(cfg['username'],'SettingsTester')
            self.assertIsNone(field.error)
            field.value=original
            with patch.object(threading.Timer,'start'):
                field.on_change(None)
            field.on_submit(None)

    def test_wardrobe_name_tag_edits_the_same_player_name_as_settings(self):
        with patch.object(threading.Thread, 'start'), patch.object(threading.Timer, 'start'), \
             patch.object(self.core, 'save_config'), \
             patch.object(self.core, 'sync_local_skin_to_csl'), \
             patch.object(self.core, 'sync_local_cape_to_csl'):
            self.driver.open_tab('profile')
            switch = scope(self.driver.tabs()['settings'].on_click)['switch_tab']
            section = scope(switch)['tabs']['profile']
            tag = next(c for c in walk(section) if c.data == 'wardrobe-player-name')
            account = next(c for c in self.controls if isinstance(c, ft.TextField) and c.label == 'Username')
            original = account.value
            self.assertEqual(tag.content.value, original)
            dialogs = self.driver.page._dialogs.controls
            tag.on_click(None)
            dialog = dialogs[-1]
            self.assertEqual(dialog.data, 'wardrobe-username-dialog')
            tag.on_click(None)
            self.assertIs(dialogs[-1], dialog)
            field = dialog.content.content
            field.value = 'invalid name'
            field.on_submit(None)
            self.assertTrue(field.error)
            self.assertEqual(tag.content.value, original)

            field.value = 'WardrobeName'
            with patch.object(self.core, 'save_config', side_effect=OSError('fixture')):
                field.on_submit(None)
            self.assertIs(dialogs[-1], dialog)
            self.assertIn("Couldn't save", field.error)
            self.assertEqual(account.value, original)
            field.on_submit(None)
            self.assertNotIn(dialog, dialogs)
            self.assertEqual(tag.content.value, account.value)
            self.assertEqual(account.value, 'WardrobeName')

            tag.on_click(None)
            dialog = dialogs[-1]
            dialog.content.content.value = 'DiscardMe'
            dialog.actions[0].on_click(None)
            self.assertEqual(tag.content.value, 'WardrobeName')
            self.driver.open_tab('settings')
            account.value = original
            account.on_change(None)
            account.on_submit(None)
            self.assertEqual(tag.content.value, original)

    def test_picture_upload_failure_releases_buttons_and_repaints_account(self):
        upload=self.control(handler='open_pfp_picker')
        handle=scope(upload.on_click)['handle_pfp_files']
        values=scope(handle);cfg=scope(values['refresh_avatars'])['cfg'];old=dict(cfg)
        account=scope(values['_refresh_account_picture'])['account_pane']
        remove=values['profile_pfp_remove_btn']
        update_count=self.driver.page.update_calls
        with patch('threading.Thread',QueuedThread):
            handle([SimpleNamespace(path='/tmp/fixture.png')])
            handle([SimpleNamespace(path='/tmp/fixture.png')])
        self.assertEqual(len(QueuedThread.jobs),1)
        self.assertTrue(upload.disabled and remove.disabled)
        self.assertTrue(upload.cubeon_keyboard_button.disabled)
        with patch.object(self.core,'set_profile_picture'), \
             patch.object(self.core,'save_config',side_effect=OSError('fixture')):
            QueuedThread.jobs.pop()()
        self.assertEqual(cfg,old)
        self.assertFalse(upload.disabled or remove.disabled)
        self.assertFalse(upload.cubeon_keyboard_button.disabled)
        self.assertIn('Upload failed',values['profile_pfp_status'].value)
        self.assertIn(account,[call.args[0] for call in self.repaint.call_args_list])
        self.assertEqual(self.driver.page.update_calls,update_count)
        with patch.object(threading.Thread,'start',side_effect=RuntimeError('fixture')):
            handle([SimpleNamespace(path='/tmp/fixture.png')])
        self.assertFalse(upload.disabled or values['_pfp_busy']['value'])

    def test_account_picture_actions_wrap_at_their_natural_width(self):
        row = self.control(data='account-picture-actions')
        self.assertTrue(row.wrap)
        for wrapper in row.controls:
            artwork = wrapper.controls[0]
            self.assertIsNone(artwork.alignment)
            self.assertEqual(wrapper.height, 36)
            self.assertTrue(artwork.content.tight)

    def test_appearance_saves_restore_value_and_key_presence(self):
        for handler in ('on_custom_chrome_change',):
            control=self.control(handler=handler)
            helper=scope(control.on_change)['_save_launcher_preferences']
            cfg=scope(helper)['cfg']
            old=dict(cfg);display=control.value
            control.value=not display
            with patch.object(self.core,'save_config',side_effect=OSError('fixture')):
                control.on_change(None)
            self.assertEqual(cfg,old)
            self.assertEqual(control.value,display)
            with patch.object(self.core,'save_config') as save:
                control.value=not display
                control.on_change(None)
                save.assert_called_once()
            control.value=display
            with patch.object(self.core,'save_config'):
                control.on_change(None)

    def test_dimensions_save_is_atomic_and_failed_edit_is_retryable(self):
        width=next(c for c in self.controls if isinstance(c,ft.TextField) and c.label=='Width')
        save=scope(width.on_submit)['_save_on_blur']
        cfg=scope(save)['cfg'];old=dict(cfg);old_value=width.value
        width.value='-100'
        with patch.object(self.core,'save_config',side_effect=OSError('fixture')):
            width.on_submit(SimpleNamespace(control=width))
        self.assertEqual(width.value,'-100')
        self.assertEqual(cfg,old)
        self.assertTrue(width.error)
        with patch.object(self.core,'save_config') as persist:
            width.on_submit(SimpleNamespace(control=width))
            width.on_blur(SimpleNamespace(control=width))
            self.assertEqual(persist.call_count,1)
        self.assertEqual(width.value,'320')
        self.assertIsNone(width.error)
        width.value=old_value
        with patch.object(self.core,'save_config'):
            width.on_blur(SimpleNamespace(control=width))

    def test_failed_ram_save_restores_last_committed_allocation(self):
        slider=next(c for c in self.controls if isinstance(c,ft.Slider))
        finished=slider.on_change_end.__defaults__[0]
        values=scope(finished)
        cfg=values['cfg']
        self.assertTrue(values['_ram_saved']['version'])
        old=int(slider.value)
        default=cfg['ram_mb']
        previous=dict(cfg['instance_ram'])
        slider.value=old-256 if old>slider.min else old+256
        slider.on_change(None)
        with patch.object(self.core,'save_config',side_effect=OSError('fixture')) as save:
            slider.on_change_end(None)
        save.assert_called_once()
        self.assertEqual(cfg['instance_ram'],previous)
        self.assertEqual(cfg['ram_mb'],default)
        self.assertEqual(slider.value,old)

    def test_backup_preferences_roll_back_and_retention_enter_saves_once(self):
        enabled=self.control(handler='on_backup_enabled_change')
        persist=scope(enabled.on_change)['_persist_backup_settings']
        values=scope(persist);settings=values['backup_settings'];old=dict(settings)
        enabled.value=not settings['enabled']
        with patch.object(self.core.backup_module,'save_backup_settings',side_effect=OSError('fixture')):
            enabled.on_change(None)
        self.assertEqual(settings,old)
        self.assertEqual(enabled.value,old['enabled'])
        self.assertEqual(values['frequency_dropdown'].disabled,not old['enabled'])
        field=values['keep_last_field'];field.value='0'
        with patch.object(self.core.backup_module,'save_backup_settings') as save:
            field.on_submit(None);field.on_blur(None)
            self.assertEqual(save.call_count,1)
        self.assertEqual(settings['keep_last'],0)
        self.assertEqual(field.value,'0')
        field.value='not-a-number'
        with patch.object(self.core.backup_module,'save_backup_settings') as save:
            field.on_blur(None);save.assert_not_called()
        self.assertTrue(field.error)
        field.value=str(old['keep_last'])
        with patch.object(self.core.backup_module,'save_backup_settings'):
            field.on_blur(None)

    def test_backup_worker_captures_options_and_clears_busy_after_failure(self):
        button=self.control(handler='run_backup_now')
        values=scope(button.on_click)
        options=values['include_saves_switch'];before=options.value
        options.value=True
        with patch('threading.Thread',QueuedThread):
            button.on_click(None);button.on_click(None)
        self.assertEqual(len(QueuedThread.jobs),1)
        self.assertTrue(button.disabled)
        self.assertTrue(button.cubeon_keyboard_button.disabled)
        options.value=False
        with patch.object(self.core.backup_module,'create_backup',side_effect=OSError('fixture')) as create:
            with self.assertLogs(level='WARNING'):
                QueuedThread.jobs.pop()()
        create.assert_called_once_with(include_saves=True)
        self.assertFalse(button.disabled)
        self.assertFalse(button.cubeon_keyboard_button.disabled)
        self.assertEqual(button.content.value,'Back up now')
        self.assertFalse(values['backup_busy']['value'])
        options.value=before

    def test_restore_worker_failure_and_thread_start_failure_release_actions(self):
        restore=self.control(handler='pick_restore_file')
        do_restore=scope(restore.on_click)['do_restore']
        with patch('threading.Thread',QueuedThread):
            do_restore([SimpleNamespace(path='/tmp/fixture-backup.zip')])
        self.assertTrue(restore.disabled)
        with patch.object(self.core.backup_module,'restore_backup',side_effect=OSError('fixture')):
            with self.assertLogs(level='WARNING'):
                QueuedThread.jobs.pop()()
        self.assertFalse(restore.disabled)
        self.assertFalse(restore.cubeon_keyboard_button.disabled)
        with patch.object(threading.Thread,'start',side_effect=RuntimeError('fixture')):
            do_restore([SimpleNamespace(path='/tmp/fixture-backup.zip')])
        self.assertFalse(restore.disabled)

    def test_backup_settings_atomic_failure_keeps_previous_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'backup_settings.json'
            path.write_text(json.dumps({'enabled':False}))
            with patch.object(backup,'BACKUPS_DIR',folder),patch.object(backup,'BACKUP_META_PATH',str(path)), \
                 patch.object(atomicio.os,'replace',side_effect=OSError('fixture')):
                with self.assertRaises(OSError):backup.save_backup_settings({'enabled':True})
            self.assertEqual(json.loads(path.read_text()),{'enabled':False})
            self.assertEqual(list(Path(folder).iterdir()),[path])

if __name__=='__main__':unittest.main()
