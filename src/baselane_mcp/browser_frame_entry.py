"""Preview and request an approved field change in an embedded frame."""
import hmac
import json
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_click import _intent_id, _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_form_entry import _arguments, _tables, _SCRIPT as _FORM
from baselane_mcp.browser_frame_click import _CLICK, _parent_snapshot
from baselane_mcp.browser_frame_controls import _frame_identity
from baselane_mcp.graphql_mutation import _database, _json

# Match the frame inventory's ordering while using the top-level field rules.
_validation = _FORM[_FORM.index("const type = (el.type || '').toLowerCase();"):_FORM.index(" if (!info.label || info.disabled)")]
_action = _FORM[_FORM.index(" if (el.tagName === 'INPUT' && ['checkbox','radio'].includes(type))", _FORM.index("if (args.mode === 'preview')")):_FORM.index(" return {status:'requested'};")]
_click_check = "const role=el.getAttribute('role');\n if (!['BUTTON','A'].includes(el.tagName) && !['button','link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox'].includes(role)) return {error:'not_clickable'};"
_SCRIPT = _CLICK.replace(_click_check, _validation).replace("el.click(); return {status:'requested'};", _action + " return {status:'requested'};")
_ERRORS = {'control_not_found', 'not_editable', 'invalid_value', 'control_unavailable', 'wrong_page', 'snapshot_unavailable', 'page_changed'}


def _args(frame_index, index, value, intent, intent_id):
    if type(frame_index) is not int or not 0 <= frame_index <= 1_000_000_000:
        raise ValueError('frame_index must be a nonnegative integer')
    _arguments(index, value, intent)
    _intent_id(intent_id)


def prepare(frame_index, index, value, intent, intent_id=None):
    _args(frame_index, index, value, intent, intent_id)
    target = _browser_target()
    if isinstance(target, dict): return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            parent = _parent_snapshot(top, 3)
            with frame_connection(top, connect, port, frame_id) as frame:
                result = _run(port, frame_id, {'mode':'preview','index':index,'value':value}, _SCRIPT, _ERRORS, frame)
            if 'error' in result: return result
            if _frame_identity(top, frame_index, 4) != (frame_id, backend_id) or _parent_snapshot(top, 6) != parent:
                return {'error':'page_changed'}
        proposal = {'frame_index':frame_index,'index':index,'value':value,'intent':intent.strip(),'target_id':target_id,
                    'frame_id':frame_id,'backend_id':backend_id,'parent_snapshot':parent,'control':result['control'],'snapshot':result['snapshot']}
        if intent_id is not None: proposal['intent_id'] = intent_id
        return {'proposal':proposal,'sha256':_proposal_digest(proposal),
                'note':'Review the field, value, account and effect. Input events may save immediately. The value is private and will be stored in a local receipt.'}
    except Exception:
        return {'error':'frame_preview_failed'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True: raise ValueError('explicit approval of this exact field change is required')
    keys = {'frame_index','index','value','intent','target_id','frame_id','backend_id','parent_snapshot','control','snapshot'}
    if not isinstance(proposal, dict) or set(proposal) not in (keys, keys | {'intent_id'}):
        raise ValueError('invalid frame field proposal')
    _args(proposal['frame_index'], proposal['index'], proposal['value'], proposal['intent'], proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None: raise ValueError('invalid intent_id')
    c = proposal['control']
    if (any(not isinstance(proposal[k], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal[k]) for k in ('target_id','frame_id'))
            or type(proposal['backend_id']) is not int or proposal['backend_id'] <= 0
            or any(not isinstance(proposal[k], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal[k]) for k in ('parent_snapshot','snapshot'))
            or not isinstance(c, dict) or set(c) != {'kind','label','disabled'} or not isinstance(c['kind'], str) or not 0 < len(c['kind']) <= 80
            or not isinstance(c['label'], str) or not 0 < len(c['label']) <= 300 or c['disabled'] is not False
            or not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid frame field proposal or digest')
    target = _browser_target()
    if isinstance(target, dict): return target
    port, target_id = target
    if target_id != proposal['target_id']: return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        _tables(db)
        if db.execute('SELECT 1 FROM browser_form_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this field change; investigate before retrying')
        for prior_json, status, resolution in db.execute('SELECT r.proposal, r.status, s.outcome FROM browser_form_receipts r LEFT JOIN browser_form_resolutions s ON r.digest = s.digest'):
            prior = json.loads(prior_json)
            if all(prior.get(k) == proposal[k] for k in ('target_id','frame_id','index','snapshot')):
                if status not in ('applying','requested') or (status == 'applying' and resolution not in ('verified_applied','verified_not_applied')):
                    raise ValueError('an earlier field change is uncertain; investigate and resolve it before another action')
                if not proposal.get('intent_id') or prior.get('intent_id') == proposal['intent_id']:
                    raise ValueError('a separate field change requires a distinct intent_id and approval')
        db.execute('INSERT INTO browser_form_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        try:
            with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=1000000, proxy=None) as top:
                if (_frame_identity(top, proposal['frame_index'], 1) != (proposal['frame_id'], proposal['backend_id'])
                        or _parent_snapshot(top, 3) != proposal['parent_snapshot']):
                    raise ValueError('parent page changed')
                with frame_connection(top, connect, port, proposal['frame_id']) as frame:
                    result = _run(port, proposal['frame_id'], {'mode':'apply','index':proposal['index'],'value':proposal['value'],
                                  'control':c,'snapshot':proposal['snapshot']}, _SCRIPT, _ERRORS, frame)
            if result == {'status':'requested'}:
                db.execute('UPDATE browser_form_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
                db.commit()
                return {'status':'requested','sha256':sha256,'note':'Inspect the page and live state to determine the effect.'}
        except Exception:
            pass
        return {'error':'field_change_outcome_uncertain','sha256':sha256,
                'note':'Inspect the page and live state before retrying; the receipt remains applying.'}
