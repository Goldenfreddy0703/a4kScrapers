# -*- coding: utf-8 -*-
"""
Tokyo Toshokan scraper (anime only: categories Anime and Batch).

Domains, in order:
  1. tokyotosho.se    search.php (HTML, has seeder counts)
  2. tokyo-tosho.net  search.php (HTML, has seeder counts)
  3. tokyotosho.info  rss.php    (no seeder counts)

tokyotosho.info puts a Cloudflare browser check on search.php, so search.php is
never requested there, only its RSS feed. This scraper deliberately does not use
the pack's request layer (curl_cffi / cloudscraper): requests are plain
requests.get calls, redirects are not followed, and a challenge page counts as a
failed domain.

The site's documented /pico/ API only covers submitting and deleting entries;
it has no search call.
"""

import re
import threading as _threading
import time as _time
from html import unescape as _unescape

import requests

from providerModules.a4kScrapers import core
from providerModules.a4kScrapers import request as _rq

_SCRAPER_NAME = 'tokyotosho'

# Keep in step with the "tokyotosho" entry in urls.json. The order is fixed here
# on purpose (not get_urls(), whose failure rotation could move .info first).
_DOMAINS = [
    ('https://www.tokyotosho.se', 'html'),
    ('https://www.tokyo-tosho.net', 'html'),
    ('https://www.tokyotosho.info', 'rss'),
]
_HTML_PATH = '/search.php?terms=%s'
_RSS_PATH = '/rss.php?terms=%s&filter=1,11&entries=150'
_ALLOWED_CATS = {'1', '11'}          # Anime, Batch
_RSS_CATS = {'Anime', 'Batch'}
_CF_MARKERS = ('Just a moment', 'cf-chl')
_MAX_REQUESTS = 4                    # queries per lookup
_MIN_GAP = 1.0                       # seconds between requests

_lock = _threading.Lock()
_last_request_time = [0.0]


class _Cancelled(Exception):
    pass


# ── Parsing ──────────────────────────────────────────────────────────────

def _is_ascii(s):
    try:
        s.encode('ascii')
        return True
    except (UnicodeEncodeError, UnicodeDecodeError):
        return False


def _hash_from_magnet(magnet):
    """40-char hex info hash from a magnet (the site uses 32-char base32)."""
    m = re.search(r'btih:([A-Za-z0-9]+)', magnet or '')
    if not m:
        return None
    value = m.group(1)
    if re.match(r'^[a-fA-F0-9]{40}$', value):
        return value.lower()
    if len(value) == 32:
        try:
            return core.b32toHex(value.upper()).lower()
        except Exception:
            return None
    return None


def _size(size_text):
    try:
        return core.source_utils.de_string_size(size_text.strip())
    except Exception:
        return 0


def _row(title, magnet, size_text, seeds):
    title = _unescape(title or '').strip()
    magnet = _unescape(magnet or '')
    info_hash = _hash_from_magnet(magnet)
    if not title or not info_hash:
        return None
    return {'title': title, 'hash': info_hash, 'size': _size(size_text),
            'seeds': seeds, 'magnet': magnet}


def _parse_html(text):
    """search.php: each result is a 'desc-top' table row followed by 'desc-bot'."""
    results = []
    top = None
    for chunk in text.split('<tr'):
        if 'class="desc-top"' in chunk:
            top = chunk
            continue
        if top is None or 'class="desc-bot"' not in chunk:
            continue
        row_top, top = top, None
        cat = re.search(r'\?cat=(\d+)"', row_top)
        if not cat or cat.group(1) not in _ALLOWED_CATS:
            continue
        magnet = re.search(r'href="(magnet:\?[^"]+)"', row_top)
        anchor = re.search(r'type="application/x-bittorrent"[^>]*>(.*?)</a>', row_top, re.DOTALL)
        if not magnet or not anchor:
            continue
        # long titles carry <span class="s"> </span> line-break hints
        title = re.sub(r'<span class="s">\s*</span>', '', anchor.group(1))
        title = re.sub(r'<[^>]+>', '', title)
        size = re.search(r'Size:\s*([^|<]+)', chunk)
        seeds = re.search(r'S:\s*<span[^>]*>(\d+)</span>', chunk)
        row = _row(title, magnet.group(1),
                   size.group(1) if size else '',
                   int(seeds.group(1)) if seeds else 0)
        if row:
            results.append(row)
    return results


