# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Calculate TCE release candidates locally, without building or publishing."""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from build_both import TARGETS, project
from release_history import distribution_history, version_key


REPO = 'naoverse06/TizenTubeCobaltEnhanced'
JS_REPO = 'naoverse06/TizenTubeEnhanced'
INITIAL_VERSION = '1.1.0'


def next_release(channel, history, bumps, initial_version=INITIAL_VERSION, first_code=1):
    initial = version_key(initial_version)
    if channel not in ('main', 'dev') or initial[3] != math.inf:
        raise ValueError('Choose main or dev and specify the initial version as X.Y.Z.')
    if type(first_code) is not int or not 1 <= first_code <= 2147483647:
        raise ValueError('The initial version code is out of range.')
    priority = [None, 'patch', 'minor', 'major']
    bump = max(bumps, key=priority.index)
    if not bump:
        # Allow retrying an interrupted signing on the same channel without a new commit.
        if not history or not history[-1].get('reserved') or history[-1]['branch'] != channel:
            return None
        bump = 'patch'

    versions = sorted(version_key(entry['version']) for entry in history)
    stable = next((v for v in reversed(versions) if v[3] == math.inf), None)
    latest = versions[-1] if versions else None
    if stable:
        major, minor, patch = stable[:3]
        target = {'major': (major + 1, 0, 0), 'minor': (major, minor + 1, 0),
                  'patch': (major, minor, patch + 1)}[bump]
    else:
        target = latest[:3] if latest else initial[:3]

    # A fix following a feature preview must stay on the same release line.
    if latest and latest[3] != math.inf:
        target = max(target, latest[:3])
    version = '.'.join(map(str, target))
    if channel == 'dev':
        sequence = latest[3] + 1 if latest and latest[:3] == target else 1
        version += f'-dev.{sequence}'
    code = max((item['code'] for item in history), default=first_code - 1) + 1
    if not 1 <= code <= 2147483647 or (latest and version_key(version) <= latest):
        raise ValueError('A new release needs a higher version and a valid version code.')
    return version, code


def release_notes(version, code, source, changes):
    sections = [f'TizenTube Cobalt Enhanced {version} ({code})']
    for repo, title in [('apk', 'Android TV'), ('js', 'JavaScript')]:
        if changes[repo]['notes']:
            sections.append(f"## {title}\n\n{changes[repo]['notes']}")
    if source:
        sections.append(f"[APK source](https://github.com/{REPO}/tree/{source['apk']}) · "
                        f"[JS source](https://github.com/naoverse06/TizenTubeEnhanced/tree/{source['js']})")
    return '\n\n'.join(sections) + '\n'


def candidate(channel, history, source, changes, initial_version=INITIAL_VERSION, first_code=1):
    bumps = [changes[key]['bump'] for key in ('apk', 'js')]
    numbers = next_release(channel, history, bumps, initial_version, first_code)
    if not numbers:
        return None
    version, code = numbers
    return dict(mode='preview', branch=channel, prerelease=channel == 'dev', source=source,
                initial_version=initial_version, first_code=first_code,
                version=version, code=code, tag='v' + version,
                files=[f'TCE-{code}-{abi}.apk' for _, abi, _ in TARGETS],
                notes=release_notes(version, code, source, changes))


def local_output(*args):
    return subprocess.check_output(args, encoding='utf-8',
                                   env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'}).strip()


def changes_since(repo, since=None, message=None, *, until=None):
    command = ['node', project.js / '.github/tce/changelog.mjs', '--json']
    if repo == 'apk':
        command.extend(['--apk', project.apk])
    if since:
        command.extend(['--since', since])
    if until:
        command.extend(['--until', until])
    if message:
        command.extend(['--message', message])
    return json.loads(local_output(*command))


def local_plan(channel, initial_version=INITIAL_VERSION, first_code=1, *, pinned=None):
    history = distribution_history(project.history)
    eligible = [p for p in history if channel == 'dev' or p['branch'] == 'main']
    base = eligible[-1] if eligible else None
    published = next((p for p in reversed(eligible) if p.get('published')), None)
    paths = {'apk': project.apk, 'js': project.js}

    def heads():
        return {repo: local_output('git', '-C', path, 'rev-parse', 'HEAD')
                for repo, path in paths.items()}

    local = heads()
    source = pinned or local
    changes = {}
    for repo, path in paths.items():
        if history and history[-1] != base:
            # Do not promote a preview from an unrelated or unmerged branch.
            local_output('git', '-C', path, 'merge-base', '--is-ancestor',
                         history[-1]['source'][repo], source[repo])
        tip = {'until': source[repo]} if pinned else {}
        changes[repo] = changes_since(repo, base['source'][repo] if base else None, **tip)
        if base != published:
            # Keep the bump relative to reserved versions, including an unsent
            # signed build, but retain its changes in the next public notes.
            since = published['source'][repo] if published else None
            changes[repo]['notes'] = changes_since(repo, since, **tip)['notes']
    if local != heads():
        raise ValueError('The target commits changed while calculating the release.')
    return candidate(channel, history, source, changes, initial_version, first_code)


def show_plan(plan):
    if not plan:
        print('No commits require a new release. Uncommitted changes are excluded.')
        return
    print(plan['branch'], plan['tag'], 'versionCode', plan['code'])
    print(*plan['files'], sep='\n')
    print(plan['notes'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--channel', choices=('main', 'dev'), help='Use HEAD from both repositories.')
    mode.add_argument('--demo', action='store_true', help='Simulate a prerelease and a stable release.')
    parser.add_argument('--initial-version', default=INITIAL_VERSION)
    parser.add_argument('--first-code', type=int, default=1)
    parser.add_argument('--save', action='store_true', help='Save the candidate under out/tce-plans.')
    args = parser.parse_args()
    if args.demo:
        if args.save:
            parser.error('Demo plans cannot be saved for a build.')
        print('This simulation uses sample changes.')
        changes = {'js': changes_since('js', message='feat(tv): Add subtitle settings'),
                   'apk': changes_since('apk', message='fix(tv): Restore playback')}
        example = []
        for channel in ('dev', 'main'):
            plan = candidate(channel, example, None, changes, args.initial_version, args.first_code)
            show_plan(plan)
            example.append(plan)
        return
    print('Previewing local commits and release history. Nothing will be built or uploaded.')
    plan = local_plan(args.channel, args.initial_version, args.first_code)
    show_plan(plan)
    if args.save and plan:
        folder = project.apk / 'out/tce-plans'
        folder.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix=plan['tag'] + '-', dir=folder))
        (dest / 'notes.md').write_text(plan['notes'], encoding='utf-8')
        (dest / 'plan.json').write_text(json.dumps(plan, indent=2, ensure_ascii=False) + '\n',
                                        encoding='utf-8')
        print('Saved to', (dest / 'plan.json').relative_to(project.apk))


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError:
        sys.exit('Could not read the history. Check both repositories, dependencies and previous releases.')
    except (OSError, ValueError, TypeError, KeyError) as error:
        sys.exit(f'Release planning stopped. {error}')
