import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_field import _FIELD, inspect
from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.server import inspect_browser_frame_field_value


class FrameFieldTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_reads_selected_field_and_rejects_sensitive_marker(self):
        harness = r'''
const fs=require('fs');const data=JSON.parse(fs.readFileSync(0,'utf8'));
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};global.innerWidth=500;global.innerHeight=400;
global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const el={tagName:'INPUT',type:'text',name:data.name,id:'',value:'example',readOnly:false,disabled:false,
 parentElement:null,labels:[],autocomplete:'',getAttribute:k=>k==='aria-label'?'Description':null,closest:()=>null,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={querySelectorAll:()=>[el],getElementById:()=>null};
process.stdout.write(JSON.stringify(eval(data.script)));
'''
        def run(name):
            p=subprocess.run(['node','-e',harness], input=json.dumps({'script':_FIELD.replace('CONTROL_INDEX','0'),'name':name}), text=True, capture_output=True, check=True, timeout=10)
            return json.loads(p.stdout)
        self.assertEqual(run('description')['value'], 'example')
        self.assertEqual(run('account_number'), {'error':'sensitive_field'})

    def test_identity_origin_validation_and_wrapper(self):
        value={'origin':'https://vendor.example','status':'ok','index':2,'type':'text','label':'Description',
               'value':'example','truncated':False,'disabled':False,'read_only':False}
        def run(changed=False, navigated=False):
            with patch('baselane_mcp.browser_frame_field._browser_target',return_value=(9222,'tab')), \
                 patch('baselane_mcp.browser_frame_field.connect',side_effect=lambda *a,**k:nullcontext(object())), \
                 patch('baselane_mcp.browser_frame_field._frame_identity',side_effect=[('frame',1),('frame',2 if changed else 1)]), \
                 patch('baselane_mcp.browser_frame_field._call',side_effect=[{'result':{'value':value}}, {'result':{'value':'https://other.example' if navigated else value['origin']}}]):
                return inspect(0,2)
        self.assertEqual(run()['value'],'example')
        self.assertEqual(run(changed=True),{'error':'frame_inspection_failed'})
        self.assertEqual(run(navigated=True),{'error':'frame_inspection_failed'})
        with patch('baselane_mcp.server._inspect_browser_frame_field',side_effect=lambda f,i: (_configured_target_id(),f,i)):
            self.assertEqual(inspect_browser_frame_field_value(1,2,target_id='tab-123'),('tab-123',1,2))
        for args in ((True,0),(0,-1)):
            with self.assertRaises(ValueError): inspect(*args)
