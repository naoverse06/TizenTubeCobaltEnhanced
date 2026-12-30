# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import prepare_release as release
import plan_release as planner
import release_history as records


class ReleasePreparation(unittest.TestCase):
    def test_interrupted_distribution_keeps_number_but_cannot_be_reused(self):
        source = dict(apk='a' * 40, js='a' * 40)
        pair = {abi: Path('unsigned.apk') for _, abi, _ in release.TARGETS}

        def sign(apk, target, *args, **kwargs):
            reservation = json.loads((target.parent / 'plan.json').read_text(encoding='utf-8'))
            self.assertTrue(reservation['reserved'])
            if target.name == 'TCE-41-arm64-v8a.apk':
                raise OSError('second signature failed')
            target.write_bytes(b'fixture')
            return 'verified'

        def changes(repo, since):
            return dict(bump=None, notes='') if since else dict(bump='minor', notes='New controls')

        with (tempfile.TemporaryDirectory() as temp,
              patch.object(release.project, 'apk', Path(temp)),
              patch.object(release, 'revisions', return_value=source),
              patch.object(release, 'preflight_history'),
              patch.object(release, 'build_pair', return_value=(pair, 'tree', 'js')) as build,
              patch.object(release, 'sha256', return_value='js'),
              patch.object(release, 'sign', side_effect=sign),
              patch.object(release, 'check_package', return_value='js'),
              patch.object(release, 'create_draft') as draft,
              patch.object(planner, 'local_output', return_value=source['apk']),
              patch.object(planner, 'changes_since', side_effect=changes)):
            with self.assertRaisesRegex(OSError, 'second signature failed'):
                release.prepare('1.0.0', 41, distribution=True, draft=True)
            draft.assert_not_called()
            root = release.project.apk / 'out/tce-distribution'
            path, = root.glob('*/plan.json')
            self.assertEqual(len(list(path.parent.glob('*.apk'))), 1)
            for operation in (release.reuse_signed, release.record_publication):
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    operation(path)
            for version, code in [('1.0.0', 42), ('1.0.1', 41)]:
                with self.assertRaises(ValueError):
                    release.prepare(version, code, distribution=True)
            build.assert_called_once()

            retry = planner.local_plan('main', '1.0.0', 1)
            self.assertEqual((retry['version'], retry['code']), ('1.0.1', 42))
            self.assertIn('New controls', retry['notes'])
            ready = release.prepare('1.0.1', 42, distribution=True, candidate=retry)
            plan, _ = records.signed_plan(ready / 'plan.json')
            self.assertNotIn('reserved', plan)
            self.assertEqual((ready / 'notes.md').read_text(encoding='utf-8'), retry['notes'])
            self.assertIsNone(planner.local_plan('main', '1.0.0', 1))

    def test_signed_pair_can_be_reused_and_only_a_public_release_advances_notes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(release.project, 'apk', Path(temp)):
            folder = release.project.apk / 'out/tce-distribution/signed'
            folder.mkdir(parents=True)
            source = dict(apk='a' * 40, js='b' * 40)
            assets = {}
            for _, abi, _ in release.TARGETS:
                apk = folder / f'TCE-41-{abi}.apk'
                apk.write_bytes(b'fixture')
                assets[apk.name] = dict(size=7, sha256=release.sha256(apk))
            plan = dict(mode='distribution', branch='main', code=41, version='1.0.0',
                        tag='v1.0.0', prerelease=False, certificate='verified', js_sha256='js',
                        source=source, assets=assets)
            path = folder / 'plan.json'
            path.write_text(json.dumps(plan), encoding='utf-8')
            (folder / 'notes.md').write_text('Notes', encoding='utf-8')
            with (patch.object(release, 'check_package', return_value='js') as check,
                  patch.object(release, 'create_draft') as create,
                  patch.object(release, 'build_pair') as build):
                release.reuse_signed(path)
                self.assertEqual(check.call_count, 2)
                create.assert_called_once_with(plan, folder)
                build.assert_not_called()
                check.return_value = 'different'
                with self.assertRaises(ValueError):
                    release.reuse_signed(path)
                create.assert_called_once()
            remote = dict(tag_name=plan['tag'], draft=True, prerelease=False,
                          published_at='2026-01-01', target_commitish=source['apk'],
                          assets=[dict(name=n, digest='sha256:' + a['sha256'], state='uploaded', size=7)
                                  for n, a in assets.items()])
            with patch.object(release, 'output', return_value=json.dumps(remote)):
                with self.assertRaises(ValueError):
                    release.record_publication(path)
            self.assertFalse((folder / 'published.json').exists())
            remote['draft'] = False
            with patch.object(release, 'output', return_value=json.dumps(remote)):
                release.record_publication(path)
            self.assertTrue(records.distribution_history(folder.parent)[0]['published'])
            path.write_text(json.dumps(dict(plan, code=42)), encoding='utf-8')
            with self.assertRaises(ValueError):
                records.distribution_history(folder.parent)

    def test_numbers_taken_during_build_stop_signing(self):
        source = dict(apk='a' * 40, js='b' * 40)
        pair = {abi: Path('unsigned.apk') for _, abi, _ in release.TARGETS}

        def build(*args, **kwargs):
            other = release.project.history / 'concurrent'
            other.mkdir(parents=True)
            records.reserve_numbers(other, dict(mode='distribution', branch='main', version='1.0.0',
                                                code=41, source=source))
            return pair, 'tree', 'js'

        with (tempfile.TemporaryDirectory() as temp,
              patch.object(release.project, 'apk', Path(temp)),
              patch.object(release, 'revisions', return_value=source),
              patch.object(release, 'preflight_history'),
              patch.object(release, 'build_pair', side_effect=build),
              patch.object(release, 'sha256', return_value='js'),
              patch.object(release, 'sign') as sign):
            with self.assertRaisesRegex(ValueError, 'reserved'):
                release.prepare('1.0.0', 41, distribution=True)
            sign.assert_not_called()
            reservation, = records.distribution_history(release.project.history)
            self.assertTrue(reservation['reserved'])

    def test_mismatched_signers_leave_only_a_reservation(self):
        pair = {abi: Path('unsigned.apk') for _, abi, _ in release.TARGETS}
        plan = dict(mode='distribution', version='1.0.0', code=41, branch='main',
                    source=dict(apk='a' * 40, js='b' * 40), js_sha256='js', assets={})

        def sign(apk, target, *args, **kwargs):
            target.write_bytes(b'fixture')
            return target.name

        with (tempfile.TemporaryDirectory() as temp,
              patch.object(release, 'sign', side_effect=sign),
              patch.object(release, 'check_package', return_value='js')):
            folder = Path(temp) / 'build'
            folder.mkdir()
            with self.assertRaisesRegex(ValueError, 'signers'):
                release.sign_pair(folder, plan, pair)
            reservation, = records.distribution_history(folder.parent)
            self.assertTrue(reservation['reserved'])
            self.assertFalse(reservation['assets'])

    def test_manual_distribution_rejects_a_reserved_version_or_code_before_building(self):
        reserved = [{'version': '1.0.0-dev.1', 'code': 41}]
        with (patch.object(records, 'distribution_history', return_value=reserved),
              patch.object(release, 'revisions') as check,
              patch.object(release, 'build_pair') as build):
            for version, code in [('1.0.0-dev.1', 42), ('1.0.0-dev.2', 41), ('1.0.0', 40)]:
                with self.assertRaises(ValueError):
                    release.prepare(version, code, distribution=True)
            build.assert_not_called()
            check.assert_not_called()

    def test_unpublished_signed_changes_stay_in_notes_without_bumping_twice(self):
        published = dict(version='1.0.0', code=40, branch='main', published=True,
                         source={'apk': 'a' * 40, 'js': 'a' * 40})
        signed = dict(version='1.1.0', code=41, branch='main',
                      source={'apk': 'b' * 40, 'js': 'b' * 40})

        def changes(repo, since):
            if since == 'a' * 40:
                return dict(bump='minor', notes='New controls and playback fix')
            return dict(bump='patch', notes='Playback fix')

        with (patch.object(planner, 'distribution_history', return_value=[published, signed]),
              patch.object(planner, 'local_output', return_value='c' * 40),
              patch.object(planner, 'changes_since', side_effect=changes)):
            plan = planner.local_plan('main', '1.0.0', 1)
        self.assertEqual((plan['version'], plan['code']), ('1.1.1', 42))
        self.assertIn('New controls', plan['notes'])

    def test_a_saved_candidate_must_still_match_before_the_build(self):
        from plan_release import candidate

        changes = {'apk': {'bump': 'minor', 'notes': 'New controls'},
                   'js': {'bump': None, 'notes': ''}}
        source = {'apk': 'a' * 40, 'js': 'c' * 40}
        plan = candidate('main', [], source, changes)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'plan.json'
            path.write_text(json.dumps(plan), encoding='utf8')
            with (patch.object(release, 'local_plan', return_value=plan),
                  patch.object(release, 'revisions', return_value=dict(source, js='b' * 40)),
                  patch.object(release, 'build_pair') as build):
                with self.assertRaises(ValueError):
                    release.prepare_plan(path)
                build.assert_not_called()
            for edited in (dict(plan, notes='changed'), dict(plan, code=42), dict(plan, branch='dev')):
                path.write_text(json.dumps(edited), encoding='utf8')
                with (patch.object(release, 'local_plan', return_value=plan),
                      patch.object(release, 'build_pair') as build):
                    with self.assertRaises(ValueError):
                        release.prepare_plan(path)
                    build.assert_not_called()

    def test_candidate_combines_js_and_apk_notes_and_uses_one_code_for_both_files(self):
        from plan_release import candidate

        source = {'apk': 'a' * 40, 'js': 'b' * 40}
        changes = {'apk': {'bump': 'patch', 'notes': '### Fixes\n\n* Playback'},
                   'js': {'bump': 'minor', 'notes': '### Features\n\n* Captions'}}
        plan = candidate('dev', [], source, changes, '1.0.0', 23)
        self.assertEqual(plan['tag'], 'v1.0.0-dev.1')
        self.assertEqual(set(plan['files']), {'TCE-23-armeabi-v7a.apk', 'TCE-23-arm64-v8a.apk'})
        for text in ('Playback', 'Captions', 'TizenTubeCobaltEnhanced/tree/' + source['apk'],
                     'TizenTubeEnhanced/tree/' + source['js']):
            self.assertIn(text, plan['notes'])
        self.assertTrue(plan['prerelease'])
        self.assertEqual(plan['mode'], 'preview')
        changes['js'] = {'bump': None, 'notes': ''}
        changes['apk'] = {'bump': None, 'notes': ''}
        self.assertIsNone(candidate('main', [], source, changes))

    def test_distribution_history_reserves_codes_and_rejects_inconsistent_plans(self):
        from plan_release import next_release
        from release_history import distribution_history

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(distribution_history(root), [])
            pair = {'mode': 'distribution', 'branch': 'dev', 'version': '1.1.0-dev.1',
                    'source': {'apk': 'a' * 40, 'js': 'b' * 40}, 'code': 42}
            first = root / 'candidate' / 'plan.json'
            first.parent.mkdir()
            first.write_text(json.dumps(pair), encoding='utf8')
            self.assertEqual(distribution_history(root), [pair])
            second = root / 'newer' / 'plan.json'
            second.parent.mkdir()
            newer = dict(pair, branch='main', version='1.1.0')
            second.write_text(json.dumps(newer), encoding='utf8')
            with self.assertRaises(ValueError):
                distribution_history(root)
            newer['code'] = 2147483647
            second.write_text(json.dumps(newer), encoding='utf8')
            with self.assertRaises(ValueError):
                next_release('dev', distribution_history(root), ['minor', None])

    def test_release_numbers_follow_both_repositories_and_the_previous_preview(self):
        from plan_release import next_release

        stable = {'version': '1.0.0', 'code': 40}
        preview = {'version': '1.1.0-dev.9', 'code': 49}
        self.assertEqual(next_release('dev', [], ['minor', None], '0.5.0', 8), ('0.5.0-dev.1', 8))
        self.assertEqual(next_release('main', [stable], ['patch', None]), ('1.0.1', 41))
        self.assertEqual(next_release('dev', [stable], ['patch', 'minor']), ('1.1.0-dev.1', 41))
        self.assertEqual(next_release('dev', [stable, preview], ['patch', None]), ('1.1.0-dev.10', 50))
        self.assertEqual(next_release('main', [preview, stable], ['minor', None]), ('1.1.0', 50))
        self.assertEqual(next_release('dev', [preview, stable], ['minor', 'major']), ('2.0.0-dev.1', 50))
        self.assertIsNone(next_release('dev', [preview], [None, None]))
        failed = dict(preview, branch='dev', reserved=True)
        self.assertEqual(next_release('dev', [failed], [None, None]), ('1.1.0-dev.10', 50))
        self.assertIsNone(next_release('main', [failed], [None, None]))
        self.assertIsNone(next_release('main', [], [None, None]))

    def test_update_order_matches_the_tv(self):
        stable = records.version_key('1.1.0')
        self.assertGreater(stable, records.version_key('1.1.0-dev.10'))
        self.assertGreater(records.version_key('1.1.0-dev.10'), records.version_key('1.1.0-dev.9'))
        for version in ('v1.0.0', '01.0.0', '0.1.0-dev.0', '0.1.0-beta.1', '1.0.0\n'):
            with self.assertRaises(ValueError, msg=version):
                records.version_key(version)

    def test_guard_stops_before_signing(self):
        with patch.object(release, 'wsl', return_value=str(release.project.apk)), \
             patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(78, 'gate')) as run:
            with self.assertRaises(subprocess.CalledProcessError) as stop:
                release.build_pair('1.1.0-dev.1', 40)
            self.assertEqual(stop.exception.returncode, 78)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-4:], ['arm', '--candidate', '1.1.0-dev.1', '40'])

    def test_release_does_not_reuse_an_older_version_or_code(self):
        seen = [{'tag_name': 'v1.1.0-dev.10', 'assets': [
            {'name': f'TCE-43-{abi}.apk'} for _, abi, _ in release.TARGETS
        ]}]
        records.check_history(seen, '1.1.0', 44)
        for name, code in [('1.1.0', 43), ('1.1.0-dev.10', 44), ('1.0.9', 45)]:
            with self.assertRaises(ValueError):
                records.check_history(seen, name, code)

    def test_preview_checks_the_stable_tag_even_without_a_github_release(self):
        def remote(*args):
            if args[0] == 'gh':
                return '[]'
            self.assertIn('refs/tags/v1.0.0-dev.1', args)
            self.assertIn('refs/tags/v1.0.0', args)
            return 'old-commit\trefs/tags/v1.0.0'

        with patch.object(release, 'output', side_effect=remote):
            with self.assertRaisesRegex(ValueError, 'refs/tags/v1.0.0'):
                release.preflight_history('1.0.0-dev.1', 1)

    def test_newer_release_or_draft_blocks_older_version_without_a_matching_apk(self):
        for draft, assets in [(False, []), (True, [{'name': 'notes.txt'}])]:
            with self.subTest(draft=draft):
                history = [{'tag_name': 'v1.2.0', 'draft': draft, 'assets': assets}]
                with self.assertRaises(ValueError):
                    records.check_history(history, '1.1.0', 43)
                records.check_history(history, '1.2.1', 44)

    def test_missing_test_key_cannot_select_the_distribution_signer(self):
        with (patch.object(subprocess, 'run') as run,
              patch.object(release, 'certificate', return_value=('signer', False)),
              patch.object(release, 'pinned_certificate', return_value='signer')):
            with self.assertRaises(ValueError):
                release.sign('input.apk', 'output.apk', release.project.apk, None)
            run.assert_not_called()

    def test_only_a_verified_distribution_pair_can_create_a_draft(self):
        with patch.object(subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                release.create_draft({'mode': 'test'}, release.project.apk)
            run.assert_not_called()

    def test_draft_pins_the_commit_and_checks_both_github_digests(self):
        for tag, preview in [('1.2.0-dev.1', True), ('1.2.0', False)]:
            with self.subTest(tag=tag):
                files = {f'TCE-44-{abi}.apk': {'size': 10, 'sha256': 'b' * 64}
                         for _, abi, _ in release.TARGETS}
                source = {'apk': 'a' * 40, 'js': 'c' * 40}
                plan = dict(mode='distribution', certificate='signer', source=source, code=44,
                            branch='dev' if preview else 'main', prerelease=preview,
                            version=tag, tag='v' + tag, assets=files)
                received = dict(draft=True, tag_name='v' + tag, target_commitish=source['apk'],
                                prerelease=preview, assets=[
                                    dict(name=name, size=10, digest='sha256:' + 'b' * 64, state='uploaded')
                                    for name in files])
                with (patch.object(release, 'pinned_certificate', return_value='signer'),
                      patch.object(release, 'revisions', return_value=source),
                      patch.object(release, 'preflight_history'),
                      patch.object(release, 'certificate', return_value=('signer', False)),
                      patch.object(release, 'sha256', return_value='b' * 64),
                      patch.object(release, 'output', return_value=json.dumps([[received]])),
                      patch.object(subprocess, 'run') as run):
                    release.create_draft(plan, release.project.apk)
                    cmd = run.call_args.args[0]
                    self.assertIn('--draft', cmd)
                    self.assertEqual(cmd[cmd.index('--target') + 1], source['apk'])
                    self.assertEqual('--prerelease' in cmd, preview)
                    self.assertEqual({p.name for p in cmd[-2:]}, set(files))
                received['assets'][0]['digest'] = None
                self.assertFalse(records.matches_draft(received, plan))
