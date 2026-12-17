import json
import shutil
import subprocess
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

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_frame_script_revalidates_focus_and_snapshot(self):
        harness = r"""
const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
let focused=false;
const el={tagName:'INPUT',type:'text',isConnected:true,disabled:false,parentElement:null,
 getAttribute:k=>k==='aria-label'?'Choice':null,closest:()=>null,matches:()=>false,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40}),
 focus:()=>{focused=true;if (!data.refuse) document.activeElement=el;if(data.change) document.documentElement.outerHTML='<html>changed</html>'}};
global.document={documentElement:{outerHTML:'<html>same</html>'},activeElement:null,
 querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),focused})))();
"""
        def execute(args, **flags):
            script = frame_key._SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':script,**flags}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})
        self.assertFalse(preview['focused'])
        self.assertEqual(preview['result']['status'], 'ok')
        args = {'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args)['result'], {'status':'requested'})
        self.assertEqual(execute(args, refuse=True)['result'], {'error':'focus_changed_page'})
        self.assertEqual(execute(args, change=True)['result'], {'error':'focus_changed_page'})

    def test_finds_frame_loader_and_rejects_missing_documents(self):
        tree = {'frameTree':{'frame':{'id':'top','loaderId':'main'}, 'childFrames':[
            {'frame':{'id':'frame','loaderId':'frame-document'}}]}}
        with patch.object(frame_key, '_call', return_value=tree):
            self.assertEqual(frame_key._frame_loader(object(), 'frame', 1), 'frame-document')
            with self.assertRaises(ValueError):
                frame_key._frame_loader(object(), 'missing', 1)
        tree['frameTree']['childFrames'][0]['frame'].pop('loaderId')
        with patch.object(frame_key, '_call', return_value=tree):
            with self.assertRaises(ValueError):
                frame_key._frame_loader(object(), 'frame', 1)

    def test_out_of_process_frame_loader_uses_frame_session(self):
        top, frame = object(), object()
        def call(ws, ident, method, params):
            self.assertEqual(method, 'Page.getFrameTree')
            if ws is top:
                return {'frameTree': {'frame': {'id': 'top', 'loaderId': 'main'}}}
            return {'frameTree': {'frame': {'id': 'frame', 'loaderId': 'child'}}}
        with patch.object(frame_key, '_call', side_effect=call):
            self.assertEqual(frame_key._document_loader(top, frame, 'frame', 1), 'child')
            with self.assertRaises(ValueError):
                frame_key._document_loader(top, frame, 'missing', 1)

    @patch('baselane_mcp.connector.windows_private', return_value=True)
    def test_receipt_blocks_uncertain_repeat_and_records_success(self, _private):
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
        def run(focus=True, changed=False, parent_changed=False, reload=False, proposal=None):
            proposal = proposal or p
            calls = []
            def call(ws, ident, method, params):
                calls.append((method, params))
                if method == 'DOM.resolveNode': return {'object':{'objectId':'owner'}}
                if method == 'Runtime.callFunctionOn': return {'result':{'value':focus}}
                return {}
            with patch.object(frame_key, 'connect', return_value=nullcontext(object())), \
                 patch.object(frame_key, 'frame_connection', return_value=nullcontext(object())), \
                 patch.object(frame_key, '_parent_snapshot', side_effect=[p['parent_snapshot'], 'c'*64 if parent_changed else p['parent_snapshot']]), \
                 patch.object(frame_key, '_frame_loader', side_effect=['old','old','new' if reload else 'old']), \
                 patch.object(frame_key, '_frame_identity', side_effect=[('frame',7), ('frame',8 if changed else 7), ('frame',7)]), \
                 patch.object(frame_key, '_run', return_value={'status':'requested'}), \
                 patch.object(frame_key, '_call', side_effect=call):
                outcome = frame_key._dispatch(9222,proposal)
            return outcome, calls
        self.assertEqual([m for m, _ in run()[1]].count('Input.dispatchKeyEvent'), 2)
        outcome, calls = run(proposal={**p, 'key':'Space'})
        self.assertTrue(outcome)
        events = [params for method, params in calls if method == 'Input.dispatchKeyEvent']
        self.assertEqual(events[0], {'type':'keyDown', 'key':' ', 'code':'Space',
                         'windowsVirtualKeyCode':32, 'nativeVirtualKeyCode':32, 'text':' ', 'unmodifiedText':' '})
        self.assertEqual(events[1]['key'], ' ')
        self.assertEqual(events[1]['code'], 'Space')
        self.assertFalse(run(focus=False)[0])
        self.assertNotIn('Input.dispatchKeyEvent', [m for m, _ in run(changed=True)[1]])
        self.assertNotIn('Input.dispatchKeyEvent', [m for m, _ in run(parent_changed=True)[1]])
        self.assertFalse(run(reload=True)[0])
        self.assertEqual([m for m, _ in run(reload=True)[1]].count('Input.dispatchKeyEvent'), 1)

    def test_rejects_unapproved_or_modified_proposal(self):
        p = self.proposal
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): frame_key.apply(Path(d), p, _proposal_digest(p), False)
            with self.assertRaises(ValueError): frame_key.apply(Path(d), p, 'c'*64, True)
            with self.assertRaises(ValueError): frame_key.prepare(0, 0, 'a', 'intent')
