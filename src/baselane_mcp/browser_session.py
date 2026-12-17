"""Read-only session checks against an existing local browser or connector."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.connector import Connector, _NoRedirect
def _account_query():
    return {'operationName': 'BankAccountsActive',
            'variables': {'isConnectedAccount': True, 'accountStatus': 'Open'},
            'query': 'query BankAccountsActive($isConnectedAccount: Boolean, $accountStatus: BankAccountStatus) { bankAccounts(input: {isConnectedAccount: $isConnectedAccount, accountStatus: $accountStatus}) { id } }'}


def _account_query_succeeded(result):
    return (isinstance(result, dict) and not result.get('errors') and
            isinstance(result.get('data'), dict) and isinstance(result['data'].get('bankAccounts'), list))


def verify_connector_authentication():
    """Check the configured session through a fixed read-only GraphQL query."""
    try:
        result = Connector.from_environment()._request(_account_query())
        if not _account_query_succeeded(result):
            raise ValueError('incomplete response')
    except Exception:
        return {'status': 'unverified', 'reason': 'connector_request_failed'}
    return {'status': 'verified', 'method': 'connector_read_only_query'}


def _capture_appcheck_after_reload(ws):
    """Capture only the App Check header from this tab's Baselane GraphQL traffic."""
    ws.send(json.dumps({'id': 10, 'method': 'Network.enable'}))
    deadline = time.monotonic() + 8
    while True:
        message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
        if message.get('id') == 10:
            if 'error' in message:
                return None
            break
        if time.monotonic() >= deadline:
            return None
    ws.send(json.dumps({'id': 11, 'method': 'Page.reload'}))
    requests, headers, redirected = {}, {}, set()
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
        if message.get('id') == 11 and 'error' in message:
            return None
        params = message.get('params') or {}
        request_id = params.get('requestId')
        if not isinstance(request_id, str):
            continue
        if message.get('method') == 'Network.requestWillBeSent' and 'redirectResponse' in params:
            redirected.add(request_id)
            requests.pop(request_id, None)
            headers.pop(request_id, None)
        if len(redirected) > 2000:
            return None
        if request_id in redirected:
            continue
        if message.get('method') == 'Network.requestWillBeSent':
            request = params.get('request') or {}
            requests[request_id] = (request.get('url', '').split('?', 1)[0], request.get('method'))
        elif message.get('method') == 'Network.requestWillBeSentExtraInfo':
            values = params.get('headers') or {}
            headers[request_id] = next((v for k, v in values.items() if isinstance(k, str) and k.lower() == 'x-firebase-appcheck'), None)
        if len(requests) > 2000 or len(headers) > 2000:
            return None
        if requests.get(request_id) == ('https://orchestration.baselane.com/graphql', 'POST'):
            token = headers.get(request_id)
            if isinstance(token, str) and 0 < len(token) <= 32768 and all(32 <= ord(c) < 127 for c in token):
                return token
    return None


def check_browser_session(refresh: bool = False):
    """Reuse a local Baselane tab for a fixed read-only authentication check."""
    if not isinstance(refresh, bool):
        raise ValueError('refresh must be a boolean')
    try:
        port = int(os.environ.get('BASELANE_CDP_PORT', '9222'))
        if not 1 <= port <= 65535:
            raise ValueError('port out of range')
    except ValueError:
        return {'status': 'unverified', 'reason': 'invalid_cdp_port'}
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
            raw = response.read(1000001)
        if len(raw) > 1000000:
            raise ValueError('target list too large')
        targets = json.loads(raw)
        if not isinstance(targets, list):
            raise ValueError('invalid target list')
    except Exception:
        return {'status': 'unverified', 'reason': 'browser_unavailable'}

    pages = []
    for target in targets:
        if not isinstance(target, dict) or target.get('type') != 'page':
            continue
        try:
            url = urlsplit(target.get('url') or '')
            if url.scheme == 'https' and url.hostname == 'app.baselane.com' and url.port in (None, 443):
                pages.append((target, url))
        except ValueError:
            continue
    try:
        selected = _configured_target_id()
    except ValueError:
        return {'status': 'unverified', 'reason': 'invalid_cdp_target_id'}
    if selected is not None:
        pages = [(target, url) for target, url in pages if target.get('id') == selected]
        if len(pages) != 1 or pages[0][1].path.lower().startswith(('/login', '/signin')):
            return {'status': 'unverified', 'reason': 'selected_browser_tab_not_found'}
    if not pages:
        return {'status': 'unverified', 'reason': 'no_baselane_tab'}
    eligible = [(target, url) for target, url in pages if not url.path.lower().startswith(('/login', '/signin'))]
    if not eligible:
        return {'status': 'unverified', 'reason': 'login_page'}
    target_id = eligible[0][0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        return {'status': 'unverified', 'reason': 'invalid_browser_target'}

    payload = json.dumps(_account_query(), separators=(',', ':'))
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as ws:
            try:
                token = _capture_appcheck_after_reload(ws) if refresh else None
            except TimeoutError:
                token = None
            if refresh and not token:
                return {'status': 'unverified', 'reason': 'browser_appcheck_unavailable'}
            headers = {'content-type': 'application/json'}
            if token:
                headers['x-firebase-appcheck'] = token
            # Only a boolean leaves the evaluated page; the optional token stays in memory.
            expression = "(async () => { try { const validPage = () => location.origin === 'https://app.baselane.com' && !/^\\/(login|signin)/i.test(location.pathname); if (!validPage()) return false; const r = await fetch('https://orchestration.baselane.com/graphql', {method:'POST', credentials:'include', headers:" + json.dumps(headers) + ", body:JSON.stringify(" + payload + ")}); const j = await r.json(); return validPage() && r.ok && !j.errors && Array.isArray(j.data?.bankAccounts); } catch (_) { return false; } })()"
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {'expression': expression, 'awaitPromise': True, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') == 1:
                    result = message.get('result') or {}
                    if not result.get('exceptionDetails') and (result.get('result') or {}).get('value') is True:
                        return {'status': 'verified', 'method': 'browser_read_only_query'}
                    break
    except Exception:
        pass
    return {'status': 'unverified', 'reason': 'browser_query_failed'}
