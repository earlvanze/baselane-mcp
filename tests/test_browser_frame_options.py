import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_options import _OPTIONS, inspect
from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.server import inspect_browser_frame_options


class FrameOptionsTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_select_pagination_and_disabled_group(self):
        harness = r'''
const fs=require('fs');global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
const opts=[{textContent:'One',value:'one',disabled:false,selected:true,closest:()=>null},
{textContent:'Two',value:'two',disabled:false,selected:false,closest:()=>({})}];
const el={tagName:'SELECT',options:opts,multiple:true,disabled:false,parentElement:null,getAttribute:k=>k==='aria-label'?'Choice':null,closest:()=>null,
getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};
global.document={querySelectorAll:()=>[el]};process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression=_OPTIONS.replace('CONTROL_INDEX','0').replace('OPTION_OFFSET','1').replace('OPTION_LIMIT','1')
        result=subprocess.run(['node','-e',harness],input=expression,text=True,capture_output=True,check=True,timeout=10)
        self.assertEqual(json.loads(result.stdout)['options'],[{'label':'Two','value':'two','disabled':True,'selected':False}])

    def test_identity_validation_and_wrapper(self):
        value={'origin':'https://vendor.example','status':'ok','label':'Choice','multiple':False,'total':1,'offset':0,
               'options':[{'label':'One','value':'one','disabled':False,'selected':True}]}
        def run(changed=False,navigated=False,malformed=False):
            v=dict(value)
            if malformed: v['total']=2
            with patch('baselane_mcp.browser_frame_options._browser_target',return_value=(9222,'tab')), \
                 patch('baselane_mcp.browser_frame_options.connect',side_effect=lambda *a,**k:nullcontext(object())), \
                 patch('baselane_mcp.browser_frame_options._frame_identity',side_effect=[('frame',1),('frame',2 if changed else 1)]), \
                 patch('baselane_mcp.browser_frame_options._call',side_effect=[{'result':{'value':v}},{'result':{'value':'https://other.example' if navigated else value['origin']}}]):
                return inspect(0,0)
        self.assertEqual(run()['options'],value['options'])
        for args in ({'changed':True},{'navigated':True},{'malformed':True}):
            self.assertEqual(run(**args),{'error':'frame_inspection_failed'})
        with patch('baselane_mcp.server._inspect_browser_frame_options',side_effect=lambda f,i,o,l:(_configured_target_id(),f,i,o,l)):
            self.assertEqual(inspect_browser_frame_options(1,2,3,4,target_id='tab-123'),('tab-123',1,2,3,4))
        for args in ((True,0),(0,0,-1),(0,0,0,101)):
            with self.assertRaises(ValueError):inspect(*args)
