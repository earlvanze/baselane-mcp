"""Preview and dispatch an approved navigation key in an embedded frame."""
import hmac
import json
import re

from websockets.sync.client import connect

from baselane_mcp.browser_click import _intent_id, _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_click import _CLICK, _parent_snapshot
from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call, _frame_identity
from baselane_mcp.browser_keyboard import _KEYS, _arguments, _tables
from baselane_mcp.graphql_mutation import _database, _json

_CHECK = "const role=el.getAttribute('role');\n if (!['BUTTON','A'].includes(el.tagName) && !['button','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox'].includes(role)) return {error:'not_clickable'};"
if _CHECK not in _CLICK or "el.click(); return {status:'requested'};" not in _CLICK:
    raise RuntimeError('frame control script is incompatible with keyboard workflow')
_SCRIPT = _CLICK.replace(_CHECK, "if (typeof el.focus !== 'function') return {error:'not_focusable'};")
_SCRIPT = _SCRIPT.replace("el.click(); return {status:'requested'};", """el.focus({preventScroll:true});
 if (document.activeElement !== el || !el.isConnected || capture() !== before || location.origin !== origin)
   return {error:'focus_changed_page'};
 return {status:'requested'};""")
_ERRORS = {'control_not_found', 'not_focusable', 'control_unavailable', 'wrong_page',
           'snapshot_unavailable', 'page_changed', 'focus_changed_page'}


def _args(frame_index, index, key, intent, intent_id):
    if type(frame_index) is not int or not 0 <= frame_index <= 1_000_000_000:
        raise ValueError('frame_index must be a nonnegative integer')
    _arguments(index, key, intent, intent_id)
    _intent_id(intent_id)


def prepare(frame_index, index, key, intent, intent_id=None):
    _args(frame_index, index, key, intent, intent_id)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            parent = _parent_snapshot(top, 3)
            with frame_connection(top, connect, port, frame_id) as frame:
                result = _run(port, frame_id, {'mode':'preview','index':index}, _SCRIPT, _ERRORS, frame)
            if 'error' in result:
                return result
            if _frame_identity(top, frame_index, 4) != (frame_id, backend_id) or _parent_snapshot(top, 6) != parent:
                return {'error':'page_changed'}
        proposal = {'frame_index':frame_index, 'index':index, 'key':key, 'intent':intent.strip(),
                    'target_id':target_id, 'frame_id':frame_id, 'backend_id':backend_id,
                    'parent_snapshot':parent, 'control':result['control'], 'snapshot':result['snapshot']}
        if intent_id is not None:
            proposal['intent_id'] = intent_id
        return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
                'note':'Review the frame, control, key, account and effect. Focus and key events can change data.'}
    except Exception:
        return {'error':'frame_preview_failed'}


def _frame_loader(top, frame_id, message_id):
    tree = _call(top, message_id, 'Page.getFrameTree', {}).get('frameTree')
    pending = [tree]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            raise ValueError('frame tree unavailable')
        frame = node.get('frame') or {}
        if frame.get('id') == frame_id:
            loader = frame.get('loaderId')
            if not isinstance(loader, str) or not loader:
                raise ValueError('frame loader unavailable')
            return loader
        children = node.get('childFrames', [])
        if not isinstance(children, list):
            raise ValueError('invalid frame tree')
        pending.extend(children)
    raise ValueError('frame document unavailable')


def _document_loader(top, frame, frame_id, message_id):
    # Out-of-process frames can be absent from the parent target's frame tree.
    # Their own CDP target exposes the same frame ID and its document loader.
    try:
        return _frame_loader(top, frame_id, message_id)
    except ValueError:
        return _frame_loader(frame, frame_id, message_id)


