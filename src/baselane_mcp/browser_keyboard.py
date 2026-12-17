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

_KEYS = {'Space':32, 'Enter':13, 'Escape':27, 'Tab':9, 'ArrowUp':38, 'ArrowDown':40,
         'ArrowLeft':37, 'ArrowRight':39, 'Home':36, 'End':35, 'PageUp':33, 'PageDown':34}
_CLICKABLE = "if (!['button','a','tr'].includes(info.kind) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(el.getAttribute('role')) && !el.matches('[role=\"dialog\"] div[tabindex=\"-1\"]') && !(el.tagName === 'INPUT' && el.readOnly && ['text','search'].includes((el.type || '').toLowerCase()))) return {error:'not_clickable'};"
if _CLICKABLE not in _CLICK_SCRIPT or ' el.click();' not in _CLICK_SCRIPT:
    raise RuntimeError('browser control script is incompatible with keyboard workflow')
_SCRIPT = _CLICK_SCRIPT.replace(_CLICKABLE, "if (typeof el.focus !== 'function') return {error:'not_focusable'};")
_SCRIPT = _SCRIPT.replace(' el.click();', """ el.focus({preventScroll:true});
 if (!valid() || (el.getRootNode?.().activeElement || document.activeElement) !== el || capture() !== before || !el.isConnected)
   return {error:'focus_changed_page'};""").replace("return {status:'requested'};", "return {status:'ready'};")
_SCRIPT_ERRORS = _ERRORS | {'not_focusable', 'focus_changed_page'}


def _arguments(index, key, intent, intent_id=None):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative control index')
    if not isinstance(key, str) or key not in _KEYS:
        raise ValueError('key must be one of: ' + ', '.join(_KEYS))
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')
    if intent_id is not None and (not isinstance(intent_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', intent_id)):
        raise ValueError('intent_id must contain 1 to 128 letters, digits, underscores or hyphens')


def prepare(index, key, intent, intent_id=None):
    _arguments(index, key, intent, intent_id)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview','index':index}, _SCRIPT, _SCRIPT_ERRORS)
    if 'error' in result:
        return result
    proposal = {'index':index, 'key':key, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    if intent_id is not None:
        proposal['intent_id'] = intent_id
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the control, key, account and effect. Focusing and keyboard events may change data or submit a form.'}


def _key_params(key, event_type):
    value = ' ' if key == 'Space' else key
    params = {'type':event_type, 'key':value, 'code':key,
              'windowsVirtualKeyCode':_KEYS[key], 'nativeVirtualKeyCode':_KEYS[key]}
    if event_type == 'keyDown' and key in ('Enter', 'Space'):
        text = '\r' if key == 'Enter' else ' '
        params.update(text=text, unmodifiedText=text)
    return params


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
            call(4, 'Input.dispatchKeyEvent', _key_params(key, 'keyDown'))
            # Do not send key-up into a new document after key-down.
            if _frame(call(5, 'Page.getFrameTree', {})) != frame:
                return False
            call(6, 'Input.dispatchKeyEvent', _key_params(key, 'keyUp'))
            return True
    except Exception:
        return False


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact key press is required')
    if not isinstance(proposal, dict) or set(proposal) not in ({'index','key','intent','target_id','control','snapshot'}, {'index','key','intent','target_id','control','snapshot','intent_id'}):
        raise ValueError('invalid keyboard proposal')
    _arguments(proposal['index'], proposal['key'], proposal['intent'], proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None:
        raise ValueError('invalid keyboard intent_id')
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
        _tables(db)
        if db.execute('SELECT 1 FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this key press; investigate before retrying')
        for prior_json, status, resolution in db.execute('SELECT r.proposal, r.status, s.outcome FROM browser_key_receipts r LEFT JOIN browser_key_resolutions s ON r.digest = s.digest'):
            prior = json.loads(prior_json)
            if all(prior.get(key) == proposal[key] for key in ('target_id','index','key','snapshot')):
                if status not in ('applying', 'requested') or (status == 'applying' and resolution not in ('verified_applied', 'verified_not_applied')):
                    raise ValueError('an earlier key outcome is uncertain; investigate and resolve it before another action')
                if not proposal.get('intent_id') or prior.get('intent_id') == proposal['intent_id']:
                    raise ValueError('a separate key action requires a distinct intent_id and approval')
        db.execute('INSERT INTO browser_key_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        if _dispatch(port, target_id, proposal):
            db.execute('UPDATE browser_key_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256,
                    'note':'Key events were requested; inspect the page and live state to determine their effect.'}
        return {'error':'key_outcome_uncertain','sha256':sha256,
                'note':'Focus or key events may have had an effect; inspect live state before retrying.'}


def _tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS browser_key_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS browser_key_resolutions (digest TEXT PRIMARY KEY, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)')


def receipt(state_dir, sha256):
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        _tables(db)
        row = db.execute('SELECT proposal, status FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone()
        resolution = db.execute('SELECT outcome, evidence, recorded_at FROM browser_key_resolutions WHERE digest = ?', (sha256,)).fetchone()
    item = None if row is None else {'proposal':json.loads(row[0]), 'status':row[1]}
    if item is not None and resolution:
        item['resolution'] = dict(zip(('outcome', 'evidence', 'recorded_at'), resolution))
    return {'sha256':sha256, 'receipt':item}


def receipts(state_dir, limit=50, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        _tables(db)
        total = db.execute('SELECT count(*) FROM browser_key_receipts').fetchone()[0]
        rows = db.execute('SELECT r.digest, r.proposal, r.status, s.outcome, s.evidence, s.recorded_at FROM browser_key_receipts r LEFT JOIN browser_key_resolutions s ON r.digest = s.digest ORDER BY r.rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
    items = []
    for digest, proposal, status, outcome, evidence, recorded_at in rows:
        item = {'sha256':digest, 'proposal':json.loads(proposal), 'status':status}
        if outcome is not None:
            item['resolution'] = {'outcome':outcome, 'evidence':evidence, 'recorded_at':recorded_at}
        items.append(item)
    return {'receipts':items,
            'total':total, 'offset':offset, 'truncated':offset + limit < total}


def resolve_receipt(state_dir, sha256, outcome, evidence, confirm=False):
    if confirm is not True:
        raise ValueError('explicit confirmation of this resolution is required')
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    if outcome not in ('verified_applied', 'verified_not_applied'):
        raise ValueError('outcome must be verified_applied or verified_not_applied')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise ValueError('evidence must be a nonempty string of at most 4000 characters')
    with _database(state_dir) as db:
        _tables(db)
        row = db.execute('SELECT status FROM browser_key_receipts WHERE digest = ?', (sha256,)).fetchone()
        if row is None or row[0] != 'applying':
            raise ValueError('resolution requires an uncertain applying receipt')
        if db.execute('SELECT 1 FROM browser_key_resolutions WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('receipt already has a resolution')
        db.execute("INSERT INTO browser_key_resolutions VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))", (sha256, outcome, evidence.strip()))
        db.commit()
    result = receipt(state_dir, sha256)
    result['note'] = 'Resolution is a user assertion, not independent verification. A separate action requires a new preview and intent.'
    return result
