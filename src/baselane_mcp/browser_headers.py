"""Capture connector credentials from a local signed-in Chromium tab."""
import json
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.connector import _NoRedirect

_ALLOWED = {'cookie', 'authorization', 'x-firebase-appcheck', 'x-firebase-gmpid'}
_ENDPOINT = 'https://orchestration.baselane.com/graphql'
_VALID_PAGE = "location.origin === 'https://app.baselane.com' && !/^\\/(login|signin)/i.test(location.pathname)"


def _check_page(ws, message_id):
    ws.send(json.dumps({'id': message_id, 'method': 'Runtime.evaluate', 'params':
                        {'expression': _VALID_PAGE, 'returnByValue': True}}))
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
        if message.get('id') == message_id:
            result = message.get('result') or {}
            return not result.get('exceptionDetails') and (result.get('result') or {}).get('value') is True
    return False


def capture_browser_headers(port):
    """Reload one local Baselane tab and return only correlated auth headers in memory."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError('invalid debugging port')
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
        raw = response.read(1000001)
    if len(raw) > 1000000:
        raise ValueError('browser target list too large')
    targets = json.loads(raw)
    if not isinstance(targets, list):
        raise ValueError('invalid browser target list')
    eligible = []
    for target in targets:
        if not isinstance(target, dict) or target.get('type') != 'page':
            continue
        try:
            url = urlsplit(target.get('url') or '')
            if (url.scheme == 'https' and url.hostname == 'app.baselane.com' and
                    url.port in (None, 443) and not url.path.lower().startswith(('/login', '/signin'))):
                eligible.append(target)
        except ValueError:
            continue
    selected = _configured_target_id()
    if selected is not None:
        eligible = [page for page in eligible if page.get('id') == selected]
        if not eligible:
            raise ValueError('selected browser tab not found or ineligible')
    if len(eligible) != 1:
        raise ValueError('exactly one signed-in Baselane tab is required')
    target_id = eligible[0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        raise ValueError('invalid browser target')
    with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                 close_timeout=1, max_size=1000000, proxy=None) as ws:
        if not _check_page(ws, 1):
            raise ValueError('Baselane tab changed')
        ws.send(json.dumps({'id': 2, 'method': 'Network.enable'}))
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            if message.get('id') == 2:
                if 'error' in message:
                    raise ValueError('network observation unavailable')
                break
        else:
            raise ValueError('network observation unavailable')
        ws.send(json.dumps({'id': 3, 'method': 'Page.reload'}))
        requests, headers, redirected = {}, {}, set()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            if message.get('id') == 3 and 'error' in message:
                raise ValueError('browser reload failed')
            params = message.get('params') or {}
            request_id = params.get('requestId')
            if not isinstance(request_id, str):
                continue
            if message.get('method') == 'Network.requestWillBeSent' and 'redirectResponse' in params:
                redirected.add(request_id)
                requests.pop(request_id, None)
                headers.pop(request_id, None)
            if len(redirected) > 2000:
                raise ValueError('too many browser requests')
            if request_id in redirected:
                continue
            if message.get('method') == 'Network.requestWillBeSent':
                request = params.get('request') or {}
                requests[request_id] = (request.get('url', '').split('?', 1)[0], request.get('method'))
            elif message.get('method') == 'Network.requestWillBeSentExtraInfo':
                values = params.get('headers') or {}
                headers[request_id] = {key.lower(): value for key, value in values.items()
                                       if isinstance(key, str) and key.lower() in _ALLOWED and isinstance(value, str)}
            if len(requests) > 2000 or len(headers) > 2000:
                raise ValueError('too many browser requests')
            found = headers.get(request_id, {})
            if (requests.get(request_id) == (_ENDPOINT, 'POST') and found.get('x-firebase-appcheck') and
                    (found.get('cookie') or found.get('authorization'))):
                if not _check_page(ws, 4):
                    raise ValueError('Baselane tab changed')
                return found
    raise ValueError('session headers unavailable')
