"""Preview and request a single browser click with a durable local receipt."""
from contextlib import nullcontext
import hashlib
import hmac
import json
import re
import time

from websockets.sync.client import connect

from baselane_mcp.browser_shadow import extend as _extend_shadow
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.graphql_mutation import _database, _json


_SCRIPT = r'''(async () => {
 const args = ARGS;
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => document.getElementById(id)?.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
 const opaque = el => {
   // Native checkboxes and radios may intentionally use a transparent input with a visible label.
   let node = el.tagName === 'INPUT' && ['checkbox','radio'].includes((el.type || '').toLowerCase()) ? el.parentElement : el;
   for (; node; node = node.parentElement) if (getComputedStyle(node).opacity === '0') return false;
   return true;
 };

 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const visible = el => {
   const style = getComputedStyle(el);
   return el.getClientRects().length > 0 && style.visibility === 'visible' && style.display !== 'none' && opaque(el);
 };
 // Matches inspect_browser_controls, including non-clickable controls in the index.
 const controls = () => [...document.querySelectorAll('button, a[href], input, select, textarea, [contenteditable]:not([contenteditable="false"]), tbody tr, [role="row"], [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="tab"], [role="combobox"], [role="dialog"] div[tabindex="-1"]')]
   .filter(el => visible(el) && !el.closest('[hidden], [inert], [aria-hidden="true"]') &&
     !(el.tagName === 'INPUT' && ['hidden', 'password', 'file'].includes((el.type || '').toLowerCase())));
 const describe = el => {
   const tag = el.tagName.toLowerCase();
   const role = el.getAttribute('role');
   const label = (referencedLabel(el) || (el.getAttribute('aria-label') || '').trim() || (el.labels && [...el.labels].map(x => x.innerText).join(' ').trim()) ||
     (['input', 'textarea'].includes(tag) || el.isContentEditable ? el.getAttribute('placeholder') : '') ||
     (!el.isContentEditable && (['button', 'a', 'tr'].includes(tag) || ['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(role) || el.matches('[role="dialog"] div[tabindex="-1"]')) ? (el.innerText || '').trim() : '') ||
     (['button', 'a'].includes(tag) || role === 'button' ? el.getAttribute('title') : '') || '')
       .replace(/\s+/g, ' ').trim().slice(0, 300);
   return {kind:['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(role) && !['button','a'].includes(tag) ? 'role:' + role : tag, label, disabled:!!el.disabled || el.getAttribute('aria-disabled') === 'true'};
 };
 const capture = () => {
   if (!document.documentElement) return null;
   const fields = [...document.querySelectorAll('input, textarea, select')].map(el => ({
     value:el.value, checked:!!el.checked, selectedIndex:el.selectedIndex ?? null,
     selected:el.tagName === 'SELECT' ? [...el.options].map(x => !!x.selected) : null
   }));
   const data = JSON.stringify([location.href, document.documentElement.outerHTML, fields]);
   return data.length <= 4000000 ? data : null;
 };
 const nodes = controls(), el = nodes[args.index];
 if (!el) return {error:'control_not_found'};
 const info = describe(el);
 if (!['button','a','tr'].includes(info.kind) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(el.getAttribute('role')) && !el.matches('[role="dialog"] div[tabindex="-1"]') && !(el.tagName === 'INPUT' && el.readOnly && ['text','search'].includes((el.type || '').toLowerCase()))) return {error:'not_clickable'};
 if (!info.label || info.disabled) return {error:'control_unavailable'};
 const before = capture();
 if (before === null) return {error:'snapshot_unavailable'};
 const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(before));
 const digest = [...new Uint8Array(bytes)].map(x => x.toString(16).padStart(2, '0')).join('');
 const current = controls();
 if (!valid() || capture() !== before || current.length !== nodes.length ||
     current.some((node, i) => node !== nodes[i]) || !el.isConnected ||
     JSON.stringify(describe(el)) !== JSON.stringify(info)) return {error:'page_changed'};
 if (args.mode === 'preview') return {status:'ok', control:info, snapshot:digest};
 if (digest !== args.snapshot || info.kind !== args.control.kind || info.label !== args.control.label ||
     info.disabled !== args.control.disabled) return {error:'page_changed'};
 el.click();
 return {status:'requested'};
})()'''

_ERRORS = {'wrong_page', 'control_not_found', 'not_clickable', 'control_unavailable',
           'snapshot_unavailable', 'page_changed'}


_SCRIPT = _extend_shadow(_SCRIPT, snapshot=True)

def _run(port, target_id, args, script=None, errors=None, connection=None):
    expression = (script or _SCRIPT).replace('ARGS', json.dumps(args, ensure_ascii=True), 1)
    try:
        with (nullcontext(connection) if connection is not None else
              connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                      close_timeout=1, max_size=1000000, proxy=None)) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': expression, 'awaitPromise': True, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if set(value) == {'error'} and value['error'] in (errors or _ERRORS):
                    return value
                if args['mode'] == 'apply' and value == {'status': 'requested'}:
                    return value
                if args['mode'] == 'preview' and set(value) == {'status', 'control', 'snapshot'}:
                    control = value['control']
                    if (value['status'] == 'ok' and isinstance(value['snapshot'], str)
                            and re.fullmatch(r'[0-9a-f]{64}', value['snapshot'])
                            and isinstance(control, dict) and set(control) == {'kind', 'label', 'disabled'}
                            and isinstance(control['kind'], str) and len(control['kind']) <= 80
                            and isinstance(control['label'], str) and 0 < len(control['label']) <= 300
                            and control['disabled'] is False):
                        return value
                break
    except Exception:
        pass
    return {'error':'browser_request_failed'}


