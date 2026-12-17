"""Navigate an existing local browser tab to a known Baselane section."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target

_DESTINATIONS = {
    'dashboard': 'https://app.baselane.com/dashboard',
    'cards': 'https://app.baselane.com/banking/cards',
    'rent': 'https://app.baselane.com/leases',
    'payments': 'https://app.baselane.com/leases',
    'lease_agreements': 'https://app.baselane.com/lease_agreement',
    'tenants': 'https://app.baselane.com/tenants',
    'loans': 'https://app.baselane.com/loans',
    'statements': 'https://app.baselane.com/banking/statements',
    'transactions': 'https://app.baselane.com/transactions',
    'reports': 'https://app.baselane.com/cashflow',
    'tax_center': 'https://app.baselane.com/tax-center',
}


def navigate_browser_section(section, confirm=False):
    """Request a fixed navigation; it can discard unsaved browser work."""
    if not isinstance(section, str) or section not in _DESTINATIONS:
        raise ValueError('section must be one of: ' + ', '.join(_DESTINATIONS))
    if confirm is not True:
        raise ValueError('explicit confirmation is required to navigate the browser tab')
    result = _navigate(_DESTINATIONS[section])
    if result.get('status') == 'requested':
        result['section'] = section
    return result


def navigate_browser_path(path, confirm=False):
    """Request a same-origin path; it can discard unsaved browser work."""
    if (not isinstance(path, str) or not 1 <= len(path) <= 2048 or not path.startswith('/')
            or path.startswith('//') or '\\' in path or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        raise ValueError('path must be an absolute Baselane-relative path without control characters or backslashes')
    if confirm is not True:
        raise ValueError('explicit confirmation is required to navigate the browser tab')
    return _navigate('https://app.baselane.com' + path)


def _navigate(url):
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    destination = json.dumps(url)
    expression = ("(() => { if (location.origin !== 'https://app.baselane.com' || "
                  "/^\\/(login|signin)(\\/|$)/i.test(location.pathname)) "
                  "return {error:'wrong_page'}; "
                  "location.assign(" + destination + "); return {status:'requested'}; })()")
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': expression, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if not result.get('exceptionDetails') and value == {'error': 'wrong_page'}:
                    return value
                if not result.get('exceptionDetails') and value == {'status': 'requested'}:
                    return {'status': 'requested',
                            'note': 'Navigation was requested; the destination and sign-in state have not been verified.'}
                break
    except Exception:
        pass
    return {'error': 'navigation_unconfirmed',
            'note': 'The browser may have navigated; inspect it before retrying.'}
