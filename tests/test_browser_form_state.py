import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_form_state import _SCRIPT, inspect_browser_form_state
from test_statements import socket


class BrowserFormStateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_only_safe_form_states_are_returned(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com', pathname:'/leases'};
global.getComputedStyle = x => ({visibility: x.hidden ? 'hidden' : 'visible', display:'block', opacity:x.opacity || '1'});
function field(type, value, label, extra={}) {return {tagName:'INPUT', type, value, name:'', id:'',
 autocomplete:'', checked:true, labels:[{innerText:label}], disabled:false,
 getAttribute:() => null, getClientRects:() => [1], closest:() => null, ...extra};}
const button = {tagName:'BUTTON', getClientRects:() => [1], closest:() => null};
const transparentPanel = {opacity:'0'};
const obscured = field('number','55','Hidden panel', {parentElement:transparentPanel});
const nodes = [field('number','123.45','Amount'), obscured, field('checkbox','','Recurring'),
 field('text','PRIVATE FREE TEXT','Name'), field('password','PRIVATE PASSWORD','Password'),
 field('number','123456','Verification code'), field('number','987654','Bank account number'),
 field('number','987654','',{getAttribute:k => k === 'placeholder' ? 'Account number' : null}),
 field('number','123456','Code',{autocomplete:'one-time-code'}), field('number','9','Hidden',{hidden:true})];
global.document = {querySelectorAll:selector => selector === 'input, select' ? nodes : [button, ...nodes]};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout), {'status':'ok','total':2,'offset':0,'fields':[
            {'control_index':1,'type':'number','label':'Amount','disabled':False,'state':'123.45'},
            {'control_index':2,'type':'checkbox','label':'Recurring','disabled':False,'state':True}]})

    def test_response_validation_and_input_limits(self):
        value = {'status':'ok','total':1,'offset':0,'fields':[{'control_index':3,'type':'radio','label':'Choice','disabled':False,'state':True}]}
        with patch('baselane_mcp.browser_form_state._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_form_state.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_form_state()['fields'], value['fields'])
        value['fields'][0]['state'] = 'secret'
        with patch('baselane_mcp.browser_form_state._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_form_state.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_form_state()['error'], 'browser_request_failed')
        for offset, limit in [(-1,1),(True,1),(0,0),(0,101)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                inspect_browser_form_state(offset, limit)
