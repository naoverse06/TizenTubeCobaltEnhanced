# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Pick up TCE Release requests without registering this PC as a public runner."""

import argparse
import base64
import ctypes
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import subprocess
import sys
import time
import zipfile

from build_both import output, project
from plan_release import JS_REPO, REPO, local_plan, show_plan
import prepare_release as release
from release_history import (distribution_history, exclusive, matches_draft,
                             matches_release, signed_plan)


OWNER = REPO.split('/')[0]
REPOS = {'apk': REPO, 'js': JS_REPO}


@dataclass(frozen=True)
class Request:
    repo: str
    run_id: int
    attempt: int
    branch: str
    source: dict
    digest: str

    @property
    def url(self):
        return f'https://github.com/{self.repo}/actions/runs/{self.run_id}/attempts/{self.attempt}'


def api(repo, path):
    return json.loads(output('gh', 'api', f'repos/{repo}/{path}'))


def eligible(repo, run):
    branch = run['head_branch']
    return (repo == REPO and run['repository']['full_name'] == repo
            and (run.get('head_repository') or {}).get('full_name') == repo
            and run['path'] == '.github/workflows/release.yml'
            and (run.get('actor') or {}).get('login') == OWNER
            and (run.get('triggering_actor') or {}).get('login') == OWNER
            and run['status'] == 'completed' and run['conclusion'] == 'success'
            and ((branch == 'dev' and run['event'] == 'workflow_dispatch')
                 or (branch == 'main' and run['event'] == 'push')))


def request_from_run(repo, run):
    if not eligible(repo, run):
        return None
    run_id, attempt = run['id'], run['run_attempt']
    # A re-run can still list artifacts from previous attempts. Do not download
    # archives, accept commands or reuse another attempt's successful checks.
    items = api(repo, f'actions/runs/{run_id}/artifacts?per_page=100')
    prefix = f'tce-v1-{attempt}-'
    names = [a['name'] for a in items['artifacts']
             if not a['expired'] and a['name'].startswith(prefix)]
    if items['total_count'] != len(items['artifacts']) or len(names) > 1:
        raise ValueError('この実行のビルド依頼を一つに特定できません。')
    if not names:
        return None
    match = re.fullmatch(prefix + r'([a-f0-9]{40})-([a-f0-9]{40})-([a-f0-9]{64})', names[0])
    if not match:
        raise ValueError('ビルド依頼の形式が一致しません。')
    apk, js, digest = match.groups()
    if run['head_sha'] != apk:
        raise ValueError('依頼と実行元のコミットが一致しません。')
    return Request(repo, run_id, attempt, run['head_branch'], dict(apk=apk, js=js), digest)


def require_enabled():
    # The APK workflow cannot read repository variables from the JS repository.
    for repo in REPOS.values():
        if api(repo, 'actions/variables/TCE_RELEASE_ENABLED')['value'] != 'true':
            raise release.StaleRequest(f'{repo} の配布が無効です。')


def sync_js_revision(*, active=lambda: True):
    """Give JS-only changes an APK dev commit for the existing draft PR workflow."""
    # Older dev branches do not carry this file. Never create it on their behalf.
    directory, filename = release.JS_REVISION.rsplit('/', 1)
    files = api(REPO, f'contents/{directory}?ref=dev')
    marker = next((entry for entry in files if entry['name'] == filename), None)
    if not marker or marker['type'] != 'file':
        return
    old = base64.b64decode(api(REPO, 'git/blobs/' + marker['sha'])['content'])
    sha = api(JS_REPO, 'commits/dev')['sha']
    if not re.fullmatch(rb'[0-9a-f]{40}\n?', old) or not re.fullmatch('[0-9a-f]{40}', sha):
        raise ValueError('JS のコミット ID が不正です。')
    if old.strip() == sha.encode('ascii') or api(REPO, 'actions/variables/TCE_DRAFT_PRS')['value'] != 'true':
        return
    try:
        require_enabled()
    except release.StaleRequest:
        return
    # Updating APK dev while a manual preview is testing would invalidate its source.
    runs = api(REPO, 'actions/workflows/release.yml/runs?per_page=20')['workflow_runs']
    if any(run['status'] != 'completed' for run in runs) or not active():
        return
    # Contents checks the old blob and preserves any intervening APK work.
    content = base64.b64encode((sha + '\n').encode('ascii')).decode('ascii')
    output('gh', 'api', '--method', 'PUT', f'repos/{REPO}/contents/{release.JS_REVISION}',
           '-f', 'branch=dev', '-f', 'sha=' + marker['sha'], '-f', 'content=' + content,
           '-f', 'message=chore(release): Pin JavaScript ' + sha)
    print('APK の dev に JS のコミットを記録しました。', sha, flush=True)


