"""
Resilient network download primitives - retry, resume, backoff, and a
concurrency cap - in one place.

Why this exists: the original download sites (Paper jar, mod jars, pack
files) each did their own bare requests.get() with a single attempt. One
dropped Wi-Fi packet mid-download meant a cryptic failure and a corrupted
half-file. Every download in Cubeon now goes through here so that:

  - transient failures are retried with exponential backoff (3 attempts),
    honoring a server-sent Retry-After when present;
  - large downloads RESUME from where they died (HTTP Range) instead of
    starting a 500 MB Paper jar over from byte zero;
  - a global semaphore caps how many downloads run at once, so a modpack
    with 300 files can't open 300 simultaneous connections;
  - one pooled Session is reused for every request, so a pack's many files
    off the same CDN don't pay a fresh TCP+TLS handshake apiece;
  - API/metadata calls use get_json(), which gets the same retry treatment
    as a file transfer (a single blip must not read as "no matching file");
  - the destination is only ever replaced by a COMPLETE, verified file
    (hash when the caller has one, magic bytes otherwise).
"""
import hashlib
import logging
import os
import threading
import time

# Lazy: `requests` costs ~97ms to import and every module that pulls it in
# eagerly puts that on the startup path, even for a session that never
# touches the network. Call sites are unchanged - see cubeon/lazy.py.
from .lazy import LazyModule
requests = LazyModule("requests")

from .status_text import human  # strips "<... at 0x...>" out of error text

log = logging.getLogger(__name__)

# A modpack install fans out into many single-file downloads; without a cap
# that's hundreds of concurrent sockets and the user's router (and Modrinth's
# CDN rate limiter) both hate it. 4 in flight keeps packs fast and polite.
MAX_CONCURRENT_DOWNLOADS = 4
DOWNLOAD_GATE = threading.BoundedSemaphore(MAX_CONCURRENT_DOWNLOADS)

DEFAULT_ATTEMPTS = 3
BACKOFF_BASE = 1.5  # seconds; doubled each retry: 1.5s, 3s, 6s...

# One process-wide connection pool. requests.get() builds a brand-new
# Session (and therefore a new TCP connection + TLS handshake) on every
# call; a modpack install streams dozens-to-hundreds of jars off the same
# CDN host, so reusing the pool removes a handshake per file. Built lazily so
# importing cubeon.net never drags `requests` in before it's actually needed.
_SESSION = None
_SESSION_LOCK = threading.Lock()


def retry_after_seconds(value, *, now=None) -> float:
    """A service's Retry-After delay, including HTTP dates; invalid values are zero."""
    import math
    from email.utils import parsedate_to_datetime
    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(value).timestamp() - (time.time() if now is None else now)
        except (TypeError, ValueError, OverflowError, AttributeError):
            return 0.0
    return max(0.0, delay) if math.isfinite(delay) else 0.0


def _session():
    global _SESSION
    if _SESSION is None:
        with _SESSION_LOCK:
            if _SESSION is None:
                s = requests.Session()
                adapter = requests.adapters.HTTPAdapter(
                    pool_connections=MAX_CONCURRENT_DOWNLOADS * 2,
                    # Metadata and artwork also share this pool, in addition
                    # to the four gated downloads. Retain their connections
                    # instead of discarding them during a Mods-tab refresh.
                    pool_maxsize=32,
                    max_retries=0,  # retry policy lives in get_with_retry()
                )
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                _SESSION = s
    return _SESSION


def _do_get(url: str, **kwargs):
    """The single GET transport seam in this module. Production uses the
    pooled Session above; tests replace this function to stay hermetic."""
    return _session().get(url, **kwargs)


class DownloadError(RuntimeError):
    """Every retry failed, or the response was unusable. Human-readable."""


class DownloadCancelled(RuntimeError):
    """An explicit cancellation, never a retryable network failure."""


def check_cancelled(event):
    if event is not None and event.is_set():
        raise DownloadCancelled("Installation cancelled. Completed files are kept.")


