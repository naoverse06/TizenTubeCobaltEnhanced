# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Exercise release handoff without network access, keys or an Android build."""

from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import prepare_release as release
import plan_release as planner
import release_history as records
import release_worker as worker
import worker_startup as startup


APK = 'a' * 40
JS = 'b' * 40
BUNDLE = 'c' * 64
ARTIFACT = f'tce-v1-1-{APK}-{JS}-{BUNDLE}'


def run_info(repo=worker.REPO, branch='dev'):
    return dict(id=42, run_attempt=1, run_started_at='2026-01-01T12:00:00Z',
                repository={'full_name': repo}, head_repository={'full_name': repo},
                path='.github/workflows/release.yml', head_branch=branch,
                head_sha=APK if repo == worker.REPO else JS,
                actor={'login': worker.OWNER}, triggering_actor={'login': worker.OWNER},
                event='workflow_dispatch' if branch == 'dev' else 'push',
                status='completed', conclusion='success')


def artifacts(*names):
    return dict(total_count=len(names), artifacts=[dict(name=name, expired=False) for name in names])


def request(branch='dev', repo=worker.REPO):
    with patch.object(worker, 'api', return_value=artifacts(ARTIFACT)):
        return worker.request_from_run(repo, run_info(repo, branch))


def merged_pr(repo, sha):
    ref = {'full_name': repo}
    return dict(merged_at='now', merge_commit_sha=sha, base=dict(ref='main', repo=ref),
                head=dict(ref='dev', repo=ref, sha='dev-tip'))


