"""Capture the visible viewport of an existing Baselane tab."""
import base64
import json
import re
import time
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target

_MAX_BYTES = 5 * 1024 * 1024


def _frame(result):
    frame = result['frameTree']['frame']
    url = urlsplit(frame['url'])
    if (url.scheme != 'https' or url.hostname != 'app.baselane.com' or url.port not in (None, 443)
            or url.username is not None or url.password is not None
            or re.match(r'^/(login|signin)(/|$)', url.path, re.I)):
        raise ValueError('wrong page')
    if not all(isinstance(frame.get(key), str) and frame[key] for key in ('id', 'loaderId')):
        raise ValueError('missing frame identity')
    return frame['id'], frame['loaderId'], frame['url']


def capture_viewport():
    """Return PNG bytes after checking the top-level document before and after capture."""
    target = _browser_target()
    if isinstance(target, dict):
        raise ValueError(target.get('error', 'browser_unavailable'))
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=8 * 1024 * 1024, proxy=None) as ws:
            deadline = time.monotonic() + 15

            def call(identifier, method, params=None):
                ws.send(json.dumps({'id': identifier, 'method': method, 'params': params or {}}))
                while time.monotonic() < deadline:
                    message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                    if message.get('id') == identifier:
                        if 'error' in message or not isinstance(message.get('result'), dict):
                            raise ValueError('CDP request failed')
                        return message['result']
                raise TimeoutError()

            before = _frame(call(1, 'Page.getFrameTree'))
            result = call(2, 'Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': False})
            after = _frame(call(3, 'Page.getFrameTree'))
            if before != after:
                raise ValueError('page changed')
            encoded = result['data']
            if not isinstance(encoded, str) or len(encoded) > ((_MAX_BYTES + 2) // 3) * 4:
                raise ValueError('image too large')
            image = base64.b64decode(encoded, validate=True)
            if len(image) > _MAX_BYTES or not image.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('invalid image')
            return image
    except Exception:
        raise RuntimeError('browser screenshot unavailable or page changed') from None
