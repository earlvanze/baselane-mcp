"""Locate visible embedded frames without returning their URLs or contents."""
import json
import math
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_shadow import _HELPERS

_SCRIPT = r'''(() => {
 const offset = PAGE_OFFSET, limit = PAGE_LIMIT;
 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const nodes = [...document.querySelectorAll('iframe')].filter(el => {
   if (el.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
   for (let node = el; node; node = node.parentElement) {
     const style = getComputedStyle(node);
     if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0) return false;
   }
   const r = el.getBoundingClientRect();
   return r.width > 0 && r.height > 0 && r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight;
 });
 const frames = nodes.slice(offset, offset + limit).map(el => {
   const r = el.getBoundingClientRect();
   let source = 'opaque';
   try { const u = new URL(el.getAttribute('src') || 'about:blank', location.href);
     if (u.protocol === 'https:' || u.protocol === 'http:') source = u.origin === location.origin ? 'same_origin' : 'cross_origin';
   } catch (_) {}
   return {title:(el.getAttribute('title') || '').replace(/\s+/g,' ').trim().slice(0,300), source,
     x:Math.max(0,r.left), y:Math.max(0,r.top),
     width:Math.max(0,Math.min(innerWidth,r.right)-Math.max(0,r.left)),
     height:Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top))};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', total:nodes.length, offset, frames};
})()'''

_SCRIPT = _SCRIPT.replace('(() => {', '(() => {' + _HELPERS, 1)
_SCRIPT = _SCRIPT.replace("[...document.querySelectorAll('iframe')]", "shadowQuery('iframe')")
_SCRIPT = _SCRIPT.replace("el.closest('[hidden], [inert], [aria-hidden=\"true\"]')", 'hiddenInTree(el)')
_SCRIPT = _SCRIPT.replace('node = node.parentElement)', 'node = node.assignedSlot || node.parentElement || node.getRootNode?.()?.host || null)')


def inspect(offset=0, limit=100):
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('offset must be nonnegative and limit must be 1 to 100')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            expression = _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': expression, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline-time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value == {'error': 'wrong_page'}:
                    return value
                rows = value.get('frames')
                def valid_row(row):
                    return (isinstance(row, dict) and set(row) == {'title', 'source', 'x', 'y', 'width', 'height'}
                            and isinstance(row['title'], str) and len(row['title']) <= 300
                            and row['source'] in ('same_origin', 'cross_origin', 'opaque')
                            and all(type(row[k]) in (int, float) and math.isfinite(row[k]) and row[k] >= 0
                                    for k in ('x', 'y', 'width', 'height'))
                            and row['width'] > 0 and row['height'] > 0)
                if (value.get('status') == 'ok' and type(value.get('total')) is int and value['total'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset and isinstance(rows, list)
                        and len(rows) == min(limit, max(0, value['total'] - offset)) and all(valid_row(row) for row in rows)):
                    return {'status': 'ok', 'total': value['total'], 'offset': offset, 'frames': rows,
                            'note': 'Titles may be private or untrusted. Rectangles can be covered or change; frame contents and URLs are omitted.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
