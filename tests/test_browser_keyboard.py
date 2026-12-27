import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import browser_keyboard, server
from baselane_mcp.browser_click import _proposal_digest
from baselane_mcp.browser_controls import _configured_target_id


class KeyboardTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_snapshot_and_focus(self):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
const webcrypto=require('crypto').webcrypto;
Object.defineProperty(global,'crypto',{value:{subtle:{digest:async (...args)=>{
 const result=await webcrypto.subtle.digest(...args);
 if(input.race) document.documentElement.outerHTML='<html>changed</html>'; return result;
}}}});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
let focused=false;
const el={tagName:'INPUT',type:'text',isConnected:true,disabled:false,innerText:'',
 getAttribute:k=>k==='placeholder'?'Search':null,getClientRects:()=>[1],closest:()=>null,matches:()=>false,
 focus:()=>{focused=true;document.activeElement=el;if(input.focusChange) document.documentElement.outerHTML='<html>focus</html>';}};
global.document={documentElement:{outerHTML:input.changed?'<html>changed</html>':'<html>same</html>'},
 querySelectorAll:s=>s.startsWith('button,')?[el]:[],activeElement:null};
(async()=>{const crypto=globalThis.crypto;process.stdout.write(JSON.stringify({result:await eval(input.script),focused}));})();
'''
        def execute(args, **flags):
            expression = browser_keyboard._SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression, **flags}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})
        self.assertFalse(preview['focused'])
        self.assertEqual(preview['result']['control']['label'], 'Search')
        args = {'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args), {'result':{'status':'ready'},'focused':True})
        for flags in ({'changed':True}, {'race':True}):
            self.assertEqual(execute(args, **flags), {'result':{'error':'page_changed'},'focused':False})
        self.assertEqual(execute(args, focusChange=True)['result'], {'error':'focus_changed_page'})

    def test_dispatch_is_sequenced_and_stops_on_navigation(self):
        class WS:
            def __init__(self, navigated=False, focus=True): self.messages=[]; self.navigated=navigated; self.focus=focus
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def send(self, value): self.messages.append(json.loads(value))
            def recv(self, timeout):
                identifier=self.messages[-1]['id']
                value = {'status':'ready'} if self.focus else {'error':'page_changed'}
                frame = {'frameTree':{'frame':{'id':'frame','loaderId':'new' if self.navigated and identifier == 5 else 'old','url':'https://app.baselane.com/rent'}}}
                result = frame if identifier in (1, 3, 5) else ({'result':{'value':value}} if identifier == 2 else {})
                return json.dumps({'id':identifier,'result':result})
        proposal={'index':1,'key':'Enter','control':{'kind':'input','label':'Search','disabled':False},'snapshot':'a'*64}
        ws=WS()
        with patch.object(browser_keyboard, 'connect', return_value=ws):
            self.assertTrue(browser_keyboard._dispatch(9222, 'tab', proposal))
        self.assertEqual([x['method'] for x in ws.messages], ['Page.getFrameTree','Runtime.evaluate','Page.getFrameTree','Input.dispatchKeyEvent','Page.getFrameTree','Input.dispatchKeyEvent'])
        self.assertEqual(ws.messages[3]['params']['text'], '\r')
        ws=WS()
        with patch.object(browser_keyboard, 'connect', return_value=ws):
            self.assertTrue(browser_keyboard._dispatch(9222, 'tab', {**proposal, 'key':'Space'}))
        self.assertEqual(ws.messages[3]['params'], {'type':'keyDown', 'key':' ', 'code':'Space',
                         'windowsVirtualKeyCode':32, 'nativeVirtualKeyCode':32, 'text':' ', 'unmodifiedText':' '})
        self.assertEqual(ws.messages[5]['params']['key'], ' ')
        self.assertEqual(ws.messages[5]['params']['code'], 'Space')
        ws=WS(navigated=True)
        with patch.object(browser_keyboard, 'connect', return_value=ws):
            self.assertFalse(browser_keyboard._dispatch(9222, 'tab', proposal))
        self.assertEqual(len(ws.messages), 5)
        ws=WS(focus=False)
        with patch.object(browser_keyboard, 'connect', return_value=ws):
            self.assertFalse(browser_keyboard._dispatch(9222, 'tab', proposal))
        self.assertEqual(len(ws.messages), 2)

    def test_approval_and_uncertain_receipt_prevent_retry(self):
        response={'status':'ok','control':{'kind':'input','label':'Search','disabled':False},'snapshot':'a'*64}
        with patch.object(browser_keyboard, '_browser_target', return_value=(9222,'tab')), \
             patch.object(browser_keyboard, '_run', return_value=response):
            prepared=browser_keyboard.prepare(0, 'Enter', 'Search')
            for key in ('a', 'Control+Enter', '', None):
                with self.assertRaises(ValueError): browser_keyboard.prepare(0, key, 'Search')
        proposal,digest=prepared['proposal'],prepared['sha256']
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch.object(browser_keyboard, '_browser_target', return_value=(9222,'tab')), \
             patch.object(browser_keyboard, '_dispatch', return_value=False) as dispatch:
            state=Path(directory)
            with self.assertRaises(ValueError): browser_keyboard.apply(state, proposal, digest)
            self.assertEqual(browser_keyboard.apply(state, proposal, digest, True)['error'], 'key_outcome_uncertain')
            self.assertEqual(browser_keyboard.receipt(state,digest)['receipt']['status'], 'applying')
            revised={**proposal,'intent':'Search again'}
            with self.assertRaises(ValueError): browser_keyboard.apply(state, revised, _proposal_digest(revised), True)
            self.assertEqual(browser_keyboard.receipts(state)['total'], 1)
            self.assertEqual(dispatch.call_count,1)

    def test_target_context(self):
        with patch.object(server, '_prepare_browser_key', side_effect=lambda *args: _configured_target_id()):
            self.assertEqual(server.prepare_browser_key(0,'Enter','Search',target_id='tab-2'), 'tab-2')

    def test_separate_actions_and_resolution(self):
        response={'control':{'kind':'input','label':'Search','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch.object(browser_keyboard, '_browser_target', return_value=(9222,'tab')), \
             patch.object(browser_keyboard, '_run', return_value=response), \
             patch.object(browser_keyboard, '_dispatch', side_effect=[True, False, True]) as dispatch:
            state=Path(directory)
            first=browser_keyboard.prepare(0, 'ArrowDown', 'First step')
            self.assertEqual(browser_keyboard.apply(state, first['proposal'], first['sha256'], confirm=True)['status'], 'requested')
            revised=browser_keyboard.prepare(0, 'ArrowDown', 'Another step')
            with self.assertRaises(ValueError): browser_keyboard.apply(state, revised['proposal'], revised['sha256'], confirm=True)
            second=browser_keyboard.prepare(0, 'ArrowDown', 'Another step', 'step-2')
            self.assertEqual(browser_keyboard.apply(state, second['proposal'], second['sha256'], confirm=True)['error'], 'key_outcome_uncertain')
            third=browser_keyboard.prepare(0, 'ArrowDown', 'Next step', 'step-3')
            with self.assertRaises(ValueError): browser_keyboard.apply(state, third['proposal'], third['sha256'], confirm=True)
            with self.assertRaises(ValueError): browser_keyboard.resolve_receipt(state, second['sha256'], 'verified_not_applied', 'Checked')
            with self.assertRaises(ValueError): browser_keyboard.resolve_receipt(state, second['sha256'], 'unknown', 'Checked', True)
            resolved=browser_keyboard.resolve_receipt(state, second['sha256'], 'verified_not_applied', 'Checked', True)
            self.assertEqual(resolved['receipt']['resolution']['evidence'], 'Checked')
            with self.assertRaises(ValueError): browser_keyboard.resolve_receipt(state, second['sha256'], 'verified_applied', 'Checked', True)
            with self.assertRaises(ValueError): browser_keyboard.apply(state, second['proposal'], second['sha256'], confirm=True)
            reused=browser_keyboard.prepare(0, 'ArrowDown', 'Changed description', 'step-2')
            with self.assertRaises(ValueError): browser_keyboard.apply(state, reused['proposal'], reused['sha256'], confirm=True)
            self.assertEqual(browser_keyboard.apply(state, third['proposal'], third['sha256'], confirm=True)['status'], 'requested')
            self.assertEqual(browser_keyboard.receipts(state)['receipts'][1]['resolution']['outcome'], 'verified_not_applied')
            self.assertEqual(dispatch.call_count, 3)
            for invalid in ('', 'bad id', 'x'*129, 1):
                with self.assertRaises(ValueError): browser_keyboard.prepare(0, 'ArrowDown', 'Step', invalid)


class KeyboardMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_prepare_exposes_target(self):
        with patch.object(server, '_prepare_browser_key', side_effect=lambda *args: {'target':_configured_target_id()}):
            result = await server.mcp.call_tool('prepare_browser_key',
                                                   {'index':0,'key':'Enter','intent':'Search','target_id':'tab-2'})
        self.assertEqual(result.structured_content, {'target':'tab-2'})
