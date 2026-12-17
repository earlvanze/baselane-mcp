import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_validation import _SCRIPT, inspect
from test_statements import socket


class ValidationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_validation_without_field_values_or_side_effects(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com',pathname:'/rent'};
global.getComputedStyle = x => ({visibility:'visible',display:'block',opacity:x.opacity || '1'});
function field(tag, attrs, validity) {return {tagName:tag,type:'text',required:attrs.required || false,
 validity,willValidate:!!validity,labels:[{innerText:attrs.label}],value:'PRIVATE VALUE',disabled:false,
 getAttribute:k=>attrs[k] || null,hasAttribute:k=>k in attrs,
 getClientRects:()=>[1],closest:()=>null,matches:()=>false};}
const button=field('BUTTON',{label:'Save'},null);
const required=field('INPUT',{label:'Name',required:true},{valid:false,valueMissing:true});
const custom=field('DIV',{label:'Amount','aria-invalid':'true','aria-required':'true'},null);
const hidden=field('INPUT',{label:'Hidden'},{valid:true}); hidden.parentElement={opacity:'0'};
global.document = {querySelectorAll:()=>[button,required,custom,hidden]};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node','-e',harness], input=expression, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertNotIn('PRIVATE VALUE', result.stdout)
        self.assertEqual(value, {'status':'ok','total':2,'offset':0,'fields':[
            {'control_index':1,'label':'Name','required':True,'disabled':False,'will_validate':True,'native_valid':False,'aria_invalid':None,'reasons':['valueMissing']},
            {'control_index':2,'label':'Amount','required':True,'disabled':False,'will_validate':None,'native_valid':None,'aria_invalid':True,'reasons':[]}]})
        with patch('baselane_mcp.browser_validation._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_validation.connect', return_value=socket(value)):
            self.assertEqual(inspect()['fields'], value['fields'])
        value['unexpected'] = 'PRIVATE RESPONSE DATA'
        with patch('baselane_mcp.browser_validation._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_validation.connect', return_value=socket(value)):
            self.assertNotIn('unexpected', inspect())
        value['fields'][0]['reasons'] = ['unexpected']
        with patch('baselane_mcp.browser_validation._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_validation.connect', return_value=socket(value)):
            self.assertEqual(inspect(), {'error':'browser_request_failed'})

    def test_argument_limits(self):
        for offset, limit in [(-1,1),(True,1),(0,0),(0,101)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                inspect(offset, limit)
