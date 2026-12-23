# -*- coding: UTF-8 -*-
"""Local proxy for live HLS playlists.

JOJ live playlists now and then announce segments that are not on the CDN yet.
inputstream.adaptive gives up after ten 404 responses and ends the playback, so
the proxy only passes on the segments that really exist. Only playlists go
through the proxy, video and audio are downloaded directly from the CDN.
"""

import base64
import re
import threading
import urllib.error
import urllib.request

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlparse

UA = 'Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0'
ALLOWED_HOST = '.tivio.studio'
TIMEOUT = 5
MAX_CHECKED = 15
SEGMENT_TAGS = ('#EXTINF', '#EXT-X-BYTERANGE', '#EXT-X-GAP')


def is_supported(url):
    parsed = urlparse(url)
    return parsed.scheme == 'https' and (parsed.hostname or '').endswith(ALLOWED_HOST)


def proxy_url(port, url):
    return 'http://127.0.0.1:%d/%s.m3u8' % (port, base64.urlsafe_b64encode(url.encode('utf-8')).decode('ascii'))


def _original_url(path):
    match = re.match(r'^/([\w=-]+)\.m3u8$', path)
    if not match:
        return None
    try:
        url = base64.urlsafe_b64decode(match.group(1)).decode('utf-8')
    except ValueError:
        return None
    return url if is_supported(url) else None


class LiveProxy(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0):
        ThreadingHTTPServer.__init__(self, ('127.0.0.1', port), _Handler)
        self._available = {}
        self._lock = threading.Lock()

    def fetch(self, url):
        req = urllib.request.Request(url, headers={'User-Agent': UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return response.read().decode('utf-8')

    def exists(self, url):
        req = urllib.request.Request(url, headers={'User-Agent': UA}, method='HEAD')
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT):
                return True
        except urllib.error.HTTPError as e:
            return e.code not in (404, 410)
        except OSError:
            # not a missing segment, let the player try
            return True

    def playlist(self, url):
        data = self.fetch(url)
        if '#EXT-X-STREAM-INF' in data:
            return self._master(url, data)
        return self._media(url, data)

    def _master(self, url, data):
        def target(link):
            link = urljoin(url, link)
            return proxy_url(self.server_address[1], link) if is_supported(link) else link

        lines = []
        for line in data.splitlines():
            if line.startswith('#'):
                line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % target(m.group(1)), line)
            elif line.strip():
                line = target(line.strip())
            lines.append(line)
        return '\n'.join(lines) + '\n'

    def _media(self, url, data):
        head, segments, tags = [], [], []
        for line in data.splitlines():
            line = line.strip()
            if not line:
                continue
            if not line.startswith('#'):
                segments.append((tags, urljoin(url, line)))
                tags = []
                continue
            line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % urljoin(url, m.group(1)), line)
            if segments or tags or line.startswith(SEGMENT_TAGS):
                tags.append(line)
            else:
                head.append(line)
        if not segments:
            return data

        available = self._check(url, [segment[1] for segment in segments])
        # A missing segment normally shows up within seconds, so the playlist ends before it.
        # If it is still missing when it gets near the start of the window, continue after it.
        start = 0
        for i in range(len(segments) // 3 + 1):
            if not available[i]:
                start = i + 1
        end = start
        while end < len(segments) and available[end]:
            end += 1
        if end == start:
            raise OSError('no segment is available')

        if start:
            skipped = sum(float(m.group(1)) for m in re.finditer(r'#EXTINF:([\d.]+)', '\n'.join(
                tag for segment in segments[:start] for tag in segment[0])))
            head = [self._shift(line, start, skipped) for line in head]
        lines = head + [line for segment in segments[start:end] for line in segment[0] + [segment[1]]]
        if end == len(segments):
            lines += tags
        return '\n'.join(lines) + '\n'

    @staticmethod
    def _shift(line, count, seconds):
        name, _, value = line.partition(':')
        if name == '#EXT-X-MEDIA-SEQUENCE':
            return '%s:%d' % (name, int(value) + count)
        if name == '#EXT-X-PROGRAM-DATE-TIME':
            try:
                time = datetime.strptime(value, '%Y-%m-%dT%H:%M:%S.%fZ') + timedelta(seconds=seconds)
            except ValueError:
                return line
            return '%s:%s.%03dZ' % (name, time.strftime('%Y-%m-%dT%H:%M:%S'), time.microsecond // 1000)
        return line

    def _check(self, url, urls):
        """Return the availability of the segments, only the newest unknown ones are requested"""
        # the path contains a token that changes with every request, the file name does not
        names = [u.split('?')[0].rsplit('/', 1)[-1] for u in urls]
        with self._lock:
            known = set(self._available.get(url, ()))
        known.update(names[:-MAX_CHECKED])
        unknown = [(name, u) for name, u in zip(names, urls) if name not in known]
        if unknown:
            with ThreadPoolExecutor(5) as executor:
                found = executor.map(lambda item: self.exists(item[1]), unknown)
                known.update(name for (name, _), ok in zip(unknown, found) if ok)
        with self._lock:
            if len(self._available) > 20:
                self._available.clear()
            self._available[url] = known.intersection(names)
        return [name in known for name in names]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _reply(self, status, body=b''):
        self.send_response(status)
        self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_GET(self):
        url = _original_url(self.path)
        if not url:
            return self._reply(404)
        try:
            body = self.server.playlist(url).encode('utf-8')
        except urllib.error.HTTPError as e:
            return self._reply(e.code)
        except (OSError, ValueError, IndexError):
            return self._reply(502)
        self._reply(200, body)

    do_HEAD = do_GET

    def log_message(self, *args):
        pass
