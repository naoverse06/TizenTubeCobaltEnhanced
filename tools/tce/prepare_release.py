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
            raise ValueError(f'Local {key} sources differ. Check out the requested commit.')


class StaleRequest(ValueError):
    """A previously checked build request has been superseded."""


def revisions(branch, distribution, *, pinned=None, pending_js=False):
    result = {}
    for key, path, repo in [('apk', project.apk, REPO), ('js', project.js, JS_REPO)]:
        rev = git(path, 'rev-parse', 'HEAD')
        if distribution:
            if git(path, 'status', '--porcelain', '--untracked-files=all'):
                raise ValueError(f'The {key} repository has uncommitted changes.')
            ref = 'dev' if pending_js and key == 'js' else branch
            remote = output('gh', 'api', f'repos/{repo}/commits/{ref}', '--jq', '.sha')
            if pinned is not None:
                if remote != pinned[key] or not re.fullmatch('[0-9a-f]{40}', remote):
                    raise StaleRequest(f'The {key} branch {ref} changed after the request.')
                check_build_inputs(key, path, rev, remote)
                rev = remote
            elif rev != remote:
                raise ValueError(f'Local HEAD for {key} does not match {branch} on GitHub.')
        result[key] = rev
    return result


def build_pair(version_name, version_code, *, translations=None):
    source = wsl('wslpath -w "$(cat "$HOME/windows-root")"')
    if not Path(source).samefile(project.apk):
        raise ValueError('This checkout does not match the WSL sync source.')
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
            raise ValueError('The APK or JavaScript source changed during the build.')
        previous = source_tree, js_sha256
        apks_by_abi[abi] = apk
    return apks_by_abi, source_tree, js_sha256


def check_package(apk, abi, version_name, version_code):
    if not 0 < apk.stat().st_size <= 512 * 1024 * 1024:
        raise ValueError('The APK must be nonempty and no larger than 512 MiB.')
    metadata, js_sha256 = inspect_apk(apk, abi, debug=False)
    xml = output(SDK / 'aapt2.exe', 'dump', 'xmltree', apk, '--file', 'AndroidManifest.xml')
    if metadata != (str(version_code), version_name) or any(
            key in xml for key in ('android:debuggable', 'E: profileable', 'EnablePerfettoSystemTracing')):
        raise ValueError('Check the APK version and developer settings.')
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
        raise ValueError('A release build cannot use a test key.')
    if not distribution and not test_credentials:
        raise ValueError('Test signing requires a temporary key.')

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
        raise ValueError('The APK has an unexpected signing certificate.')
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
        raise ValueError('Release tag already exists at ' + tags.splitlines()[0].split()[-1])


def create_draft(plan, directory):
    if plan['mode'] != 'distribution' or plan['certificate'] != pinned_certificate():
        raise ValueError('A draft requires the release signing key.')
    pinned = plan['source'] if plan.get('request') else None
    if revisions(plan['branch'], True, pinned=pinned) != plan['source']:
        raise ValueError('The release commits changed.')
    preflight_history(plan['version'], plan['code'])
    files = []
    for _, abi, _ in TARGETS:
        apk = directory / f"TCE-{plan['code']}-{abi}.apk"
        if (sha256(apk) != plan['assets'][apk.name]['sha256'] or
                certificate(apk) != (plan['certificate'], False)):
            raise ValueError('The APK changed after signing.')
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
        raise ValueError('Could not verify the GitHub draft. Check its assets before publishing.')
    return drafts[0]


def reuse_signed(path):
    plan, folder = signed_plan(path)
    history = distribution_history(folder.parent)
    if not history or history[-1] != plan:
        raise ValueError('Select the latest unpublished release record.')
    for _, abi, _ in TARGETS:
        apk = folder / f"TCE-{plan['code']}-{abi}.apk"
        if check_package(apk, abi, plan['version'], plan['code']) != plan['js_sha256']:
            raise ValueError('The JavaScript in the signed APK does not match the release record.')
    # The common draft path rechecks the signer, hashes, revisions and remote history.
    create_draft(plan, folder)


