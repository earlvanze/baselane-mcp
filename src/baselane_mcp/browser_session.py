"""Read-only session checks against an existing local browser or connector."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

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


def check_browser_session():
    """Reuse a local Baselane tab for a fixed read-only authentication check."""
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
    if not pages:
        return {'status': 'unverified', 'reason': 'no_baselane_tab'}
    eligible = [(target, url) for target, url in pages if not url.path.lower().startswith(('/login', '/signin'))]
    if not eligible:
        return {'status': 'unverified', 'reason': 'login_page'}
    target_id = eligible[0][0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        return {'status': 'unverified', 'reason': 'invalid_browser_target'}

    # The expression returns a boolean only: account records and credentials never leave the browser.
    payload = json.dumps(_account_query(), separators=(',', ':'))
    expression = "(async () => { try { const validPage = () => location.origin === 'https://app.baselane.com' && !/^\\/(login|signin)/i.test(location.pathname); if (!validPage()) return false; const r = await fetch('https://orchestration.baselane.com/graphql', {method:'POST', credentials:'include', headers:{'content-type':'application/json'}, body:JSON.stringify(" + payload + ")}); const j = await r.json(); return validPage() && r.ok && !j.errors && Array.isArray(j.data?.bankAccounts); } catch (_) { return false; } })()"
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as ws:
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
