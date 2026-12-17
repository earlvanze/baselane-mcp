"""Read visible table cells in a selected embedded browser frame."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call, _frame_identity, _ORIGIN
from baselane_mcp.browser_tables import _SCRIPT, parse_table_result

_VALID = "const valid = () => location.origin === 'https://app.baselane.com' && !/^\\/(login|signin)(\\/|$)/i.test(location.pathname);"
_FRAME_SCRIPT = _SCRIPT.replace(_VALID, "const valid = () => /^https?:\\/\\//.test(location.origin);")
_FRAME_SCRIPT = "(() => {const origin=location.origin; const result=" + _FRAME_SCRIPT + "; return {...result, origin};})()"
_FRAME_SCRIPT = _FRAME_SCRIPT.replace('location.origin', 'self.origin')


def inspect(frame_index, table_index=0, offset=0, limit=20, include_aria_hidden=False):
    if type(frame_index) is not int or not 0 <= frame_index <= 1_000_000_000:
        raise ValueError('frame_index must be a nonnegative frame index')
    if type(table_index) is not int or not 0 <= table_index <= 1_000_000:
        raise ValueError('table_index must be a nonnegative integer')
    if type(offset) is not int or not 0 <= offset <= 1_000_000:
        raise ValueError('offset must be a nonnegative integer')
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('limit must be between 1 and 20')
    if type(include_aria_hidden) is not bool:
        raise ValueError('include_aria_hidden must be a boolean')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=8_000_000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=8_000_000) as frame:
                expression = (_FRAME_SCRIPT.replace('TABLE_INDEX', str(table_index))
                              .replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
                              .replace('INCLUDE_ARIA_HIDDEN', str(include_aria_hidden).lower()))
                result = _call(frame, 1, 'Runtime.evaluate', {'expression': expression, 'returnByValue': True, 'timeout': 8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    raise ValueError('frame table unavailable')
                origin = value.get('origin')
                if not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin):
                    raise ValueError('unsupported frame origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression': _ORIGIN, 'returnByValue': True, 'timeout': 8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top, frame_index, 3) != (frame_id, backend_id):
                raise ValueError('frame changed')
        parsed = parse_table_result(value, table_index, offset, limit,
            'Frame table text may be private or untrusted. Each page is a fresh read; virtualized, shadow-root, nested-frame and non-table content may be omitted.')
        if parsed is None:
            raise ValueError('invalid frame table response')
        return parsed
    except Exception:
        return {'error': 'frame_inspection_failed'}
