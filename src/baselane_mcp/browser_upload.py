"""Review and select one local file in an existing Baselane browser tab."""
import base64
import hashlib
import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import stat
import time

from websockets.sync.client import connect

from baselane_mcp.browser_click import _SCRIPT as _CLICK_SCRIPT, _ERRORS, _proposal_digest, _run, _intent_id
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_shadow import _HELPERS
from baselane_mcp.graphql_mutation import _database, _json

# File inputs are frequently hidden behind a visible upload button. Their indices
# are deliberately separate from the visible-control inventory.
_START = _CLICK_SCRIPT.index(' const controls = () =>')
_END = _CLICK_SCRIPT.index(' const capture = () =>', _START)
_UPLOAD_CONTROLS = r''' const controls = () => shadowQuery('input[type="file"]');
 const describe = el => {
   const label = (referencedLabel(el) || el.getAttribute('aria-label') ||
     (el.labels && [...el.labels].map(x => x.innerText || x.textContent || '').join(' ')) ||
     el.getAttribute('name') || el.id || 'Unlabeled file input').replace(/\s+/g, ' ').trim().slice(0, 300);
   return {kind:'input:file', label, disabled:!!el.disabled || el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true'};
 };
'''
_SCRIPT = _CLICK_SCRIPT[:_START] + _UPLOAD_CONTROLS + _CLICK_SCRIPT[_END:]
_OLD_CHECK = "if (!['button','a','tr'].includes(info.kind) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox','row'].includes(el.getAttribute('role')) && !el.matches('[role=\"dialog\"] div[tabindex=\"-1\"]') && !(el.tagName === 'INPUT' && el.readOnly && ['text','search'].includes((el.type || '').toLowerCase()))) return {error:'not_clickable'};"
_SCRIPT = _SCRIPT.replace(_OLD_CHECK, "if (el.tagName !== 'INPUT' || (el.type || '').toLowerCase() !== 'file') return {error:'not_clickable'};")
_SCRIPT = _SCRIPT.replace(' el.click();', r''' const data = atob(args.content);
 const uploadBytes = new Uint8Array(data.length);
 for (let i = 0; i < data.length; i++) uploadBytes[i] = data.charCodeAt(i);
 const transfer = new DataTransfer();
 transfer.items.add(new File([uploadBytes], args.filename, {type:args.mime_type}));
 el.files = transfer.files;
 el.dispatchEvent(new Event('input', {bubbles:true,composed:true}));
 el.dispatchEvent(new Event('change', {bubbles:true,composed:true}));''')

_INVENTORY = r'''(() => {
 if (location.origin !== 'https://app.baselane.com' || /^\/(login|signin)(\/|$)/i.test(location.pathname)) return {error:'wrong_page'};
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => (el.getRootNode?.()?.getElementById?.(id) || document.getElementById?.(id))?.textContent || '').join(' ').replace(/\s+/g, ' ').trim();
 const nodes = shadowQuery('input[type="file"]');
 const rows = nodes.slice(OFFSET, OFFSET + LIMIT).map(el => {
   const style = getComputedStyle(el);
   const label = (referencedLabel(el) || el.getAttribute('aria-label') ||
     (el.labels && [...el.labels].map(x => x.innerText || x.textContent || '').join(' ')) ||
     el.getAttribute('name') || el.id || 'Unlabeled file input').replace(/\s+/g, ' ').trim().slice(0, 300);
   return {label, disabled:!!el.disabled || el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true',
     multiple:!!el.multiple, accept:(el.getAttribute('accept') || '').slice(0, 500),
     visible:!!el.getClientRects().length && style.visibility === 'visible' && style.display !== 'none' && !hiddenInTree(el)};
 });
 return {status:'ok', total:nodes.length, offset:OFFSET, inputs:rows};
})()'''
_INVENTORY = _INVENTORY.replace('(() => {', '(() => {' + _HELPERS, 1)


def inspect(offset=0, limit=100):
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('offset must be nonnegative and limit must be 1 to 200')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    expression = _INVENTORY.replace('OFFSET', str(offset)).replace('LIMIT', str(limit))
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id':1, 'method':'Runtime.evaluate', 'params':{'expression':expression, 'returnByValue':True, 'timeout':8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value == {'error':'wrong_page'}:
                    return value
                rows = value.get('inputs')
                if (value.get('status') == 'ok' and type(value.get('total')) is int and value['total'] >= 0
                        and value.get('offset') == offset and isinstance(rows, list)
                        and len(rows) == min(limit, max(0, value['total'] - offset))
                        and all(isinstance(row, dict) and set(row) == {'label','disabled','multiple','accept','visible'}
                                and isinstance(row['label'], str) and len(row['label']) <= 300
                                and isinstance(row['accept'], str) and len(row['accept']) <= 500
                                and all(type(row[key]) is bool for key in ('disabled','multiple','visible')) for row in rows)):
                    return value
                break
    except Exception:
        pass
    return {'error':'browser_request_failed'}


def _upload_limit():
    try:
        limit = int(os.environ.get('BASELANE_MAX_UPLOAD_BYTES', str(20 * 1024 * 1024)))
        if limit < 1:
            raise ValueError()
    except ValueError:
        raise ValueError('BASELANE_MAX_UPLOAD_BYTES must be a positive integer') from None
    return limit


def _read_file(path):
    if not isinstance(path, str) or not path or not Path(path).is_absolute() or len(path) > 4096:
        raise ValueError('file path must be absolute')
    limit = _upload_limit()
    filename = Path(path).name
    if not filename or len(filename) > 255 or any(ord(char) < 32 or ord(char) == 127 for char in filename):
        raise ValueError('invalid filename')
    flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('file must be a regular file')
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('file exceeds BASELANE_MAX_UPLOAD_BYTES')
    return filename, data


