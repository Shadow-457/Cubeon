"""Public Neon-backed cape downloads through Cubeon's server API.

The launcher has no Neon credential. Downloads use the existing cape importer;
selection remains explicit in the Cape library. No startup polling or fetching.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import urlencode, urlsplit

from PIL import Image

from . import capes, net, cosmetic_packages, local_cache
from .cosmetic_retirement import STORE_IDS
from .paths import user_agent

DEFAULT_API = "https://www.ylet.online/api/cosmetics"
PAGE_SIZE = 12
CATALOG_BYTES = 450000
BUNDLED_CATALOG_BYTES = 4 * 1024 * 1024
BUNDLED_CATALOG_PATH = Path(__file__).resolve().parent.parent / "assets/cosmetics/store-catalog.json"
CATALOG_AGE = 24 * 60 * 60
_CACHE_NS = "cosmetics_catalog_v3"
_INDEX_NS = "cosmetics_search_v2"
_INDEX_LOCK = threading.Lock()
MAX_FILE_BYTES = 2 * 1024 * 1024
_IMPORT_LOCK = threading.Lock()
_ID = re.compile(r"[a-z][a-z0-9_-]{2,63}")
_SHA = re.compile(r"[a-f0-9]{64}")


def api_url():
    url = os.environ.get("CUBEON_COSMETICS_API", DEFAULT_API).rstrip("/")
    parsed = urlsplit(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (parsed.scheme != "https" and not (local and parsed.scheme == "http")) or (
            not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("The cosmetics store address is invalid.")
    return url


def _bytes(url, limit):
    # Reuse the launcher's pooled transport and global download gate. Restrict
    # redirects to the same API origin; catalog data never supplies file URLs.
    parsed = urlsplit(url)
    def trusted(candidate):
        other = urlsplit(candidate)
        return (other.scheme, other.netloc, other.path) == (parsed.scheme, parsed.netloc, parsed.path)
    with net.DOWNLOAD_GATE:
        with net.get_with_retry(url, headers={"User-Agent": user_agent("cosmetics store")},
                                timeout=15, attempts=1, url_validator=trusted) as response:
            size = response.headers.get("Content-Length")
            if size and (not size.isdigit() or int(size) > limit):
                raise ValueError("The store returned an oversized download.")
            parts, total = [], 0
            for chunk in response.iter_content(65536):
                total += len(chunk)
                if total > limit:
                    raise ValueError("The store returned an oversized download.")
                parts.append(chunk)
            return b"".join(parts)


def _entry(raw):
    if not isinstance(raw, dict):
        raise ValueError("The store returned an invalid cosmetic.")
    item = dict(raw)
    if (not isinstance(item.get("id"), str) or not _ID.fullmatch(item["id"]) or
            item.get("kind") not in ("cape", *cosmetic_packages.KIND_SLOTS) or not isinstance(item.get("sha256"), str) or
            not _SHA.fullmatch(item["sha256"]) or
            item.get("mime_type") not in (("image/png", "image/gif") if item.get("kind") == "cape" else (cosmetic_packages.MIME,)) or
            type(item.get("byte_size")) is not int or not 0 < item["byte_size"] <= MAX_FILE_BYTES or
            not isinstance(item.get("name"), str) or not 0 < len(item["name"].strip()) <= 80 or
            not isinstance(item.get("description"), str) or len(item["description"]) > 400):
        raise ValueError("The store returned an invalid cosmetic.")
    _preview_bytes(item.get("preview_png"))
    return item


def _preview_bytes(preview):
    if (not isinstance(preview, str)
            or not 0 < len(preview) <= cosmetic_packages.MAX_THUMBNAIL_BYTES * 4 // 3):
        raise ValueError("The cape preview is invalid.")
    try:
        decoded = base64.b64decode(preview, validate=True)
        with Image.open(io.BytesIO(decoded)) as image:
            if image.format != "PNG" or image.size != (80, 128):
                raise ValueError("The cape preview is invalid.")
            image.verify()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("The cape preview is invalid.") from error
    return decoded


def _offset(offset):
    if type(offset) is not int or not 0 <= offset <= 10000:
        raise ValueError("The store page is invalid.")


def _page(data, offset):
    if (not isinstance(data, dict) or data.get("schema") != 1 or
            data.get("offset") != offset or data.get("page_size") != PAGE_SIZE or
            type(data.get("has_more")) is not bool or not isinstance(data.get("items"), list) or
            len(data["items"]) > PAGE_SIZE):
        raise ValueError("The store returned an invalid catalog.")
    entries = [_entry(item) for item in data["items"]]
    if len({item["id"] for item in entries}) != len(entries):
        raise ValueError("The store returned duplicate cosmetics.")
    # Explicit retirement applies to stale snapshots and still-cached API pages.
    return {**data, "items": [item for item in entries if item["id"] not in STORE_IDS]}


def _bundled_pages():
    with BUNDLED_CATALOG_PATH.open("rb") as source:
        raw = source.read(BUNDLED_CATALOG_BYTES + 1)
    if len(raw) > BUNDLED_CATALOG_BYTES:
        raise ValueError("The bundled catalogue is too large.")
    return json.loads(raw)


def cached_page(offset=0, *, max_age=CATALOG_AGE, bundled=True):
    """Validated saved cards for immediate paint; never starts a network job."""
    _offset(offset)
    endpoint = api_url()
    try:
        data = local_cache.get(_CACHE_NS, [endpoint, offset], max_age,
                               max_bytes=CATALOG_BYTES + 1000)
        if data is not None and len(json.dumps(data)) <= CATALOG_BYTES:
            return _page(data, offset)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass
    if bundled and endpoint == DEFAULT_API:
        try:
            # The bundled file contains many pages; retain the smaller limit
            # for each selected page and every network/cache response.
            page = _bundled_pages()[str(offset)]
            if len(json.dumps(page)) > CATALOG_BYTES:
                return None
            return _page(page, offset)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass
    return None


def cached_model_previews(revisions):
    """Recover exact-revision art for existing downloads from local Store listings."""
    missing = {(item_id, digest) for item_id, digest in revisions
               if isinstance(item_id, str) and isinstance(digest, str)}
    found = {}

    def collect(page):
        entries = page.get("items") if isinstance(page, dict) else None
        if not isinstance(entries, list):
            return
        for item in entries:
            if not isinstance(item, dict):
                continue
            item_id, digest = item.get("id"), item.get("sha256")
            if isinstance(item_id, str) and isinstance(digest, str) and (item_id, digest) in missing:
                try:
                    found[item_id, digest] = _preview_bytes(item.get("preview_png"))
                except ValueError:
                    continue
                missing.remove((item_id, digest))

    if missing:
        try:
            endpoint = api_url()
        except ValueError:
            return found
        # An old listing's art still matches its immutable downloaded revision.
        collect(local_cache.get(_INDEX_NS, [endpoint], 0, max_bytes=BUNDLED_CATALOG_BYTES + 1000))
        for offset in range(0, 1024, PAGE_SIZE):
            if not missing:
                break
            collect(local_cache.get(_CACHE_NS, [endpoint, offset], 0, max_bytes=CATALOG_BYTES + 1000))
        if missing and endpoint == DEFAULT_API:
            try:
                pages = _bundled_pages()
                for page in pages.values():
                    collect(page)
                    if not missing:
                        break
            except (OSError, ValueError, AttributeError, RecursionError):
                pass
    return found


def fetch_page(offset=0):
    """Always refresh from the API; persist only a fully validated response."""
    _offset(offset)
    endpoint = api_url()
    data = _page(json.loads(_bytes(endpoint + "?" + urlencode(
        {"offset": offset, "kind": "all", "models": 3}), CATALOG_BYTES)), offset)
    local_cache.set(_CACHE_NS, [endpoint, offset], data)
    return data


def _catalog(data):
    if (not isinstance(data, dict) or data.get("schema") != 1 or
            data.get("complete") is not True or not isinstance(data.get("items"), list) or
            len(data["items"]) > 1024 or len(json.dumps(data)) > BUNDLED_CATALOG_BYTES):
        raise ValueError("The store returned an invalid search catalog.")
    entries = [_entry(item) for item in data["items"]]
    if len({item["id"] for item in entries}) != len(entries):
        raise ValueError("The store returned duplicate cosmetics.")
    return {**data, "items": [item for item in entries if item["id"] not in STORE_IDS]}


def cached_catalog(*, max_age=CATALOG_AGE, bundled=True):
    """Read the searchable collection on a worker, without network requests."""
    try:
        data = local_cache.get(_INDEX_NS, [api_url()], max_age,
                               max_bytes=BUNDLED_CATALOG_BYTES + 1000)
        if data is not None:
            return _catalog(data)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass
    if not bundled:
        return None
    entries = {}
    for offset in range(0, 1024, PAGE_SIZE):
        page = cached_page(offset, max_age=max_age)
        if page is None:
            break
        updated = {**entries, **{item["id"]: item for item in page["items"]}}
        if len(updated) > 1024 or len(json.dumps(list(updated.values()))) > BUNDLED_CATALOG_BYTES:
            break
        entries = updated
        if not page["has_more"]:
            return {"schema": 1, "complete": True, "items": list(entries.values())}
    return {"schema": 1, "complete": False, "items": list(entries.values())} if entries else None


def fetch_catalog(*, force=False):
    """Collect existing paged API responses; coalesce concurrent search workers."""
    with _INDEX_LOCK:
        if not force:
            fresh = cached_catalog(max_age=60, bundled=False)
            if fresh is not None:
                return fresh
        entries = {}
        for offset in range(0, 1024, PAGE_SIZE):
            page = None if force else cached_page(offset, max_age=60, bundled=False)
            if page is None:
                page = fetch_page(offset)
            entries.update((item["id"], item) for item in page["items"])
            if len(entries) > 1024 or len(json.dumps(list(entries.values()))) > BUNDLED_CATALOG_BYTES:
                raise ValueError("The searchable cosmetics collection is too large.")
            if not page["has_more"]:
                data = {"schema": 1, "complete": True, "items": list(entries.values())}
                local_cache.set(_INDEX_NS, [api_url()], data)
                return data
        raise ValueError("The searchable cosmetics collection has too many pages.")


def search_page(catalog, query, offset=0):
    """Filter the full collection, then paginate matches for the retained cards."""
    _offset(offset)
    terms = str(query).casefold().split()
    kinds = {"cape": "capes", "pet": "pets", "wing": "wings", "head": "headwear", "feet": "footwear", "aura": "auras"}
    matches = [item for item in catalog["items"] if all(term in
        " ".join((item["id"], item["name"], item["description"], item["kind"], kinds[item["kind"]])).casefold()
        for term in terms)]
    return {"schema": 1, "offset": offset, "page_size": PAGE_SIZE,
            "items": matches[offset:offset + PAGE_SIZE], "has_more": offset + PAGE_SIZE < len(matches),
            "total": len(matches), "complete": catalog["complete"]}


def has_installed(item):
    if item.get("kind") in cosmetic_packages.KIND_SLOTS:
        return cosmetic_packages.has_installed(item)
    return bool(installed(item))


def installed(item):
    """Find a previously imported revision; deletion permits downloading again."""
    if item.get("kind") in cosmetic_packages.KIND_SLOTS:
        return cosmetic_packages.installed(item)
    for entry in capes.list_custom_capes():
        if (isinstance(entry, dict) and isinstance(entry.get("filename"), str) and
                re.fullmatch(r"[A-Za-z0-9_-]+\.png", entry["filename"]) and
                entry.get("store_id") == item["id"] and entry.get("store_sha256") == item["sha256"] and
                Path(capes.get_custom_cape_path(entry["filename"])).is_file()):
            return entry
    return None


def download(item):
    item = _entry(item)
    if item["id"] in STORE_IDS:
        raise ValueError("This cosmetic has been removed from the collection.")
    existing = installed(item)
    if existing:
        return existing
    url = api_url() + "?" + urlencode({"id": item["id"], "sha256": item["sha256"]})
    payload = _bytes(url, MAX_FILE_BYTES)
    if len(payload) != item["byte_size"] or hashlib.sha256(payload).hexdigest() != item["sha256"]:
        raise ValueError("The cosmetic download was incomplete or changed. Refresh the store and try again.")
    if item["kind"] != "cape":
        return cosmetic_packages.install(payload, item, thumbnail=base64.b64decode(item["preview_png"]))
    magic = payload.startswith(b"\x89PNG\r\n\x1a\n") if item["mime_type"] == "image/png" else payload[:6] in (b"GIF87a", b"GIF89a")
    if not magic:
        raise ValueError("The downloaded file is not a cape image.")
    suffix = ".gif" if item["mime_type"] == "image/gif" else ".png"
    with tempfile.TemporaryDirectory(prefix="cubeon-store-") as temporary:
        source = Path(temporary) / ("cape" + suffix)
        source.write_bytes(payload)
        # Concurrent downloads of one revision import only once. The cape
        # importer owns atomic metadata/files and preserves GIF animation.
        with _IMPORT_LOCK:
            existing = installed(item)
            if existing:
                return existing
            return capes.add_custom_cape(str(source), item["name"], store_id=item["id"],
                                         store_sha256=item["sha256"])
