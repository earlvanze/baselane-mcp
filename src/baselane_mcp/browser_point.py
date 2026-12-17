"""Preview and dispatch a click at a reviewed viewport position."""
import hmac
import math
import re

from baselane_mcp.browser_click import _proposal_digest, _run, _intent_id, _tables, _check_repeat
from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.graphql_mutation import _database, _json

_SCRIPT = r'''(async () => {
 const args = ARGS;
 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const x = Math.floor(args.x * innerWidth), y = Math.floor(args.y * innerHeight);
 if (!innerWidth || !innerHeight || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight)
   return {error:'point_unavailable'};
 const hitAtPoint = () => {
   let hit = document.elementFromPoint(x, y);
   while (hit && hit.shadowRoot) {
     const inner = hit.shadowRoot.elementFromPoint(x, y);
     if (!inner || inner === hit) break;
     hit = inner;
   }
   return hit;
 };
 const hit = hitAtPoint();
 const ancestors = el => {
   const result = [];
   for (let node = el; node;) {
     result.push(node);
     node = node.parentElement || node.getRootNode()?.host || null;
   }
   return result;
 };
 if (!hit || ancestors(hit).some(node => node.closest('iframe, frame, [hidden], [inert], [aria-hidden="true"]')))
   return {error:'point_unavailable'};
 const target = hit.closest('button, a[href], input, select, textarea, [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="switch"], [role="option"], [role="tab"]') || hit;
 if (hit.isContentEditable || target.isContentEditable || target.querySelector('[contenteditable]:not([contenteditable="false" i])') ||
     ancestors(target).some(node => node.closest('[disabled], [aria-disabled="true"]')) || target.matches(':disabled') ||
     (target.tagName === 'INPUT' && !['button','submit','checkbox','radio'].includes((target.type || '').toLowerCase())) ||
     ['SELECT','TEXTAREA'].includes(target.tagName)) return {error:'point_unavailable'};
 const style = getComputedStyle(target);
 if (!target.isConnected || !target.getClientRects().length || style.visibility !== 'visible' || style.display === 'none')
   return {error:'point_unavailable'};
 const path = el => {
   const parts=[];
   for (let node=el; node && node.nodeType===1; node=node.parentElement || node.getRootNode()?.host || null) {
     let index=1; for (let sibling=node.previousElementSibling; sibling; sibling=sibling.previousElementSibling)
       if (sibling.tagName===node.tagName) index++;
     parts.push(node.tagName+':'+index);
   }
   return parts.join('/');
 };
 const digest = async text => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))]
   .map(n => n.toString(16).padStart(2,'0')).join('');
 const rect = target.getBoundingClientRect();
 const label = (target.getAttribute('aria-label') || target.getAttribute('title') || target.innerText || '')
   .replace(/\s+/g,' ').trim().slice(0,300) || '(unlabeled element)';
 const targetPath = path(target), hitPath = path(hit);
 const capture = () => {
   const roots = [document];
   for (let i=0; i<roots.length; i++)
     for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
   const fields=roots.flatMap(root => [...root.querySelectorAll('input, textarea, select')]).map(el => ({
     value:el.value, checked:!!el.checked, selectedIndex:el.selectedIndex ?? null,
     selected:el.tagName==='SELECT' ? [...el.options].map(option => !!option.selected) : null
   }));
   const bounds=target.getBoundingClientRect();
   const data=JSON.stringify([location.href,document.documentElement.outerHTML,roots.slice(1).map(root => root.innerHTML),fields,
     innerWidth,innerHeight,devicePixelRatio,scrollX,scrollY,
     [bounds.x,bounds.y,bounds.width,bounds.height],path(target),path(hit)]);
   return data.length <= 4000000 ? data : null;
 };
 const before=capture();
 if (before===null) return {error:'snapshot_unavailable'};
 const control = {kind:'point:' + await digest(targetPath), label, disabled:false};
 const snapshot=await digest(before);
 if (!valid() || capture()!==before || hitAtPoint()!==hit ||
     !target.isConnected || !hit.isConnected || path(target)!==targetPath || path(hit)!==hitPath ||
     rect.width <= 0 || rect.height <= 0) return {error:'page_changed'};
 if (args.mode==='preview') return {status:'ok', control, snapshot};
 if (args.snapshot!==snapshot || args.control.kind!==control.kind || args.control.label!==control.label ||
     args.control.disabled!==control.disabled) return {error:'page_changed'};
 hit.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,composed:true,clientX:x,clientY:y,button:0}));
 return {status:'requested'};
})()'''

