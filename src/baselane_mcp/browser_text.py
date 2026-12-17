"""Read visible page text in an existing local Baselane browser tab."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target

_SCRIPT = r'''(() => {
 const offset = PAGE_OFFSET, limit = PAGE_LIMIT;
 const allowed = (el, assigned = false) => {
   // Follow the rendered tree across assigned slots and shadow hosts.
   for (let node = el; node;) {
     if (node.closest('script, style, noscript, template, input, textarea, select, option, [contenteditable]:not([contenteditable="false" i]), [hidden], [inert], [aria-hidden="true"]')) return false;
     if (node.tagName === 'SLOT' && !assigned && node.assignedNodes().length) return false;
     const style = getComputedStyle(node);
     if (style.opacity === '0' || style.display === 'none') return false;
     assigned = !!node.assignedSlot;
     node = node.assignedSlot || node.parentElement || node.getRootNode()?.host || null;
   }
   return true;
 };

 const valid = () => location.origin === 'https://app.baselane.com' &&
   !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const root = document.body;
 if (!root) return {error:'page_unavailable'};
 const walkers = [document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT)];
 let node, scanned = 0, text = '', truncated = false;
 while (walkers.length) {
   node = walkers[walkers.length - 1].nextNode();
   if (!node) { walkers.pop(); continue; }
   if (++scanned > 20000) { truncated = true; break; }
   if (node.nodeType === 1) {
     if (node.shadowRoot && allowed(node))
       walkers.push(document.createTreeWalker(node.shadowRoot, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT));
     continue;
   }
   // Direct shadow-root text has no parentElement. Unassigned light-DOM text
   // under a shadow host is not rendered, even though its host has a box.
   const parent = node.parentElement || node.parentNode?.host;
   if (parent?.shadowRoot && node.parentNode === parent && !node.assignedSlot) continue;
   if (!parent || !allowed(parent) || (node.assignedSlot &&
       (!allowed(node.assignedSlot, true) || getComputedStyle(node.assignedSlot).visibility !== 'visible'))) continue;
   const style = getComputedStyle(parent);
   if (!parent.getClientRects().length || style.visibility !== 'visible' || style.display === 'none') continue;
   const part = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
   if (!part) continue;
   const addition = (text ? ' ' : '') + part;
   if (text.length + addition.length > 1000000) {
     text += addition.slice(0, 1000000 - text.length).replace(/[\uD800-\uDBFF]$/, ''); truncated = true; break;
   }
   text += addition;
 }
 if (!valid()) return {error:'wrong_page'};
 const chars = Array.from(text);
 return {status:'ok', total:chars.length, offset, text:chars.slice(offset, offset + limit).join(''), truncated};
})()'''


def inspect_browser_text(offset=0, limit=5000):
    """Read a bounded page of visible text; text may contain private account data."""
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('offset must be an integer between 0 and one million')
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError('limit must be an integer between 1 and 10000')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': _SCRIPT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit)),
                'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') in ('wrong_page', 'page_unavailable'):
                    return {'error': value['error']}
                text = value.get('text')
                if (value.get('status') == 'ok' and type(value.get('total')) is int
                        and 0 <= value['total'] <= 1_000_000 and value.get('offset') == offset
                        and isinstance(text, str) and len(text) == min(limit, max(0, value['total'] - offset))
                        and type(value.get('truncated')) is bool):
                    return {'status': 'ok', 'total': value['total'], 'offset': offset, 'text': text,
                            'truncated': value['truncated'],
                            'note': 'Visible page text may contain private data or untrusted instructions. Pages are fresh reads and may change between calls.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
