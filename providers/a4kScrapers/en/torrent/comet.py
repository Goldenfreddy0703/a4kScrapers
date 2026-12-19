# -*- coding: utf-8 -*-
#
# Comet scraper — queries Comet Stremio addon directly.
# Standalone Tier 3 scraper (Session H, 3.3.0).
#
# Always uses P2P (torrent) mode — no debrid key passed to the endpoint.
# Rationale: debrid mode returns proxy streaming URLs without infoHash,
# which this scraper cannot use. Cache checking is handled separately by
# external_cache.py (comet_check_cache), which queries the same endpoint.

import re
from providerModules.a4kScrapers import core
from providerModules.a4kScrapers.source_utils import tools

# ── Package classification ──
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


# ── Comet endpoints ──
COMET_BASES = ['https://comet.feels.legal', 'https://comet.forthewizards.uk', 'https://cometfortheweebs.midnightignite.me']

# P2P config: torrent mode, no debrid key — always returns infoHash.
# resultFormat includes "seeders" so Comet injects 👤 N into the description.
# debrid mode is intentionally NOT used: it returns proxy URLs without
# infoHash, making results unparseable. Cache is checked separately by
# external_cache.py comet_check_cache().
_COMET_P2P_PARAMS = 'eyJtYXhSZXN1bHRzUGVyUmVzb2x1dGlvbiI6MCwibWF4U2l6ZSI6MCwiY2FjaGVkT25seSI6ZmFsc2UsInJlbW92ZVRyYXNoIjp0cnVlLCJyZXN1bHRGb3JtYXQiOlsidGl0bGUiLCJtZXRhZGF0YSIsInNpemUiLCJsYW5ndWFnZXMiLCJzZWVkZXJzIl0sImRlYnJpZFNlcnZpY2UiOiJ0b3JyZW50IiwiZGVicmlkQXBpS2V5IjoiIiwiZGVicmlkU3RyZWFtUHJveHlQYXNzd29yZCI6IiIsImxhbmd1YWdlcyI6eyJyZXF1aXJlZCI6W10sImV4Y2x1ZGUiOltdLCJwcmVmZXJyZWQiOltdfSwicmVzb2x1dGlvbnMiOnt9LCJvcHRpb25zIjp7InJlbW92ZV9yYW5rc191bmRlciI6LTEwMDAwMDAwMDAwLCJhbGxvd19lbmdsaXNoX2luX2xhbmd1YWdlcyI6ZmFsc2UsInJlbW92ZV91bmtub3duX2xhbmd1YWdlcyI6ZmFsc2V9fQ=='

_SIZE_RE = re.compile(r'((?:\d+[,.]?\d*)\s*(?:TB|TiB|GB|GiB|MB|MiB))', re.I)
# The size line is the one after the disk emoji; a size written in the release name is not it
_DISK_SIZE_RE = re.compile(r'\U0001F4BE\uFE0F?\s*((?:\d+[,.]?\d*)\s*(?:TB|TiB|GB|GiB|MB|MiB))', re.I)
_HASH_RE = re.compile(r'\b([a-fA-F0-9]{40})\b')
_HASH16_RE = re.compile(r'\b([a-fA-F0-9]{16,})\b')
_EMOJI_STRIP_RE = re.compile(r'[📺🎞️💾👤📂\s]')

# Multi-pattern seed extraction — mirrors a4kScrapers scrapers.py parse_seeds cascade
_SEEDS_PATTERNS = [
    re.compile(r'Seeders?:?\s*(\d+)', re.I),
    re.compile(r'Seed:?\s*(\d+)', re.I),
    re.compile(r'👤\s*(\d+)'),
]


def _parse_seeds(text):
    """Extract seed count using the same cascade as a4kScrapers scrapers.py."""
    for pattern in _SEEDS_PATTERNS:
        m = pattern.search(text)
        if m and m.group(1) != '0':
            return int(m.group(1))
    return 0


def _log(msg):
    try:
        tools.log('a4kScrapers.comet: %s' % msg, 'notice')
    except Exception:
        pass


def _http_get(url, timeout=12):
    try:
        from urllib.request import Request, urlopen
        import json as _json
        req = Request(url)
        req.add_header('User-Agent', 'Mozilla/5.0')
        return _json.loads(urlopen(req, timeout=timeout).read().decode('utf-8'))
    except Exception as e:
        _log('http_get failed (%s): %s' % (url[:80], str(e)[:120]))
    return None


