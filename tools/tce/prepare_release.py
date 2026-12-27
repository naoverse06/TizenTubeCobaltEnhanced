# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Build and verify both TCE APKs. Default: local rehearsal with a disposable key."""

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import zipfile

from build_both import (BUILD, ROOT, SDK, TARGETS, certificate, inspect_apk,
                        output, sha256, wsl)
from plan_release import JS, JS_REPO, REPO, distribution_history, local_plan, version_key


SIGNER = SDK / 'lib/apksigner.jar'
RELEASE = BUILD / 'Release'


def check_history(releases, version_name, version_code):
    proposed_version = version_key(version_name)
    for item in releases:
        codes = []
        for asset in item['assets']:
            match = re.fullmatch(r'TCE-([1-9][0-9]*)-(?:armeabi-v7a|arm64-v8a)\.apk', asset['name'])
            if match:
                codes.append(int(match[1]))
        if codes and version_code <= max(codes):
            raise ValueError('既存の配布物または下書きより大きい版コードが必要です。')

        # The TV chooses the newest tag before checking for a matching APK.
        tag = item['tag_name']
        try:
            if not tag.startswith('v'):
                raise ValueError('TCE のタグには v が必要です。')
            published_version = version_key(tag[1:])
        except ValueError:
            if codes:
                raise
            continue
        if proposed_version <= published_version:
            raise ValueError('既存の配布物または下書きより新しい版が必要です。')


def git(path, *args):
    return output('git', '-C', path, *args)


def check_build_inputs(key, path, local, remote):
    # A merge can have a different ID but the exact same tree. Never check out
    # remote code on the signing PC, including changes to the workflow itself.
    if local == remote:
        return
    changes = git(path, 'diff', '--no-ext-diff', '--no-renames', '--ignore-submodules=none',
                  '--name-status', local, remote, '--')
    for change in changes.splitlines():
        if key != 'js' or not re.fullmatch(
                r'M\tmods/translations/resources/(?!en\.json$)[A-Za-z0-9-]+\.json', change):
            raise ValueError(f'{key} のコードが依頼と異なります。確認したコードに手元をそろえてください。')


class StaleRequest(ValueError):
    """A previously checked build request has been superseded."""


def revisions(branch, distribution, *, pinned=None):
    result = {}
    for key, path, repo in [('apk', ROOT, REPO), ('js', JS, JS_REPO)]:
        rev = git(path, 'rev-parse', 'HEAD')
        if distribution:
            if git(path, 'status', '--porcelain', '--untracked-files=all'):
                raise ValueError(f'{key} に未コミットの変更があります。')
            remote = output('gh', 'api', f'repos/{repo}/commits/{branch}', '--jq', '.sha')
            if pinned is not None:
                if remote != pinned[key] or not re.fullmatch('[0-9a-f]{40}', remote):
                    raise StaleRequest(f'{key} の {branch} が依頼後に変わりました。')
                check_build_inputs(key, path, rev, remote)
                rev = remote
            elif rev != remote:
                raise ValueError(f'{key} の HEAD が GitHub の {branch} と異なります。')
        result[key] = rev
    return result


def build_pair(version_name, version_code, *, translations=None):
    source = wsl('wslpath -w "$(cat "$HOME/windows-root")"')
    if not Path(source).samefile(ROOT):
        raise ValueError('この作業場所は WSL の同期元と異なります。')
    apks_by_abi = {}
    previous = None
    env = os.environ.copy()
    env.pop('TCE_TRANSLATIONS_REVISION', None)
    if translations:
        env['TCE_TRANSLATIONS_REVISION'] = translations
        # The Windows build enters WSL, which calls Windows Node for the JS.
        env['WSLENV'] = 'TCE_TRANSLATIONS_REVISION:' + env.get('WSLENV', '')
    for cpu, abi, _ in TARGETS:
        subprocess.run(['wsl.exe', '--distribution', 'CobaltBuild', '--user', 'builder',
                        '--cd', BUILD, '--exec', '/bin/bash', './build-cobalt.sh',
                        cpu, '--candidate', version_name, str(version_code)], check=True, cwd=ROOT, env=env)
        source_tree = wsl('git -C "$HOME/cobalt/src" rev-parse --verify refs/cobalt-build/last')
        apk = ROOT / f'out/android-{cpu}_devel/apks/TceUnsigned.apk'
        js_sha256 = check_package(apk, abi, version_name, version_code)
        if previous and previous != (source_tree, js_sha256):
            raise ValueError('ビルド中に APK または JS のソースが変わりました。')
        previous = source_tree, js_sha256
        apks_by_abi[abi] = apk
    return apks_by_abi, source_tree, js_sha256


