import json
import shutil
import subprocess
import unittest

from baselane_mcp.browser_action_snapshot import SNAPSHOT_SCRIPT


@unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
class BrowserActionSnapshotTests(unittest.TestCase):
    def run_snapshot(self, changed=False):
        harness = r'''
const fs = require('fs');
global.crypto = require('crypto').webcrypto;
global.location = {origin:'https://app.baselane.com', pathname:'/leases', href:'https://app.baselane.com/leases?private=1'};
let reads = 0;
const field = {get value() { return CHANGE && ++reads > 1 ? 'changed' : 'private value'; }, checked:false};
global.document = {documentElement:{outerHTML:'<html>private markup</html>'}, querySelectorAll:() => [field]};
(async () => process.stdout.write(JSON.stringify(await eval(fs.readFileSync(0,'utf8')))))();
'''.replace('CHANGE', 'true' if changed else 'false')
        result = subprocess.run(['node', '-e', harness], input=SNAPSHOT_SCRIPT, text=True,
                                encoding='utf-8', capture_output=True, check=True, timeout=10)
        self.assertNotIn('private', result.stdout)
        return json.loads(result.stdout)

    def test_digest_does_not_expose_snapshot_contents(self):
        result = self.run_snapshot()
        self.assertEqual(result['status'], 'ok')
        self.assertRegex(result['sha256'], r'^[0-9a-f]{64}$')

    def test_changed_field_invalidates_snapshot(self):
        self.assertEqual(self.run_snapshot(changed=True), {'error': 'page_changed'})