def _retry_pause(delay, cancel_check):
    if cancel_check is None:
        time.sleep(delay)
        return
    deadline = time.monotonic() + delay
    while True:
        cancel_check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(.1, remaining))


class HTTPStatusError(DownloadError):
    """The server answered with a status we don't retry (4xx, minus 429).

    Deliberately distinct from the "never reached the server" case: a 404 is
    an ANSWER, and the status travels with the error so callers can say
    something true about it ("Paper has no build for 1.21.11") instead of
    reporting a network problem that never happened."""

    def __init__(self, message: str, status_code: int, url: str = ""):
        super().__init__(message)
        self.status_code = int(status_code)
        self.url = url


def get_with_retry(url: str, *, headers: dict | None = None,
                   params: dict | None = None, timeout: int = 30,
                   attempts: int = DEFAULT_ATTEMPTS, url_validator=None,
                   cancel_check=None) -> requests.Response:
    """GET with exponential backoff on transient failures. The response is
    returned fully-connected (stream=True) and the caller must close it.

    Only network-level flakiness and 5xx/429 are retried - a 404 will never
    succeed by waiting, so it fails through immediately as an
    HTTPStatusError that carries the status code (still a DownloadError, so
    callers that already catch that keep working)."""
    last_err: Exception | None = None
    for attempt in range(attempts):
        if cancel_check is not None:
            cancel_check()
        try:
            if url_validator is None:
                resp = _do_get(url, headers=headers, params=params, stream=True,
                               timeout=timeout)
            else:
                from urllib.parse import urljoin
                current = url
                for hop in range(6):
                    if cancel_check is not None:
                        cancel_check()
                    if not url_validator(current):
                        raise DownloadError('The download redirects to an untrusted host.')
                    resp = _do_get(current, headers=headers, params=params if hop == 0 else None,
                                   stream=True, timeout=timeout, allow_redirects=False)
                    if resp.status_code not in (301, 302, 303, 307, 308):
                        break
                    location = resp.headers.get('Location')
                    resp.close()
                    if not location or hop == 5:
                        raise DownloadError('The download redirect is incomplete or loops.')
                    current = urljoin(current, location)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                retry_after = resp.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else BACKOFF_BASE * (2 ** attempt)
                except ValueError:
                    delay = BACKOFF_BASE * (2 ** attempt)
                resp.close()
                log.info("download %s: HTTP %s, retrying in %.1fs",
                         url, resp.status_code, delay)
                _retry_pause(delay, cancel_check)
                continue
            if 400 <= resp.status_code < 500 and resp.status_code != 429:
                # Permanent: the server has answered, and waiting cannot turn
                # a 404 into a 200. Retrying it anyway cost the user three
                # backoffs (1.5s + 3s) and then reported "couldn't reach" -
                # which is not what happened. The server said no, clearly.
                try:
                    resp.close()
                except Exception:  # a close() failure must not mask the answer
                    pass
                reason = getattr(resp, "reason", "") or ""
                detail = f"HTTP {resp.status_code}" + (f" {reason}" if reason else "")
                raise HTTPStatusError(human(f"{detail} for {url}"),
                                      resp.status_code, url)
            resp.raise_for_status()
            return resp
        except requests.RequestException as ex:
            last_err = ex
            if attempt < attempts - 1:
                delay = BACKOFF_BASE * (2 ** attempt)
                log.info("download %s: %s, retrying in %.1fs",
                         url, ex.__class__.__name__, delay)
                _retry_pause(delay, cancel_check)
    raise DownloadError(human(
        f"Couldn't reach {url} after {attempts} tries: {last_err}"))


