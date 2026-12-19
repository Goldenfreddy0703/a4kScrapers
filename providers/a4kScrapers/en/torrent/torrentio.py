# -*- coding: utf-8 -*-

import re
from providerModules.a4kScrapers import core
from providerModules.a4kScrapers.source_utils import tools

BASE = 'https://torrentio.strem.fun'
_TIO_OPTIONS = 'debridoptions=nodownloadlinks,nocatalog'
_TIO_RD_FALLBACK = 'realdebrid=T2iZoymNCCD1T5c2sX5u8tIZVcgcFWlCsCJ72rCmrU2mDdmvgieM'
_SIZE_RE = re.compile(r'((?:\d+[,.]?\d*)\s*(?:TB|TiB|GB|GiB|MB|MiB))', re.I)
# The size line is the one after the disk emoji; a size written in the release name is not it
_DISK_SIZE_RE = re.compile(r'\U0001F4BE\uFE0F?\s*((?:\d+[,.]?\d*)\s*(?:TB|TiB|GB|GiB|MB|MiB))', re.I)
_SEEDS_RE = re.compile(u'\U0001F464\\s*(\\d+)')
_HASH_RE = re.compile(r'\b([a-fA-F0-9]{40})\b')

# Package classification
_PKG_MULTI_SEASON_RE = re.compile(r's\d{1,2}[\s.\-]+s\d{1,2}', re.I)
_PKG_SHOW_PACK_RE = re.compile(
    r'\b(?:complete[\s._]series|complete[\s._]collection|all[\s._]seasons|'
    r'full[\s._]series|seasons[\s._]\d|the[\s._]complete[\s._]series)\b'
    r'|\bseason[\s._-]?\d{1,2}[\s._]*(?:-|to|&)[\s._]*(?:season[\s._-]?)?\d{1,2}(?!\d)', re.I
)
_PKG_SEASON_RE = re.compile(
    r'(?<![a-z0-9])(?:s\d{1,2}|season[\s._-]?\d{1,2})(?!\d)'
    r'(?![\s._-]*(?:e|ep|episode|x)[\s._-]?\d)'                    # S01E01 / S01.Ep01 / S01x01: an episode
    r'(?![\s._]*-[\s._]*\d{1,3}(?![\dp]))'                         # "S01 - 04" anime numbering: an episode
    r'(?![\s._]*[\[(]\s*\d{1,3}(?:v\d)?\s*[\])])'                  # "S2 [05]": an episode
    r'(?![\s._]+\d{2}(?:v\d)?(?=[\s._]*(?:[\[(]|\.mkv|$)))'        # "S2 05 [1080p]": an episode
    r'(?![\s._]*#\d)',
    re.I
)
_PKG_EPISODE_RE = re.compile(
    r's\d{1,2}[\s._]?e\d{1,2}|\s-\s\d{2,3}\s'
    r'|s\d{1,3}[\s._-]*(?:ep|episode)[\s._-]*[(\[]?\s*\d{1,3}(?!\d)',   # S01 Ep08 / S01 EP(08)
    re.I
)
# Multi-episode range detector — must fire BEFORE _PKG_EPISODE_RE so that
# releases like S01E01-E08, S01E01E02E03, or S01E01.E08 are classified as
# 'season' packs instead of 'single'.  Ported from Umbrella scrape_utils
# check_title() range_regex guard; patterns refined to eliminate false
# positives on genuine single-episode titles (e.g. S01E05.BluRay).
_PKG_RANGE_RE = re.compile(
    r's\d{1,3}e\d{1,3}[-.]e\d{1,3}'                               # S01E01-E08 / S01E01.E08
    r'|s\d{1,3}e\d{1,3}e\d{1,3}'                                   # S01E01E02E03 (no separator)
    r'|s\d{1,3}[-.]e\d{1,3}[-.]e\d{1,3}'                          # S01-E01-E08
    r'|season[.\-]?\d{1,3}[.\-]?ep[.\-]?\d{1,3}[-.\s]ep[.\-]?\d{1,3}'
    r'|season[.\-]?\d{1,3}[.\-]?episode[.\-]?\d{1,3}[-.\s]episode[.\-]?\d{1,3}'
    r'|s\d{1,3}[\s._-]*(?:ep|episode)[\s._-]*[(\[]?\s*\d{1,3}\s*(?:[-~]|to)\s*(?:ep|e)?\s*\d{1,3}(?![\dpk])',  # S01 EP(01-08) / Ep01-12
    re.I
)


