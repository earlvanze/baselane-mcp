"""Preview and request one keyboard action on a visible browser control."""
import hmac
import json
import re
import time

from websockets.sync.client import connect

from baselane_mcp.browser_click import _SCRIPT as _CLICK_SCRIPT, _ERRORS, _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_screenshot import _frame
from baselane_mcp.graphql_mutation import _database, _json

_KEYS = {'Enter':13, 'Escape':27, 'Tab':9, 'ArrowUp':38, 'ArrowDown':40,
         'ArrowLeft':37, 'ArrowRight':39, 'Home':36, 'End':35, 'PageUp':33, 'PageDown':34}
_CLICKABLE = "if (!['button','a','tr'].includes(info.kind) && !['button','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','row'].includes(el.getAttribute('role')) && !el.matches('[role=\"dialog\"] div[tabindex=\"-1\"]') && !(el.tagName === 'INPUT' && el.readOnly && ['text','search'].includes((el.type || '').toLowerCase()))) return {error:'not_clickable'};"
if _CLICKABLE not in _CLICK_SCRIPT or ' el.click();' not in _CLICK_SCRIPT:
    raise RuntimeError('browser control script is incompatible with keyboard workflow')
_SCRIPT = _CLICK_SCRIPT.replace(_CLICKABLE, "if (typeof el.focus !== 'function') return {error:'not_focusable'};")
_SCRIPT = _SCRIPT.replace(' el.click();', """ el.focus({preventScroll:true});
 if (!valid() || document.activeElement !== el || capture() !== before || !el.isConnected)
   return {error:'focus_changed_page'};""").replace("return {status:'requested'};", "return {status:'ready'};")
_SCRIPT_ERRORS = _ERRORS | {'not_focusable', 'focus_changed_page'}


def _arguments(index, key, intent):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative control index')
    if not isinstance(key, str) or key not in _KEYS:
        raise ValueError('key must be one of: ' + ', '.join(_KEYS))
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')


def prepare(index, key, intent):
    _arguments(index, key, intent)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview','index':index}, _SCRIPT, _SCRIPT_ERRORS)
    if 'error' in result:
        return result
    proposal = {'index':index, 'key':key, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the control, key, account and effect. Focusing and keyboard events may change data or submit a form.'}


def _dispatch(port, target_id, proposal):
    """Focus the revalidated control, then request key events on the same connection."""
    args = {'mode':'apply','index':proposal['index'],'control':proposal['control'],'snapshot':proposal['snapshot']}
    expression = _SCRIPT.replace('ARGS', json.dumps(args, ensure_ascii=True), 1)
    key = proposal['key']
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            deadline = time.monotonic() + 15
            def call(identifier, method, params):
                ws.send(json.dumps({'id':identifier, 'method':method, 'params':params}))
                while time.monotonic() < deadline:
                    message = json.loads(ws.recv(timeout=max(0.01, deadline-time.monotonic())))
                    if message.get('id') == identifier:
                        if 'error' in message or not isinstance(message.get('result'), dict):
                            raise ValueError('CDP request failed')
                        return message['result']
                raise TimeoutError()
            frame = _frame(call(1, 'Page.getFrameTree', {}))
            focused = call(2, 'Runtime.evaluate', {'expression':expression, 'awaitPromise':True,
                                                   'returnByValue':True, 'timeout':8000})
            if focused.get('exceptionDetails') or (focused.get('result') or {}).get('value') != {'status':'ready'}:
                return False
            if _frame(call(3, 'Page.getFrameTree', {})) != frame:
                return False
            params = {'type':'keyDown', 'key':key, 'code':key, 'windowsVirtualKeyCode':_KEYS[key],
                      'nativeVirtualKeyCode':_KEYS[key]}
            if key == 'Enter':
                params.update(text='\r', unmodifiedText='\r')
            call(4, 'Input.dispatchKeyEvent', params)
            # Do not send key-up into a new document after key-down.
            if _frame(call(5, 'Page.getFrameTree', {})) != frame:
                return False
            call(6, 'Input.dispatchKeyEvent', {'type':'keyUp', 'key':key, 'code':key,
                                                'windowsVirtualKeyCode':_KEYS[key], 'nativeVirtualKeyCode':_KEYS[key]})
            return True
    except Exception:
        return False


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact key press is required')
    if not isinstance(proposal, dict) or set(proposal) != {'index','key','intent','target_id','control','snapshot'}:
        raise ValueError('invalid keyboard proposal')
    _arguments(proposal['index'], proposal['key'], proposal['intent'])
    control = proposal['control']
    if (not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(control, dict) or set(control) != {'kind','label','disabled'}
            or not isinstance(control['kind'], str) or not 0 < len(control['kind']) <= 80
            or not isinstance(control['label'], str) or not 0 < len(control['label']) <= 300
            or control['disabled'] is not False or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid keyboard proposal or digest')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_key_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        if db.execute('SELECT 1 FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this key press; investigate before retrying')
        for (prior_json,) in db.execute('SELECT proposal FROM browser_key_receipts'):
            prior = json.loads(prior_json)
            if all(prior.get(key) == proposal[key] for key in ('target_id','index','key','snapshot')):
                raise ValueError('this key, control and snapshot already have a receipt; investigate before retrying')
        db.execute('INSERT INTO browser_key_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        if _dispatch(port, target_id, proposal):
            db.execute('UPDATE browser_key_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256,
                    'note':'Key events were requested; inspect the page and live state to determine their effect.'}
        return {'error':'key_outcome_uncertain','sha256':sha256,
                'note':'Focus or key events may have had an effect; inspect live state before retrying.'}


def receipt(state_dir, sha256):
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_key_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        row = db.execute('SELECT proposal, status FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone()
    return {'sha256':sha256, 'receipt':None if row is None else {'proposal':json.loads(row[0]), 'status':row[1]}}


def receipts(state_dir, limit=50, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_key_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        total = db.execute('SELECT count(*) FROM browser_key_receipts').fetchone()[0]
        rows = db.execute('SELECT digest, proposal, status FROM browser_key_receipts ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
    return {'receipts':[{'sha256':digest, 'proposal':json.loads(proposal), 'status':status} for digest, proposal, status in rows],
            'total':total, 'offset':offset, 'truncated':offset + limit < total}
