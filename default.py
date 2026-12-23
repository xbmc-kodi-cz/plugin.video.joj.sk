# -*- coding: UTF-8 -*-
#/*
# *      Copyright (C) 2013 Maros Ondrasek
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
import os
import re
import sys
sys.path.append( os.path.join ( os.path.dirname(__file__),'resources','lib') )
import joj
import liveproxy
import xbmcprovider,xbmcaddon,xbmcutil,xbmc,xbmcgui,xbmcplugin
import util
import traceback

__scriptid__   = 'plugin.video.joj.sk'
__scriptname__ = 'joj.sk'
__addon__      = xbmcaddon.Addon(id=__scriptid__)
__language__   = __addon__.getLocalizedString

settings = {'downloads':__addon__.getSetting('downloads'),'quality':__addon__.getSetting('quality')}
params = util.params()
if params=={}:
    xbmcutil.init_usage_reporting(__scriptid__)
provider = joj.JojContentProvider()
provider.hide_premium = __addon__.getSetting('hide_premium') != 'false'

class XBMCJojContentProvider(xbmcprovider.XBMCMultiResolverContentProvider):
    def list(self, items):
        xbmcprovider.XBMCMultiResolverContentProvider.list(self, items)
        if self.provider.only_premium:
            xbmcgui.Dialog().notification(__scriptname__, __language__(30058), xbmcgui.NOTIFICATION_INFO)

    def play(self, item):
        stream = self.resolve(item['url'])
        if not stream:
            xbmcplugin.setResolvedUrl(int(sys.argv[1]), False, xbmcgui.ListItem())
            return
        port = xbmcgui.Window(10000).getProperty('plugin.video.joj.sk.port')
        if '/live/' in item['url'] and port and liveproxy.is_supported(stream['url']):
            stream['url'] = liveproxy.proxy_url(int(port), stream['url'])
        li = xbmcgui.ListItem(path=stream['url'])
        if '.m3u8' in stream['url']:
            li.setMimeType('application/vnd.apple.mpegurl')
            li.setContentLookup(False)
            li.setProperty('inputstream', 'inputstream.adaptive')
            version = re.match(r'\d+', xbmc.getInfoLabel('System.BuildVersion'))
            if version and int(version.group(0)) < 21:
                li.setProperty('inputstream.adaptive.manifest_type', 'hls')
        xbmcplugin.setResolvedUrl(int(sys.argv[1]), True, li)


XBMCJojContentProvider(provider,settings,__addon__).run(params)