def check_package(apk, abi, version_name, version_code):
    if not 0 < apk.stat().st_size <= 512 * 1024 * 1024:
        raise ValueError('APK のサイズが更新処理の範囲外です。')
    metadata, js_sha256 = inspect_apk(apk, abi, debug=False)
    xml = output(SDK / 'aapt2.exe', 'dump', 'xmltree', apk, '--file', 'AndroidManifest.xml')
    if metadata != (str(version_code), version_name) or any(
            key in xml for key in ('android:debuggable', 'E: profileable', 'EnablePerfettoSystemTracing')):
        raise ValueError('APK の版または開発者用設定を確認してください。')
    return js_sha256


def test_key(folder):
    key = folder / 'rehearsal.p12'
    password = secrets.token_hex(32)
    subprocess.run(['keytool', '-genkeypair', '-noprompt', '-alias', 'rehearsal',
                    '-storetype', 'PKCS12', '-keystore', key, '-storepass:env', 'TCE_TEST_PASS',
                    '-keyalg', 'RSA', '-keysize', '2048', '-validity', '3',
                    '-dname', 'CN=TCE Local Rehearsal'], check=True,
                   env={**os.environ, 'TCE_TEST_PASS': password})
    return key, password


def sign(apk, target, folder, test_credentials, *, distribution=False):
    if distribution and test_credentials is not None:
        raise ValueError('配布署名にはテスト鍵を指定できません。')
    if not distribution and not test_credentials:
        raise ValueError('テスト署名には一時鍵が必要です。')

    aligned = folder / 'aligned.apk'
    subprocess.run([SDK / 'zipalign.exe', '-P', '16', '-f', '4', apk, aligned], check=True)
    if distribution:
        subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                        Path(__file__).with_name('sign_distribution.ps1'),
                        '-Apk', aligned, '-Destination', target, '-UseDistributionKey'], check=True)
    else:
        store, password = test_credentials
        subprocess.run(['java', '-jar', SIGNER, 'sign', '--ks', store, '--ks-pass', 'stdin',
                        '--v4-signing-enabled', 'false', '--out', target, aligned],
                       input=(password + '\n').encode('ascii'), check=True)
    subprocess.run([SDK / 'zipalign.exe', '-c', '-P', '16', '4', target], check=True)
    signer, debug = certificate(target)
    if debug or (distribution and signer != pinned_certificate()):
        raise ValueError('署名が一致しません。')
    return signer


def pinned_certificate():
    return (RELEASE / 'certificate.sha256').read_text(encoding='ascii').strip().lower()


def check_local_history(version_name, version_code):
    history = distribution_history(ROOT / 'out/tce-distribution')
    if history:
        last = history[-1]
        if version_key(version_name) <= version_key(last['version']) or version_code <= last['code']:
            raise ValueError('この PC で確保済みの版と版コードより大きい値が必要です。')


def write_plan(directory, plan):
    # An interrupted final write must leave the reservation readable.
    temp = directory / 'plan.tmp'
    with temp.open('w', encoding='utf-8') as file:
        json.dump(plan, file, indent=2)
        file.write('\n')
        file.flush()
        os.fsync(file.fileno())
    temp.replace(directory / 'plan.json')


@contextmanager
def exclusive(path):
    # Closing the file releases the lock even if the process is interrupted.
    with path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def reserve_numbers(directory, plan):
    with exclusive(directory.parent / '.numbers.lock'):
        check_local_history(plan['version'], plan['code'])
        write_plan(directory, dict(plan, reserved=True))


def preflight_history(version_name, version_code):
    pages = json.loads(output('gh', 'api', '--paginate', '--slurp',
                              f'repos/{REPO}/releases?per_page=100'))
    check_history([r for page in pages for r in page], version_name, version_code)
    # A preview locks in its eventual stable version. Check both before signing either.
    stable = version_name.partition('-dev.')[0]
    refs = ['refs/tags/v' + version_name]
    if stable != version_name:
        refs.append('refs/tags/v' + stable)
    tags = output('git', 'ls-remote', '--refs', f'https://github.com/{REPO}.git', *refs)
    if tags:
        raise ValueError('先行版または正式版のタグがすでに存在します。' + tags.splitlines()[0].split()[-1])


