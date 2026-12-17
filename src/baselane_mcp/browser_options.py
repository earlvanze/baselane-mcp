"""Read choices for a visible native selection control."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_shadow import extend as _extend_shadow
from baselane_mcp.browser_controls import _browser_target

_SCRIPT = r'''(() => {
 const args = ARGS;
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => document.getElementById(id)?.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
 const opaque = el => {
   // Native checkboxes and radios may intentionally use a transparent input with a visible label.
   let node = el.tagName === 'INPUT' && ['checkbox','radio'].includes((el.type || '').toLowerCase()) ? el.parentElement : el;
   for (; node; node = node.parentElement) if (getComputedStyle(node).opacity === '0') return false;
   return true;
 };

 if (location.origin !== 'https://app.baselane.com' || /^\/(login|signin)(\/|$)/i.test(location.pathname)) return {error:'wrong_page'};
 const visible = el => {const style = getComputedStyle(el); return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el);};
 const nodes = [...document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable="false"]), tbody tr, [role="row"], [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="combobox"], [role="dialog"] div[tabindex="-1"]')]
   .filter(el => visible(el) && !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
     !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase())));
 const el = nodes[args.index];
 if (!el || el.tagName !== 'SELECT') return {error:'not_select'};
 const label = (referencedLabel(el) || el.getAttribute('aria-label') || (el.labels && [...el.labels].map(x => x.innerText).join(' ')) || '').replace(/\s+/g,' ').trim().slice(0,300);
 const options = [...el.options].slice(args.offset, args.offset + args.limit).map(option => ({
   label:(option.textContent || '').replace(/\s+/g,' ').trim().slice(0,300), value:option.value.slice(0,10000),
   disabled:!!option.disabled || !!option.closest('optgroup:disabled'), selected:!!option.selected}));
 return {status:'ok', label, multiple:!!el.multiple, total:el.options.length, offset:args.offset, options};
})()'''


_SCRIPT = _extend_shadow(_SCRIPT)

def inspect(index, offset=0, limit=100):
    if type(index) is not int or not 0 <= index <= 1_000_000_000 or type(offset) is not int or not 0 <= offset <= 1_000_000_000:
        raise ValueError('index and offset must be nonnegative integers')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=2000000, proxy=None) as ws:
            ws.send(json.dumps({'id':1, 'method':'Runtime.evaluate', 'params':{
                'expression':_SCRIPT.replace('ARGS', json.dumps({'index':index,'offset':offset,'limit':limit}), 1),
                'returnByValue':True, 'timeout':8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline-time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') in ('wrong_page','not_select'):
                    return {'error':value['error']}
                options = value.get('options')
                if (value.get('status') == 'ok' and isinstance(value.get('label'), str) and len(value['label']) <= 300
                        and type(value.get('multiple')) is bool and type(value.get('total')) is int and value['total'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset and isinstance(options, list)
                        and len(options) == min(limit, max(0, value['total']-offset))
                        and all(isinstance(o, dict) and set(o) == {'label','value','disabled','selected'}
                                and isinstance(o['label'], str) and len(o['label']) <= 300
                                and isinstance(o['value'], str) and len(o['value']) <= 10000
                                and type(o['disabled']) is bool and type(o['selected']) is bool for o in options)):
                    return {'status':'ok', 'label':value['label'], 'multiple':value['multiple'],
                            'total':value['total'], 'offset':offset, 'options':options,
                            'note':'Options and values may contain private or untrusted data; each call is a fresh read.'}
                break
    except Exception:
        pass
    return {'error':'browser_request_failed'}
