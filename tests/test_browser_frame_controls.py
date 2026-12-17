import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_controls import _CONTROLS, inspect
from baselane_mcp.server import inspect_browser_frame_controls
from baselane_mcp.browser_controls import _configured_target_id


def commands(changed=False, navigated=False, extra=False):
    row = {'kind':'button','label':'View document','disabled':False,'x':0,'y':20,'width':80,'height':20}
    if extra:
        row['url'] = 'private'
    return [
        {'result':{'subtype':'node','objectId':'one'}},
        {'node':{'nodeName':'IFRAME','frameId':'frame1','backendNodeId':4}},
        {'result':{'value':{'origin':'https://vendor.example','status':'ok','total':1,'offset':0,'controls':[row]}}},
        {'result':{'value':'https://other.example' if navigated else 'https://vendor.example'}},
        {'result':{'subtype':'node','objectId':'two'}},
        {'node':{'nodeName':'IFRAME','frameId':'frame1','backendNodeId':5 if changed else 4}},
    ]


class FrameControlTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_referenced_labels_and_transparent_checkbox(self):
        harness = r'''
const fs=require('fs');global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=x=>({display:'block',visibility:'visible',opacity:x.opacity||'1'});
const parent={parentElement:null,opacity:'1'};
const el={tagName:'INPUT',type:'checkbox',parentElement:parent,opacity:'0',disabled:false,labels:[],
 getAttribute:k=>k==='aria-labelledby'?'label':null,closest:()=>false,
 getBoundingClientRect:()=>({left:0,top:0,right:20,bottom:20,width:20,height:20})};
global.document={querySelectorAll:()=>[el],getElementById:id=>id==='label'?{textContent:'Receive updates'}:null};
const script=fs.readFileSync(0,'utf8');const visible=eval(script);parent.opacity='0';const hidden=eval(script);
process.stdout.write(JSON.stringify({visible,hidden}));
'''
        script=_CONTROLS.replace('PAGE_OFFSET','0').replace('PAGE_LIMIT','100')
        run=subprocess.run(['node','-e',harness],input=script,text=True,capture_output=True,check=True,timeout=10)
        result=json.loads(run.stdout)
        self.assertEqual(result['visible']['controls'][0]['label'],'Receive updates')
        self.assertEqual(result['hidden']['total'],0)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_browser_script_excludes_values_and_clips_bounds(self):
        harness = r'''
const fs=require('fs'); global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=x=>({display:'block',visibility:'visible',opacity:'1'});
function element(tag,type,label){return {tagName:tag,type,parentElement:null,disabled:false,innerText:label,value:'PRIVATE',
 getAttribute:k=>k==='aria-label'?label:null,closest:()=>false,
 getBoundingClientRect:()=>({left:-10,top:20,right:80,bottom:40,width:90,height:20})};}
global.document={querySelectorAll:()=>[element('BUTTON','','View document'),element('INPUT','password','Password')]};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        script = _CONTROLS.replace('PAGE_OFFSET','0').replace('PAGE_LIMIT','100')
        run = subprocess.run(['node','-e',harness], input=script, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        self.assertNotIn('PRIVATE', run.stdout)
        self.assertEqual(json.loads(run.stdout)['controls'], [{'kind':'button','label':'View document','disabled':False,'x':0,'y':20,'width':80,'height':20}])

    def run_inspect(self, responses):
        with patch('baselane_mcp.browser_frame_controls._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_controls.connect', side_effect=lambda *a, **k: nullcontext(object())), \
             patch('baselane_mcp.browser_frame_controls._call', side_effect=responses):
            return inspect(0)

    def test_frame_selection_substitutes_all_script_parameters(self):
        responses = commands()
        expressions = []
        def call(ws, message_id, method, params):
            if method == 'Runtime.evaluate':
                expressions.append(params['expression'])
            return responses.pop(0)
        with patch('baselane_mcp.browser_frame_controls._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_controls.connect', side_effect=lambda *a, **k: nullcontext(object())), \
             patch('baselane_mcp.browser_frame_controls._call', side_effect=call):
            self.assertEqual(inspect(0)['status'], 'ok')
        for expression in expressions:
            self.assertNotIn('PAGE_OFFSET', expression)
            self.assertNotIn('PAGE_LIMIT', expression)
            self.assertNotIn('FRAME_INDEX', expression)

    def test_attachment_and_origin_rechecked_before_return(self):
        self.assertEqual(self.run_inspect(commands())['controls'][0]['label'], 'View document')
        for responses in (commands(changed=True), commands(navigated=True), commands(extra=True)):
            with self.subTest(responses=responses):
                self.assertEqual(self.run_inspect(responses), {'error':'frame_inspection_failed'})

    def test_wrapper_and_validation(self):
        with patch('baselane_mcp.server._inspect_browser_frame_controls', side_effect=lambda i,o,l: (_configured_target_id(),i,o,l)):
            self.assertEqual(inspect_browser_frame_controls(1,2,3,target_id='tab-123'), ('tab-123',1,2,3))
        for args in [(-1,0,1),(True,0,1),(0,-1,1),(0,0,101)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                inspect(*args)