def create_draft(plan, directory):
    if plan['mode'] != 'distribution' or plan['certificate'] != pinned_certificate():
        raise ValueError('テスト署名では下書きを作成できません。')
    pinned = plan['source'] if plan.get('request') else None
    if revisions(plan['branch'], True, pinned=pinned) != plan['source']:
        raise ValueError('配布対象のコミットが変わりました。')
    preflight_history(plan['version'], plan['code'])
    files = []
    for _, abi, _ in TARGETS:
        apk = directory / f"TCE-{plan['code']}-{abi}.apk"
        if (sha256(apk) != plan['assets'][apk.name]['sha256'] or
                certificate(apk) != (plan['certificate'], False)):
            raise ValueError('署名後に APK が変わりました。')
        files.append(apk)
    args = ['gh', 'release', 'create', plan['tag'], '--repo', REPO, '--draft',
            '--target', plan['source']['apk'], '--title', 'TCE ' + plan['version'],
            '--notes-file', directory / 'notes.md']
    if plan['prerelease']:
        args.append('--prerelease')
    subprocess.run([*args, *files], check=True)
    pages = json.loads(output('gh', 'api', '--paginate', '--slurp', f'repos/{REPO}/releases?per_page=100'))
    drafts = [item for page in pages for item in page if item['tag_name'] == plan['tag']]
    if len(drafts) != 1 or not matches_draft(drafts[0], plan):
        raise ValueError('GitHub の下書きを確認できません。公開せず添付情報を確認してください。')
    return drafts[0]


def matches_draft(draft, plan):
    return draft['draft'] is True and matches_release(draft, plan)


def matches_release(release, plan):
    assets = release['assets']
    return (release['tag_name'] == plan['tag'] and release['prerelease'] == plan['prerelease']
            and release['target_commitish'] == plan['source']['apk']
            and len(assets) == len(plan['assets']) == 2
            and all(a['state'] == 'uploaded' for a in assets)
            and {a['name']: (a['size'], a.get('digest')) for a in assets} ==
                {name: (a['size'], 'sha256:' + a['sha256']) for name, a in plan['assets'].items()})


def signed_plan(path):
    path = path.resolve(strict=True)
    root = (ROOT / 'out/tce-distribution').resolve()
    if path.name != 'plan.json' or path.parent.parent != root:
        raise ValueError('out/tce-distribution 内の署名済み plan.json を指定してください。')
    plan = json.loads(path.read_text(encoding='utf-8'))
    if plan.get('reserved'):
        raise ValueError('配布署名または検証が未完了です。新しい番号で準備し直してください。')
    preview = version_key(plan['version'])[3] != math.inf
    code = plan['code']
    if (plan['mode'] != 'distribution' or plan['prerelease'] is not preview or
            plan['branch'] != ('dev' if preview else 'main') or
            plan['tag'] != 'v' + plan['version'] or type(code) is not int or
            not 1 <= code <= 2147483647 or
            set(plan['assets']) != {f'TCE-{code}-{abi}.apk' for _, abi, _ in TARGETS}):
        raise ValueError('配布記録の版、ブランチ、添付名が一致しません。')
    return plan, path.parent


def reuse_signed(path):
    plan, folder = signed_plan(path)
    history = distribution_history(folder.parent)
    if not history or history[-1] != plan:
        raise ValueError('未公開の最新の配布記録を指定してください。')
    for _, abi, _ in TARGETS:
        apk = folder / f"TCE-{plan['code']}-{abi}.apk"
        if check_package(apk, abi, plan['version'], plan['code']) != plan['js_sha256']:
            raise ValueError('署名済み APK の同梱 JS が一致しません。')
    # The common draft path rechecks the signer, hashes, revisions and remote history.
    create_draft(plan, folder)


def record_publication(path):
    plan, folder = signed_plan(path)
    remote = json.loads(output('gh', 'api', f"repos/{REPO}/releases/tags/{plan['tag']}"))
    if (remote['draft'] is not False or not remote.get('published_at')
            or not matches_release(remote, plan)):
        raise ValueError('公開済みの Release と両 APK の一致を確認できません。')
    receipt = dict(plan_sha256=sha256(folder / 'plan.json'), published_at=remote['published_at'])
    (folder / 'published.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')


def prepare_plan(path, distribution=False, draft=False):
    saved = json.loads(path.read_text(encoding='utf-8'))
    if saved['mode'] != 'preview' or not saved['source']:
        raise ValueError('実際のコミットから作成した候補を指定してください。')
    current = local_plan(saved['branch'], saved['initial_version'], saved['first_code'])
    if current != saved:
        raise ValueError('コミットまたは採番結果が変わりました。候補を再作成してください。')
    return prepare(current['version'], current['code'], distribution, draft, candidate=current)


