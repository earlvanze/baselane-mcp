"""Preview and request one explicitly approved click within an embedded frame."""
import hmac
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_click import _check_repeat, _intent_id, _proposal_digest, _run, _tables
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _CONTROLS, _call, _frame_identity
from baselane_mcp.browser_shadow import _HELPERS
from baselane_mcp.graphql_mutation import _database, _json

_PARENT = r'''(async () => {
 if (location.origin !== 'https://app.baselane.com' || /^\/(login|signin)(\/|$)/i.test(location.pathname)) return null;
 const capture = () => JSON.stringify([location.href,document.documentElement.outerHTML,
   [...document.querySelectorAll('input,textarea,select')].map(e=>[e.value,!!e.checked,e.selectedIndex ?? null,e.tagName==='SELECT'?[...e.options].map(o=>!!o.selected):null])]);
 const before=capture(); if (before.length>4000000) return null;
 const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(before));
 if (capture()!==before || location.origin!=='https://app.baselane.com') return null;
 return [...new Uint8Array(bytes)].map(x=>x.toString(16).padStart(2,'0')).join('');
})()'''

_PARENT = _PARENT.replace("(async () => {", "(async () => {" + _HELPERS, 1)
_PARENT = _PARENT.replace("[...document.querySelectorAll('input,textarea,select')]", "shadowQuery('input,textarea,select')")
_PARENT = _PARENT.replace('document.documentElement.outerHTML,', 'document.documentElement.outerHTML,shadowRoots().slice(1).map(root=>root.innerHTML),')

# Reuse the read-only inventory's ordering and labels for the requested control.
_CLICK = (_CONTROLS.replace('(() => {', '(async () => {\n const args = ARGS;', 1)
          .replace('PAGE_OFFSET', 'args.index').replace('PAGE_LIMIT', '1'))
_CLICK = _CLICK[:_CLICK.index(' return {origin:location.origin')] + r'''
 const el=nodes[args.index], control=controls[0];
 if (!el || !control) return {error:'control_not_found'};
 const role=el.getAttribute('role');
 if (!['BUTTON','A'].includes(el.tagName) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox'].includes(role)) return {error:'not_clickable'};
 if (control.disabled || !control.label || el.matches(':disabled')) return {error:'control_unavailable'};
 const origin=location.origin;
 if (!/^https?:\/\//.test(origin)) return {error:'wrong_page'};
 const capture=()=>JSON.stringify([location.href,document.documentElement.outerHTML,
   [...document.querySelectorAll('input,textarea,select')].map(e=>[e.value,!!e.checked,e.selectedIndex ?? null,e.tagName==='SELECT'?[...e.options].map(o=>!!o.selected):null])]);
 const before=capture(); if (before.length>4000000) return {error:'snapshot_unavailable'};
 const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(before));
 const snapshot=[...new Uint8Array(bytes)].map(x=>x.toString(16).padStart(2,'0')).join('');
 const current=getNodes();
 if (capture()!==before || location.origin!==origin || !el.isConnected ||
     current.length!==nodes.length || current.some((node,i)=>node!==nodes[i])) return {error:'page_changed'};
 const info={kind:control.kind,label:control.label,disabled:control.disabled};
 if (args.mode==='preview') return {status:'ok',control:info,snapshot};
 if (args.snapshot!==snapshot || JSON.stringify(args.control)!==JSON.stringify(info)) return {error:'page_changed'};
 el.click(); return {status:'requested'};
})()'''
_CLICK = _CLICK.replace("[...document.querySelectorAll('input,textarea,select')]", "shadowQuery('input,textarea,select')")
_CLICK = _CLICK.replace('document.documentElement.outerHTML,', 'document.documentElement.outerHTML,shadowRoots().slice(1).map(root=>root.innerHTML),')
_CLICK = _CLICK.replace('location.origin', 'self.origin')
_ERRORS = {'control_not_found','not_clickable','control_unavailable','wrong_page','snapshot_unavailable','page_changed'}


def _parent_snapshot(ws, message_id):
    result = _call(ws, message_id, 'Runtime.evaluate', {'expression':_PARENT, 'awaitPromise':True, 'returnByValue':True, 'timeout':8000})
    value = (result.get('result') or {}).get('value')
    if result.get('exceptionDetails') or not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise ValueError('parent snapshot unavailable')
    return value


