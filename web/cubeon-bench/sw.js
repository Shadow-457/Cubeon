/* Bump the version whenever a shipped application asset changes. */
'use strict';
var VERSION = 'cubeon-bench-v2-20261210-26';
var DEVELOPMENT = ['localhost','127.0.0.1','[::1]'].includes(self.location.hostname);
var ROOT = new URL('./', self.location.href);
function cleanResponse(response) {
  if (!response || !response.redirected) return response;
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers: new Headers(response.headers)
  });
}
var SHELL = ['index.html', 'workspace.html', 'entry.js', 'workbench.css', 'app.css', 'studio.css', 'fonts/Inter.ttf', 'minecraft-textures.js', 'textures-manifest.js', 'textures-local.js',
  'local-store.js', 'texture-codec.js', 'texture-animation.js', 'archive.js', 'vendor/fflate.js', 'resource-packs.js',
  'motion.js', 'minecraft-preview.js', 'color-chooser.js', 'animation-controls.js', 'image-import.js', 'image-import.css', 'glow-brush.js',
  'vector-paths.js', 'vector-tools.js', 'vector-view.js', 'relief-contours.js', 'sky.js', 'editor.js', 'ui-dialog.js',
  'workspace.js', 'editor-layout.js', 'app-shell.js', 'manifest.webmanifest', 'icons/bench-logo.png', 'icons/bench-32.png', 'icons/bench-192.png', 'icons/bench-512.png', 'icons/bench-maskable-512.png',
  'landing.html', 'landing.css', 'landing.js', 'vendor/three.module.min.js', 'landing-assets/editor-draw.webp', 'landing-assets/editor-animate.webp', 'landing-assets/editor-preview.webp',
  'textures/block/oak_planks.png', 'textures/block/moss_block.png', 'textures/block/stone.png', 'textures/block/bricks.png', 'textures/entity/player/wide/steve.png',
  'landing-assets/editor-draw-dark.webp', 'landing-assets/editor-animate-dark.webp', 'landing-assets/editor-preview-dark.webp'];
self.addEventListener('install', function (event) {
  // An update waits until the user saves and chooses to reload.
  event.waitUntil(caches.open(VERSION).then(function (cache) {
    return Promise.all(SHELL.map(function (path) {
      var req = new Request(new URL(path, ROOT), {cache: 'reload'});
      return fetch(req).then(function (res) {
        if (!res.ok) throw new Error('Failed to cache ' + path + ': ' + res.status);
        return cache.put(req, cleanResponse(res));
      });
    })).then(function(){if(DEVELOPMENT)return self.skipWaiting();});
  }));
});
self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    var names = await caches.keys();
    await Promise.all(names.filter(function (name) { return name.startsWith('cubeon-bench-') && name !== VERSION; }).map(function (name) { return caches.delete(name); }));
    await self.clients.claim();
  })());
});
self.addEventListener('message', function (event) { if (event.data && event.data.type === 'ACTIVATE_UPDATE') self.skipWaiting(); });
function navigationPage(url) {
  var path = url.pathname, root = ROOT.pathname;
  if (path === root || path === root.slice(0, -1)) return 'index.html';
  if (!path.startsWith(root)) return null;
  var name = path.slice(root.length).replace(/\/$/, '').replace(/\.html$/, '');
  return ['index', 'landing', 'workspace'].includes(name) ? name + '.html' : null;
}
self.addEventListener('fetch', function (event) {
  var request = event.request, url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== ROOT.origin || !(url.pathname.startsWith(ROOT.pathname) || url.pathname === ROOT.pathname.slice(0, -1))) return;
  var page = request.mode === 'navigate' ? navigationPage(url) : null;
  if (request.mode === 'navigate') {
    if (!page) return;
    // Keep old bookmarks and installed start URLs clean, including offline.
    var canonical = page === 'index.html' ? ROOT.pathname : new URL(page.slice(0, -5), ROOT).pathname;
    if (url.pathname !== canonical && url.pathname.startsWith(ROOT.pathname)) {
      url.pathname = canonical;
      event.respondWith(Response.redirect(url.href, 308));
      return;
    }
  }
  if(DEVELOPMENT){
    event.respondWith((async function(){
      var cache=await caches.open(VERSION),key=page?new URL(page,ROOT):request;
      try{var response=await fetch(new Request(request,{cache:'no-store'}));if(response.ok&&(!url.pathname.includes('/textures/')||url.pathname.endsWith('textures-local.js')))await cache.put(key,response.clone());return response;}
      catch(_){return await cache.match(key)||new Response('Offline asset unavailable',{status:503});}
    })());return;
  }
  if (request.mode === 'navigate') {
    // Installed and offline sessions use one consistent app version.
    event.respondWith(caches.open(VERSION).then(function (cache) { return cache.match(new URL(page, ROOT)); }).then(function (response) { return response ? cleanResponse(response) : fetch(request); })); return;
  }
  event.respondWith((async function () {
    var cache = await caches.open(VERSION), cached = await cache.match(request);
    if (cached) return cached;
    try {
      var response = await fetch(request);
      // Vanilla PNGs are served online; the bundled library supplies them offline.
      return response;
    } catch (_) { return new Response('Offline asset unavailable', {status: 503, headers: {'Content-Type': 'text/plain'}}); }
  })());
});
