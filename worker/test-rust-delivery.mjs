import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createRustHandler} from './rust-delivery.js';
const bytes=Buffer.alloc(4*1048576+24,42),sha=createHash('sha256').update(bytes).digest('hex');
const handler=createRustHandler({query:async(sql,params,limit)=>{
  if(sql.includes('SELECT manifest'))return [{manifest:{build:'26.3-beta.3',platforms:{}}}];
  if(sql.includes('FROM cubeon_rust_artifacts'))return [{filename:'runtime.zip',byte_size:String(bytes.length),chunk_size:1048576}];
  const rows=Array.from({length:params[4]-params[3]+1},(_,offset)=>{
    const index=params[3]+offset,chunk=bytes.subarray(index*1048576,(index+1)*1048576);
    return {chunk_index:index,chunk_sha256:createHash('sha256').update(chunk).digest('hex'),
      payload:chunk.toString('base64').match(/.{1,76}/g).join('\n')};
  });
  assert.ok(Buffer.byteLength(JSON.stringify({rows}))<=limit,'Neon JSON including base64 line breaks fits response limit');
  return rows;
}});
const base='https://delivery.invalid/rust/26.3-beta.3/';
const call=(path,options={})=>handler(new Request(base+path,options),{});
assert.equal((await (await call('manifest.json')).json()).build,'26.3-beta.3');
const file=`linux-x86_64-${sha}.zip`;
let response=await call(file);
assert.deepEqual(Buffer.from(await response.arrayBuffer()),bytes);
response=await call(file,{headers:{Range:'bytes=1048570-'}});
assert.equal(response.status,206);
assert.equal(response.headers.get('Content-Range'),`bytes 1048570-${bytes.length-1}/${bytes.length}`);
assert.deepEqual(Buffer.from(await response.arrayBuffer()),bytes.subarray(1048570));
assert.equal((await call(file,{method:'HEAD'})).body,null);
assert.equal((await call(file,{headers:{Range:'bytes=999999999-'}})).status,416);
assert.equal((await call(file,{headers:{Range:'bytes=0-1,4-5'}})).status,416);
assert.equal((await call(file+'?url=secret')).status,404);
assert.equal((await call('manifest.json',{method:'POST'})).status,405);
const corrupt=createRustHandler({query:async sql=>sql.includes('FROM cubeon_rust_artifacts')?
  [{byte_size:10,chunk_size:1048576}]:[{payload:'bad',chunk_sha256:sha}]});
await assert.rejects(async()=> (await corrupt(new Request(base+file),{})).arrayBuffer());
console.log('Rust delivery: chunk hashes, complete downloads, resumed ranges, HEAD and invalid requests passed.');
