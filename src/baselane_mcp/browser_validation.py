"""Inspect visible form validation without submitting or exposing field values."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_form_state import _SCRIPT as _FORM_SCRIPT

# Use the exact same visible control inventory and indices as form-state inspection.
_SCRIPT = _FORM_SCRIPT[:_FORM_SCRIPT.index(' const allowed =')] + r'''
 const nodes = controls.filter(el => ['INPUT','SELECT','TEXTAREA'].includes(el.tagName) || el.hasAttribute('aria-invalid'));
 const rows = nodes.slice(offset, offset + limit).map(el => {
   const validity = el.validity;
   const aria = el.getAttribute('aria-invalid');
   const label = (referencedLabel(el) || el.getAttribute('aria-label') ||
     (el.labels && [...el.labels].map(x => x.innerText || '').join(' ')) ||
     el.getAttribute('placeholder') || '').replace(/\s+/g,' ').trim().slice(0,300);
   return {control_index:controlIndexes.get(el), label,
     required:!!el.required || el.getAttribute('aria-required') === 'true',
     disabled:!!el.disabled || el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true',
     will_validate:validity ? !!el.willValidate : null,
     native_valid:validity ? !!validity.valid : null,
     aria_invalid:aria === 'true' || aria === 'grammar' || aria === 'spelling' ? true : aria === 'false' ? false : null,
     reasons:validity ? ['valueMissing','typeMismatch','patternMismatch','tooLong','tooShort','rangeUnderflow','rangeOverflow','stepMismatch','badInput','customError'].filter(key => validity[key]) : []};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', total:nodes.length, offset, fields:rows};
})()'''
_REASONS = frozenset(('valueMissing','typeMismatch','patternMismatch','tooLong','tooShort','rangeUnderflow','rangeOverflow','stepMismatch','badInput','customError'))


def inspect(offset=0, limit=100):
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('offset must be nonnegative and limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            expression = _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
            ws.send(json.dumps({'id':1, 'method':'Runtime.evaluate', 'params':{'expression':expression, 'returnByValue':True, 'timeout':8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline-time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value == {'error':'wrong_page'}:
                    return value
                rows = value.get('fields')
                def valid_row(row):
                    return (isinstance(row, dict) and set(row) == {'control_index','label','required','disabled','will_validate','native_valid','aria_invalid','reasons'}
                            and type(row['control_index']) is int and row['control_index'] >= 0
                            and isinstance(row['label'], str) and len(row['label']) <= 300
                            and type(row['required']) is bool and type(row['disabled']) is bool
                            and all(row[k] is None or type(row[k]) is bool for k in ('will_validate','native_valid','aria_invalid'))
                            and isinstance(row['reasons'], list) and all(isinstance(x, str) and x in _REASONS for x in row['reasons'])
                            and len(row['reasons']) == len(set(row['reasons'])))
                if (value.get('status') == 'ok' and type(value.get('total')) is int and value['total'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset and isinstance(rows, list)
                        and len(rows) == min(limit, max(0, value['total']-offset)) and all(valid_row(row) for row in rows)):
                    return {'status':'ok', 'total':value['total'], 'offset':offset, 'fields':rows,
                            'note':'Validation state and labels may be private or untrusted. Custom and server-side validation may be missing; indexes can shift.'}
                break
    except Exception:
        pass
    return {'error':'browser_request_failed'}
