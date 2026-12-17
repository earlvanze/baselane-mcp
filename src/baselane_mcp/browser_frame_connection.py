"""Connect to an embedded frame, including frames in the parent renderer."""
import json
import time
from contextlib import contextmanager

from baselane_mcp.browser_frame_controls import _call


class _ContextConnection:
    """Route frame evaluation to an isolated world and allow document identity checks."""
    def __init__(self, parent, context_id):
        self.parent = parent
        self.context_id = context_id
        self.request_id = None
        self.serial = 9_000_000

    def send(self, message):
        request = json.loads(message)
        method = request.get('method')
        if (type(request.get('id')) is not int or
                (method != 'Runtime.evaluate' and
                 not (method == 'Page.getFrameTree' and request.get('params', {}) == {}))):
            raise ValueError('unsupported frame command')
        if self.request_id is not None:
            raise ValueError('frame command already pending')
        self.request_id = request['id']
        self.serial += 1
        request['id'] = self.serial
        if method == 'Runtime.evaluate':
            request['params'] = {**request.get('params', {}), 'contextId': self.context_id}
        self.parent.send(json.dumps(request))

    def recv(self, **kwargs):
        timeout = kwargs.pop('timeout', None)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            message = json.loads(self.parent.recv(timeout=remaining, **kwargs))
            if 'id' not in message:
                return json.dumps(message)
            if message['id'] == self.serial and self.request_id is not None:
                message['id'], self.request_id = self.request_id, None
                return json.dumps(message)


def _isolated_context(session, frame_id):
    result = _call(session, 8_999_999, 'Page.createIsolatedWorld',
                   {'frameId':frame_id, 'worldName':'baselane-mcp'})
    context_id = result.get('executionContextId')
    if type(context_id) is not int or context_id <= 0:
        raise ValueError('frame execution context unavailable')
    return _ContextConnection(session, context_id)


@contextmanager
def frame_connection(parent, connect, port, frame_id, max_size=1000000):
    """Use an isolated world on the frame target or its parent renderer.

    Callers bind and recheck frame identity around use. Only connection setup
    failures trigger fallback; world creation or evaluation failures do not.
    """
    try:
        manager = connect(f'ws://127.0.0.1:{port}/devtools/page/{frame_id}',
                          open_timeout=3, close_timeout=1, max_size=max_size, proxy=None)
        frame = manager.__enter__()
    except Exception:
        yield _isolated_context(parent, frame_id)
    else:
        try:
            yield _isolated_context(frame, frame_id)
        finally:
            manager.__exit__(None, None, None)
