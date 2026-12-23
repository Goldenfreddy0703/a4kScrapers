# -*- coding: utf-8 -*-
"""
Nyaa scraper — Otaku-style OR queries, nyaa.si robots.txt compliant.

Uses the same OR query format as Otaku Testing 5.2.x:
  Primary:  show "- 01"|"S01E01"  (sorted by downloads)
  Pack:     show "Batch"|"Complete Series"|"Season N"|"Sxx"|... (also covers
            plain season packs — "Season N"/"Sxx" are already in this list)
  Alias:    romaji_title "- 01"|"S01E01"

nyaa.si robots.txt (User-agent: *): "Crawl-delay: 5", "Disallow: /download".
Every request this scraper makes (episode AND movie lookups) is spaced
>= _NYAA_MIN_GAP seconds after the previous one — across threads (module
lock) and across Kodi plugin processes (timestamp persisted via the a4k
cache DB, since reuselanguageinvoker is off and each scrape is a fresh
interpreter). An episode lookup sends at most 3 searches (primary, romaji alias when there
is one, pack); a movie lookup 1-5. Per-lookup request count is also capped at
_NYAA_MAX_REQUESTS and
a scrape stops at the first failed request, so a blocked/slow site costs
one request, not a full budget. No code path requests "/download".
If a request to nyaa.si fails, the same query is retried once through the
Google Translate proxy (nyaa-si.translate.goog, same HTML); a success there
is remembered for 6 h so later queries go to the proxy first (some networks
break the TLS handshake to nyaa.si directly; the proxy is unaffected).

Patch: Uses alternative_season / alternative_episode from Seren's anime
       enrichment to build correct queries for multi-cour anime.
"""

import html as _html
import json as _json
import re
import threading as _threading
import time as _time

from providerModules.a4kScrapers import core
from providerModules.a4kScrapers import scraper_health as _health
from providerModules.a4kScrapers.request import _circuit_is_open as _cb_open
from providerModules.a4kScrapers.utils import database as _db

_SCRAPER_NAME   = 'nyaa'
_SCRAPER_DOMAIN = 'https://nyaa.si'

# nyaa.si robots.txt (User-agent: *): "Crawl-delay: 5", "Disallow: /download".
# Every request is >= _NYAA_MIN_GAP after the previous one, across threads
# (module lock) and across Kodi plugin processes (timestamp in the a4k
# cache DB).
_nyaa_lock              = _threading.Lock()
_nyaa_last_request_time = [0.0]
_NYAA_MIN_GAP           = 5.0   # seconds (robots.txt Crawl-delay)
_NYAA_MAX_REQUESTS      = 5     # hard cap per episode/movie lookup
_LAST_REQ_KEY           = 'a4k_nyaa_last_request'

_BASE_URL = 'https://nyaa.si'
# Google Translate proxy of nyaa.si: same HTML, same parser. Used automatically
# when a request to nyaa.si fails (some networks break its TLS handshake).
_MIRROR_DOMAIN = 'https://nyaa-si.translate.goog'          # == request._get_domain(mirror url)
_MIRROR_QUERY  = '&_x_tr_sl=es&_x_tr_tl=en&_x_tr_hl=en'
_MIRROR_PAGE_MARKER = ':: Nyaa<'  # real nyaa.si page title suffix (results or 0 results);
                                  # absent on a Google interstitial/consent page
_ROUTE_KEY     = 'a4k_nyaa_mirror_since'
_ROUTE_TTL     = 6 * 3600   # seconds the mirror stays first after a direct failure
_use_mirror    = [False]


# ── Anime fansub fallback helpers ────────────────────────────────────────
def _clean_for_match(title):
    """Lowercase + strip non-alphanumeric to spaces (like source_utils.clean_title)."""
    t = title.lower()
    t = re.sub(r'[^a-z0-9]+', ' ', t)
    return t.strip()


def _is_ascii(s):
    """Return True if string contains only ASCII characters."""
    try:
        s.encode('ascii')
        return True
    except (UnicodeEncodeError, UnicodeDecodeError):
        return False


