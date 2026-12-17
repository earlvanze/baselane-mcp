import json
import re
import shutil
import subprocess
import unittest

from baselane_mcp import browser_click, browser_controls, browser_field_value, browser_form_state, browser_options


class TableRowTests(unittest.TestCase):
    def test_control_indexes_share_the_same_selector(self):
        scripts = (browser_controls._SCRIPT, browser_click._SCRIPT, browser_field_value._SCRIPT,
                   browser_form_state._SCRIPT, browser_options._SCRIPT)
        selectors = [re.search(r"querySelectorAll\('([^']*button, a\[href\][^']*)'\)", script).group(1) for script in scripts]
        self.assertEqual(len(set(selectors)), 1)
        self.assertIn('tbody tr', selectors[0])
        self.assertIn('[role="row"]', selectors[0])

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_inventory_preview_click_and_stale_row(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/transactions',href:'https://app.baselane.com/transactions'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
const row={tagName:'TR',innerText:'Example transaction',isConnected:true,disabled:false,clicked:false,
 getAttribute:()=>null,getClientRects:()=>[1],closest:()=>null,matches:()=>false,click(){this.clicked=true}};
global.document={documentElement:{outerHTML:'<html>unchanged</html>'},querySelectorAll:s=>s.startsWith('button,')?[row]:[]};
(async()=>{let inventory=eval(input.inventory);let preview=await eval(input.preview);
 let args={mode:'apply',index:0,control:preview.control,snapshot:preview.snapshot};
 if(input.stale)document.documentElement.outerHTML='<html>changed</html>';
 let applied=await eval(input.click.replace('ARGS',JSON.stringify(args)));
 process.stdout.write(JSON.stringify({inventory,preview,applied,clicked:row.clicked}));})();
'''
        def execute(stale=False):
            value = {'inventory':browser_controls._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '200'),
                     'preview':browser_click._SCRIPT.replace('ARGS', json.dumps({'mode':'preview','index':0}), 1),
                     'click':browser_click._SCRIPT, 'stale':stale}
            completed = subprocess.run(['node','-e',harness], input=json.dumps(value), text=True,
                                       capture_output=True, check=True, timeout=10)
            return json.loads(completed.stdout)
        actual = execute()
        self.assertEqual(actual['inventory']['controls'], [{'kind':'tr','label':'Example transaction','disabled':False}])
        self.assertEqual(actual['preview']['control'], {'kind':'tr','label':'Example transaction','disabled':False})
        self.assertEqual(actual['applied'], {'status':'requested'})
        self.assertTrue(actual['clicked'])
        stale = execute(stale=True)
        self.assertEqual(stale['applied'], {'error':'page_changed'})
        self.assertFalse(stale['clicked'])
