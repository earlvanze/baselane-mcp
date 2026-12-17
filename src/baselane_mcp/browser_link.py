"""Inspect the same-origin path of one visible browser link."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_field_value import _SCRIPT as _FIELD_SCRIPT

# Use the same visible-control ordering as inventory and other browser tools.
_SCRIPT = _FIELD_SCRIPT[:_FIELD_SCRIPT.index(' const el = controls[CONTROL_INDEX];')] + r''' const el = controls[CONTROL_INDEX];
 if (!el) return {error:'control_not_found'};
 if (el.tagName !== 'A' || !el.hasAttribute('href')) return {error:'not_link'};
 let url;
 try { url = new URL(el.getAttribute('href'), location.href); } catch (_) { return {error:'invalid_link'}; }
 if (url.origin !== 'https://app.baselane.com' || url.username || url.password) return {error:'external_link'};
 const path = url.pathname;
 if (!path.startsWith('/') || path.startsWith('//') || path.length > 2048 || path.includes('\\')) return {error:'unsupported_path'};
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', index:CONTROL_INDEX, path, has_query:!!url.search, has_fragment:!!url.hash};
})()'''


def inspect_browser_link_path(index):
    """Return a visible link's path without query or fragment contents."""
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be an integer between 0 and one billion')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': _SCRIPT.replace('CONTROL_INDEX', str(index)), 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if set(value) == {'error'} and value['error'] in ('wrong_page', 'control_not_found', 'not_link', 'invalid_link', 'external_link', 'unsupported_path'):
                    return value
                if (set(value) == {'status', 'index', 'path', 'has_query', 'has_fragment'}
                    and value['status'] == 'ok' and type(value['index']) is int and value['index'] == index
                    and isinstance(value['path'], str) and 1 <= len(value['path']) <= 2048
                    and value['path'].startswith('/') and not value['path'].startswith('//')
                    and not any(c in value['path'] for c in ('?', '#', '\\'))
                    and not any(ord(c) < 32 or ord(c) == 127 for c in value['path'])
                    and type(value['has_query']) is bool and type(value['has_fragment']) is bool):
                    return {**value, 'note': 'The path may be private and untrusted; query and fragment contents are omitted. Control indexes can shift.'}
                break
    except Exception:
        pass
    return {'error':'browser_request_failed'}