class ReleaseWorkerTests(unittest.TestCase):
    def setUp(self):
        # Simulated publication must not look like a real release in the test log.
        self.enterContext(patch('builtins.print'))

    def test_only_the_owner_can_request_dev_manually_or_main_by_push(self):
        for field, value in [('head_repository', None), ('triggering_actor', None),
                             ('head_repository', {'full_name': 'fork/other'}),
                             ('repository', {'full_name': 'fork/other'}),
                             ('actor', {'login': 'stranger'}), ('triggering_actor', {'login': 'other'}),
                             ('conclusion', 'failure'), ('status', 'in_progress'),
                             ('path', '.github/workflows/tce-checks.yml'),
                             ('event', 'pull_request'), ('event', 'push'), ('head_branch', 'main')]:
            with self.subTest(field=field), patch.object(worker, 'api') as api:
                self.assertIsNone(worker.request_from_run(worker.REPO, dict(run_info(), **{field: value})))
                api.assert_not_called()
        self.assertIsNone(request('dev', worker.JS_REPO))
        self.assertIsNone(request('main', worker.JS_REPO))
        self.assertEqual(request('main').source, {'apk': APK, 'js': JS})

    def test_artifacts_must_be_unique_current_and_bound_to_this_commit(self):
        for name in (ARTIFACT.replace(APK, JS), ARTIFACT + '-other'):
            with patch.object(worker, 'api', return_value=artifacts(name)):
                with self.assertRaises(ValueError):
                    worker.request_from_run(worker.REPO, run_info())
        with patch.object(worker, 'api', return_value=artifacts(ARTIFACT, ARTIFACT)):
            with self.assertRaises(ValueError):
                worker.request_from_run(worker.REPO, run_info())
        with patch.object(worker, 'api', return_value=artifacts(ARTIFACT)):
            self.assertIsNone(worker.request_from_run(worker.REPO, dict(run_info(), run_attempt=2)))

    def test_watch_ignores_old_requests_and_consumes_each_attempt_once(self):
        def api(repo, path):
            if 'artifacts' in path:
                return artifacts(ARTIFACT)
            return {'workflow_runs': [run_info(), dict(run_info(), id=41, run_started_at='2025-12-01T00:00:00Z')]}
        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        seen = set()
        with patch.object(worker, 'api', side_effect=api):
            self.assertEqual([r.run_id for r in worker.pending(since, seen)], [42])
            self.assertEqual(worker.pending(since, seen), [])

    def test_installed_copy_starts_without_the_working_tree(self):
        tools = Path(__file__).resolve().parent
        installer = (tools / 'worker_startup.ps1').read_text(encoding='utf-8')
        files = re.search(r'\$files = @\(([^)]+)\)', installer)[1]
        with tempfile.TemporaryDirectory() as temp:
            installed = Path(temp) / 'monitor'
            installed.mkdir()
            for name in re.findall(r"'([^']+)'", files):
                shutil.copyfile(tools / name, installed / name)
            self.assertTrue((installed / 'promote_js.ps1').is_file())
            root = Path(temp) / 'checkout'
            (root / 'cobalt/android').mkdir(parents=True)
            (root / 'cobalt/android/BUILD.gn').touch()
            config = dict(project=str(root), publish=False, installation='test')
            (installed / 'startup.json').write_text(json.dumps(config), encoding='utf-8')
            result = subprocess.run(
                [sys.executable, '-I', '-B', '-X', 'utf8', 'worker_startup.py', '--check'],
                cwd=installed, capture_output=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Read-only', result.stdout)
            self.assertFalse((root / 'out').exists())

    def test_offline_startup_requires_apk_release_and_js_pages_only(self):
        root = Path('work') / 'apk'
        with patch.object(startup.subprocess, 'run') as git:
            git.return_value.returncode = 1
            self.assertFalse(startup.configured(root))
            git.reset_mock()
            git.return_value.returncode = 0
            self.assertTrue(startup.configured(root))
            self.assertEqual({(call.args[0][2], call.args[0][-1]) for call in git.call_args_list},
                             {(path, f'refs/remotes/origin/{branch}:.github/workflows/{workflow}.yml')
                              for path, workflow in [(root, 'release'), (root.parent / 'TizenTube', 'tce-pages')]
                              for branch in ['main', 'dev']})
        with patch.object(worker, 'pending') as pending, patch.object(worker, 'process') as process:
            worker.watch(True, active=lambda: False)
            pending.assert_not_called()
            process.assert_not_called()

    def test_missing_js_release_workflow_does_not_block_apk_requests(self):
        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        seen = set()
        runs = [{'workflow_runs': [run_info()]}, artifacts(ARTIFACT)]
        with patch.object(worker, 'api', side_effect=runs) as api:
            self.assertEqual([r.run_id for r in worker.pending(since, seen)], [42])
            self.assertTrue(all(call.args[0] == worker.REPO for call in api.call_args_list))

    def test_new_registration_waits_for_the_old_monitor_and_ignores_duplicates(self):
        with (tempfile.TemporaryDirectory() as temp, patch.object(startup, 'DIRECTORY', Path(temp)),
              ExitStack() as old, ExitStack() as new, ExitStack() as duplicate):
            def acquire(stack, installation):
                return startup.acquire_monitor(stack, records.exclusive, installation, lambda: True)

            self.assertTrue(acquire(old, 'old'))
            with patch.object(startup.time, 'sleep', side_effect=lambda _: old.close()) as wait:
                self.assertTrue(acquire(new, 'new'))
                self.assertFalse(acquire(duplicate, 'new'))
                wait.assert_called_once()
            active = iter([True, False])
            with patch.object(startup.time, 'sleep'):
                self.assertFalse(startup.acquire_monitor(duplicate, records.exclusive, 'removed',
                                                         lambda: next(active)))

    def test_wake_during_poll_discards_sleep_requests_and_resets_the_cutoff(self):
        before = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
        after = datetime(2026, 1, 1, 18, tzinfo=timezone.utc)
        old = request()
        new = replace(old, run_id=43)
        with (patch.object(worker, 'last_wake', side_effect=[0, 0, 1, 1, 1]),
              patch.object(worker, 'datetime') as clock,
              patch.object(worker, 'pending', side_effect=[[old], [new]]) as pending,
              patch.object(worker, 'process') as process,
              patch.object(worker.time, 'sleep', side_effect=KeyboardInterrupt)):
            clock.now.side_effect = [before, after]
            with self.assertRaises(KeyboardInterrupt):
                worker.watch(True)
            self.assertEqual([call.args[0] for call in pending.call_args_list], [before, after])
            process.assert_called_once_with(new)

    def test_stable_requires_an_apk_dev_merge_and_no_unmerged_changes(self):
        req = request('main')
        for defect in ('direct', 'unmerged', 'ahead', 'wrong-head', 'new-js', None):
            def api(repo, path):
                if repo == worker.JS_REPO:
                    self.assertEqual(path, 'commits/dev')
                    return {'sha': 'd' * 40 if defect == 'new-js' else JS}
                if path.startswith('actions/runs/'):
                    return artifacts(ARTIFACT) if 'artifacts' in path else run_info(branch='main')
                if path == f'compare/{APK}...dev':
                    return {'ahead_by': int(defect == 'ahead')}
                if path == f'commits/{APK}/pulls':
                    pr = merged_pr(repo, APK)
                    if defect == 'wrong-head':
                        pr['head']['sha'] = 'unrelated'
                    return [] if defect == 'unmerged' else [pr]
                if path == f'commits/{APK}':
                    parents = [{'sha': 'previous'}, {'sha': 'dev-tip'}]
                    return dict(parents=parents[:1] if defect == 'direct' else parents)
                self.fail(path)

            with (self.subTest(defect=defect), patch.object(worker, 'api', side_effect=api),
                  patch.object(worker, 'distribution_history', return_value=[]),
                  patch.object(worker, 'require_enabled'), patch.object(release, 'revisions') as check):
                if defect:
                    with self.assertRaises(ValueError):
                        worker.confirm_request(req)
                else:
                    worker.confirm_request(req)
                    check.assert_called_once_with('main', True, pinned=req.source)

    def test_all_intervening_apk_merges_are_checked(self):
        with patch.object(worker, 'api') as api:
            worker.check_merges(worker.REPO, APK, APK)
            api.assert_not_called()
            api.side_effect = [dict(parents=[{'sha': 'direct'}, {'sha': 'dev-tip'}]),
                               [merged_pr(worker.REPO, APK)], dict(parents=[{'sha': 'old'}])]
            with self.assertRaises(ValueError):
                worker.check_merges(worker.REPO, APK, 'old')

    def test_stable_fast_forwards_js_once_before_build_and_rechecks_the_request(self):
        req = request('main')
        js_main = 'd' * 40
        steps = []

        def api(repo, path):
            if path.startswith('actions/runs/'):
                return artifacts(ARTIFACT) if 'artifacts' in path else run_info(branch='main')
            if path == 'actions/variables/TCE_RELEASE_ENABLED':
                return {'value': 'true'}
            if repo == worker.REPO:
                if path == 'commits/main':
                    return {'sha': APK}
                if path == f'compare/{APK}...dev':
                    return {'ahead_by': 0}
                if path == f'commits/{APK}':
                    return dict(parents=[{'sha': 'previous'}, {'sha': 'dev-tip'}])
                if path == f'commits/{APK}/pulls':
                    return [merged_pr(repo, APK)]
            elif path == 'commits/main':
                return {'sha': js_main}
            elif path == 'commits/dev':
                return {'sha': JS}
            elif path == f'compare/{js_main}...{JS}':
                return {'status': 'ahead'}
            self.fail((repo, path))

        def advance(*args):
            nonlocal js_main
            self.assertEqual(args, ('powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                                    Path(worker.__file__).with_name('promote_js.ps1'), '-Revision', JS))
            js_main = JS
            steps.append('promote')
            return JS

        def local_git(repo, *args):
            if args[0] == 'status':
                return ''
            if args == ('show', APK + ':tools/tce/js-revision.txt'):
                return JS
            self.assertEqual(args, ('rev-parse', 'HEAD'))
            return APK if repo == worker.project.apk else JS

        def tip(*args):
            repo, branch = args[2].removeprefix('repos/').split('/commits/')
            return api(repo, 'commits/' + branch)['sha']

        def build(*args, **kwargs):
            self.assertEqual(js_main, JS)
            kwargs['before_sign'](req)
            steps.append('build')
            raise release.StaleRequest('stop before signing')

        with (patch.object(worker, 'api', side_effect=api),
              patch.object(worker, 'output', side_effect=advance),
              patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(release, 'git', side_effect=local_git),
              patch.object(release, 'output', side_effect=tip),
              patch.object(worker, 'local_plan', return_value=dict(version='1.1.0', code=1)),
              patch.object(worker, 'show_plan'), patch.object(release, 'prepare', side_effect=build)):
            worker.process(req)
            worker.process(req)
        self.assertEqual(steps, ['promote', 'build', 'build'])

    def test_js_promotion_never_retries_as_the_owner(self):
        req = request('main')
        for failure in (subprocess.CalledProcessError(1, 'powershell.exe'), 'e' * 40):
            with (self.subTest(failure=failure),
                  patch.object(worker, 'api', side_effect=[{'sha': 'd' * 40}, {'status': 'ahead'}]),
                  patch.object(worker, 'confirm_request'),
                  patch.object(worker, 'output', side_effect=[failure]) as update):
                with self.assertRaises((subprocess.CalledProcessError, ValueError)):
                    worker.promote_js(req)
                self.assertEqual(update.call_count, 1)
                self.assertEqual(update.call_args.args[0], 'powershell.exe')

    def test_stable_rejects_an_unreviewed_js_revision_before_promotion(self):
        req = request('main')
        with (patch.object(worker, 'api', side_effect=[{'sha': APK}, {'sha': JS}]),
              patch.object(release, 'git', side_effect=[APK, JS, 'd' * 40]),
              self.assertRaises(release.StaleRequest)):
            worker.fetch_inputs(req)

    def test_diverged_js_main_and_disabled_publication_never_write(self):
        req = request('main')
        for status in ('diverged', 'behind', 'ahead'):
            with (self.subTest(status=status),
                  patch.object(worker, 'api', side_effect=[{'sha': 'd' * 40}, {'status': status}]),
                  patch.object(worker, 'confirm_request', side_effect=release.StaleRequest()) as check,
                  patch.object(worker, 'output') as update):
                with self.assertRaises(release.StaleRequest):
                    worker.promote_js(req)
                self.assertEqual(check.called, status == 'ahead')
                update.assert_not_called()

    def test_either_repository_can_disable_release(self):
        for disabled in worker.REPOS.values():
            def flag(repo, path):
                self.assertEqual(path, 'actions/variables/TCE_RELEASE_ENABLED')
                return {'value': 'false' if repo == disabled else 'true'}

            with patch.object(worker, 'api', side_effect=flag), self.assertRaises(release.StaleRequest):
                worker.require_enabled()

    def test_js_only_updates_are_recorded_once_on_apk_dev(self):
        marker = dict(name='js-revision.txt', type='file', sha='old-blob')
        remote_js = JS
        enabled = True
        draft = True
        status = 'in_progress'

        def api(repo, path):
            if path == 'actions/variables/TCE_RELEASE_ENABLED':
                return {'value': 'true' if enabled else 'false'}
            if repo == worker.JS_REPO and path == 'commits/dev':
                return {'sha': remote_js}
            if repo == worker.REPO:
                if path == 'actions/workflows/release.yml/runs?per_page=20':
                    return {'workflow_runs': [{'status': status}]}
                if path == 'actions/variables/TCE_DRAFT_PRS':
                    return {'value': 'true' if draft else 'false'}
                if path == 'contents/tools/tce?ref=dev':
                    return [marker] if marker else []
                if path == 'git/blobs/old-blob':
                    return {'content': base64.b64encode((JS + '\n').encode('ascii'))}
            self.fail((repo, path))

        with (patch.object(worker, 'api', side_effect=api),
              patch.object(worker, 'output') as update):
            worker.sync_js_revision()
            remote_js = 'd' * 40
            draft = False
            worker.sync_js_revision()
            draft = True
            enabled = False
            worker.sync_js_revision()
            enabled = True
            worker.sync_js_revision()
            status = 'completed'
            worker.sync_js_revision(active=lambda: False)
            update.assert_not_called()
            worker.sync_js_revision()
            argv = update.call_args.args
            self.assertEqual(argv[:5], ('gh', 'api', '--method', 'PUT',
                                        f'repos/{worker.REPO}/contents/tools/tce/js-revision.txt'))
            self.assertIn('branch=dev', argv)
            self.assertIn('sha=' + marker['sha'], argv)
            content = next(arg[8:] for arg in argv if arg.startswith('content='))
            self.assertEqual(base64.b64decode(content), (remote_js + '\n').encode('ascii'))
            marker.clear()
            worker.sync_js_revision()
            update.assert_called_once()

    def test_idle_watch_records_js_only_in_active_publishing_mode(self):
        for enabled, current in [(False, True), (True, False), (True, True)]:
            active = iter([True, current])
            with (self.subTest(publish=enabled, active=current),
                  patch.object(worker, 'pending', return_value=[]),
                  patch.object(worker, 'sync_js_revision') as sync,
                  patch.object(worker.time, 'sleep', side_effect=KeyboardInterrupt)):
                with self.assertRaises(KeyboardInterrupt):
                    worker.watch(enabled, active=lambda: next(active))
                self.assertEqual(sync.called, enabled and current)

    def test_stable_without_a_version_bump_syncs_dev_without_building(self):
        req = request('main')
        with (patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(worker, 'fetch_inputs'), patch.object(worker, 'confirm_request'),
              patch.object(worker, 'promote_js') as promote,
              patch.object(worker, 'local_plan', return_value=None),
              patch.object(worker, 'sync_dev') as sync,
              patch.object(release, 'prepare') as build):
            worker.process(req)
            promote.assert_called_once_with(req)
            sync.assert_called_once_with(req.source)
            build.assert_not_called()

    def test_preview_to_stable_and_next_preview_for_each_repository(self):
        stable = {'apk': APK, 'js': JS}
        for changed in ('apk', 'js'):
            dev = {key: 'dev-' + key for key in stable}
            history = []

            def api(repo, path):
                key = 'apk' if repo == worker.REPO else 'js'
                if path == 'commits/main':
                    return {'sha': stable[key]}
                self.assertEqual(path, f'compare/{stable[key]}...dev')
                return {'status': 'identical' if dev[key] == stable[key] else 'behind'}

            def update_ref(*args):
                key = 'apk' if worker.REPO in args[4] else 'js'
                self.assertEqual(args, ('gh', 'api', '--method', 'PATCH',
                                        f'repos/{worker.REPOS[key]}/git/refs/heads/dev',
                                        '-f', 'sha=' + stable[key], '-F', 'force=false'))
                dev[key] = stable[key]
                return json.dumps({'object': {'sha': stable[key]}})

            def changes(key, since, *, until):
                if since == stable[key]:
                    self.assertIn(until, (stable[key], 'next-' + key))
                return dict(bump='patch' if until != since else None, notes='')

            with (self.subTest(changed=changed),
                  patch.object(planner, 'distribution_history', return_value=history),
                  patch.object(planner, 'local_output', return_value='local'),
                  patch.object(planner, 'changes_since', side_effect=changes),
                  patch.object(worker, 'require_enabled'), patch.object(worker, 'api', side_effect=api),
                  patch.object(worker, 'output', side_effect=update_ref) as update):
                first = planner.local_plan('dev', pinned=dev.copy())
                history.append(dict(first, published=True))
                dev[changed] = 'second-' + changed
                second = planner.local_plan('dev', pinned=dev.copy())
                history.append(dict(second, published=True))
                main = planner.local_plan('main', pinned=stable)
                history.append(dict(main, published=True))
                worker.sync_dev(main['source'])
                self.assertEqual(dev, stable)
                worker.sync_dev(main['source'])
                self.assertEqual(update.call_count, 2)
                self.assertIsNone(planner.local_plan('dev', pinned=dev.copy()))
                dev[changed] = 'next-' + changed
                following = planner.local_plan('dev', pinned=dev.copy())
                self.assertEqual([(p['tag'], p['code']) for p in (first, second, main, following)],
                                 [('v1.1.0-dev.1', 1), ('v1.1.0-dev.2', 2),
                                  ('v1.1.0', 3), ('v1.1.1-dev.1', 4)])

    def test_sync_never_overwrites_concurrent_changes(self):
        stable = {'apk': APK, 'js': JS}
        with (patch.object(worker, 'require_enabled'), patch.object(worker, 'api') as api,
              patch.object(worker, 'output') as update):
            api.side_effect = [{'sha': APK}, {'sha': 'new-main'}]
            with self.assertRaises(ValueError):
                worker.sync_dev(stable)
            api.side_effect = [{'sha': APK}, {'sha': JS}, {'status': 'behind'}, {'status': 'diverged'}]
            with self.assertRaises(ValueError):
                worker.sync_dev(stable)
            update.assert_not_called()

    def test_duplicate_stable_request_only_retries_dev_sync(self):
        req = request('main')
        prior = [dict(branch='main', published=True, source=req.source)]
        with (patch.object(worker, 'distribution_history', return_value=prior),
              patch.object(worker, 'fetch_inputs'), patch.object(worker, 'confirm_request'),
              patch.object(worker, 'sync_dev') as sync, patch.object(worker, 'local_plan') as plan,
              patch.object(worker, 'publish') as publish):
            worker.process(req)
            sync.assert_called_once_with(req.source)
            plan.assert_not_called()
            publish.assert_not_called()

    def test_monitor_is_read_only_unless_publication_was_enabled(self):
        req = request()
        with (patch.object(worker, 'pending', return_value=[req]),
              patch.object(worker.time, 'sleep', side_effect=KeyboardInterrupt),
              patch.object(worker, 'process') as process):
            with self.assertRaises(KeyboardInterrupt):
                worker.watch(False)
            process.assert_not_called()
            with self.assertRaises(KeyboardInterrupt):
                worker.watch(True)
            process.assert_called_once_with(req)

    def test_updated_inputs_and_retried_runs_stop_before_the_build(self):
        req = request()
        with (patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(worker, 'api', return_value={'sha': 'd' * 40}) as api,
              patch.object(release, 'prepare') as build):
            worker.process(req)
            api.side_effect = [dict(run_info(), run_attempt=2), artifacts(ARTIFACT)]
            with patch.object(worker, 'fetch_inputs'):
                worker.process(req)
            build.assert_not_called()

    def test_superseded_request_does_not_drop_the_next_build(self):
        old = request()
        new = replace(old, run_id=43)
        with (patch.object(worker, 'pending', return_value=[old, new]),
              patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(worker, 'fetch_inputs', side_effect=[release.StaleRequest(), None]),
              patch.object(worker, 'confirm_request'), patch.object(worker, 'show_plan'),
              patch.object(worker, 'local_plan', return_value=dict(version='1.1.0-dev.1', code=1)),
              patch.object(release, 'prepare', return_value='build') as prepare,
              patch.object(worker, 'publish', side_effect=release.StaleRequest()) as publish):
            # Once signed, even a stale request must stop the monitor.
            with self.assertRaises(release.StaleRequest):
                worker.watch(True)
            prepare.assert_called_once()
            publish.assert_called_once_with(new, 'build')

    def test_rerun_during_build_stops_before_number_reservation_or_signing(self):
        req = request()
        pair = {abi: Path('unsigned.apk') for _, abi, _ in release.TARGETS}
        with (tempfile.TemporaryDirectory() as temp, patch.object(release.project, 'apk', Path(temp)),
              patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(worker, 'fetch_inputs'), patch.object(worker, 'show_plan'),
              patch.object(worker, 'local_plan', return_value=dict(version='1.1.0-dev.1', code=1, source=req.source)),
              patch.object(worker, 'api', side_effect=[run_info(), artifacts(ARTIFACT),
                                                      {'value': 'true'}, {'value': 'true'},
                                                      dict(run_info(), run_attempt=2), artifacts(ARTIFACT)]),
              patch.object(release, 'check_local_history'), patch.object(release, 'preflight_history'),
              patch.object(release, 'revisions', return_value=req.source),
              patch.object(release, 'git', return_value='tree'), patch.object(release, 'sha256', return_value=BUNDLE),
              patch.object(release, 'build_pair', return_value=(pair, 'tree', BUNDLE)) as build,
              patch.object(release, 'reserve_numbers') as reserve, patch.object(release, 'sign') as sign,
              patch.object(worker, 'publish') as publish):
            worker.process(req)
            build.assert_called_once()
            reserve.assert_not_called()
            sign.assert_not_called()
            publish.assert_not_called()

    def test_generated_revision_is_the_only_allowed_apk_tree_difference(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            release.git(root, 'init', '-q')
            release.git(root, 'config', 'core.autocrlf', 'false')
            local = release.git(root, 'write-tree')
            pin = root / 'tools/tce/js-revision.txt'
            pin.parent.mkdir(parents=True)
            for value in (JS, APK, 'invalid'):
                pin.write_bytes((value + '\n').encode('ascii'))
                release.git(root, 'add', '--', 'tools/tce/js-revision.txt')
                remote = release.git(root, 'write-tree')
                if value == 'invalid':
                    with self.assertRaises(ValueError):
                        release.check_build_inputs('apk', root, local, remote)
                else:
                    release.check_build_inputs('apk', root, local, remote)
                    local = remote
            pin.write_bytes((JS + '\n').encode('ascii'))
            (root / 'code.cc').write_bytes(b'changed')
            release.git(root, 'add', '--', '.')
            with self.assertRaises(ValueError):
                release.check_build_inputs('apk', root, local, release.git(root, 'write-tree'))

    def test_only_non_english_translation_data_may_differ_from_the_local_tree(self):
        for key, change, valid in [('apk', '', True), ('js', 'M\tmods/translations/resources/ja.json', True),
                                   ('js', 'M\tmods/translations/resources/en.json', False),
                                   ('js', 'M\tmods/userScript.js', False),
                                   ('js', 'D\tmods/translations/resources/de.json', False),
                                   ('apk', 'M\ttools/tce/prepare_release.py', False)]:
            with patch.object(release, 'git', return_value=change):
                if valid:
                    release.check_build_inputs(key, 'path', APK, JS)
                else:
                    with self.assertRaises(ValueError):
                        release.check_build_inputs(key, 'path', APK, JS)

    def test_failed_guard_or_no_version_change_cannot_create_a_draft(self):
        req = request()
        with (patch.object(worker, 'distribution_history', return_value=[]),
              patch.object(worker, 'fetch_inputs'), patch.object(worker, 'confirm_request'),
              patch.object(worker, 'show_plan'), patch.object(worker, 'local_plan', return_value=None) as planner,
              patch.object(release, 'prepare', side_effect=subprocess.CalledProcessError(78, 'guard')) as build,
              patch.object(worker, 'publish') as publish):
            worker.process(req)
            build.assert_not_called()
            planner.return_value = dict(version='1.0.0-dev.1', code=1)
            with self.assertRaises(subprocess.CalledProcessError) as stopped:
                worker.process(req)
            self.assertEqual(stopped.exception.returncode, 78)
            publish.assert_not_called()

    def test_build_mismatch_stops_before_signing(self):
        req = request()
        with (patch.object(release, 'check_local_history'), patch.object(release, 'preflight_history'),
              patch.object(release, 'revisions', return_value=req.source),
              patch.object(release, 'git', return_value='tree'),
              patch.object(release, 'build_pair') as build, patch.object(release, 'sign') as sign):
            for tree, digest in [('other-tree', BUNDLE), ('tree', 'other-digest')]:
                build.return_value = ({}, tree, digest)
                with self.assertRaises(ValueError):
                    release.prepare('1.0.0-dev.1', 1, True, candidate={'source': req.source}, request=req)
                self.assertEqual(build.call_args.kwargs['translations'], JS)
            sign.assert_not_called()

    def test_publish_requires_a_second_draft_check_and_records_only_the_verified_pair(self):
        for branch in ('main', 'dev'):
            req = request(branch)
            preview = branch == 'dev'
            name = '1.0.0-dev.1' if preview else '1.0.0'
            files = {f'TCE-1-{abi}.apk': {'size': 12, 'sha256': 'e' * 64} for _, abi, _ in release.TARGETS}
            plan = dict(mode='distribution', request=req.url, branch=branch, tag='v' + name,
                        code=1, version=name, source=req.source, assets=files, js_sha256=BUNDLE,
                        prerelease=preview, certificate='pinned')
            draft = dict(id=12, body='notes', draft=True, tag_name=plan['tag'], prerelease=preview,
                         target_commitish=APK, assets=[dict(name=n, state='uploaded', size=12,
                                                           digest='sha256:' + 'e' * 64) for n in files])
            with (tempfile.TemporaryDirectory() as temp, patch.object(release.project, 'apk', Path(temp)),
                  patch.object(worker, 'confirm_request') as check,
                  patch.object(release, 'create_draft', return_value=draft),
                  patch.object(worker, 'api', return_value=dict(draft, assets=[])) as remote,
                  patch.object(worker, 'output', return_value=json.dumps(dict(draft, draft=False))) as publish,
                  patch.object(release, 'record_publication') as receipt,
                  patch.object(worker, 'sync_dev') as sync,
                  patch.object(worker, 'deploy_pages') as pages):
                folder = Path(temp) / 'out/tce-distribution/build'
                folder.mkdir(parents=True)
                records.write_plan(folder, plan)
                (folder / 'notes.md').write_text('notes\n', encoding='utf-8')
                with self.assertRaises(ValueError):
                    worker.publish(req, folder)
                publish.assert_not_called()
                receipt.assert_not_called()
                pages.assert_not_called()
                sync.assert_not_called()
                remote.return_value = dict(draft, body='changed while waiting')
                with self.assertRaisesRegex(ValueError, 'draft'):
                    worker.publish(req, folder)
                publish.assert_not_called()
                receipt.assert_not_called()
                remote.return_value = draft
                check.side_effect = [None, release.StaleRequest('disabled')]
                with self.assertRaises(release.StaleRequest):
                    worker.publish(req, folder)
                publish.assert_not_called()
                check.side_effect = None
                receipt.side_effect = ValueError('APK verification failed')
                with self.assertRaises(ValueError):
                    worker.publish(req, folder)
                pages.assert_not_called()
                receipt.reset_mock(side_effect=True)
                check.reset_mock()
                worker.publish(req, folder)
                self.assertEqual(check.call_count, 2)
                self.assertIn('make_latest=' + ('false' if preview else 'true'), publish.call_args.args)
                receipt.assert_called_once_with(folder / 'plan.json')
                if preview:
                    pages.assert_not_called()
                    sync.assert_not_called()
                else:
                    pages.assert_called_once_with(plan, folder)
                    sync.assert_called_once_with(req.source)
                    sync.reset_mock()
                    pages.side_effect = ValueError('Pages failed')
                    with self.assertRaisesRegex(ValueError, 'Pages failed'):
                        worker.publish(req, folder)
                    sync.assert_called_once_with(req.source)

    def test_pages_use_the_published_pair_and_wait_for_the_endpoint_check(self):
        plan = dict(branch='main', prerelease=False, tag='v1.0.0', source={'js': JS}, js_sha256=BUNDLE)
        run = dict(path='.github/workflows/tce-pages.yml', head_branch='main', head_sha=JS,
                   event='workflow_dispatch', status='completed', conclusion='success')
        with (tempfile.TemporaryDirectory() as temp, patch.object(worker.time, 'sleep'),
              patch.object(worker, 'require_enabled'),
              patch.object(worker, 'api') as api,
              patch.object(worker, 'output', return_value='{"workflow_run_id": 51}') as dispatch):
            folder = Path(temp)
            api.side_effect = [{'sha': APK}]
            for invalid in (dict(plan, branch='dev', prerelease=True), plan):
                with self.assertRaises(ValueError):
                    worker.deploy_pages(invalid, folder)
            dispatch.assert_not_called()
            for result in ['skipped', 'success']:
                api.side_effect = [{'sha': JS}, dict(run, status='queued'), run,
                                   {'jobs': [{'name': 'verify', 'conclusion': result}]}]
                if result == 'skipped':
                    with self.assertRaises(ValueError):
                        worker.deploy_pages(plan, folder)
                    self.assertFalse((folder / 'pages.json').exists())
                else:
                    worker.deploy_pages(plan, folder)
                    receipt = json.loads((folder / 'pages.json').read_text(encoding='utf-8'))
                    self.assertEqual(receipt, dict(run_id=51, tag='v1.0.0', revision=JS, sha256=BUNDLE))
                args = dispatch.call_args.args
                self.assertIn(f'repos/{worker.JS_REPO}/actions/workflows/tce-pages.yml/dispatches', args)
                for field in ['ref=main', 'inputs[revision]=' + JS, 'inputs[publish_sha256]=' + BUNDLE,
                              'inputs[stable_tag]=v1.0.0']:
                    self.assertIn(field, args)
