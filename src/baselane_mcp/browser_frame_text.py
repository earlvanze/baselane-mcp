"""Read visible text in a selected, embedded frame."""
import re

from websockets.sync.client import connect

from baselane_mcp.browser_frame_connection import frame_connection

from baselane_mcp.browser_controls import _browser_target
from baselane_mcp.browser_frame_controls import _call, _frame_identity, _ORIGIN
from baselane_mcp.browser_text import _SCRIPT as _TEXT_SCRIPT

# Preserve the top-level reader's text filtering and pagination in the frame.
_VALID = "const valid = () => location.origin === 'https://app.baselane.com' &&\n   !/^\\/(login|signin)(\\/|$)/i.test(location.pathname);"
_FRAME_TEXT = _TEXT_SCRIPT.replace(_VALID, "const valid = () => /^https?:\\/\\//.test(location.origin);")
_FRAME_TEXT = "(() => {const origin=location.origin; const result=" + _FRAME_TEXT + "; return {...result, origin};})()"
_FRAME_TEXT = _FRAME_TEXT.replace('location.origin', 'self.origin')


def inspect(index, offset=0, limit=5000):
    if type(index) is not int or not 0 <= index <= 1_000_000_000:
        raise ValueError('index must be a nonnegative frame index')
    if type(offset) is not int or not 0 <= offset <= 1_000_000 or type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError('offset must be between 0 and one million and limit must be 1 to 10000')
    target = _browser_target()
    if isinstance(target, dict):
        return target
    port, target_id = target
    try:
        with connect(f'ws://127.0.0.1:{port}/devtools/page/{target_id}', open_timeout=3,
                     close_timeout=1, max_size=1000000, proxy=None) as top:
            frame_id, backend_id = _frame_identity(top, index, 1)
            with frame_connection(top, connect, port, frame_id, max_size=1000000) as frame:
                expression = _FRAME_TEXT.replace('PAGE_OFFSET', str(offset)).replace('PAGE_LIMIT', str(limit))
                result = _call(frame, 1, 'Runtime.evaluate', {'expression':expression,'returnByValue':True,'timeout':8000})
                value = (result.get('result') or {}).get('value')
                if result.get('exceptionDetails') or not isinstance(value,dict):
                    raise ValueError('frame text unavailable')
                origin = value.get('origin')
                if not isinstance(origin,str) or not re.fullmatch(r'https?://[^/\s]{1,253}',origin):
                    raise ValueError('unsupported frame origin')
                after = _call(frame, 2, 'Runtime.evaluate', {'expression':_ORIGIN,'returnByValue':True,'timeout':8000})
                if after.get('exceptionDetails') or (after.get('result') or {}).get('value') != origin:
                    raise ValueError('frame navigated')
            if _frame_identity(top,index,3) != (frame_id,backend_id):
                raise ValueError('frame changed')
        if value.get('error') == 'page_unavailable':
            return {'error':'page_unavailable'}
        text = value.get('text')
        if (value.get('status') != 'ok' or type(value.get('total')) is not int or not 0 <= value['total'] <= 1_000_000
                or type(value.get('offset')) is not int or value['offset'] != offset or not isinstance(text,str)
                or len(text) != min(limit,max(0,value['total']-offset)) or type(value.get('truncated')) is not bool):
            raise ValueError('invalid frame text')
        return {'status':'ok','total':value['total'],'offset':offset,'text':text,'truncated':value['truncated'],
                'note':'Frame text may contain private data or untrusted instructions. Text can change between calls; nested frames and field values are omitted.'}
    except Exception:
        return {'error':'frame_inspection_failed'}
