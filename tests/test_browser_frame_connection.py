import json
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_click import receipt
from baselane_mcp.browser_frame_click import apply, prepare
from baselane_mcp.browser_frame_connection import frame_connection
from baselane_mcp.browser_frame_controls import _call
from baselane_mcp.browser_frame_controls import inspect
from baselane_mcp.browser_frame_keyboard import _document_loader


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
            yield Parent()
        with self.assertRaisesRegex(RuntimeError,'dispatch failure'):
            with frame_connection(parent, connection, 9222, 'frame'):
                raise RuntimeError('dispatch failure')
        self.assertEqual(parent.sent, [])

    def test_separate_target_also_uses_isolated_context(self):
        parent, target = Parent(), Parent()
        @contextmanager
        def connection(*args, **kwargs):
            yield target
        with frame_connection(parent, connection, 9222, 'frame') as frame:
            value = _call(frame, 1, 'Runtime.evaluate', {'expression':'self.origin','returnByValue':True})
        self.assertEqual(value['result']['value'], 'frame value')
        self.assertEqual(parent.sent, [])
        self.assertEqual(target.sent[0]['method'], 'Page.createIsolatedWorld')
        self.assertEqual(target.sent[1]['params']['contextId'], 42)

    def test_out_of_process_document_loader_uses_isolated_frame_connection(self):
        class TreeSession(Parent):
            def __init__(self, frame_id):
                super().__init__()
                self.frame_id = frame_id

            def recv(self, **kwargs):
                request = self.sent[-1]
                if request['method'] == 'Page.getFrameTree':
                    return json.dumps({'id': request['id'], 'result': {'frameTree': {
                        'frame': {'id': self.frame_id, 'loaderId': 'document'}}}})
                return super().recv(**kwargs)

        top, target = TreeSession('top'), TreeSession('frame')
        @contextmanager
        def connection(*args, **kwargs):
            yield target

        with frame_connection(top, connection, 9222, 'frame') as frame:
            self.assertEqual(_document_loader(top, frame, 'frame', 13), 'document')
            self.assertEqual(_call(frame, 14, 'Runtime.evaluate', {'expression':'self.origin'})['result']['value'], 'frame value')
            with self.assertRaisesRegex(ValueError, 'unsupported frame command'):
                frame.send(json.dumps({'id':15, 'method':'Page.getFrameTree', 'params':{'unexpected':True}}))
        self.assertEqual(target.sent[1]['method'], 'Page.getFrameTree')
        self.assertEqual(target.sent[1]['params'], {})
        self.assertEqual(target.sent[2]['params']['contextId'], 42)

    def test_world_creation_failure_does_not_fall_back_to_parent(self):
        parent = Parent()
        @contextmanager
        def connection(*args, **kwargs):
            yield object()
        with patch('baselane_mcp.browser_frame_connection._call', side_effect=ValueError('world failed')):
            with self.assertRaisesRegex(ValueError, 'world failed'):
                with frame_connection(parent, connection, 9222, 'frame'):
                    pass
        self.assertEqual(parent.sent, [])

    def test_invalid_isolated_context_fails_closed(self):
        with patch('baselane_mcp.browser_frame_connection._call',return_value={'executionContextId':True}):
            with self.assertRaisesRegex(ValueError,'unavailable'):
                with frame_connection(Parent(),lambda *a,**k: (_ for _ in ()).throw(OSError()),9222,'frame'):
                    pass

    def test_click_fallback_preserves_confirmation_and_uncertain_receipt(self):
        class ClickParent(Parent):
            def recv(self, **kwargs):
                request = self.sent[-1]
                if request['method'] == 'Page.createIsolatedWorld':
                    return super().recv(**kwargs)
                expression = request['params']['expression']
                self.assert_context(request)
                if '"mode": "apply"' in expression:
                    raise TimeoutError('outcome unknown')
                value = {'status':'ok', 'control':{'kind':'button','label':'Continue','disabled':False},
                         'snapshot':'a'*64}
                return json.dumps({'id':request['id'], 'result':{'result':{'value':value}}})

            def assert_context(self, request):
                if request['params'].get('contextId') != 42:
                    raise AssertionError('evaluation escaped the frame context')

        parents = []
        def connect(url, **kwargs):
            if url.endswith('/frame'):
                raise OSError('frame has no separate target')
            parent = ClickParent()
            parents.append(parent)
            return nullcontext(parent)

        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_frame_click._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_click.connect', side_effect=connect), \
             patch('baselane_mcp.browser_frame_click._frame_identity', return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_click._parent_snapshot', return_value='b'*64):
            prepared = prepare(0, 0, 'Continue')
            proposal, digest = prepared['proposal'], prepared['sha256']
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal, digest)
            self.assertEqual(len(parents), 1)
            result = apply(Path(directory), proposal, digest, True)
            self.assertEqual(result['error'], 'click_outcome_uncertain')
            self.assertEqual(receipt(Path(directory), digest)['receipt']['status'], 'applying')
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal, digest, True)
            self.assertEqual(len(parents), 2)
            self.assertEqual([p.sent[0]['method'] for p in parents], ['Page.createIsolatedWorld'] * 2)

    def test_control_inspection_uses_context_and_checks_frame_identity(self):
        class InspectParent(Parent):
            def recv(self, **kwargs):
                request = self.sent[-1]
                if request['method'] == 'Page.createIsolatedWorld':
                    return super().recv(**kwargs)
                if request['params'].get('contextId') != 42:
                    raise AssertionError('evaluation escaped the frame context')
                expression = request['params']['expression']
                value = ('https://example.test' if expression == 'self.origin' else
                         {'origin':'https://example.test', 'status':'ok', 'total':1, 'offset':0,
                          'controls':[{'kind':'button','label':'Continue','disabled':False,
                                       'x':0,'y':0,'width':50,'height':20}]})
                return json.dumps({'id':request['id'], 'result':{'result':{'value':value}}})

        parent = InspectParent()
        def connect(url, **kwargs):
            if url.endswith('/frame'):
                raise OSError('frame has no separate target')
            return nullcontext(parent)
        with patch('baselane_mcp.browser_frame_controls._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_controls.connect', side_effect=connect), \
             patch('baselane_mcp.browser_frame_controls._frame_identity', return_value=('frame',42)) as identity:
            result = inspect(0)
        self.assertEqual(result['controls'][0]['label'], 'Continue')
        self.assertEqual(identity.call_count, 2)
        self.assertEqual([request['method'] for request in parent.sent],
                         ['Page.createIsolatedWorld', 'Runtime.evaluate', 'Runtime.evaluate'])
