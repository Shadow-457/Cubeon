// Public read-only delivery. Neon credentials remain in the Worker secret.
import neon from '../web/server/neon.js';
import {createHash} from 'node:crypto';
import {createRustHandler} from './rust-delivery.js';

const MAX_BYTES = 16 * 1024 * 1024;
const SHA = /^[a-f0-9]{64}$/;
const VERSION = /^(?:1\.(?:20|21)(?:\.\d+)?|26\.[1-4](?:\.\d+)?)$/;
const META = `SELECT minecraft, version, filename, sha256, byte_size, full_client
  FROM cubeon_client_releases WHERE minecraft = $1 AND loader = $2 AND published
  ORDER BY updated_at DESC LIMIT 1`;
const FILE = `SELECT filename, sha256, byte_size, encode(file_bytes, 'base64') AS payload
  FROM cubeon_client_releases WHERE minecraft = $1 AND loader = $2 AND sha256 = $3 AND published`;

export function createHandler({query: suppliedQuery, now = Date.now} = {}) {
  const visitors = new Map();
  let query;
  const rust = createRustHandler({query:suppliedQuery});
  return async (request, env) => {
    const url = new URL(request.url);
    if (url.pathname.startsWith('/rust/')) return rust(request,env);
    const match = /^\/(fabric|fabric-compat|quilt|forge)\/([^/]+)$/.exec(url.pathname);
    const fail = (status, error) => Response.json({error}, {status,
      headers: {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}});
    if (!['GET', 'HEAD'].includes(request.method)) return fail(405, 'method_not_allowed');
    if (!match) return fail(404, 'unknown_version');
    const [, loader, minecraft] = match;
    if (loader === 'forge' ? minecraft !== '1.8.9' : !VERSION.test(minecraft))
      return fail(404, 'unknown_version');
    const sha = url.searchParams.get('sha256');
    if ([...url.searchParams.keys()].some(key => key !== 'sha256') ||
        url.searchParams.getAll('sha256').length > 1 || (sha !== null && !SHA.test(sha)))
      return fail(400, 'invalid_query');
    const time = now(), ip = request.headers.get('CF-Connecting-IP') || 'unknown';
    for (const [key, value] of visitors) if (time - value.start >= 60000) visitors.delete(key);
    const key = createHash('sha256').update(ip).digest('hex');
    const entry = visitors.get(key);
    if ((entry?.count || 0) >= 60 || (!entry && visitors.size >= 2000)) return fail(429, 'rate_limited');
    visitors.set(key, {start: entry?.start ?? time, count: (entry?.count || 0) + 1});
    if (env.RATE_LIMITER && !(await env.RATE_LIMITER.limit({key})).success) return fail(429, 'rate_limited');
    try {
      query ||= suppliedQuery || neon.createQuery({connection: env.NEON_DATABASE_URL, timeout: 30000,
        fetcher: (url, options) => globalThis.fetch(url, {...options, redirect: 'manual'})});
      const [row] = await query(sha ? FILE : META, sha ? [minecraft, loader, sha] : [minecraft, loader], sha ? 24000000 : 10000);
      if (!row) return fail(404, 'client_unavailable');
      const size = Number(row.byte_size);
      if (!SHA.test(row.sha256) || !Number.isInteger(size) || size <= 0 || size > MAX_BYTES ||
          !/^cubeon-client-[A-Za-z0-9.+-]+\.jar$/.test(row.filename)) throw new Error('invalid_release');
      if (!sha) return Response.json({schema: 1, loader, minecraft: row.minecraft, version: row.version,
        filename: row.filename, sha256: row.sha256, byte_size: size, full_client: row.full_client === true || row.full_client === 't'},
        {headers: {'Cache-Control': 'public, max-age=60', 'X-Content-Type-Options': 'nosniff'}});
      const bytes = Buffer.from(row.payload, 'base64');
      if (bytes.length !== size || createHash('sha256').update(bytes).digest('hex') !== sha) throw new Error('invalid_file');
      return new Response(request.method === 'HEAD' ? null : bytes, {headers: {
        'Content-Type': 'application/java-archive', 'Content-Length': String(size),
        'Content-Disposition': `attachment; filename="${row.filename}"`,
        'Cache-Control': 'public, max-age=31536000, immutable', 'ETag': `"${sha}"`,
        'X-Content-Type-Options': 'nosniff'}});
    } catch {
      return fail(503, 'client_service_unavailable');
    }
  };
}

export default {fetch: createHandler()};
