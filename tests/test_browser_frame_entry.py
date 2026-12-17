import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_frame_entry import _SCRIPT, prepare, apply
from baselane_mcp.browser_form_entry import receipt
from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.server import prepare_browser_frame_field


class FrameEntryTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_contenteditable_in_frame(self):
        harness = r'''
const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
global.Event=class{constructor(type){this.type=type}};
const el={tagName:'DIV',isContentEditable:true,isConnected:true,disabled:false,parentElement:null,textContent:'old',innerText:'private old text',events:[],
 getAttribute:k=>k==='aria-label'?'Notes':k==='role'?'textbox':k==='contenteditable'?'true':null,closest:()=>null,matches:()=>false,querySelector:()=>null,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40}),dispatchEvent(e){this.events.push(e.type)}};
global.document={documentElement:{outerHTML:'<html>same</html>'},querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),text:el.textContent,events:el.events})))();
'''
        def execute(args):
            output=subprocess.run(['node','-e',harness],input=json.dumps({'script':_SCRIPT.replace('ARGS',json.dumps(args),1)}),
                                  text=True,capture_output=True,check=True,timeout=10)
            return json.loads(output.stdout)
        preview=execute({'mode':'preview','index':0,'value':'new'})
        self.assertEqual(preview['result']['control']['label'],'Notes')
        args={'mode':'apply','index':0,'value':'new','control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args),{'result':{'status':'requested'},'text':'new','events':['input','change']})

    def test_simultaneous_field_requests_dispatch_once(self):
        preview={'status':'ok','control':{'kind':'input:text','label':'Description','disabled':False},'snapshot':'a'*64}
        entered,release=threading.Event(),threading.Event()
        def dispatch(*args):
            entered.set()
            if not release.wait(5): raise TimeoutError('dispatch was not released')
            return {'status':'requested'}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_entry._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_entry.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_entry._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_entry._parent_snapshot',return_value='b'*64), \
             patch('baselane_mcp.browser_frame_entry._run',return_value=preview):
            first=prepare(0,0,'new','Change description')
            second=prepare(0,0,'new','Update description')
            with patch('baselane_mcp.browser_frame_entry._run',side_effect=dispatch) as run, ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(apply,Path(directory),first['proposal'],first['sha256'],True)
                try:
                    self.assertTrue(entered.wait(5))
                    b=pool.submit(apply,Path(directory),second['proposal'],second['sha256'],True)
                finally:
                    release.set()
                self.assertEqual(a.result(timeout=10)['status'],'requested')
                with self.assertRaisesRegex(ValueError,'distinct intent_id'): b.result(timeout=10)
                self.assertEqual(run.call_count,1)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_preview_apply_and_stale_snapshot(self):
        harness = r'''
const fs=require('fs'); const data=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
let events=[];
class Input {constructor(){this._value='old';this.tagName='INPUT';this.type='text';this.disabled=false;this.readOnly=false;this.autocomplete='';this.parentElement=null;this.isConnected=true;} get value(){return this._value} set value(v){this._value=v}
getAttribute(k){return k==='aria-label'?'Description':null} closest(){return null} matches(){return false} cloneNode(){return new Input()} dispatchEvent(e){events.push(e.type)}
getBoundingClientRect(){return {left:0,top:0,right:100,bottom:40,width:100,height:40}}}
global.HTMLInputElement=Input;global.Event=class {constructor(type){this.type=type}};
const el=new Input();global.document={documentElement:{outerHTML:data.changed?'<html>changed</html>':'<html>same</html>'},querySelectorAll:s=>s.startsWith('button,')?[el]:[el]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),value:el.value,events})))();
'''
        def execute(args, changed=False):
            p=subprocess.run(['node','-e',harness],input=json.dumps({'script':_SCRIPT.replace('ARGS',json.dumps(args),1),'changed':changed}),text=True,capture_output=True,check=True,timeout=10)
            return json.loads(p.stdout)
        preview=execute({'mode':'preview','index':0,'value':'new'})
        self.assertEqual(preview['value'],'old')
        args={'mode':'apply','index':0,'value':'new','control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args),{'result':{'status':'requested'},'value':'new','events':['input','change']})
        self.assertEqual(execute(args,True)['result'],{'error':'page_changed'})

    def test_uncertainty_and_parent_change_block_dispatch(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_entry._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_entry.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_entry._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_entry._parent_snapshot',return_value='b'*64) as snapshot, \
             patch('baselane_mcp.browser_frame_entry._run',return_value={'status':'ok','control':{'kind':'input:text','label':'Description','disabled':False},'snapshot':'a'*64}) as run:
            prepared=prepare(0,0,'new','Change description')
            proposal,digest=prepared['proposal'],prepared['sha256']
            with self.assertRaises(ValueError): apply(Path(directory),proposal,digest)
            snapshot.return_value='c'*64
            run.reset_mock()
            self.assertEqual(apply(Path(directory),proposal,digest,True)['error'],'field_change_outcome_uncertain')
            run.assert_not_called()
            self.assertEqual(receipt(Path(directory),digest)['receipt']['status'],'applying')
            with self.assertRaises(ValueError): apply(Path(directory),proposal,digest,True)
            with self.assertRaises(ValueError): apply(Path(directory),dict(proposal,value='other'),digest,True)

    def test_uncertain_frame_change_blocks_new_intent_until_resolved(self):
        from baselane_mcp.browser_form_entry import resolve_receipt
        preview={'status':'ok','control':{'kind':'input:text','label':'Description','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_entry._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_entry.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_entry._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_entry._parent_snapshot',return_value='b'*64), \
             patch('baselane_mcp.browser_frame_entry._run',return_value=preview) as run:
            state=Path(directory)
            first=prepare(0,0,'new','Change description','first')
            second=prepare(0,0,'new','Change description again','second')
            run.return_value={'error':'browser_request_failed'}
            self.assertEqual(apply(state,first['proposal'],first['sha256'],True)['error'],'field_change_outcome_uncertain')
            with self.assertRaisesRegex(ValueError,'uncertain'): apply(state,second['proposal'],second['sha256'],True)
            resolve_receipt(state,first['sha256'],'verified_not_applied','Checked the form state',True)
            run.return_value={'status':'requested'}
            self.assertEqual(apply(state,second['proposal'],second['sha256'],True)['status'],'requested')
            with self.assertRaisesRegex(ValueError,'receipt already exists'): apply(state,first['proposal'],first['sha256'],True)

    def test_wrapper(self):
        with patch('baselane_mcp.server._prepare_frame_field',side_effect=lambda f,i,v,intent,ident:(_configured_target_id(),f,i,v)):
            self.assertEqual(prepare_browser_frame_field(1,2,'value','Change',target_id='tab-123'),('tab-123',1,2,'value'))
