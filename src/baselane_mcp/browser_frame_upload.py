"""Inspect and select local files in an embedded frame."""
import base64
import hashlib
import hmac
import mimetypes
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_click import _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_click import _CLICK, _ERRORS, _args, _parent_snapshot
from baselane_mcp.browser_frame_controls import _call, _frame_identity
from baselane_mcp.browser_multi_upload import _files as _multi_files
from baselane_mcp.browser_upload import _INVENTORY, _read_file, _tables, _check_repeat
from baselane_mcp.graphql_mutation import _database, _json

# File indices have their own ordering, including inputs hidden behind buttons.
_start = _CLICK.index(' const offset =')
_end = _CLICK.index(' const el=nodes[args.index]')
_nodes = r''' const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => (el.getRootNode?.()?.getElementById?.(id) || document.getElementById?.(id))?.textContent || '').join(' ').replace(/\s+/g,' ').trim();
 const getNodes=()=>shadowQuery('input[type="file"]');
 const nodes=getNodes();
 const controls=nodes.slice(args.index,args.index+1).map(el => ({kind:'input:file',
   label:(referencedLabel(el) || el.getAttribute('aria-label') ||
     (el.labels && [...el.labels].map(x=>x.innerText || x.textContent || '').join(' ')) ||
     el.getAttribute('name') || el.id || 'Unlabeled file input').replace(/\s+/g,' ').trim().slice(0,300),
   disabled:!!el.disabled || el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true'}));
'''
_check = "const role=el.getAttribute('role');\n if (!['BUTTON','A'].includes(el.tagName) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox'].includes(role)) return {error:'not_clickable'};"
_action = r'''const transfer=new DataTransfer();
 for (const file of args.files) {
   const data=atob(file.content), bytes=new Uint8Array(data.length);
   for (let i=0;i<data.length;i++) bytes[i]=data.charCodeAt(i);
   transfer.items.add(new File([bytes],file.filename,{type:file.mime_type}));
 }
 el.files=transfer.files;
 el.dispatchEvent(new Event('input',{bubbles:true,composed:true}));
 el.dispatchEvent(new Event('change',{bubbles:true,composed:true})); return {status:'requested'};'''
_SCRIPT = (_CLICK[:_start] + _nodes + _CLICK[_end:]).replace(_check, "if (args.count > 1 && !el.multiple) return {error:'not_clickable'};").replace("el.click(); return {status:'requested'};", _action)
_INVENTORY_FRAME = _INVENTORY.replace("if (location.origin !== 'https://app.baselane.com' || /^\\/(login|signin)(\\/|$)/i.test(location.pathname)) return {error:'wrong_page'};", "if (!/^https?:\\/\\//.test(location.origin)) return {error:'wrong_page'};")
_INVENTORY_FRAME = _INVENTORY_FRAME.replace('location.origin', 'self.origin')


def _files(paths):
    if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
        raise ValueError('paths must contain 1 to 100 absolute file paths')
    if len(paths) > 1:
        return _multi_files(paths)
    filename, data = _read_file(paths[0])
    return ([{'path':paths[0], 'filename':filename, 'size':len(data),
              'file_sha256':hashlib.sha256(data).hexdigest(),
              'mime_type':mimetypes.guess_type(filename)[0] or 'application/octet-stream'}], [data])


