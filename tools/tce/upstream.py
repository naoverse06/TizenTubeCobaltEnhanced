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
            raise ValueError(f'{remote}/{branch} が更新されていません。fetch 設定を確認してください。')
        return tip

    if Path(git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo.resolve():
        raise ValueError('リポジトリのルートを指定してください。')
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
    print(f"  TCE のみ {result['ahead']}件、本家のみ {result['behind']}件、"
          f"本家側の変更 {len(result['incoming'])}ファイル、未コミット {len(result['local'])}ファイル")
    incoming = result['incoming']
    overlap = result['overlap']
    for path in sorted(overlap):
        source = '未コミット' if path in result['local'] else 'TCE'
        print(f'  同じファイルを変更（{source}） {path}')
    if not incoming:
        return
    if label == 'APK':
        if any(p == 'DEPS' or p.startswith(('build/', 'cobalt/build/', 'buildtools/'))
               or p.endswith(('.gn', '.gni')) for p in incoming):
            print('  ビルド定義または依存関係に変更あり。大規模な再ビルドに注意してください。')
        if any(p.startswith(('cobalt/android/', 'cobalt/shell/android/', 'starboard/android/',
                             'third_party/blink/renderer/')) for p in incoming):
            print('  JS 読み込み、CSP、Android 連携、アプリ ID と更新処理を確認してください。')
    elif any(p.startswith('mods/') or p == 'package.json' for p in incoming):
        print('  旧 APK との互換性、設定と翻訳、更新 API を確認してください。')
    for path in sorted(incoming - overlap)[:15]:
        print('  本家', path)
    if len(incoming - overlap) > 15:
        print('  その他の変更は git diff --stat origin/dev...upstream/main で確認できます。')


def check_working_copy(js):
    print('両方の手元のコードを検証します。本家の変更は取り込みません。', flush=True)
    npm = shutil.which('npm.cmd' if sys.platform == 'win32' else 'npm')
    if not npm:
        raise FileNotFoundError('npm')
    subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'tools/tce'],
                   cwd=ROOT, check=True)
    subprocess.run(['node', '--test', 'tools/tce/loader.test.mjs'], cwd=ROOT, check=True)
    subprocess.run([npm, 'test'], cwd=js / 'mods', check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true', help='比較前に対象のリモート追跡ブランチを更新します。')
    parser.add_argument('--check', action='store_true', help='手元の APK 側の軽量検査と JS のテストも行います。')
    parser.add_argument('--js', type=Path, default=ROOT.parent / 'TizenTube', help='JS リポジトリのルート')
    args = parser.parse_args()
    print('最新の参照を取得して比較します。' if args.fetch else '取得済みの参照で比較します。')
    failed = False
    for name, repo in [('APK', ROOT), ('JS', args.js)]:
        try:
            report(name, compare(repo, args.fetch))
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f'{name} の比較に失敗しました。{error}', file=sys.stderr)
            failed = True
    if args.check and not failed:
        try:
            check_working_copy(args.js)
        except (OSError, subprocess.CalledProcessError) as error:
            sys.exit(f'手元の検証に失敗しました。{error}')
    sys.exit(int(failed))
