import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_text import _FRAME_TEXT, inspect
from baselane_mcp.server import inspect_browser_frame_text
from baselane_mcp.browser_controls import _configured_target_id


class FrameTextTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_text_pagination_excludes_editable_content(self):
        harness = r'''
const fs=require('fs');global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',pathname:'/document'};
global.NodeFilter={SHOW_ELEMENT:1,SHOW_TEXT:4};global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
function node(value, excluded=false){return {nodeValue:value,parentElement:{getRootNode:()=>({}),closest:()=>excluded?{}:null,getClientRects:()=>[1]}}}
const nodes=[node('Lease viewer'),node('PRIVATE INPUT',true),node('😀 ready')];
global.document={body:{},createTreeWalker:()=>({nextNode:()=>nodes.shift()||null})};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression=_FRAME_TEXT.replace('PAGE_OFFSET','6').replace('PAGE_LIMIT','8')
        run=subprocess.run(['node','-e',harness],input=expression,text=True,encoding='utf-8',capture_output=True,check=True,timeout=10)
        self.assertNotIn('PRIVATE',run.stdout)
        self.assertEqual(json.loads(run.stdout),{'origin':'https://vendor.example','status':'ok','total':20,'offset':6,'text':'viewer 😀','truncated':False})

    def check_inspect(self, changed=False, navigated=False, malformed=False):
        value={'origin':'https://vendor.example','status':'ok','total':2,'offset':0,'text':'😀x','truncated':False}
        if malformed:value['text']='x'
        responses=[{'result':{'value':value}},{'result':{'value':'https://other.example' if navigated else 'https://vendor.example'}}]
        identities=[('frame',1),('frame',2 if changed else 1)]
        with patch('baselane_mcp.browser_frame_text._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_text.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_text._frame_identity',side_effect=identities), \
             patch('baselane_mcp.browser_frame_text._call',side_effect=responses):
            return inspect(0,0,2)

    def test_checks_origin_and_frame_and_validates_result(self):
        self.assertEqual(self.check_inspect()['text'],'😀x')
        for kwargs in ({'changed':True},{'navigated':True},{'malformed':True}):
            with self.subTest(kwargs=kwargs):self.assertEqual(self.check_inspect(**kwargs),{'error':'frame_inspection_failed'})

    def test_wrapper_and_arguments(self):
        with patch('baselane_mcp.server._inspect_browser_frame_text',side_effect=lambda i,o,l: (_configured_target_id(),i,o,l)):
            self.assertEqual(inspect_browser_frame_text(1,2,3,target_id='tab-123'),('tab-123',1,2,3))
        for args in [(-1,0,1),(True,0,1),(0,-1,1),(0,0,10001)]:
            with self.subTest(args=args),self.assertRaises(ValueError):inspect(*args)