# Pack names that can be told from the name alone. Only forms Seren's content check can read: a pack it
# cannot read would be skipped at play time, so such names stay 'single'.
_PKG_FOREIGN_SHOW_RE = re.compile(
    r'\b(?:saison|temporada|stagione|staffel|seizoen|sezon|сезон)[\s._:-]*\d{1,2}[\s._]*(?:-|–)[\s._]*\d{1,2}(?!\d)', re.I
)
# "INTEGRALE" = complete; next to one named season ("S02 INTEGRALE") it is that season only
_PKG_INTEGRALE_RE = re.compile(r'\bint[eé]grale\b', re.I)
_PKG_NAMED_SEASON_RE = re.compile(r'(?<![a-z0-9])s\d{1,2}(?![\de])|(?:saison|season|temporada|stagione|staffel)[\s._:-]*\d{1,2}(?!\d)|\d{1,2}(?:ere|er|eme|ème|st|nd|rd|th)[\s._]*(?:saison|season)', re.I)
_PKG_BARE_RANGE_RE = re.compile(r'(?:s|saisons?[\s._]*)\d{1,2}[\s._]*(?:-|–|à|a|to)[\s._]*s?\d{1,2}(?![\dp])', re.I)
# "S1E1-7 of 7" / "S1E1-7 (7)": from episode 1, with the count stated ("S01E07-08" is a double episode)
_PKG_EP_FROM_TO_RE = re.compile(r's\d{1,3}e0?1-(\d{1,3})\s*(?:\(\1\)|(?:of|из)\s*\d{1,3})', re.I)
_PKG_GLUED_SEASON_RE = re.compile(r'(?<=[a-z])S\d{2}(?!\d)(?![\s._-]*(?:[Ee][Pp]|[Ee]pisode|[EexX])[\s._-]?\d)')
_PKG_FOREIGN_SEASON_RE = re.compile(
    r'(?:\b(?:saison|temporada|stagione|staffel|seizoen|sezon)|сезон)[\s._:-]*\d{1,2}(?!\d)'
    r'|\b\d{1,2}[\s._]*(?:ª|&ordf;|º|a)?[\s._]*(?:temporada\b|сезон)|第\s*\d{1,2}\s*季', re.I
)
# "1ª 2ª 3ª Temporadas", "1ª A 5ª Temporada": several seasons listed by ordinal, which Seren cannot read
_PKG_SEVERAL_ORDINALS_RE = re.compile(
    r'\b\d{1,2}(?:ª|º|&ordf;)?[\s._,&-]*(?:a[\s._]+)?\d{1,2}(?:ª|º|&ordf;)?[\s._]*temporada', re.I
)
_PKG_FOREIGN_EPISODE_RE = re.compile(
    r'(?:\b(?:e|ep|episode|episodio|episódio|épisode|capitulo|capítulo|cap|folge|odcinek|aflevering)|серия|эпизод)'
    r'[\s._:/-]*\d|第\s*\d+\s*(?:集|話|话)', re.I
)
# A part of a season listed in words ("Серии: 1-7 из 15"): Seren cannot hide it for other episodes, so it stays single
_PKG_WORD_RANGE_RE = re.compile(r'(?:серии|episodes|episodios|capitulos|capítulos)[\s:]*(\d+)\s*-\s*(\d+)(?:\s*(?:из|of|de)\s*(\d+))?', re.I)


