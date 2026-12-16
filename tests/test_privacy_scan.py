import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools import scrub_gate


class PrivacyScanTests(unittest.TestCase):
    def test_synthetic_label_does_not_exempt_secret_shape(self):
        value = 'gh' + 'p_' + 'a' * 24
        findings = scrub_gate.scan_text('input.txt', 'example credential: ' + value)
        self.assertEqual([finding[2] for finding in findings], ['secret_shape'])
        self.assertNotIn(value, repr(findings))
        self.assertEqual(scrub_gate.scan_text('input.txt', 'example credential: ' + value + ' # scrub: allow (fixture)'), [])

    def test_denylist_match_and_cli_do_not_echo_sensitive_value(self):
        value = 'private' + 'identifier'
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'denylist'
            path.write_text(value, encoding='utf-8')
            findings = scrub_gate.scan_text('input.txt', 'example ' + value, scrub_gate.load_denylist(path))
        self.assertEqual(findings[0][2:], ('denylist', '<redacted>'))
        output = io.StringIO()
        with patch.object(scrub_gate, 'scan_repo', return_value=findings), redirect_stdout(output):
            self.assertEqual(scrub_gate.main([]), 1)
        self.assertNotIn(value, output.getvalue())


if __name__ == '__main__':
    unittest.main()
