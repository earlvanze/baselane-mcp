"""Request statement downloads through an existing local Baselane browser tab."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.connector import _NoRedirect


# This fixed script never returns button identifiers or labels, which may contain
# account identifiers or a download token. Hashing also ties a selection to its
# currently displayed row, so stale or ambiguous selections fail closed.
_SCRIPT = r'''(async () => {
 const mode = MODE, wanted = WANTED;
 const validPage = () => location.protocol === 'https:' && location.hostname === 'app.baselane.com' &&
     (!location.port || location.port === '443') && location.pathname.replace(/\/$/, '') === '/banking/statements';
 if (!validPage())
   return {error: 'wrong_page'};
 if (!/Account Name[\s\S]*Statement Period[\s\S]*Download/i.test(document.body?.innerText || ''))
   return {error: 'statements_not_ready'};
 const isStatementButton = b => (b.value.includes(',') || b.getAttribute('data-testid') === 'statement-download') &&
   b.querySelector('svg') && b.getClientRects().length;
 const visibleButtons = () => [...document.querySelectorAll('button[value], button[data-testid="statement-download"]')].filter(isStatementButton);
 const buttons = visibleButtons();
 const visibleDataRows = () => [...document.querySelectorAll('tbody tr[id]')].filter(row => row.getClientRects().length);
 const dataRows = visibleDataRows();
 if (dataRows.some(row => [...row.querySelectorAll('button[value], button[data-testid="statement-download"]')].filter(isStatementButton).length !== 1))
   return {error: 'unrecognized_statement_row'};
 const rowText = row => (row.innerText || '').trim().replace(/\s+/g, ' ');
 const rows = [];
 for (const button of buttons) {
   let row = button.parentElement;
   while (row && row !== document.body) {
     const text = rowText(row);
     const modern = button.getAttribute('data-testid') === 'statement-download';
     if ((!modern || (row.tagName === 'TR' && row.id && button.getAttribute('aria-label'))) && text.length >= 8 &&
       text !== (button.innerText || '').trim().replace(/\s+/g, ' ') &&
       [...row.querySelectorAll('button[value], button[data-testid="statement-download"]')].filter(isStatementButton).length === 1) {
       if (text.length > 2000) return {error: 'row_too_large'};
       const value = button.value, rowId = modern ? row.id : null, label = modern ? button.getAttribute('aria-label') : null;
       const identity = modern ? [rowId, label, text] : [value, text];
       const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(identity)));
       const fingerprint = [...new Uint8Array(bytes)].map(x => x.toString(16).padStart(2, '0')).join('');
       rows.push({fingerprint, text, value, rowId, label, modern, button, row});
       break;
     }
     row = row.parentElement;
   }
   if (!row || row === document.body) return {error: 'unrecognized_statement_row'};
 }
 const currentButtons = visibleButtons();
 const currentDataRows = visibleDataRows();
 if (!validPage() || currentButtons.length !== buttons.length ||
     currentDataRows.length !== dataRows.length || currentDataRows.some((row, i) => row !== dataRows[i]) ||
     currentButtons.some((button, i) => button !== buttons[i]) || rows.some(r =>
       !r.button.isConnected || !r.row.isConnected || !r.row.contains(r.button) ||
       r.button.value !== r.value || rowText(r.row) !== r.text || (r.modern &&
         (r.row.id !== r.rowId || r.button.getAttribute('aria-label') !== r.label ||
          r.button.getAttribute('data-testid') !== 'statement-download')))) return {error: 'statements_changed'};
 if (new Set(rows.map(r => r.fingerprint)).size !== rows.length) return {error: 'ambiguous_statements'};
 if (mode === 'list') return {status: 'ok', total: rows.length, offset: PAGE_OFFSET,
   truncated: PAGE_OFFSET + PAGE_LIMIT < rows.length,
   statements: rows.slice(PAGE_OFFSET, PAGE_OFFSET + PAGE_LIMIT).map(({fingerprint, text}) => ({fingerprint, text})),
   note: 'Only currently displayed statements are listed; use the Baselane page to load more.'};
 const matches = rows.filter(r => r.fingerprint === wanted);
 if (matches.length !== 1) return {error: 'statement_not_found'};
 const button = matches[0].button;
 if (!button.isConnected || button.disabled || button.getAttribute('aria-disabled') === 'true') return {error: 'download_unavailable'};
 button.click();
 return {status: 'requested', fingerprint: wanted};
})()'''


def _run(mode, fingerprint=None, offset=0, limit=500):
    try:
        port = int(os.environ.get('BASELANE_CDP_PORT', '9222'))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        return {'error': 'invalid_cdp_port'}
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(f'http://127.0.0.1:{port}/json/list', timeout=3) as response:
            raw = response.read(1000001)
        if len(raw) > 1000000:
            raise ValueError()
        targets = json.loads(raw)
        if not isinstance(targets, list):
            raise ValueError()
    except Exception:
        return {'error': 'browser_unavailable'}
    pages = []
    for target in targets:
        try:
            if not isinstance(target, dict) or target.get('type') != 'page':
                continue
            url = urlsplit(target.get('url') or '')
            if (url.scheme == 'https' and url.hostname == 'app.baselane.com' and url.port in (None, 443)
                    and url.path.rstrip('/') == '/banking/statements'):
                pages.append(target)
        except ValueError:
            continue
    try:
        selected = _configured_target_id()
    except ValueError:
        return {'error': 'invalid_cdp_target_id'}
    if selected is not None:
        pages = [page for page in pages if page.get('id') == selected]
        if not pages:
            return {'error': 'selected_browser_tab_not_found'}
    if not pages:
        return {'error': 'no_statements_tab'}
    if len(pages) != 1:
        return {'error': 'multiple_statements_tabs'}
    target_id = pages[0].get('id')
    if not isinstance(target_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', target_id):
        return {'error': 'invalid_browser_target'}
    expression = (_SCRIPT.replace('MODE', json.dumps(mode), 1).replace('WANTED', json.dumps(fingerprint), 1)
                  .replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit)))
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3, close_timeout=1, max_size=2000000, proxy=None) as ws:
            ws.send(json.dumps({'id': 1, 'method': 'Runtime.evaluate', 'params': {'expression': expression, 'awaitPromise': True, 'returnByValue': True, 'timeout': 15000}}))
            deadline = time.monotonic() + 17
            while time.monotonic() < deadline:
                message = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
                if message.get('id') != 1:
                    continue
                result = message.get('result') or {}
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    break
                if value.get('error') in {'wrong_page', 'statements_not_ready', 'row_too_large', 'ambiguous_statements', 'unrecognized_statement_row', 'statement_not_found', 'download_unavailable', 'statements_changed'}:
                    return {'error': value['error']}
                if mode == 'download' and value == {'status': 'requested', 'fingerprint': fingerprint}:
                    return value
                if mode == 'list' and value.get('status') == 'ok':
                    rows = value.get('statements')
                    total = value.get('total')
                    if (type(total) is int and total >= 0 and type(value.get('offset')) is int and value['offset'] == offset
                        and type(value.get('truncated')) is bool and value['truncated'] == (offset + limit < total)
                        and isinstance(rows, list) and len(rows) == min(limit, max(0, total - offset)) and all(
                        isinstance(row, dict) and set(row) == {'fingerprint', 'text'}
                        and isinstance(row['fingerprint'], str) and re.fullmatch(r'[0-9a-f]{64}', row['fingerprint'])
                        and isinstance(row['text'], str) and len(row['text']) <= 2000 for row in rows
                    ) and len({row['fingerprint'] for row in rows}) == len(rows)):
                        return {'status': 'ok', 'total': total, 'offset': offset, 'truncated': value['truncated'],
                                'statements': rows, 'note': 'Only currently displayed statements are listed; use the Baselane page to load more. Pages are fresh reads and may shift.'}
                break
    except Exception:
        pass
    return {'error': 'browser_request_failed', 'note': 'For a download, the outcome may be unknown; check the browser before retrying.'} if mode == 'download' else {'error': 'browser_request_failed'}


def list_browser_statements(offset=0, limit=500):
    if type(offset) is not int or not 0 <= offset <= 1_000_000_000:
        raise ValueError('offset must be an integer from 0 to 1 billion')
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('limit must be from 1 to 500')
    return _run('list', offset=offset, limit=limit)


def download_browser_statement(fingerprint, confirm=False):
    if not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
        raise ValueError('fingerprint must be a SHA-256 value returned by list_browser_statements')
    if confirm is not True:
        raise ValueError('explicit confirmation is required to request a download')
    return _run('download', fingerprint)