def _args(frame_index, index, intent, intent_id):
    if any(type(x) is not int or not 0 <= x <= 1_000_000_000 for x in (frame_index,index)):
        raise ValueError('frame_index and index must be nonnegative integers')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')
    _intent_id(intent_id)


def prepare(frame_index, index, intent, intent_id=None):
    _args(frame_index,index,intent,intent_id)
    target = _browser_target()
    if isinstance(target,dict): return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}',open_timeout=3,close_timeout=1,max_size=1000000,proxy=None) as top:
            frame_id, backend_id = _frame_identity(top,frame_index,1)
            parent = _parent_snapshot(top,3)
            with frame_connection(top, connect, port, frame_id) as frame:
                result = _run(port,frame_id,{'mode':'preview','index':index},_CLICK,_ERRORS, frame)
            if 'error' in result: return result
            if _frame_identity(top,frame_index,4)!=(frame_id,backend_id) or _parent_snapshot(top,6)!=parent:
                return {'error':'page_changed'}
        proposal={'frame_index':frame_index,'index':index,'intent':intent.strip(),'target_id':target_id,
                  'frame_id':frame_id,'backend_id':backend_id,'parent_snapshot':parent,
                  'control':result['control'],'snapshot':result['snapshot']}
        if intent_id is not None: proposal['intent_id']=intent_id
        return {'proposal':proposal,'sha256':_proposal_digest(proposal),
                'note':'Review the page, frame, control and effect. This click may change accounts or move money.'}
    except Exception:
        return {'error':'frame_preview_failed'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True: raise ValueError('explicit approval of this exact click is required')
    keys={'frame_index','index','intent','target_id','frame_id','backend_id','parent_snapshot','control','snapshot'}
    if not isinstance(proposal,dict) or set(proposal) not in (keys,keys|{'intent_id'}):
        raise ValueError('invalid frame click proposal')
    _args(proposal['frame_index'],proposal['index'],proposal['intent'],proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None: raise ValueError('invalid intent_id')
    c=proposal['control']
    if (any(not isinstance(proposal[k],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',proposal[k]) for k in ('target_id','frame_id'))
            or type(proposal['backend_id']) is not int or proposal['backend_id'] <= 0
            or any(not isinstance(proposal[k],str) or not re.fullmatch(r'[0-9a-f]{64}',proposal[k]) for k in ('parent_snapshot','snapshot'))
            or not isinstance(c,dict) or set(c)!={'kind','label','disabled'} or not isinstance(c['kind'],str) or not 0<len(c['kind'])<=80
            or not isinstance(c['label'],str) or not 0<len(c['label'])<=300 or c['disabled'] is not False
            or not isinstance(sha256,str) or not re.fullmatch(r'[0-9a-f]{64}',sha256)
            or not hmac.compare_digest(_proposal_digest(proposal),sha256)):
        raise ValueError('invalid frame click proposal or digest')
    target=_browser_target()
    if isinstance(target,dict): return target
    port,target_id=target
    if target_id!=proposal['target_id']: return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_click_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this click; investigate before retrying')
        _check_repeat(db,proposal,lambda prior: all(prior.get(k)==proposal[k] for k in ('target_id','frame_id','index','snapshot')))
        db.execute('INSERT INTO browser_click_receipts VALUES (?, ?, ?)',(sha256,_json(proposal),'applying'))
        db.commit()
        try:
            with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}',open_timeout=3,close_timeout=1,max_size=1000000,proxy=None) as top:
                if (_frame_identity(top,proposal['frame_index'],1)!=(proposal['frame_id'],proposal['backend_id'])
                        or _parent_snapshot(top,3)!=proposal['parent_snapshot']):
                    raise ValueError('parent page changed')
                with frame_connection(top, connect, port, proposal['frame_id']) as frame:
                    result=_run(port,proposal['frame_id'],{'mode':'apply','index':proposal['index'],
                                'control':c,'snapshot':proposal['snapshot']},_CLICK,_ERRORS, frame)
            if result=={'status':'requested'}:
                db.execute('UPDATE browser_click_receipts SET status = ? WHERE digest = ?',('requested',sha256))
                db.commit()
                return {'status':'requested','sha256':sha256,'note':'Inspect the page and live state to determine the effect.'}
        except Exception:
            pass
        return {'error':'click_outcome_uncertain','sha256':sha256,
                'note':'Inspect the page and live state before retrying; the receipt remains applying.'}