def _proposal_digest(proposal):
    return hashlib.sha256(_json(proposal).encode('utf-8')).hexdigest()


def _intent_id(value):
    if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value)):
        raise ValueError('intent_id must contain 1 to 128 letters, digits, underscores or hyphens')


def _tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS browser_click_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS browser_click_resolutions (digest TEXT PRIMARY KEY, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)')


def _check_repeat(db, proposal, matches):
    for prior_json, status, resolution in db.execute('SELECT r.proposal, r.status, s.outcome FROM browser_click_receipts r LEFT JOIN browser_click_resolutions s ON r.digest = s.digest'):
        prior = json.loads(prior_json)
        if matches(prior):
            if status not in ('applying', 'requested') or (status == 'applying' and resolution not in ('verified_applied', 'verified_not_applied')):
                raise ValueError('an earlier click outcome is uncertain; investigate and resolve it before another action')
            if not proposal.get('intent_id') or prior.get('intent_id') == proposal['intent_id']:
                raise ValueError('a separate click action requires a distinct intent_id and approval')


def prepare(index, intent, intent_id=None):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative control index')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')
    _intent_id(intent_id)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview', 'index':index})
    if 'error' in result:
        return result
    proposal = {'index':index, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    if intent_id is not None:
        proposal['intent_id'] = intent_id
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the actual page and intended effect. The snapshot includes open-shadow markup and form values, but does not cover iframe or closed-shadow-root contents, application memory or server state.'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact click is required')
    if (not isinstance(proposal, dict) or set(proposal) not in ({'index','intent','target_id','control','snapshot'}, {'index','intent','target_id','control','snapshot','intent_id'})
            or type(proposal['index']) is not int or not 0 <= proposal['index'] <= 1_000_000_000
            or not isinstance(proposal['intent'], str) or not proposal['intent'].strip() or len(proposal['intent']) > 2000
            or not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(proposal['control'], dict) or set(proposal['control']) != {'kind','label','disabled'}
            or not isinstance(proposal['control']['kind'], str) or not 0 < len(proposal['control']['kind']) <= 80
            or not isinstance(proposal['control']['label'], str) or not 0 < len(proposal['control']['label']) <= 300
            or proposal['control']['disabled'] is not False
            or not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid click proposal or digest')
    _intent_id(proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None:
        raise ValueError('invalid click intent_id')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_click_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this click; investigate before retrying')
        _check_repeat(db, proposal, lambda prior: all(prior.get(key) == proposal[key] for key in ('target_id', 'index', 'snapshot')))
        db.execute('INSERT INTO browser_click_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        result = _run(port, target_id, {'mode':'apply', 'index':proposal['index'],
                                        'control':proposal['control'], 'snapshot':proposal['snapshot']})
        # Even a failed CDP call may have reached the page. Keep applying until
        # the operator has investigated; no automatic retry is safe.
        if result == {'status':'requested'}:
            db.execute('UPDATE browser_click_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested', 'sha256':sha256,
                    'note':'The click was requested; inspect the page and live state to determine its effect.'}
        return {'error':'click_outcome_uncertain', 'sha256':sha256,
                'note':'Inspect the page and live state before any retry; the receipt remains applying.'}


def receipt(state_dir, sha256):
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        _tables(db)
        row = db.execute('SELECT proposal, status FROM browser_click_receipts WHERE digest = ?', (sha256,)).fetchone()
        resolution = db.execute('SELECT outcome, evidence, recorded_at FROM browser_click_resolutions WHERE digest = ?', (sha256,)).fetchone()
    item = None if row is None else {'proposal':json.loads(row[0]), 'status':row[1]}
    if item is not None and resolution:
        item['resolution'] = dict(zip(('outcome', 'evidence', 'recorded_at'), resolution))
    return {'sha256':sha256, 'receipt':item}


def receipts(state_dir, limit=50, offset=0):
    """List private click receipts so an interrupted caller can find its digest."""
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        _tables(db)
        total = db.execute('SELECT count(*) FROM browser_click_receipts').fetchone()[0]
        rows = db.execute('SELECT r.digest, r.proposal, r.status, s.outcome, s.evidence, s.recorded_at FROM browser_click_receipts r LEFT JOIN browser_click_resolutions s ON r.digest = s.digest ORDER BY r.rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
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
        row = db.execute('SELECT status FROM browser_click_receipts WHERE digest = ?', (sha256,)).fetchone()
        if row is None or row[0] != 'applying':
            raise ValueError('resolution requires an uncertain applying receipt')
        if db.execute('SELECT 1 FROM browser_click_resolutions WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('receipt already has a resolution')
        db.execute("INSERT INTO browser_click_resolutions VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))", (sha256, outcome, evidence.strip()))
        db.commit()
    result = receipt(state_dir, sha256)
    result['note'] = 'Resolution is a user assertion, not independent verification. A separate action requires a new preview and intent.'
    return result