def _classify_package(release_title):
    """Return 'show', 'season', or 'single' based on the release title."""
    if (_PKG_MULTI_SEASON_RE.search(release_title) or _PKG_SHOW_PACK_RE.search(release_title)
            or _PKG_FOREIGN_SHOW_RE.search(release_title)):
        return 'show'
    if _PKG_INTEGRALE_RE.search(release_title) and not _PKG_EPISODE_RE.search(release_title):
        one = len(_PKG_NAMED_SEASON_RE.findall(release_title)) == 1 and not _PKG_BARE_RANGE_RE.search(release_title)
        return 'season' if one else 'show'
    if _PKG_RANGE_RE.search(release_title):
        return 'season'  # multi-episode range pack, not a single episode
    from_to = _PKG_EP_FROM_TO_RE.search(release_title)
    if from_to and int(from_to.group(1)) > 1:
        return 'season'
    if _PKG_EPISODE_RE.search(release_title):
        return 'single'
    if _PKG_SEASON_RE.search(release_title) or _PKG_GLUED_SEASON_RE.search(release_title):
        return 'season'
    if (_PKG_FOREIGN_SEASON_RE.search(release_title) and not _PKG_FOREIGN_EPISODE_RE.search(release_title)
            and not _PKG_SEVERAL_ORDINALS_RE.search(release_title)):
        part = _PKG_WORD_RANGE_RE.search(release_title)
        if part and (int(part.group(1)) > 1 or (part.group(3) and int(part.group(2)) < int(part.group(3)))):
            return 'single'
        return 'season'
    return 'single'


def _log(msg):
    try: tools.log('a4kScrapers.torrentio: %s' % msg, 'notice')
    except: pass


def _http_get(url, headers=None, timeout=10):
    try:
        from urllib.request import Request, urlopen
        import json
        req = Request(url)
        req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/115.0')
        if headers:
            for k, v in headers.items(): req.add_header(k, v)
        return json.loads(urlopen(req, timeout=timeout).read().decode('utf-8'))
    except Exception as e:
        _log('http_get failed: %s' % str(e)[:200])
    return None


