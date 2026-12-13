#!/usr/bin/env python3
"""Publish verified Rust artifacts to Neon in resumable bounded chunks."""
import argparse
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
spec=importlib.util.spec_from_file_location('publisher',ROOT/'worker/manage-cosmetics.py')
publisher=importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
CHUNK=1048576


def upload(connection,build,platform,path):
    size=path.stat().st_size
    with path.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if not 0<size<=1024**3:
        raise ValueError('Artifact must be between 1 byte and 1 GiB')
    query=publisher.query
    query(connection,'''INSERT INTO cubeon_rust_artifacts(build,platform,filename,sha256,byte_size)
        VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING''',[build,platform,path.name,digest,size])
    existing=query(connection,'''SELECT chunk_index,chunk_sha256 FROM cubeon_rust_chunks
        WHERE build=$1 AND platform=$2 AND sha256=$3''',[build,platform,digest])
    existing={int(r['chunk_index']):r['chunk_sha256'] for r in existing}
    with path.open('rb') as stream:
        index=0
        while blob:=stream.read(CHUNK):
            part=hashlib.sha256(blob).hexdigest()
            if existing.get(index)!=part:
                query(connection,'''INSERT INTO cubeon_rust_chunks
                    (build,platform,sha256,chunk_index,chunk_sha256,file_bytes)
                    VALUES($1,$2,$3,$4,$5,decode($6,'base64'))
                    ON CONFLICT(build,platform,sha256,chunk_index) DO UPDATE
                    SET chunk_sha256=excluded.chunk_sha256,file_bytes=excluded.file_bytes''',
                    [build,platform,digest,index,part,base64.b64encode(blob).decode()])
            index+=1
            print(f'{platform}: chunk {index}/{(size+CHUNK-1)//CHUNK}',flush=True)
    published=query(connection,'''UPDATE cubeon_rust_artifacts SET published=true
        WHERE build=$1 AND platform=$2 AND sha256=$3
        AND (SELECT sum(octet_length(file_bytes)) FROM cubeon_rust_chunks
             WHERE build=$1 AND platform=$2 AND sha256=$3)=$4
        RETURNING sha256''',[build,platform,digest,size])
    if not published:
        raise ValueError('Artifact chunks are incomplete; publication was refused')
    extension='tar.gz' if platform=='source' else 'zip'
    return {'url':f'https://cubeon-client.hamza-457-shahbaz.workers.dev/rust/{build}/{platform}-{digest}.{extension}',
            'sha256':digest,'size':size}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--linux',required=True,type=Path)
    parser.add_argument('--windows',required=True,type=Path)
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--receipt',required=True,type=Path)
    args=parser.parse_args()
    from cubeon.rust_engine import BUILD,VERSION
    from publish_rust_beta import verify_archive
    for platform,path in [('linux-x86_64',args.linux),('windows-x86_64',args.windows)]:
        verify_archive(path,platform)
    connection=publisher.connection_from_env(ROOT/'.env')
    for statement in (ROOT/'worker/rust-releases.sql').read_text().split(';'):
        if statement.strip():publisher.query(connection,statement)
    manifest={'engine':'rust','build':BUILD,'minecraft':VERSION,'platforms':{}}
    for platform,path in [('linux-x86_64',args.linux),('windows-x86_64',args.windows),('source',args.source)]:
        item=upload(connection,BUILD,platform,path)
        if platform=='source':manifest['source']=item
        else:manifest['platforms'][platform]=item
    publisher.query(connection,'''INSERT INTO cubeon_rust_releases(build,manifest,published)
        VALUES($1,$2::jsonb,true) ON CONFLICT(build) DO UPDATE
        SET manifest=excluded.manifest,published=true,updated_at=now()''',[BUILD,json.dumps(manifest)])
    args.receipt.parent.mkdir(parents=True,exist_ok=True)
    args.receipt.write_text(json.dumps(manifest,indent=2)+'\n')
    print('Published '+BUILD,flush=True)


if __name__=='__main__':
    sys.path.insert(0,str(ROOT))
    main()
