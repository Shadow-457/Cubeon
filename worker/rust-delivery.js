// Rust archives live in Neon in bounded chunks; no database credentials leave the Worker.
import neon from '../web/server/neon.js';
import {createHash} from 'node:crypto';

const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const BUILD = /^26\.3-beta\.\d+$/;
const SHA = /^[a-f0-9]{64}$/;
export function createRustHandler({query: suppliedQuery} = {}) {
  let query;
  return async (request, env) => {
    const url = new URL(request.url);
    const fail = (status, error) => Response.json({error}, {status,
      headers: {'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
    if (!['GET','HEAD'].includes(request.method)) return fail(405,'method_not_allowed');
    const match = /^\/rust\/([^/]+)\/(manifest\.json|(?:(linux-x86_64|windows-x86_64|source)-([a-f0-9]{64})\.(zip|tar\.gz)))$/.exec(url.pathname);
    if (!match || !BUILD.test(match[1]) || url.search) return fail(404,'unknown_rust_release');
    if (env.RATE_LIMITER && !(await env.RATE_LIMITER.limit({key:'rust:'+digest(request.headers.get('CF-Connecting-IP') || 'unknown')})).success)
      return fail(429,'rate_limited');
    try {
      query ||= suppliedQuery || neon.createQuery({connection:env.NEON_DATABASE_URL,timeout:30000,
        fetcher:(url, options) => globalThis.fetch(url,{...options,redirect:'manual'})});
      const [build, file, platform, sha, extension] = match.slice(1);
      if (file === 'manifest.json') {
        const [row] = await query('SELECT manifest FROM cubeon_rust_releases WHERE build=$1 AND published',[build],100000);
        if (!row) return fail(404,'rust_unavailable');
        const value = typeof row.manifest === 'string' ? JSON.parse(row.manifest) : row.manifest;
        return new Response(request.method === 'HEAD' ? null : JSON.stringify(value),{headers:{
          'Content-Type':'application/json','Cache-Control':'public, max-age=60','X-Content-Type-Options':'nosniff'}});
      }
      if (!SHA.test(sha) || extension !== (platform === 'source' ? 'tar.gz' : 'zip')) return fail(404,'unknown_artifact');
      const [row] = await query(`SELECT filename,byte_size,chunk_size FROM cubeon_rust_artifacts
        WHERE build=$1 AND platform=$2 AND sha256=$3 AND published`,[build,platform,sha],10000);
      if (!row) return fail(404,'artifact_unavailable');
      const size=Number(row.byte_size), chunkSize=Number(row.chunk_size);
      if (!Number.isSafeInteger(size) || size <= 0 || size > 1073741824 || chunkSize !== 1048576) throw Error('invalid_artifact');
      let start=0,end=size-1,status=200;
      const range=request.headers.get('Range');
      if (range) {
        const parsed=/^bytes=(\d+)-(\d*)$/.exec(range);
        if (!parsed) return new Response(null,{status:416,headers:{'Content-Range':`bytes */${size}`}});
        start=Number(parsed[1]);end=parsed[2] ? Math.min(Number(parsed[2]),size-1) : size-1;
        if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start>end || start>=size)
          return new Response(null,{status:416,headers:{'Content-Range':`bytes */${size}`}});
        status=206;
      }
      const headers={'Content-Type':platform==='source'?'application/gzip':'application/zip',
        'Content-Length':String(end-start+1),'Accept-Ranges':'bytes','ETag':`"${sha}"`,
        'Cache-Control':'public, max-age=31536000, immutable','X-Content-Type-Options':'nosniff'};
      if(status===206)headers['Content-Range']=`bytes ${start}-${end}/${size}`;
      if(request.method==='HEAD')return new Response(null,{status,headers});
      let index=Math.floor(start/chunkSize);
      const stream=new ReadableStream({async pull(controller) {
        try {
          const last=Math.min(index+3,Math.floor(end/chunkSize));
          const chunks=await query(`SELECT chunk_index,chunk_sha256,encode(file_bytes,'base64') AS payload
            FROM cubeon_rust_chunks WHERE build=$1 AND platform=$2 AND sha256=$3
            AND chunk_index BETWEEN $4 AND $5 ORDER BY chunk_index`,
            // PostgreSQL's base64 encoder inserts line breaks. JSON escapes
            // those too, so four chunks need more than raw base64's size.
            [build,platform,sha,index,last],6000000);
          if(chunks.length!==last-index+1)throw Error('missing_chunk');
          for(const chunk of chunks){
            if(Number(chunk.chunk_index)!==index)throw Error('invalid_chunk_order');
            const bytes=Buffer.from(chunk.payload,'base64');
            const offset=index*chunkSize;
            if(bytes.length!==Math.min(chunkSize,size-offset) || digest(bytes)!==chunk.chunk_sha256)throw Error('invalid_chunk');
            controller.enqueue(bytes.subarray(Math.max(start-offset,0),Math.min(end-offset+1,bytes.length)));
            index++;
          }
          if(index*chunkSize>end)controller.close();
        }catch {controller.error(new Error('rust_download_interrupted'));}
      }});
      return new Response(stream,{status,headers});
    }catch {return fail(503,'rust_service_unavailable');}
  };
}