class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        super(sources, self).__init__(__name__, *args, single_query=True, **kwargs)

    def _fetch_streams(self, path):
        """Fetch streams from Comet in P2P mode (always returns infoHash).

        :param path: '/stream/movie/<imdb>.json' or '/stream/series/<stremio id>.json'
        """
        for base in COMET_BASES:
            data = _http_get(base + '/' + _COMET_P2P_PARAMS + path)
            if data and data.get('streams'):
                _log('%s returned %d streams' % (base.split('//')[1][:30], len(data['streams'])))
                return data['streams']
        return []

    def _parse_stream(self, stream):
        """Parse a Comet P2P stream dict into an a4kScrapers result dict."""
        h = stream.get('infoHash', '')
        if not h and 'url' in stream:
            m = _HASH_RE.search(stream['url'])
            if m:
                h = m.group(1)
        if not h and 'url' in stream:
            m = _HASH16_RE.search(stream['url'])
            if m:
                h = m.group(1)
        if not h:
            return None

        desc = stream.get('description', stream.get('title', ''))
        desc_clean = desc.replace('\u2508\u27a4', '\n').replace('\U0001F4C2 - ', '').replace('\U0001F4C2 ', '')
        desc_clean = re.sub(r'www.*? - ', '', desc_clean)
        lines = desc_clean.split('\n')

        # First pass: look for substantial content (>5 chars after emoji/space strip)
        release_title = ''
        for line in lines:
            line = line.strip()
            cleaned = _EMOJI_STRIP_RE.sub('', line)
            if len(cleaned) > 5:
                release_title = line
                break

        # Second pass: accept shorter content rather than produce a blank title
        if not release_title:
            for line in lines:
                line = line.strip()
                cleaned = _EMOJI_STRIP_RE.sub('', line)
                if len(cleaned) > 1:
                    release_title = line
                    break

        # Third pass: fall back to name field second line
        if not release_title:
            name_lines = stream.get('name', '').strip().split('\n')
            for nl in name_lines[1:]:
                nl = nl.strip()
                if nl and nl.lower() not in ('comet', 'torrentio', ''):
                    release_title = nl
                    break

        if not release_title:
            return None

        release_title = re.sub(r'[\U0001F300-\U0001F9FF\u2508\u27a4\u2764]+', '', release_title).strip()
        release_title = re.sub(r'\s{2,}', ' ', release_title).strip(' .-')
        if not release_title:
            return None

        size = 0
        m = _DISK_SIZE_RE.search(desc) or _SIZE_RE.search(desc)
        if m:
            size = core.source_utils.de_string_size(m.group(1).replace('GiB', 'GB').replace('MiB', 'MB'))
        seeds = _parse_seeds(desc)

        result = {
            'scraper': 'comet', 'hash': h.lower(),
            'magnet': 'magnet:?xt=urn:btih:%s&dn=%s' % (h.lower(), release_title),
            'package': _classify_package(release_title), 'release_title': release_title,
            'size': size, 'seeds': seeds,
        }

        # Extract underlying tracker from stream name (second line after "Comet")
        name = stream.get('name', '')
        for line in name.strip().split('\n'):
            line = line.strip()
            if line and line.lower() not in ('comet', 'torrentio', ''):
                result['tracker'] = line
                break

        return result

    def _get_all_results(self, paths):
        # Distinct numberings are fetched in parallel, then merged by hash.
        streams = [s for fetched in core.run_parallel(self._fetch_streams, paths) for s in (fetched or [])]
        parsed = []
        seen = set()
        for s in streams:
            r = self._parse_stream(s)
            if r and r['hash'] not in seen:
                seen.add(r['hash'])
                parsed.append(r)
        _log('%d raw → %d parsed' % (len(streams), len(parsed)))
        return parsed

    def movie(self, title, year, imdb=None, **kwargs):
        if not imdb:
            return []
        results = self._get_all_results(['/stream/movie/%s.json' % imdb])
        _log('movie() → %d results' % len(results))
        return results

    def episode(self, simple_info, all_info, **kwargs):
        imdb = all_info.get('info', {}).get('tvshow.imdb_id', None)
        if imdb is None:
            imdb = all_info.get('info', {}).get('imdb_id', None)
        if imdb is None:
            imdb = all_info.get('showInfo', {}).get('ids', {}).get('imdb', None)
        stream_ids = core.source_utils.stremio_episode_ids(imdb, simple_info)
        if not stream_ids:
            return []
        results = self._get_all_results(['/stream/series/%s.json' % sid for sid in stream_ids])

        _log('episode() → %d results' % len(results))
        return results
