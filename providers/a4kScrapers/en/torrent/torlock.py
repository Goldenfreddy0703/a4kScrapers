# -*- coding: utf-8 -*-

import re
import xml.etree.ElementTree as ET

from providerModules.a4kScrapers import core
from providerModules.a4kScrapers.polite import PoliteRequest

# Torlock: public Torznab (RSS/XML) search endpoint (ported from POV 6.10.20). The HTML pages sit
# behind Cloudflare, the /torznab/api route does not. Each <item> carries the info hash and seeders
# as torznab:attr entries and the size in bytes in <size>.
_TORZNAB_NS = {'torznab': 'http://torznab.com/schemas/2015/feed'}


class sources(core.DefaultSources):
    def __init__(self, *args, **kwargs):
        # torlock.com robots.txt: Request-rate 1 (one a second), and only a few per lookup
        super(sources, self).__init__(__name__, *args, request=PoliteRequest(
            'torlock', max_requests=3, min_gap=1.0, stop_codes=(403, 429)), **kwargs)
        self._request.cancel_token = self._cancellation_token

    # Only three requests go out, so keep the wordings that found the most when measured and
    # skip "Season", "Season N", "Batch", the quoted "- NN", and SxxExx for anime that is also
    # searched by its episode number. "Season" wordings do add some releases; that is the cost.
    _anime_numbered = False

    def episode(self, simple_info, all_info, **kwargs):
        self._anime_numbered = bool(simple_info.get('isanime')) and not simple_info.get('is_airing')
        return super(sources, self).episode(simple_info, all_info, **kwargs)

    def _search_request(self, url, query):
        text = query.decode('utf-8') if isinstance(query, bytes) else query
        if re.search(r' (Season( \d+)?|Batch|"- \d+")$', text) or (
                self._anime_numbered and re.search(r' S\d+E\d+$', text)):
            self._request.exc_msg = ''
            return None
        if not query:
            return []
        response = self._request.get((url.base + url.search) % core.quote_plus(query))
        if response is None or response.status_code != 200:
            return None
        try:
            root = ET.fromstring(response.text)
        except Exception:
            return None

        results = []
        for item in root.iter('item'):
            try:
                attrs = {}
                for attr in item.findall('torznab:attr', _TORZNAB_NS):
                    attrs[attr.get('name')] = attr.get('value')
                infohash = attrs.get('infohash') or ''
                if len(infohash) != 40:
                    continue
                results.append({
                    'title': item.find('title').text or '',
                    'hash': infohash.upper(),
                    'size_mb': int(int(item.find('size').text or 0) / 1048576),
                    'seeds': int(attrs.get('seeders') or 0),
                })
            except Exception:
                continue
        return results

    def _soup_filter(self, response):
        return response

    def _title_filter(self, el):
        return el.get('title', '')

    def _info(self, el, url, torrent):
        torrent['hash'] = el.get('hash', '')
        torrent['size'] = el.get('size_mb', 0)
        torrent['seeds'] = el.get('seeds', 0)
        return torrent