def _anime_fansub_match(raw_title, show_title_variants, target_eps):
    """Fallback classifier for fansub releases: '[Group] Title - 02 (1080p)'.

    Returns True if *raw_title* contains a known show title AND a target
    episode number in a position consistent with fansub naming (i.e. after
    the title, not inside a resolution like 1080).
    """
    rt = _clean_for_match(raw_title)
    for title in show_title_variants:
        if not title or len(title) < 4:
            continue
        title_c = _clean_for_match(title)
        if title_c not in rt:
            continue
        remainder = rt[rt.index(title_c) + len(title_c):]
        for ep in target_eps:
            if not ep or ep in ('', '0', '00'):
                continue
            ep_int = str(int(ep))
            # Match standalone episode number (not part of '1080', '264', etc.)
            if re.search(r'(?:^|\s)0*' + re.escape(ep_int) + r'(?:\s|v\d|$)', remainder):
                return True
    return False


def _load_shared_last():
    """Last nyaa request time persisted across Kodi plugin processes."""
    try:
        raw = _db.cache_get(_LAST_REQ_KEY)
        if isinstance(raw, dict):
            return float(raw.get('t', 0) or 0)
        if isinstance(raw, str) and raw:
            return float(_json.loads(raw).get('t', 0) or 0)
    except Exception:
        pass
    return 0.0


def _save_shared_last(t):
    try:
        _db.cache_insert(_LAST_REQ_KEY, _json.dumps({'t': t}))
    except Exception:
        pass


def _throttled_get(request, url, cancel_token=None):
    """GET spaced >= _NYAA_MIN_GAP from the previous nyaa request (any thread/process)."""
    with _nyaa_lock:
        last = max(_nyaa_last_request_time[0], _load_shared_last())
        wait = min(_NYAA_MIN_GAP - (_time.time() - last), _NYAA_MIN_GAP)  # cap: clock jumps
        if wait > 0:
            _time.sleep(wait)
        if cancel_token is not None and cancel_token.is_cancellation_requested:
            raise _Cancelled()   # cancelled during the wait: send nothing, keep the last timestamp
        now = _time.time()
        _nyaa_last_request_time[0] = now
        _save_shared_last(now)
    return request.get(url)


def _mirror_first():
    """True when a successful mirror fallback inside the last _ROUTE_TTL means
    later queries should try the mirror before nyaa.si directly."""
    if _use_mirror[0]:
        return True
    try:
        raw = _db.cache_get(_ROUTE_KEY)
        if isinstance(raw, str) and raw:
            raw = _json.loads(raw)
        t = float(raw.get('t', 0) or 0) if isinstance(raw, dict) else 0.0
    except Exception:
        t = 0.0
    if t and 0 <= _time.time() - t < _ROUTE_TTL:
        _use_mirror[0] = True
    return _use_mirror[0]


def _remember_route(mirror):
    _use_mirror[0] = mirror
    try:
        _db.cache_insert(_ROUTE_KEY, _json.dumps({'t': _time.time() if mirror else 0}))
    except Exception:
        pass


def _routes_open():
    """True when both nyaa.si and the mirror have their circuit breaker open."""
    return _cb_open(_SCRAPER_DOMAIN) and _cb_open(_MIRROR_DOMAIN)


class _Cancelled(Exception):
    """Internal signal: the scrape was cancelled mid-request, stop entirely
    (do not try the other route)."""
    pass


def _get_html(request, url, mirror=False, cancel_token=None):
    try:
        resp = _throttled_get(request, url, cancel_token)
    except _Cancelled:
        raise
    except Exception as e:
        if 'PreemptiveCancellation' in str(e):
            raise _Cancelled()
        return None
    if resp is None or resp.status_code != 200:
        core.tools.log('a4kScrapers.nyaa: %s response %s'
                       % (url[:80], getattr(resp, 'status_code', None)), 'notice')
        return None
    html = resp.text
    if mirror and _MIRROR_PAGE_MARKER not in html:
        core.tools.log('a4kScrapers.nyaa: mirror served a non-nyaa page (interstitial?)', 'notice')
        return None
    return html