def last_stable(history):
    return next((item['source'] for item in reversed(history)
                 if item['branch'] == 'main' and item.get('published')), {})


def check_merges(repo, sha, previous):
    # A docs-only merge can appear between two public releases. Check each
    # first parent back to the last stable release, or the tip on first use.
    while sha != previous:
        parents = api(repo, f'commits/{sha}')['parents']
        if len(parents) != 2 or not any(
                pr['merged_at'] and pr['merge_commit_sha'] == sha
                and pr['base']['ref'] == 'main' and pr['base']['repo']['full_name'] == repo
                and pr['head']['ref'] == 'dev' and pr['head']['repo']['full_name'] == repo
                and pr['head']['sha'] == parents[1]['sha']
                for pr in api(repo, f'commits/{sha}/pulls')):
            raise ValueError(f'{repo} の正式版には dev から main へのマージ PR が必要です。')
        if previous is None:
            return
        sha = parents[0]['sha']


def confirm_request(request, *, pending_js=False):
    run = api(request.repo, f'actions/runs/{request.run_id}')
    if request_from_run(request.repo, run) != request:
        raise release.StaleRequest('依頼の取り消しまたは再実行を検出しました。')
    if request.branch == 'main':
        previous = last_stable(distribution_history(project.history))
        apk = request.source['apk']
        if api(REPO, f'compare/{apk}...dev')['ahead_by'] != 0:
            raise release.StaleRequest('マージ後に APK の dev が更新されました。')
        check_merges(REPO, apk, previous.get('apk'))
        if api(JS_REPO, 'commits/dev')['sha'] != request.source['js']:
            raise release.StaleRequest('検査後に JS の dev が更新されました。')
    if pending_js:
        release.revisions('main', True, pinned=request.source, pending_js=True)
    else:
        release.revisions(request.branch, True, pinned=request.source)
    require_enabled()


def fetch_inputs(request):
    for key, path in [('apk', project.apk), ('js', project.js)]:
        repo, sha = REPOS[key], request.source[key]
        branch = request.branch if key == 'apk' else 'dev'
        if api(repo, f'commits/{branch}')['sha'] != sha:
            raise release.StaleRequest('依頼後にブランチが更新されました。')
        # Obtain the history and translation blobs only. Keep HEAD, index,
        # tracking branches and all working files untouched.
        if release.git(path, 'rev-parse', 'HEAD') != sha:
            release.git(path, 'fetch', '--no-tags', '--no-recurse-submodules',
                        '--no-write-fetch-head', f'https://github.com/{repo}.git', sha)
    if request.branch == 'main':
        pinned = release.git(project.apk, 'show', request.source['apk'] + ':' + release.JS_REVISION)
        if pinned != request.source['js']:
            raise release.StaleRequest('APK の PR に記録された JS と検査した JS が異なります。')


def fast_forward(repo, branch, sha):
    ref = json.loads(output('gh', 'api', '--method', 'PATCH', f'repos/{repo}/git/refs/heads/{branch}',
                            '-f', 'sha=' + sha, '-F', 'force=false'))
    if ref['object']['sha'] != sha:
        raise ValueError(f'{repo} の {branch} の更新結果が一致しません。')


def promote_js(request):
    """Move main only to the exact JS revision tested with this APK merge."""
    sha = request.source['js']
    current = api(JS_REPO, 'commits/main')['sha']
    if current == sha:
        return
    if api(JS_REPO, f'compare/{current}...{sha}')['status'] != 'ahead':
        raise release.StaleRequest('JS の main を履歴を保ったまま更新できません。')
    confirm_request(request, pending_js=True)
    fast_forward(JS_REPO, 'main', sha)
    print('検査済みの JS を main に反映しました。', sha, flush=True)


