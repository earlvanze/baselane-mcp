import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_frames import _SCRIPT, inspect
from baselane_mcp.browser_frame_controls import _FRAME
from baselane_mcp.server import inspect_browser_frames
from baselane_mcp.browser_controls import _configured_target_id
from test_statements import socket


class FrameTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_open_shadow_frame_inventory_and_selection_share_indices(self):
        harness = r'''
const fs=require('fs'); const scripts=JSON.parse(fs.readFileSync(0,'utf8'));
global.self={get origin(){return global.location.origin}};global.location={origin:'https://app.baselane.com',pathname:'/leases',href:'https://app.baselane.com/leases'};
global.innerWidth=500; global.innerHeight=400;
global.getComputedStyle=x=>({display:x.hidden?'none':'block',visibility:'visible',opacity:'1'});
const rect={left:0,top:0,right:100,bottom:100,width:100,height:100};
const element=(title,root)=>({tagName:'IFRAME',parentElement:null,closest:()=>false,
 getRootNode:()=>root,getAttribute:k=>k==='title'?title:null,getBoundingClientRect:()=>rect});
const host={parentElement:null,closest:()=>false,getRootNode:()=>document};
const hiddenHost={...host,hidden:true};
const root={host,querySelectorAll:s=>s==='iframe'?[shadow]:[]};
const hiddenRoot={host:hiddenHost,querySelectorAll:s=>s==='iframe'?[hidden]:[]};
host.shadowRoot=root; hiddenHost.shadowRoot=hiddenRoot;
const documentFrame=element('document',null), shadow=element('shadow',root), hidden=element('hidden',hiddenRoot);
global.document={querySelectorAll:s=>s==='*'?[host,hiddenHost]:s==='iframe'?[documentFrame]:[]};
documentFrame.getRootNode=()=>document;
const inventory=eval(scripts.inventory), selected=eval(scripts.select);
process.stdout.write(JSON.stringify({inventory, selected:selected===shadow}));
'''
        scripts = {'inventory': _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100'),
                   'select': _FRAME.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100').replace('FRAME_INDEX', '1')}
        result = subprocess.run(['node', '-e', harness], input=json.dumps(scripts), text=True,
                                encoding='utf-8', capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertEqual([frame['title'] for frame in value['inventory']['frames']], ['document', 'shadow'])
        self.assertTrue(value['selected'])

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_inventory_omits_urls_and_clips_to_viewport(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com',pathname:'/leases',href:'https://app.baselane.com/leases'};
global.innerWidth=500; global.innerHeight=400;
global.getComputedStyle = x => ({display:'block',visibility:'visible',opacity:x.hidden ? '0' : '1'});
function frame(src, rect, hidden=false) { return {hidden,parentElement:null,closest:()=>false,
 getAttribute:k=>k==='src'?src:k==='title'?'  Lease viewer  ':null,getBoundingClientRect:()=>rect}; }
global.document = {querySelectorAll:()=>[
 frame('https://vendor.example/path?secret=PRIVATE',{left:-10,top:10,right:100,bottom:200,width:110,height:190}),
 frame('/frame?secret=PRIVATE',{left:500,top:0,right:510,bottom:10,width:10,height:10}),
 frame('/frame',{left:0,top:0,right:10,bottom:10,width:10,height:10},true)]};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        self.assertNotIn('PRIVATE', result.stdout)
        value = json.loads(result.stdout)
        self.assertEqual(value, {'status':'ok','total':1,'offset':0,'frames':[
            {'title':'Lease viewer','source':'cross_origin','x':0,'y':10,'width':100,'height':190}]})
        with patch('baselane_mcp.browser_frames._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frames.connect', return_value=socket(value)):
            self.assertEqual(inspect()['frames'], value['frames'])
        value['frames'][0]['url'] = 'PRIVATE'
        with patch('baselane_mcp.browser_frames._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frames.connect', return_value=socket(value)):
            self.assertEqual(inspect(), {'error':'browser_request_failed'})

    def test_mcp_wrapper_selects_target_and_forwards_pagination(self):
        def fake_inspect(offset, limit):
            return {'target': _configured_target_id(), 'offset': offset, 'limit': limit}
        with patch('baselane_mcp.server._inspect_browser_frames', side_effect=fake_inspect):
            result = inspect_browser_frames(3, 7, target_id='tab-123')
        self.assertEqual(result, {'target': 'tab-123', 'offset': 3, 'limit': 7})
        self.assertIsNone(_configured_target_id())

    def test_argument_limits(self):
        for offset, limit in [(-1,1),(True,1),(0,0),(0,101)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                inspect(offset, limit)
