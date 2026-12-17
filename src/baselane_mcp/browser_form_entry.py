"""Preview and request one text-like browser field change with a durable receipt."""
import hmac
import json
import re

from baselane_mcp.browser_click import _SCRIPT as _CLICK_SCRIPT, _ERRORS, _proposal_digest, _run
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.graphql_mutation import _database, _json

# Reuse the click workflow's control ordering, page snapshot, and stale-page checks.
_SCRIPT = _CLICK_SCRIPT.replace(
    "if (!['button','a','tr'].includes(info.kind) && !['button','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','row'].includes(el.getAttribute('role')) && !el.matches('[role=\"dialog\"] div[tabindex=\"-1\"]') && !(el.tagName === 'INPUT' && el.readOnly && ['text','search'].includes((el.type || '').toLowerCase()))) return {error:'not_clickable'};",
    """const type = (el.type || '').toLowerCase();
 if (!(el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || (el.tagName === 'INPUT' &&
   ['text','search','email','tel','url','number','date','month','week','time','datetime-local','checkbox','radio'].includes(type))))
   return {error:'not_editable'};
 if (el.readOnly || /(?:one-time-code|password|cc-)/i.test(el.autocomplete || '')) return {error:'not_editable'};
 if (el.tagName === 'SELECT') {
   if (el.multiple) {
     if (!Array.isArray(args.value) || new Set(args.value).size !== args.value.length) return {error:'invalid_value'};
     const options = [...el.options];
     for (const value of args.value) {
       const matches = options.filter(option => option.value === value);
       if (matches.length !== 1 || ((matches[0].disabled || matches[0].closest('optgroup:disabled')) && !matches[0].selected)) return {error:'invalid_value'};
     }
     if (options.some(option => option.selected && (option.disabled || option.closest('optgroup:disabled')) && !args.value.includes(option.value))) return {error:'invalid_value'};
   } else {
     if (typeof args.value !== 'string') return {error:'invalid_value'};
     const matches = [...el.options].filter(option => option.value === args.value);
     if (matches.length !== 1 || matches[0].disabled || matches[0].closest('optgroup:disabled')) return {error:'invalid_value'};
   }
 } else if (typeof args.value !== 'string') return {error:'invalid_value'};
 else if (type === 'checkbox' || type === 'radio') {
   if (!['true','false'].includes(args.value) || (type === 'radio' && args.value !== 'true')) return {error:'invalid_value'};
 } else {
   const probe = el.cloneNode(false);
   probe.value = args.value;
   if (probe.value !== args.value) return {error:'invalid_value'};
 }""")
_SCRIPT = _SCRIPT.replace("return {kind:", "return {kind:tag === 'input' ? 'input:' + (el.type || 'text').toLowerCase() : ")
_SCRIPT = _SCRIPT.replace("el.click();", """if (el.tagName === 'INPUT' && ['checkbox','radio'].includes(type)) {
   if (el.checked !== (args.value === 'true')) el.click();
 } else {
   if (el.tagName === 'SELECT' && el.multiple) {
     for (const option of el.options) option.selected = args.value.includes(option.value);
   } else {
   const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype :
     el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
   Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, args.value);
   }
   el.dispatchEvent(new Event('input', {bubbles:true}));
   el.dispatchEvent(new Event('change', {bubbles:true}));
 }""")
_ERRORS = _ERRORS | {'not_editable', 'invalid_value'}


def _arguments(index, value, intent):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative control index')
    if isinstance(value, str):
        valid_value = len(value) <= 10000
    else:
        valid_value = (isinstance(value, list) and len(value) <= 100
                       and all(isinstance(item, str) for item in value)
                       and sum(len(item) for item in value) <= 10000
                       and len(set(value)) == len(value))
    if not valid_value:
        raise ValueError('value must be a string or a list of up to 100 unique strings, totaling at most 10000 characters')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')


def prepare(index, value, intent):
    _arguments(index, value, intent)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview', 'index':index, 'value':value}, _SCRIPT, _ERRORS)
    if 'error' in result:
        return result
    proposal = {'index':index, 'value':value, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the field, value, account and effect. Input events may immediately save changes. The value is private and will be stored in a local receipt.'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact field change is required')
    if not isinstance(proposal, dict) or set(proposal) != {'index','value','intent','target_id','control','snapshot'}:
        raise ValueError('invalid field proposal')
    _arguments(proposal['index'], proposal['value'], proposal['intent'])
    control = proposal['control']
    if (not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(control, dict) or set(control) != {'kind','label','disabled'}
            or not isinstance(control['kind'], str) or not 0 < len(control['kind']) <= 80
            or not isinstance(control['label'], str) or not 0 < len(control['label']) <= 300
            or control['disabled'] is not False or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid field proposal or digest')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    if target_id != proposal['target_id']:
        return {'error':'browser_target_changed'}
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_form_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        if db.execute('SELECT 1 FROM browser_form_receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this field change; investigate before retrying')
        for (prior_json,) in db.execute('SELECT proposal FROM browser_form_receipts'):
            prior = json.loads(prior_json)
            if all(prior.get(key) == proposal[key] for key in ('target_id', 'index', 'snapshot')):
                raise ValueError('this field and page snapshot already have a receipt; investigate before retrying')
        db.execute('INSERT INTO browser_form_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        result = _run(port, target_id, {'mode':'apply', 'index':proposal['index'], 'value':proposal['value'],
                                      'control':control, 'snapshot':proposal['snapshot']}, _SCRIPT, _ERRORS)
        if result == {'status':'requested'}:
            db.execute('UPDATE browser_form_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested', 'sha256':sha256,
                    'note':'The field change was requested; inspect the page and live state to determine its effect.'}
        return {'error':'field_change_outcome_uncertain', 'sha256':sha256,
                'note':'Inspect the page and live state before retrying; the receipt remains applying.'}


def receipt(state_dir, sha256):
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_form_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        row = db.execute('SELECT proposal, status FROM browser_form_receipts WHERE digest = ?', (sha256,)).fetchone()
    return {'sha256':sha256, 'receipt':None if row is None else {'proposal':json.loads(row[0]), 'status':row[1]}}


def receipts(state_dir, limit=50, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        db.execute('CREATE TABLE IF NOT EXISTS browser_form_receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
        total = db.execute('SELECT count(*) FROM browser_form_receipts').fetchone()[0]
        rows = db.execute('SELECT digest, proposal, status FROM browser_form_receipts ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit, offset)).fetchall()
    return {'receipts':[{'sha256':digest, 'proposal':json.loads(proposal), 'status':status} for digest, proposal, status in rows],
            'total':total, 'offset':offset, 'truncated':offset + limit < total}
