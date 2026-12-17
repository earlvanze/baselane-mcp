"""Read a limited set of visible browser form states without free-text values."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_shadow import extend as _extend_shadow
from baselane_mcp.browser_controls import _browser_target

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
 // Match inspect_browser_controls so a state can be associated with an action.
 const controls = [...document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable="false"]), tbody tr, [role="row"], [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="combobox"], [role="dialog"] div[tabindex="-1"]')]
   .filter(el => {
     const style = getComputedStyle(el);
     return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el) &&
       !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
       !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase()));
   });
 const controlIndexes = new Map(controls.map((el, index) => [el, index]));
 const allowed = new Set(['number', 'range', 'color', 'date', 'month', 'week', 'time', 'datetime-local', 'checkbox', 'radio']);
 const nodes = controls.filter(el => {
   const role = el.getAttribute?.('role');
   const aria = (role === 'combobox' && el.tagName !== 'SELECT') || (!['INPUT','SELECT'].includes(el.tagName) && ['option','checkbox','radio','switch','menuitemcheckbox','menuitemradio','tab'].includes(role));
   if (!(el.tagName === 'INPUT' || el.tagName === 'SELECT' || aria)) return false;
   const style = getComputedStyle(el);
   const type = (el.type || '').toLowerCase();
   const sensitive = /(?:one-time-code|password|cc-)/i.test(el.autocomplete || '') ||
     /(?:password|passcode|otp|verification|security.?code|secret|token|routing|account.?number|card.?number|cvv|ssn)/i.test(
       [el.name, el.id, el.getAttribute('aria-label'), referencedLabel(el), el.getAttribute('placeholder'), ...(el.labels || [])].map(x => typeof x === 'string' ? x : (x?.innerText || '')).join(' '));
   return !sensitive && (el.tagName === 'SELECT' || allowed.has(type) || aria) &&
     el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el) &&
     !el.closest('[hidden], [inert], [aria-hidden="true"]');
 });
 const rows = nodes.slice(offset, offset + limit).map(el => {
   const role = el.getAttribute('role');
   const aria = (role === 'combobox' && el.tagName !== 'SELECT') || (!['INPUT','SELECT'].includes(el.tagName) && ['option','checkbox','radio','switch','menuitemcheckbox','menuitemradio','tab'].includes(role));
   const type = aria ? 'aria:' + role : el.tagName === 'SELECT' ? 'select' : (el.type || '').toLowerCase();
   const label = (referencedLabel(el) || el.getAttribute('aria-label') || (el.labels && [...el.labels].map(x => x.innerText).join(' ')) ||
     (el.tagName === 'INPUT' ? el.getAttribute('placeholder') : '') || (aria && role !== 'combobox' ? el.innerText : '') || '')
     .replace(/\s+/g, ' ').trim().slice(0, 300);
   let state;
   if (aria) {
     const raw = el.getAttribute(role === 'combobox' ? 'aria-expanded' : role === 'option' || role === 'tab' ? 'aria-selected' : 'aria-checked');
     state = raw === 'true' ? true : raw === 'false' ? false : raw === 'mixed' && ['checkbox','menuitemcheckbox'].includes(role) ? 'mixed' : null;
   } else if (type === 'select') state = [...el.selectedOptions].map(x => (x.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 300)).slice(0, 20);
   else if (type === 'checkbox' || type === 'radio') state = !!el.checked;
   else state = (el.value || '').slice(0, 100);
   return {control_index: controlIndexes.get(el), type, label, disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true', state};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', total:nodes.length, offset, fields:rows};
})()'''


_SCRIPT = _extend_shadow(_SCRIPT)

def inspect_browser_form_state(offset=0, limit=100):
    """List visible selection, numeric and date states; results may be private."""
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000:
        raise ValueError('offset must be an integer between 0 and one billion')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be an integer between 1 and 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit)),
                'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') == 'wrong_page':
                    return {'error': 'wrong_page'}
                rows = value.get('fields')
                def valid_row(row):
                    if not isinstance(row, dict) or set(row) != {'control_index', 'type', 'label', 'disabled', 'state'}:
                        return False
                    if type(row['control_index']) is not int or row['control_index'] < 0:
                        return False
                    kind, state = row['type'], row['state']
                    if not isinstance(row['label'], str) or len(row['label']) > 300 or type(row['disabled']) is not bool:
                        return False
                    if kind in ('checkbox', 'radio'):
                        return type(state) is bool
                    if kind in ('aria:option', 'aria:tab', 'aria:combobox', 'aria:checkbox', 'aria:radio', 'aria:switch', 'aria:menuitemcheckbox', 'aria:menuitemradio'):
                        return state is None or type(state) is bool or (kind in ('aria:checkbox', 'aria:menuitemcheckbox') and state == 'mixed')
                    if kind == 'select':
                        return isinstance(state, list) and len(state) <= 20 and all(isinstance(s, str) and len(s) <= 300 for s in state)
                    return kind in ('number', 'range', 'color', 'date', 'month', 'week', 'time', 'datetime-local') and isinstance(state, str) and len(state) <= 100
                if (value.get('status') == 'ok' and type(value.get('total')) is int and value['total'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset and isinstance(rows, list)
                        and len(rows) == min(limit, max(0, value['total'] - offset)) and all(valid_row(row) for row in rows)):
                    return {'status': 'ok', 'total': value['total'], 'offset': offset, 'fields': rows,
                            'note': 'Form state may contain private data and untrusted text. Free-text fields are omitted. Each page is a fresh read.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