def get_json(url: str, *, headers: dict | None = None, params: dict | None = None,
             timeout: int = 30, attempts: int = DEFAULT_ATTEMPTS, cancel_check=None,
             url_validator=None):
    """GET url and decode a JSON body with the same retry/backoff as a file
    download. Every search / version-lookup call goes through here so one
    dropped packet on a flaky link retries instead of surfacing to the user
    as a dead "network error" the moment they click Install."""
    resp = get_with_retry(url, headers=headers, params=params,
                          timeout=timeout, attempts=attempts,
                          **({"url_validator": url_validator} if url_validator is not None else {}),
                          **({"cancel_check": cancel_check} if cancel_check is not None else {}))
    try:
        if cancel_check is not None:
            cancel_check()
        data = resp.json()
        if cancel_check is not None:
            cancel_check()
        return data
    finally:
        resp.close()


def stream_to_file(resp: requests.Response, dest_path: str, *,
                   progress_cb=None, hasher=None, resume_from: int = 0,
                   deadline: float | None = None, cancel_check=None) -> int:
    """Write a streaming response body to dest_path (append mode when
    resuming). Returns bytes written this call. A dropped connection
    mid-body raises requests.RequestException, which callers treat as
    retryable.

    progress_cb is THROTTLED here (>= 33ms or >= 1% of total, whichever is
    rarer) because it fires per 64 KiB chunk: on a fast link that's hundreds
    of calls a second, and every call used to reach the UI as its own
    repaint. Callers that need the final byte count get one last callback
    before return, always."""
    mode = "ab" if resume_from else "wb"
    done = resume_from
    total = int(resp.headers.get("content-length", 0)) + resume_from
    last_cb = 0.0
    last_done = 0
    _now = time.monotonic

    def chunks():
        if deadline is None:
            stream = iter(resp.iter_content(chunk_size=1 << 16))
            while True:
                if cancel_check is not None:
                    cancel_check()
                try:
                    yield next(stream)
                except StopIteration:
                    return
        # iter_content/read tries to fill 64 KiB across many socket reads.
        # A trickling peer can keep that one iteration alive indefinitely.
        # read1 returns after a network read, so the deadline is checked even
        # when the peer sends too slowly to ever fill a regular chunk.
        while True:
            if cancel_check is not None:
                cancel_check()
            if _now() >= deadline:
                raise DownloadError("Download time limit reached; retry the download")
            from urllib3.exceptions import HTTPError
            try:
                block = resp.raw.read1(1 << 16, decode_content=True)
            except HTTPError as error:
                raise DownloadError(human(f"Couldn't read the download: {error}")) from error
            if _now() >= deadline:
                raise DownloadError("Download time limit reached; retry the download")
            if not block:
                return
            yield block

    with open(dest_path, mode) as fh:
        for chunk in chunks():
            if cancel_check is not None:
                cancel_check()
            if not chunk:
                continue
            fh.write(chunk)
            if hasher is not None:
                hasher.update(chunk)
            done += len(chunk)
            if progress_cb:
                # Emit if: time budget hit, or 1% of the file landed, or the
                # download finished. The 1% gate matters for big files (a 200
                # MB asset at full speed would otherwise paint ~3000 times).
                if (done - last_done >= total // 100
                        or _now() - last_cb >= 0.033
                        or done >= total):
                    last_cb = _now()
                    last_done = done
                    progress_cb(done, total)
    if progress_cb and done != last_done:
        progress_cb(done, total)  # exact final count, never swallowed
    return done - resume_from