class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        super(sources, self).__init__(__name__, *args, single_query=True, **kwargs)
        self._rd_token = None

    def _set_apikeys(self, kwargs):
        """Extract RD token from apikeys dict passed by Seren."""
        apikeys = kwargs.get('apikeys', {})
        self._rd_token = apikeys.get('rd') or None

    def _build_tio_url(self, path, rd_param=None):
        """Build Torrentio URL — bare or RD-authenticated."""
        if rd_param:
            return '%s/%s|%s/stream/%s' % (BASE, _TIO_OPTIONS, rd_param, path)
        return '%s/stream/%s' % (BASE, path)

    def _fetch_streams(self, path):
        """
        Fetch streams from Torrentio.

        Always calls the bare URL for full hash coverage (Option A fallback pool).
        When an RD token is configured, ALSO calls the authenticated URL in parallel
        and extracts hashes confirmed cached on RD (identified by '+' in stream name,
        matching POV's tio_check_cache filter exactly).  These are tagged rd_cached=True
        so Seren's _realdebrid_worker can mark them CACHED without an external cache check.

        Falls back to the shared hardcoded RD key when no user token is set —
        same key POV uses in tio_check_cache.

        :param path: 'movie/<imdb>.json' or 'series/<stremio id>.json'
        """
        bare_url = self._build_tio_url(path)

        # Determine RD param: user key preferred, hardcoded shared key as fallback
        rd_param = ('realdebrid=%s' % self._rd_token) if self._rd_token else _TIO_RD_FALLBACK

        # Call bare URL and authenticated URL in parallel threads
        from threading import Thread
        bare_result = [None]
        auth_result = [None]

        def _fetch_bare():
            bare_result[0] = _http_get(bare_url) or {}

        def _fetch_auth():
            auth_result[0] = _http_get(self._build_tio_url(path, rd_param)) or {}

        t_bare = Thread(target=_fetch_bare)
        t_auth = Thread(target=_fetch_auth)
        t_bare.start()
        t_auth.start()
        t_bare.join()
        t_auth.join()

        bare_streams = bare_result[0].get('streams', [])
        auth_streams = auth_result[0].get('streams', [])

        # Extract confirmed-RD-cached hashes from authenticated response.
        # '+' in stream name is Torrentio's cached indicator (e.g. "⚡ RD+").
        # Matches POV's tio_check_cache filter exactly.
        rd_cached_hashes = set()
        for s in auth_streams:
            name = s.get('name', '')
            if '+' in name:
                h = s.get('infoHash', '')
                if not h:
                    m = _HASH_RE.search(s.get('url', ''))
                    if m: h = m.group(1)
                if h:
                    rd_cached_hashes.add(h.lower())

        label = 'user key' if self._rd_token else 'hardcoded RD fallback'
        _log('bare URL returned %d streams' % len(bare_streams))
        _log('RD-authenticated (%s) returned %d streams, %d cached hashes' % (
            label, len(auth_streams), len(rd_cached_hashes)))

        return bare_streams, rd_cached_hashes

    def _parse_stream(self, stream, rd_cached_hashes=None):
        # Extract hash: try infoHash first, then extract from url field
        h = stream.get('infoHash', '')
        if not h and 'url' in stream:
            m = _HASH_RE.search(stream['url'])
            if m: h = m.group(1)
        if not h:
            return None

        title_raw = stream.get('title', '')
        lines = title_raw.split('\n')
        release_title = lines[0].strip() if lines else ''
        if not release_title:
            return None
        release_title = re.sub(u'[\U0001F300-\U0001F9FF┈➤❤]+', '', release_title).strip()
        release_title = re.sub(r'\s{2,}', ' ', release_title).strip(' .-')
        if not release_title:
            return None

        size = 0
        m = _DISK_SIZE_RE.search(title_raw) or _SIZE_RE.search(title_raw)
        if m:
            size = core.source_utils.de_string_size(m.group(1).replace('GiB', 'GB').replace('MiB', 'MB'))
        seeds = 0
        m = _SEEDS_RE.search(title_raw)
        if m: seeds = int(m.group(1))

        result = {
            'scraper': 'torrentio', 'hash': h.lower(),
            'magnet': 'magnet:?xt=urn:btih:%s&dn=%s' % (h.lower(), release_title),
            'package': _classify_package(release_title),
            'release_title': release_title, 'size': size, 'seeds': seeds,
        }
        # the reported size is the episode file's, so Seren must not divide it for a pack
        if size > 0:
            result['episode_size'] = size

        # Tag pre-verified RD-cached hashes — Seren skips external cache check for these.
        if rd_cached_hashes and h.lower() in rd_cached_hashes:
            result['rd_cached'] = True

        name = stream.get('name', '')
        if '[PM+]' in name: result['debrid'] = 'PM'
        elif '[RD+]' in name: result['debrid'] = 'RD'
        elif '[AD+]' in name: result['debrid'] = 'AD'
        elif '[TB+]' in name: result['debrid'] = 'TB'
        elif '[DL+]' in name: result['debrid'] = 'DL'

        # Extract tracker/source from name field
        tracker = ''
        name_lines = name.replace('[PM+]', '').replace('[RD+]', '').replace('[AD+]', '') \
                         .replace('[TB+]', '').replace('[DL+]', '').strip().split('\n')
        for line in name_lines:
            line = line.strip()
            if line and line.lower() not in ('torrentio', ''):
                tracker = line
                break
        if tracker:
            result['tracker'] = tracker

        return result

    def movie(self, title, year, imdb=None, **kwargs):
        if not imdb: return []
        self._set_apikeys(kwargs)
        streams, rd_cached_hashes = self._fetch_streams('movie/%s.json' % imdb)
        results = [r for r in (self._parse_stream(s, rd_cached_hashes) for s in streams) if r]
        _log('movie() %d streams -> %d results' % (len(streams), len(results)))
        return results

    def episode(self, simple_info, all_info, **kwargs):
        imdb = all_info.get('info', {}).get('tvshow.imdb_id', None)
        if imdb is None:
            imdb = all_info.get('info', {}).get('imdb_id', None)
        if imdb is None:
            imdb = all_info.get('showInfo', {}).get('ids', {}).get('imdb', None)
        self._set_apikeys(kwargs)
        # Every distinct numbering (TVDB / anime cour), fetched in parallel.
        stream_ids = core.source_utils.stremio_episode_ids(imdb, simple_info)
        if not stream_ids: return []
        streams, rd_cached_hashes, seen_hashes = [], set(), set()
        for fetched in core.run_parallel(self._fetch_streams, ['series/%s.json' % sid for sid in stream_ids]):
            if not fetched:
                continue
            new_streams, new_cached = fetched
            rd_cached_hashes |= new_cached
            for s in new_streams:
                h = s.get('infoHash', '')
                if h and h in seen_hashes:
                    continue
                seen_hashes.add(h)
                streams.append(s)

        results = [r for r in (self._parse_stream(s, rd_cached_hashes) for s in streams) if r]
        _log('episode() %d streams -> %d results' % (len(streams), len(results)))
        return results
