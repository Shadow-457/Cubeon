#!/usr/bin/env python3
"""Serve only Cubeon Bench, at its production subpath, without dependencies."""
import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BASE = '/cubeon-bench/'


class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        path = unquote(urlsplit(path).path)
        relative = path.removeprefix(BASE).lstrip('/')
        if relative in ('landing', 'workspace'):
            relative += '.html'
        candidate = (ROOT / relative).resolve()
        return str(candidate if candidate.is_relative_to(ROOT) else ROOT / '__invalid_path__')

    def send_head(self):
        url = urlsplit(self.path)
        path = url.path
        if path in ('/', BASE[:-1]):
            status, target = 302, BASE
        elif path.startswith(BASE):
            status, target = 308, path
            name = path.removeprefix(BASE).removesuffix('/').removesuffix('.html')
            if name == 'index':
                target = BASE
            elif name in ('landing', 'workspace'):
                target = BASE + name
        else:
            self.send_error(404)
            return None
        if target == path:
            return super().send_head()
        self.send_response(status)
        self.send_header('Location', f'{target}?{url.query}' if url.query else target)
        self.end_headers()
        return None

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--host', default='127.0.0.1')
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        print(f'Cubeon Bench: http://{args.host}:{server.server_port}{BASE}', flush=True)
        print('Keep using this address to reopen your saved projects. Ctrl+C stops the server.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