def prepare(version_name, version_code, distribution=False, draft=False, *, candidate=None,
            request=None, before_sign=None):
    preview = version_key(version_name)[-1] != math.inf
    if not 1 <= version_code <= 2147483647 or (draft and not distribution):
        raise ValueError('版コードまたは配布モードが不正です。')
    branch = 'dev' if preview else 'main'
    mode = 'distribution' if distribution else 'test'
    if distribution:
        check_local_history(version_name, version_code)
    pinned = None
    if request:
        if not distribution or not candidate or branch != request.branch:
            raise ValueError('Actions の依頼には対象ブランチの配布候補が必要です。')
        pinned = request.source
    source = revisions(branch, distribution, pinned=pinned)
    if candidate and source != candidate['source']:
        raise ValueError('候補とビルド対象のコミットが異なります。')
    if distribution:
        preflight_history(version_name, version_code)
    apks_by_abi, source_tree, js_sha256 = build_pair(
        version_name, version_code, translations=source['js'] if pinned else None)
    if revisions(branch, distribution, pinned=pinned) != source:
        raise ValueError('ビルド中に対象のコミットが変わりました。')
    if request and (source_tree != git(ROOT, 'rev-parse', source['apk'] + '^{tree}') or
                    js_sha256 != request.digest):
        raise ValueError('Actions で検査したコードと APK のソースまたは同梱 JS が異なります。')
    if sha256(JS / 'mods/dist/tce-pages/v1/userScript.js') != js_sha256:
        raise ValueError('生成した JS と同梱した JS が異なります。')
    if set(apks_by_abi) != {abi for _, abi, _ in TARGETS}:
        raise ValueError('32・64ビット版の両方が必要です。')
    if request:
        if before_sign is None:
            raise ValueError('署名前に Actions の依頼を再確認してください。')
        before_sign(request)
    dest = ROOT / 'out' / ('tce-' + mode)
    dest.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f'{version_name}-{version_code}-', dir=dest))
    assets = {}
    plan = dict(
        mode=mode, tag='v' + version_name, version=version_name, code=version_code,
        branch=branch, prerelease=preview, source=source, tree=source_tree,
        js_sha256=js_sha256, assets=assets,
    )
    if request:
        plan['request'] = request.url
    with tempfile.TemporaryDirectory(prefix='tce-sign-') as temp:
        folder = Path(temp)
        if distribution:
            reserve_numbers(directory, plan)
        test_credentials = None if distribution else test_key(folder)
        for abi, apk in apks_by_abi.items():
            target = directory / f'TCE-{version_code}-{abi}.apk'
            signer = sign(apk, target, folder, test_credentials, distribution=distribution)
            if plan.setdefault('certificate', signer) != signer:
                raise ValueError('32・64ビット版で署名者が異なります。')
            if check_package(target, abi, version_name, version_code) != js_sha256:
                raise ValueError('署名後の APK に同梱した JS が一致しません。')
            assets[target.name] = {'size': target.stat().st_size, 'sha256': sha256(target)}
    notes = candidate['notes'] if candidate else (
        f"TCE {version_name} ({version_code})\n\n"
        f"[APK source](https://github.com/{REPO}/tree/{source['apk']}) · "
        f"[JS source](https://github.com/naoverse06/TizenTubeEnhanced/tree/{source['js']})\n")
    if not distribution:
        notes = 'Local rehearsal only. Uncommitted changes may be included.\n\n' + notes
    (directory / 'notes.md').write_text(notes, encoding='utf-8')
    write_plan(directory, plan)
    print('検証済みのローカル出力', directory.relative_to(ROOT), flush=True)
    if draft:
        create_draft(plan, directory)
    return directory


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--version')
    mode.add_argument('--plan', type=Path, help='保存した候補を検証して両 CPU のビルドを開始します。')
    mode.add_argument('--reuse', type=Path, help='署名済み plan.json を使って下書きを作成します。')
    mode.add_argument('--record-published', type=Path, help='GitHub の公開結果を照合し、PC に記録します。')
    parser.add_argument('--code', type=int)
    parser.add_argument('--distribution', action='store_true', help='既存の配布鍵を使用します。')
    parser.add_argument('--create-draft', action='store_true', help='GitHub に配布署名済みの下書きを作成します。')
    args = parser.parse_args()
    if (args.version is None) != (args.code is None):
        parser.error('--version と --code は両方指定してください。')
    if args.reuse and not (args.distribution and args.create_draft):
        parser.error('--reuse には --distribution と --create-draft が必要です。')
    if args.record_published and (args.distribution or args.create_draft):
        parser.error('--record-published は単独で使ってください。')
    try:
        if args.record_published:
            record_publication(args.record_published)
        elif args.reuse:
            reuse_signed(args.reuse)
        elif args.plan:
            prepare_plan(args.plan, distribution=args.distribution, draft=args.create_draft)
        else:
            prepare(args.version, args.code, distribution=args.distribution, draft=args.create_draft)
    except subprocess.CalledProcessError as error:
        print('処理を停止しました。終了コード', error.returncode, file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f'処理を停止しました。{error}')
