"""Read selection and non-text input state from an embedded-frame control."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _CONTROLS, _call, _frame_identity

_STATE = _CONTROLS.replace('PAGE_OFFSET','CONTROL_INDEX').replace('PAGE_LIMIT','1')
_STATE = _STATE[:_STATE.index(' return {origin:location.origin')] + r'''
 const el=nodes[CONTROL_INDEX], control=controls[0];
 if (!el || !control) return {error:'control_not_found'};
 const role=el.getAttribute('role'), type=(el.type||'').toLowerCase();
 const referenced=(el.getAttribute('aria-labelledby')||'').split(/\s+/).filter(Boolean).map(id=>document.getElementById(id)?.textContent||'').join(' ');
 const markers=[el.name,el.id,el.getAttribute('aria-label'),referenced,el.getAttribute('placeholder'),...[...(el.labels||[])].map(x=>x.innerText||'')].join(' ');
 if (/(?:one-time-code|password|cc-)/i.test(el.autocomplete||'') || /(?:password|passcode|otp|verification|security.?code|secret|token|routing|account.?number|card.?number|cvv|ssn)/i.test(markers)) return {error:'sensitive_field'};
 let kind,state;
 if (el.tagName==='SELECT') {kind='select';state=[...el.selectedOptions].map(x=>(x.textContent||'').replace(/\s+/g,' ').trim().slice(0,300)).slice(0,20);}
 else if (el.tagName==='INPUT' && ['checkbox','radio'].includes(type)) {kind=type;state=!!el.checked;}
 else if (el.tagName==='INPUT' && ['number','date','month','week','time','datetime-local'].includes(type)) {kind=type;state=(el.value||'').slice(0,100);}
 else if (['checkbox','radio','switch','option','menuitemcheckbox','menuitemradio','tab','combobox'].includes(role)) {
   kind='aria:'+role;const attr=['tab','option'].includes(role)?'aria-selected':role==='combobox'?'aria-expanded':'aria-checked';
   const raw=el.getAttribute(attr);
   state=raw==='true'?true:raw==='false'?false:raw==='mixed' && ['checkbox','menuitemcheckbox'].includes(role)?'mixed':null;
 } else return {error:'unsupported_control'};
 return {origin:location.origin,status:'ok',index:CONTROL_INDEX,type:kind,label:control.label,disabled:control.disabled,state};
})()'''


def inspect(frame_index,index):
    if any(type(x) is not int or not 0 <= x <= 1_000_000_000 for x in (frame_index,index)):
        raise ValueError('frame_index and index must be nonnegative integers')
    target=_browser_target()
    if isinstance(target,dict): return target
    port,target_id=target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}',open_timeout=3,close_timeout=1,max_size=1000000,proxy=None) as top:
            frame_id,backend_id=_frame_identity(top,frame_index,1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                result=_call(frame,1,'Runtime.evaluate',{'expression':_STATE.replace('CONTROL_INDEX',str(index)),'returnByValue':True,'timeout':8000})
                value=(result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value,dict): raise ValueError('invalid frame response')
                if value.get('error') in ('control_not_found','unsupported_control','sensitive_field'): return {'error':value['error']}
                origin=value.get('origin')
                if not isinstance(origin,str) or not re.fullmatch(r'https?://[^/\s]{1,253}',origin): raise ValueError('unsupported frame origin')
                after=_call(frame,2,'Runtime.evaluate',{'expression':'location.origin','returnByValue':True,'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin: raise ValueError('frame navigated')
            if _frame_identity(top,frame_index,3) != (frame_id,backend_id): raise ValueError('frame changed')
        if set(value) != {'origin','status','index','type','label','disabled','state'} or value['status'] != 'ok' or type(value['index']) is not int or value['index'] != index or not isinstance(value['label'],str) or len(value['label']) > 300 or type(value['disabled']) is not bool:
            raise ValueError('invalid state response')
        kind,state=value['type'],value['state']
        valid = ((kind in ('checkbox','radio') and type(state) is bool)
                 or (kind in ('aria:checkbox','aria:radio','aria:switch','aria:option','aria:menuitemcheckbox','aria:menuitemradio','aria:tab','aria:combobox') and (state is None or type(state) is bool or (kind in ('aria:checkbox','aria:menuitemcheckbox') and state == 'mixed')))
                 or (kind == 'select' and isinstance(state,list) and len(state) <= 20 and all(isinstance(s,str) and len(s) <= 300 for s in state))
                 or (kind in ('number','date','month','week','time','datetime-local') and isinstance(state,str) and len(state) <= 100))
        if not valid: raise ValueError('invalid state')
        return {**{k:v for k,v in value.items() if k != 'origin'},'note':'State may contain private or untrusted data. Sensitive-field filtering is heuristic; indexes may shift.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
