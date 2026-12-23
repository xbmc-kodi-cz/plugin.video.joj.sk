# -*- coding: UTF-8 -*-
# /*
# *      Copyright (C) 2013 Maros Ondrasek
# *                    2022 Jastrab
# *
# *
# *  This Program is free software; you can redistribute it and/or modify
# *  it under the terms of the GNU General Public License as published by
# *  the Free Software Foundation; either version 2, or (at your option)
# *  any later version.
# *
# *  This Program is distributed in the hope that it will be useful,
# *  but WITHOUT ANY WARRANTY; without even the implied warranty of
# *  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# *  GNU General Public License for more details.
# *
# *  You should have received a copy of the GNU General Public License
# *  along with this program; see the file COPYING.  If not, write to
# *  the Free Software Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.
# *  http://www.gnu.org/copyleft/gpl.html
# *
# */

import html
import json
import re
import unicodedata
import urllib.error
import urllib.request

from http import cookiejar

import util
from provider import ContentProvider, ResolveException


BASE_URL = 'https://www.joj.sk/'
LIVE_URL = BASE_URL + 'live/1-JOJ'
SHOWS_URL = BASE_URL + 'relacie'
SOURCE_URL = 'https://europe-west3-tivio-production.cloudfunctions.net/getSourceUrl'


VIDEO_GONE = 'JOJ toto video už na serveri nemá.'


class JojException(ResolveException):
    """stream.resolver reads the text from the `message` attribute"""

    def __init__(self, message):
        ResolveException.__init__(self, message)
        self.message = message


def _text(data):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', data))).strip()


def _normalize(text):
    text = unicodedata.normalize('NFKD', text.lower())
    return ''.join(c for c in text if not unicodedata.combining(c))


def _is_gone(url):
    req = urllib.request.Request(url, headers={'User-Agent': util.UA}, method='HEAD')
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except urllib.error.HTTPError as e:
        return e.code in (404, 410)
    except OSError:
        # let the player try
        pass
    return False


def _seconds(text):
    """'1 hodina 59 minút' -> 7140"""
    units = {'h': 3600, 'm': 60, 's': 1}
    return sum(int(num) * units[unit] for num, unit in re.findall(r'(\d+)\s*([hms])', text.lower()))


