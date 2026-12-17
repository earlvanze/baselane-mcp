"""Read visible validation states in a selected embedded frame."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call, _frame_identity, _CONTROLS
from baselane_mcp.browser_validation import _REASONS

# Use the same inventory and control indexes as inspect_browser_frame_controls.
_SCRIPT = _CONTROLS[:_CONTROLS.index(' const controls=nodes.slice')] + r'''
 const indexed=nodes.map((el,index)=>({el,index})).filter(({el})=>
   ['INPUT','SELECT','TEXTAREA'].includes(el.tagName) || el.hasAttribute('aria-invalid'));
 const fields=indexed.slice(offset,offset+limit).map(({el,index})=>{
   const validity=el.validity, aria=el.getAttribute('aria-invalid');
   const label=(referencedLabel(el) || el.getAttribute('aria-label') ||
     (el.labels && [...el.labels].map(x=>x.innerText||'').join(' ')) ||
     el.getAttribute('placeholder') || '').replace(/\s+/g,' ').trim().slice(0,300);
   return {control_index:index,label,required:!!el.required || el.getAttribute('aria-required')==='true',
     disabled:!!el.disabled || el.matches(':disabled') || el.getAttribute('aria-disabled')==='true',
     will_validate:validity ? !!el.willValidate : null,native_valid:validity ? !!validity.valid : null,
     aria_invalid:['true','grammar','spelling'].includes(aria) ? true : aria==='false' ? false : null,
     reasons:validity ? ['valueMissing','typeMismatch','patternMismatch','tooLong','tooShort','rangeUnderflow','rangeOverflow','stepMismatch','badInput','customError'].filter(k=>validity[k]) : []};
 });
 return {origin:location.origin,status:'ok',total:indexed.length,offset,fields};
})()'''
_SCRIPT = _SCRIPT.replace('location.origin', 'self.origin')


def inspect(frame_index, offset=0, limit=100):
    if (type(frame_index) is not int or not 0 <= frame_index <= 1_000_000_000
            or type(offset) is not int or not 0 <= offset <= 1_000_000_000
            or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError('frame_index and offset must be nonnegative and limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                expression = _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
                result = _call(frame, 1, 'Runtime.evaluate', {'expression':expression,'returnByValue':True,'timeout':8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    raise ValueError('invalid frame response')
                origin = value.get('origin')
                if not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin):
                    raise ValueError('unsupported origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression':'self.origin','returnByValue':True,'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top, frame_index, 3) != (frame_id, backend_id):
                raise ValueError('frame changed')
        rows = value.get('fields')
        def valid_row(row):
            return (isinstance(row, dict) and set(row) == {'control_index','label','required','disabled','will_validate','native_valid','aria_invalid','reasons'}
                    and type(row['control_index']) is int and row['control_index'] >= 0
                    and isinstance(row['label'], str) and len(row['label']) <= 300
                    and type(row['required']) is bool and type(row['disabled']) is bool
                    and all(row[k] is None or type(row[k]) is bool for k in ('will_validate','native_valid','aria_invalid'))
                    and isinstance(row['reasons'], list) and all(isinstance(x, str) and x in _REASONS for x in row['reasons'])
                    and len(row['reasons']) == len(set(row['reasons'])))
        if (value.get('status') != 'ok' or type(value.get('total')) is not int or value['total'] < 0
                or type(value.get('offset')) is not int or value['offset'] != offset or not isinstance(rows, list)
                or len(rows) != min(limit, max(0, value['total']-offset)) or not all(valid_row(row) for row in rows)):
            raise ValueError('invalid validation state')
        return {'status':'ok','total':value['total'],'offset':offset,'fields':rows,
                'note':'Labels may be private or untrusted. Custom and server-side validation may be missing; indexes can shift.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
