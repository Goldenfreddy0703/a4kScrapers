"""Request limits for scrapers that have to go easy on their site.

max_requests: most requests one lookup sends. min_gap: seconds between two requests to
one host, kept across searches (each search is a new interpreter). stop_codes / stop_5xx:
after such an answer nothing more is sent to that host. Nothing is sent once a search is
cancelled or while the host's circuit breaker is open. No HEAD before the GET and no
hidden re-send.
"""
import json
import re
import threading
import time

from .request import Request, _get_domain, _circuit_is_open
from .utils import database
from . import core

_host_locks = {}
_host_locks_guard = threading.Lock()
_last_sent = {}


def _host_lock(host):
    with _host_locks_guard:
        return _host_locks.setdefault(host, threading.Lock())


def _cache_key(host):
    # Seren's memory cache splits its index entries at the first ':', so none may be in a key
    return 'a4k_polite_last_' + re.sub(r'[^a-z0-9.]+', '_', host.split('//')[-1].lower())


def _load_last(host):
    try:
        raw = database.cache_get(_cache_key(host))
        if isinstance(raw, dict):
            return float(raw.get('t', 0) or 0)
        if isinstance(raw, str) and raw:
            return float(json.loads(raw).get('t', 0) or 0)
    except Exception:
        pass
    return 0.0


def _save_last(host, t):
    try:
        database.cache_insert(_cache_key(host), json.dumps({'t': t}))
    except Exception:
        pass


class PoliteRequest(Request):
    def __init__(self, name, max_requests=None, min_gap=0.0, stop_codes=(), stop_5xx=False, timeout=None):
        super(PoliteRequest, self).__init__(sequental=False, timeout=timeout)
        self.skip_head = True
        self.name = name
        self.max_requests = max_requests
        self.min_gap = min_gap
        self.stop_codes = tuple(stop_codes)
        self.stop_5xx = stop_5xx
        self.cancel_token = None
        self.sent = 0
        self.stopped_hosts = set()
        self._count_lock = threading.Lock()

    def _verify_response(self, response):
        # The base class re-sends on 'response status code 500' with no limit; say it differently.
        if response.status_code >= 400:
            self.exc_msg = 'HTTP %s' % response.status_code
            raise Exception(self.exc_msg)

    def _request_core(self, request, sequental=None, cf_retries=3):
        return super(PoliteRequest, self)._request_core(request, sequental, 0)

    def _cancelled(self):
        token = self.cancel_token
        return token is not None and token.is_cancellation_requested

    def _blocked(self, host):
        if self._cancelled():
            return 'search cancelled'
        if host in self.stopped_hosts:
            return 'host refused earlier'
        if self.max_requests is not None and self.sent >= self.max_requests:
            return 'request limit %d reached' % self.max_requests
        if _circuit_is_open(host):
            return 'circuit breaker open'
        return None

    def _wait_turn(self, host):
        last = max(_last_sent.get(host, 0.0), _load_last(host))
        remaining = min(self.min_gap - (time.time() - last), self.min_gap)  # cap: clock jumps
        while remaining > 0:
            if self._cancelled():
                return False
            step = min(remaining, 0.1)
            time.sleep(step)
            remaining -= step
        now = time.time()
        _last_sent[host] = now
        _save_last(host, now)
        return True

    def get(self, url, headers={}, allow_redirects=True):
        host = _get_domain(url)
        with _host_lock(host):
            reason = self._blocked(host)
            if reason is None and self.min_gap and not self._wait_turn(host):
                reason = 'search cancelled'
            if reason is None:
                with self._count_lock:
                    if self.max_requests is not None and self.sent >= self.max_requests:
                        reason = 'request limit %d reached' % self.max_requests
                    else:
                        self.sent += 1
            if reason is not None:
                self.exc_msg = ''
                return None
        response = super(PoliteRequest, self).get(url, headers, allow_redirects)
        code = getattr(response, 'status_code', None)
        if code is not None and (code in self.stop_codes or (self.stop_5xx and code >= 500)):
            if host not in self.stopped_hosts:
                core.tools.log('a4kScrapers.%s: HTTP %s from %s, no more requests to it (%d sent)'
                               % (self.name, code, host, self.sent), 'notice')
            self.stopped_hosts.add(host)
        return response
