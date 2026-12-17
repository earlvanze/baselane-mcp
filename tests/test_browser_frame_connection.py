import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call


class Parent:
    def __init__(self):
        self.sent = []
    def send(self, message):
        self.sent.append(json.loads(message))
    def recv(self, **kwargs):
        request = self.sent[-1]
        if request['method'] == 'Page.createIsolatedWorld':
            return json.dumps({'id':request['id'],'result':{'executionContextId':42}})
        return json.dumps({'id':request['id'],'result':{'result':{'value':'frame value'}}})


class FrameConnectionTests(unittest.TestCase):
    def test_in_process_frame_uses_isolated_context(self):
        parent = Parent()
        def unavailable(*args, **kwargs): raise OSError('no separate target')
        with frame_connection(parent, unavailable, 9222, 'frame') as frame:
            value = _call(frame, 1, 'Runtime.evaluate', {'expression':'document.title','returnByValue':True})
            self.assertEqual(value['result']['value'], 'frame value')
            with self.assertRaisesRegex(ValueError, 'unsupported frame command'):
                frame.send(json.dumps({'id':2,'method':'Page.navigate','params':{}}))
        self.assertEqual(parent.sent[0]['method'],'Page.createIsolatedWorld')
        self.assertEqual(parent.sent[0]['params']['frameId'],'frame')
        self.assertEqual(parent.sent[1]['params']['contextId'],42)
        self.assertEqual(parent.sent[1]['params']['expression'],'document.title')

    def test_separate_target_failure_during_use_does_not_retry_in_parent(self):
        parent = Parent()
        @contextmanager
        def connection(*args, **kwargs):
            yield object()
        with self.assertRaisesRegex(RuntimeError,'dispatch failure'):
            with frame_connection(parent, connection, 9222, 'frame'):
                raise RuntimeError('dispatch failure')
        self.assertEqual(parent.sent, [])

    def test_invalid_isolated_context_fails_closed(self):
        with patch('baselane_mcp.browser_frame_connection._call',return_value={'executionContextId':True}):
            with self.assertRaisesRegex(ValueError,'unavailable'):
                with frame_connection(Parent(),lambda *a,**k: (_ for _ in ()).throw(OSError()),9222,'frame'):
                    pass
