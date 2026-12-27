# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Calculate TCE release candidates locally, without building or publishing."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from build_both import ROOT, TARGETS, sha256


JS = ROOT.parent / 'TizenTube'
REPO = 'naoverse06/TizenTubeCobaltEnhanced'
JS_REPO = 'naoverse06/TizenTubeEnhanced'
INITIAL_VERSION = '1.1.0'


def version_key(version):
    m = re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-dev\.([1-9]\d*))?',
                     version, re.ASCII)
    if not m or len(version) > 64 or any(int(v) >= 2**53 for v in m.groups() if v):
        raise ValueError('版を X.Y.Z または X.Y.Z-dev.N で指定してください。')
    return tuple(int(v) if v else math.inf for v in m.groups())


def distribution_history(folder):
    # Include interrupted signing attempts as well as completed pairs.
    history = []
    for path in folder.glob('*/plan.json'):
        item = json.loads(path.read_text(encoding='utf-8'))
        branch = 'main' if version_key(item['version'])[3] == math.inf else 'dev'
        if (item['mode'] != 'distribution' or item['branch'] != branch or
                type(item['code']) is not int or not 1 <= item['code'] <= 2147483647 or
                not all(re.fullmatch('[0-9a-f]{40}', item['source'][repo]) for repo in ('apk', 'js'))):
            raise ValueError(f'配布履歴を確認してください。{path.parent.name}/plan.json')
        # Only a separately verified publication advances the release notes.
        item.pop('published', None)
        marker = path.with_name('published.json')
        if marker.exists():
            receipt = json.loads(marker.read_text(encoding='utf-8'))
            if item.get('reserved') or receipt['plan_sha256'] != sha256(path) or not receipt['published_at']:
                raise ValueError('公開記録と配布履歴が一致しません。')
            item['published'] = True
        history.append(item)
    history.sort(key=lambda item: version_key(item['version']))
    for old, new in zip(history, history[1:]):
        if old['code'] >= new['code'] or old['version'] == new['version']:
            raise ValueError('配布履歴内の版または版コードが重複・逆転しています。')
    return history


def next_release(channel, history, bumps, initial_version=INITIAL_VERSION, first_code=1):
    initial = version_key(initial_version)
    if channel not in ('main', 'dev') or initial[3] != math.inf:
        raise ValueError('対象は main または dev、初版は X.Y.Z を指定してください。')
    if type(first_code) is not int or not 1 <= first_code <= 2147483647:
        raise ValueError('初回の版コードが範囲外です。')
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
        raise ValueError('既存の配布物より新しい版と有効な版コードが必要です。')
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
    command = ['node', JS / '.github/tce/changelog.mjs', '--json']
    if repo == 'apk':
        command.extend(['--apk', ROOT])
    if since:
        command.extend(['--since', since])
    if until:
        command.extend(['--until', until])
    if message:
        command.extend(['--message', message])
    return json.loads(local_output(*command))


def local_plan(channel, initial_version=INITIAL_VERSION, first_code=1, *, pinned=None):
    history = distribution_history(ROOT / 'out/tce-distribution')
    eligible = [p for p in history if channel == 'dev' or p['branch'] == 'main']
    base = eligible[-1] if eligible else None
    published = next((p for p in reversed(eligible) if p.get('published')), None)
    paths = {'apk': ROOT, 'js': JS}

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
        raise ValueError('計算中に対象のコミットが変わりました。')
    return candidate(channel, history, source, changes, initial_version, first_code)


def show_plan(plan):
    if not plan:
        print('新しい版の対象になるコミットはありません。未コミットの変更は計算に含めません。')
        return
    print(plan['branch'], plan['tag'], 'versionCode', plan['code'])
    print(*plan['files'], sep='\n')
    print(plan['notes'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--channel', choices=('main', 'dev'), help='両リポジトリの現在の HEAD を対象に計算')
    mode.add_argument('--demo', action='store_true', help='サンプルで先行版から正式版まで試算')
    parser.add_argument('--initial-version', default=INITIAL_VERSION)
    parser.add_argument('--first-code', type=int, default=1)
    parser.add_argument('--save', action='store_true', help='候補を out/tce-plans に保存')
    args = parser.parse_args()
    if args.demo:
        if args.save:
            parser.error('サンプルはビルド用に保存できません。')
        print('シミュレーション専用の架空の変更です。')
        changes = {'js': changes_since('js', message='feat(tv): Add subtitle settings'),
                   'apk': changes_since('apk', message='fix(tv): Restore playback')}
        example = []
        for channel in ('dev', 'main'):
            plan = candidate(channel, example, None, changes, args.initial_version, args.first_code)
            show_plan(plan)
            example.append(plan)
        return
    print('PC上のコミットと配布用の記録から試算します。ビルドや送信は行いません。')
    plan = local_plan(args.channel, args.initial_version, args.first_code)
    show_plan(plan)
    if args.save and plan:
        folder = ROOT / 'out/tce-plans'
        folder.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix=plan['tag'] + '-', dir=folder))
        (dest / 'notes.md').write_text(plan['notes'], encoding='utf-8')
        (dest / 'plan.json').write_text(json.dumps(plan, indent=2, ensure_ascii=False) + '\n',
                                        encoding='utf-8')
        print('保存先', (dest / 'plan.json').relative_to(ROOT))


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError:
        sys.exit('履歴を取得できません。両方のコミット、依存関係、配布版との前後関係を確認してください。')
    except (OSError, ValueError, TypeError, KeyError) as error:
        sys.exit(f'計算を停止しました。{error}')
