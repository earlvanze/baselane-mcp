"""Read visible controls in a user-selected, embedded frame."""
import json
import math
import re
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_shadow import _HELPERS
from baselane_mcp.browser_frames import _SCRIPT as _FRAMES_SCRIPT

# Select using exactly the same filtering and ordering as inspect_browser_frames.
_FRAME = _FRAMES_SCRIPT[:_FRAMES_SCRIPT.index(' const frames =')] + r'''
 if (!valid()) return null;
 return nodes[FRAME_INDEX] || null;
})()'''
_CONTROLS = r'''(() => {
 const offset = PAGE_OFFSET, limit = PAGE_LIMIT;
 const referencedLabel = el => (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
   .map(id => document.getElementById(id)?.textContent || '').join(' ').replace(/\s+/g,' ').trim();
 const visible = el => {
   if (el.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
   const transparentInput=el.tagName==='INPUT' && ['checkbox','radio'].includes((el.type||'').toLowerCase());
   for (let n=el; n; n=n.parentElement) {
     const s=getComputedStyle(n);
     if (s.display === 'none' || s.visibility !== 'visible' || (Number(s.opacity) === 0 && !(n===el && transparentInput))) return false;
   }
   const r=el.getBoundingClientRect();
   return r.width>0 && r.height>0 && r.right>0 && r.bottom>0 && r.left<innerWidth && r.top<innerHeight;
 };
 const getNodes=()=>[...document.querySelectorAll('button,a[href],input,select,textarea,[contenteditable]:not([contenteditable="false"]),[role="button"],[role="link"],[role="checkbox"],[role="radio"],[role="switch"],[role="option"],[role="menuitem"],[role="menuitemcheckbox"],[role="menuitemradio"],[role="tab"],[role="combobox"]')]
   .filter(el => visible(el) && !(el.tagName === 'INPUT' && ['hidden','password','file'].includes((el.type||'').toLowerCase())));
 const nodes=getNodes();
 const controls=nodes.slice(offset,offset+limit).map(el => {
   const r=el.getBoundingClientRect(), tag=el.tagName.toLowerCase(), role=el.getAttribute('role');
   const label=(referencedLabel(el) || (el.getAttribute('aria-label')||'') || (el.labels && [...el.labels].map(x=>x.innerText||'').join(' ')) ||
     (['input','textarea'].includes(tag) || el.isContentEditable ? el.getAttribute('placeholder') : '') ||
     (!el.isContentEditable && (['button','a'].includes(tag) || role) ? (el.innerText||'') : '') || el.getAttribute('title') || '')
       .replace(/\s+/g,' ').trim().slice(0,300);
   return {kind:tag === 'input' ? 'input:'+(el.type||'text').toLowerCase() : (role ? 'role:'+role : tag), label,
     disabled:!!el.disabled || el.getAttribute('aria-disabled') === 'true',
     x:Math.max(0,r.left), y:Math.max(0,r.top),
     width:Math.max(0,Math.min(innerWidth,r.right)-Math.max(0,r.left)),
     height:Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top))};
 });
 return {origin:location.origin,status:'ok',total:nodes.length,offset,controls};
})()'''
# Insert before offset so derived upload scripts retain the snapshot helpers.
_CONTROLS = _CONTROLS.replace("(() => {", "(() => {" + _HELPERS, 1)
_CONTROLS = _CONTROLS.replace("document.getElementById(id)?.textContent", "(el.getRootNode?.()?.getElementById?.(id) || document.getElementById?.(id))?.textContent")
_CONTROLS = _CONTROLS.replace("if (el.closest('[hidden], [inert], [aria-hidden=\"true\"]')) return false;", "if (hiddenInTree(el)) return false;")
_CONTROLS = _CONTROLS.replace('n=n.parentElement)', 'n=n.assignedSlot || n.parentElement || n.getRootNode?.()?.host || null)')
_CONTROLS = _CONTROLS.replace("document.querySelectorAll('button,a[href],", "shadowQuery('button,a[href],")
_ORIGIN = "self.origin"


def _call(ws, message_id, method, params):
    ws.send(json.dumps({'id': message_id, 'method': method, 'params': params}))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        msg = json.loads(ws.recv(timeout=max(0.01, deadline-time.monotonic())))
        if msg.get('id') == message_id:
            if 'error' in msg or not isinstance(msg.get('result'), dict):
                raise ValueError('browser command failed')
            return msg['result']
    raise ValueError('browser command timed out')


def _frame_identity(ws, index, first_id):
    result = _call(ws, first_id, 'Runtime.evaluate', {'expression': _FRAME.replace('FRAME_INDEX', str(index)).replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '1'), 'timeout': 8000})
    node = result.get('result') or {}
    if result.get('exceptionDetails') or node.get('subtype') != 'node' or not isinstance(node.get('objectId'), str):
        raise ValueError('frame not found')
    result = _call(ws, first_id+1, 'DOM.describeNode', {'objectId': node['objectId']})
    frame = result.get('node') or {}
    frame_id, backend_id = frame.get('frameId'), frame.get('backendNodeId')
    if (frame.get('nodeName') != 'IFRAME' or not isinstance(frame_id, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', frame_id)
            or type(backend_id) is not int or backend_id <= 0):
        raise ValueError('frame identity unavailable')
    return frame_id, backend_id


def inspect(index, offset=0, limit=100):
    from baselane_mcp.browser_frame_connection import frame_connection
    if (type(index) is not int or not 0 <= index <= 1_000_000_000
            or type(offset) is not int or not 0 <= offset <= 1_000_000_000
            or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError('index and offset must be nonnegative and limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                expression = _CONTROLS.replace('location.origin', _ORIGIN).replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
                result = _call(frame, 1, 'Runtime.evaluate', {'expression': expression, 'returnByValue': True, 'timeout': 8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    raise ValueError('frame inspection failed')
                origin = value.get('origin')
                if not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin):
                    raise ValueError('unsupported frame origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression': _ORIGIN, 'returnByValue': True, 'timeout': 8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top, index, 3) != (frame_id, backend_id):
                raise ValueError('frame changed')
        rows = value.get('controls')
        def valid_row(row):
            return (isinstance(row, dict) and set(row) == {'kind','label','disabled','x','y','width','height'}
                    and isinstance(row['kind'], str) and 1 <= len(row['kind']) <= 80
                    and isinstance(row['label'], str) and len(row['label']) <= 300 and type(row['disabled']) is bool
                    and all(type(row[k]) in (int,float) and math.isfinite(row[k]) and row[k] >= 0 for k in ('x','y','width','height'))
                    and row['width'] > 0 and row['height'] > 0)
        if (value.get('status') != 'ok' or type(value.get('total')) is not int or value['total'] < 0
                or type(value.get('offset')) is not int or value['offset'] != offset or not isinstance(rows, list)
                or len(rows) != min(limit, max(0,value['total']-offset)) or not all(valid_row(row) for row in rows)):
            raise ValueError('invalid frame response')
        return {'status':'ok','total':value['total'],'offset':offset,'controls':rows,
                'note':'Labels may be private or untrusted. Coordinates are relative to the frame viewport, not the top-level page. Frame and control positions can change; values and URLs are omitted.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
