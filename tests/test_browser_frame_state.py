import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_state import _STATE, inspect
from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.server import inspect_browser_frame_control_state


class FrameStateTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_range_and_color_states(self):
        harness = r'''
const data=JSON.parse(require('fs').readFileSync(0,'utf8'));global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const el={tagName:'INPUT',type:data.type,value:data.value,name:'',id:'',labels:[],disabled:false,parentElement:null,
 getAttribute:k=>k==='aria-label'?'Setting':null,closest:()=>null,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={querySelectorAll:()=>[el],getElementById:()=>null};process.stdout.write(JSON.stringify(eval(data.script)));
'''
        for kind, state in [('range','60'),('color','#abcdef')]:
            data={'script':_STATE.replace('CONTROL_INDEX','0'),'type':kind,'value':state}
            result=json.loads(subprocess.run(['node','-e',harness],input=json.dumps(data),text=True,
                                             capture_output=True,check=True,timeout=10).stdout)
            self.assertEqual((result['type'],result['state']),(kind,state))
            with patch('baselane_mcp.browser_frame_state._browser_target',return_value=(9222,'tab')), \
                 patch('baselane_mcp.browser_frame_state.connect',side_effect=lambda *a,**k:nullcontext(object())), \
                 patch('baselane_mcp.browser_frame_state._frame_identity',return_value=('frame',1)), \
                 patch('baselane_mcp.browser_frame_state._call',side_effect=[{'result':{'value':result}}, {'result':{'value':result['origin']}}]):
                self.assertEqual(inspect(0,0)['state'],state)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_accessible_option_menu_and_combobox_states(self):
        harness = r'''
const fs=require('fs');const data=JSON.parse(fs.readFileSync(0,'utf8'));global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const el={tagName:'DIV',type:'',name:'',id:'',labels:[],disabled:false,parentElement:null,
 getAttribute:k=>k==='role'?data.role:k==='aria-label'?'Choice':k===data.attr?data.value:null,closest:()=>null,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={querySelectorAll:s=>s.includes('[role="'+data.role+'"]')?[el]:[],getElementById:()=>null};
process.stdout.write(JSON.stringify(eval(data.script)));
'''
        for role, attr, raw, expected in [('option','aria-selected','true',True),
                                          ('menuitemcheckbox','aria-checked','mixed','mixed'),
                                          ('menuitemradio','aria-checked','false',False),
                                          ('combobox','aria-expanded','true',True)]:
            with self.subTest(role=role):
                data={'script':_STATE.replace('CONTROL_INDEX','0'),'role':role,'attr':attr,'value':raw}
                result=json.loads(subprocess.run(['node','-e',harness],input=json.dumps(data),text=True,
                                                 capture_output=True,check=True,timeout=10).stdout)
                self.assertEqual((result['type'],result['state']),('aria:'+role,expected))
                with patch('baselane_mcp.browser_frame_state._browser_target',return_value=(9222,'tab')), \
                     patch('baselane_mcp.browser_frame_state.connect',side_effect=lambda *a,**k:nullcontext(object())), \
                     patch('baselane_mcp.browser_frame_state._frame_identity',return_value=('frame',1)), \
                     patch('baselane_mcp.browser_frame_state._call',side_effect=[{'result':{'value':result}}, {'result':{'value':result['origin']}}]):
                    self.assertEqual(inspect(0,0)['state'],expected)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_checkbox_state_and_sensitive_filter(self):
        harness = r'''
const fs=require('fs');const data=JSON.parse(fs.readFileSync(0,'utf8'));global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const el={tagName:'INPUT',type:'checkbox',name:data.name,id:'',checked:true,labels:[],disabled:false,parentElement:null,
 getAttribute:k=>k==='aria-label'?'Choice':null,closest:()=>null,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={querySelectorAll:()=>[el],getElementById:()=>null};process.stdout.write(JSON.stringify(eval(data.script)));
'''
        def run(name):
            p=subprocess.run(['node','-e',harness],input=json.dumps({'script':_STATE.replace('CONTROL_INDEX','0'),'name':name}),text=True,capture_output=True,check=True,timeout=10)
            return json.loads(p.stdout)
        self.assertIs(run('choice')['state'],True)
        self.assertEqual(run('verification_code'),{'error':'sensitive_field'})

    def test_identity_validation_and_wrapper(self):
        value={'origin':'https://vendor.example','status':'ok','index':2,'type':'checkbox','label':'Choice','disabled':False,'state':True}
        def run(changed=False,navigated=False,malformed=False):
            v=dict(value)
            if malformed: v['state']='yes'
            with patch('baselane_mcp.browser_frame_state._browser_target',return_value=(9222,'tab')), \
                 patch('baselane_mcp.browser_frame_state.connect',side_effect=lambda *a,**k:nullcontext(object())), \
                 patch('baselane_mcp.browser_frame_state._frame_identity',side_effect=[('frame',1),('frame',2 if changed else 1)]), \
                 patch('baselane_mcp.browser_frame_state._call',side_effect=[{'result':{'value':v}},{'result':{'value':'https://other.example' if navigated else value['origin']}}]):
                return inspect(0,2)
        self.assertIs(run()['state'],True)
        for args in ({'changed':True},{'navigated':True},{'malformed':True}):
            self.assertEqual(run(**args),{'error':'frame_inspection_failed'})
        with patch('baselane_mcp.server._inspect_browser_frame_state',side_effect=lambda f,i:(_configured_target_id(),f,i)):
            self.assertEqual(inspect_browser_frame_control_state(1,2,target_id='tab-123'),('tab-123',1,2))
        for args in ((True,0),(0,-1)):
            with self.assertRaises(ValueError):inspect(*args)