def _fetch(request, query, sort='downloads', cancel_token=None):
    """Fire one Nyaa search. List (maybe empty) on HTTP 200, None on any failure."""
    params = 'f=0&c=1_0&q=%s' % core.quote_plus(query)
    if sort:
        params += '&s=%s&o=desc' % sort

    mirror_first = _mirror_first()
    html = None
    try:
        for mirror in ((True, False) if mirror_first else (False, True)):
            if _cb_open(_MIRROR_DOMAIN if mirror else _SCRAPER_DOMAIN):
                continue
            url = (_MIRROR_DOMAIN + '/?' + params + _MIRROR_QUERY) if mirror else (_BASE_URL + '/?' + params)
            html = _get_html(request, url, mirror=mirror, cancel_token=cancel_token)
            if html is not None:
                if mirror != mirror_first:
                    _remember_route(mirror)
                if mirror:
                    core.tools.log('a4kScrapers.nyaa: answered via translate mirror', 'notice')
                break
            core.tools.log('a4kScrapers.nyaa: %s route failed' % ('mirror' if mirror else 'direct'), 'notice')
    except _Cancelled:
        return None
    if html is None:
        return None

    results = []
    # Parse table rows: danger = remake/banned, default = normal, success = trusted
    rows = re.findall(
        r'<tr\s+class="(?:danger|default|success)"[^>]*>(.*?)</tr>',
        html, re.DOTALL)
    for row in rows:
        try:
            # Title — second <a> without class attribute
            links = re.findall(r'<a(?:\s+[^>]*)?>([^<]+)</a>', row)
            title_candidates = [l.strip() for l in links if l.strip() and len(l.strip()) > 4]
            if not title_candidates:
                continue
            # The torrent title is typically the longest anchor text
            title = _html.unescape(max(title_candidates, key=len))  # nyaa writes ' as &#39;

            # Magnet
            mm = re.search(r'href="(magnet:\?[^"]+)"', row)
            if not mm:
                continue
            magnet = mm.group(1)

            # Hash
            hm = re.search(r'btih:([a-fA-F0-9]{40})', magnet)
            if not hm:
                continue
            hash_val = hm.group(1).lower()

            # Size — first plain-text td.text-center (Nyaa date now uses <span>, reducing matches from 5 to 4)
            tds = re.findall(r'<td[^>]*class="text-center"[^>]*>([^<]+)</td>', row)
            size_text = tds[0].strip() if tds else ''
            try:
                size = core.source_utils.de_string_size(size_text.replace('i', ''))
            except Exception:
                size = 0

            # Seeders — 3rd-from-last td
            seeds = int(tds[-3]) if len(tds) >= 3 and tds[-3].isdigit() else 0

            results.append({
                'title':  title,
                'hash':   hash_val,
                'size':   size or 0,
                'seeds':  seeds,
                'magnet': magnet,
            })
        except Exception:
            continue
    return results


