import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_form_state import _SCRIPT, inspect_browser_form_state
from test_statements import socket


class BrowserFormStateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_range_and_color_states(self):
        harness = r'''
global.location={origin:'https://app.baselane.com',pathname:'/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
const nodes=['range','color'].map((type,i)=>({tagName:'INPUT',type,value:i?'#abcdef':'60',name:'',id:'',autocomplete:'',labels:[],disabled:false,
 getAttribute:k=>k==='aria-label'?type:null,getClientRects:()=>[1],closest:()=>null}));
global.document={querySelectorAll:()=>nodes};
process.stdout.write(JSON.stringify(eval(require('fs').readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = json.loads(subprocess.run(['node','-e',harness], input=expression, text=True,
                                           capture_output=True, check=True, timeout=10).stdout)
        self.assertEqual([(row['type'],row['state']) for row in result['fields']],
                         [('range','60'),('color','#abcdef')])
        with patch('baselane_mcp.browser_form_state._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_form_state.connect', return_value=socket(result)):
            self.assertEqual(inspect_browser_form_state()['fields'], result['fields'])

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

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_accessible_state_and_control_indexes(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com',pathname:'/rent'};
global.getComputedStyle = x => ({visibility:'visible',display:'block',opacity:x.opacity || '1'});
function role(kind,state,extra={}) {return {tagName:'DIV',innerText:kind,disabled:false,name:'',id:'',autocomplete:'',
 getAttribute:k=>k==='role'?kind:k==='aria-selected'||k==='aria-checked'||k==='aria-expanded'?state:null,
 getClientRects:()=>[1],closest:()=>null,...extra};}
const nodes = [role('option','true'),role('tab','false'),role('menuitemcheckbox','mixed'),
 role('menuitemradio',null),role('tab','bad'),role('checkbox','mixed'),role('radio','true'),role('switch','false'),role('combobox','true'),role('combobox','false',{tagName:'INPUT',type:'text',value:'PRIVATE FREE TEXT'}),role('combobox','mixed',{innerText:'PRIVATE FREE TEXT'}),role('option','true',{parentElement:{opacity:'0'}}),role('menuitem','true')];
global.document = {querySelectorAll:()=>nodes};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node','-e',harness], input=expression, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        rows = json.loads(result.stdout)['fields']
        self.assertEqual([(x['control_index'],x['type'],x['state']) for x in rows], [
            (0,'aria:option',True),(1,'aria:tab',False),(2,'aria:menuitemcheckbox','mixed'),
            (3,'aria:menuitemradio',None),(4,'aria:tab',None),(5,'aria:checkbox','mixed'),
            (6,'aria:radio',True),(7,'aria:switch',False),(8,'aria:combobox',True),
            (9,'aria:combobox',False),(10,'aria:combobox',None)])
        self.assertNotIn('PRIVATE FREE TEXT', result.stdout)
        self.assertEqual(rows[0]['label'], 'option')
        with patch('baselane_mcp.browser_form_state._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_form_state.connect', return_value=socket({'status':'ok','total':len(rows),'offset':0,'fields':rows})):
            self.assertEqual(inspect_browser_form_state()['fields'], rows)
        rows[0]['state'] = 'mixed'
        with patch('baselane_mcp.browser_form_state._browser_target', return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_form_state.connect', return_value=socket({'status':'ok','total':len(rows),'offset':0,'fields':rows})):
            self.assertEqual(inspect_browser_form_state(), {'error':'browser_request_failed'})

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