_ERRORS = {'wrong_page', 'point_unavailable', 'snapshot_unavailable', 'page_changed'}


def _arguments(x, y, intent):
    if any(type(n) not in (int, float) or not 0 <= n < 1 or not math.isfinite(n) for n in (x, y)):
        raise ValueError('x and y must be finite viewport fractions from 0 inclusive to 1 exclusive')
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 2000:
        raise ValueError('intent must describe the action in 1 to 2000 characters')


def prepare(x, y, intent, intent_id=None):
    _arguments(x, y, intent)
    _intent_id(intent_id)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    result = _run(port, target_id, {'mode':'preview', 'x':x, 'y':y}, _SCRIPT, _ERRORS)
    if 'error' in result:
        return result
    proposal = {'x':x, 'y':y, 'intent':intent.strip(), 'target_id':target_id,
                'control':result['control'], 'snapshot':result['snapshot']}
    if intent_id is not None:
        proposal['intent_id'] = intent_id
    return {'proposal':proposal, 'sha256':_proposal_digest(proposal),
            'note':'Review the screenshot, point, target, account and effect. The preview does not prove what the click will do.'}


def apply(state_dir, proposal, sha256, confirm=False):
    if confirm is not True:
        raise ValueError('explicit approval of this exact click is required')
    if not isinstance(proposal, dict) or set(proposal) not in ({'x','y','intent','target_id','control','snapshot'}, {'x','y','intent','target_id','control','snapshot','intent_id'}):
        raise ValueError('invalid click proposal')
    _arguments(proposal['x'], proposal['y'], proposal['intent'])
    _intent_id(proposal.get('intent_id'))
    if 'intent_id' in proposal and proposal['intent_id'] is None:
        raise ValueError('invalid click intent_id')
    control = proposal['control']
    if (not isinstance(proposal['target_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', proposal['target_id'])
            or not isinstance(proposal['snapshot'], str) or not re.fullmatch(r'[0-9a-f]{64}', proposal['snapshot'])
            or not isinstance(control, dict) or set(control) != {'kind','label','disabled'}
            or not isinstance(control['kind'], str) or not re.fullmatch(r'point:[0-9a-f]{64}', control['kind'])
            or not isinstance(control['label'], str) or not 0 < len(control['label']) <= 300
            or control['disabled'] is not False or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(_proposal_digest(proposal), sha256)):
        raise ValueError('invalid click proposal or digest')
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
        _check_repeat(db, proposal, lambda prior: prior.get('target_id') == target_id and prior.get('snapshot') == proposal['snapshot']
                      and prior.get('control', {}).get('kind') == control['kind'])
        db.execute('INSERT INTO browser_click_receipts VALUES (?, ?, ?)', (sha256, _json(proposal), 'applying'))
        db.commit()
        result = _run(port, target_id, {'mode':'apply','x':proposal['x'],'y':proposal['y'],
                     'control':control,'snapshot':proposal['snapshot']}, _SCRIPT, _ERRORS)
        if result == {'status':'requested'}:
            db.execute('UPDATE browser_click_receipts SET status = ? WHERE digest = ?', ('requested', sha256))
            db.commit()
            return {'status':'requested','sha256':sha256,
                    'note':'The click was requested; inspect the page and live state to determine its effect.'}
        return {'error':'click_outcome_uncertain','sha256':sha256,
                'note':'Inspect the page and live state before any retry; the receipt remains applying.'}