def _parse_rss(text):
    results = []
    for item in re.findall(r'<item>(.*?)</item>', text, re.DOTALL):
        category = re.search(r'<category>([^<]*)</category>', item)
        if not category or category.group(1).strip() not in _RSS_CATS:
            continue
        title = re.search(r'<title>(.*?)</title>', item, re.DOTALL)
        magnet = re.search(r'href="(magnet:\?[^"]+)"', item)
        if not title or not magnet:
            continue
        size = re.search(r'Size:\s*([^<]+)<', item)
        name = re.sub(r'^\s*<!\[CDATA\[(.*?)\]\]>\s*$', r'\1', title.group(1), flags=re.DOTALL)
        row = _row(name, magnet.group(1), size.group(1) if size else '', 0)
        if row:
            results.append(row)
    return results


# ── Fetching ─────────────────────────────────────────────────────────────

def _throttled_get(url):
    with _lock:
        wait = _MIN_GAP - (_time.time() - _last_request_time[0])
        if wait > 0:
            _time.sleep(wait)
        _last_request_time[0] = _time.time()
    return requests.get(url, timeout=(5, 10), allow_redirects=False)


def _fetch(query, cancel_token):
    """Rows for one query from the first domain that answers; None if none does."""
    for base, kind in _DOMAINS:
        if cancel_token.is_cancellation_requested:
            raise _Cancelled()
        domain = _rq._get_domain(base)
        if _rq._circuit_is_open(domain):
            continue
        url = base + (_HTML_PATH if kind == 'html' else _RSS_PATH) % core.quote_plus(query)
        body, reason = None, ''
        try:
            response = _throttled_get(url)
            text = response.text or ''
            marker = 'class="listing"' if kind == 'html' else '</rss>'  # no hits: closing tags only
            if response.status_code != 200:
                reason = 'status %s' % response.status_code
            elif marker not in text:
                challenge = any(m in text for m in _CF_MARKERS)
                reason = 'browser check page' if challenge else 'unexpected page'
            else:
                body = text
        except Exception as exc:
            if 'PreemptiveCancellation' in repr(exc):
                raise _Cancelled()
            reason = type(exc).__name__
        if body is None:
            _rq._circuit_record_failure(domain)
            core.tools.log('a4kScrapers.tokyotosho: %s failed (%s)' % (domain, reason), 'notice')
            continue
        _rq._circuit_record_success(domain)
        rows = _parse_html(body) if kind == 'html' else _parse_rss(body)
        core.tools.log('a4kScrapers.tokyotosho: "%s" via %s -> %d rows'
                       % (query[:70], domain, len(rows)), 'notice')
        return rows
    return None


def _is_anime_movie(kwargs):
    """Seren's movie simple_info has no 'isanime'; mirror tools.is_anime_by_genre."""
    simple_info = kwargs.get('simple_info') or {}
    if 'isanime' in simple_info:
        return bool(simple_info['isanime'])
    info = (kwargs.get('info') or {}).get('info', {}) or {}
    genres = info.get('genre', [])
    if not isinstance(genres, list):
        genres = [genres] if genres else []
    genres = [str(g).lower() for g in genres]
    if any('anime' in g for g in genres):
        return True
    if any('animation' in g for g in genres):
        country = str(info.get('country_origin', '') or '').upper()
        return country in ('JP', 'JPN', 'JAPAN', 'CN', 'CHN', 'CHINA')
    return False