class JojContentProvider(ContentProvider):

    def __init__(self, username=None, password=None, filter=None):
        ContentProvider.__init__(self, 'joj.sk', BASE_URL, username, password, filter)
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookiejar.LWPCookieJar()))
        urllib.request.install_opener(opener)
        self.hide_premium = False
        self.only_premium = False

    def capabilities(self):
        return ['categories', 'resolve', 'search', '!download']

    def categories(self):
        result = [self.dir_item('Relácie A-Z', SHOWS_URL)]
        try:
            channels = self.liveInfo(LIVE_URL)[0]
        except Exception as e:
            # the archive must stay reachable even if the live page changes
            util.error('joj.sk: live channels failed: %r' % e)
            channels = {}
        for data in channels.values():
            item = self.video_item()
            item['title'] = data['title'] + ' [COLOR FFFFFF80](LIVE)[/COLOR]'
            item['img'] = data['img']
            item['url'] = data['url']
            result.append(item)
        return result

    def search(self, keyword):
        words = _normalize(keyword).split()
        if not words or keyword == '#':
            return []
        return [i for i in self.list_shows() if all(w in _normalize(i['title']) for w in words)]

    def list(self, url):
        url = html.unescape(url)
        if '/epizody' in url:
            return self.list_episodes(url)
        return self.list_shows()

    def list_shows(self):
        result = []
        data = util.request(SHOWS_URL)
        for url, body in re.findall(r'<a v-if="filteredRecord[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', data, re.DOTALL):
            item = self.dir_item(_text(body), url + '/epizody')
            img = re.search(r'<img[^>]+?src="([^"]+)"', body, re.DOTALL)
            if img:
                item['img'] = img.group(1).replace('/r150x230n/', '/r600x920n/')
            result.append(item)
        return result

    def list_episodes(self, url):
        data = util.request(url)
        if 'season=' not in url and '/strana-' not in url:
            seasons = []
            for title, season_url in re.findall(r"label: '([^']*)', href: '([^']*order=desc[^']*)'", data):
                # the sort order menu uses the same markup
                if title != 'Najnovšie':
                    seasons.append(self.dir_item(html.unescape(title), html.unescape(season_url)))
            if len(seasons) > 1:
                return seasons

        result = []
        hidden = 0
        start = data.find('id="episodes_box"')
        if start < 0:
            return result
        data = data[start:]
        end = data.find('id="megabanner"')
        if end > 0:
            data = data[:end]
        for link, body in re.findall(r'<a href="([^"]+)" class="group"[^>]*>(.*?)</a>', data, re.DOTALL):
            item = self._episode(html.unescape(link), body)
            if not item:
                continue
            if self.hide_premium and item['premium']:
                hidden += 1
                continue
            result.append(item)
        self.only_premium = hidden > 0 and not result

        page = re.search(r'/strana-(\d+)', url)
        page = int(page.group(1)) if page else 1
        next_url = re.search(r'href="([^"]*/strana-%d(?:\?[^"]*)?)"' % (page + 1), data)
        if next_url:
            result.append(self.dir_item(url=html.unescape(next_url.group(1)), type='next'))
        return result

    def _episode(self, url, body):
        if '/player/' not in url and '/epizoda/' not in url:
            return None
        item = self.video_item(url)
        name = re.search(r'<p class="joj-h4[^>]*>(.*?)</p>', body, re.DOTALL)
        subtitle = re.search(r'<p class="joj-description-12[^>]*>(.*?)</p>', body, re.DOTALL)
        info = re.search(r'<div class="joj-description-14[^>]*>(.*?)</div>', body, re.DOTALL)
        length = re.search(r'<span class="joj-description-11[^>]*>(.*?)</span>', body, re.DOTALL)
        img = re.search(r'<img[^>]+?src="([^"]+)"', body, re.DOTALL)

        title = ' - '.join(t for t in (_text(m.group(1)) for m in (name, subtitle) if m) if t)
        item['title'] = title or 'Epizóda'
        if info:
            date = _text(info.group(1)).split('•')[-1].strip()
            if date:
                item['title'] += ' [COLOR FFB2D4F5](%s)[/COLOR]' % date
        item['premium'] = 'Premium na' in _text(body)
        if item['premium']:
            item['title'] = '[COLOR FF808080]%s[/COLOR] [Premium]' % re.sub(r'\[/?COLOR[^\]]*\]', '', item['title'])
        if length and _seconds(_text(length.group(1))):
            item['duration'] = _seconds(_text(length.group(1)))
        if img:
            item['img'] = img.group(1).replace('/r310x180n/', '/r640x360n/')
        return item

    def liveInfo(self, url):
        data = util.request(url)
        reg_live = '<joj-live-player data-component-name="LivePlayerPlugin" :data=\'(?P<live>.*?)\'></joj-live-player>'
        s = re.search(reg_live, data)
        data_new = {}
        data_new2 = {}
        if s:
            a = s.group('live')
            json_string = a.replace("&#123;", "{").replace("&#125;", "}").replace("&quot;", '"')
            for channel in json.loads(json_string).get('channels'):
                if channel.get('is_premium') == False:
                    title         = channel.get('name')
                    img           = channel.get('images')[0].get('url')
                    url           = channel.get('live_url')
                    livestream_id = channel.get('livestream_id')
                    desc          = None
                    data_new[title] = {'img': img, 'title': title, 'desc': desc, 'url': url, 'livestream_id': livestream_id}
                    data_new2[url]  = {'img': img, 'title': title, 'desc': desc, 'url': url, 'livestream_id': livestream_id}

        return data_new, data_new2

    def getSourceUrl(self, source_id, document_type):
        # HLS only: with live DASH inputstream.adaptive asks for segments that do not exist yet
        # and the CDN then keeps returning the cached 404
        capabilities = [{'codec': 'h264', 'protocol': 'hls', 'encryption': 'none'}]
        data = {'data': {'id': source_id, 'documentType': document_type, 'capabilities': capabilities}}
        req = urllib.request.Request(SOURCE_URL, data=json.dumps(data).encode('utf-8'),
                                     headers={'Content-Type': 'application/json',
                                              # episodes return 503 for the default Python user agent
                                              'User-Agent': util.UA})
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.loads(response.read().decode('utf-8'))['result']['url']
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise JojException('Video je dostupné len pre predplatiteľov JOJ Play.')
            if e.code == 404:
                # joj.sk still lists some episodes that were removed from JOJ Play
                raise JojException(VIDEO_GONE)
            raise JojException('JOJ Play vrátil chybu %d.' % e.code)
        except (OSError, ValueError, KeyError, TypeError) as e:
            util.error('joj.sk: source url failed: %r' % e)
            raise JojException('Nepodarilo sa získať adresu videa.')

    def resolve(self, item, captcha_cb=None, select_cb=None):
        url = item['url']
        if '/live/' in url:
            channel = self.liveInfo(url)[1].get(url)
            if not channel:
                raise JojException('Kanál práve nie je dostupný.')
            result = [self.video_item(self.getSourceUrl(channel['livestream_id'], 'tvChannel'),
                                      channel['img'])]
        elif '/player/' in url:
            video_id = re.search(r'/player/([^/?]+)', url).group(1)
            result = [self.video_item(self.getSourceUrl(video_id, 'video'))]
        else:
            result = self._resolve_embed(url)
        if select_cb and len(result) > 1:
            return select_cb(result)
        return result[0]

    def _resolve_embed(self, url):
        embed = re.search(r'https://media\.joj\.sk/embed/[^"&?\s]+', util.request(url))
        if not embed:
            raise JojException('Na stránke sa nenašlo video.')
        player = util.request(embed.group(0), headers={'Referer': BASE_URL})
        src = re.search(r'var src = \{(.+?)\};', player, re.DOTALL)
        src = src.group(1) if src else ''
        result = []
        for link in re.findall(r'"(https?://[^"]+\.mp4)"', src):
            quality = re.search(r'-(\d+p)\.mp4$', link)
            result.append(self.video_item(link, quality=quality.group(1) if quality else '???'))
        # best quality first, stream.resolver relies on the order
        result.sort(key=lambda i: int(i['quality'].rstrip('p')) if i['quality'] != '???' else 0, reverse=True)
        hls = re.search(r'"hls":\s*"([^"]+)"', src)
        if not result and not hls:
            raise JojException('Nepodarilo sa získať adresu videa.')
        # joj.sk still lists some episodes whose files were removed
        result = [i for i in result if not _is_gone(i['url'])]
        if not result and hls and not _is_gone(hls.group(1)):
            result.append(self.video_item(hls.group(1)))
        if not result:
            raise JojException(VIDEO_GONE)
        return result
