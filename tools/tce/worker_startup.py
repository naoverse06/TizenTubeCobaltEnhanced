# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Run the installed monitor under this Windows user, outside the work tree."""

from contextlib import ExitStack
from datetime import datetime
import errno
import json
from pathlib import Path
import subprocess
import sys
import time


DIRECTORY = Path(__file__).resolve().parent
CONFIG = DIRECTORY / 'startup.json'


def configured(root):
    # No network access while the workflows only exist in the working tree.
    for repo, workflow in [(root, 'release'), (root.parent / 'TizenTube', 'tce-pages')]:
        for branch in ('main', 'dev'):
            if subprocess.run(['git', '-C', repo, 'cat-file', '-e',
                               f'refs/remotes/origin/{branch}:.github/workflows/{workflow}.yml'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                return False
    return True


def acquire_monitor(stack, exclusive, installation, active):
    # Registration changes the installation ID. Wait for the old process to
    # finish its current poll/build, but don't queue another copy of this one.
    owner = DIRECTORY / '.monitor.id'
    while active():
        try:
            stack.enter_context(exclusive(DIRECTORY / '.monitor.lock'))
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN) or error.filename:
                raise
            if owner.exists() and owner.read_text(encoding='ascii') == installation:
                return False
            time.sleep(1)
        else:
            if not active():
                return False
            owner.write_text(installation, encoding='ascii')
            return True
    return False


def run(check=False):
    raw = CONFIG.read_bytes()
    settings = json.loads(raw)
    root = Path(settings['project'])
    if not root.is_absolute() or not (root / 'cobalt/android/BUILD.gn').is_file():
        raise ValueError('Check the APK project directory.')
    if type(settings['publish']) is not bool:
        raise ValueError('The monitor setting "publish" must be a boolean.')

    # Load only the installed tool snapshot, even if a different branch is open.
    sys.path.insert(0, str(DIRECTORY))
    from build_both import project
    from release_history import exclusive
    import release_worker

    project.apk = root

    def active():
        return CONFIG.exists() and CONFIG.read_bytes() == raw

    print(datetime.now().isoformat(timespec='seconds'),
          'Publishing enabled' if settings['publish'] else 'Read-only')
    if check:
        print('Ready' if configured(root) else 'Waiting for GitHub workflows')
        return
    with ExitStack() as stack:
        if not acquire_monitor(stack, exclusive, settings['installation'], active):
            return
        if not configured(root):
            print('Waiting for the APK release and JS Pages workflows to appear in the local Git refs.')
            while active() and not configured(root):
                time.sleep(60)
        if active():
            release_worker.monitor(settings['publish'], active=active)


if __name__ == '__main__':
    if not sys.flags.isolated:
        sys.exit('Use the installed shortcut or python -I -B worker_startup.py --check.')
    if sys.argv[1:] == ['--check']:
        run(check=True)
    elif sys.argv[1:] == ['--monitor']:
        run()
    elif len(sys.argv) == 1 and sys.executable.lower().endswith('pythonw.exe'):
        log = DIRECTORY / 'monitor.log'
        if log.exists() and log.stat().st_size > 1024 * 1024:
            log.replace(DIRECTORY / 'previous.log')
        with log.open('a', encoding='utf-8') as stream:
            # Give console tools a single non-interactive console and a local log.
            result = subprocess.run([Path(sys.executable).with_name('python.exe'),
                                     '-I', '-B', '-u', '-X', 'utf8', __file__, '--monitor'],
                                    stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            sys.exit(result.returncode)
    else:
        sys.exit('Use worker_startup.ps1 to configure startup.')
