import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import browser_frame_keyboard as frame_key
from baselane_mcp.browser_click import _proposal_digest
from baselane_mcp.browser_keyboard import receipt


class FrameKeyboardTests(unittest.TestCase):
    def setUp(self):
        self.proposal = {'frame_index':0, 'index':1, 'key':'ArrowDown', 'intent':'Select option',
                         'target_id':'tab', 'frame_id':'frame', 'backend_id':7,
                         'parent_snapshot':'a'*64, 'control':{'kind':'input:text','label':'Choice','disabled':False},
                         'snapshot':'b'*64}

    def test_receipt_blocks_uncertain_repeat_and_records_success(self):
        p = self.proposal
        with tempfile.TemporaryDirectory() as d, patch.object(frame_key, '_browser_target', return_value=(9222,'tab')):
            with patch.object(frame_key, '_dispatch', return_value=False):
                result = frame_key.apply(Path(d), p, _proposal_digest(p), True)
            self.assertEqual(result['error'], 'key_outcome_uncertain')
            self.assertEqual(receipt(Path(d), _proposal_digest(p))['receipt']['status'], 'applying')
            retry = dict(p, intent_id='another')
            with self.assertRaisesRegex(ValueError, 'uncertain'):
                frame_key.apply(Path(d), retry, _proposal_digest(retry), True)
        with tempfile.TemporaryDirectory() as d, patch.object(frame_key, '_browser_target', return_value=(9222,'tab')), patch.object(frame_key, '_dispatch', return_value=True):
            self.assertEqual(frame_key.apply(Path(d), p, _proposal_digest(p), True)['status'], 'requested')
            self.assertEqual(receipt(Path(d), _proposal_digest(p))['receipt']['status'], 'requested')

    def test_dispatch_requires_correct_parent_focus_and_identity(self):
        p = self.proposal
        def run(focus=True, changed=False, parent_changed=False):
            calls = []
            def call(ws, ident, method, params):
                calls.append(method)
                if method == 'DOM.resolveNode': return {'object':{'objectId':'owner'}}
                if method == 'Runtime.callFunctionOn': return {'result':{'value':focus}}
                return {}
            with patch.object(frame_key, 'connect', return_value=nullcontext(object())), \
                 patch.object(frame_key, 'frame_connection', return_value=nullcontext(object())), \
                 patch.object(frame_key, '_parent_snapshot', side_effect=[p['parent_snapshot'], 'c'*64 if parent_changed else p['parent_snapshot']]), \
                 patch.object(frame_key, '_frame_identity', side_effect=[('frame',7), ('frame',8 if changed else 7), ('frame',7)]), \
                 patch.object(frame_key, '_run', return_value={'status':'requested'}), \
                 patch.object(frame_key, '_call', side_effect=call):
                outcome = frame_key._dispatch(9222,p)
            return outcome, calls
        self.assertEqual(run()[1].count('Input.dispatchKeyEvent'), 2)
        self.assertFalse(run(focus=False)[0])
        self.assertNotIn('Input.dispatchKeyEvent', run(changed=True)[1])
        self.assertNotIn('Input.dispatchKeyEvent', run(parent_changed=True)[1])

    def test_rejects_unapproved_or_modified_proposal(self):
        p = self.proposal
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): frame_key.apply(Path(d), p, _proposal_digest(p), False)
            with self.assertRaises(ValueError): frame_key.apply(Path(d), p, 'c'*64, True)
            with self.assertRaises(ValueError): frame_key.prepare(0, 0, 'a', 'intent')
