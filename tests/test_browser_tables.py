import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_tables import _SCRIPT, inspect_browser_table
from test_statements import socket


class BrowserTableTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_cells_remain_separate_and_hidden_and_input_text_are_excluded(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com', pathname:'/cashflow'};
global.NodeFilter = {SHOW_TEXT:4};
global.getComputedStyle = e => ({display:'block', visibility:'visible', opacity:'1'});
function element(opts={}) {return {parentElement:null, getClientRects:()=>[1],
 closest:selector => selector.startsWith('[hidden]') && opts.hidden ? {} :
   selector.startsWith('script') && opts.editable ? {} : null, ...opts};}
const ancestor = selector => selector.startsWith('tr,') ? row : selector.startsWith('table,') ? table : null;
const visible = element({closest: ancestor});
const hidden = element({closest: selector => selector.startsWith('[hidden]') ? {} : ancestor(selector)});
const ariaHidden = element({closest: selector => selector.includes('aria-hidden') ? {} : ancestor(selector)});
const input = element({closest: selector => selector.startsWith('script') ? {} : ancestor(selector)});
const nested = element({closest: selector => selector.startsWith('tr,') ? {} : null});
function cell(nodes) {return element({nodes, closest: selector => selector.startsWith('tr,') ? row : null});}
const cells = [cell([{nodeValue:'Revenue',parentElement:visible},{nodeValue:'secret',parentElement:hidden},
                     {nodeValue:'nested row',parentElement:nested},{nodeValue:'heading',parentElement:ariaHidden}]),
 cell([{nodeValue:'123',parentElement:visible},{nodeValue:'input secret',parentElement:input}])];
const table = element({querySelectorAll:()=>[row]});
const row = element({closest: selector => selector.startsWith('table,') ? table : null, querySelectorAll:()=>cells});
const hiddenTable = element({closest: selector => selector.includes('aria-hidden') ? {} : null});
global.document = {querySelectorAll:()=>[table, hiddenTable], createTreeWalker:el=>{let i=0; return {nextNode:()=>el.nodes[i++] || null};}};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('TABLE_INDEX', '0').replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '20')
        for enabled, expected in ((False, 'Revenue'), (True, 'Revenue heading')):
            script = expression.replace('INCLUDE_ARIA_HIDDEN', str(enabled).lower())
            result = subprocess.run(['node', '-e', harness], input=script, text=True, capture_output=True, check=True, timeout=10)
            data = json.loads(result.stdout)
            self.assertEqual(data['total_tables'], 1)
            rows = data['rows']
            self.assertEqual([cell['text'] for cell in rows[0]['cells']], [expected, '123'])

    def test_response_validation_and_target(self):
        value = {'status': 'ok', 'total_tables': 1, 'table_index': 0, 'total_rows': 1, 'offset': 0,
                 'rows': [{'index': 0, 'cells': [{'text': 'one', 'truncated': False}], 'cells_truncated': False}]}
        with patch('baselane_mcp.browser_tables._browser_target', return_value=(9222, 'tab')), \
                patch('baselane_mcp.browser_tables.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_table()['rows'][0]['cells'][0]['text'], 'one')
        value['rows'][0]['cells'][0]['truncated'] = 'no'
        with patch('baselane_mcp.browser_tables._browser_target', return_value=(9222, 'tab')), \
                patch('baselane_mcp.browser_tables.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_table()['error'], 'browser_request_failed')

    def test_invalid_args_and_missing_table(self):
        for args in ((True, 0, 1), (-1, 0, 1), (0, -1, 1), (0, 0, 21)):
            with self.assertRaises(ValueError):
                inspect_browser_table(*args)
        with self.assertRaises(ValueError):
            inspect_browser_table(include_aria_hidden='true')
        with patch('baselane_mcp.browser_tables._browser_target', return_value=(9222, 'tab')), \
                patch('baselane_mcp.browser_tables.connect', return_value=socket({'error':'table_not_found', 'total_tables':0})):
            self.assertEqual(inspect_browser_table()['total_tables'], 0)
