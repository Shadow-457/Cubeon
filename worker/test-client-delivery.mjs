import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createHandler} from './cubeon-client.js';

const bytes = Buffer.from('PK\x03\x04client fixture');
const sha = createHash('sha256').update(bytes).digest('hex');
const row = {minecraft:'26.4',version:'2.0.9',filename:'cubeon-client-2.0.9+mc26.4.jar',
  sha256:sha,byte_size:String(bytes.length),full_client:'t',payload:bytes.toString('base64')};
let reads = 0;
const handler = createHandler({query: async (sql, params) => {
  reads++;
  assert.equal(params[0], '26.4');
  assert.equal(params[1], 'fabric');
  if(sql.includes('AS payload')) assert.equal(params[2],sha);
  return [row];
}});
const call = (path='',method='GET') => handler(new Request('https://client.invalid/fabric/26.4'+path,{method}),{});
const metadata = await call();
assert.equal(metadata.status,200);
const release=await metadata.json();
assert.equal(release.full_client,true);
assert.equal(release.byte_size,bytes.length);
assert.ok(!JSON.stringify(release).includes('payload'));
const file=await call('?sha256='+sha);
assert.equal(file.status,200);
assert.deepEqual(Buffer.from(await file.arrayBuffer()),bytes);
assert.match(file.headers.get('Cache-Control'),/immutable/);
assert.equal((await call('?sha256='+sha,'HEAD')).body,null);
for(const query of ['?url=https://evil.invalid','?sha256=bad','?sha256='+sha+'&sha256='+sha])
  assert.equal((await call(query)).status,400);
assert.equal((await call('','POST')).status,405);
assert.equal((await handler(new Request('https://client.invalid/fabric/../secret'),{})).status,404);
const corrupt=createHandler({query:async()=>[{...row,payload:Buffer.from('changed').toString('base64')}]});
assert.equal((await corrupt(new Request('https://client.invalid/fabric/26.4?sha256='+sha),{})).status,503);
const failure=createHandler({query:async()=>{throw new Error('private credential');}});
const failed=await failure(new Request('https://client.invalid/fabric/26.4'),{});
assert.equal(failed.status,503);
assert.ok(!(await failed.text()).includes('private'));
for(let i=reads;i<60;i++)await call();
assert.equal((await call()).status,429);
console.log('Client service: pinned downloads, hashes, HEAD, malformed requests, throttling and redacted errors passed.');

for (const [loader, minecraft] of [['fabric','1.20.1'],['fabric-compat','26.4'],['quilt','1.21.11'],['forge','1.8.9']]) {
  const service = createHandler({query:async(sql,params)=>{
    assert.match(sql,/loader = \$2/);
    assert.deepEqual(params,sql.includes('AS payload') ? [minecraft,loader,sha] : [minecraft,loader]);
    return [{...row,minecraft,full_client:false}];
  }});
  const url = 'https://client.invalid/'+loader+'/'+minecraft;
  assert.equal((await (await service(new Request(url),{})).json()).loader,loader);
  assert.equal((await service(new Request(url+'?sha256='+sha),{})).status,200);
}
for(const path of ['forge/26.4','fabric/1.8.9','quilt/1.8.9','neoforge/1.20'])
  assert.equal((await handler(new Request('https://client.invalid/'+path),{})).status,404);