def sync_dev(source):
    """Advance dev to the verified main commits without overwriting new work."""
    require_enabled()
    updates = []
    for key, repo in REPOS.items():
        if api(repo, 'commits/main')['sha'] != source[key]:
            raise ValueError(f'{repo} の main が進んでいます。公開済みの版への同期を中止しました。')
    for key, repo in REPOS.items():
        sha = source[key]
        status = api(repo, f'compare/{sha}...dev')['status']
        if status in ('identical', 'ahead'):
            continue
        if status != 'behind':
            raise ValueError(f'{repo} の dev に別の変更があります。手元で履歴を確認してください。')
        updates.append((repo, sha))
    for repo, sha in updates:
        fast_forward(repo, 'dev', sha)
        print('検査済みの main に dev を同期しました。', repo, flush=True)


def deploy_pages(plan, folder):
    """Publish the tested stable script once, after recording the APK release."""
    if plan['branch'] != 'main' or plan['prerelease'] is not False:
        raise ValueError('先行版の JS は Pages に配信できません。')
    revision = plan['source']['js']
    if api(JS_REPO, 'commits/main')['sha'] != revision:
        raise ValueError('JS の main が更新されています。古い版の自動配信を中止しました。')
    require_enabled()
    response = json.loads(output(
        'gh', 'api', '--method', 'POST', '-H', 'X-GitHub-Api-Version: 2026-03-10',
        f'repos/{JS_REPO}/actions/workflows/tce-pages.yml/dispatches',
        '-f', 'ref=main', '-f', 'inputs[revision]=' + revision,
        '-f', 'inputs[publish_sha256]=' + plan['js_sha256'],
        '-f', 'inputs[stable_tag]=' + plan['tag']))
    run_id = response['workflow_run_id']
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('Pages の実行 ID を確認できません。')
    print(f'Pages の配信確認中 https://github.com/{JS_REPO}/actions/runs/{run_id}', flush=True)
    endpoint = f'actions/runs/{run_id}'
    for _ in range(80):
        run = api(JS_REPO, endpoint)
        if (run['head_sha'] != revision or run['head_branch'] != 'main'
                or run['event'] != 'workflow_dispatch' or run['path'] != '.github/workflows/tce-pages.yml'):
            raise ValueError('Pages の実行対象が依頼と一致しません。')
        if run['status'] == 'completed':
            if run['conclusion'] != 'success':
                raise ValueError('Pages の配信または検証に失敗しました。')
            # A run can succeed with a skipped deployment. Require the endpoint check.
            jobs = api(JS_REPO, endpoint + '/jobs')['jobs']
            if not any(j['name'] == 'verify' and j['conclusion'] == 'success' for j in jobs):
                raise ValueError('Pages 配信後の検証が実行されていません。')
            receipt = dict(run_id=run_id, tag=plan['tag'], revision=revision, sha256=plan['js_sha256'])
            (folder / 'pages.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
            print('JS の配信を確認しました。', revision, flush=True)
            return
        time.sleep(30)
    raise ValueError('Pages の確認が時間内に終わりませんでした。実行結果を確認してください。')


def checked_draft(request, plan, folder):
    if (plan.get('request') != request.url or plan['branch'] != request.branch
            or plan['source'] != request.source or plan['js_sha256'] != request.digest):
        raise ValueError('署名記録と依頼が一致しません。')
    confirm_request(request)
    draft = release.create_draft(plan, folder)
    confirm_request(request)
    endpoint = f"releases/{draft['id']}"
    checked = api(REPO, endpoint)
    notes = (folder / 'notes.md').read_text(encoding='utf-8')
    if (not matches_draft(checked, plan)
            or checked['body'].replace('\r\n', '\n').strip() != notes.strip()):
        raise ValueError('下書きが変わりました。公開前に確認してください。')
    return endpoint


def publish_draft(endpoint, plan, path):
    published = json.loads(output('gh', 'api', '--method', 'PATCH', f'repos/{REPO}/{endpoint}',
                                  '-F', 'draft=false', '-f', 'make_latest=' +
                                  ('false' if plan['prerelease'] else 'true')))
    if published['draft'] is not False or not matches_release(published, plan):
        raise ValueError('公開結果を確認してください。')
    release.record_publication(path)
    print('APK の公開を確認しました。', plan['tag'], flush=True)


def after_stable_release(plan, folder):
    try:
        deploy_pages(plan, folder)
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError):
        print('APK は公開済みです。Pages の実行結果を確認し、必要なら JS だけ再配信してください。',
              file=sys.stderr, flush=True)
        raise
    finally:
        sync_dev(plan['source'])


def publish(request, folder):
    path = folder / 'plan.json'
    plan, _ = signed_plan(path)
    endpoint = checked_draft(request, plan, folder)
    publish_draft(endpoint, plan, path)
    if plan['branch'] == 'main':
        after_stable_release(plan, folder)


