# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Build and verify both TCE APKs. Default: local rehearsal with a disposable key."""

import argparse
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

from build_both import (BUILD, SDK, TARGETS, certificate, inspect_apk,
                        output, project, sha256, wsl)
from plan_release import JS_REPO, REPO, local_plan
from release_history import (check_history, check_local_history, distribution_history,
                             matches_draft, record_verified_release, reserve_numbers,
                             signed_plan, version_key, write_plan)


SIGNER = SDK / 'lib/apksigner.jar'
RELEASE = BUILD / 'Release'
JS_REVISION = 'tools/tce/js-revision.txt'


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
        # The monitor records the JS revision on dev without changing the build PC's checkout.
        if key == 'apk' and change in ('A\t' + JS_REVISION, 'M\t' + JS_REVISION):
            entry = git(path, 'ls-tree', remote, '--', JS_REVISION)
            if entry.startswith('100644 blob ') and re.fullmatch(
                    '[0-9a-f]{40}', git(path, 'show', remote + ':' + JS_REVISION)):
                continue
        if key != 'js' or not re.fullmatch(
                r'M\tmods/translations/resources/(?!en\.json$)[A-Za-z0-9-]+\.json', change):
            raise ValueError(f'{key} のコードが依頼と異なります。確認したコードに手元をそろえてください。')


class StaleRequest(ValueError):
    """A previously checked build request has been superseded."""


def revisions(branch, distribution, *, pinned=None, pending_js=False):
    result = {}
    for key, path, repo in [('apk', project.apk, REPO), ('js', project.js, JS_REPO)]:
        rev = git(path, 'rev-parse', 'HEAD')
        if distribution:
            if git(path, 'status', '--porcelain', '--untracked-files=all'):
                raise ValueError(f'{key} に未コミットの変更があります。')
            ref = 'dev' if pending_js and key == 'js' else branch
            remote = output('gh', 'api', f'repos/{repo}/commits/{ref}', '--jq', '.sha')
            if pinned is not None:
                if remote != pinned[key] or not re.fullmatch('[0-9a-f]{40}', remote):
                    raise StaleRequest(f'{key} の {ref} が依頼後に変わりました。')
                check_build_inputs(key, path, rev, remote)
                rev = remote
            elif rev != remote:
                raise ValueError(f'{key} の HEAD が GitHub の {branch} と異なります。')
        result[key] = rev
    return result


def build_pair(version_name, version_code, *, translations=None):
    source = wsl('wslpath -w "$(cat "$HOME/windows-root")"')
    if not Path(source).samefile(project.apk):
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
                        cpu, '--candidate', version_name, str(version_code)], check=True, cwd=project.apk, env=env)
        source_tree = wsl('git -C "$HOME/cobalt/src" rev-parse --verify refs/cobalt-build/last')
        apk = project.apk / f'out/android-{cpu}_devel/apks/TceUnsigned.apk'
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
    record_verified_release(folder, plan, remote)


def prepare_plan(path, distribution=False, draft=False):
    saved = json.loads(path.read_text(encoding='utf-8'))
    if saved['mode'] != 'preview' or not saved['source']:
        raise ValueError('実際のコミットから作成した候補を指定してください。')
    current = local_plan(saved['branch'], saved['initial_version'], saved['first_code'])
    if current != saved:
        raise ValueError('コミットまたは採番結果が変わりました。候補を再作成してください。')
    return prepare(current['version'], current['code'], distribution, draft, candidate=current)


def build_verified_pair(version_name, version_code, branch, distribution, candidate, request):
    if distribution:
        check_local_history(project.history, version_name, version_code)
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
    # revisions() checked the local tree against the request before and after the build.
    # WSL must have built exactly that local tree, including its copy of the pin if present.
    if request and (source_tree != git(project.apk, 'rev-parse', 'HEAD^{tree}') or
                    js_sha256 != request.digest):
        raise ValueError('Actions で検査したコードと APK のソースまたは同梱 JS が異なります。')
    if sha256(project.js / 'mods/dist/tce-pages/v1/userScript.js') != js_sha256:
        raise ValueError('生成した JS と同梱した JS が異なります。')
    if set(apks_by_abi) != {abi for _, abi, _ in TARGETS}:
        raise ValueError('32・64ビット版の両方が必要です。')
    return apks_by_abi, source, source_tree, js_sha256


def sign_pair(directory, plan, apks_by_abi):
    version_name, version_code = plan['version'], plan['code']
    distribution = plan['mode'] == 'distribution'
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
            if check_package(target, abi, version_name, version_code) != plan['js_sha256']:
                raise ValueError('署名後の APK に同梱した JS が一致しません。')
            plan['assets'][target.name] = {'size': target.stat().st_size, 'sha256': sha256(target)}


def write_release_record(directory, plan, candidate):
    version_name, version_code, source = plan['version'], plan['code'], plan['source']
    notes = candidate['notes'] if candidate else (
        f"TCE {version_name} ({version_code})\n\n"
        f"[APK source](https://github.com/{REPO}/tree/{source['apk']}) · "
        f"[JS source](https://github.com/naoverse06/TizenTubeEnhanced/tree/{source['js']})\n")
    if plan['mode'] == 'test':
        notes = 'Local rehearsal only. Uncommitted changes may be included.\n\n' + notes
    (directory / 'notes.md').write_text(notes, encoding='utf-8')
    write_plan(directory, plan)


def prepare(version_name, version_code, distribution=False, draft=False, *, candidate=None,
            request=None, before_sign=None):
    preview = version_key(version_name)[-1] != math.inf
    if not 1 <= version_code <= 2147483647 or (draft and not distribution):
        raise ValueError('版コードまたは配布モードが不正です。')
    branch = 'dev' if preview else 'main'
    apks, source, tree, digest = build_verified_pair(
        version_name, version_code, branch, distribution, candidate, request)
    if request:
        if before_sign is None:
            raise ValueError('署名前に Actions の依頼を再確認してください。')
        before_sign(request)

    dest = project.history if distribution else project.apk / 'out/tce-test'
    dest.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f'{version_name}-{version_code}-', dir=dest))
    plan = dict(
        mode='distribution' if distribution else 'test',
        tag='v' + version_name, version=version_name, code=version_code,
        branch=branch, prerelease=preview, source=source, tree=tree,
        js_sha256=digest, assets={},
    )
    if request:
        plan['request'] = request.url
    sign_pair(directory, plan, apks)
    write_release_record(directory, plan, candidate)
    print('検証済みのローカル出力', directory.relative_to(project.apk), flush=True)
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