class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        super(sources, self).__init__(__name__, *args, **kwargs)

    def _log_done(self, query_type, results, start):
        core.tools.log('a4kScrapers.%s.tokyotosho: %d' % (query_type, len(results)), 'notice')
        core.tools.log('a4kScrapers.%s.tokyotosho: took %d ms'
                       % (query_type, int((_time.time() - start) * 1000)), 'notice')
        return results

    def episode(self, simple_info, all_info,
                auto_query=True, query_seasons=True, query_show_packs=True, **kwargs):
        self.query_type = 'episode'
        start = _time.time()
        if not simple_info.get('isanime'):
            return self._log_done('episode', [], start)
        if isinstance(self._get_scraper(simple_info.get('show_title', '')), core.NoResultsScraper):
            return self._log_done('episode', [], start)
        return self._log_done('episode', self._fetch_episode(simple_info), start)

    def movie(self, title, year, imdb_id=None, auto_query=True, **kwargs):
        self.query_type = 'movie'
        start = _time.time()
        if not _is_anime_movie(kwargs):
            return self._log_done('movie', [], start)
        if isinstance(self._get_scraper(title), core.NoResultsScraper):
            return self._log_done('movie', [], start)

        clean = core.source_utils.clean_title(title)
        year = str(year or '')
        aliases = core.source_utils.anime_movie_aliases(clean, kwargs.get('simple_info'))
        titles = core.source_utils.query_titles(title, kwargs.get('simple_info'))
        part_title = core.source_utils.clean_title((kwargs.get('simple_info') or {}).get('part_title') or '')
        info = {'query_title': clean, 'year': year, 'imdb_id': imdb_id, 'anime_movie': True, 'aliases': aliases,
                'part_title': part_title}
        queries = [part_title or ('%s %s' % (clean, year)).strip()]
        if year or part_title:
            queries.append(clean)
        # No either/or search here: "heaven's" first, then "heavens".
        spelled = [core.source_utils.apostrophe_query(q, titles, both=False) for q in queries]
        queries = spelled + [q for q in queries if q not in spelled]
        queries += aliases[:3]  # romaji fallbacks, only reached while few matched

        results, seen = [], set()
        for query in queries:
            try:
                rows = _fetch(query, self._cancellation_token)
            except _Cancelled:
                break
            if rows is None:
                break
            for item in rows:
                if item['hash'] in seen:
                    continue
                seen.add(item['hash'])
                release = item['title']
                cleaned = core.source_utils.clean_release_title_with_simple_info(release, info)
                try:
                    ok = core.source_utils.filter_movie_title(release, cleaned, clean, info)
                except Exception:
                    ok = False
                if ok:
                    results.append(self._result(item, 'single'))
            if len(results) >= 10 and query != part_title:
                break
        return self._log_done('movie', results, start)

    def _result(self, item, package):
        return {
            'scraper': self._caller_name,
            'hash': item['hash'],
            'package': package,
            'release_title': item['title'],
            'size': item['size'],
            'seeds': item['seeds'],
            'magnet': item['magnet'],
        }

    def _fetch_episode(self, simple_info):
        show_title = core.source_utils.clean_title(simple_info.get('show_title', ''))
        alt_season = str(simple_info.get('alternative_season', '') or '')
        alt_episode = str(simple_info.get('alternative_episode', '') or '')
        if alt_season and alt_episode:
            season, episode = alt_season, alt_episode
        else:
            season = str(simple_info.get('season_number', '1'))
            episode = str(simple_info.get('episode_number', '1'))
        ep_zfill = episode.zfill(2)
        season_zfill = str(simple_info.get('season_number', '1')).zfill(2)
        abs_num = str(simple_info.get('absolute_number', '') or '') \
            or str(simple_info.get('episode_number', episode))
        abs_zfill = abs_num.zfill(2)

        # One romaji alias: ASCII, and not starting with the same word as the title
        romaji = None
        first_word = show_title.split()[0] if show_title else ''
        for alias in simple_info.get('show_aliases', []):
            if not _is_ascii(alias):
                continue
            cleaned = core.source_utils.clean_title(alias)
            if cleaned and len(cleaned) > 4 and cleaned.split()[0] != first_word:
                romaji = cleaned
                break

        if not show_title:
            return []
        queries = ['%s %s' % (t, abs_zfill) for t in (show_title, romaji) if t]
        if ep_zfill != abs_zfill:
            queries.append('%s %s' % (show_title, ep_zfill))
        queries.append('%s S%sE%s' % (show_title, season.zfill(2), ep_zfill))
        queries.append('%s batch' % show_title)

        raw = []
        for query in queries[:_MAX_REQUESTS]:
            if self._cancellation_token.is_cancellation_requested:
                break
            try:
                rows = _fetch(query, self._cancellation_token)
            except _Cancelled:
                break
            if rows is None:
                break
            raw.extend(rows)

        results, seen = [], set()
        for item in raw:
            if item['hash'] in seen:
                continue
            seen.add(item['hash'])
            package = core.source_utils.anime_filter_sources(
                core.source_utils.clean_tags(item['title']),
                simple_info, ep_zfill, season_zfill, abs_zfill)
            if package:
                results.append(self._result(item, package))
        return results
