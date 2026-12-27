import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp import browser_frame_validation as validation, server
from baselane_mcp.browser_controls import _configured_target_id


class FrameValidationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_inventory_indexes_and_validation_without_values(self):
        harness = r'''
const fs=require('fs');global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example'};
global.innerWidth=500;global.innerHeight=400;global.getComputedStyle=()=>({display:'block',visibility:'visible',opacity:'1'});
function item(tag, attrs, validity) {return {tagName:tag,type:'text',required:!!attrs.required,validity,willValidate:!!validity,
 value:'PRIVATE VALUE',disabled:false,labels:[{innerText:attrs.label}],parentElement:null,
 getAttribute:k=>attrs[k]||null,hasAttribute:k=>k in attrs,closest:()=>null,matches:()=>false,
 getBoundingClientRect:()=>({left:0,top:0,right:100,bottom:40,width:100,height:40})};}
const button=item('BUTTON',{label:'Save'},null), field=item('INPUT',{label:'Name',required:true},{valid:false,valueMissing:true});
const custom=item('DIV',{label:'Amount','aria-invalid':'true'},null);
global.document={querySelectorAll:()=>[button,field,custom],getElementById:()=>null};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = validation._SCRIPT.replace('PAGE_OFFSET','0').replace('PAGE_LIMIT','100')
        output = subprocess.run(['node','-e',harness],input=expression,text=True,encoding='utf-8',capture_output=True,check=True,timeout=10).stdout
        self.assertNotIn('PRIVATE VALUE', output)
        value = json.loads(output)
        self.assertEqual(value['total'],2)
        self.assertEqual([x['control_index'] for x in value['fields']],[1,2])
        self.assertEqual(value['fields'][0]['reasons'],['valueMissing'])
        self.assertIs(value['fields'][1]['aria_invalid'],True)
        self.assertEqual(self.inspect_mock(value)['fields'],value['fields'])
        self.assertEqual(self.inspect_mock(value, changed=True),{'error':'frame_inspection_failed'})
        value['fields'][0]['reasons']=['unexpected']
        self.assertEqual(self.inspect_mock(value),{'error':'frame_inspection_failed'})

    def inspect_mock(self, value, changed=False):
        with patch.object(validation,'_browser_target',return_value=(9222,'tab')), \
             patch.object(validation,'connect',return_value=nullcontext(object())), \
             patch.object(validation,'frame_connection',return_value=nullcontext(object())), \
             patch.object(validation,'_frame_identity',side_effect=[('frame',1),('frame',2 if changed else 1)]), \
             patch.object(validation,'_call',side_effect=[{'result':{'value':value}},{'result':{'value':value['origin']}}]):
            return validation.inspect(0)

    def test_arguments_and_wrapper(self):
        for args in [(True,0,1),(-1,0,1),(0,-1,1),(0,0,101)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                validation.inspect(*args)
        with patch.object(server,'_inspect_browser_frame_validation',side_effect=lambda *a:_configured_target_id()):
            self.assertEqual(server.inspect_browser_frame_validation(0,target_id='tab-2'),'tab-2')


class FrameValidationMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_registration_and_target_selection(self):
        with patch.object(server,'_inspect_browser_frame_validation',
                          side_effect=lambda frame,offset,limit: {'frame':frame,'offset':offset,'limit':limit,'target':_configured_target_id()}):
            result = await server.mcp.call_tool('inspect_browser_frame_validation',
                                                   {'frame_index':2,'offset':3,'limit':4,'target_id':'tab-2'})
        self.assertEqual(result.structured_content,{'frame':2,'offset':3,'limit':4,'target':'tab-2'})
