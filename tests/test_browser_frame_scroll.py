import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp import browser_frame_scroll, server
from baselane_mcp.browser_controls import _configured_target_id


class FrameScrollTests(unittest.TestCase):
    def test_validation_and_target(self):
        for args in [(True, 0, 1, None, None), (-1, 0, 1, None, None), (0, 0, 0, None, None),
                     (0, 0, 1, 0.5, None), (0, 2001, 1, None, None)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                browser_frame_scroll.scroll(*args)
        with patch.object(server, '_scroll_browser_frame', side_effect=lambda *a: _configured_target_id()):
            self.assertEqual(server.scroll_browser_frame(0, dy=1, target_id='tab-2'), 'tab-2')

    def test_identity_and_uncertain_outcomes(self):
        def run(changed=False, navigated=False, failing=False):
            value = {'origin':'https://vendor.example', 'status':'requested', 'target':'panel'}
            with patch.object(browser_frame_scroll, '_browser_target', return_value=(9222,'tab')), \
                 patch.object(browser_frame_scroll, 'connect', return_value=nullcontext(object())), \
                 patch.object(browser_frame_scroll, 'frame_connection', return_value=nullcontext(object())), \
                 patch.object(browser_frame_scroll, '_frame_identity', side_effect=[('frame',1), ('frame',2 if changed else 1)]), \
                 patch.object(browser_frame_scroll, '_call', side_effect=RuntimeError() if failing else [
                     {'result':{'value':value}}, {'result':{'value':'https://other.example' if navigated else value['origin']}}]):
                return browser_frame_scroll.scroll(0, dy=100)
        self.assertEqual(run()['target'], 'panel')
        for options in ({'changed':True}, {'navigated':True}, {'failing':True}):
            self.assertEqual(run(**options)['error'], 'scroll_unconfirmed')

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_frame_script_scrolls_third_party_origin_and_rejects_opaque(self):
        harness = r'''
const input=JSON.parse(require('fs').readFileSync(0,'utf8')); let moved=false;
global.self={get origin(){return global.location.origin}};global.location={origin:input.origin,pathname:'/'};global.window={scrollBy:()=>{moved=true}};
process.stdout.write(JSON.stringify({result:eval(input.script),moved}));
'''
        script = browser_frame_scroll._FRAME_SCRIPT.replace('ARGS', json.dumps({'dx':0,'dy':100,'x':None,'y':None}), 1)
        def run(origin):
            return json.loads(subprocess.run(['node','-e',harness], input=json.dumps({'origin':origin,'script':script}),
                                             text=True, capture_output=True, check=True, timeout=10).stdout)
        self.assertTrue(run('https://vendor.example')['moved'])
        self.assertFalse(run('null')['moved'])

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_frame_point_scroll_selects_panel_and_rejects_nested_frame(self):
        harness = r'''
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));let moved=null;
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};global.innerWidth=500;global.innerHeight=400;
global.window={scrollBy:()=>{moved='viewport'}};
global.getComputedStyle=el=>({display:'block',visibility:'visible',overflowY:el.panel?'auto':'visible',overflowX:'visible'});
const panel={panel:input.panel,parentElement:null,scrollHeight:1000,clientHeight:100,scrollWidth:100,clientWidth:100,scrollBy:()=>{moved='panel'}};
const hit={parentElement:panel,scrollHeight:10,clientHeight:10,scrollWidth:10,clientWidth:10,
 closest:()=>input.nested?hit:null,getRootNode:()=>document};
global.document={elementFromPoint:()=>hit,documentElement:{},scrollingElement:{}};
process.stdout.write(JSON.stringify({result:eval(input.script),moved}));
'''
        script = browser_frame_scroll._FRAME_SCRIPT.replace('ARGS', json.dumps({'dx':0,'dy':100,'x':0.5,'y':0.5}), 1)
        def run(**flags):
            return json.loads(subprocess.run(['node','-e',harness],input=json.dumps({'script':script,**flags}),
                                             text=True,capture_output=True,check=True,timeout=10).stdout)
        self.assertEqual(run(panel=True)['moved'],'panel')
        self.assertEqual(run(panel=False)['result']['error'],'scrollable_panel_not_found')
        self.assertIsNone(run(panel=True,nested=True)['moved'])
