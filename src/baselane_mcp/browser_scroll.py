"""Scroll a Baselane viewport or a scrollable panel under a viewport point."""
import json
import math
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_shadow import _HELPERS

_SCRIPT = r'''(() => {
 const args = ARGS;
 if (location.origin !== 'https://app.baselane.com' || /^\/(login|signin)(\/|$)/i.test(location.pathname))
   return {error:'wrong_page'};
 let node = null;
 if (args.x !== null) {
   const x = Math.floor(args.x * innerWidth), y = Math.floor(args.y * innerHeight);
   if (!innerWidth || !innerHeight || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight)
     return {error:'point_unavailable'};
   let hit = document.elementFromPoint(x, y);
   while (hit?.shadowRoot) {
     const inner = hit.shadowRoot.elementFromPoint(x, y);
     if (!inner || inner === hit) break;
     hit = inner;
   }
   if (!hit || hit.closest('iframe, frame, [hidden], [inert], [aria-hidden="true"]') || hiddenInTree(hit))
     return {error:'point_unavailable'};
   for (let el=hit; el && el !== document.documentElement && el !== document.scrollingElement;
        el=el.assignedSlot || el.parentElement || el.getRootNode?.()?.host || null) {
     const style=getComputedStyle(el);
     if (style.display === 'none' || style.visibility !== 'visible') return {error:'point_unavailable'};
     const vertical=args.dy !== 0 && /^(auto|scroll|overlay)$/.test(style.overflowY) && el.scrollHeight > el.clientHeight;
     const horizontal=args.dx !== 0 && /^(auto|scroll|overlay)$/.test(style.overflowX) && el.scrollWidth > el.clientWidth;
     if (vertical || horizontal) { node=el; break; }
   }
   if (!node) return {error:'scrollable_panel_not_found'};
 }
 if (node) node.scrollBy({left:args.dx,top:args.dy,behavior:'instant'});
 else window.scrollBy({left:args.dx,top:args.dy,behavior:'instant'});
 return {status:'requested', target:node ? 'panel' : 'viewport'};
})()'''
_SCRIPT = _SCRIPT.replace('(() => {', '(() => {' + _HELPERS, 1)


def _validate(dx, dy, x, y):
    if any(type(n) is not int or not -2000 <= n <= 2000 for n in (dx, dy)) or (dx == 0 and dy == 0):
        raise ValueError('dx and dy must be integer CSS pixels between -2000 and 2000, with at least one nonzero')
    if (x is None) != (y is None) or (x is not None and any(
            type(n) not in (int, float) or not 0 <= n < 1 or not math.isfinite(n) for n in (x, y))):
        raise ValueError('x and y must both be omitted or finite viewport fractions from 0 inclusive to 1 exclusive')


def scroll(dx=0, dy=0, x=None, y=None):
    _validate(dx, dy, x, y)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    expression = _SCRIPT.replace('ARGS', json.dumps({'dx':dx, 'dy':dy, 'x':x, 'y':y}), 1)
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id':1, 'method':'Runtime.evaluate', 'params':{
                'expression':expression, 'returnByValue':True, 'timeout':8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if not result.get('exceptionDetails') and isinstance(value, dict):
                    if value in ({'status':'requested','target':'panel'}, {'status':'requested','target':'viewport'}):
                        return {**value, 'note':'Scroll requested; inspect the viewport to verify the result.'}
                    if value in ({'error':'wrong_page'}, {'error':'point_unavailable'}, {'error':'scrollable_panel_not_found'}):
                        return value
                break
    except Exception:
        pass
    return {'error':'scroll_unconfirmed', 'note':'The page may have scrolled; inspect it before retrying.'}
