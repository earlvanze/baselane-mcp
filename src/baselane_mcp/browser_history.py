"""Inspect and traverse adjacent Baselane browser history entries."""
import hashlib
import hmac
import json
import re
from urllib.parse import urlsplit

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _call


def _path(url):
    if not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'app.baselane.com'
                or parsed.port not in (None, 443) or parsed.username is not None or parsed.password is not None
                or re.match(r'^/(login|signin)(/|$)', parsed.path, re.I)):
            return None
        return parsed
    except ValueError:
        return None


def _history(ws, target_id):
    data = _call(ws, 1, 'Page.getNavigationHistory', {})
    entries, current = data.get('entries'), data.get('currentIndex')
    if (not isinstance(entries, list) or type(current) is not int or not 0 <= current < len(entries)
            or not isinstance(entries[current], dict) or type(entries[current].get('id')) is not int
            or entries[current]['id'] < 0 or not _path(entries[current].get('url'))):
        raise ValueError('invalid current history')
    result = {}
    for direction, index in (('back', current - 1), ('forward', current + 1)):
        if not 0 <= index < len(entries):
            result[direction] = None
            continue
        entry = entries[index]
        if not isinstance(entry, dict) or type(entry.get('id')) is not int or entry['id'] < 0:
            raise ValueError('invalid history entry')
        parsed = _path(entry.get('url'))
        if parsed is None:
            result[direction] = None
            continue
        binding = json.dumps([target_id, current, entries[current].get('id'), entries[current]['url'],
                              direction, entry['id'], entry['url']], ensure_ascii=True, separators=(',', ':'))
        result[direction] = {'path': parsed.path or '/', 'has_query': bool(parsed.query),
                             'has_fragment': bool(parsed.fragment),
                             'sha256': hashlib.sha256(binding.encode()).hexdigest(), '_id': entry['id']}
    return result


def inspect_history():
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=2_000_000, proxy=None) as ws:
            result = _history(ws, target_id)
        return {'status': 'ok', **{key: ({k: v for k, v in entry.items() if k != '_id'} if entry else None)
                                  for key, entry in result.items()},
                'note': 'Paths may be private. Query and fragment contents are omitted; non-Baselane and sign-in entries are unavailable.'}
    except Exception:
        return {'error': 'history_unavailable'}


def navigate_history(direction, sha256, confirm=False):
    if direction not in ('back', 'forward') or not isinstance(direction, str):
        raise ValueError('direction must be back or forward')
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be the value returned for the selected history entry')
    if confirm is not True:
        raise ValueError('explicit confirmation is required to navigate browser history')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    requested = False
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=2_000_000, proxy=None) as ws:
            entry = _history(ws, target_id)[direction]
            if entry is None or not hmac.compare_digest(entry['sha256'], sha256):
                return {'error': 'history_changed'}
            requested = True
            _call(ws, 2, 'Page.navigateToHistoryEntry', {'entryId': entry['_id']})
        return {'status': 'requested', 'direction': direction,
                'note': 'Navigation was requested; inspect the browser to verify the destination and sign-in state.'}
    except Exception:
        if requested:
            return {'error': 'navigation_unconfirmed', 'note': 'The browser may have navigated; inspect it before retrying.'}
        return {'error': 'history_unavailable'}