def inspect(frame_index, offset=0, limit=100):
    _args(frame_index, 0, 'inspect file inputs', None)
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('offset must be nonnegative and limit must be 1 to 200')
    target = _browser_target()
    if isinstance(target, dict): return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                origin_result = _call(frame, 1, 'Runtime.evaluate', {'expression':'self.origin', 'returnByValue':True, 'timeout':8000})
                origin = (origin_result.get('result') or {}).get('value')
                if origin_result.get('exceptionDetails') or not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin): raise ValueError('unsupported origin')
                expression = _INVENTORY_FRAME.replace('OFFSET', str(offset)).replace('LIMIT', str(limit))
                result = _call(frame, 2, 'Runtime.evaluate', {'expression':expression, 'returnByValue':True, 'timeout':8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict): raise ValueError('inspection failed')
                after = _call(frame, 3, 'Runtime.evaluate', {'expression':'self.origin', 'returnByValue':True, 'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin: raise ValueError('frame navigated')
            if _frame_identity(top, frame_index, 3) != (frame_id, backend_id): raise ValueError('frame changed')
        rows = value.get('inputs')
        if (value.get('status') != 'ok' or type(value.get('total')) is not int or value['total'] < 0 or value.get('offset') != offset
                or not isinstance(rows, list) or len(rows) != min(limit, max(0, value['total'] - offset))
                or any(not isinstance(row, dict) or set(row) != {'label','disabled','multiple','accept','visible'}
                       or not isinstance(row['label'], str) or len(row['label']) > 300
                       or not isinstance(row['accept'], str) or len(row['accept']) > 500
                       or any(type(row[k]) is not bool for k in ('disabled','multiple','visible')) for row in rows)):
            raise ValueError('invalid inspection response')
        return value
    except Exception:
        return {'error':'frame_inspection_failed'}


def prepare(frame_index, index, paths, intent, intent_id=None):
    _args(frame_index, index, intent, intent_id)
    files, _ = _files(paths)
    target = _browser_target()
    if isinstance(target, dict): return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            parent = _parent_snapshot(top, 3)
            with frame_connection(top, connect, port, frame_id) as frame:
                result = _run(port, frame_id, {'mode':'preview','index':index,'count':len(files)}, _SCRIPT, _ERRORS, frame)
            if 'error' in result: return result
            if _frame_identity(top, frame_index, 4) != (frame_id, backend_id) or _parent_snapshot(top, 6) != parent:
                return {'error':'page_changed'}
        proposal = {'frame_index':frame_index,'index':index,'files':files,'intent':intent.strip(),'target_id':target_id,
                    'frame_id':frame_id,'backend_id':backend_id,'parent_snapshot':parent,'control':result['control'],'snapshot':result['snapshot']}
        if intent_id is not None: proposal['intent_id'] = intent_id
        return {'proposal':proposal,'sha256':_proposal_digest(proposal),
                'note':'Review every file, account, frame and input. Selection can upload immediately; paths and metadata are stored in the private receipt.'}
    except Exception:
        return {'error':'frame_preview_failed'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True: raise ValueError('explicit approval of this exact file selection is required')
    keys = {'frame_index','index','files','intent','target_id','frame_id','backend_id','parent_snapshot','control','snapshot'}
    if not isinstance(proposal, dict) or set(proposal) not in (keys, keys | {'intent_id'}): raise ValueError('invalid proposal')
    _args(proposal['frame_index'], proposal['index'], proposal['intent'], proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None: raise ValueError('invalid intent_id')
    files = proposal['files']
    if not isinstance(files, list) or not 1 <= len(files) <= 100 or any(not isinstance(f, dict) or set(f) != {'path','filename','size','file_sha256','mime_type'} for f in files): raise ValueError('invalid file list')
    current, contents = _files([f['path'] for f in files])
    c = proposal['control']
    if (current != files or any(type(f['size']) is not int for f in files)
            or any(not isinstance(proposal[k], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal[k]) for k in ('target_id','frame_id'))
            or type(proposal['backend_id']) is not int or proposal['backend_id'] <= 0
            or any(not isinstance(proposal[k], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal[k]) for k in ('parent_snapshot','snapshot'))
            or not isinstance(c, dict) or set(c) != {'kind','label','disabled'} or c['kind'] != 'input:file'
            or not isinstance(c['label'], str) or not 0 < len(c['label']) <= 300 or c['disabled'] is not False
            or not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('files changed or invalid proposal')
    target = _browser_target()
    if isinstance(target, dict): return target
    port, target_id = target
    if target_id != proposal['target_id']: return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_upload_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this file selection; investigate before retrying')
        _check_repeat(db, proposal)
        db.execute('INSERT INTO browser_upload_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        try:
            with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
                if _frame_identity(top, proposal['frame_index'], 1) != (proposal['frame_id'], proposal['backend_id']) or _parent_snapshot(top, 3) != proposal['parent_snapshot']:
                    raise ValueError('parent page changed')
                encoded = [{'filename':f['filename'],'mime_type':f['mime_type'],'content':base64.b64encode(data).decode('ascii')} for f, data in zip(files, contents)]
                with frame_connection(top, connect, port, proposal['frame_id']) as frame:
                    result = _run(port, proposal['frame_id'], {'mode':'apply','index':proposal['index'],'count':len(files),'control':c,'snapshot':proposal['snapshot'],'files':encoded}, _SCRIPT, _ERRORS, frame)
            if result == {'status':'requested'}:
                db.execute('UPDATE browser_upload_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
                db.commit()
                return {'status':'requested','sha256':sha256,'note':'Inspect the page and live state to verify each upload.'}
        except Exception:
            pass
        return {'error':'file_selection_outcome_uncertain','sha256':sha256,'note':'Inspect the page and live state before retrying; the receipt remains applying.'}
