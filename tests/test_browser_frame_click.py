import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_frame_click import _CLICK, _PARENT, prepare, apply
from baselane_mcp.browser_click import receipt
from baselane_mcp.server import prepare_browser_frame_click
from baselane_mcp.browser_controls import _configured_target_id


class FrameClickTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_accessible_frame_controls_can_be_previewed_and_clicked(self):
        harness = r'''
const fs=require('fs');const data=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={origin:data.securityOrigin};global.location={origin:data.urlOrigin,href:'about:srcdoc'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
let clicked=false;
const el={tagName:'DIV',innerText:'Choice',isConnected:true,disabled:false,parentElement:null,
 getAttribute:k=>k==='role'?data.role:null,closest:()=>null,matches:()=>false,click:()=>{clicked=true},
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={documentElement:{outerHTML:'<html>same</html>'},
 querySelectorAll:s=>s.includes('[role="'+data.role+'"]')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),clicked})))();
'''
        def execute(role, args, security_origin='https://vendor.example'):
            data={'role':role,'securityOrigin':security_origin,'urlOrigin':'null','script':_CLICK.replace('ARGS',json.dumps(args),1)}
            return json.loads(subprocess.run(['node','-e',harness],input=json.dumps(data),text=True,
                                             capture_output=True,check=True,timeout=10).stdout)
        for role in ('option','menuitemcheckbox','menuitemradio','combobox'):
            with self.subTest(role=role):
                preview=execute(role,{'mode':'preview','index':0})
                self.assertEqual(preview['result']['control']['kind'],'role:'+role)
                self.assertFalse(preview['clicked'])
                args={'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
                self.assertEqual(execute(role,args),{'result':{'status':'requested'},'clicked':True})
        self.assertEqual(execute('option', {'mode':'preview','index':0}, 'null'),
                         {'result':{'error':'wrong_page'},'clicked':False})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_identical_controls_reordered_during_hash_are_rejected(self):
        harness = r'''
const fs=require('fs');const input=JSON.parse(fs.readFileSync(0,'utf8'));
const subtle=require('crypto').webcrypto.subtle;
let reordered=false, clicked=false;
Object.defineProperty(global,'crypto',{value:{subtle:{digest:async (...args)=>{
 const result=await subtle.digest(...args); if(input.reorder) reordered=true; return result;
}}}});
const crypto=global.crypto;
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};
global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
function button(){return {tagName:'BUTTON',innerText:'Continue',isConnected:true,disabled:false,parentElement:null,
 getAttribute:()=>null,closest:()=>null,matches:()=>false,click:()=>{clicked=true},
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};}
const a=button(),b=button();
global.document={documentElement:{outerHTML:'<html>unchanged</html>'},
 querySelectorAll:s=>s.startsWith('button,')?(reordered?[b,a]:[a,b]):[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})))();
'''
        def execute(args, reorder):
            script = _CLICK.replace('ARGS', json.dumps(args), 1)
            run = subprocess.run(['node','-e',harness], input=json.dumps({'script':script,'reorder':reorder}),
                                 text=True, capture_output=True, check=True, timeout=10)
            return json.loads(run.stdout)
        preview = execute({'mode':'preview','index':0}, False)['result']
        self.assertEqual(preview['status'], 'ok')
        self.assertEqual(execute({'mode':'preview','index':0}, True),
                         {'result':{'error':'page_changed'},'clicked':False})
        args = {'mode':'apply','index':0,'control':preview['control'],'snapshot':preview['snapshot']}
        self.assertEqual(execute(args, True), {'result':{'error':'page_changed'},'clicked':False})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_snapshots_capture_all_multiselect_choices(self):
        harness = r'''
const fs=require('fs');const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:input.parent?'https://app.baselane.com':'https://vendor.example',pathname:'/form',href:input.parent?'https://app.baselane.com/form':'https://vendor.example/form'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const button={tagName:'BUTTON',innerText:'Continue',isConnected:true,disabled:false,parentElement:null,getAttribute:()=>null,closest:()=>null,matches:()=>false,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
const select={tagName:'SELECT',value:'first',selectedIndex:0,options:[{selected:true},{selected:input.changed}]};
global.document={documentElement:{outerHTML:'<html>unchanged</html>'},querySelectorAll:s=>s.startsWith('button,')?[button]:[select]};
(async()=>process.stdout.write(JSON.stringify(await eval(input.script))))();
'''
        def execute(script, parent=False, changed=False):
            run=subprocess.run(['node','-e',harness],input=json.dumps({'script':script,'parent':parent,'changed':changed}),text=True,capture_output=True,check=True,timeout=10)
            return json.loads(run.stdout)
        self.assertNotEqual(execute(_PARENT,True),execute(_PARENT,True,True))
        preview=execute(_CLICK.replace('ARGS',json.dumps({'mode':'preview','index':0}),1))
        args={'mode':'apply','index':0,'control':preview['control'],'snapshot':preview['snapshot']}
        self.assertEqual(execute(_CLICK.replace('ARGS',json.dumps(args),1),changed=True),{'error':'page_changed'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_click_and_stale_frame(self):
        harness = r'''
const fs=require('fs');const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/doc'};
global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
let clicked=false;
const el={tagName:'BUTTON',innerText:'View document',isConnected:true,disabled:false,parentElement:null,
 getAttribute:()=>null,closest:()=>null,matches:()=>false,click:()=>{clicked=true},
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={documentElement:{outerHTML:input.changed?'<html>changed</html>':'<html>same</html>'},
 querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})))();
'''
        def execute(args, changed=False):
            expression = _CLICK.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression,'changed':changed}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview=execute({'mode':'preview','index':0})
        self.assertFalse(preview['clicked'])
        self.assertEqual(preview['result']['control']['label'],'View document')
        args={'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args),{'result':{'status':'requested'},'clicked':True})
        self.assertEqual(execute(args,True),{'result':{'error':'page_changed'},'clicked':False})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_accessible_link_inventory_and_click(self):
        harness = r'''
const fs=require('fs');const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/doc'};
global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
let clicked=false;
const el={tagName:'DIV',innerText:'View document',isConnected:true,disabled:false,parentElement:null,
 getAttribute:k=>k==='role'?'link':k==='aria-disabled'&&input.disabled?'true':null,
 closest:()=>null,matches:()=>false,click:()=>{clicked=true},
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={documentElement:{outerHTML:'<html>same</html>'},
 querySelectorAll:s=>s.startsWith('button,') && s.includes('[role="link"]')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})))();
'''
        def execute(args, disabled=False):
            expression = _CLICK.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script': expression, 'disabled': disabled}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode': 'preview', 'index': 0})
        self.assertEqual(preview['result']['control']['kind'], 'role:link')
        self.assertFalse(preview['clicked'])
        args = {'mode': 'apply', 'index': 0, 'control': preview['result']['control'], 'snapshot': preview['result']['snapshot']}
        self.assertEqual(execute(args), {'result': {'status': 'requested'}, 'clicked': True})
        self.assertEqual(execute(args, disabled=True)['result'], {'error': 'control_unavailable'})

    def test_receipt_blocks_uncertain_retry_and_binds_parent(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_click._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_click.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_click._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_click._parent_snapshot',return_value='b'*64), \
             patch('baselane_mcp.browser_frame_click._run',return_value={'status':'ok','control':{'kind':'button','label':'View','disabled':False},'snapshot':'a'*64}) as run:
            prepared=prepare(0,0,'View document')
            proposal,digest=prepared['proposal'],prepared['sha256']
            with self.assertRaises(ValueError): apply(Path(directory),proposal,digest)
            run.return_value={'error':'browser_request_failed'}
            self.assertEqual(apply(Path(directory),proposal,digest,True)['error'],'click_outcome_uncertain')
            self.assertEqual(receipt(Path(directory),digest)['receipt']['status'],'applying')
            with self.assertRaises(ValueError): apply(Path(directory),proposal,digest,True)
            changed=dict(proposal,parent_snapshot='c'*64)
            with self.assertRaises(ValueError): apply(Path(directory),changed,digest,True)

    def test_changed_parent_prevents_dispatch(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_click._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_click.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_click._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_click._parent_snapshot',return_value='b'*64) as snapshot, \
             patch('baselane_mcp.browser_frame_click._run',return_value={'status':'ok','control':{'kind':'button','label':'View','disabled':False},'snapshot':'a'*64}) as run:
            prepared=prepare(0,0,'View document')
            snapshot.return_value='c'*64
            run.reset_mock()
            result=apply(Path(directory),prepared['proposal'],prepared['sha256'],True)
            self.assertEqual(result['error'],'click_outcome_uncertain')
            run.assert_not_called()
            self.assertEqual(receipt(Path(directory),prepared['sha256'])['receipt']['status'],'applying')

    def test_wrapper_selects_target(self):
        with patch('baselane_mcp.server._prepare_frame_click',side_effect=lambda f,i,intent,intent_id: (_configured_target_id(),f,i)):
            self.assertEqual(prepare_browser_frame_click(1,2,'View',target_id='tab-123'),('tab-123',1,2))