def _ordinal(n):
    """Return ordinal string: 1->'1st', 2->'2nd', 3->'3rd', etc."""
    n = int(n)
    if 11 <= (n % 100) <= 13:
        return '%dth' % n
    return '%d%s' % (n, {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th'))


class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        super(sources, self).__init__(__name__, *args, **kwargs)

    # ── Per-lookup request budget (robots.txt compliance) ──────────────────

    def _nyaa_begin(self):
        self._nyaa_sent, self._nyaa_ok, self._nyaa_failed = [], 0, False
        if self._request is not None:
            self._request.skip_head = True   # no un-throttled HEAD before the GET

    def _nyaa_queries(self, queries):
        """Fire (query, sort) pairs one by one through the throttle. Stops at the first
        failure, on cancellation, when the breaker is open, or at _NYAA_MAX_REQUESTS."""
        out = []
        for q, sort in queries:
            q = core.source_utils.apostrophe_query(q, self._titles)
            if len(self._nyaa_sent) >= _NYAA_MAX_REQUESTS:
                break
            if self._cancellation_token.is_cancellation_requested:
                break
            if _routes_open():
                self._nyaa_failed = True
                break
            self._nyaa_sent.append(q)
            items = _fetch(self._request, q, sort, self._cancellation_token)
            if items is None and self._cancellation_token.is_cancellation_requested:
                core.tools.log('a4kScrapers.nyaa: query "%s" -> cancelled' % q[:70], 'notice')
                break
            core.tools.log('a4kScrapers.nyaa: query "%s" -> %s'
                           % (q[:70], 'failed' if items is None else len(items)), 'notice')
            out.append(items)
            if items is None:
                self._nyaa_failed = True
                break
            self._nyaa_ok += 1
        return out

    def _nyaa_http_error(self):
        # Keeps scraper_health semantics: before, a blocked site failed ~10 requests and
        # opened the breaker; now we stop after 1, so "all attempts failed" also counts.
        # Both nyaa.si and the mirror have independent breakers; a mirror success is a
        # real success (self._nyaa_ok counts it), so only count a failure when both
        # routes are blocked or every attempt in this lookup failed.
        return _routes_open() or (self._nyaa_failed and self._nyaa_ok == 0)

    # ── Public entry point ────────────────────────────────────────────────

    def episode(self, simple_info, all_info,
                auto_query=True, query_seasons=True, query_show_packs=True, **kwargs):
        self.query_type = 'episode'
        start = _time.time()

        if _health.is_blacklisted(_SCRAPER_NAME):
            core.tools.log('a4kScrapers.episode.nyaa: 0', 'notice')
            core.tools.log('a4kScrapers.episode.nyaa: took 0 ms', 'notice')
            return []

        scraper = self._get_scraper(simple_info.get('show_title', ''))
        if isinstance(scraper, core.NoResultsScraper):
            core.tools.log('a4kScrapers.episode.nyaa: 0', 'notice')
            core.tools.log('a4kScrapers.episode.nyaa: took 0 ms', 'notice')
            return []

        self._nyaa_begin()
        results = self._fetch_episode(simple_info)

        _health.record(_SCRAPER_NAME, had_http_error=self._nyaa_http_error())
        elapsed = int((_time.time() - start) * 1000)
        core.tools.log('a4kScrapers.episode.nyaa: %d' % len(results), 'notice')
        core.tools.log('a4kScrapers.episode.nyaa: took %d ms' % elapsed, 'notice')
        return results

    def movie(self, title, year, imdb_id=None, auto_query=True, **kwargs):
        self.query_type = 'movie'
        self._titles = core.source_utils.query_titles(title, kwargs.get('simple_info'))
        start = _time.time()

        if _health.is_blacklisted(_SCRAPER_NAME):
            core.tools.log('a4kScrapers.movie.nyaa: 0', 'notice')
            return []

        if isinstance(self._get_scraper(title), core.NoResultsScraper):
            core.tools.log('a4kScrapers.movie.nyaa: 0', 'notice')
            return []

        self._nyaa_begin()
        clean = core.source_utils.clean_title(title)
        year  = str(year or '')
        movie_info = kwargs.get('simple_info')
        aliases = core.source_utils.anime_movie_aliases(clean, movie_info)
        info  = {'query_title': clean, 'year': year, 'imdb_id': imdb_id,
                 'anime_movie': bool(movie_info and movie_info.get('isanime')), 'aliases': aliases,
                 'part_title': (movie_info or {}).get('part_title')}

        # One film of a trilogy entry: its own title is the search that finds it.
        part_title = core.source_utils.clean_title((movie_info or {}).get('part_title') or '')
        first = part_title or ('%s %s' % (clean, year)).strip()
        results = self._movie_classify(self._nyaa_queries([(first, 'downloads')]), clean, info)
        # Anime films: few releases carry the year, so one hit with it is not the whole answer.
        if (not results or part_title or (info['anime_movie'] and len(results) < 10)) and (year or part_title) and not self._nyaa_failed and not self._single_query:
            more = self._movie_classify(self._nyaa_queries([(clean, 'seeders')]), clean, info)
            seen = set(r['hash'] for r in results)
            results += [r for r in more if r['hash'] not in seen]
        # Fansubs often name films by romaji only; the request cap still bounds this.
        if aliases and len(results) < 10 and not self._nyaa_failed and not self._single_query:
            more = self._movie_classify(self._nyaa_queries([(a, 'downloads') for a in aliases[:3]]), clean, info)
            seen = set(r['hash'] for r in results)
            results += [r for r in more if r['hash'] not in seen]

        _health.record(_SCRAPER_NAME, had_http_error=self._nyaa_http_error())
        core.tools.log('a4kScrapers.movie.nyaa: %d' % len(results), 'notice')
        core.tools.log('a4kScrapers.movie.nyaa: took %d ms'
                       % int((_time.time() - start) * 1000), 'notice')
        return results

    def _movie_classify(self, batches, clean_title, info):
        """Dedupe + filter_movie_title across every batch of raw nyaa rows."""
        seen, out = set(), []
        for batch in batches:
            for item in (batch or []):
                h = item['hash']
                if h in seen:
                    continue
                seen.add(h)
                rt  = item['title']
                crt = core.source_utils.clean_release_title_with_simple_info(rt, info)
                try:
                    ok = core.source_utils.filter_movie_title(rt, crt, clean_title, info)
                except Exception:
                    ok = False
                if ok:
                    out.append({
                        'scraper':       self._caller_name,
                        'hash':          h,
                        'package':       'single',
                        'release_title': core.source_utils.strip_non_ascii_and_unprintable(rt),
                        'size':          item['size'],
                        'seeds':         item['seeds'],
                        'magnet':        item['magnet'],
                    })
        return out

    # ── Core fetch logic ─────────────────────────────────────────────────

    def _fetch_episode(self, simple_info):
        self._titles = core.source_utils.query_titles(simple_info.get('show_title', ''), simple_info)
        show_title = core.source_utils.clean_title(simple_info.get('show_title', ''))
        aliases    = simple_info.get('show_aliases', [])
        is_anime   = simple_info.get('isanime', False)

        # ── Anime cour correction: prefer alternative season/episode ─────
        # Seren's anime enrichment computes cour-corrected numbers and
        # stores them in alternative_season / alternative_episode.
        # e.g. Trakt S01E30 → anime S02E02 for Frieren 2nd cour.
        alt_season  = str(simple_info.get('alternative_season', '') or '')
        alt_episode = str(simple_info.get('alternative_episode', '') or '')

        if is_anime and alt_season and alt_episode:
            season  = alt_season
            episode = alt_episode
        else:
            season  = str(simple_info.get('season_number', '1'))
            episode = str(simple_info.get('episode_number', '1'))

        ep_zfill   = episode.zfill(2)
        ss_zfill   = season.zfill(2)

        # Absolute number for fansub queries
        abs_num = str(simple_info.get('absolute_number', '') or '')
        if not abs_num:
            abs_num = episode
        abs_zfill = str(abs_num).zfill(2)

        # Build filter functions
        ep_filter = core.source_utils.get_filter_single_episode_fn(simple_info)
        s_filter  = core.source_utils.get_filter_season_pack_fn(simple_info)
        sh_filter = core.source_utils.get_filter_show_pack_fn(simple_info)

        # ── Build OR queries (Otaku pattern) ──────────────────────────────
        # Primary: fansub dash AND standard SxxExx — Nyaa supports OR via |
        if abs_zfill != ep_zfill:
            ep_or = '"- %s"|"- %s"|"S%sE%s"' % (abs_zfill, ep_zfill, ss_zfill, ep_zfill)
        else:
            ep_or = '"- %s"|"S%sE%s"' % (ep_zfill, ss_zfill, ep_zfill)

        primary_query = '%s %s' % (show_title, ep_or)

        # Batch query (sorted by seeders) — richer episode-range terms for finished shows
        batch_parts = ['"Batch"', '"Complete Series"', '"Season %s"' % season, '"S%s"' % ss_zfill]
        status = str(simple_info.get('status', '') or '').upper()
        show_finished = status in ('FINISHED', 'FINISHED AIRING', 'ENDED', 'COMPLETED')
        if is_anime and show_finished:
            batch_parts.extend([
                '"01-%s"' % ep_zfill,
                '"01~%s"' % ep_zfill,
                '"E%s"' % ep_zfill,
                '"Episode %s"' % ep_zfill,
                '"%s-%s"' % (ss_zfill, ep_zfill),
                '"%s~%s"' % (ss_zfill, ep_zfill),
            ])
        # Covers the old separate season-pack query too: batch_parts already
        # holds "Season N" and "Sxx".
        pack_query = '%s %s' % (show_title, '|'.join(batch_parts))

        # ── Pick one romaji alias ─────────────────────────────────────────
        # For anime: prefer an ASCII romaji title (e.g. "Sousou no Frieren")
        # over accented variants ("Sōsō no Furīren" → "soso no furiren"
        # after clean_title, which nobody indexes).  Also skip aliases that
        # share the same first word as the English show_title. (Still
        # matches multi-cour titles like "Romaji 2nd Season - 02".)
        best_romaji = None
        show_first_word = show_title.split()[0] if show_title else ''

        # Pass 1: ASCII alias with a different first word (ideal romaji)
        for a in aliases:
            if not _is_ascii(a):
                continue
            ca = core.source_utils.clean_title(a)
            if ca and ca.lower() != show_title.lower() and len(ca) > 4:
                ca_first = ca.split()[0] if ca else ''
                if is_anime and ca_first == show_first_word:
                    continue
                best_romaji = ca
                break
        # Pass 2 fallback: any alias with a different first word
        if not best_romaji:
            for a in aliases:
                ca = core.source_utils.clean_title(a)
                if ca and ca.lower() != show_title.lower() and len(ca) > 4:
                    ca_first = ca.split()[0] if ca else ''
                    if is_anime and ca_first == show_first_word:
                        continue
                    best_romaji = ca
                    break

        # ── Fire at most 3 queries, sequentially, through the shared robots.txt
        # throttle (one request every _NYAA_MIN_GAP s): primary, the romaji alias
        # when there is one, and the pack query. Measured 2026-12-13 on 8 anime
        # episodes: these keep 94% of the releases the old 5-query set found (99%
        # of those with >= 5 seeders); the show-level search and the unsorted
        # second page added little and made nyaa miss Seren's Tier 1 cut-off.
        queries = [(primary_query, 'downloads')]
        if best_romaji:
            queries.append(('%s %s' % (best_romaji, ep_or), 'downloads'))
        queries.append((pack_query, 'seeders'))
        batches = self._nyaa_queries(queries)
        all_raw = [it for b in batches if b for it in b]

        # ── Deduplicate and classify ────────────────────────────────────────
        seen_hashes = set()
        results     = []
        for item in all_raw:
            h = item['hash']
            if h in seen_hashes:
                continue
            seen_hashes.add(h)

            rt = item['title']
            # Pass clean_tags() output (dashes preserved) to anime classifier;
            # fully-normalised cleaned_rt is still needed for non-anime path.
            tags_rt    = core.source_utils.clean_tags(rt)
            cleaned_rt = core.source_utils.clean_title(tags_rt)
            pkg = None

            if is_anime:
                # Otaku-style regex classifier: extracts episode/season/part
                # from the title and returns the correct package type, or None
                # to discard (confirmed wrong episode/season/part).
                pkg = core.source_utils.anime_filter_sources(
                    tags_rt, simple_info, ep_zfill, ss_zfill, abs_zfill
                )
                if pkg is None:
                    continue
            else:
                if ep_filter(cleaned_rt):
                    pkg = 'single'
                elif s_filter(cleaned_rt):
                    pkg = 'season'
                elif sh_filter(cleaned_rt):
                    pkg = 'show'

            if not pkg:
                continue

            results.append({
                'scraper':       self._caller_name,
                'hash':          h,
                'package':       pkg,
                'release_title': rt,
                'size':          item['size'],
                'seeds':         item['seeds'],
                'magnet':        item['magnet'],
            })

        return results

    # ── Legacy _parse_seeds (kept for any core movie path) ───────────────

    def _parse_seeds(self, row):
        return self.genericScraper._parse_number(row, -3)