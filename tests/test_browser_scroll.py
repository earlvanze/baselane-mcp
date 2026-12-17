import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp import browser_scroll, server
from baselane_mcp.browser_controls import _configured_target_id
from test_statements import socket


class BrowserScrollTests(unittest.TestCase):
    def test_validation_and_target_selection(self):
        for args in [(0, 0, None, None), (True, 1, None, None), (2001, 0, None, None),
                     (0, 1, 0.5, None), (0, 1, 1, 0.5), (0, 1, float('nan'), 0.5),
                     (0, 1, 10**1000, 0.5)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                browser_scroll.scroll(*args)
        with patch.object(server, '_scroll_browser_viewport', side_effect=lambda *args: _configured_target_id()):
            self.assertEqual(server.scroll_browser_viewport(dy=100, target_id='tab-2'), 'tab-2')

    def test_socket_results_and_uncertain_outcome(self):
        ws = socket({'status':'requested', 'target':'panel'})
        with patch.object(browser_scroll, '_browser_target', return_value=(9222, 'tab')), \
             patch.object(browser_scroll, 'connect', return_value=ws):
            self.assertEqual(browser_scroll.scroll(dy=100, x=0.25, y=0.5)['target'], 'panel')
        expression = json.loads(ws.__enter__.return_value.send.call_args.args[0])['params']['expression']
        self.assertIn('"dx": 0, "dy": 100, "x": 0.25, "y": 0.5', expression)
        with patch.object(browser_scroll, '_browser_target', return_value=(9222, 'tab')), \
             patch.object(browser_scroll, 'connect', side_effect=RuntimeError()):
            self.assertEqual(browser_scroll.scroll(dy=100)['error'], 'scroll_unconfirmed')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_script_selects_panel_or_viewport_without_fallback(self):
        harness = r'''
const input=JSON.parse(require('fs').readFileSync(0,'utf8')); let moved=null;
global.location={origin:input.origin || 'https://app.baselane.com',pathname:input.pathname || '/rent'};
global.innerWidth=1000; global.innerHeight=500;
global.window={scrollBy:v=>{moved={target:'viewport',...v}}};
global.getComputedStyle=el=>({display:'block',visibility:'visible',overflowY:el.scrollable?'auto':'visible',overflowX:'visible'});
const panel={scrollable:input.panel,parentElement:null,scrollHeight:1000,clientHeight:100,scrollWidth:100,clientWidth:100,
 scrollBy:v=>{moved={target:'panel',...v}}};
const hit={parentElement:panel,scrollHeight:10,clientHeight:10,scrollWidth:10,clientWidth:10,
 closest:()=>input.frame?hit:null,getRootNode:()=>document};
global.document={elementFromPoint:()=>hit,body:input.body ? panel : {},documentElement:{}};
document.scrollingElement=input.root ? panel : document.documentElement;
process.stdout.write(JSON.stringify({result:eval(input.script),moved}));
'''
        def execute(args, **flags):
            script = browser_scroll._SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':script, **flags}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        viewport = {'dx':0, 'dy':500, 'x':None, 'y':None}
        panel = {'dx':0, 'dy':500, 'x':0.5, 'y':0.5}
        self.assertEqual(execute(viewport)['moved']['target'], 'viewport')
        self.assertEqual(execute(panel, panel=True)['moved']['target'], 'panel')
        self.assertEqual(execute(panel, panel=True, body=True)['moved']['target'], 'panel')
        self.assertEqual(execute(panel, panel=True, root=True)['result'], {'error':'scrollable_panel_not_found'})
        self.assertEqual(execute(panel)['result'], {'error':'scrollable_panel_not_found'})
        self.assertIsNone(execute(panel, frame=True, panel=True)['moved'])
        self.assertEqual(execute(viewport, origin='https://other.example')['result'], {'error':'wrong_page'})
        self.assertIsNone(execute(viewport, pathname='/login')['moved'])


class BrowserScrollMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_call_exposes_selection(self):
        with patch.object(server, '_scroll_browser_viewport', side_effect=lambda *args: {'target':_configured_target_id()}):
            _, result = await server.mcp.call_tool('scroll_browser_viewport', {'dy':100, 'target_id':'tab-2'})
        self.assertEqual(result, {'target':'tab-2'})