def process(request):
    print('依頼を検査します。', request.url, flush=True)
    previous = distribution_history(project.history)
    if previous and not previous[-1].get('published') and not previous[-1].get('reserved'):
        raise ValueError('署名済みの未確認の版があります。下書きと公開記録を確認してください。')
    try:
        fetch_inputs(request)
        published = request.branch == 'main' and request.source == last_stable(previous)
        if request.branch == 'main' and not published:
            promote_js(request)
        confirm_request(request)
        if published:
            # A retry may arrive after publication.
            sync_dev(request.source)
            return
        plan = local_plan(request.branch, pinned=request.source)
        show_plan(plan)
        if not plan:
            if request.branch == 'main':
                sync_dev(request.source)
            return
        folder = release.prepare(plan['version'], plan['code'], distribution=True,
                                 candidate=plan, request=request, before_sign=confirm_request)
    except release.StaleRequest as error:
        print('署名前の依頼をスキップします。', error, flush=True)
        return
    # A signed pair must be reconciled before any further work.
    publish(request, folder)


def pending(since, seen):
    waiting = []
    scanned = set()
    pages = api(REPO, 'actions/workflows/release.yml/runs?status=success&per_page=20')
    for run in pages['workflow_runs']:
        key = (run['id'], run['run_attempt'])
        if key in seen or datetime.fromisoformat(run['run_started_at']) < since:
            continue
        request = request_from_run(REPO, run)
        scanned.add(key)
        if request:
            waiting.append((run['run_started_at'], request))
    seen.update(scanned)
    return [request for _, request in sorted(waiting, key=lambda item: item[0])]


def last_wake():
    if sys.platform != 'win32':
        return None
    # LastWakeTime changes on resume, unlike a slow poll or a long build.
    wake = ctypes.c_ulonglong()
    status = ctypes.windll.powrprof.CallNtPowerInformation(
        14, None, 0, ctypes.byref(wake), ctypes.sizeof(wake))
    if status:
        raise OSError(f'Windows のスリープ復帰情報を取得できません。{status}')
    return wake.value


def watch(publish_enabled, *, active=lambda: True):
    wake = last_wake()
    since = datetime.now(timezone.utc)
    seen = set()
    print('監視開始後の依頼だけを受け付けます。終了は Ctrl+C です。', flush=True)
    while active():
        current = last_wake()
        if current != wake:
            wake = current
            since = datetime.now(timezone.utc)
            print('スリープ復帰を検出しました。これ以降の新しい依頼を受け付けます。', flush=True)
        try:
            requests = pending(since, seen)
        except subprocess.CalledProcessError:
            # Signing or publishing failures must never enter this retry path.
            print('依頼一覧の取得に失敗しました。5 分後に再確認します。', flush=True)
            time.sleep(300)
            continue
        if publish_enabled and not requests and active() and last_wake() == wake:
            try:
                sync_js_revision(active=active)
            except (ValueError, subprocess.CalledProcessError) as error:
                print('JS のコミット ID を記録できませんでした。', error, flush=True)
        for request in requests:
            if not active():
                return
            if last_wake() != wake:
                break
            if publish_enabled:
                process(request)
            else:
                print('読み取り専用', request.url, request.branch, request.source, flush=True)
        else:
            time.sleep(60)


def monitor(publish_enabled, *, active=lambda: True):
    if publish_enabled:
        project.history.mkdir(parents=True, exist_ok=True)
        with exclusive(project.history / '.worker.lock'):
            print('配布モードです。署名・アップロード・公開が有効です。', flush=True)
            watch(True, active=active)
    else:
        print('読み取り専用です。ビルド・署名・公開は行いません。', flush=True)
        watch(False, active=active)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--preview', choices=['dev', 'main'], help='PC 上の履歴だけで試算します。')
    mode.add_argument('--watch', action='store_true', help='新しい Release 依頼を読み取ります。')
    parser.add_argument('--publish', action='store_true', help='監視中の新しい依頼で署名・公開まで実行します。')
    args = parser.parse_args()
    if args.publish and not args.watch:
        parser.error('--publish は --watch と組み合わせてください。')
    if args.preview:
        show_plan(local_plan(args.preview))
    else:
        monitor(args.publish)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as error:
        print('処理を停止しました。終了コード', error.returncode, file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        sys.exit(f'処理を停止しました。{error}')
