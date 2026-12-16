#!/usr/bin/env python3
"""Screen historical text blobs reachable from a Git commit without printing their contents."""
import argparse
from collections import Counter
import subprocess
import sys

from scrub_gate import EXEMPT_PATHS, load_denylist, scan_text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default='.', help='Repository to inspect')
    parser.add_argument('--ref', default='HEAD', help='Commit or branch to inspect (default HEAD)')
    parser.add_argument('--denylist', help='Private operator-specific denylist outside the repository')
    args = parser.parse_args(argv)
    try:
        denylist = load_denylist(args.denylist) if args.denylist else []
        commit = subprocess.check_output(['git', '-C', args.root, 'rev-parse', '--verify',
                                          '--end-of-options', args.ref + '^{commit}'], stderr=subprocess.DEVNULL).strip()
        objects = subprocess.check_output(['git', '-C', args.root, 'rev-list', '--objects', commit.decode()])
        # rev-list reports only one path per object, so it misses other names
        # when identical content is renamed or shared. Inspect changed paths
        # across every commit, including each side of merge commits, separately.
        paths = subprocess.check_output(['git', '-C', args.root, 'log', '-m', '--root',
                                         '--full-history', '--no-renames', '--format=',
                                         '--name-only', '-z', commit.decode()])
        counts = Counter()
        locations = []
        path_locations = []
        for raw_path in sorted(set(paths.split(b'\0')) - {b''}):
            path = raw_path.decode('utf-8', errors='replace')
            for _, _, rule, _ in scan_text('', path, denylist, honor_allow=False):
                counts[rule] += 1
                path_locations.append(rule)
        scanned = skipped = 0
        with subprocess.Popen(['git', '-C', args.root, 'cat-file', '--batch'], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as process:
            for entry in objects.splitlines():
                parts = entry.split(b' ', 1)
                if len(parts) != 2:
                    continue
                oid, raw_name = parts
                process.stdin.write(oid + b'\n')
                process.stdin.flush()
                header = process.stdout.readline().split()
                if len(header) != 3:
                    raise ValueError('invalid Git object response')
                size = int(header[2])
                data = process.stdout.read(size)
                if len(data) != size or process.stdout.read(1) != b'\n':
                    raise ValueError('incomplete Git object response')
                if header[1] != b'blob':
                    continue
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    skipped += 1
                    continue
                if '\0' in text:
                    skipped += 1
                    continue
                name = raw_name.decode('utf-8', errors='replace')
                scanned += 1
                for _, line, rule, _ in scan_text('', text, denylist, generic=name not in EXEMPT_PATHS):
                    counts[rule] += 1
                    locations.append((oid.decode(), line, rule))
            process.stdin.close()
            if process.wait() != 0:
                raise ValueError('Git object reader failed')
        print(f'history scrub: {sum(counts.values())} finding(s); {scanned} text blob(s); '
              f'{skipped} non-text blob(s) skipped; denylist terms: {len(denylist)}')
        for rule, count in sorted(counts.items()):
            print(f'{rule}: {count}')
        for rule in path_locations:
            print(f'historical path: {rule} (redacted)')
        for oid, line, rule in locations:
            print(f'blob {oid} line {line}: {rule}')
        return 1 if counts else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print('history scrub failed: check repository, ref, and denylist', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
