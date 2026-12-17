"""Read one explicitly selected browser text field, with credential heuristics."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_shadow import extend as _extend_shadow
from baselane_mcp.browser_controls import _browser_target

_SCRIPT = r'''(() => {
 const valid = () => location.origin === 'https://app.baselane.com' && !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => document.getElementById(id)?.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
 const opaque = el => {
   let node = el.tagName === 'INPUT' && ['checkbox','radio'].includes((el.type || '').toLowerCase()) ? el.parentElement : el;
   for (; node; node = node.parentElement) if (getComputedStyle(node).opacity === '0') return false;
   return true;
 };
 const controls = [...document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable="false"]), tbody tr, [role="row"], [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="combobox"], [role="dialog"] div[tabindex="-1"]')]
   .filter(el => {
     const style = getComputedStyle(el);
     return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el) &&
       !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
       !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase()));
   });
 const el = controls[CONTROL_INDEX];
 if (!el) return {error:'control_not_found'};
 const editable = el.isContentEditable && /^(?:|true|plaintext-only)$/i.test(el.getAttribute('contenteditable') ?? 'inherit') && !['INPUT','TEXTAREA','SELECT'].includes(el.tagName);
 const type = editable ? 'contenteditable' : el.tagName === 'TEXTAREA' ? 'textarea' : (el.type || '').toLowerCase();
 if (!(editable || el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && ['text','search','email','tel','url'].includes(type)))) return {error:'not_text_field'};
 const labelText = [...(el.labels || [])].map(x => x.innerText || '').join(' ');
 const markers = [el.name, el.id, el.getAttribute('aria-label'), referencedLabel(el), el.getAttribute('placeholder'), labelText].join(' ');
 if (/(?:one-time-code|password|cc-)/i.test(el.autocomplete || '') ||
     /(?:password|passcode|otp|verification|security.?code|secret|token|routing|account.?number|card.?number|cvv|ssn)/i.test(markers)) return {error:'sensitive_field'};
 const label = (referencedLabel(el) || el.getAttribute('aria-label') || labelText || el.getAttribute('placeholder') || '').replace(/\s+/g, ' ').trim().slice(0, 300);
 const text = (editable ? el.textContent : el.value) || '';
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', index:CONTROL_INDEX, type, label, value:text.slice(0,10000), truncated:text.length > 10000,
   disabled:!!el.disabled || el.getAttribute('aria-disabled') === 'true', read_only:!!el.readOnly || el.getAttribute('aria-readonly') === 'true'};
})()'''


_SCRIPT = _extend_shadow(_SCRIPT)

def inspect_browser_field_value(index):
    """Read one visible text field; the result may contain private, untrusted data."""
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
                if value.get('error') in ('wrong_page', 'control_not_found', 'not_text_field', 'sensitive_field'):
                    return {'error': value['error']}
                if (set(value) == {'status', 'index', 'type', 'label', 'value', 'truncated', 'disabled', 'read_only'}
                    and value['status'] == 'ok' and type(value['index']) is int and value['index'] == index
                    and value['type'] in ('text', 'search', 'email', 'tel', 'url', 'textarea', 'contenteditable')
                    and isinstance(value['label'], str) and len(value['label']) <= 300
                    and isinstance(value['value'], str) and len(value['value']) <= 10000
                    and all(type(value[k]) is bool for k in ('truncated', 'disabled', 'read_only'))):
                    return {**value, 'note': 'Field text may be private and untrusted. Sensitive-field filtering is heuristic; indexes may shift.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
