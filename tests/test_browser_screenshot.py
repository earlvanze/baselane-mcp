import base64
import json
import unittest
from unittest.mock import patch

from baselane_mcp import browser_screenshot, server

PNG = b'\x89PNG\r\n\x1a\nsynthetic-image'
FRAME = {'frameTree': {'frame': {'id': 'frame', 'loaderId': 'load',
                                  'url': 'https://app.baselane.com/transactions'}}}


class Socket:
    def __init__(self, results):
        self.results = iter(results)
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def send(self, value):
        self.requests.append(json.loads(value))

    def recv(self, timeout=None):
        return json.dumps(next(self.results))


def response(identifier, result):
    return {'id': identifier, 'result': result}


class BrowserScreenshotTests(unittest.TestCase):
    def capture(self, before=FRAME, after=FRAME, image=PNG):
        sock = Socket([response(1, before), response(2, {'data': base64.b64encode(image).decode()}),
                       response(3, after)])
        with patch.object(browser_screenshot, '_browser_target', return_value=(9222, 'tab')), \
             patch.object(browser_screenshot, 'connect', return_value=sock):
            result = browser_screenshot.capture_viewport()
        return result, sock.requests

    def test_captures_visible_viewport_and_checks_frame_identity(self):
        result, calls = self.capture()
        self.assertEqual(result, PNG)
        self.assertEqual([x['method'] for x in calls],
                         ['Page.getFrameTree', 'Page.captureScreenshot', 'Page.getFrameTree'])
        self.assertFalse(calls[1]['params']['captureBeyondViewport'])

    def test_navigation_or_bad_image_never_returns_capture(self):
        changed = {'frameTree': {'frame': {**FRAME['frameTree']['frame'], 'loaderId': 'new'}}}
        other = {'frameTree': {'frame': {**FRAME['frameTree']['frame'], 'url': 'https://example.com/'}}}
        for before, after, data in [(FRAME, changed, PNG), (FRAME, other, PNG), (other, FRAME, PNG),
                                     (FRAME, FRAME, b'not png')]:
            with self.subTest(before=before, after=after, data=data), self.assertRaises(RuntimeError):
                self.capture(before, after, data)

    def test_wrapper_selects_tab_and_returns_mcp_image(self):
        with patch.object(server, '_capture_browser_viewport', return_value=PNG) as capture:
            image = server.capture_browser_viewport('tab')
        capture.assert_called_once_with()
        self.assertEqual(image.data, PNG)
        self.assertEqual(image.to_image_content().mime_type, 'image/png')


class ScreenshotMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_returns_image_content(self):
        with patch.object(server, '_capture_browser_viewport', return_value=PNG):
            content = (await server.mcp.call_tool('capture_browser_viewport', {'target_id': 'tab'})).content
        self.assertEqual(content[0].type, 'image')
        self.assertEqual(content[0].mime_type, 'image/png')
        self.assertEqual(base64.b64decode(content[0].data), PNG)
