"""Publish staged Cubeon Client JARs to the existing owner Neon database."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('cosmetic_publisher', ROOT / 'worker/manage-cosmetics.py')
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
MATRIX = json.loads((ROOT / 'mod/brackets.json').read_text())
V2 = MATRIX['client_v2']
FULL = {V2['full_bracket']: V2['version'], **V2['full_ports']}
JARS = ROOT / 'assets/jars'


def staged():
    """Use the build matrix, never a glob that could reactivate a superseded build."""
    for bracket in MATRIX['brackets']:
        key = bracket['key']
        for version in dict.fromkeys([FULL.get(key, V2['version']), V2['version']]):
            yield JARS / 'client-v2' / MATRIX['jar_name'].format(version=version, key=key)
        yield JARS / MATRIX['jar_name'].format(version=MATRIX['mod_version'], key=key)
    yield JARS / 'cubeon-client-forge-1.8.9.jar'


def inspect_jar(path, data):
    if not 0 < len(data) <= 16 * 1024 * 1024:
        raise ValueError('Client JAR must be at most 16 MiB.')
    with zipfile.ZipFile(io.BytesIO(data)) as jar:
        if jar.testzip() is not None:
            raise ValueError('Invalid Cubeon Client archive.')
        if path.name == 'cubeon-client-forge-1.8.9.jar':
            metadata = next(m for m in json.loads(jar.read('mcmod.info'))
                            if m['modid'] == 'cubeonclient' and m['mcversion'] == '1.8.9')
            entry = jar.read('com/cubeon/forge/CubeonForge.class')
            if ('fabric.mod.json' in jar.namelist() or entry[:4] != b'\xca\xfe\xba\xbe'
                    or len(entry) < 8 or int.from_bytes(entry[6:8], 'big') > 52):
                raise ValueError('Expected the Java 8 Forge 1.8.9 client.')
            loader, minecraft, version, full = 'forge', '1.8.9', metadata['version'], False
        else:
            metadata = json.loads(jar.read('fabric.mod.json'))
            version, minecraft = metadata['version'].split('+mc', 1)
            bracket = next(b for b in MATRIX['brackets'] if b['key'] == minecraft)
            if (metadata['id'] != 'cubeon-client' or metadata['depends']['minecraft'] != bracket['depends']
                    or path.name != MATRIX['jar_name'].format(version=version, key=minecraft)):
                raise ValueError('Client descriptor does not match its Minecraft bracket.')
            full = 'net/cubeonclient/hud/gui/screens/ClickGUIScreen.class' in jar.namelist()
            if 'cubeon-client-v2.ui.mixins.json' in jar.namelist():
                jar.getinfo('com/cubeon/client/v2/mixin/HomeMenuMixin.class')
                loader = 'fabric-compat' if minecraft in FULL and not full else 'fabric'
            else:
                if full or 'com/cubeon/client/v2/mixin/HomeMenuMixin.class' in jar.namelist():
                    raise ValueError('The private client menu is missing.')
                jar.getinfo('com/cubeon/client/CubeonClient.class')
                jar.getinfo('com/cubeon/client/hud/CubeonHudClient.class')
                loader = 'quilt'
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('Expected a numeric client version.')
    return loader, minecraft, version, full


def publish(connection, path):
    data = path.read_bytes()
    loader, minecraft, version, full = inspect_jar(path, data)
    digest = hashlib.sha256(data).hexdigest()
    rows = publisher.query(connection, '''SELECT loader,minecraft,version,sha256,byte_size,full_client
        FROM cubeon_client_releases WHERE minecraft=$1 AND loader=$2 AND published
        ORDER BY updated_at DESC LIMIT 1''', [minecraft, loader])
    if rows:
        current = rows[0]
        if current['sha256'] == digest:
            return rows
        if (tuple(map(int, version.split('.'))) < tuple(map(int, current['version'].split('.')))
                or current['full_client'] in (True, 't') and not full):
            raise ValueError(f'Refusing to downgrade {loader} {minecraft}.')
    return publisher.query(connection, '''INSERT INTO cubeon_client_releases
        (minecraft, version, filename, sha256, byte_size, full_client, loader, file_bytes)
        VALUES ($1,$2,$3,$4,$5,$6,$7,decode($8,'base64'))
        ON CONFLICT (minecraft,sha256) DO UPDATE SET published=true, updated_at=now()
        WHERE cubeon_client_releases.loader=EXCLUDED.loader
        RETURNING loader,minecraft,version,sha256,byte_size,full_client''',
        [minecraft,version,path.name,digest,len(data),full,loader,base64.b64encode(data).decode()])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jars', nargs='*', type=Path)
    parser.add_argument('--all', action='store_true', help='Publish the current matrix and Forge 1.8.9')
    parser.add_argument('--check', action='store_true', help='Validate locally without publishing')
    args = parser.parse_args()
    if args.all == bool(args.jars):
        parser.error('Supply either --all or one or more client JAR paths.')
    paths = list(staged()) if args.all else args.jars
    targets = set()
    for path in paths:
        loader, minecraft, version, full = inspect_jar(path, path.read_bytes())
        if (loader, minecraft) in targets:
            parser.error(f'Duplicate release for {loader} {minecraft}')
        targets.add((loader, minecraft))
        if args.check:
            print(loader, minecraft, version, path.name)
    if not args.check:
        connection = publisher.connection_from_env(ROOT / '.env')
        for statement in (ROOT / 'worker/client-releases.sql').read_text().split(';'):
            if statement.strip():
                publisher.query(connection, statement)
        def upload(path):
            rows = publish(connection, path)
            if len(rows) != 1:
                raise ValueError(f'Publication failed for {path.name}')
            print(json.dumps(rows[0]), flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(upload, paths))
