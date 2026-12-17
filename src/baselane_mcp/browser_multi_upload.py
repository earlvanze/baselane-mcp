"""Review and select multiple local files in one browser input."""
import base64
import hashlib
import hmac
import json
import mimetypes
import re

from baselane_mcp.browser_click import _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_upload import _SCRIPT as _SINGLE_SCRIPT, _ERRORS, _read_file, _upload_limit
from baselane_mcp.graphql_mutation import _database, _json

_CHECK = "if (el.tagName !== 'INPUT' || (el.type || '').toLowerCase() !== 'file') return {error:'not_clickable'};"
_SINGLE = r''' const data = atob(args.content);
 const uploadBytes = new Uint8Array(data.length);
 for (let i = 0; i < data.length; i++) uploadBytes[i] = data.charCodeAt(i);
 const transfer = new DataTransfer();
 transfer.items.add(new File([uploadBytes], args.filename, {type:args.mime_type}));'''
_MULTI = r''' if (!el.multiple) return {error:'not_clickable'};
 const transfer = new DataTransfer();
 for (const file of args.files) {
   const data = atob(file.content);
   const uploadBytes = new Uint8Array(data.length);
   for (let i = 0; i < data.length; i++) uploadBytes[i] = data.charCodeAt(i);
   transfer.items.add(new File([uploadBytes], file.filename, {type:file.mime_type}));
 }'''
if _CHECK not in _SINGLE_SCRIPT or _SINGLE not in _SINGLE_SCRIPT:
    raise RuntimeError('browser upload script is incompatible with multiple files')
_SCRIPT = _SINGLE_SCRIPT.replace(_CHECK, _CHECK + "\n if (!el.multiple) return {error:'not_clickable'};").replace(_SINGLE, _MULTI)


def _files(paths):
    if not isinstance(paths, list) or not 2 <= len(paths) <= 100:
        raise ValueError('paths must contain 2 to 100 absolute file paths')
    limit = _upload_limit()
    metadata, contents, total = [], [], 0
    for path in paths:
        filename, data = _read_file(path)
        total += len(data)
        if total > limit:
            raise ValueError('combined files exceed BASELANE_MAX_UPLOAD_BYTES')
        metadata.append({'path':path, 'filename':filename, 'size':len(data),
                         'file_sha256':hashlib.sha256(data).hexdigest(),
                         'mime_type':mimetypes.guess_type(filename)[0] or 'application/octet-stream'})
        contents.append(data)
    return metadata, contents


def _arguments(index, intent):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative file input index')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')


def prepare(index, paths, intent):
    _arguments(index, intent)
    files, _ = _files(paths)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview','index':index}, _SCRIPT, _ERRORS)
    if 'error' in result:
        return result
    proposal = {'index':index, 'files':files, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review every file, account, input and effect. Selection can immediately upload files; paths and metadata are stored in the private receipt.'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact file selection is required')
    if (not isinstance(proposal, dict) or set(proposal) != {'index','files','intent','target_id','control','snapshot'}
            or not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid file proposal or digest')
    _arguments(proposal['index'], proposal['intent'])
    files = proposal['files']
    if not isinstance(files, list) or not 2 <= len(files) <= 100 or any(not isinstance(f, dict) or set(f) != {'path','filename','size','file_sha256','mime_type'} for f in files):
        raise ValueError('invalid file list')
    current, contents = _files([f['path'] for f in files])
    control = proposal['control']
    if (current != files or any(type(f['size']) is not int for f in files)
            or not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(control, dict) or set(control) != {'kind','label','disabled'} or control['kind'] != 'input:file'
            or not isinstance(control['label'], str) or not 0 < len(control['label']) <= 300 or control['disabled'] is not False):
        raise ValueError('files changed or invalid file proposal')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_upload_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        if db.execute('SELECT 1 FROM browser_upload_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this file selection; investigate before retrying')
        for (prior_json,) in db.execute('SELECT proposal FROM browser_upload_receipts'):
            prior = json.loads(prior_json)
            if all(prior.get(key) == proposal[key] for key in ('target_id','index','snapshot')):
                raise ValueError('this input and page snapshot already have a receipt; investigate before retrying')
        db.execute('INSERT INTO browser_upload_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        encoded = [{'filename':f['filename'], 'mime_type':f['mime_type'], 'content':base64.b64encode(data).decode('ascii')}
                   for f, data in zip(files, contents)]
        result = _run(port, target_id, {'mode':'apply','index':proposal['index'], 'control':control,
                      'snapshot':proposal['snapshot'], 'files':encoded}, _SCRIPT, _ERRORS)
        if result == {'status':'requested'}:
            db.execute('UPDATE browser_upload_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256, 'note':'Inspect the page and live state to verify each upload.'}
        return {'error':'file_selection_outcome_uncertain','sha256':sha256,
                'note':'Inspect the page and live state before retrying; the receipt remains applying.'}
