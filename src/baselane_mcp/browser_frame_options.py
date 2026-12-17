"""Read choices for one native select inside an embedded frame."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _CONTROLS, _call, _frame_identity

_OPTIONS = _CONTROLS.replace('PAGE_OFFSET', 'CONTROL_INDEX').replace('PAGE_LIMIT', '1')
_OPTIONS = _OPTIONS[:_OPTIONS.index(' return {origin:location.origin')] + r'''
 const el=nodes[CONTROL_INDEX], control=controls[0];
 if (!el || !control || el.tagName !== 'SELECT') return {error:'not_select'};
 const options=[...el.options].slice(OPTION_OFFSET,OPTION_OFFSET+OPTION_LIMIT).map(option=>({
   label:(option.textContent||'').replace(/\s+/g,' ').trim().slice(0,300),value:option.value.slice(0,10000),
   disabled:!!option.disabled || !!option.closest('optgroup:disabled'),selected:!!option.selected}));
 return {origin:location.origin,status:'ok',label:control.label,multiple:!!el.multiple,
   total:el.options.length,offset:OPTION_OFFSET,options};
})()'''
_OPTIONS = _OPTIONS.replace('location.origin', 'self.origin')


def inspect(frame_index, index, offset=0, limit=100):
    if any(type(x) is not int or not 0 <= x <= 1_000_000_000 for x in (frame_index,index,offset)):
        raise ValueError('frame_index, index and offset must be nonnegative integers')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target,dict): return target
    port,target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}',open_timeout=3,close_timeout=1,max_size=2000000,proxy=None) as top:
            frame_id,backend_id = _frame_identity(top,frame_index,1)
            with frame_connection(top, connect, port, frame_id, max_size=2000000) as frame:
                expression = _OPTIONS.replace('CONTROL_INDEX',str(index)).replace('OPTION_OFFSET',str(offset)).replace('OPTION_LIMIT',str(limit))
                result = _call(frame,1,'Runtime.evaluate',{'expression':expression,'returnByValue':True,'timeout':8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value,dict): raise ValueError('invalid frame response')
                if value.get('error') == 'not_select': return {'error':'not_select'}
                origin=value.get('origin')
                if not isinstance(origin,str) or not re.fullmatch(r'https?://[^/\s]{1,253}',origin): raise ValueError('unsupported frame origin')
                after=_call(frame,2,'Runtime.evaluate',{'expression':'self.origin','returnByValue':True,'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin: raise ValueError('frame navigated')
            if _frame_identity(top,frame_index,3) != (frame_id,backend_id): raise ValueError('frame changed')
        options=value.get('options')
        if (set(value) != {'origin','status','label','multiple','total','offset','options'} or value['status'] != 'ok'
                or not isinstance(value['label'],str) or len(value['label']) > 300 or type(value['multiple']) is not bool
                or type(value['total']) is not int or value['total'] < 0 or type(value['offset']) is not int or value['offset'] != offset
                or not isinstance(options,list) or len(options) != min(limit,max(0,value['total']-offset))
                or not all(isinstance(o,dict) and set(o) == {'label','value','disabled','selected'}
                           and isinstance(o['label'],str) and len(o['label']) <= 300 and isinstance(o['value'],str) and len(o['value']) <= 10000
                           and type(o['disabled']) is bool and type(o['selected']) is bool for o in options)):
            raise ValueError('invalid options response')
        return {**{k:v for k,v in value.items() if k != 'origin'},'note':'Options and values may contain private or untrusted data; each call is a fresh read.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
