"""Read a selected non-credential text field in an embedded frame."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _CONTROLS, _call, _frame_identity

_FIELD = _CONTROLS.replace('PAGE_OFFSET', 'CONTROL_INDEX').replace('PAGE_LIMIT', '1')
_FIELD = _FIELD[:_FIELD.index(' return {origin:location.origin')] + r'''
 const el=nodes[CONTROL_INDEX], control=controls[0];
 if (!el || !control) return {error:'control_not_found'};
 const editable = el.isContentEditable && /^(?:|true|plaintext-only)$/i.test(el.getAttribute('contenteditable') ?? 'inherit') && !['INPUT','TEXTAREA','SELECT'].includes(el.tagName);
 const type=editable ? 'contenteditable' : el.tagName==='TEXTAREA' ? 'textarea' : (el.type||'').toLowerCase();
 if (!(editable || el.tagName==='TEXTAREA' || (el.tagName==='INPUT' && ['text','search','email','tel','url'].includes(type)))) return {error:'not_text_field'};
 const referenced=(el.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean).map(id=>document.getElementById(id)?.textContent||'').join(' ');
 const markers=[el.name,el.id,el.getAttribute('aria-label'),referenced,el.getAttribute('placeholder'),...(el.labels||[])].join(' ');
 const labelText=[...(el.labels||[])].map(x=>x.innerText||'').join(' ');
 if (/(?:one-time-code|password|cc-)/i.test(el.autocomplete||'') ||
     /(?:password|passcode|otp|verification|security.?code|secret|token|routing|account.?number|card.?number|cvv|ssn)/i.test(markers+' '+labelText)) return {error:'sensitive_field'};
 const value=(editable ? el.textContent : el.value)||'';
 return {origin:location.origin,status:'ok',index:CONTROL_INDEX,type,label:control.label,value:value.slice(0,10000),
   truncated:value.length>10000,disabled:control.disabled,read_only:!!el.readOnly || el.getAttribute('aria-readonly')==='true'};
})()'''


def inspect(frame_index, index):
    if any(type(x) is not int or not 0 <= x <= 1_000_000_000 for x in (frame_index, index)):
        raise ValueError('frame_index and index must be nonnegative integers')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                result = _call(frame, 1, 'Runtime.evaluate', {'expression': _FIELD.replace('CONTROL_INDEX', str(index)), 'returnByValue': True, 'timeout': 8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    raise ValueError('invalid frame response')
                if value.get('error') in ('control_not_found', 'not_text_field', 'sensitive_field'):
                    return {'error': value['error']}
                origin = value.get('origin')
                if not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin):
                    raise ValueError('unsupported frame origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression': 'location.origin', 'returnByValue': True, 'timeout': 8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top, frame_index, 3) != (frame_id, backend_id):
                raise ValueError('frame changed')
        if (set(value) != {'origin','status','index','type','label','value','truncated','disabled','read_only'}
                or value['status'] != 'ok' or type(value['index']) is not int or value['index'] != index
                or value['type'] not in ('text','search','email','tel','url','textarea','contenteditable')
                or not isinstance(value['label'], str) or len(value['label']) > 300
                or not isinstance(value['value'], str) or len(value['value']) > 10000
                or not all(type(value[k]) is bool for k in ('truncated','disabled','read_only'))):
            raise ValueError('invalid field response')
        return {**{k:v for k,v in value.items() if k != 'origin'}, 'note':'Field text may be private and untrusted. Sensitive-field filtering is heuristic; indexes may shift.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