def download_to(dest_path: str, url: str, *, headers: dict | None = None,
                timeout: int = 30, attempts: int = DEFAULT_ATTEMPTS,
                expected_hash: tuple[str, str] | None = None,
                expected_size: int | None = None,
                progress_cb=None, deadline: float | None = None, url_validator=None,
                cancel_check=None) -> int:
    """Download url -> dest_path with retry + Range resume, capped by the
    global download gate. Verifies expected_hash=(algo, hexdigest) when
    given. With a known size, retry a short stream even on clean EOF.
    A hash mismatch clears the partial file and raises (a resume
    that landed on wrong bytes must never be kept).

    Returns the final file size. dest_path itself is only replaced on
    success: the partial lives at dest_path + '.part' and is atomically
    moved into place, so a crash mid-download never leaves a 'complete'-
    looking file."""
    part_path = dest_path + ".part"
    last_err: Exception | None = None

    if cancel_check is not None:
        while True:
            cancel_check()
            if deadline is not None and time.monotonic() >= deadline:
                raise DownloadError("Download time limit reached while waiting; retry the download")
            if DOWNLOAD_GATE.acquire(timeout=.25):
                break
    elif deadline is None:
        DOWNLOAD_GATE.acquire()
    elif not DOWNLOAD_GATE.acquire(timeout=max(0, deadline - time.monotonic())):
        raise DownloadError("Download time limit reached while waiting; retry the download")
    try:
        for attempt in range(attempts):
            if cancel_check is not None:
                cancel_check()
            if deadline is not None and time.monotonic() >= deadline:
                raise DownloadError("Download time limit reached; retry the download")
            # Resume: if a partial file survived the last attempt, ask the
            # server for the remaining bytes. Servers that ignore Range send
            # a full 200 - we detect that and start over rather than append
            # a duplicate body.
            resume_from = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
            req_headers = dict(headers or {})
            hasher = hashlib.new(expected_hash[0]) if expected_hash else None
            if expected_hash and resume_from:
                # Hash the already-downloaded prefix now so the final check
                # covers the whole file, not just the resumed tail.
                try:
                    with open(part_path, "rb") as fh:
                        for block in iter(lambda: fh.read(1 << 20), b""):
                            hasher.update(block)
                except OSError:
                    resume_from = 0
            if resume_from:
                req_headers["Range"] = f"bytes={resume_from}-"
            try:
                get_args = dict(headers=req_headers, timeout=timeout,
                                attempts=max(1, attempts - attempt))
                if cancel_check is not None:
                    get_args['cancel_check'] = cancel_check
                if url_validator is not None:
                    get_args['url_validator'] = url_validator
                resp = get_with_retry(url, **get_args)
                try:
                    if resume_from and resp.status_code != 206:
                        resume_from = 0  # server ignored Range: full body coming
                        hasher = hashlib.new(expected_hash[0]) if expected_hash else None
                    if expected_hash and not hasher:
                        hasher = hashlib.new(expected_hash[0])
                    os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
                    stream_args = dict(progress_cb=progress_cb, hasher=hasher,
                                       resume_from=resume_from)
                    if deadline is not None:
                        stream_args["deadline"] = deadline
                    if cancel_check is not None:
                        stream_args["cancel_check"] = cancel_check
                    received = resume_from + stream_to_file(resp, part_path, **stream_args)
                finally:
                    resp.close()
                if expected_size is not None and received < expected_size:
                    # Streamed responses without Content-Length can end early
                    # without a transport error. Keep the prefix for Range.
                    raise requests.ConnectionError(f"Received {received} of {expected_size} bytes")
                if expected_size is not None and received > expected_size:
                    os.unlink(part_path)
                    raise DownloadError("The downloaded file exceeds the expected size.")
                if expected_hash and hasher.hexdigest().lower() != expected_hash[1].lower():
                    try:
                        os.unlink(part_path)
                    except OSError:
                        pass
                    raise DownloadError(
                        "The downloaded file didn't pass its integrity "
                        "check - it may have been corrupted in transit. "
                        "Try again.")
                if cancel_check is not None:
                    cancel_check()
                os.replace(part_path, dest_path)
                return os.path.getsize(dest_path)
            except DownloadError:
                raise  # checksums don't heal; retrying the same bytes is pointless
            except requests.RequestException as ex:
                last_err = ex
                log.info("download %s: attempt %d failed (%s)",
                         url, attempt + 1, ex.__class__.__name__)
                _retry_pause(BACKOFF_BASE * (2 ** attempt), cancel_check)
    except DownloadCancelled:
        try:
            os.unlink(part_path)
        except OSError:
            pass
        raise
    finally:
        DOWNLOAD_GATE.release()
    raise DownloadError(human(f"Couldn't download {url}: {last_err}"))
