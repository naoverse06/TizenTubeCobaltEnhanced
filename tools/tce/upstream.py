# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Compare both forks with reisxd, without checking out or merging any changes."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def git(repo, *args):
    return subprocess.check_output(
        ['git', '--no-optional-locks', '-C', repo, *args], encoding='utf-8',
        errors='replace').rstrip('\n')


def compare(repo, fetch=False):
    def changed(*revs):
        # Both sides of a rename matter when a local edit still uses the old path.
        paths = git(repo, 'diff', '--name-only', '-z', '--no-renames', *revs, '--')
        return set(paths.split('\0')) - {''}

    def revision(remote, branch):
        if fetch:
            git(repo, 'fetch', '--no-tags', '--no-recurse-submodules', remote, branch)
        tip = git(repo, 'rev-parse', '--verify', f'refs/remotes/{remote}/{branch}')
        if fetch and tip != git(repo, 'rev-parse', 'FETCH_HEAD'):
            raise ValueError(f'Failed to update {remote}/{branch}. Check the fetch configuration.')
        return tip

    if Path(git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo.resolve():
        raise ValueError('Specify the repository root.')
    dev = revision('origin', 'dev')
    upstream = revision('upstream', 'main')
    ahead, behind = git(repo, 'rev-list', '--left-right', '--count', dev + '...' + upstream).split()
    status = git(repo, 'status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all')
    local = {entry[3:] for entry in status.split('\0') if entry}
    incoming, overlap = set(), set()
    if int(behind):
        base = git(repo, 'merge-base', dev, upstream)
        incoming = changed(base, upstream)
        overlap = incoming & (changed(base, dev) | changed(dev + '...HEAD') | local)
    return dict(dev=dev, upstream=upstream, ahead=int(ahead), behind=int(behind),
                incoming=incoming, local=local, overlap=overlap)


def report(label, result):
    print(f"{label}  origin/dev {result['dev'][:12]}  upstream/main {result['upstream'][:12]}")
    print(f"  TCE is ahead by {result['ahead']} and behind by {result['behind']} commits. "
          f"{len(result['incoming'])} files changed upstream, {len(result['local'])} uncommitted locally.")
    incoming = result['incoming']
    overlap = result['overlap']
    for path in sorted(overlap):
        source = 'uncommitted' if path in result['local'] else 'TCE'
        print(f'  Also changed upstream ({source})  {path}')
    if not incoming:
        return
    if label == 'APK':
        if any(p == 'DEPS' or p.startswith(('build/', 'cobalt/build/', 'buildtools/'))
               or p.endswith(('.gn', '.gni')) for p in incoming):
            print('  Build files or dependencies changed. A large rebuild may be needed.')
        if any(p.startswith(('cobalt/android/', 'cobalt/shell/android/', 'starboard/android/',
                             'third_party/blink/renderer/')) for p in incoming):
            print('  Check JS loading, CSP, Android integration, the app ID and updates.')
    elif any(p.startswith('mods/') or p == 'package.json' for p in incoming):
        print('  Check compatibility with older APKs, settings, translations and the update API.')
    for path in sorted(incoming - overlap)[:15]:
        print('  Upstream', path)
    if len(incoming - overlap) > 15:
        print('  Run git diff --stat origin/dev...upstream/main to see all changes.')


def check_working_copy(js):
    print('Testing both local checkouts without merging upstream changes.', flush=True)
    npm = shutil.which('npm.cmd' if sys.platform == 'win32' else 'npm')
    if not npm:
        raise FileNotFoundError('npm')
    subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'tools/tce'],
                   cwd=ROOT, check=True)
    subprocess.run(['node', '--test', 'tools/tce/loader.test.mjs'], cwd=ROOT, check=True)
    subprocess.run([npm, 'test'], cwd=js / 'mods', check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true', help='Fetch remote refs before comparing.')
    parser.add_argument('--check', action='store_true', help='Run the local APK checks and JS tests.')
    parser.add_argument('--js', type=Path, default=ROOT.parent / 'TizenTube', help='JS repository root.')
    args = parser.parse_args()
    print('Fetching refs before comparison.' if args.fetch else 'Comparing previously fetched refs.')
    failed = False
    for name, repo in [('APK', ROOT), ('JS', args.js)]:
        try:
            report(name, compare(repo, args.fetch))
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f'Could not compare {name}. {error}', file=sys.stderr)
            failed = True
    if args.check and not failed:
        try:
            check_working_copy(args.js)
        except (OSError, subprocess.CalledProcessError) as error:
            sys.exit(f'Local checks failed. {error}')
    sys.exit(int(failed))
