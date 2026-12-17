import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_field_value import _SCRIPT, inspect_browser_field_value
from test_statements import socket


class FieldValueTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_visible_field_selection_and_sensitive_filter(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com', pathname:'/leases'};
global.getComputedStyle = x => ({visibility:'visible',display:'block',opacity:x.opacity || '1'});
function field(type,value,label,extra={}) {return {tagName:'INPUT',type,value,name:'',id:'',autocomplete:'',labels:[{innerText:label}],getAttribute:()=>null,getClientRects:()=>[1],closest:()=>null,...extra};}
const nodes = [field('text','ordinary','Name'),field('text','secret','Account number'),field('text','hidden','Name',{parentElement:{opacity:'0'}}),field('password','secret','Password'),field('checkbox','','Choice')];
global.document = {querySelectorAll:()=>nodes};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        def run(index):
            return json.loads(subprocess.run(['node','-e',harness],input=_SCRIPT.replace('CONTROL_INDEX',str(index)),text=True,capture_output=True,check=True,timeout=10).stdout)
        self.assertEqual(run(0)['value'], 'ordinary')
        self.assertEqual(run(1), {'error':'sensitive_field'})
        self.assertEqual(run(2), {'error':'not_text_field'})
        self.assertEqual(run(3), {'error':'control_not_found'})

    def test_response_validation_and_input(self):
        value = {'status':'ok','index':2,'type':'text','label':'Name','value':'hello','truncated':False,'disabled':False,'read_only':False}
        with patch('baselane_mcp.browser_field_value._browser_target', return_value=(9222,'tab')), patch('baselane_mcp.browser_field_value.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_field_value(2)['value'], 'hello')
        value['index'] = 1
        with patch('baselane_mcp.browser_field_value._browser_target', return_value=(9222,'tab')), patch('baselane_mcp.browser_field_value.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_field_value(2), {'error':'browser_request_failed'})
        for index in (-1, True, 1_000_000_001):
            with self.assertRaises(ValueError):
                inspect_browser_field_value(index)
