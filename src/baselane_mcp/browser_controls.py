"""Inventory visible controls in an existing local Baselane browser tab."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.connector import _NoRedirect

_SCRIPT = r'''(() => {
 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const visible = el => {
   const style = getComputedStyle(el);
   return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none';
 };
 const nodes = [...document.querySelectorAll('button, a[href], input, select, textarea, [role="button"]')]
   .filter(el => visible(el) && !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
     !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase())));
 if (nodes.length > 200) return {error:'too_many_controls'};
 const controls = nodes.map(el => {
   const tag = el.tagName.toLowerCase();
   const kind = tag === 'input' ? 'input:' + (el.type || 'text').toLowerCase() : tag;
   const label = (el.getAttribute('aria-label') || (el.labels && [...el.labels].map(x => x.innerText).join(' ')) ||
     (['button', 'a'].includes(tag) || el.getAttribute('role') === 'button' ? el.innerText : '') || '')
       .replace(/\s+/g, ' ').trim().slice(0, 300);
   return {kind, label, disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', controls};
})()'''


def inspect_browser_controls():
    """List visible controls; labels may contain private account information."""
    try:
        port = int(os.environ.get('BASELANE_CDP_PORT', '9222'))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        return {'error': 'invalid_cdp_port'}
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
            raw = response.read(1000001)
        if len(raw) > 1000000:
            raise ValueError()
        targets = json.loads(raw)
        if not isinstance(targets, list):
            raise ValueError()
    except Exception:
        return {'error': 'browser_unavailable'}
    pages = []
    for target in targets:
        try:
            if not isinstance(target, dict) or target.get('type') != 'page':
                continue
            url = urlsplit(target.get('url') or '')
            if (url.scheme == 'https' and url.hostname == 'app.baselane.com' and url.port in (None, 443)
                    and not re.match(r'^/(login|signin)(/|$)', url.path, re.I)):
                pages.append(target)
        except ValueError:
            continue
    if not pages:
        return {'error': 'no_baselane_tab'}
    if len(pages) != 1:
        return {'error': 'multiple_baselane_tabs'}
    target_id = pages[0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        return {'error': 'invalid_browser_target'}
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': _SCRIPT, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') in ('wrong_page', 'too_many_controls'):
                    return {'error': value['error']}
                rows = value.get('controls')
                if (value.get('status') == 'ok' and isinstance(rows, list) and len(rows) <= 200
                        and all(isinstance(row, dict) and set(row) == {'kind', 'label', 'disabled'}
                                and isinstance(row['kind'], str) and len(row['kind']) <= 80
                                and isinstance(row['label'], str) and len(row['label']) <= 300
                                and type(row['disabled']) is bool for row in rows)):
                    return {'status': 'ok', 'controls': rows,
                            'note': 'Visible controls only; labels may contain private data. Input values and URLs are excluded.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