def _dispatch(port, proposal):
    target_id = proposal['target_id']
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            identity = (proposal['frame_id'], proposal['backend_id'])
            if _frame_identity(top, proposal['frame_index'], 1) != identity or _parent_snapshot(top, 3) != proposal['parent_snapshot']:
                return False
            with frame_connection(top, connect, port, proposal['frame_id']) as frame:
                loader = _document_loader(top, frame, proposal['frame_id'], 13)
                args = {'mode':'apply', 'index':proposal['index'], 'control':proposal['control'], 'snapshot':proposal['snapshot']}
                if _run(port, proposal['frame_id'], args, _SCRIPT, _ERRORS, frame) != {'status':'requested'}:
                    return False
                if (_frame_identity(top, proposal['frame_index'], 4) != identity
                        or _parent_snapshot(top, 12) != proposal['parent_snapshot']
                        or _document_loader(top, frame, proposal['frame_id'], 14) != loader):
                    return False
                # The iframe element must still be the focused element in the parent.
                owner = _call(top, 6, 'DOM.resolveNode', {'backendNodeId':proposal['backend_id']})
                object_id = (owner.get('object') or {}).get('objectId')
                if not isinstance(object_id, str):
                    return False
                focused = _call(top, 7, 'Runtime.callFunctionOn', {'objectId':object_id,
                    'functionDeclaration':'function(){return document.activeElement === this}', 'returnByValue':True})
                if focused.get('exceptionDetails') or (focused.get('result') or {}).get('value') is not True:
                    return False
                key = proposal['key']
                params = {'type':'keyDown', 'key':key, 'code':key, 'windowsVirtualKeyCode':_KEYS[key], 'nativeVirtualKeyCode':_KEYS[key]}
                if key == 'Enter':
                    params.update(text='\r', unmodifiedText='\r')
                _call(top, 8, 'Input.dispatchKeyEvent', params)
                if (_frame_identity(top, proposal['frame_index'], 9) != identity
                        or _document_loader(top, frame, proposal['frame_id'], 15) != loader):
                    return False
                _call(top, 11, 'Input.dispatchKeyEvent', {'type':'keyUp', 'key':key, 'code':key,
                    'windowsVirtualKeyCode':_KEYS[key], 'nativeVirtualKeyCode':_KEYS[key]})
                return True
    except Exception:
        return False


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact key press is required')
    keys = {'frame_index','index','key','intent','target_id','frame_id','backend_id','parent_snapshot','control','snapshot'}
    if not isinstance(proposal, dict) or set(proposal) not in (keys, keys | {'intent_id'}):
        raise ValueError('invalid frame keyboard proposal')
    _args(proposal['frame_index'], proposal['index'], proposal['key'], proposal['intent'], proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None:
        raise ValueError('invalid intent_id')
    c = proposal['control']
    if (any(not isinstance(proposal[k], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal[k]) for k in ('target_id','frame_id'))
        or type(proposal['backend_id']) is not int or proposal['backend_id'] <= 0
        or any(not isinstance(proposal[k], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal[k]) for k in ('parent_snapshot','snapshot'))
        or not isinstance(c, dict) or set(c) != {'kind','label','disabled'} or not isinstance(c['kind'], str) or not 0 < len(c['kind']) <= 80
        or not isinstance(c['label'], str) or not 0 < len(c['label']) <= 300 or c['disabled'] is not False
        or not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
        or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid frame keyboard proposal or digest')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this key press; investigate before retrying')
        for prior_json, status, resolution in db.execute('SELECT r.proposal, r.status, s.outcome FROM browser_key_receipts r LEFT JOIN browser_key_resolutions s ON r.digest = s.digest'):
            prior = json.loads(prior_json)
            if all(prior.get(k) == proposal[k] for k in ('target_id','frame_id','index','key','snapshot')):
                if status not in ('applying','requested') or (status == 'applying' and resolution not in ('verified_applied','verified_not_applied')):
                    raise ValueError('an earlier key outcome is uncertain; investigate and resolve it before another action')
                if not proposal.get('intent_id') or prior.get('intent_id') == proposal['intent_id']:
                    raise ValueError('a separate key action requires a distinct intent_id and approval')
        db.execute('INSERT INTO browser_key_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        if _dispatch(port, proposal):
            db.execute('UPDATE browser_key_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256,'note':'Inspect the page and live state to determine the effect.'}
        return {'error':'key_outcome_uncertain','sha256':sha256,'note':'Focus or key events may have had an effect; inspect live state before retrying.'}
