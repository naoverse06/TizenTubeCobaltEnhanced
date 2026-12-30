# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Persist TCE reservations and verify the signed, draft and published states."""

from contextlib import contextmanager
import json
import math
import os
import re

from build_both import TARGETS, project, sha256


def version_key(version):
    m = re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-dev\.([1-9]\d*))?',
                     version, re.ASCII)
    if not m or len(version) > 64 or any(int(v) >= 2**53 for v in m.groups() if v):
        raise ValueError('Specify a version in X.Y.Z or X.Y.Z-dev.N format.')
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
            raise ValueError(f'Check the release record in {path.parent.name}/plan.json.')
        # Only a separately verified publication advances the release notes.
        item.pop('published', None)
        marker = path.with_name('published.json')
        if marker.exists():
            receipt = json.loads(marker.read_text(encoding='utf-8'))
            if item.get('reserved') or receipt['plan_sha256'] != sha256(path) or not receipt['published_at']:
                raise ValueError('The publication receipt does not match the release history.')
            item['published'] = True
        history.append(item)
    history.sort(key=lambda item: version_key(item['version']))
    for old, new in zip(history, history[1:]):
        if old['code'] >= new['code'] or old['version'] == new['version']:
            raise ValueError('Release versions and version codes must increase without duplicates.')
    return history


def check_history(releases, version_name, version_code):
    proposed_version = version_key(version_name)
    for item in releases:
        codes = []
        for asset in item['assets']:
            match = re.fullmatch(r'TCE-([1-9][0-9]*)-(?:armeabi-v7a|arm64-v8a)\.apk', asset['name'])
            if match:
                codes.append(int(match[1]))
        if codes and version_code <= max(codes):
            raise ValueError('Use a version code higher than every existing release or draft.')

        # The TV chooses the newest tag before checking for a matching APK.
        tag = item['tag_name']
        try:
            if not tag.startswith('v'):
                raise ValueError('TCE release tags must start with v.')
            published_version = version_key(tag[1:])
        except ValueError:
            if codes:
                raise
            continue
        if proposed_version <= published_version:
            raise ValueError('Use a version newer than all existing releases and drafts.')


def check_local_history(folder, version_name, version_code):
    history = distribution_history(folder)
    if history:
        last = history[-1]
        if version_key(version_name) <= version_key(last['version']) or version_code <= last['code']:
            raise ValueError('Use a version and version code higher than those reserved on this PC.')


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
        check_local_history(directory.parent, plan['version'], plan['code'])
        write_plan(directory, dict(plan, reserved=True))


def signed_plan(path):
    path = path.resolve(strict=True)
    root = project.history.resolve()
    if path.name != 'plan.json' or path.parent.parent != root:
        raise ValueError('Specify a signed plan.json under out/tce-distribution.')
    plan = json.loads(path.read_text(encoding='utf-8'))
    if plan.get('reserved'):
        raise ValueError('Signing or verification is incomplete. Prepare a release with a new number.')
    preview = version_key(plan['version'])[3] != math.inf
    code = plan['code']
    if (plan['mode'] != 'distribution' or plan['prerelease'] is not preview or
            plan['branch'] != ('dev' if preview else 'main') or
            plan['tag'] != 'v' + plan['version'] or type(code) is not int or
            not 1 <= code <= 2147483647 or
            set(plan['assets']) != {f'TCE-{code}-{abi}.apk' for _, abi, _ in TARGETS}):
        raise ValueError('The version, branch or asset names in the release record do not match.')
    return plan, path.parent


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


def record_verified_release(folder, plan, remote):
    if (remote['draft'] is not False or not remote.get('published_at')
            or not matches_release(remote, plan)):
        raise ValueError('Could not verify the published release and both APKs.')
    receipt = dict(plan_sha256=sha256(folder / 'plan.json'), published_at=remote['published_at'])
    (folder / 'published.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
