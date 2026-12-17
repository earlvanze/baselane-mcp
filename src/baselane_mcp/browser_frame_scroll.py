"""Scroll a user-selected embedded frame or a panel inside it."""
import json
import re

from websockets.sync.client import connect

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call, _frame_identity
from baselane_mcp.browser_scroll import _SCRIPT, _validate

# The parent must be an authenticated Baselane page, while a selected frame
# may be hosted by a third-party provider. Reject opaque origins.
_FRAME_SCRIPT = _SCRIPT.replace(" if (location.origin !== 'https://app.baselane.com' || /^\\/(login|signin)(\\/|$)/i.test(location.pathname))\n   return {error:'wrong_page'};", " if (!/^https?:\\/\\//.test(location.origin)) return {error:'wrong_page'};")
_FRAME_SCRIPT = "(() => { const result = " + _FRAME_SCRIPT + "; return {...result, origin:location.origin}; })()"
_FRAME_SCRIPT = _FRAME_SCRIPT.replace('location.origin', 'self.origin')


def scroll(frame_index, dx=0, dy=0, x=None, y=None):
    if type(frame_index) is not int or not 0 <= frame_index <= 1_000_000_000:
        raise ValueError('frame_index must be a nonnegative integer')
    _validate(dx, dy, x, y)
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    dispatched = False
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, frame_index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                expression = _FRAME_SCRIPT.replace('ARGS', json.dumps({'dx':dx, 'dy':dy, 'x':x, 'y':y}), 1)
                dispatched = True
                result = _call(frame, 1, 'Runtime.evaluate', {'expression':expression, 'returnByValue':True, 'timeout':8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value, dict):
                    raise ValueError('invalid frame response')
                origin = value.get('origin')
                if not isinstance(origin, str) or not re.fullmatch(r'https?://[^/\s]{1,253}', origin):
                    raise ValueError('unsupported frame origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression':'self.origin', 'returnByValue':True, 'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top, frame_index, 3) != (frame_id, backend_id):
                raise ValueError('frame changed')
        value = {k:v for k,v in value.items() if k != 'origin'}
        if value in ({'status':'requested', 'target':'panel'}, {'status':'requested', 'target':'viewport'}):
            return {**value, 'note':'Scroll requested; inspect the frame to verify the result.'}
        if value in ({'error':'point_unavailable'}, {'error':'scrollable_panel_not_found'}):
            return value
    except Exception:
        pass
    if not dispatched:
        return {'error':'frame_scroll_failed'}
    return {'error':'scroll_unconfirmed', 'note':'The frame may have scrolled; inspect it before retrying.'}