def record_publication(path):
    plan, folder = signed_plan(path)
    remote = json.loads(output('gh', 'api', f"repos/{REPO}/releases/tags/{plan['tag']}"))
    record_verified_release(folder, plan, remote)


def prepare_plan(path, distribution=False, draft=False):
    saved = json.loads(path.read_text(encoding='utf-8'))
    if saved['mode'] != 'preview' or not saved['source']:
        raise ValueError('Select a candidate generated from actual commits.')
    current = local_plan(saved['branch'], saved['initial_version'], saved['first_code'])
    if current != saved:
        raise ValueError('The commits or version numbers changed. Regenerate the candidate.')
    return prepare(current['version'], current['code'], distribution, draft, candidate=current)


def build_verified_pair(version_name, version_code, branch, distribution, candidate, request):
    if distribution:
        check_local_history(project.history, version_name, version_code)
    pinned = None
    if request:
        if not distribution or not candidate or branch != request.branch:
            raise ValueError('An Actions request needs a release candidate for the target branch.')
        pinned = request.source
    source = revisions(branch, distribution, pinned=pinned)
    if candidate and source != candidate['source']:
        raise ValueError('The build commits do not match the candidate.')
    if distribution:
        preflight_history(version_name, version_code)
    apks_by_abi, source_tree, js_sha256 = build_pair(
        version_name, version_code, translations=source['js'] if pinned else None)
    if revisions(branch, distribution, pinned=pinned) != source:
        raise ValueError('The target commits changed during the build.')
    # revisions() checked the local tree against the request before and after the build.
    # WSL must have built exactly that local tree, including its copy of the pin if present.
    if request and (source_tree != git(project.apk, 'rev-parse', 'HEAD^{tree}') or
                    js_sha256 != request.digest):
        raise ValueError('The APK source or bundled JavaScript differs from what GitHub Actions tested.')
    if sha256(project.js / 'mods/dist/tce-pages/v1/userScript.js') != js_sha256:
        raise ValueError('The bundled JavaScript differs from the generated file.')
    if set(apks_by_abi) != {abi for _, abi, _ in TARGETS}:
        raise ValueError('Both 32-bit and 64-bit APKs are required.')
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
                raise ValueError('The 32-bit and 64-bit APKs have different signers.')
            if check_package(target, abi, version_name, version_code) != plan['js_sha256']:
                raise ValueError('The JavaScript in the signed APK does not match the release plan.')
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
        raise ValueError('Invalid version code or release mode.')
    branch = 'dev' if preview else 'main'
    apks, source, tree, digest = build_verified_pair(
        version_name, version_code, branch, distribution, candidate, request)
    if request:
        if before_sign is None:
            raise ValueError('Recheck the Actions request before signing.')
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
    print('Verified local output in', directory.relative_to(project.apk), flush=True)
    if draft:
        create_draft(plan, directory)
    return directory


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--version')
    mode.add_argument('--plan', type=Path, help='Verify a saved candidate and build both APKs.')
    mode.add_argument('--reuse', type=Path, help='Create a draft from a signed plan.json.')
    mode.add_argument('--record-published', type=Path, help='Verify and record the GitHub release locally.')
    parser.add_argument('--code', type=int)
    parser.add_argument('--distribution', action='store_true', help='Use the existing release key.')
    parser.add_argument('--create-draft', action='store_true', help='Draft a GitHub release with signed APKs.')
    args = parser.parse_args()
    if (args.version is None) != (args.code is None):
        parser.error('Specify both --version and --code.')
    if args.reuse and not (args.distribution and args.create_draft):
        parser.error('--reuse requires --distribution and --create-draft.')
    if args.record_published and (args.distribution or args.create_draft):
        parser.error('Use --record-published on its own.')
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
        print('Release preparation stopped with exit code', error.returncode, file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f'Release preparation stopped. {error}')
