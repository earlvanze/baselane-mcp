"""Read visible native and ARIA tables in an existing Baselane browser tab."""
import json
import time

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target

_SCRIPT = r'''(() => {
 const index = TABLE_INDEX, offset = PAGE_OFFSET, limit = PAGE_LIMIT, includeAriaHidden = INCLUDE_ARIA_HIDDEN;
 const valid = () => location.origin === 'https://app.baselane.com' && !/^\/(login|signin)(\/|$)/i.test(location.pathname);
 if (!valid()) return {error:'wrong_page'};
 const visible = (el, allowAriaHidden = false) => {
   if (!el || el.closest(allowAriaHidden ? '[hidden], [inert]' : '[hidden], [inert], [aria-hidden="true"]')) return false;
   for (let n = el; n; n = n.parentElement) {
     const s = getComputedStyle(n);
     if (s.display === 'none' || s.visibility !== 'visible' || s.opacity === '0') return false;
   }
   return !!el.getClientRects().length;
 };
 const tableSelector = 'table, [role="table"], [role="grid"]';
 const rowSelector = 'tr, [role="row"]';
 const tables = [...document.querySelectorAll(tableSelector)].filter(table => visible(table));
 if (index >= tables.length) return {error:'table_not_found', total_tables:tables.length};
 const table = tables[index];
 const rows = [...table.querySelectorAll(rowSelector)].filter(row => visible(row) && row.closest(tableSelector) === table);
 const content = (el, row) => {
   const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
   let node, text = '', scanned = 0, cut = false;
   while ((node = walker.nextNode())) {
     if (++scanned > 1000) { cut = true; break; }
     const parent = node.parentElement;
     if (!parent || parent.closest(rowSelector) !== row || parent.closest(tableSelector) !== table || parent.closest('script, style, noscript, template, input, textarea, select, option, [contenteditable]:not([contenteditable="false" i])') || !visible(parent, includeAriaHidden)) continue;
     const part = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
     if (!part) continue;
     text += (text ? ' ' : '') + part;
     if (Array.from(text).length > 300) { text = Array.from(text).slice(0, 300).join(''); cut = true; break; }
   }
   return {text, truncated:cut};
 };
 const result = rows.slice(offset, offset + limit).map((row, i) => {
   const cells = [...row.querySelectorAll('th, td, [role="cell"], [role="gridcell"], [role="columnheader"], [role="rowheader"]')]
     .filter(cell => visible(cell) && cell.closest(rowSelector) === row);
   return {index:offset+i, cells:cells.slice(0, 50).map(cell => content(cell, row)), cells_truncated:cells.length > 50};
 });
 if (!valid()) return {error:'wrong_page'};
 return {status:'ok', total_tables:tables.length, table_index:index, total_rows:rows.length, offset, rows:result};
})()'''


def inspect_browser_table(table_index=0, offset=0, limit=20, include_aria_hidden=False):
    """Return visible text from table cells; input values and hidden content are omitted."""
    if type(table_index) is not int or not 0 <= table_index <= 1000000:
        raise ValueError('table_index must be a nonnegative integer')
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise ValueError('offset must be a nonnegative integer')
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('limit must be between 1 and 20')
    if type(include_aria_hidden) is not bool:
        raise ValueError('include_aria_hidden must be a boolean')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    expression = _SCRIPT.replace('TABLE_INDEX', str(table_index)).replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit)).replace('INCLUDE_ARIA_HIDDEN', str(include_aria_hidden).lower())
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=8000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {
                'expression': expression, 'returnByValue': True, 'timeout': 8000}}))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') == 'wrong_page':
                    return {'error': 'wrong_page'}
                if value.get('error') == 'table_not_found' and type(value.get('total_tables')) is int and 0 <= value['total_tables'] <= table_index:
                    return {'error': 'table_not_found', 'total_tables': value['total_tables']}
                rows = value.get('rows')
                def valid_row(row, index):
                    return (isinstance(row, dict) and row.get('index') == index and type(row.get('index')) is int
                            and type(row.get('cells_truncated')) is bool and isinstance(row.get('cells'), list)
                            and len(row['cells']) <= 50 and all(isinstance(cell, dict)
                            and isinstance(cell.get('text'), str) and len(cell['text']) <= 300
                            and type(cell.get('truncated')) is bool for cell in row['cells']))
                if (value.get('status') == 'ok' and type(value.get('total_tables')) is int
                        and value['total_tables'] > table_index and value.get('table_index') == table_index
                        and type(value.get('total_rows')) is int and value['total_rows'] >= 0
                        and type(value.get('offset')) is int and value['offset'] == offset and isinstance(rows, list)
                        and len(rows) == min(limit, max(0, value['total_rows'] - offset))
                        and all(valid_row(row, offset+i) for i, row in enumerate(rows))):
                    return {'status': 'ok', 'total_tables': value['total_tables'], 'table_index': table_index,
                            'total_rows': value['total_rows'], 'offset': offset,
                            'rows': [{'index': row['index'], 'cells_truncated': row['cells_truncated'],
                                      'cells': [{'text': cell['text'], 'truncated': cell['truncated']}
                                                for cell in row['cells']]} for row in rows],
                            'note': ('Visible table text may be private or untrusted. Each page is a fresh read; '
                                     'virtualized, shadow-root, iframe and non-table content may be omitted.')}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed'}