def _arguments(index, path, intent):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative file input index')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')
    return _read_file(path)


def _tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS browser_upload_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS browser_upload_resolutions (digest TEXT PRIMARY KEY, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)')


def _check_repeat(db, proposal):
    for prior_json, status, resolution in db.execute('SELECT r.proposal, r.status, s.outcome FROM browser_upload_receipts r LEFT JOIN browser_upload_resolutions s ON r.digest = s.digest'):
        prior = json.loads(prior_json)
        if (all(prior.get(key) == proposal[key] for key in ('target_id','index','snapshot'))
                and prior.get('frame_id') == proposal.get('frame_id')):
            if status not in ('applying', 'requested') or (status == 'applying' and resolution not in ('verified_applied', 'verified_not_applied', 'verified_partially_applied')):
                raise ValueError('an earlier file selection outcome is uncertain; investigate and resolve it before another action')
            if not proposal.get('intent_id') or prior.get('intent_id') == proposal['intent_id']:
                raise ValueError('a separate file selection requires a distinct intent_id and approval')


def prepare(index, path, intent, intent_id=None):
    _intent_id(intent_id)
    filename, data = _arguments(index, path, intent)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview','index':index}, _SCRIPT, _ERRORS)
    if 'error' in result:
        return result
    proposal = {'index':index, 'path':path, 'filename':filename, 'size':len(data),
                'file_sha256':hashlib.sha256(data).hexdigest(),
                'mime_type':mimetypes.guess_type(filename)[0] or 'application/octet-stream',
                'intent':intent.strip(), 'target_id':target_id, 'control':result['control'], 'snapshot':result['snapshot']}
    if intent_id is not None:
        proposal['intent_id'] = intent_id
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the account, input, file and effect. Selecting a file can immediately upload it; its path and metadata are stored in the private receipt.'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact file selection is required')
    keys = {'index','path','filename','size','file_sha256','mime_type','intent','target_id','control','snapshot'}
    if (not isinstance(proposal, dict) or set(proposal) not in (keys, keys | {'intent_id'}) or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256) or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid file proposal or digest')
    _intent_id(proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None:
        raise ValueError('invalid file selection intent_id')
    filename, data = _arguments(proposal['index'], proposal['path'], proposal['intent'])
    control = proposal['control']
    if (filename != proposal['filename'] or type(proposal['size']) is not int or len(data) != proposal['size']
            or not isinstance(proposal['file_sha256'], str) or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), proposal['file_sha256'])
            or proposal['mime_type'] != (mimetypes.guess_type(filename)[0] or 'application/octet-stream')
            or not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(control, dict) or set(control) != {'kind','label','disabled'} or control['kind'] != 'input:file'
            or not isinstance(control['label'], str) or not 0 < len(control['label']) <= 300 or control['disabled'] is not False):
        raise ValueError('file changed or invalid file proposal')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_upload_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this file selection; investigate before retrying')
        _check_repeat(db, proposal)
        db.execute('INSERT INTO browser_upload_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        result = _run(port, target_id, {'mode':'apply','index':proposal['index'], 'control':control,
                      'snapshot':proposal['snapshot'], 'filename':filename, 'mime_type':proposal['mime_type'],
                      'content':base64.b64encode(data).decode('ascii')}, _SCRIPT, _ERRORS)
        if result == {'status':'requested'}:
            db.execute('UPDATE browser_upload_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256, 'note':'Inspect the page and live state to verify the upload.'}
        return {'error':'file_selection_outcome_uncertain','sha256':sha256,
                'note':'Inspect the page and live state before retrying; the receipt remains applying.'}


def receipt(state_dir, sha256):
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        _tables(db)
        row = db.execute('SELECT proposal, status FROM browser_upload_receipts WHERE digest = ?', (sha256,)).fetchone()
        resolution = db.execute('SELECT outcome, evidence, recorded_at FROM browser_upload_resolutions WHERE digest = ?', (sha256,)).fetchone()
    item = None if row is None else {'proposal':json.loads(row[0]), 'status':row[1]}
    if item is not None and resolution:
        item['resolution'] = dict(zip(('outcome', 'evidence', 'recorded_at'), resolution))
    return {'sha256':sha256, 'receipt':item}


def receipts(state_dir, limit=50, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        _tables(db)
        total = db.execute('SELECT count(*) FROM browser_upload_receipts').fetchone()[0]
        rows = db.execute('SELECT r.digest, r.proposal, r.status, s.outcome, s.evidence, s.recorded_at FROM browser_upload_receipts r LEFT JOIN browser_upload_resolutions s ON r.digest = s.digest ORDER BY r.rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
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
    if outcome not in ('verified_applied', 'verified_not_applied', 'verified_partially_applied'):
        raise ValueError('outcome must be verified_applied, verified_not_applied, or verified_partially_applied')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise ValueError('evidence must be a nonempty string of at most 4000 characters')
    with _database(state_dir) as db:
        _tables(db)
        row = db.execute('SELECT status, proposal FROM browser_upload_receipts WHERE digest = ?', (sha256,)).fetchone()
        if row is None or row[0] != 'applying':
            raise ValueError('resolution requires an uncertain applying receipt')
        if outcome == 'verified_partially_applied' and len(json.loads(row[1]).get('files', [])) < 2:
            raise ValueError('a partial outcome requires a multiple-file selection')
        if db.execute('SELECT 1 FROM browser_upload_resolutions WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('receipt already has a resolution')
        db.execute("INSERT INTO browser_upload_resolutions VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))", (sha256, outcome, evidence.strip()))
        db.commit()
    result = receipt(state_dir, sha256)
    result['note'] = 'Resolution is a user assertion, not independent verification. Investigate every file before a separate action.'
    return result
