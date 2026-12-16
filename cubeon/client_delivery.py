"""Verified Cubeon Client downloads from the public Neon delivery service."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import zipfile
from urllib.parse import urlencode

from .paths import CUBEON_HOME

API = 'https://cubeon-client.hamza-457-shahbaz.workers.dev/fabric/'
_LOCK = threading.RLock()
MAX_BYTES = 16 * 1024 * 1024
_CHECKED = set()
_CACHED = {}


def _release_valid(release, bracket):
    from . import cubeonfriends
    return (isinstance(release, dict) and type(release.get('schema')) is int
            and release['schema'] == 1 and release.get('minecraft') == bracket['key']
            and type(release.get('full_client')) is bool
            and re.fullmatch(r'\d+\.\d+\.\d+', str(release.get('version', '')))
            and re.fullmatch(r'[a-f0-9]{64}', str(release.get('sha256', '')))
            and type(release.get('byte_size')) is int
            and 0 < release['byte_size'] <= MAX_BYTES
            and release.get('filename') == cubeonfriends.jar_name(bracket, version=release['version']))


def _version(value):
    return tuple(map(int, value.split('.')))


def cached(bracket):
    from . import cubeonfriends
    directory = Path(CUBEON_HOME) / 'cache' / 'client-v2'
    try:
        receipt_path = directory / (bracket['key'] + '.json')
        stamp = receipt_path.stat()
        key = (str(receipt_path), stamp.st_mtime_ns, stamp.st_size)
        receipt = _CACHED.get(key)
        if receipt is None:
            receipt = json.loads(receipt_path.read_text())
            _CACHED.clear()
            _CACHED[key] = receipt
        if not _release_valid(receipt, bracket):
            return None
        expected = cubeonfriends._full_v2_version(bracket, cubeonfriends._matrix().get('client_v2', {}))
        if receipt['full_client'] != bool(expected):
            return None
        if expected and (not receipt['full_client'] or _version(receipt['version']) < _version(expected)):
            return None
        filename = receipt['filename']
        path = directory / receipt['sha256'] / filename
        if not path.is_file():
            path = directory / filename  # Cache created by the first delivery implementation.
        if path.stat().st_size != receipt['byte_size']:
            return None
        required = ('cubeon-client-v2.ui.mixins.json',)
        if receipt['full_client']:
            required += ('net/cubeonclient/hud/gui/screens/ClickGUIScreen.class',)
        info = cubeonfriends._jar_info(str(path), v2_descriptor=(
            receipt['version'] + '+mc' + bracket['key'], bracket['depends'], required))
        return str(path) if info and info[0].hex() == receipt['sha256'] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def fetch(bracket, status_cb=None, *, force=False):
    """Run during installation/Play preparation; never from UI or stamp polling."""
    from . import cubeonfriends, cosmetics_store
    from .atomicio import write_json
    if bracket['key'] not in cubeonfriends._matrix().get('client_v2', {}).get('remote_versions', []):
        return None
    with _LOCK:
        cache_key = (str(CUBEON_HOME), bracket['key'])
        if not force and cache_key in _CHECKED and (ready := cached(bracket)):
            return ready
        endpoint = API + bracket['key']
        release = json.loads(cosmetics_store._bytes(endpoint, 10000))
        if not _release_valid(release, bracket):
            raise ValueError('The client service returned an invalid release.')
        expected_full = bool(cubeonfriends._full_v2_version(
            bracket, cubeonfriends._matrix().get('client_v2', {})))
        if release['full_client'] != expected_full:
            return None
        # A remote fallback must never downgrade a newer bundle shipped locally.
        local = cubeonfriends._full_v2_version(bracket, cubeonfriends._matrix().get('client_v2', {}))
        if local and (not release['full_client'] or _version(release['version']) < _version(local)):
            return None
        directory = Path(CUBEON_HOME) / 'cache/client-v2'
        current = cached(bracket)
        if current:
            previous = json.loads((directory / (bracket['key'] + '.json')).read_text())
            if (_version(release['version']) < _version(previous['version'])
                    or previous['full_client'] and not release['full_client']):
                return current
            if previous['sha256'] == release['sha256']:
                _CHECKED.add(cache_key)
                return current
        if status_cb:
            status_cb('Downloading Cubeon Client')
        payload = cosmetics_store._bytes(endpoint + '?' + urlencode({'sha256': release['sha256']}), MAX_BYTES)
        if len(payload) != release['byte_size'] or hashlib.sha256(payload).hexdigest() != release['sha256']:
            raise ValueError('The Cubeon Client download was incomplete or changed.')
        required = ('cubeon-client-v2.ui.mixins.json',)
        if release['full_client']:
            required += ('net/cubeonclient/hud/gui/screens/ClickGUIScreen.class',)
        # Keep the previous release intact if promotion of the receipt fails.
        artifact_dir = directory / release['sha256']
        artifact_dir.mkdir(parents=True, exist_ok=True)
        destination = artifact_dir / release['filename']
        fd, temporary = tempfile.mkstemp(prefix='.client-', suffix='.jar', dir=artifact_dir)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(payload)
            if not cubeonfriends._jar_info(temporary, v2_descriptor=(
                    release['version'] + '+mc' + bracket['key'], bracket['depends'], required)):
                raise ValueError('The Cubeon Client archive does not match this instance.')
            try:
                with zipfile.ZipFile(temporary) as archive:
                    if archive.testzip() is not None:
                        raise ValueError('The Cubeon Client archive is damaged.')
            except zipfile.BadZipFile as error:
                raise ValueError('The Cubeon Client archive is damaged.') from error
            os.replace(temporary, destination)
            write_json(str(directory / (bracket['key'] + '.json')), release)
            _CHECKED.add(cache_key)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return str(destination)
