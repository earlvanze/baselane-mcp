import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import browser_point
from baselane_mcp.browser_click import receipt


class BrowserPointTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_click_and_stale_page(self):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
const webcrypto=require('crypto').webcrypto;
Object.defineProperty(global,'crypto',{value:{subtle:{digest:async (...args)=>{
 const result=await webcrypto.subtle.digest(...args);
 if(input.race) document.documentElement.outerHTML='<html>changed</html>';
 return result;
}}}});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.innerWidth=1000; global.innerHeight=500; global.devicePixelRatio=1; global.scrollX=0; global.scrollY=0;
global.getComputedStyle=()=>({visibility:'visible',display:'block'});
global.MouseEvent=class {constructor(type,options){this.type=type; Object.assign(this,options);}};
let clicked=null;
const el={tagName:'DIV',isContentEditable:!!input.editable,nodeType:1,parentElement:null,previousElementSibling:null,innerText:'',isConnected:true,
 getRootNode:()=>document,closest:s=>input.disabled && s.startsWith('[disabled]')?el:null,
 matches:()=>false,getAttribute:()=>null,getClientRects:()=>[1],querySelector:()=>input.editableChild?{}:null,
 getBoundingClientRect:()=>({x:10,y:20,width:50,height:40}),
 dispatchEvent:event=>{clicked={x:event.clientX,y:event.clientY,type:event.type};}};
const root={innerHTML:input.shadowChanged?'changed':'same',elementFromPoint:()=>el,querySelectorAll:()=>[]};
const host={tagName:'DIV',nodeType:1,parentElement:null,previousElementSibling:null,shadowRoot:root,
 getRootNode:()=>document,closest:()=>input.hostDisabled?host:null};
if(input.shadow) el.getRootNode=()=>root;
root.host=host;
global.document={elementFromPoint:()=>input.shadow?host:el,documentElement:{outerHTML:input.changed?'<html>changed</html>':'<html>same</html>'},querySelectorAll:s=>s==='*'&&input.shadow?[host]:[]};
(async()=>{const crypto=globalThis.crypto; process.stdout.write(JSON.stringify({result:await eval(input.script),clicked}));})();
'''
        def execute(args, **flags):
            script = browser_point._SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':script, **flags}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','x':0.25,'y':0.5})
        self.assertIsNone(preview['clicked'])
        self.assertEqual(preview['result']['control']['label'], '(unlabeled element)')
        args = {'mode':'apply','x':0.25,'y':0.5,'control':preview['result']['control'],
                'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args)['clicked'], {'x':250,'y':250,'type':'click'})
        for flags in ({'changed':True}, {'race':True}):
            self.assertEqual(execute(args, **flags), {'result':{'error':'page_changed'},'clicked':None})
        self.assertEqual(execute(args, disabled=True)['result'], {'error':'point_unavailable'})
        self.assertEqual(execute(args, editable=True)['result'], {'error':'point_unavailable'})
        self.assertEqual(execute(args, editableChild=True)['result'], {'error':'point_unavailable'})
        shadow = execute({'mode':'preview','x':0.25,'y':0.5}, shadow=True)['result']
        shadow_args = {'mode':'apply','x':0.25,'y':0.5,'control':shadow['control'],'snapshot':shadow['snapshot']}
        self.assertEqual(execute(shadow_args, shadow=True)['clicked']['type'], 'click')
        self.assertEqual(execute(shadow_args, shadow=True, shadowChanged=True)['result'], {'error':'page_changed'})
        self.assertEqual(execute(shadow_args, shadow=True, hostDisabled=True)['result'], {'error':'point_unavailable'})

    def test_receipt_and_validation(self):
        response = {'status':'ok','control':{'kind':'point:'+'a'*64,'label':'Icon','disabled':False},'snapshot':'b'*64}
        with patch.object(browser_point, '_browser_target', return_value=(9222, 'tab')), \
             patch.object(browser_point, '_run', return_value=response):
            prepared = browser_point.prepare(0.5, 0.25, 'Open details')
            for invalid in (True, -1, 1, float('nan'), 10**1000):
                with self.assertRaises(ValueError):
                    browser_point.prepare(invalid, 0.5, 'Open details')
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch.object(browser_point, '_browser_target', return_value=(9222, 'tab')), \
             patch.object(browser_point, '_run', return_value={'error':'browser_request_failed'}) as run:
            proposal, digest = prepared['proposal'], prepared['sha256']
            with self.assertRaises(ValueError):
                browser_point.apply(Path(directory), proposal, digest)
            self.assertEqual(browser_point.apply(Path(directory), proposal, digest, True)['error'], 'click_outcome_uncertain')
            self.assertEqual(receipt(Path(directory), digest)['receipt']['status'], 'applying')
            with self.assertRaises(ValueError):
                browser_point.apply(Path(directory), proposal, digest, True)
            self.assertEqual(run.call_count, 1)
