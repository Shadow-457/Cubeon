"""Delivery integrity, offline recovery and exact instance/client gates."""
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import _sandbox_home
_sandbox_home.isolate()
from cubeon import atomicio, client_delivery as delivery, cosmetics_store, cubeonfriends, mods, storage


class ClientDelivery(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(delivery, 'CUBEON_HOME', str(self.root)))
        delivery._CHECKED.clear()
        delivery._CACHED.clear()
        cubeonfriends._jar_info_cache.clear()
        self.bracket = cubeonfriends.pick_bracket('26.4')
        self.release, self.payload = self.artifact()
        self.network = self.stack.enter_context(patch.object(cosmetics_store, '_bytes', side_effect=self.respond))

    def artifact(self, version='2.0.12', *, minecraft='26.4', descriptor=None, full=True, extra=b''):
        filename = f'cubeon-client-{version}+mc{minecraft}.jar'
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as jar:
            jar.writestr('fabric.mod.json', json.dumps({'id': 'cubeon-client',
                'version': descriptor or f'{version}+mc{minecraft}', 'depends': {'minecraft': '~'+minecraft}}))
            jar.writestr('cubeon-client-v2.ui.mixins.json', '{}')
            if full:
                jar.writestr('net/cubeonclient/hud/gui/screens/ClickGUIScreen.class', b'fixture')
            jar.writestr('fixture.txt', extra)
        payload = data.getvalue()
        return dict(schema=1, minecraft=minecraft, filename=filename, version=version,
                    full_client=full, byte_size=len(payload), sha256=hashlib.sha256(payload).hexdigest()), payload

    def respond(self, url, limit):
        if '?' not in url:
            self.assertTrue(url.endswith('/26.4'))
            return json.dumps(self.release).encode()
        self.assertTrue(url.endswith('?sha256='+self.release['sha256']))
        return self.payload

    def fetch(self):
        return delivery.fetch(self.bracket)

    def test_download_is_pinned_verified_selected_and_reused_without_network(self):
        path = Path(self.fetch())
        self.assertEqual(path.read_bytes(), self.payload)
        self.assertEqual(delivery.cached(self.bracket), str(path))
        self.assertEqual(cubeonfriends.find_jar('26.4', 'fabric'), str(path))
        self.network.side_effect = OSError('offline')
        self.assertEqual(self.fetch(), str(path))
        self.assertEqual(self.network.call_count, 2)

    def test_wrong_bracket_or_invalid_manifest_never_requests_a_file(self):
        for values in ({'minecraft': '26.3'}, {'filename': '../client.jar'}, {'schema': True},
                       {'full_client': 'true'}, {'byte_size': True}, {'byte_size': delivery.MAX_BYTES+1},
                       {'sha256': 'x'*64}, {'version': 'bad'}):
            with self.subTest(values=values), patch.dict(self.release, values):
                with self.assertRaises(ValueError):
                    self.fetch()
                self.assertFalse((self.root/'cache/client-v2/26.4.json').exists())
        self.assertEqual(self.network.call_count, 8)

    def test_bad_hash_or_size_keeps_cache_empty(self):
        for payload in (self.payload[:-1], self.payload[:-1]+b'x'):
            with self.subTest(size=len(payload)):
                self.payload = payload
                with self.assertRaises(ValueError):
                    self.fetch()
                self.assertIsNone(delivery.cached(self.bracket))

    def test_valid_hash_cannot_hide_wrong_descriptor_or_missing_full_client(self):
        for kwargs in ({'descriptor': '2.0.12+mc26.3'}, {'full': False}):
            self.release, self.payload = self.artifact(**kwargs)
            self.release['full_client'] = True
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.fetch()
            self.assertIsNone(delivery.cached(self.bracket))
            self.assertFalse(list(self.root.rglob('.client-*')))

    def test_corrupt_zip_entry_with_matching_transport_hash_is_rejected(self):
        self.release, self.payload = self.artifact(extra=b'unique-crc-payload')
        self.payload = self.payload.replace(b'unique-crc-payload', b'broken-crc-payload', 1)
        self.release['sha256'] = hashlib.sha256(self.payload).hexdigest()
        with self.assertRaises(ValueError):
            self.fetch()
        self.assertIsNone(delivery.cached(self.bracket))

    def test_older_or_compatibility_release_cannot_replace_full_bundle(self):
        for values in ({'version': '2.0.9', 'filename': 'cubeon-client-2.0.9+mc26.4.jar'},
                       {'full_client': False}):
            with self.subTest(values=values), patch.dict(self.release, values):
                self.assertIsNone(self.fetch())
        self.assertEqual(self.network.call_count, 2)

    def test_cached_upgrade_cannot_be_downgraded_to_shipped_minimum(self):
        old_release, old_payload = self.release, self.payload
        self.release, self.payload = self.artifact('2.0.13')
        path = self.fetch()
        delivery._CHECKED.clear()
        self.release, self.payload = old_release, old_payload
        self.assertEqual(self.fetch(), path)
        self.assertEqual(self.network.call_count, 3)

    def test_receipt_write_failure_preserves_previous_artifact_and_offline_selection(self):
        path = self.fetch()
        original = Path(path).read_bytes()
        delivery._CHECKED.clear()
        self.release, self.payload = self.artifact(extra=b'new resources, same version')
        with patch.object(atomicio, 'write_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.fetch()
        self.assertEqual(Path(path).read_bytes(), original)
        self.assertEqual(delivery.cached(self.bracket), path)
        self.assertFalse(list(self.root.rglob('.client-*')))

    def test_tampered_cache_and_wrong_version_receipt_are_not_selected(self):
        path = Path(self.fetch())
        path.write_bytes(b'corrupt')
        self.assertIsNone(delivery.cached(self.bracket))
        path.write_bytes(self.payload)
        receipt = self.root/'cache/client-v2/26.4.json'
        atomicio.write_json(str(receipt), {**self.release, 'minecraft': '26.3'})
        self.assertIsNone(delivery.cached(self.bracket))

    def install(self, profile):
        with patch.object(cubeonfriends, '_prepare_full_v2_runtime', return_value=True):
            return cubeonfriends.ensure_installed('26.4', 'fabric', str(profile),
                                                 automatic=True, version_id='isolated')

    def test_real_install_uses_downloaded_bytes_and_updates_only_selected_profile(self):
        selected = self.root/'selected'; selected.mkdir()
        other = self.root/'other'; other.mkdir()
        untouched = other/'cubeon-client-old.jar'; untouched.write_bytes(b'untouched')
        self.assertTrue(self.install(selected))
        self.assertEqual((selected/self.release['filename']).read_bytes(), self.payload)
        self.assertEqual(untouched.read_bytes(), b'untouched')

    def test_explicit_reinstall_checks_for_a_new_release_in_the_same_session(self):
        profile = self.root/'reinstall'
        self.assertTrue(self.install(profile))
        self.release, self.payload = self.artifact('2.0.13')
        with patch.object(cubeonfriends, '_prepare_full_v2_runtime', return_value=True):
            self.assertTrue(cubeonfriends.ensure_installed('26.4', 'fabric', str(profile)))
        self.assertEqual((profile/self.release['filename']).read_bytes(), self.payload)
        self.assertEqual(len(list(profile.glob('*.jar'))), 1)
        self.assertEqual(self.network.call_count, 4)

    def test_network_failure_installs_previously_verified_offline_cache(self):
        path = self.fetch()
        delivery._CHECKED.clear()
        self.network.side_effect = OSError('offline')
        self.assertTrue(self.install(self.root/'offline'))
        self.assertEqual((self.root/'offline'/Path(path).name).read_bytes(), self.payload)

    def test_disabled_client_and_pinned_modpack_do_not_fetch(self):
        profile = self.root/'disabled'; profile.mkdir()
        (profile/(self.release['filename']+'.disabled')).write_bytes(self.payload)
        self.assertFalse(self.install(profile))
        with patch.object(mods, 'is_modpack_profile', return_value=True):
            self.assertFalse(self.install(self.root/'pack'))
        self.network.assert_not_called()

    def test_deferred_version_does_not_fetch(self):
        remote = set(cubeonfriends._matrix().get('client_v2', {}).get('remote_versions', []))
        deferred = next(b for b in cubeonfriends._matrix()['brackets'] if b['key'] not in remote)
        self.assertIsNone(delivery.fetch(deferred))
        self.network.assert_not_called()

    def test_only_requested_versions_have_green_checks(self):
        from cubeon.theme import ACCENT, WARNING
        from ui.versions import ClientSupportBadge
        green = {'26.4', '26.3'}
        for bracket in cubeonfriends._matrix()['brackets']:
            for loader in ('fabric', 'quilt'):
                badge = ClientSupportBadge(bracket['key'], loader)
                self.assertTrue(badge.visible)
                self.assertEqual(badge.content.color, ACCENT if bracket['key'] in green else WARNING)
        for version, loader in (('1.8.9', 'forge'), ('26.3', 'rust')):
            self.assertEqual(ClientSupportBadge(version, loader).content.color, WARNING)
        self.assertFalse(ClientSupportBadge('26.4', 'vanilla').visible)


if __name__ == '__main__':
    unittest.main()
