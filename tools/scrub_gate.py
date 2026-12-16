#!/usr/bin/env python3
"""Fail when tracked files contain operator-specific, personal or secret-shaped content.

Generic rules always run. Operator-specific terms (property names, entity names, account handles) come from a
denylist file kept OUTSIDE this repository (--denylist FILE or SCRUB_DENYLIST_FILE): a committed denylist would
itself disclose the names. Synthetic labels exempt ordinary generic identifiers, but not secret-shaped values.
An explicit `scrub: allow (<reason>)` exempts a line from generic rules, not the private denylist.
File names are scanned too. Matched values and sensitive file names are redacted.

Exit 0 clean, 1 findings, 2 usage/config error.
"""
import argparse, os, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERIC = {
    'uuid': r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',
    'ulid': r'\b01[0-9A-HJKMNP-TV-Z]{24}\b',
    'jwt': r'\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,}',
    'bearer': r'(?i)\bbearer\s+(?!<|\{|\$|token\b|\.\.\.)[\w.~+/-]{16,}',
    'cookie_value': r'(?i)\b(?:session|sid|csrf|token)=(?!<|\{|\$)[\w%.-]{16,}',
    'home_path': r'/home/(?!example\b|user\b|you\b)[A-Za-z][\w-]*/',
    'email': r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}',
    'long_id': r'(?<![\w.])\d{9,}(?![\w.])',
    'street_address': r'\b\d{2,5} (?:[A-Z][a-z]+ ){1,2}(?:St|Street|Ave|Avenue|Dr|Drive|Rd|Road|Blvd|Ln|Lane|Pl|Place|Cir|Circle)\b',
    'secret_shape': r'(?:ghp_|github_pat_|sk-|AKIA|xox[baprs]-)[A-Za-z0-9_-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY',
}
SYNTHETIC = re.compile(r'(?i)\b(example|sample|placeholder|fake|synthetic|demo|dummy)\b|example\.(?:com|org|test)|\.invalid\b|noreply')
ALLOW_MARK = re.compile(r'scrub: allow \(.+\)')
# Fixtures that must look like identifiers. Exempt from the generic rules only; the operator denylist always applies.
EXEMPT_PATHS = {'tests/test_scrub_gate.py', 'tests/test_har_scrub.py'}
SKIP_SUFFIX = {'.lock', '.png', '.jpg', '.jpeg', '.gif', '.pdf', '.ico', '.zip', '.gz'}
# Example labels do not make a credential safe to publish.
SECRET_RULES = {'jwt', 'bearer', 'cookie_value', 'secret_shape'}


def tracked_files(root):
    # tracked plus untracked-but-not-ignored: a file must be scrubbed before it is even staged
    out = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                         capture_output=True, check=True).stdout
    return [p for p in out.decode().split('\0') if p]


def load_denylist(path):
    terms = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            if len(line) < 3:
                raise ValueError('denylist contains a term too short to match safely')
            terms.append(re.compile(r'(?<![A-Za-z0-9])' + re.escape(line) + r'(?![A-Za-z0-9])', re.IGNORECASE))
    return terms


def scan_text(name, text, denylist=(), generic=True, honor_allow=True):
    findings = []
    rules = {k: re.compile(v) for k, v in GENERIC.items()} if generic else {}
    for term in denylist:
        if term.search(name):
            findings.append((name, 0, 'denylist', '<file name>'))
    for number, line in enumerate(text.splitlines(), 1):
        allowed = honor_allow and bool(ALLOW_MARK.search(line))
        for term in denylist:
            if term.search(line):
                findings.append((name, number, 'denylist', '<redacted>'))
        if allowed:
            continue
        for rule, regex in rules.items():
            if (rule in SECRET_RULES or not SYNTHETIC.search(line)) and regex.search(line):
                findings.append((name, number, rule, '<redacted>'))
    return findings


def scan_repo(root=ROOT, denylist=()):
    findings = []
    for rel in tracked_files(root):
        path = Path(root) / rel
        # Scan the path even when file contents are skipped, and never print a
        # path containing a match: the path itself may be private.
        path_findings = scan_text('', rel, denylist, honor_allow=False)
        display_name = '<redacted path>' if path_findings else rel
        findings.extend((display_name, 0, rule, '<redacted file name>')
                        for _, _, rule, _ in path_findings)
        if path.suffix.lower() in SKIP_SUFFIX or not path.is_file():
            continue
        if path.suffix in {'.pyc', '.pyo'} or '__pycache__' in path.parts:
            findings.append((display_name, 0, 'bytecode', 'compiled files embed source strings; do not commit them'))
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:  # binary: still check it against the operator denylist
            text = path.read_bytes().decode('latin-1')
            generic = False
        else:
            generic = rel not in EXEMPT_PATHS
        findings.extend((display_name, line, rule, match)
                        for _, line, rule, match in scan_text('', text, denylist, generic=generic))
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--root', default=str(ROOT))
    ap.add_argument('--denylist', default=os.environ.get('SCRUB_DENYLIST_FILE'))
    a = ap.parse_args(argv)
    try:
        deny = load_denylist(a.denylist) if a.denylist else []
    except (OSError, ValueError) as exc:
        print(f'scrub gate config error: {exc}', file=sys.stderr)
        return 2
    findings = scan_repo(a.root, deny)
    for name, number, rule, match in findings:
        print(f'{name}:{number}: [{rule}] {match}')
    print(f'scrub gate: {len(findings)} finding(s); denylist terms: {len(deny)}')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
