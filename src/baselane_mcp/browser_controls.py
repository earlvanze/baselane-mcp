"""Inventory visible controls in an existing local Baselane browser tab."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_shadow import extend as _extend_shadow
from baselane_mcp.connector import _NoRedirect

_SCRIPT = r'''(() => {
 const offset = PAGE_OFFSET, limit = PAGE_LIMIT;
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => document.getElementById(id)?.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
 const opaque = el => {
   // Native checkboxes and radios may intentionally use a transparent input with a visible label.
   let node = el.tagName === 'INPUT' && ['checkbox','radio'].includes((el.type || '').toLowerCase()) ? el.parentElement : el;
   for (; node; node = node.parentElement) if (getComputedStyle(node).opacity === '0') return false;
   return true;
 };

 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const visible = el => {
   const style = getComputedStyle(el);
   return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el);
 };
 const nodes = [...document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable="false"]), tbody tr, [role="row"], [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="combobox"], [role="dialog"] div[tabindex="-1"]')]
   .filter(el => visible(el) && !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
     !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase())));
 const controls = nodes.slice(offset, offset + limit).map(el => {
   const tag = el.tagName.toLowerCase();
   const role = el.getAttribute('role');
   const kind = tag === 'input' ? 'input:' + (el.type || 'text').toLowerCase() : (['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(role) && !['button', 'a'].includes(tag) ? 'role:' + role : tag);
   const label = (referencedLabel(el) || (el.getAttribute('aria-label') || '').trim() || (el.labels && [...el.labels].map(x => x.innerText).join(' ').trim()) ||
     (['input', 'textarea'].includes(tag) || el.isContentEditable ? el.getAttribute('placeholder') : '') ||
     (!el.isContentEditable && (['button', 'a', 'tr'].includes(tag) || ['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(role) || el.matches('[role="dialog"] div[tabindex="-1"]')) ? (el.innerText || '').trim() : '') ||
     (['button', 'a'].includes(tag) || role === 'button' ? el.getAttribute('title') : '') || '')
       .replace(/\s+/g, ' ').trim().slice(0, 300);
   return {kind, label, disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', total:nodes.length, offset, controls};
})()'''


_SCRIPT = _extend_shadow(_SCRIPT)

def _browser_pages():
    """Read eligible local Baselane page targets without returning query strings."""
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
    return port, pages


def list_browser_tabs():
    """List eligible tab IDs and paths; paths may contain private information."""
    result = _browser_pages()
    if isinstance(result, dict):
        return result
    _, pages = result
    tabs = []
    for page in pages:
        target_id = page.get('id')
        if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
            return {'error': 'invalid_browser_target'}
        tabs.append({'target_id': target_id, 'path': urlsplit(page['url']).path})
    if len({tab['target_id'] for tab in tabs}) != len(tabs):
        return {'error': 'invalid_browser_target'}
    return {'tabs': tabs}


_TARGET_OVERRIDE = ContextVar('baselane_browser_target', default=None)


@contextmanager
def browser_target(target_id):
    """Use a per-call browser target without changing other concurrent calls."""
    if target_id is not None and (not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id)):
        raise ValueError('invalid_cdp_target_id')
    token = _TARGET_OVERRIDE.set(target_id)
    try:
        yield
    finally:
        _TARGET_OVERRIDE.reset(token)


def _configured_target_id():
    """Return the configured browser target or reject malformed selections."""
    selected = _TARGET_OVERRIDE.get()
    if selected is None:
        selected = os.environ.get('BASELANE_CDP_TARGET_ID')
    if selected is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', selected):
        raise ValueError('invalid_cdp_target_id')
    return selected


def _browser_target():
    """Select an explicitly configured target, or require exactly one tab."""
    try:
        selected = _configured_target_id()
    except ValueError:
        return {'error': 'invalid_cdp_target_id'}
    result = _browser_pages()
    if isinstance(result, dict):
        return result
    port, pages = result
    if selected is not None:
        pages = [page for page in pages if page.get('id') == selected]
        if not pages:
            return {'error': 'selected_browser_tab_not_found'}
    if not pages:
        return {'error': 'no_baselane_tab'}
    if len(pages) != 1:
        return {'error': 'multiple_baselane_tabs'}
    target_id = pages[0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        return {'error': 'invalid_browser_target'}
    return port, target_id


def inspect_browser_controls(offset=0, limit=200):
    """List one page of visible controls; labels may contain private information."""
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000:
        raise ValueError('offset must be an integer nonnegative and at most one billion')
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('limit must be an integer between 1 and 200')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit)), 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') in ('wrong_page',):
                    return {'error': value['error']}
                rows = value.get('controls')
                if (value.get('status') == 'ok' and type(value.get('total')) is int and value['total'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset
                        and isinstance(rows, list) and len(rows) == min(limit, max(0, value['total'] - offset))
                        and all(isinstance(row, dict) and set(row) == {'kind', 'label', 'disabled'}
                                and isinstance(row['kind'], str) and len(row['kind']) <= 80
                                and isinstance(row['label'], str) and len(row['label']) <= 300
                                and type(row['disabled']) is bool for row in rows)):
                    return {'status': 'ok', 'total': value['total'], 'offset': offset, 'controls': rows,
                            'note': 'Visible controls only; labels may contain private data. Input values and URLs are excluded. Pages are fresh reads and may change between calls.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
