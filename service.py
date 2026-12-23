# -*- coding: UTF-8 -*-
import os
import sys
import threading

import xbmc
import xbmcgui

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))
from liveproxy import LiveProxy

if __name__ == '__main__':
    window = xbmcgui.Window(10000)
    server = LiveProxy()
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()
    window.setProperty('plugin.video.joj.sk.port', str(server.server_address[1]))
    xbmc.Monitor().waitForAbort()
    window.clearProperty('plugin.video.joj.sk.port')
    server.shutdown()
    server.server_close()
